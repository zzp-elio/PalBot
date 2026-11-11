---
id: task-043
title: 037/038 的小尾巴：附件文件名、顶栏路径不再当 markup 解析；shell 侧 .env.example 豁免不分大小写
status: done
depends_on: [task-038]
created: 2026-11-11
---

开始前先读 AGENTS.md 和 STATE.md。

> 优先级：**P0**（和 037 同一类崩溃，用户拖入特定文件名就会让 TUI 退出）。排在 task-039 之前做，039 已改为依赖本卡。
> 来源：Mika 对 task-037 / task-038 的复审（2026-11-11，问题 M1、L2）。用户于 2026-11-11 同意建卡。
> 只改两处：`tui.py` 里把外部文本拼进 markup 的剩余位置；`security.py` 里 `.env.example` 豁免的大小写。不改审批逻辑、Safety Floor 清单、沙箱、卡片样式颜色。
> **不新建决定**：第一部分沿用 [决定 012](../decisions/012-TUI外部文本按字面渲染.md)（外部文本按字面渲染）；第二部分沿用 [决定 011](../decisions/011-审批记忆只记完整命令且仅本会话.md) 里「敏感文件名统一不分大小写比较」，只是把 shell 侧的豁免补齐。

## 为什么做

### 1. 037 漏掉的 markup 位置（M1）

task-037 把卡片改成了 `rich.text.Text`，但还有几处把**文件名或路径**直接拼进 Textual markup 字符串（行号对 3743f07 核实）：

| 位置 | 写法 | 外部文本 |
|---|---|---|
| `tui.py:774-776` `_refresh_attachment_tray` | `Button(f"{icon} {p.name} ✕")`，Button 的字符串标签按 markup 解析 | 附件文件名 |
| `tui.py:810-812` 单个附件暂存 | `_update_status_bar(f"[#38bdf8]● 已暂存附件: {icon} {p.name}…[/#38bdf8]")` | 附件文件名 |
| `tui.py:860-862` `/image`、`/attach`、`/audio` 暂存 | 同上 | 附件文件名 |
| `tui.py:683-691` 顶栏 `#header-title` | `Label(f"…[dim]{self.model} · 随时待命[/dim]…[dim]{self.session_path} · …[/dim]")` | 模型名（`.env`）、会话路径 |

复审实测（Textual `run_test`，同样的 `Label.update` / `Button` 写法）：

| 文件名 / 路径 | 结果 |
|---|---|
| `shot['a=1&b'].png` | **MarkupError**（和 037 原崩溃同型） |
| `x[/].png` | **MarkupError** |
| `a[b].png` | 显示成 `a.png`（静默吞字） |
| `图 [final].png` | 显示成 `图 .png` |
| `[red]y.png` | 显示成 `y.png` |
| 会话路径 `/tmp/a[b=c&d]/main.jsonl`、`/tmp/x[/]/m.jsonl` | **MarkupError**（启动时就崩） |
| 模型名 `gpt[beta]` | 显示成 `gpt` |

### 2. shell 侧 `.env.example` 豁免区分大小写（L2）

task-038 让文件工具 `is_sensitive_path` 不分大小写，`.ENV.EXAMPLE` 可读；但 `run_shell` 的 `is_sensitive_command`（`security.py:316-323`）仍用区分大小写的子串判断豁免，而且只要命令里出现 `/.env` 就不豁免。default 模式实测（3743f07）：

| 命令 | 现在 | 应为 |
|---|---|---|
| `cat .env.example` | ALLOW | ALLOW |
| `cat .ENV.EXAMPLE` | **DENY** | ALLOW |
| `cat ./.env.example` | **DENY** | ALLOW |
| `cat docs/.Env.Example` | **DENY** | ALLOW |
| `cat .env.example .ENV` | DENY | DENY |
| `cat .env.example; cat .env.local` | DENY | DENY |
| `cat .ENV.LOCAL` | DENY | DENY |

这些都是误拒（偏安全），不是放行漏洞，但和文件工具不一致。

## 参考的 OSS 实现

无需新查。第一部分照 PalBot 已有写法（`UserMessageCard`、037 改过的 `ToolCallCard`）和决定 012；第二部分只改比较方式。

## 如何做（技术实现）

1. `_update_status_bar(self, text: str | Text)`：接受 `Text`。三处附件提示改为 `Text.assemble(("● 已暂存附件: ", "#38bdf8"), (f"{icon} {p.name}", "#38bdf8"), ("（请输入指令后按 Enter 发送）", "#38bdf8"))` 或整体 `Text(…, style="#38bdf8")`。其他只含代码里写死文字的状态栏调用可以保持 markup 字符串不动。
2. 附件托盘：`Button(Text(f"{icon} {p.name} ✕"), classes="attachment-pill")`。
3. 顶栏 `#header-title`：把 `self.model`、`self.session_path` 作为 `Text` 段拼接（`Text.assemble` 或 `Text.from_markup(固定部分)` + `Text(外部部分, style="dim")`），图案和颜色不变。
4. **全文排查**：`rg -n 'f"\[|f"[^"]*\[/|Button\(f|Label\(f|_update_status_bar\(f|markup=True' src/palbot/tui.py`，以及 `cli.py` 里是否有 Rich markup（CLI 用 `print`，预计无）。逐处确认插值的变量是否可能来自外部（文件名、路径、模型名、用户输入、工具输出、异常信息）。外部的一律改 `Text`；内部固定值（mode、数字、`_status_mode_tag()`）可以保留，在备注里列出排查清单和结论。
5. `security.py` `is_sensitive_command`：豁免改为按 token 不分大小写替换，例如 `re.sub(r"(?i)\.env\.example(?=$|[\s/\"'])", "env_example_placeholder", cmd)` 后再跑 `SENSITIVE_COMMAND_REGEXES`；删掉「出现 `.env.local` / `.env.prod` / `/.env` 就不豁免」的子串判断（替换后剩下的 `.env*` 照样会被正则拒绝）。不改 `SENSITIVE_COMMAND_REGEXES` 本身。

