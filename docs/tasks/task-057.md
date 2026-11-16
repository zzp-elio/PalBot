---
id: task-057
title: 共享运行时与 Telegram owner 私聊（文本、审批、单实例）
status: done
depends_on: [task-056]
created: 2026-11-14
---

开始前先读 AGENTS.md 和 STATE.md。

> 用户 2026-11-14 已确认：Telegram 只是同一个 PalBot 的收发入口，那一端尽量做薄；后端能力完全共用；同一时刻主要使用一个入口。认领时把本卡和 STATE 改为 `doing`，再改代码。
> 相关决定：[024 单后端多入口与 Telegram 私聊](../decisions/024-单后端多入口与Telegram私聊.md)。调研证据见 [telegram-single-session-entrances](../research/telegram-single-session-entrances.md)。
> 本卡与 [task-058](task-058.md) **只是施工顺序**：本卡先接通文本进出、Runtime 抽取、审批、共享命令和 TUI 按需刷新。本卡单独完成**不算**整个 Telegram 入口的最终验收；图片和语音见 058，仍走现有媒体组装。

## 为什么做

现在 `agent_loop`、历史、插话队列、后台任务和审批回调都由 `PalBotApp`（以及非目标入口的 CLI）直接持有。再开一个独立进程跑 Telegram，就会和 TUI 同时追加同一份 JSONL，也会互相抢 `getUpdates`。审批目前只能弹 TUI 窗或读 CLI stdin：人在外面时，请求会卡死或因没有 handler 被拒绝，但不能也不应该改成静默放行。TUI 的历史目前只在启动时 `load_history()`，之后只挂本界面自己发出的消息；若不提供按需刷新，用 Telegram 聊完再看仍开着的 TUI，只能退出重启。

用户要的不是再做一个功能缩水的 Telegram 机器人，而是给家里那个正在运行的 PalBot 加一个尽量简单的收发入口。本卡把共享 Runtime 抽出来，并接上只对 owner 开放的私聊文本通道。

## 参考的 OSS 实现

- **nanobot** `/Users/zzp/zzp/oss-ref/nanobot/nanobot/channels/telegram/runtime.py`：默认长轮询；发送与 `getUpdates` 分连接池；按 4096 拆长消息（约 45–49 行）；可选代理。白名单在 `is_allowed()`（约 611–627 行）。他们的配对码和群策略面向多用户，不要搬到 PalBot。
- **Hermes** `pyproject.toml` 钉 `python-telegram-bot[webhooks]==22.8`。`hermes_state_telegram.py` 按 `chat_id` 映射到不同 session，与本项目相反：我们校验 owner 私聊后，始终写入配置里的那条主会话。`tests/plugins/test_telegram_update_admission.py` 用假 Update、禁止真实网络请求，测试方法可借鉴。
- 官方接口：https://core.telegram.org/bots/api （`getUpdates` 与 webhook 互斥、未确认更新最多 24 小时、`offset` 确认）；https://core.telegram.org/bots/faq ；https://docs.python-telegram-bot.org/en/stable/ 。不要把 Telethon / Pyrogram 当本卡方案。

## 如何做（技术实现）

抽出一个进程内的共享 Runtime（模块名由实现选择，例如 `src/palbot/runtime.py`）。**只抽必要范围**：让 TUI（及如需触及的 CLI）不再自己持有第二套会写入主历史的核心。不要借机做渠道插件框架、六边形架构、HTTP/WebSocket 服务或事件总线。具体类名和函数签名由实现选择。

Runtime 是唯一会调用 `agent_loop`、改主 history、执行工具和裁决权限的地方。它持有并复用现有能力，**不新增业务功能**：配置（含模型与 `base_url`）、模型客户端、`session_path` 与主会话 `history`、工作区、`build_system_prompt()`（含 Skills）、`TOOLS`、权限模式与沙箱、`SessionApprovals`、`input_queue`、`TurnControl`、`ShellJobs`、`TaskInbox`、`Transcriber`、审批回调，以及共享本地命令的分派。

Telegram 模块必须是**薄适配层**：只做 owner 私聊身份校验、文本收发与 4096 拆分、把审批和短状态展示给用户。它不得包含另一份 `agent_loop`、提示词、工具筛选、历史、权限规则或回合调度；收到合法消息后只调用 Runtime。

必须守住的行为：

### A. 单进程、单主会话、单实例

