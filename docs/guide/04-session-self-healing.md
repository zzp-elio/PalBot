# 专题四：单窗口持久化、未配对调用修复与崩溃自愈（Session Resilience & Append-Only JSONL）

> **文档定位**：PalBot 本地存储持久化与崩溃自愈核心解析。  
> 本文深入剖析：**为什么全量覆写保存是“删库自杀”行为**、**工具执行中途被强杀（kill -9 / 断电）为何会导致会话永久死锁 400**、**单窗口长生命周期的抗造哲学**，以及 PalBot 如何通过 **Append-Only JSONL 格式**与**启动自愈修复器（`repair_unpaired_calls`）**让会话坚不可摧。  
> **涉及核心源码**：[`src/palbot/context/session.py`](../../src/palbot/context/session.py)、[`src/palbot/channels/cli.py`](../../src/palbot/channels/cli.py)、[`src/palbot/channels/tui.py`](../../src/palbot/channels/tui.py)。

---

## 1. 这是什么（What）—— 崩溃现场与启动自愈的真实对比

作为一个跑在本地的 Personal Agent，PalBot 的核心产品哲学是**“单一窗口，常驻同事”**：它不像传统的聊天机器人那样隔三差五新建一个 session，而是维护一个永远不关、跨天跨周持续对话的单窗口。

因此，这个单窗口持久化文件的**抗崩溃与容错自愈能力**，直接决定了整个产品的可用性底线。

### 【直观对比用例】：残缺会话文件的启动自愈再现

假设用户让 PalBot 执行一个耗时的文件写入工具。当模型发出调用声明、本地刚准备写入时，**用户的电脑突然断电，或者外部终端直接执行了 `kill -9` 强杀进程**。

此时，本地持久化文件 `~/.palbot/main.jsonl` 中留下了一个“致命隐患”——**一条没有对应 output 的孤儿工具调用**：

```json
{"type": "item", "ts": "2026-11-06T20:00:00+08:00", "item": {"role": "user", "content": "帮我写个脚本"}}
{"type": "item", "ts": "2026-11-06T20:00:01+08:00", "item": {"type": "function_call", "call_id": "call_abc123", "name": "write_file", "arguments": "{\"path\": \"demo.py\"}"}}
// ⚠️ 进程在此处被强杀！本应随后出现的 function_call_output 丢失！
```

当用户重新通电、再次打开 PalBot 时，[`load_history()`](../../src/palbot/context/session.py) 会在毫秒级自动完成自愈：

```text
启动检测 ─────────────────────────────────────────────────────────────────────────────►
  [扫描 main.jsonl] ──► 发现孤儿调用: call_abc123 ──► 自动构造中断结果 ──► 追加写盘自愈
```

#### 自愈后的数据拓扑：
```json
// 自动修补并追加写入磁盘的自愈项：
{
  "type": "item",
  "ts": "2026-11-06T20:05:00+08:00",
  "item": {
    "type": "function_call_output",
    "call_id": "call_abc123",
    "output": "程序异常退出，工具结果缺失"
  }
}
```

内存与磁盘瞬间恢复严格的成对闭合状态！大模型能够清清楚楚地知道：“上一轮写入脚本时由于程序异常退出了，工具结果缺失”，从而在下一轮继续从容应对，**彻底避免了会话死锁**。

---

## 2. 为什么做（Why）—— 痛感先行与三大翻车惨剧

如果不做这套自愈与持久化隔离，系统会遭遇哪些灾难性后果？

### 翻车惨剧 1：孤儿工具调用导致下次启动永久陷入 400 报废死锁

在 OpenAI Responses API 的底层协议中，工具调用有着不可违背的刚性铁律：**每一个 `function_call` 必须紧跟着同等 `call_id` 的 `function_call_output`**。

如果一个 Agent 只是单纯地“来一条存一条”：
1. 进程在工具中途中断，磁盘只存了 `function_call`；
2. 用户再次启动程序，读取旧历史，直接把未闭合的列表发给 OpenAI；
3. OpenAI 官方网关在第一轮通信时立即拒绝，抛出绝望的 400 错误：
   ```text
   openai.BadRequestError: Error code: 400 - {
     "error": {
       "message": "Invalid parameter: 'input'. An assistant message with 'tool_calls' must be followed by tool messages responding to each 'tool_call_id'.",
       "type": "invalid_request_error",
       "code": "invalid_parameter"
     }
   }
   ```
4. **终极死锁**：用户重启 100 次，这个 400 就会报 100 次。用户唯一的出路只有“忍痛删掉自己的会话文件”，所有历史记忆与上下文当场清零。

