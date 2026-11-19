---
id: task-070
title: 持久任务登记与秘书查询
status: done
depends_on: [task-069]
created: 2026-11-19
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

老板交代一件跨天调研，秘书先记住这件事及固定负责人；明天能查到，但这一阶段必须如实说还没有接通执行，不能把登记当成派出去做了。

依赖：[task-069](task-069.md)。本卡是t1090提前编排的一张，只有用户明确转交才编码，不能顺手执行后续卡。

## 参考的 OSS 实现

Comma `66ab3dc` 身份/会话分离，OpenMausBot `7117517` 状态入库，DeepSeek原型 `8c32a9d` Ticket绑定；复用生命周期审计的对应源码链接，不重造其工厂/团队层。 证据入口：[生命周期审计](../research/palbot-worker-lifecycle-oss-audit.md)、[能力审计](../research/palbot-background-capability-audit.md)、[控制流程账本](../research/task-067-oss-control-flows.md)。本轮复用固定版本阅读结果，不声称运行过参考项目。

## 如何做（技术实现）

本轮统一口径以[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)为准；旧决定正文保留历史，新契约直接落实在下述规则。

输入：[主设计](../research/palbot-secretary-and-workers-design.md)、[完整路线与共用契约](../research/palbot-background-implementation-roadmap.md)、[决定030](../decisions/030-任务账本与稳定Worker绑定.md)及前卡实际API/执行记录；STATE是唯一当前状态。

1. 复用 Runtime 唯一实例锁、工具注册与现有配置；新增后端专有 TaskStore 与 TaskCoordinator（明确暂时没有执行器）。SQLite只用标准库；schema_version、任务/稳定sub_id/queued run/要求及幂等键同事务保存，独立于main.jsonl。默认DB路径为 `~/.palbot/tasks.sqlite`，测试必须显式临时路径注入，禁止测试创建真实HOME目录。
2. tasks业务状态open/needs_input/paused/closed；runs至少含queued/running/ended及独立outcome，worker是否running只能从真实执行推导。一task固定一sub_id，每task至多一条未结束run（数据库约束），首班queued不是running。分配 ~/.palbot/tasks/<id>/ 路径但不必此卡建工作文件；repo_path仅目标改项目才提供，校验合法目录/规范化，不切换秘书当前cwd。
3. 实现秘书 delegate_task(title,goal,repo_path?)、list_tasks(query)、get_task(task_id)；工具Schema依主设计。每次受理键由可信session身份+call_id构造并存参数摘要，事务幂等；重试相同键回原task/sub/run，异参同键报冲突。自然语言找旧事依秘书先list/get，不做字符串自动合并任务，更不承诺模型一定理解“昨天那个”。
4. 工具返回结构包含task_id/sub_id/run_id、业务状态、execution=queued、scheduler_ready=false和明确说明“已登记，本阶段尚未接通后台执行”；提示词不得说已在干活。普通查询不模型递归、不启动Worker、无需Telegram连接。工具暂由秘书可见，Worker端拒绝将在072统一落地。
5. 按030短连接/专用写锁策略做事务；Runtime context启动创建/校验Store，退出在已停调度/生产者后关闭。不得在Runtime close时先关库再收事件。重开仅恢复记录、不调模型或起进程；queued没有自动调度。保留未来执行代际/来源字段，074接通时只能调本次新意图。
6. 涉及现行决定：沿用024唯一Runtime、028不限轮、029信号；新增030，不修改旧决定正文。该卡结束只追加030实施记录与实际API到本卡，供071直接复用。

7. 预留“存材料”与“明确继续”的程序意图字段，不按文字有变化就自动排班。后续send_worker_message在idle仅存，control_task(continue,message,attachment_refs)才开工；匹配原问题的有效答复另走精确question规则。070只实现数据事务/查询，不提前暴露尚不可用的continue执行能力。存储层提供后卡可复用的旧queued接手：新鲜continue幂等键下，确未启动的旧代际queued结束为superseded_before_start，保留原task/sub/要求，再同事务只建一条本代际queued；本代际已queued只合并；starting/running/未知归属不可跳过。

