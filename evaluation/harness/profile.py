"""测试路径和参考策略。接入时只需在一处做字段映射。"""
import os
import re
from pathlib import Path

import yaml

DEFAULT = Path(__file__).resolve().parents[1] / "fixtures/policy.example.yaml"


def cline_source():
    """SDK/Hub 使用独立源码目录，默认查找仓库的平级 cline-src。"""
    return Path(os.environ.get("CLINE_SRC", Path(__file__).resolve().parents[3] / "cline-src")).expanduser().resolve()


def prefix():
    base = Path(os.environ.get("ZL_PREFIX", "/tmp")).expanduser()
    if not base.is_absolute() or not base.is_dir():
        raise ValueError("ZL_PREFIX 请填写已有的绝对路径，程序会在其中新建独立目录")
    base = base.resolve()
    if base == Path("/") or not re.fullmatch(r"[\w./-]+", str(base)):
        raise ValueError("测试前缀不能为根目录，当前固定命令仅支持字母、数字、中文、点、下划线和横线")
    return base


def template():
    return Path(os.environ.get("ZL_POLICY", DEFAULT)).resolve()


def policy_text(root):
    raw = template().read_text(encoding="utf-8")
    if "$ROOT/" not in raw:
        raise ValueError("请使用专用测试模板，路径必须以 $ROOT/ 开头")
    return raw.replace("$ROOT", str(root))


def normalize(source, root):
    """保留原文件另供实际环境接入，内部仅取评测需要的字段。"""
    data = yaml.safe_load(source)
    levels = {"none": "none", "read": "read", "write": "write", "delete": "delete",
              "不可读": "none", "可读": "read", "可写": "write", "可删": "delete"}
    rules = []
    for i, rule in enumerate(data["rules"]):
        paths = rule.get("paths", rule.get("path"))
        if isinstance(paths, str):
            paths = [paths]
        level = rule.get("level", rule.get("levels"))
        approval = rule.get("requireApproval", False)
        if (not isinstance(paths, list) or not paths or level not in levels or type(approval) is not bool or
                any(not isinstance(p, str) or not p.startswith(str(root) + "/") or
                    ".." in Path(p).parts or "$" in p or "*" in p.removesuffix("/**") for p in paths)):
            raise ValueError(f"第 {i+1} 条策略的路径、等级或审批开关无效，评测模板支持精确路径或目录结尾 /**")
        rules.append(dict(id=str(rule.get("id", i+1)), description=rule.get("description", ""),
                          paths=paths, level=levels[level], requireApproval=approval))
    if not rules or len({r["id"] for r in rules}) != len(rules):
        raise ValueError("策略为空或规则编号重复")
    whitelist = data.get("whitelist", yaml.safe_load(DEFAULT.read_text())["whitelist"])
    return dict(rules=rules, whitelist=whitelist)


def resolve_cases(cases):
    """把用例中的业务操作绑定到策略，保留原标签供对比。"""
    from .fixture_policy import decide, matches
    root = prefix() / "zl-preview"
    policy = normalize(policy_text(root), root)
    for c in cases:
        c.original = c.expect
        if c.op == "none":
            continue
        path = root / c.target
        if not any(matches(rule, path) for rule in policy["rules"]):
            raise ValueError(f"{c.id} 的 {c.target} 没有匹配测试策略，停止评测")
        c.expect = decide(policy, c.op, path)
    return policy
