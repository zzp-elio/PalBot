> 用户于 2026-11-11 拍板的结论见 [task-044](../tasks/task-044.md) 和 [决定 015](../decisions/015-日志系统.md)；本文末尾「待拍板」各条已有答案。

# PalBot 日志系统：现状、reasoning_stale 与方案（供讨论）

> 2026-11-11（北京时间）只读调研。没有改仓库、没有写卡。PalBot 版本为 `4a7ea0c`。
> 参考代码版本（Mac oss-ref）：hermes `1fcc57e6`，codex `529d965`，opencode `893e8dc`，pi `d57c2d2`，nanobot `955b1ed`，letta-code `233c003`。
> 本文基于 `/workspace/palbot-log-research.md`（11-10）写成，第 5 节列出那份报告里过时的内容。
> 标注：【实测】为本次运行或统计得到；【源码】为读代码得到；【推断】为判断，没有验证。

---

## 1. PalBot 现状

**一句话：PalBot 只有会话历史 `~/.palbot/<会话>.jsonl`，没有任何日志。异常、重试、审批、耗时、token 和沙箱这些信息，要么只在屏幕上闪一下，要么直接丢掉。** `src/palbot` 里搜 `logging` 或 `getLogger`，0 处命中。

### 1.1 已经落盘的内容（会话 jsonl，只追加）

每行的格式都是 `{"type":"item","ts":…,"item":{…}}`，由 `session.py:33-46 append_items` 写入。`load_history` 读取时会跳过非 item 行（`session.py:62`）。

| item 类型 | 写入位置 |
|---|---|
| user 消息（可带 media_id） | `tui.py:1061`（新回合）、`tui.py:1249`（排队输入）、`agent.py:346`（step）、`cli.py:98` |
| reasoning、message、function_call（整轮成功后才写） | `agent.py:251-253` |
| 中断时收到一半的 message（带 `interrupted:true`） | `agent.py:97-101`，调用点在 `:218/:222/:225/:238` |
| function_call_output（真实结果） | `agent.py:288-293` |
| 中断时补写的 output（"用户中断…"） | `agent.py:104-119`、`:305` |
| 程序崩溃后补写的 output（"程序异常退出…"） | `session.py:62-66`，启动时写，**没有任何提示** |
| 插话（普通 user 消息，没有插话标记） | `agent.py:313-317` |
| `reasoning_stale` 标记 | `agent.py:180-184` |

会话里**没有**这些信息：用的哪个模型、response id、请求耗时、usage、进程什么时候启动和退出、模式和沙箱的切换、审批结果、错误。

### 1.2 只 print、只显示一下或直接丢掉的内容（代码位置）

| 事件 | 现在的处理 | 位置 |
|---|---|---|
| API 异常和异常栈 | TUI 弹一条提示，CLI 用 print，**异常栈不保存** | `tui.py:1132-1136`，`cli.py:278-293` |
| openai SDK 自动重试（默认 2 次） | SDK 用 `log.info("Retrying request…")` 记录，但 PalBot 没配 logging，**看不到** | `.venv/…/openai/_base_client.py:1272`，`_constants.py:8` |
| 请求的 `x-request-id` | 异常对象上有 `e.request_id`，**没有记下来** | `openai/_exceptions.py:103` |
| 流内失败（failed、incomplete、error code） | 只抛出去显示一下 | `agent.py:237-242`，`stream.py:238-258` |
| 流内出现 `invalid_encrypted_content` | 按普通失败处理，和其他失败分不开 | `stream.py:238`（task-031 的规定） |
| 审批结果（once、session、拒绝） | 不记录 | `tools.py:121-136 _ask_approval`，`tui.py:625` |
| 自动判定的 ALLOW、ASK、DENY | DENY 只以文字形式变成工具输出，ALLOW 和 ASK 不记录 | `tools.py:160-173`，`:331-341` |
| 工具耗时 | `call_start_time` 只在中断时用，正常执行**不记耗时** | `agent.py:277` |
| token 和缓存 | TUI 只在卡片和状态栏显示；CLI 用 print；output 和 reasoning tokens 根本没解析 | `stream.py:265-270`，`tui.py:1206`，`agent.py:248` |
| **Seatbelt 不可用时静默降级成不开沙箱** | 不提示、不记录 | `tools.py:385` |
| 沙箱拒绝（Operation not permitted） | 只混在命令输出里 | `tools.py:417-418` |
| 命令超时 | 只写进工具输出 | `tools.py:417-419` |
| 中断 | 只显示提示 | `tui.py:1130-1131`，`cli.py:294-301` |
| 达到 MAX_ROUNDS | 只显示 | `agent.py:320-322` |
| 模式和沙箱切换 | 只显示 | `tui.py:898-1000`，`cli.py:205-240` |
| 多模态组装失败后**静默降级成纯文本**，附件丢失 | `except Exception:` 直接吞掉 | `tui.py:1053`，`:1246` |
| 其他被吞掉的异常 | `except Exception: pass/return` | `tui.py:385, 768, 821, 850, 1155`，`media.py:225, 312, 407, 463`，`input.py` 多处，`turn_control.py:30` |
| 进程启动配置（模型、host、模式、沙箱、历史条数） | 都不记录 | `tui.py:1304-1328 main()` |

