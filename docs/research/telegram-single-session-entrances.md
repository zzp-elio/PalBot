# Telegram 单主会话、多入口接入调研

> 调研日期：2026-11-14（Asia/Shanghai）
> 目的：在「Telegram 只是同一个 PalBot 的收发入口，后端完全共用」的前提下，记录现有生命周期接缝、官方限制，以及第一版应写进任务卡的硬约束。本文供决定 024 与 task-057 / task-058 使用。
> 标【未确认】的是没有在源码或官方文档里直接核实的推断。本次未启动机器人、未调用 Telegram API、未读取或记录任何密钥值。

## 1. 用户已经拍板的产品语义

- PalBot 是唯一后端，维护唯一主会话。TUI 和 Telegram 都只是跟同一个秘书说话的入口，不按渠道或 `chat_id` 另建主 session。
- Telegram 那一端尽量简单：只做身份校验、传输转换、展示和审批交互，不另写 Agent 逻辑。
- 典型用法：在家用电脑上的 TUI；外出时家里 Mac 继续运行**同一个** PalBot 进程，用 Telegram 私聊。同一时刻主要只用一个入口，不为极端双端对打或多用户做分布式系统。
- 相邻很近的消息沿用已有插话（`QueuedInput` / `drain_steer`）。
- 界面允许暂时落后，但回到仍开着的 TUI 时应能**按需刷新**看到外出期间的对话，不能只能退出重启。不必做两个界面的实时镜像，也不必把 TUI 里的旧对话补发到 Telegram。
- 工具调用过程不要原样刷到 Telegram 窗口，但工具记录必须完整留在会话里。
- 外出只用 Telegram 时，审批必须能在 Telegram 完成；没有可用入口时必须失败关闭，绝不能静默放行。
- task-057、task-058 只是施工顺序，不是最终允许两个入口能力不同。

这些结论来自 2026-11-14 与用户的讨论（t925u–t929u），不是对代码的观察。

## 2. 现有 PalBot 接缝（源码事实）

当前 HEAD 为 `0a53147`。入口、会话和回合都还长在 TUI（以及非目标入口的 CLI）里，没有独立的共享运行时。

- 启动：`src/palbot/__main__.py` 默认走 `tui.main()`；`--cli` 或非交互终端才降级 CLI。`AGENTS.md` 已写明 CLI 不再作为目标入口。
- 主会话路径：`config.py` 的 `_session_path()` 默认 `~/.palbot/main.jsonl`（可用 `session_path` 或 `PALBOT_SESSION_PATH` 覆盖）。工作区来自同一份配置。TUI **没有**运行时切换会话或切换工作区路径的界面；状态栏只显示当前 `session_path` 和历史条数（`tui.py` 约 860、1669–1701 行）。
- 运行中可改的共享状态：TUI 与 CLI 拦截 `/mode`、`/turbo`、`/default`、`/manual`、`/sandbox`（`tui.py` 约 1196–1303 行，`cli.py` 约 236–279 行），调用 `tools.py` 里进程级的 `set_permission_mode` / `set_sandbox_terminal`，不会把这些命令交给模型。`/exit`、`/quit` 只退出本地 TUI（`tui.py` 约 1191–1196 行）。
- 历史：`session.py` 的 `append_items()` 只追加 JSONL；`load_history()` 目前只在 `tui.main()` 启动时调用（约 1688 行）；`on_mount`（约 891 行）把当时的 `self.history` 画进滚动区，之后主要在本 TUI 自己的发送路径上挂新卡片。若 Runtime 不提供按需刷新，仍开着的 TUI 会停在旧画面，只能重启才能重新 `load_history()`。
- 回合：`PalBotApp.run_agent_turn_worker()`（约 1374 行）在 Textual Worker 里调用 `agent_loop()`。`agent_loop` 使用同一 `TOOLS`、`build_system_prompt()`（含 Skills，`agent.py` 约 135–151、339 行）。插话走 `input_queue` + `drain_steer`；后台任务完成经 `ShellJobs` → `TaskInbox` → 空闲时自动开下一回合（`tui.py` 约 1516–1541、1575 行；`jobs.py` 的 `TaskNotification` / `TaskInbox`）。
- 审批：`tools.py` 的 `set_approval_handler()` 是进程级回调。`_ask_approval()` 在没有 handler 时抛出 `ToolPermissionError`，不会自动放行（约 126–148 行）。TUI 的 `_request_tool_approval()`（约 792–827 行）由 worker 线程阻塞等待，用 `call_from_thread` 弹出 `ApprovalModal`。CLI 则读 stdin。一旦 TUI 卸载，handler 被清空。
- 单实例：仓库里 **没有** `flock` / 文件锁。两个 `palbot` 进程会各自 `load_history`、各自 `append_items`，也会各自抢 `getUpdates`。
- 媒体：`media.py` 的 `SUPPORTED_AUDIO_EXTS` 目前是 `.wav .mp3 .m4a .aac .caf .ogg .flac`，**不含** `.oga` / `.opus`。Telegram 语音条常用 OGG/Opus，扩展名经常是 `.oga`。下载限额需遵守 Telegram 官方 FAQ：`getFile` 最大 20 MB，机器人上传最大 50 MB。
- 配置：决定 016 已规定 `.env` 只放密钥和身份，并列明用户已有的 `TELEGRAM_BOT_TOKEN`、`OWNER_ID`。`config.py` 禁止把 `OWNER_ID`、`*_TOKEN` 写进 TOML。`.env.example` 目前只示范了 `PALBOT_API_KEY`。此前用只输出变量名与是否非空的脚本核对过这两个名字均已配置且非空。值未读入本文。
- 密钥遮挡：现有日志规则会隐藏 `.env` 中出现过的值。仍须避免把 token 拼进请求 URL 后写入日志。

