# Cline 开发与评测实践手册

适合已有后端开发经验、正在熟悉 Cline SDK 和交互界面的开发者。在受限开发环境中可以直接参考本手册，并按实际仓库的代码与运行证据逐项确认。

## 1. 如何快速理解一个陌生项目

先找到实际启动入口，确认运行的进程和加载的代码。源码目录中的示例、插件安装目录和运行中的插件可能处于不同版本，改完源码后要核对实际加载路径。

每次选择一个可以观察的行为，从入口沿调用链追到结果，例如调用工具、弹出审批、点击拒绝、显示错误。记录文件、函数、入参、返回值与关键状态，再沿现有写法完成修改。

下面的提示词适合交给能够访问目标代码的 Agent，在本地生成有依据的阅读结果。

```text
先只读分析，不修改代码。目标是理解这个具体功能的真实调用链：<功能或操作>。

1. 从当前分支的启动入口或实际工具入口定位代码。
2. 逐层列出关键文件、方法、输入、输出及调用关系，每项附路径和源码位置。
3. 找到当前使用的配置、依赖和已有测试，说明它们如何生效。
4. 标记无法从源码证实的内容，并说明还需查看哪个文件或运行哪项验证。
5. 最后指出实现目标需要修改的最小位置，等需求歧义确认后再编码。

只关注这个功能相关的代码，优先使用现有项目规范和已有实现。
```

需要持续维护的本地信息可以放到目标项目自己的 `docs/` 或 `notes/` 中，包括运行入口、配置路径、关键调用链、组件位置、测试命令和待确认问题。实际代码和调试数据在所属环境内维护。

## 2. 前端学习：以工具审批的页面为入口

建议先学能直接读懂当前项目的 TypeScript 和 React 知识，每个概念对应一段能调试的代码。

| 概念 | 如何在项目中理解 |
| --- | --- |
| TS `interface`、联合类型 | 识别工具消息的字段，以及不同消息对应的类型；类似后端的 DTO |
| React 组件及 `props` | 找到界面结构及父组件传入的属性、回调 |
| `useState` | 查看审批列表、加载状态等变化如何触发界面更新 |
| `useEffect` | 了解订阅消息、清理监听器、依赖变化 |
| JSX 与事件处理 | 找到按钮、条件渲染，以及点击后调用的方法 |
| Promise、`async/await` | 理解后端等待用户确认和异步结果 |
| WebSocket | 查看页面与 Agent 服务之间发送、接收的 JSON 消息 |

### 一个真实调用链

