---
id: task-030
title: TUI 渲染引擎重构：卡片生命周期密封、富文本防穿透与流式解耦优化
status: done
depends_on: [task-029]
created: 2026-11-09
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

在当前 TUI 渲染架构（`src/palbot/tui.py`）中，推理思考模块（ReasoningCard）与流式消息文本（AssistantMessageCard）存在多处系统级渲染缺陷：

1. **Rich Markup 标签吞噬与解析崩溃（痛感现场）**：
   `ReasoningCard` 和 `AssistantMessageCard` 在流式增量刷新（`append_delta`）时，直接把大模型生成的原始未经转义的 Markdown/代码文本通过 `f"{PALBOT_BADGE}\n{self.text_buffer}"` 传给 Textual 的 `Static.update(renderable)`。
   - 当模型输出代码类型如 `list[int]`、数组下标 `arr[0]`、数学区间 `[0, 1]` 或 Markdown 链接 `[label](url)` 时，Rich Markup 解析器会将其误判为格式样式标签并静默吞除，导致关键字符神秘失踪；
   - 当模型输出以斜杠开头的路径如 `[/tmp/test]` 时，Rich 会认为这是闭合标签且未找到开启标签，当场抛出 `MarkupError` 异常，导致 TUI 白屏或局部渲染瘫痪。
2. **卡片生命周期未解绑导致的跨轮串用与时序倒流（痛感现场）**：
   PalBot 属于“等流接收完再执行 tool call”的完流原子执行派。但在当前实现中，`self._current_assistant_card` 与 `self._current_reasoning_card` 在单项完成（`_handle_text_done` / `_handle_reasoning_done`）时**完全没有解绑置空**，直到整个 turn 完全收尾才释放：
   - 当任务触发工具调用时：Round 1 模型输出过渡说明（commentary）并调用工具；工具卡片被挂载在下方；
   - 进入 Round 2，模型接收到工具结果输出最终答复；此时由于指针未清空，**最终答复被直接追加到了工具卡片上方的 Round 1 卡片中**！
   - 现象：最终答案离奇瞬移到了工具上方，工具下方一片空白，视觉时间线彻底颠倒混乱。同理，第二轮的推理思考也会错误追加到第一轮思考卡片中，并把已完成的状态强行打回“正在推理中”。
3. **缺乏节流汇聚导致 $O(N^2)$ 计算与 UI 输入卡死**：
   流式 API 每秒吐出数十上百个极小的 token delta（1~2 字符），TUI 对每个 delta 都在 UI 线程对越来越长的整个缓冲区做全量重新重绘，并在每次重绘后强行调用 `scroll.scroll_end()`。长文本下二次方计算量让 UI 消息队列严重积压，导致打字延迟、插话无响应，同时粗暴抢夺用户的滚动翻阅权限。
4. **思考过程无折叠全屏霸屏**：
   大模型 CoT 思考过程极长（几百行），卡片缺乏折叠与收折机制，铺满全屏将正文挤出视口，破坏人机对话体验。

## 参考的 OSS 实现

在设计本方案前，深入调研了 `/Users/zzp/zzp/oss-ref/` 下成熟开源项目的机制。尤其明确区分了流派差异：**不采用 Codex 与 OpenCode 的边收边执行（Eager Execution）模式，而是对齐完流执行派（Pi、Hermes-Agent、Nanobot）的前端解耦实践**：

