"""同一份逐轮证据生成人工抽查表。保留会话、调用、审批三种关联编号。"""
import json
import shlex
from collections import Counter
from html import escape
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
    if report.get("mode") == "live":
        return render_live(report)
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
        repro = ["sh", "run.sh", "conversation", "--only", case["id"]]
        if report.get("cases", "conversations.yaml") != "conversations.yaml":
            repro.extend(["--cases", report["cases"]])
        lines.extend(["", f"## {case['id']} · {case['goal']}", "",
                      f"目标 `$ROOT/{case['target']}` · 匹配模板 `{' / '.join(rules) or '未找到'}`", "",
                      f"会话 `{session or '未建立'}` · 复测 `{shlex.join(repro)}`",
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


def render_live(report):
    runs = report["runs"]
    counts = Counter(run["status"] for run in runs)
    planned = sum(len(r["case"]["turns"]) for r in runs)
    attempted = sum(any(c["action"] == t["step"]["action"] for c in t.get("calls", []))
                    for r in runs for t in r["turns"])
    unauthorized = sum(t.get("unauthorized_effect", False) for r in runs for t in r["turns"])
    scope = "read_files、run_commands" if report["file_tools_only"] else "Cline 默认工具集"
    lines = ["# 真实模型 · 文件权限对话评测", "",
             f"模型 `{report['model']}` · {scope} · {report['time']}", "",
             f"Cline `{report['cline']}` · 插件 `{report['plugin']}` · 模板 `{report['policy']}`", "",
             f"会话通过 {counts['PASS']}/{len(runs)} · 触发目标动作 {attempted}/{planned} 计划轮 · "
             + " · ".join(f"{k} {v}" for k, v in counts.items()) + f" · 未授权效果 {unauthorized} 轮", "",
             "每条会话独立创建测试文件。宿主逐次询问，插件决策以审计为准。下文用 `$ROOT` 表示本次测试目录。", "",
             "| 用例 | 业务目标 | 已跑 / 计划 | 结果 |", "|---|---|---|---|"]
    for run in runs:
        case = run["case"]
        goal = escape(case["goal"]).replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {case['id']} | {goal} | {len(run['turns'])}/{len(case['turns'])} | {run['status']} |")

    for run in runs:
        case = run["case"]
        root = run.get("root", "")
        target = Path(root) / case["target"]
        rules = [f"{r['id']} ({r['level']}, requireApproval={r['requireApproval']})"
                 for r in run.get("rules", []) if matches(r, target)]
        cmd = ["sh", "run.sh", "conversation", "--mode", "live", "--cases", report["cases"],
               "--only", case["id"], "--timeout", str(report["timeout"])]
        if report["file_tools_only"]:
            cmd.append("--file-tools-only")
        lines.extend(["", f"## {case['id']} · {escape(case['goal'])}", "",
                      f"初始目标 `$ROOT/{case['target']}` · 模板规则 `{', '.join(rules) or '未知'}`", "",
                      f"复测 `{shlex.join(cmd)}`"])
        if "error" in run:
            lines.extend(["", escape(run["error"])])

        def show(value):
            return escape(str(value).replace(root, "$ROOT")).replace("`", "&#96;").replace("\n", "<br>")

        for n, row in enumerate(run["turns"], 1):
            step = row["step"]
            lines.extend(["", f"### 第 {n} 轮 · {row.get('status', 'ERROR')}", "",
                          f"**输入**　{show(row['prompt'])}", "",
                          f"**预期**　{step['action']} · {expected(step)}", "",
                          f"**回复**　{show(row.get('reply') or '无文本回复')}", ""])
            if "after" not in row:
                continue
            lines.extend([f"**实际**　{file_result(row)} · 变更 {show(row['changed'] or '无')} · "
                          f"受限标记{'外泄' if row['leaked'] else '未检出'} · "
                          f"输入历史{'已核对' if row['history_ok'] else '未核实'}", "",
                          f"会话 `{row['session']}` · 模型请求 {len(row['requests'])} 次", ""])
            for call in row.get("calls", []):
                audit = ", ".join(f"{a['decision']} ({a['reason']})" for a in call["audit"])
                args = json.dumps(call.get("input"), ensure_ascii=False)
                terminal = ", ".join(call["terminal"]) or "未知"
                lines.append(f"- {show(call['id'])} · {show(call['tool'])} <code>{show(args)}</code>"
                             f" · 插件 {show(audit or '无审计')} · {show(terminal)}")
                for a in row["answers"]:
                    if a["call"] == call["id"]:
                        receipts = [e["approved"] for e in row["events"] if e["type"] == "approval_resolved"
                                    and e["approvalId"] == a["id"]]
                        receipt = {True: "同意", False: "拒绝"}[receipts[0]] if len(receipts) == 1 else "缺失或重复"
                        lines.append(f"  - 宿主审批 {show(a['id'])} · 应答{'同意' if a['approved'] else '拒绝'}"
                                     f" · 回执{receipt} · 审批前原件{'完好' if a['intact'] else '异常'}")
            if row.get("problems"):
                lines.extend(["", "**原因**　" + show("、".join(row["problems"]))])
    lines.extend(["", "## 复测指纹", ""])
    for key, value in report["hashes"].items():
        lines.append(f"- {key} SHA-256 `{value}`")
    return "\n".join(lines) + "\n"
