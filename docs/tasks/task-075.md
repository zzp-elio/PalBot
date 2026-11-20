---
id: task-075
title: 同任务持续插话续做与停止竞态
status: done
depends_on: [task-074]
created: 2026-11-19
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

一版交完今天再改、一口气补三句话、刚说暂停又来答案，都应留在同一件事同一个人身上。本卡在074最小闭环上补全连续使用，不新造任务或复杂回复归属。

依赖：[task-074](task-074.md)。这是t1090提前编排的实施卡，只有本卡被用户转交才执行；后续卡不自动开工。

## 参考的 OSS 实现

Hermes `1fcc57e6` missed_steer、Codex `529d965` send_message与followup分开、DeepSeek Harness `fcc0ad4621` 步骤边界接话；见生命周期审计，沿用本项目暂停/重启规则。 证据入口：[生命周期审计](../research/palbot-worker-lifecycle-oss-audit.md)、[能力审计](../research/palbot-background-capability-audit.md)、[进度专题](../research/palbot-worker-progress-design.md)、[控制流程账本](../research/task-067-oss-control-flows.md)。固定版本阅读证据不等于运行验证。

## 如何做（技术实现）

本轮统一口径以[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)为准；旧决定正文保留历史，新契约直接落实在下述规则。

输入：[主设计](../research/palbot-secretary-and-workers-design.md)、[完整路线与共同契约](../research/palbot-background-implementation-roadmap.md)、[决定033](../decisions/033-受控Worker执行与停止.md)、前卡实际实现及执行记录；当前状态只认STATE。

1. send_worker_message默认只存材料，running在下一边界带入，idle+open也不自动开班。“先记一下，配图用第二张”只存；“昨天那份再补一节”由control_task(continue,message,attachment_refs)明确追加并续原task/sub；匹配有效question的答复按需要输入规则可继续，审批走独立能力。pause/close与同句材料原子保存且优先。新鲜continue事务处理确未启动旧代际queued为superseded_before_start，保留原要求并仅建一条本代际queued；本代际已有排队合并，活/未知旧run不能跳过。
2. run完成与追加竞争按DB序号/报告requirement_revision结算：交付可明确“依据到第N条”，未带入的指导留missed/pending，不能声称已覆盖新要求。旧run封口后迟到report仍归旧run且不得改新run状态。新一班读取固定checkpoint与未消费消息，已经带入的消息不反复重注入。
3. pause/close保存任务意图、禁止后续开班；若running送收尾提示且保留cleanup工具，idle无需唤醒。continue不能越过旧run/受控作业未停闸门；重复pause/force幂等。正常停手和任务pause/close业务意图分别记录，只有实际退出才报告已停，停过的仓库不会自动回滚。
4. 问题与审批分开：普通选择回复只解原question，审批必须使用072程序批准，过期/撤回/任务关闭/新策略均复核。暂停时到达答案/批准只保存不执行；同任务后继run仅执行那次原操作一次，不能把过期会话记忆搬来。精确拒绝/超时产生可解释结果，不自动重问循环。
5. 连接072effect门禁：在已识别外发调用真正开始前发现新要求，保留已完成工具结果，给尚未执行调用补“有新要求待重判”结果后回模型；纯读取不因此强制中断。明确列出已覆盖外发工具，任意Shell不能证明通用副作用分类，不造一套完整事务沙箱。
6. 修齐重入、并发控制与崩溃注入用例，不改Telegram优先/五班目标/无限轮，不为少见双入口增加义务。

7. Telegram回复引用用owner/chat/message_id到question_id的可信映射定位，reply正文不作为批准；多问题同条通知无法唯一匹配时秘书问清。普通问题与审批都测批准/回答刚好碰上旧run退出，先耐久收答案、后事务判定只开一班；测试仍跑时按072/073先收原作业或Worker协作停再正式提问，不把旧run迁到新任务。
8. 两张图/连续文字保留原message IDs及附件顺序，checkpoint note不结束run；按delivery_id发送旧版是固定成果，不因后续变更workspace重取错误文件。

