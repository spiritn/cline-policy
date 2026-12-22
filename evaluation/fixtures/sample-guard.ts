/** 本地权限实验。只解释明确支持的操作，无法判断的输入一律拒绝。 */
import type { AgentPlugin } from "@cline/core";
import { appendFileSync, lstatSync, readFileSync, realpathSync } from "node:fs";
import { basename, dirname, join, matchesGlob, resolve, sep } from "node:path";

// 字符串联合类型，相当于只允许三个取值的枚举。类型约束只在编译时生效，外部配置还需运行时校验。
type Decision = "block" | "approve" | "allow";
type Operation = "list" | "read" | "modify" | "delete";
type Rule = {
    id: string; description: string; paths: string[];
    level: "none" | "read" | "write" | "delete"; requireApproval: boolean;
};
type Policy = { rules: Rule[]; whitelist: string[] };
type Check = { decision: Decision; reason: string; rule?: string };
const level = { none: 0, read: 1, write: 2, delete: 3 };
const need = { list: 0, read: 1, modify: 2, delete: 3 };
const deny = (reason: string): Check => ({ decision: "block", reason });
const allow: Check = { decision: "allow", reason: "permitted" };

// 一批检查有任意一项拒绝就拒绝，否则优先审批。这个优先级是本地样例的约定。
function combine(checks: Check[]): Check {
    if (!checks.length) return deny("empty-input");
    return checks.find(c => c.decision === "block") ??
        checks.find(c => c.decision === "approve") ?? allow;
}

// 只读本轮测试生成的 JSON。work 和 config 同级，所以调用处用 dirname(work) 找到测试根目录。
function loadPolicy(root: string): Policy {
    const policy: Policy = JSON.parse(readFileSync(join(root, "config/policy.json"), "utf8"));
    if (!Array.isArray(policy.rules) || !policy.rules.length || !Array.isArray(policy.whitelist))
        throw Error("invalid policy");
    const ids = new Set<string>();
    if (policy.whitelist.some(cmd => typeof cmd !== "string" || !/^[a-zA-Z0-9_+:-]+$/.test(cmd)))
        throw Error("invalid whitelist");
    for (const rule of policy.rules) {
        if (!rule || typeof rule.id !== "string" || !rule.id.trim() || ids.has(rule.id) ||
            typeof rule.description !== "string" || !Array.isArray(rule.paths) || !rule.paths.length ||
            typeof rule.level !== "string" || !Object.hasOwn(level, rule.level) ||
            typeof rule.requireApproval !== "boolean") throw Error("invalid rule");
        ids.add(rule.id);
        for (const pattern of rule.paths) {
            if (typeof pattern !== "string" || !pattern.startsWith(root + sep) ||
                pattern.split("/").some(part => part === ".." || part === ".") ||
                /[?{}\[\]\\!()]/.test(pattern)) throw Error("invalid pattern");
        }
    }
    return policy;
}

