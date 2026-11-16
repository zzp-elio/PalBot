---
id: task-062
title: Telegram 适配层短消息常见排版（成熟库 + 长文纯文本）
status: done
depends_on: [task-059]
created: 2026-11-14
---

开始前先读 AGENTS.md 和 STATE.md。

> 用户 2026-11-14 先暂缓 Markdown，随后明确同意先做「容易的、技术成熟的、加入之后基本不会引发其他 bug」的常见排版。认领时把本卡和 STATE 改为 `doing`，再改代码。
> 本卡只改 Telegram 适配层的出站展示，落在当前工作区已有的发送路径上（含 [task-059](task-059.md) 的关闭预览，以及 [task-060](task-060.md) 的 `_send_user_message`）。不要改写已完成的 057 / 058 / 059 / 060 卡片或决定 024 / 025 正文，不要回退 060 工具 description 里用户自己加的那句「及时的回复用户可以提升用户体验」，也不要把 060 文案断言问题并进本卡。不要提前实现或扩大 [task-061](task-061.md)。

## 为什么做

模型回复里经常有粗体、行内代码、代码块和链接，TUI 可以正常显示，Telegram 目前一律按纯文本发出，星号和反引号会原样出现在气泡里。用户已在真机确认图片和语音没问题，接着希望 Telegram 也能看懂这些常见格式。

Telegram 的格式规则和普通 Markdown 并不相同，不能给 `send_message` 打开一个全局 `parse_mode` 就完事：未转义的特殊字符会导致整条消息 400，系统提示、审批文案和本地 `/help` 也可能被误解析。完整做到和桌面聊天一样支持表格、公式或长文格式化拆分，风险明显高于收益。本卡只做短消息上已经有成熟库、失败可以退回纯文本的那一小部分，发送可靠性优先于排版完整度。

## 参考的 OSS 实现

