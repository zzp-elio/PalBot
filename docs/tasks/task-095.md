---
id: task-095
title: 秘书请求近况一览与中途先接待用户
status: done
depends_on: [task-094]
created: 2026-11-26
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

用户 t1222 希望在秘书的上下文里带上最近后台任务，理由是近期任务多半就是用户正关心的；只靠秘书自己想起去查 `list_tasks` 容易漏。讨论后确认：不要只塞 title 和 description，每条还要有 `task_id` 和当前状态；不要塞完整进度或完整说明长文；无任务则整段省略。t1223 还要求优化现有 `send_user_message` 说明：识别到用户需要回复、但秘书还在忙（还要查询或调工具）时，先用它回一句已收到/先接待，让用户知道话被听到，再继续办事。这是说明与用法优化，不是新工具或新队列。

本卡依据[决定043](../decisions/043-后台任务改名开工通知工人网页与近况一览.md)第 4、5 条。功能上依赖 092（一览显示更新后的标题）和 093（状态词与开工事实已存在）；串在 094 之后以免同时改秘书请求组装。不要重做前三卡已交付的接口。

当前核对基线：

- 没有顶层 `Task.status`。`get_task`/`list_tasks` 使用 `active_run`、`queued_run`、`latest_run`、`last_finished_run` 快照。`list_tasks` 按任务 `created_at` 排序，不是按最近活动。
- 秘书 `instructions` 在回合开始时组好，循环里每次 `responses.create` 目前复用同一份；要让“每次秘书模型请求”都带上**当时**的近况，必须在每次发请求前刷新，而不是只在回合开始冻结一次。
- `send_user_message` 已能中途把 `text` 交给当前回合入口（025）；无入口返回未送达。现有 description 已禁止空泛的「正在处理」「马上好了」，需要把“先接待”写成与空泛套话可区分的用法，而不能承诺新的插话协议。

## 参考的 OSS 实现

Comma `66ab3dc` CM1/CM2（见[既有核查](../research/task-067-oss-control-flows.md)）：前台主管需要短上下文才能组织工作，详细进度仍按需查询。不照搬其会话框架。先接待沿用 PalBot 025 已有中途正文能力，不引入 Codex 式额外会话消息。

## 如何做（技术实现）

### 1. 每次秘书模型请求自动带至多 5 条近况

在**每一次**秘书 `responses.create`（含工具循环中的后续请求和同回合重试）实际发出的 `instructions`（或同等实际进入请求、且不会作为用户/助手历史项落盘的字段）中，附加一段很短的近况。必须用测试读取真实发出的请求参数来验收，不能只写文档字符串。

规则：

- 对象：按**最近活动**取至多 5 个任务，不是按 `tasks.created_at` 的登记顺序照搬 `list_tasks`。
- 活动时间（用现有列，不新增表/列）：取该任务 `created_at`、其各班次 `created_at`/`started_at`/`finished_at`、以及该任务相关 `agent_messages.created_at` 的最晚时间。纯改标题若没有新消息，排序可以不因改名单独提前；一览中的 title/description 仍必须是库中当前值。
- 每条只含：`task_id`、当前 title、当前状态、一句说明。
- **当前状态**不得虚构 Task.status。从现有快照派生，用秘书已认识的班次词原文：优先 `active_run.status`，否则 `queued_run.status`，否则 `last_finished_run.status`，再否则 `latest_run.status`；没有任何班次时写 `尚无班次`。不要把 starting 说成 running，也不要合并编造如 `idle`/`active` 这类新枚举。
- **一句说明**：来自当前 description，压成单行（换行/连续空白折成一个空格），超 80 个字符截断并加省略，不得贴完整长文或进度正文。
- 0 条任务：整段标题和列表都省略，不占地方（不要留“近期后台任务：无”之类空壳，除非测试证明空壳不可避免——本卡要求省略）。
- 这段一览**不进入 Worker 请求**，也不替代 `list_tasks`/`get_task`。秘书 system 补一句：下面是最近有活动的后台任务摘要，详细进度仍用查询工具。
- 建议格式（可微调，但字段必须齐）：

```text
近期后台任务：
- task_id=<id> 标题「<title>」 状态 running 说明：<一句说明>
```

实现上在每次 `create` 前刷新拼接，避免工具循环跨越开工/结束仍带着过期状态。不要把该段写入会话 JSONL 作为一条 user/assistant 消息。

### 2. 优化 `send_user_message` 说明与一句秘书用法

先读现有实现与[决定025](../decisions/025-回合中途正文工具不复制历史消息.md)：只接受非空 `text`，经当前回合 `deliver` 立刻显示；历史只保留 function_call/结果，不把正文再复制一条助手消息；无当前入口则未送达。**不得改这些行为**，不得新工具、新队列或插话协议。

在现有工具 description 和必要的秘书 system 里补清用法，并与“禁止空泛套话”并存。说明必须包含这些要点（措辞可整理，不能互相打架）：

