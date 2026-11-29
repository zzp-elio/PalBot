# 专题一：Responses API 流式事件解复用与装配引擎

> **文档定位**：PalBot 底层流式通信核心解析。  
> 本文以一个**覆盖“思考 ➔ 中途回复 ➔ 工具调用 ➔ 网络乱序 ➔ 中途打断”全部情况的标准端到端真实用例（Canonical Example）**为主线，逐事件剖析底层数据流转、内存插槽状态机与终端渲染逻辑。  
> **涉及核心源码**：[`src/palbot/core/stream.py`](../../src/palbot/core/stream.py)、[`src/palbot/channels/cli.py`](../../src/palbot/channels/cli.py)（CLI 渲染入口）、[`src/palbot/channels/tui.py`](../../src/palbot/channels/tui.py)（TUI 使用相同回调接口）、[`src/palbot/core/agent.py`](../../src/palbot/core/agent.py)。

---

## 1. 真实探查：用 `probe_responses_stream.py` 抓取原生事件流

在 PalBot 中，我们拒绝空中楼阁式的理论推演。仓库内置了专门的协议探查工具 [`scripts/probe_responses_stream.py`](../../scripts/probe_responses_stream.py)，可以直接向服务端发送极限探测指令，将公网 SSE 线路上推送的每一帧事件原汁原味地录制下来。

我们运行以下探查命令（涵盖“加密思考 ➔ 中途说明正文 ➔ 工具调用 ➔ 最终收尾”全流程）：

```bash
uv run python scripts/probe_responses_stream.py \
  "hey, 你能思考，然后给我发一段正文，然后再思考，然后再给我发一段正文，然后发起一个tool call，然后最后思考一下最后怎么回复我，最后回复一段正文吗？我需要的你进行真的加密思考"
```

在终端中，脚本捕获并格式化打印出的**真实物理事件流**如下：

```text
================================================================================
🚀 探查开始 | 模型: gpt-6-luna | Base URL: https://api.openlux.ai/v1
📝 测试 Prompt: hey, 你能思考，然后给我发一段正文，然后再思考，然后再给我发一段正文，然后发起一个tool call，然后最后思考一下最后怎么回复我，最后回复一段正文吗？我需要的你进行真的加密思考
⚙️ 参数: max_output_tokens=None, effort=high, summary=detailed, tools=True
================================================================================
序号  | output_index | 事件类型 (event.type)                  | 关键数据预览
--------------------------------------------------------------------------------
[000] | idx=-        | response.created                       | 
[001] | idx=-        | response.in_progress                   | 
[002] | idx=0        | response.output_item.added             | 👉 新增 Item: type=reasoning
[003] | idx=0        | response.output_item.done              | ✅ Item 完成: type=reasoning, id=rs_0153babd7dbddfce...
[004] | idx=1        | response.output_item.added             | 👉 新增 Item: type=message, phase=commentary
[005] | idx=1        | response.content_part.added            | ➕ 子级添加: content_part
[006] | idx=1        | response.output_text.delta             | 📝 文字 delta: '简'
[007] | idx=1        | response.output_text.delta             | 📝 文字 delta: '要'
[008] | idx=1        | response.output_text.delta             | 📝 文字 delta: '说明'
[009] | idx=1        | response.output_text.delta             | 📝 文字 delta: ': '
[010] | idx=1        | response.output_text.delta             | 📝 文字 delta: '我'
[011] | idx=1        | response.output_text.delta             | 📝 文字 delta: '不能'
[012] | idx=1        | response.output_text.delta             | 📝 文字 delta: '提供'
[013] | idx=1        | response.output_text.delta             | 📝 文字 delta: '或'
[014] | idx=1        | response.output_text.delta             | 📝 文字 delta: '"'
[015] | idx=1        | response.output_text.delta             | 📝 文字 delta: '加'
[016] | idx=1        | response.output_text.delta             | 📝 文字 delta: '密'
[017] | idx=1        | response.output_text.delta             | 📝 文字 delta: '"'
[018] | idx=1        | response.output_text.delta             | 📝 文字 delta: '展示'
[019] | idx=1        | response.output_text.delta             | 📝 文字 delta: '私'
...
[020] | idx=1        | response.output_item.done              | ✅ Item 完成: type=message, id=msg_0153..., status=completed
[021] | idx=2        | response.output_item.added             | 👉 新增 Item: type=function_call, name=read_file
[022] | idx=2        | response.function_call_arguments.delta | 🔧 工具参数 delta: '{"path": "tools.py"}'
[023] | idx=2        | response.output_item.done              | ✅ Item 完成: type=function_call, args={"path": "tools.py"}
[024] | idx=-        | response.completed                     | 🎉 整个 Response 流正常完成
================================================================================
📊 实测统计与分析：
1. 接收到的总事件数: 25
2. 最终结束事件: response.completed
3. output_index 推进顺序: [0, 1, 2]
✅ 本次实测中各 Item 严格按序串行抵达（无穿插）。
```

