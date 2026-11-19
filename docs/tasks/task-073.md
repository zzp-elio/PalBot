---
id: task-073
title: 单班Worker受控执行与Shell归属
status: done
depends_on: [task-072]
created: 2026-11-19
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

先在隔离夹具里证明一班能真正做事、报告并收尾，其受管命令在工人离开后仍被追踪并收尾；下一卡才把它接到用户派工。

依赖：[task-072](task-072.md)。本卡是t1090提前编排的一张，只有用户明确转交才编码，不能顺手执行后续卡。

## 参考的 OSS 实现

Pi p2 `d57c2d2` 边界发信/报告，DeepSeek原型 `8c32a9d` 执行席位与原执行者收结果，OpenCode `893e8dc` 后台归属；不照搬对话结束就新建卡。见生命周期审计与主设计§6/9。 证据入口：[生命周期审计](../research/palbot-worker-lifecycle-oss-audit.md)、[能力审计](../research/palbot-background-capability-audit.md)、[控制流程账本](../research/task-067-oss-control-flows.md)。本轮复用固定版本阅读结果，不声称运行过参考项目。

## 如何做（技术实现）

本轮统一口径以[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)为准；旧决定正文保留历史，新契约直接落实在下述规则。

输入：[主设计](../research/palbot-secretary-and-workers-design.md)、[完整路线与共用契约](../research/palbot-background-implementation-roadmap.md)、[决定033](../decisions/033-受控Worker执行与停止.md)及前卡实际API/执行记录；STATE是唯一当前状态。 Worker默认与Shell边界按[038 默认与Shell边界](../decisions/038-Worker默认Turbo且不额外启用沙箱.md)；037旧提议不构成启用条件。

1. 实现内部Worker入口与父进程Supervisor，使用新解释器subprocess+私有socketpair、启动nonce/run身份。禁止用open_runtime/instance_lock、秘书main历史或fork后继承client/锁；独立初始化本任务client、上下文、072工具、会话writer（沿主设计 `~/.palbot/workers/<sub_id>.jsonl`，引擎writer负责写入，受控文件工具不开放该路径；默认无沙箱Shell不具OS级禁止修改保证）。工作目录不改变父进程；模型和socket收发不阻塞主事件循环，控制接收与模型工具执行独立。
2. IPC采用有长度/大小上限的JSON帧、协议版本/消息ID/序号，父端匹配存活run和nonce；消息落071Store再ACK，断线重投幂等。spawn→握手→父端持久确认归属/席位→许可执行；失败或超时启动只失败不自动重启。普通指令走边界消息，force/shutdown走独立可读控制，不排在模型结果后。
3. 单班适配agent_loop：显式注入tools/check_inbox/TurnControl/report收集。note继续，正式question/delivery/stopped请求受控结束；保留已开始调用结果，未执行调用有明确配对。区分reported_delivery/awaiting_input/stopped/failed/interrupted/limit_reached/completed_no_report，exit0或普通正文不是交付。默认max_rounds=None沿028，显式配置结束不能误记成功。
4. Shell及转存输出的spool绑定task/sub/run/call与进程启动身份/组；先登记获准再exec，close_fds避免继承IPC。结果回原run，模型暂空闲但有作业保留run/席位。结束型报告先pending_report耐久保存，未收完作业不最终结算；普通return有作业继续在原上下文接结果，显式轮数预算按整班累计。审批/普通问题可先存待问内容，但先自然等已有测试完成或由Worker主动用所属工具收尾，再退出/正式发布给秘书；等待的是作业不是用户，不空转模型。作业/结果处理期间协作控制仍可触发同班收尾。结果用071耐久交接，ACK前不按五分钟TTL删；秘书原ShellJobs亦回秘书且保持正常工具/额度行为。
5. 普通停止保存pause/close意图、排收尾prompt，给Worker所属作业stop工具，保留清理/报告能力；不自动调用TurnControl.cancel。闲置不唤醒。只有实际进程/所属作业都收完才ended/释放；单纯stopped消息先记候选。force_stop/后端正常退出/父IPC失联能独立cancel并TERM→有界KILL→reap受控组。具体信号等待是工程参数，不是协作静默升级，勿加自动无进展超时。
6. 持久记录run/组/启动身份供恢复；组长先退仍跟组，PID/PGID复用不能误kill，身份无法核实保留占用、待查证。父退出不能只依赖Worker finally；断连应急路径能停自己组，父端仍在时接管，未确认不放新写入者。Worker默认Turbo且不套沙箱，最小环境及受管作业归属不等于目录隔离；对任意脱离受管范围/恶意同用户进程不保证可追踪、停止或拦截写入，身份未知仍不得谎报已停或贸然放席位。隔离夹具能启动fake-client的内部入口，但本卡不给用户delegate接上执行器。

