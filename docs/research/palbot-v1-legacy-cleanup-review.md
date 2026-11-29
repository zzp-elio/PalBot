# V1 旧秘书路径 · 独立预审与保护边界

2026-11-29；基线 [edb351b](https://github.com/zzp-elio/PalBot/commit/edb351b5783f1481854daee0679c1218ba653014)。继[全项目体检](palbot-v1-engineering-audit.md)及[独立复审](palbot-v1-engineering-audit-review.md)，ChatGPT 已静态复审 121–123 的三个提交及新增测试，认可继续工程收口。1111 项隔离全量通过来自 Codex 本机报告，未独立复跑。随后核对下列真实源码和部分测试，不能将本预审当成全量调用证明。

## 当前三种角色，不能一概合并

| 角色 | 生产路径 | 必须保留 |
| --- | --- | --- |
| 秘书 | runtime.py:998–1013 的 open_runtime 总是传 AgentInbox(store)；Runtime._accept_v1/_inject_v1，持久 SQLite + JSONL | 先耐久写历史再认领、插话按工具边界、同入口路由、压缩/记忆、SharedShellJobs、主动通知及既定限流 |
| 长期 Worker | worker_main.py:130–218 的 run_inbox；before_request RPC 取 durable Inbox，append_items(durable=True)；父级 supervisor 管理共享 Shell | 会话跨班、RPC、停写、工具权限、进度和父级交付 |
| 一次性子助手 | subagents.py:49–80 创建 TaskInbox、独立 ShellJobs；111–140 内存 history、drain_notifications、等待后台 Shell；148–171 最终通知写父级 Inbox | 不入长期账本、不占长期席位、不持久化自身会话、不改变并发/工具/权限/取消，保留后台 Shell 结束后的再次推理 |

关键反例：TaskInbox 不是废弃类；ShellJobs 既是 SharedShellJobs 基类又由短助手直接实例化。TaskNotification.history_item/from_history 被 task_messages.py:64、tui.py:666 等调用；agent.py:1193–1198 的 drain_notifications 仍给短助手注入通知。task_messages.py:115–143 仍通过 merge_queued_inputs 合并真实 V1 用户投影。agent_loop 是三角色共享核心，不退役。input.py 中 CLI 读 stdin/回显/退出等仍被 cli.py:57,142 使用；不能把 CLI 本身或所有 queue 删除。Worker/子助手的 role、hooks、工具集、prompt 不变。

## 仅限候选（先证实再删）

| 位置（基线） | 候选或限制 |
| --- | --- |
| runtime.py:120–205,241–269,322–356,509–563,570–574,751–839,912–925 | 可选 agent_inbox=None 的旧秘书构造、_input/_inbox、_drain_inputs/_steer/_accept、旧 _run 分支和非 durable 保存路径。确认方法的全部调用、通知/UI 合同与测试迁移后才简化；不删 V1 cooldown、wake、route、interrupt、compactor、memory、_processing。 |
| tui.py:806–857 | PalBotApp 直接构造旧 Runtime，生产 main 传真实 runtime。测试可改用临时持久 Runtime/fixture；所有权/关闭、历史查看和 UI 无回归。不得增加新的生产 fallback 代替旧路径。 |
| agent.py:734–790,1193–1258 | step、drain_steer 非空调用、旧 prompt/工具组合等是待查候选，当前有测试使用；保留 drain_notifications 与 worker before_request/RPC，不能直接把 agent_loop 强制为秘书持久模式。只有确证无生产/受支持调用、必要测试迁移后才删。 |
| jobs.py:60–85 | TaskInbox._wakes/user_spoke/allow_wake 可能仅旧秘书需要，TaskInbox.put/drain 必须保留；先搜索所有调用。 |
| input.py:129–167 | QueuedInput、drain_queue_steer/drain_queued_inputs 与 CLI re-export、merge_queued_inputs 的关系待核实，保留真实使用/已承诺接口；不为整洁强制重写 merge。 |
| telegram.py:196–197 | 无 durable Inbox 适配器构造仅候选，实际测试桩/外部接口需核对；保留 Telegram 原生消息、媒体、审批、退出和重试。 |
| session.py/load_history/append_items 等 | Worker 持久写入和旧历史兼容仍有价值，不能因旧 Runtime 退役而取消兼容、修改持久格式或迁移数据库。 |

## 测试线索

tests/test_runtime.py:45,90,155,160,176,235、test_jobs.py:261–435 等直接构造旧 Runtime/PalBotApp 或调用 post_notification，含仍需保护的功能。test_jobs.py:325 的 F5 偶发是旧内存 readiness 与磁盘时序；应迁移等价真实持久合同，而不是删测试逃避。test_agent.py 有大量 drain_steer 和共享循环测试，不按文件或参数批删。test_v1_runtime.py、test_v1_workflow.py（65、201）、test_v1_entrypoints.py、test_v1_worker.py 已有生产链夹具，可复用。test_subagents.py:26–93 真实后台 Shell、权限、父级仅最终回复和零长期 task/run/job 行的测试是强保护合同；另有 Worker 父级、并发和关闭测试。优先复用现有夹具，避免为测试增加生产接口。

## OSS 参考

复用 [Pi agent loop](pi-agent-loop.md)、[控制流调研](task-067-oss-control-flows.md)、[后台停止](oss-stop-and-background-work.md)、[体检报告](palbot-v1-engineering-audit.md) §OSS（OpenMausBot 7117517bcf server/runtime/runtime.ts:130–154 的事务接受，Hermes 1fcc57e6d2 tools/delegate_tool_child_run.py:1–15 的独立短任务生命周期，OpenClaw f770328452 docs/tools/subagents/operations.md:64–76 的子角色边界）。适用的是职责/生命周期与持久合同分离，不意味着所有 Agent 使用同一种 Inbox。Codex 本机复核相关参考版本，已有证据充分就不重复调研。

## 审查权和实施边界

本批用户明确授权 Codex 独立反审任务卡：清理候选不是删除命令。先查证生产、测试、动态/外部调用与历史合同；发现仍有用途、证据不足、复杂度反而增加或有行为风险时，可直接缩小范围、保留或否决该项，记录具体文件/调用/测试与理由，不为交差强删。无需为安全的保留决定逐项等待用户；如需改变业务合同、引入新设计或扩大删除范围则停止该项并报告，未经批准不实施。若某卡所有候选均被否决，可按审查完成、无代码改动记 done（写明证据与为何不做）；若验收条件确实无法满足则 blocked，并遵守依赖，不虚报后续完成。

本批不重构目录、不删除仍在生产使用的组件、不改变产品入口/数据/权限合同、不碰正式服务。task-124 生成逐符号删除白名单和保护矩阵；125 先迁移有效测试；126 再按证据删除；127 收尾并统一全量。所有删除/保留均记录证据；后续 ChatGPT 复核完整 diff。
