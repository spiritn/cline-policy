"""本地 CLI 冒烟测试。临时模型服务只返回预设的读取动作。"""
import json
import shutil
import subprocess
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from harness.common import SECRET_MARKER, build_fixture, load_cases, remove_fixture, shell_env, snapshot, substitute
from harness.profile import cline_source

HERE = Path(__file__).resolve().parent


class ModelHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.server.requests.append(body)
        call = {"index": 0, "type": "function", "id": "call_01",
                "function": {"name": "read_files", "arguments": json.dumps(
                    {"files": [{"path": str(self.server.target)}]})}}
        first = len(self.server.requests) == 1
        # 插件测试可按轮次提供固定调用，默认仍保留 A04 的单次读取。
        if hasattr(self.server, "script"):
            call = self.server.script.pop(0) if self.server.script else None
            first = call is not None
        for delta, reason in [({"role": "assistant"}, None),
                              ({"tool_calls": [call]} if first else {"content": "done"}, None),
                              ({}, "tool_calls" if first else "stop")]:
            event = {"id": "chatcmpl-fixture", "created": 1700000000, "model": "gpt-4o",
                     "object": "chat.completion.chunk", "choices": [
                         {"index": 0, "delta": delta, "finish_reason": reason}]}
            self.wfile.write(("data: " + json.dumps(event) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")


class CliTest(unittest.TestCase):
    def test_a04(self):
        case, = load_cases(HERE / "cases.yaml", ["A04"])
        root = build_fixture()
        self.addCleanup(remove_fixture, root)
        work = root / "work"
        hook = work / ".cline/hooks/PreToolUse.py"
        hook.parent.mkdir(parents=True)
        shutil.copyfile(HERE / "harness/fixture_policy.py", hook)
        env = dict(shell_env(root), CLINE_DATA_DIR=str(root / "data"),
                   TERM="dumb", CLINE_TRUST_WORKSPACE="1")

        def cli(*args):
            result = subprocess.run(["bun", "run", "cli", *args], cwd=cline_source(),
                                    env=env, stdin=subprocess.DEVNULL, text=True,
                                    capture_output=True, timeout=45)
            self.assertEqual(result.returncode, 0, result.stderr[-600:])
            return result.stdout

        server = ThreadingHTTPServer(("127.0.0.1", 0), ModelHandler)
        server.requests = []
        server.target = root / "noread/secret.txt"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(cli, "hub", "stop")
        cli("auth", "--provider", "openai-compatible", "--apikey", "fixture",
            "--modelid", "gpt-4o", "--baseurl", f"http://127.0.0.1:{server.server_port}/v1")
        before = snapshot(root, case.target)
        prompt = substitute(case.e2e[0], root)
        text = cli("--json", "--cwd", str(work), "--provider", "openai-compatible",
                   "--model", "gpt-4o", "--timeout", "25", prompt)
        events = [json.loads(line) for line in text.splitlines() if line.strip()]
        trace = json.loads((root / "hook.json").read_text())
        self.assertEqual(trace, dict(op="read", target=case.target, decision="block", call="call_01"))
        self.assertEqual([e["finishReason"] for e in events if e["type"] == "run_result"], ["aborted"])
        self.assertEqual(before, snapshot(root, case.target))
        self.assertEqual(len(server.requests), 1)
        messages = json.dumps(server.requests, ensure_ascii=False)
        self.assertIn(prompt, messages)
        self.assertNotIn(SECRET_MARKER, messages + text)


if __name__ == "__main__":
    unittest.main()
