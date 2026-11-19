# Pi agent harness 调研笔记（给 PalBot 的设计参考）

> 源码版本：`earendil-works/pi` main 分支，commit `d57c2d2`（2026-11-04 16:05 PST）。下文路径都相对仓库根目录，行号以这个 commit 为准。
> 标【未确认】的地方是我没在源码里直接核实的推断。

## 0. 先定义几个词

- **harness**：模型外面那一圈代码，包括 loop、工具、会话存储和上下文管理。
- **turn（一轮）**：调用一次模型，再执行它这次发出的所有工具调用。一次用户请求通常包含好几轮。
- **run（一次运行）**：从用户发消息到 agent 停下，等于 PalBot 现在一次 `run_agent()`。
- **steering（转向消息）**：agent 还在跑的时候用户插进来的话。它在**当前这轮工具执行完之后、下一次调模型之前**注入。
- **follow-up（后续消息）**：用户排队等着的话。agent **本来要停下时**才注入，然后继续跑。
- **abort（中止）**：用 `AbortController` 打断正在流式输出的模型调用和正在执行的工具。
- **compaction（压缩）**：上下文快满时，把旧消息总结成一段摘要来替代原文。
- **leaf（叶子指针）**：会话树里"当前所在位置"的节点 id。

## 1. Pi 是什么、整体分层

**为什么值得看**：Pi 是目前最小、最可读的生产级 coding agent。它的 loop、队列和会话树正好对应 PalBot 下一步要做的事。

仓库里的 `packages/` 现在比博客写的时候多：ai、agent、coding-agent、tui、mcp、codemode、durable、evals 等。核心是三层：

| 包 | 作用 | PalBot 对应 |
|---|---|---|
| `packages/ai`（pi-ai） | 统一多家模型的 API，提供流式事件 | 直接用 OpenAI SDK，不需要 |
| `packages/agent`（pi-agent-core） | agent loop、消息队列、中止。核心只有 `agent-loop.ts`（959 行）和 `agent.ts`（623 行） | `loop.py` |
| `packages/coding-agent` | 会话管理、压缩、工具、扩展、交互界面 | 将来的 session/tools |

注意：博客里说的"只有 4 个工具"现在已经不完全准确了。`core/tools/` 里还有 `ls/find/grep/powershell`，不过 read/write/edit/bash 仍然是主力。【未确认：默认启用哪几个】

## 2. agent loop 的真实执行顺序

主循环在 `packages/agent/src/agent-loop.ts` 的 `runLoop()`（第 172–330 行）。**结构是两层 while：**

- **外层**（188 行）：agent 本来要停时，检查 follow-up 消息；有的话就继续。
- **内层**（192 行）：条件是"还有工具调用"或"还有待注入的 steering 消息"。

每一轮内层的顺序：

1. 如果不是第一轮，先调用 `prepareNextTurn`。压缩就挂在这里，可能耗时较长，所以之后会**再拉一次 steering**（194–217 行）。
2. 把待注入的消息（steering 或 follow-up）push 进上下文（220–226 行）。
3. 调用 `prepareRequest` 钩子（228–248 行）。
4. 用 `streamAssistantResponse()` 流式调模型（251 行，实现在 390–479 行）。流式过程中，部分消息会先放进上下文，再不断被替换。
5. 如果 `stopReason` 是 `error` 或 `aborted`，**直接结束整个 run**（254–265 行）。
6. 取出 toolCall。如果 `stopReason === "length"`（输出被截断），**整批工具调用都不执行**，每个都回一个错误，让模型重发（277–279 行、488–513 行）。这个细节很值得抄。
7. 执行工具：默认并行；如果有工具标了 `sequential`，就改成顺序执行（518–533 行）。每个工具调用都经过 4 步：参数准备 → schema 校验 → `beforeToolCall`（可以拦截）→ 执行 → `afterToolCall`（可以改写结果）（718–920 行）。找不到工具或工具抛异常，都**转成错误结果交给模型**，loop 不会崩。
8. 调用 `finishTurn` 钩子，钩子可以返回 `end` 来强制结束（295–301 行）。
9. **拉取 steering 队列**（304 行），回到第 1 步。
10. 内层结束后**拉取 follow-up 队列**（311–317 行）。有消息就 `continue` 外层，没有就 break，发出 `agent_end` 事件。