7. Runtime.stop开头就幂等关调度/新工具启动闸门，向Supervisor发停服程序清理请求，后台清理独立于Telegram关闭推进；不要只在Runtime.close里调用。Store直到已进行交接/报告恢复与受控作业停写核对后才关闭。普通任务pause仍按协作提示，不能把停服路径强停偷换成普通暂停。
8. 本卡同时输出最小只读现场快照（stage=request/tool/waiting_jobs/ended、当前tool/job标签、最后活动、last_checkpoint_id）；074直接可用，ended+needs_input显示“这班已结束，等你答复”，作业仍活不得这样显示。079才补最近交流/输出尾部/提醒，不重造快照。
9. 恢复时先处理已ACK pending_report：确认原run/组退出、报告及固定字节有效后一次结算；不能一见旧run就覆盖为interrupted。签收后崩溃属于报告对账，不是重跑agent_loop。

## 要创建或修改的文件

- 新建 `src/palbot/worker_main.py`、`worker_runtime.py`、`worker_protocol.py`（职责允许小幅合并，不能另建完整PalBot后端）。
- 扩展 `jobs.py` 的归属/耐久结果适配、`agent.py` 单班返回契约和TaskCoordinator，保留秘书原Shell行为。
- `tests/test_worker_process.py`、`test_worker_jobs.py`、`test_worker_loop.py`与临时子进程夹具；033/019顶部局部替代记录/本卡/STATE。

## 验收标准

- 假Telegram.close永远等barrier，调用runtime.stop后Worker先收到程序停止并停止写入，必要回执仍可入库；解除barrier后最终关Store，无close之后再写库。
- fake模型阻塞/测试运行/已结束待答三场景最小快照准确、上次checkpoint可查；保存checkpoint不结束run。
- 提交前/ACK后结算前/结算后通知前三崩点按071对账；有后台测试的审批不遗弃作业，批准撞退出不复活旧run、不重复执行。

- 真新解释器加载fake模型/工具，验证无主锁/主历史/TG启动，Worker进程PID不同；前台假tick在其模型阻塞时继续运行。socket断帧/超大帧/错误nonce拒绝，消息ACK前后断线不重复结算。
- >55工具回合正常正式交付、50轮后显式取消、无report正常返回、配置上限结束、模型/工具失败各有正确outcome及tool_result配对，不引入隐藏硬限或新无限错误重试。
- 后台Shell完成结果仍回原run；推进假时钟越过旧TTL，未交接输出不删；已有secretary Shell回归。
- 协作停止先让fake Worker读提示/调用自己的job-stop/保存stopped，再确认退出；阻塞未读只标正在停止。另测force与父断连、组长先死/忽略TERM/子孙持续写，所有测试自建进程、设置超时、finally回收，确认停止后计数文件不再增长。
- 定向：`pytest -q tests/test_worker_process.py tests/test_worker_jobs.py tests/test_worker_loop.py`；Mac夹具必须临时HOME/无网络，不能给真实PalBot或任意PID发信号。

