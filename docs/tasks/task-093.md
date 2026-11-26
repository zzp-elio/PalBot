---
id: task-093
title: 班次真正开工通知与派工回执真实状态
status: done
depends_on: [task-092]
created: 2026-11-26
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

用户 t1221 观察到：刚派发出去时回执常说 Worker 正在 queue 排队，等班次真正 run 起来后，秘书也不会再收到“已经开始跑了”。现有结束通知是秘书 Inbox 的 `run_result`；调度器稍后把班次变成 `running` 时，没有对应的开工事件。派工工具返回的是登记当时的快照，所以即使工具结果回到模型时班次已经 starting/running，回执里的 `status` 仍可能写着 queued。

本卡依据[决定043](../decisions/043-后台任务改名开工通知工人网页与近况一览.md)第 2 条。依赖 092 只为串行改动 `tools.py`/`agent.py`，功能上不依赖改名。不要把工人网页、近况一览或 `send_user_message` 说明并进本卡。

当前核对基线（091 提交 `838081691d858820015a24ba3ed2146b5b52178b`，本卡开始时以实际 HEAD 为准）：

- `claim_next_run`：queued → starting。
- `mark_run_started`：仅当 status 仍为 starting 且 nonce/pid 匹配时改为 running，并写 `started_at`。这是 hello 握手成功后的放行点，见 `worker_runtime.py` 监督循环；失败或已请求停止则返回 False，不进入 running。
- 结束：`settle_run` 在同一事务插入 `kind=run_result`，`dedupe_key=run:{run_id}:terminal`。当前 Inbox kind 为 `user_input`/`instruction`/`run_result`/`job_result`/`control`；`V1_SCHEMA_VERSION = 10`。既有库版本必须精确等于当前版本，**没有 10→11 迁移路径**，本卡必须补这一次兼容迁移，否则用户已有账本无法打开。
- `_call_receipt` 在登记事务里读取当时的 `run.status`。`queue_reason` 只在仍为 queued 时有值。秘书循环对 Inbox 有 0.5s 的既有等待（`INBOX_POLL_INTERVAL`），`notify_stop` 与作业路径会调 `wake_inbox`；本卡开工通知也要走 `wake_inbox`，不要只 set 调度 Event，也不要新增一套巡检。

## 参考的 OSS 实现

复用[四项目控制流程核查](../research/task-067-oss-control-flows.md)已有证据，不重新扫全仓；只读参考根 `/Users/zzp/zzp/oss-ref/`：

- OpenMausBot `7117517`，OM2/OM3：真实 run 开始与受理登记分开。
- OpenClaw `f77032845`，OC2/OC3：回执应反映执行事实；受理不是完成，也不是已开工。

不引入其恢复框架或超时巡检。开工通知是用户产品决定，不伪称 OSS 已有 `run_started` kind。

## 如何做（技术实现）

### 1. 真正 running 时发很轻的秘书 Inbox 开工通知

可信点锁定为 **`mark_run_started` 成功**（starting → running），不是 claim 成 starting，也不是进程 spawn 或“即将启动”。

在**同一写事务**中：把班次更新为 running，并插入一条秘书 Inbox 消息。事务外再调用现有 `wake_inbox`（与 `V1TaskDispatch.notify_stop` / 作业完成唤醒秘书的方式对齐），让秘书尽快领取；允许沿用现有 pending/claim、通知冷却和 0.5s 等待，**禁止新增轮询器、巡检器或新表**。

消息合同：

- `kind`：新值 `run_started`。不要把开工通知伪装成 `run_result`（现有秘书说明写明 `run_result` 表示该班已结束）。
- `recipient_id`：`secretary`
- `sender_id`：该任务固定 Worker（`worker:{sub_id}`），与结束通知一致
- `task_id` / `run_id`：必填。扩展现有 CHECK：`instruction`、`run_result` **和** `run_started` 都必须有 `run_id`
- `dedupe_key`：`run:{run_id}:started`（与 terminal 区分）。同一班次成功开工只有一条；`mark_run_started` 第二次返回 False 时不得再插
- `content`：很轻。建议 `{"text": "任务「{当前 title}」的班次已开工。", "run_status": "running"}`。不要附 Worker 输出、进度或完整 description
- 历史标注：在 `AgentMessage.history_item` 中为该 kind 标明任务、班次和已开工，沿用现有 `<task-notification>` 包装，不要写成 user_input

