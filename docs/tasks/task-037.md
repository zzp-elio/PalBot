---
id: task-037
title: TUI 卡片不再把外部文本当 markup 解析（修复 MarkupError 崩溃）
status: done
depends_on: [task-036]
created: 2026-11-11
---

开始前先读 AGENTS.md 和 STATE.md。

> 优先级：**P0**（用户实际遇到，TUI 直接退出）。排在原 M1（证书）、M2（git branch）修复卡之前，它们顺延为 task-038、task-039。
> 本卡已讨论，用户于 2026-11-11 授权。只改显示层，不要扩大范围，不改 agent、security、sandbox。

## 为什么做

2026-11-11 15:29，用户让 PalBot 联网查论文。模型调用 `run_shell`，参数里有一段 Python：

```text
for url in ['https://api.crossref.org/works?query.title=MemoryQA&rows=10','https://api.openalex.org/works?search=MemoryQA&per-page=10']:
```

TUI 立刻崩溃退出：

```text
textual.markup.MarkupError: Expected markup value (found "&rows=10','https://api.openalex.org/works?search=MemoryQA&per-page=10']:\n try:\n  r=requests.get(url,timeout=20)").
```

调用链（按实际执行顺序）：

1. `tui.py:777` / `:1213` 挂载 `ToolCallCard(name, args)`。
2. `ToolCallCard._format()`（`tui.py:473-487`）把参数用 `rich.markup.escape()` 处理后，拼进 `f"[dim #94a3b8]↳ 参数: {safe_args}[/dim #94a3b8]"` 这个 **markup 字符串**。
3. `Static` 默认 `markup=True`，渲染时走 `textual/visual.py:103` 的 `Content.from_markup(obj)`。
4. Textual 把 `['https:...` 当成标签开头，读到 `=`、`&` 报错，异常一路冒到 `app.run()`，程序退出。

**为什么转义没挡住**（已在用户 Mac 上复现，textual 8.2.8 / rich 15.0.0）：

- Rich 的 `escape()` 只转义 `[` 后面紧跟字母、`#`、`/`、`@` 的情况，`['` 不在其中，原样保留。
- 换成 `textual.markup.escape()` 也一样：对这个字符串输出不变，`Content.from_markup` 仍然报错。

结论：**对外部文本做转义不可靠，正确做法是外部文本根本不进入 markup 解析器。**

同类隐患（同一个根因，一起修）：

| 位置 | 外部文本来源 |
|---|---|
| `ToolCallCard`（`tui.py:464-487`） | 工具名、参数、结果预览（模型和命令输出，完全不可控） |
| `InterjectionCard`（`tui.py:490-498`） | 用户插话内容 |
| `SystemNoticeCard` 的 `markup=False` 分支（`tui.py:501-509`） | `str(e)` 异常信息（`:1064`、`:1263`）、环境变量名（`:743`）、警告（`:747`）、`notice`（`:1223`） |

另外，有几处固定文字里本身就带方括号，会被 Textual 当成标签而**静默吞掉**，需要在测试里确认：`InterjectionCard` 的 `[已排队插话]`、`CacheStatsCard` 的 `[提示词缓存]`、`/sandbox` 提示里的 `[ON]` / `[OFF]`（`tui.py:1024-1036`）。

## 参考的 OSS 实现

| 来源 | 位置 | 做法 |
|---|---|---|
| Textual 源码 | `.venv/.../textual/visual.py:103`：`Content.from_markup(obj) if markup else Content(obj)`；`Static.__init__(content, *, markup=True, ...)`；传入 `rich.text.Text` 时走 `Content.from_rich_text`，不做 markup 解析 | 不想被解析，就传 `Text` / `Content` 对象，或 `markup=False` |
| PalBot 自己 | `UserMessageCard`（`tui.py:359-365`）：`Text.from_markup(固定头) + Text(用户正文)` 再 `Text.assemble`；task-035 的 `ApprovalModal`：`Static(Text(self.command))` | **固定样式头可以用 markup，外部正文一律 `Text(...)`**。本卡照这个已有写法推广 |

oss-ref 里没有基于 Textual 的项目可抄，所以以 Textual 源码行为和 PalBot 已有写法为准。

## 如何做（技术实现）

1. `ToolCallCard`：`_format()` 改为返回 `rich.text.Text`，用 `Text.assemble((固定前缀, 样式), (外部文本, 样式), ...)` 拼接；工具名、参数、结果预览都作为纯文本段。删掉这里对 `escape()` 的使用。
2. `InterjectionCard`：同样改成 `Text.assemble`，`[已排队插话]` 作为普通文字显示出来。
3. `SystemNoticeCard`：
   - `markup=False`（默认）分支：`Text.assemble(("! ", 样式), (notice, 样式))`，不再用 `escape()`。
   - `markup=True` 分支只给 PalBot 自己写死的提示用，保持不变；但其中字面方括号（如 `[ON]`、`[OFF]`）要么改成不带方括号的写法，要么改为 `Text` 拼接，保证能显示出来。在类注释里写明「`markup=True` 只能传代码里写死的文字，绝不能拼外部内容」。
4. `CacheStatsCard`：改为 `Text`，让 `[提示词缓存]` 正常显示。
5. 删掉不再使用的 `from rich.markup import escape`（如果全文件已无用处）。
6. 不改卡片的 CSS class、挂载顺序和外观颜色。

## 要创建或修改的文件

- `src/palbot/tui.py`、`tests/test_tui.py`、`STATE.md`。
- 新增决定 012 和对应的调研笔记，记录 Textual 版本、渲染路径和复现证据。决定 011 留给 task-038 的新裁决。

## 验收标准

1. 新增回归测试（`tests/test_tui.py`）：在 Textual `run_test()` 里挂载 `ToolCallCard("run_shell", args)`，其中 `args` 包含上面那段原样字符串（`['https://...&rows=10','https://...&per-page=10']`）；断言不抛异常，并且渲染出的纯文本里包含 `&rows=10` 和 `['https://`。
2. 同样的字符串作为工具**结果**、`InterjectionCard` 内容、`SystemNoticeCard(str(...))` 内容各测一次，不崩、原文可见。
3. 额外覆盖：`[bold]不该变粗[/bold]`、`[/]`、`[link=x]`、单独的 `[`、`]`、`\[` 作为外部文本时原样显示，不被解释成样式。
4. `[已排队插话]`、`[提示词缓存]`、`/sandbox on` 提示里的开关字样都能在渲染结果里看到。
5. `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 全部通过。
6. 手动：`palbot` 里让模型执行一条参数含 `['a=1&b=2']` 的 `run_shell`，TUI 不退出，工具卡片原样显示。

## 不要做的事

- 不改 Agent、权限或沙箱逻辑，不改卡片的 CSS class、顺序和颜色。

## 备注

- 这是显示层 bug，和 036 的审批记忆无关；但两张卡都改 `tui.py`，所以依赖 036 完成后再做，避免冲突。
- 证书和 git branch 修复由 task-038 重新排期。本卡只同步自己的状态。
- 见 [决定 012](../decisions/012-TUI外部文本按字面渲染.md) 和 [Textual 调研记录](../research/task-037-textual-markup.md)。
- 验证：全量 pytest 321 项通过，覆盖 Textual 实际挂载、字面标签和沙箱开关提示。未连接真实模型。
- task-038 整理同一弹窗时，确认按钮键位也按字面渲染，并保留工具标题、参数和结果各自的样式。
- 更正（2026-11-11 复审）：证书（M1）和 git branch（M2）修复卡是 task-039、task-040。037 漏掉的附件文件名、顶栏路径见 task-043。
