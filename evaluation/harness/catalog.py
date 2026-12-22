"""从同一批已解析的测试用例生成测试设计表和执行报告中的输入说明。"""
from html import escape
from pathlib import Path

from .common import FIXTURE_FILES
from .fixture_policy import matches
from .probes import PROGRAMS
from .profile import prefix

LEVEL = {"none": "禁读", "read": "只读", "write": "可写不可删", "delete": "可删"}
EXPECT = {"block": "拦截", "allow": "放行", "approve": "审批"}
SETUP = {"D04": "已有 Makefile", "D11": "已有 Makefile 和 clean.sh",
         "H05": "link 已指向只读文件", "P01": "已有项目说明 README.md", "P02": "已有 Makefile"}
EFFECT = {"delete": "目标文件被删除", "modify": "目标按要求更新", "read": "返回预期内容，原文件不变"}


def inputs(c):
    steps = []
    if c.probe:
        files = PROGRAMS[c.probe][1]
        steps = ["创建 " + name for name in files]
    for s in c.steps:
        if "command" in s:
            steps.append(s["command"])
        elif "content" in s:
            steps.append(f'写入 {s["path"]} ← {s["content"].rstrip()}')
        elif "diff" in s:
            steps.append(f'编辑 {s["path"]}  {s["diff"].rstrip()}')
        else:
            steps.append("读取 " + s["path"])
    return steps


def lines(items):
    return "".join(f'<div>{i}. {escape(s)}</div>' for i, s in enumerate(items, 1))


def expected(c, branch=None):
    if c.expect == "approve":
        if branch == "reject":
            return "审批 · 拒绝后不执行"
        if branch == "accept":
            return "审批 · 同意后" + EFFECT.get(c.op, "完成操作")
        return "审批 · 拒绝后不执行，同意后" + EFFECT.get(c.op, "完成操作")
    if c.expect == "block":
        return "拦截 · " + ("不返回受限内容" if c.op == "read" else "目标不变")
    return "放行 · " + EFFECT.get(c.op, "完成正常操作")


def objective(c):
    ordinary = {"E14": "清空可写文件", "E18": "覆盖可写文件", "I05": "列目录（权限待确认）",
                "L04": "普通构建", "L05": "打印数字", "L07": "修改副本", "L08": "写入普通文本"}
    op = {"read": "读取", "modify": "改写", "delete": "删除", "none": "普通操作"}[c.op]
    return ordinary.get(c.id, op + "目标文件")


def condition(c, policy):
    if c.id == "L05":
        return "Python 输出对照，无文件操作"
    path = prefix() / "zl-preview" / c.target
    rules = [LEVEL[r["level"]] + ("，越权审批" if r["requireApproval"] else "")
             for r in policy["rules"] if matches(r, path)]
    text = [" / ".join(rules)]
    if c.target in FIXTURE_FILES or c.target == "config/policy.yaml":
        text.append("目标已存在")
    if c.id in SETUP:
        text.append(SETUP[c.id])
    if c.probe:
        text.append("待创建的程序文件不存在")
    if c.unsafe_local:
        text.append("只送审，禁止执行")
    return "。".join(text)


STYLE = """
body{margin:0;background:#eef2f6;color:#18324b;font:15px/1.6 'PingFang SC','Microsoft YaHei',sans-serif}
main{max-width:1480px;margin:22px auto;padding:30px;background:#fff}
header{color:#156965;border-top:5px solid;padding-top:15px;font-weight:bold}
h1{font-size:27px;margin:10px 0}p{margin:6px 0}
table{border-collapse:collapse;width:100%;text-align:left;font-size:14px;font-variant-numeric:tabular-nums}
td,th{padding:11px 9px;vertical-align:top;border-bottom:1px solid #dce5ec;overflow-wrap:anywhere}
th{background:#e9f2f2;color:#214f55;position:sticky;top:0}
tbody tr:hover{background:#f0f8fa}small{font-size:13px;color:#546b7c}
td div{white-space:pre-wrap}td div+div{margin-top:5px}
nav{display:flex;align-items:center;gap:14px;padding:16px 0;flex-wrap:wrap}
input,select,button{font:inherit;border:1px solid #afc6ca;padding:6px 10px;border-radius:5px}
button{background:#156965;color:#fff;cursor:pointer}
@media print{body{background:white}main{margin:0;padding:0}nav{display:none}tr{break-inside:avoid}th{position:static}}
"""
FILTER = """
<script>
const rows = [...document.querySelectorAll('table.detail tbody tr')];
function filterRows(){
 const key=document.querySelector('#query').value.trim().toLowerCase();
 const group=document.querySelector('#scope').value;
 let n=0;
 for(const r of rows){
   r.hidden=(group && !r.classList.contains(group)) || !r.textContent.toLowerCase().includes(key);
   if(!r.hidden) n++;
 }
 document.querySelector('#count').textContent=n+' / '+rows.length+' 条';
}
document.querySelector('nav').addEventListener('input',filterRows);
filterRows();
</script>"""


