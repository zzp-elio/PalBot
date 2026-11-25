---
id: task-088
title: 两类Worker工作环境与无文档硬门禁启动
status: done
depends_on: [task-087]
created: 2026-11-24
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

当前模板未给首卡，却要求Run/卡链接才能执行或自然交回；指定已有目录也被平台文档约定干扰。本卡完成能独立验证的环境准备与执行链，不把“启动好环境”拖到后卡。截图的唯一失败原因仍未核实，不据此改无关功能。

依据[工作环境与秘书主管设计](../PalBot-Worker-Workspace-and-Secretary-Control-Design.md)和[决定040](../decisions/040-Worker工作环境与秘书主管控制.md)。建卡基线 `d2a58734bd45e5fbdb6b140c0bf46c94b9278b99`；实施时先核实际HEAD/status/diff与前卡执行记录，不猜dirty归属。

## 参考的 OSS 实现

复用[四项目控制流程核查](../research/task-067-oss-control-flows.md)的版本、绝对路径和原文证据，不重复全仓调研；参考根 `/Users/zzp/zzp/oss-ref/` 只读：
- OpenMausBot `7117517`：OM2/OM3 的 validate/canStart→run、OM1/OM4 的原任务追加与结果回接；借鉴执行事实与主管处理分层，不照搬其恢复状态。
- Comma `66ab3dc`：CM1/CM2 的前台组织与执行分工；不引入其额外调度层。
- OpenClaw `f77032845`：`docs/tools/subagents/tool-reference.md:260–300,510–545`（OC2/OC3），受理、投递与完成不同；不能把回执说成已完成。
- Hermes `1fcc57e6`：`tools/delegate_tool.py:552–668`（HE1/HE2），明确派生/控制的参数和返回；不照搬线程池、同步回退或恢复框架。
只复用这些已核实机制；两类目录和秘书初始化正文是本项目已讨论的产品选择，不伪称上述项目都有同样接口。

## 如何做（技术实现）

### 两种目录与一次初始化（设计§4–5、§6.1）
- 第一次delegate：省略repo_path→系统新分配；明确提供→已有目录，包括空目录、非Git目录。保留repo_path名称，不加mode，不用目录内容猜来源。核真实目录/访问错误，不试写资格文件、不做平台文档检查。
- delegate新增可选字符串agents_md/progress_md；message复用首卡正文。秘书负责AGENTS长期约定、初始进度和首轮行动，程序只分配/落盘。可选仅是遗漏时简短默认兜底，不要求特定章节/链接/Run行。已有目录模式不需要这两字段，误传按设计返回清楚组合错误，不能覆盖用户文件。
- 新目录首个可调度queued出现之前，独占创建task_dir，写AGENTS.md、PROGRESS.md、docs/tasks/task-001.md。初始化写失败不登记受理/queued；保留自然错误。重复请求沿用既有去重，新增正文纳入参数一致性；续做/重启/调度重试不覆盖原文件。接受登记前极端中断的有限孤立目录，不造清扫/恢复协议。
- 已有目录只创建内部task_dir归属，不往workspace写平台模板；cwd/相对路径实际指向它，有既有AGENTS则遵循，无则按message工作。机器ID/真实路径在启动上下文注入，不混入人工正文要求。

### 文档软约定与目录真实身份
- 删除WorkerDocuments.check_work/check_final等文档格式gate及对应repair/因缺卡拒绝最终答复的路径；可以保留初始化所需小函数，不以“软检查”换名阻挡。
- 真实权限/目录执行错误照常返回；普通写、受管Shell、无正文/异常与自然结果仍按既有loop/进程结算。Worker可正常结束说缺材料，不因缺文档阻断run_result唤秘书。
- 新登记内部repo_path统一为实际workspace（托管即task_dir），repo_key沿用canonical目录/git-common-dir机制；来源看原始首次入参而非归一后值。旧null按task_dir解析，不迁移/重初始化，调度身份不能漏互斥。
- delegate/send回执及get明确task_dir/workspace_path，沿用真实task_id/sub_id/run_id/message_id/status等；仅是事务快照，queued≠running。history_path和多作业扩展留090。

### 本卡就补准确模型说明
同步delegate新增字段的schema描述、必填/可选/省略语义及两类目录效果；系统简明告知秘书新环境三份正文的责任、已有目录只给启动要求。不要提前承诺089权限/重绑或090历史能力已可用；后卡按接口增量补齐。

## 要创建或修改的文件

- src/palbot/tasks.py、task_store.py、worker_documents.py、worker_main.py、worker_runtime.py、worker_tools.py：按职责完成初始化/软约定/cwd/身份与回执；实际函数以当前源码为准。
- src/palbot/tools.py、agent.py：本卡新增参数/初始化说明与Worker角色提示；必要v1_runtime.py装配仅限此契约。
- tests/对应v1_store/v1_runtime/worker_documents/worker_tools/worker_runtime及task_tool_guidance；用现有假模型与受控进程夹具。可删除退役文档格式断言，但保留实质通用回归。
- 本卡、STATE必要状态。确需其他文件先在备注说明范围理由，不随手清理无关模块。

