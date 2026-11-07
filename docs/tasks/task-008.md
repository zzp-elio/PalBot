---
id: task-008
title: 模型中途说的话（commentary）及时显示给用户
status: done
depends_on: [task-007]
created: 2026-11-05
---

开始前先读 AGENTS.md、STATE.md，以及 `src/palbot/agent.py`、`src/palbot/cli.py`、`tests/test_agent.py`。

## 为什么做

Responses API 的一次回复里可以同时有文字和工具调用。比如模型先说"我先查一下文件"，同一次回复里再调 `read_file`。官方给这类 message 加了 `phase` 标签：`"commentary"` 表示中途的话，后面还有活；`"final_answer"` 表示最终回答（见 [reasoning 指南的 phase 一节](https://developers.openai.com/api/docs/guides/reasoning)）。

PalBot 现在只在最后一轮返回 `response.output_text`。中途这句话已经存进历史，用户却看不到，等于模型在默默干活。

调研了成熟实现（Codex `529d965`，Pi `d57c2d2`）：
- **回合结束只看有没有工具调用，不看 phase。** Codex 在 `codex-rs/core/src/stream_events_utils.rs:388` 只要出现工具调用就设 `needs_follow_up = true`。`codex-rs/protocol/src/models.rs:982-984` 的注释说，服务商不一定稳定地给 phase，空值要当作"不知道"。Pi 同样看 `toolCalls.length > 0`（`packages/agent/src/agent-loop.ts:268-272`）。
- **中途的话和最终回答一样显示，样式不区分。** Codex 的 TUI 里，两者用的是同一种渲染（`tui/src/chatwidget/streaming.rs:519-563`）。它的提示词还专门要求模型调工具前先说一句（`protocol/src/prompts/base_instructions/default.md:31-46`），说出来就是给用户看的。
- **没有 phase 时当最终回答处理，照样显示**（`stream_events_utils.rs:567-568`）。
- **回放历史时原样保留 phase**：我们用 `model_dump` 已经做到了，不用改。
- **显示通过注入的回调交出去**：Hermes 用 `interim_assistant_callback` 把中途的话交给界面（`run_agent.py:260`）。

## 设计（已与用户讨论确定：方案 B）

1. **`agent_loop` 新增第 5 个参数 `on_text`**：签名改为 `agent_loop(client, model, history, on_item, on_text)`。`on_text` 的类型是 `Callable[[str, str | None], None]`，参数是这条 message 的文字和它的 phase（可能为 None）。**不设默认值**，理由和 `on_item` 一样：忘了传会悄悄不显示。
   - 为什么不把显示塞进 `on_item`（方案 A）：写盘和显示是两件事，分成两个函数，每个只管一件事。以后子 agent 可以传一个什么都不做的 `on_text`，表示不显示，存盘照常。
2. **调用时机**：遍历 `response.output` 时，碰到 `type == "message"` 的条目，**先 `on_item` 写盘，再 `on_text` 显示**。理由：先保证不丢，再给人看。
   - 文字取法：把该 message 的 `content` 里所有 `type == "output_text"` 部分的 `text` 拼起来；拼完是空字符串就不调用 `on_text`。
   - 不按 phase 过滤：commentary、final_answer、None 都显示。
3. **回合结束条件不变**：还是"这次回复里没有 function_call 就结束"，phase 不参与判断。
4. **返回值保留**，还是返回最后的文字，给调用方和测试用。但 `cli.py` **不再打印返回值**，否则最终回答会显示两遍。
5. **轮数上限的提示**：达到 `MAX_ROUNDS` 时，先调用 `on_text("（已达到工具调用轮数上限，本回合停止）", None)` 让用户看到，再返回这句话。
6. **`cli.py`**：定义 `def show(text: str, phase: str | None) -> None: print(f"PalBot> {text}")`，传给 `agent_loop`。commentary 不加特殊前缀，和 Codex 一致。

## 要创建或修改的文件

```
src/palbot/agent.py
src/palbot/cli.py
tests/test_agent.py
docs/tasks/task-008.md
STATE.md
```

## 验收标准

- [x] `agent_loop` 签名为 `agent_loop(client, model, history, on_item, on_text)`，两个回调都没有默认值
- [x] 关键位置写上"为什么"的中文注释：为什么显示和写盘分成两个回调、为什么先写盘再显示、为什么不按 phase 过滤也不用 phase 判断结束
- [x] 现有测试改为额外传入一个收集器 `shown = []`，`on_text=lambda t, p: shown.append((t, p))`，并断言 `shown == [("写好了", None)]`（现有测试里的 message 没有 phase）
- [x] 新增测试：第一次回复是 commentary message（`phase="commentary"`，文字"我先写个文件"）加一个 `write_file` 调用，第二次回复是 final_answer message。断言 `shown == [("我先写个文件", "commentary"), ("写好了", "final_answer")]`，并断言 history 里两条 message 都保留了 `phase`
- [x] 新增测试：达到轮数上限时 `on_text` 收到上限提示（可以 monkeypatch `MAX_ROUNDS` 为 1，让假客户端一直返回工具调用）
- [x] 手动验证：让 PalBot 执行一个需要工具的任务，如果模型中途说了话，能在工具日志前后看到；最终回答只出现一次
- [x] `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 全部通过
- [x] 完成后把本卡和 `STATE.md` 的状态改成 `done`

## 测试命令

```bash
uv run pytest
uv run ruff check .
uv run python scripts/check_tasks.py
```

## 不要做的事

- 不要用 phase 判断回合是否结束，不要按 phase 过滤显示
- 不要改 phase 的存储（`model_dump` 已经原样保留），不要手动补 phase
- 不要做逐字流式输出（`stream=True`），那是以后单独的功能
- 不要给 commentary 加颜色或特殊前缀
- 不要给 `on_text` 默认值，不要加类、Protocol、事件系统或线程
- 不要在 `agent.py` 里 print 或 import `session`
- 不要 git commit，不要修改或提交 `.env`