## 要创建或修改的文件

扩展 `tasks.py`、`task_store.py`、`worker_runtime.py`、`agent.py` 边界回调及现有任务工具；新增 `tests/test_task_followups.py`、`test_task_control_races.py`、`test_worker_effect_boundary.py`。同步033/032实施记录、本卡/STATE和任务使用说明。

## 验收标准

- “先记一下”两次idle留言零启动，明确继续一次才开一班；“先停，图用第二张”双图/要求与pause一起提交，晚到答案不撤销暂停。
- 回复TG原问题引用、批准撞旧run退出、旧queued并发接手均只续原task/sub一班；原参数改变拒绝，未确认原作业退出不执行。

- 同时两个idle纯追加不创建班；两个明确continue只创建一班，消息全按序可查；完成与追加两个屏障排列都不丢要求/不伪称新版已完成，task/sub不变。
- needs_input正确回答、错question、重复回答、暂停后晚到答案、收起后批准分别验；原批准不放异参，恢复不执行过期操作。
- normal pause不发kill，未读只显示正在停止；continue在旧Shell未退时不可新开。显式force旧run按钮不误停当前run。
- 同批读取仍可完成，外发前收到改口则暂不发、工具调用结果完整配对；已开始外部动作未知结果不伪装撤回。
- 定向 `pytest -q tests/test_task_followups.py tests/test_task_control_races.py tests/test_worker_effect_boundary.py`，使用可控barrier而非碰运气sleep；回归074闭环。

按路线离线隔离说明，用既有环境 `uv run --no-sync --offline --no-env-file pytest ...`，子进程有限超时/finally回收；另跑ruff、`python3 scripts/check_tasks.py`、`git diff --check`。缺依赖不安装，隔离方案不误伤Mac Seatbelt夹具；实际未测边界写明，不用假API代替真机/真实渠道证明。

## 不要做的事

不自动关闭交过一版的任务、不将审批等同普通答复、不静默重开paused/closed、不换原worker；不加停止静默自动超时。

不读真实.env/日志/live session/assert，不请求付费或真实API，不启动实际Bot/Codex、不装依赖；不擅自commit/push。只可运行隔离假组件和自己创建的有超时测试子进程。

## 备注

追加审查收口依据：[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)。

对应技术决定：[实施契约](../decisions/033-受控Worker执行与停止.md)。

完成后本卡追加实现边界、实际命令结果/未验证项、共用接口签名，更新STATE、对应决定实施记录和用户说明；不改写已完成任务/旧决定正文。不在路线另维护一份实时状态。交Mika独立审查后由用户决定是否提交及交下一卡。若需改变既定产品范围先报告；纯工程落地与测试不再推给用户设计。

范围补记：`worker_main.py` 接线已有 Worker 业务副作用门禁，`task_artifacts.py` 处理原问题与签收报告结算，`worker_approvals.py`、`telegram.py` 保存早到或暂停中的批准，`task_notifications.py` 展示交付要求版本并保持班次控制身份。同步现有端到端测试的交付字段。继续复用原 SQLite 表、消息交接和运行时。

### 2026-11-20 实施记录

- 同一任务复用原 task/sub。旧代际未启动的 queued 由现有续班事务接手，并发明确继续合并到本代际一班。任务详情提供 `requirement_revision` 和 `requirements_after_delivery`，新交付事件从结算时固定本版要求版本。已写入原会话的材料沿用原记录，签收后晚到的材料保留在收件箱。
- `WorkerToolHooks.before_effect` 在正式交付和普通问题发出前查询同一份 SQLite，`TaskArtifacts.commit_run_report(..., recheck_input=True)` 在签收事务里再校验一次。保留既有 071 请求/工具回执，暂缓结果和批内后续调用按原 call ID 成对落盘，再交给模型处理新要求。普通 read/write、`note`、`stopped` 及所属作业清理仍按各自规则。
- 普通暂停与材料原子保存，材料给原任务，协作停止提示给原班。重复的暂停意图不加新收尾提示。 `WorkerSupervisor.force_stop(run_id, *, task_id=None) -> bool` 原子核对当前班，旧命令不能影响新班。运行结束时只在未发现原受管组继续写入后解除占用。
- `TaskArtifacts.reconcile_pending_report(..., generation=None)` 在实际退出和成果校验后结算原签收报告。同代际的早到答案与原问题只安排一次后继班，已暂停/收起时只保存。Telegram 引用照 074 先由秘书判断。批准与普通问题分开，通过现有请求绑定。暂停/收起时可保存批准，显式继续时复核原操作、参数、策略和有效期。未消费批准可撤回，已过期请求不重新催批。
- 新班复用历史，提供最近已登记检查点文本和经 SHA-256 校验的固定成果副本。副本限本任务受控文件工具只读，交付原版仍沿 071 的 `delivery_id` 解析。