## 验收标准

- [x] 用实际注册schema/假客户端确认agents_md/progress_md为可选字符串，原必填/默认不误变；真实新建的三文档正文在首个Worker动作前可读，首卡等于message，省略时简短兜底而不gate。
- [x] 受控真实临时Worker+Shell+假模型证明新目录可执行→自然交回→秘书同Inbox处理；删掉/缺少PROGRESS/任务卡或Run链接仍能执行并自然求助，不回旧repair。
- [x] 明确已有空/非Git目录和已有自定义文件目录均不init/改写平台文档；Worker实际cwd/相对读写正确，初始化前后未授权用户文件不变。
- [x] 可控初始化I/O错误不给成功/可调度queued；已有目录误传初始化参数不覆盖；重复delegate/续做/重启不覆盖秘书或Worker后改正文。
- [x] 真实目录回执可再get；托管目录再被指定为已有目录、Git同仓及旧null行仍按同一身份互斥，原五席/同Task/停写与工具call-output配对相关回归无非预期变化。
- [x] 本卡新增说明只承诺当前完成能力；返回queued不能宣称已运行，正文求助的completed不能误称用户目标已完成。

### 测试边界与命令

只运行本卡变化相关的隔离回归（使用仓库现有隔离脚本/现有uv，不机械全量），并执行隔离 `ruff check`、`uv run --offline --no-sync --no-env-file python -I scripts/check_tasks.py` 与 `git diff --check`。先读现有隔离脚本确认白名单含必需公开builtin Skill资源，不加载真实用户资源；命令不满足隔离就不直接对真实HOME运行。离线假模型/真实临时进程证明接线与行为，不证明真实模型NLU/终端/TG体验。

## 不要做的事

保留现五表/五秘书任务工具、统一Inbox、稳定Worker进程、SharedShellJobs唯一执行管理者、五席/同Task/同工作区互斥、停写确认和任务级重启。不得新增迁移、Outbox、请求级恢复/重放、自动重试/巡检器、复杂材料许可、额外沙箱、一次性助手或隐式轮数限制。不强制result.md，不以文档格式阻断执行/求助。不改未涉及的R2/旧卡正文，不扩大为全局权限或提示工程平台。

保护所有既有dirty、未跟踪规划和index；不读写assert/、.env/真实配置秘密、用户技能、真实日志/会话/任务库，不操作现有实例。只使用现有uv环境的白名单源码/公开资源临时副本，独立HOME/DB/历史，离线假模型/渠道；受控临时Worker/Shell设时限并finally清理，仅核对自建PID。不安装依赖、不启动真实模型/TG/Bot、不部署/切库。

## 备注

2026-11-24（Asia/Shanghai）：用户t1200批准依已讨论方案安排实施卡。本轮Mika只建卡，不实施。依赖前卡done且完成独立审查后，方可按用户转交的一卡提示词实施。

完成后按实际情况更新本卡/STATE；备注追加变更、真实接口、逐项验收、测试命令与pass/fail/skip、未测事项和临时进程清理证据。现有测试因取消要求需调整时解释原因，保留通用权限/工具配对/取消回归，不为过旧断言恢复文档gate。完成交Mika独立审查，保留工作区，不commit/push、不自动实施下一卡或启动Codex。

2026-11-24 已按用户授权认领 088，实际 HEAD 与建卡基线相符。增列 `src/palbot/tool_context.py`，用于移除仅供文档校验的参数包，并保留文件变更前的班次许可检查。

### 执行记录

- `delegate_task` 新增可选字符串 `agents_md`、`progress_md`。省略 `repo_path` 时独占创建任务目录，将两份正文及 `message` 原样写入 AGENTS、PROGRESS、首卡，成功后才受理首班。遗漏的两份说明各用简短起点兜底。明确传已有目录时只准备内部材料目录，含空目录和非 Git 目录，误传初始化字段会报错。写入失败不登记，数据库提交前中断仍可能留下未登记的目录。原调用去重包含两份正文，重复、续做和重启都不写回初始化文档。
- `delegate_task`、`send_worker_message`、`get_task` 返回实际的绝对 `task_dir` 和 `workspace_path`。调度沿用同任务、五席、实际目录和 Git common-dir 互斥。旧 `repo_path=NULL` 用原 `task_dir` 作工作区并按实际目录核算互斥。工作目录确实缺失或重定向时如实失败，不自动重建。未改五表或版本。
- 删除 Worker 文档资格 RPC、收尾校验和补写重入。Worker 按可信启动上下文获得身份和路径，Shell cwd、文件相对路径使用实际工作区。保留本地文件变更前的班次许可、工具权限、作业属主与确认停写。自然回复或求助继续经 `run_result` 唤起秘书；缺文档、旧格式和没有 `result.md` 均不阻断。秘书与 Worker 提示及五工具说明同步当前接口。
- 按卡验收覆盖首次 Worker 动作前的三个原样正文、缺省兜底、删除文档后相对读写与实跑 Shell、已有空目录及自定义文件保留、I/O 失败无 queued、同请求并发去重、续做与重启保持文档、旧 null 和同仓占位、停写与工具配对。离线假客户端捕获模型可见参数和工作流，测到的是接线与程序事实。

