---
id: task-076
title: 五班并发与同仓公平排队
status: done
depends_on: [task-075]
created: 2026-11-19
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

一件长活不该拦住其它事；最多五班忙，第六班排队，同一份项目只能一件在写，排在前面的同仓任务不能挡住别的项目。

依赖：[task-075](task-075.md)。这是t1090提前编排的实施卡，只有本卡被用户转交才执行；后续卡不自动开工。

## 参考的 OSS 实现

OpenClaw `f77032845` 接纳与执行并发分开，Hermes `1fcc57e6` 容量不足拒绝/排队不能同步回退，AWS积压隔离原则；见能力审计§容量，复用现有Semaphore/锁而不引入调度框架。 证据入口：[生命周期审计](../research/palbot-worker-lifecycle-oss-audit.md)、[能力审计](../research/palbot-background-capability-audit.md)、[进度专题](../research/palbot-worker-progress-design.md)、[控制流程账本](../research/task-067-oss-control-flows.md)。固定版本阅读证据不等于运行验证。

## 如何做（技术实现）

本轮统一口径以[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)为准；旧决定正文保留历史，新契约直接落实在下述规则。

输入：[主设计](../research/palbot-secretary-and-workers-design.md)、[完整路线与共同契约](../research/palbot-background-implementation-roadmap.md)、[决定030](../decisions/030-任务账本与稳定Worker绑定.md)、前卡实际实现及执行记录；当前状态只认STATE。 Worker默认与Shell边界按[038 默认与Shell边界](../decisions/038-Worker默认Turbo且不额外启用沙箱.md)；037旧提议不构成启用条件。

1. 把074阶段单席位扩展到全局最多5个真实未结束run；queued不算运行席位，spawn/握手中需保留预占防超发。每task至多一班，调度选择与DB状态变更由一处协调器序列化，不在五个线程各自猜容量。
2. repo_key由目标仓 git rev-parse --git-common-dir 的绝对realpath归一，同仓不同别名/worktree同键；非Git绑定目录用规范化项目根键。默认资料任务不绑定PalBot仓。仅已选定repo的写入任务占对应席位，释放条件是该run及所属受管作业确实停写；不信Worker自报。席位约束PalBot安排的绑定仓写入，不是OS目录锁；无沙箱Shell任意改别的仓或脱离受管范围不在可强制隔离承诺内。已知/未知受管写入未核实退出时仍不放行。
3. 对可运行候选按入队序FIFO选取，跳过暂时同仓冲突候选，不饿死旧可执行项；有界一次扫描、批量状态更新，不自旋。跨运行代际的旧queued仍需明确继续，不能扩并发时顺便自动续工。
4. 保留本地前台独立执行席位/连接能力与事件循环（服务商额度本身不作保证）：使用每Worker独立client，不能共享一把模型请求锁堵秘书；可复用全局服务限流信息延迟新开班，返回明确排队原因/可查状态，不能容量不足同步在秘书执行长活。不得把队列长度、金额/token或运行时长换成隐蔽硬停。
5. 并发审批/报告/存储沿070写锁、072持久请求队列，任何慢网络不占DB锁；出现锁忙/磁盘满返回失败且不启动未登记进程。Worker异常或停止仍不自动重试下一班。

## 要创建或修改的文件

扩展 `tasks.py` 调度/席位、`task_store.py` 索引/事务和repo键辅助函数，复用073Supervisor。新增 `tests/test_task_scheduler.py`、`test_worker_concurrency.py`；同步主设计阶段限制说明、030/033实施记录、本卡/STATE。

## 验收标准

- 真临时旧班Shell持续写同repo，Worker组长已退出也不能放新班；停旧Shell并确认停写后，仅按资格顺序放行下一个，重复退出回调不双放席位。

- 六件阻塞假Worker：恰5执行1排队，任意结束后按资格启动下一件；秘书同时处理用户消息，不等待五班。
- 同仓别名/worktree只1写，另一repo在队头阻塞后仍能进；普通task不串到PalBot仓；候选变可运行后不被新任务长期插队。
- 迟到退出/重复信号/DB失败不重复释放或泄漏席位，仍有后台作业时不让同仓新班动笔。
- 并发五班报告和两个审批不串run、不覆盖pending；SQLite不跨线程传连接，查询不会卡在假外部网络事务上。
- 定向 `pytest -q tests/test_task_scheduler.py tests/test_worker_concurrency.py`及074/075回归；假限流只延迟启动，不自动杀Worker，不新增隐藏预算。