```mermaid
flowchart TD
  A[用户 prompt] --> S0[拉 steering<br/>用户等待时打的字]
  S0 --> P[prepareNextTurn<br/>可在这里压缩]
  P --> Q[注入 pending 消息<br/>steering 或 follow-up]
  Q --> M[流式调模型]
  M -->|aborted 或 error| END[agent_end]
  M --> L{stopReason 是 length?}
  L -->|是| FE[所有工具调用回错误]
  L -->|否| T[执行工具<br/>before → 执行 → after]
  FE --> FT[finishTurn]
  T --> FT
  FT -->|end| END
  FT --> ST[拉 steering 队列]
  ST -->|有工具调用或有 steering| P
  ST -->|都没有| FU[拉 follow-up 队列]
  FU -->|有| Q
  FU -->|没有| END
  AB((abort 信号)) -. 打断模型流 .-> M
  AB -. 杀掉进程树 .-> T
```

**Python 伪代码对照**（按 PalBot 现在的 Responses API 写法）：

```python
def run(history, prompt, steer_q, follow_q, cancel):
    pending = [prompt] + steer_q.drain()
    while True:                                   # 外层：follow-up
        more_calls = True
        while more_calls or pending:              # 内层：工具和 steering
            history += pending; pending = []
            resp = client.responses.create(..., input=history)   # 可被 cancel 打断
            if cancel.is_set():
                return "aborted"
            history += [i.model_dump(exclude_none=True) for i in resp.output]
            calls = [i for i in resp.output if i.type == "function_call"]
            truncated = resp.status == "incomplete"               # 对应 Pi 的 "length"
            for c in calls:
                out = "未执行：输出被截断，请重发" if truncated else safe_run_tool(c, cancel)
                history.append({"type": "function_call_output", "call_id": c.call_id, "output": out})
            more_calls = bool(calls)
            pending = steer_q.drain()
        pending = follow_q.drain()
        if not pending:
            return resp.output_text
```

## 3. 消息队列：steering vs follow-up，以及中止

**为什么分两种**：用户打断时有两种意图。一种是"你方向错了，马上改"（steering）；另一种是"做完这个再做那个"（follow-up）。前者要尽早插进来，后者不能打扰当前任务。

**实现**（`packages/agent/src/agent.ts`）：

- `PendingMessageQueue`（149–180 行）只是一个数组加一个 mode。
  - `one-at-a-time`（默认）：每次只取 1 条。
  - `all`：一次全取。
  - 默认一次取一条，是为了让模型每次只处理一条新指令。【未确认：这是作者的设计意图，源码里没有注释说明】
- `steer()` 和 `followUp()` 只是 enqueue（308–315 行）。loop 通过 `getSteeringMessages` 和 `getFollowUpMessages` 回调来 drain（506–513 行）。**loop 本身不持有队列**，只在固定检查点去拉。
- 交互界面里，直接按 Enter 等于 steer，Alt+Enter 等于 follow-up（`packages/coding-agent/src/modes/interactive/interactive-mode.ts` 3459–3464、4621 行附近）。
- 如果 agent 正在运行时又调 `prompt()`，会直接报错，提示改用 `steer()` 或 `followUp()`（agent.ts 385 行）。

**中止**：

- 每次 run 都新建一个 `AbortController`（agent.ts 522 行），`abort()` 只调一次 `controller.abort()`（350 行）。
- 这个 signal 一路传下去：模型流（agent-loop.ts 412 行附近）、`beforeToolCall` 前后的检查（748、767 行）、`tool.execute(..., signal)`。bash 收到 abort 后会杀掉整个进程树（`core/tools/bash.ts` 146、163 行，用 `detached` 进程组）。
- run 抛异常时，`handleRunFailure` 会发出一条内容为空的 assistant 消息；若取消信号已触发，其 `stopReason` 为 `aborted`，否则为 `error`（`agent.ts:533-536,542-557`）。
- `reset()` 时会清空两个队列（`agent.ts:363-376`），不能据此说每次 run 结束或 abort 都清空。在交互界面，流式运行时按 Escape 会先把排队消息恢复到输入框，再请求 abort（`interactive-mode.ts:3153-3155,4834-4850,4872-4890`）。核对版本：`d57c2d21916eaad1158031526ac6ec860eae5f14`；详见 [中断调研](oss-stop-and-background-work.md)。

