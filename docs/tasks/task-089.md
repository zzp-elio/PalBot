---
id: task-089
title: 秘书业务目录检查纠偏与原目录续做（精简返修）
status: done
depends_on: [task-088]
created: 2026-11-24
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

用户t1203要求去掉助手自行扩展，而不是推翻秘书检查/补材料/指挥Worker。原089虽由Codex按旧卡标done，但尚未Mika验收/提交；现退回返修，不把旧336项开发测试声明当精简后的通过。只完成[设计§0、§4、§6](../PalBot-Worker-Workspace-and-Secretary-Control-Design.md)及[041](../decisions/041-秘书工作环境需求溯源与精简.md)的纠正，保留真正有依据的能力。

实际基线 `77f4ecddf96288d682eb63ec109f6c457fe74402`；先读HEAD/status/diff/index及088记录，不猜dirty归属。

## 参考的 OSS 实现

复用[四项目控制流程核查](../research/task-067-oss-control-flows.md)的版本、绝对路径和原文证据，不重复全仓调研；参考根 `/Users/zzp/zzp/oss-ref/` 只读：
- OpenMausBot `7117517`：OM2/OM3 的 validate/canStart→run、OM1/OM4 的原任务追加与结果回接；借鉴执行事实与主管处理分层，不照搬其恢复状态。
- Comma `66ab3dc`：CM1/CM2 的前台组织与执行分工；不引入其额外调度层。
- OpenClaw `f77032845`：`docs/tools/subagents/tool-reference.md:260–300,510–545`（OC2/OC3），受理、投递与完成不同；不能把回执说成已完成。
- Hermes `1fcc57e6`：`tools/delegate_tool.py:552–668`（HE1/HE2），明确派生/控制的参数和返回；不照搬线程池、同步回退或恢复框架。
只复用这些已核实机制；两类目录和秘书初始化正文是本项目已讨论的产品选择，不伪称上述项目都有同样接口。

## 如何做（技术实现）

### 删除原Task换目录，不影响普通send

- 删除send_worker_message新增repo_path：tools.py的schema/description，tasks.py的send参数/路径转发及run_tool的send专属处理，task_store.py的send元数据/active重绑拒绝/UPDATE repo_path、repo_key分支。
- send恢复只用task_id/message沿原消息归属、当前班/唯一后继、去重、notify逻辑追加要求，工作目录首次派工确定。不新增隐式换目录、cwd字段、改名参数或替代迁移机制。
- 保留delegate.repo_path及其真实目录解析；共享`_repo_argument`若仍服务delegate就保留。不整文件还原，不误删TaskFileScope、is_task_directory或088目录/身份逻辑。

### 对088作一处小纠正：已有目录误传正文不阻断

- agents_md/progress_md仍是可选字符串，新目录秘书应认真写、漏填少量默认；message复用首卡。
- 明确已有目录时合法正文参数即使传入，也忽略它们，不初始化/不写已有AGENTS或PROGRESS，不因这个组合报错；保留正常类型/非空必要参数和真实路径/执行错误校验。
- 改掉task_store.delegate现有“指定已有目录时不能传正文”的分支和相应测试断言；不撤销088其余实现，不改写它的历史测试与提交。

### 保留最小秘书业务文件能力与三层用法

- 保留已登记task_dir普通业务材料的read/write/edit合理适配，以及既有Shell执行入口；可信目录来自协调器/账本，不接收模型自报授权根。业务文件检查/补材料不依赖目录重绑。
- 保留用户manual/沙箱/敏感底线及必要后台数据保护，不白名单整个~/.palbot，不造新的授权状态/票据/数据库/权限平台，也不承诺任意脚本被完美隔离。
- 让秘书知道：拿真实目录→按需看进度/产物/diff→补材料或发提醒→send原目录原Task续做→读结果决定交付/继续/询问。普通补材料不用停；亲改Worker正在编辑的冲突文件时先协调、必要时停稳。不是每次全扫描或固定先list/get。
- system讲职责与2–3个正常完整场景；工具description讲何时用/效果/回执；真实schema每字段讲填法/默认/可选。删换目录例子；维持queued≠running、stopping≠停完、send授权执行、completed可能求助与可信ID/通知非授权边界。
- 公开JSONL只读兜底仍留090，不提前做；多job聚合计划已删除，不在089/090添加。

