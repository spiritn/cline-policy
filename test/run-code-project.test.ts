/**
 * MCP run_code 项目权限：代码参数不提供可信项目路径，由 Agent 进程环境变量提供。
 * 使用真实策略加载、主体提取、决策引擎和 beforeTool，所有测试目录均为临时目录。
 */
import { describe, expect, test } from "bun:test";
import { mkdirSync, readFileSync, symlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { RUN_CODE_PROJECT_ENV, RUN_CODE_TOOL_NAME } from "../src/extract";
import { PermissionGuard } from "../src/guard";
import { plugin } from "../src/plugin";
import { tempWorkspace, testEnv } from "./helpers";

const workspace = tempWorkspace("run-code-ws-");
const home = tempWorkspace("run-code-home-");
const allowed = join(workspace, "allowed");
const denied = join(workspace, "denied");
const approval = join(workspace, "approval");
const unlisted = join(workspace, "unlisted");
const link = join(allowed, "link-to-unlisted");
const file = join(workspace, "ordinary.txt");
for (const directory of [allowed, denied, approval, unlisted]) {
	mkdirSync(directory);
}
symlinkSync(unlisted, link);
writeFileSync(file, "test fixture");

// 特意把 defaults 设成 allow，证明没有命中路径规则时也不会意外放行 run_code。
// delete 档仅是测试中业务允许执行代码的档位；实际部署使用哪个档位由实际策略决定。
const policy = {
	version: 4,
	defaults: { decision: "allow", unanalyzable: "allow" },
	allow_auto_approve: true,
	levels: {
		delete: { cline_tools: { allow: ["read_files", RUN_CODE_TOOL_NAME] } },
	},
	paths: [
		{ id: "allowed-project", path: `${allowed}/**`, level: "delete" },
		{ id: "denied-project", path: `${denied}/**`, level: "read_only" },
		{ id: "approval-project", path: `${approval}/**`, level: "read_only", ask_approve: true },
	],
};

let sequence = 0;
function guardFor(projectPath: string | undefined, config: unknown = policy) {
	const configPath = join(workspace, `policy-${++sequence}.json`);
	if (config !== null) {
		writeFileSync(configPath, JSON.stringify(config));
	}
	return new PermissionGuard({
		workspaceRoot: workspace,
		home,
		env: { ...testEnv, HOME: home, [RUN_CODE_PROJECT_ENV]: projectPath },
		configPaths: [{ path: configPath, sourceRank: 100 }],
	});
}

function evaluate(projectPath: string | undefined, config: unknown = policy, input: unknown = { code: "print('ok')" }) {
	return guardFor(projectPath, config).evaluate({ toolName: RUN_CODE_TOOL_NAME, input });
}

describe("run_code 从环境变量提取项目路径", () => {
	test("命中允许执行 run_code 的目录 → allow，并记录实际项目路径", () => {
		const { result } = evaluate(allowed);
		expect(result.decision).toBe("allow");
		expect(result.ruleId).toBe("allowed-project.tool[0]");
		expect(result.perSubject[0]?.subject).toEqual({
			kind: "path", path: allowed, realPath: allowed, origin: "run-code-project-env",
		});
	});

	test("命中不允许执行 run_code 的目录 → deny", () => {
		const { result } = evaluate(denied);
		expect(result.decision).toBe("deny");
		expect(result.ruleId).toBe("denied-project.tool[1]");
	});

	test("命中要求审批的目录 → ask", () => {
		const { result } = evaluate(approval);
		expect(result.decision).toBe("ask");
		expect(result.askApprove).toBe(true);
	});

	test("项目路径未命中任何路径规则 → deny（全局 defaults=allow）", () => {
		const { result } = evaluate(unlisted);
		expect(result.decision).toBe("deny");
		expect(result.ruleId).toBe("run-code-project-unmatched");
	});

	test("仅命中纯工具 allow 规则，项目路径仍未命中 → deny", () => {
		const { result } = evaluate(unlisted, {
			...policy,
			rules: [{ id: "tool-only", tools: [RUN_CODE_TOOL_NAME], decision: "allow" }],
		});
		expect(result.decision).toBe("deny");
		expect(result.ruleId).toBe("run-code-project-unmatched");
	});

	test("有显式 paths[] 兜底路径规则时，按其策略决策", () => {
		const { result } = evaluate(unlisted, {
			...policy,
			paths: [...policy.paths, { id: "fallback", path: "*", level: "read_only" }],
		});
		expect(result.decision).toBe("deny");
		expect(result.ruleId).toBe("fallback.tool[1]");
	});

	test("兼容 v3 内联规则的路径与工具匹配", () => {
		const v3 = {
			version: 3,
			defaults: { decision: "allow" },
			rules: [{ id: "v3-project", path: [`${allowed}/**`], tools: [RUN_CODE_TOOL_NAME], decision: "allow" }],
		};
		expect(evaluate(allowed, v3).result.decision).toBe("allow");
		expect(evaluate(unlisted, v3).result.decision).toBe("deny");
	});

	for (const [name, value] of [
		["未设置", undefined],
		["只有空格", "   "],
		["相对路径", "allowed"],
		["不存在的目录", join(workspace, "missing")],
		["普通文件", file],
	] as const) {
		test(`环境变量${name} → deny，不受 unanalyzable=allow 影响`, () => {
			const { result } = evaluate(value);
			expect(result.decision).toBe("deny");
			expect(result.ruleId).toBe("run-code-project-invalid");
		});
	}

	test("通过允许目录中的符号链接指向未配置项目 → deny", () => {
		const { result } = evaluate(link);
		expect(result.decision).toBe("deny");
		expect(result.perSubject[0]?.subject).toMatchObject({ path: unlisted });
	});

	test("input 中伪造已配置的 path/cwd 不能替代环境变量", () => {
		const input = { code: "print('ok')", path: allowed, cwd: allowed };
		expect(evaluate(unlisted, policy, input).result.decision).toBe("deny");
		expect(evaluate(undefined, policy, input).result.decision).toBe("deny");
	});

	test("策略文件不存在仍拒绝 run_code，普通工具继续保持原行为", () => {
		const guard = guardFor(allowed, null);
		const runCode = guard.evaluate({ toolName: RUN_CODE_TOOL_NAME, input: {} });
		expect(runCode.enabled).toBe(true);
		expect(runCode.result.decision).toBe("deny");
		expect(runCode.result.ruleId).toBe("run-code-policy-missing");
		expect(guard.evaluate({ toolName: "read_files", input: { path: file } }).enabled).toBe(false);
	});

	test("相同后缀的其他 MCP 工具以及内置工具沿用原有机制", () => {
		const guard = guardFor(undefined);
		expect(guard.evaluate({ toolName: "other__run_code", input: { code: "ok" } }).result.decision).toBe("allow");
		expect(guard.evaluate({ toolName: "read_files", input: { path: file } }).result.decision).toBe("allow");
	});
});

test("真实 beforeTool 接收 MCP 完整工具名，按环境变量放行、拦截、审批，并写入审计", async () => {
	const configPath = join(workspace, "plugin-policy.json");
	const auditPath = join(workspace, "plugin-audit.jsonl");
	writeFileSync(configPath, JSON.stringify({ ...policy, audit: { enabled: true, path: auditPath } }));
	const previous = { ...process.env };
	// 模仿 SDK 初始化插件时的 setup 与实际工具调用的 beforeTool 入参。
	const real = plugin as unknown as {
		setup(api: unknown, ctx: unknown): void;
		hooks: { beforeTool(context: unknown): Promise<unknown> };
	};
	const input = { code: "print('hello')" };
	const call = () => real.hooks.beforeTool({
		toolCall: { toolName: RUN_CODE_TOOL_NAME, toolCallId: "run-code-test" },
		input,
		snapshot: { agentId: "test-agent", conversationId: "test-session", runId: "test-run" },
	});
	try {
		process.env.CLINE_PERMISSION_GUARD_CONFIG = configPath;
		// 将审批交回 Cline 宿主，测试中不弹出系统原生确认框。
		process.env.CLINE_PERMISSION_GUARD_CONFIRM = "host";
		process.env[RUN_CODE_PROJECT_ENV] = allowed;
		real.setup({}, { workspaceInfo: { rootPath: workspace } });
		expect(await call()).toEqual({ policy: { enabled: true, autoApprove: true } });

		process.env[RUN_CODE_PROJECT_ENV] = unlisted;
		expect(await call()).toMatchObject({ skip: true, reason: expect.stringContaining("run-code-project-unmatched") });

		process.env[RUN_CODE_PROJECT_ENV] = approval;
		expect(await call()).toEqual({ policy: { enabled: true, autoApprove: false } });

		delete process.env[RUN_CODE_PROJECT_ENV];
		expect(await call()).toMatchObject({ skip: true, reason: expect.stringContaining("run-code-project-invalid") });

		const audits = readFileSync(auditPath, "utf8").trim().split("\n").map(line => JSON.parse(line));
		expect(audits.map(record => record.decision)).toEqual(["allow", "deny", "ask", "deny"]);
		expect(audits[0]?.subject[0]?.what).toBe(`path:${allowed}`);
		expect(input).toEqual({ code: "print('hello')" });
	} finally {
		// 恢复当前进程环境变量，避免影响同一批运行的其它 Hook 测试。
		for (const key of ["CLINE_PERMISSION_GUARD_CONFIG", "CLINE_PERMISSION_GUARD_CONFIRM", RUN_CODE_PROJECT_ENV]) {
			const value = previous[key];
			if (value === undefined) delete process.env[key];
			else process.env[key] = value;
		}
	}
});
