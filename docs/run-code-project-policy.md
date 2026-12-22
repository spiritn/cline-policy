# MCP run_code 项目路径权限检查

## 需求和接入前提

`run_code` 接收要执行的代码，Agent 进程通过环境变量提供当前项目的有效绝对路径。调用该 MCP 工具时，取出项目路径并使用现有权限策略进行匹配。

- 命中路径规则时，按照规则返回 `allow`、`deny` 或 `ask`。
- 项目路径未命中规则时，直接返回 `deny`，即使普通工具的 `defaults.decision` 配置为 `allow`。
- MCP 的实际调用参数保持原样。环境变量仅用于权限引擎判断，不需要给 MCP 工具增加 `path` 参数。

接入时先确认 MCP 工具的完整注册名称以及提供项目路径的环境变量名。本仓库使用 `example__run_code`、`PROJECT_PATH` 作为示例值。

## 1. Cline SDK 如何调用 MCP 工具

Cline SDK 注册 MCP 工具时，通过 `createMcpTools()` 把 MCP Server 提供的工具包装为普通 `AgentTool`。默认完整名称为 `${serverName}__${toolName}`，名称带特殊字符或过长时还会做转换和截断。

假设服务器名为 `example`，工具名为 `run_code`，则 Hook 通常收到 `example__run_code`。接入时可以在调试器中查看 `toolCall.toolName`、`input`，确认真实名称和参数类型。