按路线离线隔离说明，用既有环境 `uv run --no-sync --offline --no-env-file pytest ...`，子进程有限超时/finally回收；另跑ruff、`python3 scripts/check_tasks.py`、`git diff --check`。缺依赖不安装，隔离方案不误伤Mac Seatbelt夹具；实际未测边界写明，不用假API代替真机/真实渠道证明。

## 不要做的事

不做多机/分布式调度、worktree工厂、自动重试或动态扩容；不把最终目标改成一班，不加新硬轮次/金额上限。

不读真实.env/日志/live session/assert，不请求付费或真实API，不启动实际Bot/Codex、不装依赖；不擅自commit/push。只可运行隔离假组件和自己创建的有超时测试子进程。

## 备注

追加审查收口依据：[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)。

对应技术决定：[实施契约](../decisions/030-任务账本与稳定Worker绑定.md)。

完成后本卡追加实现边界、实际命令结果/未验证项、共用接口签名，更新STATE、对应决定实施记录和用户说明；不改写已完成任务/旧决定正文。不在路线另维护一份实时状态。交Mika独立审查后由用户决定是否提交及交下一卡。若需改变既定产品范围先报告；纯工程落地与测试不再推给用户设计。


### 实施范围补记

- 实际调度入口是 `task_notifications.TaskDispatch`。扩为持有五个原单班监督器，由一处选班、预占和停派。Runtime 调整恢复、停服通知与最后关闭 Store 的顺序。tasks/Telegram 按任务和班次呈现排队原因、路由暂停和强停，守住旧按钮的身份。旧单班监督器接口继续供既有运行与测试使用。
- `task_store.py` 在现有账本补规范仓库键及队列索引。迁移活班时无法识别原仓的占用须保留。旧代际执行仍先对账，旧 queued 需要明确继续。迁移断言涉及原有三个账本测试文件。
- 启动许可、进程退出、报告/审批结算沿用 `worker_runtime.py`，只扩认领容量、仓库键与批量停止所需的接口。同步 README 和主设计的阶段现状说明。

### 实施记录

- `TaskDispatch.schedule_one() -> bool` 由单一选择锁执行一次。可用监督器和账本候选分别核对，SQL 从本代际打开的 queued 中按入队序找最早可执行班。启动事务再次校验本任务及 run 的身份、全局容量、仓库和审批，耐久预占后才 spawn。旧 queued 不耗席位，未核实的 starting/running 保留。认领失败不发运行许可，实际 Worker 异常沿原结算规则处理。
- `repository_key(path) -> str` 用 `git rev-parse --path-format=absolute --git-common-dir` 与 realpath。非 Git 取绑定目录 realpath。仓库键仅用于席位，Worker cwd 仍是选定的目录。账本升级为 v6，迁移旧任务和未结束执行，无法辨明的旧绑定占用保守等待。存量任务若原目录已无法核实，显示仓库待核实。普通资料任务继续用独立私有目录。
- `queue_reason(run_id)` 展示容量、同仓、仓库待核实、旧代际或可信端提供的限流等待。可用 `defer_starts_until(deadline)` 延后新启动，正在跑的班及秘书通道继续运行。当前模型 SDK 没有可用的全局额度信号，本卡在夹具里接入假限流。
- `TaskDispatch` 按 run 路由进度、协作暂停和强停，监督器在本班锁内重验任务与 run。模型客户端和工具环境仍由各班的独立解释器建立。Telegram 的 owner 检查、引用与报告方式沿用，列表与单项详情显示各自的状态和队列原因，正式交付继续按原 task/run 关联通知及固定产物。
- `Runtime.stop()` 先关派工，向全部监督器发布停止标志，再断开可用控制连接。原监督器保持 073 的进程回收和停写核对。调度及各班交接退出、账本中已无未核实运行后才关 Store。重启核对旧执行和消息证据，旧授权不自动开工。
- 调度读取接口为 `TaskStore.next_worker(generation)` 和 `TaskStore.active_worker_ids()`。运行控制接口为 `TaskDispatch.progress(task)`、`signal_pause(run_id)`、`force_stop(task_id, run_id)`。原 `WorkerSupervisor.start(...)` 和 `reconcile(run_id)` 保留，`request_shutdown(*, wait=True)` 支持批量停服时跳过暂不可取的单班连接锁。

### 验证结果与边界

