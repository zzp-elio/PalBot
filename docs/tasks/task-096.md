---
id: task-096
title: get_task 现场进度纳入公开推理摘要
status: done
depends_on: [task-095]
created: 2026-11-26
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

用户 t1224 观察到：想看正在 run 的 Worker 最近进度时，`get_task` 的现场几乎只剩工具调用和结果，缺 Worker 说的话和推理摘要；同时肯定现有工具结果截断做得好。t1225 批准补上公开的推理摘要。

核对现状（不要再猜，基线以本卡开始时的实际 HEAD 为准，规划时为 `838081691d858820015a24ba3ed2146b5b52178b`）：

- 设计本就包含工人可见正文。`live_progress.recent_exchange` 已能记录：秘书指令（Inbox 领取时按 `message.kind` 写入）、Worker 已说出的正文（`worker_main.visible_text` → 监督器 `assistant`）、工具开始（`tool_start`）和工具结果（`tool_observed` → `tool_result`）。工具结果已先脱敏再截断，整段 `recent_exchange` JSON 仍受 `PREVIEW_BYTES`（4KiB）上限，默认最多 8 条、`include_recent=true` 最多 20 条。
- 缺的是推理摘要。`stream.py` / `agent_loop` 已有公开 `reasoning summary` 能力（完成项的 `summary` 文本经 `on_reasoning_summary` 回调）。Worker 路径调用 `agent_loop` 时没有把该回调接到进度：`worker_main` 只传了 `visible_text` / `visible_delta` 和工具起止。因此一轮里若 Worker 主要调工具、很少说话，秘书看到的就几乎只剩工具记录。
- [task-079](task-079.md) / [task-090](task-090.md) 排除的是**隐藏推理**和 **encrypted_content**，不是现在要加的公开摘要。公开会话视图 `history_path`（`session._public_history_line`）对 `type=reasoning` 整项忽略，且会丢掉 `encrypted_content` 字段；这一点必须保持。

本卡依据[决定043](../decisions/043-后台任务改名开工通知工人网页与近况一览.md)第 6 条。依赖 095 只为串行改动，功能上只接现有现场与流式摘要回调。不要重做 092–095 已定接口，也不要把公开摘要改进行只读会话视图。

## 参考的 OSS 实现

不重新扫全仓。公开摘要复用 PalBot 已有 `TurnAssembler.on_reasoning_summary`（见 `src/palbot/stream.py` 对 reasoning 完成项 `summary` 字段的拼接），不引入新的推理协议，也不对照 OSS 重写流解析。本卡是用户对 `get_task` 现场完整度的产品决定。

## 如何做（技术实现）

### 1. 只把公开推理摘要接入现场，不接线隐藏推理流

必须使用已有的 **`on_reasoning_summary`**（reasoning 项完成后，由其公开 `summary` 文本拼接而成的非空字符串）。

**禁止**把 `on_reasoning_delta` 写进 `recent_exchange`。当前 `stream.py` 会把 `response.reasoning_summary_text.delta` **和** `response.reasoning_text.delta` 都送进 `on_reasoning_delta`，后者是隐藏推理增量，不得进入现场或任何秘书可见进度。

Worker 侧在 `agent_loop` 接上摘要回调，经现有 RPC 交给监督器，再 `WorkerProgress.add_exchange`。建议 `source` 锁定为 `reasoning_summary`（不要复用 `assistant`，以免和已说出的正文混在一起）。空摘要不写新行。不要把原始 reasoning 项、`encrypted_content` 或隐藏推理正文拷进 exchange。

若 `agent_loop` 目前只在没有 `on_reasoning_delta` 时把 `on_reasoning_summary` 默认打成 CLI 的 `[思考]` 输出，本卡允许为工人路径增加明确的 `on_reasoning_summary` 参数（或同等显式接线），但不得改变秘书/CLI 既有展示，也不得让工人路径去 `print`。

### 2. 沿用现有截断、脱敏和 4KiB 上限

摘要文本与 `visible_text` / `tool_result` 一样：先按现有 `preview` 脱敏，再限制单条字节；整段 `recent_exchange` 仍按 `PREVIEW_BYTES`（4096）从最旧条目丢弃到上限以内。不要另起一套限额，不要取消工具结果的既有截断。`visible_text` 工人侧 1024 预览、监督器再次 preview 的既有做法可沿用或与之一致，但摘要不得比工具结果更宽松到把加密正文放进来。

