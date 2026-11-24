---
id: task-086
title: V1统一TUI与Telegram入口并退役旧任务协议
status: done
depends_on: [task-085]
created: 2026-11-24
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

最后把新任务链接到用户实际使用的TUI/Telegram，并删除旧生产依赖，避免“组件测试可用、聊天入口不开工”。按[R2](../PalBot-Secretary-Worker-V1-Backend-Design-r2.md)完成全链验收和新库切换说明，不实际切用户运行环境。

## 参考的 OSS 实现

复用[控制流程证据](../research/task-067-oss-control-flows.md)：OpenMausBot `7117517` 的 `server/runtime/runtime.ts`（入口提交与运行调度分离）、Hermes `1fcc57e6` 的 `tools/delegate_tool.py` / `tools/delegate_tool_dispatch.py`（父回合边界接结果）。版本、具体片段见该研究OM2/OM3和HE各节，本地根 `/Users/zzp/zzp/oss-ref/`。媒体格式直接复用PalBot现有队列/分篮子组装与相关测试；Telegram长轮询、游标边界沿R2 §8及§17.3已有官方证据，不再另造通道架构。

## 如何做（技术实现）

1. 依赖084、085完成，按R2 §8、§11、§14–16统一入口：交互TUI与TG共用任务Runtime，不再仅TG装scheduler；`--history/--history-file`继续纯只读，不创建Runtime/客户端、不加载秘密环境、不持主锁。没有远程TUI/socket订阅或第二后台服务。
2. TG鉴权后将外部输入与游标接统一消息表，复用_queue_incoming/_receive_in_order、媒体原子落盘和现有多模态输入组装。后文不能越过同一普通队列前面的preparing图片；失败提示后放行，直接控制不被媒体/模型阻塞。原生reply供秘书理解，不是旧问题/审批路由。
3. 秘书最终答复先保存历史，外发只按R2有限、可取消、当前进程重试；分段不重发已确认前缀，unknown重试可能重复如实接受；不重启补发。复用安全文件发送、格式化与临时快照，不保留持久Outbox。
4. 逐项删除旧生产路径：25表初始化/迁移与SQL、旧handoff/attempt/effect、control_task/report/审批/固定版本/持久告警/旧外发。通用历史、文件、进度、取消、日志底层保留；旧任务卡/决定正文不改写。旧按钮/被取消命令说明不再支持，不能静默换成开工。
5. 按R2 §14提供简短切换说明：未来用户授权停旧实例/核停写、完整备份旧SQLite、独立路径初始化空五表、保留历史/媒体/配置/用户文件，不导入任何旧任务或待办。开发测试从空库起步；正常启动遇错误schema报错，不自动清空。不执行真实备份、切库、安装或服务管理。

## 要创建或修改的文件

- `src/palbot/runtime.py`、`telegram.py`、`telegram_inbox.py`、`__main__.py`、`cli.py`、`tui.py`，以及现有input/wire/媒体/用户发送模块的必要接线，不重写它们。
- `task_schema.py`、`task_store.py`及旧`task_artifacts.py`、`task_outbox.py`、`worker_approvals.py`等退役依赖；残余调用按实际列清，不保留兼容框架。
- 新建 `tests/test_v1_entrypoints.py`、`tests/test_v1_workflow.py`；调整TUI/TG/readonly/信号/媒体与旧协议测试。明确退役测试及被何种新场景替代，不靠删除有效断言掩盖回归。
- `README.md`、`docs/testing.md`、`docs/guide/06-background-workflow.md`、必要现有部署说明、本卡与STATE。R2不擅改，确需其他文件先备注。

## 验收标准