定向pytest在既有环境按路线隔离说明用 `uv run --no-sync --offline --no-env-file pytest ...` 执行，子进程均有超时。另跑ruff静态检查、`python3 scripts/check_tasks.py`、`git diff --check`。缺环境不安装，未测边界如实写，不拿mock声称真实API验收。

## 不要做的事

不向用户开放未接完安全闸门的Worker，不自动续工/重试/升级强停；不把杀模型当杀Shell，不把退出码0当delivery，不改变最终五班目标。

不读真实.env/日志/live session/assert，不调用付费或真实API、不启动实际Bot/Codex，不安装依赖；不擅自commit/push。临时夹具不得碰真实实例、用户项目或账户。

## 备注

- 开工范围补记：修改 `runtime.py` 接入独立的停服通知；任务账本新增受管进程及结果回执表，并同步旧版本测试断言。增加内部 Shell 看守入口，命令执行前必须等父端登记许可，断连时由看守回收自己的进程组。恢复对身份不明的组只保留占用，不凭旧 PID 发信号。
- `tools.py` 让前台工具取消复用所属作业的关闭方式，`task_artifacts.py` 提供查询已签收报告的回执，供私有通道重投时核对。
- `task_messages.py` 的持久会话交接返回已写入的记录，供执行器直接带入模型，无需扫描会话找回本次追加。

追加审查收口依据：[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)。

对应技术决定：[实施契约](../decisions/033-受控Worker执行与停止.md)。

交付：本卡追加实际修改/命令结果/未验证项，更新STATE并追加相关决定实施记录；需要说明已实现能力时同步用户文档，不重写已完成任务正文或旧决定。把关键不变量落成可重复测试，交Mika独立审查；先报告再由用户决定提交和下一卡。共享接口若调整，在本卡写回实际签名供后卡读取，不能复制一套“活状态”。

### 实施记录

- 基于 `690dd9b`。SQLite 在原库迁到版本 4，新增 `worker_executions`、`worker_jobs` 和 `worker_report_calls`，沿用 070 的 task/sub/run、071 的消息和报告、072 的执行权限及审批。
- `WorkerSupervisor.start(worker, *, model, environment, max_rounds=None, approval_id=None, entrypoint=..., import_path=None)` 只接受当前代际的可信 `ToolContext` 和已排队班次。生产调用方后续须显式传入已解析的模型名及允许传递的凭据/端点；离线夹具以 `entrypoint` 和 `import_path` 注入假组件。进程以 `run_id`、nonce 和 PID 握手，父端持久登记并许可后才初始化本班客户端；协作提示与程序停机分别走耐久收件箱和独立控制通道。
- `pause(worker, *, close=False, message="")` 保存任务意图并通知现有班；空闲时只写意图。已签收正式报告、还有作业时，稍后收到的暂停仍可触发同班清理，原报告继续按停写证据结算。 `force_stop(run_id)` 和 `request_shutdown()` 关闭控制租约，由 Worker 和 Shell 看守回收受管进程；父断连也触发该路径。退出检查取不到无写入者的证据时，保留占用，恢复不向记录里的旧 PID 发停止信号。
- `snapshot()` 返回当前班最近观测的阶段、标签、活动时间、上次检查点、停止提示及最终状态，查询无需唤醒 Worker 或浏览 JSONL。 `job_results(run_id)` 读取原班已核实停写的作业结果及保留输出。Worker 的后台结果在 SQLite 待交接，持久写入原会话后确认；完整字节保存在私有结果目录。原秘书 Shell 的入口、通知与额度机制继续沿用旧分支。
- `TaskMessages.write_history(...)` 现在返回带来源标识的已持久记录；`TaskArtifacts.report_receipt(task_id, report_id)` 用于查验同一报告重投。正式报告在固定成果持久化后签收，监督器确认原进程和所属作业停写，才调用 071 对账结算。 `reconcile(run_id)` 和 `recover()` 只检查已登记事实；旧审批记录保留，不作为当前代际开班授权。
- `Runtime.stop()` 入口先关新班启动闸门并通知 Worker，Telegram 后续关闭可以独立推进。 `Runtime.close()` 等监督器收尾，随后关闭账本；若监督线程异常超出等待时限，保留账本供尚在执行的交接写入和下次对账。

