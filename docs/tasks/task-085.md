---
id: task-085
title: V1长期Worker与共享Shell完整执行闭环
status: done
depends_on: [task-084]
created: 2026-11-24
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

有统一收件箱还不等于长期Worker能可靠接活、续做和停手。本卡把既有进程、工具与Shell接上[R2](../PalBot-Secretary-Worker-V1-Backend-Design-r2.md)，让Worker自然答复交回秘书，不再走正式报告/审批/版本协议。

## 参考的 OSS 实现

复用[生命周期审计](../research/palbot-worker-lifecycle-oss-audit.md)：OpenCode `893e8dc` 的 `packages/core/src/session/background.ts:19`（按会话辨认后台作业，不能只看模型空闲），Hermes `1fcc57e6` 的 `tools/delegate_tool_dispatch.py:432`及`website/docs/user-guide/features/delegation.md`（结果/中途输入的父子交接边界）；另用[控制流程](../research/task-067-oss-control-flows.md)的OpenMausBot调度证据。本地根路径 `/Users/zzp/zzp/oss-ref/`。旧研究的审批、纯存和恢复产品结论不继承，R2为唯一设计。

## 如何做（技术实现）

1. 依赖084完成并经审查；读其执行记录/实际接口。按R2 §6–7、§9–13接入现有TaskDispatch、Supervisor、独立Worker、Socket hello/nonce/permit。五席和同仓事务认领、最旧可运行优先，先占位再spawn；复用进程管理，不换框架。
2. 接全五工具delegate/send/list/get/stop及Worker处理：同Task/sub/JSONL跨Run；send即工作授权；运行中安全插话，收尾后新消息归唯一queued后继。自然无工具结束返回当前完整响应正文，不用跨轮last_text；空正文警告，不补问/重试/新结果协议。final关闸、输入结算与唯一run_result按R2事务完成，真正唤醒秘书。
3. 所有Agent的Shell由一个实际执行管理者负责启动、watch、停止和结果；Worker用已有IPC轻代理。复用ShellJobs前后台、输出和看守租约；前台普通tool result与后台job_result不重复；后台完成走所属Run，不能串到后继。等待作业不反复请求模型，收尾确认停写后才放席。
4. stop参数由秘书理解上下文，底层绑定当时具体Run/后继；关启动边界、协作取消/必要清理，确认退出后结算，不只改表、不误伤后来新send。按R2恢复新库合法从未开工queued，已启动不重跑，身份不明保持必要占用；停服先停全班和作业，Store最后关。
5. 长期Worker文档采用R2最小模板/结构检查；直接复用WorkerProgress短锁和有界可见轨迹，不生成额外模型摘要。普通文件读取统一Turbo，不设材料白名单或强制复制；写入范围、现有明确敏感/控制文件保护、作业属主检查保留。不新增OS沙箱。

## 要创建或修改的文件

- `src/palbot/worker_runtime.py`、`worker_main.py`、`worker_shell.py`、`worker_protocol.py`（仅必要调整）、`jobs.py`、`task_notifications.py`、`worker_progress.py`。
- `tasks.py`、`tools.py`、`tool_context.py`、`agent.py`、`runtime.py`及084数据方法的必要接线；日志复用`logs.py`，不新建平台。
- 新建 `tests/test_v1_worker.py`、`tests/test_v1_jobs.py`；复用/更新相关worker、并发、进度和取消测试。必要任务模板放既有模板约定位置，在备注列实际路径。
- 本卡及STATE；确需其他文件先备注理由，不扩本卡产品范围。

## 验收标准

- 假模型+真实临时Worker/Shell连续完成：派工、秘书闲聊、补充、自然结果唤醒秘书、同Task/sub新Run续做；最终正文不是工具前言；重复接收不另开班。fake脚本仅证明接线。
- 用barrier验新消息先到/关闸先到两个顺序；5席、同仓不能同时写、受阻队首不堵独立仓；后台结果只交一次且归原Run，等待不空转模型。
- stop分别取消/保留当时后继、旧stop不误停新班；真实临时Shell停写后结算，正常清理有机会；组长退出但仍有受管成员不早放席。重启只恢复新库queued，不重跑started；未知身份不乱杀。
- 任务外普通测试文件可读，现有保护与写入边界不误删；文档检查不过度扫描，进度查询不等执行锁，中文/大输出有界脱敏；默认超过50轮仍可继续及取消，没有新隐式预算。
- 隔离临时HOME/DB/源码副本离线跑新增两组及相关agent/worker/job/进度回归，复跑084；子进程限时、finally回收并留PID见证。另跑ruff、check_tasks、diff --check。实际命令/数字与旧协议退役用例分别记录，不为旧schema跑通而加兼容层。