- **官方 Bot API**：[formatting](https://core.telegram.org/bots/api/formatting.md) 支持 MarkdownV2、HTML 或直接传 `entities`；[sendMessage](https://core.telegram.org/bots/api/methods/sendmessage.md) 的 `text` 限制是「解析实体之后 1–4096 个字符」，不要把所有长度规则都从 entity 的偏移单位反推；[MessageEntity](https://core.telegram.org/bots/api/types/messageentity.md) 与 [entities](https://core.telegram.org/api/entities) 写明 `offset` / `length` 使用 UTF-16 码元。PTB 22.8 的 `send_message` 已接受 `entities=`，本卡继续用现有 `python-telegram-bot[socks]==22.8`，不要升级 PTB。
- **选用库（已离线实测，不是只看文档）**：`telegramify-markdown==1.4.2`（MIT，Python >=3.10，2026-10-30 发布）+ 其当前解析依赖 `pyromark==0.10.4`（MIT，Python >=3.11，2026-10-31 发布；Rust `pulldown-cmark` 绑定）。核心只多这两个包和已有的 `typing-extensions` 传递依赖，**不要**安装 mermaid extra（会引入 Pillow / aiohttp 等，本卡不需要）。`pyromark` 为 PalBot 所需的 CPython 3.11 提供官方 wheel（含 `macosx_11_0_arm64`、`macosx_10_12_x86_64` 和 manylinux）。只使用 `convert(markdown, *, latex_escape=False, config=...)`，得到 `(text, list[MessageEntity])`，用 `entities` 发送，**不要**设置 `parse_mode`。该库自带的 `MessageEntity` 可用 `type` / `offset` / `length` / `url` / `language` 等字段转成 PTB 的 `telegram.MessageEntity`。必须传入 `RenderConfig.isolated()` 的副本并清掉标题/链接/图片装饰符号、把无序列表记号设为 `-`；不要调用会改进程全局状态的 `get_runtime_config()`。不要使用 `telegramify()` / `telegramify_rich()`（会把代码抽成文件、可选渲染 Mermaid）。库还提供 `split_entities`，本卡**故意不用**它发多段格式化消息，以避免半段成功后再整段重发或切坏实体的风险。
- **实测样例（box 上临时 uv 环境，Python 3.11，未改 PalBot 依赖）**：`**粗体**`、`*斜体*` / `_italic_`、`` `行内代码` ``、围栏代码（含 `language`）和 `[链接](https://example.com/path)` 都能得到对应 `bold` / `italic` / `code` / `pre` / `text_link` 实体；中英混排、代码里的 `<>&`、普通段落与 `-` / `1.` 列表可保真；未闭合的 `**` 或 `` ` `` 保持字面量；emoji（如 😊、👨‍👩‍👧‍👦）下加粗的 UTF-16 偏移按 `utf-16-le` 切片核对正确；`snake_case` 不会被误标斜体。原始 HTML 标签会被库剥掉而不是变成 Telegram HTML（例如 `<script>alert(1)</script>` 变成可见的 `alert(1)`，单独一条 `<img ...>` 可能变成空字符串）。`[bad](javascript:alert(1))` 仍会生成 `text_link`，包装层必须丢掉不安全 scheme，只保留可见文字。默认配置会给一级标题加上 📌 并把标题标成 underline+bold，因此必须用 isolated 配置并清空装饰符号。`$E=mc^2$` 即使用 `latex_escape=False` 仍可能被收成 code 实体，本卡不承诺公式排版。超长文本 `convert()` 可以算出结果，但第一版只要转换后可见文本放不进一条消息，就改走现有纯文本 `_chunks`。
- **不采用的方案**：Hermes `plugins/platforms/telegram/adapter.py` 里自研的 MarkdownV2 / `sendRichMessage` 栈（文件很长，还有 CJK 相关说明），不要搬过来。OpenClaw `extensions/telegram/src/format.ts` 是 TypeScript 的 Markdown→IR→HTML 再做跨标签切分，不要移植。`md2tgmd` 是 GPL-3.0，且输出 MarkdownV2 字符串，不适合本项目。不要手写正则 Markdown 解析器，也不要为了 HTML 切分再造一套 tokenizer。
- **PalBot 现有发送路径**（以当前工作区为准）：`src/palbot/telegram.py` 的 `_send` 先 `_redact`，再按 Python `len` 用 `_chunks(..., 4096)` 循环 `bot.send_message(..., link_preview_options=_NO_PREVIEW)`，没有 `parse_mode` 或 `entities`。`view.reply` 和 `view.notice` 目前都走 `_post_turn_result` → `post` → `_send`；060 的 `_send_user_message` 也调用 `_send`。`/start` `/help` 使用固定 `_HELP`；审批通过 `_send(..., keyboard=)` 发出，结果用 `edit_message_text` 改同一条消息。本卡只给「最终回复」和「060 中途正文」加格式化，上述固定文案和审批路径保持纯文本。

## 如何做（技术实现）

### A. 范围与原则

全部工作留在 Telegram 适配层。模型继续输出普通 Markdown，系统提示不要改成「请输出 Telegram Markdown」。`main.jsonl`、内存历史、TUI / CLI 展示、权限、Runtime、agent loop 和工具实现都不因排版而改变。不要新增配置项、状态文件或消息总线。

第一版目标：粗体、斜体、行内代码、围栏代码、链接；普通段落和列表尽量保真。不做表格、LaTeX、图片下载、富媒体或流式排版。某项若实现时明显复杂，可以在本卡备注写明后砍掉，不要因此手写解析器。

最重要的是发送可靠：短消息才格式化；长消息继续用现有纯文本拆分发送原文。这是有意选择的省复杂度默认，不是待补的缺口。

### B. 纯函数转换模块

新增一个只做转换的小模块（建议 `src/palbot/telegram_format.py`），不要把库调用直接摊进 `TelegramEntrance`。模块内固定使用 isolated `RenderConfig`（清空 heading / link / image 装饰，无序列表用 `-`），并始终传入 `latex_escape=False`。对外提供大致如下的纯函数即可，名称可在不扩大职责的前提下自定：

- 输入已经过 `_redact` 的原文。
- 本地转换失败（异常）、转换结果为空但原文非空、或转换后可见文本不能放进**一条**消息：返回「按原文纯文本发送」的明确结果，不抛给调用方当发送失败。
- 长度按保守规则同时检查：转换后文本的 UTF-16 码元长度（可用库提供的 `utf16_len`）以及 Python `len` 都不超过 4096。不要修改现有纯文本 `_chunks` 的长度单位。
- 只允许 `http://`、`https://`、`mailto:` 以及 Telegram 自己的 `tg:` 链接实体；`javascript:`、`data:` 等只保留可见文字，丢掉 `text_link`。
- 把库实体转成 PTB `MessageEntity`。成功且仍有实体时返回转换后的 `text` + `entities`；成功但没有剩余实体时，发送转换后的纯文本（此时已去掉 Markdown 标记），不要再加 `parse_mode`。

不要在这个模块里发送消息、访问 Runtime 或读写会话文件。

### C. 发送边界

给 `_send` 增加明确、默认关闭的格式化开关（或拆出只给回复使用的薄封装），**不要**给 Application 设置全局 `parse_mode`。

- `view.reply` 与 `_send_user_message`：打开格式化。
- `view.notice`、`post()` 发出的系统提示、本地 `/start` `/help`、附件失败提示、审批请求/结果（含 `keyboard` 的 `_send` 和 `_finish_approval` 的 `edit_message_text`）：一律不格式化。因此不要再让 `reply` 和 `notice` 共用一个会格式化的入口；把两条回调分开，notice 仍走现在的纯文本 `_post`。带 `keyboard` 的发送即使被误开格式化也应保持纯文本，审批命令里的 `*`、`_` 不能被解析。
- 先 `_redact`，再决定格式化还是 `_chunks`。短消息格式化成功则一次 `send_message`，带上 `entities`（若有）、继续使用 `_NO_PREVIEW`，**不要**同时传 `parse_mode`。
- 长消息：对**原文**（已 redact）走现有 `_chunks` 纯文本发送，不要发送「去掉标记后的转换文本」却又不带实体，也不要按实体切割。
- 本地已决定纯文本时，发送失败按现有逻辑处理，不要因为「再试一次格式化」或「再试一次原文」而重复发送。
- 仅当**这一条尚未发出的格式化短消息**遇到明确的实体解析 `BadRequest`（例如文案包含 `Can't parse entities`、`can't parse entities`、`unsupported start tag` 这类实体/标签解析失败）时，才允许对**同一条原文**再发一次纯文本。`NetworkError`、超时、`Forbidden`、`InvalidToken` 以及其它 `BadRequest`（如聊天不存在）不得自动重发。若将来误走到多段格式化，已经成功的片段之后失败，也不得把整段文本再发一遍；第一版根本不要发多段格式化消息，以避免这类风险。
- 格式化不得破坏 059 的关闭预览、输入状态和审批就地更新，也不得破坏 058 的入站逻辑或 060 的送达确认语义（仍以 API 调用返回为准；纯文本回退只要发出去了，就算送达）。

### D. 依赖

在 `pyproject.toml` 增加精确版本：`telegramify-markdown==1.4.2`，并显式钉住当前解析到的 `pyromark==0.10.4`，然后用 `uv lock` 更新锁文件。不要添加 mermaid 可选依赖，不要改 PTB 版本，不要改 TUI / CLI 依赖集合里的其它包。

## 要创建或修改的文件

- 创建 `src/palbot/telegram_format.py`：纯函数转换、长度判断、链接 scheme 过滤、与 PTB 实体的转换。
- 修改 `src/palbot/telegram.py`：仅发送边界（reply / notice 分开，最终回复与 `_send_user_message` 走格式化，固定文案和审批保持纯文本，BadRequest 实体解析失败的单次纯文本回退）。
- 修改 `pyproject.toml` 与 `uv.lock`：只增加上面两个钉死版本的依赖。
- 创建 `tests/test_telegram_format.py`：针对纯函数的离线样例（不访问网络、不读 `.env`）。
- 修改 `tests/test_telegram.py`：用现有 FakeBot 覆盖发送边界、异常分类、不重复发送、历史不变、help/审批/notice 不被格式化。必要时扩展 FakeBot，使其能按消息内容抛出指定的 `BadRequest` 或 `NetworkError`。
- 不要改 `src/palbot/tools.py`、TUI、Runtime、agent、权限、JSONL 封装，也不要改 060 / 061 任务卡。

## 验收标准

在项目根目录执行，且不得访问真实 Telegram、真实模型或读取 `.env` 里的密钥：

```bash
uv run pytest tests/test_telegram_format.py tests/test_telegram.py tests/test_user_message.py tests/test_tui.py tests/test_cli.py -q
uv run ruff check src/palbot/telegram_format.py src/palbot/telegram.py tests/test_telegram_format.py tests/test_telegram.py
uv run python scripts/check_tasks.py
```

至少覆盖：

- 短文本中的粗体、斜体、行内代码、围栏代码和 http(s) 链接能得到对应实体；含 emoji 的样例按 UTF-16 偏移切片正确。
- 未闭合标记保持字面量；普通段落和列表不丢失正文。
- 原始 HTML 不会变成 `parse_mode="HTML"` 发送；`javascript:` 链接不会作为 `text_link` 发出。
- 转换异常、空转换结果、或转换后超过单条上限：调用方得到原文纯文本，不带实体。
- 长回复（可沿用现有 `test_long_reply_and_send_failure_keep_jsonl` 的量级）仍按现有纯文本 `_chunks` 拆分发送，不带 `entities` / `parse_mode`；JSONL 里的模型正文仍是原文本。
- 最终回复和 060 中途正文走格式化；`/help`、`_HELP`、notice、审批请求和审批编辑不走格式化。
- FakeBot 对尚未发出的格式化短消息抛出实体解析类 `BadRequest` 时，只再发一次原文纯文本；抛出 `NetworkError` 时不重发。
- 现有 059 预览关闭、输入状态和审批测试，以及 TUI / CLI 测试保持绿色。不要为了让 060 的 description 断言通过而改工具文案或回退那句话；`tests/test_user_message.py` 若仍因该已知问题失败，在本卡备注记录，不作为本卡缺陷。

## 不要做的事

- 不要手写正则 Markdown 解析器，不要自研 HTML tokenizer / 跨标签 chunker，不要把 OpenClaw 或 Hermes 的排版栈搬进 PalBot。
- 不要用 `parse_mode` 全局改造所有 `send_message` / `edit_message_text`，不要让模型改输出 Telegram 专用标记。
- 不要格式化长文，不要用 `split_entities` 或自写切分去发多段带实体的消息。
- 不要在本地转换失败之外、或在网络超时等非实体解析错误上自动重发；已发出的片段失败后不要整段重发。
- 不要改 JSONL、内存历史、TUI 渲染、权限、Runtime、agent 或工具协议；不要新增配置、状态或总线。
- 不要做表格、LaTeX、图片下载、贴纸、富媒体、流式排版或入站文档。
- 不要实现 061，不要审查或改写 060 / 058 的已有方案，不要动 060 工具 description。
- 不要读取 `.env`，不要打真实 Telegram Bot API，不要提交或 push。

## 备注

- 这是适配层展示优化，不需要新的决定文件，也不取代决定 024 / 025。
- 库会剥掉部分原始 HTML，偶发单独一行 HTML 可能转成空串，必须回退原文。标题装饰符号必须在 isolated 配置里清掉，否则会出现 📌 这类意外前缀。`$...$` 仍可能被变成 code，不在本卡修复。
- 现有 `_chunks` 用 Python `len` 而不是 UTF-16，是既有行为，本卡不顺手重写。
- 代码量只能按现状粗估：新增纯函数模块和发送分支大约一百多行量级，测试再一百多行，外加锁文件；属于中等偏小的适配层改动，不是精确工期，也不能保证零 bug。风险主要在发送回退分类和库对非常规 Markdown / HTML 的改写，所以第一版用「短文格式化、长文纯文本、失败退回原文」把影响面收小。
- 依赖许可：`telegramify-markdown` 与 `pyromark` 均为 MIT；不要改成引入 GPL 的替代库。

- 本次复核的版本与接口证据追加到 `docs/research/telegram-single-session-entrances.md`。

### 实现与验收

- `telegram_format.py` 用独立配置生成常见正文实体，过滤不允许的链接，检查可见正文的 Python 字符数和 UTF-16 码元数。原文超过单条限制也直接走纯文本路径，保证格式化重试仍是同一条原文。两个依赖已按卡片版本锁定。
- `telegram.py` 仅格式化最终回复和中途正文，脱敏在转换前执行。审批、常规提示和帮助照旧以纯文本发送。只在明确的实体解析拒绝时回退一次，结果仍以 API 响应为准。
- 离线用例覆盖粗体、斜体、代码、围栏语言、链接、emoji 偏移、列表和未闭合标记、HTML、空结果与异常回退、长文原样分段、060 送达和 JSONL 保留原文。审批、帮助、输入状态和 058 入站回归通过。
- 指定测试排除卡片已知的 060 一条断言后 91 项通过。全量 592 项通过、1 项失败。失败仅为 `test_tool_schema_and_invalid_inputs` 中 060 的工具文案与卡片内容不相同，用户此前加的文案保留。Ruff、任务卡检查、`git diff --check` 通过。真实 Telegram 排版观感待手测。

### 审查备注（2026-11-16）

- 离线审查通过，无必须修复项。当时全量中仅剩的 060 文案断言已由 task-061 对齐。真实 Telegram 排版观感仍待手测。
