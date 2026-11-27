# PalBot 上下文压缩 V1 评审

2026-11-27 核对桌面评审包与当前工作树。PalBot HEAD 为 `ee9476adae3f233a7af6d1ce1271f822269934a4`，与评审包一致。决定 044 和 task-101–104 的编号可用。开发以空 SQLite 和空会话日志为起点，下面的故障在新会话中也可发生。

首轮审查结论为**修订后可开工**。用户确认反例成立，并要求按本地单用户场景判断修复成本。以下保留源码和故障注入证据，采用更薄的修订方案。具体合同和实施顺序见 [决定 044](../decisions/044-上下文压缩与空闲Dream.md)。

## 故障反例与取舍

### 1. 必须修复｜普通 item 写盘报错会使边界位置分叉

源码事实。普通 durable 写入先 `flush`，再 `fsync`；`Runtime._save` 遇到 I/O 错误时回退内存 F。现有 `append_items` 直接打开追加，也不会先修复半截尾行。包里的 compaction_id 核对只保护 checkpoint，无法处理之前的普通 item 或 response_boundary 写入不确定性。[session.py](../../src/palbot/session.py#L59) · [runtime.py](../../src/palbot/runtime.py#L493)

本地反例。用临时会话保存 A，保存 B 时仅让 `session.os.fsync` 抛错，接着正常保存 C。实际内存为 `[A, C]`，重新加载 JSONL 为 `[A, B, C]`。按草案记录 C 之后的边界，运行中按 2 个 item 解释，重启按 3 个解释，后缀不同。若改为短写后继续追加，还可能把新行并到残尾上。

实际取舍。写盘故障的出现场合有限，继续追加却会把位置分叉带入之后每个检查点，值得在会话写入层处理。V1 在结果不确定时当场报错、停止该会话消费与追加；秘书重启，Worker 在新的班次重新打开并加载文件，复用锁和尾行修复。相比在线重读、重新对齐磁盘和内存、给三类记录设计独立幂等提交，一次可见的中断与重启对本地单用户更划算。普通耐久追加只检查尾部，Inbox 的现有去重扫描保留。见决定 §3 与 [task-101](../tasks/task-101.md)。

### 2. 防御性检查｜原始位置较早的 Inbox 消息可以在后来才被认领

源码事实。Inbox 先按稳定 ID 追加 JSONL，再确认已写和认领，重启仅自动消费 pending。秘书和 Worker 都会跳过已在 F 中的稳定 ID。根据 `before_request` 的原始列表长度差只能识别此次追加，不能识别此次认领。秘书跨渠道和 cron 的各自路由还可能推迟认领。[task_messages.py](../../src/palbot/task_messages.py#L214) · [runtime.py](../../src/palbot/runtime.py#L515) · [runtime.py](../../src/palbot/runtime.py#L588) · [worker_main.py](../../src/palbot/worker_main.py#L121) · [worker_runtime.py](../../src/palbot/worker_runtime.py#L364)

本地反例。enqueue D，对 D 执行 `inbox.write_history` 后中止交接，重开 Runtime 再调用 `_accept_v1`。D 成功进入 `_processing`，原文长度为 `1 → 1`，D 仍在位置 0。若候选边界越过 D，长度差无法发现。Worker 在下一班重领原文时也走稳定 ID 去重；其 SQLite processing 可以延续整个班次。

实际取舍。反例需要写入和认领分开发生，并且该项后来落在约 20K 留尾之外。日常取信和留尾覆盖更常见的路径。秘书与 Worker 仅用本步现有取信/认领结果中的稳定 ID 做检查，去重命中也计入；候选切掉该项就移切点或放弃。当前取信看不到的旧位置项作为 V1 局限。跨请求交付确认或把 Worker 的整班 processing 当屏障，会让简单故障处理扩到 SQLite 和 Worker RPC，并可能卡住长工具循环。见决定 §4 与 [task-102](../tasks/task-102.md)、[task-103](../tasks/task-103.md)、[task-104](../tasks/task-104.md)。

### 3. 必须修复｜当前流成功标志只说明收到了终止事件

源码事实。完成事件有 `response.output`，但当前 `TurnAssembler` 只从之前收到的 `output_item.done` 构造 `done_items` 和工具列表。`agent_loop` 看不到工具就走成功返回。在中转漏发单项事件的情况下，把 boundary 直接挂在这条路径上会给不完整响应发出成功标记。[stream.py](../../src/palbot/stream.py#L260) · [agent.py](../../src/palbot/agent.py#L949)

本地反例。注入含一条真实形状 function_call 的 `response.completed.response.output`，省略对应 `output_item.done`。实际为 `completed=True, calls=[], done_items=[]`。没有真实服务故障样本，这是对客户端边界合同的离线验证。

实际取舍。未掌握真实中转的发生频率，但漏掉工具仍落下安全切点的后果直接，且终止快照可做低成本核对。只比完成项序列和身份，明显缺项或冲突交给原未完成路径。无需重建流或替模型补执行工具。快照缺失时继续兼容旧普通回合，该响应无法作为新边界或用量锚点。见决定 §4–5 与 [task-101](../tasks/task-101.md)、[task-102](../tasks/task-102.md)。

## 其他取舍

- **Worker 现场读取**。现有接口只看最后 64 KiB，再过滤记录。临时文件在短正文之后追加一条 70 KiB checkpoint，实际预览从可见正文变为「此会话尾段没有可显示的公开记录」。在有限尾段内跳过维护行可以处理该场景，超过扫描量时允许现场缩短，保留原文件和已有只读工具。相比新索引，少一个独立存储的同步责任。 [session.py](../../src/palbot/session.py#L219)
- **Dream 等候**。Runtime 只有一个秘书消费线程。SSE 持续送来小块时，SDK 读超时不会限制整次耗时；建立响应前也没有 stream 可中止。用户保留串行和入箱等待，压缩第一次失败且已有来信就结束维护。空闲判断和失败让行复用现有状态，停止用已有控制和 SDK 超时。新的线程或硬总时限需增加并发与提交协调，当前收益不足。 [runtime.py](../../src/palbot/runtime.py#L243) · [runtime.py](../../src/palbot/runtime.py#L567) · [turn_control.py](../../src/palbot/turn_control.py#L44) · [决定 005](../decisions/005-当前回合的协作式中断.md)
- **摘要材料**。task-102 的投影保留中断事实、引用原话与来源，特别是曾中断的输入在 `wire` 合并前会被标注，摘要不能把它改写成待执行指令。正文材料及落盘摘要都走可识别凭据的脱敏，测试用明确的假凭据。Worker 动态班次身份继续由当前 `ToolContext` 渲染，保留原权限和工作区校验。 [task_messages.py](../../src/palbot/task_messages.py#L88) · [runtime.py](../../src/palbot/runtime.py#L550) · [logs.py](../../src/palbot/logs.py#L148) · [worker_main.py](../../src/palbot/worker_main.py#L154)

## OSS 对照和验证范围

复用覆盖本机 13 仓的[既有审计](context-compaction-oss-audit-20261126.md#0-调研范围与仓库基线清单)。评审包引的七个精确 commit 在本机 clone 中均找不到对象，以下是实际核对的本机远端追踪引用，分别记录，不能互相代替。

| 实际本机 Git 引用 | 核对位置与采用范围 |
| --- | --- |
| Pi `8d94085` | `packages/coding-agent/src/core/session-manager.ts:91–99,485–507` 的 `CompactionEntry` 和 `entry.id === compaction.firstKeptEntryId` 按稳定 ID 保留原文后缀。无证据表明它能代替 PalBot 的双写恢复。 |
| Codex `8727186a`、OpenCode `314842df` | Codex `codex-rs/core/src/context_manager/history.rs:1290–1334` 的 `get_total_token_usage` / `normalize_history`。OpenCode `packages/core/src/session/compaction.ts:1178–1201` 中 `estimatePrompt` 估计真实锚点之后的本地结果。PalBot 采用真实 usage 锚点，接受滞后。 |
| Letta `5ea8ffc`、nanobot `c360a10` | Letta `src/skills/builtin/self-configuration/references/compaction-prompt-patterns.md:31–58` 是陪伴模板。nanobot `nanobot/templates/agent/consolidator_archive.md:9` 允许为连续性重复记录；`nanobot/agent/autocompact.py:68–88` 的空闲归档跳过活动会话，不等同于 PalBot 同线程 Dream。 |
| Hermes `04be1bc0`、OpenClaw `ef006253e` | Hermes `agent/context_compressor.py:3669,3810` 分别生成摘要和结算失败。OpenClaw `packages/agent-core/src/harness/compaction/summary-checkpoint-prompt.ts:67–116` 明确长回合的前缀和保留原文的尾部。 |
| Comma `b59a2223`、DeepSeek Harness `4b399c39a6` | Comma `systems/native/verified_kernel/runtime/VerifiedKernel/Session/CompactionHost.lean:20–31` 把提交时检查与生成分开；DeepSeek Harness `packages/compaction/compaction-basic/src/index.ts:240–268` 以 `replaceGeneration` 前进为重试条件。两者支持提交前核对和有界重试。 |
| OpenMausBot `77d4299`、open-duet `fd8fc07` | OpenMausBot `docs/verification/context-compaction.md:81–114` 的一般空闲压缩让位于来信，接近阈值才限制等待，并逐字交接原消息。open-duet `backend/app/services/context_compaction.py:315–337` 有明确的整次摘要等待上限。PalBot 选择排队，需单独验收等待体验。 |

已用本机 OpenAI SDK 3.45.0 核对 `with_options(max_retries=0, timeout=...)`、流请求、终止事件的 `output` 和 `usage` 字段。官方 API 的 `max_output_tokens` 同时涵盖正文和 reasoning，截断策略默认 disabled。当前中转对 32K 预算、第一条合成 user 摘要、跨切点的 reasoning/工具回放及错误码的支持仍要由 task-104 使用隔离数据和真实服务验证。1M 窗口和摘要质量也需要独立的实测证据。 [Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create) · [Reasoning 指南](https://developers.openai.com/api/docs/guides/reasoning)

## 首轮反例验证

- 使用临时目录、故障注入及假流得到上述四个反例。
- 基线回归覆盖 session、只读历史、历史查看、V1 Inbox、Runtime、Worker、流生命周期、agent、Telegram 耐久接收、V1 入口。首轮缺少 Worker 夹具读取的 `PYTHONPATH`，结果为 121 通过、23 失败。用 `PYTHONPATH="$PWD/src:$PWD/tests" uv run pytest` 按原文件列表复跑，144 通过、0 失败、0 跳过，Telegram 依赖发出 3 条弃用警告。
- `ruff check .`、任务一致性和差异检查通过。此处的 pytest 结果只覆盖现有源码，压缩实现、真实中转和部署仍待后续任务验证。

## 修订稿整体复审

- 正确性。101 的耐久写入门槛先于 102 的候选启用。103 在输入注入后检查候选切点，104 复用 Worker 当前 RPC 批次和班次信息。显式取消、模型失败和写入结果不确定各有既有收尾路径。对于持续缺少终止快照的中转，104 直接验证边界能否形成。
- 简洁性。恢复只依赖按原顺序读取 JSONL 和稳定边界引用，因此压缩记录省去原稿的提交 ID 和父检查点字段。Inbox 只用当前步骤的本地 ID 集合，跨步交付追踪和整班保留线移除。Dream 复用已有空闲轮询、取消控制和 SQLite 状态。
- 可维护性。分工是先持久化与闭合边界，再共享压缩，再秘书和长期 Worker。四张卡分别给出文件范围、可重复的验收条件和后续真实验证。两份 Prompt 已与原包逐字核对。此次仅完成文档方案复审，四张卡均为 `todo`。
