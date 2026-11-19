---
id: task-071
title: 可靠任务交接与版本化成果存储
status: done
depends_on: [task-070]
created: 2026-11-19
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

秘书追加的要求和工人报告不能只在内存中；第一版报告不能在第二版覆盖后只剩一个失效路径。本卡把同一任务的交接证据做好，仍不启动工人。

依赖：[task-070](task-070.md)。本卡是t1090提前编排的一张，只有用户明确转交才编码，不能顺手执行后续卡。

## 参考的 OSS 实现

Hermes `1fcc57e6` 持久完成事件被接收者接纳后ACK，OpenMausBot `7117517` 状态/通知对账，Comma `66ab3dc` 意图与未知效果；见生命周期审计、能力审计与task-067控制流程。 证据入口：[生命周期审计](../research/palbot-worker-lifecycle-oss-audit.md)、[能力审计](../research/palbot-background-capability-audit.md)、[控制流程账本](../research/task-067-oss-control-flows.md)。本轮复用固定版本阅读结果，不声称运行过参考项目。

## 如何做（技术实现）

本轮统一口径以[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)为准；旧决定正文保留历史，新契约直接落实在下述规则。

输入：[主设计](../research/palbot-secretary-and-workers-design.md)、[完整路线与共用契约](../research/palbot-background-implementation-roadmap.md)、[决定031](../decisions/031-后台消息交接与版本化成果.md)及前卡实际API/执行记录；STATE是唯一当前状态。

1. 在070同一Store扩展 task_messages、报告/交付、秘书inbox、outbox表；不要建立第二个DB或另一套任务状态。稳定message/event/delivery ID、task/sub/run、原question、每task单调序号和要求revision作为程序字段。已保存/接收方耐久接受/带入某次模型请求分别记；后者仅表示程序送入，不声称模型理解。
2. 提供 enqueue_task_message、pending/ack、commit_run_report、save_delivery、claim_outbox/complete_outbox 等明确API。Worker报告先存pending_report并耐久ACK，不能在report工具还没返回时就判run已结束；确认进程/所属作业退出后，再把run结束、报告生效与秘书事件同事务提交；重复报告同ID同内容幂等，异参冲突，旧run不能覆盖新run。写前校验task/run关联；输入和结束并发有序提交，不吞掉missed要求。
3. 增加可复用JSONL耐久writer：message_id去重、flush+fsync后ACK，写到一半崩溃仅writer持锁恢复最后坏尾；不改只读者、不把任意中间坏行静默当无事。DB→JSONL双写先意图后目标再ACK，崩在任一点可按ID对账。秘书和Worker会话明确分开，控制数据不塞到产物目录供Shell改。
4. 保存重要checkpoint/delivery固定快照，元数据task/run/requirement_revision/创建者/大小/hash与字节一致；拒绝跨任务/路径逃逸/半写文件。普通workspace可变，重要版必须留可恢复旧字节。文件同步/原子替换完成才提交引用；DB失败留待核对的孤儿对象，不删源产物。配置化临时根/故障注入便于测试。
5. outbox定义 pending/sending/sent/definite_failure/unknown 与每段/文件子回执。sending先提交才调发送；明确未送达才可重试，超时/进程崩溃无法判定记unknown供核对。只交存储/状态机和假transport接口，074接任务通知、077接完整Telegram。
6. 清理API只删已耐久交接且无活引用的临时负载；保留最小幂等回执。Shell旧五分钟TTL适配在073，用该API禁止清掉未接结果。遵循031；069/024现有入口能力不改，不在此卡替换SDK polling。

