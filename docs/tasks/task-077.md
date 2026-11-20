---
id: task-077
title: Telegram持久收件与完整投递交接
status: done
depends_on: [task-076]
created: 2026-11-19
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

老板主要用Telegram。已经收下的话不能在重启时从内存消失；一条答复有多段或文件，也不能因为发送结果不明就整条再发。

依赖：[task-076](task-076.md)。这是t1090提前编排的实施卡，只有本卡被用户转交才执行；后续卡不自动开工。

## 参考的 OSS 实现

nanobot `955b1ed` accepted/delivered区分、Hermes `1fcc57e6` ACK与忙时控制、Comma `66ab3dc` 未知外部效果不重放；PalBot实际PTB接收/owner校验复用，不能假设回调返回就是确认上游顺序。 证据入口：[生命周期审计](../research/palbot-worker-lifecycle-oss-audit.md)、[能力审计](../research/palbot-background-capability-audit.md)、[进度专题](../research/palbot-worker-progress-design.md)、[控制流程账本](../research/task-067-oss-control-flows.md)。固定版本阅读证据不等于运行验证。

## 如何做（技术实现）

本轮统一口径以[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)为准；旧决定正文保留历史，新契约直接落实在下述规则。

输入：[主设计](../research/palbot-secretary-and-workers-design.md)、[完整路线与共同契约](../research/palbot-background-implementation-roadmap.md)、[决定034](../decisions/034-后台汇报由秘书路由Telegram.md)、前卡实际实现及执行记录；当前状态只认STATE。

1. 先核对当前安装PTB的start_polling/getUpdates确认顺序（仅离线源码/假SDK），再选最小适配。若默认poller会在本地持久化前推进offset，替换其拉取确认层，保留现有Application/handler/owner鉴权，不在回调中“补落盘”后声称可靠。可接受输入的规范化envelope+update_id/offset同事务保存后，才推进下次offset。
2. owner/chat鉴权先于媒体/业务保存；接受的envelope、update/message ID、附件file_id及下载必需定位/顺序/状态先同库耐久保存再推进offset，不等附件下载。只处理已支持正文/语音/图片音频，不新增入站文档视频；非owner只做最小过滤确认。媒体下载/转写另队列异步做，临时文件同步原子交接、成功才交模型；失败留待处理/错误事实，不伪造可用引用。直接状态/强停走独立优先路径，不在媒体FIFO/下载锁后等待，后续普通正文按原顺序规则。
3. 已接收用户消息进入秘书队列，合并保留有序source_message_ids、原TG引用/目标和附件顺序；接071处理回执，写main只标history_written，模型发起/结束/回合处理分记，工具副作用另有call意图/结果。恢复只展示/提示未处理，旧输入不自动入模重跑或变成fresh继续。原生reply_to用持久chat/message→question映射定位原问题，文本引用不能生成批准；多义才澄清。正文/工具历史沿原main语义，不假称所有帮助气泡都同步。
4. 复用071/074 outbox覆盖所有现有TG助手正文、send_user_message、文件/分段及任务通知，统一发送适配器而非每处独立send。每段/文件有稳定键，sending前提交，成功留Telegram回执；HTTP超时/断线后无法确认记unknown，不盲重发已成功前缀。仅确定未发失败才按现有错误策略重试，清理保留最小收据和引用关系。
5. owner鉴权直接任务状态/强停按钮完善文本/文件错误提示，不靠模型才能停；普通停止仍合作提示。收到旧run按钮/重复回调不误作用；不能让消息文本冒充审批能力。未知发送可由用户/秘书查看核对，重发是新显式动作不是自动重试。
6. 手机App关闭无需PalBot知道；后端/网络需在线，输入持久化不等同远端必达。普通本地聊天仍不镜像，TUI混入口无缝切换不纳入。涉及SDK确认顺序、分段结果须写回实际证据，不仅贴文档。

## 要创建或修改的文件

适配 `telegram.py` 收发边界、`runtime.py` 可信输入ID与 `session.py` 耐久写入，扩展071Store/outbox，不重复建库。新增 `tests/test_telegram_durable_inbox.py`、`test_telegram_durable_outbox.py`、`test_telegram_task_controls.py`；034/031实施记录、本卡/STATE、用户可靠性说明。

## 验收标准

- 语音下载永久失败/转写卡住，元数据已保存且offset已安全前移；紧接的owner强停绕过媒体队列及时作用正确run，不能靠先取消整个接收器伪通过。普通后续正文不误合并成附件标题。
- 历史写后、SDK请求标记后、工具效果后三点崩溃，原IDs/处理状态准确，恢复不自动重放；TG reply匹配原question，未知引用不猜。

