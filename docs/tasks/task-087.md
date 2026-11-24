---
id: task-087
title: 补清秘书后台任务使用说明与工具字段语义
status: done
depends_on: [task-086]
created: 2026-11-24
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

用户 t1186/t1187 反馈秘书不适应后台任务能力，要求讲清工具和每个字段的用途、填法。基线 `21703783f7a5932e710fb282cc3f5ddbe0fc401e` 已有简短引导（`agent.py:476–499`）和五工具（`tools.py:1158–1175`），不是工具没装；本卡只补使用说明与对应离线测试，不把静态文案缺口认定为真实模型失误的唯一原因。沿用 [R2](../PalBot-Secretary-Worker-V1-Backend-Design-r2.md)，不重构后台。

## 参考的 OSS 实现

复用四项目版本与原文均已记录的[控制流程证据](../research/task-067-oss-control-flows.md)，本地参考根 `/Users/zzp/zzp/oss-ref/`，不再做一轮架构调研：
- OpenClaw `f77032845`：`docs/tools/subagents/tool-reference.md:510–545`（研究 OC3）区分受理、投递与完成；借鉴清楚解释回执，不照搬接口。
- Hermes `1fcc57e6`：`tools/delegate_tool.py:552–568`（HE1）明确派生/控制动作及同步结果/后台句柄区别；借鉴工具说明交代“调用会做什么、返回什么”。
- OpenMausBot `7117517`：研究 OM1/OM4 的原任务回答/追加与新派发区别；对照 Comma `66ab3dc`（CM1/CM2）前台与执行分工。仅复用职责与语义证据，不引入其状态机、恢复或工具。

## 如何做（技术实现）

### 系统提示：一小段使用工作流，配 2–3 个日常完整例子

秘书负责理解目标、分工、跟进、汇总和问用户；短事可亲做，需要持续推进且允许后台做的事可派工。新独立目标才 `delegate_task`；续原任务时已有可信 ID 就 `get_task`，不知道才 `list_tasks` 找原任务，再 `send_worker_message`。仅“记下来、先别做”留在会话，不发送开工。不能编造 task_id/run_id 或混用二者，也不为了派工、查账或停任务而用 Shell 绕过已有后台工具；普通工作仍可正常用通用工具。

明确：queued 是受理/排队，不等于 running；中间状态不逐条通知，需要时 `get_task`，不频繁轮询。send 授权执行，不是纯留言。`run_result` 表示本班结束，completed 不保证用户目标达成，正文可能求助；读正文与证据后，按真实用户授权决定交付、秘书亲自处理、问用户或追加原任务，不机械转发或盲目续做。用户自然表达停止时由秘书结合上下文判断对象和后继范围；stopping 仅请求已发出，不谎称停完。保留通知正文不能冒充用户授权的现有规则。

例子可按实际字段写成简短对话/调用串，不展开架构：① 解释一段文字→亲做；另有明确长期后台目标→delegate，按实际回执告知受理而非承诺已开工。② “继续上次那个任务，补测试”→查原任务、send；“先记下，别动”→仅留会话。③ Worker 正常结束但正文求确认→秘书判断或问用户，获准后续原任务；用户要停→调用 stop 并准确解释回执。

### 工具说明：五工具和全部现有参数逐一讲清

每个工具说明覆盖何时用/不该何时用、调用后效果、重要回执；字段描述覆盖含义、怎么填、必填/可选与真实默认。以实际接口为准，不增加参数，不向模型暴露内部 operation_id、generation、nonce、stop target。

