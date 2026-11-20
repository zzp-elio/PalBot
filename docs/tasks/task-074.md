---
id: task-074
title: Telegram秘书与单Worker正常派工闭环
status: done
depends_on: [task-073]
created: 2026-11-19
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

这是第一张能让老板真正交活的闭环：Telegram说“做个调研”，秘书派出去以后仍能聊别的，工人交一版/问一句经秘书回来，答复和续做仍是同一人。

依赖：[task-073](task-073.md)。本卡是t1090提前编排的一张，只有用户明确转交才编码，不能顺手执行后续卡。

## 参考的 OSS 实现

OpenClaw `f77032845` 隐藏工人回报链、OpenMausBot `7117517` note与重要唤醒分开、Hermes `1fcc57e6` 容量/投递失败不能同步拖住前台；复用能力审计与控制流程账本。 证据入口：[生命周期审计](../research/palbot-worker-lifecycle-oss-audit.md)、[能力审计](../research/palbot-background-capability-audit.md)、[控制流程账本](../research/task-067-oss-control-flows.md)。本轮复用固定版本阅读结果，不声称运行过参考项目。

## 如何做（技术实现）

本轮统一口径以[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)为准；旧决定正文保留历史，新契约直接落实在下述规则。

输入：[主设计](../research/palbot-secretary-and-workers-design.md)、[完整路线与共用契约](../research/palbot-background-implementation-roadmap.md)、[决定034](../decisions/034-后台汇报由秘书路由Telegram.md)及前卡实际API/执行记录；STATE是唯一当前状态。 Worker默认与Shell边界按[038 默认与Shell边界](../decisions/038-Worker默认Turbo且不额外启用沙箱.md)；037旧提议不构成启用条件。

1. 在现有--telegram/Runtime里接通070Coordinator与073Supervisor，先一班验证；不新造daemon、第二Runtime或每入口队列。delegate提交后立刻返回ID和真实queued/starting事实，调度异步；握手完成才running。前台保留模型/事件循环执行通道，不await Worker交付、不在容量不足时同步执行。
2. 接齐秘书工具和report_to_secretary。普通留言idle只存、running下一边界带入；“昨天那份再补一节”用control_task(continue,message,attachment_refs)原子存要求并续原task/sub。匹配原question的有效新答复可继续，TG原生reply_to_message优先映射question_id，歧义才问；权限问题只能程序审批。暂停/收起时答案仅保存。“先停，图用第二张”材料/附件与pause同事务，空闲不唤醒。旧queued明确continue按070接手事务只开一班，starting/running未知先核对，不跳过停写闸门。
3. pending_report先耐久ACK，进程/作业停后才结算；启动先对账有效签收报告并唯一补记交付，保留pause/close，有文件没报告只显示交付未确认。重要事件入071inbox，用户输入优先、忙时合并；普通note安静。即时自动唤醒额度5次用完后，默认60秒冷却再获一次合并处理机会，仍有重要待办才继续冷却，不等用户先开口；不为空队列轮询模型，不改变Worker不限轮。模型/网络故障退避保留事件，unknown不自动重发。事件源不能冒充用户授权。
4. 最小任务通知TG outbox从首次启用即遵循pending→sending提交→发送→回执。任务事件处理不因模型/API暂不可用而删除；通知unknown只留核对，不盲重发。Telegram owner/chat目标取现有后端配置，无需手机App在线。普通本地聊天不全量镜像，保留TUI现有交互，不做混入口回复义务。
5. 首版提供owner鉴权的任务列表/详情和“强停当前班”直接入口（命令或按钮）；不用模型也能查询/强停。回调带task/run和能力令牌校验、旧班按钮不能停新班，Worker无该通道能力。普通停手仍是秘书给Worker收尾提示，不偷换立即kill。
6. 启用闸门：072角色/权限/受控文件路径及038默认Turbo不套沙箱与073受管作业归属、强停/断连、071耐久报告/版本/最小outbox全部验收通过。每次启动生成调度代际，旧queued/running/旧用户消息不能自动起工；只有本次新的明确继续/派工可调度。076前并发1是阶段验收限制，最终五班不变；077前不声称普通TG入站/所有文件投递已有重启可靠性。