## 要创建或修改的文件

- `src/palbot/tasks.py`、`task_store.py`、`tools.py`、`agent.py`：删重绑/更新说明/兼容已有目录误传正文；保留delegate和原send生命周期。
- `runtime.py`、`tool_context.py`、`security.py`的本卡业务材料适配原则上保留，若需最小改动先说明，不以精简为名重做权限。
- `tests/test_v1_store.py`：去重绑专属断言，补send不改目录、已有目录合法正文忽略且不覆盖；保留原消息/停止/互斥/088回归。
- `tests/test_v1_worker.py`：混合的主管闭环测试保留read/write/edit/Shell→原目录send→结果真实唤秘书部分；只去跨目录行为，不整段删除有价值验收。原stop/结果/重启回归保留。
- `tests/test_task_tool_guidance.py`、`tests/test_tools.py`：send恢复无repo_path、十五字段说明实际可见、业务能力/现有模式边界。不要重写无关测试。
- 本卡/STATE执行状态；必要设计说明仅按041同步。090只更新规划，不实施源码。

## 验收标准

- [x] 实际注册send只有task_id/message，不再有重绑字段；普通send在当前班/后继仍正确，Task/Worker/task_dir/workspace始终不因send改变，无新的隐式迁移。
- [x] 初派已有空/非Git/自定义文档目录且误传合法agents_md/progress_md仍受理；已有文件字节不变、不补平台模板；新目录三正文/简单漏填兜底与续做不覆盖仍通过。
- [x] 隔离秘书在default可read→write/edit普通已登记业务文件→用受管Shell核对→send原Task继续，运行中非冲突补材料不必先stop；保留明确用户权限/沙箱/敏感边界。
- [x] 受控临时Worker+假模型证明缺材料自然交回→秘书查真实目录并补文件→原目录续做→第二次run_result被秘书实际处理。不要为了制造换目录而设计场景。
- [x] 模型实际instructions/五任务工具schema可见，原13+agents_md/progress_md共15字段准确；不宣称未实现090历史读取或多job聚合。
- [x] 已有停止确认、同Task/同目录/五席、旧null、Inbox/工具配对相关回归不被删减破坏；测试变化说明取消了哪些旧需求，而非把原本失败藏起来。

### 测试边界

只做变化相关隔离回归、ruff、`uv run --offline --no-sync --no-env-file python -I scripts/check_tasks.py`和`git diff --check`，不机械全量。使用既有uv、白名单公开源/资源（含builtin skill）临时副本及独立HOME/DB/历史，假模型/渠道，受控临时Worker/Shell设时限finally清理。不安装依赖，不读真实秘密/用户技能/日志会话任务库/assert，不碰运行实例。不把假模型接线当真实NLU验证。

## 不要做的事

保留现五表/五秘书任务工具、统一Inbox、稳定Worker进程、SharedShellJobs唯一执行管理者、五席/同Task/同工作区互斥、停写确认和任务级重启。不得新增迁移、Outbox、请求级恢复/重放、自动重试/巡检器、复杂材料许可、额外沙箱、一次性助手或隐式轮数限制。不强制result.md，不以文档格式阻断执行/求助。不改未涉及的R2/旧卡正文，不扩大为全局权限或提示工程平台。

保护所有既有dirty、未跟踪规划和index；不读写assert/、.env/真实配置秘密、用户技能、真实日志/会话/任务库，不操作现有实例。只使用现有uv环境的白名单源码/公开资源临时副本，独立HOME/DB/历史，离线假模型/渠道；受控临时Worker/Shell设时限并finally清理，仅核对自建PID。不安装依赖、不启动真实模型/TG/Bot、不部署/切库。

