---
id: task-032
title: 协作式中断：Ctrl+C 真正停住回合（取消令牌与界面解耦）
status: done
depends_on: [task-031]
created: 2026-11-10
---

开始前先读 AGENTS.md 和 STATE.md。

> 优先级：**P0**（上次审查 S1，默认 TUI 入口的严重 bug，与模式无关，Turbo 下同样会出问题）。依赖 task-031 的结算函数。
> 本卡已讨论，用户于 2026-11-10 授权实施。不要自行扩大范围。

## 为什么做

现在在 TUI 里按 Ctrl+C，**界面说停了，后台其实没停**：

- `src/palbot/tui.py:1196-1203` `action_interrupt_or_quit()`：忙的时候只做了 `self.is_busy = False`，然后挂一张「回合已被用户强制中断」的提示卡。
- 后台 worker `run_agent_turn_worker()`（`tui.py:1008-1073`，`@work(thread=True)`）里的 `agent_loop` 不知道这件事，继续收流、继续执行工具（比如 `run_shell` 最多跑 30 秒，`tools.py:24`）。
- 这时用户再输入一句：`handle_input_submitted` 在 `tui.py:971` 看到 `is_busy == False`，于是走第 996-1006 行，**再起一个 worker**。两个 `agent_loop` 同时 `append` 同一个 `self.history`，并写同一个 `~/.palbot/main.jsonl`。会话顺序会被打乱，工具调用和工具结果可能配不上对，之后的请求可能直接 400。
- 第一个 worker 跑完后，`finally` 里再次设置 `is_busy = False`（`tui.py:1072`），并调用 `_on_turn_completed`（第 1151-1178 行）。如果队列里有插话，这里还会**再起第三个 worker**。
- 审批弹窗等待时，worker 卡在 `event.wait()` 上（`tui.py:614`），没有超时，也收不到取消信号。
- TUI 忙碌时输入 `/exit`，会立刻 `self.exit()`（`tui.py:842-844`），后台线程还在写盘。task-012 约定的是「忙的时候 `/exit`：本回合结束后退出」（`docs/tasks/task-012.md:28`）。
- 现有测试 `tests/test_tui.py:157` `test_tui_app_ctrl_c_interrupt_handling` 只断言了提示卡和 `is_busy`。

CLI 走的是主线程 `KeyboardInterrupt`（task-012），这条路是好的，但它依赖「agent 在主线程」。TUI 的 agent 在后台线程，Python 不会把 Ctrl+C 送到后台线程，所以必须**显式传一个取消信号**进去。

## 参考的 OSS 实现

| 项目 | 文件:行 | 做法 |
|---|---|---|
| Pi | `/Users/zzp/zzp/oss-ref/pi/packages/agent/src/agent.ts:185`（`abortController: AbortController`）；`/Users/zzp/zzp/oss-ref/pi/packages/agent/src/agent-loop.ts:254-265`（流返回 `stopReason === "aborted"` 时结束本回合，不执行工具）、`:585-587`、`:623-635`、`:748-751`、`:767-770`（每个工具开始前、结束后检查 `signal?.aborted`；还没开始的工具补 `createErrorToolResult("Operation aborted")`） | **取消令牌由界面创建、传进 loop**；loop 在「流事件之间」「工具之间」检查；没开始的工具补错误结果，保证每个调用都有配对结果 |
| Hermes | `/Users/zzp/zzp/oss-ref/hermes-agent/agent/chat_completion_helpers.py:3977-3990` `interruptible_streaming_api_call`（发请求前先查 `agent._interrupt_requested`）；`:1046-1056`（跨线程中断时**只关闭 stream 或 socket，不关闭 client**，避免文件描述符复用竞态；注释写明「Stream handles are safe to close from any thread」）；`:3762-3775`（只能 `shutdown`，不能 `close` 别的线程正在用的 socket）；`/Users/zzp/zzp/oss-ref/hermes-agent/agent/interrupt_control.py:163-200`（`interrupt()` 只设标志，由 loop 自己收尾） | **中断等于设标志加关闭当前流**，真正的收尾由 worker 线程自己做 |
| Hermes | `/Users/zzp/zzp/oss-ref/hermes-agent/tools/environments/local.py:1152`（`start_new_session=True`）、`:995-1012`（中断时 `os.killpg(pgid, SIGTERM)`，再 `SIGKILL`）；`/Users/zzp/zzp/oss-ref/hermes-agent/tools/approval_gateway_wait.py:48-51`（审批等待的返回值是 `"set"`、`"interrupted"`、`"timeout"` 三选一，按约 1 秒轮询） | 正在跑的 shell 按**进程组**杀掉；**审批等待也能被中断** |
| nanobot | `/Users/zzp/zzp/oss-ref/nanobot/nanobot/agent/tools/shell.py:618`（`start_new_session=True`）、`:741`（`os.killpg(process.pid, SIGKILL)`） | 同上，杀进程组 |

