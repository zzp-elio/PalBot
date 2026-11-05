---
id: task-005
title: 单窗口对话历史持久化 + API 报错不崩
status: done
depends_on: [task-004]
created: 2026-11-05
---

开始前先读 AGENTS.md、STATE.md，以及 `docs/research/single-window-persistence.md` 的 §9（只取其中"追加写 JSONL + 启动时读回 + 补未配对调用"这部分，见"不要做的事"）。

## 目标

1. **持久化**：现在关掉 PalBot 再打开，之前的对话全没了。改成每个回合结束后，把这一回合新增的历史项追加写进 `~/.palbot/main.jsonl`；启动时读回来接着聊。
   - 例子：上午说"我叫大炮"并退出，下午重新打开问"我叫什么"，能答出来。
2. **补未配对的工具调用**：如果文件里某个 `function_call` 没有对应 `call_id` 的 `function_call_output`（比如程序在执行工具时被强杀），启动时补一条 output，内容为 `"工具执行被中断，没有结果"`，并且**也追加写回文件**，下次启动就不用再补。不补的话下一次请求会报 400。
3. **API 报错不崩**：现在中转站超时 / 500 / 429 / 400 时程序直接抛 traceback 退出。改成打印一行 `请求失败：{异常类型}: {信息}`，回到输入提示符，程序不退出，已有历史不丢。

## 设计（照这个做，别自己加层）

- 新建 `src/palbot/session.py`，只放三个普通函数：
  - `load_history(path: Path) -> list[dict]`：文件不存在返回 `[]`；逐行 `json.loads`，**坏行（如崩溃时写了一半的最后一行）直接跳过**；只取 `type == "item"` 的行的 `item` 字段，其他 type 忽略（给以后的 compaction 标记留位置）；最后调用 `repair_unpaired_calls`，把补出来的项追加写回文件。
  - `append_items(path: Path, items: list[dict]) -> None`：目录不存在就创建；用 `"a"` 模式打开，每项写一行 `{"type": "item", "ts": <ISO 时间字符串>, "item": <原 dict>}`，`json.dumps(..., ensure_ascii=False)`，写完 flush。
  - `repair_unpaired_calls(history: list[dict]) -> list[dict]`：找出没有对应 output 的 `function_call`，为每个生成 `{"type": "function_call_output", "call_id": ..., "output": "工具执行被中断，没有结果"}`，**追加到 history 末尾**，并返回这些新项（调用方决定是否写盘）。task-006 的 Ctrl+C 也会复用它。
- 文件路径：默认 `~/.palbot/main.jsonl`，可用环境变量 `PALBOT_SESSION_PATH` 覆盖。在 `cli.py` 里读取即可，不要改 `Config`。
- `cli.py`：
  - 启动时 `history = load_history(path)`，并打印 `已读取 N 条历史（path）`。
  - 每个回合：记下 `start = len(history)`，追加用户消息，调用 `agent_loop`；用 `try/except openai.APIError` 捕获报错并打印 `请求失败：...`；在 `finally` 里 `append_items(path, history[start:])`。这样无论成功还是报错，这一回合已产生的项都会落盘。
- `agent.py` **不改**：存储不进 agent loop。
- 已知取舍：每回合结束才写盘，进程被强杀时会丢失当前这一回合，可以接受。

## 要创建或修改的文件

```
src/palbot/session.py   （新建）
src/palbot/cli.py
tests/test_session.py   （新建）
.env.example            （加一行注释说明可选的 PALBOT_SESSION_PATH）
docs/tasks/task-005.md
STATE.md
```

## 验收标准

- [x] `tests/test_session.py`（全部用 `tmp_path`，不碰真实的 `~/.palbot`），只写这 4 个测试：
  - 文件不存在时 `load_history` 返回 `[]`
  - `append_items` 后再 `load_history`，内容与原 dict 相同（含中文）
  - 最后一行是坏 JSON 时被跳过，前面的正常读回
  - 有未配对的 `function_call` 时，`load_history` 返回的末尾有补出的 output，且再读一次文件不会重复补
- [x] 手动验证：聊一句后 `/exit`，重新运行 `uv run palbot`（或项目现有的启动方式），模型记得上一句
- [x] 手动验证：把 `.env` 里的 `PALBOT_BASE_URL` 临时改成错误地址运行一次，看到 `请求失败：...` 且程序没退出（验证完改回来，**不要提交 .env**）
- [x] `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 全部通过
- [x] 完成后把本卡和 `STATE.md` 的状态改成 `done`

## 测试命令

```bash
uv run pytest
uv run ruff check .
uv run python scripts/check_tasks.py
```

## 不要做的事

- 不要做 `/clear`、reset 标记、压缩（compaction）、多会话 / 会话选择、header 行、SQLite（已决定现阶段不做 `/clear`）
- 不要加类、Protocol、dataclass、依赖注入或配置开关；`session.py` 里就是三个函数
- 不要改 `agent.py` 和现有测试
- 不要自己写重试逻辑（OpenAI SDK 默认已重试 2 次）
- 不要 git commit，不要修改或提交 `.env`
