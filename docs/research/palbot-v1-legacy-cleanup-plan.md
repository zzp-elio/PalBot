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