## 备注

2026-11-25（Asia/Shanghai）：t1203纠正生效。当前blocked表示等待Codex按本卡精简返修，不是权限/架构待用户选择。用户转交后认领doing，完成再交Mika；当前源码尚含待删分支，本文不代表已修。

本卡完成记录必须区分“旧范围开发声明”和“本次精简后实际测试”；写真实变更、接口、命令及pass/fail/skip、未测事项和进程清理，完成交Mika审查，不commit/push、不自动下一卡或启动Codex。保留所有无关dirty/index，不整卡回滚，不reset/rewrite088提交。

2026-11-25 按修订卡认领返修。实际 HEAD 与交接基线一致，工作区和索引已留存核对快照。

## 历史执行记录（旧范围，非本次验收）

以下原文保留Codex此前按旧卡完成了什么、如何测试；其中重绑行为与336通过数字不是新合同通过，不作为继续实施重绑的要求：

### 执行记录（2026-11-25，Asia/Shanghai）

- `send_worker_message(task_id, message, repo_path=…)` 的 `repo_path` 是可省略字符串，省略保留绑定，显式 null、空值或不存在的目录会报错。相对路径从秘书工作区解析。无活动班时，与调度认领共用原写事务，原子更新 `repo_path/repo_key` 并登记指令。排队班可复用，已认领或未确认停写时整次拒绝。原 Task、Worker、材料目录和历史沿用，回执给实际 `workspace_path`。新参数纳入原去重，重放只读取当前回执快照。目标目录不初始化、不搬素材。
- 秘书的 read/write/edit 通过协调器核对真实登记的 `task_dir`，default 只免普通业务材料写入的私有目录审批。保留 manual、启动文件审批、沙箱、凭证和后台私有路径限制。外部绑定目录仍按原权限处理。测试覆盖未登记私有目录、链接和自定义库/会话路径。Shell 沿用原工作区、审批、作业属主与 SharedShellJobs，检查直接出现的受保护路径。已启用沙箱但 Seatbelt 不可用时拒绝执行。任意脚本的实际访问仍取决于现有审批与沙箱。
- 实测写事务回滚、同键重放及改参拒绝、调度认领竞争、五种活动状态拒绝、目录和 Git worktree 互斥。真实临时 Worker 测到停稳后重绑排队后继，旧 stop 重放仍针对原班。失效目录在原班结算为 failed 后可修绑定续做，旧班保持失败。
- 假秘书经真实工具读取草稿、补写和修订材料、用真实临时 Shell 核对，再带 `repo_path` 续做。原 Worker 在同一历史下开启新班，Shell 的实际 cwd 和相对成果路径都落在新目录，原草稿和目标目录已有约定保留。第二条 `run_result` 实际进入秘书回合，秘书读到成果后交付。模型请求验证了实际注册的五工具、可选字段、可信目录用法、冲突修改与停稳说明，以及 Worker 角色边界。未加表或工具，未实施 090 的 JSONL 和多作业能力。

最终隔离定向回归 **336 通过、0 失败、0 跳过**，51.62 秒。3 条警告来自既有假 Telegram 限流用例的 PTB 类型弃用提示。首轮专项 80 通过、2 失败，修正隔离假会话路径和 Worker 写入回执断言后，第二轮 81 通过、1 失败。最后一处断言改为验证同一历史保留两班实际正文，另在请求快照验证两班运行 ID，因为启动上下文未写入历史。扩展回归首次自定顺序 334 通过、2 失败，两个 Agent 测试受前序权限测试残留的工作区状态影响。以原 HEAD 在隔离环境复跑 `tests/test_security.py tests/test_agent.py`，177 通过、同 2 条失败、0 跳过。最终按仓库默认文件顺序通过，保留了对应断言。