### 实际测试结果

- `uv run --no-sync --offline --no-env-file pytest -o addopts='' -q`：最终 Mac 隔离副本全量 **817 项通过（67.31 秒）**。同样条件下，Worker、回合、作业、退出、任务交接及权限相关定向回归 **135 项通过（34.67 秒）**。另在外层 Seatbelt 系统级禁网下单跑 `tests/test_worker_loop.py`，**10 项通过（11.59 秒）**。
- 假模型在 56 次工具调用之后第 57 次模型请求正式交付，另在第 52 次请求阻塞时取消；检查结果配对、显式上限、模型和工具失败、普通返回、检查点跨班和等答复快照。
- 真受管 Shell 验证后台结果回原班、假时钟超过原 TTL 后仍保留输出、协作停止、正式报告签收后的协作收尾、父断连、命令组长退出后回收忽略 TERM 的后代、身份未核实仍留同仓占用。审批早于旧班退出仅排一班，恢复旧代际审批不排班。报告三处中断重复对账无重复结算，假 Telegram 关闭受阻时先停 Worker。
- `uv run --no-sync --offline --no-env-file ruff check . --no-cache`、`python3 scripts/check_tasks.py`（82 张卡）和 `git diff --check` 通过。交 Mika 独立审查。

### 验证范围与未验证项

- 使用既有 uv 环境、临时源码副本、独立 HOME、假模型及新解释器；Python 测试、Worker 和看守进程继承出站及 DNS 审计钩子。固定 Shell 夹具只做本地文件操作或等待。另试 Mac 外层 Seatbelt 全局禁网，探针确认禁用 Python 审计后本机 TCP 仍被系统拒绝、私有 socketpair 可通。外层 Seatbelt 同时拒绝执行系统自带的 setuid `/bin/ps` 和嵌套运行 Seatbelt，导致专项 9 项、全量 30 项因该环境限制失败。受管 Shell 回收和秘书 Seatbelt 回归使用前述可继承 Python 阻断重测；没有取得所有非 Python 子进程都处在系统级禁网下的完整全量结果。
- 真子进程退出、进程组停写和文件写入在 Mac 夹具中核对；脱离受管组的进程和系统级故障未验证。
- 正式报告三处中断通过构造耐久边界状态验证，父连接丢失使用真子进程突然退出；未在真实 Telegram、真实 SDK 服务或生产实例上执行。Worker 显式选用 Seatbelt 的系统行为此次没有端到端实测。
- 本卡完成 Worker 会话/作业/报告的交接及恢复对账。SQLite 的完整请求尝试、每个工具效果回执与通知确认链仍按路线 R6 由 074/077/078 接线和验收。真实用户派工、同 Git 仓身份跨路径/工作树归一及五班调度均待各自任务卡。

### Mika 复审返修

