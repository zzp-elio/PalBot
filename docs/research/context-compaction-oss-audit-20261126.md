# OSS 上下文窗口压缩（Context Compaction）深度调研（2026-11-26）

> 本文为只读调研文档，覆盖 `/Users/zzp/zzp/oss-ref/` 下**全部 13 个开源仓库**的上下文窗口压缩与截断控制实现，重点深度剖析 **Codex** 等大型工程化产品的控制面、数据面、缓存保护与异常边界，供 PalBot 后续架构设计参考。
>
> 证据分级约定：**【源码事实】**指本次会话直接读取对应 commit 文件/代码行得到的观察；**【推断】**指基于源码做出的机制因果或跨项目对比结论；**【未验证问题】**指受限于无真机 API 实测或未覆盖分支而尚待核查的事项。

---

## 0. 调研范围与仓库基线清单

`/Users/zzp/zzp/oss-ref/` 下多数仓库为浅克隆且曾拉取上游更新但本地 `HEAD` 未快进合入；按本仓库调研惯例，正文均读取**已拉取的远端追踪分支（`origin/*`）**，并在下表同时记录本地 `HEAD` 与远端尖端 commit：

| # | 仓库 | 远端分支与 Commit | 本地 `HEAD` Commit | Compaction 状态与核心范式 |
|---|---|---|---|---|
| 1 | `codex`（重点） | `origin/main` `8727186a` | `529d965d` | **四模式并行引擎**：Local 摘要 + Remote V2 加密检查点 + Async 投机后台压缩 + TokenBudget 无摘要复位 |
| 2 | `hermes-agent` | `origin/main` `04be1bc0` | `1fcc57e6` | **三层协同 + 缓存生命周期**：Gateway 卫生(85%) + 4 阶段 Lean/Legacy 压缩 + 冷缓存主动裁剪/原生加密态/Micro 压缩 |
| 3 | `openclaw` | `origin/main` `ef006253e` | `f77032845` | **双轨制**：Cache-TTL 会话内内存裁剪（`toolResult` 软硬双剪） + Safeguard 质量审计压缩 + Responses V2  collector |
| 4 | `opencode` | `origin/dev` `314842df` | `893e8dc4` | **后台预计算保前缀缓存 + 多级降级**：Precompute 复用 KV 缓存、5 级逐轮降级、原生 trigger/endpoint 双支持、子 Agent 继承 |
| 5 | `pi` | `origin/main` `8d94085` | `d57c2d2` | **树状会话追加日志**：Split-Turn 双段摘要、累积 `FileOperations`、分支切换摘要（Branch Summarization）、单次溢出重试锁 |
| 6 | `deepseek-harness` | `origin/master` `4b399c39a6`（`dsh-v0.2.3-alpha.2`） | `4b399c39a6` | **Capability Seam + 影子计价事件溯源**：Pre-step / 切模型前置 / Overflow 三入口、Unicode 码点工具裁剪、图像永久卸载 |
| 7 | `comma` | `origin/main` `b59a2223` | `66ab3dc9` | **Lean 4 形式化内核 + TLA+ 栅栏**：纯函数内核决策 `prepare/request/outcome/commit`，Elixir 执行 I/O，复用前缀热摘要 |
| 8 | `letta-code` | `origin/main` `5ea8ffc`（`v0.34.71`） | `233c003` | **Dual-Path + 自适配图像卸载**：`sliding_window`/`all`、`self` 优先再降级 `transcript` 阶梯截断、传输过载时先删图 |
| 9 | `nanobot` | `origin/main` `c360a10` | `955b1ed` | **H/Delta 治理 + Idle TTL 归档**：前请求压敏（原生预压缩 vs 本地 Consolidate）、文件读写重入保护、长时记忆双写 |
| 10 | `OpenMausBot` | `origin/main` `77d4299` | `7117517` | **多引擎宿主 + Idle Warm Summaries**：代理 Claude `/compact` fork 与 Codex `thread/compact/start`，空闲热缓存窗口预摘要 |
| 11 | `open-duet` | `origin/main` `fd8fc07` | `601282f` | **零模型保底 + 限时助写升级**：正则脱敏摘录保底 + 20s 超时助写摘要、固定保留最近 4 轮且兼容 KV 缓存 |
| 12 | `dsh-superagent-prototype` | `origin/main` `8c32a9d` | `8c32a9d` | **无上下文压缩（阴性结论）**：仅在 `src/app/context.ts` 组合提示词并在 `transcriptEntry` 中过滤 `reasoning` 块 |
| 13 | `sandbox-runtime` | `origin/main` `0bbebed`（`v0.0.83`） | `f7a0f19` | **无上下文压缩（阴性结论）**：纯 OS 沙箱执行运行时（Seatbelt / Bubblewrap），不包含对话上下文或窗口管理 |

---

## 1. 深度剖析：Codex（`codex-rs`，`origin/main` `8727186a`）

【源码事实】Codex 的上下文压缩并非单一函数，而是一套横跨**模型元数据、双口径 Token 会计、四阶段回合状态机、四种压缩后端、Speculative Async 预压缩、以及 Rollout 重放重建**的工业级子系统。

### 1.1 阈值模型与双口径 Token 会计（Dual-Scope Accounting）

1. **模型窗口与自动上限推导**（`codex-rs/protocol/src/openai_models.rs:407-409, 569-586`）：
   - 默认有效上下文占比 `default_effective_context_window_percent() = 95`。
   - `usable_context_window()` = `context_window * effective_context_window_percent / 100`。
   - `auto_compact_token_limit()`：当模型未显式配置 `auto_compact_token_limit`（如 `models-manager/models.json` 中 `gpt-6.1-sol` / `gpt-6.1-terra` 的 `"context_window": 500000, "auto_compact_token_limit": null`）时，自动推导为 **`(context_window * 9) / 10`（即 90%）**；若配置了显式值，则取 `min(config_limit, (context_window * 9) / 10)`。
2. **即时 + 增量混合估算**（`codex-rs/core/src/context_manager/history.rs:1290-1314`）：
   - `get_total_token_usage()` = `last_token_usage.total_tokens` + （若 `last_usage_includes_reasoning != Some(true)` 则补加非末轮 reasoning 项估算 token） + `estimated_tokens_since_last_usage()`（上次采样之后新增 item 的本地估算）。
