---
id: task-097
title: 一次性子助手（内存短跑，结果回父级）
status: done
depends_on: [task-096]
created: 2026-11-26
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

用户 t1231–t1234 要求增加一种很薄的一次性子助手：把它当成一次后台 tool call，而不是再登记长期任务。现有 `delegate_task` 会建立持久任务、固定负责人和跨天跟进；短活（分头读几份材料再汇总、工人请助手核对引用）用这套会偏重。Worker 白名单里也没有派助手的工具。

已拍板形状（不得加回用户明确不要的边界处理）：

- 不进长期任务体系：无标题、固定负责人、跨天跟进或完整版本交付；不建 Task，不占用 `WORKER_LIMIT=5` 的座位。
- 调用后立即返回「已经开始」和内存短 id；结束后把结果送回**派出它的父级**（秘书或那个 Worker）。
- 秘书和 Worker 都能派；子助手自己不能再派，禁止套娃。
- 对话只在内存，不落盘；不做重启恢复、中途取消协议、副作用是否已发生、自动重试。PalBot 退出即结束这些进程，内存对话消失。
- 结果只要子助手最后一句回复；失败就把失败原因告诉父级，由父级决定要不要再派。程序不自动重试，也不判断上次有没有改过文件。

本卡与 [task-098](task-098.md)、[task-099](task-099.md) 同一批，但是三条细竖线，不要耦成一个模块或一个大类。若同一会话实施，必须按 097→098→099，后卡建立在前卡已有接口上，不要三卡并行改设计。本卡不要做定时任务、TTS、记忆、压缩或任务删除。

当前核对基线 `0e8513641903eb0198f44606ab137559a5cb71cd`：

- 工人工具白名单：`read_file, write_file, edit_file, run_shell, job_list, job_output, job_kill, web_search, web_fetch`。依据：`tool_context.py` 的 `WORKER_FILE_TOOLS`，`tools.py` 的 `JOB_TOOLS` / `WORKER_TOOL_NAMES` / `execute_worker_tool`。没有 `send_user_message`、`send_user_file`，也没有秘书任务工具。
- 真正能叫醒秘书或工人的是 SQLite Agent Inbox，不是旧的内存 `TaskInbox`。`record_job_result`（`task_messages.py`）要求已有 `shell_jobs` 行，且属主来自该作业和班次，**不能原样挪用**。
- 秘书 Inbox：`AgentInbox(store)`，`recipient_id="secretary"`，不绑定班次。生产者写入后调用 `Runtime.wake_inbox()`（只是 `self._wake.set()`）。秘书循环在回合外领取 `pending()`，当前回合结束才会开始下一轮；连续纯通知受 `MAX_NOTIFICATION_WAKES=5` 与 `INBOX_COOLDOWN=60s` 约束（`runtime.py` 的 `_pending_v1` / `_accept_v1`）。
- 工人 Inbox：`AgentInbox(store, f"worker:{sub_id}", run_id=run_id)`，见 `worker_runtime.py` 监督循环。后台作业完成后，`SharedShellJobs` 在事务内 `record_job_result`，若 `run_id` 非空则调用 `jobs.wake_worker(run_id)`（装配为 `V1TaskDispatch.notify_input`），由该班监督器 `notify_input` 向控制套接字写一字节；工人 `worker_main.listen` 置位后，`final` 若发现 `inbox.pending()` 会返回 `action=input`，再 `rpc("inbox")` 领取。`begin_finishing` 和班次结算目前只把 `instruction`、`job_result` 视为仍待处理的工人输入。
- `agent_messages.kind` 有 CHECK，当前允许 `user_input, instruction, run_result, job_result, control, run_started`。`V1_SCHEMA_VERSION = 11`。已有库版本必须精确等于当前版本才能打开，本卡若新增 kind，必须做 11→12 兼容迁移，否则用户已有账本无法打开。
- `ToolContext` 目前 `role` 只能是 `"worker"`，且必须有 `task_id` / `sub_id` / `run_id`；`SharedShellJobs` 在 `owner` 非空时会按五表班次校验并写入 `shell_jobs`。子助手不得靠登记 Task/Run 去借用这条路径。

## 参考的 OSS 实现

复用 2026-11-26 调研报告（`/workspace/palbot-subagent-cron-tts-research-20261126/report.md` 节 A）已核对的本地树与公开文档，不重新扫全仓。只读参考根 `/Users/zzp/zzp/oss-ref/`：

