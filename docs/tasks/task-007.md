---
id: task-007
title: 来一条写一条：每条历史项产生时立即落盘
status: done
depends_on: [task-006]
created: 2026-11-05
---

开始前先读 AGENTS.md、STATE.md、`docs/research/session-write-timing.md`，以及 `src/palbot/cli.py`、`src/palbot/agent.py`、`src/palbot/session.py`。

## 为什么做

task-005 是一轮结束后，在 `finally` 里把这一轮的所有项一次性写盘。一旦进程在一轮中途被强杀（比如 `run_shell` 执行的命令把 PalBot 自己弄死、关掉终端、断电），这一轮会整个丢失，连用户刚打的话也没了。

调研了 Pi、Codex、OpenClaw、Hermes 的源码，它们都是来一条写一条：
- Hermes 在第一次请求模型之前先存下用户这一轮的话；每出一批工具结果马上写，理由是工具的副作用可能杀死进程。
- Codex 一出现工具调用就立刻持久化（"persist the item immediately"）。
- Pi 每结束一条消息写一次（`appendFileSync`），不做 fsync。

## 设计（已与用户讨论确定）

1. **用户的话在请求模型之前写盘**：`cli.py` 把用户消息加进 history 后，立刻写盘，再调用 `agent_loop`。理由：用户打的字是唯一没法重新生成的东西；发请求、等回复这一段最容易出事。
2. **依赖注入一个保存函数**：`agent_loop(client, model, history, on_item)`，第 4 个参数 `on_item` 是"保存一条"的函数，**必须传，不设默认值**（有默认值的话，忘了传就会悄悄不落盘）。
   - `agent.py` 每往 history 加一项（模型输出的 message / function_call，以及 function_call_output），就紧接着调用 `on_item(item)`。
   - `agent.py` 不 import `session`，也不读路径。理由：同一个循环以后要给子 agent、后台任务用，存到不同地方；测试时传"收集到列表"的函数，不碰真实的 `~/.palbot/main.jsonl`。
   - `cli.py` 定义 `save(item)`，内部调用 `append_items(session_path, [item])`，把它传给 `agent_loop`。
3. **Ctrl+C 补出的"已中断"项**：在 `except KeyboardInterrupt` 里，`repair_unpaired_calls(history)` 返回的每一项都调用 `save` 写盘。
4. **删掉 task-005 的按轮写盘**：去掉 `start = len(history)` 和 `finally: append_items(...)`，否则同一条会写两遍。
5. 每条都打开文件追加一行再关闭即可，不做 fsync、不加缓冲或队列（Pi 同样每条同步追加）。

## 要创建或修改的文件

```
src/palbot/agent.py
src/palbot/cli.py
tests/test_agent.py
docs/tasks/task-007.md
STATE.md
```

## 验收标准

- [x] `agent_loop` 签名为 `agent_loop(client, model, history, on_item)`，`on_item` 无默认值
- [x] 关键位置写上"为什么"的中文注释：用户消息为什么先写盘、为什么注入 `on_item` 而不是在 agent.py 里直接写文件、为什么每条立即写
- [x] `tests/test_agent.py` 现有测试改为传入 `saved = []` 和 `saved.append`，并断言 `saved == history[1:]`（第 0 项用户消息由 cli 写，不经过 `on_item`）
- [x] 手动验证：发一句话，在模型回复之前另开终端 `tail -1 ~/.palbot/main.jsonl`，能看到刚发的那句话
- [x] 手动验证：让模型 `run_shell` 执行 `sleep 20`，中途按 Ctrl+C，文件里有 function_call 和"已中断"两条，且每条只出现一次
- [x] `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 全部通过
- [x] 完成后把本卡和 `STATE.md` 的状态改成 `done`

## 测试命令

```bash
uv run pytest
uv run ruff check .
uv run python scripts/check_tasks.py
```

## 不要做的事

- 不要在 `agent.py` 里 import `session`、读环境变量或写文件
- 不要给 `on_item` 默认值，不要加类、Protocol、事件系统、队列、线程或 fsync
- 不要改 `session.py` 的三个函数
- 不要对连续两条 user 消息去重（已实测 Responses API 接受，且删掉可能丢失用户的长需求）
- 不要 git commit，不要修改或提交 `.env`
