---
id: task-013
title: 回合级原子落盘、消息 ID 剥离与流装配模块抽离
status: done
depends_on: [task-010, task-011, task-012]
created: 2026-11-06
---

开始前先读 AGENTS.md、STATE.md、`docs/tasks/task-010.md`，以及 `src/palbot/agent.py`、`src/palbot/cli.py`、`src/palbot/session.py`、`tests/test_agent.py`。

## 为什么做

1. **破坏回合原子性（Turn Atomicity）的隐患**：
   目前代码在收到 `message` 的 `output_item.done` 时，如果前面没有调用，就立刻调用 `on_item` 写入磁盘。如果紧接着流在传输中途断开（Ctrl+C、断网、中转站抛异常、incomplete），磁盘上就已经留下了半截回合记录。下次启动恢复时，这些半截数据可能破坏对话完整性。必须做到：**流传输期间只在内存中组装并实时更新 UI，流正常成功（`response.completed`）或明确中断时，才一次性将整理好的合法项原子落盘。**
2. **未剥离 Message ID 引发的网关报错风险**：
   目前 `to_wire` 只去掉了 `reasoning` 的 `id`，未去掉 `assistant message` 的 `id`。在实践中（见 Hermes 和 Pi 的工业经验）：
   - OpenAI 官方网关会做**父子配对校验（Pairing Validation）**，回传带有 `msg_*` 的 ID 但缺失/裁剪了前置 `rs_*` 时必报 400；
   - 第三方代理池在切换账号或重连时，带着旧连接的 `msg_*` ID 会报 `401/400 connection-scoped` 校验错误。
   剥离 message 的 `id`，使其成为纯净的标准无状态消息，100% 杜绝因 ID 校验引发的崩溃。
3. **架构解耦与防止模块臃肿（高内聚、低耦合）**：
   `agent.py` 目前已超 300 行，将“SSE 事件解复用、UI 回调驱动、pending 状态机、中断装配”与“Agent 调度主循环”全部揉在一起。需要将流事件装配逻辑独立抽取为 `src/palbot/stream.py`，使 `agent.py` 专注负责调度。

## 设计细节

### 1. 独立抽取 `src/palbot/stream.py`（TurnAssembler）
实现一个纯内存的流装配器类（`TurnAssembler`），无文件 I/O，不碰磁盘：
- **职责**：
  1. 消费 Responses API 的流事件；
  2. 驱动 UI 回调：`on_delta`（实时增量打字）、`on_text`（单条 message 完成通知）、`on_reasoning_summary`（思考摘要完成通知）；
  3. 维护本回合的内存状态机：收集已收到 `output_item.done` 的完整 items、暂存未完成的 `partial_text`、记录 `response.completed` 状态与 token 缓存统计；
  4. 产出结算结果：
     - 若成功完成（`completed=True`）：产出权威的本回合完整 item 列表（供 agent_loop 批量落盘）以及待执行的 `function_call` 列表；
     - 若中途被打断（`completed=False` 或捕获异常）：执行安全收尾（`settle_interrupt`），产出本回合合法的残留消息列表。

### 2. 收集用 `output_item.done`，提交（落盘）用 `response.completed`
- **为什么数据源必须用 `output_item.done` 里的 `event.item`**：
  服务端发出的 `done` 是官方权威快照，包含完整的 `content` 数组、完整的思考 `summary`、完整的工具 `arguments` 以及完整的加密密文 `encrypted_content`。比客户端手工拼装更可靠、更贴合规范。
- **为什么落盘调用（`on_item`）必须等 `response.completed`**：
  只有收到 `completed`，才代表服务端确认整次回合全部吐完且无截断。此时才遍历本回合收集的所有 items，一次性追加进 `history` 并调用 `on_item` 写盘。

### 3. 流中断时的安全闭合（Settle Interrupt）
在捕获 `KeyboardInterrupt`、`openai.APIError` 或未收到 `completed` 流提前结束时：
- **彻底丢弃推理项（`reasoning`）**：因为发生打断后，该思维链与其后的实际行动已经脱节，回传残破 R 会 100% 触发 400 `invalid_encrypted_content` 或未闭合报错。
- **彻底丢弃未执行的 `function_call`**：调用未曾执行，不落盘最干净，避免留下无配对结果的悬空调用。
- **保留人类可见的文本**：
  - 本回合已经收到 `done` 的 `message`（如中途的 commentary 或中间回复）正常保留；
  - 打断时正在打字的 `partial_text`，包装为一条合法消息：
    `{"role": "assistant", "content": partial_text, "interrupted": True}`。
- 将上述清洗闭合后的消息批量一次性写入磁盘（`on_item`）。模型在下一轮只会看到“我上一句话说到一半被用户打断了”，自然平滑地衔接下一轮对话。

### 4. Wire ID 双剥离（`to_wire`）
在发送给 API 之前（`to_wire`）：
- 剔除本地字段（`interrupted` 等）；
- 若 `type == "reasoning"`，移除 `id` 字段；
- 若 `type == "message"`，移除 `id` 字段。
保留 `role`、`content`、`status`、`phase` 等语义字段，消除官方配对校验和代理连接绑定风险。

## 要创建或修改的文件

- **创建**：`src/palbot/stream.py`（定义 `TurnAssembler` 及流事件处理逻辑）
- **修改**：`src/palbot/agent.py`（使用 `TurnAssembler`，移除内部混杂的流解析细节，改造 `to_wire` 支持 message ID 剥离，流正常结束或中断时统一批量落盘）
- **新增测试**：`tests/test_stream.py`（专门针对流装配、事件分发、正常 completed 收集、异常中断丢弃 R 的纯单元测试）
- **修改测试**：`tests/test_agent.py`（适配批量落盘与 ID 剥离的断言）

## 验收标准

1. **ID 剥离**：`to_wire` 转换后，`reasoning` 和 `assistant message` 都不含 `id` 字段。
2. **原子落盘**：在模拟流产生事件期间，`on_item` 不被调用；唯有收到 `response.completed` 事件后，才批量调用 `on_item` 落盘。
3. **中断安全**：模拟流在输出中途抛出异常或 Ctrl+C 时：
   - 磁盘和 `history` 中**绝对不含**本回合的 `reasoning` 项；
   - 磁盘和 `history` 中**绝对不含**未执行的 `function_call` 项；
   - 若有已输出的文字或 `partial_text`，以闭合的 assistant 消息落盘。
4. **解耦检查**：`src/palbot/stream.py` 独立自洽，不依赖 `session.py` 或磁盘写操作。
5. **回归测试**：运行 `uv run pytest` 全绿，`python3 scripts/check_tasks.py` 一致性检查通过。

## 不要做的事

- 不要引入复杂的第三方状态机框架，用简单明了的 Python 类或函数实现。
- 不修改 `.env`。
- 不影响现有输入队列插话（`drain_steer`）与工具执行打断逻辑。

## 测试命令

- `uv run pytest`
- `uv run ruff check .`
- `python3 scripts/check_tasks.py`

## 备注

- 抽离出 `src/palbot/stream.py`（`TurnAssembler`），`agent.py` 代码行数从 304 行下降到 225 行。
- 41 个单元测试全部通过，覆盖了原子落盘验证、ID 双剥离验证、RMMM 多消息中断丢弃 R 保留 M 的验证。