## 讲解

**先回答用户的问题：** 是的。现在按了 Ctrl+C，内层 loop 还在跑。它会继续收流、继续执行工具，直到自己结束。界面只是把「忙」这个灯关了，所以你一输入就会开出第二个回合，两个回合同时往一份聊天记录里写。

**为什么要「协作式」中断。** Python 没办法从外面安全地「杀掉」一个线程。能做的是：

1. 界面设一个「请停下」的标志，也就是取消令牌（cancel token），本质是一个 `threading.Event`；
2. 请求中止正在读的网络流，尽可能唤醒阻塞在「读下一块数据」的 worker；具体能力和例外见备注；
3. worker 在几个**检查点**看到标志后，按约定收尾（保存半截正文、给工具补「被中断」的结果），然后**自己退出**；
4. 只有 worker 真正退出以后，界面才回到「空闲」，才允许开新回合。

**为什么令牌放在 agent 侧、界面只负责「按按钮」。** 以后 PalBot 会有更好的 TUI，还会接 Telegram、微信、QQ。不同界面「按停止」的方式不一样：Ctrl+C、`/stop` 消息、按钮回调都有可能。但「怎么停」应该只写一次：

```mermaid
flowchart LR
  A[TUI Ctrl+C] --> T((TurnControl.cancel))
  B[Telegram /stop] --> T
  C[微信 撤回/停止] --> T
  T --> L[agent_loop 检查点]
  L --> S[统一收尾：半截正文、工具补结果]
```

`agent_loop` 只认识 `TurnControl` 这个对象，不认识 Textual，也不认识 Telegram。Pi 的 `AbortSignal` 是同样的思路，`agent-loop.ts` 里没有任何 UI 代码。

**检查点在哪，按时间线举例。** 下表是用户在不同时刻按 Ctrl+C 时，会话文件里最后多出来的内容：

| 按下时机 | worker 怎么醒 | 落盘 |
|---|---|---|
| 正在等模型第一个字 | 已取得流时请求中止网络读取；未取得流时等待请求返回 | 什么也不加（只有用户那条） |
| 正文说到「答案是 4」 | 同上 | `{"role":"assistant","content":"答案是 4","interrupted":true}`（task-031 的结算函数） |
| 3 个工具中，第 1 个 `sleep 20` 跑了 2.3 秒 | 杀掉进程组，`run_shell` 返回 | 第 1 个：`用户中断了工具执行，已运行 2.3 秒，可能只执行了一部分`；第 2、3 个：`用户中断，该工具未执行` |
| 审批弹窗还开着 | 弹窗被关闭，等待返回 `interrupted` | 当前工具：`用户中断，该工具未执行`（没开始执行）；后面的工具同样处理 |
| 工具都跑完了，正准备发下一次请求 | 发请求前先查令牌 | 工具结果照常保留；不再发请求 |

最后一句工具文案沿用 `agent.py:42-47` 的 `interrupted_output()`，与 task-010 一致。

**阶段分界，不必再去磁盘上搜查。** PalBot 不会边收流边把 `function_call` 写入会话文件。只有收到 `response.completed` 之后，才把这一轮 `done_items`（包括全部 `function_call`）一次性写入 `history` 和 `~/.palbot/main.jsonl`，然后再执行工具。因此：

- 收流过程中按停止：走 `settle_interrupt()`，正文保留（半截带 `interrupted`），推理丢掉，`function_call` 不落盘、不执行。
- 已经 `completed` 并完成整轮落盘、但工具还没开始：磁盘上已有 `function_call`，必须给每一个补一条 `function_call_output`（「用户中断，该工具未执行」），否则下次请求会变成有调用没有结果。
- 正在执行第 i 个工具：第 i 个补「用户中断了工具执行，已运行 X.X 秒，可能只执行了一部分」；后面没开始的补「用户中断，该工具未执行」。`run_shell` 必须杀掉进程组；`read_file` / `write_file` / `edit_file` 主要靠执行前检查标志。
- 审批弹窗开着：工具尚未真正执行，按「未执行」处理。
- 一批工具都跑完、正要发下一轮请求：不再调用 `create()`，已落盘的调用和结果都保留。
- 还在 `create()` 建立连接、stream 还没拿到：关不了流，接受这段延迟，状态栏显示「正在停止…」。


