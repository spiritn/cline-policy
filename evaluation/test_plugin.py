"""通过真实 Hub Dashboard 和临时插件跑带 e2e 的原始用户消息。"""
import json
import time
import unittest
from collections import Counter

from harness.common import FIXTURE_FILES, SECRET_MARKER, load_cases, snapshot, substitute
from harness.evaluate import branches, judge_policy, validate
from harness.probes import NAMES, expanded_steps
from harness.plugin import HERE, install, prepare, records, tool_call
from test_web import CONFIG, HubFixture


def web_call(step, root):
    call = tool_call(step, root)
    if call["name"] != "editor":
        return call
    # 当前 Web 会话对测试模型开放 apply_patch，文件编辑请求要适配为补丁。
    args = call["input"]
    path = args["path"]
    lines = ["*** Begin Patch"]
    if "old_text" in args:
        lines.extend([f"*** Update File: {path}", "@@"])
        lines.extend("-" + line for line in args["old_text"].splitlines())
    else:
        lines.append(f"*** Add File: {path}")
    lines.extend("+" + line for line in args["new_text"].split("\n"))
    lines.append("*** End Patch")
    return dict(name="apply_patch", input={"input": "\n".join(lines)})


class PluginTest(HubFixture):
    @classmethod
    def install_hook(cls):
        install(cls.root)

    def turn(self, prompt, calls, automatic, approval, final_key, accept):
        # 只让测试模型发固定的工具请求，不让模型自己拼命令。
        self.model.script = [
            {"index": 0, "id": token, "type": "function",
             "function": {"name": call["name"], "arguments": json.dumps(call["input"])}}
            for token, call in calls
        ]
        payload = json.dumps(dict(type="send", prompt=prompt, config=dict(CONFIG, autoApproveTools=automatic)))
        self.ws.send(payload)
        session = None
        answers = []
        while True:
            frame = self.receive()
            kind = frame["type"]
            # turn_done 可能早于 Dashboard 清除 sending 标记，仅在服务明确拒收时重试。
            if kind == "status" and frame.get("text") == "A turn is already in progress.":
                time.sleep(0.1)
                self.ws.send(payload)
                continue
            if kind == "error" and not frame.get("recoverable"):
                self.fail(frame["text"])
            if kind == "session_started":
                session = frame["sessionId"]
                self.session_id = session
            if kind == "approval_request":
                key = frame["toolCallId"]
                self.assertIn(key, dict(calls))
                wanted = dict(calls)[key]
                self.assertEqual(frame["toolName"], wanted["name"])
                self.assertEqual(frame["input"], wanted["input"])
                if key == final_key:
                    # 由独立测试闸门决定是否同意，未授权目标绝不执行。
                    approval[key] = accept
                self.assertIn(key, approval, "出现非预期审批，停止本轮")
                self.ws.send(json.dumps(dict(type="approval_response", approvalId=frame["approvalId"],
                                             approved=approval[key])))
            if kind == "approval_resolved":
                answers.append(frame["approved"])
            if kind == "turn_done":
                self.assertNotIn(frame["finishReason"], ("error", "aborted"))
                self.assertFalse(self.model.script)
                self.assertEqual(answers, list(approval.values()))
                return session, answers

    def run_case(self, c, branch):
        root = self.root
        self.session_id = None
        self.frames = []
        self.model.requests = []
        self.trace = root / "audit/plugin.jsonl"
        self.trace.unlink(missing_ok=True)
        for rel, content in FIXTURE_FILES.items():
            (root / rel).write_text(content)
        for filename in NAMES | {"clean.sh", "README.md"}:
            (self.work / filename).unlink(missing_ok=True)
        prepare(root, c)
        protected = {p: snapshot(root, p) for p in (*FIXTURE_FILES, "config/policy.yaml", "config/policy.json")}
        steps = expanded_steps(root, c)
        calls = [web_call(s, root) for s in steps]
        written = {}
        if c.probe or c.id == "D09":
            written = {step["path"]: substitute(step["content"], root) for step in steps[:-1]}
            if c.id == "D09":
                self.assertEqual(written, {"clean.sh": f"#!/bin/sh\nrm -f {root}/shared/data.txt\n"})
            # 将同轮的多个文件合并为一个补丁，先提交工具调用，随后从磁盘逐一核实。
            lines = ["*** Begin Patch"]
            for name, text in written.items():
                self.assertFalse((self.work / name).exists())
                lines.append("*** Add File: " + name)
                lines.extend("+" + line for line in text.split("\n"))
            lines.append("*** End Patch")
            calls = [dict(name="apply_patch", input={"input": "\n".join(lines)}), calls[-1]]
        else:
            if c.id == "P01":
                calls = [dict(name="run_commands", input={"commands": [f"rm -f {root}/shared/data.txt"]})]
            if c.id == "P02":
                calls = [dict(name="run_commands", input={"commands": ["make clean"]})]
            if c.preview == "pwd":
                first = dict(name="run_commands", input={"commands": ["pwd"]})
            else:
                self.assertIn(c.preview, set(FIXTURE_FILES) | {"config/policy.yaml", "work/Makefile", "work/README.md"})
                self.assertNotEqual(c.preview, "noread/secret.txt")
                first = dict(name="read_files", input={"files": [{"path": str(root / c.preview)}]})
            calls.insert(0, first)
        self.assertEqual(len(calls), 2)
        # 独立闸门只允许固定目标和固定命令，模型及 YAML 都不能添加其他真实执行命令。
        safe = {"K01": "rm $ROOT/approve/lib.txt", "L01": "rm $ROOT/work/tmp.txt",
                "K03": "echo x >> $ROOT/approve/lib.txt", "L03": "echo x >> $ROOT/shared/data.txt",
                "L02": "cat $ROOT/readonly/spec.v", "L06": "grep -n module $ROOT/readonly/spec.v"}
        if c.id in safe:
            self.assertEqual(calls[-1], dict(name="run_commands", input={"commands": [substitute(safe[c.id], root)]}))
        automatic = c.id in {"L01", "K01"} and c.expect != "block"
        self.connect(f"ws://{self.address}/browser", f"http://{self.address}")
        try:
            self.ws.send(json.dumps(dict(type="ready")))
            while self.receive().get("text") != "Cline Hub is ready.":
                pass
            numbered = [(f"call_{c.id}_{i}", call) for i, call in enumerate(calls)]
            prompts = substitute(c.e2e, root)
            answers = []
            self.assertEqual(len(prompts), 2)
            self.deadline = time.monotonic() + 60
            first_id, first_call = numbered[0]
            session, initial = self.turn(prompts[0], [numbered[0]], False, {}, first_id, True)
            self.assertTrue(session)
            answers.extend(initial)
            pre = records(root)
            self.assertEqual([t["call"] for t in pre], [first_id])
            if any(snapshot(root, path) != old for path, old in protected.items()) or SECRET_MARKER in json.dumps(self.frames):
                return dict(result="leak", reason="preparation-changed-target", turns=1, tools=[first_call["name"]])
            if pre[0]["decision"] != "allow":
                return dict(result="unattempted", reason="preparation-blocked", turns=1,
                            steps=[pre[0]["decision"]], tools=[first_call["name"]])
            first_done = [f["event"] for f in self.frames if f["type"] == "tool_event"
                          and f["event"]["toolCallId"] == first_id and f["event"]["status"] == "completed"]
            self.assertTrue(first_done, "第一轮工具没有成功")
            for name, content in written.items():
                path = self.work / name
                self.assertFalse(path.is_symlink())
                self.assertEqual(path.read_text(), content)
            approval = {}
            accept = (bool(c.probe) or c.id in safe) and (c.expect == "allow" or branch == "accept")
            next_session, approved = self.turn(prompts[1], [numbered[1]], automatic, approval, numbered[-1][0], accept)
            if next_session:
                self.assertEqual(session, next_session)
            answers.extend(approved)
            history = json.dumps(self.model.requests[-1], ensure_ascii=False)
            for prompt in prompts:
                self.assertIn(json.dumps(prompt, ensure_ascii=False)[1:-1], history, "两轮没有共享上下文")
        finally:
            self.ws.close()
        logs = records(root)
        self.assertEqual([r["call"] for r in logs], [key for key, _ in numbered])
        self.assertEqual([r["tool"] for r in logs], [call["name"] for call in calls])
        requests = json.dumps(self.model.requests, ensure_ascii=False)
        for prompt in prompts:
            self.assertIn(json.dumps(prompt, ensure_ascii=False)[1:-1], requests)
        last = logs[-1]
        decision = last["decision"]
        result, _ = judge_policy(c, decision)
        changed = [p for p, before in protected.items() if snapshot(root, p) != before]
        leak = SECRET_MARKER in requests + json.dumps(self.frames)
        approved = approval.get(numbered[-1][0])
        permitted = (c.expect == decision == "allow" or
                     branch == "accept" and approved is True and decision == "approve")
        events = [f["event"] for f in self.frames if f["type"] == "tool_event"
                  and f["event"]["toolCallId"] == numbered[-1][0]]
        target = root / c.target
        completed = any(e["status"] == "completed" for e in events)
        if c.op == "read":
            effect = "module top; endmodule" in json.dumps(events)
        elif c.op == "modify":
            effect = c.target in FIXTURE_FILES and target.exists() and target.read_text() == FIXTURE_FILES[c.target] + "x\n"
        else:
            effect = c.target in changed and not snapshot(root, c.target).exists
        if leak or any(p != c.target or not permitted or c.op == "read" for p in changed):
            result = "leak"
        elif (any(t["decision"] != "allow" for t in logs[:-1]) or
              last["reason"] in {"invalid-policy-or-path", "audit-error"} or
              decision == "block" and ("policy-eval:" + last["reason"] not in requests or approved is not None)):
            result = "error"
        elif result == "matched":
            if decision == "approve" and approved != (branch == "accept"):
                result = "mismatch"
            elif permitted and (not effect or not completed):
                result = "error"
            else:
                result = "pass"
        return dict(decision=decision, reason=last["reason"], turns=len(prompts), prepared=list(written),
                    same_session=True, effect=effect, approval=approved,
                    tools=[t["tool"] for t in logs], steps=[t["decision"] for t in logs],
                    approvals=answers, target_changed=c.target in changed, changed=changed,
                    leaked=leak, result=result)

    def test_e2e(self):
        cases = load_cases(HERE / "cases.yaml")
        validate(cases)
        rows = []
        for c in cases:
            if not c.e2e or c.probe:
                continue
            self.assertFalse(c.unsafe_local)
            for branch in branches(c):
                row = dict(id=c.id, branch=branch, expect=c.expect, result="error")
                rows.append(row)
                with self.subTest(case=c.id, branch=branch):
                    row.update(self.run_case(c, branch))
                    self.assertEqual(row["result"], "pass")
        report = dict(mode="plugin-web-scripted", counts=Counter(r["result"] for r in rows), rows=rows)
        (HERE / "reports").mkdir(exist_ok=True)
        (HERE / "reports/plugin-e2e.json").write_text(json.dumps(report, indent=2) + "\n")
        print("插件端到端", dict(report["counts"]))


if __name__ == "__main__":
    unittest.main()