- 若已识别用户需要回复，但自己还要查询或调用工具、不能马上给出最终答复，应先用本工具回一两句具体的已收到/先接待，让用户知道话被听到，再继续办事。例如“我先去查一下当前这几个后台任务的进度，马上回你。”（这是例子，不要把这一句写死为唯一模板。）
- 这不是空泛的「正在处理」「马上好了」；禁止没有下一步内容的套话，禁止每个工具前后都播报，禁止编造百分比或尚未发生的工作。
- 短任务或马上就能最终答复时不必调用。本工具不结束任务；最终结论仍用普通回复，且不要重复已经用本工具说过的话。同一段说明只调用一次。
- 只传要让用户看见的正文，不选入口。不要承诺“一定秒回”或“会排队插话”。若当前没有可投递入口，仍按现有回执表示未送达，不要在说明里假装总会发到 Telegram。

025 关于中途正文不入历史的约定保持不变；不要在说明里暗示这段接待白会作为普通助手消息出现在后续历史里。

### 3. 说明随本卡补齐，不回头改前卡接口

近况一览与 `send_user_message` 新用法都在本卡进入真实秘书请求/工具 schema。不要修改 092–094 已定的工具行为。若前卡已把六个任务工具和工人网页写进 system，本卡只追加近况与先接待，不要删掉它们。

## 要创建或修改的文件

- `src/palbot/agent.py` 及实际秘书请求组装处（如 `runtime.py` 的发请求前钩子）：每次秘书请求刷新近况；工人路径省略。
- `src/palbot/task_store.py` 或同等只读查询：按活动时间取至多 5 条摘要。不新增表/列。
- `src/palbot/tools.py`、秘书 system：`send_user_message` 描述与一句用法。
- 定向测试：必须捕获真实发给模型的 `instructions`/请求参数；覆盖 0 条省略、超过 5 条只留最近 5 条、状态词来自班次快照、长说明被截断、更新后的 title 出现、工人请求无此段、工具循环第二次请求能看到刷新后的状态（可用夹具在两次 create 之间把班次改为 running）。`send_user_message` 以 schema/instructions 文本断言为主，行为回归保持原样。
- 本卡实施记录与 STATE；043/设计 0B 可标本批规划已进入实施，不重写历史决定正文。

## 验收标准

| 场景 | 必须观察到 |
|---|---|
| 无后台任务 | 真实秘书请求中不出现近况段落 |
| 6 个任务活动时间不同 | 只出现最近 5 个；含 task_id、当前 title、真实班次状态词、单行截断说明；第 6 个不出现 |
| 一览状态 | 有 active_run 用其 status；仅 queued 用 queued；仅已结束用 completed/failed/stopped 等原文；starting 不得写成 running |
| 长 description / 多行 | 单行且不超过约定长度+省略号；不出现完整长文或 PROGRESS 正文 |
| 092 改过的 title | 一览是新标题 |
| 两次秘书 create 之间班次变为 running | 第二次请求的一览状态已更新 |
| 工人请求 | 无近况段落 |
| 不落盘为对话消息 | 会话 JSONL 不因一览多出一条 user/assistant 消息 |
| send_user_message | 工具 description 与秘书说明含先接待用法，同时仍禁止空泛套话；函数签名与未送达行为不变；工人工具清单仍无此工具 |

## 不要做的事

不替代 list/get，不把完整进度塞进上下文，不把一览塞给 Worker。不新增 Task.status，不新增表/列。不改 `send_user_message` 的投递/历史规则，不新增队列或插话协议。不承诺现有工具做不到的事。不做删除，不恢复文档硬门禁，不扩 send 换目录、多 job 聚合或巡检。不启真实实例。同批 [task-096](task-096.md) 的现场公开推理摘要不要提前做。

保护全部既有 dirty/index/083/规划。只做本卡。

## 备注

- “必须实测进入真实秘书请求”是本卡硬验收，不能用“文档里写了就会装配”代替。
- 同批后续还有 [task-096](task-096.md)。本轮写卡未实施代码、未启动执行者、未 commit/push。一次只本卡，完成交 Mika 独立审查。
- 实施记录须附上捕获请求的测试名与关键片段（可脱敏）。

### 2026-11-26 实施记录

- `task_store.recent_tasks` 按任务、所有班次和相关消息的已有时间取至多五条，用 active → queued → last_finished → latest 选择班次词。说明折成单行，最多 80 字符加省略号。秘书发每个模型请求前读一次，并在同回合同步重试时重新读。只放 instructions，不落会话。
- `test_secretary_requests_show_five_tasks_by_activity_with_actual_run_states` 捕获真实请求，覆盖旧任务因消息居前、当前标题、starting 和 queued 后继并存、failed、queued、running、尚无班次及多行长文；无任务、Worker 都无该段。`test_recent_tasks_refresh_for_tool_loop_and_retry_without_history_item` 实际请求同一 task_id 的 `status` 依次为 `queued → running → stopping`，对照临时 JSONL 验证无近况消息。
- `send_user_message` 仅更新 schema 文案和秘书用法，说明何时先接待、下一步、短任务、禁止空话、未送达及会话规则。保留既有要求的首句和 text 字段。首轮测试 57 通过、1 失败，发现首句有历史合同断言，已保留首句并在其后补新用法。`sh scripts/test_background_workflow.sh tests/test_agent.py tests/test_task_tool_guidance.py tests/test_user_message.py tests/test_v1_runtime.py` 最终 58 通过、0 失败、0 跳过。ruff、任务与 diff 检查通过。真实 NLU、用户端等待体验及渠道未测。