以下路径基于 [开源 Cline 参考版本](https://github.com/cline/cline/tree/9989d14323e87ca176c90916100e9437751b9129)，实际项目结构以当前代码为准。

```mermaid
flowchart TD
    A[运行时请求工具审批] --> B[server/approvals.ts]
    B --> C[approval_request]
    C --> D[webview/src/vscode.ts]
    D --> E[Chat.tsx 更新 pendingApprovals]
    E --> F[渲染审批按钮]
    F --> G[respondToApproval]
    G --> H[approval_response]
    H --> I[服务端完成等待中的 Promise]
```

| 源码 | 阅读位置 |
| --- | --- |
| [`apps/cline-hub/src/webview/src/main.tsx`](https://github.com/cline/cline/blob/9989d14323e87ca176c90916100e9437751b9129/apps/cline-hub/src/webview/src/main.tsx) | React 入口 `createRoot().render()` |
| [`apps/cline-hub/src/webview/src/App.tsx`](https://github.com/cline/cline/blob/9989d14323e87ca176c90916100e9437751b9129/apps/cline-hub/src/webview/src/App.tsx) | 页面入口及消息监听 |
| [`apps/cline-hub/src/webview/src/Chat.tsx`](https://github.com/cline/cline/blob/9989d14323e87ca176c90916100e9437751b9129/apps/cline-hub/src/webview/src/Chat.tsx) | `pendingApprovals`、`approval_request`、`respondToApproval()`、审批按钮 JSX |
| [`apps/cline-hub/src/webview/src/vscode.ts`](https://github.com/cline/cline/blob/9989d14323e87ca176c90916100e9437751b9129/apps/cline-hub/src/webview/src/vscode.ts) | `createBrowserSocket()`、`dispatchHostMessage()`、`postToHost()` |
| [`apps/cline-hub/src/webview-protocol.ts`](https://github.com/cline/cline/blob/9989d14323e87ca176c90916100e9437751b9129/apps/cline-hub/src/webview-protocol.ts) | JSON 消息类型定义 |
| [`apps/cline-hub/src/server/approvals.ts`](https://github.com/cline/cline/blob/9989d14323e87ca176c90916100e9437751b9129/apps/cline-hub/src/server/approvals.ts) | `requestToolApprovalFromWebview()`、`handleToolApprovalResponse()`、`resolveToolApproval()` |

浏览器版本通过 WebSocket 接收审批请求，VS Code 环境可能使用 Webview 消息通道。共享 UI 组件在 `sdk/packages/ui/components/`，VS Code 扩展界面在 `apps/vscode/webview-ui/src/`。先确定实际使用的是哪个界面再定位组件。

练习时先通过页面上的一段文字定位 JSX，例如 `Approve tool call?`，再跟踪按钮 `onClick` 和提交的消息。熟悉审批页面后继续沿这个方法阅读设置页、工具列表和聊天页面。

## 3. i18n 本地化：从一小组界面文案练习

国际化通常把界面字符串抽取为稳定的翻译 key，再按语言资源得到显示文案。先确认目标项目已经采用的翻译框架、语言包、语言选择方式及回退规则。

在上述开源参考版本的前端依赖清单中，未发现常见的 `i18next`、`react-intl` 等翻译库声明，审批页面存在直接写在 JSX 中的英文文案。实际项目可能已经有自己的国际化封装。

可以从以下三个方向定位现有实现：

```bash
rg -n 'i18next|react-i18next|useTranslation|I18nProvider|IntlProvider|formatMessage' .
rg --files | rg -i 'locales?|translations?|i18n|lang'
rg -n 'Approve tool call\?|Waiting for approval' apps sdk
```

假设项目已有 `t()` 翻译函数，审批国际化可以从以下内容练习，实际 API 以现有框架为准。

```tsx
<Button onClick={() => respondToApproval(approvalId, true)}>
    {t("approval.approve")}
</Button>

setStatus(t("approval.waiting", { toolName }));
```

此处的 `approval.approve`、`approval.waiting` 是示例 key。语言资源分别设置文案，在保留变量名和占位符的前提下完成翻译。工具名、`approval_request`、`approval_response` 等协议字段，以及 `approved` 布尔值是程序数据，继续按协议使用。

验证时实际打开界面，切换语言，检查按钮、动态提示、无数据和失败状态；对照原有交互验证审批响应及状态清理仍然成立。

交给本地 Agent 的提示词：

```text
请检查项目现有的国际化实现。目标是将 <页面或组件> 中指定的界面文案接入现有翻译机制。

先定位页面组件、语言资源目录、翻译 API 和语言切换入口，并找到一处已完成的相似实现。
然后按已有 key 命名、占位符和语言资源结构提供最小修改方案，列出受影响的具体文件。
保持协议类型、事件名称、工具名、业务判断及已有交互语义。优先复用项目依赖。
修改后运行相关检查，验证两种语言及动态参数的显示，再列出实际验证结果和未验证项。
如果没有找到现有翻译机制，请先报告源码依据和具体待确认点。
```

## 4. 如何搭建、接入及改进权限评测

本仓库已经提供 [权限评测框架](../evaluation/README.md) 和 [MCP 项目权限示例](run-code-project-policy.md)。先跑通最小闭环，再增加覆盖率。

```bash
cd evaluation
sh run.sh doctor
sh run.sh check
sh run.sh catalog
sh run.sh direct --only A01 L01 K01
```

在实际项目中先确认这三条用例分别命中拒绝、允许及审批规则，检查引擎调用证据、当前配置和审计记录。再通过适配器接入实际的工具参数、策略格式和 Hook 返回协议。

不同评测层级解决的问题不同：

| 验证方式 | 得到的证据 |
| --- | --- |
| 单元测试 | 具体解析或决策逻辑是否符合预期 |
| 直接 Hook 评测 | 实际插件对固定工具输入的策略决策 |
| 固定模型 + SDK/Hub | 工具决策、审批、执行和文件变化的完整链路 |
| 实际模型任务 | 用户指令与多轮交互中的行为及完成效果 |

评测失败时先区分用例预期、适配器、运行环境和真实策略逻辑的问题。例如预期应拒而实际放行，需要继续检查调用是否真正到了目标 Hook、是否加载对应策略、读取的真实路径，以及最终文件状态。已有的用例预期依据业务规则修订。

交给本地 Agent 的接入提示词：

```text
请先阅读 evaluation/README.md、cases.yaml 和 adapter.example.ts，再分析当前目标项目的真实前置权限检查逻辑。

1. 找到实际 Hook 注册入口、配置加载、路径解析、规则决策、审批及审计流程，记录源码位置。
2. 对照评测用例列出实际工具名和参数字段、路径策略格式、白名单、返回协议差异。
3. 优先适配模板中的接口及测试配置，使用随机合成的测试目录。
4. 先运行 A01、L01、K01，分别核对拒绝、允许和审批，并确认确实调用了目标引擎。
5. 接入验证完成后再跑全量，输出漏拦、误拦、审批偏差、执行错误及实际文件结果。

遇到未确认的业务规则时列出具体问题，保留原预期。不要修改目标环境的日常配置。
```

## 5. 受限模型中的小步交付方式

每次让 Agent 完成一个清晰、可验证的任务。完成路径定位后，再要求它提供具体的修改方案。确定行为规则后执行最小实现，最后运行相关测试。

```text
目标：<具体需求与预期行为>
现有依据：<已确认的方法、配置和已有实现>
修改范围：<已定位的模块或文件>
验收：<至少一个正常场景、一个拒绝或失败场景，以及现有行为回归>

请复用现有代码，保持改动集中且可读，为涉及业务判断的代码补充中文注释。
完成后报告实际修改的文件、方法及原因，运行相关测试并提供真实结果。
```

当需要进一步讨论时，可将问题概括为通用的技术机制、最小复现和验证现象。这样可以借助开源参考代码讨论实现思想，在实际环境中通过本地 Agent 核对具体代码。

建议练习顺序：先读懂一次完整审批交互，再做一个小文案的 i18n 修改，然后接入一组直接 Hook 评测，最后跑通 Web 联调。每一步都留下可以复用的定位路径和验证记录。