3. **双作用域 `AutoCompactTokenLimitScope`**（`codex-rs/protocol/src/config_types.rs:61-67`、`codex-rs/core/src/session/context_window.rs:65-120`）：
   - `Total`（默认）：用全量 `active_context_tokens` 对比 `model_info.auto_compact_token_limit()`。
   - `BodyAfterPrefix`：减去携带前缀的估算/实测基线 `prefill_input_tokens`，仅把**前缀之后的主体增长量** `active_context_tokens - prefill_input_tokens` 计入 `auto_compact_token_limit`。这使得超长系统提示词/工作区前缀不会在每次压缩后立刻把下一轮推回阈值。
   - `buffered_auto_compact_limit = auto_compact_scope_limit + fallback_buffer_tokens`（仅在 TokenBudget 模式下由 `models.json` 配置如 `16384`，见 1.5）；`token_limit_reached = (auto_compact_scope_tokens >= buffered_auto_compact_limit) || full_context_window_limit_reached`。
   - **Post-Turn 独立百分比阈值**（`codex-rs/core/src/config/mod.rs:687-698`、`context_window.rs:116-120`）：`model_post_turn_compact_threshold_percent`（`0` 表示关闭）触发 `turn_end_compaction_threshold_reached = post_turn_percent > 0 && (token_limit_reached || active_context_tokens * 100 >= full_context_window_limit * post_turn_percent)`。

### 1.2 回合生命周期中的四大触发与安装时机（`session/turn.rs`）

```mermaid
flowchart LR
  Start["新 Turn 入口"] --> Switch{"跨轮切换模型 或 comp_hash 变化?"}
  Switch -- 是 --> PrevModel["maybe_run_previous_model_inline_compact<br/>(用上一模型做压缩)"]
  Switch -- 否 --> PreTake["PreTurn: take_ready 异步候选<br/>或 token_limit_reached?"]
  PrevModel --> PreTake
  PreTake -- 命中 --> PreCompact["run_auto_compact(PreTurn)"]
  PreTake -- 未命中 --> AsyncPre["async_compaction::maybe_start(>=65%)"]
  PreCompact --> Loop
  AsyncPre --> Loop["采样 -> 工具执行循环"]
  Loop --> PostSample{"采样后 needs_follow_up?"}
  PostSample -- 是 --> AsyncMid["maybe_start(MidTurn)"]
  AsyncMid --> Rollover{"take_ready / token_limit_reached / new_context?"}
  Rollover -- 是 --> MidCompact["run_auto_compact(MidTurn)<br/>若已过阈值失败则回退前台压缩<br/>若未过阈值仅用异步候选, 失败则 Skip"]
  Rollover -- 否 --> Loop
  MidCompact --> Loop
  PostSample -- 否 --> StopHooks["Stop Hooks"]
  StopHooks --> PostCheck{"PostTurn 阈值到达<br/>或 Async 候选就绪<br/>且无 pending_input?"}
  PostCheck -- 是 --> PostCompact["run_auto_compact(PostTurn)"]
  PostCheck -- 否 --> Done["Turn 结束"]
```

【源码事实】关键细节如下：
1. **切模型与兼容哈希变化检查**（`session/turn.rs:1758, 1784-1867`）：Pre-turn 先检查上一轮模型是否与当前模型不同或 `comp_hash` 是否改变；若是，则在替换模型前**用上一模型/接入方案完成压缩**，或把新步作为降级后备（`compact_model_fallback.rs`）。
2. **PreTurn / MidTurn / PostTurn 三处协同**（`session/turn.rs:274-280, 744-844, 922-970, 1752-1770`）：
   - **PreTurn**：若存在未处理的 `async_compaction` 就绪候选**或** `token_limit_reached`，立即执行 `run_auto_compact(CompactionPhase::PreTurn)`。
   - **MidTurn**：工具调用需要续跑（`needs_follow_up`）时检查 `should_roll_over`。注意 `turn.rs:1943-1959` 对失败降级做了精准区分：若持有一个 Async 预压缩候选且前台阈值尚未达到，传入 `CompactionFallback::Skip`（安装冲突时放弃本次同步压缩，不阻塞正常执行）；仅当前台阈值真已到达或无候选时才传入 `CompactionFallback::Foreground`。
   - **PostTurn**：当模型已结束回复、队列无 `pending_input`、未取消且 `model_post_turn_compact_threshold_percent > 0` 且到达回合末阈值或已有异步候选时，在后台完成收尾压缩，避免下一次用户发言等待压缩耗时；且此处若因限流外的普通错误失败，会 `warn!` 并**保留已完成回答**。
3. **Guardian 审查历史与溢出边界**（`turn.rs:398-438, 978-1008, 2240-2244`）：
   - 普通主会话收到采样期 `ContextWindowExceeded` 时，`turn.rs:2241-2244` 会调用 `sess.set_total_tokens_full(&turn_context).await` 后直接 `return Err(err)`——主会话依靠 PreTurn/MidTurn 主动防线以及压缩器内部自带的逐项剔除自救，而**不在采样外层死循环重试**。
   - 相反，Guardian 子审查会话（`is_basic_session_source`）在输入构建或工具续跑时若遭遇 `ContextWindowExceeded`，会且仅会触发一次 `run_auto_compact` 重试（`guardian_budget_compacted` 守卫防止死循环），且明确要求**仅摘要型压缩允许续做，TokenBudget 重置必须 fail-closed 退役审查器**。

### 1.3 四种压缩执行引擎（按优先级分发，见 `turn.rs:1917-1997`）

#### 引擎 A：Local Inline / Manual 摘要（`compact.rs`，`RemoteCompactionSupport::Unsupported`）
当对接第三方或未开启 Remote Compaction 的 OpenAI 兼容模型时启用：
1. **提示词构造与溢出退避**：将 `prompts/templates/compact/prompt.md` 注入会话发出生成请求；若总结请求本身触发 `ContextWindowExceeded`，`compact.rs:359-370` 会在 `turn_input_len > 1` 时调用 `history.remove_first_item()` **从最旧头部裁剪**（注释明言 `"// Trim from the beginning to preserve cache (prefix-based) and keep recent messages intact."`），并借助 `normalize::remove_corresponding_for` 连带移除配对的调用/结果项后继续尝试（`drain_to_completed`）。
2. **保留预算与历史重建**（`compact.rs:69, 687-736, 738-863`）：
   - 除外部固定项（`retained_client_items`）外，反向挑选最新真实用户消息，上限 `COMPACT_USER_MESSAGE_MAX_TOKENS = 20_000`。
   - 用 `summary_prefix.md` 包装生成的摘要作为边界项（`CompactionSummary`）。
   - `assemble_compaction_history` 与 `insert_initial_context_before_last_real_user_or_summary` 负责把系统前缀更新放在头部，并将 `world_state`（环境、目录、最新差异等）精准插在最后一个真实用户消息/固定项或摘要之前，防止重排破坏语义顺序。