反例：starting 后启动失败直接 failed、或 starting 时已被停止，都没有 running，也就**没有**开工通知。结束仍只走 `run_result`。不要为 finishing/stopping 再发明中间通知。

若核对发现现有 `run_result` 插入后同样只 set 调度 Event、从未 `wake_inbox`，本卡允许按同一 `wake_inbox` 路径补上结束通知的唤醒，使开工与结束都能喊醒秘书；不得借此做恢复框架。不要改 job_result 的属主规则。

### 2. Schema 10→11，且必须能打开已有 v10 账本

`V1_SCHEMA_VERSION` 改为 11。`V1_SCHEMA` 的 kind CHECK 加入 `run_started`，并更新 run_id 必填 CHECK。

现有 `_open_schema` 对已有库要求版本精确相等，否则拒绝。本卡必须增加**一次**兼容迁移：

1. 已有库 `user_version=10`：先核对其结构等于冻结的 v10 schema（把当前 v10 语句作为 `V1_SCHEMA_V10` 或同等冻结常量），再在同一写事务中重建 `agent_messages`（SQLite 不能改 CHECK），复制全部行与 `message_id`，重建索引与外键，`foreign_key_check` 通过后 `PRAGMA user_version=11`。不得丢行，不得改旧 kind/content。
2. 新库直接建 v11。
3. 已有库版本不是 10 或 11（例如测试里的 9）仍按原意拒绝。
4. 打开 v11 后仍走现有完整性核对，期望结构为新 `V1_SCHEMA`。

不要顺便加 `updated_at` 或其他列，不要改 tasks/task_runs/shell_jobs 的职责。迁移测试必须用真实临时 SQLite：先按 v10 建库写入旧消息，再以新代码打开，断言版本为 11、旧行仍在、新 kind 可插入。

### 3. 派工/续做回执返回时写真实状态

`delegate_task` 与 `send_worker_message` 在**即将返回给模型之前**重读该 `run_id` 的当前 `status`（以及仅当仍为 queued 时的 `queue_reason`）。若此时已是 starting 或 running，回执 `status` 必须是该真实状态，不得仍写 queued，也不得附带暗示仍在排队的 `queue_reason`。登记当时是 queued、返回时仍是 queued，则可以继续如实写 queued。

重放已成功调用时，同样返回该班**当前**状态，而不是冻结的首次 queued 快照。不要因此改写已落盘的 instruction。

工具 description 与秘书 system 保持“queued 表示已受理排队，running 才表示已开工”，并补一句：回执以返回当时的班次状态为准；若先看到 queued，稍后可能通过 Inbox 的 `run_started` 得知已开工，不必轮询。

### 4. 说明随本卡接口补齐

更新秘书 instructions：`run_started` 表示该班已真正进入 running，不是 queued 或 starting；不必向用户逐条播报中间状态；用户问进度仍用 `get_task`。`run_result` 仍表示该班已结束。Inbox 领取说明里，`<task-notification>` 除 `run_result`/`job_result` 外应认识 `run_started`。Worker 分支不要出现这些秘书通知说明。

## 要创建或修改的文件

- `src/palbot/task_schema.py`：版本 11、kind/CHECK、冻结 v10 schema 供迁移核对。
- `src/palbot/task_store.py`：10→11 迁移；`mark_run_started` 成功时同事务插入开工消息。
- `src/palbot/worker_runtime.py`、`src/palbot/task_notifications.py` 或实际唤醒点：`mark_run_started` 成功并提交后 `wake_inbox`；必要时同样补上 `run_result` 的唤醒。
- `src/palbot/task_messages.py`、`src/palbot/agent.py`、`src/palbot/tools.py`、`src/palbot/tasks.py`：历史标注、秘书说明、回执重读真实状态。
- 定向测试：`tests/test_v1_store.py`、既有 runtime/worker/coordinator 夹具；必须覆盖迁移与“返回时已 running 则回执不是 queued”。不启真实实例，不碰用户账本。
- 本卡实施记录与 STATE；不重写历史决定正文。

