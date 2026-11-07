---
id: task-010
title: 流式输出 + 中断处理
status: done
depends_on: [task-009]
created: 2026-11-05
---

开始前先读 AGENTS.md、STATE.md、`docs/tasks/task-007.md`、`docs/tasks/task-008.md`、`docs/tasks/task-009.md`，以及 `src/palbot/agent.py`、`src/palbot/cli.py`、`src/palbot/session.py`、`tests/test_agent.py`、`tests/test_session.py`。

## 为什么做

现在要等模型整段回复生成完才显示，长回复要干等。改成流式（`stream=True`），文字边生成边显示。

改成流式后，"中断"会出现在两个阶段，要分别定好规则：
- **收流时**：可能是 Ctrl+C，也可能是网络断了、中转站报错（`APIError`），或者流没收到 `response.completed` 就结束了。这时一个工具都还没执行。
- **执行工具时**：只可能是 Ctrl+C。流已经收完，不会再碰到 `APIError`；工具自己抛的异常不算中断，`run_tool` 已经用 `except Exception` 把错误信息当成正常的工具结果返回。

现有代码还有两个问题一起修：
- `cli.py` 捕获到 `APIError` 时只打印"请求失败"，什么都不补；
- Ctrl+C 和关机强杀补的是同一句"工具执行被中断，没有结果"，模型分不出工具是跑了一半还是根本没跑。

**本卡取代 task-008 "不要做的事"里"不要做逐字流式输出"那一条。**

## 开始写代码之前

用一个长输出（比如让模型写 800 字）实测一下中转站是不是真的在流式传输：记录第一个事件到达的时间和整个回复结束的时间。之前用短回复测，第一个事件 2.05 秒到达，正好等于总时长，看不出中转站是不是先攒完再一起发。结果写进本卡"备注"。如果中转站确实是攒完再发，本卡照做，代码不受影响，只是显示上看不出逐字效果。

## 设计（已与用户讨论确定）

### 1. 收流

`responses.create(..., stream=True)`，只支持 Responses API。task-009 的参数（`prompt_cache_key`、`include`、`reasoning`、`store=False`、`build_input`、`invalid_encrypted_content` 重试一次）全部保留。逐个处理事件：

| 事件 | 做什么 |
|---|---|
| `response.output_text.delta` | `on_delta(event.delta)` 显示，同时拼进 `partial_text` |
| `response.output_item.done` | 拿到完整的一项 `event.item`，按下面第 2 节决定马上落盘还是先放进 `pending` |
| `response.completed` | 打印 `[缓存]`（从 `event.response.usage` 取），这次回复才算成功 |
| 其他事件（包括推理摘要增量） | 忽略 |

- **只有收到 `response.completed` 才算成功**，然后才按顺序执行工具（一次一个）。流结束了还没收到 `completed`（包括收到 `response.failed`、`response.incomplete`），按"收流时中断"处理，之后抛出 `StreamIncompleteError`（在 `agent.py` 定义，继承 `Exception`），由 `cli.py` 打印。
- **推理摘要**仍按 task-009，在推理项 `output_item.done` 时打印 `[思考]`。实测中转站流式时没发过摘要增量事件，所以不做逐字显示推理。

### 2. 什么时候落盘：推理跟着它后面那一项走

用一个列表 `pending` 暂存"还不能落盘"的项：

- **推理项** `done`：放进 `pending`。
- **function_call** `done`：放进 `pending`。
- **message** `done`：如果 `pending` 里没有 function_call，就把 `pending`（这时只剩推理）连同这条 message 按顺序落盘（append 进 history + `on_item`），清空 `pending`；否则把 message 也放进 `pending`。然后调用 `on_text(文字, phase)`，把 `partial_text` 清空。
- **`completed`**：`pending` 全部按顺序落盘，然后执行工具。
- **中断**：`pending` 里的 message 按顺序落盘（用户已经看到了），推理和 function_call 全部丢掉；`partial_text` 非空的话，再落盘一条 `{"role": "assistant", "content": partial_text, "interrupted": True}`。

为什么这样定：
- **function_call 要等 `completed` 才落盘**：工具只在 `completed` 之后才执行，没收完的回复里的调用一个都没执行过。先落盘的话会留下没配对的调用，还得给它补一句"未执行"，模型会以为它曾经打算做、只是被拦下了。不落盘最干净。
- **推理不能单独留下**：推理项后面必须紧跟它产生的那一项，否则 API 报 "reasoning without following item"（Pi `packages/ai/src/api/transform-messages.ts:216-221`）。所以推理要么和后面的 message 一起落盘，要么和调用一起等 `completed`。
- **message 在 `done` 时就落盘**：遵守 task-007 "来一条写一条"，文字收完整了就不要再丢。
- **半截推理、半截调用直接丢**：推理要靠 `encrypted_content` 才能回传，它要等这项收完才拿得到；半截调用连参数都不完整。半截推理摘要用户在界面上看过了，就当临时显示，不落盘。