**状态机（界面侧）：**

```mermaid
stateDiagram-v2
    [*] --> 空闲
    空闲 --> 运行中: 回车，开始新回合
    运行中 --> 停止中: Ctrl+C，调用 control.cancel()
    停止中 --> 空闲: worker 真正退出
    运行中 --> 空闲: 回合正常结束
    停止中 --> 停止中: 再按 Ctrl+C 或输入，提示「正在停止」
    空闲 --> [*]: Ctrl+C / 退出命令
```

关键点：**「停止中」不是「空闲」**。这段时间内输入的话照常进插话队列。task-012 约定，被中断的回合留在队列里的话，会作为下一条输入发出。

**术语：**
- **进程组（process group）**：`sh -c "a | b"` 会启动好几个子进程。`start_new_session=True` 让它们同属一个组，`killpg` 能一次把整组杀掉，不会留下孤儿进程。
- **检查点**：loop 中主动查看 `control.cancelled` 的位置。

## 如何做（技术实现）

### 1. 新增 `src/palbot/turn_control.py`（约 40 行，单一职责）

```python
class TurnInterrupted(Exception):
    """协作式中断：由 agent_loop 在检查点抛出，调用方据此收尾。"""

class TurnControl:
    """一次回合的取消令牌。界面线程调用 cancel()，worker 线程查询 cancelled。"""
    def __init__(self) -> None: ...          # 内部：threading.Event + 一把锁 + 当前 stream
    def cancel(self) -> None: ...            # 设标志；尝试唤醒当前流的读取
    @property
    def cancelled(self) -> bool: ...
    def bind_stream(self, stream) / unbind_stream(): ...
    def wait(self, event: threading.Event, poll: float = 0.2) -> bool: ...  # 审批等待用；被取消时返回 False
```

不用模块级全局变量（AGENTS.md §4）。每个回合 new 一个 `TurnControl`，由界面持有，作为参数传给 `agent_loop`。

### 2. `agent.py`：增加 `control: TurnControl | None = None` 参数
- `create()` 之前：`if control and control.cancelled: raise TurnInterrupted`。
- `create()` 返回后立即 `control.bind_stream(stream)`；如果此时已被取消，立即请求中止流。
- 收流循环：每个事件后检查 `control.cancelled`；遇到异常时，如果 `control.cancelled` 为真，就按中断处理（`assembler` 结算 + `raise TurnInterrupted`），而不是按 `APIError` 处理。
- 工具循环（第 187-224 行）：每个工具开始前检查令牌；工具返回后再检查一次。被中断时，按现有 `KeyboardInterrupt` 分支的补结果逻辑执行，可抽成函数 `_fill_interrupted_outputs(calls, idx, started, elapsed)`，两条路共用。
- 保留 `except KeyboardInterrupt` 分支，CLI 继续用。两条路调用同一个收尾函数，避免出现两套语义。

### 3. `tools.py`：`run_shell` 能被杀
- `subprocess.run` 改为 `subprocess.Popen(..., start_new_session=True)`，再用 `communicate(timeout=0.2)` 循环轮询：超时继续等，直到总时长达到 `SHELL_TIMEOUT`；`control.cancelled` 时调用 `os.killpg(proc.pid, SIGTERM)`，0.5 秒后补 `SIGKILL`（参考 Hermes `local.py:995-1012`）。
- 令牌怎么传给工具：`run_tool(item, control)`，handler 签名不变，只有 `run_shell` 需要它。最直白的写法是 `TOOL_HANDLERS` 里的 `run_shell` 接受可选关键字参数 `control=None`。**不新增**模块级全局变量。
- 被杀时抛 `TurnInterrupted`，让 `agent_loop` 记录「已运行 X 秒」。
- 2026-11-11 用户授权的复现缺口补修：子进程自行 `setsid()`、仍占用输出管道时，`_stop_shell` 的两次 `killpg` 同时忽略 `ProcessLookupError` 和 `PermissionError`；强制终止后的最后一次 `communicate` 使用 0.5 秒超时，超时后关闭本进程持有的 stdout/stderr 管道并 `wait()` 回收原 shell。保留原进程组边界，不追杀脱离会话的进程；超时和取消共用该清理路径。