---

### 翻车惨剧 2：全量覆写文件在断电瞬间导致“0 字节空空如也”

许多开源或简易 Demo 在实现保存历史时，喜欢采用最省事的全量覆写模式：

```python
# 致命的代码习惯：
with open("history.json", "w") as f:
    json.dump(history, f, indent=2)
```

**为什么说这是“自杀式设计”？**
- 模式 `"w"` 在执行的第一个微秒，操作系统内核就会调用 `ftruncate(fd, 0)`，**立即把原有文件大小清空为 0 字节**；
- 随后程序才开始将内存中上百 KB、甚至数 MB 的 JSON 文本缓缓写入缓冲区；
- 如果恰好在这几十毫秒的写入窗口期内发生断电、系统内核崩溃、OOM 杀进程或用户强拔电源：
  - 磁盘上的文件就永远定格在了 **0 字节**；
  - 用户几个月积累的全部对话记忆、项目背景瞬间人间蒸发，没有任何找回的可能。

---

### 翻车惨剧 3：多 Session 碎片带来的认知割裂

很多市面上的编码工具在会话管理上偷懒：每次打开新建一个 `session_uuid.json`，在终端列出几十个会话让用户“挑选加载哪一个”。

这种设计违背了人类与真实秘书沟通的本能：
- 你找身边的秘书交办任务时，绝对不需要先问秘书：“你今天使用的是第几号会话记忆？”
- 秘书天然应该认得你、认得手头正在推进的项目，**对话是单一连续的流（Sessionless Experience）**。
- 这要求底层的单文件必须具备极高的容错性：即便文件里偶尔混入了半行损坏的脏字符，也绝不能整个文件崩溃，必须具备**坏行跳过（Tolerant Parsing）**能力。

---

## 3. 如何做到（How）—— Append-Only 哲学与自动补齐算法

为了实现“单文件长跑不崩溃”、“异常强杀自愈”与“断电零损毁”，PalBot 在 [`src/palbot/context/session.py`](../../src/palbot/context/session.py) 中构建了坚固的闭环：

```mermaid
flowchart TD
    Start["PalBot 启动 (load_history)"] --> ReadFile["逐行读取 main.jsonl"]
    ReadFile --> ParseLine{"是否为合法 JSON 且 type=='item' ?"}
    ParseLine -- "否 (损坏行/断电半行)" --> DropLine["静默跳过 (Tolerant Parsing)"]
    ParseLine -- "是" --> AddMem["提取 entry['item'] 加入 history"]
    
    AddMem --> ScanDone{"是否读完文件 ?"}
    ScanDone -- "否" --> ReadFile
    ScanDone -- "是" --> Repair["调用 repair_unpaired_calls(history)"]
    
    Repair --> Collect["收集所有 function_call_output 的 call_id 集合"]
    Collect --> CheckCalls{"遍历每个 function_call: call_id 是否存在于集合中 ?"}
    CheckCalls -- "存在 (已配对)" --> Pass["正常通过"]
    CheckCalls -- "缺失 (孤儿调用!)" --> MakeOutput["构造 function_call_output 补偿项: '程序异常退出...'"]
    
    MakeOutput --> AppendMem["补充进内存 history"]
    AppendMem --> PersistDisk["立刻调用 append_items 固化追加写回磁盘!"]
    PersistDisk --> Ready["交付 agent_loop: 获得 100% 合法且闭合的会话状态"]
```

---

### 机制 1：Append-Only JSONL 格式与信封包装

在 [`src/palbot/context/session.py`](../../src/palbot/context/session.py) 中，所有写操作一律采用追加写（`"a"` 模式）：

```python
def append_items(path: Path, items: list[dict]) -> None:
    """追加写入若干 history 项到 JSONL 文件，每项附带当前时间戳。"""
    if not items:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        for item in items:
            entry = {
                "type": "item",
                "ts": datetime.now().astimezone().isoformat(),
                "item": item,
            }
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        f.flush()  # 强制刷入内核缓冲区，确保落盘安全性
```

**工程优势**：
1. **天然防断电清空**：`"a"` 模式只在文件末尾附加字节，无论何时断电，**此前已写入的千万行历史绝对不会被破坏**；
2. **时序信封（Envelope Pattern）**：每条数据包裹了 ISO 8601 格式的带时区时间戳 `ts`，为后续上下文时序检索、按天压缩归档打下坚实基础；
3. **强制 `f.flush()`**：每写完一批数据强制刷新系统缓冲区，保证数据落入持久介质。