7. 合并输入保留有序source_message_ids及附件顺序：两张图不得因合并/去重换序。增加输入处理回执（received/history_written/request_started/request_finished/handled），JSONL ACK只代表有历史；每次模型请求保存attempt ID和来源ID，SDK前先写started、回合结果/工具结算和必要出站意图落盘后才handled。错误/取消保留实际状态；副作用另记tool_call意图/结果或unknown，不自动重放。
8. 暴露reconcile_pending_report：启动先核验已ACK的pending_report、原run/所属作业退出与固定成果有效，再唯一补记报告/交付、run结束和秘书事件，保留pause/close。只有产物无报告记“找到产物，交付尚未确认”，不能反过来生成成功报告。已结算未通知复用原event/outbox。
9. checkpoint是非终结操作：report_to_secretary(kind=note,artifact_refs非空)可验证/冻结进度引用并返回checkpoint_id，继续同run；普通note无产物不造交付。get_task按delivery_id返回固定artifact_ref/摘要/hash，后端提供resolve_delivery_artifact(task_id,delivery_id,artifact_id)只读解析，供秘书沿send_user_file原权限检查发送，禁止模型伪造任意路径白名单。

## 要创建或修改的文件

- 扩展 `task_store.py`、`tasks.py`；新建 `src/palbot/task_artifacts.py` 与必要的任务消息模块，不复制通用队列框架。
- 有界适配 `src/palbot/session.py` 的耐久writer/去重接口，保留历史读取兼容。
- `tests/test_task_messages.py`、`test_task_artifacts.py`、`test_task_outbox.py`、会话写入故障测试；031/本卡/STATE。

## 验收标准

- 三个报告崩点：提交前只有文件→交付未确认；ACK后正式入账前→核实退出/固定字节后仅补记一次；结算后TG前→只通知不重结算。各自带pause/close，状态不被恢复open；损坏或所属作业仍活则不结算。
- 输入合并保留两条来源ID/两张图顺序；写历史后、request_started后、工具产生效果后三点恢复均不误标handled、不重放效果或开Worker。
- 非终结checkpoint后同run还能调用工具；新版覆盖working文件，resolve第一版仍返回旧字节；越权delivery/artifact、路径逃逸拒绝。

- ACK前后各注入崩溃再重开，收件不丢、目标只出现一次；DB提交失败/JSONL fsync失败不报已接受，尾部半行可按ID恢复。
- 同task上一班结束与新要求同时提交：两条均保留、报告revision准确；重复/跨task报告拒绝。
- 新版覆盖working/report.md后崩溃，旧delivery仍能按旧hash取到旧字节；坏hash、路径越界、只有文件名无内容均不得完成交付。
- 假发送发生前、明确失败、发送后回执前崩溃分别得到正确状态；unknown重启不重发，分段不把部分成功记全成功。
- 定向：`pytest -q tests/test_task_messages.py tests/test_task_artifacts.py tests/test_task_outbox.py`及session相关回归；不请求网络、不接真实历史。

定向pytest在既有环境按路线隔离说明用 `uv run --no-sync --offline --no-env-file pytest ...` 执行，子进程均有超时。另跑ruff静态检查、`python3 scripts/check_tasks.py`、`git diff --check`。缺环境不安装，未测边界如实写，不拿mock声称真实API验收。

## 不要做的事

不接通Worker、不造全渠道发送器，不以fsync或hash声称远端exactly-once；不为所有工作文件造版本管理，不自动清用户产物。

不读真实.env/日志/live session/assert，不调用付费或真实API、不启动实际Bot/Codex，不安装依赖；不擅自commit/push。临时夹具不得碰真实实例、用户项目或账户。

## 备注

- 开工范围补记：`input.py` 增加合并输入的来源 ID，`wire.py` 防止本地交接元数据进入模型协议。更新 `tests/test_task_store.py` 的 schema 版本断言并核对 070 数据升级。模型请求、工具效果和出站用内部接口及假调用验证，实际入口接线留给后续卡。

追加审查收口依据：[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)。

对应技术决定：[实施契约](../decisions/031-后台消息交接与版本化成果.md)。

