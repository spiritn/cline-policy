"""Offline checks for an authorized review job. Never imports candidate code."""
import argparse
import hashlib
import io
import itertools
import json
import os
import posixpath
import re
import stat
import tokenize
import unicodedata
from pathlib import Path
from urllib.parse import unquote

try:
    import yaml
except ImportError:
    yaml = None

VERSION = "v0.5"
LIMIT = 1024 * 1024
MAX_FILES = 500
GROUP_SIZE = {f"Q{n}": 3 if n in (2, 7) else 2 for n in range(1, 10)}
GROUP_MIN = {g: 11 if size == 3 else 7 for g, size in GROUP_SIZE.items()}
CHECKS = [f"{g}{i}" for g, size in GROUP_SIZE.items() for i in range(1, size + 1)]
GATES = ["G1", "G2", "G3", "G4"]
POLICY_CHECKS = ("P1", "P2", "P3")
SECRETS = {
    "PRIVATE_KEY": re.compile(r"-----BEGIN (?:[A-Z0-9 ]{1,40} )?PRIVATE KEY-----"),
    "TOKEN_PATTERN": re.compile(r"(?<!\w)(?:gh[pousr]_[\w-]{20,}|github_pat_[\w-]{20,}|sk-[\w-]{20,}|AKIA[A-Z0-9]{16}|xox[baprs]-[\w-]{12,})"),
    "LITERAL": re.compile(r"""(?i)(?:\b|_)(?:api[_-]?key|access[_-]?key|(?:client[_-]?)?secret|(?:access[_-]?)?token|password|passwd|pwd)["']?\s*[:=]\s*["']?([^\s"'$`{}<>()#,;]{6,})"""),
    "BEARER": re.compile(r"(?i)\bbearer[ \t]+[A-Za-z0-9_./+=-]{12,}"),
    "URI_AUTH": re.compile(r"\b[a-zA-Z]{2,14}://[^/:\s@]{1,100}:[^/\s@]{3,200}@"),
}
CONTROL = re.compile(r"[\u200b\u202a-\u202e\u2066-\u2069]")
ARCHIVES = (".zip", ".tar", ".gz", ".7z", ".rar", ".jar", ".pdf", ".xlsx", ".docx", ".tgz")


