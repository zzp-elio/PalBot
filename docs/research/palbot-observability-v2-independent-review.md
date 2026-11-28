# PalBot 日志 V2 独立审查

2026-11-28（北京时间）。PalBot `bab1eacb692172cd7be8cb3fdb1597291edba9dd`，行为源码与原巡检使用的 `98a0eb1` 相同。正式 MIRIX `9077e4b229dd8f61c5703b431a97788c6b61acfb`。已检查当前 Git 树、独立保留的本地工作树、PalBot 日志与状态边界、相关 OSS 和正式容器。原巡检、本文和实现提议分别阅读。[原巡检](palbot-observability-v2-audit.md) · [V2 设计及任务划分](palbot-observability-v2-design.md)

## 审查结论

1. **先恢复证据，再增加事件。** Worker 入口无文件 handler，父进程丢弃其标准输出与错误。新日志字段的脱敏也有实测缺口。最小措施是复用现有 handler，长期 Worker 按班次单写者，主日志保留能够定位班次的事件。一次性子助手留在主进程。
2. **关键边界现在混在一起。** 一轮模型完成、SQLite Inbox 结算、Telegram API 确认各有独立发生点。MIRIX 的 HTTP `processed`、本机 Cursor 写成、Neo4j 实际产生图事实同样是三件事。先给这些边界可关联的观测，再考虑加细节。
3. **最优先补的是启动失效、上下文与后台关联、真实失败边界。** `search_memory` 已有查询正文抑制。Core 已有保留旧快照的行为，缺的是可判断缓存沿用情况的事件。MIRIX 上游已经有日志可查，生产空库现场能证明健康、空查询与图初始化，真实抽取质量继续以隔离样本和后续实际使用为证。

## PalBot 源码和本机探针

下表中的行号针对本轮基线。运行中的事实与改进判断分别列出。工具、权限、会话和原始作业输出继续各自承担当前用途。

