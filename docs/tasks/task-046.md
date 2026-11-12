---
id: task-046
title: 插话把附件一起交给模型
status: done
depends_on: [task-045]
created: 2026-11-12
---

开始前先读 AGENTS.md 和 STATE.md。

> 来源：[task-042](task-042.md) 第 4 条（S14）。用户 2026-11-12 决定要做：PalBot 是多模态的，插话不只是插文字。
> 不新建决定。只打通插话通路上的附件，不改空闲发送、不改审批、不改沙箱。

## 为什么做

Agent 空闲时，用户附上图片或音频再发送，模型能看到文件。Agent 正在思考或跑命令时，同一条带附件的插话会丢掉文件：附件已从托盘清空，队列只收下文字；如果只发了文件没打字，模型收到的只是文件名（如 `photo.png`）。日志会记 `input.attachment_dropped`，界面上不一定看得出。根因是 `input_queue` 和 `drain_*` 只传字符串，忙碌通路用文件名拼成的句子代替了附件本身。

## 参考的 OSS 实现

无需新查完整产品。对齐本项目已有的双篮子设计（[task-029](task-029.md)）：附件和文字分开存放，发送时用 `create_multimodal_message` 组装，不要把文件名拼进字符串充数。当前空闲发送已经走这条路（`tui.py` 里 `pending_attachments` 取出后调用 `create_multimodal_message`）；插话和回合结束后的排队输入应与之相同。

## 如何做（技术实现）

1. 在 `input.py` 增加一个小的结构化条目（例如 dataclass，字段为 `text: str` 和 `attachments: list[Path]`）。队列可以同时接受该类型、普通 `str`（兼容 CLI 从 stdin 读入的行）和 `None`（EOF）。
2. 修改 `drain_queue_steer` 和 `drain_queued_inputs`：返回结构化条目列表，而不是只返回字符串。**只有文字、没有附件的空条目才丢掉**；没有文字但有附件的必须保留。
3. TUI 忙碌插话（`tui.py` 中 `is_busy` 分支，约 1036 行一带）：把文字和附件一起入队，不再记录 `reason="interjection"` 的 `input.attachment_dropped`，不再用 `" ".join(p.name for p in attachments)` 代替文件。插话卡片可以显示文字和文件名，但文件必须进入后续模型输入。
4. TUI 的 `drain_steer` 以及回合结束后的 `_on_turn_completed` 排队消费：有附件时调用已有的 `create_multimodal_message(text, attachments=...)`，与空闲发送同一条路，再写入 history 和会话文件。
5. `agent_loop` 的 `drain_steer` 若目前只能插入纯文字用户消息，改为能把带附件的用户项写入 history（同样用 `create_multimodal_message`）。不要在核心循环里把附件丢掉。
6. CLI 仍然只入队文字，行为不变。

行号以实施时的代码为准。

## 要创建或修改的文件

- `src/palbot/input.py`、`src/palbot/tui.py`；若 `drain_steer` 的约定要变，则改 `src/palbot/agent.py` 以及 CLI 里对应的调用处（`src/palbot/cli.py`），使 CLI 纯文字行为不变。
- `tests/test_tui.py`，必要时 `tests/test_input.py` 或 `tests/test_agent.py`。
- `STATE.md`（本卡状态）。不新建决定。若 `docs/guide/03-async-input-steer.md` 写死了「队列只装字符串」，同步改一句。

## 验收标准

1. TUI 测试（参考已有 `tests/test_tui.py` 的附件与插话测试）：Agent 忙碌时发送带图片（或音频）的插话，附带或不附带文字都行；模型拿到的用户消息是多模态的，包含该文件，而不是只有文件名字符串。托盘已清空（与现在一样，表示已发送，不是丢了）。
2. 只发附件、不打字的插话：模型能看到文件；不会只收到 `photo.png` 这种名字。
3. 纯文字插话行为与现在一致。
4. 空闲时带附件发送的行为不变。
5. 不再对成功入队的插话附件打 `input.attachment_dropped`（组装失败仍可记警告）。
6. CLI 的纯文字插话和退出命令仍可用。
7. `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 通过；`git diff --check` 无问题。

## 不要做的事

- 不要改空闲发送的组装方式，不要改审批、沙箱、权限模式。
- 不要把附件重新编码成一段特殊文本让模型「猜」那是文件；必须走已有的多模态消息。
- 不要做插话持久化（路线图上另有「以后再做」）。
- 不要改 Telegram 或其他尚未落地的渠道。

## 备注

- 讨论结论：值得做，因为插话不仅是插文字，PalBot 是多模态的。
- 实施时注意 `drain_steer` 在工具调用之间把插话写入 history 的那条路径，和回合结束后 `_on_turn_completed` 消费队列的那条路径，两条都要带上附件。
- `tests/test_cli.py` 同步更新队列契约断言，核对 stdin 的多行和 EOF 行为。
- 验收 1–2：用 TUI 和假模型分别验证工具批次后、回合结束后两条通路，带字和纯图片都在请求中生成图片数据，托盘清空，会话写入图片引用。
- 验收 3–6：纯文字仍在工具结果后合并，空闲时原有双篮子测试通过，成功插话未记丢弃警告，CLI 排队文字、/exit、/quit 和 EOF 测试通过。组装失败记录警告，有文字时保留文字。
- 验收 7：pytest 372 项通过，Ruff、check_tasks 和 git diff --check 通过。
