---
id: task-020
title: 基于 Textual 构建现代终端双视口 TUI
status: done
depends_on: [task-017, task-018, task-019]
created: 2026-11-06
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

1. **单向行模式 CLI 的视觉鸿沟与体验天花板（痛感先行）**：
   在传统的终端命令行（CLI）中，标准输出只有一个物理光标，字符只能从上往下单向追加打印。
   虽然我们在 task-018 中通过 TTY 静音解决了打字文字撕裂，但由于没有固定在底部的输入组件：
   - 物理光标仍然跟随着模型流式吐字在屏幕上向下移动，用户感知不到一个固定“常驻”的输入框；
   - 当服务端同时吐出思考流与正文流时，CLI 单光标只能排队串行缓冲，无法在视觉上实现两个槽位并列并行的实时渲染；
   - 缺乏现代 AI 编码助手（如 Claude Code、OpenCode）那种高级的卡片感、折叠思考与常驻状态栏。
2. **构建现代化个人 Agent 交互界面**：
   利用 Python 生态最优秀的现代终端框架 Textual，打造类似 Claude Code 的“常驻底部输入栏（Pinned Bottom Composer）+ 独立消息滚动视口（Scrollable Viewport）+ 思考与工具卡片”的专业 TUI 体验。

## 开源产品给予的经验与设计启示

1. **`opencode` (`/Users/zzp/zzp/oss-ref/opencode/packages/tui/`)**：
   - 源码位置：`src/component/session-frame.tsx`, `src/component/terminal-pane.tsx`, `src/component/prompt/`
   - 核心启示：
     - **三段式视口布局**：顶部 Header + 中间自适应滚动 Message Viewport + 底部固定 Docked Input Composer；
     - **光标钉死机制**：无论上方模型如何高速流式吐字，物理光标永远死死锁在底部的输入框内部，杜绝任何光标漂移；
     - **结构化卡片渲染**：每个输出项（用户输入、推理思考、工具调用、正文回复）封装为独立的视觉卡片，拥有独立的生命周期。
2. **`pi` (`/Users/zzp/zzp/oss-ref/pi/packages/tui/`)**：
   - 源码位置：`packages/tui/src/terminal.ts`
   - 核心启示：
     - 终端内按键事件与后台执行解耦：底部组件捕获按键并推入队列，主线程通过事件总线通知渲染层，打字与流式互不干扰。
3. **`nanobot` & `hermes-agent` (`/Users/zzp/zzp/oss-ref/nanobot`, `/Users/zzp/zzp/oss-ref/hermes-agent`)**：
   - 源码位置：`nanobot/cli/terminal.py`
   - 核心启示：
     - 历史记录无缝自举：会话启动时先从本地存储读取并加载已有对话项，平铺在滚动视口中，维持跨会话连续感。

## 如何做（技术实现）

```mermaid
flowchart TD
    App["PalBotTUIApp (Textual 全屏容器)"]
    
    subgraph UI Layout
        Header["HeaderBar: PalBot 标题 / 模型名称 / 会话路径"]
        Scroll["VerticalScroll (#chat-scroll): 自适应滚动消息区"]
        Composer["ComposerArea (dock: bottom): 固定底部输入栏"]
        StatusBar["StatusBar: 快捷键提示 / Token 统计 / 模式"]
    end
    
    subgraph MultiSlot Rendering
        ReasoningCard["[思考卡片] 折叠动效 / 独立更新"]
        ToolCard["[工具卡片] 工具名称 / 参数 / 执行状态"]
        ContentCard["[正文卡片] 实时流式增量 / Markdown 美化"]
    end
    
    App --> Header
    App --> Scroll
    App --> Composer
    App --> StatusBar
    
    Scroll --> ReasoningCard
    Scroll --> ToolCard
    Scroll --> ContentCard
```

