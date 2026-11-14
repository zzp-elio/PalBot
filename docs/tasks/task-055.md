---
id: task-055
title: TUI 粘贴媒体路径自动暂存附件，点 × 后状态栏与待发列表同步
status: done
depends_on: [task-054]
created: 2026-11-14
---

开始前先读 AGENTS.md 和 STATE.md。

> 用户 2026-11-14 已确认修复范围。未经用户审核同意，不要开始改代码。
> 不新建决定。存储层、会话格式和 Responses 组装沿用 [决定 004](../decisions/004-多模态存储与Responses-API图片音频设计.md) 与 [task-029](task-029.md) 的双篮子；本卡只改 TUI 暂存与状态提示。
> 行号以 PalBot `8f71bff` 为准，实施时再核对。

## 为什么做

1. **拖入图片或音频后，路径会留在输入框里**，必须再按一次 Enter 才进入附件托盘。用户期望拖入后立刻变成附件，输入框只留下已经写好的文字，路径不要挡打字。根因是：终端拖入通常以整段 `Paste` 进入输入框，而 `HistoryInput`（`tui.py` 约 319-361 行）没有处理粘贴；路径识别只发生在 `handle_input_submitted`（约 829-913 行），且要求整段输入都是纯路径。
2. **路径后面若还写了问题**，例如 `'…/孟屯png.png'，这个图片看看`，整段被当成普通文字发送，附件篮进不去。会话里已有真实记录。这是同一套「只认纯路径再回车」的限制。
3. **点 × 后胶囊会消失，待发列表也会去掉该文件，下一条消息不会再带给模型**；但状态栏仍显示「已暂存附件: …」。`handle_remove_attachment`（约 820-828 行）只刷新托盘并拉回焦点，没有调用 `_refresh_default_status` 或改成剩余附件的提示。用户会以为没删掉。

## 参考的 OSS 实现

- **nanobot**（`/Users/zzp/zzp/oss-ref/nanobot/packages/client-events/attachments.ts`）：`pastedFilePath`（约 26-39 行）只判断「这一段粘贴本身是不是独立路径」，明确写了 never search prose/code for one；`PastedPathRange`（约 40-45 行）只覆盖这次粘贴的原文范围，不扫描整个输入框。本卡按同样原则：只看 `Paste` 事件的 `event.text`，不要在 `Input.Changed` 里扫描整框，以免把普通讨论里的路径误附上。
- **Hermes**（`/Users/zzp/zzp/oss-ref/hermes-agent/hermes_cli/cli_terminal_input.py`）：`_resolve_attachment_path`（约 86-137 行）处理引号、`~`、`\ ` 空格和 `file://`；`_detect_file_drop`（约 145-180 行）在提交时识别开头的拖入路径，剩余文字当提问。本卡在粘贴时就消费路径（让路径不进输入框），比它更早一层；解析规则沿用 PalBot 现有的引号、转义空格、多路径，`file://` 若改动很小可一并加上，但不是本卡必须新功能。提交时的 Enter 与 `/image` `/attach` `/audio` 仍作为回退保留。
- 本项目已有双篮子：`pending_attachments` 与文字分开，发送时才调用 `create_multimodal_message`。本卡不改这条数据流，只改「何时进入托盘」和「删除后如何提示」。

## 如何做（技术实现）

### A. 粘贴媒体路径时自动暂存

1. 把 `handle_input_submitted` 里现有的路径探测（单路径去引号、`\ ` 转义、`shlex` 多路径、仅当全部 token 都是已存在的媒体文件才成立）抽成小函数，Paste 与 Enter 共用，避免两套规则。
2. 在 `HistoryInput` 拦截 `Paste`（覆盖 `_on_paste` 或等价入口，先于默认插入）。只检查 `event.text`（可按现有输入框逻辑取第一行），不要看输入框里已有的全部文字：
   - 若整段粘贴就是一个或多个已存在的图片/音频文件，则加入 `pending_attachments`（已有则去重）、刷新托盘、更新状态栏、`event.stop()`，**不要把路径插入输入框**；已有草稿和光标位置保持不变。
   - 若是普通文字，或「路径后面还跟了其他文字」的混合粘贴，走原来的插入行为，不要自动暂存。
3. 终端边界要写进测试和备注：VS Code / 多数 xterm 会把拖入文件做成括号粘贴，从而触发 Textual 的 `Paste`（8.2.8 由 App 转给当前焦点控件）。**不能承诺所有终端都会发 `Paste`**；若终端按键逐字注入、或输入框当时没有焦点，粘贴拦截不会触发。这时必须仍能用现有的「纯路径回车」和 `/image` `/attach` `/audio` 暂存，不能删掉这条回退。
4. `file://`（含百分号解码）若只是在共用探测函数里加几行即可，建议加上并补测试；不要为此再扩一套 URL 解析器。做不到就保持现状，卡片验收不以它为必须项。

### B. 点 × 后状态栏与待发列表同步

`handle_remove_attachment` 在从 `pending_attachments` 移除并刷新托盘之后：

- 若托盘已空：调用 `_refresh_default_status()`，不要再显示「已暂存附件」；
- 若还有剩余附件：状态栏改为反映**当前剩余**文件（数量或文件名），与列表一致。

删除本身已按 `attachment_path` 从列表移除，发送时 914-916 行会拷贝当时的 `pending_attachments`。不要改 MediaStore / `create_multimodal_message` / `to_wire` 的组装逻辑。只要列表已去掉该文件，下一条消息就不会带上它；本卡要补的是提示，并用测试钉死「删除后发送不含该媒体」。

### C. 测试

用 Textual `run_test` / `Pilot`，不要只调用 `button.press()`：