1. **`hermes-agent` (`/Users/zzp/zzp/oss-ref/hermes-agent`)**：
   - **阶段密封段落（Interim-Sealed Segments）**：
     [`ui-tui/src/app/turnController.ts#L714-L728`](file:///Users/zzp/zzp/oss-ref/hermes-agent/ui-tui/src/app/turnController.ts#L714-L728) 明确规范：在工具调用或单项完成的 interim 边界处，对已有段落立即进行 Seal（密封固化）；后续生成无论属于哪一轮，都必须开启全新的独立 segment，绝不跨越边界向前篡改历史段落。
2. **`nanobot` (`/Users/zzp/zzp/oss-ref/nanobot`)**：
   - **时间切片节流（STREAM_FLUSH_MS = 32ms）**：
     [`nanobot/tui/src/rendering/transcript.ts#L68-L72`](file:///Users/zzp/zzp/oss-ref/nanobot/tui/src/rendering/transcript.ts#L68-L72) 核心注释指出：
     *“Re-parsing the entire Markdown buffer for every provider token turns long answers into quadratic work without producing any additional visible frames. Paint the first token immediately, then coalesce subsequent deltas to the renderer cadence.”*
     采用 30ms~50ms 级别的时间切片汇聚（Coalescing），将高频 delta 合并刷新，消灭 $O(N^2)$ 运算；
   - **样式与文本物理隔离**：绝不裸拼未转义的模型生成文本进格式化模板。
3. **`pi` (`/Users/zzp/zzp/oss-ref/pi`)**：
   - **单向递增卡片流与解绑**：
     每个 output_item 在完成时即解绑状态机指针，后续事件自然触发新卡片构建，保证时间线的纯单向性。

## 如何做（技术实现）

本任务完全内聚在前端表现层（`src/palbot/tui.py`），保持与底层核心逻辑（`agent.py`、`stream.py`）的清晰解耦，不改动上游协议，不增加多余抽象层：

### 1. 卡片生命周期密封与句柄即时解绑（Seal & Decouple）
- 在 `_handle_text_done(self, text: str, phase: str | None)` 中：
  - 调用 `self._current_assistant_card.mark_completed(text)`；
  - **关键点**：立即将 `self._current_assistant_card = None` 解绑置空！
- 在 `_handle_reasoning_done(self)` 中：
  - 调用 `self._current_reasoning_card.mark_completed()`；
  - **关键点**：立即将 `self._current_reasoning_card = None` 解绑置空！
- 在 `_on_turn_completed(self)` 中同样保证双指针复位为 `None`；
- 当进入下一轮模型响应（Round 2）产生新的 delta 时，由于指针已为 `None`，TUI 自然会在工具调用/结果卡片下方挂载全新的卡片，从机制上彻底根治时序倒流与内容串用。

### 2. 富文本防穿透与物理隔离（Rich Markup Escape / Text Assemble）
- **`ReasoningCard` 改造**：
  - 严禁 `f"{tag}\n[dim]{content}[/dim]"` 形式的裸字符串拼接；
  - 对动态 `content` 显式调用 `rich.markup.escape(self.text_buffer)`，或者直接构造 `rich.text.Text` 节点组装，将标记标签与用户/模型内容物理隔离；
  - 在 `extract_text_content` 恢复历史与普通卡片显示时，凡包含动态文本处均做转义保护，彻底消除 `MarkupError` 崩溃与 `[int]` 等类型标签被吞。
- **`AssistantMessageCard` 改造**：
  - 在流式 `append_delta` 期间：
    使用 `rich.markup.escape` 或 `rich.text.Text` 模式更新，避免裸露的 Markdown/代码括号被解析为非法 Rich Markup；
  - 在收口 `mark_completed` 时：
    优雅切换为 `Markdown(self.text_buffer)` 完整排版，保障最终呈现效果。

### 3. 思考卡片呈现与可交互收折（Reasoning Collapsible）
- 流式推理期间：显示琥珀黄色高亮 `⚡ 正在推理思考...` 与正在生成的思考推导；
- 推理收口密封时：
  - 默认**不折叠**（保持完整思维链内容清晰可见），标头更新为 `⚡ 推理思考完成 (N 字 · ▼ 点击收起思考)`；
  - 支持交互：用户随时可鼠标点击卡片自由收起/展开，满足需要聚焦正文时的折叠需求。

### 4. 轻量流式节流（Delta Coalescing / 30ms Throttle）
- 在 `tui.py` 内部引入微聚合：在卡片内部或分发层聚合 delta；
- 使用 Textual 的定时刷新机制（约 30ms 节流），批量刷新当前卡片，大幅减少无谓重绘与 DOM 遍历，消除长文本输出时的打字卡顿。

### 5. 智能视口跟随（Stick-to-bottom）
- 检查当前滚动条位置：当视口处于底部区域时自动跟随滚动；
- 若用户主动上滑翻看历史，停止强制滚动打扰，尊重用户的视口自由。

## 要创建或修改的文件

- 修改：`src/palbot/tui.py`（卡片生命周期密封、Rich Markup 转义隔离、思考收拢、流式节流优化、智能滚动跟随）
- 修改：`tests/test_tui.py`（补充生命周期密封、防标签吞噬、多轮工具后文本顺序、思考折叠等测试）
- 同步：`STATE.md`（挂载并维护本任务卡状态）

## 验收标准

1. **富文本转义安全验证**：
   - 模型输出包含 `list[int]`、`arr[0]`、`[0, 1]`、`[/tmp/test]` 等符号时，TUI 流式过程与完成态均不发生 `MarkupError` 崩溃；
   - 文本内容中的 `[int]`、`[0]` 不被吞除，100% 完整显示。
2. **多轮时序隔离验证**：
   - 模拟包含 Tool Call 的多轮流式交互（思考 -> commentary -> tool_call -> tool_result -> final_answer）；
   - 验证工具调用前后的文字属于不同的 `AssistantMessageCard` 实例；
   - 验证 final_answer 严格渲染在 tool_result 卡片下方，绝不追加到 commentary 卡片上；
   - 验证第二轮思考严格渲染在第一轮工具下方，绝不污染第一轮思考卡片。
3. **思考呈现与收束验证**：
   - 思考完成触发 `_handle_reasoning_done` 后，卡片状态切换为完成，默认保持完整展开状态可见，同时支持鼠标点击卡片自由收起/展开。
4. **现有测试全量回归**：
   - `uv run pytest` 全量通过；
   - `uv run python scripts/check_tasks.py` 检查通过。

## 不要做的事

- 不改动后端核心协议与 `agent.py`、`stream.py`（不破坏完流执行与回合级原子落盘架构）；
- 不引入重型外部富文本解析库或多余中间层（遵循三次法则，原生使用 Textual / Rich 能力）；
- 不做多模型或多存储的过早抽象。

## 备注

- 本任务严格聚焦于前端解耦与渲染体验优化，解决用户反馈的“推理思考模块”与“过程文本显示”两大核心痛点。