```sh
sh scripts/test_background_workflow.sh tests/test_agent.py tests/test_jobs.py \
  tests/test_runtime.py tests/test_security.py tests/test_skills.py tests/test_task_scheduler.py \
  tests/test_task_tool_guidance.py tests/test_tools.py tests/test_v1_entrypoints.py \
  tests/test_v1_inbox.py tests/test_v1_jobs.py tests/test_v1_runtime.py tests/test_v1_store.py \
  tests/test_v1_worker.py tests/test_v1_workflow.py tests/test_worker_process.py \
  tests/test_worker_progress.py tests/test_worker_sandbox.py tests/test_worker_tools.py
uv run --offline --no-sync --no-env-file ruff check .
uv run --offline --no-sync --no-env-file python -I scripts/check_tasks.py
git diff --check -- . ':!assert'
git diff --check --cached -- . ':!assert'
git diff --no-index --check /dev/null docs/tasks/task-089.md
```

- 测试脚本使用已有 uv 环境、白名单源码及公开内置资源副本、独立 HOME/DB/历史和 IP/DNS 审计。ruff 与 90 卡一致性在独立副本通过。工作区、索引及新增卡均无差异空白错误。最终隔离副本与工作区 11 个变更源码/测试文件逐字节相同。原索引、已有其他修改和未跟踪规划已按开工快照核对，HEAD 保持交接基线。
- 最终进程见证在 `/private/var/folders/6c/p2f4zfhd5j7623ts8sskzvl80000gn/T/palbot-workflow.qwW8K1Ny/guard/pids`。395 条自建启动记录、151 个新进程组，按 PID 和组核对无残留。前两轮专项、首次扩展回归和基线复现也已核对，无残留。
- 未跑全量或真实模型、Telegram、Bot、用户终端及部署体验。假模型仅验证请求装配、工具接线和运行行为，真实模型的主管判断未测。工作区保留待 Mika 独立审查。

## 本次精简返修执行记录（2026-11-25，Asia/Shanghai）

- `send_worker_message` 恢复两个模型输入 `task_id` 和 `message`，运行时沿用原当前班、排队后继、去重与通知逻辑。删除目录更新、重绑状态检查、参数描述及专属测试。补充验证新分配目录和用户已有目录在排队、运行及后继阶段都沿用派工时的 Task、Worker、材料目录和工作目录。停止确认、旧 null 和同目录/同仓占位回归保留。
- `delegate_task` 的已有目录模式接受并忽略合法的 `agents_md` 和 `progress_md`，忽略的正文也不参与去重。仍校验参数类型和真实目录。已有空目录及有文档的非 Git 目录通过真实临时 Worker/Shell 验证，原文逐字节保留，平台模板没有补写。新目录的三份正文、缺省兜底和可信目录回执继续通过。Worker 缺文档时仍可执行并自然交回。
- 保留原业务文件权限适配和 Shell 管理。隔离验证了活动班期间可补独立材料、指令实际进入该班，以及缺材料自然交回后，秘书按真实目录查草稿、读写材料、经 Shell 核对、在原目录续原任务并处理第二次 `run_result`。权限专项继续覆盖 manual、沙箱、敏感路径和作业属主。
- 真实模型请求装配核对五工具共 15 个字段，保持现有单项作业输出。没有接入 090 的公开 JSONL 读取或多作业聚合。

本次最终隔离定向回归 **325 通过、0 失败、0 跳过**，47.73 秒。3 条警告来自既有假 Telegram 限流用例的 PTB 类型弃用提示。首轮 323 通过、2 失败、0 跳过。一条提示词断言随文案调整后通过，另一条为 `test_tui_real_idle_completion_and_wake_limit` 偶发读到不同的末条历史，最终整组复跑通过。该 TUI 用例在原基线单独复跑 1 通过、0 失败、0 跳过，本次未定位偶发时序。ruff 初次发现一处超长测试行，换行后通过。