- 假TG/假模型经生产入口、真实临时Worker/Shell连续完成：派工→立即闲聊→Worker求助/结果→秘书处理→补充/同任务续做→停止；TUI具等价任务能力。核task/sub/run归属和文件结果，不把fake脚本当真实NLU已验。
- 重复输入、媒体准备/正文顺序、reply元数据、有限发送失败、旧按钮说明符合R2。保留原交互输入/取消/秘书现有审批行为，history无环境/客户端/Runtime/锁/写入，退出viewer不关后台。
- 新库首次打开/重复打开/真实重启queued流程通过；旧历史加载不生成待办，新命名空间不冲突。主实例锁/TERM及TG.close阻塞时先停Worker/作业，Store最后关。
- 扫描新运行时无旧表生产读写/旧View/报告审批Outbox依赖；五张应用表，不把sqlite_sequence算业务表。新库路径由既有配置/入口约定落地，不另建配置体系或--config。
- 在隔离源码副本、独立HOME/DB和假组件下运行084–086专项、相关通用回归及合理隔离全量；所有自建子进程finally回收并保留PID见证；ruff、check_tasks、diff --check通过。记录真实pass/fail/skip、退役旧测试的替代依据，不借历史测试数字宣称本轮通过。
- 人工真实TG/模型/TUI体验另列短清单，默认未执行，须用户选择会话并授权后再做；真实切换/长期在线不以离线测试冒充。

## 不要做的事

不做旧库迁移/双写、持久Outbox、模型请求恢复、复杂材料授权、一次性助手、上下文压缩、Docker/daemon或启动项变更。不读真实.env/配置秘密/日志/会话/任务库/assert，不启真实Bot/模型/TG、不装依赖、不碰运行实例。保留默认Turbo、Worker无额外沙箱/无隐式轮数限制及秘书原有显式权限选择。不在验收前半部署，也不自动备份/覆盖用户文件。

## 备注

这是本次R2路线末卡，不自动建后续卡。各卡可逐步本地实现/形成提交，但本轮交接不自行commit/push，完整链路经Mika审查及用户另行授权后才真实切换。完成在本节追加 `### 执行记录`：实际入口/接口、测试命令数字、旧模块与测试退役范围、进程清理、人工未验及切换边界；同步STATE后交Mika。

2026-11-24 已获准实施 086。基线为 `bac46a0e12d618a7ae1fa5310db5773cc95e481d`，085 已审查。增列 `agent.py`、`jobs.py`、`task_messages.py`、`task_notifications.py`、`tasks.py`、`tool_context.py`、`tools.py`、`worker_main.py`、`worker_runtime.py`、`worker_progress.py`、`worker_shell.py` 以拔除旧报告、回执、审批和 Shell 装配依赖。受控普通文件读取移至 `output.py`，供进度、Shell 和发送临时副本复用。复用 `telegram_media.py` 下载已持久化的媒体描述。清理覆盖已退役协议的测试，迁移仍适用的文件、进程、媒体和工具断言。

增列测试脚本 `scripts/test_background_workflow.sh`，将默认演练指向 V1 并补齐全量夹具与进程见证。

### 执行记录

