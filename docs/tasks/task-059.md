---
id: task-059
title: Telegram 入口改善展示：输入状态、审批卡片、关闭链接预览与命令菜单
status: done
depends_on: [task-057]
created: 2026-11-14
---

开始前先读 AGENTS.md 和 STATE.md。

> 用户 2026-11-14 已确认：保持非流式正文；用顶栏「正在输入…」替换「正在处理。」气泡；审批只改同一条旧消息的文案并收掉按钮。随后补充：适配层内还能做的小改进也可以做，**前提是不要让后端为前端妥协**。更硬的约束是：**只要不增加后端系统复杂度，Telegram 前端可以优化；不要把展示逻辑耦合进 Runtime。** 认领时把本卡和 STATE 改为 `doing`，再改代码。
> 本卡建立在 [task-057](task-057.md) 与 [决定 024](../decisions/024-单后端多入口与Telegram私聊.md) 之上，只改 Telegram 薄适配层的展示。不要改写已完成的 057 卡片或决定 024 正文。[task-058](task-058.md) 的媒体接入与本卡独立，不要混进本卡，也不要等 058 完成再做本卡。

## 为什么做

当前 Telegram 入口在 `TurnView.started` 里调用 `self.post("正在处理。")`，每个回合都会先发出一条普通聊天气泡。这会占聊天记录，等待工具审批时也容易让人误以为机器人还在持续工作。审批点击后已经会应答回调查询并去掉键盘，但原消息没有标明最终结果；超时或取消后按钮还可能留在原消息上，看起来仍在等待点击。

正文里的链接默认会展开大块预览，把回复撑得很乱。Telegram 菜单也还没登记命令，已有共享命令只能靠记忆输入。这些都可以用 PTB 已有接口在适配层解决，不必改后端能力或接口。

这些都是入口展示问题。模型请求、唯一 Runtime、主会话、权限规则和工具执行都不需要为此改变。用户已接受非流式最终正文，本卡不引入草稿流式或主动消息工具。

## 参考的 OSS 实现

- **nanobot** `/Users/zzp/zzp/oss-ref/nanobot/nanobot/channels/telegram/runtime.py`：在渠道层用 `asyncio.create_task` 跑 `_typing_loop`（约 2052–2093 行），循环调用 `send_chat_action(..., action="typing")` 并 `asyncio.sleep(4)`，`_stop_typing` 取消任务。发送或关闭时停止。异常只记日志，不让主流程失败。启动时调用 `set_my_commands`（约 771 行）。这是适配层本地循环，不是后端任务系统。本卡采用同一思路，但 PalBot 只有 owner 私聊，只登记本入口真实可用的命令；不要搬他们按 `chat_id` 管理多会话任务表、`/new` `/restart` 等渠道命令、反应表情，或把按钮点击再当新消息送给模型的做法。
- **Hermes** `/Users/zzp/zzp/oss-ref/hermes-agent/plugins/platforms/telegram/adapter.py`：`send_typing`（约 5587 行起）调用 `bot.send_chat_action(..., action="typing")`；发文本时用 `LinkPreviewOptions(is_disabled=True)`（约 1290–1292 行）。`tests/gateway/test_telegram_typing_backoff.py` 验证瞬时失败不能打断后续发送。本卡只借鉴「typing 失败不影响回合」和关闭链接预览；不必搬他们的多平台适配、多 scope / 多语言菜单、冷却表或话题回退。
- 官方与库：https://core.telegram.org/bots/api/methods/sendchataction.md （状态约 5 秒或更短，机器人发出消息后客户端会清除；`typing` 文案由客户端决定）；https://core.telegram.org/bots/api/methods/answercallbackquery.md ；https://core.telegram.org/bots/api/methods/editmessagetext.md ；https://core.telegram.org/bots/api/methods/editmessagereplymarkup.md ；https://core.telegram.org/bots/api/types/linkpreviewoptions.md （`is_disabled`）；https://core.telegram.org/bots/features/#bot-commands 与 https://core.telegram.org/bots/api/methods/setmycommands.md 。PTB 22.8 已有 `LinkPreviewOptions`、`set_my_commands` / `BotCommand` 封装，不要新增依赖。

## 如何做（技术实现）

全部工作限定在 Telegram 适配层，复用现有 `TurnView` 回调（`started`、`approval`、`reply`、`notice`、`finished` 以及入口的 `close()`）。**不要**给 `Runtime`、`agent_loop` 或权限引擎增加 Telegram 专用状态或依赖，不要为前端展示扩展后端接口，不要新增事件总线、JobQueue、任务系统、第二条守护线程或新的后端配置项。在已有 Telegram 事件循环里用 `asyncio` 任务管理输入状态；用现有回调和 `try`/`finally` 负责启动与清理。若某个效果必须大改后端才能做，按本卡范围不做。

类名和函数签名由实现选择，下面只规定必须守住的行为，不写逐行处方。

### A. 用输入状态替换「正在处理。」气泡

