---
id: task-084
title: V1五表与统一Inbox接入秘书循环
status: done
depends_on: [task-082]
created: 2026-11-24
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

当前任务库把输入、请求、报告和投递拆成多套状态，Worker结果也可能只被机械转发。按用户已通过的[R2](../PalBot-Secretary-Worker-V1-Backend-Design-r2.md)建立五表和统一输入，让用户消息与Worker结果进入同一个秘书处理循环。本卡是新路线第一步，不实施旧task-083修补方案。

## 参考的 OSS 实现

复用[四个OSS控制流程证据](../research/task-067-oss-control-flows.md)：OpenMausBot `7117517` 的 `server/runtime/runtime.ts:78–124,312–435`（先记事实再派发、启动核对），Hermes `1fcc57e6` 的 `tools/delegate_tool.py` 及其中HE证据（结果在父级处理边界交回、子结果不是用户已收消息）。本地根路径 `/Users/zzp/zzp/oss-ref/`。只借鉴机制，不搬入上游完整恢复框架；业务以R2为准，已有证据足够，不重做全面调研。

## 如何做（技术实现）

1. 唯一设计基线为R2 §3–5、§12及§14；首次建卡对应SHA256 `8a0da0ed5d83f6993c5c8532fd46f7812ca1dc717cfde3ca88ae3905611050e3`。按项目约定先以简短新决定/索引记录已批准的R2与旧契约替代范围，不另拟架构；旧决定正文不重写。
2. 在新独立测试路径初始化五张应用表，落实R2字段、必要约束和索引。复用TaskStore连接、写锁、短事务和repo_key解析。提供后续卡需要的原子数据操作：首次任务+首条指令+queued；send归属当前或唯一后继；停止意图及所选现有队列范围；结算与唯一内部结果。这里只完成数据侧，真实Worker执行交085。
3. 将task_messages收敛为统一外部输入/Inbox，不继续写request/handoff/effect账本。稳定来源去重、接收者/Run归属、JSONL稳定命名空间按R2；普通模型输出与工具过程不重复进消息表。沿用append_durable_item，保存完历史再确认交接，最终回复及已有工具历史可靠落盘后才handled；失败走interrupted，不精细重放。
4. 接通秘书原有Runtime循环：用户输入和内部run_result/job_result复用同一处理路径。idle能唤醒，busy在工具结果配对后的安全边界注入；pending扫描补漏wake，内部事件按现有内存合并节流，不需用户再发话。日志/流式token不额外叫模型。
5. 最小接口以R2五工具及数据语义为准，不自行发明公开参数。本卡可用假Worker结果生产者验证真实秘书循环；进程/工具执行接085，TG媒体接086。中间开发不真实切换，不为旧schema编兼容层，也不返回“Worker已运行/已停”等虚假回执。

## 要创建或修改的文件

- `src/palbot/task_store.py`、`task_schema.py`、`task_messages.py`、`tasks.py`、`runtime.py`；`agent.py`仅必要输入/保存回调接线，不重写模型循环。
- 新建 `tests/test_v1_store.py`、`tests/test_v1_inbox.py`、`tests/test_v1_runtime.py`，复用现有假模型/临时历史夹具；按实际改动调整相关通用测试。
- 本卡、`STATE.md`；新决定文件及`docs/decisions/README.md`只记录获批R2，不扩展设计。确需其他文件时先在备注列路径及本卡范围内理由。

## 验收标准

- 空库/重复打开得到五张应用表、无旧View；错误schema明确拒绝，不自动清库；首次登记原子、重复同调用不另建Task/Run，Run和消息归属正确；一活跃一queued可同时存在。
- 真实秘书Runtime接假模型：用户输入可处理；内部结果在用户不再发话时也能触发处理；busy插话不拆工具调用/结果对；模拟丢wake仍可处理pending。只断言接线，不宣称自然语言理解已验证。
- 交接重试不重复历史；保存失败不能handled；重启只处理明确pending，processing标interrupted，保留旧JSONL但不从其尾部生成待办；不要求恢复模型请求。
- 在临时源码副本、独立HOME/DB/历史中用既有uv环境离线运行新增三组测试，加session、agent、日志相关通用回归。建议命令：`uv run --no-sync --offline --no-env-file pytest -q tests/test_v1_store.py tests/test_v1_inbox.py tests/test_v1_runtime.py tests/test_session.py tests/test_agent.py`；另跑ruff、check_tasks、diff --check。实际隔离命令和结果写入备注，不能直接拿真实HOME运行。

## 不要做的事

不实现085/086，不提前删除它们仍需复用的进程/渠道底层；不因中间旧任务测试失效而造长期兼容层，列明待后卡替换的旧协议测试。无旧库迁移/双写、持久Outbox、请求级恢复、复杂材料授权、一次性助手、新服务、隐含轮数/token预算。保留默认Turbo和Worker不额外沙箱。不得读真实.env/配置/日志/会话/任务库/assert，不启Bot/模型/真实TG、不装依赖或操作运行实例。

