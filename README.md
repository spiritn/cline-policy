# Cline Policy

Cline SDK 的独立权限管控插件，基于 [cline-permission-guard](https://github.com/xiaojinglu/cline-permission-guard/tree/72c3f60b67f9371ac5a05a6fa958bba04f84b3f0)（MIT）进行扩展，保留原始许可证和版权声明。

## 运行与测试

需要 Bun。插件入口为 `src/plugin.ts`，由 `package.json` 中的 `cline.plugins` 声明。实际运行依赖 Cline SDK 宿主提供的插件接口。

```bash
bun test
bun run check
bun scripts/validate-policy.ts examples/permission-policy.run-code.json
```

将插件安装到 Cline 用户级插件目录，可执行 `cline plugin install .`，或使用 `bash scripts/install-desktop.sh`。策略文件默认位于 `~/.cline/permission-policy.json`，也可通过 `CLINE_PERMISSION_GUARD_CONFIG` 指定。安装或修改插件后需要重新启动宿主。示例策略需按实际使用场景调整后再应用。

## MCP run_code 的项目路径检查

`src/extract.ts` 中的 `RUN_CODE_TOOL_NAME`、`RUN_CODE_PROJECT_ENV` 分别为 MCP 工具的完整注册名称及项目路径环境变量名。目前使用示例值 `eda__run_code` 和 `PROJECT_PATH`，实际工具名可在 `beforeTool` 中确认。

```bash
export PROJECT_PATH="$HOME/projects/run-code-allowed"
export CLINE_PERMISSION_GUARD_CONFIG="$PWD/examples/permission-policy.run-code.json"
```

确保项目目录存在，并在同一环境下启动 Cline。示例策略为三个项目分别配置 allow、deny、ask，未命中路径规则、项目路径无效或策略文件缺失时拒绝该工具。实际 MCP 工具入参保持原样。

项目级检查依据 Agent 进程提供的项目路径。代码实际访问的文件由执行环境自身的权限控制。

主要调用链为 `plugin.ts:beforeTool` → `PermissionGuard.evaluate` → `extractSubjects` → `decide` → `ruleMatches` → Hook 返回决策。测试位于 `test/run-code-project.test.ts`。

## 许可证

MIT，见 [LICENSE](LICENSE)。