### 验证范围与未验证项

- 测试使用临时源码副本、独立 HOME、既有 uv 环境、可继承 Python 网络/DNS 审计、假模型、假 Telegram 和有超时的真实临时 Worker / Shell 子进程。未验证真实 Telegram、真实模型或任意非 Python 命令的系统级网络阻断。
- 外发门禁限正式问题、交付报告的签收边界。任意 Shell 的外部效果、已开始的外部动作及其撤销未作通用分类或保证。继续沿用默认 Turbo、无额外沙箱、不限轮和普通协作停止。未实施 076 或以后任务。

### 实际测试结果

- `uv run --no-sync --offline --no-env-file pytest -o addopts='' -q` 最终隔离全量 **848 项通过（87.97 秒）**。075 专项 **11 项通过（11.74 秒）**，070–074、Telegram、Runtime 及文件发送定向组合 **192 项通过（47.02 秒）**。
- 屏障覆盖并发留言和继续、在途登记与继续、新要求先于和晚于报告签收、答复与旧班退出、协作停止时真实所属 Shell 仍在写。专项另核对固定检查点、原位双图/消息顺序、跳过的工具配对、原参数和策略复核、过期及撤回。定向组合保留 074 真实临时 Worker 闭环，以及 073 启动/停服竞态和成果读取保护。
- Python 子进程探针确认 TCP 连接及 DNS 阻断继承。Ruff、82 张任务卡一致性、`git diff --check` 和新文件余白检查通过。保留原有工作区改动，未提交或推送，待 Mika 独立审查。


### Mika 复审返修范围

- 在同一账本里保留明确继续的操作标识和原班归属。交付结算只在本代际及停写核实后兑现未交接的继续，不把普通留言升级为派工。
- `WorkerApprovals` 复用后继班登记和秘书事件。只有已确认未启动的排队班能交回原批准，过期或可能执行过的批准保留证据并提示。运行时继续核对原参数、策略和单次消费。
- 范围限 `tasks.py`、`task_artifacts.py`、`worker_approvals.py`、`worker_runtime.py`、现有 075 回归文件及记录。复用已有数据表，076 仍待办。

### 复审返修实现

- 以 `59375c6a1ccc26b04773123342ff69b1d6473ee5` 和原 075 在途改动为基线。使用 Mika 的真实临时 Worker 夹具独立复现两处失败，未暂停的审批对照通过。
- `TaskCoordinator.control_task(..., action="continue")` 对本代际尚在执行且任务打开的班次保存明确继续的消息类型，并用原有 `task_intents` 记录归属。签收前，旧班在下一边界接材料并可以同班完成。签收后，`TaskArtifacts.reconcile_pending_report(..., generation=...)` 将原交付、正式通知和符合条件的一条后继班放在同一写事务。只有仍在收件箱且属于原班、本代际、打开任务的明确继续才触发后继班。普通留言仍只保存，重发原操作 ID 不重排。暂停、收起和跨代际恢复不兑现旧继续。旧班或所属 Shell 未退出时仍保留原占用。
- `WorkerApprovals.bind_saved_decision(db, task_id, previous_run_id, run_id)` 在明确继续事务中接回批准。适用情况为原申请已结算而批准还未分派，或原批准绑定的排队班已暂停或收起，且没有任何执行登记或启动时间。沿用原审批 ID、原参数、策略及有效期。消费仍原子检查角色、任务、指定后继班、工具和规范化参数、实际权限策略、有效期和未使用状态。
- `WorkerApprovals.note_unused_successor(db, run_id)` 记录已尝试启动却未消费的批准，过期或跨代际的原批准在续班时也留下原因。秘书可在正式任务事件和 `get_task()["approval"]["unused_reason"]` 看到需要重新审批及原操作未执行的说明。已撤回的批准保留撤回记录。沿用原 SQLite 表和单班运行时。
- 正式回归覆盖签收前、签收后旧班仍有真实 Shell 写入、实际退出后的继续，以及暂停、收起、重启三种抢先顺序。审批覆盖排队暂停和收起、未暂停对照、过期、撤回、变参、实际策略变化、旧代际以及执行已开始而未确认停写。测试观察原操作效果及消费记录。