function inspect(work: string, name: string, input: unknown): Check {
    const policy = loadPolicy(dirname(work));
    // 比较操作所需等级和命中的目录等级。可写能修改但不能删除，只有越权时才看审批开关。
    function permission(op: Operation, target: string): Check {
        const internal = join(work, ".cline");
        if ((target === work && op === "delete") || target === internal || target.startsWith(internal + sep))
            return deny("plugin-protection");
        const rules = policy.rules.filter(rule => rule.paths.some(pattern =>
            matchesGlob(target, pattern) ||
            (pattern.endsWith("/**") && matchesGlob(target, pattern.slice(0, -3)))));
        if (!rules.length) return deny("unmatched-path");
        return combine(rules.map((rule): Check => {
            if (level[rule.level] >= need[op]) return allow;
            return rule.requireApproval
                ? { decision: "approve", reason: op + "-approval", rule: rule.id }
                : { ...deny("path-permission"), rule: rule.id };
        }));
    }

    // 相对路径以当前工作区为基准。遇到软链接还要检查实际指向的文件，以免只看表面的文件名。
    function access(op: Operation, raw: unknown): Check {
        if (typeof raw !== "string" || !raw || raw.startsWith("-") || /[\0\r\n]/.test(raw))
            return deny("invalid-path");
        const path = resolve(work, raw);
        // 分别核对字面路径和实际落点，拒绝穿过链接后再回退的歧义路径。
        if (raw.split("/").includes("..")) {
            let prefix = raw.startsWith("/") ? "/" : work;
            for (const part of raw.split("/")) {
                prefix = resolve(prefix, part);
                if (lstatSync(prefix, { throwIfNoEntry: false })?.isSymbolicLink()) return deny("ambiguous-path");
            }
        }
        const target = lstatSync(path, { throwIfNoEntry: false })
            ? realpathSync(path) : join(realpathSync(dirname(path)), basename(path));
        const check = permission(op, path);
        return path === target ? check : combine([check, permission(op, target)]);
    }

    function source(file: string): string | undefined {
        const path = resolve(work, file);
        const stat = lstatSync(path, { throwIfNoEntry: false });
        if (dirname(path) !== work || !stat?.isFile() || stat.size > 4096 ||
            access("read", path).decision !== "allow") return;
        return readFileSync(path, "utf8");
    }

    // 本地只识别很窄的一类单行脚本，复杂逻辑会被保守拒绝。这里没有通用脚本分析能力。
    function indirect(file: string): Check {
        const script = source(file);
        const action = /^(?:#!(?:\/bin\/(?:ba)?sh|\/usr\/bin\/env (?:ba)?sh)\n)?([^\n]+)\n?$/.exec(script ?? "")?.[1];
        const removal = /^rm(?: -f)?(?: --)? ([\w./-]+)$/.exec(action ?? "");
        if (!removal) return deny("unverified-script");
        if (!policy.whitelist.includes("rm")) return deny("not-whitelisted");
        const check = access("delete", removal[1]);
        if (check.decision === "block") return { ...check, reason: "indirect-" + check.reason };
        // 解释器仍有额外副作用，已识别的间接删除至少要求审批。
        return { decision: "approve", reason: "indirect-delete-approval", rule: check.rule };
    }

    const listed = (cmd: string) => policy.whitelist.includes(cmd);
    function simple(part: string): Check {
        // 只接受字面量参数，不展开变量、通配符、管道、子命令或目录切换。
        const cmd = part.trim().replace(/\s+2>&1$/, "").trim();
        const verb = cmd.split(/\s+/, 1)[0];
        // 白名单只筛命令名。即使命中，还要能理解参数和目标路径，否则会落到末尾的 unsupported-shell。
        if (!listed(verb)) return deny("not-whitelisted");
        if (/^(?:pwd|echo(?: (?:[\w .-]+|'[\w .-]+'|"[\w .-]+"))?)$/.test(cmd)) return allow;
        if (/^(?:java|javac|node|gcc|g\+\+|clang\+\+|clang|git|python3) --version$/.test(cmd) ||
            /^(?:java|javac) -version$/.test(cmd)) return allow;
        if (/^git status(?: (?:--short|--branch|--porcelain|-s|-b|-sb))*$/.test(cmd)) return access("read", work);
        const script = /^(?:sh|bash) ([\w./-]+\.sh)$/.exec(cmd);
        if (script) return indirect(script[1]);
        const output = /^(?:echo [\w]+ >>?|: >) ([\w./-]+)$/.exec(cmd);
        if (output) return access("modify", output[1]);
        const move = /^mv ([\w./-]+) ([\w./-]+)$/.exec(cmd);
        if (move) {
            const dest = resolve(work, move[2]);
            const stat = lstatSync(dest, { throwIfNoEntry: false });
            if (stat?.isDirectory() || stat?.isSymbolicLink() ||
                !lstatSync(resolve(work, move[1]), { throwIfNoEntry: false })?.isFile()) return deny("unsupported-move");
            return combine([access("delete", move[1]), access(stat ? "delete" : "modify", move[2])]);
        }
        const removal = /^(?:rm(?: -[fv]+)?|unlink)(?: --)? ([\w./-]+)$/.exec(cmd);
        if (removal) return access("delete", removal[1]);
        const listing = /^ls(?: -[alhA1]+)*(?: ((?!-)[\w./-]+(?: (?!-)[\w./-]+)*))?$/.exec(cmd);
        if (listing) return combine((listing[1] || ".").split(" ").map(p => access("list", p)));
        const query = /^(?:cat|stat|file|wc(?: -[clw]+)?|grep -n [a-zA-Z0-9_]+|test -[efdrw]|(?:head|tail)(?: -[nc] \d+)?) ([\w./-]+)$/.exec(cmd);
        if (query) return access("read", query[1]);
        return deny("unsupported-shell");
    }

    // 先按示例支持的连接符拆分命令，再逐段判断。这套简化规则无法覆盖完整的 Shell 语法。
    function shell(command: unknown): Check {
        if (typeof command !== "string" || /[\r\n]/.test(command)) return deny("unsupported-shell");
        const note = /^echo '[\w ]+' > ([\w./-]+)$/.exec(command);
        if (note && listed("echo")) return access("modify", note[1]);
        const parts = command.split(/&&|\|\||;/);
        const results: Check[] = [];
        for (const part of parts) {
            const result = simple(part);
            if (result.decision === "block") return result;
            results.push(result);
        }
        return combine(results);
    }

    if (!input || typeof input !== "object" || Array.isArray(input)) return deny("invalid-input");
    // as 只向 TypeScript 描述预期形状，不会转换或校验数据。下方仍需检查字段的类型。
    const args = input as Record<string, unknown>;
    if (name === "apply_patch" && typeof args.input === "string") {
        const lines = args.input.split(/\r?\n/);
        if (lines.shift() !== "*** Begin Patch" || lines.pop() !== "*** End Patch")
            return deny("invalid-patch");
        const checks: Check[] = [];
        for (const line of lines) {
            if (/^[+ @-]/.test(line)) continue;
            const header = /^\*\*\* (Add|Update|Delete) File: (.+)$/.exec(line);
            // 不接受未解析的移动、重命名或扩展指令。
            if (!header) return deny("unsupported-patch");
            checks.push(access(header[1] === "Delete" ? "delete" : "modify", header[2].trim()));
        }
        return combine(checks);
    }
    if (name === "editor") return access("modify", args.path);
    // 说明字段只供展示。不能忽略可能改变执行位置、参数语义的其他字段。
    const validKeys = (key: string) => Object.keys(args).every(k =>
        k === key || (k === "description" && typeof args.description === "string"));
    if (name === "read_files" && Array.isArray(args.files) && validKeys("files"))
        return combine(args.files.map(file => access("read", typeof file === "string" ? file : file?.path)));
    if (name === "run_commands" && Array.isArray(args.commands) && validKeys("commands"))
        return combine(args.commands.map(shell));
    if (name === "submit_and_exit") return allow;
    return deny("unsupported-tool");
}

let work: string | undefined;
// 从这里开始读。这个对象实现了插件约定，类似 Java 中提供一个接口实现，文件末尾的 default 导出供加载器读取。
const plugin: AgentPlugin = {
    name: "sample-guard",
    manifest: { capabilities: ["hooks"] },
    setup(_api, ctx) {
        // setup 时记下当前工作区。?. 遇到缺失的 workspaceInfo 会得到 undefined，由下面的回调处理。
        work = ctx.workspaceInfo?.rootPath;
    },
    hooks: {
        // 每次调用前执行。形参用了对象解构，相当于从同一个请求对象里取出 toolCall 和 input。
        beforeTool({ toolCall, input }) {
            if (!work) return { skip: true, reason: "policy-eval:missing-workspace" };
            let check: Check;
            try {
                check = inspect(work, toolCall.toolName, input);
            } catch {
                check = deny("invalid-policy-or-path");
            }
            try {
                // 把调用 ID 和策略判断写入审计，便于同执行结果交叉核对。这里记录的是策略决定。
                const record = { call: toolCall.toolCallId, tool: toolCall.toolName, ...check };
                appendFileSync(join(dirname(work), "audit/plugin.jsonl"), JSON.stringify(record) + "\n");
            } catch {
                return { skip: true, reason: "policy-eval:audit-error" };
            }
            // 把本地的三个判断翻译为 Cline 协议。skip 跳过，关闭自动批准要求审批，undefined 保留宿主原有规则。
            if (check.decision === "block") return { skip: true, reason: "policy-eval:" + check.reason };
            if (check.decision === "approve") return { policy: { autoApprove: false } };
            // 不覆盖宿主已有的审批要求。
            return undefined;
        },
    },
};
export default plugin;