最终隔离定向回归 **158 通过、0 失败、0 跳过**，用时 39.21 秒。3 条警告来自既有假 Telegram 限流用例的 PTB 类型弃用提示。首轮专项 22 通过、4 失败，四项共用的测试夹具漏填停写结算原因。随后定向回归 156 通过、1 失败，目录移除夹具引用了未导入的名字。修正夹具后 157 项通过，再补旧 null 目录的真实临时进程重启用例并作最终复跑。原文档格式拒绝断言由缺文档仍可执行和交回的用例替代，保留权限、停止确认和空终稿断言。

```sh
sh scripts/test_background_workflow.sh tests/test_v1_store.py tests/test_task_tool_guidance.py \
  tests/test_v1_worker.py tests/test_v1_jobs.py tests/test_v1_workflow.py \
  tests/test_v1_entrypoints.py tests/test_v1_runtime.py tests/test_v1_inbox.py \
  tests/test_task_scheduler.py tests/test_worker_tools.py tests/test_worker_sandbox.py \
  tests/test_worker_process.py tests/test_worker_progress.py tests/test_agent.py \
  tests/test_tools.py tests/test_skills.py
uv run --offline --no-sync --no-env-file ruff check .
uv run --offline --no-sync --no-env-file python -I scripts/check_tasks.py
git diff --check -- . ':!assert'
```

- 在白名单源码与公开内置 skill-creator 资源副本、已有 uv 环境、独立 HOME/DB/历史中运行。ruff、90 卡一致性、工作区及新增文件的差异检查通过。最终见证在 `/private/var/folders/6c/p2f4zfhd5j7623ts8sskzvl80000gn/T/palbot-workflow.v9FwbMzn/guard/pids`，共 219 条自建进程启动记录、80 个新进程组，核对无残留。
- 未跑全量或真实模型、Telegram、Bot。真实模型行为、真实用户目录和部署体验未验，真实实例未操作。已有工作区改动、未跟踪规划和索引均保留，等待 Mika 独立审查。

### Mika 独立审查（2026-11-25，Asia/Shanghai）

- 审查通过，无实质阻断。实际基线HEAD仍为 `d2a58734bd45e5fbdb6b140c0bf46c94b9278b99`，Codex未提交；本卡新增正文参数、目录初始化、旧null/同工作区身份与去文档gate均已按范围核对，089权限/停稳重绑和090 JSONL/多作业为后卡，不提前验收。
- 现有uv、195项白名单公开源码/资源（含builtin skill）、独立HOME/DB/历史及IP/DNS审计阻断下，独立运行执行记录中的16个相关测试文件：**158 passed / 0 failed / 0 skipped，40.11s**，3条既有PTB弃用警告；隔离ruff、90卡一致性与工作区diff检查通过。
- 另在隔离副本写2条审查反例，**2 passed / 0 failed / 0 skipped，0.09s**：独立DB连接证实三正文已落盘而首班尚未发布；已有目录移动后重放原调用只返回既有回执，不重初始化。审查专用测试不进入仓库。
- 受控真实临时Worker/Shell与假模型证实缺文档仍能读写、运行并自然求助/交回秘书loop；原停写许可、结果边界、五席/同Task/同仓与任务级重启相关回归通过。221条自建PID见证/80个新进程组均无存活；未读取真实环境/用户技能/会话日志/任务库/assert，未触运行实例、安装依赖或启动Codex。
- 正常本地窄提交，不push、不跳hooks；只纳入088代码测试/本卡及040与设计必要基线，STATE和决定索引从HEAD精确抽取，089/090卡、083及其他规划保持工作树。为提交树自洽，设计/040中的未来卡链接在候选索引中仅保留文字，完整工作树不覆盖；候选提交树另做任务/链接检查。证据在审查机 `/workspace/palbot-088-review-20261125/`。
- 未机械全量，未验真实模型NLU、Telegram、用户终端或部署/切库体验；离线通过不等于秘书已学会主管判断。

### t1203需求更正补记（2026-11-25，Asia/Shanghai）

上文完成记录、测试数字和77f4ecd审查结论保留为当时事实，不改写提交。本次复核发现“已有目录误传合法agents_md/progress_md就报组合错误”是助手增加的门槛，并非用户要求。现按[041](../decisions/041-秘书工作环境需求溯源与精简.md)改为忽略正文、不初始化/不覆盖/不拒绝，交089返修最小修正源码与对应断言。088其余目录准备、去文档gate、互斥/停写与旧null兼容不回滚。