## 3. 官方接口与库（已核 HTTP 200 / PyPI）

- Bot API 的 `getUpdates` 与 webhook 互斥；未确认的更新最多保留 24 小时。`offset` 大于某条 `update_id` 即视为确认，可避免正常路径下的重放；负向 offset 会丢掉更早的队列项。官方文档没有 `getChatHistory`，机器人不能任意拉取旧聊天。
- 这 **不是** exactly-once：进程在确认前崩溃，重启后仍可能再次收到同一条更新。实现可记住近期 `update_id` 做去重，但不能写成「保证恰好一次」。
- 普通消息长度按 **4096** 明文拆分（nanobot 在 `runtime.py` 把 HTML 上限定为 4096）。【未确认】本次未再向 Telegram 发探测消息核对该数字；任务卡按 4096 明文拆分，不做复杂 Markdown/HTML 渲染。
- 库：`python-telegram-bot` 22.8（PyPI 上传 2026-06-12 16:10 Asia/Shanghai，Python ≥3.10）。第一版采用 PTB 并加上 `socks` extra 以便可选代理；不做 webhook。
- 国内网络能否访问 `api.telegram.org` 是部署前提，不能由本次箱子探测代替用户本机。
- 不把 Telethon / Pyrogram 当方案：那是用户账号的 MTProto 客户端。

一手文档：

- https://core.telegram.org/bots/api
- https://core.telegram.org/bots/faq
- https://docs.python-telegram-bot.org/en/stable/
- https://pypi.org/project/python-telegram-bot/22.8/

## 4. oss-ref 里可借鉴的部分

- **nanobot** `/Users/zzp/zzp/oss-ref/nanobot/nanobot/channels/telegram/runtime.py`：默认长轮询；发送和 `getUpdates` 分连接池；按 4096 拆长文本；可选本地代理；发送者白名单。配对码和群策略不采用。
- **Hermes** 钉 PTB 22.8；`hermes_state_telegram.py` 把 `chat_id` 映射到不同 session，与 PalBot 相反。只借鉴「入口身份要显式校验」。`tests/plugins/test_telegram_update_admission.py` 用假 Update、禁止真实网络，并断言未授权不触发 `get_file`。

不要搬：webhook 服务、配对流程、话题/多 session、流式频繁编辑、把工具过程刷到聊天窗口、事件总线或跨端实时镜像。

## 5. 架构选择（最小、可执行）

推荐同一进程里放一个共享 Runtime。Telegram 只是薄入口，不要再做一个常驻 HTTP/WebSocket daemon，也不要再留一个脱离 TUI 的 Telegram 子进程。

