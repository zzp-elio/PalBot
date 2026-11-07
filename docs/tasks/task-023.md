---
id: task-023
title: TUI 极客陪伴灵动风格升级与主标识统一
status: done
depends_on: [task-022]
created: 2026-11-07
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

1. **摆脱高饱和“小丑配色”，回归克制优雅的现代终端审美（痛感先行）**：
   在 task-022 中，TUI 存在刺眼的荧光绿（`[bold green]`）、杂乱的深蓝大块（`#1e293b`）与高反差边框，在深色背景下色彩冲突强烈，用户指出“颜色有点小丑”。需要全面剔除刺眼色彩，升级为协调自然的现代开发者调色盘。
2. **拒绝“少女风过度包装”，确立“极客灵动可爱（Geek & AI Companion）”主标识**：
   用户明确指示：“不要那种少女的可爱，参考 Claude Code 的图标、Grok Bot 的图标，以及 OpenAI Dots Felipe（头戴黑贝雷帽的蔚蓝灵动云朵伴侣）”。用户更进一步要求：“采用这个风格吧！最好是 1:1 复刻这个风格出来”。
3. **彻底替换“傻傻的机器人图标（`🤖`）”，实现全视口标识一体化**：
   顶部 Header 采用 4 行工整对齐的 Felipe 蓝云贝雷帽伴侣，搭配底部的白色药丸胶囊微标 `PalBot`；消息流中 PalBot 回复采用呼应的云朵药丸微标 `☁️ PalBot`，告别千篇一律的 `🤖`，确立 PalBot 独一无二的常驻陪伴感。
4. **保持后端零污染铁律**：
   本任务严格限定在 `src/palbot/tui.py` 与 `tests/test_tui.py` 内部，纯前端视觉与样式优化，核心后端代码零修改。

## 参考的 OSS 实现与前沿产品标杆

1. **`OpenAI Dots` 之 `Felipe`**：
   - 核心特征：蔚蓝色的灵动蓬松云朵身躯（`#38bdf8`），头顶倾斜佩戴带有小圆钮的黑色画家贝雷帽，中间拥有两颗黑白分明的大椭圆眼睛（`● ●`），底部附有纯白圆角药丸胶囊微标 `Felipe`；
   - 启示：用极简、现代、带有一丝法式俏皮艺术感的极客伴侣形象，既生动亲切，又兼具科技感，完全杜绝俗气与幼稚感。
2. **`Claude Code` (Anthropic CLI)**：
   - 启示：终端字符图形（Block Elements `█`, `▄`, `▀`, `◢`）具备跨平台原生字体渲染优势，质感极高。
3. **`OpenMausBot` (`/Users/zzp/zzp/oss-ref/OpenMausBot/`)**：
   - 源码位置：`src/components/CursorAvatar.tsx`, `src/lib/mascot.ts`
   - 启示：用简洁的几何光标状态与微表情赋予 AI 伙伴以生命感，色彩克制在优雅的 Slate / Zinc 体系内。

## 如何做（技术实现）

```mermaid
flowchart TD
    TUI["PalBot TUI Felipe 极客陪伴视觉重构"]

    subgraph Mascot ["1. 1:1 统一 Felipe 主标识 (Unified Mascot)"]
        HeadMascot["顶部 Banner: 贝雷帽 + 蔚蓝云身 + 双黑眼睛 ● ● + 白色药丸 PalBot 胶囊"]
        ChatMascot["消息卡片: ☁️ [ PalBot ] 胶囊替代 🤖 (全视口一体化)"]
    end

    subgraph Palette ["2. 现代开发者中性调色盘"]
        Bg["曜石黑底色: #18181b"]
        User["用户卡片: ❯ 你 + 天蓝强调 #38bdf8"]
        Bot["助手卡片: ☁️ [ PalBot ] 药丸标 + 柔和白文字 #f4f4f5"]
        Tool["工具卡片: 暗板岩灰 #1c1f26 + 柔蓝标 #93c5fd (告别深蓝大块)"]
        Reason["思考卡片: 暖琥珀 #fbbf24 + ⚡ 正在推理思考..."]
    end

    subgraph Composer ["3. 极简终端输入区 (Docked Composer)"]
        PromptIcon["提示符: ❯ 经典开发者提示符"]
        StatusBar["状态栏: ● 就绪 | Enter 发送 · ↑/↓ 历史 · 随时插话 · Ctrl+C 中断"]
    end

    TUI --> Mascot
    TUI --> Palette
    TUI --> Composer
```

