---
id: task-016
title: 逐字流式显示推理摘要与终端平滑过渡
status: done
depends_on: [task-014]
created: 2026-11-06
---

开始前先读 AGENTS.md、STATE.md，以及 `src/palbot/stream.py`、`src/palbot/cli.py`、`src/palbot/agent.py`、`tests/test_stream.py`。

## 为什么做

1. **思考过程无流式反馈的假死感（痛感先行）**：
   当前模型（如 `gpt-4o`、`o3-mini`、`deepseek-r1` 等）在回答前通常会进行几秒甚至十几秒的思考（Reasoning / Thinking）。目前 `stream.py` 内部只监听了正文的 `response.output_text.delta`，对推理过程完全不监听增量，而是死等到 `output_item.done` 到达后才一次性 `print(f"  [思考] {s}")`。
   用户在终端前等待时没有任何动态反馈，体感宛如“网络卡死”或“程序无响应”；几秒后突然整大屏文字刷屏弹出来，严重破坏了流式交互的呼吸感与即时感。
2. **正文与思考排版粘连的渲染隐患**：
   在命令行终端中，逐字流式打印使用 `end="", flush=True`，光标停留在文字尾部。若思考流结束时未做闭合换行，或者正文收到首字时未作换行隔离，接下来的 `PalBot> ` 正文或 `  [工具]` 前缀会尴尬地直接粘在思考摘要的屁股后面，导致终端界面错乱排版。

## 参考的 OSS 实现

1. **`pi` (`/Users/zzp/zzp/oss-ref/pi`)**：
   - 源码位置：`packages/ai/src/api/openai-responses-shared.ts` (L677-L705)
   - 核心做法：
     - 同时监听 `response.reasoning_summary_text.delta`（Responses API 官方思考摘要流事件）以及 `response.reasoning_text.delta`（兼容某些自建网关或模型直接透传原始思考文本的事件）；
     - 将增量统一归入当前槽位，通过 `thinking_delta` 向渲染层实时分发；
     - 遇到 `reasoning_summary_part.done` 或思考结束时，主动追加换行隔离符。
2. **`comma` (`/Users/zzp/zzp/oss-ref/comma`)**：
   - 源码位置：`systems/apps/salix_llm/lib/salix_llm/provider_config.ex`
   - 核心做法：明确将 Responses API 的 `reasoning_summary_text.delta` 归类为“公共思考流”，与普通文本同等享受实时流式刷屏待遇，并在流切至消息正文时平滑转移渲染状态。

## 如何做（技术实现）

```mermaid
sequenceDiagram
    participant API as OpenAI Responses API
    participant Assembler as TurnAssembler (stream.py)
    participant CLI as 终端渲染 (cli.py)

    Note over Assembler: 1. 思考增量流出
    API->>Assembler: response.reasoning_summary_text.delta ("正在分析...")
    Assembler->>CLI: on_reasoning_delta("正在分析...")
    Note over CLI: 首个字词打印前缀: "  [思考] "<br/>后续字词: print(delta, end="", flush=True)

    Note over Assembler: 2. 思考闭合或切至正文
    API->>Assembler: response.output_item.done (reasoning)
    Assembler->>CLI: 思考结束信号 (若在打思考字，打一个 print() 换行)

    Note over Assembler: 3. 正文增量流出
    API->>Assembler: response.output_text.delta ("你好！")
    Assembler->>CLI: on_delta("你好！")
    Note over CLI: 换行后干净打印: "PalBot> 你好！"
```

### 1. `TurnAssembler` 增加推理增量事件解复用（`src/palbot/stream.py`）
- `TurnAssembler` 构造函数接收 `on_reasoning_delta: Callable[[str], None] | None = None`；
- 在 `feed(event)` 中增加对两个增量事件的拦截：
  - `response.reasoning_summary_text.delta`
  - `response.reasoning_text.delta`
- 提取 `delta`，暂存到对应 slot，若 `on_reasoning_delta` 存在则即时触发；
- 保留 `on_reasoning_summary` 接口或将其改造为闭合时的通知。

### 2. `agent_loop` 透传推理流式回调（`src/palbot/agent.py`）
- 在 `agent_loop` 参数中新增 `on_reasoning_delta: Callable[[str], None] | None = None`；
- 实例化 `TurnAssembler` 时注入 `on_reasoning_delta`，保持高内聚低耦合。

### 3. `cli.py` 终端渲染状态机维护（`src/palbot/cli.py`）
在 CLI 中维护 `reasoning_streaming` 状态：
- 当 `on_reasoning_delta(delta)` 触发：
  - 若 `not reasoning_streaming`：先打印 `  [思考] `，置 `reasoning_streaming = True`；
  - 打印 `delta`（`end="", flush=True`）；
- 当思考结束或正文 `on_delta` / `on_text` 到达时：
  - 若 `reasoning_streaming` 为 True：输出换行 `print()` 并重置 `reasoning_streaming = False`；
  - 随后正常输出 `PalBot> ` 及正文字词。

## 要创建或修改的文件

- **修改**：`src/palbot/stream.py`（增加推理流事件处理与 `on_reasoning_delta` 回调）
- **修改**：`src/palbot/agent.py`（透传 `on_reasoning_delta`）
- **修改**：`src/palbot/cli.py`（实现终端 `[思考]` 前缀、逐字刷屏与自动换行状态机）
- **修改测试**：`tests/test_stream.py`（补充对 `reasoning_summary_text.delta` 与 `reasoning_text.delta` 流式回调的单元测试）
- **修改测试**：`tests/test_cli.py`（适配新增流式回调）

## 验收标准

1. **推理逐字流式**：向 `TurnAssembler` 输入 `response.reasoning_summary_text.delta` 时，`on_reasoning_delta` 被同步多次触发，增量内容完整传递。
2. **多网关事件兼容**：向 `TurnAssembler` 输入 `response.reasoning_text.delta` 时，同样能触发 `on_reasoning_delta`。
3. **排版防粘连**：思考增量输出后紧接正文时，正文 `PalBot> ` 在新的一行打印，不与思考文字混在同一行。
4. **回归检查**：`uv run pytest` 全绿，`uv run ruff check .` 零告警，`python3 scripts/check_tasks.py` 检查通过。

## 不要做的事

- 不要把思考内容写入持久化历史或会话文件（历史文件只存闭合后的标准 item，不存临时渲染状态）。
- 不要为思考流引入额外的复杂富文本渲染库（如 rich 的复杂 live table），保持极简轻量打印。

## 备注

- 此改动完成后，`STATE.md` 路线图中的 `- 以后再做：逐字显示推理摘要` 即可顺利完成并移入正式历史。
