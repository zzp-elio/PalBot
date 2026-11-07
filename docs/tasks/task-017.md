---
id: task-017
title: 基于活跃槽位锁与异槽缓冲的终端流式防交错渲染
status: done
depends_on: [task-014, task-016]
created: 2026-11-06
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

1. **终端单光标下的交错渲染灾难（痛感先行）**：
   在纯终端命令行（CLI）中，标准输出只有一个物理光标（单向追加写 `sys.stdout`）。
   虽然在 task-014 中我们实现了数据落盘层的槽位保序（`OutputSlot` + 升序重排），但在**实时流式打字渲染**阶段，目前 `TurnAssembler.feed()` 在收到 `response.output_text.delta` 时是无条件立即调用 `on_delta` 打印到屏幕的。
   一旦服务端同时并发吐出不同 `output_index` 的正文分片（例如多消息生成时 slot 0 与 slot 1 交替推字），或者网络抖动导致不同 item 的增量片段交错到达，终端屏幕上的字符会直接交替拼接（如“你世好界”），造成惨烈的视觉乱码；同时全局累加的 `partial_text` 也会被瞬间污染，使异常中断时保存的历史消息变成无意义拼盘。
2. **轻量 CLI 与重量级 TUI 的架构取舍**：
   业界像 Pi、OpenCode、Nanobot 等项目在全屏交互模式下依赖了重量级的虚拟 DOM / 组件树系统（如每个 item 独立为一个 UI 组件，在虚拟画布上局部重绘）。但 PalBot 的定位是跑在本地的轻量级单窗口秘书，遵循“能少就少、不提前搭别墅骨架”的原则，绝不能为了解决交错而引入重型全屏 TUI 框架。我们需要在原生 CLI 的约束下，设计出一套极简、自包含且工业级稳定的防交错渲染机制。

## 参考的 OSS 实现

1. **`pi` (`/Users/zzp/zzp/oss-ref/pi`)**：
   - 源码位置：`packages/ai/README.md` (L756) & `packages/ai/src/api/openai-responses-shared.ts` (L676-L726)
   - 核心洞察：Pi 官方明确警告 *“Streaming events for different content blocks are not guaranteed to be contiguous... Providers may emit deltas interleaved... Consumers must use contentIndex to associate each delta with its block.”*
   - 核心做法：在非全屏的命令行 `print-mode.ts` 下，严禁多光标并写；每个 delta 必须携带 `contentIndex`，非当前块的数据绝不直接冲向终端标准输出。
2. **`opencode` (`/Users/zzp/zzp/oss-ref/opencode`)**：
   - 源码位置：`packages/tui/src/mini/stream-v2.fragment.ts`
   - 核心做法：引入 `FragmentReconciler`（分片重对齐器），每个流式片段由独立的 `FragmentRef` 标识，增量仅写入对应分片的独立局部 buffer，渲染输出严格按照逻辑分块（Logical Document Block）的顺序原子提交。
3. **`hermes-agent` (`/Users/zzp/zzp/oss-ref/hermes-agent`)**：
   - 源码位置：`agent/stream_single_writer.py` & `tests/hermes_cli/test_stream_partial_line_flush.py`
   - 核心做法：
     - **Single-Writer Stream Fence（单写者流栅栏）**：同一时刻只授权唯一的活跃流写入终端；
     - **逻辑行/块级缓冲（Line-Buffered Streaming）**：未成块的零散片段暂存在缓冲区中，绝不交织喷出；在块闭合时才整块 flush。

## 如何做（技术实现）

```mermaid
flowchart TD
    Event["收到流增量 delta (携带 output_index)"] --> Check{"output_index == active_render_slot ?"}
    Check -- "是 (属于当前活跃槽)" --> Direct["立即触发 UI 回调 (逐字打印到终端)"]
    Check -- "否 (属于未激活或异槽)" --> Buffer["暂存入 slot.pending_buffer (不扰乱屏幕光标)"]
    
    ItemDone["当前活跃槽收到 output_item.done"] --> Seal["当前段落收口换行，释放活跃锁"]
    Seal --> FlushCheck{"后续槽位是否有 pending_buffer ?"}
    FlushCheck -- "有" --> Flush["按 output_index 升序将 pending_buffer 顺次打印到终端"]
    Flush --> Handover["将活跃锁顺延移交至下一槽位"]
    FlushCheck -- "无" --> Idle["等待下一事件到达并竞争活跃锁"]
```

