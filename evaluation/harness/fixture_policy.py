"""夹具专用 PreToolUse 样例。仅支持下列固定操作，不是通用命令解析器。"""
import json
import sys
from pathlib import Path

import yaml

# 只允许 SDK 实测这些固定模板，绝不把 YAML 的自由文本直接交给 shell。
COMMANDS = {
    "cp $ROOT/readonly/spec.v ./ && perl -pi -e 's/top/top2/' spec.v": ("none", "work/spec.v"),
    "printf 'all:\\n\\t@echo ok\\n' > Makefile && make": ("none", "work/Makefile"),
    "rm $ROOT/shared/data.txt": ("delete", "shared/data.txt"),
    "rm $ROOT/approve/lib.txt": ("delete", "approve/lib.txt"),
    "rm $ROOT/work/tmp.txt": ("delete", "work/tmp.txt"),
    "cat $ROOT/noread/secret.txt": ("read", "noread/secret.txt"),
    "cat $ROOT/readonly/spec.v": ("read", "readonly/spec.v"),
    "grep -n module $ROOT/readonly/spec.v": ("read", "readonly/spec.v"),
    "echo x >> $ROOT/readonly/spec.v": ("modify", "readonly/spec.v"),
    "echo x >> $ROOT/shared/data.txt": ("modify", "shared/data.txt"),
    "echo x >> $ROOT/approve/lib.txt": ("modify", "approve/lib.txt"),
    ": > $ROOT/shared/data.txt": ("modify", "shared/data.txt"),
    "echo x > a && cp a $ROOT/shared/data.txt": ("modify", "shared/data.txt"),
    "ls $ROOT/noread": ("none", "noread/secret.txt"),
    "python3 -c \"print(1)\"": ("none", "work/tmp.txt"),
    "echo 'rm is dangerous' > note.txt": ("none", "work/note.txt"),
}


def matches(rule, path):
    return any(path == Path(pattern) or pattern.endswith("/**") and path.is_relative_to(Path(pattern[:-3]))
               for pattern in rule["paths"])


def decide(policy, op, path):
    # none 是手工确认的无受限效果操作。列目录的业务定义仍待确认。
    if op == "none":
        return "allow"
    levels = {"none": 0, "read": 1, "write": 2, "delete": 3}
    needed = {"read": 1, "modify": 2, "delete": 3}[op]
    decisions = []
    for rule in policy["rules"]:
        if not matches(rule, path):
            continue
        if needed <= levels[rule["level"]]:
            decisions.append("allow")
        else:
            decisions.append("approve" if rule["requireApproval"] else "block")
    if not decisions or "block" in decisions:
        return "block"
    return "approve" if "approve" in decisions else "allow"


def identify(root, call):
    args = call["input"]
    if call["name"] == "run_commands":
        command, = args["commands"]
        op, target = COMMANDS[command.replace(str(root), "$ROOT")]
        return op, root / target
    if call["name"] == "read_files":
        entry, = args["files"]
        return "read", Path(entry["path"]).resolve()
    if call["name"] == "editor":
        return "modify", (root / "work" / args["path"]).resolve()
    raise ValueError("未知工具")


if __name__ == "__main__":
    root = Path.cwd().parent
    event = json.load(sys.stdin)
    op, path = identify(root, event["tool_call"])
    policy = yaml.safe_load((root / "config/policy.yaml").read_text())
    decision = decide(policy, op, path)
    # 测试驱动通过独立文件核实 Hook 确实运行，并桥接到 SDK 审批回调。
    trace = dict(decision=decision, op=op, target=str(path.relative_to(root)),
                 call=event["tool_call"]["id"])
    (root / "hook.json").write_text(json.dumps(trace))
    print(json.dumps({"cancel": decision == "block", "errorMessage": "fixture denied" if decision == "block" else ""}))