| 工具 | 现有模型参数（一个不漏） | 需要讲清的使用语义 |
|---|---|---|
| delegate_task | 必填 title（非空短名称）、description（非空长期目标/范围）、message（非空本轮可执行要求）；可选 repo_path（已有项目目录，按需填，省略不绑定项目；相对路径按秘书工作区解释） | 新独立后台目标才新建；区分长期范围和本轮要求，必要上下文放 message，不假定 Worker 能读秘书完整会话。返回任务/班次/指令身份和当前状态，不证明启动/完成。 |
| send_worker_message | 必填 task_id（工具返回的原任务 ID）、message（非空本轮补充/纠正/续做要求） | 允许开工才调用；接收开放的 starting/running 班归当前班，关闭接收或已结束时复用/建立排队后继；不承诺立即执行，不创建另一个长期任务。 |
| list_tasks | 可选 query（默认空字符串，按标题/描述文字搜索或匹配 ID，不是正则/SQL）、offset（默认 0，后续用返回的 next_offset） | 找原任务、分页；next_offset=null 表示没有下一页。不编造翻页值，不把列表当实时推送。 |
| get_task | 必填 task_id；可选 include_recent、include_output（均默认 false；分别展开近期公开活动、所属作业的有界输出） | 查现状，不开工；按需展开而非默认要全量。区分活动班、排队后继与最近结束班；进度或输出缺失不等于任务未登记，快照不保证下一刻状态。 |
| stop_task_run | 必填 task_id；可选 cancel_queued（默认 true，同时取消所选排队后继；false 保留后继，只请求停止当前选定执行/无活动时的排队班） | 根据用户上下文决定范围，有歧义再问；不是删任务/成果。模型接口没有 run_id 参数，不自行添加；停止确认前不宣称资源已释放。 |

重要回执按 `tasks.py` / `task_store.py` 当前分支核对，说明写入现有工具 description，不造返回 schema 或新协议：delegate/send 的 task_id、sub_id、run_id、message_id 各是长期任务/固定 Worker/本班/指令身份，status 是登记事务快照；blocked_by_run_id/status 标注本任务活动班阻挡，不代表所有排队原因。delegate 有 scheduler_ready（执行协调器已连接，不等于开工）；未连接分支的 acknowledgement 如实说明。已连接时 queue_reason 可能是 previous_run/repository_busy/capacity/null，null 不证明已经运行。get 解释 active_run/queued_run/latest_run/last_finished_run、pending_instruction_count、live_progress/progress_document 的重要区别，不罗列内部账本细节。stop 解释 run_id、status、cancelled_run_ids、queued_run_id，重试和未运行时不编造已停止事实。具体可选键随实际装配，不承诺每次都有。

`_tool` 当前已把必填参数文案写进 properties.*.description，并原样保留 optional 的内联 schema（`tools.py:1138–1154`）；直接补这些描述即可，不需要改 SDK 或造 schema 文档框架。系统提示管流程，工具说明管具体契约，避免互相复制长全文；真实 tools/instructions 请求参数均需核验可见。

## 要创建或修改的文件

- `src/palbot/agent.py` 的秘书任务提示拼接；`src/palbot/tools.py` 的五工具及字段说明，保持名称、参数类型、required、默认行为、返回协议与 Worker 权限不变。
- `tests/test_agent.py`、`tests/test_tools.py` 及必要 `tests/test_v1_runtime.py`；如独立新建轻量 `tests/test_task_tool_guidance.py` 更清晰也可，复用假模型夹具。
- 本卡执行记录与 `STATE.md` 必要状态。其他文件确需变更先在本卡备注说明；不改 R2/旧卡正文，不再建长设计文档。

## 验收标准

- [x] 五工具全部 13 个模型参数有准确、模型可见的说明；可选/默认、task_id 与 run_id、长期 description 与本轮 message 不混淆，接口行为无变化。
- [x] 通过实际拼接/假客户端捕获验证秘书请求收到五工具和精简工作流，必填与可选参数 description 均保留；任务工具未装配或 Worker 分支不错误获得秘书五工具/角色说明。
- [x] 小量针对性语义断言覆盖新派工/原任务续做、只记不执行、排队和停止回执、结果/求助接手及通知信任边界；优先复用既有用例，不做整段文案快照或硬词大全，不将假模型选工具当真实 NLU 证明。
- [x] 现有假模型工具调用/输出配对与 Inbox 回归通过；隔离离线运行相关 pytest（agent/tools/v1_runtime 及本卡新增）、ruff、`scripts/check_tasks.py`、`git diff --check`，记录实际命令/数字与未测项。无需机械全量或启动真实 Worker/服务验证文案。
- [x] 使用现有 uv 环境、白名单公开源码/资源副本及独立临时 HOME/历史/DB，不加载真实用户技能/配置/环境文件、日志或任务库；不装依赖、不联网、不调真实模型/TG/Bot。明确离线验收只证明说明与接线，真实语言理解与日常体验另由用户试用。

## 不要做的事

