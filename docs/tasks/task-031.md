---
id: task-031
title: 流中断语义修正与流内错误事件、refusal 处理
status: done
depends_on: []
created: 2026-11-10
---

开始前先读 AGENTS.md 和 STATE.md。

> 优先级：**P0**（和模式、沙箱无关）。建议第 1 个做；task-032 的 Ctrl+C 收尾直接复用本卡的结算函数。
> 本卡内容已与用户 2026-11-10 对齐。不要自行扩大范围。

## 为什么做

1. **推理进行中被打断，半截思考被当成正文存盘、还发回模型（违反 task-010 / task-013 约定）。**
   - `src/palbot/stream.py:85-94`：`response.reasoning_summary_text.delta` / `response.reasoning_text.delta` 被写进 `slot.text_buffer`，和正文共用一个缓冲。
   - `stream.py:115-129`：槽位类型 `slot.item_type` 直到 `response.output_item.done` 才设置。
   - `stream.py:235-273` `settle_interrupt()`：只靠 `item_type == "reasoning"`（第 254 行）跳过推理槽。推理还没 done 时 `item_type` 是 `None`，于是第 256-263 行把这段思考包成 `{"role":"assistant","content":"<半截思考>","interrupted":True}`。
   - 上次审查的探针输出：`[{'role':'assistant','content':'我在想密码是','interrupted':True}]`。
   - 现有测试 `tests/test_stream_lifecycle.py:78` `test_case_pure_reasoning_interrupted_leaves_nothing` 只覆盖「推理**已 done**、正文还没开始」，没有覆盖「推理**还在流**」。

2. **流里的错误事件没有被识别。** `TurnAssembler.feed()`（`stream.py:80-202`）没有 `error`、`response.failed`、`response.incomplete` 分支。流结束后 `agent.py:128-132` 统一抛 `StreamIncompleteError("流未收到 response.completed 就结束")`，错误码和原因都丢了，界面上只看到「上游模型响应流异常中断」（`tui.py:1059-1060`）。

3. **refusal（模型拒答）不显示。** `stream.py:152-157` 只拼 `output_text`；没有 `response.refusal.delta` 分支，TUI 的 `extract_text_content` 也只取 `text` 键。模型拒答时，用户看到的是一片空白；即使原样保存了拒答，重新打开 TUI 恢复历史时也会漏掉它。

4. **`completed` 之后没有 break**（上次审查 M1 的残留）：`stream.py:179-202` 收到 `response.completed` 后，`agent.py:120-121` 的 `for event in stream` 仍会继续读。如果之后连接出错，会走 `except openai.APIError`（`agent.py:122-126`），把一个已经成功的回合当成中断处理。

## 已拍板的规则（必须遵守）

1. **工具执行只有一条总规则：只有收到 `response.completed`、流已经收完，才允许执行工具。** 其余所有情况（用户中断、上游失败、回复被截断、连接断开、流未收到终止事件）都不执行。不要为每一种结束方式再单独发明一套「是否执行工具」的例外。

2. **收流中断或非成功结束时的结算（按槽位、按 `output_index` 升序）：**
   - **正文（message）：** 已经收到 `output_item.done` 的，用 done 里的快照原样保留。还没收到 done 的，用槽里已累加的正文增量落盘，并标上 `interrupted: true`。一个字都没有的不存。
   - **推理（reasoning）：** 无论收了半截还是已经 done（即使已有 `encrypted_content`），整条丢掉，不落盘。半截摘要不能当推理项，也不能当正文。
   - **工具调用（function_call）：** 无论是否已经 done，全部丢掉，不落盘、不执行。
   - 成功落盘只认各条 `output_item.done` 的快照（见 `agent.py:140-143` 的 `done_items`）。中断时，已 done 的正文用快照，未 done 的正文只能用增量；增量不等于完整对象。

3. **工具参数不必在流里累加。** PalBot 是整轮成功后再执行工具，前端也不需要把参数逐字打出来。等这条工具调用的 `output_item.done` 拿到完整对象即可。不要为了「半截工具调用」去收集 `function_call_arguments.delta`。

