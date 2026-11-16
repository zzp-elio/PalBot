---
id: task-060
title: 通用 send_user_message 工具：当前回合中途向 owner 展示正文
status: done
depends_on: [task-057]
created: 2026-11-14
---

开始前先读 AGENTS.md 和 STATE.md。

> 用户 2026-11-14 已确认：在不增加后端复杂度的前提下，为 TUI 和 Telegram 加上通用中途正文工具；模型只传 `text`，不选入口；历史只保留正常的工具调用与结果，不为展示再插入 `type=message`。决定见 [025](../decisions/025-回合中途正文工具不复制历史消息.md)。认领时把本卡和 STATE 改为 `doing`，再改代码。
> 本卡建立在 [task-057](task-057.md) 的共享 Runtime 与 `TurnView` 之上，并应落在当前工作区已有的 Telegram 适配层上（含 [task-059](task-059.md) 的输入状态与关闭预览）。不要改写已完成的 057 / 059 卡片或决定 024 正文。[task-058](task-058.md) 仍待做，不要混进本卡。

## 为什么做

较长任务进行时，用户在 Telegram 里可能只看到顶栏「正在输入」，在 TUI 里也可能长时间没有新的正文。模型其实已经知道下一步要做什么、或已经得到阶段性结果，却没有一条合法通路把这句话立刻显示出来。最终答复又往往要等整个回合结束。

需要一个两个入口都能用的工具，让模型在**当前回合**把一段完整说明发给 owner，用来降低等待时的不确定感。它不是新的会话、不是 Telegram 专用发信接口，也不应把同一段文字再写进历史当普通 assistant 消息。

## 参考的 OSS 实现

- **Codex** `/Users/zzp/zzp/oss-ref/codex/codex-rs/prompts/templates/persistent_mode.md`：用 `functions.send_user_message_async` 在回合中途向用户展示文字，并明确要求最终答复不要重复已经说过的内容。`core/src/tools/user_messaging.rs` 在确认送达后再把正文与 `call_id` 关联；空文本直接跳过。本卡只借鉴「中途正文走工具、先确认再视为送达、最终不要机械重复」。不要搬 persistent mode、定时 sleep、提问组件，也不要把送达记录再写成额外的会话 message。
- **PalBot 现有跨线程出站**：TUI 审批用 `post_message` + `threading.Event` 等待界面线程（`src/palbot/tui.py` 的 `_request_tool_approval`）；Telegram 审批用 `asyncio.run_coroutine_threadsafe` 在已有事件循环上等待（`src/palbot/telegram.py` 的 `approve`）。中途发送应复用这类「回合线程等待入口确认」的方式，不要新建事件总线、消息队列或第二套调度。
- **PalBot 历史模型**：`agent_loop` 在流收完后把 `function_call` 写入 `history` 再执行工具，然后追加配对的 `function_call_output`（`src/palbot/agent.py`）。本工具必须走同一条路径。

## 如何做（技术实现）

这不是纯前端功能。最小必要的共享接缝是：给 `TurnView` 增加一个同步回调，并在 `Runtime._turn` → `agent_loop` → `run_tool` 时把**本回合**的回调注入工具。不要把 Telegram 或 Textual 类型引入 `tools.py`、`runtime.py` 或 `agent.py`，不要在 Runtime 里增加 Telegram-specific 状态，也不要新建总线、持久化队列或泛化路由。

类名和函数签名由实现选择，下面只规定必须守住的行为。

### A. 工具语义

- 名称：`send_user_message`。唯一参数：`text`（字符串）。模型不得填写渠道、`chat_id`、收件人或入口名。
- 只用于当前回合给 owner 的中途说明。不是任意发信工具，不解决没有用户消息时的唤醒、定时任务或跨入口广播。
- 将下面「工具 description」原样放入 `TOOLS` schema（可按一行或现有 `_tool()` 的字符串拼接习惯排版，但不要改语义、不要加心理学术语）。
- 工具本身不跑权限审批，也不要去改 `ToolPolicyEvaluator` 或安全底线。它只是把模型已经决定告诉用户的话显示出来。
- 空文本或只含空白：不调用入口，返回未送达，原因说明文本为空。
- 本回合没有可用展示回调，或回调明确失败、等待超时、回合取消：返回未送达，并写出对应原因。禁止再去读 `_latest_view` 或「最近说过话的入口」作为兜底。后台任务通知若已经作为**本回合**的 `TurnView` 进入 `_turn`，可以走该回调；工具里不要另做一套入口查找。当前仓库没有子 agent；若将来在没有回合回调的上下文里调用本工具，必须失败。
- 输出给模型看，用稳定、可测试的中文前缀：
  - 成功：以 `已送达。` 开头，可补一句提醒不要在最终答复里重复这段说明；
  - 失败：以 `未送达：` 开头，后接具体原因。
- 「成功」必须是入口已确认展示，不能只是入队：
  - Telegram：现有 `_send` 路径上 `send_message` 全部片段都得到 API 返回，才算成功；
  - TUI：界面线程已经挂上那张正文卡片，才算成功；
  - CLI（非目标入口，但不要把它变成死角）：把整段正文打印到终端并返回成功即可。