SDK 源码定位（[Cline SDK 参考版本](https://github.com/cline/cline/tree/9989d14323e87ca176c90916100e9437751b9129)）

| 文件 | 方法 | 作用 |
| --- | --- | --- |
| [`extensions/mcp/name-transform.ts`](https://github.com/cline/cline/blob/9989d14323e87ca176c90916100e9437751b9129/sdk/packages/core/src/extensions/mcp/name-transform.ts) | `defaultMcpToolNameTransform()` | 生成 Agent 工具名 |
| [`extensions/mcp/tools.ts`](https://github.com/cline/cline/blob/9989d14323e87ca176c90916100e9437751b9129/sdk/packages/core/src/extensions/mcp/tools.ts) | `createMcpTools()` | 包装工具及 `execute()` 方法 |
| [`runtime/tools/worker-sandbox.ts`](https://github.com/cline/cline/blob/9989d14323e87ca176c90916100e9437751b9129/sdk/packages/core/src/runtime/tools/worker-sandbox.ts) | `workerOptions()` | 插件 Worker 继承宿主进程环境变量 |
| [`agents/src/agent-runtime.ts`](https://github.com/cline/cline/blob/9989d14323e87ca176c90916100e9437751b9129/sdk/packages/agents/src/agent-runtime.ts) | `prepareToolExecution()` | 执行 `beforeTool`，处理 skip 和审批 |

MCP 工具注册后，调用时与内置工具共用 `beforeTool`。例如：

```typescript
async beforeTool({ toolCall, input }) {
    // toolCall.toolName = "example__run_code"
    // input = { code: "print('hello')" }
}
```

插件运行在 Agent 宿主侧。项目路径应在启动 Agent 的环境中提供。如果 MCP Server 单独运行，还需要确认双方使用同一个项目路径约定。

## 2. 插件完整调用链

```mermaid
flowchart TD
    A[AgentRuntime.prepareToolExecution] --> B[plugin.ts — beforeTool]
    B --> C[plugin.ts — decideOnce]
    C --> D[guard.ts — PermissionGuard.evaluate]
    D --> E[guard.ts — refresh]
    E --> F[config.ts — loadPolicySync]
    D --> G[extract.ts — extractSubjects]
    G --> H[读取 PROJECT_PATH 并生成 Subject]
    H --> I[decide.ts — decide]
    F --> I
    I --> J[decide.ts — ruleMatches]
    J --> K[allow / deny / ask]
    K --> L[guard.ts — audit]
    L --> M[plugin.ts — 返回 Hook 结果]
    M --> N[AgentRuntime 决定是否执行工具]
```

| 文件 | 方法 | 本次接入关注点 |
| --- | --- | --- |
| [`plugin.ts`](../src/plugin.ts) | `setup()` | 创建 `PermissionGuard`，传入进程环境变量 |
| [`plugin.ts`](../src/plugin.ts) | `beforeTool()` / `decideOnce()` | 接收工具名和输入，调用引擎并处理结果 |
| [`guard.ts`](../src/guard.ts) | `evaluate()` / `refresh()` | 加载策略、提取主体、调用统一决策 |
| [`config.ts`](../src/config.ts) | `loadPolicySync()` / `normalizePathGroups()` | 将 JSON 中的路径、等级和工具白名单转换为 `Rule` |
| [`extract.ts`](../src/extract.ts) | `extractSubjects()` | 增加 MCP 工具项目路径提取分支 |
| [`types.ts`](../src/types.ts) | `Subject` | 路径主体携带必须匹配路径规则的要求 |
| [`decide.ts`](../src/decide.ts) | `decide()` / `ruleMatches()` | 通用规则匹配及未命中时的拒绝处理 |
| [`audit.ts`](../src/audit.ts) | `auditLog()` | 保存工具名、路径、决策及命中规则 |

## 3. 具体代码修改

### 3.1 在路径主体中声明必须命中规则

文件 [src/types.ts](../src/types.ts)，`Subject` 的 `kind: "path"` 分支增加一个可选字段。

```typescript
requirePathRule?: boolean;
```

原有路径主体包含 `path`、`realPath`、`origin`，再携带这一项即可。后面的引擎通过这个字段判断是否要求显式路径规则，不需要知道具体的 MCP 工具名。原有普通工具构造的 `Subject` 可以继续使用原来的字段。

### 3.2 在 extractSubjects 中处理 MCP run_code

文件 [src/extract.ts](../src/extract.ts)，先定义实际接入时需要替换的两个名称。

```typescript
export const RUN_CODE_TOOL_NAME = "example__run_code";
export const RUN_CODE_PROJECT_ENV = "PROJECT_PATH";
```

在 `extractSubjects()` 的通用 MCP 工具处理分支前增加以下代码。

```typescript
} else if (toolName === RUN_CODE_TOOL_NAME) {
    const project = canonicalize(options.env[RUN_CODE_PROJECT_ENV] ?? "", options);
    subjects.push({
        kind: "path",
        path: project.resolvable ? project.realPath : "",
        realPath: project.realPath,
        origin: "run-code-project-env",
        requirePathRule: true,
    });
} else {
    // 原有通用工具提取逻辑
}
```

`canonicalize()` 是 [`src/paths.ts`](../src/paths.ts) 中现有的路径规范化方法，按引擎已有方式处理绝对路径、符号链接及路径标准化。项目路径作为一个 `Subject` 进入后续流程，与已有工具提取出的文件路径使用同一种表示。

例如环境变量为 `/home/tester/project-a` 时，引擎中生成的主体如下。

```typescript
{
    kind: "path",
    path: "/home/tester/project-a",
    realPath: "/home/tester/project-a",
    origin: "run-code-project-env",
    requirePathRule: true
}
```

以环境变量为项目路径来源，便可避免模型通过工具输入中添加 `path` 或 `cwd` 字段来改变本次权限判断的对象。

### 3.3 在 decide 中处理必须匹配路径规则的主体

文件 [src/decide.ts](../src/decide.ts)，`decide()` 原本会逐一匹配每个主体，并最终采用最严格的决策。

现在根据第一份主体识别是否需要显式路径规则。每个 `unit` 中包含同类主体。

```typescript
const firstSubject = unit.copies[0];
const requirePathRule =
    firstSubject?.kind === "path" && firstSubject.requirePathRule;
```

在已有规则匹配循环中，先排除不具备路径条件的规则，再调用原来的 `ruleMatches()`。

```typescript
for (const rule of policy.rules) {
    if (requirePathRule && (
        !firstSubject.path ||
        (!rule.path?.length && rule.subjectKind !== "path")
    )) {
        continue;
    }
    if (ruleMatches(rule, subject, toolName, identity, ci)) {
        hit = rule;
        break;
    }
}
```

`ruleMatches()` 已实现工具名称、路径、用户条件等规则匹配。`rule.path` 表示具体路径规则，`subjectKind === "path"` 还能识别由 `paths[]` 展开的路径规则，包括显式通配组。纯工具规则仍参与统一的 `tool` 主体决策。

最后在已有 `perSubject` 决策中增加未命中路径规则时的拒绝处理。

```typescript
const missingPathRule = requirePathRule && !hit;

perSubject.push({
    subject,
    decision: hitDecision ?? (missingPathRule ? "deny" : fallback),
    ruleId: hit?.id ?? (missingPathRule ? "required-path-unmatched" : undefined),
    reason: hit?.reason ?? (missingPathRule ? "路径未命中权限策略" : undefined),
});
```

命中规则时继续使用 `hitDecision`（原有的 `allow`、`deny`、`ask` 逻辑）；要求路径授权的主体未命中时返回 `deny`；其他工具沿用 `fallback`。整个决策方法只关注 `Subject` 和 `Rule`。

### 3.4 在 guard 中保留路径匹配结果

文件 [src/guard.ts](../src/guard.ts)，`PermissionGuard.evaluate()` 仍会正常调用 `extractSubjects()` 和 `decide()`。

结果中的 `enabled` 表示是否应当把决策交给 Hook。对于需要路径规则的主体，即使没有策略文件，也应返回决策引擎已经算出的拒绝结果。

```typescript
enabled: policy.sources.length > 0 || extraction.subjects.some(
    (subject) => subject.kind === "path" && subject.requirePathRule,
),
```

### 3.5 使用已有插件 Hook 处理结果

文件 [src/plugin.ts](../src/plugin.ts)，`decideOnce()` 保持原有的决策处理：

| 决策 | Hook 返回值 |
| --- | --- |
| `deny` | `{ skip: true, reason }` |
| `ask` | 通常返回 `{ policy: { enabled: true, autoApprove: false } }` 交宿主审批，`ask_approve` 可按已有设置使用确认框 |
| `allow` | 按现有 `allow_auto_approve` 配置决定返回自动批准或继续宿主流程 |

新工具会沿这条既有调用链运行。是否配置自动审批，以及审计文件的位置，仍由原有策略决定。

## 4. 策略配置与联调

示例策略见 [examples/permission-policy.run-code.json](../examples/permission-policy.run-code.json)，其中将三个项目分别配置成放行、拒绝、人工审批。下面是允许项目的一个完整路径组，实际使用时修改为真实路径和工具名。

```json
{
  "id": "run-code-allowed",
  "path": "~/projects/run-code-allowed/**",
  "level": "custom",
  "cline_tools": [
    { "match": "example__run_code", "decision": "allow" }
  ]
}
```

如果现有策略使用 `no_read`、`read_only`、`write_no_delete`、`delete` 等权限档位，应在允许执行该 MCP 工具的档位 `cline_tools.allow` 清单上追加实际工具名。路径组按原有优先级匹配，保留已有清单中的其他工具。

在 Agent 启动环境中设置项目路径，例如：

```bash
export PROJECT_PATH="$HOME/projects/run-code-allowed"
export CLINE_PERMISSION_GUARD_CONFIG="$PWD/examples/permission-policy.run-code.json"
```

默认用户级插件加载目录为 `~/.cline/plugins/`，也支持配置 `CLINE_DIR`。如果开发源码在 SDK 的 `examples/plugins/` 中，需要按实际部署方式更新插件加载目录中的文件。重启 Agent 后在 `beforeTool()` 确认插件已经生效。

### 验证用例

| 场景 | 预期 |
| --- | --- |
| 项目路径命中允许该 MCP 工具的规则 | `allow` |
| 项目路径命中拒绝规则 | `deny` |
| 项目路径命中审批规则 | `ask` |
| 项目路径没有符合条件的规则 | `deny` |
| 只有通用 MCP 工具放行规则，项目没有路径规则 | `deny` |
| 其他 MCP 工具、内置文件工具 | 保持原有策略行为 |

运行 [test/run-code-project.test.ts](../test/run-code-project.test.ts) 验证项目路径规则和实际 `beforeTool()` 的决策返回值。

```bash
bun test test/run-code-project.test.ts
bun test
bun run check
```

最后在实际 MCP Server 的联调环境验证工具名、项目路径、拦截结果和审计记录是否一致。项目级授权检查依据约定的项目路径，运行代码实际访问文件的范围仍取决于执行环境的权限约束。
