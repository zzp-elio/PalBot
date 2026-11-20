---
id: task-078
title: 重启接手与后台数据保留迁移
status: done
depends_on: [task-077]
created: 2026-11-19
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

第二天接着找原人时，昨天的交付、问题、没读到的话和命令结果都还在；重启本身不应该让它把工作又做一次。

依赖：[task-077](task-077.md)。这是t1090提前编排的实施卡，只有本卡被用户转交才执行；后续卡不自动开工。

## 参考的 OSS 实现

Comma `66ab3dc` interrupted不自动重放、OpenMausBot `7117517` 按外部效果分恢复分支、Hermes `1fcc57e6` 已收回执对账；见能力审计及生命周期审计。 证据入口：[生命周期审计](../research/palbot-worker-lifecycle-oss-audit.md)、[能力审计](../research/palbot-background-capability-audit.md)、[进度专题](../research/palbot-worker-progress-design.md)、[控制流程账本](../research/task-067-oss-control-flows.md)。固定版本阅读证据不等于运行验证。

## 如何做（技术实现）

本轮统一口径以[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)为准；旧决定正文保留历史，新契约直接落实在下述规则。

输入：[主设计](../research/palbot-secretary-and-workers-design.md)、[完整路线与共同契约](../research/palbot-background-implementation-roadmap.md)、[决定031](../decisions/031-后台消息交接与版本化成果.md)、前卡实际实现及执行记录；当前状态只认STATE。

1. 在现有instance_lock内完成schema迁移/备份恢复策略与启动核对，重用030短事务；不要扫描并加载真实main全部内容进Worker。保留旧main.jsonl/媒体及原CLI配置，旧无task数据无需伪造历史任务。迁移失败明确拒绝写、不静默创建空新库遮住旧数据。
2. 先对账已ACK pending_report及固定成果：核验原run/组已退出、报告与字节有效，原子补记唯一交付/run/event且保留pause/close；已结算只补原通知，只有文件无报告明确交付尚未确认。此后无有效报告且确认退出的旧run才记interrupted，Worker idle，业务状态不冒造interrupted。旧queued保留不自动派；fresh继续用070/075事务结束确未启动旧班并只建一条新班，starting/running/未知归属保留占仓，不盲kill复用PID。
3. 复用073已有父断连与受控组清理，补崩溃矩阵：组长先退/父SIGKILL/握手前后/作业转存/后代写入、身份记录缺失、运行组无法证实。未知只报告待查证，不释放同仓也不杀无关进程。测试只发给自己创建的临时进程，不能探测真实PalBot。
4. 对031文件/DB双写启动对账：坏hash/缺字节不是有效checkpoint，回最后有效固定版并说明缺口，孤儿字节隔离核对。合并输入各ID的history_written与request_started/request_finished/handled独立，SDK发出结果/工具效果不明标unknown，不拿已有历史当已处理；恢复旧消息只展示提示，不自动请求模型/重放工具或授权开工。
5. 定义保留清理：活消息/未ACK报告/未交接Shell结果/交付固定字节不可删；可清已消费无引用临时负载和过期spool，但留最小去重回执/版本索引。关task不默认删除历史或用户repo。恢复不续工与可重投已知未发送通知严格分开。

6. 停服仍从Runtime.stop前置关调度并通知Worker/所属作业，Telegram关闭不得挡其清理；Store在交接/报告对账/停写核对后关闭。恢复夹具覆盖TG.close阻塞，并复用074启用前已有的三报告/三输入崩点，不将基础修复推迟到本卡。

暂停/收起优先：待问内容可留为未决，但不主动催批已暂停的操作；继续时重验，已签收的有效交付仍可汇报。

## 要创建或修改的文件

扩展TaskStore迁移/恢复与 `tasks.py` 启动核对、`task_artifacts.py` 对账、`worker_runtime.py`/jobs归属校验；新增 `tests/test_task_recovery.py`、`test_task_migrations.py`、`test_task_retention.py`。同步031/033实施记录、本卡/STATE及恢复使用说明。

## 验收标准

- pending_report ACK后重启只补记一次有效交付，不被interrupted覆盖；pause/close保持。文件无报告/坏字节/所属作业活分别显示未确认或待核对，不能自动通知成功。
- 旧queued恢复零启动，新鲜continue接手一次；历史后/请求后/工具效果后三点状态不混，Worker模型与工具回放均为0；TG.close阻塞仍先停Worker且Store可收尾。