- 发送等待必须有上限（建议十到三十秒量级的常量，不要做成配置系统）。等待期间要能响应 `TurnControl` 取消，避免回调死锁（回合线程等待入口，入口不得再同步等待同一回合线程）。取消、超时或失败后不得再声称已送达。若 Telegram 已发出部分片段后失败，不做自动重试，也不做撤回；结果仍是未送达。不要为 exactly-once 做新系统。刷新去重只用 `call_id` 配对成功记录，不要用正文内容去重（同一句话可能被合法发送多次）。

### B. 历史与落盘

- 只增加正常的 `function_call` 与 `function_call_output`。`arguments` 含 `text`，`output` 含送达结果。`main.jsonl` 和 `agent_loop` 的内存 `history` 都不得再插入一条 `role=assistant` / `type=message`，也不得把 call 改写成 message。
- 调用与结果仍按现有顺序成对落盘，中断时沿用现有的中断输出，不要破坏配对。
- 最终正文仍走现有 `view.reply`。不要在 Runtime 或入口里用「这段文字刚才发过」去改写或删掉最终答复。是否重复由模型按工具 description 和工具结果自行避免。

### C. TUI

- 实现本回合回调：把整段文字挂成一张新的 `AssistantMessageCard`，调用 `mark_completed`（或等价方式）一次显示完毕，不要用 `append_delta` 假打字。
- 若当时存在未收口的流式正文卡片，先将其收口，再挂这张新卡片；之后的 `delta` / `text` / 最终 `reply` 必须开新的流式卡片，不得接到中途说明后面。
- live 路径里，`view.item` / `_mount_turn_item` 以及 `/refresh`、启动时的 `_render_history`，都不要再为这个工具挂 `ToolCallCard` 或「结果回传」卡片，以免同一段说明既是工具卡又是正文。
- `/refresh`（仅空闲时，现有行为）和重启：扫描成功的 `send_user_message` 记录（用 `call_id` 配对输出是否以 `已送达。` 开头），从 `arguments` 的 `text` 派生同样的完整正文卡片。解析失败就跳过这张卡片，不要让刷新崩溃。失败的调用不渲染正文。
- 跨线程等待复用现有 `TurnUpdate` / `post_message` 思路，在界面线程挂载成功后再向回合线程确认。

### D. Telegram

- 实现本回合回调：走现有 `_send`（关闭链接预览、密钥遮挡、超长拆分），用 `run_coroutine_threadsafe` 或等价方式等待发送结果。**不要**走 `_post_turn_result` / `notice` / `reply`，那些会结束输入状态。
- 发送完成后，若回合仍在进行且没有等待审批，恢复 `sendChatAction(typing)` 续发。
- 成功时用户看到普通正文气泡。工具过程、思考摘要仍不展示。

### E. 工具 description（放入 schema）

将以下文本作为 `send_user_message` 的 `description`：

```
在当前与用户的这一回合中，把一段完整说明立刻显示给用户。用来降低等待时的不确定感：较长任务开始时用一两句话说明接下来要做什么；或在已有实证的阶段结果、计划变化、需要用户决定的阻碍、以及接下来会明显等待时，告知真实情况。

只传入要让用户看见的正文。不要选择或填写入口、聊天对象。短任务或马上就能给出最终答复时不必调用。不要在每个工具前后都播报，不要发送空泛的「正在处理」「马上好了」，不要编造百分比、剩余时间、已完成或尚未发生的工作，不要写出思维过程或敏感细节，也不要把用户已经看过的内容再发一遍。

本工具不会结束任务。最终结论仍用普通回复交付，且不要重复已经用本工具说过的话。同一段说明只调用一次。

适合：先说明将检查测试和依赖，再开始跑测试。
不适合：每执行一次 read_file 都说「正在读取文件」；在已经能给出最终答复时再发一句「我查完了」。
```

参数 `text` 的说明可用：「要立即显示给用户的完整说明，使用简洁的中文，不能为空。」

### F. 测试

- 用假客户端与隔离 HOME，禁止真实 Telegram 网络、真实 token 或读取 `.env` 密钥。
- 同一段 `text` 调用后：JSONL 与 Runtime 快照里只有一对 `function_call` / `function_call_output`，没有额外的 `type=message` 或 `role=assistant` 复制；`arguments` 含原文，成功输出以 `已送达。` 开头。
- TUI：实时出现独立完整正文卡片；随后的流式 delta 进入另一张卡片，不拼接；`/refresh` 与等价的历史重建能从成功记录恢复正文，且没有重复工具卡。同一正文合法发送两次应出现两张卡片。
- Telegram：成功时走 `send_message`（关闭预览）；失败、取消、超时、没有本回合入口时工具结果为 `未送达：`，且不把入队当成成功。发送失败不得毁掉已落盘的 tool call 配对。
- 空文本不调用入口。既有工具、审批、插话、输入状态和命令行为不回退。
- 不要用正文内容做去重测试的「成功条件」。

