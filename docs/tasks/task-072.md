---
id: task-072
title: Worker受控工具与任务权限边界
status: done
depends_on: [task-071]
created: 2026-11-19
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

工人能写本任务报告、停自己的受管命令，但不能经受控工具/协调接口冒用秘书身份投递、派新工或查改其他任务。用户已明确 Worker 默认 Turbo、不加沙箱；这些接口检查不冒充对任意同用户 Shell 的目录隔离。审批仍认准原来的那次操作。

依赖：[task-071](task-071.md)。本卡是t1090提前编排的一张，只有用户明确转交才编码，不能顺手执行后续卡。

## 参考的 OSS 实现

OpenClaw `f77032845` 子执行工具策略，Open Duet `601282f` 规范化参数/属主/原子审批消费；复用权限与Seatbelt、session审批调研，见主设计§10/11及生命周期审计。 证据入口：[生命周期审计](../research/palbot-worker-lifecycle-oss-audit.md)、[能力审计](../research/palbot-background-capability-audit.md)、[控制流程账本](../research/task-067-oss-control-flows.md)。本轮复用固定版本阅读结果，不声称运行过参考项目。

## 如何做（技术实现）

本轮统一口径以[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)为准；旧决定正文保留历史，新契约直接落实在下述规则。

输入：[主设计](../research/palbot-secretary-and-workers-design.md)、[完整路线与共用契约](../research/palbot-background-implementation-roadmap.md)、[决定032](../decisions/032-Worker角色能力与审批作用域.md)及前卡实际API/执行记录；STATE是唯一当前状态。 Worker默认与Shell边界按[038 默认与Shell边界](../decisions/038-Worker默认Turbo且不额外启用沙箱.md)；037旧提议不构成启用条件。

1. 引入显式 ToolContext(role,task_id,sub_id,run_id,task_dir,repo_path,policy_revision,permission_mode,sandbox_terminal) 和按角色工具集合；agent_loop/run_tool接受可注入工具表/执行守卫，秘书默认兼容现有TOOLS。仅隐藏工具名不够，run_tool再验角色/归属；伪造send_user_message、delegate/get其他任务等一律拒绝且补正确tool_result。
2. Worker允许本任务需要的文件/读技能/Shell及所属受管作业状态、停止、report_to_secretary；后端不向其注入TG客户端/通道凭据或主历史/任务DB句柄，受控文件工具拒绝这些路径。默认无沙箱的 Shell 不具同等 OS 文件隔离保证。report收件人固定秘书，身份来自可信上下文，不让模型参数自称老板或别的run。最小环境从显式白名单构造，不把父进程os.environ整包复制。
3. 受控文件工具 safe_path 加任务归属校验：仅放本任务资料、获准的repo及必要附件读取；拒绝主历史、DB、控制记录、其他任务和附件写入。本任务日志/会话由引擎 writer 负责写入，不通过文件工具向 Worker 开放。Worker 默认不套 Seatbelt，不以“Shell不能改控制记录”作保证；目录分区是组织和工具规则，不是OS隔离。秘书现有可选沙箱能力保留，显式启用的既有分支才按原规则回归，不新增 Worker 强制开关或沙箱UI。
4. 用户当前为 Worker 选择的默认 permission_mode=turbo，且 sandbox_terminal=False，二者独立；默认不因秘书角色/配置而额外降为 manual/default 或开启沙箱。继承用户明确给该执行的权限选择及后续收紧，保持原安全底线和角色归属校验；Turbo沿既有语义自动放行范围内日常操作，只在现有策略要求或显式收紧时走审批，不新增“每步必问”。审批用071耐久question(request_id)；Worker先记录待操作，按第8条先接完原后台作业/协作收尾；确认退出后正式needs_input、由秘书串行呈现，可同时持久排多个请求，不复用单个全局pending槽覆盖。普通用户选择和permission审批是不同kind，不把文本答案当程序批准。
5. 按032保守UI：Worker仅“仅这次操作/拒绝”，明确可在同task后继班验证执行原操作一次；不提供跨班本会话记忆。秘书原SessionApprovals完全保留。绑定task/request/工具/规范化参数/策略版本/有效期，原子claim一次；改参、超时、拒绝、暂停、关闭或权限收紧须重新核对，不跨任务共享、不静默重放。未消费批准不能被Worker自行生成。
6. 已识别外发工具有effect类别与“开始前复核有无更新未带入要求”的钩子，073/075接控制路径。首版覆盖明确send等受控外发；任意Shell混合命令不可证明全分类，边界写明，不把所有读取强制停下。此卡仅假执行器/假协调器验证，不开放真实Worker派工。

