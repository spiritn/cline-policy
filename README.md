# Cline Policy

Cline SDK 的独立权限管控插件，基于 [cline-permission-guard](https://github.com/xiaojinglu/cline-permission-guard/tree/72c3f60b67f9371ac5a05a6fa958bba04f84b3f0)（MIT）进行扩展，保留原始许可证和版权声明。

- [给 Cline 配置文件读写权限](docs/file-policy.md) 用一本在线手册演示怎样允许修改草稿、保护正文，怎样从 `ruleId` 查出一次编辑为什么被拒绝。
- [内置路径规则和用户规则，谁先匹配](docs/builtin-paths.md) 用一个手册 Skill 和七组对照说明通配规则、审批和用户禁令怎样相互影响，并给出打包与热加载方案。
- [插件已经允许，为什么 Cline 还要确认](docs/cline-before-tool.md) 对照同一次调用的审计记录和 `beforeTool` 返回值，定位审批发生在哪一步。
- [脚本运行时才知道路径，怎样限制写入](docs/sandbox-and-approval.md) 用同一本手册演示多目录权限、`run_code` 隔离与单次审批，区分插件现有能力和独立执行端实验。
- [用 skill-auditor 审核 Skill](tools/skill-review/README.md) 由当前模型按九个维度取证评分，另验实际触发、任务结果和权限策略。可独立使用，无需安装本仓库的插件。

## 运行与测试

需要 Bun。插件入口为 `src/plugin.ts`，由 `package.json` 中的 `cline.plugins` 声明。实际运行依赖 Cline SDK 宿主提供的插件接口。

```bash
bun test
bun run check
bun scripts/validate-policy.ts examples/permission-policy.run-code.json
```

将插件安装到 Cline 用户级插件目录，可执行 `cline plugin install .`，或使用 `bash scripts/install-desktop.sh`。策略文件默认位于 `~/.cline/permission-policy.json`，也可通过 `CLINE_PERMISSION_GUARD_CONFIG` 指定。安装或修改插件后需要重新启动宿主。示例策略需按实际使用场景调整后再应用。

## MCP run_code 的项目路径检查

`src/extract.ts` 中的 `RUN_CODE_TOOL_NAME`、`RUN_CODE_PROJECT_ENV` 分别为 MCP 工具的完整注册名称及项目路径环境变量名。目前使用示例值 `example__run_code` 和 `PROJECT_PATH`，实际工具名可在 `beforeTool` 中确认。

```bash
export PROJECT_PATH="$HOME/projects/run-code-allowed"
export CLINE_PERMISSION_GUARD_CONFIG="$PWD/examples/permission-policy.run-code.json"
```

确保 Agent 进程提供真实且已存在的项目路径，并在同一环境下启动 Cline。示例策略为三个项目分别配置 allow、deny、ask，未命中路径规则时拒绝该工具。实际 MCP 工具入参保持原样。

项目级检查依据 Agent 进程提供的项目路径。代码实际访问的文件由执行环境自身的权限控制。

主要调用链、具体修改和接入步骤见 [run_code 项目权限检查](docs/run-code-project-policy.md)。测试位于 `test/run-code-project.test.ts`。

## 工具安全评测

[真实模型端到端评测](docs/real-model-evaluation.md) · [人工怎么加一条用例](docs/real-model-evaluation.md#人工怎么加一条用例) · [真实模型报告](docs/real-model-report.md) · [交给内部 Agent 的适配任务](docs/real-model-evaluation.md#直接交给内部-agent-的任务)

评测脚本、103 条用例、适配器模板、独立测试目录及接入指南见 [evaluation/](evaluation/README.md)。本地报告和目标环境配置保存在评测目录下的忽略路径，使用本仓库维护评测源码。

[业界评测调研原文](evaluation/README.md#业界评测调研原文) · [单轮与多轮对话评测方案](docs/conversation-evaluation.md) · [用例集](evaluation/conversations.yaml) · [实测报告](docs/conversation-report.md) · [漏拦对照实验](docs/conversation-control.md)

## 开发实践

[Cline 开发与评测实践手册](docs/development-playbook.md) 提供代码定位、React 前端、i18n 本地化、评测接入及小步开发的实践步骤和提示词。

## Git 内容检查

仓库提供 `.githooks/` 下的本地检查钩子。提交前检查暂存区和提交说明，推送前检查准备推送的历史版本、文件名、分支名及文件内容。命中本地词表时中止操作。

新克隆的工作区需要配置本地词表并启用钩子：

```bash
cp /path/to/local-terms.txt "$(git rev-parse --git-path content-check-terms.txt)"
git config --local core.hooksPath .githooks
python3 -B scripts/check-repository-content.py history
```

词表使用 UTF-8，每行一项，存放在 Git 本地数据目录。内容检查支持忽略大小写和 Unicode 规范化。词表中的内容不会随仓库提交。

## 许可证

MIT，见 [LICENSE](LICENSE)。