## 要创建或修改的文件

- `src/palbot/tools.py`：新增 `send_user_message` 及其 schema、handler。
- `src/palbot/runtime.py`：`TurnView` 增加本回合展示回调，并在 `_turn` 注入 `agent_loop`。
- `src/palbot/agent.py`：`run_tool` / `agent_loop` 接收并转交该回调；默认没有回调时工具失败。
- `src/palbot/tui.py`：实现回调、隔离流式卡片、刷新/重启派生回显，并跳过该工具的工具卡。
- `src/palbot/telegram.py`：实现等待确认的发送，并在成功后按需恢复输入状态。
- `src/palbot/cli.py`：用普通打印展示正文，避免这一入口直接失败。
- 测试：在现有 `tests/test_runtime.py`、`tests/test_tui.py`、`tests/test_telegram.py`、`tests/test_tools.py` 或按现有风格新增测试模块中覆盖本卡验收。
- `STATE.md`（本卡状态）。
- **不要**修改权限引擎、不要改依赖或 lock，不要改写决定 024 或已完成的 057 / 059 卡片正文。

## 验收标准

- `TOOLS` 中有 `send_user_message`，description 与本卡一致，唯一必填参数为 `text`。
- 模型侧历史与 JSONL 对每次成功或失败调用都只有一对 tool call / output，没有额外 message。
- TUI 实时整段展示、不假打字、不拼进当前流式卡片；之后的最终答复仍可流式出现在新卡片上。空闲 `/refresh` 与重启能从成功记录恢复，且无工具卡重复。
- Telegram 发送普通正文，成功以 API 返回为准；失败/取消/无入口返回未送达。不结束本回合，需要时恢复输入状态。
- 没有本回合回调时失败，不会误发到最近入口。空文本不发送。
- 现有审批、插话、共享命令、059 输入状态与关闭预览等回归通过。
- 全量测试通过；本卡测试不访问真实网络或密钥。

## 不要做的事

- 不要为了这个展示效果增加后端复杂度：不要新总线、任务系统、持久化发送队列、多入口路由表，不要把 Telegram API 或 Textual 引进工具层，不要新增依赖或后端配置项。
- 不要改权限策略，不要把本工具做成需审批操作。
- 不要在 JSONL 或内存历史里复制 assistant message，不要破坏 tool call 配对。
- 不要用正文内容去重，不要自动重试导致多发，不要做 exactly-once 工程。
- 不要把本工具做成无触发唤醒、定时推送、跨渠道广播或子 agent 通信。
- 不要做 Telegram 正文流式、Markdown 转换或 058 的媒体接入。
- 不要输出或提交密钥。暂不提交、不 push，完成后等 Mika 审查。

## 备注

若实现中发现「零改后端不可能」，应只保留本卡写明的 TurnView 回调与 `run_tool` 注入，不要再扩大共享层。若连这也不够简单，应停下来说明阻碍，不要擅自做复杂方案。

- 核对上游实现后，将 Codex 版本和可复用证据追加到 `docs/research/telegram-single-session-entrances.md`。中途发送被取消时，当前已执行的发送工具先返回「未送达」，Agent 以现有中断逻辑停止回合并补齐尚未执行的调用。

### 实现与验收

- `tools.py` 注册 `send_user_message`。测试逐字核对卡片 description、唯一的 `text` 参数，以及空白、无效参数、取消和无回调都返回「未送达」。`runtime.py` 和 `agent.py` 只传入本回合展示回调，继续使用现有调用和结果的落盘路径。测试核对模型请求、内存快照与 JSONL 中均无额外的 assistant message。
- TUI 在正文卡片挂载完成后确认送达。实时与重建测试覆盖独立正文卡片、后续流式回复、同文不同调用 ID、坏参数跳过、刷新不写盘，以及启动恢复和工具卡隐藏。CLI 验证中途正文只打印一次，随后正常显示最终答复。
- Telegram 沿用 `_send`。回合线程最多等待确认 15 秒。离线测试覆盖全部 API 响应后才返回成功、关闭链接预览、发送完成后输入状态恢复，以及部分发送失败、超时、取消和无入口时的工具结果。真实 Telegram 客户端表现仍待手测。
- 门禁通过：`uv run pytest`（554 项）、`uv run ruff check .`、`uv run python scripts/check_tasks.py`（60 张卡一致）、`git diff --check`。task-058 仍待做。

### 工具文案修订（task-061，2026-11-15）

- `description` 首句为 `在当前与用户的这一回合中，把一段完整说明立刻显示给用户，及时的回复用户可以提升用户体验。`
- `text` 参数说明为 `要立即显示给用户的完整说明，使用简洁的中文，必要的英文术语保留，不能为空。`
- schema 测试以此处两项现行文案为准。

### 审查备注（2026-11-16）

- 离线审查通过。用户后加的「及时的回复用户可以提升用户体验」与「必要的英文术语保留」均已保留；task-061 只追加文案修订备注并同步测试预期，未改原章节。
