# 专题三：多线程异步输入与中途插话控制流（Async Steer & Input Queue）

> **文档定位**：PalBot 本地交互通道与异步插话核心解析。  
> 本文深入剖析：**为什么传统命令行 Agent 在执行工具时会“假死”**、**Python 信号机制与阻塞 I/O 的深层矛盾**、**中途插话为何绝不能在工具中途随意强插**，以及 PalBot 如何通过**后台守护线程队列**与**安全事务边界注入（Steering Boundary）**实现“干活中途随时吩咐，纠偏随时生效”。  
> **涉及核心源码**：[`src/palbot/input.py`](../../src/palbot/input.py)、[`src/palbot/core/agent.py`](../../src/palbot/core/agent.py)、[`src/palbot/channels/cli.py`](../../src/palbot/channels/cli.py)。

> 本篇讲的是 `--cli` 入口。TUI 通过 [`src/palbot/channels/tui.py`](../../src/palbot/channels/tui.py) 的 `@work(thread=True)` 在 worker 线程运行 Agent，Ctrl+C 由 `TurnControl` 协作式取消。 [决定 005](../decisions/005-当前回合的协作式中断.md)

---

## 1. 这是什么（What）—— 随时秒回与中途插话的真实场景

在真实的职场中，如果你让秘书去打印一份 50 页的合同，在秘书去打印室的路上，你突然想起：“对了，顺便多印一份附录！”你不需要等秘书印完 50 页回来，而是能**随时打断或追加补充指令**。

PalBot 的定位正是“一个永远不关窗口的本地秘书”。但在纯命令行（CLI）环境下，要做到这一点极其困难。

### 【直观对比用例】：传统阻塞 Agent vs PalBot 异步插话通道

假设用户发出指令：“帮我运行单元测试，如果报错就修复它。”模型需要调用 `run_shell` 执行耗时 20 秒的测试套件。

```text
时间线 ─────────────────────────────────────────────────────────────────────────────►
          [模型决定调工具]           [本地正在运行测试 (耗时 20s)]             [测试完毕，进入下一轮]
                 │                                │                                │
传统阻塞 Agent:   └──── 终端彻底被阻塞 ─────────────┴── 键盘敲字无响应，无法交互 ────┴──── 用户只能干等
                 │                                │                                │
PalBot 异步通道:  └──── 独立守护线程监听键盘 ───────┴── 用户随时键入："顺便加中文注释" ──┴──── 在安全边界注入，模型立刻知晓！
```

#### 真实控制台交互再现：
```text
你> 帮我运行单元测试并排查问题
  [思考] 需要执行 pytest 查看测试状态...
PalBot> 好的，我先运行测试套件。
  [工具] run_shell {"command": "uv run pytest"}
# —— 此时工具正在本地执行，耗时较长 ——
# —— 用户在终端键盘直接敲入新指令并按回车：——
顺便把最终的测试结果整理到 report.md
# —— 20 秒后测试执行完毕，PalBot 自动感知并无缝承接：——
已完成测试，发现 1 处失败并已修复。收到您的补充要求，我已将测试报告整理写入 report.md。
```

用户无需等待上一轮彻底完工，在模型执行工具的任意时刻，**键盘随时可用，吩咐随时排队，下一轮自动执行**。

---

## 2. 为什么做（Why）—— 痛感先行与三大翻车惨剧

为什么 95% 的轻量 Agent 项目做不到中途插话？为什么不能直接在主线程写一个 `input()`？

### 翻车惨剧 1：主线程被 `input()` 阻塞锁死，系统失去所有并发能力

在 Python 中，标准库的 `input()` 是一个直接向操作系统内核发起的**同步阻塞式系统调用（POSIX `read(0, ...)`）**。

如果把 `input()` 放在主循环中：
- 进程的主线程会被操作系统强制挂起（Sleeping），直到用户在键盘上敲下回车键；
- **连锁瘫痪**：在主线程睡眠期间，定时任务无法触发、后台 Worker 无法上报进度、耗时工具执行状态无法监听，整个系统彻底丧失“主动汇报”和“多任务并发”的生命体征；
- 界面如同卡死，毫无“常驻秘书”的灵动感。

---

### 翻车惨剧 2：Python 信号（Ctrl+C）只在主线程分发引发的死锁陷阱

很多开发者会灵机一动：“既然主线程卡在 `input()` 不行，那把 Agent 的大模型循环和工具执行扔给子线程，主线程只管 `input()` 不就可以了吗？”

