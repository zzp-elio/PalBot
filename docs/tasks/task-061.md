---
id: task-061
title: 通用 send_user_file 工具：当前回合向 owner 交付本地单文件
status: done
depends_on: [task-060]
created: 2026-11-14
---

开始前先读 AGENTS.md 和 STATE.md。

> 用户 2026-11-14 已确认：尽量不增加后端系统复杂度，单独增加 `send_user_file`；第一版只发本地单文件，Telegram 实际上传。TUI 不需要专门展示路径，保留普通 tool call 即可，因为历史里已经能看到工具记录。本地入口调用时明确「未上传，文件仍在本机」，不得假报已发送。
> 用户 2026-11-15 已确认：图片默认按照片预览发送，方便直接看；需要原文件时再用 `as_document`。工具只做参数与权限校验，真正调用 Telegram 上传接口的代码留在 Telegram 适配层，通过注入的通用回调连接（高内聚、低耦合，依赖注入 / 控制反转只做到现有 `TurnView` 回调 + `run_tool` 注入，不新建框架）。同一实现批次附带收尾 060 文案与测试预期（见 H），但不得改写已 done 的 060 正文。
> 历史规则沿用 [决定 025](../decisions/025-回合中途正文工具不复制历史消息.md)。认领时把本卡和 STATE 改为 `doing`，再改代码。本卡依赖工作区中已经落地的 060 接口，不要另建出站系统。[task-058](task-058.md) 是入站媒体，与本卡独立；不要改 058 / 062 / 063 的实现状态，也不要改写决定 024 / 025 / 026 正文。

## 为什么做

owner 在外出用 Telegram 时，常常需要 PalBot 把电脑上已经存在的图片、报告或代码文件送到手机。这不是生成图片，也不是 058 那种接收用户发来的文件。TUI / CLI 这边人就在电脑前，文件已在本机，不必上传，也不必再做一张专门的路径卡片——普通工具调用和结果已经够看。

060 只解决中途正文。把附件塞进 `send_user_message` 会把「说明进度」和「交付文件」混在一起，也会改已经写好的 060 契约。因此单独做 `send_user_file`，复用 060 已经打通的「本回合入口确认后再回报」接缝。两个工具的**界面展示规则不同**：060 把成功的中途正文渲染成正文卡片并隐藏工具卡；061 不要照搬这套，继续走普通 tool call / result 展示。

## 参考的 OSS 实现

- **OpenClaw** `/Users/zzp/zzp/oss-ref/openclaw/src/agents/tools/message-tool-schema.ts`：显式消息工具可带本地 `media` 路径、`caption`，以及 `forceDocument` / `asDocument`（注释为「Send media as document; no compression.」）。Telegram 侧 `extensions/telegram/src/outbound-media.ts` 在预览失败时回退 `sendDocument`。本卡只借鉴「路径引用 + 预览或原文件」；不要搬它的 `channel` / `target`、URL 下载、相册、语音或跨渠道广播。
- **Hermes** `/Users/zzp/zzp/oss-ref/hermes-agent/plugins/platforms/telegram/adapter.py`：本地文件用文件流调用 `send_photo` / `send_document`，caption 上限 1024；照片维度被拒时再改发 document。路径要过允许/拒绝检查。本卡只借鉴上传与明确回退，不要搬从最终回复里解析 `MEDIA:` 标签的那套投递。
- **PalBot 060 已落地的接缝**（以当前工作区代码为准，不要改其语义）：
  - `TurnView.deliver_message: MessageDelivery | None`，`MessageDelivery = Callable[[str, TurnControl | None], bool]`（`src/palbot/runtime.py`、`src/palbot/tools.py`）；
  - `wait_for_message_delivery(confirmation, control)`，正文等待上限 `MESSAGE_TIMEOUT`（15 秒）；
  - `Runtime._turn` → `agent_loop` → `run_tool` 只注入**本回合**回调，没有回调则不回退 `_latest_view`；
  - 成功前缀 `已送达。`，失败前缀 `未送达：`；Telegram 以 API 返回为确认，并在发送后按需恢复输入状态。
  本卡在这条接缝上增加可选的 `deliver_file`，不要新总线、队列、注册表、工厂或第二套投递。只有 Telegram 实现该回调；TUI / CLI 不提供即可。