## 备注

用户t1176只授权按R2建卡；本卡当前未开工，交给Codex时一次仅做本卡，动手前按规则认领。各卡可本地实现并在审查后按用户授权提交；本次交接先保留工作区给Mika审查，**不自行commit/push**；全部新链验收前禁止真实切库或半部署。离线测试不等于真实模型/TG验收。

完成后在本节追加 `### 执行记录`：基线、实际文件、关键内部接口/085如何接入、命令及pass/fail/skip、未连通/未测项、自己创建进程的清理证据。同步STATE，交Mika独立审查，不自动开始085。若通用回归因本卡改坏必须修；旧协议被R2明确退役的用例列出原因，不冒称全量通过。

2026-11-24：用户已授权实施本卡。基线 HEAD `7f2cd8911ae83f612e97f5d343fe2b90ca0036c4`，R2 校验值与卡片一致；依赖 082 已完成。见[决定 039](../decisions/039-R2五表与统一Agent-Inbox.md)。新库用显式独立路径和同一 Runtime 验收，按 085/086 的分工保留现有入口装配。新库没有旧 schema 读写兼容层。

- 增列 `src/palbot/session.py`：为现有 JSONL 追加提供可选同步参数，确保 V1 最终回复和工具项耐久后才结算消息。既有调用默认行为沿用。
- 增列决定 030–036、038：仅在文件开头追加 R2 局部替代横幅，保存原正文。

### 执行记录

- 基线为 `7f2cd8911ae83f612e97f5d343fe2b90ca0036c4`。R2 原件的 SHA256 与卡片一致。按[决定 039](../decisions/039-R2五表与统一Agent-Inbox.md)实现本卡。已有未提交文档与暂存区已核对，工作区交 Mika 审查。
- `task_schema.py`、`task_store.py` 建立独立五表库，共用现有 SQLite 连接、写锁、短事务及仓库身份解析。验收覆盖原子登记、调用去重、当前班和后继班归属、同仓排他与五席占用、停止范围、已确认停写后的终结事件，以及错误库拒绝。
- `task_messages.py`、`runtime.py` 用同一持久 Inbox 接收用户输入、Run 结果与后台 Shell 结果。Runtime 空闲时唤醒，忙时在工具结果配对后接入，周期扫描弥补丢 wake。内部事件用现有五次即时额度和 60 秒冷却在内存合并。历史逐条落盘，模型请求副本复用媒体在前的组装。最终回复和工具历史同步后才标记 handled；未完成的 processing 标 interrupted，并在后续请求中提示其历史身份。
- `session.py` 复用耐久追加时的尾行核验，提供 V1 启动加载与工具配对修复。`agent.py` 使用既有请求边界接入，识别内部结果来源及用户授权来源。`tasks.py` 提供五个任务工具的数据侧。`tests/test_v1_store.py`、`tests/test_v1_inbox.py`、`tests/test_v1_runtime.py` 共 20 项 V1 测试。

#### 085 接入接口

- `V1TaskStore(db_path, task_root)` 接受独立路径。使用实例锁保护装配，`load_history(path, durable=True)` 加载后，把 `AgentInbox(store)` 传给同一 `Runtime(..., agent_inbox=...)`。生产者提交结果后调用 `runtime.wake_inbox()`，漏调用也可由扫描发现。085 可用假渠道装配，默认 TUI/TG 装配与旧生产调用的退役交 086。
- `V1TaskCoordinator` 对应 `delegate_task`、`send_worker_message`、`list_tasks`、`get_task`、`stop_task_run`。从可信工具调用上下文传稳定的 `operation_id`，同一次重试复用。将真实调度、近期轨迹、输出与工具出入参接线交 085；当前数据侧只报告排队或数据库内的实际状态。
- `claim_next_run(generation=..., nonce=...)` 原子占席并返回 `task` 和 `run`。085 负责启动对账、目录闸门、可信握手，以及在停止竞争下串行化实际 permit。握手后用 `mark_run_started(run_id, nonce=..., pid=...)` 核对状态。身份或停写待核实时继续保留席位；采用 R2 §13 的核验与回收流程。
- Worker 用 `AgentInbox(store, "worker:<sub_id>", run_id=...)`，依次调用 `pending()`、`write_history(path, message)`、`claim(ids)`。可靠保存最终正文后调用 `begin_finishing(run_id, final_response)`，返回 False 时核对该班是否仍有消息、活作业或停止意图。仅在可信停写确认后调用 `settle_run(run_id, status, stop_confirmed=True, error_summary=...)`，它在同一事务更新状态、结算输入并返回唯一结果消息 ID。最终正文取最后一个完整响应的实际接线交 085。
- `request_stop(..., target=...)` 返回原 `StopTarget`。同一次重试复用该绑定，进程控制只针对返回的原 Run，后继按第一次选定范围取消或保留。`record_job_result(db, job_id, text)` 可在 Shell 作业结算事务内调用，属主和原班次取自已登记作业。真实受管 Shell 统一启动、回收与事件生产交 085。
- 086 验收 Telegram 游标、媒体 preparing 和顺序、外发有限重试及真实入口切换准备。旧迁移及账本用例 `test_task_migrations.py`、`test_task_messages.py`、`test_task_recovery.py`，旧继续、审批、报告和成果用例 `test_task_followups.py`、`test_task_tools.py`、`test_task_artifacts.py`，以及旧持久收发用例 `test_task_outbox.py`、`test_telegram_durable_inbox.py`、`test_telegram_durable_outbox.py` 仍是中间态旧路径的回归。085、086 按 R2 逐步替换其中已退役的协议断言，保留通用安全与生命周期回归。

