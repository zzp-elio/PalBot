---
id: task-018
title: 终端输入回显隔离与防光标跳动
status: done
depends_on: [task-012, task-017]
created: 2026-11-06
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

1. **终端单光标下的按键抢占与光标暴跳（痛感先行）**：
   在纯终端命令行（CLI）中，标准输入（stdin）默认处于 POSIX 规范模式（Canonical / Cooked mode），且操作系统内核默认开启了硬件回显（`ECHO = 1`）。
   当用户在键盘上敲下一个字符时，操作系统 TTY 驱动会立刻把该字符打印在当前物理光标位置。
   而在 Agent 执行期间，主线程正以毫秒级高频调用 `print(delta, end="", flush=True)` 吐出思考或正文字符。
   此时输入与输出在同一个物理光标上发生严重冲突：
   - 字符互相穿插：用户敲入的内容被生生撕裂揉碎在模型输出的段落中间（例如 `PalBot> 今天我们要讨论不的内容是对...`）；
   - 光标剧烈抖动：退格键（Backspace）擦除失效或错位覆盖模型文字；敲回车时直接打断模型正文的行排版；
   - 这种糟糕的交互体验让用户在流式输出期间根本无法顺畅插话。
2. **轻量 CLI 体验与极简工程原则的统一**：
   未来 PalBot 会扩展专门的 TUI（全屏双视口组件）与聊天入口（Telegram/微信/QQ 等），但当前的首要目标是用最直白、零外部重依赖的方式，彻底解决原生 CLI 下的“光标乱跳”痛点，让用户打字与模型吐字互不干扰。

## 开源产品给予的经验与设计启示

1. **`pi` (`/Users/zzp/zzp/oss-ref/pi`)**：
   - 源码位置：`packages/tui/src/terminal.ts` (`start` & `setRawMode`)
   - 核心启示：
     - Pi 在启动交互模式时调用 `process.stdin.setRawMode(true)`。
     - **在底层的意义**：进入 Raw 模式的根本目的之一就是彻底切断操作系统内核 TTY 的自动回显机制（Echo）。
     - 应用接管按键后，将打字显示与流式吐字在空间上彻底隔离（上方为消息滚动区，下方为独立的输入编辑区），物理光标绝不在两者之间打架。
2. **`codex` (`/Users/zzp/zzp/oss-ref/codex`)**：
   - 源码位置：`codex-rs/tui/src/tui.rs` (`enable_raw_mode`)
   - 核心启示：
     - 基于 `crossterm::terminal::enable_raw_mode()` 抑制底层字符回显。
     - 用户敲键只写入内部 composer 状态机，由渲染引擎统一控制光标停留在底部输入框，模型的 token 流则刷入正文 viewport，杜绝光标回跳。
3. **`nanobot` & `hermes-agent` (`/Users/zzp/zzp/oss-ref/nanobot`, `/Users/zzp/zzp/oss-ref/hermes-agent`)**：
   - 源码位置：`nanobot/cli/terminal.py` (`_flush_pending_tty_input` & `_ensure_interactive_tty_mode`)、`hermes-agent/cli.py`
   - 核心启示：
     - **输入流冲刷（`tcflush`）**：在退出忙碌模式或进入交互提示符前，调用 `termios.tcflush(fd, termios.TCIFLUSH)`，清除流式期间用户无意敲打的脏字符或残留控制码，防止脏字符泄漏到提示符；
     - **异常安全防漏（Fault-tolerant Restoration）**：终端属性修改必须具备上下文管理器或全局异常钩子（如 `atexit` 与 `finally`），无论发生未捕获异常还是 Ctrl+C，必须 100% 还原终端原始模式，绝不能导致退出后用户命令行陷入不回显的“瞎子”状态。

## 如何做（技术实现）

```mermaid
flowchart TD
    Start["开始 Agent 回合 (流式输出 / 执行工具)"] --> Mute["suppress_echo: 关闭 stdin 硬件回显 (ECHO=0)"]
    Mute --> Stream["主线程高速输出模型 Token (光标平稳单向移动)"]
    
    UserType["用户在流式中敲字插话并按 Enter"] --> KernelBuf["OS 规范行缓冲无声收集整行 (屏幕不产生跳动)"]
    KernelBuf --> Thread["input_reader 后台线程读入完整行"]
    Thread --> Queue["推入 input_queue 队列"]
    Queue --> Feedback["触发干净友好的终端插话确认提示"]
    
    Stream --> Finish["本轮回合结束或收到 Ctrl+C"]
    Finish --> Restore["finally: 立即恢复原始终端属性 (ECHO=1)"]
    Restore --> Flush["tcflush 清理潜在残余脏按键"]
    Flush --> Prompt["呈现清晰的 '你> ' 提示符，等待下一次输入"]
```