- `pilot` 触发 `Paste`：纯路径、带引号、转义空格、多个媒体路径 → 进入托盘，输入框为空或仍是原草稿，光标合理；
- 普通文字粘贴、以及「路径 + 提问」的一段粘贴 → 插入输入框，不自动暂存；
- 先有草稿再粘贴路径 → 路径进托盘，草稿还在；
- `pilot.click` 点胶囊（点完后若有剩余，要重新查询再点，因为托盘会重挂）：胶囊消失，状态栏与 `pending_attachments` 一致；
- 删除后再输入文字发送（stub 模型，不真发请求）：`history` 与 `build_input`/`to_wire` 中不得再出现该图片或音频。

沿用 `tests/conftest.py` 已有的禁止下载模型夹具；会话和媒体目录只用测试临时目录。

## 要创建或修改的文件

- `src/palbot/tui.py`（路径探测抽取、`HistoryInput` 的 Paste、删除后的状态栏；若暂存逻辑需要从 Input 通知 App，只在 `tui.py` 内用现有 app 方法或一条内部消息，不要新模块）。
- `tests/test_multimodal_dual_basket.py` 和/或 `tests/test_tui.py`（Paste、真实 click、删除后发送）。
- `STATE.md`（本卡状态）。不新建决定，不改 `media.py` / `wire.py` / `agent.py`，不改 guide（产品未稳定）。

## 验收标准

1. 将已存在的图片或音频路径作为 `Paste` 送入聚焦的输入框：该文件进入附件托盘，输入框不留下这条路径；若粘贴前已有草稿，草稿和光标仍在。
2. 一次粘贴多个媒体路径（现有引号 / `shlex` 能拆开的形式）：全部进入托盘，输入框不留下这些路径。
3. 粘贴普通文字，或粘贴「路径后面还跟了话」：输入框插入这段文字，不自动加入附件。
4. 纯路径按 Enter、以及 `/image` `/attach` `/audio` 仅路径暂存，行为与现在一致，作为未收到 `Paste` 时的回退。
5. `pilot.click` 点 × 后：对应胶囊消失，`pending_attachments` 去掉该文件；若已空，状态栏不再显示「已暂存附件」；若还有剩余，提示与剩余文件一致。
6. 删除某附件后再发送文字：用户消息和 `build_input`/`to_wire` 都不含该媒体块。
7. `uv run pytest tests/test_multimodal_dual_basket.py tests/test_tui.py`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 通过；`git diff --check` 无问题。

## 不要做的事

- 不要在每次 `Input.Changed` 时扫描整框文字来「发现路径」，以免把讨论中的路径误附上。
- 不要承诺所有终端都会发出 `Paste`；不要为个别终端做逐字注入的复杂猜测。
- 不要把语音录音听写做进本卡。
- 不要改聊天区抢焦点、全局 Enter 绑定、记忆系统或上下文压缩。
- 不要改会话存储格式、`MediaStore`、`to_wire` 包络或音频转写。
- 不要把 `file://` 做成必须交付的大功能；不要新造一套与现有探测不一致的解析器。
- 不要为这次交互新建决定文件，也不要改写已提交的决定正文。

## 备注

- 用户已确认：点 × 后胶囊会消失，问题只是状态栏还显示已暂存；删除成功后该文件不会再发给模型。
- 输入框未聚焦时，Textual 8.2.8 会把 `Paste` 转给当前焦点（例如聊天滚动区），本卡不修焦点问题。
- 语音听写（快捷键开始/结束，转写进输入框且不自动发送）另做，不混入本卡。

- 实施前复核（2026-11-14）：nanobot `955b1ed` 的 `packages/client-events/attachments.ts:27-39` 在 `pastedFilePath` 中只认独立粘贴文本；Hermes `1fcc57e6` 的 `hermes_cli/cli_terminal_input.py:86-137,145-180` 在 `_resolve_attachment_path` / `_detect_file_drop` 中先尝试完整路径，再尝试拆分。本卡复用这些交互原则。锁定的 Textual 8.2.8 中，`app.py:4142` 把 `Paste` 转给焦点控件，`widgets/_input.py:756` 默认插入首行。

### 实现与自测（2026-11-14）

- `tui.py` 让粘贴和回车共用整段媒体路径识别，支持本地 `file://` 和百分号解码。暂存与点击移除后都按当前待发列表刷新状态栏。发送仍使用已有双篮子，会话格式和音频转写未改动。
- 验收 1–3：用 Textual App 的真实粘贴分发验证图片、音频、引号、转义空格、多文件和 URI，重复粘贴不重复添加，草稿与光标保持不变。普通文字、路径带说明、多行混贴与包含缺失文件的粘贴均交回 Textual 默认行为。
- 验收 4：纯路径回车及 `/image`、`/attach`、`/audio` 都可暂存；测试也确认输入框未聚焦时粘贴不会暂存。终端若只逐字注入路径，仍可按 Enter。实际 Finder 和 VS Code 拖拽本次未单独实测。
- 验收 5–6：Pilot 实际点击移除音频后，剩余胶囊和状态栏只显示图片；重新查询后再移除图片，托盘清空、状态栏回到就绪。随后发送文字，历史与假客户端收到的请求输入均仅含文字，媒体目录没有写入 blob。
- 验收 7：任务指定的两组测试共 52 项通过，全量 pytest 503 项通过。Ruff、任务卡一致性检查与 `git diff --check` 通过。实现待 Mika 审查。

### 已知限制（2026-11-14，用户确认）

用户在 iTerm 实测拖入可自动暂存；VS Code 集成终端拖入仍需按 Enter（该环境把路径当作普通字符写入，不发 Textual 的 `Paste`）。用户已接受此差异，不强制适配 VS Code。本卡验收仍以 Paste 方案为准。