#### 离线验证

沿用 `scripts/test_background_workflow.sh` 的临时源码、独立 HOME/DB/历史、清空环境和 IP/DNS 审计机制。临时运行脚本为 `/tmp/palbot-084-review.PCVx9igT/run-offline.sh`，另复制了全部任务卡与部署模板，并仅记录自建子进程的 PID/PGID。复用既有 `.venv`。

```sh
runner=/tmp/palbot-084-review.PCVx9igT/run-offline.sh
sh "$runner" tests/test_v1_store.py tests/test_v1_inbox.py tests/test_v1_runtime.py \
  tests/test_session.py tests/test_session_readonly.py tests/test_agent.py tests/test_logs.py \
  tests/test_runtime.py tests/test_task_store.py tests/test_task_scheduler.py \
  tests/test_task_messages.py
sh "$runner" tests
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check -- . ':!assert'
```

- 定向 124 项通过，含全部 20 项 V1 用例，0 失败、0 跳过。最终全量 988 项通过，0 失败、0 跳过，用时 185.16 秒。首次全量 986 通过、2 失败，分别是隔离脚本未复制部署模板和 TUI 听写超时用例的光标断言。已补齐模板。原始 HEAD 的听写组与模板断言定向复测 17 项通过，最终全量也通过该听写用例，首次听写现象未归因。
- ruff 通过，任务一致性检查通过 86 张卡。跟踪 diff、暂存 diff 及本卡新增文件的空白检查均通过。HEAD、原有暂存区、R2 和其他已有未提交文档已核验；工作区交审查，提交和推送均未执行。
- 审计的两个定向批次和两个全量批次合计去重记录 1044 个 PID、556 个独立进程组，结束后用 `ps -axo pid=,pgid=` 核对均无存活。最终全量临时目录为 `palbot-workflow.fVAwZX5i`，见其 `guard/pids`。
- V1 结果来自真实秘书 Runtime、临时五表库、假模型和假结果生产者，验证范围是程序接线、边界和耐久语义。真实 Worker/Shell 的 V1 执行链、Telegram/TUI 默认入口和真实模型理解分别留给后续接线和产品验收；真实切库与部署须另行授权。本卡完成，等待 Mika 独立审查。

### 2026-11-24 · Mika独立审查

审查通过，无需返修。实际基线HEAD仍为 `7f2cd8911ae83f612e97f5d343fe2b90ca0036c4`，Codex未提交；R2校验值未变。独立隔离定向124项通过（含20项V1，为全量子集），补充实际send/finishing竞争、仅queued旧stop重试、新输入在最终响应期间到达3例通过；最终仓内全量988项通过，0失败/0跳过，用时190.18秒。第一次全量987过/1失败为审查副本漏复制公开内置Skill，补齐后重跑通过；独立脚本初次1条断言误忽略合法时间前缀，修正测试后3过。未修改产品实现。

ruff、工作树86卡与精确提交树83卡一致性检查通过。跟踪工作树及候选提交除R2原稿外的空白检查通过；R2第3–5行保留既有Markdown双空格硬换行，Git默认检查会报告这3行，未修改批准设计。测试使用临时白名单源码、HOME/DB/历史和现有uv，Python IP/DNS审计并非OS全命令禁网。自建PID见证全部无存活，明细见审查报告。没有读取真实秘密、日志、会话、任务库或assert，没有操作真实实例；真实Worker/Shell、默认渠道及真实模型体验留085/086，未切库/部署。

审查报告与测试证据在box `/workspace/palbot-084-review-20261124/`。仅本地提交084代码/测试与必要R2文档；用临时index保留STATE/决定索引中的既有规划及其他dirty，不打包083/085/086或无关研究。无push，不启动Codex。
