"""制作离线评测包，仅包含评测源代码、示例和纯 Python 依赖。"""
from importlib.metadata import distribution
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

base = Path(__file__).resolve().parent
out = base / "reports/cline-policy-evaluation.zip"
out.parent.mkdir(exist_ok=True)
files = ["README.md", "bench.py", "run.py", "run.sh", "cases.yaml", "adapter.example.ts",
         "policy.linux.yaml", "requirements.txt", "pack.py", "test_harness.py", "test_plugin_rules.py",
         "test_plugin.py", "test_web.py", "test_cli.py", "test_live.py", "conversation.py", "conversations.yaml"]
with ZipFile(out, "w", compression=ZIP_DEFLATED) as archive:
    for path in ([base / name for name in files] + sorted((base / "harness").glob("*.py"))
                 + sorted((base / "harness").glob("*.mjs")) + sorted((base / "fixtures").glob("*"))):
        if path.is_file():
            archive.write(path, "evaluation/" + str(path.relative_to(base)))
    for dist, module in [("PyYAML", "yaml"), ("websocket-client", "websocket")]:
        pkg = distribution(dist)
        for file in pkg.files:
            if file.parts[0] == module and len(file.parts) == 2 and file.suffix == ".py":
                archive.write(pkg.locate_file(file), "evaluation/offline/" + str(file))
            if file.name == "LICENSE":
                archive.write(pkg.locate_file(file), f"evaluation/offline/{dist}-{pkg.version}-LICENSE")
print(out, out.stat().st_size)