### 1. 现代 TUI 结构构建（`src/palbot/tui.py`）
- 使用 Textual 构建 `PalBotApp(App)`：
  - CSS 布局：深色质感主题（`#18181b` 底色搭配 `#27272a` 卡片）；
  - `HeaderBar`：显示 PalBot 标志、模型标识、会话文件路径；
  - `VerticalScroll`：消息滚动视口，内部动态挂载各消息卡片：
    - `UserMessageWidget`：用户输入卡片；
    - `ReasoningWidget`：思考槽位卡片，实时刷新思考增量，收口后可折叠；
    - `ToolCallWidget`：工具执行卡片，展示工具名及调用结果；
    - `AssistantMessageWidget`：助手正文卡片，实时追加 delta，收口时调用 Markdown 渲染；
  - `ComposerArea`：底部常驻输入区（`dock: bottom`），包含 `Input` 框与分割线；
  - `StatusBar`：显示快捷键（`Ctrl+C 中断 / Ctrl+Q 退出`）与状态信息。

### 2. 异步 Worker 与事件驱动流式管道
- 后台 Worker 运行 `agent_loop(...)`：
  - 流式回调（`on_delta`、`on_reasoning_delta`、`on_text` 等）通过 `app.call_from_thread` 调度到 Textual 主事件循环，安全更新 UI 组件；
  - 动态槽位管理：根据 `output_index` 映射到对应的卡片组件，实现思考槽与正文槽的完全物理隔离与同时并发渲染；
- 用户插话与键盘提交：
  - 用户按下 Enter 时：
    - 若 Agent 处于空闲状态：启动新一轮 Agent 回合；
    - 若 Agent 处于忙碌状态：将输入送入 `input_queue`，并在视口中即时渲染 `[已排队插话]` 提示卡片；
  - 用户按下 `Ctrl+C`：
    - 若正在流式：取消/中断当前 Agent worker 回合；
    - 若空闲：提示退出或退出应用。

### 3. 入口与兼容性保障（`src/palbot/__main__.py`）
- 默认执行 `tui.main()` 启动现代 TUI；
- 若传入 `--cli` 参数，或者检测到处于非交互环境（如管道重定向 `not sys.stdin.isatty()`），平滑降级执行 `cli.main()`，确保无头脚本与传统 CLI 100% 兼容。

## 要创建或修改的文件

- **创建**：`src/palbot/tui.py`（Textual 现代 TUI 核心实现）
- **修改**：`src/palbot/__main__.py`（TUI 与 CLI 双模入口调度）
- **修改**：`pyproject.toml`（声明 `textual>=8.2.8` 依赖）
- **创建测试**：`tests/test_tui.py`（使用 Textual 官方 `App.run_test()` 进行无头异步组件与生命周期测试）

## 验收标准

1. **界面布局与底固输入栏**：
   - 启动 TUI 后，呈现顶部 Header、中间滚动消息视口、底部固定输入框及底部状态栏；
   - 物理光标始终定死在底部输入框中，用户打字即时可见且不随滚动飘动；
2. **多槽位与流式卡片渲染**：
   - 接收到思考流时，在视口内创建思考卡片并逐字流式更新；
   - 接收到正文流时，在视口内创建正文卡片并逐字流式更新；
   - 思考与正文各自独立，互不遮挡、互不交织；
3. **忙碌插话与队列流转**：
   - 在 Agent 执行期间敲回车提交插话，插话被安全推入队列，界面即时显示排队反馈，并在后续轮次被模型消化；
4. **历史记录持久化回显**：
   - 启动时自动将 `session_path` 历史项渲染到滚动视口中；
5. **双模入口与兼容性**：
   - `palbot --cli` 仍可正常拉起传统命令行 REPL；
6. **质量与规范**：
   - `uv run pytest` 全绿；
   - `uv run ruff check .` 零告警；
   - `python3 scripts/check_tasks.py` 严格通过。

## 不要做的事

- 不要删除或破坏原有的 `src/palbot/cli.py`（保留极简 CLI 作为无头与脚本后备）。
- 不修改 `.env`。

## 备注

- 汲取了 Claude Code 的底固输入交互与 OpenCode 的卡片切分哲学，借助 Textual 构建 Python 生态最优雅的终端个人 Agent 交互界面。