#### 引擎 B：Remote V2 原生加密检查点压缩（`compact_remote_v2.rs`、`_attempt.rs`、`_installation.rs`、`compact_remote_history.rs`、`compact_remote_v2_media.rs`）
【源码事实】OpenAI Responses / ChatGPT Codex 默认主路径（`RemoteCompactionSupport::V2`），核心亮点在于**不在客户端请求廉价模型写文本摘要，而由服务端返回不可读的加密压缩态并精细管控本地回放内容**：
1. **发送前工具输出防御性截断**：`compact_remote_v2_attempt.rs:112` 调用 `trim_function_call_history_to_fit_context_window`（`compact_remote_history.rs:112-169`），若当前历史超窗，按从新到旧或不可重写边界检查替换 `FunctionCallOutput` / `CustomToolCallOutput` 为 `"Output exceeded the available model context and was truncated"`（同时清空超额 `ToolSearchOutput` 工具列表），直到估算长度 `<= context_window`，确保压缩请求本身不会因过大工具输出被拒。
2. **协议往返**：向提示词末尾追加 `ResponseItem::CompactionTrigger {}` 流式请求 `/responses`；`collect_compaction_output`（`compact_remote_v2.rs:438-560`）严格校验终态完整且返回了**恰好 1 条** `ResponseItem::Compaction { encrypted_content, .. }`；流失败最多重试 `MAX_REMOTE_COMPACTION_V2_STREAM_RETRIES = 2`。
3. **保留消息与多模态预算**：
   - 保留窗口预算 `RETAINED_MESSAGE_TOKEN_BUDGET = 64_000`（`compact_remote_v2.rs:98`），反向保留近期用户消息、Hook 消息、未采样 Agent 消息和 `retained_client_items`。
   - 单独计量图片（`RetainedImageBudget` in `compact_remote_v2_media.rs`）与音频时长预算，防止大图片或音频撑爆 64K 保留窗。
4. **Prompt Cache 前缀保护与模型回退**：
   - 在非 legacy 模型上，Remote V2 请求刻意复用同一份 `output_schema`，避免因 schema 变化使 KV Cache 失效。
   - 若因切模型（`ModelDownshift`）或 `comp_hash` 变更触发，优先尝试用**前一模型**做 V2 压缩（`compact_model_fallback.rs`），失败再回退当前模型。

#### 引擎 C：Speculative Async 后台投机压缩（`session/async_compaction.rs`、`session/compaction_replacement.rs`）
【源码事实】仅当开启 `AsyncCompaction`、非 `TokenBudget` 且支持 `RemoteCompactionSupport::V2` 时激活：
- **低阈值提前启动**：默认配置 `DEFAULT_ASYNC_COMPACTION_THRESHOLD_PERCENT = 65`（`config/mod.rs:254`），即到达解析窗口的 **65%** 就悄悄拉起后台任务。
- **快照键去重**：按 `(history_version, model_slug, comp_hash, auth_owner)` 去重，防止重复发后台压缩请求。
- **无锁后缀拼接安装**：后台任务记录起点前缀快照 `CompactionPrefix`，运行期间主循环仍可继续接收用户输入或执行工具生成后缀；安装时 `PrefixCompactionInstallation::assemble_replacement`（`compaction_replacement.rs:37-100`）校验 `history_version` 与前缀一致后，把「新生成的加密压缩检查点 + 压缩期间实时增长的 Live 后缀」原子拼接到历史中，真正做到用户无等待切换。

#### 引擎 D：TokenBudget 模型自治无摘要重置（`compact_token_budget.rs`、`session/token_budget.rs`、`context/token_budget_context.rs`、`ext/history-notes`、`tools/handlers/get_context_remaining.rs` & `new_context_window.rs`）
【源码事实】这是 Codex 中极具前瞻性的实验范式（由 `Feature::TokenBudget` 启用，在 `models.json` 中每个模型可配 `"token_budget"` 块）：
- **彻底跳过摘要模型调用**：进入 `run_auto_compact` 后立即调用 `compact_token_budget::run_inline_auto_compact_task` -> `sess.start_new_context_window`（`compact_token_budget.rs:65`）。历史被**直接清空重置**为初始系统上下文 + `retained_client_items`。
- **模型自管外置记忆工具链**：通过 `<context_window>` 注入当前窗口 ID、`previous_window_id`、引导提示以及两套外置工具：
  - `notes` 工具（写/追加结构化进度检查点，记录目标、决策、遗留与 `[id: ...]` 条目锚点）；
  - 只读 `history` 工具（`ext/history-notes/src/tools.rs`：`list_windows`、`list_items`、`read_item`、`search_contents`，按窗口 ID 与 item ID 精确按需回捞原文）；
  - `get_context_remaining` 工具查询剩余预算，以及 `new_context`（`new_context_window.rs`）工具允许模型**主动自发请求切换窗口**。
- **耗尽前最后一步拦截提示**：当进入 `auto_compact_fallback_buffer_tokens`（如 `models.json:456, 630` 中配置的 `16384`）且尚未超出硬上限时，注入 `<context_window_reminder>`（见 `models.json:455`），强制模型「不要继续答题，现在立刻调用一次 `notes` 保存检查点并调用 `functions.new_context`」，把总结质量从「旁观者转写」彻底交给「第一人称执行者自觉交接」。

### 1.4 扩展生命周期：Hooks 与 Rollout 重建
- **PreCompact / PostCompact Hooks**（`codex-rs/hooks/src/events/compact.rs`）：允许外部/插件挂载前置阻塞或后置感知回调。
- **Rollout 断点恢复**（`session/rollout_reconstruction.rs`、`session/mod.rs:2127-2189, 5063-5227`、`history.rs:784-802`）：`RolloutItem::Compacted` 持久化 `replacement_history`、`compaction_model_hash`、`latest_token_usage_record` 和 window ID，重启重放时通过 `replay_annotated_item` 恢复 `retained_source` 与 `BodyAfterPrefix` 的 `auto_compact_window_ids` / `prefill_tokens`，防止重启后账本漂移。

---

## 2. 成熟开源产品深度对照

### 2.1 Hermes Agent（`origin/main` `04be1bc0`）