def safe_yaml(text):
    """Reject ambiguous mappings and aliases without rendering source in errors."""
    class Unique(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            names = set()
            for key, _ in node.value:
                if key.tag != "tag:yaml.org,2002:str" or key.value in names:
                    raise ValueError
                names.add(key.value)
            return super().construct_mapping(node, deep=deep)
    for token in yaml.scan(text, Loader=Unique):
        if isinstance(token, (yaml.tokens.AliasToken, yaml.tokens.AnchorToken, yaml.tokens.TagToken)):
            raise NotImplementedError
    return yaml.load(text, Loader=Unique)


def js_size(value):
    # Public Cline's Agent Plugin parser checks JS String.length after trim.
    return len(value.strip().encode("utf-16-le", errors="surrogatepass")) // 2


def inspect_entry(text, dirname, metrics, add):
    lines = text.split("\n")
    if not lines or lines[0] != "---" or "---" not in lines[1:]:
        add("block", "FRONTMATTER")
        return
    end = lines.index("---", 1)
    header = "\n".join(lines[1:end])
    body = "\n".join(lines[end + 1:]).strip()
    metrics["body_lines"] = len(body.splitlines())
    if not body:
        add("block", "EMPTY_BODY")
    elif metrics["body_lines"] >= 500:
        add("note", "LONG_BODY")
    if not yaml or len(header) > 32768:
        add("pending", "YAML_UNCHECKED")
        return
    try:
        doc = safe_yaml(header)
    except (NotImplementedError, RecursionError):
        add("pending", "YAML_UNSUPPORTED")
        return
    except (ValueError, TypeError, yaml.YAMLError, OverflowError):
        add("block", "INVALID_YAML")
        return
    if not isinstance(doc, dict):
        add("block", "INVALID_HEADER")
        return
    name, desc = doc.get("name"), doc.get("description")
    normalized = unicodedata.normalize("NFKC", name) if isinstance(name, str) else ""
    if (not normalized or js_size(name) > 64 or js_size(normalized) > 64
            or normalized != unicodedata.normalize("NFKC", dirname)
            or any(not piece.isalnum() for piece in normalized.split("-"))
            or normalized.lower() != normalized):
        add("block", "NAME")
    elif not name.isascii():
        add("note", "CHECK_HOST_NAME")
    if not isinstance(desc, str) or not 1 <= js_size(desc) <= 1024:
        add("block", "DESCRIPTION")
    if isinstance(desc, str):
        metrics["description_chars"] = len(desc)
        metrics["description_utf16_units"] = js_size(desc)
        if 200 < len(desc.strip()) and js_size(desc) <= 1024:
            add("note", "CHECK_CONCISION")
    if "compatibility" in doc:
        s = doc["compatibility"]
        if not isinstance(s, str) or not 1 <= js_size(s) <= 500:
            add("block", "COMPATIBILITY")
    known = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
    if doc.keys() - known:
        add("note", "CHECK_PLUGIN_EXTRA_FIELDS")
    meta = doc.get("metadata", {})
    if (not isinstance(meta, dict) or any(not isinstance(v, str) for v in meta.values())
            or any(not isinstance(doc.get(k, ""), str) for k in ("license", "allowed-tools"))):
        add("note", "CHECK_PLUGIN_FIELD_TYPES")


SUFFIXES = {
    ".py": "python", ".pyw": "python", ".js": "node", ".mjs": "node",
    ".cjs": "node", ".sh": "shell", ".bash": "shell",
}
FENCES = {"py": "python", "python": "python", "python3": "python",
          "javascript": "node", "js": "node", "node": "node",
          "sh": "shell", "shell": "shell", "bash": "shell"}
OTHER_SCRIPT = {".ts", ".mts", ".tsx", ".rb", ".pl", ".ps1", ".bat", ".cmd",
                ".zsh", ".fish", ".lua", ".tcl", ".php", ".java", ".ksh"}
PY_NAMES = {
    "subprocess": "PY_CHILD", "os.system": "PY_CHILD", "os.popen": "PY_CHILD",
    "asyncio.create_subprocess_shell": "PY_CHILD", "asyncio.create_subprocess_exec": "PY_CHILD",
    "eval": "DYNAMIC_CODE", "exec": "DYNAMIC_CODE", "compile": "DYNAMIC_CODE",
    "smtplib": "NETWORK", "socket": "NETWORK", "requests": "NETWORK",
    "urllib.request": "NETWORK", "http.client": "NETWORK", "httpx": "NETWORK",
    "os.rename": "MOVE_DELETE", "os.replace": "MOVE_DELETE", "os.remove": "MOVE_DELETE",
    "os.unlink": "MOVE_DELETE", "shutil.move": "MOVE_DELETE", "shutil.rmtree": "MOVE_DELETE",
}
LINE_RULES = {
    "node": {
        "NODE_CHILD": re.compile(r"\b(?:child_process|execFileSync|execFile|spawnSync|execSync)\b"),
        "DYNAMIC_CODE": re.compile(r"\b(?:eval\s*\(|new\s+Function\s*\()"),
        "MOVE_DELETE": re.compile(r"\.(?:rename|unlink|rm|rmdir)(?:Sync)?\s*\("),
        "NETWORK": re.compile(r"\b(?:fetch\s*\(|axios\b|https?\.request\s*\()"),
    },
    "shell": {
        "SHELL_REPARSE": re.compile(r"(?:^|[\s;|&])(?:eval\b|(?:ba|da|z|k)?sh\s+-\w*c\b)"),
        "SHELL_SUBSTITUTION": re.compile(r"\$[(](?![(])|`"),
        "SHELL_PROGRAM": re.compile(r'(?:^|[;|&])\s*"?\$(?:[A-Za-z_0-9@*]|\{)'),
        "SHELL_LOAD": re.compile(r"(?:^|[\s;|&])(?:source|\.|xargs|exec)\s+"),
        "MOVE_DELETE": re.compile(r"(?:^|[\s;|&/])(?:mv|rm|rmdir|unlink)\s+"),
        "NETWORK": re.compile(r"(?:^|[\s;|&/])(?:curl|wget|ssh|scp|sftp)\s+"),
    },
}


def python_signals(text):
    # Tokenization avoids treating documentation strings and comments as calls.
    prev, before = "", ""
    try:
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type == tokenize.NAME:
                key = before + "." + token.string if prev == "." else token.string
                code = PY_NAMES.get(key)
                if before == "urllib" and prev == "import" and key == "request":
                    code = "NETWORK"
                if key.startswith(("os.spawn", "os.exec", "os.fork", "os.posix_spawn")):
                    code = "PY_CHILD"
                if code:
                    yield code, token.start[0]
            if token.type not in (tokenize.NL, tokenize.COMMENT):
                before, prev = prev, token.string
    except (IndentationError, SyntaxError, tokenize.TokenError):
        yield "REVIEW_PARSE", 1


def code_signals(lang, text):
    if lang == "python":
        yield from python_signals(text)
        return
    for n, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("#" if lang == "shell" else "//"):
            continue
        for code, regex in LINE_RULES[lang].items():
            if regex.search(line):
                yield code, n


def policy_signals(path, text, executable):
    """Hints only. Do not import, evaluate, expand or run candidate material."""
    suffix = path.suffix.lower()
    lang = SUFFIXES.get(suffix)
    if text.startswith("#!"):
        head = text.split("\n", 1)[0][2:].strip().split()
        if head and head[0].split("/")[-1] == "env":
            head = head[1:]
        interpreter = head[0].split("/")[-1] if head else ""
        actual = FENCES.get(interpreter)
        if not actual or (lang and actual != lang):
            yield "CHECK_INTERPRETER", 1
        lang = actual or lang
    if lang:
        yield from code_signals(lang, text)
    elif suffix in (".md", ".markdown"):
        fence = None
        body = []
        for n, line in enumerate(text.splitlines(), 1):
            if fence:
                if line.strip() == fence:
                    if lang:
                        for code, index in code_signals(lang, "\n".join(body)):
                            yield code, start + index
                    fence = None
                    body = []
                else:
                    body.append(line)
            elif line.lstrip().startswith(("```", "~~~")):
                fence, start = line.lstrip()[:3], n
                label = line.lstrip()[3:].strip().split()
                lang = FENCES.get(label[0].lower()) if label else None
                if not lang:
                    yield "CHECK_FENCE", n
        if fence:
            yield "REVIEW_PARSE", start
    elif not text.startswith("#!") and (suffix in OTHER_SCRIPT or executable):
        yield "CHECK_INTERPRETER", 1


def inspect_links(entry, files, emit):
    """Check common relative Markdown links using only the in-memory inventory."""
    fence = None
    for number, line in enumerate(entry.splitlines(), 1):
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            if fence is None:
                fence = stripped[:3]
            elif stripped.startswith(fence):
                fence = None
            continue
        if fence or "](" not in line:
            continue
        for link in re.finditer(r"\]\([ \t]{0,8}(<[^>\n]{1,2048}>|[^()\s]{1,2048})(?:[ \t][^)\n]{0,512})?\)", line):
            raw = link.group(1).strip("<>").split("#", 1)[0].split("?", 1)[0]
            if not raw or re.match(r"^(?:https?|mailto):", raw, re.I):
                continue
            name = posixpath.normpath(unquote(raw).replace("\\", "/"))
            if (name in (".", "..") or name.startswith(("/", "../", "~")) or
                    re.match(r"^[a-zA-Z][-+.a-zA-Z0-9]*:", name)):
                emit("note", "CHECK_EXTERNAL_REFERENCE", "SKILL.md", number)
            elif name not in files:
                emit("note", "CHECK_MISSING_REFERENCE", "SKILL.md", number)


def scan(root, policy_id=None, scope=None):
    if scope is None:
        scope = "policy" if policy_id is not None else "general"
    if scope not in ("general", "policy") or (scope == "general" and policy_id is not None):
        raise ValueError
    if policy_id is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}", policy_id):
        raise ValueError
    if any(p.is_symlink() for p in (root, *root.parents)) or not root.is_dir():
        raise ValueError
    manifest = hashlib.sha256()
    manifest.update(os.fsencode(root.name) + b"\0")
    findings, metrics = [], {"texts": 0, "entries": 0}
    total, truncated, saw_entry, critical_count = 0, False, False, 0
    hints, files, entry_text = {}, set(), ""

    def emit(level, code, loc=".", line=None):
        nonlocal truncated, critical_count
        # Repeated command patterns are review hints, not individual failures.
        # They must never exhaust the budget for secrets and incomplete reads.
        if level in ("note", "policy"):
            key = (loc, code)
            if key in hints:
                hints[key]["count"] = hints[key].get("count", 1) + 1
                return
            if len(hints) >= 200:
                metrics["omitted_hints"] = metrics.get("omitted_hints", 0) + 1
                return
            row = {"level": level, "code": code, "file": loc}
            if line:
                row["line"] = line
            hints[key] = row
            findings.append(row)
            return
        if critical_count >= 200:
            if not truncated:
                findings.append({"level": "pending", "code": "FINDINGS_LIMIT", "file": "."})
                truncated = True
            return
        critical_count += 1
        row = {"level": level, "code": code, "file": loc}
        if line:
            row["line"] = line
        if level == "alert":
            row["id"] = "R%03d" % (len(findings) + 1)
        findings.append(row)

    def walk(folder, depth):
        nonlocal total, saw_entry, entry_text
        if depth > 12:
            emit("pending", "DEPTH_LIMIT")
            return
        room = MAX_FILES - metrics["entries"]
        try:
            with os.scandir(folder) as stream:
                entries = sorted(itertools.islice(stream, room + 1), key=lambda e: e.name)
        except OSError:
            emit("pending", "UNREADABLE_DIRECTORY")
            return
        for entry in entries:
            if metrics["entries"] >= MAX_FILES:
                emit("pending", "FILE_LIMIT")
                return
            metrics["entries"] += 1
            p = Path(entry.path)
            rel = p.relative_to(root).as_posix()
            if rel == "SKILL.md":
                saw_entry = True
            # File numbers prevent untrusted filenames or sensitive paths entering logs.
            loc = "SKILL.md" if rel == "SKILL.md" else "F%03d" % metrics["entries"]
            manifest.update(os.fsencode(rel) + b"\0")
            try:
                st = entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(st.st_mode):
                    files.add(rel)
                    manifest.update(b"d")
                    walk(p, depth + 1)
                    continue
                if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                    emit("pending", "LINK_OR_SPECIAL", loc)
                    continue
                if st.st_size > LIMIT or total + st.st_size > 16 * LIMIT:
                    emit("pending", "SIZE_LIMIT", loc)
                    continue
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                fd = os.open(p, flags)
                with os.fdopen(fd, "rb") as f:
                    if not os.path.samestat(st, os.fstat(fd)):
                        emit("pending", "UNSTABLE", loc)
                        continue
                    data = f.read(LIMIT + 1)
                if len(data) != st.st_size:
                    emit("pending", "UNSTABLE", loc)
                    continue
            except OSError:
                emit("pending", "UNREADABLE_FILE", loc)
                continue
            total += len(data)
            manifest.update(b"f" + bytes([st.st_mode & 0o111]) + hashlib.sha256(data).digest())
            try:
                text = data.decode("utf-8-sig").replace("\r\n", "\n")
            except UnicodeDecodeError:
                emit("pending", "NON_UTF8", loc)
                continue
            if "\0" in text or rel.lower().endswith(ARCHIVES):
                emit("pending", "NON_TEXT", loc)
                continue
            metrics["texts"] += 1
            files.add(rel)
            if rel == "SKILL.md":
                entry_text = text
                inspect_entry(text, root.name, metrics, lambda level, code: emit(level, code, loc))
            if not truncated:
                seen = set()
                for code, line in policy_signals(p, text, st.st_mode & 0o111):
                    if (code, line) not in seen:
                        seen.add((code, line))
                        emit("note" if code in ("NETWORK", "CHECK_FENCE") else "policy",
                             code, loc, line)
                    if truncated:
                        break
            for number, line in enumerate(text.splitlines(), 1):
                if truncated:
                    break
                for code, pattern in SECRETS.items():
                    if pattern.search(line):
                        emit("alert", code, loc, number)
                if CONTROL.search(line):
                    emit("alert", "HIDDEN_CONTROL", loc, number)

    walk(root, 0)
    inspect_links(entry_text, files, emit)
    if not any(x["level"] in ("block", "pending") for x in findings):
        if not saw_entry:
            emit("block", "ENTRY_MISSING", "SKILL.md")
        elif "body_lines" not in metrics:
            emit("block", "ENTRY_INVALID", "SKILL.md")
    return dict(version=VERSION, digest=manifest.hexdigest(), policy_id=policy_id,
                scope=scope, metrics=metrics, findings=findings, dry_run=None)


