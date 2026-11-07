---
id: task-011
title: 用户插话：在回合边界插入用户消息
status: done
depends_on: [task-010]
created: 2026-11-05
---

开始前先读 AGENTS.md、STATE.md、`docs/tasks/task-010.md`，以及 `src/palbot/agent.py`、`src/palbot/cli.py`、`tests/test_agent.py`。

## 为什么做

AGENTS.md 需求 4："用户能在它干活的中途补充、纠正或叫停"。叫停已经有了（Ctrl+C）。补充和纠正还没有：PalBot 连着调好几轮工具时，用户想说"顺便把 b.txt 也改了"或者"不对，用另一个目录"，只能等它做完，或者按 Ctrl+C 打断重来。

插话**不是中断**：插话不打断正在跑的工具，也不丢掉任何结果，只是把用户的话在合适的时机交给模型。只有 Ctrl+C 才是中断。

本卡只做 `agent_loop` 这一侧：在哪个时机、怎样把排队的话插进去。用户在 PalBot 忙的时候怎么打字，是 task-012 的事。

## 设计（已与用户讨论确定）

1. **`agent_loop` 新增参数 `drain_steer: Callable[[], list[str]]`**，放在 `*` 后面做仅限关键字参数，**不设默认值**。调用它会取走并返回目前排队的所有插话（没有就返回空列表）。
   - 为什么注入一个函数：`agent.py` 不用知道输入从哪来（终端、以后的聊天渠道、测试），和 `on_item` 同一个思路。
   - 为什么不设默认值：忘了传会悄悄收不到插话。
2. **插入时机：这一轮所有工具结果都追加完之后、发下一次请求之前。**
   - 调用 `drain_steer()`，每条非空文字作为一条 `{"role": "user", "content": 文字}` 追加进 history，并调用 `on_item` 落盘；然后照常发下一次请求。
   - 为什么在这个时机：工具调用和它的结果之间不能插别的消息，否则配对会乱；等这一轮的结果都追加完再插，模型下一次请求就能看到。
   - 参考：Pi 在一轮工具执行完后取走插话（`packages/agent/src/agent-loop.ts:304`），作为下一次请求的消息；Hermes 的 `steer()` 把话排队，"在当前这批工具结束后作为单独一条 user 消息"插入（`agent/interrupt_control.py:310-313`、`agent/agent_runtime_helpers.py:3690-3702`），而且明确不把插话拼进工具结果里，理由是工具结果已经落盘、只追加不改，拼进去会让回放和实际发出去的内容对不上，破坏缓存；OpenCode 在每一步开始前把收件箱里的插话提上来（`packages/core/src/session/runner/llm.ts:95-101`）。
3. **这一轮没有工具调用（模型给出了最终回答）**：`agent_loop` 不调用 `drain_steer`，直接返回。排队的话留在队列里，由 `cli.py` 作为下一条用户输入。
   - 为什么：回答已经结束，插话就等于用户的下一句话，没必要再算进这一回合。
4. **Ctrl+C 中断时**：不取插话，排队的话留在队列里（task-012 再决定怎么处理）。
5. **每条插话单独一条 user 消息**，不拼成一条。连续多条 user 消息 Responses API 是接受的（task-007 已实测）。（Hermes 会把多条插话用换行拼成一条；我们分开存，更贴近用户实际发了几句话。）
6. **`cli.py`**：本卡还没有后台读输入，传 `drain_steer=lambda: []`。

## 要创建或修改的文件

```
src/palbot/agent.py
src/palbot/cli.py
tests/test_agent.py
docs/tasks/task-011.md
STATE.md
```

## 验收标准

- [x] `agent_loop` 签名为 `agent_loop(client, model, history, on_item, on_text, on_delta, *, cache_key, drain_steer)`，`drain_steer` 没有默认值
- [x] 关键位置写上"为什么"的中文注释：为什么在这一轮工具结果都追加完之后插、为什么最终回答之后不取
- [x] 测试：第一次回复有 2 个工具调用，假的 `drain_steer` 第一次返回 `["顺便看看 b.txt"]`。断言 history 顺序是 `user, function_call, function_call, function_call_output, function_call_output, user(插话), message`，插话经过了 `on_item`，第二次请求的 `input` 里有这条插话
- [x] 测试：一轮里插进两条，断言是两条独立的 user 消息，顺序不变
- [x] 测试：回复没有工具调用时，`drain_steer` 一次都没被调用
- [x] 测试：`drain_steer` 返回空字符串时不插入
- [x] `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 全部通过
- [x] 完成后把本卡和 `STATE.md` 的状态改成 `done`

## 测试命令

```bash
uv run pytest
uv run ruff check .
uv run python scripts/check_tasks.py
```

## 不要做的事

- 不要做后台读输入的线程（task-012）
- 不要让插话打断正在跑的工具或正在收的流
- 不要把插话拼进工具结果里
- 不要把排队中的插话持久化，不要处理重启后恢复队列
- 不要加类、Protocol、事件系统、线程或 asyncio
- 不要 git commit，不要修改或提交 `.env`