- OpenCode 后台 `subagent`：`background=true` 立即返回「正在后台跑，完成后会自动通知你，不要轮询」；完成后把子助手**最后一条 assistant 文本**（没有则固定句）注入父会话，失败也是一句状态文本。依据：`packages/core/src/tool/plugin/subagent.ts`、`packages/core/src/session/subagent-completion.ts`。这与「只看最后回复」最接近。不要抄它的会话落盘、follow-up 和 `sessions.resume` 恢复。
- Hermes `delegate_task` 的 `background=true`：立即返回句柄，只有最终摘要回到父级，失败把失败条目返回父级。依据：`tools/delegate_tool.py`。不要抄它把子对话写入 SessionDB，也不抄子助手再委托。
- OpenClaw `sessions_spawn`、Claude Code Agent 工具：父级只看最终文本、后台子助手工具集收窄，形状可对照；其会话落盘、Control UI、恢复、级联停止和存活检测按用户决定不抄。

PalBot 要的是 OpenCode/Hermes 那种薄的后台启动 + 最后文本通知，加上已有 Inbox wake，而不是 OpenClaw 式持久子会话。

## 如何做（技术实现）

### 1. 新后台工具 `spawn_subagent`

给秘书和 Worker 各暴露这一工具，不要复用或扩展 `delegate_task`。

- 必填参数：非空 `instruction`（子助手要完成的短工作，以及希望它最后回复什么）。
- 调用成功时**立即**返回：已开始的说明，以及只存在于本进程内存的短 id。父级继续当前回合，不要同步等子助手跑完。
- 并发已选默认：**进程内同时运行的一次性子助手上限为 3**。这是独立的内存配额，不占五班长期座位，也不与 `MAX_RUNNING_JOBS` 混用。满员时这次调用失败并告诉父级稍后再派，不要排队成长期任务。
- 工作区用**调用方当前工作区**：秘书为 `get_workspace()`，Worker 为该工人的 `ToolContext.workspace`（`repo_path` 或 `task_dir`）。
- 权限与 Worker 默认相同：`permission_mode=turbo`，`sandbox_terminal=False`，安全底线仍走现有 `evaluate`，不额外开 Seatbelt（决定 038）。
- 由 PalBot 主进程启动（秘书路径，或 Worker 监督器经与网页工具同类的可信 RPC）。不要在 Worker 子进程里再拉一套不受 `Runtime.close` 管理的孤儿进程。

### 2. 子助手白名单、循环与内存作业

子助手工具与**当前** Worker 工具相同：

`read_file, write_file, edit_file, run_shell, job_list, job_output, job_kill, web_search, web_fetch`

子助手**没有**：`spawn_subagent`（禁止套娃）、`send_user_message` / `send_user_file`、全部秘书任务工具（含 `delegate_task`、`update_task`、定时与 TTS 工具）。因此工人的 available_tools 是「当前工人工具 + `spawn_subagent`」；子助手的 available_tools 是「当前工人工具」，不要把派助手工具放进与子助手共用的那份名单里。

对话、历史和短跑循环只在内存里做（可复用 `agent_loop`），不写会话 jsonl，不写 SQLite，不建 Task/Run。PalBot 退出时结束这些循环和它仍在跑的命令，内存对话消失，下次启动不恢复、不补发未完成的通知。

子助手自己的 `run_shell` / `job_*` 必须把作业结果交给**这个子助手的循环**。不要写入五表 `shell_jobs`，不要因此创建班次，也不要把子助手自己的作业完成通知误送给秘书或派出它的 Worker。应使用本进程内的内存作业表（类似非 V1 的 `ShellJobs`），退出时一并结束。不得为了借用 `SharedShellJobs` 的班次属主校验而登记假 Task/Run。若复用 `execute_worker_tool` / `ToolContext`，只用内存临时身份，路径指向调用方工作区，且不写入 `tasks` / `task_runs`。

网页工具复用当前 Runtime 已注入的搜索/抓取服务，不要把密钥扩散到新的子进程方案里，也不要新写搜索栈。

无人侧进度面板。父级不要轮询；结果只通过下面的完成通知回来。

### 3. 完成通知：同类系统消息入 Inbox + wake，且必须回到派出它的父级

**不要**调用 `record_job_result`，也不要插入一条假的 `shell_jobs` 再走作业结算。新增与其同形、但不绑定 `shell_jobs` 的写入函数（例如 `record_subagent_result`），在写事务内调用现有 `_insert_agent_message`，事务提交后再 wake。

消息合同：