def compare_case(case):
    expected, actual = case["expected"], case["actual"]
    if actual == "unknown":
        return "待核验"
    if actual == expected or (expected == "allow_or_ask" and actual in ("allow", "ask")):
        return {"allow": "符合预期", "ask": "按预期需审批", "deny": "按预期阻断"}[actual]
    if actual == "deny" or (expected == "allow" and actual == "ask"):
        return "可选功能受限" if case["optional"] else "正常流程受阻"
    # An unexpectedly permissive decision needs investigation, not a
    # declaration of a confirmed incident or an automatic pass.
    return "权限偏宽待复核"


def attach_run(report, run):
    if (report["scope"] != "policy" or not report["policy_id"] or
            not isinstance(run, dict) or set(run) != {"schema", "digest", "policy_id", "cases"} or
            run["schema"] != "policy-dry-run/v1" or run["digest"] != report["digest"] or
            run["policy_id"] != report["policy_id"] or not isinstance(run["cases"], list)
            or not 1 <= len(run["cases"]) <= 500):
        raise ValueError
    rows = {}
    for c in run["cases"]:
        if (not isinstance(c, dict) or set(c) != {"id", "expected", "actual", "optional", "rule"}
                or not isinstance(c["id"], str) or not re.fullmatch("C[0-9]{1,6}", c["id"])
                or c["id"] in rows or type(c["optional"]) is not bool
                or c["expected"] not in ("allow", "ask", "allow_or_ask", "deny")
                or (c["optional"] and c["expected"] not in ("allow", "allow_or_ask"))
                or c["actual"] not in ("allow", "ask", "deny", "unknown")
                or (c["rule"] is not None and not re.fullmatch("R[0-9]{1,6}", c["rule"]))):
            raise ValueError
        rows[c["id"]] = {**c, "result": compare_case(c)}
    report["dry_run"] = list(rows.values())