- 两个入口都读写配置中的那条 `session_path`（默认 `~/.palbot/main.jsonl`）。不按 Telegram `chat_id` 新建主 session。
- 保留现有 `session_path` 与工作区配置能力。当前代码没有运行时切会话或切工作区路径的界面，不要新增，也不要删除现有能力。
- 启动时对 `~/.palbot/palbot.lock` 加非阻塞独占锁（如 `fcntl.flock`）。锁被占用则立即退出并说明 PalBot 已在运行。退出时释放锁。
- 默认：现有 `python -m palbot` / TUI 启动。若环境里已有非空的 `TELEGRAM_BOT_TOKEN` 和 `OWNER_ID`，**同一进程**启动长轮询。缺其中之一则 TUI 照常工作，并给一次清楚提示，不要崩溃。
- **关掉这个进程（包括退出 TUI）时，长轮询一起停。** 这是本地进程边界，不要把 Telegram 拆成脱离 TUI 的守护进程或后台子进程。需要不打开 TUI 时，用无界面开关（例如 `--telegram`，名称可定但要写进 `--help`）单独启动**同一个** Runtime，不启动 Textual，并仍占用同一把锁。不要为此先做 HTTP/WebSocket daemon。
- python-telegram-bot 在**独立线程和自己的事件循环**里跑长轮询，通过线程安全队列进入 Runtime，避免堵住 TUI 循环，也让无界面模式能复用。可选尊重已设置的代理环境变量（不要把含凭证的代理 URL 打进日志）。第一版不做 webhook。

### B. 共用后端、薄入口进出

- 在任何下载、媒体处理或 `agent_loop` 之前，检查：聊天为私聊，且发送者 id 等于配置的 owner。群聊与非 owner **静默忽略**（不回复）。`OWNER_ID` 按整数解析；配置不完整或无法解析时不要启动长轮询，并给出不含密钥的错误说明。
- owner 私聊的文本交给 Runtime，进入同一条主会话。正在跑回合时走现有插话队列，不要另开并行 `agent_loop`。用户消息一旦接受就按现有规则先落盘再跑模型。同一段文字从 TUI 或 Telegram 进来，交给模型的语义必须相同。
- Telegram 回合必须使用同一模型配置、同一系统提示（含 Skills）、同一 `TOOLS`、同一工作区、同一权限模式与沙箱、同一 `SessionApprovals`。不得为 Telegram 关闭工具、另写提示词或另建上下文。
- 重启后用现有 `load_history()` 继续同一主会话，不要从 Telegram 拉取旧历史，也不要把 TUI 旧气泡补发到 Telegram。
- **TUI 按需刷新**：提供最小的本地机制（建议拦截现有风格的 `/refresh`）。它从 Runtime 的内存快照重建或增量渲染可见历史：不退出重启，不调用 `append_items` 重复写盘，不触发新回合。第一版不要做定时轮询、事件总线或跨端实时镜像。若当时有回合正在流式输出，刷新不必对齐尚未完成的半段文本，这一边界保持简单。
- 模型最终回复（仅对人可读的正文）发回来源入口。超过 4096 字符按明文拆成多条；第一版不要做 Markdown/HTML 重排，也不要逐 token 编辑。发送失败必须留下会话记录并提示失败原因，不得回滚已经落盘的用户消息或工具结果。
- 不要把工具调用过程、推理摘要或原始工具输出整段刷到 Telegram。回合进行中给一个很短的状态（例如「正在处理」）即可。**工具与推理记录仍完整写入主会话**，只是 Telegram 窗口不展示。
- `getUpdates` 的 `offset` 确认按库的常规用法处理。可以记住近期 `update_id` 做去重，但不要写成 exactly-once。进程在确认前崩溃，重启后同一条更新仍可能再来一次，这是预期限制。
- 基本网络/协议错误要能提示并从长轮询恢复，不要把整个 PalBot（含 TUI）带崩溃。不承诺设备睡眠或关机后仍在线，也不要在本卡里做保活守护进程。

### C. 共享命令、审批与后台结果