## 要创建或修改的文件

- `src/palbot/tui.py`、`src/palbot/security.py`。
- `tests/test_tui.py`、`tests/test_security.py`。
- `STATE.md`（本卡状态）。不新建决定，不改决定 011、012 正文。

## 验收标准

1. `tests/test_tui.py` 新增 run_test：在 `tmp_path` 下真实创建 `shot['a=1&b'].png`、`x[/].png`、`a[b].png`（内容随便），分别走「输入框粘贴路径」和 `/image <路径>` 两条暂存路径；断言不抛异常，状态栏和附件托盘按钮的渲染纯文本里**原样**包含完整文件名（含方括号）。
2. 以 `session_path=tmp_path / "a[b=c&d]" / "main.jsonl"` 启动 `PalBotApp` 不崩，顶栏原样显示该路径；模型名 `gpt[beta]` 原样显示（用 monkeypatch 或构造参数，不读真实 `.env`）。
3. 第 4 步排查清单写进备注：每处 markup 字符串 → 插值来源 → 保留 / 已改。
4. default 模式下 `cat .ENV.EXAMPLE`、`cat ./.env.example`、`cat docs/.Env.Example` ALLOW；`cat .env.example .ENV`、`cat .env.example; cat .env.local`、`cat .ENV.LOCAL`、`cat .env` 仍 DENY；Turbo 下后四条同样 DENY。只调用判定函数，不执行命令。
5. 037、038 原有测试全部保留并通过；`uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 全部通过。
6. 手动（可选）：TUI 里 `/image` 一个名为 `shot['a=1&b'].png` 的图片，界面不退出，托盘和状态栏原样显示。

## 不要做的事

- 不改审批记忆、Safety Floor 清单、沙箱、`is_sensitive_path`。
- shell 侧**不新增** `.pem`、`.key`、`.git` 的检测（`cat k.PEM`、`cat .GIT/config` 在 default 下放行是现有设计，靠沙箱；由 task-041 在 guide/05 写清楚）。
- 不新建决定，不改卡片 CSS class、颜色和挂载顺序。

## 备注

- 复审报告在 Mika 的工作区（`palbot-review-037-038.md`），本卡已摘录全部证据，Codex 不需要看报告。
- 行号对 3743f07 核实；动手前再 `rg` 一次。
- 验收调整：`x[/].png` 中的 ASCII 斜杠是路径分隔符，无法作为单个文件名创建。真实附件用 `x[red].png` 覆盖标签吞字，保留卡片里的 `shot['a=1&b'].png` 覆盖解析异常。

### Markup 排查

| 位置 | 插值来源 | 处理 |
|---|---|---|
| `compose()` 的 `#header-title` | 配置的模型名、会话路径、历史条数 | 用 `Text.assemble` 拼接字面文本，只有固定图案和品牌文字交给 markup |
| `_refresh_attachment_tray()`、单路径暂存、`/image`、`/attach`、`/audio` | 附件文件名、内部图标 | 按钮和状态栏均传 `Text` |
| 多文件暂存、`_refresh_default_status()`、`_handle_usage()`、`_on_turn_completed()` | 附件数量、模式标签、缓存计数和百分比 | 保留现有 markup |
| `UserMessageCard`、`AssistantMessageCard`、`ReasoningCard` 的标题 | 固定标题、PalBot 徽章、字符数和展开提示 | 保留标题 markup。用户正文和推理文字走 `Text`，助手回复仍走已有 Markdown 渲染 |
| `extract_text_content()` 的媒体摘要 | 文件名、尺寸、大小 | 保留。用户卡和工具结果在 `Text` 中使用这些摘要，没有将其交给 Textual markup 解析 |
| `SystemNoticeCard(markup=True)` 的调用 | 权限模式、沙箱开关、固定描述 | 保留。模式切换值经过三档枚举校验。外部异常、环境变量名和提示走默认的 `Text` 分支 |
| 其他标签、审批弹窗和工具、插话、缓存卡片 | 固定文案或已封装的外部文本 | 固定文案保留，命令、工具结果和插话已走 `Text` |
| `cli.py` | 终端输出 | 使用 `print`，未找到 Rich/Textual markup 入口 |

### 验收结果

1. Textual `run_test` 用三个真实临时文件验证粘贴路径和 `/image`。托盘按钮、状态栏均原样保留文件名。
2. 用 `gpt[beta]` 和 `a[b=c&d]/main.jsonl` 启动 TUI，顶栏原样显示模型名与完整路径。
3. 已核对上表中的 TUI 渲染入口和 CLI 输出。
4. 策略测试核对大小写及相对路径的模板豁免。default 和 Turbo 下，同一命令内出现其他敏感路径时仍拒绝。测试只调用判定函数。
5. `uv run pytest` 全量 277 项通过，037/038 旧测试全部保留。`uv run ruff check .` 与 `uv run python scripts/check_tasks.py` 均通过。
6. 可选手动项由上述 TUI 自动测试覆盖实际输入和渲染路径。
