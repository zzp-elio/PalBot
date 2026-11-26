---
id: task-098
title: 秘书定时任务（落盘规则与进程内调度）
status: done
depends_on: [task-097]
created: 2026-11-26
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

用户 t1233 / t1235 要求做定时任务：对秘书来说就是创建、查看、取消这几个工具，机制已成熟，直接参考开源最简实现，不必从零发明调度语义。路线图里「调研并实现：定时任务」一直未建卡。

需要分清两层：对模型而言，管理规则确是一组 tool；但调度器本身不是 tool。规则要在重启后还在，就必须写到 `~/.palbot`，不能只停内存。到期后由秘书跑一短回合，并把这轮回复发给当前入口的用户。只有 PalBot 进程在跑才会触发；关机或没开着期间到期的，开机后不补跑，只盯下一次。

不要把定时做成长期 Worker，不要占五班座位，也不要把到期执行建成 097 的一次性子助手。本卡可以复用 097 已接通的 Inbox 写入 + wake 通路，但定时与子助手、TTS 仍是分开的能力。

`depends_on` 绑定 097，是因为本卡要再扩展 `agent_messages.kind`（097 将 schema 升到 12），并复用「系统消息入 Inbox + wake」的写法；定时执行本身不是子助手。若同一会话实施，必须按 097→098→099，不要三卡并行改设计。本卡不要做 TTS、记忆、压缩或任务删除。

当前核对基线（097 完成后以当时 HEAD 为准；写卡时源码基线为 `0e8513641903eb0198f44606ab137559a5cb71cd`）：

- 没有 cron 存储、tick 循环或 cron tool。现有「调度」字样出现在长期任务排队回执（`scheduler_ready`），不是日历调度。
- 秘书循环：正在回合中时不会同时再开一轮；回合结束后才领取 Inbox。写入秘书 Inbox 并 `wake_inbox` 后，现有 `_turn` 会把本轮最终回复经 `view.reply` 发给当前入口（TUI / Telegram）。到期执行应走这条路，不要另做一套直接绕过秘书的播报器。
- 可选常驻见决定 035：不承诺睡眠/关机/断网在线。首版只保证进程在跑时触发。

## 参考的 OSS 实现

复用 2026-11-26 调研报告（`/workspace/palbot-subagent-cron-tts-research-20261126/report.md` 节 B）已核对的对照，不重新扫全仓。只读参考根 `/Users/zzp/zzp/oss-ref/`：

- Hermes / Letta Code：落盘规则 + 进程内 tick + 管理 tool。这是本卡要照抄的薄骨架。
- Claude Code 的 `CronCreate` / `CronList` / `CronDelete`、Nanobot cron tool：对模型也是一组 CRUD 工具，可对照界面，不必搬它们的其余运行时。
- OpenClaw：到期若指向当前会话，会等该回合结束后再跑；Gateway 必须运行才触发。这两点与已拍板默认一致，可以对照。不要搬它的 webhook、Gmail、isolated agent、Control UI 或补跑账本。

## 如何做（技术实现）

### 1. 对秘书的三个管理工具

只给秘书：`create_cron`、`list_crons`、`cancel_cron`（名称可微调，须在本卡实施记录写明，且与长期任务工具区分，不要用 `delegate_task` 的语义）。Worker 和一次性子助手都没有这组工具。用户口头说「每早提醒我」，由秘书调用这些工具。

最小字段：

- 创建：非空的到期说明 / 执行提示（到点后秘书这一短回合要做什么）；以及明确的调度，**时区固定为 Asia/Shanghai**。至少支持一次性到期（绝对日期时间）和按 cron 表达式循环。秘书负责把用户的自然语言时间解释成这些明确字段后再写入，调度器不做自然语言解析。
- 列表：返回已保存规则的 id、调度、提示摘要、是否仍启用、下一次预计触发（若能确定）。
- 取消：按 id 停用或删除，之后不再触发。首版不必做暂停/恢复/立即跑一次，除非实现时零成本复用同一存储字段且不扩大产品范围。