- 临时旧版fixture迁移后正文/媒体/task/sub/旧版交付完整，迁移中失败可恢复原数据且不创建伪空库。
- 对消息/文件/报告/发送/进程各持久边界故障注入，重开Worker模型与工具启动计数为0（秘书可交接已有重要汇报）；明示新continue后仍是原task/sub且只新建一班。
- PID身份不符绝不发信号，活/未知后代占仓不释放，真实临时父崩溃后无受控后代继续写；所有进程有超时finally回收。
- 只有文件存在但hash坏/引用无字节不能成功恢复；重要结果跨旧TTL仍可核验，清理不会删除待消费或旧版本。
- 定向 `pytest -q tests/test_task_recovery.py tests/test_task_migrations.py tests/test_task_retention.py`与073/077恢复回归。

按路线离线隔离说明，用既有环境 `uv run --no-sync --offline --no-env-file pytest ...`，子进程有限超时/finally回收；另跑ruff、`python3 scripts/check_tasks.py`、`git diff --check`。缺依赖不安装，隔离方案不误伤Mac Seatbelt夹具；实际未测边界写明，不用假API代替真机/真实渠道证明。

## 不要做的事

不在启动时接着干、不自动修复外部副作用、不扫杀同用户其它进程、不删用户repo/真实历史，不把重启设计成新自动调度器。

不读真实.env/日志/live session/assert，不请求付费或真实API，不启动实际Bot/Codex、不装依赖；不擅自commit/push。只可运行隔离假组件和自己创建的有超时测试子进程。

## 备注

追加审查收口依据：[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)。

对应技术决定：[实施契约](../decisions/031-后台消息交接与版本化成果.md)。

完成后本卡追加实现边界、实际命令结果/未验证项、共用接口签名，更新STATE、对应决定实施记录和用户说明；不改写已完成任务/旧决定正文。不在路线另维护一份实时状态。交Mika独立审查后由用户决定是否提交及交下一卡。若需改变既定产品范围先报告；纯工程落地与测试不再推给用户设计。

### 执行范围备注

- 同一 TaskStore 升到第 8 版，扩展 `task_schema.py` 保存待核对证据。启动备份、校验和回滚归 TaskStore；`runtime.py` 在现有实例锁内调用。
- `task_outbox.py`、`telegram_inbox.py`、`task_messages.py` 只增加恢复保留与已消费负载收束。必要时在 `output.py`、`agent.py` 和 `jobs.py` 传递后台引用保护，避免旧临时清理删掉仍有账本引用的文件。Telegram 的在途状态和既有确认语义继续用原接口。
- `worker_shell.py`、`worker_runtime.py` 仅补旧执行组停写证据，不用恢复流程向旧 PID 发送控制信号。`task_notifications.py` 只处理恢复后有效交付的通知选择；仍走原 outbox。相关存量测试只适配 schema 或明确的新恢复事实。

- `telegram.py` 只把已发出站副本的文件删除移到独占清理，避免仍被引用时误删。`test_task_notifications.py` 的旧坏件断言更新为「已确认停写后结束旧班，留原报告和缺口」；活跃或身份不明仍占席。

- `telegram.py` 的直接任务详情复用已有鉴权入口，显示恢复缺口和最近可验证版本。`task_messages.py` 已有历史与请求对账收束，本卡复用，不改其回执语义。

- `test_worker_approvals.py` 的版本 2 升级测试只同步目标版本断言，原审批/交接回归仍保留。

### 2026-11-20 执行记录 · 待 Mika 审查