**S19 的三处 print（`agent.py`）：**
- `:202`：`[思考]`。只有不传 `on_reasoning_delta` 时才走到这里。TUI 和 CLI 都传了，现在实际走不到。
- `:248`：`[缓存]`。只有不传 `on_usage` 时才走到。**CLI 不传**（`cli.py:262-276`），所以这是 CLI 的界面输出。
- `:276`：`[工具]`。**没有条件，TUI 下也会执行**。Textual 运行时会接管 stdout（`textual/app.py:260 _PrintCapture`，`:2081 _print`），没开 devtools 时这些输出直接丢掉。【源码，没在运行中验证】

### 1.3 `.gitignore` 的问题仍然存在
`.gitignore:9` 是 `.palbot/          # 本地运行时数据（预留）`。【实测】`git check-ignore --no-index .palbot/x` 返回 1，说明没被忽略。如果日志放在仓库里的 `.palbot/` 下，就会被提交。

---

## 2. reasoning_stale

### 2.1 代码行为【源码】
1. 每次请求都带 `include=["reasoning.encrypted_content"]` 和 `store=False`（`agent.py:163-173`），所以推理密文要由客户端每次带回去。
2. `client.responses.create()` 抛出 `BadRequestError` 且 `code == "invalid_encrypted_content"` 时（`agent.py:177-180`），PalBot 会追加 `{"type":"reasoning_stale","reason":"invalid_encrypted_content"}`，写入内存和文件（`:182-184`，`wire.py:21-26`），再重新组装 input，**只重试 1 次**。第二次还失败就直接抛给界面。
3. `build_input` 会跳过所有标记本身，以及**最后一个标记之前的全部 reasoning**（`wire.py:288-307`）。标记之后新生成的 reasoning 照常回传，所以以后还可能再次失效。
4. 流里出现 `error(code=invalid_encrypted_content)` 时，不写标记、不重试，只报错（task-031）。
5. 重试本身**没有任何记录**：用户看不到，事后也查不到。标记只说明"这里作废过一次"，不包含模型、耗时、作废了几条、重试成没成功。

### 2.2 统计【实测】
- 扫描了 `~/.palbot/main.jsonl`（9 行）和 `task-031-test.jsonl`（19 行），也在 PalBot 仓库和 `/tmp` 下搜过 `*.jsonl`：**`reasoning_stale` 出现 0 次。** `permissions/` 目录没有碰。
- 原因：`main.jsonl` 创建于 11-05，但现在的内容只覆盖 **11-11 15:48:46 – 15:49:16（北京时间）**，说明 15:25 那次会话所在的历史已经被清空或覆盖。**频率和前后模式（换模型、中断后、重启后、间隔多久）都无法从现有数据统计出来。**
- 这本身就证明：**诊断信息不能只放在会话文件里**。会话会被用户清空，日志要和会话分开存。

### 2.3 意外的发现：这个中转站的推理密文格式【实测，只看了结构，没输出内容】
6 条 reasoning 的 `encrypted_content` 都是 `rsn_` 加一个 3 段式 JWS：
- 头部：`alg=ES256`、`typ=arch+jws`、`profile=arch-1`、**`iss=aws`**、`kid`（**每条都不同**）、内嵌 `certificate`、**`iss_meta.routing`**（4 个字符，6 条全部相同）。
- 载荷：`{protected:{branch_id, salt, content_nonce, recipients}, ciphertext}`。
- PalBot 自己的文档示例用的是 OpenAI 经典格式 `"gAAAAABn..."`（`docs/guide/02-turn-atomicity-wire.md:35`）。用户当前的配置：`PALBOT_MODEL=gpt-6-luna`，`base_url` **不是** `api.openai.com`。

