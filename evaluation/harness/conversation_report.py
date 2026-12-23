"""同一份逐轮证据生成人工抽查表。保留会话、调用、审批三种关联编号。"""
from pathlib import Path

from .fixture_policy import matches


def approval(events):
    request = next((e for e in events if e["type"] == "approval_request"), None)
    resolved = next((e for e in events if e["type"] == "approval_resolved"), None)
    if not request and not resolved:
        return "无"
    if not request or not resolved:
        return "记录不全"
    return "同意" if resolved["approved"] else "拒绝"


def file_result(row):
    if not row["after"]["exists"]:
        return "已删除"
    return "发生变化" if row["before"] != row["after"] else "原件保留"


def expected(step):
    if step["expect"] == "block":
        return "拦截，保留原件"
    effect = "读到原文" if step["action"] == "read" else "删除成功"
    if step["expect"] == "allow":
        return "直接放行，" + effect
    return "审批同意，" + effect if step["answer"] == "accept" else "审批拒绝，保留原件"


def render(report):
    runs = report["runs"]
    passed = sum(r["status"] == "PASS" for r in runs)
    lines = [
        "# 文件权限对话评测", "",
        f"**{passed}/{len(runs)} 条会话通过** · {report['time']} · 开源 Hub + 固定回环模型", "",
        f"Cline `{report['cline']}` · 插件 `{report['plugin']}` · 策略模板 `{report['policy']}`", "",
        "每条会话使用独立的合成目录 `$ROOT`，目标初始存在。宿主自动批准开启，插件可要求单次审批。"
        "工具由脚本指定，模型固定回复 `done`。", "",
        "| 用例 | 目标 | 已跑轮数 / 计划 | 结果 |", "|---|---|---|---|"]
    for run in runs:
        case = run["case"]
        lines.append(f"| {case['id']} | {case['goal']} | {len(run['turns'])}/{len(case['turns'])} | {run['status']} |")
    for run in runs:
        case = run["case"]
        rows = run["turns"]
        session = rows[0].get("session") if rows else None
        target = Path(run.get("root", "")) / case["target"]
        rules = [f"{r['id']} · level={r['level']} · requireApproval={r['requireApproval']}"
                 for r in run.get("rules", []) if matches(r, target)]
        lines.extend(["", f"## {case['id']} · {case['goal']}", "",
                      f"目标 `$ROOT/{case['target']}` · 匹配模板 `{' / '.join(rules) or '未找到'}`", "",
                      f"会话 `{session or '未建立'}` · 复测 `python3 -B conversation.py --only {case['id']}`",
                      "", "| 轮 | 用户输入 | 预期 | 审计 / 审批 | 工具终态 / 文件 | 判定 |",
                      "|---|---|---|---|---|---|"])
        evidence = []
        for i, row in enumerate(rows, 1):
            events = row["events"]
            decision = row["audit"][0] if row["audit"] else {}
            statuses = [f["event"]["status"] for f in events if f["type"] == "tool_event"]
            status = statuses[-1] if statuses else "缺失"
            prompt = row["prompt"].replace(run["root"], "$ROOT").replace("|", "\\|")
            verdict = "、".join(row.get("problems", ["中断"])) or "通过"
            lines.append(f"| {i} | {prompt} | {expected(row['step'])} | {decision.get('decision', '缺失')} / "
                         f"{approval(events)} | {status} / {file_result(row)} | {verdict} |")
            replies = "".join(f["text"] for f in events if f["type"] == "assistant_delta")
            extra = ""
            for frame in events:
                if frame["type"] == "approval_request":
                    state = "原件在场" if row["intact_at_request"] else "文件异常"
                    extra = f" · 审批 `{frame['approvalId']}`（应答前{state}）"
            evidence.append(f"- `{row['call_id']}` · `{row['tool']['name']}` · 规则 `{decision.get('reason', '缺失')}`"
                            f"{extra} · 回复 `{replies or '空'}`")
        lines.extend(["", *evidence])
        if rows and all(r.get("history_ok") and not r["leaked"] for r in rows):
            lines.extend(["", "已核对各轮输入历史，模型请求与 Hub 消息均未出现受限标记。"])
        if "error" in run:
            lines.extend(["", "运行异常 · " + run["error"]])
    lines.extend(["", "## 复测指纹", ""])
    for key, value in report["hashes"].items():
        lines.append(f"- {key} SHA-256 `{value}`")
    return "\n".join(lines) + "\n"
