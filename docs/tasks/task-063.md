---
id: task-063
title: 给用户消息附加记录时间前缀（请求组装时注入，不改原文）
status: done
depends_on: []
created: 2026-11-15
---

开始前先读 AGENTS.md 和 STATE.md。

本卡实现 [决定 026](docs/decisions/026-用户消息记录时间前缀.md)：在发给模型的请求里，给真人用户消息加上简短的记录时间前缀；本地原文、JSONL `item` 和各入口展示都不改写。

## 为什么做

JSONL 信封已经有 `ts`（`append_items` 用 `datetime.now().astimezone().isoformat()` 写入），但 `load_history()` 只把 `entry["item"]` 放进内存，`build_input()` / `to_wire()` 也不会把时间交给模型。结果是：隔天续聊、问“过了多久”时，模型看不见消息时间。需要让模型读到先后关系，同时避免每轮在系统提示里放走动的钟，也不要把时间做成回答的主题。

## 参考的 OSS 实现

本地只读仓库（不要修改、不要 clone）：

- Hermes `/Users/zzp/zzp/oss-ref/hermes-agent`（`1fcc57e6d23052e46265efc30b57c7e9a971e08b`）：`gateway/message_timestamps.py` 把用户正文渲染成 `[Tue 2026-04-28 13:40:53 CEST]` 这种简短前缀；历史按已存 timestamp 重渲染，不用本轮 now 覆盖；持久化保持干净正文。该功能默认关闭，PalBot 本卡采纳其前缀形态并默认启用。系统提示里的 `Conversation started` 是出生日，本卡不模仿成“今天”。源码：<https://github.com/NousResearch/hermes-agent/blob/1fcc57e6d23052e46265efc30b57c7e9a971e08b/gateway/message_timestamps.py#L90-L128>
- OpenClaw `/Users/zzp/zzp/oss-ref/openclaw`（`f77032845236b5f6093c81b12be9bc4bbf69c3da`）：每回合替换 `Current date` / `Time zone` 运行信息块，Telegram 信封另带绝对时间。本卡不采用每轮 runtime 快照，也不搬 Telegram 信封或多角色映射。源码：<https://github.com/openclaw/openclaw/blob/f77032845236b5f6093c81b12be9bc4bbf69c3da/src/agents/date-time.ts#L67-L78>

PalBot 选 Hermes 风格的裸前缀，格式改用明确的 UTC 偏移，避免 `%Z` 的 `CST` 歧义。

## 如何做（技术实现）

### A. 时间来源与持久化（最小、可重启恢复）

唯一持久化时间就是现有 JSONL 信封字段 `ts`。不要再写一份 sidecar、数据库或 item 内的第二份时间字段。

约定本地运行时字段名为 `recorded_at`（ISO 字符串，与信封 `ts` 同值）：

1. `append_items`：为每条待写项生成 `ts = datetime.now().astimezone().isoformat()`，写入 `{"type":"item","ts":ts,"item": <不含 recorded_at 的 item 副本>}`，然后把同一个 `ts` 写到内存里的原 item：`item["recorded_at"] = ts`。这样直播路径（Runtime `_append` / `_save`、插话 `on_item`、修复未配对调用）都会经这一个入口打上记录时间，不必在 Runtime 或插话队列另做一套时钟。
2. `load_history`：若信封有可解析的 `ts`，把它赋到返回 item 的 `recorded_at`；没有 `ts`、字段为空或无法解析，则不加该字段，也不得用 `now` 补造。旧格式（直接是 item、或信封无 `ts`）必须仍能读出正文。
3. 磁盘上的 `item` 正文不得出现前缀，也不得出现 `recorded_at`。`interrupted`、`input_source` 等原有本地字段仍按现状落在 `item` 里，本卡不要借机改信封结构。

含义只能标成「记录时间」。不要把信封 `ts` 说成平台发送时间或接收时间。本卡不扩大 Runtime 去捕获 Telegram `message.date` 或逐条入队时刻。