4. **`invalid_encrypted_content` 只处理 `create()` 被拒绝这一种时机。** 现有逻辑保留：`client.responses.create()` 抛出 `openai.BadRequestError` 且 `code == "invalid_encrypted_content"` 时，向会话追加一条作废标记（`wire.make_stale_marker()`，类型 `reasoning_stale`；会话只追加不改旧行），用去掉旧密文后的历史再请求一次，只再试一次。
   - **不要**在流里的 `error` / `response.failed` 上为这个错误码做「作废旧包再试」。本项目尚未观测到需要这样处理的情况；不据此断言所有上游都只会在接收请求时拒绝。流里若出现任何错误码，一律按普通失败处理：结算半截正文、把错误码和原因显示给用户，不作废、不重试。

5. **失败和截断都要把原因说清楚**，不能再只显示「上游模型响应流异常中断」。两者都不能当成成功（因此也不执行工具，见规则 1）。

## 参考的 OSS 实现

| 项目 | 文件 | 做法 | PalBot 照抄什么 |
|---|---|---|---|
| Pi | `/Users/zzp/zzp/oss-ref/pi/packages/ai/src/api/openai-responses-shared.ts` | 第 717-724 行：`response.refusal.delta` 当作正文 delta 追加到同一个文本块。第 798-813 行：`completed` / `incomplete` 统一走 `finalizeResponse`；`error` 抛出 `Error Code ${code}: ${message}`；`response.failed` 取 `response.error.code/message`，没有 error 时取 `incomplete_details.reason`。第 814-816 行：没收到终止事件就抛错。 | refusal 当正文显示；三种终止事件分开处理并带上错误码；非 `completed` 不执行工具 |
| Pi | `/Users/zzp/zzp/oss-ref/pi/packages/agent/src/agent-loop.ts:254-265` | `stopReason` 为 `error` / `aborted` 时直接结束本回合，不执行任何工具 | 非 `completed` 不执行工具 |
| Codex | `/Users/zzp/zzp/oss-ref/codex/codex-rs/codex-api/src/sse/responses.rs` | 第 379-385 行：`error` 事件解析为 provider 错误；第 446-449 行：`response.failed` 解析失败；第 451-490 行：`response.incomplete` 读 `incomplete_details.reason`，`content_filter` 和 `interrupted` 分别特判，其他原因打包成 `ResponseIncomplete{reason, partial_output}` | 保留 `code` 和 `message`；`incomplete` 要带上 `reason`。PalBot 对所有 incomplete 都不执行工具，是本项目的规则 |
| openai-python（本机 `.venv`） | `ResponseOutputItemAddedEvent.item` **带 `type`**；`response_error_event.py`（`code`、`message`、`param`）；`response_failed_event.py`；`response_incomplete_event.py`；`IncompleteDetails.reason ∈ max_output_tokens / max_messages / content_filter / steered`；`response_refusal_delta_event.py` | 事件字段 | 在 `output_item.added` 时就能确定槽位类型；字段名以本机 SDK 为准 |

参考项目的 commit、具体源码证据、更多项目的对比及适用范围见[调研笔记](../research/responses-stream-termination.md)。

## 讲解（给实现者，也给后续写文档用）

**槽位。** 一次回复由若干 output item 组成，每个有 `output_index`（0、1、2…）。PalBot 为每个 index 开一个 `OutputSlot`。事件按 index 入槽。屏幕上逐步显示用的是 delta；成功落盘用的是 `output_item.done` 里的完整快照。加密推理 `encrypted_content` 只出现在推理条目的 `done` 里，不会随 delta 传来。

**修中断误落盘的核心：** 在 `output_item.added` 时就给槽位定好类型（官方事件的 `item.type` 此时已有），推理和正文分两个缓冲。这样中断时可以准确判断：正文缓冲可保留，推理缓冲整段丢弃。

例子 1：推理还在流时按了 Ctrl+C。

```
1 output_item.added   index=0 item.type=reasoning
2 reasoning_summary_text.delta index=0 "我在想"
3 reasoning_summary_text.delta index=0 "密码是"
   ← 中断
```