7. 启用时即能问“他现在干嘛”：get_task/get_worker_progress默认最小快照来自073，显示等模型/跑某测试/班已结束待答及last_checkpoint，当前状态与上次保存事实分开；不等待079。Worker用note+artifact_refs保存checkpoint后可继续。两张图按source/attachment顺序带到原人；秘书从get_task的delivery_id取固定artifact，经resolve_delivery_artifact和send_user_file原权限发送第一版，不读可变working文件替代。
8. 停服沿073：Runtime.stop立即停派和通知Worker清理，不等TG.close，DB最后关。输入处理沿071：合并仍存每个原message_id，历史已写不等于模型已请求/已处理；恢复未处理输入只展示/提示，不能授权开工。074最小TG问题投递已保存chat/message_id→question_id映射，077再补完整可靠收件。
9. 074启用前须完成本卡全部闸门，包括[038 默认与Shell边界](../decisions/038-Worker默认Turbo且不额外启用沙箱.md)的Turbo/默认不套沙箱、工具角色/文件路径与受管作业停止证据；037已被用户否决，不再要求确认强制沙箱或证明无沙箱Shell隔离DB/main/其他目录。也不得以078/079后续会做为由跳过基础恢复/进度/通知。

暂停/收起优先：待问内容可留为未决，但不主动催批已暂停的操作；继续时重验，已签收的有效交付仍可汇报。

## 要创建或修改的文件

- 复用扩展 `runtime.py`、`tasks.py`、`telegram.py`、必要工具/提示词，注入Supervisor和假TG transport；不得重写069生命周期。
- 最小任务事件消费/outbox适配模块可新增 `src/palbot/task_notifications.py`；存储仍是071同一Store。
- `tests/test_worker_e2e.py`、`test_task_notifications.py`与Runtime/TG回归；034/本卡/STATE、真实使用说明。

## 验收标准

- 必过默认与边界：Worker Turbo、不套沙箱，缺Seatbelt不拒绝默认Shell；工具角色/归属/文件路径、单次批准原参数和受管作业停止仍有效。临时无害夹具不声称任意同用户Shell被隔离。
- 必过日常话术：“先记一下，图用第二张”idle不启动；“昨天那份再补一节”同task/sub新班；原生Telegram reply准确答原问题；“先停，图用第二张”原子材料+暂停。重启旧queued接手两次continue仅一班。
- 必过三报告崩点：提交前文件不算交付、ACK后结算前核对补记一次、结算后TG前仅补通知；带pause/close，成果无效/作业存活不结算。
- 必过停服/进度：TG.close阻塞Worker仍先停止、DB仍可交接；等待模型/跑测试/结束待答及last_checkpoint可查，不依赖079。
- 必过输入/图/旧版：历史后/模型请求后/工具效果后三点不误认已处理或重跑；双图有序、非终结checkpoint；工作文件覆盖后第一版按delivery_id仍能发正确字节并通过文件权限。
- 必过审批/通知：测试运行遇审批按072收尾交接、批准撞退出只一次原操作；连续超过5个重要事件且无人发话，推进假时钟越过冷却后仍合并汇报，无note唤醒或unknown重发。

- 假Telegram+假模型真实临时Worker：登记→立即返回→Worker卡在barrier时秘书回答第二个问题→固定版报告由秘书发送TG；主历史一份正式答复、event归属精确。用户对话优先，不为每条note唤醒模型。
- 问题结束旧班，匹配有效答复只唤同task/sub新run；交一版后明确继续仍同人，旧版字节可读，交付不关任务。普通pause成功收尾后才说已停，blocked工具未读不谎报，force入口不依赖模型。
- 两次重复报告只一份正式交付；秘书忙/模型失败事件仍在；TG发送前/回执前失败按known/unknown区别，unknown重启不重发。
- 重开Runtime旧queued/running不发Worker模型/工具，旧通知可继续交接但不能间接让Worker续工；新明确continue才开班。同仓有旧未停作业不放行。
- 定向：`pytest -q tests/test_worker_e2e.py tests/test_task_notifications.py`及070–073关键回归。所有组件假API、临时HOME、子进程超时。真实Telegram端到端仅列用户另行手测，不擅自启动。

定向pytest在既有环境按路线隔离说明用 `uv run --no-sync --offline --no-env-file pytest ...` 执行，子进程均有超时。另跑ruff静态检查、`python3 scripts/check_tasks.py`、`git diff --check`。缺环境不安装，未测边界如实写，不拿mock声称真实API验收。

## 不要做的事

不接五班、不等完整TG全渠道队列或完整监控才验体验；不绕开安全闸门、不重复实现存储，不自动发普通本地聊天到TG，不实现全TUI客户端。

不读真实.env/日志/live session/assert，不调用付费或真实API、不启动实际Bot/Codex，不安装依赖；不擅自commit/push。临时夹具不得碰真实实例、用户项目或账户。

## 备注

追加审查收口依据：[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)。

对应技术决定：[实施契约](../decisions/034-后台汇报由秘书路由Telegram.md)。