- 基线 `c4ec8d7e4929cbfeb8d0650d28bc7c896006d370`。在已有 `instance_lock()` 内打开单一 TaskStore。版本 8 新增 `recovery_issues`；旧库用 SQLite 在线备份，包含已提交 WAL。备份以临时文件同步后落目录；迁移表、约束与版本标记同事务。正常失败回滚，原库、旁路备份、旧会话和媒体保留。空坏库或只剩旁路恢复文件时明确拒绝打开。
- `WorkerSupervisor.recover()` 先核对有签收的旧班，再核对其他旧执行；`reconcile(run_id)` 保存停写诊断，旧班组与所属作业均确认退出才释放占用。缺身份或 PID 被其他组占用保持席位。恢复从不向旧 PID 发停止信号，父端失联由已有控制通道与 Shell 租约清理。旧代际的 queued 等新的明确继续才接手。
- `TaskArtifacts.recover()` 核验账本引用及固定字节。签收后未结算且校验通过时补一次交付；确定坏件且停写已证实时结束旧班并保留签收和缺口。已正式交付的索引继续可查，缺字节时显示最近有效版；`latest_checkpoint(task_id)` 可回退到前一个有效检查点或固定交付，显式按 ID 读取仍只读指定版。无索引字节留在私有成果目录单独登记。已发前缀保留回执，尚未发出的损坏交付通知不继续；`/task` 显示恢复缺口及可验证旧版。
- `TaskStore.retained_paths()` 供旧工具清理保护已登记的会话、附件和作业输出。`TelegramInbox.clear_consumed_payloads()` 只清理已写历史且有处理回执的重复收件负载，保留原 ID 和 offset。`TaskOutbox.retain_payloads(spool_root, cutoff=...)` 保留未知、待发及其他引用，清理已送达的负载副本与至少 30 天且无引用的出站文件；回执与版本索引继续保留。固定交付及受管作业文件不按旧五分钟 TTL 删除。
- 故障矩阵包含备份同步失败、DDL 完成但提交前失败、坏库/缺主文件，报告未签收/已签收/已结算、固定版缺失或哈希失败，历史后/SDK 请求后/工具效果后，以及目录未登记成果。真实临时父进程在 Worker 身份落库前、执行许可前、Shell 正在写、写完未签收四处被终止；另验证组长先退但同组成员写入、PID 复用不发信号、身份缺失保留席位。原多班 TG.close 屏障验证停派先行及最后关库。
- 专项三文件 23 项通过；最终复跑连同版本 2 升级回归共 24 项通过（12.62 秒）。073–077 及 069 信号关键回归共 123 项通过（101.46 秒，含 078 专项 23 项）。仓外复跑 Mika 留存的 26 项独立回归通过（27.49 秒，6 个已知 PTB `retry_after` 弃用警告）。这些分组与全量仓内的重叠部分不重复计数。第一次全量临时副本缺公开示例配置，另有一处旧断言仍期待目标 schema 7；补配置与同步断言后重跑。
- 测试使用既有 uv、临时源码副本、独立 HOME、可继承的 Python TCP/DNS 审计阻断。最终专项按测试 PID 见证、带 nonce 的执行记录和作业登记核验 13 个自建 PID、7 个进程组，无残留。真实 Telegram、模型、物理断电、任意脱管进程和 OS 级全命令禁网未验证。070 偶发 TUI 退出竞态仍未归因。
- 最终隔离全量 916 项仓内用例通过（159.26 秒，含上述仓内子集；未混入仓外夹具）。ruff、任务一致性检查（82 张卡）、diff 与新增文件尾空格检查通过。未改动 079–082，未暂存、提交或推送。

### Mika 复审返修范围

两项仓外用例已独立复现。先前隔离全量 942 项（916 仓内＋26 既有仓外）通过，新增 7 项中有 2 项阻断。仅在 `task_artifacts.py` 修正恢复选版，由原详情与 Worker 暂存入口共用；在 `test_task_recovery.py` 补多版重开和真实临时 Worker 回归。保留原 Schema、报告结算、停写校验及显式交付解析接口。

- `test_worker_process.py` 与 `test_worker_e2e.py` 各更新一处正式交付后的选版断言。仍验证检查点已保存、交付前可见、固定旧版可读以及原权限边界。

### 2026-11-20 复审返修记录 · 待 Mika 复审

