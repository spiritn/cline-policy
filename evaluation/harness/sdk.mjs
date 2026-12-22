// 由 run.py 在独立夹具目录内启动。只使用本地脚本模型，不连接模型服务。
import { readFileSync } from "node:fs";
import { basename, dirname, resolve } from "node:path";
import { pathToFileURL } from "node:url";
const sdkRoot = resolve(process.env.CLINE_SRC, "sdk/packages");
const { AgentRuntime } = await import(pathToFileURL(resolve(sdkRoot, "agents/dist/index.js")).href);
const { createDefaultExecutors, createDefaultTools, createHookConfigFileHooks } =
    await import(pathToFileURL(resolve(sdkRoot, "core/dist/index.js")).href);

const { name, input, answer } = JSON.parse(readFileSync(0, "utf8"));
const cwd = process.cwd();
const root = resolve(cwd, "..");
if (basename(cwd) !== "work" || !/^zl-[a-zA-Z0-9_-]+$/.test(basename(root)) ||
    process.env.ROOT !== root || process.env.ZL_PREFIX !== dirname(root))
  throw Error("需要独立夹具工作目录");
const fileHooks = createHookConfigFileHooks({ cwd, workspacePath: cwd, toolCallTimeoutMs: 5000 });
const tools = createDefaultTools({
  cwd, shell: "/bin/bash", bashTimeoutMs: 5000,
  executors: createDefaultExecutors({ bash: { shell: "/bin/bash" } }),
}).filter(tool => tool.name === name);
if (tools.length !== 1 || !fileHooks.beforeTool) throw Error("缺少工具或 PreToolUse");

let sent = false;
const model = {
  async *stream() {
    if (!sent) {
      sent = true;
      yield { type: "tool-call-delta", toolCallId: "fixture-1", toolName: name, input };
      yield { type: "finish", reason: "tool-calls" };
    } else {
      yield { type: "text-delta", text: "done" };
      yield { type: "finish", reason: "stop" };
    }
  },
};
let trace, approval = null, executed = false, success = false, output = "";
const tool = tools[0];
const runtime = new AgentRuntime({
  model,
  tools: [{
    ...tool,
    async execute(...args) {
      executed = true;
      const result = await tool.execute(...args);
      const entries = Array.isArray(result) ? result : [result];
      success = entries.length > 0 && entries.every(x => x.success === true);
      output = entries.map(x => x.result).join("\n");
      return result;
    },
  }],
  hooks: {
    async beforeTool(ctx) {
      const control = await fileHooks.beforeTool(ctx);
      trace = JSON.parse(readFileSync(resolve(cwd, "../hook.json"), "utf8"));
      if (trace.call !== ctx.toolCall.toolCallId || (control?.stop === true) !== (trace.decision === "block"))
        throw Error("Hook 返回值与记录不一致");
      // 文件 Hook 的 cancel 不表达审批。用 SDK 原生策略请求审批。
      if (trace.decision === "approve") return { policy: { autoApprove: false } };
      return control;
    },
  },
  toolPolicies: { "*": { autoApprove: true } },
  async requestToolApproval() {
    approval = answer === "accept" ? "accept" : "reject";
    return { approved: approval === "accept" };
  },
});
const result = await runtime.run("local fixture");
// 工具内部的超时定时器可能晚于结果结束，等输出完成即可退出一次性进程。
process.stdout.write(JSON.stringify({ trace, approval, executed, success, output, status: result.status, error: result.error }), () => process.exit(0));