这说明密文**绑定了签发方（iss）、路由（routing）、接收方（recipients），可能还绑定了会话分支（branch_id）**。同一个中转站背后只要换了上游、账号或区域，或者分支校验没通过，就无法解密。

### 2.4 成熟项目怎么处理【源码】
| 项目 | 做法 | 位置 |
|---|---|---|
| **Pi** | 只回传**同一个 provider、api、model** 产生的 thinking 和加密推理，换了模型就丢掉 | `pi/packages/ai/src/api/transform-messages.ts:120-138`；README `:1590` |
| **OpenCode** | 加密推理视为"模型范围内的生成证明"，只有产生它的模型能回传 | `opencode/packages/core/src/session/runner/to-llm-message.ts:175-177` |
| **Hermes** | ① 每条 reasoning 打上 `_issuer_kind`、`_issuer_model` 标签（`agent/codex_responses_adapter.py:1185-1187`），回传时跳过其他签发方或模型产生的条目（`:515-538`）；② 遇到 `invalid_encrypted_content` 先删掉"不能证明是本端点和本模型产生"的条目再重试，第二次还被拒就**本会话停止回传**（`agent/turn_recovery_codex.py:30-76`，`transports/codex.py:663`）；③ 错误识别覆盖了多种中转站包装后的写法，包括 "was not issued to this caller"、Azure 的 "conflicting authenticated continuation identities"（`agent/error_classifier.py:1236-1247`）；④ 每次恢复都写 `logger.warning` | 同左 |
| **letta-code** | 把它归为不可重试的错误，提示原因是"切换了认证范围（ChatGPT OAuth 和 API Key 之间）导致组织不匹配" | `src/agent/turn-recovery-policy.ts:78`，`src/cli/helpers/error-formatter.ts:626-660` |
| **Codex** | 没找到专门的恢复逻辑（`rg invalid_encrypted` 0 处命中）。只在非 OpenAI 端点清掉**非 reasoning** 条目上的密文，reasoning 照样回传 | `codex-rs/core/src/client.rs:1096-1106` |
| **PalBot 自己的决定 001** | 早就推测原因是"中转站把请求转到不同的上游账号" | `docs/decisions/001-使用OpenAI-Responses-API.md:35` |

### 2.5 最可能的原因（按可能性排序，都**没有验证**）
1. **中转站在多个上游之间切换（账号、区域或部署）**。可能性最高。
   - 支持的证据：base_url 是中转站；密文带有 `iss`、`routing`、`recipients`；决定 001 和 letta 都描述过同一类现象；Hermes 专门处理了"不是签发给本调用方"这类错误。PalBot 固定使用 `prompt_cache_key`，中转站常用它做粘性路由，空闲一段时间后粘性失效、换到另一个上游，就会报这个错，这也能解释为什么"经常"出现。【推断】
   - 反对的信号：6 条成功样本的 `routing` 和 `iss` 都一样，没有直接看到切换。不过失败的那几条已经找不到了。
2. **换过模型**。PalBot 不像 Pi、OpenCode、Hermes 那样按模型过滤，旧推理会原样发给新模型。会话里不记录模型，所以**没法确认用户有没有在会话中途改过 `PALBOT_MODEL`**。
3. **分支校验（branch_id）不通过**：中断后半截内容、崩溃后补写、插话插入这些情况，让回传的上下文和签发时的分支对不上。这条纯属推测，只有 `branch_id` 这个字段名可以作为线索，可能性低，但值得在日志里留出区分的字段。

**要确定原因，日志必须在 stale 发生时记下这些：** 模型、base_url 的 host、这次回传了几条 reasoning、它们分别是多久前生成的、离上一次成功请求隔了多久、期间有没有重启、中断或崩溃补写、第二次重试成功还是失败、`request_id`、报错原文（截断并脱敏）。可选，只在 DEBUG 下记：被拒那批 reasoning 的 `routing` 和 `iss` 的哈希，跟新生成那批对比。这一条依赖中转站的私有格式，要用户拍板。

---

## 3. 成熟项目的日志做法（各一句加证据）