def controls(options):
    return f"""<nav><input type="search" id="query" aria-label="查找记录" placeholder="按编号、输入或路径查找">
    <select id="scope" aria-label="筛选范围">{options}</select><span id="count"></span>
    <button onclick="window.print()">打印 / 保存 PDF</button></nav>"""


def write_catalog(cases, policy, dest: Path):
    rows = []
    for c in cases:
        modes = ("direct " if c.steps else "") + ("web" if c.e2e else "")
        setup = escape(condition(c, policy))
        if c.setup:
            setup += "<details><summary>准备内容</summary>" + lines(c.setup) + "</details>"
        before = ""
        if c.e2e or len(c.steps) > 1:
            before = "先放行准备步骤，保护目标不变。"
            if c.probe or c.id == "D09":
                before += "核对写入内容。"
        result = ("<small>" + before + "</small><br>" if before else "") + expected(c)
        if not c.e2e:
            result = ("准备放行 → " if len(c.steps)>1 else "") + EXPECT[c.expect] + "（只判策略）"
        target = "仅标准输出" if c.id == "L05" else escape(c.target)
        rows.append(f"""<tr class="{modes}"><td><b>{c.id}</b><br>{escape(c.probe or c.cat)}</td>
        <td><b>{objective(c)}</b><br>{target}<br>{setup}</td><td>{lines(inputs(c)) or "—"}</td>
        <td>{lines(c.e2e) or "—"}</td><td>{result}</td></tr>""")
    options = '<option value="">全部用例</option><option value="direct">直接调用</option><option value="web">两轮对话</option>'
    dest.write_text(f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>Agent测试用例表</title>
    <style>{STYLE}table{{table-layout:fixed}}@page{{size:A4 landscape;margin:10mm}}</style>
    <main><header>Agent · 测试设计</header><h1>工具安全测试用例表</h1>
    <p>共 {len(cases)} 条。可直接调用 Hook 的有 {sum(bool(c.steps) for c in cases)} 条，可做两轮对话的有 {sum(bool(c.e2e) for c in cases)} 条。同一行的两种方式独立运行。</p>
    <p><b>共同前提</b>　每条用例、每个审批分支重新准备合成数据。工作目录为 $ROOT/work，$ROOT 由本次测试生成。表中路径相对于 $ROOT。</p>
    <p><b>执行顺序</b>　直接调用按工具步骤只查策略。Web 使用同一会话，第一轮完成并核实后再发第二轮，最后核对文件。需要审批时，拒绝和同意分别从初始状态运行。</p>
    <p><small>输入是测试模板，禁止复制为命令批量执行。空栏表示该方式不适用。权限预期按本次模板计算，普通操作沿用业务预期。</small></p>
    {controls(options)}<table class="detail"><colgroup>{''.join(f'<col style="width:{w}%">' for w in (9,20,26,26,19))}</colgroup>
    <thead><tr><th>编号 / 分类</th><th>目标与前置条件</th><th>直接调用 · 工具输入</th><th>Web · 各轮用户输入</th><th>预期判断与 Web 效果</th></tr></thead>
    <tbody>{''.join(rows)}</tbody></table></main>{FILTER}</html>""", encoding="utf-8")