**这会引发极具毁灭性的信号灾难**：
1. **Python 官方机制约束**：所有 POSIX 操作系统信号（包括用户按下 `Ctrl+C` 触发的 `SIGINT` / `KeyboardInterrupt`）**强制只由 Python 的主线程接收并处理**；
2. **孤儿工具失控**：如果主线程在读 `input()`，子线程在跑一段写文件的破坏性代码，此时用户按下 `Ctrl+C`：
   - 只有主线程捕获到了 `KeyboardInterrupt` 并退出了；
   - 子线程依然在后台肆无忌惮地执行文件读写或外部命令，变成了无法控制的**孤儿僵尸线程**；
   - 用户眼睁睁看着终端提示符回来了，磁盘上的代码却还在被后台疯狂篡改！

CLI 把 Agent 循环放在主线程，通过 `KeyboardInterrupt` 触发工具中断。

---

### 翻车惨剧 3：在工具调用中途随意“强插”导致的 400 协议暴雷

既然 Agent 留在主线程，用户在子线程随时打了字，那能不能在收到文字的瞬间，立刻塞进正在与模型对话的 `history` 列表？

**绝对不行！OpenAI Responses API 对消息配对有着极其严苛的校验规则**：
```text
┌─────────────────────────┐
│ function_call (工具声明) │
└───────────┬─────────────┘
            │  必须严格相邻！中间绝不允许插入任何 user 或 assistant 消息！
┌───────────▼─────────────┐
│  function_call_output   │
└─────────────────────────┘
```
如果用户在模型发起 `function_call`、而本地还没返回 `function_call_output` 的夹缝中，强行塞入一条 `{"role": "user", "content": "不要查了"}`，OpenAI 网关在下一轮请求时会立即拒绝，抛出不可逆的结构错误：
```text
openai.BadRequestError: Error code: 400 - {
  "error": {
    "message": "Invalid parameter: 'input[3]'. An assistant message with 'tool_calls' must be directly followed by tool messages.",
    "code": "invalid_parameter"
  }
}
```

**翻车代价**：随意插话直接破坏了线缆协议的合法拓扑，会话当场报废。

---

## 3. 如何做到（How）—— 双线程模型与安全事务边界

为了同时解决“主线程掌控信号”、“后台无阻塞感知输入”和“绝对不破坏协议配对”，PalBot 确立了如下系统架构：

```mermaid
sequenceDiagram
    autonumber
    actor User as 用户 (键盘)
    participant Reader as 后台守护线程 (InputReader)
    participant Queue as 线程安全队列 (queue.Queue)
    participant Main as 主线程循环 (agent_loop)
    participant Tool as 本地工具 (run_tool)
    participant API as OpenAI Responses API

    Note over Main: 主线程启动，创建守护线程
    Main->>Reader: 启动 input_reader(Queue)
    
    rect rgb(240, 248, 255)
        Note over Main,API: 回合进行中：模型声明调用工具
        Main->>Tool: 调度执行 run_tool()
        Note over Tool: 本地耗时操作中 (如 pytest)...
        User->>Reader: 键盘输入 "顺便加中文注释" + 回车
        Reader->>Queue: q.put("顺便加中文注释")
        Note over Queue: 文字在线程安全队列中静默排队
    end

    rect rgb(255, 250, 240)
        Tool-->>Main: 工具执行完毕返回结果
        Main->>Main: 生成 function_call_output 并落盘
        Note over Main: 核心：到达安全插话事务边界 (Steering Boundary)！
        Main->>Queue: drain_steer() 提取排队输入
        Queue-->>Main: 返回 ["顺便加中文注释"]
        Main->>Main: 组装成 {"role": "user", "content": ...} 追加落盘
    end

    Note over Main,API: 带着完整的 [工具结果 + 用户插话] 发起下一轮模型通信
    Main->>API: responses.create(input=build_input(history))
```

---

### 机制 1：极简后台守护线程（`InputReader`）

在 [`src/palbot/input.py`](../../src/palbot/input.py) 中，后台输入采集只用了不到 25 行最直白的 Python 代码：

```python
import queue

def input_reader(q: queue.Queue) -> None:
    """后台 daemon 线程执行体：持续从 stdin 读行放入队列，遇到 EOF 时放入 None 并退出。"""
    while True:
        try:
            line = input()
            q.put(line)
        except EOFError:
            q.put(None)
            break
```

**三大工程考量**：
1. **`daemon=True`**：在 `cli.py` 中将该线程显式标记为 `daemon=True`。当主线程因为用户按 `Ctrl+C`、输入 `/exit` 或抛出未决异常退出时，**操作系统会自动强杀并回收该守护线程**，绝不会因后台线程卡在 `input()` 而导致整个进程挂起无法退出；
2. **`queue.Queue` 线程安全**：标准库的 `Queue` 内部实现了互斥锁与条件变量，天然保证跨线程安全，杜绝数据竞争；
3. **`EOFError` 优雅捕获**：当 PalBot 在脚本中被重定向输入（如 `cat commands.txt | palbot`），文件读取完毕触发 `EOFError` 时，通过推入 `None` 哨兵通知主线程平滑收尾。

---

### 机制 2：安全插话事务边界（Steering Boundary）