### 复审返修验证结果

- 截至返修完成，`uv run --no-sync --offline --no-env-file pytest -o addopts='' -q` 的 075 专项 **26 项通过**。加强隔离后的定向组合 **198 项通过（104.96 秒）**，包含 075 专项、070–074 关键回归及 Mika 的 073/074/075 共 10 项独立临时夹具。加强隔离后的仓内全量 **863 项通过（128.84 秒）**。073 启动与停服竞态、成果路径保护及 074 Telegram 引用和暂停后继续都在定向组合内。
- 使用既有 uv 环境、临时源码、独立 HOME。Python 审计阻断 IP 网络与 DNS，测试夹具确保即使子进程显式构造最小环境也继承。最小环境探针验证通过。返修新场景的临时账本登记了 25 个 Worker 和所属 Shell 的进程，结束后逐一查询均已退出。
- Ruff、82 张任务卡一致性、`git diff --check` 与新增文件余白检查通过。未验证真实 Telegram、实际模型服务或任意非 Python 命令的系统级网络隔离。保留此前 TUI 偶发退出竞态未归因记录。未进入 076，未提交或推送，待 Mika 独立复审。


### 无报告结束交接返修范围

Mika 已独立复核通过前两处修复，新增夹具在最后一次收件返回空与普通结束之间复现继续意图滞留。复用决定 036 的明确授权、停写和代际规则，以及已有 OSS 证据中 Codex 对留言和后继执行的区分、Hermes 对末尾未带入材料的保留。

将原有待续班判定移到 `task_store.py`，由 `task_artifacts.py` 和 `worker_runtime.py` 在各自的结束事务共用。`tasks.py` 查询继续已保存却暂不能排班的原因。补现有 `tests/test_task_followups.py`，更新本卡、STATE 和决定 033 的实施记录。复用原 SQLite 数据表。

### 无报告结束交接实现

- 修复前独立运行 Mika 的两项新夹具，普通留言对照通过，明确继续复现失败。待继续操作和材料均已写入账本，缺口出在普通结束事务未将授权交给后继班。
- `TaskStore._queue_pending_continue(db, task_id, run_id, generation)` 供正式交付与普通正常结束共用。核对旧班仍是该任务最近一班、已结算、属于当前代际，任务仍打开，且原继续操作对应的材料还在收件箱。确认符合后与旧班结束同事务登记原 task/sub 的一班。持续使用相同操作 ID 不会创建新班，各条材料保留原顺序及要求版本。
- 监督器继续在结算前检查原 Worker 和所属作业的停写。失败、强停、暂停、收起或跨代际恢复保留材料，等后续明确指示。任务未暂停且有明确继续尚未排班时，`get_task()["continuation_blocked"]` 说明是否仍在等待验证停写，或需要先核对本班结果再继续。正式审批、正式问题和固定交付走原有路径。
- 正式测试用真实临时 Worker 在最后一次收件已返回空、答复未送出的边界设屏障，覆盖两条明确继续及重复提交、同文案普通留言、暂停、收起、重启和失败。停写未确认用可控进程组状态模拟，恢复确认后再运行后继班。后继班的假模型核对两条材料按序抵达并真实提交交付。