- 假Telegram服务器记录每次getUpdates offset；故障分别在写库前/后和目标JSONL前/后，重启不越过丢失输入、不重复正文；测试必须验上游确认顺序，不只mock自己的enqueue返回值。
- 媒体下载半途/路径逃逸/磁盘满/非owner均不产生已可消费伪引用；重复update只一份可见输入。
- 分段第一段成功第二段unknown、文件发送成功回执前崩溃，重启不重发成功前缀或unknown；明确未发失败可按状态恢复，最小receipt仍在。
- 模型服务挂住时owner仍可get任务和force正确run；普通聊天/审批/文件与069退出、共同历史回归通过。
- 定向 `pytest -q tests/test_telegram_durable_inbox.py tests/test_telegram_durable_outbox.py tests/test_telegram_task_controls.py`；只用假transport及临时媒体，不连接TG或真实收件箱。

按路线离线隔离说明，用既有环境 `uv run --no-sync --offline --no-env-file pytest ...`，子进程有限超时/finally回收；另跑ruff、`python3 scripts/check_tasks.py`、`git diff --check`。缺依赖不安装，隔离方案不误伤Mac Seatbelt夹具；实际未测边界写明，不用假API代替真机/真实渠道证明。

## 不要做的事

不新增入站普通文档/视频支持，不承诺端到端exactly-once、不用Telegram offset作为模型已理解证明，不自动重发unknown，不强迫全部本地聊天发TG，不做远程关闭后端。

不读真实.env/日志/live session/assert，不请求付费或真实API，不启动实际Bot/Codex、不装依赖；不擅自commit/push。只可运行隔离假组件和自己创建的有超时测试子进程。

## 备注

追加审查收口依据：[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)。

对应技术决定：[实施契约](../decisions/034-后台汇报由秘书路由Telegram.md)。

完成后本卡追加实现边界、实际命令结果/未验证项、共用接口签名，更新STATE、对应决定实施记录和用户说明；不改写已完成任务/旧决定正文。不在路线另维护一份实时状态。交Mika独立审查后由用户决定是否提交及交下一卡。若需改变既定产品范围先报告；纯工程落地与测试不再推给用户设计。


### 实施范围补记

- PTB 22.8 安装源码 `telegram/ext/_updater.py:338–366` 在内存 queue 入队后推进 offset，`:391–409` 停轮询时再次确认。 `telegram/_bot.py` 的 `get_updates` 契约以发出更高 offset 作为远端确认。生产 Telegram 入口改用自身拉取确认层，沿用 Application 和处理器。
- `telegram_inbox.py` 与 `task_schema.py`、`task_store.py` 扩同库记录。Runtime 增加可信的已准备消息交接和回合出站入库回调。沿用 TaskMessages、TurnReceipts、TaskOutbox，并补出站状态查询。 `telegram_media.py`、`media.py` 确保入库文件验证、同步和原子公布。为保持重启后文件字节一致，Telegram 文件出站在任务产物保护根内暂存固定副本。
- 调整已安装 SDK 的假入口和版本断言，新增任务卡要求的三个测试文件。用户说明和决定 031/034 追加实际边界。

- `tools.py` 仅补 Telegram 发送结果未知的工具返回措辞和错误码，防止把“未确认”误交给模型当“确定未发”。 `task_store.py` 提供强停短按钮的 run→task 归属查询，执行仍交 076 调度器核验。

### 实施记录

- `TelegramInbox.receive(scope, update_id, envelope)` 同事务写规范收件和下次 offset。生产 Application 不创建 Updater。PTB 22.8 的 `Bot.get_updates`（`telegram/_bot.py:4679` 起）说明远端在看到更高 offset 时确认，`ext/_updater.py:338–409` 的默认推进发生在内存入队及停轮询确认。新的 `_poll_once` 在提交后才交 Application 处理，过滤的非 owner 更新只留下游标。游标按 bot 与 owner 划分，久未更新时回到不带 offset 的拉取。
- `Runtime.submit(..., telegram_prepared=True)` 事务领取已准备的输入，随后沿现有有序 ID、原生同 chat 引用、附件双篮子、JSONL 及 `TurnReceipts` 交接。旧 envelope 或中断回合可在 `/inbox` 核对，重开服务不会自动交给模型。媒体验证、原子公布及已配置本地转写在单独队列中进行，失败保留原因及原定位。
- `TurnView.enqueue_reply(turn_id, text)` 在回合处理标记之前写出站意图。TG 助手正文、工具发送、审批提示和任务通知使用同一领取、分段和回执路径。待发工具文件从通过工具校验的路径复制并同步到产物保护根内。已发送文本及文件的临时副本可清理，Telegram 回执及原问题映射保留。 `/outbox` 可查未结算分段，未知结果和已经成功的部分均不自动重发。
- `/task` 的强停按钮编码原 run。收到后由账本查任务归属，仍通过 076 调度器校验当前班。直接控制无需等待媒体或模型。入口取消并等待收发协程，Runtime 停止派工和回收仍沿 076，Store 最后关闭。

