---
id: task-022
title: TUI 前端美化与输入历史回溯
status: done
depends_on: [task-021]
created: 2026-11-06
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

1. **Personal Agent 的前端质感与人机亲和力（痛感先行）**：
   PalBot 是一个像同事一样常驻在用户本地的 Personal Agent。此前 task-020 虽然搭建了基础的 TUI 结构，但视觉依然偏素，缺乏如 Claude Code 和 OpenCode 那种让人赏心悦目的专业质感：
   - 头部缺少鲜明亲切的品牌标识与清晰的会话上下文元数据面板；
   - 消息卡片缺乏细腻的微色差边框与角色胶囊；
   - 底部输入框缺乏终端用户最依赖的“方向键上下回溯历史输入（`↑ / ↓`）”功能。
2. **纯前端复杂度约束（后端零污染）**：
   用户明确指示：“在不增加其他模块复杂度的情况下（只增加 TUI 前端的复杂度）美化这个 TUI，把重心放在核心能力上”。
   因此本任务严格限定在 `src/palbot/tui.py` 内部，纯视觉与交互层升级，绝不碰任何后端协议、流装配或 Agent 循环代码。

## 开源产品给予的经验与设计启示

1. **`claude code` (视觉对标与交互标杆)**：
   - 启示：
     - 头部标志性 ASCII 形象搭配精炼的会话元数据（版本、模型名、会话目录）；
     - 底部输入框采用极简提示符 `❯ `，保持光标绝对稳定；
     - 状态栏集成模式、Token 用量与快捷键胶囊。
2. **`opencode` (`/Users/zzp/zzp/oss-ref/opencode/packages/tui/`)**：
   - 源码位置：`src/logo.ts`, `src/component/session-frame.tsx`, `src/component/usage.tsx`
   - 核心启示：
     - **左侧重音线（Accent Line）设计**：不同角色采用不同色相的高对比色标（用户天蓝、思考琥珀、工具宝蓝、正文透明、插话品红），极大降低阅读负担；
     - **输入组件历史栈**：将用户过去敲过的 Prompt 维护在内存数组中，按 `Up` / `Down` 键轻松回放，极大提升高频开发者的输入效率。

## 如何做（技术实现）

```mermaid
flowchart TD
    TUI["PalBot TUI 视觉系统重构"]
    
    subgraph Header ["1. 品牌头部 Header"]
        Mascot["🤖 PalBot 像素吉祥物与版本标识"]
        Meta["模型名 · 状态指示器 · 会话文件路径"]
    end
    
    subgraph Cards ["2. 结构化卡片家族"]
        UserCard["用户卡片: 👤 你 [时间戳] + 天蓝左边框"]
        ReasoningCard["思考卡片: ⚡ 思考推演中... + 琥珀黄面板"]
        ToolCard["工具卡片: 🛠️ 工具名称 + 参数与输出预览"]
        AssistantCard["助手卡片: 🤖 PalBot + Rich Markdown 语法高亮"]
        CacheCard["缓存卡片: ⚡ 命中率百分比标签"]
    end
    
    subgraph Composer ["3. 交互增强 Docked Composer"]
        History["内存历史栈: _input_history + 游标回放 (↑/↓ 键)"]
        Prompt["提示符 '❯ ' + 底部一体化状态栏"]
    end
    
    TUI --> Header
    TUI --> Cards
    TUI --> Composer
```

### 1. 视觉体系升级与深色曜石主题（`src/palbot/tui.py`）
- 升级 CSS 样式表：
  - 采用 Obsidian/Zinc 深色系（`#18181b` 背景，`#27272a` 卡片面板，`#3f3f46` 分割线）；
  - 精致的角色左边框：用户 `#38bdf8`（天蓝），助手 `#34d399`（薄荷绿），思考 `#eab308`（琥珀黄），工具 `#60a5fa`（宝蓝），插话 `#d946ef`（品红）；
  - `HeaderBar`：加入 PalBot 机器人形象、模型名称、当前会话信息；
  - `AssistantMessageCard`：流式期间显示最新文字，收口时调用 Rich Markdown 语法高亮；
  - `ReasoningCard`：动态动画标签与思考内容层次分明。

### 2. 输入历史回溯（`Input History`）
- 在 `PalBotApp` 中维护：
  - `self._input_history: list[str] = []`
  - `self._history_cursor: int = -1`
- 监听键盘动作：
  - 按下 `up`（上方向键）：若光标在输入框中，回放上一条用户历史输入；
  - 按下 `down`（下方向键）：回放到下一条用户历史输入或清空为草稿；
  - 用户按下 Enter 提交时，将非空文本追加至 `_input_history` 并重置游标。

## 要创建或修改的文件

- **修改**：`src/palbot/tui.py`（TUI 组件卡片视觉美化、CSS 调优、输入历史 ↑/↓ 支持）
- **修改测试**：`tests/test_tui.py`（增加输入历史回溯单元测试、验证卡片结构与状态栏展示）

## 验收标准

1. 启动 TUI 呈现精美品牌 Header 与分层卡片；
2. 用户在底部输入框输入内容并提交后，按向上键（`Up`）能准确回显上一条输入，按向下键（`Down`）能前进；
3. 各卡片族群在流式渲染与收口时样式协调、语法高亮正常；
4. 核心后端代码（`agent.py`、`wire.py`、`stream.py` 等）零改动；
5. `uv run pytest`、`uv run ruff check .`、`python3 scripts/check_tasks.py` 严格全绿。

## 不要做的事

- 严禁触碰任何核心后端与协议逻辑。
- 不增加无意义的前端外部大依赖。
- 不修改 `.env`。

## 备注

- 严格践行“不增加其他模块复杂度，只增加 TUI 前端美观度与易用性”的原则：
  1. `src/palbot/tui.py`：对齐 Claude Code 经典终端美学，引入标志性像素头像、曜石黑沉浸式背景（`#18181b`）、分角色高对比 Accent Line 边框体系（用户天蓝、思考琥珀、工具宝蓝、正文透明、插话品红）。
  2. 实现 `HistoryInput(Input)`，支持 `↑ / ↓` 方向键循环回溯历史输入栈，并具备草稿保护（Down 到底自动恢复未发送草稿）。在挂载时自举继承本会话历史用户消息。
  3. 助手回复采用 `Group(Text, Markdown)` 语法高亮渲染。
  4. 87 个单元测试全量通过，Ruff 静态检查全绿，任务卡与 `STATE.md` 一致性检查通过。零污染核心后端。