插话 / 多条排队输入：保持现有 `merge_queued_inputs` 语义，合并后再 `_append` / `on_item` 一次，只产生一条用户项、一个信封 `ts`。不要为合并前的各条输入伪造时间，不要重构插话队列。

### B. 前缀格式与注入位置

在 `wire.py` 增加纯函数（名称可微调，行为固定），把 `recorded_at` 格式化成：

```text
[2026-11-15 10:31 UTC+08:00]
```

规则：

- 分钟粒度：丢弃秒和微秒（`2026-11-15T10:31:59.123456+08:00` → 上面这一串）。
- 时区只写该时间戳自带的 UTC 偏移，写成 `UTC+08:00` / `UTC-04:00` / `UTC+00:00`；不要用 `%Z`，不要写 `CST`，不要新增加时区配置或时区服务依赖。机器本地 `astimezone()` 即可，不必写死 `Asia/Shanghai`。
- 无偏移的 naive 时间、无法解析的字符串：返回空，不加前缀。

把 `recorded_at` 加入 `LOCAL_KEYS`，与 `interrupted`、`input_source` 一样不得出现在最终 API 报文里。

只在 `to_wire()`（因而也被 `build_input()` 使用）对**副本**注入前缀，调用链保持现状：`agent_loop` 已经每次请求（含工具续轮）调用 `build_input(history, ...)`，不要另维护一份时间列表或与 history 并行的同步状态。

哪些项加前缀（必须同时满足）：

- `role == "user"`，或历史遗留的独立音频项 `type in ("input_audio", "audio")`（`to_wire` 会把它们变成 user 消息）；
- 存在可格式化的 `recorded_at`；
- `input_source` 不是 `"task_notification"`。

不要给 assistant、function_call、function_call_output、reasoning、reasoning_stale、以及包装成 `role=user` 的后台任务通知加前缀。不要只看 `role == "user"` 就一律加。审批 UI、内部 runtime 注入若将来也以 user 角色入历史，同样以 `input_source` 或其他已有来源字段排除；本卡不要发明新的来源框架。

注入方式（不改原对象、不改附件篮）：

- 字符串 `content`：变成 `"[2026-11-15 10:31 UTC+08:00] 原文"`（`]` 后一个空格再跟原文）。
- 列表 `content`：在注水后的新列表**最前面**插入一个独立 `{"type": "input_text", "text": "[2026-11-15 10:31 UTC+08:00]"}`，不要改原有文本块、图片块、音频块或包络顺序。
- 若该副本已经以同样的前缀字符串或同样的首块开头，不要再加一次。

`to_wire` / `build_input` 不得改写传入的 history item（包括 content 列表里的原块）。JSONL 与 agent 内存里的 content 保持用户原文。TUI、CLI、Telegram 的展示和历史刷新继续用原 item，不要把模型前缀画到界面上。主会话不按渠道区分。

工具续轮：继续对同一份带 `recorded_at` 的 history 做 `build_input`。历史用户前缀必须保持首次记录时间，不得改成续轮时的 now。新的 tool 结果不加时间。

### C. 固定系统说明

把下面这段**原样**追加到 `SYSTEM_PROMPT` 第一句之后（换行连接），作为不变的身份说明。只改这一处常量（`build_system_prompt` 会自然带上）。不要按日期改系统提示，不要每轮插入当前时间，不要把会话开始日说成今天。

```text
你是 PalBot，一个在本地运行的个人秘书。回答简洁，必要时使用工具。
用户消息前的时间戳仅用于理解先后、间隔和相对日期；与问题无关时不要主动提及，不要仅凭消息间隔推测用户状态。它表示该条消息的记录时间，并非持续更新的当前时钟；需要精确当前时间用现有终端工具查询。
```

### D. 测试

用离线 fixture（显式传入 `recorded_at`，或 `unittest.mock` 补丁 `datetime.now`）。不要引入新的时间测试依赖，不要访问网络，不要读 `.env`，不要打真实模型或 Telegram。

至少覆盖：