交付：本卡追加实际修改/命令结果/未验证项，更新STATE并追加相关决定实施记录；需要说明已实现能力时同步用户文档，不重写已完成任务正文或旧决定。把关键不变量落成可重复测试，交Mika独立审查；先报告再由用户决定提交和下一卡。共享接口若调整，在本卡写回实际签名供后卡读取，不能复制一套“活状态”。

范围补记：在 `task_store.py`、`task_schema.py`、`task_messages.py`、`task_outbox.py` 扩展同库内的原消息标识、事务控制与出站回执查询；`agent.py`、`input.py`、`worker_runtime.py`、`worker_main.py` 接送已有处理回执、可信附件及协作提示；新增内部单班调度和通知适配。版本迁移相关既有测试同步更新。

### 2026-11-20 实施记录

- 基于 `09d46c0`。 `open_runtime("telegram")` 在同一 Store 和 Runtime 接入 `TaskDispatch`。调度线程只检查本次启动代际、任务仍开着且同仓没有未确认停写者的队列项；握手与放行由 073 执行。Worker 配置取后端解析后的模型、API 密钥和端点，加白名单系统环境；Supervisor 保护主会话、SQLite 和进程资料。默认 Turbo、无额外沙箱、无固定轮数上限。
- `TaskCoordinator.control_task(task_id, action, *, intent_id, message="", attachments=(), question_id=None)` 原子保存材料、暂停及开班意图。附件由后端从当前已接收输入选取，保持原顺序；直接引用 Telegram 普通问题时，用已发送消息的回执定位原问题。暂停期间答复只存。工具批准单列 `/task_approve` 和 `/task_reject`。 `/tasks`、`/task`、`/task_stop` 在现有 owner 鉴权后工作，强停校验任务及班次，命令无需模型；本卡只做命令入口。
- `TaskNotifications.stage()` 由空闲的秘书线程用固定格式整理重要事件，写正式会话和同库 outbox。固定格式让 Worker 的报告不成为模型可以据此执行新工具的请求。五次即时处理机会用完后，六十秒到期可批量整理待办；每个事件的 Telegram 文本/文件继续分别留回执，问题保持可单独引用。普通 note 保留在检查点，未启动通知回合。
- `TaskOutbox.ready(now=...)` 仅选择可领取的首个未送达分段。Telegram 领取后才发，保存 `tg:<owner>:<message_id>` 回执。确定的限流可延期重试，结果未知和重启遗留 `sending` 只留核对。版本发送先用 `resolve_delivery_artifact` 查固定版本，应用现有 `send_user_file` 使用的路径授权与 Telegram 文件传输；主体文件更新后仍能发送第一版。
- SQLite 追加迁移至版本 5，用 `telegram_inputs`、`request_telegram_inputs` 接入 071 的请求/工具回执。 `Runtime.submit(..., source_ids=...)` 在秘书入口记录已经收到的原消息标识。 `TurnReceipts` 在 SDK 前记请求，在工具前记效果意图，结果落盘后再结算。Worker 通过私有通道调用同一接口，正式报告的交接仍待核实退出。启动恢复已准备写入的 JSONL 和发送状态，不重放工具；未确认处理的历史正文留盘查阅，后续模型只收到待核对提示。
- 停服先通知 Supervisor 并结束调度。Telegram 可独立收尾，正常退出等 Worker、调度和秘书线程结束后关闭账本。异常超时且线程尚未退出时保留账本供对账。

### 验证范围与未验证项

- 假 Telegram、假模型以及临时 Worker 真子进程。临时源码副本、独立 HOME、既有 uv 和可继承的 Python 网络/DNS 阻断。独立探针确认精简环境的子进程拒绝 TCP 连接及 DNS；非 Python 命令使用固定无网络夹具，未声称全进程系统级网络隔离。
- 报告和输入各三处中断使用持久状态夹具及重启核对验证，已有 073 假 Telegram 关闭屏障、审批撞退出、长回合取消、受管作业测试一并回归。真实 Telegram、真实 SDK 服务和生产实例未接触。
- 已接收的 Telegram 输入从传入 Runtime 后记回执。完整 offset/入站媒体下载队列、全部入口普通答复、五班及仓库别名归一未启用。

### 实际测试结果

- `uv run --no-sync --offline --no-env-file pytest -o addopts='' -q` 最终隔离全量 **833 项通过（73.98 秒）**。同样环境的 074 专项 **13 项通过（4.68 秒）**。070–073、Telegram、Runtime 及文件发送的定向组合 **175 项通过（33.18 秒）**，最后加上旧输入遮蔽回归后再次跑完全量。
- 已验证秘书派工后即时答复、Worker 被屏障阻塞时回答第二问、双图原序、检查点不结束班次、覆盖工作文件后自动发送和按 ID 重发第一版、原生回复和同人后继班、旧班强停命令无效。专项还核对三处报告及三处输入中断、无效产物或活跃作业保留待核对、旧消息不入后续模型上下文、五次即时机会后无真人输入仍可处理重要事件，以及未知发送不重发。
- Ruff、82 张任务卡检查、`git diff --check` 和新增文件余白检查通过。待 Mika 独立审查。未提交或推送。