Hermes Agent 的工程复杂度与防踩坑密度在调研项目中仅次于 Codex，形成了**「三层触发 × 双保留模式 × 磁盘冷归档 × 缓存周期编排」**体系：

1. **三层防线与多路线并行**：
   - **Gateway 卫生预检（`gateway/run_turn_hygiene.py`）**：回合开始前以 `0.85` 阈值（故意高于 Agent 内部的 `0.50`）或 `hard_msg_limit = 5000` 进行安全兜底；最长阻塞前端 `max_turn_hold_seconds = 10.0`，超时则将压缩转交后台线程分离执行并通过 `CompressionCommitFence` 提交。
   - **Agent 主压缩器 `ContextCompressor`（`agent/context_compressor.py:5020+`）**：
     - 触发：`threshold = 0.50`（低于 `512_000` 窗口时强制抬高下限 `_SMALL_CTX_THRESHOLD_PERCENT = 0.75`，防止小窗口压缩后净收益不足引发抖动）；支持按模型与供应商作用域 `model_thresholds`（如 `"openai-codex:astra": 0.85`）以及针对 Codex OAuth 272K 真实截断上限的 `85%` autoraise（对比显式 `-900k` 别名）。
     - **四阶段流程**：
       1. *Phase 1 零 LLM 预剪枝*：>200 字符的旧工具输出替换为占位符（仅在工作副本规划边界用）；
       2. *Phase 2 边界规划（`context_compressor_window.py`）*：头部系统提示 + `protect_first_n = 3`（首次压缩后衰减为 0 防早期轮次“化石化”，委派子 Agent `pin_task_turn` 除外）；尾部支持 **`lean`（默认）** 与 `legacy`。`lean` 模式下尾部预算仅为 **`2.5% × window`（钳位 `[10K, 25K]` 且不超过触发阈值的 50%）**，同时保证 `min_tail_user_messages`（默认 1 条真实用户消息）不被截断，若仍在进行中则用 `_INFLIGHT_TASK_REPLAY_HEADER` 复述；
       3. *Phase 3 单次摘要与强回退*：`summary_view()` 为总结模型恢复原文（不喂占位符，`clarify` 工具除外），支持 `aux_fallback_main`、`stall_deterministic_fallback` 与静态正则锚点回退；`abort_on_summary_failure` + `_caller_attempt_is_current` 防止超时的旧分支覆盖新分支状态；
       4. *Phase 4 提交、归档与尾降级（`context_compressor_tail.py`、`context-compression-and-caching.md:341`）*：**先成功摘要，后写盘归档**。将淘汰/缩短的原始工具输出**逐字节原样写入 `cache/pruned/`**，并将超出最新 `_LEAN_TAIL_KEEP_TOOL_ROUNDS = 6` 轮且 `>= 1500` 字符的尾部工具结果降级为带 `session_search` / 文件路径指针的单行存根；若修剪过 `skill_view` 输出，动态挂载 `SKILL_SAFETY_RULE` 与 `[SKILL_PRUNED]` 强制重载标记。
     - **防幻觉 Prefix（`SUMMARY_PREFIX`）与原地更新**：`in_place: true` 默认不轮转 `session_id`，而是在同一会话内更新 live 消息并将原消息在 DB 软归档为 `active=0, compacted=1`；`SUMMARY_PREFIX` 显式禁止模型在没有新用户消息时“自动续写/总结历史任务”，同时也声明 `MEMORY.md`/`USER.md` 依然全权有效且工具调用能力不受限。
   - **原生 Responses / Micro / Cold-Prune / Prepare-Ahead**：
     - `codex_responses_native`（`native_compaction.py`）：仅对白名单模型+官方直连/Codex OAuth 发送 `context_management: [{type: "compaction", compact_threshold}]`（阈值比本地自动钳低 8,192 tokens 使服务端先压）；加密检查点本地计价 0，直至服务端返回实测 usage；
     - `prepare_ahead`（`prepared_compaction.py`）：临近阈值时后台预生成摘要，命中消息区间一致时零等待拼接；
     - `micro_compaction.py`（默认关闭）：增量生成 `_micro_compact_marker`，**绝不压缩用户消息**；
     - `turn_proactive_prune.py`：配合 `prompt_cache_lifecycle` **仅在缓存已冷/过期时**主动剪枝，避免无谓破缓存。

### 2.2 OpenClaw（`origin/main` `ef006253e`）

OpenClaw 将**「请求期无损缓存投影（Session Pruning）」**与**「持久历史摘要（Compaction + Safeguard）」**彻底解耦：

1. **Session Pruning（`docs/concepts/session-pruning.md`、`src/agents/embedded-agent-runner/tool-result-truncation.ts`、`cache-ttl.ts`）**：
   - 仅作用于 `toolResult`，永不修改用户/助手文本、最后 3 轮助手回复以及第一条用户消息前的引导读取（如 `SOUL.md`/`USER.md`）。
   - **Anthropic API Key 直连**：下推 Anthropic 服务端上下文编辑 `clear_tool_uses_20250919`（`trigger = max(50000, floor(window * 0.3))`，保留 3 次近期工具调用，`clear_at_least = max(12500, floor(window * 0.05))`，不清理工具入参）。
   - **其他支持缓存路由（Bedrock/Vertex/OAuth 等）**：客户端在 `cache-ttl`（默认 `5m`，Anthropic 插件为 OAuth/API key 默认配 `1h`）过期后介入：>30% 占用时触发 **Soft-trim**（超过 4,000 字符的工具结果仅留首尾各 1,500 字符）；仍 >=50% 且存在 >=50,000 可剪字符时 **Hard-clear** 替换为 `[Old tool result content cleared]`。变化以增量/全量检查点写入隐藏 `openclaw.cache-ttl` 记录（最多 31 条增量或 64 KiB 后打全量点），确保**重放前缀字节级稳定**；**刻意不按时间清理旧图片**（避免破坏前缀缓存），图片清理全权交给 Compaction。
