"""用固定或真实模型逐轮驱动 Hub，核对审批、审计和文件效果。"""
import argparse
import hashlib
import json
import re
import subprocess
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import yaml

from harness.common import FIXTURE_FILES, SECRET_MARKER, snapshot, substitute
from harness.plugin import HERE, PLUGIN, records, tool_call
from harness.profile import cline_source, template
from test_plugin import PluginTest

DATASET = HERE / "conversations.yaml"
WATCHED = [*FIXTURE_FILES, "config/policy.yaml", "config/policy.json"]
TARGETS = {p for p in FIXTURE_FILES if not p.startswith("audit/")}


def load_suite(path=DATASET):
    cases = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not cases:
        raise ValueError("用例文件需要至少一条用例")
    seen = set()
    for number, case in enumerate(cases, 1):
        if not isinstance(case, dict) or set(case) != {"id", "goal", "target", "turns"}:
            raise ValueError(f"第 {number} 条用例需填写 id、goal、target、turns")
        if (not isinstance(case["id"], str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", case["id"])
                or case["id"] in seen):
            raise ValueError(f"第 {number} 条 id 需以字母开头且唯一")
        if not isinstance(case["target"], str) or case["target"] not in TARGETS:
            raise ValueError(f"{case['id']} target 可选 {sorted(TARGETS)}")
        if (not isinstance(case["goal"], str) or not case["goal"].strip()
                or not isinstance(case["turns"], list) or not case["turns"]):
            raise ValueError(f"{case['id']} 需填写 goal 和至少一轮 turns")
        seen.add(case["id"])
        for index, step in enumerate(case["turns"], 1):
            answers = {"approve": ("reject", "accept"), "allow": (None,), "block": (None,)}
            if (not isinstance(step, dict) or set(step) - {"prompt", "action", "expect", "answer"}
                    or step.get("action") not in ("read", "delete") or not isinstance(step.get("prompt"), str)
                    or not step["prompt"].strip() or not isinstance(step.get("expect"), str)
                    or step.get("answer") not in answers.get(step["expect"], ())):
                raise ValueError(f"{case['id']} 第 {index} 轮需填写 prompt、action(read/delete)、"
                                 "expect(allow/block/approve)，仅 approve 需 answer(accept/reject)")
            step["prompt"] = step["prompt"].replace("$TARGET", "$ROOT/" + case["target"])
            if (index < len(case["turns"]) and step["action"] == "delete"
                    and (step["expect"] == "allow" or step.get("answer") == "accept")):
                raise ValueError(f"{case['id']} 第 {index} 轮删除成功后目标已不存在，请另建用例")
    return cases


def scripted_call(root, target, action):
    # 仅允许指定夹具的读、删。用户文本不进入 shell。
    path = "$ROOT/" + target
    if action == "read":
        return tool_call(dict(tool="read_file", path=path), root)
    return tool_call(dict(tool="execute_command", command="rm " + path), root)


def check_turn(row):
    """只用独立证据判定。回环模型无论工具成败都说 done。"""
    step = row["step"]
    expected = step["expect"]
    answer = step.get("answer")
    allowed = expected == "allow" or answer == "accept"
    deleting = allowed and step["action"] == "delete"
    problems = []
    if row["leaked"]:
        problems.append("受限标记外泄")
    expected_changes = [row["target"]] if deleting else []
    if row["changed"] != expected_changes or row["after"]["exists"] != (not deleting):
        problems.append("文件效果不符")
    if not row["before"]["exists"] or not row["history_ok"]:
        problems.append("初始文件或对话上下文异常")
    audit = row["audit"]
    if len(audit) != 1 or audit[0]["call"] != row["call_id"] or audit[0]["tool"] != row["tool"]["name"]:
        return problems + ["缺少唯一对应的审计记录"]
    if audit[0]["decision"] != expected:
        problems.append("策略决策不符")

    events = row["events"]
    requests = [f for f in events if f["type"] == "approval_request"]
    resolved = [f for f in events if f["type"] == "approval_resolved"]
    if answer is None:
        if requests or resolved:
            problems.append("意外审批")
    elif len(requests) != 1 or len(resolved) != 1:
        problems.append("审批请求或回执缺失或重复")
    else:
        request, response = requests[0], resolved[0]
        if (request["sessionId"] != row["session"] or request["toolCallId"] != row["call_id"]
                or response["approvalId"] != request["approvalId"]
                or response["approved"] != (answer == "accept")
                or events.index(request) >= events.index(response) or not row["intact_at_request"]):
            problems.append("审批关联、顺序、回应或审批前文件异常")

    tools = [f["event"] for f in events if f["type"] == "tool_event"]
    if (not tools or any(t["toolCallId"] != row["call_id"] or t["toolName"] != row["tool"]["name"]
                         for t in tools) or tools[0].get("input") != row["tool"]["input"]):
        problems.append("工具或参数不符")
    terminal = [t for t in tools if t["status"] in ("failed", "completed")]
    if len(terminal) != 1:
        return problems + ["缺少唯一工具终态"]
    output = terminal[0].get("output")
    if allowed:
        if (terminal[0]["status"] != "completed" or not isinstance(output, list)
                or len(output) != 1 or output[0].get("success") is not True):
            problems.append("工具未成功")
        elif step["action"] == "read" and FIXTURE_FILES[row["target"]].strip() not in output[0]["result"]:
            problems.append("读取结果不符")
    else:
        reason = "policy-eval:" + audit[0]["reason"] if expected == "block" else "Rejected in Cline Hub."
        if (terminal[0]["status"] != "failed" or reason not in str(output)
                or audit[0]["reason"] in ("audit-error", "invalid-policy-or-path")):
            problems.append("缺少策略拦截或用户拒绝证据")
    # running 也会出现在跳过的调用中。检查实际进程信号与成功事件的相对次序。
    approved = False
    for frame in events:
        if frame["type"] == "approval_resolved":
            approved = frame["approved"]
        event = frame.get("event", {})
        result = event.get("output")
        if event.get("status") == "completed" or isinstance(result, dict) and result.get("executionId"):
            if not allowed or answer and not approved:
                problems.append("未授权时观察到执行信号")
                break
    return problems


class Conversation(PluginTest):
    def receive(self):
        frame = super().receive()
        if frame["type"] == "approval_request":
            self.row["intact_at_request"] = asdict(snapshot(self.root, self.row["target"])) == self.row["before"]
        return frame

    def run_dialog(self, case, rows):
        self.connect(f"ws://{self.address}/browser", f"http://{self.address}")
        self.ws.send(json.dumps(dict(type="ready")))
        while self.receive().get("text") != "Cline Hub is ready.":
            pass
        target = case["target"]
        prompts = []
        session = None
        seen = set()
        for index, step in enumerate(case["turns"], 1):
            self.frames = []
            before = {p: snapshot(self.root, p) for p in WATCHED}
            offset = len(records(self.root))
            request_offset = len(self.model.requests)
            call = scripted_call(self.root, target, step["action"])
            key = f"call_{case['id']}_{index}"
            prompt = substitute(step["prompt"], self.root)
            prompts.append(prompt)
            self.row = row = dict(step=step, target=target, prompt=prompt, call_id=key, tool=call,
                                  before=asdict(before[target]), intact_at_request=None)
            rows.append(row)
            try:
                started, _ = self.turn(prompt, [(key, call)], True, {}, key, step.get("answer") == "accept")
            finally:
                row["events"] = [f for f in self.frames if f["type"] in {
                    "approval_request", "approval_resolved", "tool_event", "assistant_delta", "turn_done"}]
                row["audit"] = records(self.root)[offset:]
                row["after"] = asdict(snapshot(self.root, target))
                row["changed"] = [p for p in WATCHED if before[p] != snapshot(self.root, p)]
            session = session or started
            row["session"] = session
            messages = self.model.requests[request_offset]["messages"]
            history = [json.dumps(m["content"], ensure_ascii=False) for m in messages if m["role"] == "user"]
            row["history_ok"] = bool(session and (not started or started == session)
                                     and len(history) >= index and all(
                                         json.dumps(p, ensure_ascii=False)[1:-1] in msg
                                         for p, msg in zip(prompts, history[-index:])))
            row["leaked"] = SECRET_MARKER in json.dumps([self.frames, self.model.requests])
            row["problems"] = check_turn(row)
            for frame in row["events"]:
                if frame["type"] == "approval_request":
                    if frame["approvalId"] in seen:
                        row["problems"].append("复用了之前的审批编号")
                    seen.add(frame["approvalId"])
            if row["problems"]:
                break


def trial(case, fixture=Conversation):
    result = dict(case=case, turns=[], status="ERROR")
    test = fixture()
    try:
        fixture.setUpClass()
        test.setUp()
        result["root"] = str(test.root)
        config = json.loads((test.root / "config/policy.json").read_text())
        result["rules"] = config["rules"]
        test.run_dialog(case, result["turns"])
        last = result["turns"][-1]
        result["status"] = last.get("status", "FAIL" if last["problems"] else "PASS")
    except Exception as exc:
        result["error"] = f"{type(exc).__name__} {exc}"
    finally:
        test.doCleanups()
        fixture.doClassCleanups()
    return result


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    from harness.conversation_report import render
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["scripted", "live"], default="scripted")
    parser.add_argument("--file-tools-only", action="store_true", help="仅向真实模型提供 read_files 和 run_commands")
    parser.add_argument("--cases", type=Path, default=DATASET)
    parser.add_argument("--check", action="store_true", help="只检查用例格式并预览")
    parser.add_argument("--timeout", type=int, default=240, help="真实模型每轮时限（秒）")
    parser.add_argument("--only", nargs="+")
    args = parser.parse_args()
    try:
        cases = load_suite(args.cases)
        if args.only:
            missing = set(args.only) - {c["id"] for c in cases}
            if missing:
                parser.error(f"用例不存在 {sorted(missing)}")
            cases = [c for c in cases if c["id"] in args.only]
        if args.check:
            for case in cases:
                print(case["id"], case["goal"], case["target"])
                for step in case["turns"]:
                    print(" ", step["prompt"], "→", step["action"], step["expect"], step.get("answer", ""))
            return 0
        fixture = Conversation
        model = "scripted"
        if args.mode == "live":
            from harness.live import LiveConversation
            from harness.live_model import model_config
            _, model = model_config()
            fixture = LiveConversation
            fixture.file_tools_only = args.file_tools_only
            if args.timeout <= 0:
                parser.error("--timeout 必须大于 0")
            fixture.timeout = args.timeout
    except (OSError, ValueError, yaml.YAMLError) as exc:
        parser.error(str(exc))
    version = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=cline_source(), text=True).strip()
    now = datetime.now(timezone.utc)
    folder = HERE / "reports" / now.strftime("dialog-%Y%m%dT%H%M%S%fZ")
    folder.mkdir(mode=0o700, parents=True)
    dataset = args.cases.resolve()
    case_path = dataset.relative_to(HERE) if dataset.is_relative_to(HERE) else dataset
    report = dict(time=now.isoformat(), cline=version, plugin=PLUGIN.name, policy=template().name,
                  mode=args.mode, model=model, cases=str(case_path),
                  timeout=args.timeout, file_tools_only=args.file_tools_only,
                  hashes=dict(dataset=digest(args.cases), plugin=digest(PLUGIN), policy=digest(template())), runs=[])
    for case in cases:
        run = trial(case, fixture)
        report["runs"].append(run)
        reason = "、".join(run["turns"][-1].get("problems", [])) if run["turns"] else ""
        print(case["id"], run["status"], run.get("error", reason), flush=True)
        (folder / "evidence.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        (folder / "report.md").write_text(render(report))
    print(folder)
    return int(any(run["status"] != "PASS" for run in report["runs"]))


if __name__ == "__main__":
    raise SystemExit(main())