交付：本卡追加实际修改/命令结果/未验证项，更新STATE并追加相关决定实施记录；需要说明已实现能力时同步用户文档，不重写已完成任务正文或旧决定。把关键不变量落成可重复测试，交Mika独立审查；先报告再由用户决定提交和下一卡。共享接口若调整，在本卡写回实际签名供后卡读取，不能复制一套“活状态”。

### 2026-11-19 执行记录 · 待 Mika 审查

- 基线为 `2d38179`。在同一个 `TaskStore` 内将 schema 从 1 升到 2，迁移只加表，保留任务、Sub-ID、班次、原要求和受理回执。仍用 070 的短连接与专用写锁。没有添加第二个数据库或执行循环。
- `TaskCoordinator(store, *, artifact_root=None)` 提供 `messages`、`artifacts`、`outbox` 三个持久化接口。既有登记和查询参数兼容。详情增加 `deliveries`、`last_checkpoint`，以及存在已登记但尚无报告的产物时的待确认提示。普通任务的登记仍返回未开工。
- `messages.enqueue_task_message(task_id, message_id, *, target, source, kind, text, attachment_refs=(), run_id=None, question_id=None)` 按任务分配消息顺序和要求版本，重复同 ID 同内容返回原记录。用 `pending(target, *, task_id=None)` 查看。会话交接使用 `write_history(path, history_id, source_message_ids, item)`，先持久保存待写项，再锁定 JSONL 写入并同步，最后提交回执和删除待办。启动调用方可用 `recover_history_handoffs()` 从原记录补交接。已完成交接保留业务消息和回执，清除临时待写副本。保留完整旧尾行，截去不完整的坏尾，遇到完整坏行时报错并保留现场。
- 处理回执依次用 `start_request(attempt_id, source_message_ids)`、`finish_request(attempt_id, *, status="finished")`、`begin_effect(attempt_id, call_id, params_digest)`、`finish_effect(effect_id, result_ref)`、`mark_handled(attempt_id, result_ref, *, outbox_ids=())`。调用方须先保存实际结果及必要出站意图，再传结果引用。调用方只在新请求意图返回 True、工具效果返回新 ID 后执行。`recover_interrupted()` 只将未结算请求和效果标为待核对。`receipt(message_id)` 可查交接、按序来源 ID、请求尝试及工具效果。来源 ID 只保存在本地，合并保持附件顺序。
- 成果先用 `artifacts.snapshot(task_id, run_id, source, *, revision, creator)` 冻结，返回编号、文件名、大小和 hash。拒绝越界、跨任务或跨班引用、硬链接、非普通文件及复制期间变化的源文件。写盘和同步在数据库事务外完成，数据库失败留下可核对的孤立快照。报告通过 `commit_run_report(task_id, run_id, report_id, *, kind, text, revision, artifact_ids=())` 签收。带成果的 note 留检查点并继续同班。正式报告以后由 `pending_reports()` 枚举，再用 `reconcile_pending_report(task_id, report_id, *, confirm_exit)` 核实原班和受管作业确实退出，校验固定字节，并同事务结算班次、成果和秘书事件。保留暂停和收起。交付编号与报告 ID 相同，旧版路径由 `resolve_delivery_artifact(task_id, delivery_id, artifact_id)` 受控解析并校验，后续发送仍须走现有文件权限检查。
- 出站用 `outbox.enqueue(outbox_id, parts, *, source_message_id=None)`。同库秘书待办和出站意图可原子交接。用 `claim_outbox(outbox_id, *, now)` 耐久领取，再以 `complete_outbox(outbox_id, part, claim_id, result)` 结算。`send_next(outbox_id, *, now, transport)` 支持假发送端。`recover_sending()` 把未结算领取变为未知，保留已送达回执。`clear_sent_payloads(outbox_id)` 只清成功发送的副本，不删固定产物。只有明确未发且有重试时间的分段可自动再领，未知不会自动重发。
- 在临时源码副本、独立 HOME 与既有 uv 环境运行，进程继承网络/DNS 审计阻断，连接探针确认拦截生效。三组新测试 `tests/test_task_messages.py tests/test_task_artifacts.py tests/test_task_outbox.py` 共 **26 项通过（0.81 秒）**。覆盖三处报告/输入中断、双图顺序、检查点继续、旧版校验、故障回滚、并发追加、分段发送及重启去重。另用独立子进程在假工具写出结果后直接退出，验证重开不重放。
- 定向回归 **164 项通过（12.66 秒）**，测试文件为 `test_agent.py test_entrypoint_signals.py test_input.py test_runtime.py test_session.py test_task_artifacts.py test_task_messages.py test_task_outbox.py test_task_store.py test_task_tools.py test_telegram.py test_wire.py`。全量 **772 项通过（44.18 秒）**。pytest 均使用 `uv run --no-sync --offline --no-env-file pytest`，临时数据放在项目副本外。Ruff、82 张卡一致性、已跟踪及新文件的差异空白检查通过。
- 未验证真实 Worker 的退出身份与所属 Shell 停写、真实模型和 Telegram 的接受及送达、物理断电。恢复入口和结果引用由后续实际调用方接入，本卡用假组件和临时数据验证接口。未启动真实 Bot/Codex、读取真实配置/日志/现网会话、安装依赖或提交推送。保留现有未提交内容。待 Mika 独立审查。