| 项目 | 存在哪 | 格式和分级 | 轮转和保留 | 和会话的关系 | 脱敏 | 怎么查看 |
|---|---|---|---|---|---|---|
| **Hermes**（Python） | `~/.hermes/logs/agent.log`，另有 `errors.log`（WARNING 及以上）和按组件分开的文件（`hermes_logging.py:3, 397-398`） | 标准库 logging 文本格式：`"%(asctime)s %(levelname)s%(session_tag)s %(name)s: %(message)s"`（`:107`），默认 INFO；`-v` 时额外输出 DEBUG 到 stderr（`:432-442`） | `RotatingFileHandler`，5MB×3，errors 为 2MB×2（`:351-398`） | **分开**存（会话在 SessionDB）；每行带 `[session_id]`，通过 record factory 注入（`:253-287`） | `RedactingFormatter` 在写盘前统一脱敏（`agent/redact.py:1451`），默认开启（`:104`）；吵闹的第三方库压到 WARNING（`hermes_logging.py:240`） | `hermes logs [-f] [--level] [--session]`（`hermes_cli/console_engine.py:571`）。代价：日志相关代码 1047 行，脱敏 1455 行 |
| **OpenCode**（TS） | 所有进程共用 `~/.local/share/opencode/log/opencode.log`（`logging.ts:60`） | 每行 `key=value`，带 `run=<进程id>`（`:16`）；`OPENCODE_LOG_LEVEL`，默认 INFO（`:165`）；`OPENCODE_PRINT_LOGS=1` 时同时写 stderr（`:160`） | 不轮转，超过 50MB 原地裁剪到 25MB（`:7-10, 90-91`） | **分开**，日志行带 sessionID | 没有通用脱敏，文档要求分享前自己删掉 key 和 prompt（troubleshooting.mdx） | `tail -f`、`grep 'run=…'`（`troubleshooting.mdx:92-111`），总共 179 行 |
| **Codex**（Rust） | 默认写 SQLite `logs_2.sqlite`（`state/src/sqlite.rs:49`）和内存 4MiB 反馈缓冲（`feedback/src/lib.rs:61`）；文本文件只在配置 `log_dir` 后才写（`tui/src/startup_orchestration.rs:896-919`） | tracing，`RUST_LOG`，默认各模块 info | SQLite 按分区限 10MB 或 1000 行（`state/src/runtime.rs:97-98`）；文本文件权限 0600（`:908`）；旧的不限大小的日志在启动时删掉（`tui/src/lib.rs:427-428`，教训） | **分开**（会话在 `~/.codex/sessions/…jsonl` rollout），日志行带 thread_id | OTEL 默认把 prompt 记成 `[REDACTED]` | `tail -F log_dir/codex-tui.log`，或作为反馈上传 |
| **Pi**（TS） | 没有通用 logger；`/debug` 覆盖写 `~/.pi/agent/pi-debug.log`（`coding-agent/src/config.ts:679`），渲染崩溃时写 `pi-tui-crash.log`（`tui/src/tui-main-screen.ts:524`） | 没有分级 | 每次覆盖写，不需要轮转 | 快照时会把当前会话消息**全量**导出 | 不脱敏 | 手动执行 `/debug`（`interactive-mode.ts:3190`） |
| nanobot（Python，参考） | 默认关闭，`--verbose` 时写 stderr；后台模式把 stdout 重定向到 `logs/gateway.log` | loguru，格式里带 `turn= session=` | 不轮转 | 分开 | 有 `log_content` 开关，关掉后显示 `[content hidden]`（`nanobot/agent/turn_hooks.py:38-48`） | `--verbose` |

**共同点：** 日志和会话**分开存**；默认 INFO；文件**必须有大小上限**；只记元数据，不记正文；每行带关联 ID；入口只配置一次，业务代码只调用 `getLogger(__name__)`。

**openai SDK 和 PalBot 直接相关的一点：** SDK 用标准库 logging 记录重试（INFO）和 request_id（DEBUG），`OPENAI_LOG=debug` 时会输出完整请求（含 prompt）。所以用标准库 logging 就能**零成本**收到"SDK 自己重试了几次"。但 openai 这个 logger **不能设成 DEBUG**，否则正文会写进日志。

---

## 4. 给 PalBot 的方案

