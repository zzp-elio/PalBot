---
id: task-006
title: Ctrl+C 只中断当前回合 + edit_file 工具
status: done
depends_on: [task-005]
created: 2026-11-05
---

开始前先读 AGENTS.md、STATE.md，以及 `src/palbot/session.py`（task-005 产出）。

## 目标

1. **Ctrl+C 只中断当前回合**：现在模型跑偏或卡住时按 Ctrl+C 会关掉整个程序。改成：
   - 回合进行中（等模型返回或工具执行中）按 Ctrl+C：打印 `（已中断本回合）`，回到输入提示符，程序继续运行。
   - 在输入提示符处按 Ctrl+C 或 Ctrl+D：照旧退出（现有行为，不用改）。
   - 中断时 history 里可能有 `function_call` 还没有 output，必须调用 task-005 的 `repair_unpaired_calls(history)` 补上，否则下一次请求会报 400。补出的项由 task-005 的 `finally` 一起写盘。注意：`repair_unpaired_calls` 必须在 `finally` 写盘**之前**执行。
2. **`edit_file` 工具**：现在模型改一行也得用 `write_file` 重写整个文件，容易写坏也费 token。新增 `edit_file(path, old_text, new_text)`：
   - `old_text` 在文件里**恰好出现一次**时替换，返回 `已修改 {path}`
   - `old_text` 为空、找不到、出现多次：抛 `ValueError`，说明原因（出现多次时写出次数，并提示"请带上更多上下文让它唯一"）。`run_tool` 已经会把异常转成文本交还给模型，不用另外处理。
   - 路径同样走 `safe_path`。

## 设计

- `cli.py`：在 task-005 的 `try` 里加一个 `except KeyboardInterrupt:`，打印提示并调用 `repair_unpaired_calls(history)`。
- `tools.py`：加 `edit_file` 函数，在 `TOOL_HANDLERS` 和 `TOOLS` 里各加一项。工具描述写清楚"old_text 必须在文件中唯一出现，修改前建议先 read_file"。
- `agent.py` 不改。`run_tool` 只捕获 `Exception`，`KeyboardInterrupt` 会自然向上传到 cli，这正是我们要的。

## 要创建或修改的文件

```
src/palbot/cli.py
src/palbot/tools.py
tests/test_tools.py
docs/tasks/task-006.md
STATE.md
```

## 验收标准

- [x] `tests/test_tools.py` 新增 3 个测试：唯一出现时替换成功；找不到时抛 `ValueError`；出现两次时抛 `ValueError` 且文件内容不变
- [x] 手动验证：让模型执行 `run_shell` 跑 `sleep 20`，中途按 Ctrl+C，看到 `（已中断本回合）`；接着再问一句，正常回答，没有 400
- [x] 手动验证：让模型用 `edit_file` 改一个临时文件的一行，其他内容不变
- [x] `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 全部通过
- [x] 完成后把本卡和 `STATE.md` 的状态改成 `done`

## 测试命令

```bash
uv run pytest
uv run ruff check .
uv run python scripts/check_tasks.py
```

## 不要做的事

- 不要做 `/clear`
- 不要用 signal 模块或线程，`except KeyboardInterrupt` 就够了
- 不要给 `edit_file` 加正则、模糊匹配、行号或多处替换参数
- 不要改 `agent.py`
- 不要 git commit，不要修改或提交 `.env`