- `open_runtime("tui" | "telegram" | "cli")` 构造同一五表后端。入口仍使用既有实例锁和初始化、退出顺序。任务通过 `Runtime.v1_tasks` 和 `Runtime.connect_workers()` 进入原协调器与监督器。秘书与所有 Worker 使用同一个 `SharedShellJobs` 实例；前者直接调用，后者通过原有 IPC 运行。交互 TUI 与同进程 Telegram 共用会话，未改变只读 `--history` / `--history-file` 的独立入口。
- 两个交互入口共用 `Runtime.task_command()` 的 `/tasks`、`/task <任务ID>`、`/task_stop <任务ID> <班次ID>` 语义。Telegram 用 `TelegramInbox.receive()` 耐久接收，停止调用 `V1TaskCoordinator.stop_from_channel()`，以具体班次为目标，执行意图、去重记录和游标一起提交，提交后通知原监督器。旧任务按钮或命令显示退役说明。秘书自己的审批仍使用现有授权模式。
- Telegram 后续轮询从已提交前缀继续。媒体描述先登记为 `preparing`，下载完成并安全存储后才发布为 `pending`。相册保留独立来源键、按首个成员的位置及媒体顺序公开。网络下载最多两次，永久错误或最终失败登记为 `failed` 并放行后文。引用存必要来源和摘要，组装模型请求时加入摘要。普通外发队列上限 64，按片段最多三次，短退避，429 等待上限 8 秒，终止时取消。图片明确因尺寸被拒才改用文件模式，重试读取同一临时快照。网络超时最终可为送达未知。完整答复先存 JSONL，`run_result` 仍耐久进入秘书 Inbox 并作为输入处理。
- 库默认 `~/.palbot/tasks-v1.sqlite`。选定错误结构时报错并保留文件，旧库路径、旧会话、媒体及文件留在原处。切换步骤见[后台任务指南](../guide/06-background-workflow.md#从旧库切换)。TUI 的最小防护在分派迟到 `TurnUpdate` 前检查状态栏是否仍挂载，已用卸载再投递确定性覆盖，085 原自然触发时序仍未定位。

#### 退役清单与对应验证

删除 `task_artifacts.py`、`task_outbox.py`、`worker_approvals.py`。去掉旧 25 表初始化和迁移、旧 Store/View、handoff/attempt/effect、旧 Worker report/审批/固定交付版本与持久告警、Telegram 持久 Outbox 及旧收件表和命令。保留原会话读取、回合内工具配对、秘书自身审批、通用文件和媒体、日志、进度预览、受管作业和进程清理。

| 退役测试文件（名称省略 `tests/test_` 与 `.py`） | V1 后仍有效的断言 |
| --- | --- |
| `task_store`、`task_migrations`、`task_tools`、`task_followups`、`task_messages`、`task_control_races`、`task_recovery` | `test_v1_store` 核对精确五表、错误库拒绝、事务去重和后继绑定。 `test_v1_inbox`、`test_v1_runtime` 核对历史写入/中断和不重放旧工具。 `test_v1_worker` 核对关闸、停写、排队、未知身份与重启。 |
| `background_workflow`、`worker_e2e`、`worker_concurrency`、`worker_loop`、`worker_effect_boundary` | `test_v1_workflow` 和 `test_v1_worker` 用实际临时 Worker/Shell 核对入口全链、同任务续做、五席与同仓互斥、保存和关闸、超过 50 轮及停止。 |
| `task_artifacts`、`task_retention`、`task_notifications`、`worker_monitor`、`worker_approvals` | 固定版本、签收、旧任务授权及告警测试随协议退役。 `test_worker_progress`、`test_v1_jobs`、`test_worker_jobs` 保留进度输出边界、脱敏、身份、链接和输出生命周期断言。 `test_worker_tools`、`test_worker_sandbox`、`test_tui_approval`、`test_telegram` 验证角色、受控文件和秘书审批。 |
| `task_outbox`、`telegram_durable_outbox`、`telegram_task_controls` | `test_v1_entrypoints`、`test_telegram`、`test_user_message`、`test_user_file` 核对已确认前缀、限次与未知结果、取消、临时快照、安全拒绝以及与游标同事务的精确停止。 |
| 同文件内退役旧 fixture 的 `task_scheduler`、`worker_process`、`worker_jobs`、`worker_progress`、`worker_tools`、`telegram_durable_inbox` | 保留 Git 路径别名/worktree 归一、畸形 IPC 帧、一般日志与文件边界、Telegram 下载地址和原子落盘失败断言。 V1 的真实进程测试覆盖错误 nonce、启动前停手、Shell 属主与停写，入口测试覆盖 Telegram 关闭受阻时先停作业。 |

#### 隔离验收

- 最终 `sh scripts/test_background_workflow.sh tests` 共 837 通过、0 失败、0 跳过，用时 90.34 秒。3 条警告均为 PTB `RetryAfter.retry_after` 的类型弃用提示。全量 PID/PGID 见证存于 `/private/var/folders/6c/p2f4zfhd5j7623ts8sskzvl80000gn/T/palbot-workflow.GHWtiHPy/guard/pids`，354 条子进程启动记录、164 个新进程组，退出后与当前进程表核对为 0 残留。隔离 `ruff check .`、`python scripts/check_tasks.py`、工作区及新增文件的 `git diff --check` 通过。等待 Mika 独立审查。
- 084–086 与通用定向回归共 189 项通过，另用最终媒体与入口/全链专项复跑 37 项通过，计数互有重叠。用 `sh scripts/test_background_workflow.sh` 传入 V1 七组测试及 Runtime、Telegram/媒体、Worker 进度、信号、历史查看、TUI 审批、Shell、正文和文件投递测试。首轮全量为 827 通过、8 失败，暴露原 CLI 测试里的固定作业号及旧 Telegram 发送断言。改为核对实际返回的作业 ID、明确失败与送达未知的区别，保留进程清理、重试上限、片段和工具调用配对断言。修正后全量 836 项通过，随后增加超时后收到拒绝的用例并把支持的媒体类型切到生产收件路径。
- 隔离夹具只使用已有 `.venv`、临时源码、HOME、任务库、会话、假 Telegram/模型/转写。实际启动受控 Worker、Shell 和重启夹具子进程。覆盖真实 Task/sub/Run 关系、Worker 自然结论触发秘书处理、工作中闲聊、原 Worker 续做、实际停写、重启保留合法 queued、正在处理的旧记录不重放、历史查看退出独立、错误结构拒绝及旧库保留。
- 未验真实聊天与模型对含糊意图的判断、联网收发与转写、实际延迟和长时间在线，以及真实切换、备份与启动项。对应人工步骤已写入后台指南。旧库和真实数据未打开，运行实例未操作。任务原文及原有其他未提交文件保留，交接工作区不暂存、提交或推送。

### Mika 独立审查（2026-11-24，Asia/Shanghai）

- 086 范围通过，R2 三卡重构实现及离线验收完成。现场 HEAD 为085 `bac46a0e12d618a7ae1fa5310db5773cc95e481d`，Codex未提交；审查未代修业务代码。核对统一生产 Runtime/Inbox/协调器/SharedShellJobs、TG来源与游标事务、媒体队列/直接停止/引用、有限可取消发送、真实临时Worker/Shell结果经秘书处理、同任务续做、停写/重启、五席同仓、只读history与关闭顺序；静态扫描仅五张建表，无退役模块生产导入或旧SQL/迁移/View/报告审批Outbox路径。旧协议测试退役与通用断言迁移按本卡清单核对，不为测试总数保留废协议。
- 独立隔离全量 **837 passed / 0 failed / 0 skipped，90.97s**；定向 **255 passed / 0 failed / 0 skipped，63.27s**（重叠）；均有3条PTB RetryAfter类型弃用警告。ruff、工作树86卡/精确候选85卡一致性、工作树及候选staged diff --check通过。
- 新增仓外审查反例最终 **2 passed，1.68s**：图片准备挂起时直接stop真实Worker及Shell，内部run_result仍实际唤秘书且后文不越过图片；本地忙时TG输入与回复归属不串入口。首次专用夹具1过1失败为审查误把被停止Worker输入写成handled，按R2改为interrupted并增加秘书结果handled断言后通过；只改临时测试，原失败留证。085迟到TUI回调已用挂载检查最小处理，卸载后投递的确定性回归与原用例本轮均通过，不声称原自然时序原因已定位。
- 白名单公开源码/资源副本、独立HOME/DB/历史及已有uv离线环境；未装依赖、未读实际.env/秘密配置/真实日志会话/任务库/assert内容、未触运行实例。测试见证523个PID/296个自有新会话组无活动残留，229公开路径保护核对无并发变更。仅本地精确提交086，其他既有dirty/未跟踪规划及STATE余项保留；未push/绕hooks/启动Codex/新增后续卡。
- 真实模型对含糊意图的NLU、真实TG/语音/终端体验、长时间运行未验；实际停旧实例、备份、切新库及服务操作均未执行，下一步人工试用/切换须用户另选会话和授权。本卡为末卡，不自动部署。详细报告与实际测试证据见审查机 `/workspace/palbot-086-review-20261124/`。
