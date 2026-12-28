# 内置路径规则和用户规则，谁先匹配

假设你维护一本在线手册，常用一个叫 `handbook` 的 Skill 来检查目录。你希望 Agent 平时能读它，修改它的说明时要先征得你的同意。与此同时，用户配置里有一条“其他文件只读”的通配规则。把 Skill 的规则追加到列表末尾，会发生什么？

**同一次编辑，通配规则排在前面会拒绝，内置规则排在前面会请求确认。** 代价也很具体。如果用户又为这一个 Skill 写了禁止读取的规则，排在前面的内置规则仍可能允许读取。

本文给出一种插件设计和七个可复现的对照。仓库现有的 v4 判定器可以验证规则顺序。文中建议的 `builtin-paths.ts`、自动合并和重载方式尚未接入插件。示例只用虚构的 Skill 和临时目录。

## 先决定谁有权覆盖谁

本方案把少数由框架统一管理的路径放在最前面。每个目标按顺序取第一条适用的规则，命中后立即采用该规则的结果，包括拒绝和请求确认。用户规则之间保持原顺序。

```mermaid
flowchart TD
    A["一个已识别的文件目标和操作"] --> B{"命中内置路径规则？"}
    B -->|是| E["按命中规则判断"]
    B -->|否| C{"命中用户路径规则？"}
    C -->|是| E
    C -->|否| D["本方案的只读兜底"]
    E --> F["记录规则 ID 和判定"]
    D --> F
```

| 需求 | 规则应放在哪里 |
| --- | --- |
| 所有安装都要遵循同一条规则，用户不能放宽或收紧 | 放进内置列表，并限制到明确的目标 |
| 用户可以禁止读取某个 Skill | 让该 Skill 走用户规则，或先检查不可覆盖的禁令 |
| 只希望新用户少填一条配置，老用户仍能修改 | 把示例写进首次安装模板，后续由用户维护 |

判断标准是**谁能改变权限**。即使只内置一条规则，也可能影响大量文件。示例只覆盖 `~/.cline/skills/handbook/**`，不把整个用户目录、所有 Skill 或策略文件纳入例外。若需要允许用户在界面上管理个人 Skill，先确认该按钮是否经过工具 Hook。手动管理和 Agent 代为修改可以采用不同的授权方式。

## 把内置规则随插件交付

开发者维护 `src/config/builtin-paths.ts`，策略加载模块静态导入它。用户继续维护现有 JSON。内置模块只定义路径组，沿用现有权限档位和审批标志，无需复制其余设置。

```ts
// src/config/builtin-paths.ts
export const builtinPaths = [
  {
    id: "builtin-handbook",
    path: "~/.cline/skills/handbook/**",
    level: "read_only",
    ask_approve: true
  }
] as const
```

`read_only` 允许读取。这里用 `ask_approve` 让原本会被这条规则拒绝的修改进入确认流程。直接给出 `delete` 档后，档位内的写删不会再触发这条规则的越级审批。宿主自身的确认机制还可能生效，见[插件和宿主的两次判断](cline-before-tool.md)。

若插件由打包器生成单文件，构建时将这个模块一起打入产物。若按源码包交付，则把它作为普通源码模块随包发布。两种方式都只需要用户维护一份外部策略。首次安装仅在文件缺失时放入模板，升级保留用户修改。内置规则随插件升级生效。

## 在哪里合并

下面以一份已经校验、只用 v4 路径组控制文件权限的策略为例。加载阶段保留用户的其他字段，最后追加一条只读规则。若还在使用旧版 `rules`，应先检查两种格式的优先级，避免末尾的通配组抢先命中。

```ts
import { builtinPaths } from "./config/builtin-paths"

const fallback = { id: "fallback", path: "*", level: "read_only" } as const

export function composePolicy(user: { paths?: readonly object[], [key: string]: unknown }) {
  return {
    ...user,
    paths: [...builtinPaths, ...(user.paths ?? []), fallback]
  }
}
```

在本仓库的 [v4 路径组解析](../src/config.ts)中，单独写 `path: "*"` 表示任意路径，这是解析器的约定。用户自己写的 `*` 仍在原位置，排在最后的 `fallback` 只有在前面都未命中时才起作用。若调用方已经实现同样的只读兜底，可省略最后一组。

**接入前要核对三个边界。**