无效参数在写盘前拒绝。不要把规则登记成 Task 或 Worker 班次。

### 2. 规则必须落盘，调度器是 Runtime 内的 tick

规则写在 `~/.palbot` 下，JSON 文件或很小的 SQLite 表都可以，选一种并在实施记录写明。只停内存则重启丢失，不允许。不要写入用户工作区，也不要借用五表 `tasks` / `task_runs`。

调度器是 Runtime 内的 tick（间隔不超过 1 分钟），不是模型 tool，也不是系统 crontab / launchd 必选依赖。Runtime 启动后开始，`close` 时停止。时区 Asia/Shanghai。

到期判断与开机不补跑：

- 只有本进程在跑且 tick 看到「现在已到下次触发时间」才执行这一次。
- 关机、没开着、或进程不在期间已经过去的触发，**开机后不补跑**。循环规则按「现在之后的下一次」重算；一次性规则若在停机期间已经过期，标记为错过或取消，不要补执行。
- 不要做复杂 catch-up 账本（避免关机一晚早上连打多次）。

### 3. 到期后叫醒秘书跑一短回合，并把回复发给用户

到期不直接把固定文案发给用户，也不派一次性子助手、不占五班座位。做法：

1. 向秘书 Agent Inbox 插入一条系统消息，`kind` 为新值 `cron_due`（不要伪装成 `user_input` 或 `subagent_result`）。`recipient_id="secretary"`，`run_id` 为空。`content.text` 写明这是哪条规则到期，以及创建时保存的执行提示。`dedupe_key` 须区分同一规则的不同次触发，避免重复插入被当成同一条。
2. 事务外调用现有 `wake_inbox`。若秘书正在回合中，现有循环会等该回合结束再领取；不要另做插队或打断当前回合。允许沿用现有通知冷却和 0.5s 等待，不要为 cron 新增轮询器或绕过冷却的第二套秘书循环。
3. 这一轮秘书按 Inbox 里的提示做事，其最终回复走现有 `view.reply`，发给**当前入口**（TUI 或 Telegram）。不要在调度器里直接 `send_user_message` 绕过秘书。

### 4. Schema 12→13

097 将版本升到 12 并加入 `subagent_result`。本卡把 `V1_SCHEMA_VERSION` 改为 13，kind CHECK 再加入 `cron_due`。必须增加一次兼容迁移，做法对齐 093/097：

1. 已有库 `user_version=12`：核对冻结的 v12 结构，重建 `agent_messages`，复制全部行与 `message_id`，通过外键检查后 `user_version=13`。不得丢行，不得改旧 kind/content。
2. 新库直接建 v13。
3. 已有库版本不是 12 或 13 仍拒绝（不要在本卡再兼容 11→13 的跳级，实施顺序是先 097 后本卡）。
4. 打开后的完整性核对期望新 `V1_SCHEMA`。

`cron_due` 只发给秘书，`run_id` 必须为空。迁移测试用临时 SQLite：先有 v12 库（含 097 的 kind），再以本卡代码打开，断言版本 13、旧行仍在、`cron_due` 可插入。

不要把 cron 规则表塞进五表职责里；规则存储与 Inbox kind 是两件事。

## 要创建或修改的文件

- `src/palbot/tools.py`：三个秘书管理工具；不进入 `WORKER_TOOL_NAMES` 或子助手名单。
- 新建规则存储与 tick 模块（文件名实施时确定，备注写明）：`~/.palbot` 落盘、Asia/Shanghai、不补跑、Runtime 启停。
- `src/palbot/runtime.py`：装配 tick；到期写 Inbox 并 `wake_inbox`。
- `src/palbot/task_schema.py` / `src/palbot/task_store.py` / `src/palbot/task_messages.py`：v13、`cron_due`、历史标注与秘书说明补句。
- `src/palbot/agent.py`：秘书 system / 工具说明写清这是提醒或定期检查，到期会单独开一轮并回复用户。
- 定向测试（临时 `PALBOT_HOME` 或同等隔离目录，假时钟/可注入 tick，假模型，不启产品实例，不碰真实 `~/.palbot` 与 `.env`）：创建/列表/取消；重启后规则还在；到期写入 `cron_due` 并 wake；回合中到期则等回合结束后再跑；停机跨过触发点后启动不补跑，循环规则只盯未来下一次；不建 Task、不占工人座位、不启动 097 子助手。
- 本卡实施记录与 STATE。保护先有脏项。