### 1. 终端回显隔离与 TTY 控制模块（`src/palbot/input.py`）
- 实现跨平台安全的 TTY 模式管理（Unix / macOS）：
  - `set_terminal_echo(enabled: bool) -> None`：
    - 检查 `sys.stdin.isatty()`；非 TTY（测试、管道输入）直接返回；
    - 使用标准库 `import termios` 读取属性 `attrs = termios.tcgetattr(fd)`；
    - 修改标志位：`attrs[3] |= termios.ECHO`（开启）或 `attrs[3] &= ~termios.ECHO`（关闭）；
    - 应用生效：`termios.tcsetattr(fd, termios.TCSANOW, attrs)`；
  - `suppress_echo()` 上下文管理器：
    - `__enter__`：保存原属性，关闭 `ECHO`；
    - `__exit__`：在 `finally` 中严格还原保存的原始属性；
  - 注册 `atexit.register(...)` 保证进程无论以何种姿态退出，终端属性必定还原；
  - `flush_pending_tty_input() -> None`：
    - 检查 `sys.stdin.isatty()`，调用 `termios.tcflush(fd, termios.TCIFLUSH)` 清理残留输入。

### 2. 流式期间的干净插话确认（`src/palbot/cli.py`）
- 在 `agent_loop(...)` 执行期间包裹 `with suppress_echo():`：
  - 流式吐字时，键盘敲击不会在当前光标位置回显，光标单向平滑移动，字符绝不交织错乱；
  - 用户按下 Enter 发送插话后，后台 `input_reader` 线程获取到整行文本推入队列；
  - 在 `drain_steer()` 抽走插话时，若检测到有新增插话，在终端以独立的一行清晰输出提示：
    `\n  [插话已接收: {msg}]\n`
    让用户获得即时、确定的正向反馈；
  - 回合结束恢复空闲状态后，`suppress_echo` 退出，终端回显重新激活，提示符 `你> ` 正常回显。

## 要创建或修改的文件

- **修改**：`src/palbot/input.py`（增加 `set_terminal_echo`、`suppress_echo` 上下文管理器、`flush_pending_tty_input` 及 atexit 保护）
- **修改**：`src/palbot/cli.py`（在 Agent 执行流中接入回显隔离，增加插话接收时的视觉反馈）
- **修改测试**：`tests/test_input.py`（覆盖终端回显管理、上下文管理器安全性、非 TTY 降级容错）
- **修改测试**：`tests/test_cli.py`（覆盖回显隔离在 agent 循环中的生命周期及插话反馈）

## 验收标准

1. **终端回显隔离与防乱跳**：
   - 在支持 TTY 的环境下，`suppress_echo` 能正确清除 `termios.ECHO`；
   - 处于抑制状态时，键盘按键不被终端硬件回显，不污染正在流式输出的文本行；
2. **退出与异常安全还原**：
   - 无论是正常返回、抛出异常、还是触发 `KeyboardInterrupt`，终端 `ECHO` 标志位 100% 恢复；
   - 进程退出时注册的清理函数能兜底恢复终端；
3. **环境兼容与非 TTY 降级**：
   - 在 pytest 测试环境或重定向管道（非 TTY）下，所有函数安全降级，不抛出 `termios.error` 或 `Inappropriate ioctl for device`；
4. **插话采集与反馈完整性**：
   - 流式期间敲入并回车的文字依然能被后台线程 100% 完整读取并塞入 `input_queue`；
   - `drain_steer` 能提取插话并输出清晰的反馈；
5. **测试与质量**：
   - `uv run pytest` 全绿；
   - `uv run ruff check .` 零告警；
   - `python3 scripts/check_tasks.py` 严格通过。

## 不要做的事

- 不要引入 React/Ink、Textual 或 curses 等重型全屏 TUI 框架（TUI 由后续路线图专门任务实现）。
- 不要破坏 `input_reader` 线程模型。
- 不修改 `.env`。

## 备注

- 本方案借鉴了 Pi/Codex 禁用硬件回显的核心机制，以及 Nanobot/Hermes 对 TTY 冲刷与异常恢复的工程防护，以 30 行纯标准库代码彻底治愈了 CLI 终端单光标下的光标跳动顽疾。
