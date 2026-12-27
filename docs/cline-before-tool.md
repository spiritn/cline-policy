# 插件已经允许，为什么 Cline 还要确认

看到审计记录里是 `allow`，界面却还在请求确认，先看插件的 `beforeTool` 返回了什么。**权限规则决定插件是否允许这次操作，返回给 Cline 的 `policy.autoApprove` 决定插件是否要求自动批准。** 当插件返回 `undefined`，Cline 会继续按自己的设置处理。

## 只改一个开关，比较同样的三次请求

用这个仓库的插件做一次本地实验。手册正文只读，待审目录也只读，但允许申请修改。指定由宿主处理确认，关闭路径改写，分别把 `allow_auto_approve` 设成 `false` 和 `true`。下面是直接调用 `beforeTool` 的实测结果，表中只列决定行为的返回字段。

| 工具请求 | 两次审计记录 | 关闭自动批准 | 开启自动批准 |
| --- | --- | --- | --- |
| 读正文 | `allow` | `undefined` | `policy.autoApprove: true` |
| 改正文 | `deny` | `skip: true` | `skip: true` |
| 改待审文件 | `ask` | `policy.autoApprove: false` | `policy.autoApprove: false` |

只有第一行变了。若是第三行的情况，调整自动批准开关不会改变结果。应先确认命中的是哪条路径规则，以及这次操作是否应该由人确认。规则顺序和 `ruleId` 的读法见[文件读写权限示例](file-policy.md)。

<details>
<summary>在仓库根目录用 Bun 复现实验</summary>

下面的脚本在独立进程中模拟宿主调用，只把策略和审计记录写到临时目录。它不启动 Cline 界面，也不真正读写手册。每行依次输出开关值、规则 ID、策略决定和钩子返回值。

```bash
bun - <<'TS'
import { mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { plugin } from "./src/plugin"

const root = realpathSync(mkdtempSync(join(tmpdir(), "hook-")))
const config = join(root, "policy.json")
const log = join(root, "audit.jsonl")
process.env.CLINE_PERMISSION_GUARD_CONFIG = config
process.env.CLINE_PERMISSION_GUARD_CONFIRM = "host"

try {
  for (const auto of [false, true]) {
    writeFileSync(config, JSON.stringify({
      version: 4, allow_auto_approve: auto,
      audit: { enabled: true, path: log },
      paths: [
        { id: "book", path: "book/**", level: "read_only" },
        { id: "review", path: "review/**", level: "read_only", ask_approve: true }
      ]
    }))
    plugin.setup({}, { workspaceInfo: { rootPath: root } })
    const calls = [
      ["read_files", { files: [{ path: "book/start.md" }] }],
      ["editor", { path: "book/start.md", new_text: "v2" }],
      ["editor", { path: "review/index.md", new_text: "v2" }]
    ]
    for (const [toolName, input] of calls) {
      const reply = await plugin.hooks.beforeTool({
        toolCall: { toolName }, input, snapshot: { agentId: "demo" }
      })
      const entry = JSON.parse(readFileSync(log, "utf8").trim().split("\n").at(-1))
      console.log(auto, entry.rule, entry.decision, JSON.stringify(reply))
    }
  }
} finally {
  rmSync(root, { recursive: true, force: true })
}
TS
```

</details>

## 在哪里看这三个结果

**插件有没有介入。** [package.json](../package.json) 的 `cline.plugins` 声明插件入口。[setup](../src/plugin.ts) 取得工作区根目录，创建 `PermissionGuard`。处理普通文件请求时，若没有加载任何策略，插件也可能返回 `undefined`。要区分这种情况和第一行，在 [evaluate](../src/guard.ts) 返回处查看 `enabled` 和 `policy.sources`。

**插件做了什么判断。** [decideOnce](../src/plugin.ts) 先调用 `evaluate`，再尝试写入[审计记录](../src/audit.ts)，最后处理确认与返回值。审计里的 `rule` 对应判定结果的 `ruleId`。一条记录只能说明当时的策略判断。比如 `ask` 写入时，用户还没有作出选择。

**宿主收到什么。** 实验用 `CLINE_PERMISSION_GUARD_CONFIRM=host`，所以第三行交给宿主确认。若启用了[原生确认框](../src/confirm.ts)，带 `ask_approve` 的规则还可能先在插件内请求确认。用户批准、拒绝、超时对应的返回值会有区别。排查界面行为时，先看这次返回的 `skip`、`reason` 和 `policy`，再沿着[宿主审批流程](development-playbook.md#一个真实调用链)查看请求是否到达界面。