## 要创建或修改的文件

- 新建 `src/palbot/task_store.py`、`src/palbot/tasks.py`：仅任务数据/协调器，不含模型执行。
- 适配 `src/palbot/runtime.py`、`tools.py`（注册与可信调用上下文）、必要的提示词静态文件；不在TUI/Telegram各建一份Store。
- 新建 `tests/test_task_store.py`、`tests/test_task_tools.py`；对应030/本卡/STATE、必要用户工具说明。新增路径为职责约定，先确认依赖卡没有同名模块。

## 验收标准

- 存储夹具验证旧queued接手两个并发fresh_intent仅一条可执行班，task/sub不变、旧班明确从未启动；重开本身不接手。070工具仍准确说尚未执行，不提前实现074。

- 纯函数/假工具调用登记→查询→close/reopen，task/sub/run不变，状态仍queued/idle；模型调用/子进程启动均为0。
- 两线程相同受理键并发仅一条task/run；异参冲突、无效repo、提交前注入失败无半条绑定，写锁不包住假模型/网络等待。
- 两条普通任务目录均在临时task_root，不碰repo；同repo登记两件事允许排队，不伪造正在写入。
- 假秘书调用delegate后的可见结果准确说未开工；list/get能找原事。真实模型自然语言找事仅列人工待评估，不以假模型通过冒充。
- 定向：`pytest -q tests/test_task_store.py tests/test_task_tools.py`；回归现有Runtime/工具/068/069相关用例。所有pytest按路线独立HOME/假组件运行。

定向pytest在既有环境按路线隔离说明用 `uv run --no-sync --offline --no-env-file pytest ...` 执行，子进程均有超时。另跑ruff静态检查、`python3 scripts/check_tasks.py`、`git diff --check`。缺环境不安装，未测边界如实写，不拿mock声称真实API验收。

## 不要做的事

不启动Worker、socket、模型请求；不做SQLite消息总线/全Telegram outbox；不改TUI主交互或密钥配置，不把task完成写成closed，不引入新硬预算。

不读真实.env/日志/live session/assert，不调用付费或真实API、不启动实际Bot/Codex，不安装依赖；不擅自commit/push。临时夹具不得碰真实实例、用户项目或账户。

## 备注

- 开工范围补记：最小适配 `src/palbot/agent.py`，因为现有模型工具清单与调用分发都在此处。通过 Runtime 注入秘书的任务协调器，使工具收到可信会话身份和调用编号；共用循环的其他调用方维持原能力。

追加审查收口依据：[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)。

对应技术决定：[实施契约](../decisions/030-任务账本与稳定Worker绑定.md)。

交付：本卡追加实际修改/命令结果/未验证项，更新STATE并追加相关决定实施记录；需要说明已实现能力时同步用户文档，不重写已完成任务正文或旧决定。把关键不变量落成可重复测试，交Mika独立审查；先报告再由用户决定提交和下一卡。共享接口若调整，在本卡写回实际签名供后卡读取，不能复制一套“活状态”。

### 2026-11-19 执行记录 · 待 Mika 审查