| | 现在落盘 | 修好后落盘 |
|---|---|---|
| 推理没 done | `{"role":"assistant","content":"我在想密码是","interrupted":true}` ❌ | 什么都不落 ✅ |

例子 2：推理已 done，正文说到一半时被打断。

```
added index=0 reasoning → output_item.done index=0 reasoning(encrypted_content=…)
added index=1 message → output_text.delta index=1 "答案是 4"
   ← 中断
```

修好后只落盘 `{"role":"assistant","content":"答案是 4","interrupted":true}`。推理即使已经 done 也丢掉：它的密文对应一条没说完的回复，回传可能触发 400（task-013 已约定）。发送前 `wire.to_wire` 会去掉 `interrupted`（`wire.py:16-18` 的 `LOCAL_KEYS`）。

**流如何结束（四种非用户中断的路径）：**

- `response.completed`：成功。立即停止读流，整轮落盘，然后才允许执行工具。
- `error` 或 `response.failed`：上游明确失败，带有 `code` / `message`（如速率限制）。结算半截正文，把原因显示给用户。
- `response.incomplete`：有输出但被截断，原因在 `incomplete_details.reason`（常见 `max_output_tokens`）。结算半截正文，提示原因（`max_output_tokens` 时显示「回复被截断（达到最大输出长度）」）。
- 连接断了，且没有任何终止事件：结算半截正文，并报错。

「结算半截」统一用同一个函数，规则见上文「已拍板的规则」第 2 条。

**术语：**

- **refusal**：模型以安全原因拒答时，内容块类型是 `refusal`，不是 `output_text`。
- **作废标记：** `wire.make_stale_marker()` 生成的 `{"type":"reasoning_stale"}`，表示「这之前的推理密文不要再发给模型」。只追加到会话，不修改旧行；`build_input` 组请求时跳过这些密文。内存和文件都要写下这条标记，否则重启还会把坏包再寄出去。

## 如何做（技术实现）

### 1. `stream.py`：在 item 开始时定类型，推理和正文分开缓冲

- `OutputSlot` 用 `reasoning_buffer: str` 暂存推理（**永远不落盘**）；`content_parts` 按顺序记录正文和拒答增量。
- 新增 `response.output_item.added` 分支：`slot.item_type = event.item.type`。
- 推理 delta 改写到 `slot.reasoning_buffer`；若此时 `slot.item_type is None`，设为 `"reasoning"`（兜底：测试桩或不规范的中转站可能不发 `added`）。
- 删掉 `partial_text` 这一套重复账本（`stream.py` 第 51、109、172、215、229、265-272 行附近），中断时只按槽位结算。如果删除后影响 TUI 的「活跃槽位」渲染（`active_render_slot`），只删落盘相关的部分，并在备注里说明。
- 新增 `response.refusal.delta`：按 `output_text.delta` 处理，记录到 `content_parts` 并调用 `on_delta`。`output_item.done` 的 message 分支拼文本时同时接受 `output_text` 和 `refusal`；用于显示的 refusal 文本前加「（模型拒绝回答）」，落盘的 item 保持原样（content 类型仍是 `refusal`）。
- `response.completed`：设置 `completed = True` 后，让调用方立即 `break`。可以让 `feed()` 返回「已终止」，也可以由调用方检查 `assembler.completed`。
- 新增终止事件，结果记在 assembler 上，不在 `feed()` 里抛异常，保持纯内存、纯数据：
  - `error` → `self.failure = StreamFailure(kind="error", code=event.code, message=event.message)`
  - `response.failed` → `StreamFailure(kind="failed", code=resp.error.code, message=resp.error.message)`；没有错误码时使用 `incomplete_details.reason`（如有）。
  - `response.incomplete` → `StreamFailure(kind="incomplete", code=resp.incomplete_details.reason, message="")`
- `settle_interrupt()` 改为：按 `output_index` 升序，`item_type == "message"` 且已 done → 保留原 item；`item_type in (None, "message")` 且 `content_parts` 非空 → 包成 interrupted 消息；其他类型（reasoning / function_call / 未知）→ 丢弃。不要把 `reasoning_buffer` 写入结算结果。