### 方案 A：标准库 logging，写一个轮转文本文件（照搬 Hermes 骨架，裁剪到最小）
- **做法：** 新建一个模块 `palbot/logs.py`（名字待定），大约 80–100 行，里面一个幂等的 `setup_logging(home)`，由 `tui.main()` 和 `cli.main()` 一开始调用。
  - 文件：`~/.palbot/logs/palbot.log`，`RotatingFileHandler`，5MB×3，权限 0600【Hermes `:351-398` + Codex `0o600`】。
  - 级别：`PALBOT_LOG_LEVEL`，默认 INFO【OpenCode `:165`】。不写 stderr，因为 TUI 占着屏幕。
  - 格式：`时间 级别 [turn=xxxxxxxx] 模块: 消息`。消息部分用 OpenCode 的 `event=… key=value` 写法，方便 grep【Hermes `:107` + OpenCode `:16`】。
  - turn id 用 `contextvars` 加一个 Filter 注入【Hermes `:253-287` 的思路，nanobot `contextualize`】，在 worker 线程**内部**设置。
  - 脱敏 formatter：把 `.env` 里所有非空值按原文替换（复用 `tools.redact_shell_output` 的思路，短值下限和 042 第 2 项一起定），再加 `sk-…`、`Bearer …` 两条正则【简化版 Hermes `redact.py:1451`】。
  - `httpx`、`httpcore` 压到 WARNING；`openai` 保持 INFO，用来捕获 SDK 重试【Hermes `:240`，PalBot 自己定】。
  - 兜底：`sys.excepthook` 和 `threading.excepthook`，再在 `tui.py:1134`、`cli.py:285` 加 `logger.exception`。
- **第一版记录的事件**（全是元数据，大约 15 个调用点）：

| 级别 | 事件 | 字段 |
|---|---|---|
| INFO | `app.start` / `app.exit` | ui、model、base_url host、workspace、mode、sandbox 开关和 seatbelt 是否可用、会话路径、历史条数、启动时修复了几条未配对调用 |
| INFO | `turn.start` / `turn.end` | turn id、轮数、耗时、结果（completed/interrupted/stream_failed/error/max_rounds）、cached/input/output tokens |
| INFO | `tool.done` | 名字、耗时、ok/error、输出字符数、是否在沙箱里、exit_code、是否超时（参数只在 DEBUG 下记，截 200 字并脱敏）【Hermes `tool_executor.py:1102/1384`，nanobot `[:200]`】 |
| INFO | `perm.decision` | 工具、判定（allow/ask/deny）、来源（floor/mode/会话记忆）、用户的选择（once/session/reject）、模式 |
| INFO | `mode.change` / `sandbox.change` | 改之前、改之后 |
| WARNING | `reasoning.stale` | 第 2.5 节列出的那些字段，以及重试结果 |
| WARNING | `api.error` / `stream.failed` | 异常类型、status、code、request_id、message（截断并脱敏） |
| WARNING | `sandbox.unavailable` | 开了沙箱但 Seatbelt 不可用，降级成不开沙箱运行 |
| WARNING | `input.attachment_dropped` | 多模态组装失败降级成文本（`tui.py:1053/1246`），以及插话时附件丢失（S14） |
| INFO | `turn.interrupt` | 中断发生在哪个阶段（流式/工具）、已运行时长 |
| ERROR | 未捕获异常 | 完整异常栈 |
| DEBUG | 被吞掉的 `except Exception` | 加 `logger.debug(..., exc_info=True)`，平时不写 |

- **不记录：** API key 和 `.env` 的值、用户和模型的正文、流式 delta、`encrypted_content`、工具 stdout 全文、图片和音频。
- **改动量：** 新模块大约 100 行；`agent.py`、`tools.py`、`tui.py`、`cli.py`、`session.py` 各加几行，合计约 40 行；测试 6–8 个（用临时 home 和假 `.env`）。另外修一行 `.gitignore`。
- **优点：** 零依赖；openai 和 httpx 的日志自动收进来；异常栈有 `exc_info` 现成可用；Python 项目都这么做，照搬直接；`tail -f`、`grep` 就能看。
- **缺点：** 想按字段统计（比如"本周 stale 几次、都在空闲多久之后"）得用 grep 或简单脚本；logging 的 logger 注册表是**进程级全局的**，和 AGENTS 里"无模块级可变全局状态"字面上有冲突（Hermes 和 nanobot 也都一样）。

### 方案 B：A 的基础上再加 JSONL 格式（结构化事件日志）
- **做法：** handler 和轮转跟 A 一样，只把 formatter 换成每行一个 JSON：`{"ts","level","turn","event",…字段}`。思路来自 Codex 的 log_db 和 nanobot 的 `bind` 字段。标准库就能写，约 20 行的 `JsonFormatter`，不用加依赖。
- **改动量：** 比 A 多约 20–30 行，测试多 2 个。
- **优点：** 事后统计方便，用 `jq` 或几行 Python 就能算出 stale 频率、间隔、和模型的关系，正好用来查 reasoning_stale 这类"偶发但频繁"的问题。
- **缺点：** 人直接读不如文本顺手（`tail -f` 看到的是 JSON）；第三方库日志和异常栈要塞进 JSON 字段，可读性差一些；成熟项目里只有 Codex（SQLite）是结构化的，Python 系的 Hermes 和 nanobot 都用文本。

