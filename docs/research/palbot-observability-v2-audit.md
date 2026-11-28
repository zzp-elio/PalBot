# PalBot 运行日志 V2：全项目巡检与轻量改进建议（待讨论）

2026-11-28（北京时间）。审查基线 [98a0eb1](https://github.com/zzp-elio/PalBot/commit/98a0eb19727d63ef1662823fa0dadecbbac99eb6)。本稿是源码巡检和设计草案，不是已采纳决定或实施任务。未读取正式 Mac 实例的日志、数据库、密钥或进程状态，未独立运行测试。Codex 报告正式 MIRIX 已部署；本次只能确认仓库实现，不能据此宣称正式实例日志正常。

## 1. 结论与范围

保留 Python logging、现有 event()、key=value 文本、INFO 默认、脱敏后截断、会话与日志分离、5 MiB 活动文件及三个备份。当前问题是架构从单 Agent 演进到多进程、多线程、持久 Inbox 与 MIRIX 后，运行事件覆盖和因果关联不够。不要引入日志平台、OTel、日志数据库、事件溯源或逐 token 日志。

扫描 src/palbot 的主要入口、秘书/Worker/子助手、任务/Inbox/Shell/cron、MIRIX、压缩、模型流、会话、权限、媒体与 Telegram 模块的日志调用及关键生命周期；核对 AGENTS、STATE、README、决定 015/027/039/044/045 和近期卡片。此为静态覆盖巡检，不是每个函数的穷尽正确性证明。

已有 OSS 依据：[task-044-logging §3](task-044-logging.md)（Hermes 1fcc57e6 的 hermes_logging.py:107,253–287,351–398, OpenCode 893e8dc 的 logging.ts:16,60,90–91, Codex 529d965 的 state/src/sqlite.rs:49 与 tui/src/startup_orchestration.rs:896–919）。复用其中本地轮转、进程/会话标识、统一脱敏、日志和会话分离的思路；不照搬多服务平台。独立 Worker 文件方案是针对当前 PalBot 的新增设计建议，实施前由本机 Codex 按 AGENTS 查阅适用 OSS/标准库合同，特别是 RotatingFileHandler 跨进程不协调轮转。

## 2. 现有证据及优先级

| 模块 | 现状与缺口 | 优先级 |
| --- | --- | --- |
| Worker | worker_runtime.py:115–126 Popen 的 stdout/stderr 均为 DEVNULL；worker_main.py:230–252 main 没有 setup_logging。子进程中的通用 turn/tool、API 与 compaction 事件未进入既有 PalBot 文件。监督者仅记录 supervision_error、settlement_pending、final_empty 等异常。 | P0 |
| MIRIX 同步 | memory_sync.py:240–256 启动/恢复；294–333 consider/阈值；369–400 消费。已有 target、advanced、retry、paused、add_acknowledged；没有初始化 Cursor/Target、未达阈值原因、提交开始、区间/条数/类型/估算/耗时的完整闭环。回执不等于全部记忆提取成功。 | P0 |
| MIRIX 检索 | memory.py:138–210 已有 core_read/search/add_acknowledged、route_failed；259–346 被动规划及等待。新线程不自动继承 turn ContextVar；缺少召回 ID、开始与终态、分路数量、合并后/实际注入数量和截断情况，主动与被动难分。 | P0 |
| 模型请求 | agent.py:347–395 turn.start/end 有累计 input/cache、轮数、错误；940–1065 实际 Responses 每步没有成功/开始独立事件。stream.py:290–314 已解析 response_usage 和 verified_output。缺失逐请求 TTFT、完整耗时、输出 tokens、边界核验状态及用途分类。 | P1 |
| 压缩 | compaction.py:72–122 只记 saved/failed；无法看见为何触发、当前用量、计划切分、重试、摘要耗时及压缩后首次真实 usage。Worker 压缩日志也受子进程日志问题影响。 | P1 |
| Inbox | task_messages.py 无专用事件；runtime.py:614–648 实际 claim 后没有接收批次事件，839–853 finish 后也无成功结算事件。已有 recover_interrupted、interrupt_failed。区分 SQLite 登记、历史落盘、claim、模型结束与真正结算。 | P1 |
| Worker 调度 | task_notifications.py、worker_runtime.py:165–345、task_store.py 状态变化已在账本，但缺进程启动/握手成功/真实开工、停止、最终结算与通知登记的运行时间线。 | P1 |
| 子助手 | subagents.py:50–146 正常 spawn 和 finish 未记生命周期，只有 notification_failed。短跑没有完整会话文件，故需要关联父级/子助手 ID。 | P1 |
| 后台 Shell | jobs.py:264,283,342 有 start/background/complete/stop，已有耗时和退出码。主要补 owner、task_id/run_id、共享作业登记与通知结果，不重写作业状态机。 | P1 |
| Cron | crons.py:163–234 只有 tick_failed。创建/取消有工具日志，实际到期/登记 Inbox/下次计划/停机跳过缺事件。不要每秒记录 tick。 | P1 |
| Telegram | telegram.py:371–579,679–763 有附件与发送异常，但收件去重/准备/交接、有限重试和成功投递难关联。不要逐条 typing 或逐轮 poll 记 INFO。 | P1 |
| STT/媒体 | wire.py:76 stt.failed；stt.py:292 下载失败；媒体异常部分 DEBUG。缺新转写耗时、缓存命中、失败占位与附件处理数量；不要输出转写全文和图片。 | P2 |
| 启动/日志本身 | logs.py:297–326,447–456 只为主进程配置；app.start 不含 memory/passive/bm25/cron 等开关；config.py:213,227 的 warning 可能发生在 runtime.py:881 setup_logging 之前。logs.py:81 handleError 静默丢日志；日志 fields 非字符串在 formatter 中直接 str(value)，需要确认新增容器字段也走脱敏。 | P1 |
| 权限/工具 | 015/027 的 call/start/done、perm.decision、reasoning.stale 等应保留。已记录显式 outcome，不重新设计权限。 | 保留 |

## 3. 建议的日志设计

### 3.1 文件、关联与级别

主进程继续写 ~/.palbot/logs/palbot.log。不要让多个独立 Python RotatingFileHandler 同时轮转同一路径。建议独立 Worker 进程写 ~/.palbot/logs/workers/<run_id>.log，由同一 setup_logging 支持显式输出位置，沿用私有权限与脱敏；父进程在 worker.start/settled 事件记录可定位文件和 task/sub/run ID。每个文件有大小上限，按实际需要保留最近若干结束班次或时间范围（具体数量/大小待定），只清理已结束且确认停写的旧日志，不碰会话和任务文件。一次性子助手是线程，继续主日志。MIRIX server 的独立日志留在部署侧，记录其实际路径/查看命令，不复制所有上游日志到 PalBot。

每行公共字段：时间、level、pid、role、turn_id、event、已有业务关联 ID；仅在适用时增加 task_id、sub_id、run_id、subagent_id、job_id、message_id/batch_id、request_id/round/attempt、recall_id、sync_start/end。沿用 ContextVar 与显式跨线程传递必要关联；不新增持久 trace 表、不把 ID 注入 LLM 文本。跨进程使用已有身份字段，批次同步以原始 byte offset 关联即可。

INFO：生命周期的开始/终态、状态真实变化、模型请求摘要、计数与耗时；DEBUG：未达阈值检查、缓存命中细节、按需的脱敏有界查询预览及检索记录 ID/类型；WARNING：降级、部分失败、重试、边界不可核验等；ERROR：操作不可继续、线程或进程异常、写入失败。用 monotonic 计算 elapsed_ms，真实墙钟标记时间。未知字段省略，不用 0 冒充缺失数据。保留现有工具参数预览，不默认记录完整 prompt、用户对话、图正文、Core/Vault 正文、密钥、DSN、媒体 base64、原始工具输出。对新增字段（包括列表/字典）走统一脱敏和截断。日志失败不应卡住业务，但需要一次有限的、无敏感内容的提示；不能递归写日志。

### 3.2 MIRIX 优先补齐的事件（名称可沿用已有命名）

- memory.config / memory.sync_start：enabled、passive、bm25、host、阈值、首次初始化/恢复、cursor、target、EOF。Core 读开始/完成/失败；实际 rows、字符/字节、耗时、沿用旧快照还是空值。
- memory.sync_check（DEBUG）：turn_end 或 compaction、target、EOF、粗估新增 tokens、阈值、结果（below_threshold / registered / no_new_data / paused）。不重复扫描只为日志；现有阈值估算提前达到时只报已估算或达到，不假装完整计数。
- 保留 memory.sync_target：原 target、新 target、cursor、force/trigger、来源 turn 或 compaction ID。
- memory.sync_batch_start / memory.sync_advanced / memory.sync_retry：本批 start/end、估算 tokens、材料数、文本/图片/转写/工具/通知统计、payload 字节、耗时、attempt、回执 status、推进后 cursor/target/剩余字节。空批跳过与 processed 区分。失败/超时不可说已写入；processed 只称正常回执。
- memory.recall_start / memory.passive_plan / memory.search_route / memory.recall_done：recall_id、active/passive、父 turn、批次或 call_id、query 字符数、构造用量/耗时、embedding/bm25 各自耗时/结果数、合并去重后各类型数、graph_fact 数、渲染前后条数/字节、截断/省略数、实际是否注入、空/部分/失败/超时/取消/迟到丢弃。Graph Union 是上游一次检索内的行为，PalBot 只能记录服务声明/实际返回类型，不虚构三路独立耗时。调试查询正文默认不输出；如用户确需看查询，可在 DEBUG 记录脱敏有界预览；不记录 Vault secret_value。
- 正式 MIRIX 独立运行日志应能查模型请求失败、图抽取/写入与 Redis/PG/Neo4j 错误。仅从正式部署本机状态核实，不能拿合成验收实例的日志路径冒充真实路径。

### 3.3 模型、压缩、任务和入口

模型每次实际请求记录 request.start / request.end（purpose=normal/passive_plan/compaction，role，round/attempt，模型，input item count，已存在的 usage 输入/缓存/输出，首个可见文字和总耗时，状态，response/output 核验、可取得的 request/response ID）。首字应明确是可见正文而非 reasoning delta；无正文的工具步骤为无值。SDK 未提供的 usage/ID 不造。普通 turn.end 继续汇总，另明确运行时 Inbox 已 finish 与渠道交付状态，不把模型返回当作 Telegram 已送达。避免逐流事件日志。

压缩用 compaction.start/plan/attempt/saved/failed/yielded，记录触发类型（normal/emergency/overflow/dream）、前次真实 context tokens、边界、保留/摘要材料量、摘要耗时/用量、重试/冷却；压缩后首次业务响应的真实 input usage 用 checkpoint ID 关联，而非估算压缩后 tokens 冒充实际。明确与 MIRIX AutoDream 不同。

Inbox 记录成功登记/实际认领/finish 或中断；记录 message_id、来源 kind、目标 recipient、批次、数量及已有时间可算的等待。只在真实状态变化后记录，不在轮询中输出空批。任务记录 dispatch/claim、worker.spawn、handshake/started、stop_requested、settled、run_result 已入箱；同一事件只在权威状态变化处记录。避免每次 get_task、进度刷新、RPC heartbeat、队列空闲输出 INFO。共享 Shell 在现有事件中补 owner、job_id、run_id、完成通知；短助手 spawn/finish/result_registered；cron.create/cancel/due/next_at/skipped_on_start；Telegram 收件/媒体准备/交接/投递终态，重复回执 DEBUG、限流/失败 WARNING；STT 缓存命中或新转写的计数、耗时，缺失占位只记原因。

## 4. 验收与建议拆卡（尚未登记）

A（先做）日志公共关联与独立 Worker 文件、生命周期及安全轮转；B MIRIX 同步/检索可观测性及正式部署日志路径核实；C 补齐模型每步、压缩、Inbox、任务、Shell、cron、子助手与 Telegram/STT 的关键日志；D 运行说明与一次真实合成验收、路线图清理。可按用户使用痛点合并或拆分，避免为每条日志建一张卡。

验收：用临时目录/假客户端串起一条 user -> Inbox -> turn -> tool -> Worker -> run_result -> secretary -> delivery；模拟 MIRIX 未达阈值、压缩强制登记、成功回执、失败退避/取消、截断；验证关联 ID 一致、终态真实、无逐轮轮询刷屏、日志轮转私有权限与敏感值不泄露。Worker 必须通过真实独立进程写日志并验证 parent 不争抢同一文件；测试不联网、不碰正式数据。最后只用用户授权的本机合成样本确认部署日志路径和服务状态。继续项目的隔离全量回归、ruff、check_tasks、diff check。具体实现、OSS 核验和任务编号等用户讨论后决定。

## 5. 其他可能遗漏的任务（从代码、STATE 和 README 交叉看）

- 明确遗漏的文档收口：task-042 仍为 todo，但末尾 2026-11-12 已说明各条均有去处；按原规则只有用户可决定关闭。STATE 路线图仍写后台任务/子 Agent/插话持久化待做，同时 084–099 已有对应实现；出站语音一处列未做、后面又列 099 已做。逐项按真实能力修订，勿一刀切认定所有老路线图均完成。README 已有压缩、后台任务和 STT，却尚无长期记忆启用/关闭、MIRIX 操作与日志入口、cron/短助手/语音发送说明。建议集中收口，不改旧决定正文。
- 正式部署验收：Codex 口头报告成功，仓库 docs/deployment/mirix-local.md 是通用说明，未确认正式实例的实际启动/停止/status/logs、持久卷、重启、当前模型和图状态。先记录正式路径与操作命令，不泄露凭据；做一次短合成写读、断开降级和重启检查。是否需要一键脚本视现有部署而定，不重复造工具。
- 待实际使用观察：被动检索延迟（已有 7.39/21.70 秒自动等待单次样本）、16 KiB 返回预算导致图事实可能省略、结构化事件日期、后台抽取耗时、主动检索停止等待、长期 Core 滞后。已有决定或明确取舍，不新建修复卡，仅借本次日志获得证据。
- 仍明确未实现但非紧急：MIRIX AutoDream 自动触发、历史回填、明确忘记；普通 Telegram 文档/视频入站；关机期间 cron 不补跑；完整并行工具、后台 Shell 交互输入、Skills 自动学习；模型能力按模态分流。都不是这次日志任务范围。按实际需求再选。
- 进程级长期运行恢复、日志留存周期/容量与真实 Telegram/Worker 端到端试用是需要验证的产品运维问题，不等价于全部功能缺失。已有 launchd 模板和账本恢复，不重复设计。

## 6. 本稿边界

只提交研究文档，未经用户批准不登记新决定/卡、不改 STATE、不改运行代码、不启动或停止正式实例。不将本次静态巡检标为全量回归通过；现有 1056 项是 task-111 的 Codex 报告。本轮不能核实本机真实日志是否存在或完整。