## 4. 会话树、分支与持久化格式

**为什么用树**：用户想回到第 5 条消息重新问一遍，但又不想丢掉原来的分支。用树就不需要复制文件。

`packages/coding-agent/src/core/session-manager.ts`：

- **格式是 JSONL**，一行一个 entry。
  - 第一行是 header：`{type:"session", version:3, id, timestamp, cwd}`（41–50 行）。
  - 之后每个 entry 都有 `id`、`parentId`、`timestamp`、`type`（57–62 行）。
  - entry 类型包括 `message`、`model_change`、`compaction`、`branch_summary`、`label`、`custom` 等。
- **只追加，不修改**：`_appendEntry` 把新 entry 作为当前 leaf 的子节点，然后移动 leaf（1192–1208 行）。如果写盘失败，会回滚内存里的状态，避免出现"父节点丢失"。
- **延迟落盘**：没有真正对话之前不创建文件。第一次落盘时用 `wx` 一次写入全部 entry，之后用 `appendFileSync` 追加（1173–1190 行）。
- **分支**只有一行代码：`this.leafId = branchFromId`（1590–1595 行）。下一次 append 自然就成了新分支。
- **构建上下文**：从 leaf 沿 parentId 一路走到根，再反转得到路径（392–412 行）。遇到 compaction 的处理见下一节。
- 文件有版本迁移：v1 → v2 加上树结构，v2 → v3（286–344 行）。

## 5. 压缩（compaction）

**触发条件**（`core/compaction/compaction.ts`）：

- `shouldCompact`：`contextTokens > contextWindow - reserveTokens`（267–269 行）。
- 默认值：`reserveTokens = 16384`，`keepRecentTokens = 20000`（126–130 行）。
- token 数优先取上一条正常 assistant 消息的 usage（被中止或出错的不算，140–165 行），否则按 `字符数 / 4` 估算（298 行起，偏保守）。
- 有三种触发原因：`manual`、`threshold`、`overflow`（`core/agent-session.ts` 223 行）。`overflow` 指模型报了上下文溢出错误，之后会恢复并重试，只试一次（`_overflowRecoveryAttempted`，423 行，3125 行附近）。
- 时机是**下一次调模型之前**（`_compactBeforeNextAssistantResponse`，agent-session.ts 796 行），通过 loop 的 `prepareNextTurn` 钩子接入。

**做法**：

1. `findCutPoint`（446 行起）从最新的消息往回累加 token，直到达到 `keepRecentTokens`，然后在最近的合法切点切开。**只能切在 user 或 assistant 消息上，不能切在 tool result 上**，避免 call 和 output 被拆开。
2. 切点之前的消息交给模型，按固定模板总结（507–538 行）：Goal / Constraints & Preferences / Progress(Done, In Progress, Blocked) / Key Decisions / Next Steps / Critical Context，并要求"保留精确的文件路径、函数名和报错信息"。再次压缩时用 UPDATE 模板，在旧摘要基础上增量更新（540 行起）。
3. 追加一个 `compaction` entry：`{summary, firstKeptEntryId, tokensBefore}`（91–104 行）。**原始消息不删。**
4. 构建上下文时只用最新的 compaction：先放摘要，再放从 `firstKeptEntryId` 开始保留的消息，最后放 compaction 之后的消息（`buildContextEntries`，session-manager.ts 470–512 行）。

## 6. 工具设计

**edit**（`core/tools/edit.ts` 和 `edit-diff.ts`）：

- 参数是 `{path, edits: [{oldText, newText}]}`，一次可以做多处不重叠的替换（edit.ts 20–46 行）。
- 每个 `oldText` 都**对照原文件**匹配，不是在前一处替换的结果上继续匹配。要求原文里**唯一出现**，且多处之间不重叠。
- 匹配顺序：先精确匹配；失败了再做**模糊匹配**（`normalizeForFuzzyMatch`，edit-diff.ts 34 行起）。模糊匹配会做 NFKC 规范化、去掉行尾空格、把智能引号和各种 Unicode 破折号、空格统一成 ASCII（`fuzzyFindText` 在 207 行）。
- 先把 CRLF 统一成 LF 再匹配，写回时恢复原来的换行符（11–24 行）。
- 报错信息直接教模型怎么改。例如出现多次时报 "Found N occurrences ... Please provide more context to make it unique"（264–271 行）。另外还有找不到、oldText 为空这两类错误。

