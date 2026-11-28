# PalBot 长期记忆接入 · 独立设计审查

2026-11-28（北京时间） · 供设计决策

## 结论

**保留 MIRIX，先验证薄接入，现稿暂缓进入实施。** 第一版的价值是秘书能在重启或压缩后找回一条有用且可核对的旧信息，同时保持当前的回复、插话和停止体验。建议从专用 MIRIX 实例、Core、Episodic / Semantic 和秘书只读检索起步。自动同步和每批自动召回可保留为目标，前提是明确写入凭据、出站范围和前台等待预算。图、多路融合、Vault 与附件各有独立的成本和风险，用相同样本测出增益再开。

以下三项证据直接改变设计。

- **MIRIX 的 `processed` 只能证明调用返回。** 服务丢弃包含停止原因和失败工具数的返回值，子代理的失败状态也可能被丢弃。候选稿用它推进的 Cursor 无法承担「已完成并可检索」的含义。
- **禁历史回填需要独立的时间边界。** 从启用前最近一个闭合响应续读，会把它与启用时文件末尾之间的旧个人内容传出去。默认从启用时已修复的原始日志末尾建立授权起点。
- **自动召回的额外前台等待要按产品预算验收。** 两段串行请求若用草案各自的上限，普通回答最多额外等待约 30 秒，Core 刷新可能再叠加。事件触发和固定位置是合理设计，等待策略需要重定。