官方体积与 caption： [sendPhoto](https://core.telegram.org/bots/api/methods/sendphoto.md) 本地上传照片最多 10 MB，宽+高不超过 10000、宽高比不超过 20，caption 解析后 0–1024 字符；[sendDocument](https://core.telegram.org/bots/api/methods/senddocument.md) 任意类型最多 50 MB，caption 同样 0–1024。PTB 22.8 已有 `send_photo` / `send_document`，可传路径、文件对象或 `InputFile`，不要新增依赖。

## 如何做（技术实现）

### A. 最小接缝（不要改 060 的 `deliver_message` 语义）

增加与正文并列的本回合文件投递回调，例如：

- 一个很小的冻结数据类（名称可自定），字段至少包括已校验的 `path`、可选 `caption`、`as_document: bool`；
- `FileDelivery = Callable[[该数据类, TurnControl | None], bool]`；
- `TurnView.deliver_file: FileDelivery | None = None`，默认没有；
- `run_tool` / `agent_loop` 像 060 一样把**本回合**的 `view.deliver_file` 注入 `send_user_file`；没有回调时按下面 B 的统一说明返回，禁止再找最近入口，也不要枚举入口或新增后端状态来区分「现在是 TUI」。

只有 `TelegramEntrance` 实现 `deliver_file`。工具层和 Runtime 不得引入 Telegram 或 Textual 类型，也不要按渠道拆 `TOOLS`。

等待与取消复用现有 `wait_for_message_delivery` 的轮询 / `TurnControl` 取消方式（或给该函数增加可选 `timeout` 参数，默认仍是 15 秒，以免改掉 060 正文行为）。**不要把 `MESSAGE_TIMEOUT`（15 秒）套到文件上传上**，否则较大文件在正常网速下也会永远超时。为文件确认单独设一个命名常数（例如 `FILE_TIMEOUT`），量级需能覆盖最多 50 MB 的上传，建议 300 秒；这是有界等待，不是无限等，也不要为此新建等待框架或守护线程。若 060 的接口在审查后有微小调整，先以当时代码为准做适配，不要复制一套出站层。

### B. 工具语义

- 名称：`send_user_file`。必填参数：`path`（字符串）。可选：`caption`（纯文本说明）、`as_document`（布尔，默认视为 false）。不要同时搞 `force_document` 或其它同义字段，也不要做多模式状态机。`as_document=true` 只表示「按原文件附件发送，不用照片预览」；默认由适配层按类型选择预览或附件。模型不得填写渠道、`chat_id`、收件人或入口名。
- 同一个 `TOOLS` 列表对所有入口可见，不要按渠道拆成不同工具集，也不要在 description 里暗示「只有某种界面才能调用」。
- 只用于当前回合把**已经存在的本地普通文件**交给 owner。不是生成工具，不是目录发送，不是网址下载，不是相册或分片。
- 路径与权限严格复用 `safe_path(..., action="read_file")` 以及其中的 `is_sensitive_path`、模式与审批，**不得放宽**，也不要新增发送专用白名单或改 `ToolPolicyEvaluator`。敏感文件（如 `.env`）必须拒绝；来源不明的敏感文件不得绕过审批。
- 通过权限后，目标必须是已存在的普通文件，不能是目录、不能把缺失或无法打开说成已送达。
- 体积与 caption 长度限制只在 Telegram 适配层、真正准备上传时执行。共享工具层不要套用 Telegram 限额，也不要在工具核心做图像解码、探尺寸或压缩。
- 将下面「工具 description」放入 `TOOLS` schema，不要改语义。
- 输出必须反映入口的真实结果：
  - 仅当本回合提供了 `deliver_file`，并且 Telegram Bot API 确认 `send_photo` 或 `send_document` 成功时，以 `已送达。` 开头。这里的「送达」只表示**平台已接收**，不表示用户已经打开或读过；
  - 本回合没有 `deliver_file`（TUI / CLI 的正常情况，以及任何未实现文件投递的入口）时，不要假报已发送。统一返回：`当前入口不支持文件投递；未上传，文件仍在本机`。不要为了把它和「完全没有当前回合上下文」再分成两种后端状态或入口枚举；
  - 权限拒绝、不是普通文件、不存在、参数无效、超过 Telegram 限制、说明过长、上传失败、取消、超时等：以 `未送达：` 开头，后接具体原因。
- 未得到 Telegram 入口确认前不得声称已送达。平台发送失败不得谎报成功，也不得自动重复发送。

### C. Telegram

- 用现有 PTB 方法和事件循环，像 060 一样用 `run_coroutine_threadsafe` 等待确认。不要走 `_post_turn_result` / `notice` / `reply`。发送期间可暂停输入状态，结束后若回合未结束且没有等待审批，再恢复 typing。输入状态恢复留在适配层，不要为此回耦合 Runtime。
- `as_document` 为真时，一律 `send_document`（原文件）。否则：扩展名属于常见静态图（如 `.jpg` / `.jpeg` / `.png` / `.webp`）且不超过 10 MB 时走 `send_photo` 预览；其余类型，或体积已超过照片上限但不超过 50 MB，直接 `send_document`。不要为了预检宽高比或几何而引入/动用额外图像处理库；过大或不合预览条件就发文件。
- 仅当 `send_photo` 得到明确的照片类拒绝（例如官方的 `PHOTO_INVALID_DIMENSIONS`，或文件作为照片太大）且尚未确认发出时，允许改用一次 `send_document`。网络超时、连接失败或其他含糊错误**不得**自动再发，以免重复。`send_document` 也必须等 API 返回才算成功。
- `caption` 只做纯文本。超过 1024 字符（按官方「解析实体后」的上限；纯文本即字符上限）时，在发送前失败并说明过长，**不得截断后默默发出**。第一版不必为超长说明再拆一条文本消息。
- 关闭链接预览等 059 行为保持不变。思考摘要和工具过程仍不展示。密钥遮挡沿用现有出站逻辑。

### D. TUI 与 CLI

- **不要**为 061 实现 `deliver_file`，不要新增路径卡片、路径渲染，也不要把该工具特判成正文卡片。
- **不要**把 060 隐藏 `ToolCallCard`、再从成功记录派生正文的展示规则复制到 061。live、`/refresh` 和启动重建都保留普通的 tool call / result 展示即可。
- 不要上传，不要复制到 MediaStore 或其它目录，不要假装已经发到手机或「已展示路径」。不要为出站做快照库或文件数据库。
- 不必改 `tui.py` / `cli.py` 的展示逻辑；它们保持默认、不提供 `deliver_file` 即可。

### E. 历史

- 只增加正常的 `function_call` 与 `function_call_output`。参数里保存路径、可选 caption 与 `as_document`；结果里写明已送达，或未上传/未送达。JSONL 和内存 `history` 都不得插入 `type=message`，不得把文件内容写成 base64，也不得把 call 改成 message。
- 不需要为这个工具做额外的历史回显或派生渲染。

### F. 工具 description（放入 schema）

将以下文本作为 `send_user_file` 的 `description`：

```
把一个已经存在的本地文件立刻交给当前用户，例如图片、报告或代码文件。这是交付已有产物，不是生成图片或改写文件。

只传入本地路径，可选简短说明，以及是否按原文件发送。不要选择或填写入口、聊天对象。当用户要看或收下某个已有文件时可以使用。不要用这个工具代替普通正文答复，也不要把路径当作已经发送成功的证明。

不要发送敏感或秘密文件，不要扫盘枚举系统或凭证目录，不要在没有新请求时反复投递同一文件，不要在入口尚未确认时声称已经送达。当前入口能够投递文件时，应真正把文件交给用户；若当前入口不支持文件投递，应如实说明未上传、文件仍在本机。不要按入口改用不同工具。
```

参数说明可用：

- `path`：要交付的本地文件路径（工作区相对路径或绝对路径），必须是已存在的普通文件。
- `caption`：可选，随文件一起显示的简短纯文本说明，不能过长。
- `as_document`：可选布尔值。为真时按原文件发送（不使用照片预览）。默认按文件类型选择预览或原文件。

### G. 测试

用假客户端、假本地文件与隔离 HOME，禁止真实 Telegram 网络、真实 token 或读取 `.env`。不要为测试另搭复杂框架，扩展 060 的假 Bot / 时间等待即可。覆盖：

- 合法路径在提供 `deliver_file` 且 API 确认后，JSONL 与内存只有一对 tool call / output，无 `type=message`、无 base64，结果以 `已送达。` 开头；
- 权限拒绝、敏感路径（如 `.env`）、文件不存在、目录、非法参数均 `未送达`，且不调用入口上传；
- 没有 `deliver_file` 时（模拟 TUI / CLI）：权限与文件校验仍进行，但不上传、不套用 Telegram 限额，返回统一的「当前入口不支持文件投递；未上传，文件仍在本机」，不写 `已送达`，也不回退到最近入口；
- TUI 继续按普通工具调用/结果展示该记录，不隐藏工具卡，不渲染成正文或专用路径卡；刷新/重启同样如此；
- Telegram：预览图走 `send_photo`，`as_document` 或非预览类型走 `send_document`；超过照片上限但不超过 50 MB 的图直接 document；超过 50 MB 失败；caption 过长失败且未截断发送；明确的照片拒绝可回退一次 document；含糊网络失败不自动重发；成功以 API 返回为准；发送后 typing 按 060 方式恢复；
- 既有 060 正文工具、审批、插话、输入状态不回退；
- 060 文案收尾：`test_tool_schema_and_invalid_inputs` 与当前实现一致，且保留用户加过的句子和参数说明（见 H）。全量回归通过。

### H. 随本卡收尾的 060 文案同步（不改 060 原正文）

当前全量测试**尚未**因此变绿：`tests/test_user_message.py::test_tool_schema_and_invalid_inputs` 仍从 060 卡片第 E 节逐字读取 description，与实现不一致。工作区现状必须保留，不得为了过测试删除或改写：

- `send_user_message` 的 description 里，用户主动加入的「及时的回复用户可以提升用户体验」（见当前 `src/palbot/tools.py`）；
- 参数 `text` 的现行说明：「要立即显示给用户的完整说明，使用简洁的中文，必要的英文术语保留，不能为空。」

实现 061 时一并处理，但遵守已完成任务卡规则：

- **不得改写** `docs/tasks/task-060.md` 的原章节正文，也不得改决定 025；
- 只在 060 卡片「备注」末尾追加一条修订说明，写明上述两处现行文案，并注明测试改为核对这些最新约定；
- 更新 `tests/test_user_message.py`（及相关若仍读旧卡片原文的断言），使 schema 测试对齐当前实现与这条备注，而不是对齐历史 E 节；不要跳过该测试，也不要放宽消息工具的权限。

若实现时发现这处断言已经对齐且全量已绿，在本卡备注记录实际状态，不必重复改动。

## 要创建或修改的文件

- `src/palbot/tools.py`：新增 `send_user_file`、schema、handler，以及最小的文件投递类型；复用（并可给）`wait_for_message_delivery` 增加可选超时，以及 `safe_path`。060 的 description 与 `text` 参数说明保持上述现行文案。
- `src/palbot/runtime.py`：`TurnView` 增加 `deliver_file`，并在 `_turn` 注入。
- `src/palbot/agent.py`：`run_tool` / `agent_loop` 转交 `deliver_file`，不要改 060 的 `deliver_message` 语义。
- `src/palbot/telegram.py`：实现 `deliver_file`——等待确认的上传、预览/原文件选择、有限回退、caption 校验、输入状态恢复。
- 测试：按现有风格扩展 `tests/test_user_message.py` 或新增邻近测试模块，以及必要的 Telegram 用例；TUI 只补「普通工具卡、无 deliver_file」的回归。同步 060 schema 断言，见 H。
- `docs/tasks/task-060.md`：仅按规则在备注末尾追加文案修订，不改原正文。
- `STATE.md`（本卡状态；060 仍为 done，不要改其索引标题）。
- **不要**为 061 改 `tui.py` / `cli.py` 的展示逻辑；**不要**改权限引擎、MediaStore 出站归档、依赖或 lock；不要改写决定 024 / 025 / 026，也不要改 058 / 062 / 063 的实现状态。

## 验收标准

- `TOOLS` 中有 `send_user_file`，description 与本卡一致；必填只有 `path`，可选 `caption`、`as_document`。所有入口共用这一份工具列表。
- 模型不选入口。只有 Telegram 实现 `deliver_file`；TUI / CLI 不提供该回调。没有回调时不上传、不回退最近入口。
- Telegram 成功=对应 `send_photo` 或 `send_document` 的 API 确认，结果为 `已送达。`（平台已接收，非用户已读）。没有投递回调时返回统一的未上传说明，不得假报送达。
- 图片默认预览，`as_document` 或不宜预览时走附件；明确的照片拒绝可回退一次 document，含糊网络失败不重发。
- 权限与敏感路径不比 `read_file` 更松；目录和缺失文件失败。
- 历史只有 tool call / output，无额外 message 或 base64。TUI 按普通工具记录展示，不为 061 隐藏工具卡或派生路径/正文卡。
- 文件确认等待不套用 15 秒正文超时；不新增依赖，不把 Telegram 限额套到共享工具层。
- 060 的 schema 测试与现行 description / `text` 参数说明一致，且保留用户加过的句子和「必要的英文术语保留」。全量测试通过；本卡测试不访问真实网络或密钥。

## 不要做的事

- 不要扩大 060 的功能语义，不要修改 `send_user_message` 的参数或历史方案，也不要把 060 的工具卡隐藏/正文派生套到 061。
- 不要改写已 done 的 060 原章节正文；只允许按规则追加备注，并更新测试预期。不要为了过测试删除用户加的文案或跳过 schema 测试。
- 不要为 TUI / CLI 做专用路径卡、路径渲染或 `deliver_file`。
- 不要按渠道准备不同的工具列表，不要让模型去判断「自己一定在某个入口」。
- 不要新建消息总线、任务系统、持久化发送队列、出站文件库、入口枚举、路由表、注册表、工厂或守护进程。
- 不要把所有文件都简化成只发 document；用户已确认图片默认预览。
- 不要做 URL 下载、相册、大文件分片、语音/视频专项、跨渠道广播。
- 不要开始或改写 task-058 / 062 / 063 的实现，也不要把入站下载和出站发送混在一起。
- 不要为几何预检增加图像处理工程或新依赖。
- 不要输出或提交密钥。暂不提交、不 push，完成后等审查。

## 备注

060 在当前工作区已实现并标记 `done`，审查已通过，尚未提交。本卡按现有 `deliver_message` / `wait_for_message_delivery` 做最小扩展。若审查 060 时回调签名有调整，实现 061 前先核对当时代码，不要假设另一套接口。060 文案尚未与测试预期对齐，见 H；不要把它当成已经全绿而忽略。

- 开工前核对过 060 回调与两份上游源码。补列 `docs/research/telegram-single-session-entrances.md` 保存版本和源码证据。OpenClaw 的照片限制判定和回退实际在 `send-error-predicates.ts` 与 `send-prepared.ts`。

### 实现与自测（2026-11-15）

- `tools.py` 注册同一份工具 schema，唯一必填项是 `path`。测试核对 description 原文和参数类型，拒绝 URL、空值、无效参数和模型指定的 `chat_id`。
- `runtime.py` 和 `agent.py` 注入本回合的 `deliver_file`。测试先启动 Telegram，再从无回调入口发起回合，确认没有借用 Telegram 发送。TUI 实时、刷新和重启均显示普通工具记录。
- 权限沿用 `safe_path(..., action="read_file")`。测试覆盖无回调时仍检查权限、敏感路径及其符号链接、沙箱外路径、手动拒绝与允许、目录、缺失文件，以及 Telegram 上载前文件消失或无法打开。
- `telegram.py` 通过 PTB 上传。测试覆盖照片预览、原文件选项、其他类型、10 MB 和 50 MB 上限分流、过长 caption、纯文本和密钥遮挡、照片明确拒绝后的单次附件回退、网络失败无重试。用 PTB 22.8 和 HTTPX 假传输检查实际 multipart 请求。
- 等到 Bot API 返回才报告 `已送达。`。文件确认上限 300 秒，正文仍按原上限。测试覆盖文件等待、超时、取消、typing 恢复和无确认时的结果。模型续轮输入、内存和 JSONL 只增加成对工具记录，文件内容和 base64 都不入历史。
- 060 两处原有现行文案保留，备注与测试预期已同步。全量 pytest 通过 637 项，Ruff、任务卡检查和 `git diff --check` 均通过。未访问真实 Telegram，手机端预览和下载待试用。

### 审查备注（2026-11-16）

- 离线审查通过，无必须修复项；当时全量 pytest 637 项通过。真机图片预览与原文件下载尚未收到确认，不以真机已验收计。