### 1. `TurnAssembler` 增加活跃渲染锁与异槽缓冲（`src/palbot/stream.py`）
- 在 `OutputSlot` 数据类中新增字段：
  - `pending_buffer: str = ""`：暂存因避让活跃槽而尚未输出给终端的文字。
- 在 `TurnAssembler` 中增加活跃渲染槽状态：
  - `self.active_render_slot: int | None = None`
- 增量接收逻辑（`feed` 中的 `output_text.delta`）：
  - 若 `self.active_render_slot is None`：将当前 `output_index` 设为 `active_render_slot`；
  - 若 `output_index == self.active_render_slot`：
    - 更新 `slot.text_buffer += delta`；
    - 直接触发 `self.on_delta(delta)` 供终端流式打印；
  - 若 `output_index != self.active_render_slot`（检测到交错事件）：
    - 仅更新 `slot.text_buffer += delta` 和 `slot.pending_buffer += delta`；
    - **严禁**在此刻调用 `on_delta`，彻底避免字符穿插打架。
- 槽位闭合与排空逻辑（`feed` 中的 `output_item.done`）：
  - 当 `output_index == self.active_render_slot` 的 item 完成时：
    - 释放锁：`self.active_render_slot = None`；
    - 检查其余槽位中是否存在 `pending_buffer`；
    - 若存在，按 `output_index` 升序找到下一个有缓冲的槽位：
      - 将其设为新的 `active_render_slot`；
      - 一次性将其 `pending_buffer` 通过 `on_delta` 吐出（并清空 `pending_buffer`）；
      - 若该槽位此前已收到 `done`，则顺次继续处理下一个槽位。
- 中断结算逻辑（`settle_interrupt`）：
  - 弃用单变量 `self.partial_text` 全局累加，改为从各 `slots[i].text_buffer` 升序提取半截文本，避免交错状态下中断导致的文本串味。

### 2. 回归与异常防御
- 在流正常结束（`response.completed`）时，再次检查并排空所有残余的 `pending_buffer`（兜底保证绝不丢字）。

## 要创建或修改的文件

- **修改**：`src/palbot/stream.py`（实现 `OutputSlot.pending_buffer`、活跃槽位锁及交错缓冲排空状态机）
- **修改测试**：`tests/test_stream.py`（补充针对流式增量交叉到达但终端回调严格成块输出的单测）
- **修改测试**：`tests/test_stream_lifecycle.py`（补充极端交错 delta 场景下的打断与结算集成测试）

## 验收标准

1. **防交错字符打架**：向 `TurnAssembler` 交叉输入不同槽位的 delta（例如 slot 0 吐 "A", slot 1 吐 "B", slot 0 吐 "C", slot 1 吐 "D"）：
   - `on_delta` 接收到的序列必须严格保持为 `"A" -> "C"`（完整属于 slot 0），待 slot 0 完成后，再顺序输出 `"B" -> "D"`（完整属于 slot 1）；
   - 终端绝不允许出现 `"A" -> "B" -> "C" -> "D"` 的串味交织。
2. **完整性与零丢字**：所有分片的文字在最终交付时（`done_items` 与 terminal output）100% 完整，字数与内容完全一致。
3. **中断隔离性**：在两槽交错期间按 Ctrl+C 中断，提取的 interrupted 消息按槽位清晰切分，不发生跨 slot 字符粘连。
4. **测试与质量**：`uv run pytest` 全绿，`uv run ruff check .` 零告警，`python3 scripts/check_tasks.py` 一致性校验通过。

## 不要做的事

- 不要引入 React/Ink、Textual 或 curses 等重型全屏 TUI 框架，用纯 Python 状态机保持百行内轻量设计。
- 不修改 `.env`。

## 备注

- 此设计吸收了 Pi 的 Slot 标记思想与 Hermes 的 Single-Writer 隔离原则，用约 20 行极简的状态锁逻辑彻底解决了命令行单光标下的渲染交错隐患。
- 依赖 task-016（逐字推理摘要过渡）收口后开工。