```
TUI（展示、本地输入、/refresh）    Telegram 薄适配层（校验、收发、审批按钮）
                \                  /
                 \                /
                  PalBotRuntime（唯一）
                    - 主会话 history + session_path
                    - 同一模型配置、build_system_prompt（含 Skills）、TOOLS、工作区
                    - input_queue / TurnControl / 唯一的 agent_loop
                    - ShellJobs / TaskInbox
                    - 权限模式、沙箱、SessionApprovals、共享命令分派
                    - 审批回调路由（只换呈现，不换规则）
                    - MediaStore / Transcriber（已有）
                  磁盘：~/.palbot/main.jsonl
                  单实例锁：~/.palbot/palbot.lock
```

抽取范围以「TUI 和 CLI 不再自己持有第二套写主历史的核心」为限，不做大重构或渠道插件框架。

TUI 刷新：第一版用本地 `/refresh`（或等价的一次性动作）从 Runtime 内存快照重建或增量渲染已有条目。不写盘、不开新回合。进行中的流式半段不必在刷新里对齐。

关闭跑着 TUI 的那个进程后，长轮询一起停。这是进程边界，不是功能缺失。若要在不打开 TUI 的情况下收 Telegram，应单独启动无界面模式的同一个 Runtime，并靠文件锁保证全机只有一个实例。

## 6. 任务拆分（仅施工顺序）

- **task-057**：抽出共享 Runtime、单实例锁、同一进程（及无界面开关）接上薄 Telegram 入口；文本进出、共享命令、按需刷新、审批与 `/cancel`。057 单独完成不算整个入口最终验收。
- **task-058**：依赖 057。把图片、语音条和音频接入同一 Runtime，仍用现有 `create_multimodal_message()` 与 `wire.py` 转写；补 Telegram 常见音频扩展。两卡完成后，Telegram 与 TUI 在后端能力上应对齐（输入类型覆盖现有的文字、图片、音频）。

## 7. task-059 展示层复核（2026-11-14）

