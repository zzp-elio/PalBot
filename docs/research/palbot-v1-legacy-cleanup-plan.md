# V1 旧秘书退役 · 调用审查与验收

基线 [652814a](https://github.com/zzp-elio/PalBot/commit/652814a18fa0aa4076e0828a9d6f49029fcf4f0e) · [决定 050](../decisions/050-V1旧秘书路径保守退役.md) · [初始预审](palbot-v1-legacy-cleanup-review.md)

## 独立复核

从 Git 主线建立独立 worktree。搜索全部 `src/palbot`、`tests`、`scripts` 中的定义、调用、属性和导入，并核对 pyproject 入口、`__main__` 分流、工具 schema 与 `TOOL_HANDLERS`、`V1TaskDispatch` 的 Worker `-m` 参数、Shell 子进程协议、已公布的 README、部署和指南。调用链没有通过工具名、RPC 或模块入口间接指向下表白名单。静态证据仅覆盖版本库及已知命令用法，不能判定仓外 Python 使用者。PalBot 对外记录的是终端/Telegram/CLI 的启动与操作，未找到公开的嵌入式 Python Telegram 或 step 接口承诺。

- `__main__.main` → `open_runtime` 用于 TUI、Telegram、兼容 CLI。该装配点恒传 `AgentInbox(store)`。历史查看另走 `run_history_viewer`，无需 Runtime。实际启用的 Telegram 长轮询在 `telegram.py:302–304` 原本就拒绝缺少账本的适配器。
- `worker_main.py:197` 经 `before_request` RPC 收入班次 Inbox；`subagents.py:61–63,118–126` 真实构造 `TaskInbox` 及独立 `ShellJobs`，把 `inbox.drain` 交给共享 loop。 `jobs.py:436` 是共享 Shell 基类关系。两角色的各自恢复与父级通知合同都要保留。
- `task_messages.py:64,112–143` 实际消费 `TaskNotification.history_item` 和 `merge_queued_inputs`；`tui.py:666` 与 `memory_sync.py:217` 回读原有通知。`TaskInbox.allow_wake/user_spoke` 虽无正式子助手调用，仍为保留的旧 Runtime 所用。直接删除会改变既有使用旧构造的测试和入口行为。
- `Runtime._steer` 为旧输入队列提供非空注入。`worker_main`、`subagents`、`scripts/verify_live_flow.py` 也显式传 `drain_steer`（生产角色使用空回调）；`agent_loop` 的共享调用、批次闭合和附件合同不因退役包装器而变化。
- 复用[体检 OSS 对照](palbot-v1-engineering-audit.md#oss-对照)。OpenMausBot `7117517bcf server/runtime/runtime.ts:130–154` 把收件事务与生效顺序绑在一起。Hermes `1fcc57e6d2 tools/delegate_tool_child_run.py:1–15` 将短跑清理视为独立生命周期。两者支持本批保留各角色生命周期，只把入口测试移到真正的持久接线。

## 删除门槛与保留决定

| ID | 对象及基线引用 | 决定、替代与验证 |
| --- | --- | --- |
| W1 | `telegram.py` 的无账本 `_receive_local`、`_Incoming/_incoming`、`_queue_incoming/_receive_media`、`_receive_update/_receive_in_order` 的对应分支及 `/cancel` 内存重提交 | 预准入。正式长轮询已要求账本，源码唯一构造点 `open_telegram` 的两入口均有 V1。先迁移所有适配器测试（含仅上传的构造），用真实账本替代固定更新序号，核对消息排序、相册取消、应用关闭与后文保留。最后删除旧分支和重复 guard，只保留原持久流程。 |
| W2 | `agent.py:1218` 的 `step`；仅 `test_jobs.py:test_shell_jobs_are_required` 和 `test_multimodal_dual_basket.py:test_step_direct_multimodal_zero_tool_call` 引用 | 预准入。实际图片消息直接走 Runtime 入箱后共享 loop。先迁移为真实 V1 路径并核对单请求、原生 data URL、无工具调用及扣除本地字段；旧包装器的强制参数签名随包装器退役，另外三个真实 Shell API 仍验相同断言。 |
| W3 | `telegram_media.py:148–153` 的 `receive_attachments` | 仅 W1 成功后准入。唯一调用为 W1 的 `_receive_media`；实际保存已经使用 `media_descriptor` 和 `download_attachments`。无外部使用承诺，保留实际下载、大小、格式、fsync 和安全回归。若移除，在 task-127 备注单列文件。 |
| W4 | `cli.py:10–11` 的两个显式 re-export | 仅在 CLI 命令和输入 helper 各自的原合同先通过后准入。CLI 生产使用 `input_reader` 与自己的审批/输入队列，re-export 只被测试导入。测试改到真正定义点。 |
| K1 | `Runtime(agent_inbox=None)`、`PalBotApp` 便利构造及 `Runtime._accept/_steer/_drain_inputs/post_notification` | 本批否决整体退役。TUI 构造有数十处现行测试，含无模型的本地界面、语音听写、审批、旧通知直接展示和真实 Shell。V1 的准备/入箱/显示时刻与旧构造不同，例如旧通知在流进行时先 mount，V1 只在实际认领后展示。若为删分支而将它们全改成数据库夹具或削减这些断言，成本和退化证据不成比例。保留旧构造及其全部可用行为，入口级测试逐步验证持久合同。 |
| K2 | `TaskInbox`、`TaskNotification`、`ShellJobs`、`SharedShellJobs`、`drain_notifications`、`merge_queued_inputs`、`QueuedInput` | 生产共享，否决删除。保留旧 wake helper 供 K1。保留 stdin/终端回显，保留有独立 EOF、附件和空行断言的 `input` helper，现行指南仍链接它们。 |
| K3 | `agent_loop.drain_steer`、cron/memory 可选参数、旧 JSONL/SQLite 兼容、兼容 CLI 启动与只读历史 | 分别关联 K1、直接脚本/共享调用、决定 039/044/045/049 和实际恢复测试。迁移持久测试不改变历史格式、配置或模型协议。 |
| K4 | `cli_approval_handler` 和 CLI 从 `input` 导入的回显 helper | 独立会话审批及终端合同，删除收益不足。保留现有直接测试和正常 CLI 主循环。 |

先提交全部适配器迁移与媒体/通知合同测试，再改生产代码。若届时迁移暴露不可等价的行为，重新审查该项并保留，不能更改生产路径以迁就测试。

## 必须保护的功能矩阵

| 合同 | 验证锚点 |
| --- | --- |
| 持续对话，TUI/TG/CLI 共用会话，历史查看不写盘 | `test_runtime` 共用入口/刷新，`test_v1_entrypoints`，`test_headless_config_paths`，`test_cli`，`test_history_viewer` |
| 插话、中断、工具组闭合、流式和原生 Commentary | `test_v1_runtime`，`test_stream_lifecycle`，`test_turn_control`，`test_telegram` 原生正文与审批，`test_jobs` 真实 Shell 通知 wake |
| 图片、语音、TTS、发文件和安全失败 | `test_multimodal_dual_basket`，`test_telegram_media`，`test_telegram_durable_inbox`，`test_media`，`test_stt`，`test_tts`，`test_user_file` |
| 权限、沙箱、Skills、日志脱敏 | `test_security`，`test_sandbox_live`，`test_worker_sandbox`，`test_tui_approval`，`test_skills`，`test_logs` |
| 长期派工、续做、同仓写席、Shell 停写、汇报 | `test_v1_workflow`，`test_v1_worker`，`test_task_scheduler`，`test_v1_jobs`，`test_worker_process` |
| 一次性短助手的 Shell 完成再推理与各父级收件、零长期任务/班次占用 | `test_subagents` 真实临时 Shell、秘书/Worker 结果及关闭 |
| Cron、读旧库、JSONL/SQLite 重启恢复、压缩/Dream | `test_crons`，`test_v1_inbox`，`test_v1_store`，`test_session_compaction`，`test_compaction_runtime`，`test_compaction_worker` |
| 长期记忆主动/被动召回、同步游标、异步 remember | `test_memory`，`test_memory_passive`，`test_memory_sync`，`test_v1_runtime` |
| 121–123 三项故障隔离 | `test_entrypoint_signals`，`test_crons` 故障矩阵，`test_v1_entrypoints` 坏媒体目录及 `test_wire` 投影 |

## 测试合同迁移对照

| 原测试入口或断言 | 持久路径中的验收 |
| --- | --- |
| `test_telegram` 的内存提交、固定 update ID 及无账本审批回调 | 同一现有 SQLite 夹具、真实 `TelegramInbox.receive` 和唯一更新身份。保留鉴权、控制命令、审批、原生 Commentary、限流、出站格式和脱敏。轮询游标用例继续断言特定 offset。 |
| `test_runtime::test_tui_and_telegram_share_backend_and_refresh` 读内存队列长度 | 读账本中的单条等待插话和稳定来源键，断言尚未写入 JSONL。工具批闭合后回放原顺序，刷新保留字节与本地/Telegram 展示边界，重开同一 Runtime 仍可读。 |
| `test_telegram_media` 的先合并相册再交内存队列 | 真实 `_poll_once` 排序、事务游标、按源消息原文落盘。模型投影仍按顺序合并两张图片、两条说明和后文。取消时前面的附件失败，后面的文字照常接收；退出时清理临时文件，准备中的记录保留供重启。 |
| `test_jobs::test_tui_real_idle_completion_and_wake_limit` 在旧内存 history 与 busy 之后检查磁盘末条 | 实际 V1 Shell 进程。前五次分别等助手卡、通知卡和只读 JSONL 出现。第六条留在 SQLite 待处理且未进入磁盘会话，用户来信后仍被模型使用并展示，第七条可再次自主唤醒。无需固定等待来判定写盘。 |
| `test_step_direct_multimodal_zero_tool_call` 的旧 step 和回调列表 | `test_v1_direct_multimodal_zero_tool_call` 使用真实资源文件、Runtime 和 SQLite/JSONL。确认第一且唯一请求含一个原生 data URL 且无本地字段，持久历史保留稳定引用，只含真人输入与最终答复，没有工具调用。 |
| `test_user_file` 等创建旧 Runtime 后测试上传/语音/中途消息 | 同样的传输替身和原有失败、工具配对、脱敏断言通过真实账本。请求工具比较实际 V1 工具组，取消同时核对 SQLite 中断标记与未改写的 JSONL。启动故障子进程也装配临时账本。 |
| `test_cli` 从 CLI 导入队列 helper | 同样的队列输入、退出、EOF 和回显断言从各自定义处验证。兼容 CLI 主入口及审批用例照常跑。 |

第一轮定向 205 通过、5 失败，生产代码尚未改动。迁移查明图片流替身未提供 V1 预期的终止证据，三个文件投递用例比较的是旧工具表对象，取消用例未考虑 SQLite 的中断标记与原始 JSONL 分离。修正合成终止、预期工具清单及两处存储的断言，保留真实持久链路。

## 实际退役与验收

- task-125 提交仅包含测试和记录。定向复跑 210 项通过后才开始删除生产代码。
- task-126 实施 W1。移除 `_Incoming`、`_incoming`、`_receive_local`、`_queue_incoming`、`_receive_media`、接收与取消中的内存分支和重复账本检查。缺少 AgentInbox 的诊断从首次轮询前移到构造。生产 `open_telegram` 的装配与持久流程保持同一行为。该卡未修改测试，隔离定向 284 项通过。
- task-127 实施 W2–W4。删除 `agent.step`、`telegram_media.receive_attachments`，以及 `cli` 对 `drain_queue_steer`、`drain_queued_inputs` 的转发导入。实际输入 helper、媒体下载和共享 loop 保留。只移除 `test_shell_jobs_are_required` 的 `step` 参数实例，因其仅断言已退役包装器的签名；`tools.run_shell`、`run_tool`、`agent_loop` 的等价签名断言继续执行。定向 89 项通过。
- K1–K4 全部保留。实际删除仅涉及 `agent.py`、`cli.py`、`telegram.py`、`telegram_media.py`。持久 schema、JSONL 格式、模型请求协议和公开命令保持原状。仓外对未公开 Python 符号的直接调用不在验证范围。

### 统一验收

- 基线 `652814a` 的项目记录为 1111 项。本批 `sh scripts/test_background_workflow.sh tests` 首跑 1110 项通过，用时 142.35 秒，6 条既有 python-telegram-bot 弃用提示。减少的唯一用例是退役包装器的签名参数实例。夹具登记 570 个 PID 和 198 个独立进程组，套件结束后均无命中残留。
- Ruff、126 张任务卡一致性与基线 diff 检查通过。`uv build --offline --no-sources` 构建 sdist/wheel 成功，在临时 HOME 从解包的 wheel 运行 `python -m palbot --help` 成功。
- 保护矩阵使用隔离 SQLite/JSONL、合成会话、假网络，以及夹具启动的真实 Shell 和 Worker 子进程。Telegram 真网轮询、模型中转、正式 MIRIX 服务和真实记忆数据均在本次验证范围之外。
- 提交顺序为调用审查 `cb5d7d9`、仅迁移测试 `cbc22f8`、退役 Telegram 分支 `8730cda`，以及含本记录的 task-127 收口提交。