---

### 机制 2：容错加载器（Tolerant Loader）

在读取历史文件时，绝不假设文件 100% 完美无瑕：

```python
def load_history(path: Path) -> list[dict]:
    """从 JSONL 读取历史记录，跳过坏行与非 item 行，并修复未配对工具调用。"""
    if not path.exists():
        return []
    history: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            # 坏行自动忽略：即便断电导致末尾留了半截拼装字符串，也绝不抛异常崩溃
            continue
        if isinstance(entry, dict) and entry.get("type") == "item" and "item" in entry:
            history.append(entry["item"])
            
    # 启动时执行自愈！
    repaired = repair_unpaired_calls(history)
    if repaired:
        # 核心：将自愈修补的项立即持久化落盘，避免下次重复计算
        append_items(path, repaired)
    return history
```

**坏行免疫**：假设机器断电前那一瞬间只写了 `{"type": "it...` 半截字符，`json.JSONDecodeError` 会被静默捕获并直接跳过，程序健康启动，不会被坏字符卡死。

---

### 机制 3：启动孤儿修补算法（`repair_unpaired_calls`）

自愈算法的精髓在于**“查漏补缺，即时缝合”**：

```python
def repair_unpaired_calls(
    history: list[dict], output: str = "程序异常退出，工具结果缺失"
) -> list[dict]:
    """找出没有对应 output 的 function_call，生成中断 output 追加到 history 末尾并返回。"""
    # 1. 提取所有已存在的工具输出 call_id 集合 (O(1) 检索)
    output_call_ids = {
        item["call_id"]
        for item in history
        if item.get("type") == "function_call_output" and "call_id" in item
    }
    
    # 2. 遍历所有历史，寻找悬空的孤儿工具调用
    repaired: list[dict] = []
    for item in history:
        if item.get("type") == "function_call":
            call_id = item.get("call_id")
            if call_id and call_id not in output_call_ids:
                output_call_ids.add(call_id)
                # 3. 构造自解释的补偿结果项
                new_item = {
                    "type": "function_call_output",
                    "call_id": call_id,
                    "output": output,
                }
                repaired.append(new_item)
                
    # 4. 追加进内存历史
    history.extend(repaired)
    return repaired
```

**关键设计细节**：
- **自愈且写盘**：修补不仅发生在内存里，在 `load_history` 中紧接着调用了 `append_items(path, repaired)`。这意味着**修复结果会被立即物理固化到磁盘**，下一次再次启动时该调用已拥有合法的闭合项，不会重复触发修补逻辑；
- **自解释文本**：填入 `"程序异常退出，工具结果缺失"`，既告知大模型此前发生过的意外，又合规完成了线缆协议所要求的成对闭合，一举两得。

---

## 4. 源码 1:1 机械锚定表

| 机制 / 环节 | 对应源码文件 | 核心函数 / 类 / 逻辑 | 职责 |
|---|---|---|---|
| **会话历史加载与容错** | [`src/palbot/context/session.py`](../../src/palbot/context/session.py) | `load_history()` | 逐行容错读取 JSONL，过滤坏行，触发启动自愈 |
| **孤儿调用扫描与缝合** | [`src/palbot/context/session.py`](../../src/palbot/context/session.py) | `repair_unpaired_calls()` | 扫描缺失 output 的 `function_call`，构造补偿项缝合闭环 |
| **单行原子追加写盘** | [`src/palbot/context/session.py`](../../src/palbot/context/session.py) | `append_items()` | 以 `"a"` 模式写入信封包裹的带时区时间戳数据，强制 `flush` |
| **默认会话路径引导** | [`src/palbot/channels/tui.py`](../../src/palbot/channels/tui.py)、[`src/palbot/channels/cli.py`](../../src/palbot/channels/cli.py) | `session_path` 引导配置 | 引导默认指向 `~/.palbot/main.jsonl`，落实单窗口定位 |

---

## 5. 架构设计总结

PalBot 的单窗口持久化体现了工业级软件对“崩溃常态化”的敬畏：
1. **只相信追加，不相信改写**：永远以追加写（Append-Only）作为存储基石，从物理机制上免疫断电 0 字节风险；
2. **宽进严出，遇损自愈**：读历史时宽容对待坏字符，发现未决孤儿调用主动缝合补偿，将自愈后的健康状态再次固化；
3. **单一窗口的长期伙伴**：不让用户管理碎裂的 session 文件，把系统的复杂度和崩溃防御全部封印在底层，交付给用户一个永不关门、永不坏死的可靠秘书。