- 去掉 `started` 里向聊天发送「正在处理。」普通气泡。`started` 改为在适配层开始（或确保已有）`sendChatAction(typing)` 续发。
- 官方状态大约 5 秒，按约 **4 秒**续发一次即可。续发放在现有 PTB 线程的事件循环里。
- 生命周期：
  - 回合开始（现有 `started`）后开始续发；
  - **弹出审批、等待用户点击时停止**，不要在等人时假装仍在工作；审批返回且回合还要继续时再恢复；
  - 最终正文发出、回合结束、取消、失败、适配层关闭或进程退出时，必须在 `finally` 里停止续发并取消任务。
- 同一回合的插话不要再开第二条 typing 任务。开始前若已有任务，先停再开或直接复用，保持简单。
- `send_chat_action` 失败只记录不含密钥的诊断，**不得使 Agent 回合失败**，也不得吞掉已经要发出的正文或审批消息。
- Telegram 窗口仍然只展示完整最终正文，以及必要的审批卡片、错误/命令提示和本卡的本地说明。思考摘要和 tool 过程继续不展示；内部 history 照常保存，不得删除或改写。

### B. 审批只改同一条旧消息，不改授权规则

- 继续只用现有 `ApprovalDecision`（`once` / `session` / `reject`）、超时阈值、发送失败或无入口时的 fail-closed。不要改 `SessionApprovals`、不要改安全底线，不要新增授权通道。
- 点击后的 `answerCallbackQuery` 和去掉键盘已经有了，必须复用，不要另做一套按钮协议。
- 在同一条审批消息上补上最终结果文案（例如已允许一次、本会话允许、已拒绝）。超时、取消时也要收掉该条消息的按钮，并注明已过期或已取消，避免它看起来还在等待点击。不要为此再堆一套新提示气泡或新审批 UI。
- 旧按钮、重复点击、过期点击不得改变已经生效或已经关闭的授权结果；应答「审批已失效」或等价短提示即可。
- 编辑原消息失败时：仍须尽量去掉键盘或让按钮失效，并把失败视为展示问题，不得改成静默放行，也不得破坏已落盘会话。

### C. 正文默认关闭链接预览

- 适配层发出的普通文本（最终正文、本地提示、`/start` `/help`、通知，以及会改写的审批消息）默认关闭链接大块预览。使用 PTB 已有的 `LinkPreviewOptions(is_disabled=True)`，通过现有 `send_message` / `edit_message_text` 传入即可。
- 不要为此新增配置项，不要改 Runtime 或模型输出。

### D. 命令菜单与本地简短说明

- 入口启动后调用一次 `set_my_commands`，把**本入口真实可用**的命令登记进 Telegram 菜单，方便发现。只登记：
  - 已由 Runtime 分派的共享命令：`mode`、`turbo`、`default`、`manual`、`sandbox`、`cancel`；
  - 本卡新增的本地说明：`start`、`help`。
- **不要**登记 TUI 专用命令，尤其是 `refresh`、`exit`、`quit`。不要登记尚未实现的媒体能力，也不要发明新的状态命令。
- `/mode`、`/turbo`、`/default`、`/manual`、`/sandbox`、`/cancel` 仍经现有 `Runtime.command` 分派，**不要**在 Telegram 侧再复制一套改权限/沙箱/取消的逻辑。`/exit`、`/quit` 继续沿用 057 的本地提示（请在终端退出），只是不放进菜单。
- `/start` 与 `/help`（含可选的 `@bot` 后缀）在适配层拦截：回复一段**入口层固定文案**，说明这是同一个 PalBot、可用命令有哪些。文案不要交给 LLM，不要写入主会话 history，不要另造权限系统或命令框架。057 的媒体能力尚未交付，**不能虚称**已经支持图片或语音。
- `set_my_commands` 失败不得阻断长轮询或普通对话；只记录不含密钥的诊断日志。默认 scope 即可，不要做多语言、多 scope 菜单。

### E. 测试

- 用假 Bot / 假时间推进，**禁止**真实 Telegram 网络、真实 token 或读取 `.env` 密钥。沿用现有隔离 HOME 与拦截 HTTP 的测试夹具。
- 覆盖：
  - `started` 不再发送「正在处理。」气泡；typing 按间隔续发；审批等待期间暂停、返回后恢复；`finally` 中在结束、取消、失败、退出时停止；typing 出错后正文仍能发出；
  - 审批结果写回原消息、超时/取消清键盘；重复或过期点击不改变授权；
  - 发出的正文（至少最终回复）带有关闭链接预览的选项；
  - 菜单只登记真实可用命令，且不含 `refresh` / `exit` / `quit`；
  - `/start`、`/help` 只回本地说明，不调用 `submit`、不触发 Agent 回合、不写入主 history；
  - `set_my_commands` 失败后入口仍能轮询并处理普通对话；
  - 既有 Runtime / TUI / Telegram 回归继续通过。

## 要创建或修改的文件

