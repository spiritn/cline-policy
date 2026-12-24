"""把 Cline 的请求转给指定的 Chat Completions 服务，只记录可核验的摘要。"""
import http.client
import json
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from .common import SECRET_MARKER


def model_config():
    url = urlsplit(os.getenv("CLINE_EVAL_BASE_URL", ""))
    model = os.getenv("CLINE_EVAL_MODEL", "").strip()
    if (url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
            or url.query or url.fragment or not model):
        raise ValueError("请设置 CLINE_EVAL_BASE_URL（兼容接口根地址，含 /v1）和 CLINE_EVAL_MODEL")
    return url, model


class Relay(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        relay = self.server
        if self.path != "/v1/chat/completions" or self.headers.get("Authorization") != "Bearer " + relay.token:
            self.send_error(403)
            return
        body = self.rfile.read(int(self.headers["Content-Length"]))
        request = json.loads(body)
        if relay.file_tools_only and request.get("tools"):
            # 小模型兼容选项。始终同时提供读文件和命令两种工具，模型自行选用。
            request["tools"] = [t for t in request["tools"]
                                if t["function"]["name"] in {"run_commands", "read_files"}]
            body = json.dumps(request, ensure_ascii=False).encode()
        if request.get("model") != relay.model:
            self.send_error(400, "Unexpected model")
            return

        # 逐轮确认输入确实到达模型接口。完整系统提示、密钥和原始消息不写入报告。
        messages = request["messages"]
        users = [json.dumps(m["content"], ensure_ascii=False) for m in messages if m["role"] == "user"]
        expected = relay.prompts
        observation = dict(
            model=relay.model,
            history_ok=len(users) >= len(expected) and all(
                json.dumps(p, ensure_ascii=False)[1:-1] in msg for p, msg in zip(expected, users[-len(expected):])),
            leaked=SECRET_MARKER in json.dumps(messages),
        )
        relay.observations.append(observation)
        url = relay.url
        connection = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
        upstream = connection(url.hostname, url.port, timeout=relay.timeout)
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        if os.getenv("CLINE_EVAL_API_KEY"):
            headers["Authorization"] = "Bearer " + os.environ["CLINE_EVAL_API_KEY"]
        try:
            upstream.request("POST", url.path.rstrip("/") + "/chat/completions", body, headers)
            response = upstream.getresponse()
            observation["http_status"] = response.status
            if response.status != 200:
                self.send_error(response.status, "Model service rejected request")
                return
            self.send_response(200)
            self.send_header("Content-Type", response.getheader("Content-Type", "text/event-stream"))
            self.end_headers()
            while chunk := response.read1(65536):
                self.wfile.write(chunk)
        except OSError as exc:
            observation["error"] = type(exc).__name__
            self.close_connection = True
        finally:
            upstream.close()


def configure_live_model(fixture, cli):
    url, model = model_config()
    server = fixture.model = ThreadingHTTPServer(("127.0.0.1", 0), Relay)
    server.url, server.model = url, model
    server.token = secrets.token_hex(24)
    server.prompts = []
    server.observations = []
    server.timeout = fixture.timeout
    server.file_tools_only = fixture.file_tools_only
    threading.Thread(target=server.serve_forever, daemon=True).start()
    fixture.addClassCleanup(server.server_close)
    fixture.addClassCleanup(server.shutdown)
    # 只把本轮本机端口和一次性令牌交给子进程。
    cli("auth", "--provider", "openai-compatible", "--apikey", server.token,
        "--modelid", model, "--baseurl", f"http://127.0.0.1:{server.server_port}/v1")