### 1. 顶部 Header Felipe 像素伴侣构建
```text
 ▄●   ▄▄  PalBot v0.1.0 · 你的常驻 AI 伙伴
◢██████▄  gpt-6-luna · 随时待命
█ ● ● █   /Users/zzp/.palbot/main.jsonl · 94 条上下文
▀█████▀    PalBot 
```
- 第 1 行：黑色贝雷帽圆钮 `▄●` + 蔚蓝云顶 `▄▄`；
- 第 2 行：黑色帽檐 `◢███` + 蓝云额头 `███▄`；
- 第 3 行：两颗黑亮大眼睛 `█ ● ● █`；
- 第 4 行：圆润云底 `▀█████▀` + 白色药丸徽章 ` PalBot `。

### 2. 卡片与配色精细化调优
- **`UserMessageCard`**：`[bold #38bdf8]❯ 你[/bold #38bdf8]`，背景 `#27272a`，左边框 `#38bdf8`；
- **`AssistantMessageCard`**：`[bold #38bdf8]☁️ [/bold #38bdf8][bold black on #f4f4f5] PalBot [/bold black on #f4f4f5]` 药丸胶囊标，Markdown 优雅排版；
- **`ReasoningCard`**：`[bold #fbbf24]⚡ 正在推理思考...[/bold #fbbf24]`，背景 `#202023`，边框 `#f59e0b`；
- **`ToolCallCard`**：`[bold #93c5fd]🛠️ 工具 · {name}[/bold #93c5fd]`，背景从刺眼的 `#1e293b` 调整为低调的 `#1c1f26`，边框 `#60a5fa`；
- **`InterjectionCard`**：`[bold #c084fc]↳ [已排队插话][/bold #c084fc]`，边框 `#c084fc`，背景 `#231c2b`；
- **`CacheStatsCard`**：`[dim #6ee7b7]⚡ [提示词缓存] 命中 {cached}/{total} tokens ({pct})[/dim #6ee7b7]`。

## 要创建或修改的文件

- **修改**：`src/palbot/tui.py`（升级 Header Felipe 像素伴侣、消息卡片 `☁️ PalBot` 药丸胶囊、调优配色 CSS）
- **修改测试**：`tests/test_tui.py`（对齐更新断言，确保测试全部通过）

## 验收标准

1. 顶部 Header 1:1 呈现 OpenAI Dots Felipe（黑色贝雷帽 + 蔚蓝云身 + 黑眼睛 + 白色药丸徽章）；
2. 消息流中 PalBot 回复呈现统一的 `☁️ PalBot` 药丸胶囊微标，彻底移除旧版 `🤖` 与刺眼纯绿文字；
3. 工具卡片由刺眼深蓝大块调整为沉稳舒适的暗板岩灰体系；
4. 87 个单元测试全量保持通过；
5. `uv run ruff check .` 与 `python3 scripts/check_tasks.py` 严格全绿；
6. 核心后端代码零修改。

## 不要做的事

- 严禁修改任何核心后端逻辑与流式协议。
- 不引入少女风、粉红心形或花朵符号。
- 不修改 `.env`。

## 备注

- 用户授权全权负责前端设计与实现（“我真的睡了，前端你负责起来吧”），根据用户上传的 Felipe 截图完成 1:1 终端复刻与全套测试验证。