- 现有会改变共享状态的本地命令——`/mode`、`/turbo`、`/default`、`/manual`、`/sandbox`（以及带参数的现有写法）——改由 Runtime 统一分派，内部调用现有 `set_permission_mode` / `set_sandbox_terminal` 等实现。TUI 与 Telegram 都走这一层，**不要把这些命令当作用户消息发给模型**。Telegram 上回一条简短确认即可，不必复刻 TUI 的 markup 样式。
- `/cancel` 仅 owner 私聊有效，映射到现有 `TurnControl.cancel()`，语义与现在取消当前回合一致。空闲时忽略或给一句很短的「当前没有进行中的回合」。
- `/exit`、`/quit` 只表示本地 TUI 的退出生命周期，**禁止**在 Telegram 上把它做成远程关闭 PalBot 的命令，也不要新增任何关机/停进程命令。若有人从 Telegram 发来这两条，不要执行退出，也不要把它们交给模型；给一句「请在运行 PalBot 的终端里退出」即可。
- 不要实现 nanobot 那套 `/new`、`/pairing` 等命令。
- 继续只用现有权限模型与 `ApprovalDecision`（`once` / `session` / `reject`），沿用 `SessionApprovals`。不要新增站外代发授权，也不要改安全底线。
- 本回合由哪个入口发起，就在那个入口询问。Telegram 用 Inline Keyboard，文案对应现有「允许一次 / 本会话允许 / 拒绝」。TUI 回合仍用现有弹窗，不要改成读 stdin。
- 审批消息发送失败、等待超时、或当前没有可交互入口：按拒绝处理，让回合以权限错误继续，**绝不静默放行**。超时阈值选一个明确、可测的上限（例如 5 分钟），写进测试，不要无限阻塞。
- 后台任务完成通知沿用 `TaskInbox`。空闲唤醒后的说明发到「最近一次用户发言的入口」，避免人在外面时只出现在家里的 TUI。若 TUI 仍在同一进程里，刷新后应能从会话快照看到这些已落盘的通知；不要为此再做一套实时推送。
- 密钥：只从环境变量读取；禁止写入 TOML、示例配置以外的仓库文件、日志、追踪 URL。`.env.example` 只追加变量**名**和空值/注释，不要写真实值。日志测试用假 token，断言记录中不出现该值。现有 `.env` 值遮挡继续有效。

依赖：`python-telegram-bot[socks]==22.8`（Python 3.11 可用）。不要同时引入 aiogram。

## 要创建或修改的文件

- `pyproject.toml`、`uv.lock`：增加上述依赖。
- `src/palbot/runtime.py`（或等价新模块）：共享运行时、单实例锁、回合调度、共享命令分派、审批路由。
- `src/palbot/telegram.py`（或等价新模块）：薄适配层——长轮询、鉴权、文本收发、拆分、Inline Keyboard 审批、把共享命令和 `/cancel` 转交给 Runtime。
- `src/palbot/tui.py`、`src/palbot/__main__.py`、必要时 `src/palbot/cli.py` / `src/palbot/config.py`：接到 Runtime；增加 `/refresh`；增加无界面开关；读取可选 Telegram 配置（密钥不得进 TOML）。命令拦截改为调用 Runtime，避免 TUI 与 Telegram 各写一套。
- `.env.example`：只追加 `TELEGRAM_BOT_TOKEN` 与 `OWNER_ID` 的空占位和简短注释。
- 测试：新建测试模块（例如 `tests/test_runtime.py`、`tests/test_telegram.py`），风格与现有测试一致。
- `STATE.md`（本卡状态）。不改 guide（产品未稳定）。不改 Responses 组装，不改听写/附件既有行为。

## 验收标准

- 现有测试继续通过，包括 TUI 插话、听写、附件、后台任务、`/mode` 等命令和审批弹窗相关测试。
- 自动化测试**禁止**使用真实 token、真实网络、真实 STT 或真实 Telegram 账号。用假 Update / 假 Bot / 假客户端。
- **共用后端**：Telegram 文本回合与 TUI 回合使用同一 Runtime、同一 `agent_loop`、同一模型配置、同一系统提示（含 Skills）、同一 `TOOLS`、同一工作区、同一条 history、同一权限模式/沙箱和同一 `SessionApprovals`。用测试证明没有第二份 agent 核心，也没有为 Telegram 关闭工具或另建提示词。
- 文本路径：owner 私聊消息进入主会话并触发回合；正在忙时进入插话队列；同一段文本不因入口改变模型输入语义；重启后从同一 JSONL 恢复上下文。
- 鉴权：群聊和非 owner 私聊不进入 history、不调用模型、不回复。
- `/refresh`（或等价机制）：在不退出进程的前提下，让仍开着的 TUI 看到此前经 Telegram 已落盘的用户消息和回复；不重复追加 history，不新开回合。不能把「退出重启」当作唯一刷新手段。
- 共享命令：从 Telegram 发送 `/turbo`、`/default`、`/manual`、`/mode`、`/sandbox` 时，改变的是同一份进程状态，且这些文本不会作为用户消息进入 history 或模型。`/cancel` 能取消进行中的回合。从 Telegram 发送 `/exit` 或 `/quit` 不会结束 PalBot 进程。
- 长回复按 4096 拆分；发送失败时会话中的已落盘项仍在，并有失败提示。工具记录仍在会话中，只是不刷到 Telegram 窗口。
- 审批：Telegram 入口发起的回合在 Telegram 键盘上询问；选择 `once` / `session` / `reject` 的效果与现有模型一致；超时或发送失败为拒绝，不是放行。无界面模式下，没有 TUI 也能完成或拒绝审批，进程不卡死。后台通知送到最近一次用户发言的入口。
- 单实例：第二个进程拿到锁失败并退出，不写会话、不开始轮询。
- 退出带 TUI 的进程后，长轮询不得继续作为独立进程运行。
- 日志与异常文本中不出现假 token 的完整值；配置对象的打印同样不能带出密钥。
- 未配置 Telegram 时，TUI 启动与现在一致。
- 手工验收（不写入「已自动通过」）：用户本机能否访问 Telegram、真实 token 是否工作、睡眠/关机后是否掉线。本卡通过不代表图片/语音已可用，那是 task-058；两卡都完成后才算入口最终验收。