保留现有条目：秘书指令、Worker 已说正文、`tool_start`、`tool_result`。不要为了给摘要腾位置删掉这些来源。

### 3. 公开会话视图继续拒绝隐藏推理和加密内容

`get_task` 给出的 `history_path` 只读公开视图维持 090：只呈现消息正文、工具调用及公开参数、工具结果与配对线索；忽略推理项、加密字段、半行和坏行。本卡**不要求**把推理摘要改进行该视图，以免把带 `encrypted_content` 的 reasoning 项整段带出去。测试必须固定：含 `encrypted_content` 或隐藏推理正文的会话文件，经秘书 `read_file` 公开视图后，不得出现密文或隐藏推理；现场进度里也不得出现它们。

### 4. 说明随本卡接口补齐

`get_task` 的工具说明应写明：`live_progress.recent_exchange` 在现有指令、工人正文、工具开始/结果之外，可包含公开的推理摘要（`source=reasoning_summary`）；仍不含隐藏推理或加密内容；条目与整段仍受脱敏和 4KiB 上限。秘书 system 可补一句：现场里的推理摘要只是公开摘要，详细进度仍看这些有界字段，不要把摘要当成完整隐推理或最终结论。不要把这段说明写进 Worker 上下文。

## 要创建或修改的文件

- `src/palbot/worker_main.py`：把公开摘要回调接到现有 RPC，不传隐藏增量。
- `src/palbot/worker_runtime.py`、`src/palbot/worker_progress.py`：监督器写入 `recent_exchange`，沿用 preview 与 4KiB 裁剪。
- `src/palbot/agent.py`：仅在需要时为工人路径显式暴露 `on_reasoning_summary`；不改流解析，不把 `on_reasoning_delta` 当作公开摘要。
- `src/palbot/tools.py`：`get_task` 说明补上现场可含公开摘要、仍排除隐藏推理/加密内容。
- 必要时补秘书 instructions 一句。
- 定向测试：复用现有假流/临时 Worker/监督器夹具（如 `tests/test_worker_progress.py`、`tests/test_session_readonly.py`、agent/stream 既有推理摘要用例）。必须覆盖：仅工具调用但有公开摘要时，`get_task`/`progress_view` 的 `recent_exchange` 含摘要且不含密文；`reasoning_text.delta` 不入现场；空摘要不占行；原有指令/正文/工具起止仍在；4KiB 与工具结果截断不倒退；`history_path` 公开视图仍无隐藏推理和 encrypted_content。不启真实实例，不打真实模型。
- 本卡实施记录与 STATE。079/090 历史正文不重写。

## 验收标准

| 场景 | 必须观察到 |
|---|---|
| 一轮主要是工具调用，同时模型返回非空公开 summary，几乎没有 assistant 正文 | `live_progress.recent_exchange`（或等价 progress_view）含 `source=reasoning_summary` 的公开摘要文本，同时保留 tool_start/tool_result；不是“只有工具记录” |
| 同一项同时带 summary 与 encrypted_content | 现场只有公开摘要，密文字面不出现在 live_progress 任何字段 |
| 仅有 reasoning_text.delta / 隐藏推理，没有公开 summary | 现场不出现这些增量正文；不新增空的推理行 |
| 空 summary | 不追加 exchange 行 |
| Worker 已说正文、秘书指令、工具开始/结果 | 仍按原 source 出现；工具结果截断/脱敏与本卡前一致 |
| 多条摘要使 recent_exchange JSON 超过 4KiB | 仍从最旧条丢弃到上限以内，不放开 PREVIEW_BYTES |
| include_recent 默认与 true | 仍为最多 8 / 20 条（在 4KiB 之内） |
| history_path 公开视图 | 合成含 reasoning/encrypted_content 的 JSONL，只读视图不输出密文、隐藏推理或 reasoning 整项；不修写历史文件 |
| get_task 说明与秘书说明 | 已写明可含公开摘要、不含隐藏推理/加密内容；工人请求无此说明 |
| 既有回归 | 可见正文、工具观察、作业尾部、公开会话只读窗口不倒退 |

## 不要做的事

不把隐藏推理或 encrypted_content 放入现场或 history_path 公开视图。不把 `on_reasoning_delta` 当作公开摘要来源。不要求把推理摘要改进行只读会话视图。不取消工具结果截断，不放开 4KiB 上限，不新写推理协议或搜索栈。不重做 092–095，不做删除，不恢复文档硬门禁，不扩 send 换目录、多 job 聚合或巡检。不启真实实例，不碰用户真实会话/账本。

