---
id: task-066
title: 工具调用日志增强：记录实际参数并如实记录成败
status: done
depends_on: [task-065]
created: 2026-11-17
---

开始前先读 AGENTS.md 和 STATE.md。

本卡在现有文本日志上做最小可诊断增强：每次工具调用记录可关联的开始、实际参数与终结；非 shell 业务失败不得再写成 `outcome=ok`；补齐 Telegram 入站附件、审批回调和文件投递失败的分类；后台任务完成或停止时记录单调时钟耗时。不引入 JSON / OTel / 监控平台，不改用户可见输出和历史协议，不重写 guide，不改已完成任务卡正文。

## 为什么做

现有日志已经有回合编号、部分 preview、shell 真实结果和部分异常，但还不能稳定用来排障。最典型的问题是：搜索额度用尽、网页读取超时、消息或文件未送达时，模型收到的是失败说明，日志却可能仍是 `tool.done outcome=ok`。同时，工具参数只记笼统 preview，复现问题往往缺少实际 query、url、command、path 和选项。用户需要像常见应用日志那样看到实际参数，但又不能把密钥、完整文件或对话正文写进日志。

## 参考的 OSS 实现

沿用已有调研 [task-044-logging.md](../research/task-044-logging.md) 与 [决定 015](../decisions/015-日志系统.md)、[决定 027](../decisions/027-工具调用日志增强.md)，不重新做全仓审查：

- Hermes（`/Users/zzp/zzp/oss-ref/hermes-agent`，调研记录中的 `1fcc57e6`）：标准库 logging、轮转文件、写盘前脱敏、每行带回合标签。本卡沿用该骨架，只扩展工具参数与结果语义。
- nanobot：预览先脱敏再截断，避免密钥被截成半截后匹配不到。本卡继续遵守这一顺序，并把截断标记写清楚。

不搬 Codex / OpenCode 的多文件或遥测方案。

## 如何做（技术实现）

### A. 调用生命周期与参数

1. 在 `run_tool` 收到调用后立即写 `tool.call`，带 `tool`、`call_id`、`args`。解析失败时也要记录经过脱敏截断的原始参数，并给出终结记录。这条事件只表示「已收到」，不表示已执行。
2. 校验通过且审批通过后、即将产生副作用时写 `tool.start`。校验失败、审批拒绝或取消时不写 `tool.start`。
3. 每次调用只有一条终结事件 `tool.done`。不要再并行写一条会互相矛盾的成功日志。未知异常把脱敏栈附在这条 `tool.done` 上（WARNING），不再另外写一条结果相反的事件。
4. `args` 使用 JSON 对象记录实际参数，而不是单个 preview。必须覆盖 query、url、command、path 以及 `max_results`、`background`、`offset`、`limit`、`as_document`、`job_id` 等选项。`write_file.content`、`edit_file.old_text` / `new_text`、投递工具的 `text` / `caption` 作为参数记录，并另附原始字符数；先脱敏再截断，不把完整文件写入日志。
5. 参数清理：嵌套字典里名称像 password / token / api_key / authorization 的字段整值隐藏；`http(s)` URL 去掉用户名密码，并对 token、access_token、api_key、password、auth、signature、secret 等查询参数脱敏；命令行中 `--password`、`token=` 这类常见写法脱敏；再套用已有环境值和 `sk-`、Bearer、Telegram `bot<token>` 模式。二进制用占位说明省略。单字段最多 500 字，整段 `args` 最多 2000 字，超出写作 `[已截断:N字]`（N 为脱敏后、截断前的长度）。Formatter 仍是最终防线。
6. 不记录工具返回正文、下载内容、二进制文件和用户/模型对话流。文档写明：不能承诺识别夹在普通正文里的任意秘密。

### B. 真实结果，不用中文启发式

1. 新增显式 `ToolResult`（或等价结构），由 `web_search`、`web_fetch`、`send_user_message`、`send_user_file`、`run_shell` 等会返回业务失败的处理器填写 `outcome` / `error_code` / `error_type`。`run_tool` 不得根据中文文案猜测成败。
2. `TavilyError` 带上稳定的 `error_code`：`auth`、`quota`、`forbidden`、`timeout`、`bad_request`、`unconfigured`、`unreachable`、`empty`、`extract_failed`、`unknown`。未知异常不要在搜索/读取处理器里吞掉，交给 `run_tool` 记脱敏栈，再返回现有的用户可见说明。
3. 校验失败用 `invalid`，审批拒绝用 `denied`，取消用 `cancelled`，未配置密钥用 `unconfigured`，投递未确认或超实用 `error` 加 `unconfirmed` / `timeout` 等短码。用户可见字符串保持现有措辞。
4. 把 `run_shell` 的终结日志收口到 `run_tool`，避免同一调用出现两条互相矛盾的 `tool.done`。shell 仍记录 `exit_code`、`sandboxed`、`denied`。
5. 不把日志状态塞进 `TurnView`，不大改工具框架。

### C. Telegram 与后台任务