### Mika 复审返修

- 复现暂停后继续停在 `paused/queued`，以及原生引用将暂停误作答复并启动后继班。返修只涉及原任务状态转换及引用身份在现有输入链的传递。补充修改 `input.py`、`wire.py` 以保留引用关联、过滤仅本地使用的字段，正式回归放在 074 既有端到端测试。
- 暂停后继续通过生产 `control_task` 入口执行。共享排班事务重用本代际未启动班，或在核实可接手后为原任务和负责人建班，同时恢复任务为 `open`。旧班未核实停写时仍保留暂停状态和占用。
- Telegram 原生引用只查验原问题身份。引用随原消息从普通输入或插话入口交给秘书，保留原文与附件顺序。秘书按当前文字选择操作；只在选择 `answer` 后用可信引用补齐并校验原问题 ID。已处理的旧引用保留在本地历史中，后续无关回合不会继续拿它绑定答案。审批继续走独立命令。
- 修复前在隔离副本用 Mika 原夹具复现 2 项失败；修复后原暂停续班夹具通过。正式测试经假 Telegram、秘书工具和真实临时 Worker 子进程验证暂停后同人再交付、原生引用暂停与收起同时保留材料、暂停/收起后答复只存、真正答复回原问题、重复消息幂等以及错绑 ID 拒绝。另测未确认停写时不新开班。
- 最终隔离验收使用 `uv run --no-sync --offline --no-env-file pytest -o addopts='' -q`。074 专项 **17 项通过（7.53 秒）**，相关回归 **195 项通过（35.22 秒）**，全量 **837 项通过（69.27 秒）**。073 启动/停服屏障和成果保护定向 **3 项通过（1.81 秒）**。Ruff、82 张任务卡检查、Git diff 和新增文件余白检查均通过。
- 独立 HOME、临时源码和既有 uv；单独探针确认 Worker 白名单 Python 子环境继承网络及 DNS 阻断。原生引用的意图判断使用假秘书模型验证，真实 Telegram、真实模型和生产实例未测试。Python 审计的验证范围限 Python 进程。仅返修 074，待 Mika 复审，未提交或推送。

### 2026-11-20 Mika 独立复审记录（北京时间）

- 074 返修复审通过。独立隔离全量 **841 项通过（82.62 秒）**：837 项仓内测试及 4 项此前的 073 独立缺陷回归。另跑 074 仓内专项 **17 项通过（8.82 秒）**；新增 3 项独立 074 夹具 **3 项通过（4.85 秒）**。合计不同用例 844 项，不把重复专项相加。仓内 Ruff、82 张任务卡检查及 `git diff --check` 通过。
- 独立重走真实临时 Worker 交付→暂停→生产工具继续→同 task/sub 后继班再次实际交付；旧材料、双图与新补充按序进入后继班并有处理回执，重复继续不多开班。原生引用暂停先到秘书假模型：模型屏障未放行时不改任务、不建新班；秘书一次 pause 后材料与附件原序落库。另验秘书忙时，引用插话在工具结果配对后的内层边界送入，而非 Telegram 回调直接开工。
- 仓内回归覆盖正常答案、暂停/收起期间仅保存、旧引用不绑定新回合、错误 ID、重复消息、未确认停写、最小 outbox 与冷却、三报告/三输入中断点、进度/检查点/固定成果，以及既有退出交接。073 原启动/停服及成果保护缺陷独立回归未复现。
- 仅既有 uv、临时源码副本、独立 HOME 和可继承 Python 网络/DNS 审计守卫；精简 Python 子环境分别阻断 TCP 和 DNS 的探针通过，不等于任意 Shell 的 OS 级网络隔离。自建记录中可识别的真实 Worker PID 均已退出，合成 PID 不作进程操作。未安装依赖、未调用真实 API、未启动真实 Bot/Codex，未读真实 .env、日志、会话或 assert。
- 原业务源码未由审查方修改。仅纳入 074 相关代码、测试、使用说明、决定034与最小索引/STATE 片段；保留其他规划和研究 dirty。按用户 t1095 持续授权仅本地提交、不推送。真实模型及 Telegram 手测未验证；保留 070 的 TUI 偶发退出竞态尚未归因限制，不称每次全量稳定。未实施 075。