### 2. `agent.py`：统一终止处理

- 新增 `class StreamFailedError(StreamIncompleteError)`，带 `kind`、`code`、`message`。继承 `StreamIncompleteError`，让 TUI 和 CLI 原有的 `except StreamIncompleteError` 继续生效。
- 收流循环改为：`feed` 之后若 `assembler.completed` 或 `assembler.failure` 则立即 `break`。
- 若 `not assembler.completed`：先结算半截正文并落盘，再抛 `StreamFailedError`（有终止事件时带上 kind/code/message）或 `StreamIncompleteError`（没有任何终止事件时）。
- **不要**在 `assembler.failure.code == "invalid_encrypted_content"` 时写作废标记、重试。`create()` 抛 400 的现有重试逻辑保持不变（可抽成小函数，但行为不许扩大）。
- `agent.py` 里现有的 `print`（约 116、138、163 行）不在本卡范围，保持原样。

### 3. `tui.py`：错误提示与拒答历史恢复

- `except StreamIncompleteError as e` 显示失败原因。有 `kind` / `code` / `message` 时显示它们；`incomplete` 且原因是 `max_output_tokens` 时提示「回复被截断（达到最大输出长度）」。提示文本经 `rich.markup.escape`。
- 历史消息里的 `refusal` 内容按原顺序恢复显示，与实时显示一样加「（模型拒绝回答）」；保持保存的原始 item 不变。

### 4. 文档

本卡代码完成后，立刻把上述规则补进 `docs/` 里与流、中断、落盘相关的文档，使文档与代码一致。不要等后续卡片全部做完再写。

### 5. 完成后的审查补充（用户已同意修复真实缺口）

- 收流结束时即使 `close()` 抛出普通异常，也不能覆盖已发生的中断、流失败或成功结果；不增加重试。
- 按产生顺序记录未完成消息的正文和拒答类型。纯正文继续按原来的字符串结算；含拒答的半截消息保留类型，使 TUI 重启后仍能标识拒答。发送给模型前将这类半截消息转换为普通助手文本，避免将本地半截结构冒充完整 API 快照。
- `response.failed` 的 `error` 缺失时，若提供 `incomplete_details.reason` 则保留该原因；仍按原有失败处理，不重试、不执行工具。
- 源码依据和 SDK 输入格式的适用范围补充在 `docs/research/responses-stream-termination.md`。

## 要创建或修改的文件

- 修改：`src/palbot/stream.py`（槽位类型前置、双缓冲、终止事件、refusal、删除落盘用的 `partial_text`）
- 修改：`src/palbot/agent.py`（completed / failure 后 break、`StreamFailedError`、结算与报错；不改 `create()` 重试的语义）
- 修改：`src/palbot/tui.py`（错误提示文案、拒答历史恢复）
- 修改：`src/palbot/wire.py`（仅将含拒答的半截本地记录转为可回传的助手文本）
- 测试：`tests/test_stream.py`、`tests/test_stream_lifecycle.py`、`tests/test_agent.py`、`tests/test_tui.py`、`tests/test_wire.py`
- 文档：`docs/` 中与本卡行为相关的页面

## 验收标准

