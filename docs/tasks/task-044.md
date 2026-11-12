---
id: task-044
title: 日志系统第一版（标准库 logging 轮转文本文件，记录关键运行事件）
status: done
depends_on: [task-043]
created: 2026-11-11
---

开始前先读 AGENTS.md 和 STATE.md。

> 来源：[task-042](task-042.md) 第 1、6（只含 `agent.py:276`）、7 条。用户于 2026-11-11 逐条拍板。
> 设计依据：[决定 015](../decisions/015-日志系统.md)；调研和事件清单：[research/task-044-logging.md](../research/task-044-logging.md)（第 4 节方案 A）。
> 2026-11-11 Codex 只读审阅了本卡，提出 5 条补充，Mika 核对代码后全部采纳，已写进下文。
> 用户要的是**通用日志基础设施**，`reasoning_stale` 只是其中一种事件，不要围绕它设计。

## 为什么做

PalBot 现在没有日志。SDK 自动重试、API 错误、审批结果、工具耗时、沙箱降级、附件降级、十几处 `except Exception: pass` 吞掉的异常，事后都查不到。`main.jsonl` 会被清理（2026-11-11 统计 `reasoning_stale` 得到 0 条，就是因为早先那段会话已被清掉），所以日志必须和会话分开存。

## 参考的 OSS 实现

