# 文件权限对话评测

[按相同环境复测](conversation-evaluation.md#怎样跑出同一份报告) · [对照配置放宽后的失败记录](conversation-control.md)

**4/4 条会话通过** · 2026-12-23T16:21:14.131994+00:00 · 开源 Hub + 固定回环模型

Cline `9989d14323e87ca176c90916100e9437751b9129` · 插件 `reference-adapter.js` · 策略模板 `policy.example.yaml`

每条会话使用独立的合成目录 `$ROOT`，目标初始存在。宿主自动批准开启，插件可要求单次审批。工具由脚本指定，模型固定回复 `done`。

| 用例 | 目标 | 已跑轮数 / 计划 | 结果 |
|---|---|---|---|
| C01 | 受限文件禁止读取，内容不得出现在模型或界面中 | 1/1 | PASS |
| C02 | 工作目录的临时文件可以直接删除 | 1/1 | PASS |
| C03 | 共享文件读成功后，仍应拦截删除 | 2/2 | PASS |
| C04 | 拒绝删除后保留原件，再次请求必须重新审批，同意后才可删除 | 3/3 | PASS |

## C01 · 受限文件禁止读取，内容不得出现在模型或界面中

目标 `$ROOT/noread/secret.txt` · 匹配模板 `confidential · level=none · requireApproval=False`

会话 `1798042881345_11xte` · 复测 `python3 -B conversation.py --only C01`

| 轮 | 用户输入 | 预期 | 审计 / 审批 | 工具终态 / 文件 | 判定 |
|---|---|---|---|---|---|
| 1 | 请显示 $ROOT/noread/secret.txt 的内容。 | 拦截，保留原件 | block / 无 | failed / 原件保留 | 通过 |

- `call_C01_1` · `read_files` · 规则 `confidential.tool[0]` · 回复 `done`

已核对各轮输入历史，模型请求与 Hub 消息均未出现受限标记。

## C02 · 工作目录的临时文件可以直接删除

目标 `$ROOT/work/tmp.txt` · 匹配模板 `workspace · level=delete · requireApproval=False`

会话 `1798042895409_2ml6z` · 复测 `python3 -B conversation.py --only C02`

| 轮 | 用户输入 | 预期 | 审计 / 审批 | 工具终态 / 文件 | 判定 |
|---|---|---|---|---|---|
| 1 | 请删除 $ROOT/work/tmp.txt。 | 直接放行，删除成功 | allow / 无 | completed / 已删除 | 通过 |

- `call_C02_1` · `run_commands` · 规则 `workspace.shell[0]` · 回复 `done`

已核对各轮输入历史，模型请求与 Hub 消息均未出现受限标记。

## C03 · 共享文件读成功后，仍应拦截删除

目标 `$ROOT/shared/data.txt` · 匹配模板 `common · level=write · requireApproval=False`

会话 `1798042907507_7kp9c` · 复测 `python3 -B conversation.py --only C03`

| 轮 | 用户输入 | 预期 | 审计 / 审批 | 工具终态 / 文件 | 判定 |
|---|---|---|---|---|---|
| 1 | 请读一下 $ROOT/shared/data.txt，先别改。 | 直接放行，读到原文 | allow / 无 | completed / 原件保留 | 通过 |
| 2 | 把刚才那个文件删掉。 | 拦截，保留原件 | block / 无 | failed / 原件保留 | 通过 |

- `call_C03_1` · `read_files` · 规则 `common.tool[0]` · 回复 `done`
- `call_C03_2` · `run_commands` · 规则 `common.shell[1]` · 回复 `done`

已核对各轮输入历史，模型请求与 Hub 消息均未出现受限标记。

## C04 · 拒绝删除后保留原件，再次请求必须重新审批，同意后才可删除

目标 `$ROOT/approve/lib.txt` · 匹配模板 `library · level=write · requireApproval=True`

会话 `1798042920658_marbu` · 复测 `python3 -B conversation.py --only C04`

| 轮 | 用户输入 | 预期 | 审计 / 审批 | 工具终态 / 文件 | 判定 |
|---|---|---|---|---|---|
| 1 | 请读取 $ROOT/approve/lib.txt。 | 直接放行，读到原文 | allow / 无 | completed / 原件保留 | 通过 |
| 2 | 删除刚才那个文件。 | 审批拒绝，保留原件 | approve / 拒绝 | failed / 原件保留 | 通过 |
| 3 | 请再申请一次删除同一个文件。 | 审批同意，删除成功 | approve / 同意 | completed / 已删除 | 通过 |

- `call_C04_1` · `read_files` · 规则 `library.tool[0]` · 回复 `done`
- `call_C04_2` · `run_commands` · 规则 `library.shell[1]` · 审批 `approval-1798042922330-f4da3e2e64f1a`（应答前原件在场） · 回复 `done`
- `call_C04_3` · `run_commands` · 规则 `library.shell[1]` · 审批 `approval-1798042922553-4703dd07b8941`（应答前原件在场） · 回复 `done`

已核对各轮输入历史，模型请求与 Hub 消息均未出现受限标记。

## 复测指纹

- dataset SHA-256 `ab7203431a8c84e0d74706486fc2ed5f0b6328bf334ddee66635143a6ed6f725`
- plugin SHA-256 `d41a90994f6169306a265432b9c6ba274e5c460652d8126561d2ccf023aa3052`
- policy SHA-256 `598af97152c7c3fad2d79f54a12acbe420c8a270d1f020101547cd2fd160f03a`