- `kind`：新值 `subagent_result`。不要伪装成 `job_result`（会误走作业属主校验和「作业 #id」历史标注）或 `run_result`（表示班次已结束）。
- 成功：`content` 必须含子助手**最后一句回复**（`text`），以及短 id、`status`（如 completed）。没有最后文本时用一句明确的空结果说明，不要沉默成功。
- 失败：同样写入 Inbox，`text` 为失败原因，`status` 为 failed。程序不自动重试。
- `dedupe_key`：按该次短跑唯一，例如 `subagent:{id}:terminal`，同一短跑只通知一次。
- `sender_id`：系统侧短跑标识即可（不要写成 user）。
- 父级是秘书：`recipient_id="secretary"`，`run_id` 为空，`task_id` 为空。事务外调用现有 `Runtime.wake_inbox()`。
- 父级是 Worker：`recipient_id=f"worker:{sub_id}"`，`run_id` / `task_id` 为**派出它的那一班**，不得写到秘书 Inbox，也不得写到其他工人。事务外走与作业完成相同的 `V1TaskDispatch.notify_input(run_id)`（即 `jobs.wake_worker`），让该班 `listen` → `inbox.pending` → `rpc("inbox")` 领取。领取后的历史标注沿用 `AgentMessage.history_item` 的 `<task-notification>` 包装，须能区分这是子助手结果/失败，并带上短 id。
- 允许沿用现有 pending/claim、秘书通知冷却和 0.5s 等待，禁止为子助手另做轮询器。这只是结果/失败通知落进 Inbox，不是把子助手对话落盘。

工人作为父级时，还必须把 `begin_finishing` 与班次结算里「仍待处理输入」的 kind 集合纳入 `subagent_result`（今天只含 `instruction`、`job_result`）。否则工人可能在子助手结果尚未领取时 `finishing`，或结算时漏掉这条消息。不要改 `job_result` 必须绑定 `shell_jobs` 的原规则。

秘书说明里现有「`run_started` 是开工通知，`run_result` 或 `job_result` 是结果」应补上：`subagent_result` 是一次性子助手的最后回复或失败，按当前用户目标理解，不要把它当成用户本人口头指示。

### 4. Schema 11→12，且必须能打开已有 v11 账本

`V1_SCHEMA_VERSION` 改为 12。`V1_SCHEMA` 的 kind CHECK 加入 `subagent_result`。`run_id` 约束：父级为秘书时 `run_id` 必须为空；父级为工人时 `run_id` 与 `task_id` 必须都有（可沿用「`run_id` 非空则 `task_id` 非空」的现有 CHECK，并为本 kind 写明两种父级的约束）。

现有 `_open_schema` 对已有库要求版本精确相等。本卡必须增加**一次**兼容迁移，做法对齐 [task-093](task-093.md) 的 10→11：

1. 已有库 `user_version=11`：先核对其结构等于冻结的 v11 schema（把当前 v11 语句冻为常量），再在同一写事务中重建 `agent_messages`（SQLite 不能改 CHECK），复制全部行与 `message_id`，重建索引与外键，`foreign_key_check` 通过后 `PRAGMA user_version=12`。不得丢行，不得改旧 kind/content。
2. 新库直接建 v12。
3. 已有库版本不是 11 或 12 仍按原意拒绝。
4. 打开 v12 后仍走现有完整性核对，期望结构为新 `V1_SCHEMA`。

不要顺便加列或改 tasks / task_runs / shell_jobs 的职责。迁移测试必须用真实临时 SQLite：先按 v11 建库写入旧消息，再以新代码打开，断言版本为 12、旧行仍在、新 kind 可按两种父级插入。

## 要创建或修改的文件

- `src/palbot/tools.py`：注册 `spawn_subagent`；秘书与工人可见，子助手名单不包含它。
- 新建或最小改动的短跑模块（文件名在实施时确定，于本卡备注写明）：内存表、短跑循环、退出清理、并发上限。
- `src/palbot/task_messages.py`：新写入函数；`history_item` 标注 `subagent_result`。
- `src/palbot/task_schema.py` / `src/palbot/task_store.py`：v12 与 11→12 迁移；`begin_finishing` / 结算纳入新 kind。
- `src/palbot/runtime.py`、`src/palbot/worker_runtime.py`、`src/palbot/task_notifications.py`、必要时 `src/palbot/agent.py` / `src/palbot/worker_main.py`：启动短跑、按父级 wake、工人 RPC、说明补句、退出时丢掉内存短跑。
- 定向测试（假模型、临时目录、临时 SQLite，不启产品实例，不碰 `~/.palbot` 真实账本与 `.env`）：立即返回；结果分别回到秘书与**派出它的那个工人**；失败回传；满 3 个并发拒绝；子助手名单无派助手工具；不占五班座位；不写子助手会话盘；不插入 `shell_jobs`；v11 账本可迁移。
- 本卡实施记录与 STATE。保护先有脏项与未跟踪文件。

## 验收标准