| 路径 | 已核实的记录与缺口 | V2 取舍 |
| --- | --- | --- |
| 主进程、秘书、CLI/TUI | `setup_logging` 给 root 加一个 5 MiB/3 备份的轮转 handler，文件打开时设 0600。配置警告先于 handler。初次 mkdir/open 能抛出并阻断启动，轮转/写入出错则由空的 `handleError` 静默处理。`app.start` 位于 Runtime 构造后，`app.exit` 在 Runtime 的最终清理前，不能据此判断任务、Shell、账本已关闭。启动开关未记录。[logs.py](../../src/palbot/logs.py#L67-L137) · [配置降级](../../src/palbot/config.py#L200-L228) · [Runtime 装配](../../src/palbot/runtime.py#L870-L938) | 启动要能区分功能关闭、配置不完整、已装配及运行故障。补线程/准备/收尾错误状态。日志设施失败只发有限安全提示。 |
| 通用事件、工具与权限 | 普通字符串适用已知值和模式脱敏。结构化字段直接 `str(value)` 时没有同等保证。工具参数另有递归格式化。主动搜记忆和短助手自身工具已经跳过参数、异常对象和原始堆栈。TTS/中途发消息等秘书工具走通用参数预览，正文型参数可进现有预览。权限已有显式 `perm.decision`，工具已有 `call/start/done` 和 outcome。[logs.py](../../src/palbot/logs.py#L107-L137) · [参数格式化](../../src/palbot/logs.py#L194-L222) · [实际入口](../../src/palbot/agent.py#L458-L532) | 保留命令、路径等已有诊断契约。为已知发送内容和指令字段讨论只记字数的例外。默认继续禁止记录记忆查询、摘要正文、密钥、连接串、媒体内容。 |
| 模型请求、流 | `turn.start/end` 有轮数、累计输入和缓存。`agent.py` 一轮可以因超限压缩或推理密文失效多次调用 SDK。已解析终止态和部分用量，但普通路径缺逐次请求的可见首字、总时长、输出用量。流完成、终止快照校验、工具配对及落盘边界分属不同环节。SDK 3.45.0 普通请求默认内部重试 2 次，应用层无法从一次 `create` 推出物理请求次数。[turn](../../src/palbot/agent.py#L347-L395) · [真实请求](../../src/palbot/agent.py#L925-L1054) · [流快照](../../src/palbot/stream.py#L290-L315) | 请求按应用层实际调用计数，使用已有状态和可得用量。缺少终止快照的兼容路径属降级事实，普通回合仍可成功。 |
| Inbox 与会话 | 先耐久写 JSONL，再提交 `history_written_time_at`，再提交 claim。秘书 `finish` 在 agent loop 之后，Worker 随班次结算。初次 claim 位于 `turn_context` 之前，`Runtime._run` 捕获的预模型异常多只进界面。SQLite 的整数 ID 与 JSONL 的散列身份不同。[task_messages.py](../../src/palbot/task_messages.py#L229-L306) · [runtime.py](../../src/palbot/runtime.py#L614-L769) · [finish/回覆](../../src/palbot/runtime.py#L805-L853) | 建立真实认领批次到 turn 的桥接，记录提交后的状态和失败阶段。区分原始历史已耐久但 Inbox 状态未提交的情况。同一输入的 dedupe key 不进日志。 |
| Worker | 子进程 stdout/stderr 为 DEVNULL，`worker_main.main` 无 logging 初始化。旧日志测试里名为 worker 的是 TUI 回合线程。父端已有三类 Worker 异常，握手附近的 ValueError/OSError/EOFError 主要转换成失败原因，未写正常事件。上游账本在识别 PID/nonce 后才切 running 并登记开工通知，最终结算与 `run_result` 登记同事务。共享 Shell/Web 实际在父端 RPC 执行。[Popen](../../src/palbot/worker_runtime.py#L115-L136) · [决策点](../../src/palbot/worker_runtime.py#L247-L332) · [子入口](../../src/palbot/worker_main.py#L229-L251) · [账本](../../src/palbot/task_store.py#L506-L537) · [结算](../../src/palbot/task_store.py#L569-L623) · [旧测试](../../tests/test_logs.py#L140-L209) | 父端记录派工、认领、许可、停写确认与结算。子端写实际模型、压缩和工具生命周期。用 `run_id/call_id` 跨文件合并。 |
| 一次性子助手 | 子助手线程使用相同 `agent_loop`，独立 Shell 管理器，未绑定短跑 ID 到通用日志。只记录结果登记失败，正常返回时由 Inbox 送原父级。主进程关停可以丢弃短跑结果。[subagents.py](../../src/palbot/subagents.py#L50-L151) | 记录真实启动、最终状态和登记/退出丢弃。沿用短跑和父 run 身份，对同一短跑的多个模型回合复用该身份。 |
| 后台 Shell | 已有 `job.start/background/complete/stop/shutdown` 与实际退出码/耗时。共享路径里的 SQLite 作业登记、停止核实、通知登记成功缺串联。Worker 在父端启动作业，短助手用本地 ShellJobs，watcher 的上下文与发起调用不同。[jobs.py](../../src/palbot/jobs.py#L201-L345) · [共享登记与结算](../../src/palbot/jobs.py#L451-L605) · [Worker RPC](../../src/palbot/worker_runtime.py#L432-L454) | 现有事件补归属，区分命令退出、所属进程组停写与通知已登记。无须重复保存 stdout/stderr。 |
| 定时任务 | `CronScheduler.tick` 先调用 due 写 SQLite，随后把下一时刻写规则文件。失败目前多只有 `cron.tick_failed`；持久失败会按每秒 tick 重复输出。定时投入 Inbox 有 `cron_id + due_at` 现成去重，启动会跳过已过去的时刻。[crons.py](../../src/palbot/crons.py#L148-L228) · [due 回调](../../src/palbot/runtime.py#L364-L370) · [去重](../../src/palbot/task_messages.py#L359-L366) | 分开记录入箱已提交与规则已推进，保留停机不补跑的原合同。连续同类失败合并，跳过启动时只报有变化的规则计数。 |
| 上下文压缩、空闲 Dream | 只有 `saved/failed`，无计划、真实/粗估用量来源、摘要请求耗时、原因分类。正常无安全切点和溢出后的失败共用 INFO。摘要生成器直接消费完成快照，没通过普通 assembler。 `compaction.saved` 目前在 commit 回调返回后写，秘书回调中还会刷新 Core，整个事件时间会包含这段读取。[compaction.py](../../src/palbot/compaction.py#L72-L122) · [摘要调用](../../src/palbot/compaction.py#L269-L315) · [落盘和 Core](../../src/palbot/runtime.py#L570-L599) | 用同一个维护 ID 串触发、尝试、落盘和 Core 刷新。实际缩减以相同检查点后下一条普通请求的真实用量为证，注明还受新输入影响。 |
| MIRIX 同步与 Core | 已有 target/advanced/retry/paused/ack。没写首次从 EOF 还是恢复、批次起止、区间实际内容量、回执后本地写入失败与重试阶段。后台线程读最新 target，因此扩展后同一 cursor 的重试区间可变。Core 失败保持旧值，首次为空，正常空库成功也返回空。当前日志区分成功/失败，无法看到是否保留旧快照。[memory_sync.py](../../src/palbot/memory_sync.py#L240-L409) · [memory.py](../../src/palbot/memory.py#L138-L169) · [runtime.py](../../src/palbot/runtime.py#L586-L599) | 输出现有 offset 和进度语义。把 HTTP 回执、游标前进、空批跳过分别标明。继承任务 111 的 8K/32K 软预算及已接受的超时重试语义。 |
| MIRIX 召回 | 英文命名 `embedding` 与 `bm25` 是两次 HTTP，Graph Union 在各次请求的 MIRIX 服务内部。现有 `memory.search` 是去重后的数和合计时间，规划已有用量但无跨线程 turn 归属。主线程可能取消或到期，后台线程仍可能完成；还要区分渲染后是否进入主动工具结果和是否实际注入请求。[memory.py](../../src/palbot/memory.py#L171-L237) · [被动召回](../../src/palbot/memory.py#L250-L346) · [注入处](../../src/palbot/agent.py#L882-L955) | 用本地 recall/turn 关联，记录两路是否尝试、回来的多少、渲染省略数及实际消费。继续只记查询长度。 |
| Telegram | 持久 offset 和接收凭证先写库，媒体准备完成后再唤醒；receipt 当前不能暴露全部入箱身份和去重分支。出站走有限内存 FIFO，`post` 成功仅说明进队，`_retry_send` 知道限流或网络不确定，`_send` 知道分段中的确认边界和格式回退。4 秒一次 typing 一直失败会连发 WARNING。[接收](../../src/palbot/telegram.py#L303-L401) · [持久接收](../../src/palbot/telegram_inbox.py#L35-L76) · [出站](../../src/palbot/telegram.py#L604-L763) | 记录更新已接受、媒体准备、已确认片段数和终态。自动确认也仅表示 Telegram API 回执。合并连续 poll/typing 网络失败，保持当前有限重试、无出站持久队列。 |
| 多模态 | STT 有下载失败、wire 无法自动转写、Telegram 附件失败，多数图片异常在 DEBUG。STT 等待超时后执行器可能稍后写缓存。缓存回读、图片投影、Telegram 下载、语音合成/编码/投递发生在不同入口。泛化为“媒体成功”会失真。[stt.py](../../src/palbot/stt.py#L211-L270) · [wire.py](../../src/palbot/wire.py#L49-L77) · [入站准备](../../src/palbot/telegram.py#L473-L523) · [tts.py](../../src/palbot/tts.py#L48-L109) | 新媒体处理保留格式、数量、字节、耗时和结果，缓存命中/复读按批合计或 DEBUG。TTS 按实际合成、转码、保存路径能力与发送阶段说明。 |

### 复现及纠正记录

| 探针 | 观察结果 | 能证明的范围 |
| --- | --- | --- |
| 离线构造已知假密钥放在 `_RedactingFormatter` 的标量和字典字段 | `scalar_redacted=True`，`nested_contains_fake_value=True` | 确认通用字段脱敏缺陷。未推断真实凭据已经落盘。 |
| 真正调用 `run_tool(search_memory)`，假客户端和临时日志 | 有 `tool.call`、`tool.done`，测试查询正文未写入 | 泛用工具格式化器能打印 `query` 的单独探针不代表实际主动记忆路径。建议保持既有屏蔽。 |
| 当前 Python 3.11.16 在父线程设置 ContextVar，再新开线程 | `new_thread_inherited_context=False` | 验证该环境需要显式传递必要关联。子线程中重新生成的同名 turn 不能充当父 turn。 |
| 在临时 HOME 将日志目录位置预置普通文件，调用 `setup_logging` | `FileExistsError` | “日志失败不应阻断运行”的前提尚未落实于初始化。 |
| `sh scripts/test_background_workflow.sh tests` | **1056 通过，3 条 PTB `retry_after` 弃用提示，129.89 秒** | 本轮独立基线。隔离假模型、临时 JSONL/SQLite、真实临时 Worker/Shell，禁止网络和访问真实业务目录。真实 Telegram、长时在线和正式写入未重跑。 |

## 正式 MIRIX 日志现场

本机只读核对了 Compose 状态、容器日志驱动、日志摘要、PostgreSQL 日志设置和数据计数、Redis AOF 及 Neo4j 日志路径。API、PostgreSQL、Redis、Neo4j 四个容器在采样时均健康。API 与 PG 绑定本机回环，Redis/Neo4j 仅 Compose 内部。正式 PalBot 文件 `~/.palbot/logs/palbot.log` 当时为 0 字节，没有看到 PalBot 实例锁持有者。因此现场没有一个可串接的真实 PalBot 请求。未读取真实会话内容、未调用写入、未重启服务。

| 服务 | 日志位置和留存 | 本轮证据 |
| --- | --- | --- |
| MIRIX API | `~/.palbot/mirix/compose.yaml` 的 `api` 服务。MIRIX INFO 到 stdout，Uvicorn access log 已关闭，无单独应用文件。Docker `json-file` 每文件设 10m、最多 3 个。Docker Desktop 的 `/var/lib/docker/containers/<id>/<id>-json.log` 属 Linux VM，应由 `docker compose logs` 读取。MIRIX retrieval-log 和 Langfuse 关闭。 | 采样 55 行。有 Redis ready、Neo4j connected、1536 维 schema bootstrap，2 条 Graph Union 空库读的 0 flat / 0 graph / 0 graph-only。未看到抽取或写图证据。12 条 Neo4j UnknownPropertyKeyWarning 出现在空库读取现场，现有信息足以定位类别，不能仅凭这次空库查询断言有数据时的后果。 |
| PostgreSQL | 同一 Compose 的 `postgres`。服务日志走 stderr，`logging_collector=off`，`log_statement=none`，Docker 当前驱动选项为空。数据卷 `palbot-mirix_postgres`。 | 114 行内有数据库就绪、checkpoint 和 1 条 `permission denied for table block`，与部署时 Core 账号写拒绝探针一致。七个记忆/会话/检索记录表计数均为 0。 |
| Redis Stack | `redis` 服务走 Docker stdout/stderr，驱动选项为空。命名卷 `palbot-mirix_redis` 保存数据/AOF。 | 205 行内有就绪和 AOF 恢复。只读查询显示 `aof_enabled=1`，`aof_last_write_status=ok`，Search 索引 10 个。 |
| Neo4j | `neo4j` 服务走 Docker stdout/stderr，驱动选项为空。另有容器内 `/logs`，当前是镜像定义的匿名卷。`/data` 是独立命名卷 `palbot-mirix_neo4j`。重建可能换日志身份。 | Bolt 启动与主服务就绪。向量索引 `v7_anchor_name_emb` 为 ONLINE、1536 维，图节点 0。`/logs/debug.log` 292235 字节，`neo4j.log` 3081 字节，`query.log`、`http.log`、`security.log` 为空。 |

Docker Engine 在本机默认是 `json-file`。API 有显式容量上限，其他三个容器未见各自的 `max-size/max-file`。确认了这项运维差异，未测长期日志增长。Docker 的 `json-file` 文档解释了配置和轮换边界。[Docker logging driver](https://docs.docker.com/engine/logging/drivers/json-file/)

```sh
cd ~/.palbot/mirix
./mirixctl status
docker compose --env-file deploy.env logs --timestamps --since 30m --tail 200 api
docker compose --env-file deploy.env logs --timestamps --tail 100 postgres redis neo4j
docker compose --env-file deploy.env exec -T neo4j sh -c 'ls -l /logs'
docker compose --env-file deploy.env exec -T redis sh -c 'REDISCLI_AUTH="$MIRIX_REDIS_PASSWORD" redis-cli --no-auth-warning FT._LIST'
```

从 `api` 看连接、图抽取失败、图初始化和 union 返回数量。确认索引时使用已有容器内 Neo4j 连接做只读 `SHOW INDEXES`，看 `v7_anchor_name_emb` 状态及 1536 维。排查缓存用授权的 Redis `FT._LIST` 和 `INFO persistence`。Core 走 PalBot 的只读连接确认权限和行数。查看实例配置时避免把完整 `docker inspect`、`docker compose config`、环境文件和含正文的 Redis/SQL 样本贴到报告。第三方日志默认在本机查阅，按时间窗和数量摘取再分享。[Compose 日志命令](https://docs.docker.com/reference/cli/docker/compose/logs/) · [通用部署指南](../deployment/mirix-local.md)

MIRIX 源码在 `server/rest_api.py:186–234` 初始化依赖，`5066–5075` 记录 Graph Union 数量，`2959–2976,3056–3065` 的 add 路径可返回 warning。当前 PalBot 把 `processed` 当回执，未观测 warning 数。MIRIX 的 INFO 可以提供关键阶段和失败，应用目前拿不到每次抽取的完整模型调用、用量和图写入明细。上游 `services/frame_extractor.py:348–430,457–492` 在特定覆盖修补条件下可把衍生词项写进 INFO，异常也由上游格式化。关 access/retrieval log 仍留下这部分正文风险。V2 先记为上游边界，建议私有保留、默认按现有级别排障。若用户要求 MIRIX 应用日志也严格只含元数据，应另议有界修改或上游合入，简单切到 WARNING 不能提供完整保证。

## OSS 对照

参考目录以本机 `/Users/zzp/zzp/oss-ref/` 为根。复用 [task-044 的原始比较](task-044-logging.md#3-成熟项目的日志做法各一句加证据)，下面补查与多进程、关联、日志查看及脱敏直接相关的实现。

| 来源与版本 | 可核对的机制 | 对 PalBot 的判断 |
| --- | --- | --- |
| Hermes `1fcc57e6` | `hermes_logging.py:75–107,167–184,253–287,351–398`。按责任拆主、错误、gateway 文件，带会话标记，日志和独立 stdout 有分别的脱敏路径。 | 借角色标签和集中脱敏。Worker 不直接复制第三方 stdout，可控记录走现有 handler。 |
| OpenCode `893e8dc4`、Codex `529d965d` | OpenCode `packages/util/src/observability/logging.ts:16–69,90–101` 有运行标签、key=value、按 channel 选路径。Codex `codex-rs/tui/src/startup_orchestration.rs:896–925` 有私有本地日志层，`core/src/client.rs:2560–2615` 沿已获得的 upstream request ID 关联。 | 用运行和业务键关联，可得的供应商 ID 只作辅助。当前不需要 Codex 的日志数据库。 |
| OpenClaw `f77032845`、nanobot `955b1ed` | OpenClaw `src/logging/redact.ts:158–162,371–427` 有集中且有边界的脱敏，`src/gateway/server-methods/logs.ts:6–17` 提供有界 tail。nanobot `nanobot/utils/log_config.py:19–55` 只在存在时格式化上下文字段，`logging_bridge.py:19–42` 转接库日志。 | 单行、适用才有字段、查看命令先于新 UI。当前 stdlib 已能做，不替换日志库。 |
| Pi `d57c2d2`、OpenMausBot `7117517` | Pi `apps/p2/src/runtime/logs.ts:85–95,129–157,198–243,361–407` 合并完整行后脱敏，限制体积，独立宿主发布有界已脱敏快照。OpenMausBot `connector/src/log.ts:1–23` 对容器 stdout 做单事件脱敏，`apps/docs/content/docs/troubleshooting/logs.mdx:9–39` 将应用日志与对话历史分开说明。 | 只输出有界元数据，把私有历史保留在业务层。正式 MIRIX 用 Docker 日志查看，避免在 PalBot 复制一份。 |
| Letta Code `233c003`、DeepSeek Harness `4b399c39a6` | Letta `hooks/memory_logger.py:114–128,266–294,318–335` 会获取并保存 Core 内容变化，适合专用调试。DeepSeek `packages/telemetry/otel/src/session-log.ts:13–24,203–227` 把带内容的会话采集交给独立策略，`event-log.ts:66–79` 单独发运行事件。 | 采用内容与运行事件的分界。PalBot 不引入正文差分采集或遥测后端。 |
| open-duet `601282f`、comma `66ab3dc9`、sandbox-runtime `f7a0f19`、dsh-superagent-prototype `8c32a9d` | open-duet `backend/app/core/logging.py:6–24` 使用 stdout 级别和时间。comma `systems/station/src/ops/log.ts:1–29` 把简单键值交给 launchd。sandbox-runtime `README.md:302` 使用不透明调用 ID 关联违规，避免按命令正文匹配。prototype 抽查入口、client thread 与部署代码，未找到适用的本地日志留存合同。 | 参考轻量输出与凭业务 ID 关联。服务打包、遥测面板和多个 runtime 采集不适用当前规模。 |

Python 文档明确单进程线程可共用日志文件，多进程共享文件不由普通文件 handler 协调。单写者和目录隔离比为日志增设 RPC 或收集服务更符合当前五个 Worker 的规模。[Python Logging Cookbook](https://docs.python.org/3.11/howto/logging-cookbook.html#logging-to-a-single-file-from-multiple-processes)

## 项目遗漏与历史债务

扫描了 `src/palbot` 44 个 Python 文件中的日志调用、生产入口以及 TODO/显式空实现候选，并对照 Git 树和本地路径执行任务检查及 Markdown 相对文件链接扫描。链接扫描跳过围栏代码，仅用于找候选，逐项核实下面跨当前入口的关键例子。

| 分类 | 已核实的事项 | 处理建议 |
| --- | --- | --- |
| 当前缺陷 | Worker 可观测性缺失、日志写入初始化可阻断、结构化字段脱敏缺口、入箱/结算/投递边界不可追、同步与压缩/召回缺因果证据。另有 Telegram 四秒 typing 异常、cron 持续失败等可形成日志噪声。 | 进入 V2 讨论范围，先修共同基础和高价值链路。 |
| 真实缺口，待产品证据 | PalBot 当前默认文件没有本轮真实流量可供归因。正式 MIRIX 部署和重启已验证，真实账号日常提取、长尾等待与实际检索效果仍需使用。因此不把正式空库或隔离测试等同于生产写入质量。曾记录的 TUI 卸载后偶发回调及 070 退出问题，本轮全量没有复现。 | 保留验证项。用 V2 日志补证据，有可重现业务缺陷再拆修复。 |
| 待文档登记 | Git 树 110 张卡（109 done、042 todo），本地 111 张，加上本地未跟踪且标为 blocked 的 083。042 是已另行裁决的备忘，末尾要求用户决定关闭。091 中出现的另一个 `status: todo` 是卡片示例。两份本地改位置的 Worker 设计导致本地 STATE/决定 039–041 相对链接失效，Git 树仍在原位置。Git 树另有决定 036/038 链到本地未提交的调研，早期路线图有失效的旧测试路径。 | 单独核对这些草稿的归属并做导航修复。旧决定正文保持历史，使用入口索引、补充说明或正式替代规则。 |
| 过时或混合的当前文档 | STATE 的 098 当前焦点重复，渠道路线仍写“出站语音或相册”待做，后文 099 已完成显式语音。代码已有 `send_photo` 和 `send_voice`，入站普通文档/视频仍有边界。早期背景“退出后恢复”同时混写旧 Shell、Worker 停写核实和自动续工。README 未给长期记忆、日志、定时与短助手的当前操作入口。 [STATE](../../STATE.md#路线图尚未建卡) · [Telegram 投递](../../src/palbot/telegram.py#L862-L895) · [README](../../README.md) | 集中整理用户可执行的指南和已验/未验范围。将旧草案和任务卡的历史说明保留为历史。 |
| 明确接受的取舍 | Core 启动和压缩后刷新，失败保留旧快照。8K/32K 软预算，回执不确定允许重试和有限重复。主动检索的取消要等当前 HTTP，召回等待与 16 KiB 注入预算已接受。旧中转缺终止快照时可正常回复但无压缩边界。短助手退出不恢复，cron 停机不补跑，Telegram 无持久出站，同一长期 Worker 一次一班且重启不自动续旧班。[决定 044](../decisions/044-上下文压缩与空闲Dream.md) · [决定 045](../decisions/045-秘书长期记忆接入MIRIX.md) · [原实测](palbot-mirix-memory-v1-validation.md) | 日志解释这些行为，维持产品决定。 |
| 后续功能 | 历史回填、明确忘记、自动 MIRIX AutoDream、普通 Telegram 文档/视频接入、远程/多客户端 TUI、完整并行工具、后台 stdin、Skills 自动学习、按模型能力分流模态。语音工具固定模型/声线属于 099 批准过的局部范围，泛化配置单独评估。 | 留产品路线。图命中率、结构化日期、实际压缩效果和迟到回执先积累证据。 |

`uv run --no-sync --offline --no-env-file python scripts/check_tasks.py` 在本地通过。正式决定、任务卡和现有业务文件留待方案讨论。