通过这一张真实终端抓包表，三个最核心的物理事实一目了然：
1. **`idx=-` 阶段（握手与收口）**：流在 `[000]` 创建、在 `[024]` 闭合，中间包裹着模型的全部产物；
2. **`idx=0` 阶段（思考推理）**：模型先产生了一个独立密文项 `type=reasoning`（带加密密文与思考摘要）；
3. **`idx=1` 阶段（过程正文）**：模型输出带 `phase=commentary` 的解释正文，并通过 `output_text.delta` 逐字推流；
4. **`idx=2` 阶段（工具调用）**：正文结束后，模型发起 `read_file` 调用，参数以 `function_call_arguments.delta` 形式输出并闭合。

---

## 2. 逐事件解密：裸跑直接处理的痛点 vs PalBot 的拦截方案

面对上述抓包结果中的每一组关键帧，如果 Agent 只是简单地把所有 delta 拼在一起、收到调用就直接执行，会引发哪些翻车灾难？PalBot 的 [`TurnAssembler`](../../src/palbot/core/stream.py) 又是如何化解的？

| 抓包事件序号与类型 | 携带数据与 output_index | 裸跑直出的灾难与痛点 | PalBot `TurnAssembler` 的核心逻辑 |
|---|---|---|---|
| **`[000]~[001]`**<br>`response.created`<br>`response.in_progress` | `idx=-`<br>会话与流元数据 | 此时客户端可能误以为没有输出，挂起超时 | 初始化内部状态，保持监听，不触发多余 UI 动作 |
| **`[002]~[003]`**<br>`output_item.added`<br>`output_item.done` | `idx=0`<br>`type="reasoning"`<br>包含 `summary` 与 `encrypted_content` | **1. 字符粘连**：思考打印完后光标停留在行末，后续正文直接连在思考后面变成一团；<br>**2. 状态污染**：若直接存入 `history`，在没有收到 completed 之前发生中断，可能留下不应回传的密文 | **1. 独立槽位**：分配 `slots[0]` 存放思考项；<br>**2. 终端平滑**：收到 `done` 时触发 `on_reasoning_done()`；<br>**3. 纯内存隔离**：此时不写盘，等待终止后结算 |
| **`[004]~[019]`**<br>`output_item.added`<br>`output_text.delta` | `idx=1`<br>`type="message"`<br>`phase="commentary"`<br>逐字 delta（'简', '要' ...） | **1. 缺少身份前缀**：用户分不清这段话是思考、还是给用户的解释、还是最终答案；<br>**2. 异槽交错灾难**：如果 `idx=1` 和其他槽位交替推字，终端出现“字字交叉打架”乱码 | **1. 槽位缓冲**：放入 `slots[1].content_parts`；<br>**2. 状态机前缀**：检测到首字，终端打印 `PalBot> ` 前缀并进入打字机流式渲染；<br>**3. 活跃槽位锁**：锁定 `active_render_slot = 1`，排斥异槽干扰 |
| **`[020]`**<br>`output_item.done` | `idx=1`<br>`status="completed"` | 传统做法此时直接落盘。若后续 `idx=2` 工具流中断，已落盘的正文无法回滚，造成状态脏写 | 固化 `slots[1].item` 权威快照，触发 `on_text()` 换行收尾，**依然只留在内存中，暂不写盘** |
| **`[021]~[023]`**<br>`output_item.added`<br>`arguments.delta`<br>`output_item.done` | `idx=2`<br>`type="function_call"`<br>`name="read_file"`<br>`args='{"path": "tools.py"}'` | **边收边执行的不可撤销副作用**：若在参数接收一半时发生网络断开或用户 Ctrl+C，已执行的本地命令无法回滚 | **不边收边执行**：不累加参数 delta；在 `output_item.done` 保存完整 `raw_call`，只有收到 completed 才允许调用工具 |
| **`[024]`**<br>`response.completed` | `idx=-`<br>`usage: {input_tokens: ...}` | 需要明确哪些项可以提交、工具何时可以执行 | **回合成功后的提交点**：<br>1. 按 0, 1, 2 升序逐条调用 `on_item` 追加完成项；<br>2. 报告缓存用量；<br>3. 将完整的 `calls` 交付给工具调度器。逐条追加不是磁盘原子事务 |