保护全部既有 dirty/index/083/规划。只做本卡。

## 备注

- t1224/t1225 补进 t1222/t1223 同一批规划，不是另起一条产品线。
- 本轮写卡未实施代码、未启动执行者、未 commit/push。一次只本卡，完成交 Mika 独立审查。
- 实施记录须写明回调接线点、用了哪些假流事件，以及密文未泄漏的断言位置。

### 2026-11-26 实施记录

- `agent_loop` 显式接收公开摘要回调。Worker 只把完成 reasoning 项的非空白公开摘要经现有 RPC 交给监督器，以 `source=reasoning_summary` 入现场。两端沿用现有脱敏和预览，上限仍为单条 512 字节、默认最多 8 条或扩展 20 条，串行化总量不超过 4 KiB。秘书和 CLI 原有显示保留。公开会话视图及工具结果的原实现未改。
- `test_public_reasoning_reaches_get_task_without_hidden_deltas_or_ciphertext` 用真实临时 Worker 接假流。第一轮只有工具调用和公开摘要，同时注入 `response.reasoning_text.delta`、带 `encrypted_content` 的完成项、无摘要和空白摘要的完成项；第二轮增加可见正文。实际 `get_task` 查到恰好一条公开摘要，指令、正文及工具起止仍在，长工具结果仍截断，现场无合成凭证、隐藏增量或密文。确认密文确实在临时 Worker JSONL 内，秘书通过真实 `read_file` 得到的公开视图中没有摘要、隐藏增量和密文，文件字节未修写。
- `test_public_summary_shares_item_and_utf8_byte_limits` 核对 8/20 项上限和按字节从最旧项裁剪。实际秘书模型请求检查工具说明，Worker 请求没有秘书摘要说明。
- 096 定向 `sh scripts/test_background_workflow.sh tests/test_agent.py tests/test_stream.py tests/test_session_readonly.py tests/test_task_tool_guidance.py tests/test_worker_progress.py tests/test_v1_worker.py::test_public_reasoning_reaches_get_task_without_hidden_deltas_or_ciphertext` 为 62 通过、0 失败、0 跳过。

### 092–096 整批最终验证

```sh
sh scripts/test_background_workflow.sh \
  tests/test_agent.py tests/test_history_viewer.py tests/test_security.py \
  tests/test_session.py tests/test_session_readonly.py tests/test_skills.py \
  tests/test_stream.py tests/test_task_scheduler.py tests/test_task_tool_guidance.py \
  tests/test_tools.py tests/test_user_file.py tests/test_user_message.py \
  tests/test_v1_entrypoints.py tests/test_v1_inbox.py tests/test_v1_jobs.py \
  tests/test_v1_runtime.py tests/test_v1_store.py tests/test_v1_worker.py \
  tests/test_v1_workflow.py tests/test_web_fetch.py tests/test_web_search.py \
  tests/test_worker_progress.py tests/test_worker_sandbox.py tests/test_worker_tools.py
git diff --name-only -z -- src tests | xargs -0 uv run --offline --no-sync --no-env-file ruff check
uv run --offline --no-sync --no-env-file python -I scripts/check_tasks.py
git diff --check -- . ':!assert'
git diff --cached --check -- . ':!assert'
```

- 以最终工作区副本作相关回归，**521 通过、0 失败、0 跳过**，69.63 秒。假 Telegram 既有用例有三条 PTB 弃用警告。18 份改动源码及用例与受测副本逐字节相同。冻结的 v10 SQL 与基线逐字节相同。ruff、96 卡一致性与 diff 检查通过，未跟踪的五张卡与 043 也查了空白。
- 复用现有环境、隔离源码和公开资源、独立 HOME / SQLite / 历史、假模型与渠道，以及真实临时 Worker / Shell。094 的网页调用仅走网络替身。最终夹具 `palbot-workflow.5xXEBzDw/guard/pids` 登记 353 个 PID、98 个进程组，均无存活。此前各定向或诊断夹具合计见证 543 个 PID、81 个进程组，也均无存活。
- 未跑全库全量，未验证真实模型、真实网页服务、真实 Telegram、用户终端与长期在线。未触碰真实账本、配置、会话、`assert/` 或运行实例，未安装依赖或部署。核对基线 `838081691d858820015a24ba3ed2146b5b52178b`、暂存区与既有规划，保留工作区交 Mika 独立审查。未暂存、提交、推送或继续本批之外的卡。