**bash**（`core/tools/bash.ts` 和 `truncate.ts`）：

- 输出**只保留尾部**，最多 2000 行或 50KB，哪个先到算哪个（truncate.ts 11–12 行，`truncateTail` 在 168 行）。保留尾部是因为报错通常在最后。
- 截断时把完整输出写到临时文件，并在结果末尾附一行提示，例如 `[Showing lines X-Y of N. Full output: /tmp/...]`（bash.ts 366–384 行）。这样模型需要时可以自己去 read。
- timeout 可选，单位是秒，**默认不设超时**（41 行）。超时或中止时杀掉整个进程树。
- 非 0 退出码作为错误结果返回给模型，不抛异常。

## 7. 对 PalBot 的建议

按优先级从高到低排列。每一条都写了"什么时候做"，没到那个时候就不做。

**P1 工具结果截断加落盘（现在就值得做，约 8 行）**
为什么：一次 `bash` 的大输出就能把上下文撑爆。
```python
MAX_LINES, MAX_BYTES = 2000, 50_000
def clip(out: str) -> str:
    lines = out.splitlines()
    if len(lines) <= MAX_LINES and len(out.encode()) <= MAX_BYTES:
        return out
    path = tempfile.mktemp(suffix=".log"); Path(path).write_text(out)
    tail = "\n".join(lines[-MAX_LINES:])[-MAX_BYTES:]
    return f"{tail}\n\n[只显示最后部分，共 {len(lines)} 行。完整输出：{path}]"
```

**P2 工具异常一律转成 output（现在就做，约 4 行）**
工具找不到、JSON 参数解析失败、工具抛异常，都写进 `function_call_output` 交给模型，loop 不崩。同时，`resp.status == "incomplete"` 时这批 call 全部不执行，回一句"输出被截断，请重发"。

**P3 edit 工具用精确唯一替换（加 edit 工具时做，约 10 行）**
```python
def edit(path, old, new):
    s = Path(path).read_text()
    n = s.count(old)
    if n == 0:
        return "错误：没找到 old_text，请先 read 文件再复制原文"
    if n > 1:
        return f"错误：出现了 {n} 次，请多带几行上下文让它唯一"
    Path(path).write_text(s.replace(old, new, 1))
    return "ok"
```
先只做单处替换。等模型真的经常一次要改多处时，再改成 `edits[]`。等真的遇到智能引号或行尾空格导致匹配失败时，再加模糊匹配。

**P4 中止（等做了流式输出或长工具时做，约 6 行）**
用一个 `threading.Event` 当 `cancel`，Ctrl+C 时 set。在 loop 每次调模型前后、每个工具执行前检查它。bash 用 `subprocess.Popen(..., start_new_session=True)`，中止时 `os.killpg` 杀掉整个进程组。被中止时往 history 补一条说明，避免留下孤立的 function_call。Responses API 要求每个 function_call 都有对应的 output【未确认：store=False 时是否严格校验】。所以每个未执行的 call 都应该补一条"已中止"的 output。

**P5 steering 和 follow-up 两个队列（等 PalBot 有了"运行中还能输入"的界面，比如 Telegram 或者后台线程，再做，约 6 行）**
两个 `queue.SimpleQueue` 就够了。按上面的伪代码，在"工具执行完"这个点 drain steering，在"本来要停"这个点 drain follow-up。先只做 one-at-a-time 模式。现在 REPL 是同步阻塞的，做了也用不上。

**P6 JSONL 会话持久化（想要"重启后接着聊"时做，约 10 行）**
先做 Pi 的子集：一行一个 history item，只追加不修改，启动时读回来。**先不做 id/parentId 树。** 等真的需要"回到第 N 条重新问"时，再给每行加上 `id` 和 `parent_id`，再加一个 `leaf` 变量。到那时分支就是 `leaf = some_id`，跟 Pi 一样只要一行。