---

## 3. 内存插槽状态机流转（OutputSlot Lifecycle）

在 [`src/palbot/core/stream.py`](../../src/palbot/core/stream.py) 中，`TurnAssembler` 维护着一个纯内存的插槽字典：
```python
self.slots: dict[int, OutputSlot] = {}
```

随着抓包表中的 `[000]` 到 `[024]` 逐步到达，内存中各个插槽的数据结构演变过程如下：

```mermaid
flowchart TD
    subgraph S0["阶段 1：接收推理流 ([002] ~ [003])"]
        S0_done["slots[0] = OutputSlot(<br/>  index=0,<br/>  item_type='reasoning',<br/>  item={'type': 'reasoning', 'id': 'rs_...'},<br/>  reasoning_buffer='...'<br/>)"]
    end

    subgraph S1["阶段 2：接收正文并闭合 ([004] ~ [020])"]
        S1_done["slots[1] = OutputSlot(<br/>  index=1,<br/>  item_type='message',<br/>  item={'type': 'message', 'phase': 'commentary', ...},<br/>  content_parts=[]<br/>)"]
    end

    subgraph S2["阶段 3：工具声明闭合 ([021] ~ [023])"]
        S2_done["slots[2] = OutputSlot(<br/>  index=2,<br/>  item_type='function_call',<br/>  item={'type': 'function_call', 'name': 'read_file', ...},<br/>  raw_call=ResponseFunctionToolCall(...)<br/>)"]
    end

    subgraph Commit["阶段 4：收到 completed 后提取 ([024])"]
        Extract["sorted_indexes = sorted(self.slots.keys())  # [0, 1, 2]<br/>self.done_items = [slots[0].item, slots[1].item, slots[2].item]<br/>self.calls = [slots[2].raw_call]"]
    end

    S0 --> S1 --> S2 --> Commit
```

### 运行 `--dump-items` 查看内存闭合时的真实数据结构

运行探查脚本并带上 `--dump-items` 参数，我们能直接看到流完成时各槽位固化的权威字典：

```bash
uv run python scripts/probe_responses_stream.py --dump-items "..."
```

```json
--- output_index = 0 (type = reasoning) ---
{
  "id": "rs_0153babd7dbddfce006aeda9...",
  "type": "reasoning",
  "summary": [
    {
      "type": "summary_text",
      "text": "用户要求进行深度思考并调用工具..."
    }
  ],
  "encrypted_content": "gAAAAABn..." // 必须完整保留，下次请求回传维持上下文
}

--- output_index = 1 (type = message) ---
{
  "id": "msg_0153...",
  "type": "message",
  "role": "assistant",
  "status": "completed",
  "phase": "commentary",
  "content": [
    {
      "type": "output_text",
      "text": "简要说明: 我不能提供加密展示，但我会为你读取 tools.py 文件...",
      "annotations": []
    }
  ]
}

--- output_index = 2 (type = function_call) ---
{
  "id": "fc_0153...",
  "type": "function_call",
  "call_id": "call_0153...",
  "name": "read_file",
  "arguments": "{\"path\": \"tools.py\"}"
}
```