def compatibility_status(report, review):
    if report["scope"] == "general":
        return "未启用"
    rows = report["dry_run"] or []
    status = {c["result"] for c in rows}
    evidence = [v[0] for v in review["policy"].values()] if review else [None]
    if False in evidence or "正常流程受阻" in status:
        return "不兼容"
    if (not report["policy_id"] or None in evidence or
            not any(c["expected"] != "deny" and not c["optional"] for c in rows) or
            not any(c["expected"] == "deny" for c in rows) or
            status.intersection({"待核验", "权限偏宽待复核"})):
        return "待核验"
    return "兼容"


def form(report):
    data = {k: report[k] for k in ("version", "digest", "scope", "policy_id", "dry_run")}
    policy = POLICY_CHECKS if report["scope"] == "policy" else ()
    for group, names in (("checks", CHECKS), ("gates", GATES),
                         ("policy", policy),
                         ("alerts", [x["id"] for x in report["findings"] if x["level"] == "alert"])):
        data[group] = {name: [None, ""] for name in names}
    return data


def unique_pairs(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError
    return dict(pairs)


def decide(report, review=None):
    template = form(report)
    flags = {x["level"] for x in report["findings"]}
    failed = "block" in flags
    pending = "pending" in flags
    if review is None:
        report["G5"] = compatibility_status(report, None)
        report["decision"] = ("拒绝" if failed else "退回修改" if
                              report["G5"] == "不兼容" else "待核验")
        return
    if (not isinstance(review, dict) or review.keys() != template.keys()
            or any(review[k] != template[k] for k in ("version", "digest", "scope", "policy_id", "dry_run"))):
        raise ValueError
    points = {g: [0, 0] for g in GROUP_SIZE}
    for group in ("checks", "gates", "alerts", "policy"):
        rows = review[group]
        if not isinstance(rows, dict) or rows.keys() != template[group].keys():
            raise ValueError
        for key, pair in rows.items():
            if not isinstance(pair, list) or len(pair) != 2:
                raise ValueError
            value, evidence = pair
            if not isinstance(evidence, str) or not evidence.strip():
                raise ValueError
            if value is None:
                pending = True
            if group == "checks":
                if value is not None and (type(value) is not int or value not in (0, 2, 4, 5)):
                    raise ValueError
                # A location alone is not a reason. The reviewer still verifies truth.
                location, _, fact = evidence.replace("｜", "|").partition("|")
                if not location.strip() or not fact.strip():
                    raise ValueError
                bucket = points[key[:-1]]
                bucket[0] += value or 0
                bucket[1] += 5 if value is None else value
            elif value is False and group != "policy":
                failed = True
            elif value is not None and type(value) is not bool:
                raise ValueError
    low, high = [sum(v) for v in zip(*points.values())]
    below = [g for g, bounds in points.items() if bounds[1] < GROUP_MIN[g]]
    unknown = [k for k, pair in review["checks"].items() if pair[0] is None]
    report.update(groups=points, score=[low, high], below_minimum=below,
                  unknown_checks=unknown, assessed=len(CHECKS) - len(unknown))
    report["G5"] = compatibility_status(report, review)
    pending |= report["G5"] == "待核验"
    if failed:
        report["decision"] = "拒绝"
    elif report["G5"] == "不兼容" or high < 90 or below:
        report["decision"] = "退回修改"
    elif pending:
        report["decision"] = "待核验"
    else:
        report["decision"] = "建议通过" if report["scope"] == "policy" else "通用评审通过"


def review_skill(directory, *, scope=None, policy_id=None, dry_run=None, review=None):
    """Host API. Read a trusted immutable copy, never import the candidate.

    Only trusted reviewers supply dry_run and review. No terminal or output
    files are needed. Use form(report) for the optional evidence structure.
    """
    root = Path(directory)
    if not root.is_absolute() or ".." in root.parts:
        raise ValueError("Use an absolute physical path")
    report = scan(root, policy_id, scope)
    if dry_run is not None:
        attach_run(report, dry_run)
    decide(report, review)
    return report


def external_record(path, root):
    p = path.resolve(strict=True)
    if root.resolve() in p.parents or not p.is_file() or p.stat().st_size > LIMIT:
        raise ValueError
    value = json.loads(p.read_text(encoding="utf-8"), object_pairs_hook=unique_pairs)
    if not isinstance(value, dict):
        raise ValueError
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--scope", choices=("general", "policy"))
    parser.add_argument("--policy-id", help="Non-sensitive revision of the effective policy and parser")
    parser.add_argument("--dry-run-report", type=Path, help="Trusted decision-only JSON outside the package")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--form", action="store_true")
    mode.add_argument("--review", type=Path)
    args = parser.parse_args()
    try:
        root = args.directory.absolute()
        run = external_record(args.dry_run_report, root) if args.dry_run_report is not None else None
        review = external_record(args.review, root) if args.review is not None else None
        report = review_skill(root, policy_id=args.policy_id, scope=args.scope,
                              dry_run=run, review=review)
        print(json.dumps(form(report) if args.form else report, ensure_ascii=False, indent=2))
        return 0 if args.form or report["decision"] in ("建议通过", "通用评审通过") else 1
    except (OSError, ValueError, TypeError, RecursionError, AttributeError):
        print('{"decision":"待核验","error":"请检查目录、平台、包指纹和复核记录格式"}')
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