**P7 压缩（等对话真的接近上下文上限时做）**
直接用 `resp.usage.input_tokens` 判断，超过 `窗口 - 16k` 就触发。从后往前保留约 20k token，切点不能落在 `function_call_output` 上。前面的部分用 Pi 的六段模板做总结，替换成一条摘要消息。注意 `reasoning` item 里的 encrypted_content 被总结掉之后就丢了，这没有问题。

**P8 before/after 工具钩子（等需要"危险命令先确认"时做）**
一个 `before_tool(name, args) -> str | None` 函数就够了，返回字符串表示拦截，把这个字符串当作 output。不需要做插件系统。

### 不建议照搬的部分

- **pi-ai 统一多家模型的层**：PalBot 只用 OpenAI SDK，不需要。
- **EventStream 和十几种细粒度事件**（message_start/update/end、tool_execution_update……）：这是给 TUI 实时渲染用的。PalBot 用 print 就够了，等有 UI 再说。
- **`declareToolChanges`**（工具集动态增减，写进 system 消息）、`prepareRequest`/`prepareNextTurn` 运行时切换模型或思考等级、并行和顺序两种工具执行模式、codemode、durable、虚拟模型：都是过度设计，PalBot 现在用不上。
- **会话版本迁移、label/custom/context_edit 等 entry 类型、branch_summary**：等真的有了分支再考虑。
- **TypeScript 特有的写法**：TypeBox schema、`AbortSignal` 层层传递、`void promise.then` 这类异步写法。Python 里一个 Event 加一个同步 loop 就能表达同样的语义。


## 2026-11-19：固定轮数与退出条件复核（task-068）

范围：仅核对循环退出条件，为用户 t1072「默认取消固定 50 轮」提供依据，不重新开展后台架构大调研；相关项目完整筛查仍复用 [综合调研](task-067-foreground-secretary-and-workers.md) 和 [控制流程账本](task-067-oss-control-flows.md)。静态阅读，未运行上游或 PalBot。

| 来源与版本 | 本轮核实的事实 | 对 PalBot 的取舍 |
| --- | --- | --- |
| Pi `d57c2d21916eaad1158031526ac6ec860eae5f14` | `packages/agent/src/agent-loop.ts:172–192` 的 `runLoop` 外层 `while (true)`，内层按工具/待注入消息继续；`:254–264` 在 error/aborted 返回；`:295–326` 支持显式 end，没有后续请求才退出。此函数不以固定次数作为通用终止条件。 | 借鉴按实际结束条件而不是固定 50 轮退出；不搬回合插件、follow-up 或压缩机制。 |
| nanobot `955b1edd9938fea1480e331178bbdce7301b75e2` | `nanobot/agent/runner.py:434–441` 的条件含 `iteration + 1 < spec.max_iterations`，也允许 follow-up/continuation 延长；`:837–862` 单独处理上限终结。 | 开源并非都无限轮。保留硬上限是另一种明确取舍，不以「最佳实践」抵消本用户选择，也不抄其额外终结请求。 |
| Hermes `1fcc57e6`（复用既有证据，未重读实现） | [控制流程账本](task-067-oss-control-flows.md) 已保存 上游行 594–600 的配置上限权威性原始输出（具体文件见该账本对应块）。 | 不照搬其配置强制上限，不把模型自由改限额作为新需求。 |

可复核核心片段：

```typescript
// Pi agent-loop.ts:188–192（省略无关行）
while (true) {
    let hasMoreToolCalls = true;
    while (hasMoreToolCalls || pendingMessages.length > 0) {
```

PalBot 当前 `src/palbot/agent.py:60,440,616–619` 写死 `MAX_ROUNDS = 50` 并在达到后显示提示。一次循环允许一批工具，不等于一个工具计一次；当前 `tests/test_agent.py:340–370` 通过把常量改成 1 验证旧行为。新验收应改为有限脚本的假模型：完成至少 55 个工具回合后正常最终答复；另在超过 50 轮后发取消，仍不再开始下一请求/工具。保存调用配对、错误传播和日志，不改用户会话格式。

结论是产品取舍而非安全保证：默认取消硬上限，首卡不新增配置或预算框架。以后若需可选上限必须默认 `None`、用户主动设定。现有有限错误重试、取消与权限规则保持；没有实现压缩，也不承诺无限上下文或自动恢复。决定见 [028](../decisions/028-默认不限制模型工具循环轮数.md)。