### 为什么必须使用 `slots` 字典隔离？
假设在某些复杂的第三方代理网关下，网络发生微抖动：**`[006]`（正文 delta）比 `[003]`（推理完成）早到了 10 毫秒**。
- **如果没有槽位隔离**：全局变量会把正文字符拼在思考文本后面，导致整串文本属性错乱；
- **有了槽位隔离**：`[006]` 带着 `output_index: 1`，自动进入 `slots[1].content_parts`；`[003]` 带着 `output_index: 0`，准确闭合 `slots[0]`。数据在内存中隔离，互不干扰。

---

## 4. 终端渲染状态机：屏幕上的每一行是如何产生的？

在 [`src/palbot/channels/cli.py`](../../src/palbot/channels/cli.py) 中，终端渲染层通过两个布尔状态变量，精确解耦控制台打印：
- `reasoning_streaming: bool`（当前是否正在流式输出思考内容）
- `streaming: bool`（当前是否正在流式输出正文内容）

针对我们的真实抓包事件流，控制台的逐字输出时序流转如下：

```
[时间点 1: 收到 [002]~[003] 推理流与闭合]
  -> 若收到 reasoning_summary_text.delta:
       reasoning_streaming 为 False:
         打印前缀: "  [思考] "
         置 reasoning_streaming = True
       打印增量文本 (end="", flush=True)
  -> 收到 [003] output_item.done:
       触发 on_reasoning_done():
         if reasoning_streaming:
           print()  # 打印换行，光标强制跳到新的一行！
           reasoning_streaming = False

[时间点 2: 收到 [006]~[019] 首个正文增量 "简"]
  -> streaming 为 False:
       打印前缀: "PalBot> "
       置 streaming = True
  -> 打印增量文本: "简" (end="", flush=True)
  -> 随后 [007]~[019] 持续推入 '要', '说明', ... 终端打字机持续输出

[时间点 3: 收到 [020] 正文闭合 done]
  -> 触发 on_text():
       if streaming:
         print()  # 打印换行，光标跳到新的一行！
         streaming = False

[时间点 4: 收到 [024] completed，agent_loop 开始按序执行本地工具]
  -> 打印工具执行日志:
       print("  [工具] read_file {'path': 'tools.py'}")
```

### 最终用户屏幕上呈现的干净视觉效果：
```text
你> hey, 你能思考，然后给我发一段正文，然后发起一个tool call...
  [思考] 用户要求进行深度思考并调用工具...
PalBot> 简要说明: 我不能提供加密展示，但我会为你读取 tools.py 文件...
  [工具] read_file {'path': 'tools.py'}
已读取 tools.py 内容...
PalBot> 文件读取完毕，tools.py 包含了工具注册表与核心实现。
```
思考、正文、工具调用层次分明，**没有一丝字符粘连，也没有整块刷屏的卡顿突兀感**。

---

## 5. 极端分支覆盖：中途打断与异常（Edge Cases）

任何工业级系统都必须明确：**在各种非正常情况下，系统表现如何？**

### 分支 A：流在思考中途被中断
- `output_item.added` 确定槽位类型；推理增量进入 `reasoning_buffer`，正文和拒答增量按类型和收到的顺序进入 `content_parts`。缺少 added 的推理增量也会把槽位标记为 reasoning。
- [`settle_interrupt()`](../../src/palbot/core/stream.py) 按 `output_index` 排序：已完成正文保留 done 快照，未完成正文保留增量并标记 `interrupted`，推理与工具调用全部丢弃。
- 这描述的是流接收层的结算行为。TUI 的 Ctrl+C 协作式取消已由 [task-032](../tasks/task-032.md) 实现，见 [决定 005](../decisions/005-当前回合的协作式中断.md)。

### 分支 B：用户在“中途说明与工具之间”按下 Ctrl+C
- **发生时机**：在 `[020]` 与 `[023]` 之间（说明正文已收完，工具参数刚吐了一半时）用户打断；
- **底层执行**：
  - `slots[1]`（已完成的 `phase="commentary"` 消息）正常保留并落盘；
  - `slots[2]`（尚未完成的 `function_call`）直接丢弃；
- **结果保障**：
  - 避免在会话中产生**没有 output 对应的悬空孤儿工具调用**，杜绝下次请求报 `400 Missing function call output`。