1. **推理进行中被打断**：事件 `added(reasoning) → reasoning delta ×2 → 中断`，断言落盘结果为空。这是新增测试，现有 `test_stream_lifecycle.py:78` 保留。
2. **推理完成、正文一半时被打断**：断言只落盘 1 条 `{"role":"assistant","content":"答案是 4","interrupted":True}`，不含 reasoning，也不含 function_call。
3. **推理 delta 不带 `output_index`、也没有 `added`（测试桩场景）时被打断**：同样不落盘思考内容。
4. **`error` 事件**：`code="rate_limit_exceeded"` 时抛出 `StreamFailedError`，`e.code == "rate_limit_exceeded"`，并且仍是 `StreamIncompleteError` 的实例；不执行工具；有半截正文则按规则落盘。
5. **`response.failed`** 的 `code` / `message` 被保留并显示；**`response.incomplete(max_output_tokens)`** 时不执行任何工具。造一个已经 done 的 function_call，断言 `run_tool` 没被调用、没有 `function_call_output` 落盘。
6. **`create()` 遇到 `invalid_encrypted_content`（400）**：保持现有行为，写 1 个作废标记并只重试一次；连续两次 `create()` 都是这个错误时，不再试第三次。
7. **流里出现 `error(code=invalid_encrypted_content)`**：按普通失败处理，**不**写作废标记、**不**重试，错误码要显示给调用方。这是对「不要做流内重试」的回归保护。
8. **refusal**：`refusal.delta "抱歉"` 触发 `on_delta("抱歉")`，显示侧出现「（模型拒绝回答）抱歉」；落盘 item 里 content 的类型仍是 `refusal`。重新打开 TUI 并恢复该历史时，仍显示相同的拒答内容和标识。
9. **`completed` 之后再抛 `APIError`**：回合按成功处理，所有 item 落盘，不调用 `settle_interrupt`，若有工具调用则允许执行。
10. `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 全部通过。
11. 相关 `docs/` 已按本卡规则更新。
12. **手动验证**（可与 task-032 一起做）：问一个需要较长思考的问题，在思考还在滚动时中断。会话文件里不应出现思考文字；接着问「你刚才说到哪了」，模型不会复述思考内容。纯 031 也可先用单元测试验收，手动测放到 032 的 Ctrl+C 真正生效之后。
13. **关闭流失败**：`close()` 抛异常时，原始的中断或流错误不被覆盖；已收到 completed 的回合仍按成功处理。
14. **半截拒答**：拒答增量后断流，历史重启后保留拒答标识；普通正文与拒答混合时保持收到的顺序，回传模型的文本不包含界面标识。
15. **失败原因兜底**：`response.failed` 无 error 但有 `incomplete_details.reason` 时，原因能传给调用方；无原因时仍按失败处理。

## 不要做的事

- 不在流里对 `invalid_encrypted_content`（或任何错误码）做作废旧包、自动重试。
- 不做 rate limit 等错误的自动退避重试。本卡涉及到重试的，只有已经存在的：`create()` 被 400 拒绝且错误码是 `invalid_encrypted_content` 时，只再试一次。
- 不做「边收边执行工具」，保持完流执行（决定 002 / task-013）。
- 不收集 `function_call_arguments.delta`。
- 不在 `stream.py` 里做 I/O 或打印，保持纯内存。
- 不处理音频格式问题，另开卡。
- 不在本卡实现协作式 Ctrl+C（那是 task-032），但本卡的结算函数必须能被 032 直接复用。
- 不在本卡做日志系统（另开卡，先调研再实现）。
- 不修改 CLI；当前入口为 TUI，未来聊天渠道另行讨论。

## 备注

- 用户授权对本卡审查中复现的三个缺口进行补齐。为保留半截拒答的本地类型且保持现有回传格式，本次增加修改 `src/palbot/wire.py` 和 `tests/test_wire.py`。
- 用户要求执行任务时主动审查任务卡与产品目标，因此同步在 `AGENTS.md` 的工作方式中记录这一要求。
- 用户另行要求后续优先复用带证据的 OSS 调研文档；因此同步修改 `AGENTS.md` 中的参考工作方式，并在本卡相关调研文档中补充可核对的源码版本与证据。
- 用户确认将 TUI 重启后的拒答历史恢复纳入本卡；CLI 不再作为目标入口，不在本卡修改。
- 流结算已通过假客户端自动测试；TUI 真正停止后台工作的手动验证留到 task-032。
- 删除 `partial_text` 时要注意，`tui.py` 并不直接读它（核实：tui 只用回调）。如果有测试依赖它，就改测试。
- `incomplete_details.reason` 的取值以本机 SDK 为准。中转站可能返回非标准值，非标准值一律原样显示。
- 本卡完成后不要把状态以外的文档工作留到「全部修复结束」；只更新与本卡行为相关的文档。
