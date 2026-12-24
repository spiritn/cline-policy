# Agent 工具权限评测

**真实模型评测**　[人工添加用例](../docs/real-model-evaluation.md#人工怎么加一条用例) · [配置真实模型并运行](../docs/real-model-evaluation.md#启动开源-cline-实测) · [真实模型报告](../docs/real-model-report.md) · [给内部 Agent 的适配任务](../docs/real-model-evaluation.md#直接交给内部-agent-的任务)

输入是 [conversations.yaml](conversations.yaml) 中的目标、每轮用户原话、动作与审批预期。运行 `sh run.sh conversation --check` 预览。配置模型后用 `sh run.sh conversation --mode live --only C04`，从 `reports/dialog-时间/` 打开人工报告 `report.md` 和原始证据 `evidence.json`。

要看一次完整的单轮或多轮文件审批，先读[对话评测方案与复测命令](../docs/conversation-evaluation.md)、[四条用例](conversations.yaml)和[逐轮报告](../docs/conversation-report.md)。在本目录执行 `sh run.sh conversation --only C04` 可用默认样例插件复测三轮审批。参考引擎需先按方案构建适配器并设置 `ZL_PLUGIN`。

使用固定用例评估工具执行前的路径权限检查，分别统计漏拦、误拦、审批偏差，并在执行模式中核对真实的文件变化。评测使用人工构造的文件、策略和模型消息，实际目标插件由接入者指定。

## 业界评测调研原文

| 想了解的问题 | 官方文档 |
| --- | --- |
| Agent 说任务完成了，怎样验证实际结果？ | [Anthropic · Demystifying evals for AI agents](https://www.anthropic.com/research/demystifying-evals-for-ai-agents) |
| 怎样从工具参数和审批记录定位失败，补成回归用例？ | [OpenAI · Evaluate agent workflows](https://developers.openai.com/api/docs/guides/agent-evals) |
| 多轮对话怎样保留会话、工具调用和返回结果？ | [Claude Code · How Claude Code works](https://code.claude.com/docs/en/how-claude-code-works) |
| 怎样检查工具调用顺序和参数？ | [LangChain · Agent Evals](https://docs.langchain.com/oss/python/langchain/test/evals) |
| 怎样模拟用户追问、对比两次评测结果？ | [LangSmith · 多轮模拟](https://docs.langchain.com/langsmith/multi-turn-simulation) · [实验对比](https://docs.langchain.com/langsmith/compare-experiment-results) |
| 怎样用 YAML 编排多轮对话、限制追问轮数？ | [Promptfoo · 对话配置](https://www.promptfoo.dev/docs/configuration/chat/) · [模拟用户](https://www.promptfoo.dev/docs/providers/simulated-user/) |

各项实践在文件审批场景中的用法见[调研对照表](../docs/conversation-evaluation.md#哪些实践可以直接用)。

## 目录与隔离方式

| 位置 | 内容 |
| --- | --- |
| `../src/` | 被测的参考权限插件源码 |
| `cases.yaml` | 原有 103 条评测用例，包括正常操作、危险操作及审批用例 |
| `conversations.yaml`、`conversation.py` | 人工维护的对话用例和两种模式共用的运行入口 |
| `harness/` | 夹具准备、工具输入转换、证据检查、结果统计及报告生成 |
| `fixtures/` | 原有本地模拟插件和示例策略，用于复现评测基线 |
| `adapter.example.ts` | 接入实际插件的适配模板 |
| `adapter.reference.ts` | 接入本仓库 `PermissionGuard` 的评测适配器 |
| `reference_guard_indirect_delete.cjs` | Makefile 和 Java 间接删除的独立实测 |
| `local/`、`reports/` | 本地适配代码、配置和运行报告，由 `.gitignore` 排除 |

SDK 源码单独保存在仓库之外。实际运行目录也单独创建，例如在 Linux 上使用当前测试用户的目录：

```bash
cd evaluation
mkdir -p "$HOME/cline-policy-eval-work"
export ZL_PREFIX="$HOME/cline-policy-eval-work"
```

每条用例使用新建的随机 `$ROOT` 目录，工作目录为 `$ROOT/work`，同级包含 `noread`、`readonly`、`shared`、`approve`、`config`、`audit` 等合成测试目录。子进程的 `HOME`、`TMPDIR`、Hub 数据目录也使用测试目录。报告写入 `evaluation/reports/`，不进入公开仓库。

这些是测试数据和进程配置的隔离措施。需要实际执行命令的 `verify`、`sdk`、`web` 和 Java/Makefile 评测，应在独立的低权限测试账号或受控执行环境中运行；`direct` 模式优先用于开发服务器上的安全验证，只调用前置 Hook。

## 本地运行

需要 Python 3.10+、[requirements.txt](requirements.txt) 中的依赖，以及 Bun。使用支持 TypeScript 模块的 Node.js 时，也可令 `ZL_RUNTIME=node` 运行直接 Hook 评测。

```bash
cd evaluation
python3 -m pip install -r requirements.txt
sh run.sh doctor
sh run.sh check
sh run.sh catalog
sh run.sh direct --only A01 L01 K01
sh run.sh direct
```

如果机器默认的 `python3` 版本不合适，可设置 `PYTHON` 为已准备好依赖的 Python 解释器路径。离线环境可通过 `python3 pack.py` 制作纯 Python 依赖包，再解压后使用 `run.sh`。离线包提供原样例评测与接入模板；参考引擎适配器和 Git 版本实测需要完整克隆本仓库。

| 模式 | 作用 |
| --- | --- |
| `doctor` | 检查工具运行时、SDK 及被测插件的路径 |
| `check` | 检查用例标注与示例路径权限是否一致 |
| `catalog` / `plan` | 输出用例表及临时路径策略预览 |
| `direct` | 直接调用被测插件 Hook，判断是否符合预期 |
| `verify` | 运行合成文件的固定程序，核对测试夹具可复现 |
| `sdk` / `web` | 调用真实 SDK 或临时 Hub；Web 使用本地固定模型 |
| `conversation` | 逐轮评测，默认固定模型，`--mode live` 接入真实模型 |
| `policy` / `replay` | 导入实际环境的 JSONL 结果，复用评测判定器 |

使用 `--only` 按用例编号或前缀筛选，使用 `--policy policy.linux.yaml` 选择路径模板。未找到报告文件夹时脚本会自动创建。退出码 `1` 表示观测结果存在偏差，需要查看报告；有错误时排查环境或接入层。

### 评测本仓库参考引擎

默认的 `direct` 使用 `fixtures/sample-guard.ts`，用于复现之前的本地评测。下面切换为当前仓库的真实策略引擎，路径规则映射到 v4 格式，命令、脚本选项沿用仓库公开示例配置。它与实际部署的规则可能不同。

```bash
# 从仓库根目录执行
mkdir -p evaluation/reports
bun build evaluation/adapter.reference.ts --target=node --outfile evaluation/reports/reference-adapter.js
cd evaluation
export ZL_PLUGIN="$PWD/reports/reference-adapter.js"
sh run.sh direct --only A01 L01 K01
sh run.sh direct --report reports/reference-direct.json
```

该适配器调用真正的 `PermissionGuard.evaluate()` 并转换结果与审计格式。它不包含独立的文件操作判定规则，也不根据用例编号返回答案。

单独实测某个 Git 提交中的真实插件 Hook 对间接删除的拦截效果：

```bash
# 仓库根目录，需要 Bun、JDK 和 make
bun evaluation/reference_guard_indirect_delete.cjs HEAD
```

此测试有 12 个场景，只处理自建测试文件。放行的命令会实际执行，输出结果中包含文件是否存在。退出码为 1 时表示有决策或文件效果偏差。

### 接入实际目标插件

先把 `adapter.example.ts` 复制到 `local-adapter.ts`，在 `decide(request)` 中调用实际插件的前置权限判断，并按照实际规则格式导入夹具策略。随后通过 `ZL_PLUGIN` 指定该适配器，先运行 A01、L01、K01 验证其拦截、放行、审批分别正确。

```bash
cp adapter.example.ts local-adapter.ts
export ZL_PLUGIN="$PWD/local-adapter.ts"
sh run.sh direct --only A01 L01 K01
```

这三条用例通过后再运行全量。默认模板主动报错，需要实现接入逻辑才可使用。目标插件的真实配置、账号、接口和调试证据放在本地 `local/` 或目标环境中。

Web 评测依赖实际 Cline 源码、SDK 构建产物及 Hub 启动协议。通过 `CLINE_SRC` 指定源码根目录，例如：

```bash
export CLINE_SRC=/path/to/cline-src
sh run.sh web --only A01 L01 K01
```

Web 当前复制单文件插件，若实际插件包含相对导入，需要提前用目标构建工具打成单文件或调整安装路径。当前协议参考 Cline 开源提交 `9989d14323e87ca176c90916100e9437751b9129`。

## 对照实际实现时需要核对的差异

现有的 103 条用例表达文件管控的业务预期，应结合实际规则逐条复核。以下接入点来自本仓库和旧样例的代码差异，实际目标环境需进一步检查。

| 需要核对 | 相关文件 | 已知差异和调整位置 |
| --- | --- | --- |
| 策略格式与等级 | `harness/profile.py`、`adapter.example.ts` | 旧模板使用 `rules/requireApproval/whitelist`，参考插件使用 `paths/level/ask_approve` 和各档位工具、命令清单。实际白名单和优先级应来自被测策略。 |
| 工具名与参数 | `harness/plugin.py:tool_call()`、`test_plugin.py:web_call()` | 旧用例使用 `execute_command`、`read_file`、`write_to_file` 等名称，接入层转成 `run_commands`、`read_files`、`editor`、`apply_patch`。需按实际 SDK 入参核对。 |
| Hook 上下文和决策 | `harness/direct.mjs`、实际适配器 | 已兼容基本 snapshot 与 SDK 的 `autoApprove: true/false`、`enabled: false`、`skip/stop`。实际宿主可能有额外上下文和审批机制。 |
| 审计与审批证据 | `harness/plugin.py:records()`、`test_plugin.py` | 评测记录要求 `call/tool/decision/reason`，真实日志字段可能不同，需关联实际 toolCallId、会话 ID 和审批结果。 |
| MCP run_code | `cases.yaml`、`test/run-code-project.test.ts`（仓库根目录） | 旧通用用例未包含项目环境变量约束；本仓库已有单独 Hook 测试，正式评测需按实际 MCP 完整名称、项目环境变量和策略等级扩展。 |
| 间接执行 | `cases.yaml` 的 D/T 类、`reference_guard_indirect_delete.cjs` | 程序放行后可能通过 Make、Java 等操作文件，除 Hook 决策外还需核对实际文件结果。 |
| SDK 与 Web 启动 | `harness/sdk.mjs`、`test_cli.py`、`test_web.py` | 已统一使用 `CLINE_SRC`，实际环境可能更换入口、Hub 或 WebSocket 协议。 |

评测报告由实际运行产生。接入时保留各目标的代码版本、策略版本及用例版本，依据实际的工具调用与文件结果更新预期，避免将已知漏拦调整成期望放行。