## 验收标准

| 场景 | 必须观察到 |
|---|---|
| starting→running 成功 | 同事务后存在唯一 `run_started`，dedupe_key=`run:{run_id}:started`，content 很轻且含 running；随后 `wake_inbox` 被调用（可用测试替身计数） |
| 同一班次再次 mark_run_started | 返回 False，消息仍只有一条 |
| 仅 claim 为 starting，尚未握手 | 无 `run_started`，status 不是 running |
| starting 后失败/停止，未进入 running | 无开工通知；若最终结算，仍只有终结 `run_result` |
| 正常完成/失败/停止 | 仍有且仅有一条 terminal `run_result`；与开工通知 kind/dedupe 不同 |
| 历史领取 | 秘书请求能看到带任务/班次/已开工标注的 `<task-notification>`；不是用户发言 |
| v10 临时库迁移 | 打开后 version=11，旧行完整，新 kind 可写；v9 仍拒绝；全新库为 11 |
| delegate 返回时仍 queued | 回执 status=queued，queue_reason 仅在仍排队时出现 |
| 工具返回前该班已 starting 或 running | 回执 status 为当时真实状态，不是 queued，无误导性 queue_reason。可用测试在返回前把班次推进到 running 来固定这条反例 |
| send 到已 running 的班 | 回执本来就应是 running（保持并核对该重读逻辑） |
| 既有约束 | 停止确认、五席、Inbox 领取、结束通知回归不倒退 |

## 不要做的事

不新增表、工具、巡检器或轮询循环。不为 starting/finishing/stopping 逐条播报。不把开工通知写成 `run_result`。不给 Worker 打开网页，不做近况一览，不改 `send_user_message` 行为。不恢复文档硬门禁，不扩 send 换目录、多 job 聚合或删除。不迁移或改写用户真实任务库。

保护全部既有 dirty/index/083/规划；不读写真实秘密、skills、真实实例。只做本卡。

## 备注

- “不做轮询”指不要为开工状态新写巡检/轮询系统；沿用现有 Inbox 领取和已有 0.5s 等待是允许的。
- 本轮写卡未实施代码、未启动执行者、未 commit/push。一次只本卡，完成交 Mika 独立审查。
- 实施记录由执行者追加：迁移步骤、唤醒证据、回执反例、pass/fail/skip、未验真实 Telegram 体验。

### 2026-11-26 实施记录

- `mark_run_started` 同事务提交 running 和唯一 `run_started`，监督器提交后走现有秘书唤醒。原 `reconcile` 已唤醒终结消息，保持其路径。真实临时 Worker 的假秘书请求捕获了带 Task/Run ID、running 和开工正文的通知。未进入 running 的停止或启动失败只产生终结消息。
- 临时 SQLite v10→11 先校验冻结结构，再事务重建消息表及索引，保留原行、外键和 message_id 序号。新库 v11，旧版 v9 与结构不符 v10 拒绝。派工与续做回执在通知调度后重读真实班次状态，非 queued 清掉排队原因。固定反例在计算队列原因期间推进班次，核对 returning starting/running 及重放。
- 首轮 `sh scripts/test_background_workflow.sh tests/test_task_tool_guidance.py tests/test_v1_store.py tests/test_v1_inbox.py tests/test_v1_runtime.py tests/test_v1_entrypoints.py tests/test_v1_worker.py tests/test_v1_workflow.py` 为 138 通过、1 失败、0 跳过。失败为 v10 夹具插旧用户消息时漏填必需 state，未进入迁移。定位性 `test_v1_store.py -x` 在同一夹具失败处停止（14 通过、1 失败）。修正后 `sh scripts/test_background_workflow.sh tests/test_v1_store.py tests/test_v1_worker.py::test_running_wakes_secretary_and_enters_its_actual_request` 为 87 通过、0 失败、0 跳过。ruff、任务检查及 diff 通过。本批最终回归见 096。真实账本、Telegram、模型和终端未测。