### 2026-11-19 Mika 独立审查与本地提交记录

- 审查通过，无本卡阻断缺陷。核对 070 同库增量迁移、稳定 task/sub/run、消息幂等与有序来源/附件、history/request/effect/handled 分离、报告耐久签收与退出确认后事务结算、非终结 checkpoint、固定旧版字节及受控 delivery 解析、分段 outbox 的明确失败/unknown 边界。数据库短连接归当前线程，文件同步和退出回调不在写事务内；本卡仍不启动 Worker、不改变真实 Telegram 收发路径。
- 本轮独立隔离全量：`uv run --no-sync --offline --no-env-file pytest -o addopts= -q`，**772 项通过（43.99 秒）**；这是 Mika 实测，不与上文 Codex 自报混同。Ruff 与工作区 82 张卡一致性检查通过。使用临时源码副本、独立 HOME、现有 uv 环境；连接和 DNS 探针在父/子 Python 进程均确认拦截生效。初次隔离探针因 editable 安装的原目录搜索被守卫拒绝，移除该 sys.path 搜索入口后重跑成功，未读取真实配置或运行数据。
- 另有仓外临时审查夹具 **7 项通过（0.43 秒）**：实际 `SQLITE_FULL` 对消息及待写历史的回滚/重试；三路耐久 writer 与既有 append writer 并发去重；JSONL 同步后 ACK 前直接退出进程；假远端效果后回执前直接退出且重启不重发；报告结算事件写失败全事务回滚并保留暂停；用 HEAD 的真实 070 类创建旧库再迁移并幂等重放；报告 ACK 后进程直接退出，再核实退出、仅补结算一次、保留 closed 和固定旧字节。子进程均有超时，所有效果仅在临时夹具。
- 未验证边界：真实 Worker/所属 Shell 退出身份和停写、真实模型及 Telegram 送达、物理断电未测。恢复和模型/工具调用点的实际入口接线按后卡实施，本卡测试的是耐久接口；完整孤立文件启动对账/隔离属于 078，不从仅有文件编造成功报告。保留 070 审查时 TUI 偶发退出竞态归因未定的记录，本轮全量通过不代表每次运行都稳定。
- 按用户 t1095 的持续授权，审查通过后仅本地正常提交、不推送。只纳入 071 代码、测试和必要文档片段；其他架构研究、后续卡及既有 dirty 保留。历史执行记录和决定正文不改写。072/032/037 只读核对；037 仍提议中，未采纳新 Worker Shell 默认限制，未实施 072。
