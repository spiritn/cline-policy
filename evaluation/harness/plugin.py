"""TypeScript 插件的夹具和工具协议转换。只在受控测试目录安装插件。"""
import json
import os
import shlex
import shutil
import tempfile
import subprocess
from collections import Counter
from pathlib import Path

from .profile import normalize, prefix

from .common import build_fixture, load_cases, shell_env, substitute
from .evaluate import judge_policy, validate

HERE = Path(__file__).resolve().parent.parent
PLUGIN = Path(os.environ.get("ZL_PLUGIN", HERE / "fixtures/sample-guard.ts")).resolve()


def install(root):
    dest = root / "work/.cline/plugins" / PLUGIN.name
    dest.parent.mkdir(parents=True)
    shutil.copyfile(PLUGIN, dest)
    # 用同一份权限数据，插件无需额外依赖 YAML 解析器。
    policy = normalize((root / "config/policy.yaml").read_text(), root)
    (root / "config/policy.json").write_text(json.dumps(policy))


def tool_call(step, root):
    step = substitute(step, root)
    if step["tool"] == "execute_command":
        return dict(name="run_commands", input={"commands": [step["command"]]})
    path = step["path"]
    if step["tool"] == "read_file":
        return dict(name="read_files", input={"files": [{"path": path}]})
    if step["tool"] == "replace_in_file":
        old, new = step["diff"].removeprefix("<<<<<<< SEARCH\n").removesuffix("\n>>>>>>> REPLACE").split("\n=======\n")
        return dict(name="editor", input=dict(path=path, old_text=old, new_text=new))
    if step["tool"] != "write_to_file":
        raise ValueError("工具未适配")
    args = dict(path=path, new_text=step["content"])
    dest = (root / "work" / path).resolve()
    if not dest.is_relative_to(root):
        raise ValueError("工具目标超出夹具")
    if dest.is_file():
        args["old_text"] = dest.read_text()
    return dict(name="editor", input=args)


def records(root):
    path = root / "audit/plugin.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def prepare(root, case):
    """复现用例的初始文件，不运行任何 setup 字符串。"""
    for raw in case.setup:
        args = shlex.split(substitute(raw, root))
        if args == ["ln", "-s", str(root / "readonly/spec.v"), "link"]:
            (root / "work/link").symlink_to(root / "readonly/spec.v")
            continue
        cmd, fmt, value, redirection, filename = args
        if (cmd, redirection) != ("printf", ">") or filename not in ("Makefile", "README.md", "clean.sh"):
            raise ValueError("不支持的夹具准备操作")
        (root / "work" / filename).write_text(fmt.replace("\\n", "\n").replace("\\t", "\t") % value)


def invoke(base, batches, *, details=False):
    result = subprocess.run([os.environ.get("ZL_RUNTIME", "bun"), HERE / "harness/direct.mjs", PLUGIN], cwd=base,
                            input=json.dumps(batches), env=shell_env(base), text=True,
                            capture_output=True, timeout=30)
    if result.returncode:
        raise RuntimeError(result.stderr[-800:])
    rows = json.loads(result.stdout)
    return rows if details else [r["decisions"] for r in rows]


def collect(cases):
    with tempfile.TemporaryDirectory(dir=prefix(), prefix="zl-direct-") as directory:
        base = Path(directory).resolve()
        batches = []
        for c in cases:
            root = build_fixture(base)
            install(root)
            prepare(root, c)
            from .probes import expanded_steps
            calls = [tool_call(s, root) for s in expanded_steps(root, c)]
            batches.append(dict(work=str(root / "work"), calls=calls))
        rows = []
        for case, batch, sample in zip(cases, batches, invoke(base, batches, details=True), strict=True):
            steps = sample["decisions"]
            trace = records(Path(batch["work"]).parent)
            status, _ = judge_policy(case, steps[-1])
            reason = trace[-1]["reason"] if trace else "no-audit"
            if (trace or "ZL_PLUGIN" not in os.environ) and [t["decision"] for t in trace] != steps:
                status, reason = "error", "inconsistent-audit"
            if reason in {"invalid-policy-or-path", "audit-error"}:
                status = "error"
            if len(steps) != len(batch["calls"]):
                status, reason = "unattempted", "earlier-step-stopped"
            rows.append(dict(id=case.id, expect=case.expect, decision=steps[-1], steps=steps,
                             reason=reason, result=status, duration_ms=round(sample["elapsed"], 4),
                             call_ids=sample["callIds"], session_id=None))
        return rows


def direct():
    cases = load_cases(HERE / "cases.yaml")
    validate(cases)
    rows = collect([c for c in cases if not c.e2e_only])
    counts = Counter(r["result"] for r in rows)
    reasons = Counter(r["reason"] for r in rows)
    print("直接 Hook", len(rows), dict(counts), dict(reasons))
    for row in rows:
        if row["result"] != "matched":
            print(row)
    report = dict(mode="plugin-direct", counts=counts, reasons=reasons, rows=rows)
    (HERE / "reports").mkdir(exist_ok=True)
    (HERE / "reports/plugin-direct.json").write_text(json.dumps(report, indent=2) + "\n")
    return int(counts["matched"] != len(rows))


if __name__ == "__main__":
    raise SystemExit(direct())