源码基线为 PalBot `849c49daf4738c1dfd8bf28387a647616fe13c74` 与 MIRIX `9077e4b229dd8f61c5703b431a97788c6b61acfb`。PalBot 开始时已有改动的 `STATE.md`、研究与其它文档，检视范围内 `src/`、`tests/`、`pyproject.toml`、`uv.lock` 相对 HEAD 干净。MIRIX 已克隆到 `/Users/zzp/zzp/oss-ref/MIRIX`，固定为 detached HEAD，克隆时 `origin/HEAD` 同一提交。先读项目约定、状态、委托、决定 044、已有调研和 PalBot 主路径，在临时文件记下关注点，再读候选方案。下文行号均以各自所列实际提交为准。 [审查委托](palbot-mirix-memory-v1-review.md) · [候选稿](palbot-mirix-memory-v1.md) · [MIRIX 固定源码](https://github.com/Mirix-AI/MIRIX/tree/9077e4b229dd8f61c5703b431a97788c6b61acfb)

## 当前系统与接入边界

1. **收件与处理是两件事。** TUI/Telegram 共用秘书 Runtime。SQLite 先登记来信。实际接收时，Runtime 按稳定身份把原文耐久写入 JSONL，再 claim，正常结束再 finish。重启后 pending 可在原位置被重新认领，processing 会变成中断记录。入口、cron 和通知的过滤会延迟部分待办。触发自动召回应观察成功 claim 的批次，并沿用实际消息身份。 [Runtime 取信](../../src/palbot/runtime.py#L567) · [Inbox 持久交接](../../src/palbot/task_messages.py#L229)
2. **一回合可有多次模型响应。** 常规模型轮次先取允许插入的消息、检查压缩、再构造请求。流完整后执行工具，配对完整且响应快照核验通过时追加闭合边界。该边界也可能位于工具轮中段。空闲 Dream 调用同一压缩器。压缩追加检查点，投影选取检查点之后的原文，前置摘要。JSONL 中的旧材料仍可读。 [模型请求与回合](../../src/palbot/agent.py#L858) · [响应及工具结束](../../src/palbot/agent.py#L987) · [日志维护记录](../../src/palbot/session.py#L263) · [压缩投影](../../src/palbot/compaction.py#L315)
3. **每种状态只有一个负责人。** SQLite 负责收件和任务现场，JSONL 负责会话原文，压缩负责当前窗口，MIRIX 负责派生记忆。建议 Runtime 持有只读记忆快照和本批召回结果，后台一名消费者扫描耐久原文。稳定的 Core 放在固定的历史资料区，正文中的现行指令、真实用户输入、审批和实时账本拥有既有权威。Worker、一次性子助手、Skills 继续走已有接口。 [决定 044](../decisions/044-上下文压缩与空闲Dream.md) · [Runtime 初始化](../../src/palbot/runtime.py#L828)

## 发现与修订

### 高 · 写入回执可能掩盖部分写入与未完成

**外部合同，离线复现。** `add_memory_sync` 等待 `server.send_messages(...)`，随后直接返回 `success=true,status=processed`。`Agent.step` 在一些失败或步数耗尽路径会返回统计，其中有 `stop_reason` 和 `failed_tool_calls`。Meta 工具对子代理也只 `await memory_agent.step(...)`。例如 Semantic 已写入，Episodic 返回因上下文超限而提前停止，两支都可被视为调用已返回，PalBot 随后越过该批。若某一支抛异常，`gather(return_exceptions=True)` 会等其它支结束，各支已完成的写入可以保留。离线执行了原 REST 函数体，输入假 `send_messages` 返回 `context_limit / 1 次失败`，实际得到 `processed`。 [MIRIX REST 返回](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/server/rest_api.py#L3042-L3066) · [Agent 结束统计](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/agent/agent.py#L2250-L2293) · [子代理分派](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/functions/function_sets/memory_tools.py#L2907-L2947)

**取舍。** 如接受可恢复的尽力同步，Cursor 明确定义为「确认收到同步端点正常回执的原文边界」，展示或日志使用「已提交」。无回执或明确失败时暂停推进，保留可定位的批次范围，重试可能重复。首次验收观察实际可搜索的结果，并验证空提取可以是正常成功。若用户要求保证每个批次完成抽取，先取得服务端可验证的完成合同，传播 Meta 和各子代理的终止状态，区分无变化、失败、部分写入和未知。单纯多加客户端重试无法补出来。

固定版本的 SDK 通过通用请求重试包装 `POST`，关闭隐藏重试，有界重试归 PalBot 这一层或薄 REST 适配层。再验丢回执后重复事件、旧值覆盖更正、重启后旧请求仍在执行。`session_id` 和标签未见去重批次语义。`/memory/add` 的 `queued` 和 task 路由的 `stored` 都无法提供抽取完成回执。 [SDK 重试](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/client/remote_client.py#L79-L151) · [会话写入](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/services/conversation_message_manager.py#L308-L353) · [REST 两种入站路由](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/server/rest_api.py#L2723-L2789)

### 高 · 闭合边界、出站范围和数据归属要分别判断

**候选稿引入的问题，离线复现。** 启用前已有闭合边界 B，之后取消或中转缺少终止快照，留下一段含隐私的耐久原文。此时启用记忆，再完成一回合形成 B2，按候选第 7.1 节从 B 扫到 B2 会提交旧尾段。建议启动时修复并同步日志后，在串行 Runtime 入口捕获启用时 EOF，作为独立的授权起点。起点允许落在任意完整原文行的末端，后续 Target 才用响应边界。换库、换身份或源文件被替换时暂停，按显式选择继续或重建。新启用时，补认领一条老消息依然可以触发检索，但只决定本轮检索事件，原文能否出站按起点判定。 [旧格式和尾部恢复](../../src/palbot/session.py#L497) · [候选启动策略](palbot-mirix-memory-v1.md#71-原始日志是数据源不是有效-context)

**数据边界。** 候选允许图片、工具参数和结果、通知、语音转写。文件读取权限和常规输出脱敏，无法替代历史上送给另一服务和模型的同意。现有 `redact_shell_output` 以已知环境值为匹配目标，合成中文口令和伪私钥样本经过 shell 与日志脱敏均保持原值。开始时先选真实用户的文字及必要的公开最终答复，保留来源和记录时间，明确历史授权以及更正的时态。工具正文、媒体、引用、通知、内部模型输出、检索结果、凭据默认排除。由用户亲述的秘密也可能存在，授权界面和最小材料范围仍有意义。Worker 已用环境白名单，秘书 Shell 复制整个进程环境，通用 prompt 还列出已加载的变量名。专用服务 key 需由适配层消化并从秘书工具环境、提示和通用日志中排除。 [脱敏实现与 Shell 环境](../../src/palbot/tools.py#L713) · [秘书系统提示](../../src/palbot/agent.py#L404) · [Worker 环境白名单](../../src/palbot/tool_context.py#L13)

**部署边界。** 该版本的 Compose 基础配置是 API + PostgreSQL/pgvector + Redis，Neo4j 走可选 profile。README 的浮动镜像启动方式不能复现这次核对的提交，试验应固定本地构建与镜像版本。回环绑定只限定第一跳。MIRIX 的 OpenAI 兼容生成走 Chat Completions，另走 embeddings，PalBot 现有 Responses 中转能否覆盖两者需要隔离验证。MIRIX conversation retrieve 可把输入写入默认启用的检索日志，GET search 的 Query 还要检查访问日志。即使省略 `session_id`，Meta agent 自己也会把输入消息存入数据库。默认 Meta prompt 可把凭据交给 Vault，`secret_value` 是数据库普通 String 字段，`search all` 会返回该字段。MIRIX 的模型密钥通过其独立进程环境注入，避免用会序列化到数据库的模型配置字段传真实凭据。首批数据须核对服务、模型、嵌入、日志、备份和删除范围，至少验证一次关闭写入、检查并纠正、清除派生记录之后不会因重放立即复现。 [Compose](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/docker-compose.yml#L20-L179) · [OpenAI 客户端](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/llm_api/openai_client.py#L377-L426) · [检索日志默认值](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/constants.py#L937-L988) · [Meta 消息落盘](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/agent/agent.py#L3008-L3018) · [Vault 搜索字段](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/server/rest_api.py#L4707-L4736) · [配置序列化](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/orm/custom_columns.py#L49-L69)

### 高 · 每批自动召回应有一次端到端等待预算

**候选延迟风险。** 现有秘书只有一个消费线程，`TurnControl` 可尝试终止已绑定的流，连接建立前没有流可关。20 秒参数生成加 10 秒读取即使各自真能限时，仍会推迟普通回答、进一步取信和通知处理。若辅助请求传整个有效上下文，遇到当前压缩量级还会复制输入、重新处理媒体，并与普通请求争用中转限流。Core 在成功压缩后串行 I/O 会把风险扩展至 Dream 和紧急恢复。真实延迟和缓存收益尚无证据。 [消费循环](../../src/palbot/runtime.py#L634) · [取消控制](../../src/palbot/turn_control.py#L44) · [候选预算](palbot-mirix-memory-v1.md#52-独立辅助请求)

**建议。** 实际接受后标记本批，先按既有逻辑处理必要压缩，在首次业务模型请求之前使用经投影的、有界有效语境。用本批原文、最近必要的上下文和任务标识准备 Query，容许模型给出「无值得查询的历史」。整段准备和读取共享短截止时间，以新消息到达后的首响、插话接收和取消时间的 p50/p95 与禁用对照定值。只允许一个自动任务在途，超时或取消后丢弃结果。没有可中止传输时也限制在途占用。下一批接收时清除上一批，无结果也保持空。Core 可在启动或压缩成功后发起刷新，在固定截止点一次性安装，超时用旧快照或空值，避免同一有效上下文的前缀半途变化。若现实模型在可接受时间内难以完成额外 Query 请求，保留主动检索闭环，并由用户选择有界跳过与较长等待之间的体验。

### 高 · 批次时间会把不同事件写到同一天

**外部合同，离线复现。** 候选第 8 节用批次末端的记录时间传 `occurred_at`，正文也带每条时间。MIRIX 把 override 传给子代理，Episodic insert 对每条记录都执行 `occurred_at_override if occurred_at_override else item["occurred_at"]`。合成样本的 11 月 1 日和 11 日事件都被提交为 11 月 25 日，去掉 override 后保留两天。时间条件检索会因此丢掉原本支持答案的事件，更新路径也有 override。普通批次省略全局 override，正文区分「在何时告诉秘书」和「事件在何时发生」。只有批次确定属于同一事件且时间可靠时再传。用「今天告诉你，上个月做了 X」和上海时区跨午夜样本验证正确性。 [Episodic insert/update](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/functions/function_sets/memory_tools.py#L122-L172) · [子代理时间传递](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/functions/function_sets/memory_tools.py#L2787-L2817)

### 中 · 快照需有完整性合同，旧事实应允许被立即纠正

Core-only 的 `retrieve/conversation` 会跳过主题模型，使用合规非空占位文本就够。当前 scoped `get_blocks` 默认 `limit=50`，调用方未传 limit，返回的 `total_count` 只是已返回的数量。`/memory/components` 同样先走此上限，再按请求 limit 切片。固定源码的隔离试验给出 57 个可见块，实际请求上限为 50，`total_count` 也为 50。可在专用实例启动时配置并核对预期 scope 和 Core 标签集合、限制每块总预算，超出契约时报告降级并保留最后可用版本。任意已有库若需完整加载，须找有分页合同的上游接口。成功空 Core、配置错用户得到空以及读取异常要有独立的诊断。 [Core 路由](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/server/rest_api.py#L3588-L3629) · [block manager 默认上限](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/services/block_manager.py#L231-L299)

后台写入完成与压缩后读快照的顺序没有保证。用户明确撤回偏好时，当轮以最新真人消息为准。正常后续靠新原文、摘要和已修正的检索材料继续覆盖旧值。不能把系统提示中长驻的旧 Core 当现行授权。只在启动/压缩刷新意味着纠正可能长期滞后。先验「更正 → 后续无关回合 → 压缩 → 重启/服务离线」这条序列。若要求即时且持久的忘记，应提供独立的显式管理动作，处理派生存储和重放授权。自动短尾积累与所谓已记住的用户承诺需要一套一致口径。

### 中 · 主动工具结果会在下一回合及摘要中再次出现

**现有行为，离线复现。** 将假 `search_memory` 挂到通用工具路径后，结果随 `function_call_output` 落盘，下一回合再次被 `build_input` 发送，未来可作为压缩材料。候选第 5.3 节的「只为本轮使用」与此冲突。仅在 MIRIX 导出时跳过 call/result 能堵住直接回流，助手复述和摘要仍可能把旧材料带回来。给主动结果设置条数和字符预算，同时关闭这项工具的长输出旁落和通用参数日志。普通 tool result 必须与调用配对。若初版接受主动结果作为有界历史证据，文档如实承诺，并让提取以真人陈述优先。若产品要求本轮即失效，后续请求对配对结果使用等位置的专用替代文本，摘要/提取同样遵守，验收后才能承诺。 [持久工具对](../../src/palbot/agent.py#L1045) · [压缩材料投影](../../src/palbot/compaction.py#L148) · [完整输出旁落](../../src/palbot/output.py#L117) · [工具参数日志](../../src/palbot/logs.py#L362)

### 中 · 「已闭合」可以限定扫描，无法独立表达产品上的写入时机

本机复现了最终回复缺少 `response.completed.response.output` 的回合。上一工具组有闭合边界，最终回复正常落盘且回合完成，终止边界没出现。差异说明不能用「回合前后最新边界 ID 变了」判定该回合已完整收尾。确认有可执行的压缩计划后，登记最近**实际能证明闭合**的边界，再由后台异步读取该范围。压缩继续执行，双方各自处理失败。普通回合应明确知道是否写出了最终边界。已启用数据的未登记短尾在重启可检查，状态需要提示长期积压或中转持续无法产生边界。单靠 8K 或下一次压缩会让很短但重要的偏好积累很久。建议用普通回合结束的较小批量触发，加一个最大等待兜底，或者让用户明确接受短尾延迟。一开始用文本与小批次测提取成本，再定具体值。 [响应写边界](../../src/palbot/agent.py#L882) · [工具与最终回合](../../src/palbot/agent.py#L987) · [四类压缩触发](../../src/palbot/compaction.py#L71)

实际 claim 的批次和压缩保护集要继续分开。当前 `_inject_v1` 可返回三条 pending 的保护 ID，实际只认领同入口的一条且 JSONL 新增为零。原文尾位置是可用的内存锚点，不能假定每条真正被认领的消息都占据最新原文位置。用一次 `build_input` 保留 stale reasoning 的全历史过滤。若压缩跨过旧锚，优先在本次预算内安全降级丢弃该份召回，避免把过期召回挪到当前真人消息之前。首次请求前两个 claim 事件可合并成一次准备，需经用户确认其「实际接受一批」的体验含义。 [Runtime 插话](../../src/palbot/runtime.py#L580) · [wire 的全局 stale 过滤](../../src/palbot/wire.py#L308)

## 方案收敛与取舍

| 候选机制 | 审查建议 |
| --- | --- |
| 独立服务、JSONL 保全、异步同步、压缩前安排目标 | 保留。单 Runtime、单写线程和一个原子状态文件足够。状态包含源文件/目标库绑定、启用起点、Cursor/Target。安全边界 ID 可作校验，字节偏移便于有界读。只取已确认耐久的范围，锁不跨网络。退出和关机时验证上一实例无法覆盖新状态，并识别服务端尚未结束的旧请求。 |
| 稳定 Core、按实际接收固定自动结果、秘书可主动查 | 保留。内容以单独历史资料投影进入正常请求，避免伪装用户授权或高级指令。给读、写各自的资源上限，正常手动查也有总截止时间。保持真实模型回复与工具闭环。 |
| 六类记忆与 Procedural | 首批用 Core、Episodic、Semantic。普通 conversation 的 Meta 分派会确定性滤掉 `procedural`。不建 task session、不传 session_id、不调用 close/学习/AutoDream，可以把程序性学习和原文复制的面缩小。首批读按类型点名，避免 `all` 查询 Vault 和 Procedural。限制支持的写入类型时，同时核对专用 Meta 配置、系统提示与 Graph 路由。读取白名单无法约束服务端写入。 |
| Graph union、BM25、复杂结构化适配 | 先用 graph-off 的 embedding 基线，限定总条数、字符与时间预算。候选正确指出图默认可接管 E/S，union 追加平面候选，额外 BM25 调用会重复部分图工作。非 Procedural `hybrid` 不等于同时执行词法和向量。图路径的过滤与 flat 并不对齐，标签不能作隔离。API 返回 success 的空集合也可能包含被吞掉的子路失败。中文项目名、相似旧事、时间和更正用样本比较召回后再决定。 |
| 从旧日志自动开始、全量模型语境及图片工具输出 | 收紧。先从启用时授权边界后的文本取得有效闭环。老历史回填、媒体、Vault、Graph、AutoDream 分开批准和验证。 |
| 先证明效果再完整集成 | 先从会话 A 的合成材料做写读，清空短期上下文或开独立会话 B，核验有/无记忆的差异。一个记录正确且可定位的成功样本，比在同一长对话里做多路召回更能判定端到端价值。 |

[MIRIX 普通分派](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/functions/function_sets/memory_tools.py#L2652-L2701) · [Graph 查询和 union](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/server/rest_api.py#L4548-L4695) · [搜索返回合同](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/server/rest_api.py#L5163-L5192) · [BM25 清洗](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/services/semantic_memory_manager.py#L71-L108) · [MIRIX README 实验条件](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/README.md#L18-L29)

图开关也改变出处和合并路径。比较整套质量时用同一份输入分别建新库，仅比较召回策略时在同一固定索引上替换策略。若 MIRIX 在本机运行负担太重，或可靠完成合同无法接受，可退回 Hermes/Letta 启发的少量可编辑 Core 与按需原文查询。代价是少了自动结构化抽取和跨措辞召回，也改变已确认的外部服务方向，需另行决定。 [Graph pipeline 开关](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/settings.py#L329-L347) · [两类本地记忆机制](memory-and-compaction-oss-audit-20261126.md)

## 本机 OSS 对照

这是针对接线问题的证据选取。版本为实际查看的本机 HEAD 或已取得的对象，同一项目的旧工作树与远端跟踪对象分别注明。先复用既有审计，补查能改变结论的读取、写入和故障处理。 [长期记忆调研](memory-and-compaction-oss-audit-20261126.md) · [压缩调研](context-compaction-oss-audit-20261126.md) · [代表性记忆方法](memory-systems-audit-20261126.md)

| 项目与实际对象 | 源码机制与 PalBot 的取舍 |
| --- | --- |
| Hermes Agent `1fcc57e6` | `run_agent.py:888–917`、`agent/memory_manager.py:349–398,444–473` 用完成轮次串行更新外部记忆，前台检索有界。`agent/turn_context.py:966–1049` 用本轮真实最新输入且可能跳过，并会持久化 `api_content`。只复用触发及有界执行思路。 |
| OpenClaw `f7703284` | `src/agents/project-memory-bootstrap.ts:195–212` 用 1000ms 竞速，迟到不采用。`docs/concepts/memory.md:192–215,292–335` 结合写入与压缩生命周期。`docs/concepts/memory-provenance.md:12–29,82–107,276–287` 区分来源、回灌和删除。分别对应首响预算、压缩协作、原文与派生数据治理。 |
| Letta Code `233c0034` | `src/skills/builtin/maintaining-core-memory/SKILL.md:10–54,101–119` 把受限核心快照、延后读取的记忆和 Skills 分开，并记录 `Sources:`。`src/cli/helpers/memory-reminder.ts:51–56,178–190` 挂压缩事件。支持把 Core 做小、保留来源和程序性经验独立。 |
| OpenMausBot `7117517` ／ open-duet `601282f` | `server/recall.ts:26–38,86–103,146–193`、`server/memory-capture.ts:65–104,210–234` 与 `backend/app/services/memory_capture.py:452–479,849–890`、`memory_recall.py:43–51,118–157,216–256` 都给捕获和召回设范围、预算与来源语义。它们的本地抽取策略不必搬入 MIRIX 接入层。 |
| nanobot `955b1edd` | `nanobot/agent/memory.py:269–311,385–408` 独立位置和摘要材料，`nanobot/cli/gateway_runtime.py:658–695` 正常完成后推进，显式容许无变化。其本地成功合同不能代替 MIRIX 回执。 |
| Codex `529d965d` | `codex-rs/memories/README.md:29–75`、`codex-rs/memories/write/src/phase1.rs:118–150,194–252` 从闲置 rollout 提取，区分成功无输出和失败，用 lease 协调执行者。PalBot 单消费者可省 lease。 |
| Pi `d57c2d2` ／ OpenCode `314842df` | Pi `packages/coding-agent/src/core/session-manager.ts:470–511` 用追加记录和投影视图。OpenCode 的参考对象用 `packages/core/src/plugin/home-memory.ts:24–26,84–100,141 起` 给人机对话做日整理，由于调用前记录进度，失败可能失去该段机会。本机 OpenCode HEAD `893e8dc4` 不具备该实现。 |
| Comma `66ab3dc9` ／ DeepSeek Harness `4b399c39a6` | Comma `systems/apps/salix_agent/lib/salix_agent/tools/memory.ex:67–72,436–449,501–514` 显式管理受众与当天追加。DeepSeek Harness `docs/user/guide/mcp-memory.md:68–82` 用外部记忆工具及跨会话写读作验收。PalBot 复用跨会话因果对照，保持单 owner。 |
| dsh-superagent-prototype `8c32a9d` ／ sandbox-runtime `f7a0f19` | 前者 `src/core/memory.ts:1–15` 是进程内任务状态，后者 `package.json:4` 定义权限沙箱。盘点后排除，两者没有本次长期记忆合同。 |
| EverOS | 当前 `oss-ref` 目录无此仓。既有调研 `2.6` 引的是 `d2b7478`，沿用为历史对照，本轮没有独立重验该版本。 |

## 验证记录与剩余工作

- **已有仓库回归。** Darwin arm64，uv 0.12.10，项目已有环境 Python 3.11.16。执行 `uv run --no-sync pytest -p no:cacheprovider -o addopts= tests/test_v1_runtime.py tests/test_v1_inbox.py tests/test_session_compaction.py tests/test_compaction_runtime.py tests/test_session.py tests/test_wire.py tests/test_wire_multimodal.py`，88 通过。覆盖既有行为，尤其稳定 ID 重领、关闭的工具批、损坏尾、压缩和 wire 投影。 [现有恢复用例](../../tests/test_v1_runtime.py#L191) · [边界用例](../../tests/test_session_compaction.py#L206)
- **PalBot 临时反例。** 执行 `PYTHONPATH="$PWD" uv run --no-sync python /tmp/palbot-memory-review.KY0rDi/probe.py`，使用临时 JSONL、隔离 SQLite 与假流，阻断 socket。临时测试中的三组结果为「3 个保护 ID / 实际 claim 1 / 原文新增 0」，「最终回复保存 / 唯一新边界仍在工具结果处 / 假记忆跨回合重放且进摘要材料」，以及「旧边界之后的启用前私有尾段进入候选首批扫描」。进程内中断标注可由 SQLite 重建，原始行本身没有 `interrupted`。提取若关心中断状态，要明确采用怎样的来源或将相关标注暂时留空。另用 `deliver_tool_output` 测出 12,000 字符会在临时项目目录落一份全文，模型只得 9,999 字符预览。
- **MIRIX 函数体隔离验证。** `uv run --no-sync python /tmp/palbot-mirix-audit.4pHTzg/mirix_contract.py`。用 AST 读取固定提交的两个原函数，移除 Web 装饰器，以假 server/manager 运行，未部署和连接 MIRIX。`add_memory_sync` 在假 `stop_reason=context_limit, failed_tool_calls=1` 时返回 `success=true,status=processed`。Episodic insert 输入 11 月 1 日、11 日，override 为 25 日，实际交给 manager 两次 25 日。去掉 override 则分别交付 1 日、11 日。这两个实验验证函数行为和字段映射。
- **MIRIX transport 与 Core 边界。** 执行 `uv run --no-sync python /tmp/palbot-mirix-evidence.L9C91A/check.py` 和 `uv run --no-sync python /tmp/palbot-mirix-evidence.L9C91A/check_core.py`。使用 `httpx.MockTransport` 对第一次相同写请求模拟 `ReadTimeout`，观察到两次相同 POST。用假 ORM 测到 57 条可见块先被 manager 截成 50 条。数据库重复写和服务完整部署仍需实测。
- **脱敏样本。** `uv run --no-sync python -`，用 `redact_shell_output(case, {}, env={})` 再走日志脱敏。三组合成内容中，中文恢复口令和伪私钥正文两层均维持原样，伪 Bearer 值仅被日志规则识别。没有真实凭据或会话。
- **真实合同仍待验。** 本轮没有启动服务、下载模型、安装依赖或提交真实用户数据。用固定镜像、临时卷、独立最小权限 key 和允许的数据端点，依次验证新 owner Core/空/部分故障，E/S 写入再读，子代理失败、响应丢失与重放，已更正事实在 Core/检索/删除后的可见性，Roles 与时间，及 Mac 的模型、数据库、CPU/内存和进程退出。真实中转单独测强制函数、无 Query 情况、完整/缺失终止输出、合成记忆角色、首响和取消。图之外先保留同一数据集的单路对照。

## 需要用户决定的事项

1. **写入保证。** 初版接受「已提交、可能有遗漏与重复」，还是优先获得 MIRIX 可验证的批次完成状态？前者可以保持客户端很薄，后者需上游配合或改接能提供该合同的管道。
2. **召回等待。** 用户可以接受多少额外前台等待？建议以禁用记忆时的首响、插话和停止作为对照，允许自动召回超预算时跳过，同时保留主动查询。也请确认首个业务请求前连续两次 claim 是否可合并。
3. **真实资料许可。** 批准哪些新会话内容、哪些生成和嵌入端点、是否允许保留主动结果在本地历史，以及怎样处理明确的「忘记」。旧数据回填单独决定。若希望更正立刻跨重启生效，需要同时考虑 Core 刷新窗口和人工管理入口。

## 推荐的最小闭环

**先在合成数据上做一笔可因果归因的写读。** 专用实例、无图、Core 加 E/S，A 会话写入用户明确陈述和一次更正，B 清空短期上下文后用主动工具取回，核对日期、出处、当前更正和无关记录，断开 MIRIX 验秘书照常工作。测试记录端点响应与真正可检索结果的差异。

**写入合同和出站范围获批后，再接耐久同步。** 从授权起点开始，普通回合与压缩 pre-flush 产生同一个 Target，后台推进 Cursor。验收进程退出、回执丢失、部分写入、跨压缩和短尾、更换目标库都可解释与恢复。可在此阶段只使用只读 Core 和主动查，保持回归面小。

**最后接自动召回。** 启用实际 claim 信号、带截止时间的结果和固定投影。用有/无自动召回对照测帮助率与首响、插话、取消的代价。合成 fixture 至少涵盖跨重启、跨压缩、同名项目、旧偏好更正、无相关记忆、远端卡住、人工删除再重放。资料来源可追溯且这些行为满足验收，才有条件开启真实数据。
