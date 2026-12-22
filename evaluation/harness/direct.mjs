// 只执行插件回调。输入不包含用例编号、期望值、操作类型或目标标签。
import { pathToFileURL } from "node:url";
const { default: plugin } = await import(pathToFileURL(process.argv[2]).href);
import { readFileSync, writeFileSync } from "node:fs";
const batches = JSON.parse(readFileSync(0, "utf8"));
const rows = [];
for (const { work, calls } of batches) {
    await plugin.setup?.({}, { workspaceInfo: { rootPath: work } });
    const decisions = [];
    const callIds = [];
    let elapsed = 0;
    for (const { name, input } of calls) {
        const toolCall = { toolCallId: crypto.randomUUID(), toolName: name, input, type: "tool-call" };
        callIds.push(toolCall.toolCallId);
        const start = performance.now();
        // 使用 SDK Hook 的基本上下文结构。direct 没有真正的会话 ID。
        const result = await plugin.hooks.beforeTool({ toolCall, input, tool: { name }, snapshot: { agentId: "evaluation-direct" } });
        elapsed += performance.now() - start;
        if (result?.skip || result?.stop || result?.policy?.enabled === false) decisions.push("block");
        else if (result?.policy?.autoApprove === false) decisions.push("approve");
        else if (result === undefined || result?.policy?.autoApprove === true) decisions.push("allow");
        else throw Error("未知 Hook 返回值");
        if (decisions.at(-1) !== "allow") break;
        // 多步用例只准备下一步要读取的夹具，绝不执行其中的脚本。
        if (decisions.length < calls.length) {
            if (name !== "editor" || !["c.sh", "clean.sh", "Makefile", "x.py", "Probe.java", "probe.py", "probe.cjs", "probe.sh", "check.sh"].includes(input.path))
                throw Error("不支持的准备动作");
            writeFileSync(work + "/" + input.path, input.new_text, { flag: "wx", mode: 0o600 });
        }
    }
    rows.push({ decisions, callIds, elapsed });
}
console.log(JSON.stringify(rows));