- `open_runtime(ui, *, task_db_path=None, task_root=None)` 在既有实例锁内开启唯一任务账本。默认路径是 `~/.palbot/tasks.sqlite`，与主会话独立。关闭顺序为 Runtime、账本、实例锁。每次操作使用当前线程的短连接，写入用后端一把锁串行。SQLite 使用 WAL、外键和 `synchronous=FULL`，版本用 `PRAGMA user_version`。当前只建首版 schema，未知版本明确拒绝打开。
- 存储接口为 `TaskStore(db_path, task_root)`、`register_task(*, scope, intent_id, generation, title, goal, repo_path=None)`、`get_task(task_id)`、`list_tasks(query, *, offset=0)`、`queue_continue(task_id, *, scope, intent_id, generation, message="")`。表是 `tasks`、`runs`、`task_requirements` 和 `task_intents`。登记时同事务保存任务、固定 Sub-ID、首条要求、首班和幂等回执。普通任务只预分配私有路径，登记时不建目录或修改项目。续做接口仅供后卡接线，调用方负责判定意图新鲜。它能在事务里结束确未启动的旧队列班次、保留要求并排一条本代际班次。同代际排队只合并，starting、running 或缺少可信代际信息时拒绝接手。
- Runtime 向既有 Agent 循环注入 `TaskCoordinator(store)`，只在该入口展示和执行秘书任务工具。工具调用身份来自规范化会话路径和 SDK 调用 ID。工具返回 JSON 文本，登记结果包含 task/sub/run、状态和 `scheduler_ready=false`。列表按最近登记顺序每页 20 条，按标题、原目标或 ID 字面查询。README 已补使用说明。
- 在临时源码副本和临时 HOME 中，使用现有 uv 环境及 Python 网络/DNS 审计拦截。未读取真实配置、历史或日志。新用例命令 `uv run --no-sync --offline --no-env-file pytest tests/test_task_store.py tests/test_task_tools.py`，**12 项通过（1.04 秒）**。验证重开、同键竞态、不同参数冲突、回滚、同仓登记、旧队列并发接手、未知执行不被替换，以及假秘书的真实工具调用链。
- 定向回归按顺序运行 `tests/test_agent.py tests/test_entrypoint_signals.py tests/test_runtime.py tests/test_task_store.py tests/test_task_tools.py tests/test_telegram.py tests/test_tools.py`，**124 项通过（12.50 秒）**。全量 `uv run --no-sync --offline --no-env-file pytest`，**746 项通过（45.17 秒）**。首次手动把 Tools 放在 Agent 之前，得到 122 通过、2 失败。再以 `tests/test_tools.py` 后接 `test_one_tool_round_then_text` 和 `test_commentary_then_tool_then_final_answer`，在本实现和未改的 `27f29f9` 都得到 28 通过、同样 2 失败。先前工具用例留下模块级工作区，后两项按当前目录找文件失败。按默认顺序重跑通过，未改旧测试。
- Ruff、任务卡一致性及差异空白检查通过。未用真实模型评估「昨天那个」等自然语言找事，未运行真实 Telegram，未接通 Worker 或后续任务卡。保留已有未提交改动，未安装依赖、提交或推送。

### 2026-11-19 Mika 独立审查及提交前复核

- 审查通过；登记、稳定 task/sub 绑定、幂等冲突、重开查询及失败回滚符合本卡范围，当前仍只登记、不执行 Worker。独立模拟 SQLite 写满，确认四张表事务回滚、工具不假报成功，恢复空间后同次调用可重试。
- 上轮独立隔离全量测试最终 **746 项通过（41.78 秒）**；本次提交前核对七个业务/测试文件与已审快照完全相同，重新在临时源码副本、独立 HOME、子进程继承的网络/DNS 阻断环境跑同组定向回归，**124 项通过（14.41 秒）**。本轮未重跑全量。Ruff、任务检查（工作区 82 张卡）通过；不安装依赖，不使用真实 API/配置/历史，不启动 Bot。
- 保留未决边界：上轮较早一次全量运行出现 TUI 退出期 `NoMatches('#status-bar')`；基线和本实现的相关用例各三轮复跑均通过，最终本实现全量通过，归因尚未确定，不能声称每次全量稳定；不在 070 中搭车修改 TUI。真实模型自然语言意图及 Telegram 未实测。
- 用户 t1094 授权本地提交、不推送；本次只提交 070 代码、测试及必要说明，纳入决定 030 和其直接收口依据 036，不将未来卡实施、整套架构研究或他人未提交修改夹带。本文引用的完整路线及其他后续设计仍是本地待独立整理的规划资料，不是本次运行依赖。历史执行记录保留，不将当时“待审查”改写为已审。
- 提交树单独导出后检查通过：70 张卡与精确暂存的 STATE 一致；工作区保留后续规划，82 张卡检查通过。暂存树及工作区 `git diff --check` 通过。