### 分支 C：第三方中转站不发增量 delta，直接给完整结果
- **发生时机**：某些不标准的代理服务不支持 `reasoning_summary_text.delta`，但最终在 `output_item.done` 里包含了完整的 `summary` 字段；
- **底层容错**：
  - 增量回调不触发，终端不打字；
  - 在 `[003]`（`output_item.done`）到达时，触发备用回调：
    ```python
    summary_texts = [p.get("text") for p in item_dict.get("summary", [])]
    if summary_texts and self.on_reasoning_summary:
        self.on_reasoning_summary("\n".join(summary_texts))  # 降级一次性打印整段
    ```
  - **结果保障**：系统优雅降级，绝对不会因为中转站缺失某些微事件而死锁挂起。

### 分支 D：流失败、截断或模型拒答

- `error`、`response.failed`、`response.incomplete` 都停止收流，结算已收到的正文，不执行工具；错误码、消息或截断原因交给调用方显示。没有终止事件的断流也按非成功处理。
- `response.refusal.delta` 通过正文回调显示；完成快照中的拒答以「（模型拒绝回答）」标识，历史原样保存为 `refusal`，TUI 重新加载时也显示该标识。
- 若拒答还没完成就中断，本地保存带类型的半截内容；恢复历史时可识别拒答，回传模型时转为普通助手文本。
- 清理连接的 `close()` 若抛出普通异常，不覆盖流的结果；`response.failed` 没有 error 时，如果存在 `incomplete_details.reason` 则保留该原因。
- 流内出现 `invalid_encrypted_content` 不重试；只有 `create()` 抛出该 400 时沿用原有的一次重试。参考实现和验证范围见[调研证据](../research/responses-stream-termination.md)。

---

## 6. 源码 1:1 机械锚定表

对照代码阅读时，请参考下表对号入座：

| 全景用例中的步骤 / 机制 | 对应源码文件 | 真实的类 / 函数 / 属性 | 职责 |
|---|---|---|---|
| **每个 output_index 独立托盘** | [`src/palbot/core/stream.py`](../../src/palbot/core/stream.py) | `class OutputSlot` | 维护单一编号的槽位缓冲区与最终 item |
| **事件分拣调度核心** | [`src/palbot/core/stream.py`](../../src/palbot/core/stream.py) | `TurnAssembler.feed` | 分发 `[000]` ~ `[024]` 抓包事件到对应槽位与 UI 回调 |
| **双重思考事件监听** | [`src/palbot/core/stream.py`](../../src/palbot/core/stream.py) | `feed` 内 `in ("response.reasoning_summary_text.delta", ...)` | 兼容官方与自建网关的思考增量 |
| **思考流式刷屏** | [`src/palbot/channels/cli.py`](../../src/palbot/channels/cli.py) | `on_reasoning_delta` | 负责终端打印 `  [思考] ` 与 `print(delta, end="")` |
| **思考结束强制换行** | [`src/palbot/channels/cli.py`](../../src/palbot/channels/cli.py) | `on_reasoning_done` | 负责 `print()` 换行，阻断后续正文粘连 |
| **正文流式刷屏** | [`src/palbot/channels/cli.py`](../../src/palbot/channels/cli.py) | `on_delta` / `on_text` | 负责终端打印 `PalBot> ` 与正文完成收尾 |
| **中断丢弃推理与孤儿工具** | [`src/palbot/core/stream.py`](../../src/palbot/core/stream.py) | `TurnAssembler.settle_interrupt` | 实现分支 A 与分支 B 的安全自愈 |
| **回合成功后提交** | [`src/palbot/core/agent.py`](../../src/palbot/core/agent.py) | `agent_loop` 内 `for item in assembler.done_items:` | 收到 completed 后逐条调用写盘回调 |

---

## 7. 架构设计总结

一个健壮的 Agent 流式引擎必须遵守三条铁律：
1. **数据与呈现解耦**：流分拣层（`TurnAssembler`）只管按 `output_index` 在内存中归类分拣；渲染层（`cli.py`）只管在回调触发时打理光标状态机；
2. **流中纯内存，终止后结算**：成功时按 done 快照写入；失败或中断时只保留允许的正文。持久化逐条追加，并非磁盘事务；
3. **中断必须清洗状态**：打断时剔除所有推理与未执行工具调用，保留已收到的正文。