- 新回合：`append_items` 后内存项带 `recorded_at`，磁盘信封有相同 `ts`，磁盘 `item` 无前缀、无 `recorded_at`；`to_wire` / `build_input` 得到带前缀的副本。
- 工具续轮：两次 `build_input` 之间时钟被拨到后一天，历史用户前缀仍是原来的记录时间，不抖动；tool 结果仍无前缀。
- 重启恢复：只通过 `load_history` 读回的项能恢复原来的 `recorded_at` 和同样的前缀。
- 旧日志无 `ts`、或 `ts` 无法解析：能读出正文，不加前缀，不用 now 填上。
- 多模态：原 item 的 content 列表在 `to_wire` 前后对象不变、块内容不变；wire 副本多一个位于最前的时间 `input_text`。
- `input_source == "task_notification"` 的 user 项不加前缀；`recorded_at` 与 `input_source` 都不出现在 wire 报文里。
- 跨日两条用户消息：各自前缀保留自己的记录时间。
- 时区格式：带 `+08:00` 的时间格式化为 `[2026-11-15 10:31 UTC+08:00]`；也覆盖负偏移和整点分钟。
- `build_system_prompt` 含有上面那段固定说明，且不包含当天日期或当前时刻。
- 现有 `tests/test_session.py` 里对“加载结果等于写入项”的断言：允许两边都带上本地 `recorded_at`，但要另外断言磁盘 `item` 干净。修复未配对调用补出的 output 若被 `append_items` 打上 `recorded_at`，相应断言改为忽略该本地字段，不要为了让旧断言通过而把 `recorded_at` 写进磁盘 `item`。没有 `recorded_at` 的现有 `to_wire` / `build_input` 用例应保持原行为。

不要写“单元测试保证模型不会主动谈时间”这类断言。普通代码问答不主动提时间、问相对日期时会利用时间戳，只作为实现后的人工试聊建议，写在备注里。

## 要创建或修改的文件

- 修改 `src/palbot/session.py`：`append_items` / `load_history` 按 A 处理 `ts` 与 `recorded_at`；如需可在同文件提供解析信封时间的小函数。
- 修改 `src/palbot/wire.py`：`LOCAL_KEYS` 增加 `recorded_at`；纯函数格式化前缀；`to_wire` 按 B 注入到副本。
- 修改 `src/palbot/agent.py`：只改 `SYSTEM_PROMPT` 常量，按 C 追加固定说明。
- 修改 `tests/test_session.py`：按 D 调整相等性断言，并覆盖恢复 / 旧日志 / 磁盘干净。
- 修改或新增 wire / 请求组装测试（优先扩展 `tests/test_wire.py`，如需更集中可新建 `tests/test_recorded_time.py`）：覆盖 D 中的前缀、续轮不抖动、多模态原对象、内部通知、时区格式。
- 如因 `SYSTEM_PROMPT` 文本变化而必须改断言，可小幅更新 `tests/test_agent.py` / `tests/test_skills.py` / `tests/test_runtime.py` 中对系统提示前缀的检查，不得改逻辑。
- 不要改 `src/palbot/tools.py`、Telegram / TUI 展示、权限、061 实现，也不要改 060 工具 description 或 `tests/test_user_message.py` 里那条已知文案断言。

## 验收标准

在项目根目录执行，且不得访问真实模型、真实 Telegram，不得读取 `.env` 里的密钥：

```bash
uv run pytest tests/test_session.py tests/test_wire.py tests/test_wire_multimodal.py tests/test_multimodal_dual_basket.py tests/test_agent.py tests/test_runtime.py tests/test_skills.py -q
uv run ruff check src/palbot/session.py src/palbot/wire.py src/palbot/agent.py tests/test_session.py tests/test_wire.py
uv run python scripts/check_tasks.py
```

若新增了 `tests/test_recorded_time.py`，把它加入上面的 pytest 列表。至少满足 D 中的各条。现有不带 `recorded_at` 的 wire / 多模态测试保持绿色。不要为了让 060 的 description 断言通过而改工具文案；若 `tests/test_user_message.py` 仍因该已知问题失败，不作为本卡缺陷。

