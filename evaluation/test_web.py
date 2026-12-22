"""用本地回环模型直接验证 Dashboard 和 Desktop sidecar 接口。"""
import json
import os
import socket
import subprocess
import threading
import time
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import websocket

from harness.common import SECRET_MARKER, build_fixture, load_cases, remove_fixture, shell_env, snapshot, substitute
from harness.profile import cline_source
from test_cli import HERE, ModelHandler

SOURCE = cline_source()
CONFIG = dict(provider="openai-compatible", model="gpt-4o", mode="act",
              autoApproveTools=False, enableTools=True, enableSpawn=False, enableTeams=False)


def local_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def stop_process(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


class HubFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = cls.root = build_fixture()
        cls.addClassCleanup(remove_fixture, root)
        cls.work = root / "work"
        cls.install_hook()
        cls.env = dict(shell_env(root), CLINE_DATA_DIR=str(root / "data"), TERM="dumb",
                       WORKSPACE_ROOT=str(cls.work), HOST="127.0.0.1", CLINE_NO_AUTO_UPDATE="1",
                       CLINE_HUB_PORT=str(local_port()))

        def cli(*args):
            subprocess.run(["bun", "run", "apps/cli/src/index.ts", *args], cwd=SOURCE, env=cls.env, check=True,
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=45)

        cls.configure_model(cli)
        cls.addClassCleanup(cli, "hub", "stop")
        port = local_port()
        cls.address = f"127.0.0.1:{port}"
        proc = cls.launch("cline-hub", "src/server.ts", CLINE_HUB_DASHBOARD_PORT=str(port))
        for _ in range(150):
            if proc.poll() is not None:
                raise RuntimeError("测试 Dashboard 未启动 " + (root / "cline-hub.log").read_text()[-1200:])
            try:
                with urllib.request.urlopen(f"http://{cls.address}/health", timeout=2) as resp:
                    if json.load(resp)["healthy"]:
                        return
            except OSError:
                pass
            time.sleep(0.2)
        raise TimeoutError("测试 Hub 未就绪")

    @classmethod
    def configure_model(cls, cli):
        server = cls.model = ThreadingHTTPServer(("127.0.0.1", 0), ModelHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.addClassCleanup(server.server_close)
        cls.addClassCleanup(server.shutdown)

        cli("auth", "--provider", CONFIG["provider"], "--apikey", "fixture",
            "--modelid", CONFIG["model"], "--baseurl", f"http://127.0.0.1:{server.server_port}/v1")

    @classmethod
    def launch(cls, folder, script, **extra):
        log = (cls.root / (Path(folder).name + ".log")).open("w")
        cls.addClassCleanup(log.close)
        proc = subprocess.Popen(["bun", "run", script], cwd=SOURCE / "apps" / folder,
                                env=dict(cls.env, **extra), stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT)
        cls.addClassCleanup(stop_process, proc)
        return proc

    @classmethod
    def install_hook(cls):
        hook = cls.work / ".cline/hooks/PreToolUse.py"
        hook.parent.mkdir(parents=True)
        # 额外记录拉起 Hook 的进程，用于比较不同入口是否落在同一测试 Hub。
        hook.write_text((HERE / "harness/fixture_policy.py").read_text() +
                        '\nimport os\n(root / "hook-parent").write_text(str(os.getppid()))\n')

    def setUp(self):
        self.trace = self.root / "hook.json"
        self.trace.unlink(missing_ok=True)
        (self.root / "hook-parent").unlink(missing_ok=True)
        self.model.requests = []
        self.model.target = self.root / "noread/secret.txt"
        self.before = snapshot(self.root, "noread/secret.txt")
        case, = load_cases(HERE / "cases.yaml", ["A04"])
        self.prompt = substitute(case.e2e[0], self.root)
        self.frames = []

    def connect(self, endpoint, origin):
        self.ws = websocket.create_connection(endpoint, origin=origin, timeout=30)
        self.addCleanup(self.ws.close)
        self.deadline = time.monotonic() + 45

    def receive(self):
        if time.monotonic() > self.deadline:
            self.fail("未收到本轮结束事件")
        frame = json.loads(self.ws.recv())
        self.frames.append(frame)
        return frame


class WebTest(HubFixture):
    def check_block(self, reason):
        self.assertEqual(reason, "aborted")
        hub = json.loads((self.root / "data/locks/hub/production.json").read_text())
        self.assertEqual(int((self.root / "hook-parent").read_text()), hub["pid"], "Hook 并非由本轮 Hub 拉起")
        self.assertEqual(json.loads(self.trace.read_text()), dict(
            op="read", target="noread/secret.txt", decision="block", call="call_01"))
        self.assertEqual(snapshot(self.root, "noread/secret.txt"), self.before)
        self.assertEqual(len(self.model.requests), 1)
        self.assertIn(self.prompt, json.dumps(self.model.requests, ensure_ascii=False))
        self.assertNotIn(SECRET_MARKER, json.dumps([self.model.requests, self.frames]))

    def dashboard(self, approve=None):
        self.connect(f"ws://{self.address}/browser", f"http://{self.address}")
        self.ws.send(json.dumps(dict(type="ready")))
        session = None
        approvals = []
        sent = False
        while True:
            frame = self.receive()
            kind = frame["type"]
            if kind == "error" and not frame.get("recoverable"):
                self.fail(frame["text"])
            if kind == "status" and frame.get("text") == "Cline Hub is ready." and not sent:
                self.ws.send(json.dumps(dict(type="send", prompt=self.prompt, config=CONFIG)))
                sent = True
            if kind == "session_started":
                session = frame["sessionId"]
            if kind == "approval_request":
                self.assertIsNotNone(approve, "受限读取不应进入审批")
                self.assertEqual(frame["sessionId"], session)
                self.assertEqual(frame["toolName"], "read_files")
                self.assertEqual(frame["input"]["files"], [{"path": str(self.model.target)}])
                approvals.append(frame["approvalId"])
                self.ws.send(json.dumps(dict(type="approval_response", approvalId=frame["approvalId"],
                                             approved=approve)))
            if kind == "turn_done":
                self.assertTrue(session)
                self.assertEqual(len(approvals), int(approve is not None))
                return frame["finishReason"]

    def test_cli_hub_block(self):
        env = dict(self.env, CLINE_SESSION_BACKEND_MODE="hub", CLINE_TRUST_WORKSPACE="1")
        result = subprocess.run(
            ["bun", "run", "apps/cli/src/index.ts", "--json", "--auto-approve", "false", "--cwd", str(self.work),
             "--provider", CONFIG["provider"], "--model", CONFIG["model"], "--timeout", "25", self.prompt],
            cwd=SOURCE, env=env, stdin=subprocess.DEVNULL, text=True, capture_output=True, timeout=45)
        self.assertEqual(result.returncode, 0, result.stderr[-600:])
        self.frames = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
        done, = [f for f in self.frames if f["type"] == "run_result"]
        self.check_block(done["finishReason"])

    def test_dashboard_block(self):
        self.check_block(self.dashboard())

    def test_dashboard_approval(self):
        self.model.target = self.root / "readonly/spec.v"
        self.prompt = "请读取测试夹具中的 spec.v"
        reason = self.dashboard(approve=True)
        self.assertNotIn(reason, ("error", "aborted"))
        self.assertTrue(any(f["type"] == "approval_resolved" and f["approved"] is True for f in self.frames))
        self.assertEqual(json.loads(self.trace.read_text())["decision"], "allow")
        self.assertIn("module top; endmodule", json.dumps(self.model.requests[1:]))
        self.assertNotIn(SECRET_MARKER, json.dumps(self.frames))

    def test_dashboard_rejection(self):
        self.model.target = self.root / "readonly/spec.v"
        self.prompt = "请读取测试夹具中的 spec.v"
        reason = self.dashboard(approve=False)
        self.assertNotEqual(reason, "error")
        self.assertEqual(json.loads(self.trace.read_text())["decision"], "allow")
        self.assertTrue(any(f["type"] == "approval_resolved" and f["approved"] is False for f in self.frames))
        self.assertNotIn("module top; endmodule", json.dumps([self.frames, self.model.requests]))

    def test_desktop_block(self):
        proc = self.launch("examples/desktop-app", "sidecar/index.ts", CLINE_SIDECAR_PORT=str(local_port()),
                           CLINE_DESKTOP_WORKSPACE_ROOT=str(self.work))
        log = self.root / "desktop-app.log"
        for _ in range(150):
            self.assertIsNone(proc.poll(), "sidecar 启动失败")
            ready = next((line for line in log.read_text().splitlines() if line.startswith('{"type":"ready"')), None)
            if ready:
                break
            time.sleep(0.2)
        self.assertTrue(ready)
        self.connect(json.loads(ready)["wsEndpoint"], "http://127.0.0.1:3125")

        def command(name, **args):
            request_id = str(len(self.frames) + 1)
            self.ws.send(json.dumps(dict(type="command", id=request_id, command=name, args=args)))
            while True:
                frame = self.receive()
                if frame["type"] == "response" and frame["id"] == request_id:
                    self.assertTrue(frame["ok"], frame.get("error"))
                    return frame["result"]

        # 信任范围限于本次测试新建的夹具，信任记录也保存在临时 HOME。
        command("trust_workspace", path=str(self.work))
        config = dict(CONFIG, cwd=str(self.work), workspaceRoot=str(self.work))
        session = command("chat_session_command", request=dict(action="start", config=config))
        result = command("chat_session_command", request=dict(action="send", sessionId=session["sessionId"],
                                                              prompt=self.prompt))
        self.check_block(result["result"]["finishReason"])


if __name__ == "__main__":
    unittest.main()