- 原 `test_telegram_media.py` 的入口关闭夹具改用临时任务账本，继续验证实际接收协程取消及临时下载清理。

### 验证结果与未验证项

- 基线为 `30d81662f8862233c75bff5327d744c79c5a70a3`。使用既有 uv、临时源码、独立 HOME 和可继承的 Python TCP/DNS 阻断。077 专项 **13 项通过（11.64 秒）**。069 退出、Telegram 和媒体回归 **62 项通过（10.26 秒）**。071 与 073–076 关键定向 **122 项通过（147.02 秒）**，含 Mika 的 **21 项**独立夹具。最终仓内全量 **893 项通过（169.97 秒）**，没有把独立夹具计入仓内。
- 通过 PTB 的 HTTP 请求层记录实际 `getUpdates` 参数。写库前模拟失败保持原 offset，写库后模拟中断使用已提交的 offset，均保留正确的后续行为。另测 JSONL 两侧中断、发送意图失败不标 handled、媒体永久失败与路径逃逸及磁盘满、未授权更新仅推进游标、分段和文件回执未知、下载和转写未返回时的直接强停、重复及旧 run 按钮。原请求和工具效果中断由 071/074 回归覆盖。
- Ruff、82 张任务卡一致性和 diff 检查通过。已核实本卡新场景登记的 **3 个**真实临时 Worker 进程组无残留。PTB 真实服务、模型 API、实际语音识别模型及非 Python 命令的系统级禁网未验证。保留 070 TUI 偶发退出竞态未归因说明。本次未实施 078–082，未提交或推送，交 Mika 独立审查。

### 2026-11-20 Mika 独立审查记录（北京时间）

- 以 `30d81662f8862233c75bff5327d744c79c5a70a3` 为基线独立核对实际差异与安装版 PTB 22.8 源码。默认 Updater 的内存入队/offset 顺序与本卡记录相符；生产改用持久游标后再确认。未启动真实 Bot/Codex，未读真实配置、日志、live session 或 assert。
- 只在临时源码、独立 HOME、既有 uv 下复跑：`pytest -o addopts= -q` **914 项通过（177.24 秒）**，其中仓内 **893 项**、复用的 073–076 独立回归 **21 项**。另增仅在临时副本的独立对抗夹具 **5 项通过（1.99 秒）**，未重复计入仓内/全量；077 仓内专项 **13 项通过（7.32 秒）**，是全量子集，不另累加。
- 新增独立项通过真实 PTB HTTPXRequest 请求边界的内存假服务验证：下一次 offset=44 前 owner 正文/语音定位均已入库、非 owner 正文不落库；语音准备阻塞不阻塞拉取、失败后后续正文保留原 ID 且不冒充标题；SDK 成功后回执提交前/后中断均不重发；三段中的确定未发退避只重试失败段，不重发成功前缀；文件退避重试保留固定暂存字节而非后来改写的源文件。仓内及既有独立回归覆盖未知结果、JSONL/请求/工具效果断点、直接控制、真实临时 Worker/Shell、五席调度与 073–075 交错。
- 仓内 Ruff（排除临时审查夹具）、82 卡一致性、diff 检查通过。验证最小 Worker 环境继承 Python TCP/DNS 审计阻断；这不是所有外部命令的 OS 级禁网。仅扫描本轮临时目录：201 份带执行表账本，129 个真实 nonce Worker PID、11 个所属作业 PID，检查时全部不存在；自建进程均有超时和 finally 回收。
- 未发现本卡阻断；按 t1095 持续授权仅精确本地提交 077、不推送，不实施 078。全部既有无关 dirty 保留，混合 STATE 仅暂存本卡焦点和索引。以上为独立实测，区别于上文 Codex 自报。真实 TG/模型 API、实际语音模型及物理断电未验证；070 TUI 偶发退出竞态仍未归因，本轮未遇，不能称永久全量稳定。新增独立夹具有 6 条 PTB retry_after 弃用提示，不影响通过。