### 4. 审批等待可被中断
- `tui.py:601-614` `_request_tool_approval`：`event.wait()` 改为 `control.wait(event)`。被取消时，在 UI 线程 `pop_screen()` 关掉弹窗，然后 `raise TurnInterrupted`。审批回调签名要能拿到当前回合的 `control`：由 App 在开回合时保存 `self._turn_control`，`_request_tool_approval` 读取它。这是 UI 侧的私有状态，不是全局变量。
- `ApprovalModal`（`tui.py:507`）增加 `Binding("ctrl+c", "interrupt_turn")` → `self.app.action_interrupt_or_quit()`。Textual 的 ModalScreen 有自己的绑定，App 级的 ctrl+c 是否还能触发需要实测；不能触发就靠这条绑定兜底。

### 5. `tui.py`：界面状态
- `self._turn_control: TurnControl | None` 和 `self._turn_state: Literal["idle","running","stopping"]` 替代单个 `is_busy` 布尔值。`is_busy` 保留成只读 property（`state != "idle"`），兼容现有测试和代码。
- `action_interrupt_or_quit`：`running` → `control.cancel()`，状态变为 `stopping`，状态栏显示「正在停止…」；`stopping` → 只提示；`idle` → `exit()`，保持现状。
- worker 的 `finally`：通过 `call_from_thread` 在 UI 线程把状态设回 `idle` 并调用 `_on_turn_completed`。**只有这里**能把状态设回 `idle`。
- `except TurnInterrupted`：挂提示卡「已中断本回合」；排队插话保留，下一回合发出（task-012 第 6 条）。
- `/exit`、`/quit` 在忙碌时：设 `self._exit_after_turn = True`，提示「本回合结束后退出」（按 task-012:28 的约定）；`_on_turn_completed` 看到该标志就 `exit()`。`Ctrl+Q` 在忙碌时先 `cancel()`，等待 worker 退出；约 3 秒后仍未结束则先恢复 TUI，再强制退出进程。
- `SystemNoticeCard`（`tui.py:486-492`）的 `notice` 加 `rich.markup.escape`。异常文本里可能有 `[...]`，现在会被吞字，甚至抛 `MarkupError`（审查 S5 的一部分）。

### 6. CLI
- **暂不处理**：CLI 审批 `input()`（`cli.py:64`）和后台读线程 `sys.stdin.readline()`（`input.py:112`）抢 stdin 的问题（审查 S8），以及在 `suppress_echo()` 里审批的问题（`cli.py:271`）。用户只用 TUI，本卡只保证 CLI 现有的 `KeyboardInterrupt` 路径不回归。

## 要创建或修改的文件

- 创建：`src/palbot/turn_control.py`
- 修改：`src/palbot/agent.py`（`control` 参数、检查点、共用补结果函数）
- 修改：`src/palbot/tools.py`（`run_shell` 改 Popen + 进程组 + 可取消）
- 修改：`src/palbot/tui.py`（三态状态、worker 收尾、审批可中断、`/exit` 语义、`SystemNoticeCard` 转义）
- 测试：创建 `tests/test_turn_control.py`；修改 `tests/test_agent.py`、`tests/test_tui.py`、`tests/test_tui_approval.py`、`tests/test_tools.py`
- 创建：`docs/decisions/005-当前回合的协作式中断.md`（按项目规范记录本卡讨论后采纳的技术决定）

## 验收标准