## 验收标准

| 场景 | 必须观察到 |
|---|---|
| 秘书创建一条一次性规则和一条循环规则 | 落盘成功；列表可见 id、调度、下一次触发；工具回执明确 |
| 取消 | 之后 tick 不再触发该规则 |
| 进程重启 | 规则仍在，内存调度状态按盘上规则恢复；未到点不误触发 |
| 到期且秘书空闲 | Inbox 出现 `cron_due`，秘书跑一短回合，最终回复发给当前 TurnView |
| 到期时秘书正在回合中 | 当前回合不被打断；结束后才领取并跑到期回合 |
| PalBot 未运行期间过期 | 启动后不补跑；一次性规则不再执行；循环规则的下一次在未来 |
| 工人或子助手 | 无这组管理工具 |
| 五表 | 不因定时规则新增 Task/Run，不占 `WORKER_LIMIT` |
| Schema | 新库 v13；临时 v12 库打开后为 v13，旧消息仍在 |

## 不要做的事

不搬 OpenClaw 自动化全家桶（webhook、Gmail、isolated worker、Control UI、补跑账本）。不做立即跑一次/暂停等额外管理面，除非完全不扩大范围。不把定时做成长期 Worker 或一次性子助手。不要在调度器里直接给用户发固定文案而跳过秘书回合。不要做 Auto-TTS 或在本卡接入语音。不做记忆、压缩、任务删除。

保护全部既有 dirty、未跟踪文件和 083 规划。不 commit、不 push，不改 `.env`，不操作真实运行实例与用户账本。

## 备注

- 时区 Asia/Shanghai、进程在才触发、关机不补跑、到期叫醒秘书并回复用户，都是已拍板默认。
- 097 的 Inbox wake 可以复用，但 `cron_due` 与 `subagent_result` 必须是不同 kind，执行路径也不得调用 `spawn_subagent`。
- 若同一会话继续 099，先完成本卡接口再做语音。
- 本轮写卡未实施代码。实施完成后保留工作区待 Mika 审查，不自行 commit/push。

### 2026-11-26 实施记录

- 实际 HEAD `0e8513641903eb0198f44606ab137559a5cb71cd`，工作区承接已通过专项验证的 097（v12）。规则存储与 tick 采用独立 `crons.py`。