7. Worker 默认与边界按[038 默认与Shell边界](../decisions/038-Worker默认Turbo且不额外启用沙箱.md)：用户 t1097 已明确“不加沙箱”，037强制窄Seatbelt提议未采纳，不再是072/074前置。默认Shell不调用沙箱包装器，机器没有Seatbelt不因此拒绝普通Shell；不要删除全局现有可选Seatbelt，或改变秘书配置。可信上下文中的模式/身份不可由模型参数自选。最小环境、工具角色/文件路径检查、受管Shell的run/call/进程与输出归属均保留，但不能OS级阻止任意同用户Shell读写其他目录或发起未识别外部动作。
8. 遇审批且原run有后台测试：先耐久存待审批内容/原操作，暂不发布为“本班已结束”。已有测试默认自然完成，Worker可自己停所属作业后再问；不启动无关新活、不模型空转等人。结果先归原run保存，进程/作业退出后才正式交秘书展示审批；等待作业期间仍能接协作收尾。批准先到只存，不复活旧run，退出结算后同task/sub新run原子消费原操作一次，暂停/关闭优先。

暂停/收起优先：待问内容可留为未决，但不主动催批已暂停的操作；继续时重验，已签收的有效交付仍可汇报。

## 要创建或修改的文件

- 适配 `agent.py`、`tools.py`、`security.py` 的现有边界；`sandbox.py` 仅在复用既有可选分支确有必要时适配；新增 `src/palbot/tool_context.py`（或同职责模块），避免另一套权限引擎。
- 扩展TaskStore审批记录/消息种类；Telegram/TUI审批展示只新增Worker明确标识，原秘书语义不变。
- `tests/test_worker_tools.py`、`test_worker_approvals.py`、`test_worker_sandbox.py`及已有权限回归；032/本卡/STATE/相关用户说明。

## 验收标准

- 默认Worker上下文为Turbo且不套沙箱；用临时HOME、无害真实Shell夹具验证命令执行成功、包装器未被调用，模拟Seatbelt缺失不影响默认Shell。不要求也不声称该Shell被隔离于DB/main/其他task；禁止用真实敏感路径验证越界。秘书现有配置不被修改，已有显式可选Seatbelt回归沿原语义。
- 后台测试在跑时提出审批，原测试归属不变，先收结果或Worker主动收尾才发布问题；批准与原run退出同时发生只开一个后继run，异参/复用批准拒绝。

- 枚举和直接执行两层均不能让Worker用户投递/再派工/查改别的任务；Turbo也拒绝；工具返回调用配对/日志原有行为保留。
- 分开验收受控文件工具：本任务报告可写，主历史/DB/其他任务及附件写入被拒绝，Turbo亦不绕过。Shell夹具只证明默认未包装及受管命令/输出归属，不拿文件工具拒绝当OS保护。已有可选Seatbelt测试显式启用其原分支，可用才做真实临时沙箱回归，不可用如实记录，不能阻断本卡默认无沙箱Shell。
- 同时两个任务请求审批均保留，批准A不能放行B/异参/重放；过期/否决不执行；普通问题答案不能当批准。
- 秘书原“本会话允许”、workspace切换/重启清空测试仍通过；Worker界面不误导有跨班记忆。
- 定向：`pytest -q tests/test_worker_tools.py tests/test_worker_approvals.py tests/test_worker_sandbox.py`加permissions/sandbox/session审批回归。