- 在未修复的隔离副本跑 Mika 新增的 7 项，复现 2 项失败、5 项通过。详情误选 C1，真实临时 Worker 也收到 C1 固定字节。
- `TaskArtifacts.latest_checkpoint(task_id)` 统一按同任务报告的入账顺序从新到旧扫描有固定字节的检查点和已正式结算的交付，逐个校验。交付结算可能晚于收尾检查点，不能把结算时间当作内容先后。详情和续班沿用同一入口，`stage_checkpoint` 暂存所选固定字节，登记在该续班的 `worker_executions.checkpoint_id`。原 `resolve_delivery_artifact(task_id, delivery_id, artifact_id)` 继续只解析指定交付。
- 新增仓内 7 项用例，覆盖多班两版交付、最新检查点缺失或同大小坏 hash、最新检查点有效、全部检查点无效、从来没有检查点、较新交付损坏与迟到结算。连续重开核对选版及诊断内容，显式继续并合并重复继续后，核对详情、班次记录及临时 Worker 实际获得的固定副本。
- 最终 078 专项 30 项通过（21.60 秒）。复跑 33 项仓外独立用例通过（39.45 秒，含本次新增 7 项及既有 26 项，6 个已知 PTB 弃用警告）。对专项和独立复现的自建进程，依据固定 basetemp 中的 PID 见证与班次记录查询 20 个 PID、14 个进程组，均已退出。假模型及假 Telegram 走既有 uv、临时项目、独立 HOME 和可继承的 Python TCP/DNS 审计阻断。
- Mika 先前报告 `test_jobs.py:344` 的 TUI 通知断言偶发失败，定向三次和第二次全量通过，原因未明。070 的 TUI 退出竞态仍未归因。真实 Telegram、模型、物理断电和 OS 级全命令禁网未验证。
- 最终隔离全量 923 项仓内用例通过（174.69 秒，含 30 项专项）。另定向复跑 073–077 与退出信号关键回归 112 项通过（104.25 秒，属仓内全量子集）；33 项仓外用例单独运行。静态检查及 82 张任务卡一致性通过。本轮未实施 079–082，未提交或推送。

### 2026-11-20 Mika 独立复审记录（北京时间）

- 基线 `c4ec8d7e4929cbfeb8d0650d28bc7c896006d370`。对照上一轮源码核对本次返修：同任务有固定字节的 note 与已结算 delivery 按报告入账顺序统一核验，迟到结算不改变内容先后；未结算、未发布或属于别的任务的交付不参与选择。详情、执行登记和 Worker 暂存共用原接口，没有新增快照系统。
- 既有 uv、临时源码、独立 HOME、各轮固定 basetemp 下，独立全量 **956 项通过（203.80 秒）**，其中 **923 项仓内＋33 项既有独立夹具**。33 项包含上轮 078 的 7 项（原两项失败现均通过）及 073–077 的 26 项。078 仓内专项 **30 项通过（20.85 秒）**，是全量子集，不另累加。
- 本轮另增临时独立对抗 **7 项通过（1.76 秒）**，未混入上述全量：同大小坏 hash 后真实临时 Worker 实得 D2；相同结算时间、VACUUM 与重开保持顺序；另一任务的较新 note 不串入；已 ACK 未结算的较新交付不抢占；缺发布索引/错误任务索引不成为候选；显式读取损坏的指定交付报错，不静默替换成别版。仓内新增回归另验证多 run/多版、有效 C3、全部 note 失效、无 note 以及迟到结算。
- 迁移备份/提交前故障、真实临时父进程退出、旧组后代停写、缺身份占位、旧输入不重放、原 run 审批/继续、五席及停服回归均随仓内与既有独立夹具重跑。Ruff（排除临时审查夹具）、82 卡一致性、diff 与新增文件尾空格检查通过。
- 所有测试轮次保留固定目录和 Python Popen PID 见证。271 份带执行表临时账本：152 个 nonce Worker PID、15 个所属作业 PID、20 个文件见证 PID；另记录 501 个 Popen PID。集合去重 **504 个 PID，复审结束检查均不存在**。自建进程有限时及 finally 回收。最小 Worker 环境继承 Python TCP/DNS 审计阻断已单独验证，这不是 OS 级全命令禁网。
- 未发现本卡阻断，按 t1095 持续授权仅精确本地提交 078、不推送、不实施 079。原无关 dirty 保留，STATE 仅暂存本卡焦点和索引。以上为独立实测，区别于前文作者自报。真实 TG、模型、语音模型、物理断电和任意脱管进程未验证；070 TUI 退出竞态与上轮 `test_jobs.py:344` 通知断言偶发失败分别保留未归因，本轮均未遇；不宣称永久全量稳定。全量有 6 条已知 PTB retry_after 弃用提示。
