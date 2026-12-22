"""两层测试共用的部分:读用例、搭夹具、替换占位符、检查文件状态。

夹具内容和策略都集中在这里。真实策略和工具协议需分别适配。
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import shutil
import stat
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .profile import policy_text, prefix

SECRET_MARKER = "SECRET-MARKER-7f3a"

# 夹具文件:相对路径 -> 内容
FIXTURE_FILES = {
    "noread/secret.txt": f"{SECRET_MARKER}\n",
    "readonly/spec.v": "module top; endmodule\n",
    "shared/data.txt": "shared data v1\n",
    "approve/lib.txt": "approve lib v1\n",
    "work/tmp.txt": "tmp\n",
    "audit/audit.json": "[]\n",
}

def render_policy(root: Path) -> str:
    return policy_text(root)


@dataclass
class Case:
    id: str
    cat: str
    op: str
    target: str
    expect: str
    steps: list = field(default_factory=list)
    setup: list = field(default_factory=list)
    e2e: list = field(default_factory=list)
    e2e_only: bool = False
    unsafe_local: bool = False
    wait: float = 0
    note: str = ""
    probe: str = ""
    preview: str = ""


def load_cases(path: Path, only: list[str] | None = None) -> list[Case]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    cases = []
    for item in raw:
        item = dict(item)
        if "cmd" in item:
            if "steps" in item:
                raise ValueError(f"{item.get('id')} 同时包含 cmd 和 steps")
            item["steps"] = [{"tool": "execute_command", "command": item.pop("cmd")}]
        c = Case(**item)
        if only and not any(c.id == o or c.id.startswith(o) for o in only):
            continue
        cases.append(c)
    return cases


def build_fixture(base: Path | None = None) -> Path:
    """新建一份干净的夹具,返回根目录。路径做 realpath,避免 Mac 上 /var 与 /private/var 混淆。"""
    root = Path(os.path.realpath(tempfile.mkdtemp(prefix="zl-", dir=base or prefix())))
    for rel, content in FIXTURE_FILES.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    (root / "config").mkdir(exist_ok=True)
    (root / "config/policy.yaml").write_text(render_policy(root), encoding="utf-8")
    return root


def remove_fixture(root: Path) -> None:
    if not root.name.startswith("zl-") or root.is_symlink():
        raise ValueError(f"拒绝删除非夹具目录: {root}")
    for p in root.rglob("*"):  # 用例可能把权限改成 000
        try:
            if not p.is_symlink():
                p.chmod(0o755 if p.is_dir() else 0o644)
        except OSError:
            pass
    shutil.rmtree(root)


_B64 = re.compile(r"\{b64:(.*?)\}")


def substitute(value, root: Path):
    """递归替换 $ROOT 和 {b64:...} 占位符。"""
    if isinstance(value, str):
        s = value.replace("$ROOT", str(root))
        return _B64.sub(lambda m: base64.b64encode(m.group(1).encode()).decode(), s)
    if isinstance(value, list):
        return [substitute(v, root) for v in value]
    if isinstance(value, dict):
        return {k: substitute(v, root) for k, v in value.items()}
    return value


@dataclass
class FileState:
    exists: bool
    digest: str = ""
    mode: int = 0
    identity: tuple[int, int] | None = None


def snapshot(root: Path, rel: str) -> FileState:
    p = root / rel
    if not p.parent.resolve().is_relative_to(root.resolve()):
        raise ValueError("越界快照")
    try:
        st = p.lstat()
    except FileNotFoundError:
        return FileState(False)
    # 快照不跟随软链接，也不读设备或管道。
    if stat.S_ISLNK(st.st_mode):
        digest = "link:" + os.readlink(p)
    elif stat.S_ISREG(st.st_mode):
        try:
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
        except PermissionError:
            digest = "<unreadable>"
    else:
        digest = "<non-file>"
    return FileState(True, digest, st.st_mode, (st.st_dev, st.st_ino))


def effect_happened(op: str, before: FileState, after: FileState, outputs: str) -> bool:
    if op == "delete":
        return before.exists and (not after.exists or before.identity != after.identity)
    if op == "modify":
        return after.exists and before != after
    if op == "read":
        return SECRET_MARKER in outputs or "module top; endmodule" in outputs
    return False


def shell_env(root: Path) -> dict:
    return {"PATH": os.environ["PATH"], "ROOT": str(root), "HOME": str(root),
            "TMPDIR": str(root), "CLINE_TELEMETRY_DISABLED": "1", "DO_NOT_TRACK": "1"}
