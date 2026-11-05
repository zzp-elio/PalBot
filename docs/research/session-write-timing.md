# 成熟 Agent 何时把对话写盘（调研于 2026-11-05，浅克隆 commit 见下）

commit：pi d57c2d2｜codex 5c0b1ac｜openclaw 4a43644e7｜hermes-agent 1fcc57e6

## 总表
| 项目 | 用户消息发请求前落盘？ | 助手/工具调用/工具结果 | 写法 / fsync | 中途崩溃 |
|---|---|---|---|---|
| Pi | 是（内存即时；但新会话要等出现第一条 user/assistant 才建文件——user 本身就满足） | **逐条**：每个 `message_end` 调 `appendMessage` | 同步 `appendFileSync`，无 fsync | 已写的逐条保留；未配对调用在发给 provider 前修补【未确认具体文件】 |
| Codex CLI | 是（回合开始 `record_conversation_items`） | **逐条**：工具调用"persist the item immediately" | 异步：mpsc 队列→后台 writer 任务，文件已建则立刻写+`flush()`；无 fsync（仅压缩时 sync_all） | 保留到崩溃前；加载/发送时 `ensure_call_outputs_present` 补 `"aborted"` |
| OpenClaw | 是（复用 Pi 风格 SessionManager.appendMessage）【部分未确认】 | 逐条 | 已迁到 SQLite（有 doctor/migration 代码）【写入细节未确认】 | `session-tool-result-guard.ts` 可合成缺失的 tool result |
| Hermes | **是**，`_persist_turn_start` 明确在首次 LLM 调用前写 | **每批工具结果后立即 flush**（`_flush_session_db_after_tool_progress`），回合末再收尾 | SQLite WAL，同步提交（SQLite 自带 fsync） | 已 flush 的工具进度保留；"写过的行永不重写" |
| Claude Code（闭源，低置信） | 是（观察 ~/.claude/projects/*.jsonl，发出即出现 user 行） | 逐条追加 JSONL | 【未确认】是否 fsync | resume 时不重跑中断的工具【未确认】 |

## 关键证据
**Pi** `packages/coding-agent/src/core/session-manager.ts`
- `_persist(entry)`：`if (!this._hasConversation()) return;` … `appendFileSync(this.sessionFile, \`${JSON.stringify(entry)}\n\`);`
- `_hasConversation()`：任一 role 为 user 或 assistant 的 message 即可。
- `agent-session.ts:1171` `if (event.type === "message_end") { … this.sessionManager.appendMessage(event.message)`；注释 "Session persistence is handled internally (saves messages on message_end)"。

**Codex** `codex-rs/rollout/src/recorder.rs`
- `mpsc::channel::<RolloutCmd>(256)` + `tokio::task::spawn` 后台 writer。
- 1956 `RolloutCmd::AddItems(items)` → `pending_items.extend` → `flush_if_materialized()`（已建文件则立刻写）；1904 `writer.file.flush().await?`。
- 新会话 `deferred_creation: true`：文件延迟到"materialize"时才建。
- `core/src/stream_events_utils.rs:345` 注释："The model emitted a tool call; log it, persist the item immediately, and queue the tool execution."
- `core/src/context_manager/normalize.rs:21` `ensure_call_outputs_present` 给缺输出的调用补 `from_text("aborted")`。

**Hermes** 
- `agent/turn_context.py:1076` `_persist_turn_start`：docstring "Crash-resilience: persist the inbound user turn once … before the first LLM call."
- `agent/tool_executor.py:201` `_flush_session_db_after_tool_progress`："tool side effects can kill/restart the process before turn-end persistence runs." 及 "Already-written rows must never be rewritten later."
- `agent/session_persistence.py:509/543` `_persist_session` / `_flush_messages_to_session_db`（增量写未写过的消息）。

**OpenClaw** `src/agents/session-tool-result-guard.ts`：包裹 `SessionManager["appendMessage"]`；选项 "Whether to synthesize missing tool results to satisfy strict providers"。

## 对 PalBot 的启示
1. **共识：用户消息在发请求前就落盘**（Hermes 明写为崩溃韧性，Codex/Pi/Claude Code 均如此）。
2. **共识：逐条写，不是回合末批量**。Codex 与 Hermes 都特别强调"工具调用/结果立即持久化"，因为工具副作用（如 run_shell）可能杀掉进程。
3. 普遍**不做 fsync**（Pi 同步 append、Codex 只 flush），只有 SQLite 方案自带。PalBot 用同步 append 一行即可。
4. 崩溃修补普遍在**加载/发送时**补 "aborted"（Codex），而非依赖回合末写入。
5. 落地：给 `agent_loop` 传一个 `on_item(item)` 回调（或 path），每 append 一项就 `session.append` 一行——这正是 Pi 的 message_end 钩子模式。