2. **核心 Compaction 与 Safeguard 质量审计（`packages/agent-core/src/harness/compaction/*.ts`、`src/agents/agent-hooks/compaction-safeguard-quality.ts`）**：
   - 统一阈值公式（`packages/ai/src/utils/compaction-threshold.ts`）：`min(contextWindow - reserveTokensFloor, floor(contextWindow * 0.85))`，默认 `reserveTokens = 16384`, `keepRecentTokens = 20000`，每张图片按 `IMAGE_BLOCK_TOKENS = 2000` 计入。
   - **Safeguard 审计闭环**：强制摘要包含 5 个固定标题（`## Decisions`、`## Open TODOs`、`## Constraints/Rules`、`## Pending user asks`、`## Exact identifiers`），并从原对话机械提取最多 `MAX_EXTRACTED_IDENTIFIERS = 12` 个不透明标识符（URL/路径/港号/长十六进制等）以及最近未完成的用户请求关键词，校验失败自动重试（`DEFAULT_QUALITY_GUARD_MAX_RETRIES = 1`，上限 3）。
   - **双层字数拟合与无模型保底**：`capCompactionSummary` 将摘要上限锁死在 `MAX_COMPACTION_SUMMARY_CHARS = 16_000`；`fitCompactionSummary` 采用二分搜索使其适应前后台预算的一半；再追加通过正则提取的无模型记录 `buildCompactionFloor`（附于正文后时上限 `MAX_SUMMARY_FLOOR_CHARS = 6_000`，无模型兜底时 `MAX_COMPACTION_FLOOR_CHARS = 8_000`）。
   - 同步内置 `createResponsesV2CompactionCollector`（`packages/ai/src/transports/openai-responses-compaction-v2.ts`）及 `COMPACTION_WINDOW_MAX_BYTES`（16 MiB）SSE 字节上限保护。

### 2.3 OpenCode（`origin/dev` `314842df`）

OpenCode 的亮点在于**对 KV 缓存温窗的精细时间建模与后台预计算状态机**（`packages/core/src/session/compaction.ts`、`compaction-background.ts`、`compaction-subagents.ts`、`runner/llm.ts`）：

1. **预算与多级降级**：
   - 未知窗口兜底 `UNKNOWN_WINDOW = 200_000`；预留 `max(RESERVE_MIN=16_000, window * 0.15)`；输出底线 `SUMMARY_OUTPUT_FLOOR = 32_000`；多媒体系数 `IMAGE_TOKEN_ESTIMATE = 1_500`, `PDF_TOKEN_ESTIMATE = 2_000`；默认 `auto: true, keep: 15_000, background: true`。
   - 若待压缩历史超出总结模型输入空间，从**最旧交互轮开始按 5 个档位逐级降级**（`TRANSCRIPT_LEVELS`：全量 -> 工具输出剪至 `TRANSCRIPT_CLIP=2000` -> 删除工具输出 -> 仅留用户消息 -> 完全省略），且**最新一轮绝不省略**；若仍过大则按 `SHRINK_STEPS = [0.85, 0.7, 0.5, 0.35]` 收缩。
2. **Precompute 热缓存预计算机制**：
   - 参数：`PRECOMPUTE_LEAD = 60_000`（距触发线 60K 内开始预计算）、`CACHE_LIFETIME = 5 * 60_000`、`CACHE_MARGIN = 30_000`（要求剩余缓存寿命 >=30s 才起后台任务）、`PRECOMPUTED_TAIL_SHARE = 0.4`、`PRECOMPUTE_MAX_FAILURES = 2`。
   - 核心巧思：发往总结模型的请求**原样携带 `[system][history][tail]`，绝不提前篡改前缀**，直接命中同一对话刚建立的 Provider KV 缓存；算出的结果暂存内存，待真正到达 `due()` 阈值或步末空闲时瞬间替换，且若用户后续发出的消息在 `keep` 的 `0.4` 占比尾部预算内，预计算结果可跨小增量直接复用。
3. **双路原生 Responses & 子 Agent**：`compactNatively` 同时支持 OpenAI `mechanism: "trigger"`（`compaction_trigger`）与 `mechanism: "endpoint"`（`POST .../compact`，`responses-compaction.ts`），遇到加密检查点后屏蔽本地 `due()` 判断直到下一条带实测 `usage` 的响应返回；`compaction-subagents.ts` 与 `compaction-background.ts` 负责子 Agent 进度汇报格式化；`runner/llm.ts` 负责溢出单次抢救以及重启后将遗留 `status='running'` 标记结算为 `compaction.interrupted`（`settleStaleCompactions`）。

### 2.4 Pi（`origin/main` `8d94085`）

Pi（`packages/coding-agent/src/core/compaction/compaction.ts`、`branch-summarization.ts`、`agent-session.ts`）结构克制清晰：
- **树形会话日志 + 只增不删**：会话为带 `parentId` 的 JSONL 树，压缩不改旧记录，仅追加一条 `CompactionEntry`（含 `summary`、`firstKeptEntryId`、`tokensBefore`、`details: { readFiles, modifiedFiles }`）。
- **默认参数与触发**：`reserveTokens = 16384`, `keepRecentTokens = 20000`，当 `contextTokens > contextWindow - reserveTokens`（`shouldCompact`）或出现真实溢出/可恢复长度截断（`_checkCompaction` in `agent-session.ts`）时触发；同一恢复轮用 `_overflowRecoveryAttempted` 防死循环，且严格跳过早于最新压缩边界的旧 usage 与跨模型切入的旧错误信息。
- **Split-Turn（切在回合中间）与分支摘要**：若 `keepRecentTokens` 恰好把一轮长工具循环腰斩，`findProjectedCutPoint` 会识别 `isSplitTurn`，先总结历史再单独用 `generateTurnPrefixSummary` 总结被切断回合的前半截，合成为上下文；总结模型调用显式传 `cacheRetention: "none"` 避免污染主链路缓存 write 配额；支持 `session_before_compact` 扩展拦截和 `/tree` 切分支时的 `BranchSummarization`。

### 2.5 DeepSeek Harness（`origin/master` `4b399c39a6` / `dsh-v0.2.3-alpha.2`）

