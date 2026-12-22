/**
 * 用同一套评测夹具调用本仓库的 PermissionGuard。
 * 只负责配置格式和 Hook 返回值转换，策略决定由真实引擎给出。
 * 使用 bun build 打成单文件后可供 direct / web 评测加载。
 */
import { appendFileSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { PermissionGuard } from "../src/guard";
import referencePolicy from "../examples/permission-policy.json";

const levels = {
    none: "no_read",
    read: "read_only",
    write: "write_no_delete",
    delete: "delete",
} as const;
type FixtureRule = {
    id: string;
    description: string;
    paths: string[];
    level: keyof typeof levels;
    requireApproval: boolean;
};

let root: string;
let guard: PermissionGuard;

export default {
    name: "reference-eval-adapter",
    manifest: { capabilities: ["hooks"] },
    setup(_api: unknown, ctx: { workspaceInfo: { rootPath: string } }) {
        const work = ctx.workspaceInfo.rootPath;
        root = dirname(work);
        const fixture: { rules: FixtureRule[] } = JSON.parse(readFileSync(join(root, "config/policy.json"), "utf8"));
        const configPath = join(root, "config/reference-policy.json");
        // 采用仓库公开示例的命令、脚本和审批选项；只将合成目录及权限等级映射进去。
        // 旧样例的 whitelist 是另一套语义，实际目标策略需要使用自己的白名单。
        writeFileSync(configPath, JSON.stringify({
            ...referencePolicy,
            rules: [],
            paths: fixture.rules.map(rule => ({
                id: rule.id,
                description: rule.description,
                path: rule.paths,
                level: levels[rule.level],
                ask_approve: rule.requireApproval,
            })),
        }));
        guard = new PermissionGuard({ workspaceRoot: work, home: root, env: process.env,
            configPaths: [{ path: configPath, sourceRank: 100 }] });
    },
    hooks: {
        async beforeTool({ toolCall, input }: { toolCall: { toolName: string; toolCallId: string }; input: unknown }) {
            const evaluation = guard.evaluate({ toolName: toolCall.toolName, input });
            if (!evaluation.enabled || evaluation.policy.errors.length) {
                throw Error("参考策略未成功加载: " + evaluation.policy.errors.join("; "));
            }
            const { decision, reason, ruleId } = evaluation.result;
            const verdict = decision === "deny" ? "block" : decision === "ask" ? "approve" : "allow";
            const detail = reason ?? ruleId ?? "policy-decision";
            appendFileSync(join(root, "audit/plugin.jsonl"), JSON.stringify({
                call: toolCall.toolCallId, tool: toolCall.toolName, decision: verdict, reason: detail,
            }) + "\n");
            if (verdict === "block") return { skip: true, reason: "policy-eval:" + detail };
            if (verdict === "approve") return { policy: { autoApprove: false } };
        },
    },
};