```sh
sh scripts/test_background_workflow.sh tests/test_agent.py tests/test_jobs.py \
  tests/test_runtime.py tests/test_security.py tests/test_skills.py tests/test_task_scheduler.py \
  tests/test_task_tool_guidance.py tests/test_tools.py tests/test_v1_entrypoints.py \
  tests/test_v1_inbox.py tests/test_v1_jobs.py tests/test_v1_runtime.py tests/test_v1_store.py \
  tests/test_v1_worker.py tests/test_v1_workflow.py tests/test_worker_process.py \
  tests/test_worker_progress.py tests/test_worker_sandbox.py tests/test_worker_tools.py
sh scripts/test_background_workflow.sh tests/test_jobs.py::test_tui_real_idle_completion_and_wake_limit
uv run --offline --no-sync --no-env-file ruff check .
uv run --offline --no-sync --no-env-file python -I scripts/check_tasks.py
git diff --check -- . ':!assert'
git diff --check --cached -- . ':!assert'
git diff --no-index --check /dev/null docs/tasks/task-089.md
```

- 基线单项在原 HEAD 的白名单归档副本运行。所有测试使用现有 uv、公开内置资源副本、独立 HOME/DB/历史和 IP/DNS 审计。ruff、90 卡一致性、工作区及索引差异、新卡空白检查均通过。无关已有改动、未跟踪规划和索引按返修前快照核对保留。
- 最终 PID 见证在 `/private/var/folders/6c/p2f4zfhd5j7623ts8sskzvl80000gn/T/palbot-workflow.u7ZnkfBr/guard/pids`。364 条自建启动记录及 148 个进程组均无存活。首轮及基线单项的进程也已核对，无残留。
- 未跑全量，未测真实模型的主管判断、真实 Telegram、Bot、终端及部署。旧范围执行记录原样保留。工作区待 Mika 独立审查，未暂存、提交或推送。

## Mika独立复审（2026-11-25，Asia/Shanghai，t1205）

结论：按041精简后的089通过，按standing仅本地正常提交、不push；不代表090或真实模型/渠道已验。

- 已核send只有task_id/message，普通消息/后继/通知与088一致，无改名重绑；get/live_progress未增多job聚合。已有目录合法agents_md/progress_md忽略且不参与去重，不写/不覆盖，正常类型和真实路径校验保留。
- 17个相关模块仓库回归308通过、0失败、0跳过；包含真实临时Worker+假模型的主管查草稿→read/write/edit补材料→受管Shell核对→send原Task原目录续做→第二run_result秘书实际处理。权限manual/沙箱/敏感底线、088三正文/无文档gate/同目录/席位/停止/旧null相关回归均保留。
- 另2条审查自建反例最终通过：额外repo_path/workspace/cwd不能经send改目录/账本；已有目录同operation_id忽略正文内容不同仍幂等且原AGENTS字节不变。临时反例初版漏jobs、随后漏可信operation_id的夹具错误已修正，仅改审查副本，未代改仓库源码/测试。
- 首轮模块顺序为267过/2失败/0跳，两条agent测试只chdir而前面的旧tools测试遗留全局WORKSPACE；用HEAD三例最小顺序对照得到1过/2同样失败，证实基线已有测试顺序问题。正常仓库模块顺序308项均过，不将其隐瞒或当089新增阻断。
- ruff在白名单公开副本最终通过；初扫带入自建反例格式问题，已只格式化自建文件。任务一致性/候选提交树/相对链接/diff检查另见审查收据。全部测试使用现有uv、独立HOME/DB/历史、公开builtin资源、假模型/渠道、IP/DNS审计；自建进程均已退出。
- 没有机械全量，没有真实NLU/TG/Bot/终端/部署/切库验证；不继续实施090。完整独立证据在box `/workspace/palbot-089-review-20261125/`，保留旧范围与此次返修开发声明，数字不混算。