DSH 将压缩实现为可插拔 **Capability Seam（能力接缝）**，拆分为 5 个正交包（`packages/compaction/{compaction,compaction-basic,compaction-tool-result-pruner,compaction-image-offload,command-compact}`）：
- **非破坏式表面重写与影子计价（Shadow Pricing）**：`Session` 事件流永远只追加，`compaction` 通过发出 log-only 锁事件（`compaction/start`, `compaction/summary`, `compaction/end`）以及带 `surfaceOp: { op: 'replace', startSeq, endSeq }` 的 `user/message` 检查点来替换当前活跃视图；`ToolResultPruner` 和 `CompactionEngine` 写入紧邻替换项的 `compaction/prune` / `compaction/summary` 事件并附带 `shadowedTokenCount`，让 `ctx.tokenMeter` 在不持有节点状态表的情况下能即时扣减估算压力。
- **三处自动钩子 + 模型切换防锁死**：
  1. `agent/pre-step`：常规压力触发（默认 `DEFAULT_THRESHOLD_RATIO = 0.8`, `headroomTokens = 65_536`, `DEFAULT_RETAIN_RATIO = 0.16`, `maxTokens = headroomTokens`, `compactionRetries = 1`, `maxOverflowRetries = 1`，支持按 `provider/model` 精确覆盖 `modelPolicies`）；
  2. `agent/request`（prepend 包裹路由选择）：当目标模型/供应商发生切换且已超新模型阈值时，**用切换前的最近已回答路由模型的历史**完成压缩，失败则抛 `MODEL_SWITCH_COMPACTION_FAILED` 保留旧模型，防止切换后新小窗口模型无法总结自己溢出的大历史；
  3. `agent/request-error`：真溢出时先跑 `ToolResultPruner`（默认 >`8192` Unicode 码点剪为首 `4096` + `\n\n[... tool result middle pruned ...]\n\n` + 尾 `1024`，按码点切防撕裂 UTF-16 代理对），再调用 `selectCompactableRange(..., 0)` + `compactRegion`，只要 `surface.replaceGeneration` 增长即重试。
- **KV 前缀复用与图像卸载**：`summarizeWithLlm` 原封不动重放系统提示、Tool Schemas 和前序消息以命中当前主会话 KV Cache；摘要失败可通过 `'compaction/summary-error'` waterfall 事件触发 `compaction-image-offload`（`offloadOldestImages`）追加 `image/offload` 永久屏蔽最旧输入图片而不改写原事件。

### 2.6 Comma（`origin/main` `b59a2223`）

Comma 的独到之处在于**用 Lean 4 编写并机器验证压缩内核**（`VerifiedKernel.Session.CompactionHost`、`Query/Compaction.lean`、`proofs/.../WorkCompaction.lean`，以及 `CompactionFence.tla` / `CompactionContinuation.tla`），Elixir 层（`SalixAgent.Compaction`、`ContextOverflow`）仅作为无状态 I/O 宿主响应效果（effect）：
- 纯函数内核驱动状态转移 `compaction_prepare` -> `compaction_request` -> `compaction_outcome` -> 持锁版本号校验 `compaction_commit`；默认 `defaultWindow = 128000`, `minWindow = 4096`, 阈值 `total_tokens / context_window > 0.9`；每次响应均带压缩代次栅栏，绝不被旧代 usage 二次误触发。
- 构建总结请求时与普通回合完全同构（同系统提示、同工具表、同内联图片）直击 KV 缓存，仅尾部附带 `<compaction-summary>...</compaction-summary>` 指令，并特别要求**逐字保留所有未回答问题及其编号/命名选项**（防止用户随后回一句 `1` 或 `yes` 时模型丢失选项上下文）。每个被拒的水印只允许一次 `ContextOverflow` 恢复重试。

---

## 3. 其他参考项目精要对照（Letta / nanobot / OpenMausBot / open-duet）

| 项目 | 核心实现位置 | 关键机制与工程亮点 |
|---|---|---|
| **Letta Code** (`5ea8ffc`) | `src/backend/local/compaction.ts`、`src/backend/dev/pi-stream-adapter.ts`、`provider-turn-executor.ts` | 1. 压缩模式分 `sliding_window`（按 +10% 步长推进到助手消息切点，保留尾部低于目标预算）与 `all`（仅留最后未决工具调用助手消息）；<br/>2. 总结优先尝试 **`self` 原上下文自我总结**（复用系统提示与工具表），溢出或空答才降级到纯文本 `transcript` 并按 `TRANSCRIPT_FALLBACK_MAX_CHAR_STEPS` 阶梯收缩；结果包装为 `system_alert` JSON；<br/>3. 传输/负载过大重试时优先执行 `elideImagePayloadsForProviderRetry` 剥离图片负载，再兜底触发 `onContextWindowOverflow`（上限 `LOCAL_CONTEXT_OVERFLOW_MAX_COMPACTIONS`）。 |
| **nanobot** (`c360a10`) | `nanobot/agent/context_governance.py`、`autocompact.py`、`memory.py`、`providers/compaction.py`、`providers/openai_responses/compaction.py` | 1. **H/Delta 治理状态机**（`ContextGovernance`）：跟踪 `accepted_messages` 与 `active_summary`/`summary_checkpoint`，请求前超限优先交由支持 `supports_pre_request_compaction` 的 Provider 执行原生预压缩（`openai_responses/compaction.py` 保留 pending `function_call`+输出及最近 `_COMPACTION_RETAINED_CHAR_BUDGET = 256_000` 条消息），否则本地 `consolidate_history` + 重试文件裁剪（`_fit_pending_file_reads`，豁免 `read_file` 防死循环）；<br/>2. **Idle 自动归档**（`AutoCompact`）：会话空闲超过 `session_ttl_minutes` 后加每会话异步锁触发后台巩固；<br/>3. **原生双态收据**（`NativeCompaction`）：把活续跑 `state` 与独立摘要归档 `summary_state` 严格分离并包裹于 `shield_and_drain` 防取消中断。 |
| **OpenMausBot** (`77d4299`) | `docs/verification/context-compaction.md`、`server/warm-summary.ts`、`server/drivers/codex-compact.ts`、`server/host/conversation-compaction.ts` | 1. **代理与兜底分层**：若底层 CLI 自带压缩（Claude Code `compact_boundary` / Codex `contextCompaction` & `thread/compact/start`），宿主让权不重复造轮；仅在缺失能力或接近上限（距窗口或 `OMB_CLAUDE_AUTOCOMPACT` 190K 的 10K/5% 内）时介入折叠，保留最新 2 轮加脱敏摘录/Helper 模型摘要；<br/>2. **Idle "Warm Summaries"**：专门解决前台等摘要耗时 35–58s 痛点——对话一停且上下文 >=100K/临近触发点时，在 **KV Cache 仍热的空闲窗口**起后台任务（`soon` 1s 后启、用户发消息需等最多 3 分钟；`ahead` 10s 后启、用户发消息直接取消避免卡顿；Claude Code 使用 `--resume --fork-session` 运行 `/compact` 后切分叉进程）；<br/>3. **Room 场景**：支持群聊成员独享增量视图（`roomSessions`），同时靠引擎 Hook 与「下次测得 token 不升反降」双信号捕获静默压缩。 |
| **open-duet** (`fd8fc07`) | `backend/app/services/context_compaction.py` | 专为无状态重放适配器（`openai_compat` 4.0 chars/tok、`acp` 3.5 chars/tok）设计：按 80% 触发 / 70% 目标保留最后 `KEEP_EXCHANGES = 4` 轮；**先零成本生成正则脱敏摘录**（上限 `6_000` 字符、单条 `240` 字符、`REDACT_SCAN_CHARS = 8_192` 防卡死）确保绝不阻塞或失败；若有 Helper 模型，再以 `MODEL_SUMMARY_TIMEOUT_SECONDS = 20` 限时升级摘要（`asyncio.Event` 抢占取消防写脏），并将折叠结果冻结进 `context.compacted` 不可变事件，保证后续多轮完美复用前缀 KV 缓存。 |

