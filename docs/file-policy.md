# 给 Cline 配置文件读写权限

假设你在维护一本在线手册。正文允许查阅，草稿允许修改，改目录页需要确认，个人笔记不允许读取。遇到“草稿也改不了”时，先看插件返回的 `ruleId`。它能告诉你，插件把这次编辑当成了修改草稿，还是修改正文。

## 同一次编辑，为什么换个顺序就被拒绝

在同一份 v4 策略里，把范围小的例外写在前面。这个例子按表中顺序配置 `paths`，并把 `defaults.decision` 设为 `deny`，拒绝没有命中规则的普通文件请求。

| 规则 ID | 匹配路径 | 权限 | 预期效果 |
| --- | --- | --- | --- |
| `draft` | `book/drafts/**` | `write_no_delete` | 可以编辑草稿 |
| `index` | `book/index.md` | `read_only`，开启 `ask_approve` | 读取放行，编辑需要确认 |
| `book` | `book/**` | `read_only` | 其余正文只读 |
| `notes` | `notes/**` | `no_read` | 不允许读取个人笔记 |

`book/drafts/intro.md` 同时匹配 `draft` 和 `book`。插件按顺序找第一条适用的规则，路径更具体的规则没有自动优先权。把 `book` 提到前面，编辑草稿就会命中正文的拒绝规则。此时应把草稿规则移到前面，放宽整个 `book/**` 会让正文也变得可写。

## 在本地复现

在仓库根目录用 Bash 或 Zsh 运行下面的命令，需要 Bun。示例只在临时目录写入策略文件，直接调用插件的判定函数。路径是模拟输入，无需创建手册文件，也不会调用模型或打开审批窗口。

```bash
bun - <<'TS'
import { mkdtempSync, realpathSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { PermissionGuard, type EvaluateOptions } from "./src/guard"

const root = realpathSync(mkdtempSync(join(tmpdir(), "book-")))
const policyFile = join(root, "policy.json")
const paths = [
  { id: "draft", path: "book/drafts/**", level: "write_no_delete" },
  { id: "index", path: "book/index.md", level: "read_only", ask_approve: true },
  { id: "book", path: "book/**", level: "read_only" },
  { id: "notes", path: "notes/**", level: "no_read" }
]
const read = (...names: string[]) => ({
  toolName: "read_files", input: { files: names.map(path => ({ path })) }
})
const edit = (path: string) => ({
  toolName: "editor", input: { path, new_text: "v2" }
})
const draft = edit("book/drafts/intro.md")

function check(rules: typeof paths, calls: EvaluateOptions[]) {
  writeFileSync(policyFile, JSON.stringify({
    version: 4, defaults: { decision: "deny" }, paths: rules
  }))
  const guard = new PermissionGuard({
    workspaceRoot: root, home: root, env: { HOME: root },
    configPaths: [{ path: policyFile, sourceRank: 100 }]
  })
  for (const call of calls) {
    const { enabled, policy, result } = guard.evaluate(call)
    if (!enabled || policy.errors.length) throw Error(JSON.stringify(policy.errors))
    console.log(result.decision, result.ruleId)
  }
}

try {
  check(paths, [
    read("book/start.md"), edit("book/start.md"), draft,
    read("book/index.md"), edit("book/index.md"),
    read("book/start.md", "notes/todo.md")
  ])
  check([...paths].reverse(), [draft])
} finally {
  rmSync(root, { recursive: true, force: true })
}
TS
```

按顺序对照输出。最后一行只调整了规则顺序，编辑请求和第三行相同。

| 工具请求 | 判定 | 命中规则 |
| --- | --- | --- |
| 读正文 | `allow` | `book.tool[0]` |
| 改同一篇正文 | `deny` | `book.tool[1]` |
| 改草稿 | `allow` | `draft.tool[0]` |
| 读目录页 | `allow` | `index.tool[0]` |
| 改目录页 | `ask` | `index.tool[1]` |
| 一次读取正文和个人笔记 | `deny` | `notes.tool[0]` |
| 反转规则顺序后再改草稿 | `deny` | `book.tool[1]` |

`book.tool[1]` 中的 `book` 是配置里写的 ID。`read_only` 会生成两条文件工具规则，第一条放行允许的工具，第二条拒绝其余工具。下标指生成的规则序号。比如 `no_read` 没有允许项，第一条规则 `notes.tool[0]` 就是拒绝。

## 从 Cline 的调用查到最终结果

1. **先确定插件收到了什么。** [插件入口](../src/plugin.ts)的 `beforeTool` 接收工具名和参数。[路径提取逻辑](../src/extract.ts)从 `editor` 取 `path`，从 `read_files` 提取多个路径。如果界面上说“读一篇正文”，实际请求还带了个人笔记，整次读取都会被拒绝。
2. **再看哪些规则生效。** [PermissionGuard.evaluate](../src/guard.ts) 加载策略并解析请求。调试时先检查 `enabled`、`policy.sources` 和 `policy.errors`。如果加载了别的文件，改当前这份策略就不会影响结果。[配置解析](../src/config.ts)负责生成规则，[判定逻辑](../src/decide.ts)会把各个目标的结果放进 `result.perSubject`，再取最严格的结果。
3. **最后区分插件判定和实际执行。** 在这个例子里，`deny` 让插件返回 `skip: true`，`ask` 进入确认流程。`allow` 表示插件允许，宿主是否自动执行还取决于 `allow_auto_approve` 和宿主设置，详见[插件已经允许，为什么 Cline 还要确认](cline-before-tool.md)。要确认文件是否真的改了，还得查看工具执行结果和文件内容。

这个实验只验证 `read_files` 和 `editor` 两种调用。若同一任务改走终端命令，应按实际的工具名和参数单独验证。可以从[只读文件测试](../test/readonly-path.test.ts)里的同一文件、多种工具对照开始。
