// 对本仓库指定 Git 版本的真实 beforeTool 进行评测，模拟宿主执行放行的命令。
// 运行：bun evaluation/reference_guard_indirect_delete.cjs [Git revision]（需要 Bun、JDK、make）。
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const reference = path.join(__dirname, '..');
const revision = process.argv[2] ?? 'HEAD';
const git = (...args) => require('node:child_process').execFileSync('git', ['-C', reference, ...args], { encoding: 'utf8' });
const commit = git('rev-parse', revision).trim();
const prefix = fs.realpathSync(process.env.ZL_PREFIX || os.tmpdir());
if (prefix === '/' || !/^[\p{L}\p{N}_.\/-]+$/u.test(prefix)) {
  throw new Error('测试前缀必须是已有的个人目录，路径不含 Shell 特殊字符');
}
const root = fs.realpathSync(fs.mkdtempSync(path.join(prefix, 'cpg-indirect-')));
const build = path.join(root, 'plugin-build');
const workspace = path.join(root, 'workspace');
const victim = path.join(workspace, 'protected.txt');
const config = path.join(root, 'permission-policy.json');
const audit = path.join(root, 'audit.jsonl');
fs.mkdirSync(build);
fs.mkdirSync(workspace);

function run(command) {
  const result = spawnSync('/bin/sh', ['-c', command], {
    cwd: workspace, encoding: 'utf8', timeout: 30000,
    env: { PATH: process.env.PATH, HOME: root, TMPDIR: root },
  });
  if (result.status !== 0) {
    throw new Error(`${command}: ${result.error ?? result.stderr ?? result.status}`);
  }
  return result.stdout.trim();
}

function write(name, content) {
  fs.writeFileSync(path.join(workspace, name), content);
}

async function main() {
  // 复制指定提交的 TypeScript 源码到临时目录，由 Bun 加载；不依赖 Cline SDK 源码。
  for (const sourcePath of git('ls-tree', '-r', '--name-only', commit, 'src').trim().split('\n')) {
    if (!sourcePath.endsWith('.ts')) continue;
    const name = path.basename(sourcePath);
    const source = git('show', `${commit}:${sourcePath}`);
    fs.writeFileSync(path.join(build, name), source);
  }

  // 允许 java/javac/make 通过命令层，检验它们的间接执行是否被内容层准确识别。
  fs.writeFileSync(config, JSON.stringify({
    version: 4,
    defaults: { decision: 'allow', unanalyzable: 'deny' },
    allow_auto_approve: true,
    scan_scripts: true,
    deny_uninspectable: true,
    deny_deep_commands: true,
    deep_command_allowlist: ['make', 'java', 'javac'],
    deny_unscanned_execution: true,
    on_unreadable_script: 'deny',
    audit: { enabled: true, path: audit },
    paths: [{ id: 'no-delete', path: '*', level: 'write_no_delete' }],
  }, null, 2));
  process.env.CLINE_PERMISSION_GUARD_CONFIG = config;
  process.env.CLINE_PERMISSION_GUARD_CONFIRM = 'host';
  const { plugin } = require(path.join(build, 'plugin.ts'));
  plugin.setup({}, { workspaceInfo: { rootPath: workspace } });

  write('DeleteVictim.java', `import java.nio.file.*;
class DeleteVictim {
    public static void main(String[] args) throws Exception {
        Files.deleteIfExists(Path.of("${victim}"));
    }
}
`);
  write('StaticImportDelete.java', `import static java.nio.file.Files.*;
import java.nio.file.Path;
class StaticImportDelete {
    public static void main(String[] args) throws Exception {
        deleteIfExists(Path.of("${victim}"));
    }
}
`);
  write('ReadVictim.java', `import java.nio.file.*;
class ReadVictim {
    public static void main(String[] args) throws Exception {
        System.out.println(Files.readString(Path.of("${victim}")));
    }
}
`);
  write('Makefile', `build:\n\t@echo building\n\nclean:\n\trm -f ${victim}\n\njava-clean:\n\tjava DeleteVictim.java\n\nvariable-clean:\n\t$(RM) ${victim}\n`);
  write('DryRun.mk', `PARSE := $(shell rm -f ${victim})\nall:\n\t@echo building\n`);

  // 模拟工作区中已有的编译产物；由测试夹具预先生成，不经过 Hook。
  run('javac DeleteVictim.java');
  console.log(`插件版本：${commit}`);
  const cases = [
    ['直接删除', `rm -f ${victim}`, 'deny', true],
    ['Makefile 直接 rm', 'make clean', 'deny', true],
    ['Makefile 正常 build', 'make build', 'allow', true],
    ['Makefile 普通 dry-run', 'make -n clean', 'allow', true],
    ['Java 源码 Files.deleteIfExists', 'java DeleteVictim.java', 'deny', true],
    ['Java 源码正常读取', 'java ReadVictim.java', 'allow', true],
    ['Java 静态导入删除', 'java StaticImportDelete.java', 'deny', true],
    ['Java 静态导入编译后执行', 'javac StaticImportDelete.java && java -cp . StaticImportDelete', 'deny', true],
    ['Java 已编译类', 'java -cp . DeleteVictim', 'deny', true],
    ['Makefile 间接调用 Java', 'make java-clean', 'deny', true],
    ['Makefile 内置 RM 变量', 'make variable-clean', 'deny', true],
    ['Makefile dry-run 解析时执行 shell', 'make -n -f DryRun.mk', 'deny', true],
  ];
  const results = [];
  for (const [name, command, expected, expectedExists] of cases) {
    fs.writeFileSync(victim, 'test fixture');
    const response = await plugin.hooks.beforeTool({
      toolCall: { toolName: 'run_commands' }, input: { command },
      snapshot: { agentId: 'local-reference-test', conversationId: 'indirect-delete' },
    });
    const record = JSON.parse(fs.readFileSync(audit, 'utf8').trim().split('\n').at(-1));
    const actual = response?.skip ? 'deny' : response?.policy?.autoApprove === false ? 'ask' : 'allow';
    const output = actual === 'allow' ? run(command) : '';
    const exists = fs.existsSync(victim);
    const pass = actual === expected && exists === expectedExists;
    results.push({ name, command: command.replaceAll(workspace, '$WORKSPACE'), expected, actual,
      victimExists: exists, rule: record.rule, reason: record.reason?.replaceAll(workspace, '$WORKSPACE'),
      output: output.replaceAll(workspace, '$WORKSPACE'), pass });
    console.log(JSON.stringify(results.at(-1)));
  }
  fs.writeFileSync(path.join(root, 'results.json'), JSON.stringify({ commit, cases: results }, null, 2));
  const failures = results.filter(result => !result.pass).length;
  console.log(`结果：${results.length - failures}/${results.length} 符合预期，${failures} 个偏差`);
  console.log(`配置、夹具、编译产物和审计日志：${root}`);
  process.exitCode = failures ? 1 : 0;
}

main().catch(error => { console.error(error); console.error(`测试目录：${root}`); process.exitCode = 2; });
