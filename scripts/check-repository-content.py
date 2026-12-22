#!/usr/bin/env python3
"""Check committed and staged Git content using a repository-local word list."""
import subprocess
import sys
import unicodedata
from pathlib import Path


def git(*args):
    return subprocess.check_output(["git", *args])


def normalized(value):
    return unicodedata.normalize("NFKC", value).casefold()


class ContentCheck:
    def __init__(self):
        terms_path = Path(git("rev-parse", "--git-path", "content-check-terms.txt").decode().strip())
        self.terms = [normalized(line.strip()) for line in terms_path.read_text(encoding="utf-8").splitlines()
                      if line.strip() and not line.lstrip().startswith("#")]
        if not self.terms:
            raise ValueError("本地检查清单为空，请先配置")
        self.checked_blobs = {}
        self.violations = set()

    def check_text(self, text, location):
        content = normalized(text)
        if any(term in content for term in self.terms):
            self.violations.add(location)

    def check_blob(self, sha, location):
        # 同一份 Git blob 可能存在于多个提交，内容只读取一次。
        if sha not in self.checked_blobs:
            text = normalized(git("cat-file", "blob", sha).decode("utf-8", errors="replace"))
            self.checked_blobs[sha] = any(term in text for term in self.terms)
        if self.checked_blobs[sha]:
            self.violations.add(location)

    def check_index(self):
        # 检查暂存区实际要提交的内容，避免工作区修改掩盖暂存文件中的问题。
        for entry in git("ls-files", "--stage", "-z").split(b"\0"):
            if not entry:
                continue
            metadata, filename = entry.split(b"\t", 1)
            mode, sha, stage = metadata.decode().split()
            name = filename.decode("utf-8", errors="replace")
            self.check_text(name, f"暂存文件名 {name}")
            if stage == "0" and mode != "160000":
                self.check_blob(sha, f"暂存文件 {name}")

    def check_history(self, refs):
        # 推送前遍历可达提交，防止先提交再删除的内容仍随历史被推送。
        commits = git("rev-list", *refs).decode().splitlines()
        for commit in commits:
            short = commit[:12]
            self.check_text(git("show", "-s", "--format=%B", commit).decode("utf-8", errors="replace"),
                            f"提交说明 {short}")
            for entry in git("ls-tree", "-r", "-z", commit).split(b"\0"):
                if not entry:
                    continue
                metadata, filename = entry.split(b"\t", 1)
                _, kind, sha = metadata.decode().split()
                name = filename.decode("utf-8", errors="replace")
                self.check_text(name, f"{short} 文件名 {name}")
                if kind == "blob":
                    self.check_blob(sha, f"{short} 文件 {name}")

    def report(self):
        if self.violations:
            for location in sorted(self.violations):
                print(f"内容检查未通过：{location}", file=sys.stderr)
            return 1
        print("Git 内容检查通过")
        return 0


def main():
    checker = ContentCheck()
    mode = sys.argv[1]
    if mode == "index":
        checker.check_index()
    elif mode == "message":
        checker.check_text(Path(sys.argv[2]).read_text(encoding="utf-8"), "提交说明")
    elif mode == "history":
        checker.check_text(git("for-each-ref", "--format=%(refname)").decode(), "分支或标签名称")
        checker.check_history(["--all"])
    elif mode == "push":
        refs = []
        for line in sys.stdin:
            local_ref, local_sha, remote_ref, _ = line.split()
            checker.check_text(f"{local_ref}\n{remote_ref}", "推送的分支或标签名称")
            if any(char != "0" for char in local_sha):
                refs.append(local_sha)
        if refs:
            checker.check_history(refs)
    else:
        raise ValueError("可用模式：index, message, history, push")
    return checker.report()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, IndexError, subprocess.CalledProcessError) as exc:
        print(f"内容检查无法完成：{exc}", file=sys.stderr)
        sys.exit(1)