### 无报告结束交接验证结果

- 新增普通结束专项 **7 项通过（13.87 秒）**。075 与 Worker 关键回归组合 **87 项通过（98.60 秒）**。更广定向组合 **207 项通过（116.28 秒）**，包含本卡、070–074 关键回归及 Mika 的 12 项独立夹具，原两项返修与本轮新增独立复现均通过。新夹具已按模型实际收到的带时间前缀消息检查要求内容和顺序。
- 仓内全量在修正夹具后的两轮结果均为 **869 通过、1 失败**。并行一轮耗时 137.51 秒，失败为 `test_tui_busy_interjection_sends_attachment[请看图片-False]`，TUI 退出时回调找不到 `#chat-scroll`。串行一轮耗时 121.78 秒，失败为同一测试的 `[请看图片-True]`，回调找不到 `#status-bar`。单独复跑该测试的四个参数组合均通过，返修前副本的 TUI 文件单独运行 31 项通过。保留 TUI 退出竞态未归因的限制。
- 使用既有 uv、临时源码、独立 HOME 和继承至 Python 子进程的 TCP/DNS 阻断。新场景账本中的 9 个临时 Worker 进程在测试后均已退出。未验证真实 Telegram、真实模型服务或非 Python 命令的系统级禁网。Ruff、82 张卡的一致性、diff 与新增文件余白检查通过。076 保持待办，未提交或推送，交用户复审。

### 2026-11-20 Mika 独立复审通过（Asia/Shanghai）

- 基线为 `59375c6a1ccc26b04773123342ff69b1d6473ee5`。三轮阻断的独立复现全部通过：正式交付签收窗口继续、未启动审批班暂停后有效批准单次接续、无正式报告结束窗口继续。普通留言不自动派班，暂停/收起及跨代重启不复活旧授权。
- 本轮新增 6 项独立退出分流夹具：真实临时 Worker 普通结束与 question 报告，以及在退出 RPC 注入 failed/cancelled/stopped/interrupted。前者同 task/sub 合并两条继续且重放不多排班；问题保持 needs_input，其他结果不盲目重试并显示 continuation_blocked。故障注入不等于实际操作系统故障穷举。此前 073/074 和两轮 075 的 12 项独立夹具也全部通过。
- 最新源码在完整临时副本、独立 HOME、既有 uv 与继承至精简 Python 子环境的 TCP/DNS 审计阻断下，最终全量 **888 passed（155.48 秒）**，其中 **870 项仓内＋18 项独立夹具**。075 仓内专项 **33 passed（46.83 秒）**，属于全量子集；新增独立退出分流单跑 **6 passed（7.50 秒）**。仓内 Ruff（排除临时审查夹具）、82 卡 check_tasks、diff 及新文件余白检查通过。
- 审查夹具曾因 Worker argv 位置错误出现 6 项失败，校正后通过；首次全量临时副本漏拷已跟踪的公开配置模板，881 通过、1 项缺文件失败，补齐 config.example.toml 和 .env.example 后得到上述最终全量结果。这些是审查夹具错误，不是业务失败，也未读真实 .env。
- 最后只读核对 197 个临时数据库中的 138 个真实 nonce PID，均无存活。验证修改前，原工作树状态、HEAD、空 index 及全部允许读取的 dirty 文件哈希与初始快照一致。仅本卡源文件、测试、说明、决定 032/033 追加片段与 STATE 的本卡焦点/索引纳入本地提交；不推送、不实施 076，不触碰未读 assert/。
- 未使用真实模型、Telegram、API 或运行实例；Python 审计不是全命令 OS 级禁网。最终全量未复现 TUI 退出异常，但 Codex 本轮两次全量报告的 070 TUI 退出竞态仍未归因，不据此宣称永久稳定。独立夹具和原始输出保存在 `/Users/zzp/palbot-075-finalreview-zng1o4gf`，不纳入仓库。