定向pytest在既有环境按路线隔离说明用 `uv run --no-sync --offline --no-env-file pytest ...` 执行，子进程均有超时。另跑ruff静态检查、`python3 scripts/check_tasks.py`、`git diff --check`。缺环境不安装，未测边界如实写，不拿mock声称真实API验收。

## 不要做的事

不启动生产Worker、不传通道token、不删除既有安全底线/可选Seatbelt，不为Worker额外强制沙箱或以缺沙箱拒绝默认Shell。不做任意同UID Shell强隔离承诺，不擅自新增跨任务持久批准，不把Turbo写成跳过角色、归属或原参数校验。

不读真实.env/日志/live session/assert，不调用付费或真实API、不启动实际Bot/Codex，不安装依赖；不擅自commit/push。临时夹具不得碰真实实例、用户项目或账户。

## 备注

- 开工范围补记：`jobs.py` 为现有作业表补任务/班次属主过滤，进程收尾和持久作业归属仍留 073。审批持久化集中在 `worker_approvals.py` 和同库 schema 迁移，更新 070/071 的版本断言。审批提问复用 071 秘书收件箱，采用独立的权限消息种类。Telegram 和 TUI 复用原审批卡，仅增加 Worker 标识及可选项。

追加审查收口依据：[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)。

对应技术决定：[实施契约](../decisions/032-Worker角色能力与审批作用域.md)。

交付：本卡追加实际修改/命令结果/未验证项，更新STATE并追加相关决定实施记录；需要说明已实现能力时同步用户文档，不重写已完成任务正文或旧决定。把关键不变量落成可重复测试，交Mika独立审查；先报告再由用户决定提交和下一卡。共享接口若调整，在本卡写回实际签名供后卡读取，不能复制一套“活状态”。

### 2026-11-19 执行记录 · 待 Mika 审查