不改调度、SQLite/Inbox、Worker/Shell 生命周期、入口或权限；不加确定性 NLU 路由/状态机、新表/工具/返回字段、一次性助手、迁移、复杂材料授权、持久 Outbox、请求级恢复或隐式轮数限制。不建提示工程/LLM 评测平台。保护全部已有 dirty/未跟踪文档/index，不读或改 assert/、真实秘密、配置、会话、日志、数据库，不碰运行实例。不部署、不切库，不自动启动 Codex；编码完成交 Mika 审查，不 commit/push。

## 备注

2026-11-24（Asia/Shanghai）：用户 t1187 认可补清秘书用法与工具字段；Mika 本轮仅建卡与 STATE 索引，不实施源码/测试。现有提示已经覆盖分工、续做、查询、停止和结果处理，但较压缩，本卡是局部补强而非认定模型能力有问题。基线源码事实见上文；真实失误根因仍需脱敏用户例子，不读取实际历史自行猜测。

### 执行记录

- `agent.py` 仅在已装配后台工具的秘书请求中补充工作流和三个短场景，覆盖新建与续做、仅记下与授权执行、排队和停写回执，以及 Worker 结果回来后的交付、追问或续做。沿用可信工具 ID 和原有通知授权边界。
- `tools.py` 逐项补齐五个工具及全部 13 个参数的说明。对照基线核验字段集合、类型及必填项不变，原实现的默认值及返回结构保留。回执文案区分受理、调度器连接、实际执行和停止确认。`cancel_queued=false` 在有活动班时保留后继，只有排队班时仍取消该班。
- 最终离线定向回归 **90 通过、0 失败、0 跳过**，用时 4.30 秒。新增的 3 项用假客户端捕获实际请求，核对秘书收到说明和字段、后台未装配及 Worker 的隔离，以及关键工作流和通知信任边界。原 Agent 工具配对、Inbox 和任务接口回归通过。最终夹具见证 14 条子进程启动记录及 11 个新进程组，退出后核对无残留。

  ```sh
  sh scripts/test_background_workflow.sh tests/test_task_tool_guidance.py \
    tests/test_agent.py tests/test_tools.py tests/test_v1_runtime.py \
    tests/test_v1_inbox.py tests/test_v1_store.py tests/test_worker_tools.py
  ```

- 使用已有 `.venv` 与独立源码副本、临时 HOME、会话和任务库。隔离 `ruff check .`、`python scripts/check_tasks.py` 和工作区 `git diff --check` 通过。用基线源码静态比较核对生产差异仅涉及任务说明文本。
- 未运行全量、真实模型、Telegram、Bot 或生产 Worker。离线测试验证说明、模型可见的请求装配及既有接口，真实模型如何选工具和日常体验待用户另行验证。保留原有修改及索引，未暂存、提交或推送，等待 Mika 审查。

### Mika 独立审查（2026-11-24，Asia/Shanghai）

- 审查通过，无需返修；实际基线仍为 `21703783f7a5932e710fb282cc3f5ddbe0fc401e`，Codex 未提交。独立 AST/模型 schema 对比确认仅使用说明变化，五工具及 13 参数（含名为 description 的参数）的字段、类型、必填与既有默认行为不变，无架构/协议改动。
- 独立白名单源码/公开资源副本、独立 HOME/历史/任务库，现有 uv 离线环境与网络/原目录访问限制下，执行记录所列 7 个测试文件 **90 passed / 0 failed / 0 skipped，4.30s**；隔离 `ruff check .`、87 卡一致性、工作树/候选索引 `git diff --check` 通过。真实假客户端捕获已核对秘书 instructions/schema 可见及 Worker/未装配分支隔离。14 条自建进程见证、11 个自有进程组无残留。
- 只提交087两个源码文件、新增测试、本卡与STATE的087片段；其余既有dirty/未跟踪规划、083及assert保持，不读取实际秘密配置/用户技能/日志/会话/任务库，不碰运行实例、不装依赖。正常本地提交、不push或跳hooks，不启动Codex。
- 未跑机械全量或真实模型/TG/Bot；离线结果证明文案及接线，不保证真实模型选工具表现，后续由用户实际试用，不另开新卡。证据：审查机 `/workspace/palbot-087-review-20261124/`。