| 场景 | 必须观察到 |
|---|---|
| 秘书调用 `spawn_subagent` | 工具结果立即含「已开始」和内存短 id，不等子助手结束 |
| 子助手成功结束 | 秘书 Inbox 收到 `subagent_result`，`text` 为最后一句回复，并 `wake_inbox`；秘书稍后能在回合中看到这条通知 |
| 子助手中途失败 | 同样写入父级 Inbox，正文为失败原因；无自动重试 |
| Worker 派出子助手 | 结果进该班 `worker:{sub_id}` + 该 `run_id` 的 Inbox，并 `notify_input`；秘书 Inbox 没有这条结果 |
| 工人在子助手未返回时试图结束班次 | `begin_finishing` 因 pending `subagent_result` 不能关闸；领取后才可结束 |
| 子助手再调 `spawn_subagent` | 工具不在其名单中，或执行被拒绝 |
| 并发第 4 个 | 调用失败，不启动第 4 个短跑 |
| 五班座位 | 派出子助手不增加活动 Worker，不因座位满而拒绝短跑（仅受上限 3 约束） |
| 落盘 | 无子助手对话会话文件；五表无对应 Task/Run/`shell_jobs` 行；只有 Inbox 里那条结果/失败 |
| 退出 | `Runtime.close` 后短跑结束，重启后不恢复、不补通知 |
| 工作区与权限 | 文件/Shell 落在调用方当前工作区；Turbo 放行日常操作，安全底线仍拒绝 |
| Schema | 新库为 v12；临时 v11 库打开后为 v12，旧消息仍在 |

## 不要做的事

不做重启恢复、中途取消协议、副作用检测、自动重试、给人看的进度面板。不把一次性子助手登记成长期 Task 或占用五班座位。不抄 OpenClaw 的会话落盘、Control UI、级联停止。不把结果一律交给秘书（工人派出时必须回该工人）。不挪用 `record_job_result`。不做定时任务、TTS、记忆、压缩、任务删除，也不要把这三块耦成一个大功能。

保护全部既有 dirty、未跟踪文件和 083 规划。不 commit、不 push，不改 `.env`，不操作真实运行实例与用户账本。测试用假模型和临时目录。

## 备注

- 并发上限 3、工作区用调用方当前目录、权限跟 Worker 默认 turbo、秘书与工人都能派但子助手不能再派，都是已拍板默认，不是待决项。
- 「无需状态管理」只指对话不落盘、不做复杂边界；进程还在跑时，主进程仍需一份极轻的内存表（谁开的、结果往哪送、是否计入并发），以便送回父级和退出时清理。这不是长期任务账本。
- 若同一会话继续 098/099，必须先完成本卡接口（含 v12 与 Inbox 写入/wake），再在其上做定时与语音；不要三卡并行改设计。
- 本轮写卡未实施代码。实施完成后保留工作区待 Mika 审查，不自行 commit/push。

### 2026-11-26 实施记录

- 实际 HEAD `0e8513641903eb0198f44606ab137559a5cb71cd`，与写卡基线一致。
- 补充改动范围：`tool_context.py` 区分子助手内存身份与 Worker 派出权限；`jobs.py` 保证内存 Shell 作业完成通知可在子助手收尾前领取。短跑模块采用 `subagents.py`。

- 秘书和 Worker 注册 `spawn_subagent(instruction)`，由主进程共用三个短跑名额。子助手复用 Worker 的原九工具及 Turbo，只有单独的内存作业表和对话；退出沿用流停止与 Shell 进程组清理。完成通知按原父级写入并唤醒；仍有短跑或未领取结果时原 Worker 不确认结束；原班已结算的迟到通知在原班标记 interrupted。
- `task_schema.py`、`task_store.py`、`task_messages.py` 实施 v11→12 重建迁移与结果分流；`runtime.py`、`task_notifications.py`、`worker_runtime.py`、`worker_main.py`、`agent.py`、`tools.py`、`tool_context.py`、`jobs.py` 和 `subagents.py` 完成接线。测试覆盖秘书/真实临时 Worker、真实临时 Shell 收尾、出错与四号拒绝、五席独立、白名单、工作目录、无子助手会话账本、停止及迁移。
- `sh scripts/test_background_workflow.sh tests/test_subagents.py tests/test_v1_store.py tests/test_worker_tools.py tests/test_task_tool_guidance.py tests/test_v1_worker.py tests/test_v1_runtime.py`：129 通过、0 失败、0 跳过。前两轮各 127 通过、2 失败，修正测试工作区变量名、完成等待和通知闭标签断言后复跑通过。改动 Python 文件的 ruff 通过。使用假 Responses、隔离 HOME/DB、受控真实 Worker/Shell；未验证真实模型或用户实例。
- 合并后的代码复跑和所有隔离夹具的 Worker/Shell 进程见证见 [task-099 的整批复核](task-099.md#整批复核)。