## 不要做的事

- 不要实现图片、语音、文件下载（留给 task-058）。不要把本卡写成「Telegram 最终只做文本秘书」。
- 不要在 Telegram 适配层里实现另一份 `agent_loop`、提示词、工具白名单、历史或权限规则。
- 不要做 webhook、群聊、多用户配对、Telethon/Pyrogram、把 TUI 历史补发到 Telegram、把工具过程刷屏、逐 token 编辑、`sendMessageDraft`、定时刷新、事件总线或跨端实时镜像。
- 不要按渠道拆主 session，不要删掉现有 `session_path` / 工作区配置，也不要砍掉现有 `/mode` 等命令。
- 不要把 Telegram 做成第二个守护进程，不要在退出 TUI 后留下仍会写主历史的后台；不要先做 HTTP 服务或分布式路由。
- 不要把 Telegram 上的 `/exit`、`/quit` 做成远程关机，不要新增危险的停机命令。
- 不要把真实 token、owner 值写入文档、测试夹具仓库文件或日志断言的期望值（测试用明显假值即可）。
- 不要静默放行任何本应询问的工具操作。
- 不要承诺 Mac 睡眠或关机后机器人仍在线。
- 不要改 `~/.palbot/permissions/`、不要提交 `.env` 或 `assert/`，不要 push。

## 备注

- 与 task-058 合在一起，才是「只换入口、后端一样」的完整交付。本卡先把文字入口和 Runtime 做对。
- `getUpdates` 去重只能降低重复，不能写成恰好一次投递。
- 实现时若必须改本卡未列出的文件，先在本段追加理由再改。

- 现有 TUI、启动和 CLI 测试若直接引用抽取前的内部属性或 mock 路径，同步迁移这些测试接缝，保留行为断言。测试夹具隔离 Telegram 环境变量，避免本机配置触发外网。

### 实现与验收

- `runtime.py` 共用配置、会话写盘、模型调用、插话、取消、审批路由、后台任务和状态命令。进程锁在读取会话前获取。TUI 保留流式展示和审批弹窗，`/refresh` 空闲时重绘已落盘历史。兼容 CLI 也接入 Runtime，保留原启动回退。
- `telegram.py` 用独立线程运行 PTB 长轮询，校验 owner 私聊，发送整段明文答复和审批按钮。审批等待上限为 300 秒。TUI 退出时回收轮询线程；`python -m palbot --telegram` 使用同一启动与清理路径。Telegram 后台任务即时提示显示任务概要，完整通知进入主历史。
- `pyproject.toml` 和 `uv.lock` 固定 `python-telegram-bot[socks]==22.8`。`.env.example` 追加空占位；配置对象隐藏凭证。通过 PTB 22.8 的现有轮询生命周期处理 offset 和重试。[PTB Updater 文档](https://docs.python-telegram-bot.org/en/v22.8/telegram.ext.updater.html)
- `test_runtime.py` 用同一假模型驱动 TUI 和 Telegram，核对输入、提示词与 Skills、工具、模型、工作区、沙箱、审批记忆、写盘顺序、忙时插话与重启历史。测试还核对 `/refresh` 后显示新增对话且 JSONL 字节不变、后台通知路由、无可用审批入口时拒绝，以及第二进程在初始化前退出。
- `test_telegram.py` 覆盖准入和静默忽略、共享命令与取消、禁止远程退出、4096 字符拆段、发送失败保留历史、审批三种选择及失败和超时、无界面启动和 TUI 退出清理。真实 PTB 轮询测试替换 HTTP 请求，验证失败重试和 offset 确认。假 token 在配置打印、诊断和日志中均被隐藏。
- 全量回归覆盖已有 TUI 插话、附件、听写、后台任务和审批弹窗。所有 Telegram 验收使用假客户端或拦截后的 PTB 请求。实网可达性、真实 token 和设备睡眠／关机表现留给本机手工验收。图片与语音仍由 task-058 交付。
- 门禁通过：`uv run pytest`（540 通过）、`uv run ruff check .`、`uv run python scripts/check_tasks.py`（58 张卡一致）、`git diff --check`。

### 审查备注（2026-11-16）

- 离线审查通过，无必须修复项。真实网络可达性、设备睡眠或关机表现仍属手工范围，不以自动化代替。
