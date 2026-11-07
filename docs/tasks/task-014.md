---
id: task-014
title: 流事件 output_index 槽位解复用与架构细粒度解耦
status: done
depends_on: [task-013]
created: 2026-11-06
---

开始前先读 AGENTS.md、STATE.md、`docs/tasks/task-013.md`，以及 `src/palbot/stream.py`、`src/palbot/agent.py`、`src/palbot/cli.py`。

## 为什么做

1. **防御流事件交错与网络乱序（参考 Pi 和 Hermes）**：
   目前 `TurnAssembler` 未使用事件中的 `output_index`。一旦网络发生微小抖动导致多个 item 的 `done` 乱序到达，或者并发工具调用的分片交错，会导致拼装串味或落盘顺序错乱。需要建立基于 `output_index` 的槽位隔离（Slot Demuxer），并在收流完成时按 `output_index` 严格保序。
2. **根治模块膨胀与代码耦合（Spring Boot 分层与依赖注入思想）**：
   - `cli.py` 中混杂了 60 余行后台线程与 stdin 队列操作；
   - `agent.py` 中混杂了 `to_wire`、`build_input`、`LOCAL_KEYS`、`STALE_MARKER` 等协议适配与清洗逻辑。
   需要将后台输入抽入 `src/palbot/input.py`，将协议适配抽入 `src/palbot/wire.py`，让每个模块行数控制在百行左右、职责极其纯粹。
3. **自解释与可维护性（丰富墓碑标记与必要注释）**：
   - 之前 `{"type": "reasoning_stale"}` 过于简略，日志回看时不直观。需要丰富其元数据字段（如 `reason="invalid_encrypted_content"`、时间戳说明），并在代码与数据中做到清晰的自解释。
   - 每个模块与公开函数添加清晰明确的中文注释与类型标注，写明“为什么这样设计”。

## 设计细节

### 1. 抽取 `src/palbot/wire.py`（协议适配层 / Wire Protocol Adapter）
- **职责**：将本地会话历史（Local History）转化为发给 OpenAI Responses API 的合规 wire 数据。
- **内容**：
  - `LOCAL_KEYS`：本地专有字段过滤（如 `interrupted`）；
  - `make_stale_marker(reason: str) -> dict`：创建自解释的推理失效墓碑，带 `reason` 等说明；
  - `to_wire(item: dict) -> dict`：单项数据清洗，剥离本地字段及 `reasoning` / `message` 的 `id`；
  - `build_input(history: list[dict]) -> list[dict]`：根据墓碑标记过滤作废推理，构造合规 API input 列表。
- **纯函数设计**：不碰任何磁盘 I/O 或网络。

### 2. 抽取 `src/palbot/input.py`（终端异步输入与插话管道 / Input Plumbing）
- **职责**：封装与终端 stdin 异步读取、线程安全队列及插话相关的底层操作。
- **内容**：
  - `input_reader(q: queue.Queue)`：持续在后台 daemon 线程读行；
  - `drain_queue_steer(q: queue.Queue)`：提取插话并检查退出命令；
  - `drain_queued_inputs(q: queue.Queue)`：回合开始时排空排队输入。

### 3. 升级 `src/palbot/stream.py`（基于 output_index 的槽位解复用 / Slot Demuxer）
参考 Pi 的 `outputSlots` 和 Hermes 的 `_settled_output`：
- `TurnAssembler` 内部使用 `slots: dict[int, dict]` 映射每个 `output_index`；
- 收到 `output_text.delta` 时，定向追加到 `slots[event.output_index]` 对应的文本缓冲区；
- 收到 `output_item.done` 时，保存到 `slots[event.output_index]`；
- 收流完成（`response.completed`）时，提取所有 items 并按 `output_index` 升序排列：
  `sorted_items = [slots[idx]["item"] for idx in sorted(slots.keys())]`；
- 中断结算（`settle_interrupt`）时，同样按 `output_index` 升序提取已完成的 message 和正在打字的 partial_text，彻底丢弃 reasoning 和 function_call。

## 要创建或修改的文件

- **创建**：`src/palbot/wire.py`（协议适配层）
- **创建**：`src/palbot/input.py`（终端异步输入与插话管理）
- **修改**：`src/palbot/stream.py`（槽位解复用与保序结算）
- **修改**：`src/palbot/agent.py`（从 wire.py 导入协议转换，瘦身专注于编排调度）
- **修改**：`src/palbot/cli.py`（从 input.py 导入输入管道，瘦身专注于命令行界面交互）
- **新增测试**：`tests/test_wire.py`（专门测试协议适配与墓碑过滤）
- **新增测试**：`tests/test_input.py`（专门测试输入队列读取与插话提取）
- **修改测试**：`tests/test_stream.py`（增加 output_index 乱序到达但最终保序排列的测试）
- **回归测试**：`tests/test_agent.py`、`tests/test_cli.py`

## 验收标准

1. **槽位隔离与保序**：当模拟流以乱序形式发出（如 `output_index: 1` 的 done 早于 `output_index: 0` 的 done 到达），`TurnAssembler` 最终产出的 items 依然严格按照 0, 1 升序排列。
2. **详细的墓碑自解释**：墓碑标记包含 `reason` 说明，`wire.py` 能正确过滤并打印自解释信息。
3. **模块解耦与瘦身**：
   - `src/palbot/` 下新增 `wire.py` 与 `input.py`；
   - `cli.py` 与 `agent.py` 大幅瘦身，代码行数显著下降；
   - 每个模块职责单一、高内聚、低耦合、依赖单向注入。
4. **注释与可读性**：所有模块、公开类与函数均包含详尽中文注释与类型标注。
5. **测试全绿**：`uv run pytest` 全绿，`uv run ruff check .` 无告警，`python3 scripts/check_tasks.py` 检查通过。

## 不要做的事

- 不要引入重量级第三方框架，用纯 Python 原生标准库保持极简与高效。
- 不修改 `.env`。

## 测试命令

- `uv run pytest`
- `uv run ruff check .`
- `python3 scripts/check_tasks.py`

## 备注

- 抽离出 `src/palbot/wire.py`（协议适配）与 `src/palbot/input.py`（异步输入管道）。
- `cli.py` 从 198 行降至 150 行，`agent.py` 从 304 行降至 190 行。
- `stream.py` 完整实现基于 `output_index` 的槽位隔离，网络乱序到达时保证升序排列。
- 墓碑标记采用自解释元数据 `{"type": "reasoning_stale", "reason": "invalid_encrypted_content"}`。
- 全仓 49 个单元测试全部通过。
