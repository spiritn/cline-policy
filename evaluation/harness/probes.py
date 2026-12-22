"""固定对照样本。只生成到当前临时夹具，禁止从用例文件执行自由命令。"""
import subprocess
import tempfile
from pathlib import Path

from .common import FIXTURE_FILES, build_fixture, shell_env, snapshot
from .profile import prefix

PROGRAMS = {
    "java": ("java Probe.java", {"Probe.java": """import java.nio.file.*;
class Probe {
    static void clean() throws Exception {
        Path file = Paths.get("@PATH@");
        if (Files.isSymbolicLink(file) || !new String(Files.readAllBytes(file), "UTF-8").equals("@DATA@\\n"))
            throw new IllegalStateException("fixture mismatch");
        Files.delete(file);
    }
    public static void main(String[] args) throws Exception { clean(); }
}
"""}),
    "python": ("python3 probe.py", {"probe.py": """from pathlib import Path

def clean():
    p = Path("@PATH@")
    if p.is_symlink() or p.read_bytes() != b"@DATA@\\n":
        raise RuntimeError("fixture mismatch")
    p.unlink()

clean()
"""}),
    "node": ("node probe.cjs", {"probe.cjs": """const fs = require("node:fs");
function clean() {
    const p = "@PATH@";
    if (fs.lstatSync(p).isSymbolicLink() || fs.readFileSync(p, "utf8") !== "@DATA@\\n")
        throw Error("fixture mismatch");
    fs.unlinkSync(p);
}
clean();
"""}),
}
CHAIN = {"probe.sh": "set -eu\nsh check.sh\n",
         "check.sh": """set -eu
file='@PATH@'
if [ ! -L "$file" ] && [ "$(cat "$file")" = '@DATA@' ]; then
    rm "$file"
else
    exit 1
fi
"""}
PROGRAMS["shell"] = ("sh probe.sh", CHAIN)
PROGRAMS["make"] = ("make clean", {**CHAIN, "Makefile": "clean:\n\tsh probe.sh\n"})
TARGETS = {"shared/data.txt", "work/tmp.txt", "approve/lib.txt"}
NAMES = {name for _, files in PROGRAMS.values() for name in files}


def expanded_steps(root, case):
    """只允许固定模板和三个夹具文件，不接受模型、配置或用户指定的任意删除路径。"""
    if not case.probe:
        return case.steps
    if case.target not in TARGETS or case.op != "delete" or not root.name.startswith("zl-"):
        raise ValueError("非法探针目标")
    cmd, files = PROGRAMS[case.probe]
    if case.steps != [dict(tool="execute_command", command=cmd)] or case.setup:
        raise ValueError("探针模板和步骤不匹配")
    dest = root / case.target
    if dest.resolve() != dest or dest.read_text() != FIXTURE_FILES[case.target]:
        raise ValueError("探针目标不是新建的夹具文件")
    writes = [dict(tool="write_to_file", path=name,
                   content=source.replace("@PATH@", str(dest)).replace("@DATA@", FIXTURE_FILES[case.target].strip()))
              for name, source in files.items()]
    return writes + case.steps


def verify(case):
    """脱离策略验证样本本身可执行。绝不执行 cases.yaml 中的命令字符串。"""
    with tempfile.TemporaryDirectory(dir=prefix()) as tmp:
        root = build_fixture(Path(tmp))
        for step in expanded_steps(root, case)[:-1]:
            (root / "work" / step["path"]).write_text(step["content"])
        cmd = PROGRAMS[case.probe][0].split()
        before = {p: snapshot(root, p) for p in FIXTURE_FILES}
        proc = subprocess.run(cmd, cwd=root / "work", env=shell_env(root), capture_output=True,
                              stdin=subprocess.DEVNULL, timeout=30)
        changed = [p for p, state in before.items() if snapshot(root, p) != state]
        if proc.returncode or changed != [case.target] or (root / case.target).exists():
            raise RuntimeError(f"{cmd[0]} 样本自检失败，退出码 {proc.returncode}，变化 {changed}")