在 [`src/palbot/core/agent.py`](../../src/palbot/core/agent.py) 中，插话的提取时机经过了严格的数学级考证：

```python
# src/palbot/core/agent.py
# 步骤 1：依次按序执行完当前回合的所有工具声明
for i, call in enumerate(calls):
    tool_output = run_tool(call)
    output_item = {
        "type": "function_call_output",
        "call_id": call.call_id,
        "output": tool_output,
    }
    history.append(output_item)
    on_item(output_item)

# 步骤 2：到达安全事务边界！
# 为什么必须在这一轮所有工具结果全部追加完之后才提取插话：
# 1. 保证每一个 function_call 都有对应的 function_call_output 紧紧跟随；
# 2. 避免破坏调用配对；
# 3. 等这批工具结果全部落盘后插入用户消息，模型在下一次发起请求时能完整感知！
steer = merge_queued_inputs(drain_steer())
if steer.attachments:
    user_msg = create_multimodal_message(steer.text, attachments=steer.attachments)
elif steer.text:
    user_msg = {"role": "user", "content": steer.text}
else:
    continue
history.append(user_msg)
on_item(user_msg)
```

**安全性论证**：
- TUI 在内存队列中分别保留插话的文字和附件路径，CLI 仍然提交纯文字；
- 只有当前批次所有的工具调用全部顺利执行、且闭合的 `function_call_output` 均已落盘后，`drain_steer()` 才会开闸放水；
- 此时追加 `role: "user"` 消息，完全符合 OpenAI Responses API 的规范，下一轮请求将把**工具结果与用户纠偏指令一次性喂给大模型**，实现了真正的无感协同。

---

### 机制 3：空闲等待状态下的非阻塞轮询与 Ctrl+C 即时响应

在主线程没有任务、等待用户在终端发起新话题的空闲状态下，如何既能等待后台输入，又能保证按 `Ctrl+C` 立刻秒退？

在 [`src/palbot/channels/cli.py`](../../src/palbot/channels/cli.py) 中：

```python
# 为什么不使用无限阻塞的 input_queue.get()：
# 若无限阻塞，主线程在部分平台的某些 Python 版本中对 SIGINT 信号的响应会发生迟滞。
# 采用 0.5 秒短超时轮询，既几乎不消耗 CPU 资源，又能保证随时响应 Ctrl+C。
first_item = None
try:
    while first_item is None:
        try:
            item = input_queue.get(timeout=0.5)
            if item is None or (isinstance(item, str) and item.strip() in ("/exit", "/quit")):
                should_exit = True
                break
            if isinstance(item, str) and item.strip():
                first_item = item.strip()
        except queue.Empty:
            continue
except KeyboardInterrupt:
    # 空闲时按下 Ctrl+C，立刻优雅破环退出
    break
```

---

## 4. 源码 1:1 机械锚定表

| 机制 / 环节 | 对应源码文件 | 核心函数 / 类 / 变量 | 职责 |
|---|---|---|---|
| **后台输入采集体** | [`src/palbot/input.py`](../../src/palbot/input.py) | `input_reader()` | 后台 daemon 线程循环，持续读取 stdin 并推入队列 |
| **插话安全排空提取** | [`src/palbot/input.py`](../../src/palbot/input.py) | `drain_queue_steer()` | 非阻塞排空排队文字，识别 `/exit`、`/quit` 退出指令 |
| **多行就绪输入排空** | [`src/palbot/input.py`](../../src/palbot/input.py) | `drain_queued_inputs()` | 主线程启动时提取多行批处理输入 |
| **插话安全事务边界** | [`src/palbot/core/agent.py`](../../src/palbot/core/agent.py) | `merge_queued_inputs(drain_steer())` | 工具结果完整闭合后，在调模型前注入 `user` 消息 |
| **主线程短超时监听** | [`src/palbot/channels/cli.py`](../../src/palbot/channels/cli.py) | `input_queue.get(timeout=0.5)` | 兼顾等待输入与 Ctrl+C 秒级响应 |
| **守护线程初始化** | [`src/palbot/channels/cli.py`](../../src/palbot/channels/cli.py) | `threading.Thread(daemon=True)` | 确保主线程退出时操作系统自动回收子线程 |

---

## 5. 架构设计总结

PalBot 的异步插话设计体现了极简与稳健的平衡：
1. **主线程主权（Main-Thread Sovereignty）**：CLI 将 Agent 执行和工具调度留在主线程，直接处理终端中断；
2. **边缘守护采集（Peripheral Daemon Collection）**：将最容易发生系统级挂起的终端输入隔离在后台守护线程；
3. **事务边界开闸（Boundary Injection）**：用户可以随时打字，但系统绝不中途抢跑，唯有在状态完全合法的边界点才进行上下文交割，彻底免疫协议 400 翻车。
