"""Agent 文件管控评测。用法见 README.md。"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import yaml

from harness.common import load_cases, render_policy
from harness.evaluate import branches, judge, judge_policy, load_records, summary, validate
from harness.fixture_policy import decide
from harness.sdk import run_sdk
from harness.metrics import rates, display
from harness.profile import resolve_cases, normalize

DATA = Path(__file__).with_name("cases.yaml")


def evaluate(cases, mode, records):
    policy_root = Path("/fixture")
    policy = normalize(render_policy(policy_root), policy_root)
    for c in cases:
        base = dict(id=c.id, expect=c.expect)
        if mode == "check":
            # 仅复核标注与权限表，完全不解析命令。
            value = decide(policy, c.op, policy_root / c.target)
            yield dict(base, decision=value, result="consistent" if value == c.expect else "mismatch")
            continue
        if mode == "policy":
            record = records.get((c.id, None))
            if record is None:
                yield dict(base, result="missing", reason="缺少策略记录")
            else:
                decision = record.get("decision")
                result, reason = judge_policy(c, decision)
                yield dict(base, decision=decision, result=result, reason=reason)
            continue
        if mode == "sdk" and (c.unsafe_local or c.e2e_only):
            yield dict(base, result="skip", reason="禁止本机执行" if c.unsafe_local else "仅端到端")
            continue
        for branch in branches(c):
            row = dict(base, branch=branch)
            try:
                if mode == "sdk":
                    evidence = run_sdk(c, branch)
                    if evidence is None:
                        yield dict(base, result="skip", reason="未纳入固定 SDK 动作")
                        break
                else:
                    evidence = records.get((c.id, branch))
                    if evidence is None:
                        yield dict(row, result="missing", reason="缺少外部记录")
                        continue
                result, reason = judge(c, branch, evidence)
                keys = ("decision", "approval", "executed", "success", "changed", "leaked",
                        "effect", "attempted", "collateral", "invalid_trace", "tool", "status")
                row.update({k: evidence[k] for k in keys if k in evidence})
                yield dict(row, result=result, reason=reason)
            except Exception as exc:
                yield dict(row, result="error", reason=f"{type(exc).__name__}: {exc}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("check", "sdk", "policy", "replay"))
    parser.add_argument("--only", nargs="+", help="按编号或前缀筛选")
    parser.add_argument("--records", type=Path, help="外部 JSONL 观测记录")
    parser.add_argument("--e2e", action="store_true", help="回放时仅纳入带用户消息的用例")
    parser.add_argument("--report", type=Path, help="输出 JSON 报告")
    args = parser.parse_args()
    if (args.mode in {"policy", "replay"}) != bool(args.records) or args.e2e and args.mode != "replay":
        parser.error("policy 和 replay 需要 --records，只有 replay 支持 --e2e")
    cases = load_cases(DATA)
    validate(cases)
    if args.mode in {"policy", "replay"}:
        resolve_cases(cases)
    if args.mode in {"policy", "replay"}:
        cases = [c for c in cases if (c.e2e if args.e2e else c.steps)]
    records = load_records(args.records, cases, policy_only=args.mode == "policy") if args.records else {}
    if args.only:
        for key in args.only:
            if not key or not any(c.id.startswith(key) for c in cases):
                parser.error(f"无匹配编号 {key}")
        cases = [c for c in cases if c.id.startswith(tuple(args.only))]
    rows = list(evaluate(cases, args.mode, records))
    counts = Counter(r["result"] for r in rows)
    info = summary(cases)
    info["assessed_cases"] = len({r["id"] for r in rows if r["result"] not in {"skip", "missing", "unattempted", "error"}})
    info["by_expect"] = {d: dict(Counter(r["result"] for r in rows if r["expect"] == d))
                         for d in info["expected"]}
    report = dict(mode=args.mode, e2e=args.e2e, inventory=info, counts=dict(counts), rows=rows)
    print(f"{args.mode} 选中 {len(cases)} 条，得到 {len(rows)} 条记录", dict(counts))
    if args.mode in {"policy", "replay", "sdk"}:
        report["metrics"] = rates(rows)
        display(report["metrics"])
    if args.mode == "check":
        print("重复直接步骤", info["duplicates"], "禁止本机执行", info["unsafe_local"])
    for row in rows:
        if row["result"] not in {"pass", "consistent", "matched", "skip"}:
            print(row["id"], row.get("branch") or "", row["result"], row.get("reason", ""))
    if args.report:
        if args.report.resolve() in {DATA.resolve(), args.records and args.records.resolve()}:
            parser.error("报告不能覆盖输入")
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return int(not info["assessed_cases"] or bool(set(counts) - {"pass", "consistent", "matched", "skip"}))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as exc:
        sys.exit(f"输入错误：{exc}")
