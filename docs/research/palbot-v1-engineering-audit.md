# PalBot V1 工程体检

2026-11-29 · task-120 · [审查基线 58b32f6](https://github.com/zzp-elio/PalBot/commit/58b32f61799b15094804060665cd350002c8f430) · [原始审查范围](palbot-v1-engineering-audit-scope.md) · [逐文件覆盖矩阵](palbot-v1-engineering-audit-coverage.md)

## 结论

V1 的主路径已经统一。TUI、兼容 CLI 和 Telegram 使用同一个 Runtime 装配入口。长期任务拥有独立 SQLite 账本、Worker 进程、共享 Shell 管理器和明确的重启边界。摘要与长期记忆各有自己的恢复合同。工程收口应优先修入口失效和故障隔离，再处理历史增长、测试可信度和发布入口。目录布局可以留到确有第二处重复或改动难以落地时再决定。

三条故障在合成环境实证。Telegram 独立入口可能在线程死亡后继续显示进程存活。损坏的定时规则文件能阻断秘书启动。TUI/CLI 的普通文字提交会在媒体目录不可用时失败。另有一条长期常驻成本可以直接量化，Inbox 对原始 JSONL 每条新消息都做一次整文件去重扫描。首轮隔离全量暴露了已有的旧 TUI 通知测试偶发，失败完整保留到基线，不据此推断正式 V1 主链丢消息。

P1 表示产品入口或主要合同有明确故障路径，P2 表示可触发的局部错误、性能或测试可靠性，P3 表示维护或发布成本。只给有证据的项目分级。没有按行数、文件夹数量或配置项数量打分。

## 范围与基线

- 远端基线有 350 个跟踪文件，含 44 个生产 Python 模块、3 个独立提示词、1 个内置 Skill、65 个测试文件、4 个脚本、224 个 docs 文件、9 个根级文件。总计 68,435 行，生产目录 17,651 行，测试目录 21,488 行。矩阵包括全部路径，历史材料标记的是定位、引用和当前适用性核对层级。
- 生产和测试 Python 全量解析 AST，按模块记录定义、导入位置和依赖作用域。关键调用、故障路径、状态迁移和相应测试交叉深读。对文档逐文件提取标题、卡状态和相对链接，对仍面向使用者的索引、指南、部署、决定替代链和测试指引核对实际实现。历史卡的旧实现描述按当时口径保存。对历史卡做目录和合同归属核查，未逐条重验它们记录的旧版本运行结果。
- 审查从远端主线建独立 worktree，复用既有解释器和依赖，无安装变动。原工作树存在未提交文档修改、移动候选、独立设计和未跟踪的 task-083，归属和是否发布留给用户。基线只统计远端 Git 跟踪路径。全量命令运行在仓库自带隔离夹具，正式日志仅按已知事件名聚合。未读取正式凭据、会话或记忆数据库。

## 依赖与真实数据流

```mermaid
flowchart TD
  EP["__main__ · TUI / Telegram / CLI"] --> RT["open_runtime / Runtime"]
  EP --> RO["只读历史查看"]
  RO --> JS["JSONL / session"]
  RT --> IN["AgentInbox / V1TaskStore"]
  TG["Telegram poll + media"] --> IN
  CR["CronScheduler"] --> IN
  IN --> JS
  JS --> AL["agent_loop / TurnAssembler / wire"]
  RT --> AL
  AL --> TOOL["工具表 / 权限 / 输出"]
  TOOL --> SD["协调器 / dispatch"]
  SD --> WP["Worker supervisor / 子进程"]
  WP --> IN
  WP --> SH["SharedShellJobs / 受控 Shell"]
  AL --> CM["Compactor / 响应边界"]
  CM --> JS
  JS --> MS["MemorySync / byte cursor"]
  MS --> MI["MIRIX API"]
  AL --> PR["PassiveRecall / 主动检索"]
  PR --> MI
  RT --> PG["Core 只读快照"]
  AL --> TG
  AL --> EP
```

图中箭头描述运行数据和调用方向。导入图的完整边表在[覆盖矩阵](palbot-v1-engineering-audit-coverage.md)。“E” 是模块执行期（含条件顶层导入），“L” 是函数内，“T” 是 `TYPE_CHECKING`。44 个节点共 203 处内部导入，去重 196 对。181 处执行期、17 处局部、5 处类型导入。仅 E 的 SCC 为零。加入 L 后有两组非平凡 SCC，加入 T 后额外把 `task_notifications` 并入小组。统计不把 RPC、进程参数和工具注册表视作 Python import。注册表 `tools.TOOL_HANDLERS`、`agent.run_tool`、安装入口及 Worker/Shell 的 `-m` 字符串另外按调用点核对。

| 环或交叉依赖 | 证据和意义 |
| --- | --- |
| Agent 与 Worker 装配 | `agent → tasks → worker_runtime → subagents → agent` 中 `tasks.py:139` 的 Worker 引用是局部导入。工具分发和子角色共用 loop 是有意的行为复用，当前启动无顶层环。类型边 `tasks → task_notifications` 本身不参与运行装配。以后若改变角色执行边界，先用 v1 workflow 验证导入与调用。 |
| 日志、工具与持久化大组 | `logs.py:27 → sandbox.py:11 → output.py:77 → logs` 的最后一跳在清理异常路径。`logs.py:316 → tools.py:30 → logs` 因日志调用工具里定义的凭据名。另有 `jobs.py:547–548 → task_messages / worker_progress`，其后者直接或间接返回工具和账本。SCC 有 14 个模块，可沿覆盖矩阵复算。主要代价是日志、进程回收或测试初始化改变时影响面难判断。 |
| 实际运行根 | [`__main__.main`](../../src/palbot/__main__.py) 选择入口，`--history` 只读。[`open_runtime`](../../src/palbot/runtime.py) 在实例锁下解析设置、开账本、读取耐久会话，并始终传入 `AgentInbox(store)`。`Runtime.start` 接受恢复后的 pending，处理中的消息转为 interrupted，不重放在途工具。TUI 直调模式仍在测试夹具活跃。 |
| 落盘与发送 | [`AgentInbox.write_history/claim/finish`](../../src/palbot/task_messages.py) 是 JSONL 到 SQLite 的交接点。模型事件由 `stream.TurnAssembler` 确认，`wire.build_input` 负责历史投影。原生 commentary 走 `Runtime._turn.on_text → TelegramEntrance._post_commentary`，最终答复走 `finish → reply`，均与当前视图绑定。 |
| Worker 与重启 | `tasks.V1TaskCoordinator → task_notifications.V1TaskDispatch → worker_runtime.V1WorkerSupervisor`。独立 `worker_main` 通过启动握手、RPC 和控制通道接受输入，Shell 归父进程 `SharedShellJobs` 及独立组。`task_store.py:164–178` 为每次数据库操作建立短连接和写事务。恢复会核验停写和持久状态，不能证明已停时按原占位合同处理。 |
| Cron、短助手与媒体 | cron 规则文件与 Inbox 用 `cron_id + next_at` 去重衔接。短助手有独立并发上限、结果回父级，退出时清理共享作业。Telegram 媒体先进入 preparing，媒体与 SQLite 持久引用衔接。TUI 本地媒体同步准备，STT 和缓存由独立 transcriber 管理。 |
| 记忆与压缩 | 响应边界和摘要写入 JSONL 维护记录。`Compactor` 用现有用量与闭合工具组切分，Worker 与秘书共用引擎。普通记忆按原始 JSONL 字节偏移在后台同步，显式 remember 走独立有界临时队列，普通 Cursor 只在常规回执后推进。被动召回保持一次询问模型的规划，有期限和迟到结果丢弃，Core 只读连接有连接和语句超时。 |

## 问题清单

| ID / 分类 | 证据与影响 | 最小建议与验收 |
| --- | --- | --- |
| **F1 · P1 确定缺陷** Telegram headless 进程可能失去入口 | [`__main__.py:39–51`](../../src/palbot/__main__.py#L39) 启动线程后打印已启动，再在信号管道读阻塞。`telegram.py:235–276` 遇不可重试错误时报告后结束线程，无信号通知主线程。用真实 `TelegramEntrance`、合成 `InvalidToken` 和假 Runtime 走入口，确认线程退出、主进程仍会等待且管道不可读。纯 Telegram 使用者只剩日志里可见的失效。LaunchAgent 模板本身也没有看门狗。 | 给独立入口传递终止状态或共享等待事件。保留可重试连接恢复和 TUI 可继续的合同。假 PTB 验证已启动、不可恢复错误、主动 SIGTERM、资源回收及退出码。无需引入重启框架或轮询健康服务。 |
| **F2 · P1 确定缺陷** 定时规则损坏阻断整套秘书启动 | [`crons.py:165–183`](../../src/palbot/crons.py#L165) 只捕获文件不存在，JSON 解析/结构错误直接传播。[Runtime.start](../../src/palbot/runtime.py#L241) 在启动 Worker、记忆和秘书线程之前启动 cron。独立临时文件取截断 JSON，`CronScheduler.start()` 实际抛 `JSONDecodeError`，文件原样保留。作用于损坏、外部错误编辑或旧格式不匹配的启动，不推断正常写入会自行损坏。 | 单独禁用本次 scheduler 并报告具体故障。保留原文件，禁用期间明确拒绝管理写操作，避免空列表覆盖。主对话、Worker 正常启动并通过错误文件不变断言。 |
| **F3 · P2 确定缺陷** 可选媒体目录故障会让本地纯文字不能入箱 | [`media.py:309–322`](../../src/palbot/media.py#L309) 无附件时也先建立 `MediaStore`，[`runtime.py:348–376`](../../src/palbot/runtime.py#L348) 捕获 `OSError` 后提前返回。用临时普通文件代替媒体目录，纯文本实际得到 `NotADirectoryError`。Telegram 的纯文本持久入口没有此依赖。TUI 同时在提交前清空编辑框和附件托盘（`tui.py:1228–1288`），失败反馈和“未排队的成功”共用布尔返回。 | 先为普通文字推迟 MediaStore 初始化，验证坏媒体目录下正文仍耐久入箱。附件失败仍须说明原因并维持可重试材料。若要修改返回类型，单独核对 TUI/CLI 的“已排队”合同。 |
| **F4 · P2 已量化性能债务** 历史越长入箱越慢 | [`task_messages.py:229–258`](../../src/palbot/task_messages.py#L229) 每条输入单独调 `append_durable_item`，[`session.py:260–298`](../../src/palbot/session.py#L260) 持独占锁从头解析，即使是首次出现的消息。10,000 行、1.58 MB 中位数 14.9 ms，100,000 行、15.8 MB 为 150.1 ms，各三次、本机临时文件。单条是 O(历史)，批内重复扫描。真实硬盘、历史规模和来信延迟未作等同。压缩不会缩小原始文件。 | 先在现有日志观察真实历史量和耐久入箱耗时。若成本已达可感知，优先批内一次去重扫描或利用已加载的稳定身份，保留崩溃后去重、半行修复、fsync 与不可覆盖冲突，禁止为了性能放松耐久。尚无须引入新数据库或索引协议。 |
| **F5 · P2 实测测试不稳定** 旧 TUI 读到了不同的最后一条 | [`test_jobs.py:325–353`](../../tests/test_jobs.py#L325) 以 `history` 内存和 `is_busy` 判就绪后立刻读磁盘末条。`runtime.py:572–574` 先改内存后保存，`runtime.py:748–788` 的旧 wake-limit 分支可无活动回合。首轮隔离失败时磁盘末条还是上一条助手答复。`task-089` 记录过同形失败，`task-076` 同用例另曾遇 UI 卸载边界。时序窗口明确，正式 V1 是否存在独立问题待 V1 测试证据。 | 等待本测试所断言的 durable 和 UI 条件，并保留真实 Shell；对生产入口用持久 Inbox 的等价合同作为主验收。保持失败样本，不删除历史证据或用盲目 sleep 掩盖。 |
| **R1 · P2 待证伪** 本地大媒体与 STT 的退出预算 | [`tui.py:1282`](../../src/palbot/tui.py#L1282) 在输入事件同步调用提交，`media.py:169,179,182,206–226` 一次读取全文件、转换、哈希并写入。与 Telegram 有界下载不同，本地大音频没有同样的前置字节上限。[STT](../../src/palbot/stt.py#L245) 单线程队列超时后保留识别任务以写缓存。没有正常大音频耗时和退出实测，不能断言卡死或应该统一不同渠道上限。 | 用合成大音频测 UI 心跳、占用及取消，复核 STT 超时后的队列与进程退出。需要时加明确负载限制和已有任务的退出策略，保留缓存以及已写会话。 |
| **R2 · P2 待证伪** 停止后阶段交错可观测性 | [Runtime.close](../../src/palbot/runtime.py#L288) 有界等秘书线程，关闭历史写入，只有确认任务处理器停后才关闭 store。`crons.py:250–253` 和 `telegram.py:226–233` 仍 join 无上限，`MemorySync.close` 只等一秒且停止后不写游标。按代码可推断退化路径有不同界限，正式实例卡住或留下进程没有本轮证据。 | 同一合成场景分别模拟 SDK 永不返回、SQLite 短时忙、慢 Telegram 与 STT。以停止受理、停写、锁释放和真实进程数验收。保留“不确认停写不接班”，不简单给所有 join 加统一 timeout。 |
| **M1 · P3 维护债务** 旧 Runtime 与生产 V1 夹具并存 | `runtime.py:175–187,331–348,744–832` 的 `TaskInbox + ShellJobs` 只由无 agent_inbox 直接构造进入。生产三入口的 `open_runtime` 恒传 `AgentInbox`。但 `tools.py:883` 仍有兼容会话路径，`agent.step`、`ShellJobs` 和无 Inbox Telegram 均被现有测试或兼容走法使用。当前未找到正式入口选择旧 Runtime 的代码。 | 先把每条合同按 V1 与旧测试用途分类，迁移必要测试，核对 CLI 与直接 Python 调用的承诺，再决定保留、收窄或退役。不要一次删掉 Shell 工具、兼容历史与旧入口。 |
| **M2 · P3 维护债务** 接线、通用工具和日志反向依赖 | `agent.py` 同时组装 prompts、工具、模型循环；`tools.py` 同时拥有运行配置全局状态、工具 schema、分发和 I/O；运行时装配注入大量回调。`logs` 读取 `tools.SENSITIVE_ENV_KEYS`，异常路径由 `output` 回调日志。可运行 DAG 健康，修改影响面远大于文件行数能解释的范围。 | 若故障修复反复碰同一边界，优先将凭据名等低层共享数据向单一所有者归属，保留日志脱敏行为；其次考虑工具 schema/实现分界。一次只动一处行为边界，坚持现有公开入口测试。 |
| **M3 · P3 维护债务** 部分临时诊断脚本可能误用 | [`probe_responses_stream.py`](../../scripts/probe_responses_stream.py) 和 [`verify_live_flow.py`](../../scripts/verify_live_flow.py) 载入 dotenv 并使用真实客户端，和前者名字所示探针用途一致。它们绝非隔离测试，不能接入默认 CI。仓库没有默认命令调用它们。 | 在测试入口文档把“本地联机 probe”与隔离命令分开。保留用途确切的脚本，只有替代者经验证后再讨论退役。 |
| **M4 · P3 文档偏移** 现行说明与历史路线混排 | `STATE.md` 路线图仍把后台系统、恢复、实时工具参数、插话持久化写成未做，又内嵌已完成 085–091，098 也在近期主线与索引反复出现。实际支持的是 V1 受理持久化及有限恢复，非崩溃重播所有在途操作。`task-098` 早期备注的 30s 与 `crons.py:19` 现值 1s 属不同时点。042 含已分拆与未确认事项。 | 更新当前索引、把真实未来功能和历史记录做导航区分。保留已完成卡和决定正文。042 一次列出已被后续卡处理的内容和确实待用户裁决的项。 |
| **M5 · P3 文档偏移** 从历史卡无法到达证据 | 自动扫描 113 个原始候选含占位、正则误识别和 18 个先前本地 OSS 绝对链接。背景旧路线一处文件 51 个历史测试链接引用已替代路径，决定 036/038 与 070–082 等还指向未入库研究。远端缺失已证实，本机同名草稿不能自动当作远端证据。 | 当前 README、部署和 guide 导航优先，历史文档加清晰的适用版本或入口索引。待用户确认稿件归属后再决定补证据，保留旧决定原文。 |
| **M6 · 发布门槛** 工件可造，发布条件未齐 | GitHub 实查为 private，默认 main，无 Release、Git tags、识别到的 license 或 Actions workflow。构建通过，README 快启没有单列 Xcode/PortAudio、TUI 原生权限、macOS 验证边界、838 MiB 首启 STT 与最小文字运行旅程。作品使用者需要区分生成模型和可选 Telegram / MIRIX 依赖。部署指南要求从上游固定 SHA 手工组装 MIRIX 并校验只读 Core，当前工作未在新 Mac 干跑外部服务。 | 用户决定授权、公开范围、平台和版本。先做无密钥 CI（macOS + 现有隔离命令），再做干净环境验证、包资产检查、公有材料脱敏与开源许可证流程，最后才讨论发布。 |

## 保留合同与暂不裁定项

| 项目 | 现行证据 | 判定 |
| --- | --- | --- |
| 双存储与重复边界 | 决定 039、`write_history → claim`、稳定 dedupe、`recover_interrupted`。 | 保留。V1 不重放可能已执行的工具。同步账本与原始历史不追求跨 SQLite/JSONL 单事务。 |
| 同仓写席和拒绝错误库 | 决定 039/040、`task_store` 的 repo/worktree canonicalization 和迁移版本、`worker_runtime.reconcile`。 | 保留。未确认停写比抢占速度更重要。旧路径与 migrations 不是死代码。 |
| 临时短助手、定时漏跑、TG 出站有限重试 | [STATE](../../STATE.md)、task-097/098、[README](../../README.md)、`telegram.py:641–673`。 | 退出不恢复短助手，停机错过的 cron 不补跑，主秘书答复要先持久化。无需加持久出站队列或更改原生 commentary 的语义。 |
| 记忆允许有限损失/重复 | 决定 045/047、`memory_sync.py:480–566`。 | 保留。Cursor 回执约束、remember 异步以及非成功回执不能标普通批次已提交，允许迟到和有限重试重复。 |
| 原始 JSONL 留存、模型迟到降级 | 决定 044/045、`compaction.py`、`runtime.py`。 | 摘要不删原文。上次实际用量是保护信号，保留安全切点。真实 600K/900K 窗口未有本轮观察，继续做受控验收。 |
| 默认 Worker turbo；平台选择 | 决定 038 / 007，`tools.py` 和启动组装。 | 明确接受的模型与权限边界。不要为工程收口改审批策略、macOS 平台约定或系统保护。 |
| 风格 | 扁平文件布局、中文注释、运行时回调和少量字符串注册。 | 风格不作为缺陷。仅当重复实际拖累维护或阻断测试时调整。 |

## 测试、依赖与运行日志

### 测试强度与隔离

- 测试树共有 63 个 `test_*.py`、2 个支持文件、621 个 AST 测试函数（参数展开后 1,091 项）。`test_v1_workflow.py` 和 `test_v1_worker.py` 提供生产接线、临时 Worker/Shell、真实 SQLite/JSONL 证据。`test_entrypoint_signals.py` 用假 Runtime 验证进程信号，不覆盖 F1 的真实适配器线程失败。`test_sandbox_live.py` 是使用本地 macOS 沙箱的本机测试。
- `tests/conftest.py:10–39` 在用例执行阶段换 HOME 并阻止真实模型下载，但 `media.DEFAULT_MEDIA_DIR` 在导入期捕获 HOME。因此完整隔离应采用 `scripts/test_background_workflow.sh tests`，启动前派生临时 HOME、复制仓库代码、清环境、禁止 Python IP/DNS 和访问真实私有目录，并见证进程。此 Python 审计器不是 OS 级网络沙箱，外部可执行程序需要保持明确固定且可信的夹具。未使用未经核对的直接 `pytest`。
- `test_runtime.py` 与 `test_v1_runtime.py`，`test_jobs.py` 与 `test_v1_jobs.py`，`test_telegram.py` 与 `test_telegram_durable_inbox.py` 有功能主题重合。前组还有旧构造、UI 适配器和协议行为，后组使用真实持久 Inbox 或共享管理。对至少 20 个 AST 节点的函数主体做去行号与 docstring 的等同检查，测试没有完全相同组，生产查得 `tui.py:455,508` 两个卡片的 `append_delta` 相同。后者属于展示局部重复，风险低。等同比对无法证明语义重复，矩阵逐文件标注了主要合同。
- `test_v1_entrypoints.py` 的限流场景得到 PTB 已知警告。依赖声明目前锁定 PTB 22.8。未来庆祝升级前复核 RetryAfter 数字与 timedelta 路径，不改当前锁。测试未模拟长期常驻、物理断电和真实外部服务质量。

### 直接依赖

| 分布组 | 源码映射和结论 |
| --- | --- |
| openai · httpx · python-dotenv | 主模型、Worker、TTS；MIRIX/Telegram HTTP；配置/诊断加载。均有直接调用。 |
| av · pillow · sherpa-onnx · sounddevice | STT/TTS/Telegram 媒体、图片、离线模型与本地麦克风。sounddevice 与 sherpa 为功能按需导入，但发行分布是直接安装依赖。需要先验证平台与最小安装需求，再讨论 extras。 |
| psycopg[binary] · tavily-python · pyyaml | Core 只读 DB、网页工具服务、Skill metadata。功能未配置时没有调用凭据服务，几者目前随主包解析/安装。 |
| python-telegram-bot[socks] · telegramify-markdown · pyromark · textual | PTB 通道与代理 extra、Telegram 排版、本地 TUI。pyromark 无直接业务 import，锁文件表明排版库依赖它，当前直接约束固定其版本。保留传递链与消息格式回归，再决定是否把约束下移给锁。 |
| 开发 · 构建 | pytest 与 Ruff；uv_build 后端，wheel 和 sdist 离线构建成功。锁格式 1 / revision 3，共 55 个分布记录含 PalBot，无同名多版本行。所有配置键和 env 名已按模板消费点核对。TOML 先于旧环境设置，旧变量回退有测试，是兼容合同。 |

### 实测记录

```text
基线                       58b32f61799b15094804060665cd350002c8f430
平台 / 工具                Darwin arm64 · Python 3.11.16 · uv 0.12.10
隔离全量（第一次）         1 failed, 1090 passed, 6 warnings in 144.13s
失败                       test_jobs.py::test_tui_real_idle_completion_and_wake_limit
                            磁盘末条是上一条助手答复，详见 F5
隔离全量（复跑）           1091 passed, 6 warnings in 126.76s
失败用例定向复跑           3 次均通过（1.33s / 1.25s / 1.26s）
Ruff                       All checks passed!
任务索引                   119 张卡，STATE.md 一致
git diff --check           通过
uv build --offline         wheel 和 sdist 均成功
构建内容                   3 个提示词、1 个内置 Skill、palbot.__main__:main
包入口                     从解包目录在临时 HOME 运行 python -m palbot --help 通过
进程见证                   首轮 548 PID / 190 组，复跑 549 PID / 191 组
                            两轮复核均无 PID 或同组成员残留
```

构建结果说明资产入包和入口能运行，依赖复用已存在环境。全新 Mac 依赖下载、麦克风权限和外部服务连接未实测。真实日志只以七天窗口内留存文件聚合。在读取时仅观察到 2026-11-29 的 1 份主日志、0 份 Worker 日志。匹配已知结构化事件 530 条，其中 `app.start=2`、`app.stopped=1`、`model.request_start/end=42/42`（end 均 completed）、`inbox.claimed/settled=16/15`、`telegram.delivery_queued/finished=18/19`、`memory.sync_batch_start/advanced=4/4`、`memory.core_read=2`、`cron.created/cancelled=2/1`。事件数不是匹配后的事务数，窗口内未配对数不能证明丢消息。保留窗口内没有可归因的压缩、Worker 班次和显式 remember 完成样本，无法据此评估长时间稳定性。正式实例未人为触发压缩或派工。只提交日期与计数，避免携带用户身份、正文、检索词或路径。

## OSS 对照

以下按本机检出记录，均为只读源证据。选择能解决当前故障或验收的机制，维持目前单用户部署的规模。

| 参考（基线） | 可复核位置 | 对 PalBot 的适用性 |
| --- | --- | --- |
| nanobot `955b1edd99` | `nanobot/cron/service.py:461–485` 定时器明确启停，`.github/workflows/ci.yml:52–65` 隔离和拆分慢用例 | 定时器只管自己的计时和失败。CI 可以用现有单一隔离脚本起步，必要时拆慢测。保留 PalBot 的 SQLite 入箱去重。 |
| OpenMausBot `7117517bcf` | `server/runtime/runtime.ts:130–154` 事务接受；`docs/runtime-contract.md:20–36` SQLite 本地账本与可测试边界 | 可用事务约束及明确恢复合同评估停写，不移植其完整事件账本。 |
| Codex `529d965d80` | `codex-rs/rollout/src/recorder.rs:1112–1125,1218–1237,1806–1832` 写入者有 flush/shutdown 和失败传播 | 对照 F4 和 R2 时先明确写入完成的合同，再考虑单写者批处理。当前 JSONL 是真源，不能用后台写回降低 Inbox 耐久。 |
| Pi `d57c2d2191`、OpenCode `893e8dc43f` | Pi `.github/workflows/ci.yml:23–34` 安装与预览打包分步，`apps/p2/src/runtime/logs.ts:119–143` 订阅/日志；OpenCode `packages/util/src/observability/logging.ts:6–17,79–89` 多进程追加与轮转限制 | CI、构建、发布独立。PalBot 已分 Worker 文件保留当前合同，运维指南报告观测限制即可。 |
| open-duet `601282f77d`、letta-code `233c003449`、deepseek-harness `4b399c39a6` | open-duet `.github/workflows/ci.yml:64–75` uv 冻结依赖；letta-code `.github/workflows/ci.yml:179–185` Fork job 不使用 API credentials；deepseek-harness `.github/workflows/ci-python.yml:44–50` Python 套件分组 | MAC 最小 Job 可锁依赖并禁止密钥，真实 API 试验独立安排。 |
| Hermes Agent `1fcc57e6d2`、OpenClaw `f770328452`、Comma `66ab3dc924` | Hermes `tools/delegate_tool_child_run.py:1–15` 运行/超时清理独立；OpenClaw `docs/tools/subagents/operations.md:64–76` 保留边界；Comma `docs/agent-runtime.md:44,98` 区分 flush 意图与证明 | 短助手保留简易生命周期，已有日志可区分写回/超时。统一读写术语，不移植跨设备协议。 |
| sandbox-runtime `f7a0f19fd3`、MIRIX `9077e4b229`、dsh-superagent-prototype `8c32a9dc5d` | sandbox-runtime `.github/workflows/integration-tests.yml:175–229` 独立本机网络/权限验收；MIRIX `mirix/services/graph_memory_manager_v7.py:165–196` 图身份与局部推导边界；dsh README:7 以输入→工作项→原渠道返回描述体验 | Mac 权限验收与离线测试分开。MIRIX 图修复仍走自身上游流程。PalBot README 优先展示产品闭环，生成材料采用合成任务。 |

## 候选实施顺序

1. **先修可信入口和失效隔离。** 分别收口 F1、F2、F3。以合成失败、轻入口仍可用、资源退出和数据原样为验收。可各一张小卡，避免将三处错误塞进一个通用生命周期框架。
2. **建立可重复的测试和长期历史基线。** 先解析 F5，对 V1 生产接线增加针对性断言。延迟试验覆盖 F4、R1、R2，按增长证据决定是否改。使用短历史、一个长历史、已有失败注入，不把性能门槛硬编码到所有机器。
3. **定向清理兼容层和文档。** M1–M5 分开处理。先明确 CLI、公开 Python 使用、历史格式及 docs 的承诺。现行入口文档与旧研究导航可先行。若有证据确需调整依赖层，先验证全部入口及工具日志。保持现有文件结构可作为最终选择。
4. **准备 GitHub 发布。** 先由用户确认许可证、公布材料、支持平台与初始版本，再落无凭据 CI、最小文字安装、完整 Telegram 和可选 MIRIX 的独立说明。最后用真实但专用的合成 demo 走一遍。正式实例和 MIRIX 图修复不与此批绑定。

用户与 ChatGPT 审查本报告后再批准后续卡。task-120 的交付是可验证的基线、证据和候选顺序。