### 3. 为什么不学 Codex 边收边执行

Codex 收到一个工具调用（`output_item.done`）就马上 `tokio::spawn` 去执行（`codex-rs/core/src/tools/parallel.rs:278`），用读写锁控制哪些工具能并行（`:292-305`），回合里用 `FuturesOrdered` 按顺序收结果（`codex-rs/core/src/session/turn.rs:3014`）。OpenCode 也是每收到一个调用就 fork 一个执行（`packages/core/src/session/runner/step.ts:110-133`）。

这样工具会在回复还没收完、还不能确定成功时就开始执行。流中途失败时，已经开始的工具可能已经改了文件、跑了命令，副作用撤不回来，就需要取消机制、补假结果、加锁、按顺序收结果。收益只是省下"收完剩下的流"这一小段时间（这是估计，没测过）。

Pi 是先收完整条消息再执行工具（`packages/agent/src/agent-loop.ts:424` 收流，`:268-279` 收完后才调 `executeToolCalls`，`:518-533`）；Hermes 也是先收完再执行。两种做法都成熟，我们选更简单的这种。

### 4. 收流时中断：半截文字要留下，发给模型

触发条件：Ctrl+C（`KeyboardInterrupt`）、`openai.APIError`、流结束了没有 `completed`。按第 2 节处理完后，原样抛出（或抛 `StreamIncompleteError`）。

- 半截文字落盘时带 `interrupted: True`。task-009 的 `to_wire` 会去掉这个字段，模型看到的就是一条普通的 assistant 文字。
- 为什么发给模型：用户看到了什么，模型就该知道什么，否则用户说"接着刚才那句说"时模型会不知道在说什么。Hermes（`agent/turn_api_call.py:209-213`）和 OpenCode（`packages/core/src/session/runner/to-llm-message.ts:149-158` 保留文字，`:161-162` 去掉没收完的推理）都这样做。Pi（`transform-messages.ts:216-224`）和 Codex 不发，我们跟 Hermes、OpenCode 走。
- **不加额外的中断提示消息**。Codex 会追加一条 `<turn_aborted>` 的 user 消息（`codex-rs/core/src/context/turn_aborted.rs:12`、`codex-rs/core/src/tasks/mod.rs:105-120`），但它的内容是"工具可能执行了一部分"，这是边收边执行才会有的情况，我们不会出现。

### 5. 执行工具时中断（只有 Ctrl+C）

在 `agent.py` 执行工具的循环外面捕获 `KeyboardInterrupt`：
- 已经跑完的工具：结果在跑完时就已经落盘了，不用管；
- 正在跑的那个：补 `用户中断了工具执行，已运行 X 秒，可能只执行了一部分`（X 保留一位小数）；
- 排在后面、还没开始的：补 `用户中断，该工具未执行`。

补的都是 `function_call_output`，`call_id` 对上那次调用，append 进 history 并 `on_item` 落盘，然后重新抛出 `KeyboardInterrupt`。文字用一个小函数生成：

```python
def interrupted_output(started: bool, elapsed: float | None) -> str:
    """Ctrl+C 打断工具时，给没有结果的调用补的文字。"""
```

- 为什么区分"跑了一半"和"没开始"：跑了一半，模型要考虑文件可能已经改了一部分，不能当作没发生过。Codex 分 `aborted by user after Xs` 和 `aborted before dispatch`（`codex-rs/core/src/tools/parallel.rs:487-506`）；Hermes 分 `was abandoned` 和 `was not started`（`agent/tool_executor.py:960`、`:1914`）。
- 为什么写"用户中断"：模型要知道这是用户想停，不该自己重试，等用户下一句话。

### 6. 关机、强杀：下次启动时补

进程直接没了，`except` 跑不到。下次 `load_history` 时，`repair_unpaired_calls` 给没配对的调用补 `程序异常退出，工具结果缺失`，替换现在的"工具执行被中断，没有结果"。Codex 在修复配对时统一补 `aborted`（`codex-rs/core/src/context_manager/normalize.rs:64`）。

`repair_unpaired_calls` 加一个参数 `output: str`，默认值就是上面这句。`cli.py` 在 `except KeyboardInterrupt` 里继续调用它做兜底（正常情况下 `agent.py` 已经补齐，这里补不出东西），传 `"用户中断，该工具未执行"`。为什么还要兜底：内存里的 history 只要有一个没配对的调用，下一次请求就会 400。

### 7. 显示：新增 `on_delta`