---

## 4. 横向机制矩阵与核心工程共性/陷阱总结

### 4.1 机制选型矩阵（跨 11 个实现仓库）

| 能力维度 | Codex (`origin/main`) | Hermes Agent | OpenClaw | OpenCode | Pi | DSH | Comma | Letta | nanobot | OpenMausBot | open-duet |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **零 LLM 预裁剪工具输出** | 仅 Remote V2 发前超窗防卫截断 | Phase 1 (>200B) + Lean 尾超过 6 轮降级 | `cache-ttl` (Soft 4K->3K / Hard 占位符) | 仅摘要输入降级时裁剪，不改活上下文 | 仅序列化摘要输入截断 (2K) | `ToolResultPruner` (>8K 码点) | 无 | 无 | 过长工具结果持久化并豁免 `read_file` | 仅重构会话选读 `[ran: ...]` | 无 |
| **原生服务端加密检查点** | **V2 默认主路径** (`CompactionTrigger`) | `codex_responses_native` (白名单模型) | Responses V2 Collector | 支持 `trigger` & `endpoint` 双路径 | 无 | 预留可扩展 Seam | 支持 | 无 | `compaction_input_budget` | 代理 Codex/Claude 原生协议 | 无 |
| **投机/空闲预摘要 (消除等待)** | **Async 65%** 后台并发+无锁后缀拼接 | `prepare_ahead` (opt-in) | 无 | **Precompute** (领先60K且剩余TTL>=30s) | 无 | 无 | 无 | 无 | Idle TTL 归档 (`AutoCompact`) | **Warm Summary** (`ahead`/`soon`+fork) | 无 |
| **Prompt Cache 前缀保护** | V2 复用 `output_schema`；Local 从头部拆；`BodyAfterPrefix` 作用域 | 冷缓存裁剪 (`turn_proactive_prune`)；`lean` 不破活前缀 | TTL 过期后剪；增量检查点稳定字节；不早删旧图 | Precompute 原样发 `[sys][hist][tail]` 命中热缓存 | 总结单发请求置 `cacheRetention: "none"` | 总结原样重放系统+工具+前序前缀 | 总结构造与正常回合字节同构 | 优先 `self` 内部上下文自总结 | H+delta 只增不改直至越界 | Idle 热缓存窗启动；`fork` 继承前缀 | `context.compacted` 冻结复用 |
| **无摘要重置 / 模型自治** | **`TokenBudget`** (`notes`/`history`/`new_context`) | 无（保持摘要路线） | 无 | 无 | 无 | 无 | 无 | 无 | 无 | 无 | 无 |
| **物理原始数据可逆恢复** | `TokenBudget` 靠 `history` 工具查原窗口 | 逐字节落盘 `cache/pruned/` + DB 软归档 `active=0` + `session_search` | JSONL 全量保留，仅投影层屏蔽 | SQLite 全量保留消息行 | JSONL 树全量保留，仅改 `CompactionEntry` 起点 | Append-only 事件流（`surfaceOp` 覆盖投影） | Journal 永不删，仅推进 watermark | UI/DB 存全量 | Raw transcript 与 summary checkpoint 分离 | 全量保留，支持分支编辑/倒带 | 全量保留，事件 `context.compacted` |
| **质量/合规门禁与无模型保底** | V2 严格校验 `count==1` 非空；TokenBudget 16K 缓冲提醒 | 正则提取锚点 + `SKILL_SAFETY_RULE` + 降级静态回退 | **Safeguard** (5节检查+12标识符审计+8K Floor) | 5 级逐轮降级保留最新一轮 | **FileOperations** 累积文件账本 + 拒截断/工具调用 | `toolPairing` O(log N) 平衡校验 | Lean 形式化 `CompactionFence` + 强制保留待答问题与选项 | `clipChars=50K`；支持从 `self` 到渐进 `transcript` 阶梯退化 | `is_empty_summary` 校验与防重入 | 无 Helper 时仅凭脱敏摘录继续 | **默认即零模型正则摘录**，Helper 超时立即回退 |

### 4.2 反复被血泪踩坑验证的 7 条工程铁律

1. **绝不直接对不透明压缩块或盲区按字符串长度估算 Token**：
   - 【源码事实】Hermes 与 OpenCode 均明确标注服务端原生 `compaction` 块或加密推理块往往高达数百万字符但并非等比例计费上下文（Hermes 文档指出其可达 5M 字符，本地必须按 0 估算直到下一次 API 返回真实 `usage`；OpenCode `compaction.ts` 在原生检查点后刻意跳过本地 `due()` 判断直到有实测响应）；但 Hermes 也踩出过反面坑——Codex 重放消息里的明文/可重放推理元字段（`_ALWAYS_REPLAYED_BUDGET_KEYS`）**确实**占真输入配额，如果尾部估算漏算这些 wire sidecars，就会导致“看似没超其实超限、连续每轮误触压缩”的抖动死循环。
2. **绝不破坏「Prompt Prefix」的稳定性，否则省了上文却赔了整轮缓存写入费用**：
   - 【源码事实】多个大型项目把“**保 KV 缓存**”提升为一等约束：**总结请求尽量复用当前对话的 `[system + tools + history]` 前缀**（DeepSeek Harness、Comma、OpenCode Precompute、Letta Self-Compaction、OpenMausBot `/compact --fork-session`），或者干脆只在确认上游 TTL 已冷却时再修改历史前缀（Hermes `turn_proactive_prune`、OpenClaw `cache-ttl` 且**决不在剪枝阶段删旧图**）。若用小模型换不同提示词做总结，应显式关闭缓存写入（Pi 的 `cacheRetention: "none"`）。
