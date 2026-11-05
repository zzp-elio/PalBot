---
id: task-012
title: 后台线程读输入，忙的时候也能打字插话
status: todo
depends_on: [task-011]
created: 2026-11-05
---

开始前先读 AGENTS.md、STATE.md、`docs/tasks/task-011.md`，以及 `src/palbot/cli.py`、`src/palbot/agent.py`。

## 为什么做

task-011 让 `agent_loop` 能在回合边界插入用户的话，但现在 `cli.py` 是"读一行 → 跑一个回合 → 再读一行"，PalBot 忙的时候根本没有地方接收输入。要让用户在它干活时也能打字。

## 设计（已与用户讨论确定）

说明：这一套不是照搬某个参考项目，是按 Python 标准库最直白的写法推出来的。

1. **一个后台线程专门读输入**：`threading.Thread(daemon=True)` 循环调用 `input()`，每读到一行就放进 `queue.Queue`；遇到 `EOFError`（Ctrl+D）放一个 `None` 表示输入结束，然后线程退出。
   - 为什么用 daemon 线程：主线程退出时它不会拖着进程不退。
2. **agent 留在主线程跑**。
   - 为什么：Python 只在主线程上触发 `KeyboardInterrupt`。agent 放在主线程，Ctrl+C 还能像 task-006 那样中断当前回合；反过来把 agent 放到后台线程，Ctrl+C 就打不断它了。
3. **空闲时**：主线程打印 `你> `，然后从队列取下一条输入。用 `queue.get(timeout=0.5)` 循环等待，不用无限阻塞的 `get()`，保证等待时按 Ctrl+C 能立刻响应。取到第一条后，再用 `get_nowait()` 把队列里已有的都取出来，每条作为一条 user 消息，同一回合一起发。
4. **`drain_steer`**：`cli.py` 的 `main()` 里定义，用 `get_nowait()` 把队列里现有的文字全部取走返回，空行跳过，传给 `agent_loop`。
5. **退出**：
   - 空闲时输入 `/exit`、`/quit`，或者取到 `None`（Ctrl+D）：退出，和现在一样。
   - 空闲时按 Ctrl+C：退出，和现在一样。
   - 忙的时候输入的 `/exit`、`/quit`：`drain_steer` 不把它当插话发给模型，记下"要退出"（`main()` 里的局部变量，`nonlocal`），并停止取后面的内容，留在队列里不管；本回合结束后退出。
6. **忙的时候按 Ctrl+C**：只中断当前回合（task-010 的规则），已经排队、还没插进去的话**留在队列里**，回到空闲后作为下一条输入发出去，并打印一行"还有 N 条排队的输入，将作为下一条发送"。
   - 为什么这样选：最简单，用户打的字不会丢。Pi 的做法是中断时把排队的话放回输入框让用户再改（`packages/coding-agent/src/modes/interactive/interactive-mode.ts:4872` 的 `restoreQueuedMessagesToEditor`），但我们是最简单的终端 `input()`，没有可编辑的输入框，做不到。
7. **提示符**：忙的时候不打印 `你> `，用户直接打字回车就算插话。显示上可能和 PalBot 的输出混在同一行，接受。

## 要创建或修改的文件

```
src/palbot/cli.py
tests/test_cli.py
docs/tasks/task-012.md
STATE.md
```

## 验收标准

- [ ] 输入由 daemon 线程读进 `queue.Queue`，agent 在主线程运行
- [ ] 关键位置写上"为什么"的中文注释：为什么 agent 留在主线程、为什么用带 timeout 的 `get`、为什么 Ctrl+C 后排队的话保留
- [ ] 读队列、取插话的逻辑写成接收 `queue.Queue` 参数的小函数，`tests/test_cli.py` 直接往队列里放内容来测，不启动线程、不读真实终端
- [ ] 测试：`drain_steer` 取走全部文字、跳过空行；遇到 `/exit` 时不返回它，并标记要退出
- [ ] 测试：空闲时队列里有多条，一次全部取出
- [ ] 手动验证：让模型 `run_shell` 执行 `sleep 10` 再做别的事，期间输入"顺便告诉我现在几点"，模型在下一次请求里回应了这句话
- [ ] 手动验证：忙的时候按 Ctrl+C 能中断回合，排队的话在回到空闲后被发送；空闲时 Ctrl+C、Ctrl+D、`/exit` 都能退出
- [ ] `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 全部通过
- [ ] 完成后把本卡和 `STATE.md` 的状态改成 `done`

## 测试命令

```bash
uv run pytest
uv run ruff check .
uv run python scripts/check_tasks.py
```

## 不要做的事

- 不要做 TUI（curses、prompt_toolkit、rich 等），不要改用 asyncio
- 不要把 agent 放到后台线程
- 不要把排队中的输入持久化
- 不要改 `agent.py`（task-011 已经把接口留好）
- 不要加模块级可变全局状态
- 不要 git commit，不要修改或提交 `.env`