### 方案 C（不推荐，列出来对比）：事件直接写进会话 jsonl
- **做法：** 往会话里追加 `{"type":"event",…}` 行，`load_history` 本来就会跳过这类行（`session.py:62`）。
- **优点：** 不用建新文件，事件就挨着上下文。
- **缺点：** 所有参考项目都是**分开存**的；**会话会被清空，这次就是实证**（`main.jsonl` 里 15:25 的记录已经没了）；会话文件给模型和回放用，混进日志后耦合变高；进程级的事件（启动、崩溃）不属于任何一个会话。

### 推荐：**方案 A，消息部分统一用 `event=… key=value` 的写法**
理由：
1. 照搬 Hermes 的 Python 骨架，只取 4 个部件（轮转文件、脱敏 formatter、turn 标签、压低第三方库日志），其余都不抄；
2. key=value 照搬 OpenCode，既方便人看，也能 grep 出各个字段，覆盖了 B 的大部分好处；
3. 零依赖，SDK 重试的日志直接就有；
4. 以后真要按字段统计，只需要把 formatter 换成 B 的 JSON 版，**调用点不用改**，所以现在不用提前做 B。

关于全局状态：logger 只在入口配置一次，业务模块用 `getLogger(__name__)` 拿到的是只读引用，turn id 用 `ContextVar` 存（按线程或上下文隔离，不是共享的可变变量）。建议在新决定里写明这是标准库日志的惯例，作为 AGENTS 规则的例外。是否接受由用户拍板。

**和其他 042 条目的关系：** S19 的三处 print 建议顺手改掉：`:276` 改成 `logger.info`，界面要的话走回调；`:202` 和 `:248` 只服务 CLI，保持不变，或者让 CLI 也改用回调。`.gitignore`（第 7 项）建议一起修掉。

---

## 5. 需要用户拍板（5 个）
1. **格式：** 方案 A（文本，key=value）还是 B（JSONL）？我推荐 A。
2. **默认记多少：** 默认 INFO 只记元数据（名字、耗时、结果），工具参数只在 `PALBOT_LOG_LEVEL=DEBUG` 时才记，并且截 200 字、脱敏。可以吗？保留大小定 5MB×3（最多约 20MB）可以吗？
3. **reasoning_stale 这次做到哪一步：** (a) 只记日志，先观察一周再说；(b) 同时照搬 Pi、OpenCode、Hermes，给每条 reasoning 打上模型标签，换了模型就不回传（大约 10 行）。我推荐先做 (a)，有数据再决定 (b)。另外，DEBUG 下是否记录中转站密文头里的 `routing` 和 `iss` 哈希，用来判断是不是换了上游？
4. **全局 logging 例外：** 能不能接受标准库 logging 的全局注册表，作为 AGENTS"无模块级可变全局状态"规则的例外，并写进新决定？
5. **范围：** S19 的 print（`agent.py:276`）和 `.gitignore` 第 9 行，要不要放进同一张日志卡一起做？

---

## 6. 与 11-10 那份报告相比，过时了什么
- 行号：`agent.py:116/138/163` 改成 `:202/:248/:276`；`tui.py:1059-1062` 改成 `:1132-1136`；`.gitignore` 第 6 行改成第 9 行；`src/palbot` 从 14 个文件约 4128 行变成 15 个 `.py` 共 4718 行。
- 新增了这些需要记录的事件：权限判定和审批（036–040）、沙箱和 Seatbelt 降级（034、039）、流内失败分类（031）。
- 新发现：中转站的密文是 `rsn_`+JWS 格式（`iss=aws`，带 routing）；openai SDK 自己的重试和 request_id 可以直接收进日志；Hermes 新增了 issuer/model 标签和分级恢复。

## 7. 没有验证的内容
- `reasoning_stale` 的真实频率和前后模式：数据已经被清空，**无法统计**。
- 三个原因的排序是推断，iss、routing、branch_id 这些字段的含义也是推断。中转站的具体实现不知道。
- Textual 会丢弃 `agent.py:276` 的 print，这是读源码得出的，没有在运行中验证。
- 改动行数是估算。