- 基线 `6599e90`。`ToolContext(task_id, sub_id, run_id, task_dir, policy_revision, ...)` 由可信调用方注入 `agent_loop(..., worker=None, worker_hooks=None)` 和 `run_tool(..., worker=None, worker_hooks=None)`。默认 Turbo、不启用沙箱。已有权限引擎仍负责命令和敏感路径底线，Worker 不继承秘书会话许可。模型可见清单与执行端都限制角色。文件工具限制本任务、绑定仓、只读材料/技能，保护私有目录和可信调用方列明的控制路径。作业表记录 task/sub/run 和 call_id，列表、读取、停止按属主匹配。实际进程归属的耐久化、跨进程结果交接及收尾仍由 073 接入。
- `worker_environment(parent, *, include_model=False)` 按白名单生成 Shell 或模型进程环境。Shell 环境也不继承模型 key。默认 Shell 不问 Seatbelt 是否存在，也不套包装。显式选择沙箱时才走可选分支，Worker 显式要求但无法提供时拒绝该次 Shell。秘书原默认、配置和可选分支维持原语义。用户说明已更新权限指南。
- `WorkerToolHooks` 可注入 `current_context(context)` 核对最新选择、`authorize(context, call_id, operation, needs_approval)` 交接审批、`before_effect(context, operation)` 检查受控报告动作、`report(context, call_id, data)` 接入秘书。报告回调身份来自上下文，清单无用户投递工具。审批挂起以 `WorkerApprovalPending(request_id)` 返回给执行器，Agent 循环先为本批调用保存配对结果，停止向模型发新请求。
- 账本从 schema 2 升至 3，保留 070/071 原表并增加 `worker_approvals`。协调器通过 `TaskCoordinator.approvals` 提供 `request(worker, call_id, operation, *, expires_at)`、`complete_old_run(task_id, request_id, *, confirm_exit)`、`approval_for_display(task_id, request_id)`、`decide(task_id, request_id, choice)`、`expire(task_id, request_id)`、`consume(worker, request_id, operation)` 及工具入口 `authorize(..., approval_id=None, ttl=300)`。可信协调器须接完旧作业结果并核实退出才可确认，收件种类为 `permission`。提前到达的决定只保存，退出结算与同任务后继排队原子执行。普通答复不可授权，已暂停或收起任务不新排。消费验证原规范化参数、策略版本、模式、沙箱选择、有效期、代际和后继班。审批界面的 Worker 标识隐藏会话授权选项，Telegram 回调及 TUI 快捷键也拒绝该选项。
- 在临时源码副本、独立 HOME 与现有 uv 环境运行；子进程继承 Python 网络/DNS 拦截，连接探针确认已拦截。三组 Worker 新用例 **19 项通过**。最后一次定向回归 **392 项通过（35.20 秒）**，覆盖 Worker、Runtime、任务账本、现有工具和作业、权限、真实临时 Seatbelt、会话、Telegram/TUI 审批、069 退出、068 长回合和文件多模态。全量 **791 项通过（54.37 秒）**。命令使用 `uv run --no-sync --offline --no-env-file pytest`，目录为临时副本，pytest 临时目录在副本外。
- 一次中间全量出现两项多模态存储用例失败。原因是把媒体存储导入提前后打断了现有注入路径。已恢复在原位置解析媒体存储，相关定向 24 项及最终全量均通过。Ruff、任务卡一致性（82 张）和差异空白检查通过。
- 未启用生产 Worker、实际协调器退场确认或真实 Telegram/TUI 审批投递。默认无沙箱 Shell 测试只证明命令可运行及受管接口归属，不证明系统级目录隔离。未读取真实配置、日志或现网会话，未安装依赖、启动真实 Bot/Codex、调用真实 API 或提交推送。保留已有未提交内容。


### 2026-11-19 Mika 独立审查（北京时间）

- 结论：task-072 本卡无阻断问题，审查通过。未修改业务代码。可信角色/执行端校验、任务与班次作业归属、规范化原参数与策略绑定、原子单次审批消费、暂停/关闭优先均核对；未提前接入生产 Worker。Worker 默认 Turbo、不套沙箱，缺 Seatbelt 不拒绝默认 Shell；秘书原模式和显式可选沙箱保留。文件工具边界不等同于同用户 Shell 的 OS 隔离。
- 本轮独立实测：临时源码副本、独立 HOME、既有 uv 环境与离线网络/DNS审计，原仓全量 791 项通过（56.30 秒）；加强最小子环境的审计继承后，791 项加 8 项临时审查夹具共 799 项通过（53.16 秒）。之后补充真实无害后台 Shell 的审批交接用例，独立专项共 9 项通过（1.97 秒）。专项还覆盖重开 DB 后单次消费、实际 SQLITE_FULL 回滚、双退出确认竞态、执行前暂停/策略收紧、硬链接/模型上下文注入、工具结果配对和 pending_approval 日志。临时夹具未写入本仓库。最初两条临时断言因末尾换行和结构化日志字段取法失败，修正夹具后通过，不涉及业务改动。
- Ruff、任务检查（82 张）和 git diff --check 通过。与上方 Codex 自报的定向 392/全量 791 分开计；本轮未重复该 392 项定向组合。已有真实临时可选 Seatbelt 回归包含在独立全量中。
- 边界：没有真实模型、Telegram 或生产 Worker 验收。审批退出确认仍由假协调器/所属无害 Shell 夹具提供，真实进程与持久作业交接由 073 接入。070 发现的 TUI 偶发退出竞态归因仍未定，本轮通过不等于每次全量稳定。
- 按用户 t1095 持续授权，仅本地提交本卡和必要依据/记录，不推送、不实施 073；保留其它既有未提交规划。