1. 入站附件失败：结构化事件（如 `telegram.attachment_failed`），带 `error_type` / `error_code` 和脱敏栈；不记录消息正文或下载内容。
2. `approval.unavailable` 补上 `exc_info` 与 `error_type`。
3. 文件投递的业务失败（超时、Telegram 拒绝、未确认等）写 `file.delivery_failed` 或等价事件，并在对应 `tool.done` 中使用同一类 `error_code`。`FileDeliveryError` 带显式错误码。
4. Telegram 下载 URL 可能含 bot token：扩展最终 Formatter，使格式化后的异常栈仍能去掉 token 和 `://user:pass@` 凭证。不得把原始 token 写入日志。
5. 不扩大 typing 周期性警告。
6. `job.complete` / `job.stop` 增加 `elapsed_ms`，用 `ended_at - started_at` 的单调时钟差值，单位毫秒。

### D. 文档与测试

1. 本卡、决定 027 和 `docs/testing.md` 中与本卡相关的说明要写清字段、保密边界和手工排障方法。guide 按用户要求暂不重写；已 done 的任务卡正文不改。
2. 用隔离 HOME、清空密钥的 mock 测试证明：实际参数被记录且脱敏截断；异常栈不泄露密钥或 Telegram token；额度过期、认证失败、超时、未配置、空正文、投递未确认、投递超时不再写成 `outcome=ok`；取消、审批拒绝也有终结记录；jobs 记录耗时。不访问真实网络，不读真实 `.env` 或真实日志。

## 要创建或修改的文件

- 创建：`docs/decisions/027-工具调用日志增强.md`、`docs/tasks/task-066.md`
- 修改：`docs/decisions/015-日志系统.md`（仅在开头加取代说明）、`docs/decisions/README.md`、`STATE.md`、`docs/testing.md`
- 修改：`src/palbot/logs.py`、`src/palbot/agent.py`、`src/palbot/tools.py`、`src/palbot/tavily_search.py`、`src/palbot/jobs.py`、`src/palbot/runtime.py`、`src/palbot/telegram.py`
- 修改：`tests/test_logs.py`（必要时少量相关测试）

## 验收标准

1. 隔离 HOME 的 mock 调用中，`web_search` / `web_fetch` / `run_shell` / 文件工具的日志含同一 `call_id` 的 `tool.call` 与 `tool.done`，`args` 含实际 query、url、command 或 path 及选项，而不是只有长度或笼统 preview。
2. 参数里的已知环境值、`sk-`、Bearer、URL 用户名密码、敏感查询参数、命令行常见凭证、嵌套 token 字段都被替换；先脱敏再截断，截断点附近的密钥前缀不会落盘；超长参数有 `[已截断:N字]`。
3. `write_file` / `edit_file` 的文本参数可在截断后的 `args` 中看到，并有原始字符数；工具返回正文、用户消息和模型回复仍不入日志。
4. 搜索额度/认证/超时/未配置、读取空正文、消息或文件未确认、投递超时，对应 `tool.done` 的 `outcome` 不是 `ok`，并带短 `error_code`。未知异常有脱敏栈，且栈中没有密钥或 bot token。
5. 取消与审批拒绝都有可关联的终结记录，且没有 `tool.start`；执行路径在副作用前有 `tool.start`。同一 `call_id` 只有一条 `tool.done`。
6. Telegram 入站附件失败、审批回调失败、文件投递业务失败有结构化事件和错误分类；含 bot token 的下载 URL 出现在异常消息中时，落盘文件没有 token 原文。
7. `job.complete` / `job.stop` 含 `elapsed_ms`，其值与单调时钟差一致（允许毫秒取整）。
8. 默认级别仍是 INFO；日志仍是文本轮转文件，不引入 JSONL / OTel。用户可见的工具返回措辞与历史协议保持不变。
9. `uv run pytest tests/test_logs.py` 及相关用例、全量 pytest、Ruff、`scripts/check_tasks.py`、`git diff --check` 通过。不把失败测试写成已通过。

## 不要做的事

不要引入 JSONL、OTel、监控平台、`palbot logs` 命令或新的日志库。不要顺便增加 `output_tokens`、`finish_reason`、成功路径 `request_id`，也不要做调度任务、子 Agent、Map / Crawl / Research。不要重写 guide，不要改已完成任务卡正文。不要读取真实 `.env`、真实日志或运行中会话，不要启动 Bot、不要碰会话锁，不要发起真实或付费 API，不要 commit 或 push。不要靠中文错误字符串猜测成败。不要扩大 typing 日志。不要把日志状态塞进 TurnView。

## 备注

实现依据 [决定 027](../decisions/027-工具调用日志增强.md)。真机排障效果取决于用户之后在实际使用中观察日志；本卡以隔离 mock 验收。不能承诺识别任意正文中的秘密。

2026-11-17：实现已完成。隔离 HOME 的日志测试与相关用例通过；全量 pytest 720 项通过，另有 1 项既有 TUI 时序用例偶发失败、单独重跑通过，本次未改 TUI。未读取真实日志或 `.env`，未启动 Bot，未 commit。待独立只读审查。