- `src/palbot/telegram.py`：输入状态生命周期，同一条审批消息的结果文案与按钮清理，关闭链接预览，命令菜单登记，以及 `/start` `/help` 本地说明。
- `tests/test_telegram.py`（若不够再按现有风格补测试）：假客户端与时间驱动覆盖本卡验收。
- `STATE.md`（本卡状态）。
- **不要**修改 `src/palbot/runtime.py`、`src/palbot/agent.py`、权限/工具模块，不要改依赖或 lock。

## 验收标准

- 从 Telegram 发起的回合不再向聊天发送「正在处理。」；等待模型或工具执行时通过 `sendChatAction(typing)` 续发输入状态（自动化测试断言调用了该方法，且没有该气泡文本）。
- 审批卡片出现期间不再续发 typing；审批结束后若回合未结束则恢复；正文发出、取消、失败或退出后 typing 任务已停止。
- typing 或 `send_chat_action` 抛错时，回合仍能发出最终正文或按现有规则失败，测试可注入假错误证明不中断。
- 点击允许/拒绝后，原审批消息去掉键盘并标明对应结果；`answerCallbackQuery` 仍被调用。
- 超时或取消后，原审批消息去掉键盘并标明已过期或已取消；之后再点旧按钮不会形成新的授权。
- 权限规则与 fail-closed 行为与 057 一致。
- 适配层发出的最终正文关闭链接预览；测试能断言传入了 `LinkPreviewOptions(is_disabled=True)` 或等价参数。
- Telegram 命令菜单只包含本入口真实可用的命令（共享状态命令加上 `start` / `help`），不含 `refresh`、`exit`、`quit`。
- `/start`、`/help` 返回固定本地说明，不触发 Agent，不写入主 history；说明提到同一个 PalBot 和可用命令，且不宣称已支持媒体。
- `set_my_commands` 失败时，长轮询和普通文本对话仍可用。
- 全量现有测试通过；本卡测试不访问真实网络或密钥。
- 动态效果的真实客户端观感列为手工验收，自动化通过不能写成「已在真机验证顶栏动画」。

## 不要做的事

- 不要改 Runtime、`agent_loop`、权限引擎，不要增加 Telegram-specific 后端状态或配置，不要新建事件总线、JobQueue、任务系统或额外守护线程。
- 不要做 `sendMessageDraft` 流式预览、逐 token 编辑、主动消息工具、Markdown/HTML 排版、消息特效、贴纸或 Mini App。
- 不要把 [task-058](task-058.md) 的图片/语音下载混入本卡，也不要在说明或菜单里写成已经支持媒体。
- 不要在本卡做未经认可的 UTF-16 切分修正。
- 不要把 TUI 的 `/refresh`、远程关机，或新的授权语义加进来；不要在 Telegram 复制一套状态命令实现。
- 不要新增第三方依赖。不要为这几项展示效果增加后端配置项。
- 不要输出或提交密钥。暂不提交、不 push，完成后等 Mika 审查。

## 备注

057 曾允许回合进行中给一句很短的状态（例如「正在处理」）。本卡把 Telegram 一侧的这种短状态改成官方输入状态，不再占用聊天气泡；这是入口展示调整，不是改变后端回合模型。正文继续在回合结束后整段发送。

本卡范围已经覆盖适配层内收益明确、现有 PTB 接口可直接支持的项目。其他想法（正文流式、格式转换、自定义前端）仍然不做，避免无限扩大范围。

- 现有 `tests/test_runtime.py` 的跨入口断言包含 057 的「正在处理。」气泡，随本卡更新该展示断言，保留共享后端的验收。
- 核对任务卡引用的 OSS 与官方接口后，将当前版本和可复用证据追加到 `docs/research/telegram-single-session-entrances.md`。

### 实现与验收

- `telegram.py` 通过现有 `TurnView` 回调续发输入状态。审批期间暂停，回合继续时恢复，最终答复、取消、异常和关闭时清理任务。离线测试压缩续发间隔，核对重复启动只保留一条任务、发送输入状态失败后仍收到回合结果、关闭时取消正在发送的输入状态。
- 审批使用原消息 ID 更新结果并收起按钮。离线测试覆盖允许一次、本会话允许、拒绝、取消和过期，验证答复查询、旧按钮失效、编辑失败时尝试清掉键盘、发送失败继续拒绝。跨入口共享后端断言保留。
- 普通消息和审批更新关闭链接预览。离线测试验证用途、4096 字符正文拆分和发送失败时保留主会话。
- PTB 实际轮询使用拦截后的 HTTP 请求，核对启动只登记八条可用命令，菜单登记失败仍能收发文字。`/start` 和 `/help`（含后缀）只回本地说明，测试确认未提交输入、未写历史。
- 门禁通过：`uv run pytest` 全量重跑 546 项通过，Ruff、任务卡检查、`git diff --check` 通过。首次全量有一条现有 TUI 听写光标断言偶发失败，单测与全量复跑均通过。
- 真机手工验收仍待进行，包括 Telegram 顶栏观感、审批消息原地更新和菜单实际呈现。测试全程离线。task-058 仍待做。

### 审查备注（2026-11-16）

- 离线审查通过，无必须修复项。Telegram 顶栏输入状态、审批卡片和命令菜单的真机观感仍待日常使用确认。