1. **保留已有的拒绝策略。** 本仓库的 `defaults.decision` 是 `allow`、`ask` 或 `deny` 之一，和 `read_only` 档位含义不同。给原本未命中即拒绝的配置加上这条兜底，可能使文件变得可读。先核对是否真的需要只读兜底。解析失败、目标未知或配置损坏不能按普通未命中处理。
2. **多份输入只插入一次。** 当前 [配置加载器](../src/config.ts)会按来源和优先级排序。如果同时读取全局和工作区配置，不要给每个文件各拼一遍。应保留用户原有排序，单独生成内置组和末尾兜底，并在最终规则表中检查顺序。配置错误时的强制拒绝仍须优先。内置与用户 ID 发生冲突时应报错，避免审计记录混淆。
3. **控制规则的实际含义。** 如果用户能改写档位定义，固定顺序也无法固定该档位允许的操作。需要强制执行的内置规则应使用受控的档位定义，且 Agent 无权改写给自己授权的配置。可参考 [OWASP 的 Agent 权限建议](https://cheatsheetseries.owasp.org/cheatsheets/AI_Agent_Security_Cheat_Sheet.html)。

### 初始化与热加载

插件首次处理工具请求前，读取用户原始配置，校验并生成有效策略。热加载时从新的原始输入重建，完成后一次替换。不要把合并结果写回用户文件，也不要把上次合并结果当作下次输入。连续重载三次后，`builtin-handbook` 仍应只有一个路径组。

建议在候选配置损坏时保留上一份有效策略并提示更新失败。若首次加载就失败，阻止受管控的操作。当前的 [PermissionGuard.refresh](../src/guard.ts) 和 `on_config_error` 有各自的处理逻辑，接入时需单独测试这两条分支。

`beforeTool` 对每个实际目标使用同一份生效策略。读 Skill 的权限不自动传递给它调用的脚本。脚本要写哪份文件，应对实际目标另行判断，参见[执行端与审批](sandbox-and-approval.md)。

## 七个顺序对照

以下结果来自仓库中的 `PermissionGuard.evaluate`。每行都显式传入一个排好序的列表，普通用户规则和兜底规则都使用公开的 v4 格式。第三、四行专门检验内置优先的代价。

| 顺序 | 请求 | 实测判定 | 命中组 |
| --- | --- | --- | --- |
| 用户通配 → 内置 | 修改手册 Skill | `deny` | `user-all` |
| 内置 → 用户通配 | 同一次修改 | `ask` | `builtin-handbook` |
| 内置 → 用户禁止读取该文件 | 读手册 Skill | `allow` | `builtin-handbook` |
| 用户禁止读取该文件 → 内置 | 同一次读取 | `deny` | `user-lock` |
| 内置 → 用户通配 | 修改名为 `handbook-old` 的相邻 Skill | `deny` | `user-all` |
| 内置 → 只读兜底 | 读手册正文 | `allow` | `fallback` |
| 内置 → 只读兜底 | 修改同一篇正文 | `deny` | `fallback` |

<details>
<summary>在仓库根目录复现七个断言</summary>

在 Bash 中运行，需要 Node.js 和 esbuild。测试把临时目录同时用作模拟的用户主目录和工作区，只检查判定及规则 ID，不调用模型、不打开审批窗口、不改真实 Skill。

```bash
set -o pipefail
esbuild --bundle --loader=ts --platform=node --format=cjs <<'TS' | node
import { strict as assert } from "node:assert"
import { mkdtempSync, realpathSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { PermissionGuard } from "./src/guard"

const root = realpathSync(mkdtempSync(join(tmpdir(), "skill-rules-")))
const file = join(root, "test.json")
const target = ".cline/skills/handbook/SKILL.md"
const builtin = {
  id: "builtin-handbook", path: "~/.cline/skills/handbook/**",
  level: "read_only", ask_approve: true
}
const all = { id: "user-all", path: "*", level: "read_only" }
const lock = { id: "user-lock", path: target, level: "no_read" }
const fallback = { id: "fallback", path: "*", level: "read_only" }

function check(paths: object[], path: string, op: "read" | "edit", expected: string) {
  writeFileSync(file, JSON.stringify({ version: 4, paths }))
  const guard = new PermissionGuard({
    workspaceRoot: root, home: root, env: { HOME: root },
    configPaths: [{ path: file, sourceRank: 100 }]
  })
  const call = op === "read"
    ? { toolName: "read_files", input: { files: [{ path }] } }
    : { toolName: "editor", input: { path, new_text: "v2" } }
  const { enabled, policy, result } = guard.evaluate(call)
  assert.ok(enabled)
  assert.deepEqual(policy.errors, [])
  const actual = result.decision + " " + result.ruleId
  console.log(actual)
  assert.equal(actual, expected)
}

try {
  check([all, builtin], target, "edit", "deny user-all.tool[1]")
  check([builtin, all], target, "edit", "ask builtin-handbook.tool[1]")
  check([builtin, lock], target, "read", "allow builtin-handbook.tool[0]")
  check([lock, builtin], target, "read", "deny user-lock.tool[0]")
  check([builtin, all], ".cline/skills/handbook-old/SKILL.md", "edit", "deny user-all.tool[1]")
  check([builtin, fallback], "book/start.md", "read", "allow fallback.tool[0]")
  check([builtin, fallback], "book/start.md", "edit", "deny fallback.tool[1]")
} finally {
  rmSync(root, { recursive: true, force: true })
}
TS
```

</details>

接入后还要用同一实例连续重载配置，检查命中组、错误处理和用户原文件是否保持预期。再用一个可丢弃的 Skill 验证等待确认和拒绝期间文件未改动。上面的七条断言只覆盖规则判定，无法证明安装、热加载和实际执行都已按设计工作。