- 保留 `create_cron` / `list_crons` / `cancel_cron`。创建填 `instruction` 与二选一的 `at`（上海 ISO 日期时间）或 `cron`（五字段）；规则保存在 `~/.palbot/crons.json`，每 30 秒 tick，取消或错过的一次性规则显示停用。循环按未来时间重新计算。
- `crons.py` 独立管理规则；`runtime.py` 装配启停/到期唤醒，`task_messages.py` 登记 `cron_due`，`tools.py` / `agent.py` 接管理工具及秘书说明。到期在当前回合后另开短回合，经当前 TurnView.reply 回复。五表仅 Inbox 加 kind；`task_schema.py` / `task_store.py` v12→13 保留旧行及消息序号，拒绝直接打开 v11。
- `sh scripts/test_background_workflow.sh tests/test_crons.py tests/test_subagents.py tests/test_v1_store.py tests/test_v1_runtime.py tests/test_v1_entrypoints.py tests/test_task_tool_guidance.py tests/test_v1_worker.py`：150 通过、0 失败、0 跳过，3 条 PTB 既有弃用提示。补入空闲自动 tick 覆盖后，`sh scripts/test_background_workflow.sh tests/test_crons.py`：9 通过、0 失败、0 跳过；改动 Python 文件 ruff 通过。假时钟、假 Responses、两入口替身与新临时库覆盖跨重启跳过、取消、未到期不触发、回合中与空闲到期、迁移和定时独立执行。未验证真实常驻、机器休眠或真实渠道。
- 合并后的代码复跑和所有隔离夹具的 Worker/Shell 进程见证见 [task-099 的整批复核](task-099.md#整批复核)。

### 2026-11-26 合并版启动返修

- 用户报告 Telegram 入口打开 v11 账本时被合并后的 v13 拒绝。此次补齐同次打开按 11→12→13 执行的入口，保留原实施记录。增加 `tests/test_v1_entrypoints.py` 的隔离启动回归，直接覆盖报错的 `open_runtime("telegram")` 路径。

- 更正前文的合并版本开库限制：已有 v11 账本按冻结结构先升 v12、再升 v13，同一次打开用单个事务校验并执行两步。v12 只执行第二步，新库仍直接创建 v13。保留消息正文、ID、高水位、索引和外键。v10 和损坏结构仍拒绝，第二步验证失败会回滚整个升级。
- 修复前用 `sh scripts/test_background_workflow.sh tests/test_v1_entrypoints.py::test_telegram_runtime_opens_existing_v11_ledger` 复现 1 失败，错误为「不支持的 V1 任务账本版本：11」。以真实 v13 路径替换模拟 v12 发布版的测试，覆盖 v11 旧消息与序号、两种新 kind、真实入口保留 Telegram 游标、v12 单步及损坏拒绝。模拟第二步校验失败，确认已到达中间 v12，且退出后原 v11 文件逐字节相同。
- 修复后运行 `sh scripts/test_background_workflow.sh tests/test_v1_store.py tests/test_crons.py tests/test_v1_entrypoints.py tests/test_subagents.py tests/test_v1_inbox.py tests/test_v1_runtime.py tests/test_v1_jobs.py tests/test_v1_worker.py tests/test_v1_workflow.py`，162 通过、0 失败、0 跳过，另有 3 条 PTB 既有弃用提示。ruff、任务一致性和 diff 检查通过。
- 两轮隔离试验见证的 256 个 PID 和 79 个进程组均无残留。真实账本和运行实例未操作。

### 2026-11-26 定时检查与工具说明返修

- 用户确认采用每秒检查一次，并补清模型可见的 `create_cron` 说明。实际 HEAD `50ea8f09bdad76178e42932ef72366f43992f84f`。

- 检查间隔由 30 秒改为 1 秒。工具说明明确一次性只提交 `at`、循环只提交 `cron`，省略字段不传空串或 null。相对时间先查当前时钟再换算，重试前确认仍在未来。定时到期沿用现有秘书 Inbox 与回合流程。
- `sh scripts/test_background_workflow.sh tests/test_crons.py tests/test_v1_runtime.py tests/test_task_tool_guidance.py tests/test_tools.py`，52 通过、0 失败、0 跳过。用生产检查间隔与假时钟验证 10 秒后到期进入秘书回合，检查发给假模型的工具说明，以及空串参数仍被拒绝。真实实例与账本未操作。

### 2026-11-26 单工具 strict 对照试验

- 用户同意只对 `create_cron` 加 `strict: false`，验证请求传递，继续要求另一个调度字段省略。实际 HEAD `0feff33716b9df7bfc18df6c14c83e8c0a0614db`。

- OpenAI SDK 配合 HTTP 替身捕获序列化后的 Responses 请求，确认 `tools` 中 `create_cron` 发送 JSON 布尔值 `false`，仅 `instruction` 在必填列表。调度器验证沿用现有代码，空串占位仍报错。
- `sh scripts/test_background_workflow.sh tests/test_crons.py tests/test_v1_runtime.py tests/test_task_tool_guidance.py tests/test_tools.py`，53 通过、0 失败、0 跳过。覆盖有效省略、拒绝空串和两入口到期流程；ruff、任务一致性与 diff 检查通过。OpenLux 实际是否遵从此选项待实测，真实实例与账本未操作。
- 测试见证的 25 个 PID 和 10 个进程组均无残留。
