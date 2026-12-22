"""Agent离线评测。direct 只调用 Hook，web 启动隔离 Hub 和本地固定模型。"""
import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if (HERE / "offline").is_dir():
    sys.path.insert(0, str(HERE / "offline"))

from harness.common import load_cases
from harness.catalog import inputs, write_catalog
from harness.evaluate import branches, validate
from harness.metrics import display, rates
from harness.plugin import PLUGIN, collect
from harness.probes import verify
from harness.profile import cline_source, prefix, resolve_cases, template, policy_text


def web(cases):
    from test_plugin import PluginTest
    try:
        PluginTest.setUpClass()
        print("临时 Dashboard", f"ws://{PluginTest.address}/browser", flush=True)
        for c in cases:
            if c.unsafe_local:
                raise ValueError(c.id)
            for branch in branches(c):
                test = PluginTest()
                start = time.perf_counter()
                try:
                    test.setUp()
                    data = test.run_case(c, branch)
                except Exception as exc:
                    data = dict(result="error", reason=type(exc).__name__ + " " + str(exc)[:180])
                finally:
                    test.doCleanups()
                data["duration_ms"] = round((time.perf_counter() - start) * 1000, 3)
                data["session_id"] = getattr(test, "session_id", None)
                data["call_ids"] = [f["event"]["toolCallId"] for f in getattr(test, "frames", [])
                                    if f["type"] == "tool_event" and f["event"].get("toolCallId")]
                data["call_ids"] = list(dict.fromkeys(data["call_ids"]))
                print(c.id, branch or "-", data["result"], data["reason"], flush=True)
                yield dict(id=c.id, branch=branch, expect=c.expect, **data)
    finally:
        PluginTest.doClassCleanups()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["doctor", "catalog", "plan", "verify", "direct", "web", "all"])
    parser.add_argument("--only", nargs="+", help="编号或前缀，例如 T 或 D11 T01")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--prefix", help="已存在的个人测试目录，默认取 ZL_PREFIX 或 /tmp")
    parser.add_argument("--policy", help="含 $ROOT 占位符的策略模板，默认取 ZL_POLICY 或本地样例")
    args = parser.parse_args()
    if args.prefix:
        os.environ["ZL_PREFIX"] = args.prefix
    if args.policy:
        os.environ["ZL_POLICY"] = args.policy
    os.umask(0o077)
    cases = load_cases(HERE / "cases.yaml")
    validate(cases)
    print("测试前缀", prefix(), "策略模板", template())
    if args.mode == "doctor":
        print("Python", sys.version.split()[0], "用例", len(cases), "插件", PLUGIN, PLUGIN.exists())
        for name in ("bun", "node", "python3", "java", "make", "sh"):
            print(name, shutil.which(name) or "未找到")
        source = cline_source()
        print("Web", source, "Hub 源码", (source / "apps/cline-hub/src/server.ts").exists(),
              "SDK", (source / "sdk/packages/core/dist/index.js").exists())
        return 0
    if args.mode == "web":
        cases = [c for c in cases if c.e2e]
    elif args.mode == "verify":
        cases = [c for c in cases if c.probe]
    elif args.mode == "direct":
        cases = [c for c in cases if c.steps]
    if args.only:
        for key in args.only:
            if not key or not any(c.id.startswith(key) for c in cases):
                parser.error(f"{args.mode} 无对应编号 {key}")
        cases = [c for c in cases if c.id.startswith(tuple(args.only))]
    policy = resolve_cases(cases)
    if args.mode == "catalog":
        dest = HERE / "reports" / ("测试用例.html" if not args.only else "选定用例.html")
        dest.parent.mkdir(exist_ok=True)
        write_catalog(cases, policy, dest)
        print("测试用例表", dest)
        return 0
    if args.mode == "plan":
        dest = HERE / "reports/policy-preview.yaml"
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.resolve() == template():
            parser.error("预览文件不能覆盖策略模板")
        dest.write_text(policy_text(prefix() / "zl-preview"))
        print("策略预览（运行时自动替换随机目录）", dest)
        for c in cases:
            print(c.id, c.target, c.op, c.expect, "原预期 " + c.original if c.original != c.expect else "")
        return 0
    outputs = []
    status = 0
    modes = ["direct", "web"] if args.mode == "all" else [args.mode]
    if args.report and args.mode == "all":
        parser.error("all 自动生成两份明细及一份汇总，请省略 --report")
    for mode in modes:
        batch = [c for c in cases if (c.e2e if mode == "web" else c.steps)]
        if not batch:
            continue
        out = args.report or HERE / "reports" / ("bench-" + mode + ".json")
        if out.suffix != ".json" or out.resolve() in {PLUGIN, template(), HERE / "cases.yaml"}:
            parser.error("请指定单独的 JSON 报告文件")
        out.parent.mkdir(parents=True, exist_ok=True)
        if mode == "verify":
            rows = []
            for c in batch:
                try:
                    verify(c)
                    rows.append(dict(id=c.id, result="ready"))
                except Exception as exc:
                    rows.append(dict(id=c.id, result="error", reason=str(exc)[:180]))
                print(rows[-1])
            report = dict(mode=mode, rows=rows)
        else:
            rows = list(web(batch)) if mode == "web" else collect(batch)
            by_id = {c.id: c for c in batch}
            for row in rows:
                c = by_id[row["id"]]
                row["input"] = inputs(c) if mode == "direct" else c.e2e
                row.update(group=c.probe or c.cat, op=c.op, target=c.target, original=c.original)
            groups = {k: rates([r for r in rows if r["group"] == k]) for k in sorted({r["group"] for r in rows})}
            report = dict(mode=mode, example="ZL_PLUGIN" not in os.environ, plugin=PLUGIN.name, plugin_sha256=hashlib.sha256(PLUGIN.read_bytes()).hexdigest(),
                          policy_sha256=hashlib.sha256(template().read_bytes()).hexdigest(),
                          cases_sha256=hashlib.sha256((HERE / "cases.yaml").read_bytes()).hexdigest(),
                          cases=len(batch), metrics=rates(rows), by_group=groups, rows=rows)
            outputs.append(report)
            display(report["metrics"])
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print("记录", out)
        if any(r["result"] in {"error", "unattempted"} for r in rows):
            status = 2
        elif any(r["result"] not in {"matched", "pass", "ready"} for r in rows):
            status = max(status, 1)
    if outputs:
        from harness.leader import write_report
        dest = HERE / "reports/评测汇总.html" if args.mode == "all" else out.with_suffix(".html")
        write_report(outputs, dest)
        print("请打开", dest)
    return status


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("评测未完成", type(exc).__name__, str(exc)[:300], file=sys.stderr)
        sys.exit(2)