- 以 `a8e8dafe38da684c8fdaa5cea79518d35047d8b7` 为基线。既有 uv、临时源码、独立 HOME 和可继承的 Python TCP/DNS 阻断。076 专项 **10 项通过（16.47 秒）**，073–076 关键回归 **103 项通过（97.33 秒）**，其中 **18 项**来自 Mika 的独立临时夹具，仓内全量不计入这些夹具。
- 最终串行隔离仓内全量 **880 项通过（132.08 秒）**。并行一轮 **879 通过、1 失败**，`test_tui_real_idle_completion_and_wake_limit` 退出时找不到已卸载的 `#status-bar`。该用例单独复跑 **1 项通过（0.89 秒）**。保留 070 已有的 TUI 偶发退出竞态未归因说明。早期全量也发现新增假 Telegram 夹具会受其他用例的权限设置影响，已在夹具内设置并恢复独立的 workspace、Turbo 和沙箱开关。
- 六件任务实测五跑一排，秘书在五班阻塞时回答，释放一席自动补班。六份固定成果分别经假 Telegram 对应原任务发送。Git 临时仓验证别名、同一共同目录的 worktree、异仓越过阻塞队头和同仓 FIFO。旧班测试让真实临时 Shell 在旧 Worker 结束后继续写入，在临时账本登记它的所属关系以构造该时序，沿生产停写核验释放席位。另测两个单次审批并发消费、数据库认领失败、重复退出、旧代际不自动接手和停服先于假 Telegram 关闭。
- 检查专项账本登记的 **26 个** Worker / Shell 进程及组号，测试后均无残留。Ruff、82 张任务卡一致性、`git diff --check` 和新增文件余白检查通过。真实 Telegram、模型 API、真实服务商限流和非 Python 命令的系统级禁网未验证。同仓保证限受管绑定任务。保留原工作区改动。077–082 未实施，未提交或推送，待 Mika 独立审查。

### 2026-11-20 Mika 独立审查通过（Asia/Shanghai）

- 基线 `a8e8dafe38da684c8fdaa5cea79518d35047d8b7`。核对 AGENTS、STATE、030/033/036/038 及共用契约和实际差异；既有研究规划、007/024/035、067、077–082 和未读 assert/ 不纳入本卡。主设计只提交 076 阶段现状段落，STATE 只提交本卡焦点与索引。
- 最新源码在临时副本、独立 HOME、既有 uv 与继承至精简 Python 子环境的 TCP/DNS 阻断下，隔离全量 **898 passed（154.88 秒）**，含 **880 项仓内＋18 项既有独立夹具**。073/074 及 075 三轮修复的独立复现全部通过。076 仓内专项 **10 passed（17.14 秒）**，属于全量子集；新增本卡独立对抗 **3 passed（6.24 秒）**，不在这轮 898 内。
- 新夹具通过并发十次调度验证仅五个 starting 预占、登记时 PID 均为空，放行后真实启动五个 Worker。旧 Worker 退出而已登记的真实临时写入子进程继续写时，五席仍满、第六班不执行；核实子进程退出后仅补一班，重复核对和旧 run 强停不会打新班。独立写入子进程使用 Python，并由夹具登记所属作业关系；不是通过生产 run_shell 创建。仓内另有真实 /bin/sh 写入时序和假 Telegram 六任务交付验证。
- 另独立验证启动线程创建失败不遗留占用且后续候选可运行；模拟旧运行身份未知阻止绑定仓写任务，但允许资料任务使用剩余席位。手工故障记录无真实 PID，不对其发停止信号。源码核对事务认领、Git common-dir 键、有限 FIFO 跳过冲突、逐 run 控制及停服后 Store 最后关闭。
- 仓内 Ruff（排除临时审查夹具）、82 卡 check_tasks、diff 和新增文件余白检查通过。提交前再校验精确暂存树的任务卡一致性。原 HEAD、空 index、工作树状态及允许读取的 dirty 文件哈希在追加审查记录前均与初始快照一致。
- 最终只读核对 179 个临时数据库中的 **148 个真实 nonce Worker PID 和 12 个关联作业 PID**，均无存活。证据与独立夹具保存在 `/Users/zzp/palbot-076-review-jdmuasyd`，不纳入仓库。未访问真实 .env/log/live session/assert、真实 API/Bot/Codex 或运行实例，未安装依赖。Python 审计不等于全命令 OS 禁网；真实模型、Telegram 和服务商限流未验证。保留 070 TUI 偶发退出竞态未归因，本轮全量通过不代表永久稳定。不实施 077，仅正常本地提交、不推送。