## 不要做的事

不实现真实渠道/部署切换，不启动真实Bot或模型，不读用户.env/秘密配置/日志/会话/任务库/assert，不装依赖。无旧库迁移、持久Outbox、请求/副作用重放、Worker审批/报告/固定版本体系、持久告警、一次性助手、Docker或新daemon；无普通命令额外强停超时、无隐式轮数/token预算。不承诺停止任意脱管进程或Shell具有OS隔离。

## 备注

本卡可用假渠道走内部Runtime闭环，TUI/TG统一入口与最终清理交086；中间态不得真实上线，不建长期兼容层。本卡可本地实现并在审查后按授权提交；一次只做本卡，本次交接先不commit/push。完成在本节追加 `### 执行记录`（接口、真实测试数字/未测项、进程清理），同步STATE后交Mika审，不自动开始086。

2026-11-24 用户批准实施 085。基线 `f8a1e3594f783eaa044b9a1e79e96564092ef497`，084 已审查。模板放在 `worker_runtime.py` 内，与目录闸门共用结构约定。增列 `task_store.py` 与 `task_messages.py`，用于 084 数据接口的启动对账、归属校验和停写结算。默认入口的装配仍由 086 完成。

### 执行记录

- 基于 `f8a1e3594f783eaa044b9a1e79e96564092ef497` 实施。接入沿用 084 的五表、稳定 Inbox、JSONL 和协调事务。原有启动入口保留给 086 统一装配，085 的 V1 路径由假渠道装配同一个真实 Runtime。
- `task_notifications.py` 复用五席调度与监督槽位，按 084 的短事务认领最早可运行班次。`worker_runtime.py`、`worker_main.py` 复用独立子进程、Socket 帧、hello/nonce/permit 和 `agent_loop`。真实进程 PID 在放行前记入五表，停止意图和 Worker/Shell 许可共用闸门。同仓冲突及待核实进程从数据库占用读取。
- `jobs.py`、`worker_shell.py` 将 Secretary 与 Worker 的 Shell 统一到主进程的 `SharedShellJobs`。后端启动受管看守、登记身份、放行、转后台、回收与脱敏输出。Worker 用原 Socket 调用作业工具，身份取自监督器，结果事务提交后唤醒原 Agent。前台输出仍走工具结果，只有后台作业产生 `job_result`。本卡保留后台日志及元数据供诊断，尚无 V1 文件保留期清理。
- `agent.py`、`tasks.py`、`tools.py`、`tool_context.py` 接通 R2 五个任务工具及 Worker 工具。可信调用 ID 隔离不同模型响应，同次停止复用首次绑定。Worker 的最终正文取最后一次完整无工具响应。续做复用 Sub-ID、工作目录与历史。普通仓外文件可以读取，受保护文件、写入范围和作业属主检查继续生效。
- `task_store.py`、`task_messages.py` 增补 PID 记账、待核实状态、排队原因与有界 Inbox 读取。`worker_progress.py` 保留短锁和有界近期活动，默认取近 8 项，展开至 20 项，尾部输出读取使用已登记文件身份。`worker_runtime.py` 幂等建立 AGENTS.md、PROGRESS.md 和任务卡目录，实际修改和 Shell 共用文档闸门，收尾结构不合格时允许一次修复。详细进度和实际产物由 Worker 写入文件。
- `tests/test_v1_worker.py`、`tests/test_v1_jobs.py` 用脚本化假模型驱动真实秘书 Runtime、临时 Worker、真实 Shell 看守和普通本地命令。覆盖派工、并行闲聊、追加/续做、五席、同仓、开始许可竞争、结束竞争、两种停止范围、组长退出后仍占席、后台事件归属、落盘与查询、有界输出、文档闸门、超过 50 轮与取消，以及真实后端进程崩溃后的租约清理和五表重开。

#### 086 装配接口

- 在实例锁内打开 `V1TaskStore`，用 `load_history(path, durable=True)` 装配 `Runtime(..., agent_inbox=AgentInbox(store))`。启动入口前调用 `runtime.connect_workers(api_key=..., base_url=..., environment=..., protected_paths=...)` 接五席调度及共享 Shell，得到 `V1TaskCoordinator`。`runtime.start(view)` 先核对旧占用再进入秘书循环。正常退出先 `runtime.stop()` 发出 Worker/Shell 停止请求，再 `runtime.close()` 回收，最后关闭 Store。
- 五个工具走 `V1TaskCoordinator`。工具适配器提供可信 `operation_id`；`stop_task_run` 的底层回执含 `StopTarget`，同一调用重试传原绑定。渠道直接命令也应接同一协调器，状态与输出按真实已知事实返回。
- 原 Worker、Telegram 持久收发与任务工具相关旧模块目前继续支持原入口回归。085 的独立五表路径使用新工具和新结算；旧生产调用的移除、Telegram 媒体与游标、外发重试及 TUI/Telegram 默认入口接线交 086。真实模型的语言理解、真实渠道、切库与部署仍待产品验收。