`agent_loop` 签名改为 `agent_loop(client, model, history, on_item, on_text, on_delta, *, cache_key)`，`on_delta: Callable[[str], None]`，**不设默认值**。
- `on_delta(片段)`：每个文字增量调一次，只管显示。
- `on_text(完整文字, phase)`：仍在 message 收完时调一次（task-008 的语义不变）。
- `cli.py` 里两个函数共用一个局部变量 `streaming`（写在 `main()` 里，用 `nonlocal`，不是模块级全局）：
  - `on_delta`：`streaming` 为假时先打印 `PalBot> `，然后 `print(片段, end="", flush=True)`，设为真；
  - `on_text`：`streaming` 为真就只打印一个换行并设回假；为假（这条 message 没收到任何增量）就整条打印 `PalBot> 文字`。
- 为什么两个都要：有的中转站可能不发增量，只发完整的项，这时还能靠 `on_text` 显示出来，不会丢话。
- 中断时如果正在逐字打印，`cli.py` 先补一个换行再打印"（已中断本回合）"。

### 8. `cli.py` 的错误处理

- `except openai.APIError`：打印"请求失败"。半截文字已经由 `agent.py` 落盘，这里不用再补。
- `except StreamIncompleteError`：打印"回复不完整，已保存收到的文字"。
- `except KeyboardInterrupt`：打印"（已中断本回合）"，再做第 6 节的兜底。

## 要创建或修改的文件

```
src/palbot/agent.py
src/palbot/cli.py
src/palbot/session.py
tests/test_agent.py
tests/test_session.py
docs/tasks/task-010.md
STATE.md
```

## 验收标准

- [x] 开始写代码前完成中转站长输出流式测试，结果写进"备注"
- [x] `agent_loop` 签名为 `agent_loop(client, model, history, on_item, on_text, on_delta, *, cache_key)`，回调都没有默认值
- [x] 请求用 `stream=True`；只有收到 `response.completed` 才执行工具
- [x] 关键位置写上"为什么"的中文注释：为什么 function_call 等 `completed` 才落盘、为什么推理跟着后一项走、为什么半截文字要发给模型、为什么不边收边执行
- [x] `FakeClient` 改成按预设的事件列表逐个吐出事件；可以在指定位置抛出 `KeyboardInterrupt` 或 `APIError`
- [x] 测试：正常流（推理 + 文字 + 工具调用，第二轮最终回答）。断言 history 顺序正确、`saved == history[1:]`、`on_delta` 收到的片段拼起来等于文字
- [x] 测试：收流时 Ctrl+C，已有半截文字。断言落盘了一条带 `interrupted: True` 的 assistant 文字，没有任何推理和 function_call，异常被抛出
- [x] 测试：收流时 `APIError`，同上
- [x] 测试：流结束了没有 `completed`。断言抛出 `StreamIncompleteError`，没有执行任何工具
- [x] 测试：commentary message 已收完、后面的 function_call 还没 `completed` 时中断。断言 message 落盘了，它前面的推理也落盘了，function_call 没有
- [x] 测试：执行工具时 Ctrl+C（让第 1 个工具抛出 `KeyboardInterrupt`，一共 3 个调用）。断言第 1 个补"用户中断了工具执行，已运行 …"，第 2、3 个补"用户中断，该工具未执行"，每个调用都恰好有一个结果
- [x] 测试：`build_input` 发出去的半截文字没有 `interrupted` 字段
- [x] `tests/test_session.py`：重新加载时补的是"程序异常退出，工具结果缺失"
- [x] 手动验证：长回复能逐字显示；中途按 Ctrl+C，再问"你刚才说到哪了"，模型知道刚才说的半截内容
- [x] 手动验证：让模型 `run_shell` 执行 `sleep 20`，中途按 Ctrl+C，会话文件里该调用的结果是"用户中断了工具执行，已运行 …"
- [x] `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 全部通过
- [x] 完成后把本卡和 `STATE.md` 的状态改成 `done`

## 测试命令

```bash
uv run pytest
uv run ruff check .
uv run python scripts/check_tasks.py
```

## 不要做的事

- 不要边收流边执行工具，不要并行执行工具
- 不要实时显示工具参数，不要逐字显示推理摘要
- 不要做插话（task-011）或后台读输入（task-012）
- 不要追加 `<turn_aborted>` 之类的额外中断提示消息
- 不要落盘半截推理或没 `completed` 的 function_call
- 不要对 `APIError` 自动重试（task-009 的 `invalid_encrypted_content` 那一次除外）
- 不要加类（`StreamIncompleteError` 除外）、Protocol、事件系统、线程或 asyncio
- 不要在 `agent.py` 里 import `session`
- 不要 git commit，不要修改或提交 `.env`

## 备注

- 中转站流式测试结果：经实测 800 字科普长文本，总用时 9.86s，首字到达时间 4.29s，共收到 89 次 delta 事件。证实中转站支持真实流式传输，并非整段攒完再发。