- 范围仅包括监督器启动/停服交错和成果读取权限。更新 `worker_runtime.py`、`task_artifacts.py`、`tests/test_worker_process.py` 及同卡、STATE 和决定 033。成果复制复用 Worker 已有文件边界，并在 071 冻结文件的入口检查规范路径。
- 修复前隔离复现两项缺口：登记中到达的停服被清掉，Worker 启动假模型、受管 Shell 继续写临时文件；本任务仓库包含自定义 Worker 私有目录时，`read_file` 拒绝的人工会话记录仍被成果报告签收。新增正式回归在修复前分别复现这两项失败。
- 停服、清除上一班强停状态和发出执行许可共用一个短临界区。停服信号在等待登记结束前落定；握手后发许可前重新检查。两条屏障用例分别在登记和握手处触发 `Runtime.stop()`，让假 Telegram 关闭保持阻塞，验证无假模型请求、无作业记录及临时文件写入，并在解除阻塞前完成退出核对。
- 父端先补齐可信上下文中的 Worker 目录、固定成果目录、任务数据库及 WAL/SHM，再将同一个上下文用于子端工具和父端报告。冻结文件时按已登记工作目录解析绝对路径，复用 Worker 文件边界及安全底线，再以禁止跟随符号链接的方式打开普通、单链接文件。报告读取权限仍限该报告的成果范围。回归覆盖自定义 Worker 私有目录与绑定仓库重叠、显式保护的文件和目录、项目私有目录、相对逃逸、符号链接及硬链接，并核对正常相对成果能保存为检查点和固定交付，工作文件随后覆写也不影响交付字节。
- 使用临时源码副本、独立 HOME、现有 uv 环境和可继承的 Python 网络/DNS 测试钩子。独立探针证实按 Worker 环境白名单组装的测试子进程拒绝连接和 DNS 调用。受管 Shell 夹具只做本地操作；系统级全进程禁网仍有本卡前述 macOS 限制。真实 Telegram、真实 API 和生产派工未测试。
- `uv run --no-sync --offline --no-env-file pytest -o addopts='' -q` 同条件下，073 专项 **29 项通过（24.53 秒）**，相关回归 **138 项通过（37.04 秒）**，最终全量 **820 项通过（65.63 秒）**。最初副本漏复制 `config.example.toml`，配置模板测试失败；补齐示例文件后，模板单测和全量复跑都通过。
- `ruff check . --no-cache`、`python3 scripts/check_tasks.py`（82 张卡）和 `git diff --check` 均通过，另查新增文件余白。保留在途修改，未实施 074、未提交或推送，交 Mika 复审。


### 2026-11-19 Mika 独立复审（北京时间）

- 结论：073 两处返修均经独立复现验证，当前本卡无阻断，复审通过；Mika未修改业务代码。复用上轮夹具但替换为本次新源码，启动登记期间并发停服后，`stopping=True/_stop=True/finished=True`，假模型未启动、无后台写入；受保护的另一 Worker 记录经 read_file 与报告成果通道均拒绝，未生成对应交付。仓内新增的登记/握手屏障及显式保护路径、目录、符号/硬链接与正常固定成果回归也独立执行通过。
- 本轮实际命令：既有uv、`--no-sync --offline --no-env-file`，临时源码副本/独立HOME/继承的Python网络与DNS审计；`pytest -o addopts= -q -s tests/test_review_073.py` 四项通过（3.86秒），`pytest -o addopts= -q` 共824项通过（71.86秒，820仓内用例+4临时独立夹具）。另外两项夹具验证真实ACK先于退出、closed意图/固定第一版字节保留与唯一结算，以及最小Python子环境审计继承。复用的旧假客户端首次在报告正确拒绝后仍重复请求导致夹具超时，更新假客户端正常收尾预期后上述专项和全量通过，未更改生产实现或默认轮数。临时夹具不入仓。
- Ruff、82张任务检查、`git diff --check`通过；提交前另检查精确索引任务与静态检查。Codex自报073专项29、相关回归138、全量820及前次系统级禁网10项，不与本轮独立824项混记；本轮未另跑其定向组合或外层Seatbelt禁网组合。
- 限制：未调用真实模型/TG/API，未启动生产实例；Python审计的子进程继承不等同所有非Python命令的系统级禁网。默认Turbo/不额外沙箱不变，不承诺任意脱管进程或OS目录隔离。070的TUI退出偶发竞态仍未归因，一次通过不代表每次全量稳定。生产派工与完整请求/效果回执接线留074；未实施074。
- 按用户t1095持续授权，仅本地提交已审查073及必要依据/记录，不推送，原无关dirty保留。