- **源码事实**：nanobot `955b1ed`，`nanobot/channels/telegram/runtime.py:2052–2092` 的 `_start_typing` 创建渠道任务，`_stop_typing` 取消它，`_typing_loop` 每次调用 `send_chat_action(..., action="typing")` 后等待 4 秒。第 771 行调用 `set_my_commands`。PalBot 只有 owner 私聊，使用单个任务。
- **源码事实**：Hermes `1fcc57e6`，`plugins/platforms/telegram/adapter.py:1291` 传入 `LinkPreviewOptions(is_disabled=True)`；`send_typing`（5587 行起）捕获发送异常，`tests/gateway/test_telegram_typing_backoff.py` 覆盖瞬时失败和话题回退。PalBot 采用关闭预览与隔离发送异常的方式。
- **接口事实**：官方说明输入状态最多显示约 5 秒，新消息会清除它。PTB 22.8 的 `Bot.edit_message_text` 支持同时传入 `link_preview_options` 和 `reply_markup`。`setMyCommands` 可省略 scope，使用默认菜单。真实客户端动画与呈现仍待手测。[发送输入状态](https://core.telegram.org/bots/api#sendchataction) · [编辑消息](https://core.telegram.org/bots/api#editmessagetext) · [登记命令](https://core.telegram.org/bots/api#setmycommands)

## 8. task-060 中途正文复核（2026-11-14）

- **源码事实**：Codex `529d965` 的 `codex-rs/prompts/templates/persistent_mode.md:5` 要求避免由 `functions.send_user_message_async` 和最终答复重复发送等价内容。`codex-rs/core/src/tools/user_messaging.rs:35–82` 的 `capture_delivery` 从已送达结果取文字，`record_confirmed_code_mode_send` 过滤失败与空白正文，在发送侧响应成功后记录与 `call_id` 的关联。
- **适用范围**：PalBot 采用先确认送达、保留调用 ID、提示模型避免重复的做法。PalBot 直接通过本回合入口等待展示确认，JSONL 只存现有工具调用和结果。TUI 历史展示通过同一 `call_id` 找到成功结果，再从调用参数恢复卡片。真实 Telegram 展示仍由客户端决定，离线测试验证的是 API 确认边界。

## 9. task-058 入站附件复核（2026-11-14）

- **源码事实**：Hermes `1fcc57e6` 的 `plugins/platforms/telegram/adapter.py:530,6874–6889` 定义 0.8 秒等待，按 `media_group_id` 合并并调度提交。PalBot 采用从首条消息起算的短窗口；同组迟到项重新入队，普通文字按到达顺序提交给共享 Runtime。
- **源码事实**：PTB 22.8 的 `telegram/_bot.py:4118–4133` 把云端 `file_path` 补成下载 URL；`telegram/_files/file.py` 的 `download_to_memory` 会先调用 `request.retrieve` 得到完整 `buf` 再写文件。因此 PalBot 沿用 PTB `get_file`，使用现有 HTTPX 逐块判断实际大小，避免大小未知时先读完整响应。官方云端下载上限为 20 MB，一组相册使用同一聊天内的 `media_group_id`。[下载接口](https://core.telegram.org/bots/api#getfile) · [消息字段](https://core.telegram.org/bots/api#message)

## 10. task-062 短消息排版复核（2026-11-14）

- **源码事实**：`telegramify-markdown==1.4.2` 的 `converter.py:888–907` 中，`convert` 接收独立的配置并返回正文与实体。`config.py:71–78` 的 `RenderConfig.isolated` 为每次调用创建独立符号设置。`entity.py:7–18` 用 UTF-16 码元计数。项目同时锁定解析依赖 `pyromark==0.10.4`。[telegramify-markdown 1.4.2](https://pypi.org/project/telegramify-markdown/1.4.2/) · [pyromark 0.10.4](https://pypi.org/project/pyromark/0.10.4/)
- **离线样例**：`😊 👨‍👩‍👧‍👦 **粗体**` 的粗体实体偏移为 15、长度为 2；空图片标签样例转换后为空，发原文；`javascript:` 目标的可见文字保留，过滤实体后无可点的链接。通过长度边界时只发送一条实体消息，避免重发已经送达的分段。[Telegram MessageEntity](https://core.telegram.org/bots/api#messageentity) · [发送消息](https://core.telegram.org/bots/api#sendmessage)

## 11. task-061 出站文件复核（2026-11-15）

- **OpenClaw 源码**，commit `f77032845236b5f6093c81b12be9bc4bbf69c3da`。工具支持原文件选项。Telegram 的 `sendMedia` 捕获照片限制错误，把发送者切换到 document 再发送。错误判定只匹配 `PHOTO_INVALID_DIMENSIONS` 和 `PHOTO_TOO_BIG`。[工具参数](https://github.com/openclaw/openclaw/blob/f77032845236b5f6093c81b12be9bc4bbf69c3da/src/agents/tools/message-tool-schema.ts#L177-L185) · [错误判定](https://github.com/openclaw/openclaw/blob/f77032845236b5f6093c81b12be9bc4bbf69c3da/extensions/telegram/src/send-error-predicates.ts#L14-L18) · [回退发送](https://github.com/openclaw/openclaw/blob/f77032845236b5f6093c81b12be9bc4bbf69c3da/extensions/telegram/src/send-prepared.ts#L338-L357)
- **Hermes 源码**，commit `1fcc57e6d23052e46265efc30b57c7e9a971e08b`。`_send_local_file` 在 `with open(path, "rb")` 内等待发送，拿到 `message_id` 才报告成功。`send_image_file` 会压缩图片，且照片回退的异常范围更广。PalBot 采用文件流与按 API 响应确认的方式，回退范围参照 OpenClaw。[文件上传](https://github.com/NousResearch/hermes-agent/blob/1fcc57e6d23052e46265efc30b57c7e9a971e08b/plugins/platforms/telegram/adapter.py#L5361-L5377) · [照片行为](https://github.com/NousResearch/hermes-agent/blob/1fcc57e6d23052e46265efc30b57c7e9a971e08b/plugins/platforms/telegram/adapter.py#L5322-L5355)
- **官方接口和离线实测**。照片上传上限 10 MB，通用文件 50 MB，说明文字上限 1024 字符。项目锁定的 PTB 22.8 支持 `InputFile(..., read_file_handle=False)`，由 HTTPX 在请求期间读取文件句柄。用 HTTPX `MockTransport` 核对了一次真实 SDK 的 multipart 请求，包含预期文件名、原始字节和纯文本 caption，模拟返回的 `message_id=42` 由 SDK 解析。真实手机端的照片预览和文件下载待试用。[sendPhoto](https://core.telegram.org/bots/api#sendphoto) · [sendDocument](https://core.telegram.org/bots/api#senddocument)