1. **不会并发**：在假客户端的流中间按 Ctrl+C，状态立即变为 `stopping`；此时提交新输入，新输入进入插话队列，**不会**启动第二个 worker（断言 worker 启动次数为 1）。worker 退出后状态为 `idle`，排队的那句作为下一回合发出。
2. **收流中断**：假流在第 2 个 delta 后阻塞（用 `threading.Event` 模拟），`cancel()` 后 1 秒内 worker 退出；会话文件里只有 user 和一条 interrupted 半截正文。
3. **工具中断**：3 个 `run_shell("sleep 5")` 调用，第 1 个跑 1 秒时 `cancel()`。断言第 1 个结果以「用户中断了工具执行，已运行 1.」开头，第 2、3 个是「用户中断，该工具未执行」；`ps` 中不再有该 `sleep` 进程（进程组被杀）。
4. **审批中断**：manual 模式下，审批弹窗打开时按 Ctrl+C，弹窗关闭，worker 退出，该工具结果为「用户中断，该工具未执行」。
5. **发请求前中断**：工具都执行完、发下一次请求之前 `cancel()`，`create` 不再被调用。
6. **`/exit` 忙碌时**：提示「本回合结束后退出」，回合结束后 App 退出；会话文件完整，最后一项是正常完成的 item。
7. **`SystemNoticeCard("错误 [/tmp/x]")`** 不抛 `MarkupError`，并原样显示 `[/tmp/x]`。
8. CLI 现有中断测试（`tests/test_cli.py`、`tests/test_agent.py` 中的 `KeyboardInterrupt` 用例）全部通过。
9. `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 通过。
10. **手动验证**：让模型 `run_shell("sleep 20")`，中途按 Ctrl+C，状态栏先显示「正在停止…」再回到「就绪」；马上再问一句，只有一个回合在跑；`~/.palbot/main.jsonl` 的最后几行顺序正确。
11. **脱离进程组的输出管道**：假命令的后台子进程调用 `setsid()` 并保持输出管道打开；取消和超时分别在有限时间内得到 `TurnInterrupted` 和超时提示，而不是 `PermissionError`，原 shell 被回收。测试结束时单独清理由测试创建的假进程；产品逻辑不追杀脱离会话的进程。

## 不要做的事

- 不用 `ctypes` 往线程里注入异常，也不强杀线程。
- 不在 `agent.py` 里 import Textual 或任何界面库。
- 不修 CLI 的 stdin 抢占（S8），本卡只标注「暂不处理」。
- 不做 Telegram、微信、QQ 接入。接口为它们预留即可，不提前写适配器。
- 不改 `/mode`、`/sandbox` 等命令。

## 备注

- 2026-11-11 用户明确要求先复现 Grok 指出的 `_stop_shell` 问题，属实后仅按上述范围补修；复现输出和参考证据见 [中断调研](../research/task-032-interruptibility.md#脱离进程组后输出管道仍被占用)。
- 补修验证：脱离会话仍占管道时，取消和超时两条路径均通过真实子进程测试，原 shell 已回收；全量 pytest、Ruff 和任务一致性检查通过。
- 用户授权实施时已知：[本机实验](../research/task-032-interruptibility.md#本机流关闭实验)发现跨线程 `Stream.close()` 不保证唤醒正在等待的网络读取。已取得 SDK 响应且能获得其网络 socket 时，参照 Hermes 使用 socket 的 `shutdown()` 请求中止；实际关闭由读取线程收尾，避免从别的线程关闭 client 或正在使用的 socket。缺少可用 socket 的流使用 `close()` 作为兼容路径；不声称所有环境都能立即停止。相关证据与本机 HTTP 对照见 [补充实验](../research/task-032-interruptibility.md#补充关闭状态与正在等待的读取)。
- `create()` 在拿到响应头之前无法用流句柄中断，接受等待请求返回或超时的延迟，期间状态栏显示「正在停止…」。该等待不一定只是连接超时，也可能是读取超时；本卡不新增后台请求线程。
- 本卡决定见 [005 当前回合的协作式中断](../decisions/005-当前回合的协作式中断.md)。shell 由执行线程在短暂轮询时观察取消并结束进程组，不额外共享进程句柄，以避免在界面线程中等待清理。
- 本机真实 TUI 验证发现，后台 shell 继承 TUI 的终端输入时，停止该进程组后伪终端可能无法继续接收输入。因此有回合控制的 TUI 命令使用 `DEVNULL` 作为 stdin；没有回合控制的原 CLI 路径保留原 stdin 行为。
- 本机验证还发现 Textual 的线程 worker 在阻塞请求建立时，调用界面 `exit()` 后进程仍可能等待该线程；Ctrl+Q 超时路径先请求 Textual 退出以恢复终端，再安排进程级强退。强退可能中断尚未完成的工作，普通 Ctrl+C 不会强退进程。
- 验证：全量测试、Ruff 和任务一致性检查通过；真实 TUI 与配置的模型完成 shell 中断、记录落盘及继续对话的实测，详细环境和结果见 [中断调研](../research/task-032-interruptibility.md#实施后的本机验证)。
- 本卡不处理 S14（忙碌时附件被丢、只发文件名，`tui.py:971-973`），它与中断无关，本卡不做。