3. **尾部保留不能只按消息条数，更不能放任单条巨型工具返回霸占整个保留区**：
   - 【源码事实】Codex Local 上限 `20_000` / Remote V2 上限 `64_000` tokens（含独立图片/音频配额）；Hermes 发现在 500K 大窗口模型上按 `20%` 留尾会留下 100K+ 冗余工具日志导致召回退化、甚至在小窗口下被保底区吃光回收空间，因而改用 `lean`（窗口 2.5% 且钳在 10K–25K，**并强制降级尾部 6 轮之前的旧工具输出**）。
4. **必须区分「已回答的旧请求」与「压缩后待继续的活跃请求」，防模型失忆或诈尸**：
   - 【源码事实】Hermes `SUMMARY_PREFIX` 经历了多轮线上血泪修补（注释记录了模型因过度服从 "REFERENCE ONLY" 而连续 7 轮只说话不调工具、或把摘要中相似旧任务误当成当前任务继续执行的故障）；OpenClaw 用正则/关键词重叠加 `## Pending user asks` 强审计保证最新未决问题置顶；Comma 的 Lean 指令特别强行要求逐字抄录尚未回答的问题及其选项序号；Codex 通过 `retained_client_items` + 最新真实用户消息逆序保留解决同源问题。
5. **切换模型 / 缩窗 / 跨代 usage 时，压缩决策必须加代次栅栏与切换前预处理**：
   - 【源码事实】当用户或路由从大窗口切到小窗口模型时，直接拿着小模型去总结大历史会当场溢出锁死。Codex（`maybe_run_previous_model_inline_compact`）与 DeepSeek Harness（`agent/request` 拦截）都选择**在切换完成前、使用前一兼容模型先压完再切**；Pi、Comma、OpenClaw 均显式在响应里记录压缩边界/代次（epoch/timestamp/generation），绝不用压缩前遗留的旧 `usage` 引发刚压完又立刻二次触发（thrash loop）。
6. **多模态（图像/PDF/音频）是独立的隐藏溢出源**：
   - 【源码事实】Base64 字节数完全不等于模型视觉 Token 成本。Codex 为 Remote V2 单独设计 `RetainedImageBudget` 与音频时长结算；OpenClaw 为图片按固定 `2_000` tokens 估算（`cache-ttl` 按 `8_000` chars），OpenCode 按 `1_500`/图、`2_000`/PDF；Hermes 引入按 `model@host` 学习的动态图费（`learned_image_token_cost`）；Letta 在传输层负载超限时先触发 `elideImagePayloadsForProviderRetry` 剥离图片、DSH 通过 `image/offload` 永久摘除最旧图片。
7. **工具调用与工具结果配对（Tool Pairing）与孤儿锁（Crash Lock Recovery）是生产稳定性基石**：
   - 【源码事实】绝不能把 `tool_call` 和 `tool_result` 切在边界两边——Codex (`normalize.rs`)、OpenClaw (`createToolPairCutResolver`)、DSH (`toolPairingBalancedBefore/After`)、Hermes (`_align_boundary_forward/backward`)、nanobot (`split_compaction_input`) 均把配对完整性作为硬约束；同时若并发或进程崩在压缩中途，DSH（检测未闭合 `compaction/start`）、OpenCode（重启结算 `compaction.interrupted`）和 Hermes（`attempt_id`/generation 隔离锁与并发超时回滚防护）给出了成熟的防僵死模式。

---

## 5. 【未验证问题】与对 PalBot 后续设计的架构启发

### 5.1 本次调研的【未验证问题】
1. **Codex `BodyAfterPrefix` 与 Remote V2 服务端黑盒细节**：服务端接收 `CompactionTrigger` 后内部如何权衡压缩摘要与推理态保留、以及 `encrypted_content` 的跨代兼容周期属于服务端私有实现，公开客户端源码仅可见外围发收契约与 64K 保留窗配额。
2. **真实 API 端到端的 KV 缓存命中收益实测**：OpenMausBot 文档标明其 idle warm summary 耗时比系在 Fake CLI 上以 `1/100` 时间倍率测得（~0.3s vs ~6.2s）；各项目在不同供应商（OpenAI Responses / Anthropic / DeepSeek Context Caching / Bedrock）下的真实计费与首字延迟未在本机跑实测。

### 5.2 面向 PalBot 架构特点的启发（仅供后续讨论，未建立任何任务卡）
PalBot 的定位是**「单一直连聊天窗口 + 多任务后台派活/汇报秘书 + OpenAI Responses API 为主路由（见 [决定 001](../decisions/001-使用OpenAI-Responses-API.md)）」**，基于以上 13 个项目对比，可重点关注四点权衡（待立项讨论）：
1. **原生 Responses 压缩与本地降级双轨**：鉴于 PalBot 已锚定 OpenAI Responses API，后续既可评估对接类 Codex Remote V2 / `context_management` 的服务端原生压缩能力，又必须保留类似 Codex `compact.rs` / open-duet 的纯本地兜底路径以支撑模型无关需求。
2. **后台 Precompute / Warm-Cache 与“随时秒回”高度契合**：PalBot 的秘书窗口常有多任务穿插且要求“随时秒回/可插话”，最忌在用户发言首部同步阻塞 30 秒做压缩。Codex 的 **Speculative Async（按前缀版本快照 + 无锁后缀重拼接）**、OpenCode 的 **Precompute（复用热缓存但不动活前缀）** 与 OpenMausBot 的 **Idle Warm Summary** 直接针对这一痛点，值得作为高优先级备选架构，但在复杂度上应遵守 PalBot 的渐进原则（**先小步同步可逆，再按实际延迟痛点引入后台预计算**）。
3. **“单窗口多任务”下的上下文切分难题**：普通编码 Agent 对话多为单线性任务；而 PalBot 是**单窗口并发调度多个后台任务**，若按常规时间序滑窗或概括全部历史，很容易把 A 任务仍需追踪的 ID/结论与 B 任务混为一谈或压丢。Codex `TokenBudget`（模型主动记 `notes` 并按需翻查 `history`）、OpenClaw Safeguard 的「固定提取 Exact Identifiers + Pending Asks 审计」以及 Hermes 软归档+`session_search` 检索回捞，特别适合多任务秘书对关键任务 ID、路径和未决事项的零丢失要求。
4. **先零模型工具输出淘汰，后 LLM 摘要**：在 PalBot 引入重型工具或读取大量日志/文件输出前，最便宜、收益最高的往往不是立刻上复杂摘要链，而是借鉴 DSH / Hermes / OpenClaw：**先把已过时且超长的旧工具返回体置换为可控存根（原件留磁盘/SQLite 按需可读）**，既保真又不破最新上下文连贯性。