沿用 [日志调研](../research/task-044-logging.md#3-成熟项目的日志做法各一句加证据) 的固定版本证据：Hermes 的轮转与统一脱敏、OpenCode 的文本字段、Nanobot 的短预览。采纳范围以决定 015 与本卡为准。

## 如何做（技术实现）

1. **新模块**（名字自定，如 `src/palbot/logs.py`，约 100 行）：幂等的 `setup_logging(...)`。`tui.main()`（`tui.py:1304`）和 `cli.main()`（`cli.py:64`）各自在 `load_environment()` **之后**调用，这样 `.env` 里的 `PALBOT_LOG_LEVEL` 和脱敏数据都已可用。
   - 文件 `~/.palbot/logs/palbot.log`，`RotatingFileHandler` 5MB×3。活动文件和备份都要 0600（标准库轮转会重开活动文件，只在启动时设权限不够）。不写 stderr（TUI 占着屏幕）。
   - 格式：`时间 级别 turn=xxxx 模块: event=名字 key=value…`，文本，不做 JSONL。turn id 用 `contextvars` + Filter 注入，在 worker 线程内部设置；回合外的事件（`app.start`、`app.exit`）记 `turn=-`。同一回合多个工具用现有 `call_id` 关联。
   - 级别读 `PALBOT_LOG_LEVEL`，默认 INFO。`openai` logger 固定 INFO（不随 DEBUG 打开，否则写进完整请求），`httpx`、`httpcore` 压到 WARNING。
   - 写盘前脱敏的 Formatter：替换 `.env` 里的非空值（复用 `tools.redact_shell_output` 的思路，最小长度沿用它现在的规则，不在本卡改），再加 `sk-…`、`Bearer …` 两条正则。异常栈（`exc_info`）也走这一个出口。
   - 兜底：`sys.excepthook`、`threading.excepthook` 记 CRITICAL/ERROR 带栈；`tui.py` 和 `cli.py` 里显示错误提示的 `except` 补 `logger.exception`（行号自己核对）。
2. **事件**：按 research 第 4 节表格接入，约 15 个调用点，只记元数据。与表格的不同之处以本卡为准：
   - **工具参数**：INFO 下只记排障预览（路径、命令、pattern 等），**不记正文类参数**：`write_file.content`、`edit_file.old_text`、`edit_file.new_text`（只记字符数）。预览**先脱敏再截断**到 200 字，避免密钥被截成半截后匹配不到。
   - **工具结果在拿得到真实状态的地方记**，不要只在 Agent 循环看返回值（`run_tool` 会把异常转成字符串，`run_shell` 用字符串返回审批拒绝、超时、非零退出码，只看返回值会把失败记成成功）：
     - `run_tool`（`agent.py:63` 起）的异常分支记 WARNING `tool.error`，带 `exc_info`。
     - `run_shell`（`tools.py:364` 起）在原分支记退出码、是否超时、是否被拒、实际是否启用了沙箱。
   - `perm.decision`：先记判定、用户选择、模式。规则来源目前 evaluator 不返回，**本卡不记**，也不为它改返回值。
   - `reasoning.stale`（WARNING），在 `agent.py:174` 起的重试分支记：模型、base_url host、回传的 reasoning 条数、离上次成功请求的间隔、期间有无中断、`request_id`（取**首次被拒**那个异常，没有就留空）、重试结果。
     - 重试结果以重试流收到 `response.completed` 为准，取值 `completed` / `failed` / `interrupted`。`responses.create()` 返回流之后读取仍可能失败或被中断，不能拿到流就算成功。
     - 「上次成功时间」和「中断标记」只限当前进程；重启后没有数据就记 `unknown`。
     - 流**内部**第一次报同名错误时，仍按现有路径记 `stream.failed`，不改成 stale。
     - **不**记 `routing`/`iss`，**不**做「换模型后不回传旧 reasoning」。
   - `turn.end` 的 token：首版只记已提取的 input/cached（`stream.py:260`）；`output_tokens` 目前没提取，本卡不加。
   - 启动修复数：在 `load_history()`（`session.py:49` 附近）里直接记一行，不改它的返回值。
   - 被吞掉的 `except Exception`：补 `logger.debug(..., exc_info=True)`，不改原有控制流。
   - 模型拒答（refusal）首版不单独记：现在拒答也随 `response.completed` 正常结束，所以日志里的 `completed` 只代表流完成。以后排障需要时再加一个布尔字段。
3. **不记**：API key 和 `.env` 值、用户与模型正文、流式 delta、`encrypted_content`、工具 stdout 全文、图片和音频。
4. **`agent.py:276`**：`print(f"  [工具] …")` 改成写日志（`:202`、`:248` 的 CLI 输出本卡不动）。确认 CLI 模式下仍能看到工具调用提示（改走现有回调或在 cli 侧打印，选改动最小的）。
5. **`.gitignore:9`**：把行尾注释挪到上一行，让 `.palbot/` 规则生效。
6. **文档**：guide 里加三行——日志在哪、怎么开 DEBUG、用 `tail -F ~/.palbot/logs/palbot.log` 查看（`-F` 在轮转后还能跟上新文件）；`docs/testing.md` 更新测试数。

## 要创建或修改的文件

- `logs.py`、`agent.py`、`tools.py`、`tui.py`、`cli.py`、`session.py`。
- `input.py`、`media.py`、`turn_control.py` 的既有异常兜底补 DEBUG 诊断。
- `tests/test_logs.py`、`.gitignore`、`docs/guide/05-security-and-permissions.md`、`docs/testing.md` 和 STATE。

## 验收标准

1. 用临时 HOME 和假 `.env` 跑一轮：`palbot.log` 生成，含 `app.start`（`turn=-`）、`turn.start`、`tool.done`、`turn.end`，回合内事件带真实 turn id。
2. 脱敏：假 `.env` 值、`sk-xxxxxxxxxxxx`、`Bearer abc` 出现在工具参数、异常消息、异常栈里时，**直接读落盘文件**检查都被替换。另把一个假密钥放在命令预览第 200 字附近，确认截断后落盘文件里也没有它的任何前半截。
3. 正文不入日志：把一段特征文本放进 `write_file.content` 和 `edit_file.new_text`，确认落盘文件里没有；同时有这两个工具的 `tool.done` 行（只带路径和字符数）。
4. 预览超过 200 字时被截断。
5. 工具失败记成失败：`run_tool` 抛异常时有 WARNING `tool.error` 和栈；`run_shell` 的非零退出码、超时、审批拒绝各自记成对应结果，不是成功；记录里有实际是否启用沙箱。
6. `reasoning.stale`：模拟首次 `invalid_encrypted_content`，分别覆盖「重试流收到 `response.completed`」（`completed`）和「重试已拿到流但读取中失败」（`failed`），字段齐全，`request_id` 来自首次异常（缺失时为空）。流内首次报同名错误仍记 `stream.failed`。
7. 默认级别下没有 DEBUG 行；`PALBOT_LOG_LEVEL=DEBUG`（写在 `.env` 里）时有；两种情况下 `openai` logger 都不输出 DEBUG。
8. 轮转：把上限调小，确认生成 `palbot.log.1`，备份最多 3 个，**活动文件和所有备份都是 0600**。
9. `setup_logging` 调两次不重复加 handler。
10. TUI 运行时屏幕上不再出现 `[工具]` 的 print 输出；CLI 模式仍能看到工具调用提示。
11. `git check-ignore .palbot/x` 能命中。
12. pytest、ruff、check_tasks 全部通过；日志里不出现任何对话正文（测试里放一段用户消息和模型回复的特征文本，断言不在落盘文件中）。

## 不要做的事

`palbot logs` 命令、errors.log 拆分、JSONL、SQLite、OTEL、`/debug` 快照、loguru、`tools.py` 全局状态（S16）、多 SDK 抽象。

## 备注
- 执行口径：复用现有假客户端和会话数据。input、media、turn_control 仅因本卡要求记录吞掉的异常而列入范围。上游异常记录类型、状态码与栈位置，避免任意上游异常文本回显请求正文。
- API、流错误和回合异常在共享 Agent 循环中记录栈，TUI 和 CLI 的既有提示继续显示，避免同一异常重复写两条栈。启动修复数由 `load_history()` 单独记录。
- 模型、模式、工作区与会话路径是明确要求的诊断字段，只在各自字段保留对应的普通配置值。相同值出现在工具预览、异常或第三方消息中仍被隐藏，与其他秘密重合时也隐藏。

### 逐项验收

1. 临时 HOME、假 `.env` 和假客户端启动实际 TUI worker。落盘包含 `app.start`、`turn.start`、工具和审批事件、`turn.end` 及 `app.exit`。启动和退出用 `turn=-`，本轮事件共用 ID。
2. 直接检查落盘文件。假环境值、`sk-` 与 Bearer 凭证在预览和异常栈中被隐藏。跨越第 200 字的密钥前缀也未写出。
3. `write_file` 和 `edit_file` 成功记录路径及字符数，输入正文未写入日志。
4. 已脱敏的长预览被截断为 200 字。
5. 工具异常有 WARNING 和栈。Shell 的退出码 1、超时、审批拒绝分开记录。离线真 Seatbelt 验证 `sandboxed=True`，不可用分支记录降级与 `sandboxed=False`。
6. `reasoning.stale` 分别验证重试流完成、读取失败和中断，首次请求 ID 与缺失 ID 均覆盖。流内首次同名错误单独记录为 `stream.failed`。输入密文和上游错误中回显的正文未入日志。
7. 默认 INFO 与假 `.env` 的 DEBUG 均验证。OpenAI DEBUG 始终排除，SDK 的 INFO 可写入文件，SDK 预先配置的 stderr handler 已移除。
8. 缩小阈值触发真实轮转。活动文件与三个备份均为 `0600`，旧记录已淘汰。
9. 连续初始化两次，handler 列表一致。
10. TUI worker 无 `[工具]` 的 print，CLI 假客户端回合仍显示工具调用提示。主线程和工作线程的未捕获异常 hook 也通过落盘验证。
11. `git check-ignore .palbot/x` 返回 `.palbot/x`。
12. 全量 pytest **346 项通过**，Ruff、`check_tasks` 和 `git diff --check` 均通过。落盘断言未出现假对话正文或工具 stdout。

- 复审 M1（2026-11-12）：未捕获的主线程和工作线程异常先记录脱敏栈，再调用各自的 Python 默认异常钩子，恢复终端崩溃提示。常规日志仍不写 stderr。两条回归分别验证落盘事件和终端只显示一次原始 traceback，修复前均因 stderr 为空失败。修复后全量 pytest 347 项通过，Ruff 和 `check_tasks` 均通过。