#### 离线验证

使用 `scripts/test_background_workflow.sh` 的隔离方式复制白名单源码和测试，使用临时 HOME、任务库、会话目录和假模型。复用仓内既有 uv 环境，清空继承环境，通过 Python 审计阻止 IP/DNS 访问。临时脚本补齐任务卡、部署模板并记录自建 PID/PGID。

```sh
runner=/tmp/palbot-085-review.3PmsjG7W/run-offline.sh
sh "$runner" tests
sh "$runner" tests/test_jobs.py::test_tui_real_idle_completion_and_wake_limit \
  tests/test_v1_worker.py tests/test_v1_jobs.py tests/test_v1_store.py \
  tests/test_v1_inbox.py tests/test_v1_runtime.py
sh "$runner" tests/test_v1_store.py tests/test_v1_inbox.py tests/test_v1_runtime.py \
  tests/test_agent.py tests/test_session.py tests/test_jobs.py tests/test_runtime.py \
  tests/test_worker*.py tests/test_task_scheduler.py tests/test_task_control_races.py
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check -- . ':!assert'
```

- 最终定向 40 项通过，含 19 项 085、20 项 084 和 1 项旧 TUI 通知用例，无失败或跳过。相关通用批次 185 项通过，和全量有重叠。中间一次全量 1005 通过、1 失败，失败点是旧 TUI 通知用例从 JSONL 最后一项读取第六条通知的时序断言。该用例在原始 HEAD 定向复测通过，也在最终源码定向复测通过，偶发现象未归因。
- 最终源码隔离全量 1007 项通过，0 失败、0 跳过，用时 220.39 秒。较早的全量副本 1005 项通过。ruff、86 卡一致性检查、跟踪与暂存 diff 的空白检查以及本卡新增文件的空白检查均通过。
- 自建进程见证去重共 2151 个 PID、1309 个独立进程组，结束后按 `ps -axo pid=,pgid=` 核对均无存活。最终全量目录 `palbot-workflow.0FefecyK` 内的 `guard/pids` 保存该批明细。真实后端崩溃场景只停止测试自己创建的临时进程。
- 假模型验收范围是程序接线与状态语义。真实模型、真实 Telegram、实际部署及现有 Socket 帧上限附近的超长模型正文留待验收。HEAD、暂存区、R2 与原有未提交文档已核验。改动留在工作区，085 等待 Mika 独立审查，086 保持待办。

### Mika 独立审查（2026-11-24，Asia/Shanghai）

- 结论：085 范围通过；未代改业务代码。核对真实独立 Worker IPC、统一 Inbox/Runtime、共享 Shell 唯一执行管理、run 归属、停止后结算与任务级重启；生产双渠道仍留 086。
- 独立隔离定向仓内回归 204 passed；新增仓外真实临时 Worker/Shell 反例 2 passed：强杀自有 Worker 后清理 Shell 再交结果，以及 stop Worker 不误停秘书 Shell。假模型/假渠道，无真实模型/TG。
- 独立全量实际为 1006 passed / 1 failed / 0 skipped（228.03s），不能沿用上方 Codex 的“1007 全绿”作为本轮结果。失败为 `test_tui_displays_notice_while_streaming_and_delivers_at_boundary[False]`：退出时迟到完成回调访问已卸载 status-bar。原用例当前单跑 1 次、084 HEAD 单跑 5 次均通过；明确卸载后投递回调的诊断探针在两版本均捕获同一 NoMatches，相关 TUI 方法与 Runtime._run AST 相同。共同既有 UI 边界不作 085 阻断；未证明原全量时序触发原因，保留说明，不声称全量稳定。
- ruff、工作树 86 卡一致性、精确候选提交 84 卡一致性及 diff --check 通过。测试前后公开源码快照核对；自有测试 PID/新会话组见证无活动残留。未读取实际 .env、秘密配置、日志会话、真实任务库或 assert 内容，不碰运行实例，不安装依赖、不 push。
- 详细审查与测试证据保存于审查机 `/workspace/palbot-085-review-20261124/`；仅本地精确提交 085，其他规划/083/086/混合 STATE 余项保留。