## 不要做的事

- 不要把前缀写入 JSONL `item` 正文或内存 content；不要用本轮 now 重写历史时间；不要给旧日志补造时间。
- 不要把信封 `ts` 称为接收时间或平台发送时间；不要为捕获 Telegram `message.date` 或入队时刻扩大 Runtime。
- 不要每轮改系统提示里的日期或时钟，不要另加 runtime / user / developer 当前时间快照，不要把会话开始日写成今天。
- 不要新增 date 工具、时区配置、地点感知、sidecar 数据库或元数据抽象层。
- 不要给 tool result、assistant、function_call 或 `task_notification` 加前缀。
- 不要重构插话队列，不要改双篮子对象，不要改 TUI / CLI / Telegram 的原文展示。
- 不要实现 061，不要回退或顺手修改 060 用户加过的工具 description。
- 不要读取 `.env`，不要打真实模型或 Telegram，不要提交或 push。

## 备注

- 决定见 [026](docs/decisions/026-用户消息记录时间前缀.md)。本卡不取代 024 / 025。
- 选用信封 `ts` 作为记录时间，是因为当前 `load_history` 会丢掉它，而 live 项又只在 `append_items` 时才有可靠时钟；把它在读写两端贴到 `recorded_at`（仅内存、且列入 `LOCAL_KEYS`）是最小可恢复方案。不能既声称历史正文完全不变，又凭空恢复从未写过的时间。
- 模型是否在普通问答里少谈时间，无法用单元测试保证。实现后建议人工试：纯代码问题不应主动扯时间；问“昨天说了什么 / 过了多久”时应能用前缀判断。
- 审查通过。补列 `tests/test_runtime.py`，其现有断言直接比较发往模型的正文和后台通知历史项，需要按本卡的记录时间规则更新；保留原有的双入口与重启检查。补列 `docs/research/single-window-persistence.md`，沉淀固定版本的 OSS 源码证据，供以后复用。
- 补列 `tests/test_multimodal_dual_basket.py`、`tests/test_tui.py` 和 `tests/test_telegram.py`，只同步这些文件中对带时间元数据的内存项或请求正文的旧断言。
- 全量自测后补列 `tests/test_cli.py`、`tests/test_jobs.py` 和 `tests/test_tui_approval.py`，对应 CLI 原文、后台通知与真人插话报文、取消审批后的内存项断言。

### 实现与自测（2026-11-15）

- `session.py` 写入信封 `ts` 后将同值贴到内存项，加载时从信封恢复。`test_session.py` 检查磁盘 `item` 保持原文和原本的本地字段，旧裸项、缺失或损坏的时间均可读，补出的工具结果只在内存带时间。
- `wire.py` 在请求副本注入时间。`test_wire.py` 固定两天的时钟，确认新回合、跨日两条消息和工具续轮分别使用原记录时间，且重启回放由 `test_session.py` 得到相同前缀。
- 多模态原列表和原块保持同一对象，时间块排在注水内容之前。旧独立音频转成带时间的用户文字消息。测试覆盖重复前缀、正负 UTC 偏移、整点和无偏移时间。
- 后台通知、工具结果、推理和助手消息不带前缀。请求没有 `recorded_at`、`input_source`。共享 Runtime 测试用假客户端验证 TUI 和 Telegram 共用的历史、插话及 TUI 刷新的原文。
- `agent.py` 只追加固定系统说明。测试核对说明原文及没有当天日期。未连真实模型或 Telegram。人工试聊可看普通代码问答是否主动提时间，以及跨日追问是否能使用记录时间。
- 卡片指定的 pytest 通过 105 项。全量 pytest 通过 613 项，唯一失败为 `tests/test_user_message.py:38` 的 060 已知工具文案差异。全量 Ruff、任务卡检查和 `git diff --check` 均通过。

### 审查备注（2026-11-16）

- 离线审查通过，无必须修复项。模型在普通问答中是否少主动谈时间，仍需人工观察，单元测试不能保证。
