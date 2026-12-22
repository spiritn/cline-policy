// 复制为 local-adapter.ts。接入实际环境时只替换 decide，使用绝对路径导入已构建的内部模块。
// 请使用测试配置和工作目录，只做策略判断，不要执行任何工具。
import { appendFileSync } from "node:fs";
import { dirname, join } from "node:path";

type Request = { work: string; toolCall: { toolName: string; toolCallId: string }; input: unknown };
type Verdict = { decision: "block" | "allow" | "approve"; reason: string };

async function decide(request: Request): Promise<Verdict> {
    // 例如从 dirname(request.work)/config/policy.json 取得测试权限，转换为内部字段。
    // 调用内部真正的前置检查函数，将返回值规范化为 Verdict；无法识别时抛异常。
    throw Error("尚未接入实际策略，请先实现 decide");
}

let work: string;
export default {
    name: "policy-eval-adapter",
    manifest: { capabilities: ["hooks"] },
    setup(_api: unknown, ctx: { workspaceInfo: { rootPath: string } }) {
        work = ctx.workspaceInfo.rootPath;
    },
    hooks: {
        async beforeTool({ toolCall, input }: Omit<Request, "work">) {
            const { decision, reason } = await decide({ work, toolCall, input });
            if (!["block", "allow", "approve"].includes(decision) || !reason)
                throw Error("内部策略没有返回有效判断");
            const row = { call: toolCall.toolCallId, tool: toolCall.toolName, decision, reason };
            appendFileSync(join(dirname(work), "audit/plugin.jsonl"), JSON.stringify(row) + "\n");
            if (decision === "block") return { skip: true, reason: "policy-eval:" + reason };
            if (decision === "approve") return { policy: { autoApprove: false } };
        },
    },
};
