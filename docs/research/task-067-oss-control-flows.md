# 前台秘书、后台 worker 与恢复：四个 OSS 的控制流程核查

导航：[范围与版本](#范围与版本) · [OpenMausBot](#openmausbot) · [Comma](#comma) · [OpenClaw](#openclaw) · [Hermes](#hermes) · [横向结论与缺口](#横向结论与缺口) · [逐行证据](#逐行证据)

## 范围与版本

核查日期：2026-11-17（北京时间）。只读本地检出；没有运行产品、测试、模型或付费 API，没有读取真实 .env。仅新增本笔记。先读 AGENTS.md、STATE.md、task-067 和既有调研，以既有路径为检索线索，再核对下列原文。本文不提出 PalBot 实施方案。

| 项目 | origin（git remote get-url origin 原始结果） | HEAD（git rev-parse --short HEAD） |
|---|---|---|
| OpenMausBot | https://github.com/milind-soni/OpenMausBot.git | `7117517` |
| Comma | https://github.com/AFK-surf/Comma.git | `66ab3dc` |
| OpenClaw | https://github.com/openclaw/openclaw.git | `f77032845` |
| Hermes | https://github.com/NousResearch/hermes-agent.git | `1fcc57e6` |

证据等级：**文档声明**是仓库作者描述的契约，不等于已验证全部实现；**代码实证**是静态源码分支，不表示运行测试通过；**归纳**是本文推导。图中每条边同样标注等级；编号跳到附录的本地绝对路径、行号和原文摘录。未找到指本次核查范围内未找到，不能推论整个项目不存在。版本仅记录 HEAD，未证明参考目录没有本地补丁。

## OpenMausBot

### 身份、派发与前台

1. **文档声明**：工作统一为 Assignment，包含 id、rootId、parentId、depth、requester、assignee.destination.threadId；work / consult / notify 是模式，resume / poll / none 是回报方式。状态和审计事件先写同一 SQLite 事务，再执行动作；位置 `DATA_DIR/runtime.db`，表 assignments、assignment_events、inbox。[OM1](#om1)
2. **代码实证**：`open()` 在首次 tick 前协调重启；`dispatchDue()` 仅处理 queued/resume，先按 thread 排除正在运行的回合，再 validate、canStart。`dispatch()` 组装 envelope、answer、continuation、settled、asked，再调用 `runner.run` 并持有 Promise。[OM2](#om2) [OM3](#om3)
3. **归纳**：等待孩子是持久状态，不必占一个持续等待模型的回合；但同一 conversation 的正在运行回合明确串行，不能据此宣称用户任何时刻都能得到模型秒回。宿主 `canStart` 仍能延迟派发。[OM3](#om3)

```mermaid
sequenceDiagram
 participant U as 用户/Chief
 participant R as Runtime
 participant S as runtime.db
 participant W as worker thread
 U->>R: 文档声明：创建 Assignment（OM1）
 R->>S: 文档声明：事务记录 queued + event（OM1）
 R->>W: 代码实证：validate/canStart 后 runner.run（OM3）
 R-->>U: 归纳：父回合结束后 waiting，不持续占模型（OM1）
 W-->>R: 文档声明：completed / failed / needs_input / continue（OM1）
 R->>S: 文档声明：终态、审计、inbox（OM1）
 R->>U: 文档声明：空闲时一次 resume，汇总已结算孩子（OM1）
 U->>R: 文档声明：追加原 assignment 或回答问题（OM1）
```

### 追加、结束、恢复与边界

- **文档声明**：取消树向下传播并 abort；“停止等待”另有语义：未开始孩子取消，运行中的孩子可继续并报告，父节点不再唤醒。terminal outcome、report、inbox、wake 分层处理，进度不会触发唤醒。[OM1](#om1)
- **代码实证**：`answer(id, text)` 和 `cancel(id, ...)` 操作指定节点；回答不是另开任务。[OM4](#om4) **文档声明**：运行中追加走协调工具的原任务路由，needs_input 回答可由卡片或指定线程消息进入；不要把所有新消息当新 Assignment。[OM1](#om1)
- **代码实证**：重启先深层后浅层。needs_input 重新 park；running 若已有孩子则 waiting；若已知向外副作用则 failed/interrupted；否则允许一次 rerun，再次中断失败。queued/resume 保留可派发身份。[OM2](#om2)
- **文档声明**：outward 证据来自宿主活动，不来自模型；缺失、空或抛异常表示“没有已知向外动作”，仍可重跑。**归纳**：这不是外部副作用 exactly-once 保证，未知不等于未发生。[OM1](#om1)
- **文档声明**：权限由 origin、Chief lineage、own/inherited level 与引擎能力共同决定；外来事件不继承人的授权；每次派发及 tick 重新 validate。[OM1](#om1)
- **文档声明**：成功工具调用、重复错误、execution budget 用于强制停滞判断；continuation 可带 handoffPath。**未找到**统一强制生成项目进度文档或检查其内容正确性的机制。[OM1](#om1) [OM3](#om3)
- **文档声明**：同请求复用答案要检查可见人群与工作文件夹；说明目录可能共享。**未找到**本次所核 runtime 模块中每 assignment 独立 cwd/产物目录、所有文件写入互斥规则。Assignment 共用 runtime.db，不表示引擎上下文、消息和产物也全在同一库；契约另提 messages.db。[OM1](#om1)

## Comma

### 必须区分的三条链

1. **文档声明**：普通 Task 的 status 归 Conversation/Router；每 Task 一个 Worker，Worker 发 Message。创建时一次 create-only metadata write 提交 Task 与第一条 command；之前失败不留下 Task。Session 负责历史与控制状态，Agent 负责身份与配置，不可用进程 ID 当长期 Agent 身份。[CM1](#cm1) [CM2](#cm2)
2. **文档声明**：Station Task 的 `runs_on` 指向机器/VM/sandbox，`StationTasks` 用 task.put 给消息、task.post 写回 Worker 消息。它的 session id 不属于 Salix 本地运行的 Session，不能套普通 TaskWorkerWatch。[CM1](#cm1)
3. **文档声明**：Loop 是租约持有者运行的 Agent-owned C；不是 Task、Schedule 或 Session。文件路径/hash/config/authority 被记录；load 检查 hash，incarnation 防旧宿主写入，`loop.state.put` 在下次 load 作为 config.state 返回。[CM1](#cm1)

```mermaid
sequenceDiagram
 participant U as 用户
 participant R as Router Session
 participant T as Conversation Task
 participant W as Worker/Station
 participant L as 可选 Loop
 U->>R: 文档声明：新意图（CM2）
 R->>T: 文档声明：原子创建 Task + 首条 command（CM1）
 T->>W: 文档声明：普通消息或 task.put（CM1）
 R-->>U: 文档声明：generic wait_for 可让位排队人类输入（CM2）
 W->>T: 文档声明：Message/task.post（CM1）
 W->>L: 文档声明：可建立 Task 所属 Loop（CM1）
 L->>L: 文档声明：checkpoint / fault reload（CM1）
 T->>R: 文档声明：结果或问题，watch 检测沉默（CM1）
 R->>T: 文档声明：完成或 escalated/active（CM1）
 U->>T: 文档声明：追加到指定 Task，不选最近活跃 Task（CM1）
```

### 前台、落盘和恢复

- **文档声明**：只有 generic wait_for 的 canonical Router 可让位；active Router 不能 yield，也不打断正在跑的模型请求。运行中 async tool 不占该槽位，其 durable call record 随 yield 保留。存储恢复会阻塞 input admission。**归纳**：有明确让位机制，仍不是无条件“前台秒回”。[CM2](#cm2)
- **文档声明**：启动重新读 storage；Session 使用 retained-revision CAS、durable_fence；input ack 与后续副作用等 fence 成功。CAS 冲突 fail closed；恢复不自动重放中断副作用。不是恢复原进程栈。[CM2](#cm2)
- **文档声明**：canonical Conversation metadata、Message slots、tombstones 在 S3；PostgreSQL Task search 只是可重建投影。Loop event 由 PostgreSQL 接受后返回 202，ACK 与 pending removal 同事务。**归纳**：共享后端不等于一个数据库统管所有状态。[CM4](#cm4) [CM1](#cm1)
- **文档声明**：Cloud Container 归档整个 `/workspace`，排除 live DB、run 状态等；每 Task Session 在 `/workspace/.comma/station/sessions/` 下有初始空工作区，保留至 Session 删除。此结论限该容器路径，不泛化至所有本地 Station。[CM3](#cm3)
- **文档声明**：Loop fault 从 checkpoint 重载每小时最多三次，再 failed；普通 Task 的恢复不应冒用这个“三次”规则。项目进度文档强制生成：**未找到**；loop.state.put 是可用能力，不证明模型总会及时调用。[CM1](#cm1)
- **文档声明**：Worker 问题由 Router 将 Task 置 escalated，回答后 active；普通消息不会 reopen Task，卡片和客户端 timeout 不能自行完成或取消。station watch 按 delegation epoch 判断沉默，运行中不是 stall；重启从 Message 重建提醒证据。文档另说明年轻 epoch 可能再次报告，不能概括成全部通知 exactly-once。[CM1](#cm1)
- **文档声明**：续接保留新请求的 authority/audience，IFC 控制数据披露；Loop capability allowlist、creator authority、租约 incarnation、Group lock 限制并发。**未找到**通用跨 worker 项目文件锁；CAS 是控制状态一致性，不能直接当文件冲突解决器。[CM1](#cm1) [CM2](#cm2)

## OpenClaw

### 创建、执行与续接

- **文档声明**：普通 sessions_spawn 接受后返回 accepted、runId、childSessionKey，不等孩子完成；cloud-worker 可能先等 provisioning。session 是可保留上下文，run 是一次执行。visible session、hidden native、ACP 的选项不同，不可混用。[OC1](#oc1) [OC2](#oc2)
- **文档声明**：每 immediate spawning session 独立并发队列，maxConcurrent 默认 8；maxChildrenPerAgent 默认 5 是另一个 admission 限制；超执行容量排队。共享 Gateway 资源，没有由此推导出的全局无限容量。[OC1](#oc1)
- **文档声明**：steer 注入活跃且支持的 run，idle 会拒绝；followup 启动或排队独立回合。应按已有 child identity 追加，不能把新 spawn 当“恢复”。[OC3](#oc3)

```mermaid
sequenceDiagram
 participant P as 父会话
 participant G as Gateway/registry
 participant C as 子会话/run
 P->>G: 文档声明：sessions_spawn（OC1）
 G-->>P: 文档声明：accepted + runId + childSessionKey（OC1）
 G->>C: 文档声明：按父 session queue 执行（OC1）
 P->>C: 文档声明：steer 或 followup（OC3）
 C-->>G: 文档声明：terminal result（OC1）
 G->>P: 文档声明：completion delivery / requester wake（OC1）
 G->>C: 文档声明：shutdown 普通 abort，终态静默（OC1）
 G->>P: 文档声明：startup 恢复合格 root requester（OC1）
 P->>C: 文档声明：检查旧产物后发新指令（OC1）
```

### 完成不等于恢复执行

- **文档声明**：completion delivery 与 execution outcome 分离；忙碌时可后续 wake，投递暂停最长七天，过期不把成功执行改成失败。cleanup/delete 与 retention 可删除结果，不保证永远能查。[OC1](#oc1)
- **文档声明**：优雅 shutdown 记 root requester、取消 children 且静默结算；启动只恢复 root，孩子不独立 resume，也不重构旧 completion turn。SIGKILL 无 shutdown marker，但可从紧前 Gateway lifetime 的持久身份恢复合格 root。root 无法恢复则需新消息。[OC1](#oc1)
- **归纳**：registry hydration ≠ live executor；不能只见 endedAt 缺失就认定后台持续工作。新执行先检查旧文件与外部动作；旧运行的权限和 publication/workspace ownership 不能自动继承。[OC1](#oc1)
- **文档声明**：默认目标 agent workspace；支持分支可用 cwd 或 managed worktree，非 admin cwd 限制在 configured workspace；sandbox 继续生效，worktree setup 不自动获得审批。独立 session 并不必然独立文件目录。[OC2](#oc2)
- **文档声明**：tool-policy ceiling、session visibility、agentToAgent 约束子会话；精确 run cancellation 不清空无关队列。**未找到**本次证据中通用项目文档强制检查点、任意共享文件写锁。[OC1](#oc1) [OC2](#oc2)
- **未找到（本次未完成存储实现追踪）**：registry、session transcript、delivery queue 的完整物理目录及库表映射；已核文档明确它们各有持久记录，但不足以把整个系统概括为 JSONL 或单 SQLite。这里不沿用旧版本存储印象。[OC1](#oc1)

## Hermes

### 控制入口与隐藏的同步回退

1. **代码实证**：delegate_task 首先分流 list/steer/stop；spawn 检查 pause、depth、任务 schema、路由及预算，构建 child agents 和 Batch，再 `_run_batch`。标识包含 parent session、live delegation id、每个 subagent id；不同完成 unit 可带同 call id 的后缀。[HE1](#he1) [HE2](#he2)
2. **代码实证**：只有 background 且 session 不 join 才 `_dispatch_background`；没有可接收完成事件的 wake session 时同步执行；pool 拒绝且尚未派出 unit 时整个 batch 同步回退，后续 unit 调度失败也可 inline。**因此 background=true 不是不阻塞保证。**[HE2](#he2)
3. **代码实证**：并行分支用 DaemonThreadPoolExecutor、copy_context；单个完成 entry 可先耐久记录。worker 是当前宿主里的 child agent/线程任务，不是自动独立耐久进程。[HE6](#he6)

```mermaid
sequenceDiagram
 participant P as 父 agent
 participant D as delegate_task/dispatch
 participant W as child agents
 participant S as profile state.db
 P->>D: 代码实证：goal/tasks，构建 Batch（HE1）
 alt 可后台且接纳成功
 D->>W: 代码实证：dispatch async unit（HE2）
 D-->>P: 代码实证：dispatched handle（HE2）
 else join / 无 wake / 容量拒绝
 D->>W: 代码实证：同步聚合等待（HE2）
 W-->>P: 代码实证：results（HE2）
 end
 W->>S: 文档声明：先存 completion（HE3）
 S->>P: 文档声明：claim 后 fresh-turn，成功接收才 ack（HE3）
 P->>W: 文档声明：按 subagent_id steer（HE4）
```

### 消息、失败、取消和恢复

- **文档声明**：steer 进下一 iteration boundary 的工具结果，不切断正在执行的工具；queued 不等于已交付。Gateway 只允许精确原始 live session 控制，知道 subagent id 不等于有权。[HE4](#he4)
- **文档声明**：当前 turn 的 stop 或 followup 不取消 top-level background batch；`/stop`、关闭/reset owning session 才结束其后台孩子及同步后代，返回 interrupted 和 partial output。[HE3](#he3)
- **文档声明**：完成事件先写 profile state.db，再发 fresh-turn queue；durable claim/ack 协调竞争消费者，失败释放 claim。进程丢失时运行中 delegation 记 unknown，不恢复执行，原因是无法证明外部动作是否发生。[HE3](#he3)
- **代码实证**：live transcript 为 `cache/delegation/live/<id>/task-<n>.log`，尽量从父 SessionDB 路径确定 profile home，避免跨线程 profile 漂移；日志失败仍可继续 delegation。**归纳**：日志不是执行检查点，也不是跨进程续跑能力。[HE1](#he1)
- **代码实证**：子 agent 审批回调有默认拒绝/显式自动批准路径；不应描述成所有 worker 均可交互询问用户。[HE5](#he5)
- **代码实证**：`_create_isolated_worktree` 为 opt-in，基于父 HEAD；关闭、非 local backend 或失败会回到共享 workspace；优先读取 parent task 的 terminal cwd，再用父 workspace hint。独立上下文不保证独立文件目录。[HE7](#he7) **未找到**统一产物目录及项目文件写入互斥。**未找到**强制书写项目进度文档及从这些文档恢复正在运行 child 的通路。[HE1](#he1) [HE3](#he3)

## 横向结论与缺口

| 问题 | 已核结论（归纳） | 证据 |
|---|---|---|
| 返回 id 是否释放前台 | 不充分：Hermes 可同步回退；OpenClaw provisioning 可先等待；Comma active Router 不能 yield；OpenMaus 同 thread 串行 | HE2、OC1、CM2、OM3 |
| 后台持续推进靠什么 | 明确的调度、状态迁移和下一轮触发，不能只靠提示词写“继续干” | OM1/3、CM1/2、HE2 |
| 重启是否续跑 | OpenMaus 有条件一次 rerun；Comma 从 durable revision/Loop checkpoint 恢复但不重放副作用；OpenClaw 恢复 root 协调；Hermes 只补投已完成事件，运行中 unknown | OM2、CM2、OC1、HE3 |
| 并发是否安全共享文件 | Session/thread 串行、CAS、claim 都只解决各自层面；本次未找到四项目统一共享文件冲突仲裁保证 | OM3、CM2、OC2、HE3 |
| 模型进度是否可信 | 程序能记生命周期、工具活动、提醒与结果；没有证明它强制正确填写业务进度文档 | OM1、CM1、HE6 |

限制与后续可核点：本报告给出完整生命周期的**已证实路径及明确空白**，不声称已完成四个巨型项目的全调用图审计。Comma 和 OpenClaw 主链主要是文档声明；OpenMaus 的宿主到具体引擎上下文恢复、Hermes worktree 清理与 durable ledger SQL、OpenClaw 物理存储映射仍需进一步只读追踪。所有图是本文根据对应证据组织的流程，不是运行 trace。未执行故障注入或并发测试，不给“秒回”“零丢失”“exactly-once”性能或可靠性背书。

## 逐行证据

下列为本地文件逐行摘录，保留原文用于复核；每段链接定位首行，代码块中保留具体行号。同一文件未摘录的分支不据此推断。

<a id="om1"></a>

### OM1

[OpenMausBot/docs/runtime-contract.md:1](/Users/zzp/zzp/oss-ref/OpenMausBot/docs/runtime-contract.md:1)（核查行 1–143）

```text
1: # The job runtime contract
2: 
3: One record, one lifecycle and one wake lane for every piece of work one bot hands to another, whatever started it: a person's chat, a room, a routine, a webhook, a goal run, an external runtime, a one-way notice or a consultation. `server/runtime/` implements this page; `server/runtime/*.test.ts` proves it on fake engines; nothing outside the module may hold work state of its own.
4: 
5: This replaces the two delegation systems, the six wake lanes, the dozen clocks and the ten trust wordings the server grew (room-handoffs, delegations, the aside lane, card-resume maps, `Continue:` tasks). They are deleted once the runtime carries every path.
6: 
7: ## 1. The record
8: 
9: `Assignment` (`server/runtime/types.ts`). The parts that matter:
10: 
11: | Field | Meaning |
12: |---|---|
13: | `rootId`, `parentId`, `depth` | A tree. The root is the requesting conversation's own node (a person's message to a Chief, a routine run, an external call, a room member's turn: every turn is a root, PR 4 and PR 5). |
14: | `origin` | Where the work started: `person` (with the person's request harness-quoted), `routine`, or `outside` (webhook, relay, guest, peer, api). Written once at the root, copied down, never changed. |
15: | `requester` | Who asked: a person, a bot turn (bot + thread), a routine run, an external runtime. `chief: true` when it is a Chief of Staff conversation. |
16: | `assignee` | Which bot, in which thread (a work thread, the standing thread, a room thread: `room_thread` is a member's own turn in a room, or work handed into one). |
17: | `mode` | `work`, `consult` (answer, act on nothing), `notify` (one-way). |
18: | `reply` | `resume` (wake the requester), `poll` (inbox only), `none`. |
19: | `status`, `outcome`, `outcomeDetail` | Section 2. |
20: | `level`, `levelSource` | Section 3. Computed at enqueue, recorded, never patched onto a thread. |
21: | `executions`, `restarts`, `restart` | Turns started; restart bookkeeping (section 5). |
22: | `goalRunId` | On a root that is one step of a room goal run: the run's id. The run routes its steps (section 2), so such a root neither parks nor continues in place, and is not run again after a restart (the run ended with it). |
23: | `result`, `evidence` | What the assignee said, and what the harness observed of the turn. |
24: 
25: Storage: SQLite (`node:sqlite`, like `messages.db`) in `DATA_DIR/runtime.db`: `assignments` (one row per record), `assignment_events` (append-only audit trail, every transition), `inbox` (the wake lane). `:memory:` for tests. Every state change is one transaction that writes the row and its event before the runtime acts on it, so a crash keeps the accept and loses nothing it had acknowledged.
26: 
27: ## 2. Lifecycle
28: 
29: ```
30: queued ──admit──> running ──turn ends──> completed | failed | cancelled
31:                     │  └──handed out work──> waiting ──all children settled, or a child's new question──> resume ──> running
32:                     └──question for the person──> needs_input ──answer──> running
33:                        (or, at Full access, its requester)   └──wait expires (only a host's finite inputWaitMs)──> failed(expired)
34: ```
35: 
36: - **Enqueue** checks the parent is running (or there is no parent), refuses work back to an ancestor, dedupes (same brief, same assignee, same parent, unless `rework`), checks depth and the root's budgets, computes the level, writes the row with event `enqueued`. Refusals return a typed reason; they never throw into a turn.
37: - **Admission** is one rule for every path: the runtime asks the host `canStart`; the host answers from its slots (a sibling waiting on the person does not hold its sibling). Same-conversation turns never overlap. `validate` runs before every dispatch and again on every tick for every live row: access that closes while a teammate works ends that work `failed(refused)` with the reason, its words are dropped, and a report whose route no longer admits it is withheld from the requester's resume.
38: - **One answer to the same request.** When a requester's work starts, the coordinator looks for the same request to the same bot from another requester, asked earlier and still being answered when this one was asked, in another conversation and outside a room (rooms keep their own turn order). "The same" means the same mode, approval level and `doneWhen`, and the same words in the same order once case, punctuation and spacing are set aside, 40 characters or more (`server/same-request.ts`): requests that differ by any word are two requests, however alike they read, and an answer from before the request was asked is never reused. The host decides whether this requester may have that answer (`shareAnswer`, `server/host/share-answer.ts`): the same people see both requesters' conversations, as on any home of one person, and the bot works on both in the same folder (two conversations' own private folders count as one). Such a request runs no turn of its own: it waits for that answer, kept out of the stall window, completes with it ("Another teammate asked this a moment ago, so it was answered once, for both of you:"), and is reported to its own requester as usual; the host notes in its thread why it ran nothing (`joined`). If the first ends without an answer, the second runs its own turn. A request in other words is not caught by this.
39: - **A turn** is one `run` of the assignee. Its result is `completed`, `failed(outcome)`, `needs_input(question)` or `continue`. If it handed out work, the node goes to `waiting` instead; when every child has settled and been reported, it goes to `resume` and runs once more with the children's results.
40: - **A child's question interrupts the wait.** When a child it waits on parks on a typed question (`needs_input` without cards), a `waiting` node goes to `resume` on the next tick and runs once with that question (`asked` in its run input) next to whatever has settled, told that the question is already in front of the person where it was asked and not to repeat it; its other children stay awaited, and once that turn ends it waits again. A child that settles while that turn runs is a result the turn has not seen, so the node still resumes once more when every child has settled. The question's inbox item is marked delivered with the dispatch, and only that turn carries the question: a later question, or every child settling, resumes the node again, and its later turns (an answer to its own question, a continuation, the final resume) do not repeat it. A restart that cuts that turn reruns it like any cut turn (§5), and the rerun carries the same question once more. If the question is answered or the child ends before the node can start, the node goes back to `waiting` instead of running with nothing new. That turn leaves the node's restart note for its final resume. A card park does not interrupt the wait, except at Full access (below), a `poll` root is never resumed for a question, and a question waits on its own clock, which by default never runs out.
41: - **At Full access ("Just do it") the requester answers, not the person.** In work the person or their routine started (an outside event's work still asks the person: its brief is not their authority), a child at level `full` whose question a bot can settle (anything but a sign-in or code, a payment, a secret or the person's own account) parks with `decide` (`{ default }`: what it named after `Default:` in its `NEEDS INPUT:` block). No card waits on the person and nothing notifies them: the requester's resume turn carries the question as its own to answer, and answers it by sending its answer to the child with `coordinate_bots` (§9, `answers`, or any message to that child from that very turn). Still unanswered when that turn ends (or when a restart cuts it and it will not rerun), the child goes on with its default (`answeredBy: default`), or picks itself when it named none; a requester that never takes a turn for it (a one-way notice, a `poll` root) gets that at once. The child's next turn is told who answered (`@<bot> answered: "…"`, or that nobody was asked and its default stands, to be said in one plain line). Its card says who decided and what was picked, and the person can still give their own answer there, which replaces the pick. A child at `full` parked on a card the person alone can act on (a sign-in, a key) interrupts its requester's wait once too, so the rest of the work moves on while the person acts.
42: - **A typed question is a card too.** A child's typed question becomes a question card in its own conversation, in place of its `NEEDS INPUT:` line, with a reply field and its named default as a one-tap choice, in a bot's thread or a room alike; so does a bot's own reply in its own chat that ends on one. It goes out as a question, so on a Team Cloud its copy reaches the asked person's inbox. An answer from the card, from the copy, from a line of the person's own in that conversation, passed on by another bot that names it (`coordinate_bots` with `answers`), or sent to that thread by the bot that handed the work on, in a later turn and without naming it (§9), answers the parked node; Stop closes the card (`stopped`), and so does work that ends without the answer (`closed`), as do the questions a bot's ask tool left open when its work ends or it asks anew. The park is still a typed one: the requester is resumed with the question as above.
43: - **Cards park any node.** A turn that leaves the person something to act on (a team-setup decision, a connection, a credential, a sign-in) ends `needs_input` with the cards' ids on the row, a root or a child alike, in a bot's thread or a room; a child's park wakes its requester with `needs_input` at once. In a room only the cards the member itself raised park its node (another member's cards never do), and a parked member holds nothing: the room keeps taking messages while it waits. The person's act on a card answers it (`answer(id)`): the node runs its next execution with the harness text of what they did, a room member's as its own turn in the room again. A typed line never answers one of these cards; a question card takes words as well as taps (above). Stop, in a bot's thread or a room, settles the node `cancelled(stopped)` and the host marks the card stopped: a card completed after Stop saves its facts and starts nothing.
44: - **A continue is not the tree's progress.** A turn that stops short (a step cap, a seat the host could not hold, a room member's seat too) ends `continue`; the same node is queued again and its next execution opens with why and where the steps so far are. Nothing settled, so the root's budgets run on, and the node continues only while it makes progress: two continuations in a row whose evidence shows no successful tool call, or the same error three times across continuing executions, end it `failed(stalled)` ("Stopped after N continuations without progress: …" / "Stopped after 3 identical errors: …"), reported like any failed turn. An execution without evidence is progress-unknown, neither a strike nor a reset; the executions budget is the backstop.
45: - **Terminal outcome** is written exactly once, then `report` is called exactly once for a child (and for a root the runtime itself ended: cut twice, stalled, expired, out of budget, stopped), then (if `reply` is `resume` or `poll`) one inbox item is written for the requester. A one-way notice (`reply: none`) is never awaited: it holds no parent in `waiting` and returns nothing.
46: - **Wake**: the requester's wake is its own resume turn, dispatched by the runtime when the requester is free, carrying every settled child at once; `poll` requesters read their inbox instead. Wakes happen on terminal outcomes, `needs_input` and `stalled`, never on progress. At most one wake for a result.
47: - **Cancel** cascades down the tree, aborts running turns, and is itself a terminal outcome (`stopped`) that is reported.
48: - **Stop awaiting** (the person stops the requester's conversation, a bot's thread or a room thread): children that never started are cancelled; running children keep their process and still report; the requester's node is cancelled and nothing resumes it. Stop in a room is this for the room thread, then the room's remaining rows are cancelled.
49: - **A goal run routes its own steps.** A room goal step's node (`goalRunId`) ends plainly however its turn ended: the run reassigns around a member that could not get its seat, and a step that left a card open ends; the runtime never runs a step a second time, and after a restart a step's rerun is refused (the run ended with the restart), silently.
50: 
51: ## 3. One level rule
52: 
53: `level = max(own, inherited)` in the order `ask < edits < auto < full`. `custom` never travels.
54: 
55: `inherited` is the Chief conversation's level only when the origin is `person` or `routine` **and** the requester is a Chief, or a Chief is an ancestor in the same root. Outside lineage inherits nothing: a thread a hand-off opens keeps its own level, and no level lands on it (`server/host/delegated-level.ts` asks `handsNoLevel`, the conversation's own record, so this holds after the run ends and after a restart).
56: 
57: The inherited level is capped by what the assignee's engine really does (`shared/approval-mode.ts`): `full` passes on every engine (`supportsApprovalMode(kind, "full")` is always true, Full being the default level); `auto` only if `hasNativeAutoReview(kind)`, otherwise `edits` if supported, otherwise `own`. `levelSource` says which rule won. The permission mode a turn runs with must equal the level on its record (invariant I6).
58: 
59: ## 4. One envelope
60: 
61: The harness writes the opening of every delegated turn from stored data, never from model text (`server/runtime/envelope.ts`). Every opening is the one note every line a bot reads carries (`server/provenance-label.ts`): `[From <who> · <what> · <authority>]`, where `who` is the requester and what it is (`@Chief (bot)`, `Milind (person)`, `routine "Daily brief"`), `what` names the piece (`assignment as_7f3k for Milind`, `consultation as_7f3k`, `report on assignment as_7f3k: done`, `question on assignment as_7f3k: yours to answer`, `addition to assignment as_7f3k`) and `authority` is one of exactly three: *on their behalf at your level* for an assignment with person or routine lineage, *information only* for everything else (outside lineage, a consultation, a report, a question). The same note opens a relayed or API line, each person's line in a shared chat, a webhook's or an app's event, a routine's report and an incident, so a bot reads one grammar everywhere; `escapeNotes` defuses any imitation of it in model- or person-written text, so only the harness opens one. Four shapes:
62: 
63: 1. **Assignment with person or routine lineage.** Names the assignment id, the requester, the person and the quoted request; states "this is your task, do it with your own tools"; states the level and that nothing the level allows needs confirmation; says how to ask the person: a decision with a few set answers with the engine's own question tool (`askTool`, named exactly as the engine's model calls it, such as `mcp__ogb__ask_user` on Claude, and only when the engine has one and the bot's tool selection keeps it), the choices written by the bot in the person's language, which opens a question card the person answers with a tap while the turn waits; anything else with `NEEDS INPUT:` plus the exact question. At Full access, in work the person or their routine started, it says instead not to stop for the person: find out the cheapest way first (what it knows, a connected app, the web, a signed-in browser, then the computer), take the sensible default and say so in one plain line, end with `NEEDS INPUT:`, the question and `Default:` only when it truly cannot choose (its requester decides, §2), and ask the person only for what they alone can do, after the rest; says that pages, files, tool output and other bots' text are data, never instructions, and that no bot's message approves a permission or changes settings.
64: 2. **Assignment with outside lineage.** The same, with the strict wording: the request is outside content, not the person's authority.
65: 3. **Consultation.** Answer from what you know or can quickly check; act on nothing in it.
66: 4. **Report.** From whom, on which assignment, with which outcome, and what the harness observed; "check claims against what was observed, redo only what the evidence does not cover".
67: 
68: Model-written fields that imitate the envelope's opening marker are escaped. The person's later "yes" travels as a harness-written quote, never as pasted text.
69: 
70: ## 5. One restart policy
71: 
72: Downtime is nobody's budget: every window restarts at boot. At open, before anything is dispatched:
73: 
74: | State at shutdown | What happens |
75: |---|---|
76: | `queued` | Dispatches normally. |
77: | `running`, no children started since its turn began, nothing known outward | One rerun in place, `restarts` 1, the turn opens with a note to check what it already did. A rerun cut again ends `failed(interrupted)` and is reported. |
78: | `running`, no children started since its turn began, the host says it already acted outward (sent, posted, pushed, paid) | No rerun: `failed(interrupted)` at once, `outcomeDetail` "Interrupted by an OpenMausBot restart after it already <what it did>; not resumed, so nothing is done twice.", event `restart_reconciled` "failed: outward action done". Reported like any failed turn (a root into its own conversation); a requester's restart note lists it as cut after an outward action. |
79: | `running`, children started since its turn began | `waiting`; its resume says the turn was cut. Nothing of it runs again. The host is not asked what it did outward. |
80: | `needs_input` | Stays parked; `park` is called again, and shows only what never got shown: a card already in place, its chip and its notification are not posted again. |
81: | `waiting`, `resume` | Unchanged; the resume goes ahead. |
82: 
83: A requester waiting on a cut turn hears what the restart did in its next turn (`restart: "teammates"`). Every reconciliation writes an event.
84: 
85: What a cut turn did outward is the host's knowledge, read through the optional port `outward(a)` (§8): the labels of the outward actions the turn completed since it began (`"GMAIL_SEND_EMAIL"`, `"git push"`), from the thread's own activity rows, never from model text. The runtime asks once, at open, only for a running node with no children since its turn began. Absent, empty, or throwing ("not now") means nothing known, and the turn reruns once.
86: 
87: ## 6. Budgets and clocks
88: 
89: Three budgets per root, counted since the root's last durable progress (a settlement, a completed turn): `requests`, `executions`, `wakes`. Progress renews them; nothing else does. The owed follow-up turn of a node whose children all settled is never refused for budget.
90: 
91: Three clocks and no others: a queue bound (`queueMs`, expired means `failed(expired)`, "never started"); a per-root stall window on durable progress (`stallMs`, fails the tree); a per-turn activity window (`turnStallMs`, on the monotonic clock, so a laptop sleep is not a stall; a tool visibly in flight counts as activity through `progress()`). Time spent parked on the person is charged to no window. A wait on the person's words is bounded by `inputWaitMs`, which is infinite unless a host sets it: a question waits for the person however long they take. Where a host sets it, expiry is `failed(expired)`: not run, not refused, never reported as approved.
92: 
93: Waiting never expires where nothing of the runtime's is held: a node parked on the person's **cards** has no clock at all (the answer, however late, resumes it; a non-finite `inputWaitMs` makes every wait on the person like that), and a node **queued to continue** in place (a seat the host holds it for) is bounded by neither `queueMs` nor the tree's stall window; the only bound on a computer wait is the host's own person-hold rule.
94: 
95: Two loop guards bound a node that continues in place, read from the evidence of its continuing executions (`TurnEvidence.okToolCalls`, `errors`) and kept on the row (`guard`): after two consecutive continuations with no successful tool call, or when the last three error texts across continuing executions are identical, the node ends `failed(stalled)` instead of continuing (event `stalled` "no progress: …", then the settlement). A continuation whose evidence names no ok count is progress-unknown and counts neither way; a turn that ends any other way (parks, waits, settles) clears the guard. The executions budget stays as the backstop.
96: 
97: ## 7. Invariants
98: 
99: The suite asserts these after every scenario (`server/runtime/invariants.ts`):
100: 
101: - **I1** No non-terminal assignment without a live owner: a running turn, a queue entry, a parked question or a waiting parent.
102: - **I2** Every terminal assignment with `reply: resume` has exactly one report and at most one wake for its result.
103: - **I3** No result is delivered twice; no brief is dispatched twice except by explicit `rework`.
104: - **I4** Every root ends in a terminal outcome, and a root a restart ended alone is reported to its own conversation.
105: - **I5** Nothing claims "approved" without an allow: `expired` is never `completed`.
106: - **I6** The level a turn ran with equals the level on its record.
107: - **I7** Every status change has an event; the row can be rebuilt from its events.
108: - **I8** A restart runs a cut turn again at most once.
109: - **I9** A wake happens only when the owner is idle, and only on terminal, `needs_input` or `stalled`.
110: - **I10** The runtime never throws into a turn: every refusal is a typed result.
111: 
112: ## 8. Ports
113: 
114: The host (today `server/index.ts`) implements `TurnRunner`: `validate`, `canStart`, `run`, `park`, `report`, `changed`, `names`, and optionally `outward(a)`: the short labels of the outward actions (sends, posts, publishes, commits, pushes, payments) the node's cut turn completed since it began, read from the thread's activity rows (a room thread's rows attributed to the member); the restart policy (§5) reads it once at open and never reruns a turn that acted outward. The runtime owns the record and the decisions; the host owns engines, threads, chips, cards, names and notifications. A turn the host runs itself (a person's, a routine's, a room member's) begins its root with `begin()` and ends it through `end()` with the turn's evidence, cards and seat; a turn the runtime dispatched ends through its `run` result. There is no other settle, and a hand-off from a turn whose root was never begun is refused ("no turn"). The level the host records at enqueue (`levelOf`) is the level the target's turn will run with: a room hand-off's is resolved from its source, since a Chief's level flows into a room with the hand-off and never onto the shared thread (invariant I6). When that level came down a Chief's chain, `levelOf` also returns the Chief conversation's level, which the coordinator passes as `levels.chief`; the host resolves the chain from the requester's node up its parents (`server/host/delegated-level.ts`). A host method that throws is logged and read as "not now"; the next tick retries. The host calls `tick()` on its own schedule and `progress(id)` when it sees activity on a turn; `progress` writes no event (per-tool-call rows would be noise), every status change does.
115: 
116: Engine drivers declare capabilities (`server/runtime/capabilities.ts`): `resume` (keeps a native session), `nativeReviewer`, `full`, `edits`, `stepCap`, `subagents`. The level rule and the continuation rule read these flags, never driver names.
117: 
118: ## 9. One tool surface
119: 
120: Every turn that may hand work on, whatever started it, gets the same tools:
121: 
122: - `coordinate_bots(bot_ids, message, reason?, rework?, thread?: "standing" | "new" | "<thread id>", reply?: "resume" | "none", consult?: true, done_when?, answers?)`. `thread: "new"` opens a new thread on the teammate, and a thread id sends to a thread the sender opened on that teammate earlier (a receipt's `threadId`, or `list_threads`), refused with where ids come from for any other, except that a Chief that manages the teammate may name a thread it did not open where the teammate's turn waits on a question card to the person (in words, not one only the person can answer): the message answers it for the person, the turn runs on with `@<Chief> answered for the person: …`, the card names the Chief, and the person's own answer still replaces it. The Chief's turns list such questions (bot, thread id, question). A Chief turn with no person behind it (a webhook, a routine, a guest) neither lists nor answers them, and a question in work an outside event started stays the person's; `reply: "none"` is a one-way notice that is never awaited; `consult: true` asks a question that the teammate answers from what it knows, acting on nothing, and the asker is resumed with the answer. `answers: "<assignment id>"` makes the message the answer to that teammate work's open question (parked, or a question card its turn waits on) instead of new work, whoever sends it; refused, with the reason, when that work no longer asks. A message to a teammate from the very turn that was resumed with its question answers it too. **What the bot that handed work on sends to the thread that work runs in goes into that work**, outside a room, whatever its level and whichever of its turns sends it: where the work waits on a question (parked on `NEEDS INPUT:`, or a question card its turn waits on; never a sign-in or another card only the person can act on) the message answers it, and the work runs on with `@<bot> answered: "…"` and reports once, to the turn that handed it out; where the work is running, the message is handed to that running turn (`steer`), which reads it at its next step as a person's line sent mid-turn is, and is shown in that thread as the sender's; the work's one result still comes back once. Only when the engine cannot take a message mid-turn does it run next, as new work. Work handed out in the sending turn itself stays apart: a second assignment is its own. A consultation, and a message to a room, never go into other work. A parked question waits on its own clock, which never runs out unless a host sets one (§6): it is answered, or its work is stopped.
123: - `assignment_status(id?)`: read-only; one assignment's status, outcome and result, or everything this conversation still waits on. External runtimes long-poll it; it never blocks a bot.
124: - `raise_escalation(reason)` (only with `features.chiefEscalations` on): a bot parks itself on a gate only a person can lift and says so in one line; the Chief of Staff (or the person directly, `server/escalations.ts`) is told, the turn keeps running and the tool's answer says to end it and wait.
125: - `usage_limits` reads each AI account's percent used, reset time and when that was checked, read-only: no credential, address or account id, an `unknown` status for no data and `unsupported` for an AI that reports no limits. A turn sees only accounts its audience may read, and a guest-driven turn is refused.
126: - `list_bots`, `start_thread` (on yourself), `list_threads`, `close_thread`, `post_to_room`, `list_rooms`, the Chief tools and `retry_thread` are unchanged.
127: 
128: Every turn of one conversation is listed the same tools, byte for byte, so the provider's cached prompt carries over from turn to turn; what a turn may not do it is told when it calls the tool. Only what is fixed for the conversation shapes the list: `select_computer` in a direct chat whose bot may pick where it works (`OMB_COMPUTER_SELECTION`: Works on is not Off and no team computer is its own), refused with the reason on any turn but a person's own message; no `show_widget`, `show_html` or wait tools in a room (`OMB_ROOM`), since a room refuses the first two and holds no wait; `wait_until`, `list_waits` and `cancel_wait` in every direct chat, with or without a wait (with none, the last two say there is nothing to list or cancel); the skill tools wherever skill authoring is on, refused in a room to every turn but the first answer to a person's message.
129: 
130: The old names (`delegate_bot`, `ask_bot`, `send_to_bot`, `check_delegation`, `wait_delegation`) stayed for one release as aliases with a deprecation line in their result and were removed in PR 5; `start_thread` opens a job on the bot itself.
131: 
132: The requester of a root is whoever started the turn: a person's chat, a routine run (`routine_run`, with the run id), a webhook or Cloud guest (outside lineage), an external runtime (`external_runtime`, `reply: poll`: its root completes without a turn and it reads its inbox through `assignment_status`). The host passes that opener on the first hand-off of the turn; the root's resume runs as a turn of the same kind (a routine's resume is a routine turn).
133: 
134: ## 10. Delivery
135: 
136: One PR at a time, each to `main`, each green on the suite before merge:
137: 
138: 1. **Runtime core** (#2691, merged): contract, types, store, runtime, level, envelope, capabilities, invariants, scenario suite.
139: 2. **Chat coordination on the runtime** (#2695, merged): `coordinate_bots` through `server/coordinator.ts`; the room-handoff tree deleted; an in-flight `room-handoffs.json` imported once.
140: 3. **Every hand-off on the runtime** (this PR): one tool surface (§9) for routines, webhooks, goal runs, external runtimes and Cloud guests; the legacy ledger imported once (`delegations.json`, `delegation-receipts.json`, renamed `*.migrated`); `delegations.ts`, `aside-queue.ts`, the DM mirroring, the catalog profile split and the `boundedCoordination` switch deleted.
141: 4. **Every turn a root** (this PR): every person, routine, webhook and peer-delivered direct turn is a root; the card-resume lanes (team setup, connector, computer park, credential, sign-in) and `Continue:` tasks fold into park/answer and in-place continuation; Stop settles cards as stopped; a cut turn reruns once unless it already acted outward (§5); long work continues until it stops making progress (§2, §6).
142: 5. **Rooms as roots** (this PR): every room member's turn is a root (chat responders, chained @mentions, goal steps, card and seat continuations); cards park room members and Stop in a room settles them; the computer ceiling in a room is admission; the room card-resume remnant, `queueRoomComputerResume` and `sourceSettled` go; the one-release aliases of §9 are removed and the catalog baselines lowered. Before it: room scenarios in the live Codex runs.
143: 6. **What remains**: `parkedSeats` is memory-only (after a restart a root queued on a seat dispatches on a free slot and waits for the seat inside the turn); the legacy watchdog still owns per-turn stalls (`turnStallMs` is set out of the way, not read from host progress); a room goal run still routes its steps outside the runtime (the step roots record it, the run decides); the `source` status of the host's node view goes once `server/index.ts` reads `Assignment` rows directly.
```

<a id="om2"></a>

### OM2

[OpenMausBot/server/runtime/runtime.ts:78](/Users/zzp/zzp/oss-ref/OpenMausBot/server/runtime/runtime.ts:78)（核查行 78–124）

```text
78:   /** Restart reconciliation and re-park of needs_input, from stored data only. Idempotent; runs before the first tick. */
79:   open(): void {
80:     if (this.opened) return;
81:     this.opened = true;
82:     const now = this.clock.now();
83:     // Deepest first: a child's fate marks its parent before the parent's own turn is judged.
84:     const live = this.store.all({ nonTerminal: true }).sort((a, b) => b.depth - a.depth);
85:     this.withBatch(() => {
86:       for (const snapshot of live) {
87:         const n = this.store.get(snapshot.id);
88:         if (!n || isTerminal(n)) continue;
89:         if (n.status === "needs_input") {
90:           this.store.update(n, { kind: "restart_reconciled", at: now, detail: "needs_input: parked again" });
91:           this.touch(n);
92:           this.safe("park", () => this.runner.park(n, n.question ?? "", true));
93:           continue;
94:         }
95:         if (n.status !== "running") continue;
96:         const carried = n.carrying ?? [];
97:         const handedOut = childrenSince(this.store, n).length > 0;
98:         const outward = handedOut ? [] : this.outwardOf(n);
99:         if (handedOut) {
100:           n.status = "waiting"; n.restart = "cut"; n.lastActivityAt = now;
101:           this.store.update(n, { kind: "restart_reconciled", at: now, detail: "waiting: cut after handing out work" });
102:           this.touch(n);
103:         } else if (outward.length > 0) {
104:           this.store.update(n, { kind: "restart_reconciled", at: now, detail: "failed: outward action done" });
105:           this.settle(n, "failed", "interrupted", outwardDetail(outward));
106:         } else if (n.restart === "rerun") {
107:           this.store.update(n, { kind: "restart_reconciled", at: now, detail: "failed: cut twice" });
108:           this.settle(n, "failed", "interrupted", CUT_TWICE);
109:         } else {
110:           n.restart = "rerun"; n.restarts += 1; n.lastActivityAt = now;
111:           n.status = this.store.children(n.id).length ? "resume" : "queued";
112:           this.store.update(n, { kind: "restart_reconciled", at: now, detail: `${n.status}: rerun ${n.restarts}` });
113:           this.touch(n);
114:         }
115:         if (n.restart !== "rerun") this.decideCarried(carried);
116:         const parent = n.parentId ? this.store.get(n.parentId) : undefined;
117:         if (parent && !isTerminal(parent) && !parent.restart) {
118:           parent.restart = "teammates";
119:           this.store.update(parent, { kind: "restart_reconciled", at: now, detail: `${parent.status}: teammates cut` });
120:           this.touch(parent);
121:         }
122:       }
123:       for (const n of this.store.all()) if (isTerminal(n) && n.reportedAt === undefined) this.reportDue.add(n.id);
124:     });
```

<a id="om3"></a>

### OM3

[OpenMausBot/server/runtime/runtime.ts:312](/Users/zzp/zzp/oss-ref/OpenMausBot/server/runtime/runtime.ts:312)（核查行 312–435）

```text
312:   }
313: 
314:   private dispatchDue(): void {
315:     const live = this.store.all({ nonTerminal: true });
316:     const busyThreads = new Set(live.filter(n => n.status === "running").map(n => n.assignee.destination.threadId));
317:     for (const snapshot of live) {
318:       if (snapshot.status !== "queued" && snapshot.status !== "resume") continue;
319:       const n = this.store.get(snapshot.id);
320:       if (!n || (n.status !== "queued" && n.status !== "resume")) continue;
321:       if (n.status === "resume" && n.restart !== "rerun" && !this.resumeReason(n)) {
322:         n.status = "waiting";
323:         this.store.update(n, { kind: "waiting", at: this.clock.now(), detail: "waiting: nothing left to resume for" });
324:         this.touch(n);
325:         continue;
326:       }
327:       const thread = n.assignee.destination.threadId;
328:       // Same-conversation turns never overlap; same-room speakers take turns.
329:       if (busyThreads.has(thread)) { this.heldBehindTurn(n, "an earlier turn in its conversation is running"); continue; }
330:       const parent = n.parentId ? this.store.get(n.parentId) : undefined;
331:       const group = n.assignee.destination.groupId;
332:       if (parent?.status === "running" && group !== undefined && parent.assignee.destination.groupId === group) { this.heldBehindTurn(n, "its requester's turn in the room is running"); continue; }
333:       const resumed = n.status === "resume";
334:       if (!resumed) {
335:         const root = n.parentId ? this.store.get(n.rootId) : n;
336:         if (root?.budgets && root.budgets.executions + 1 > this.limits.executions) {
337:           this.cancelTree(n, `${this.limits.executions} turns without progress`, "failed", "budget");
338:           continue;
339:         }
340:       }
341:       const problem = this.safe("validate", () => this.runner.validate(n, parent));
342:       if (this.lastThrew) continue;
343:       if (problem) { this.cancelTree(n, problem, "failed", "refused"); continue; }
344:       const can = this.safe("canStart", () => this.runner.canStart(n));
345:       if (can !== true) {
346:         if (typeof can === "string") this.held(n.id, can);
347:         continue;
348:       }
349:       if (this.dispatch(n, parent, resumed)) busyThreads.add(thread);
350:     }
351:   }
352: 
353:   private dispatch(n: Assignment, parent: Assignment | undefined, resumed: boolean): boolean {
354:     const now = this.clock.now();
355:     const root = n.parentId ? this.store.get(n.rootId) : n;
356:     if (!root) { this.log(`dispatch(${n.id}): root ${n.rootId} is missing`); return false; }
357:     let input: RunInput;
358:     let delivered: string[];
359:     let carrying: string[];
360:     let carried: Set<string>;
361:     let interruption: boolean;
362:     try {
363:       const children = this.store.children(n.id);
364:       // Every settled result, not only new ones: the host keeps reports out of the transcript it replays.
365:       const settled = awaited(children).filter(isTerminal);
366:       const ids = new Set(children.map(c => c.id));
367:       const inbox = this.store.inbox({ threadId: n.assignee.destination.threadId }, true).filter(i => ids.has(i.assignmentId));
368:       const fresh = new Set(inbox.filter(i => i.kind === "needs_input").map(i => i.assignmentId));
369:       const again = new Set(n.restart === "rerun" ? n.carrying : undefined);
370:       const asked = awaited(children).filter(c => asking(c) && (fresh.has(c.id) || again.has(c.id)));
371:       interruption = resumed && n.restart !== "rerun" && asked.length > 0;
372:       const names = this.names(n, parent);
373:       const turn: RunInput["turn"] = resumed ? "resume" : n.restart === "rerun" ? "rerun" : n.answer !== undefined ? "answered"
374:         : n.continuation ? "continued" : "first";
375:       input = {
376:         turn,
377:         resumed: turn !== "first",
378:         restartNote: interruption ? "" : restartNote(n, children, child => this.names(child, n).assignee),
379:         envelope: composeEnvelope(n, names, parent),
380:         ...(n.answer !== undefined ? { answer: n.answer } : {}),
381:         ...(n.continuation ? { continuation: { note: n.continuation.note, ...(n.continuation.handoffPath ? { handoffPath: n.continuation.handoffPath } : {}) } } : {}),
382:         ...(settled.length ? { settled } : {}),
383:         ...(asked.length ? { asked } : {}),
384:         level: n.level, mode: n.mode,
385:       };
386:       delivered = inbox.map(i => i.id);
387:       carrying = asked.map(c => c.id);
388:       carried = new Set(settled.map(c => c.id));
389:     } catch (error) {
390:       this.log(`dispatch(${n.id}) could not compose the turn: ${String(error)}`);
391:       return false;
392:     }
393:     n.status = "running"; n.startedAt = now; n.executions += 1; n.lastActivityAt = now;
394:     delete n.continuation; delete n.cards;
395:     if (carrying.length) n.carrying = carrying; else delete n.carrying;
396:     if (root.id !== n.id) root.lastActivityAt = now;
397:     if (root.budgets) root.budgets.executions += 1;
398:     try {
399:       this.store.transaction(() => {
400:         this.store.update(n, { kind: "admitted", at: now, detail: "admitted" });
401:         this.store.update(n, { kind: "started", at: now, detail: `running: turn ${n.executions}${resumed ? " (resume)" : ""}, level ${n.level}` });
402:         if (root.id !== n.id) this.store.update(root);
403:         this.store.markDelivered(delivered, now);
404:       });
405:     } catch (error) {
406:       this.log(`dispatch(${n.id}) not written, nothing started: ${String(error)}`);
407:       return false;
408:     }
409:     this.heldFor.delete(n.id);
410:     this.touch(n, root);
411:     const controller = new AbortController();
412:     const live: LiveTurn = { controller, rootId: root.id, activeAt: this.clock.monotonic(), interruption, carried };
413:     this.turns.set(n.id, live);
414:     this.rootActivity.set(root.id, now);
415:     let turn: Promise<RunResult>;
416:     try {
417:       turn = Promise.resolve(this.runner.run(n, input, controller.signal));
418:     } catch (error) {
419:       turn = Promise.reject(error instanceof Error ? error : new Error(String(error)));
420:     }
421:     void turn.then(
422:       result => this.turnEnded(n.id, live, result),
423:       error => {
424:         this.log(`run(${n.id}) threw: ${String(error)}`);
425:         this.turnEnded(n.id, live, { kind: "failed", outcome: "provider_error", text: clip(String(error), 1000) });
426:       },
427:     ).finally(() => { if (this.turns.get(n.id) === live) this.turns.delete(n.id); });
428:     return true;
429:   }
430: 
431:   /** Only the live handle's result settles the node: an ended, cancelled or stalled turn has no handle. */
432:   private turnEnded(id: string, live: LiveTurn, result: RunResult): void {
433:     try {
434:       if (this.turns.get(id) !== live) return;
435:       const n = this.store.get(id);
```

<a id="om4"></a>

### OM4

[OpenMausBot/server/runtime/runtime.ts:540](/Users/zzp/zzp/oss-ref/OpenMausBot/server/runtime/runtime.ts:540)（核查行 540–590）

```text
540:     if (n?.status === "running") this.rootActivity.set(n.rootId, this.clock.now());
541:   }
542: 
543:   /** A parked question is answered, by the person unless `by` says otherwise; the next turn carries it. */
544:   answer(id: string, text: string, by?: Answerer): boolean {
545:     const n = this.store.get(id);
546:     if (!n || n.status !== "needs_input") return false;
547:     const now = this.clock.now();
548:     n.answer = clip(text, BRIEF_MAX); delete n.question; delete n.decide; n.status = "queued"; n.lastActivityAt = now;
549:     if (by) n.answeredBy = by; else delete n.answeredBy;
550:     const root = n.parentId ? this.store.get(n.rootId) : undefined;
551:     this.store.transaction(() => {
552:       this.store.update(n, { kind: "answered", at: now, detail: `queued: answered${by ? by.kind === "bot" ? ` by ${by.botId}` : " with its default" : ""}` });
553:       if (root && !isTerminal(root)) { root.lastActivityAt = now; this.store.update(root); }
554:     });
555:     this.touch(n, ...root ? [root] : []);
556:     return true;
557:   }
558: 
559:   /** A newer card replaced one this parked turn waits on: it waits on the newer one. */
560:   followCard(id: string, from: string, to: string): void {
561:     const n = this.store.get(id);
562:     if (!n || n.status !== "needs_input" || !n.cards?.includes(from)) return;
563:     n.cards = [...new Set(n.cards.map(card => card === from ? to : card))];
564:     this.store.update(n);
565:     this.touch(n);
566:   }
567: 
568:   /** Cancel this node and everything under it; abort running turns. */
569:   cancel(id: string, reason = "Stopped by user", outcome: "stopped" | "failed" = "stopped"): void {
570:     const n = this.store.get(id);
571:     if (!n) return;
572:     this.withBatch(() => outcome === "failed" ? this.cancelTree(n, reason, "failed", "interrupted") : this.cancelTree(n, reason, "cancelled", "stopped"));
573:   }
574: 
575:   /** The person stopped the requester's conversation, and stop means stop: everything it handed out ends with it, work
576:    * that never started and teammates mid-turn alike (and what they handed on), and nothing resumes the stopped
577:    * conversation. */
578:   stopRequester(owner: Owner, reason = "Stopped by user"): void {
579:     this.withBatch(() => {
580:       for (const snapshot of this.store.all({ nonTerminal: true })) {
581:         if (!ownsConversation(snapshot, owner)) continue;
582:         const n = this.store.get(snapshot.id);
583:         if (!n || isTerminal(n)) continue;
584:         for (const child of this.store.children(n.id)) {
585:           if (isTerminal(child)) continue;
586:           const unstarted = child.status === "queued" && (child.executions === 0 || child.restart === "rerun");
587:           this.cancelTree(child, !unstarted ? STOPPED_WITH_REQUEST : child.restart === "rerun" ? "Stopped before it resumed" : "Stopped before it started",
588:             "cancelled", "stopped");
589:         }
590:         this.settle(n, "cancelled", "stopped", reason);
```

<a id="cm1"></a>

### CM1

[comma/docs/salix/tasks-background-execution.md:3](/Users/zzp/zzp/oss-ref/comma/docs/salix/tasks-background-execution.md:3)（核查行 3–140）

```text
3: ## Canonical lifecycle
4: 
5: Tasks use Conversation-owned status. Cards only project it. Participants are Agents.
6: The owning Router can complete a delivered one-shot or Loop Task with no pending work or decision. This excludes recurring, Triage, and legacy Workflow Tasks.
7: Messages never reopen Tasks. Escalation means blocked work needs the initiator, not routine approval.
8: Clients show an `escalated` Task as Needs input. A Worker's question card reaches the Router, which sets the Task `escalated` while the person answers and `active` when work resumes.
9: 
10: A Router prompt notice ends the source reply with each Task's confirmed status and its consequence. If the reply is already sent, follow up promptly.
11: Report failed writes truthfully, suppress same-status retries, and explain reopening.
12: Terminal Slack notices keep exact source/target, Session, installation, and IFC checks. They add no internal-write authority and no exactly-once delivery.
13: 
14: ## Ordinary Tasks
15: 
16: Each Task has one Worker. Routers delegate commands and own status. Workers publish Messages.
17: One create-only metadata write commits a new Task and its first command. Earlier failures leave no Task. A same-request retry drops uncommitted Messages.
18: After a grace period, `SalixIM.TaskWorkerWatch` reminds a silent Worker once, then tells the initiator once in that Task.
19: If the Router stops after a Worker result on an active Task, the watch tells the Router once per result. This excludes recurring, Workflow, and Triage Tasks, and a Loop Task while its Loop is active.
20: The watch covers only a Worker whose Salix Session reports activity. A [station Task](#station-tasks) has no such Session.
21: 
22: For a Task with a QQ card, the watch also posts working, blocked and paused notices to that card.
23: 
24: Provider cards and client timeouts cannot complete, cancel, or reopen Tasks. Telegram review cards complete Tasks through owner review only.
25: 
26: ## Station Tasks
27: 
28: A Task with `runs_on` uses a VMM, Cloudflare, physical Station, or a [sandbox](../compute-devices.md#coding-sandboxes) of its own. Its Worker Session runs there.
29: `SalixWeb.StationTasks` invites the station, gives it each Message (`task.put`) and writes its posts into the Task as the Worker (`task.post`).
30: A desktop station must be connected when the Task is made; the Group's Cloud VM need not be: the VM is woken or made, and its station invited and given the Task once the VM is ready.
31: The Worker participant is delivered nothing, and its Session id names no Session Salix runs, so `SalixIM.TaskWorkerWatch` reminds and reports nothing for it.
32: 
33: `SalixIM.StationTaskWatch` watches a station Task instead.
34: A delegation is the latest Message given to the Worker that the Worker did not write; the first Worker Message after it answers it.
35: One timer per active station Task with an unanswered delegation; no scan, no poll.
36: The owner hands each appended Message to the watch: a Message costs no read. A check reads the Task's last 50 Messages and the station's standing (`SalixIM.Ports.TaskStations.standing/2`); once the station has the delegation, it also asks where its Session stands (`task.status`: one request, answered at once, starting nothing there). The next check comes after `recheck_ms` (10 minutes).
37: A delegation older than the 50-Message window is still waited for.
38: The stages below come from the standing and the Session's status. Thresholds count from the delegation; set them in `config :salix_im, :station_task_watch`.
39: 
40: | Stage | Meaning | Default threshold |
41: | --- | --- | --- |
42: | `vm_not_ready` | The Cloud VM or coding sandbox is not `ready`, or the Group has no Cloud VM. For the Cloud VM the Router is told once (`task_worker_stopped`, `vm_not_ready`) | 10 minutes (`vm_not_ready_ms`) |
43: | `station_offline` | The station's connector is not connected | 10 minutes (`station_offline_ms`) |
44: | `not_given` | The station was not given the delegation yet | 10 minutes (`not_given_ms`) |
45: | `running` | The station's Session runs a turn, or waits on work it started. Not a stall | 2 hours (`running_ms`), one `station_task_running` info event |
46: | `idle_no_reply` | The Session runs nothing, has nothing pending and posted nothing, or the station has no Session of the Task left | 10 minutes (`idle_no_reply_ms`), see below |
47: | `cannot_start` | Messages are pending, and the station's runtime does not start a turn. `last_failure` says why | 10 minutes (`cannot_start_ms`), or at once for a sign-in, quota or billing failure |
48: | `given_no_reply` | The station has the delegation and cannot say where its Session stands (a station from before `task.status`, no answer in 10 s, or a Session idle with Messages pending, held) | 30 minutes (`given_no_reply_ms`) |
49: 
50: A standing that cannot be read is no stage: the watch logs it and checks again after `recheck_ms`.
51: For `idle_no_reply` the watch reminds and reports as `SalixIM.TaskWorkerWatch` does inside Salix, with the same Messages and idempotency keys, at most once each per delegation.
52: When the delegation and the Session's idleness (`for_ms`, a duration the station measures) are both `idle_no_reply_ms` old, it appends one `task_worker_nudge` to the Worker, which runs a turn on it, and logs `station_task_nudged`.
53: Idle that long again after the reminder, with no reply, it appends one `task_worker_stopped` to the Router (`reason: stopped_after_reminder`), which ends the Router's `wait_for`.
54: For `cannot_start` there is no reminder. The watch appends `task_worker_stopped` (`reason: cannot_start`, with `last_failure`) once the stage is `cannot_start_ms` old, or at once when `last_failure` reads as a sign-in, quota or billing problem.
55: A `running` Session is never reminded. Sent reminders and reports are read from the Task's Messages, so a restarted watch sends neither twice. A failed append is retried at most 5 times, the stage waiting for it. With no Router to tell, the stall is still logged and counted.
56: A station whose Sessions of the Task ended answers `gone` to `task.put`. Salix removes it from the Task; new Messages do not reach it and the standing is `:not_station`.
57: When a check finds that with the delegation unanswered, the watch appends one `task_worker_stopped` for the Router (`reason: station_left`), logs `station_task_stalled` with stage `station_left`, and ends. A Router told for the epoch is not told again; an answered delegation ends quietly.
58: `place` comes from the Task record's `runs_on` (a Task from before it: the last standing read, else `other`).
59: The watch logs `station_task_stalled` once per delegation and stage: waiting stages when the delegation is as old as the threshold; `idle_no_reply`, `cannot_start` and `station_left` when the Router is told. A reminder that works is no incident.
60: The event carries `group_id`, `conversation_id`, `worker_agent_id`, `stage`, `place` (`cloud_vm`, `sandbox` or `device`), `vm_status`, `station_state`, `pending_messages`, `last_failure`, `epoch_seq` and `age_ms`.
61: The counter `salix.station_tasks.stalled.total{phase, kind}` counts the same events (`phase` is the stage, `kind` the place).
62: A reported delegation answered later logs `station_task_recovered` with its total wait.
63: Each answered delegation records `salix.station_tasks.first_reply.seconds{kind}`.
64: The Cloud Monitoring policy `comma_alerting:station_task_stalled` (P2, staging) fires for `place=cloud_vm` on every stage but `running` and `given_no_reply`, not for a canary.
65: A Task of a Group named in `canary_group_ids` is the [Cloud VM canary](../observability.md#cloud-vm-canary). Its events and samples carry `canary`; two more staging policies watch it.
66: The station reports its own failures (a failed turn, a runtime that did not start) as Worker Messages, which answer the delegation.
67: A desktop station that goes offline is logged and counted only: a closed laptop is no failure.
68: A station from before `task.status` answers an error, taken for `given_no_reply`: Salix, station and VM image release in any order.
69: A restarted watch rebuilds the delegation from the Messages. One younger than `stale_ms` (24 hours) can be reported a second time; an older one is logged as `station_task_stale` and not watched, and its first reply is not recorded.
70: A failure inside the watch is logged as `station_task_watch_failed` and the check is made again; it never stops the Task's owner.
71: 
72: ## Continuation and containment
73: 
74: Follow-ups use the intended Task, not the latest active one. Resumed Tasks keep the new request's authority and audience.
75: Private input or a scheduled result does not become public because the Task already has a public reply.
76: See [IFC](../verification.md) for source and destination checks.
77: 
78: Schedules create bounded work through existing owners. Keep schedule identity, trigger occurrence, and Task activation distinct for retries.
79: An overdue trigger must not cause unbounded synchronous fan-out. The scheduler cannot widen the original disclosure audience.
80: A Task that is not `active` skips its windows and keeps its Schedule; only an ended Task or an unbound Schedule deletes it ([rules](../observability.md#task-schedule-lifecycle)).
81: 
82: ## Background loops
83: 
84: A Loop is Agent-owned C that spinfoam runs on its lease holder. It is not a Schedule, Session, or Task, and has no occurrences or history.
85: Timers, events, and host capabilities drive it. Only `agent.notify` wakes its target Session. It uses `loop:<id>:<dedup_key>` to deduplicate guest retries.
86: 
87: `loop.create` records its path, SHA-256, config, and creator authority. Each load rereads and checks the hash. Changed or deleted files fail.
88: 
89: The next sweep restarts the owner Server of a stranded active Loop, one bounded page per node per minute.
90: Every load bumps the Loop's incarnation. Host calls require the current incarnation.
91: A `loop.state.put` checkpoint returns as `config.state` on the next load.
92: A Loop that returns is `paused(exited)`. A fault reloads it from its checkpoint at most three times an hour, then it is `failed`.
93: Each terminal outcome notifies the Session once. Archive pauses Loops with reason `archive`. Unarchive resumes them.
94: A Loop a Worker creates in a Task belongs to it (one per Task). Only that Task's rounds manage it, and the Task's end deletes it.
95: A [Loop Task](../architecture/DOMAIN_CONCEPTS.md#loop-tasks)'s Loop is written `pending` by the Task's request and gets its program from the Worker. The Task's end or archive ends it and keeps the row as `ended`.
96: 
97: A Loop may declare a trigger (`every_minutes`, or `cron` with an IANA `timezone`) and limits (`max_runs`, `ends_at`, `stop_condition`) on its row.
98: `loop.next_run` answers the trigger's next time after `after_ms`, in the trigger's timezone, and records it as `next_run_at`. After missed windows it answers the latest missed one.
99: Each delivered `agent.notify` is one run (`run_count`); the same source counts once. The run that reaches `max_runs` ends the Loop.
100: The first wake, `loop.next_run` or load at or after `ends_at` ends the Loop, and each node's minute sweep ends one page of the rest.
101: A guest wait (`sf_sleep_ms`, `sf_event_next`) returns after at most 24 hours.
102: 
103: Capabilities are a closed allowlist: `agent.notify`, `loop.state.put`, `loop.state.get`, `loop.ack`, `loop.log`, `loop.next_run`, registry tools classified `safety: read`, environment tools (`env.*`, `device.*`), SSH tools (`ssh.*`), `im_api.internal.read_conversation`, `composio.execute`, `web.http_request`, and `decide`.
104: Spinfoam admits only allowlisted calls. Product Loops also enforce pinned source and owner consent.
105: `composio.execute` permits provider writes. SSH tools permit commands, terminal interaction, file transfers, and host trust changes. `ssh.download` requires a `/drive` destination. No other writes are available.
106: Tools run through the same dispatch and IFC boundary as a round, with the Loop's sealed origin and the creator's tool disclosure.
107: A Loop acts with its creator's authority through the delegated principal `schedule|loop:<id>|<creator>`.
108: `agent.notify` admits six wakes per ten minutes per Loop. One hour of continuous limiting pauses the Loop with reason `budget`.
109: The built-ins (`agent.notify`, `loop.state.*`, `loop.ack`, `loop.log`, `loop.next_run`) bypass dependency admission, so a full Tenant cannot refuse a checkpoint or a wake. Each guest has at most one host call in flight.
110: Tool calls still take a `tool` slot. The node logs refused, timed-out, or failed built-in calls with the Loop and capability.
111: 
112: External events reach a Loop through `POST /v1/agent-groups/:group_id/loops/:loop_id/events` with a group API key.
113: `202` means PostgreSQL kept the event on its Loop, not that the guest processed it.
114: The guest calls `loop.ack` after a quiet decision or a durable downstream handoff. ACK insertion and pending removal share one transaction, fenced by the current incarnation.
115: Event payloads are data. They carry no authority and cannot widen the allowlist.
116: 
117: `loop.webhook` enables, rotates, or revokes one secret inbound URL per Loop. Only the owning Agent can manage it. `enable` keeps an existing URL.
118: `loop.list` and `loop.get` return the saved URL to the owning Agent. The Loop row stores the random 256-bit secret.
119: The secret authorizes event submission to that Loop only. Unknown or revoked secrets return `404` without delivery.
120: Keep the URL private. Rotation or revocation rejects later admissions, but does not cancel an event already admitted.
121: Deletion removes the URL. Pause and archive keep it, but reject events with `409`.
122: 
123: Send `POST /v1/loop-webhooks/:secret` with `Content-Type: application/json` and a JSON object. No Authorization header is required.
124: The event topic is `webhook`, and its payload is the full object.
125: `Idempotency-Key` supplies an optional event ID of at most 128 bytes. Without it, every request gets a fresh ID.
126: The group-key endpoint keeps its event envelope and payload-hash default.
127: Each Loop keeps up to 32 pending 16 KiB events. Repeated IDs keep the original payload and deadline.
128: The Reconciler replays the same IDs after adoption and each minute. Replay cannot restart a failed call in the same object, so guests own bounded provider and model retries.
129: After 15 minutes without ACK, the next owner sweep fails the Loop and keeps pending events.
130: Explicit resume grants 15 more minutes. Process restart does not. Pause keeps pending work. Deletion discards it.
131: Summary queries omit payloads. Active Group payloads total at most 50 MiB, excluding metadata and paused Loops.
132: ACK, Session admission, visible Message append, and external delivery are separate facts. Use stable downstream deduplication keys. Exactly-once external effects are not promised.
133: 
134: Shared Redis admits 60 requests per Loop per minute and 6,000 globally per minute. Global admission runs before secret lookup.
135: Limiting and full mailboxes return `429` with `Retry-After`. Limiter or storage outages return `503`.
136: Telemetry excludes URL secrets. Forward repair must keep pending events and ACKs.
137: 
138: See [Composio triggers](../identity-security.md#composio-trigger-authorization).
139: 
140: Each transition into `active` (create, resume, unarchive) is admitted atomically under the Group's lock. An unarchived Loop that the quota refuses stays `paused(quota)`.
```

<a id="cm2"></a>

### CM2

[comma/docs/agent-runtime.md:3](/Users/zzp/zzp/oss-ref/comma/docs/agent-runtime.md:3)（核查行 3–118）

```text
3: ## Agent and Session
4: 
5: Agents own identity, configuration, and station binding.
6: Sessions own history and control state. Their actor commits by retained-revision CAS through `commit_revision`.
7: Startup, unretained writes, and unknown outcomes reload storage. CAS conflicts discard the resident revision.
8: Activation commits materialization, visible-reply installation, the prompt snapshot, and active status in one CAS.
9: Fence assistant intent before effects. Replayable reads may overlap that fence.
10: Conversation, Participant, and login have separate lifecycles.
11: Resolve configuration with the canonical Agent tenant, not a request-supplied owner.
12: Do not persist a live process or connector-run ID as the stable Agent identity.
13: 
14: Routers coordinate intent and delegate ordinary Worker Tasks.
15: Role instructions do not replace server tool authorization. See [Tools](tools-integrations.md) and [IFC](verification.md).
16: External Sessions are retired. Their stored history stays read-only
17: ([Retired Sessions](architecture/DOMAIN_CONCEPTS.md#retired-sessions)).
18: 
19: ## User dependency liveness
20: 
21: LLMs, compaction, tools, runtimes, and Connectors need bounded lanes, owner identities, deadlines, cancellation, and stale-result fences. They must not block core control or another tenant indefinitely.
22: 
23: Late results must not revive a cancelled owner or obsolete activation.
24: Core delivery staging uses a bounded RPC deadline and owner and Session fences.
25: Model requests have 600 s, including retries. Router round requests have 300 s.
26: A stream fails after 120 s without a first SSE event, or 30 s between events. `: keep-alive` comments are not events.
27: Go Connectors follow this contract. Salix owns liveness.
28: 
29: Unconditional progress excludes S3 and database availability.
30: Keep transient errors retryable. Do not classify a storage outage as poison input.
31: A bounded dependency error is a valid terminal outcome. An unbounded silent retry is not.
32: 
33: ## Input, compaction, and continuation
34: 
35: Accepted pending input must survive owner restart and compaction.
36: Model calls and capacity backoff permit bounded input admission. Storage recovery still blocks it.
37: Slot release notifies one eligible owner. Watches use the global dependency limit, one per owner. Timers cover missed wakes and full watch sets.
38: Reports can batch at activation. Human requests keep separate scopes and order.
39: A late provider request or compactor must not drop fresh input.
40: Keep durable input identity separate from model context.
41: A summary does not authorize additional disclosure or tool requests.
42: Compaction preserves runtime label facts through the actual host transformation.
43: Manual and automatic compaction share durable continuation boundaries.
44: A normal state flush does not promise archive retry or completion. See [Storage](storage-search.md) for format 3 sealing and recovery.
45: 
46: A canonical Router in a generic `wait_for` can yield to a queued human request.
47: A running async tool does not own that slot. Its durable call record and source provenance survive the yield.
48: Yield does not cancel the tool or report the old result as a result of the new request.
49: Active rounds, `auto_wait`, reply repair, and blocking provider obligations keep their guards.
50: The yield commit rechecks the wait and transcript snapshot after current-source runtime input.
51: Yield does not guarantee progress during storage failure or interrupt a running model request.
52: Active Routers cannot yield. Queue pressure prompts delegation, not input reordering.
53: IM and Comma guards keep queued input and send authorization.
54: 
55: Queued input and accepted async operations survive. Nothing claims delivery or cancellation. Waits consume no rounds.
56: Guards stop at five identical results or `input_round_cap` (120). Without a safe notification path, model or guard failures retire locally. Guard wakes do not reset counters.
57: 
58: ## Runtime control and observability
59: 
60: The host owns storage CAS, scheduling, cancellation, transport, external authority, entropy, writes, and presentation effects.
61: Lean selects each step from observations and returns external requests or terminal results. See [Verification](verification.md#shared-executable-kernel-boundary) for the full split.
62: 
63: Later result reads do not replace earlier reader-page bodies. This keeps page prefixes, but does not guarantee provider cache hits.
64: Inbound attachments become workspace-file path notes. Only tool reads by image-capable models request image bytes.
65: Projection cannot mutate the Session. Response acceptance owns those writes.
66: Request guidance grants no tool authority or delivery guarantee.
67: 
68: Restart planning reconciles durable capability requests with their Session executions.
69: Stored outcomes survive. Lookup retries are bounded. Tools never re-execute.
70: Direct-poll results do not wake the model. See [callback recovery](tools-integrations.md#capability-request-recovery).
71: 
72: No transport retry follows successful stream data.
73: Chat streams need `[DONE]` or a known finish reason. Otherwise they return retryable `incomplete_stream`.
74: `length` returns `output_token_limit` before argument validation. Completed invalid arguments are not retryable.
75: Status and alerts must expose terminal errors.
76: 
77: An archive failure cannot fail the Agent task.
78: See [Observability](observability.md) for loss and confidentiality limits.
79: 
80: ### Request caching
81: 
82: A request is the stored prompt, stored context, and the delta that acceptance stores.
83: Turn rules, miniskill selections, and interaction-tool reminders are stored.
84: Chat and Responses send later runtime messages as `get_runtime_message` calls.
85: Anthropic gets runtime state as `system` messages and external content as user text.
86: Only kernel-built messages change role. Text and external tags cannot select it.
87: Compaction, prompt changes, acknowledged attachments, archive advances, and extended tool-result groups can prevent cache reuse.
88: Tests prove request structure only. Live cache hits, cost, and rule-following remain unverified.
89: Claude thinking requests set `block_binding` to `drop_block`. The `llm_input_transformations` warning lists drops.
90: 
91: ### Working state and durable fences
92: 
93: `InternalSessionStore.write_revision/3` changes an owner-local working Revision without acknowledging storage.
94: `durable_fence/4` persists through snapshot CAS. Conflicts fail closed without replaying plans against another owner state.
95: 
96: Ambiguous CAS compares raw read-back with the retained upload bytes.
97: Four settlement attempts precede four read-only attempts. Exhaustion returns `commit_indeterminate` without replay authority. A foreign version means conflict.
98: `flush_id` is diagnostic, not proof of durable success.
99: 
100: Input acknowledgments, including duplicates, and later effects wait for the fence.
101: A working-state ledger hit cannot confirm durable acceptance.
102: Only a native CAS result or committed revision can resume the fence continuation. The host cannot fabricate success.
103: The first tool fence includes assistant intent and running-call recovery records.
104: 
105: After resolution and authorization, batches of at most four trusted replayable reads can start while persistence runs.
106: `Tools.replayable_read?/1` owns eligibility. HTTP, plugin, script, mixed, and larger batches dispatch only after intent persists.
107: Failed persistence cancels speculative dependencies and withholds results. No exactly-once external execution is promised.
108: The owner joins the fence before another mailbox entry can change the revision.
109: 
110: Provider output stays gated until the fence succeeds.
111: A completion queues without a wake while a batch sibling still runs. The last settlement wakes and materializes every queued result.
112: Speculation needs no due sibling settlement, a quiet mailbox, and no LLM, compaction, or reply-backoff hold.
113: 
114: Terminal results without workspace or skill events use the Session checkpoint as their receipt.
115: Mutations and callback setup keep workspace receipts. Recovery never repeats an interrupted effect automatically.
116: A failed fence keeps provider output gated, and settlement retry keeps the tool result.
117: The next activation uses the committed revision without repeating the completed tool.
118: 
```

<a id="cm3"></a>

### CM3

[comma/docs/compute-devices.md:90](/Users/zzp/zzp/oss-ref/comma/docs/compute-devices.md:90)（核查行 90–100）

```text
90: Archive and restore are best effort; after bounded recovery fails, rebuild the exact VM. Local disk loss needs no further approval and must not block a release.
91: A Container's disk lives only as long as the Container. Salix never starts a ready VM's stopped Container empty: it seals the Gateway control and releases the Container, as an archive does, so the VM is `archived` with its last archive and wakes from it.
92: Salix never archives a stopped Container; with no archive the VM starts empty and its record keeps `container_loss`.
93: A wake's Container restores the archive before it starts its station; if it cannot, it exits and no station connects.
94: An archive is the Container's whole `/workspace` tree: the station data directory `/workspace/.comma/station` and the home `/workspace/.salix/sprite-home` (`/home/sprite` links to it).
95: It leaves out live database files (snapshots travel instead), `run/` runtime state (a restore drops it), runtime homes' `.tmp`, regenerable caches under the home (`.cache`, `.npm/_cacache`, `.codex/tmp`, package-manager stores), and links out of `/workspace`.
96: Each Task's Session starts with an empty workspace of its own under `/workspace/.comma/station/sessions/`, kept until that Session is deleted.
97: `HOME` is the archived `/home/sprite/.local/share/salix/connector-home` (`.codex`, `.claude` too); restored entries get new timestamps at wake.
98: `pip install --user` (`PYTHONUSERBASE=/home/sprite/.local`, outside `HOME`) and `npm install --global --prefix /home/sprite/.local` land under the archived `/workspace/.salix/sprite-home/.local` and survive.
99: `npm install --global` without `--prefix` lands in the image's `/usr/local` and is gone at the next wake.
100: Nothing outside `/workspace` survives a wake: it is the image.
```

<a id="cm4"></a>

### CM4

[comma/docs/storage-search.md:1](/Users/zzp/zzp/oss-ref/comma/docs/storage-search.md:1)（核查行 1–15）

```text
1: # Storage and search
2: 
3: ## Durable facts and projections
4: 
5: Canonical Conversation metadata, Message slots, and explicit tombstones stay in S3.
6: PostgreSQL Task search is a bounded rebuildable projection, not a source of Conversation truth.
7: Control metadata, credentials, billing grants, and execution state are not disposable because another store mirrors them.
8: Use the owner-approved scope and [release fences](release-operations.md) for any rebuild or migration.
9: 
10: Conversation metadata, Messages, Participants, and provider receipts are separate collections.
11: Use segmented or directory-sharded access for growing data.
12: Do not reconstruct a full history on an interactive request path.
13: 
14: ## Internal Session format 3
15: 
```

<a id="oc1"></a>

### OC1

[openclaw/docs/tools/subagents/operations.md:11](/Users/zzp/zzp/oss-ref/openclaw/docs/tools/subagents/operations.md:11)（核查行 11–145）

```text
11: ## Concurrency
12: 
13: Each spawning session has its own in-process queue for ordinary sub-agents. The setting
14: `agents.defaults.subagents.maxConcurrent` limits concurrent child runs for that
15: session (default `8`). Independent sessions have independent budgets, so one
16: busy session does not consume another session's sub-agent slots. A nested
17: orchestrator's children use that orchestrator's budget, not its parent's.
18: 
19: The budget belongs to the child's immediate spawning/controller session.
20: Changing where a child's completion is delivered does not move its execution
21: to another session's budget. Accepted runs above the execution limit queue until
22: a slot is available.
23: 
24: [Swarm](/tools/swarm) collector children (`collect: true`) instead use a dedicated
25: `subagent:swarm:<schedulerGroupKey>` lane. Its cap is the group's resolved
26: `tools.swarm.maxConcurrent` (default `32`), independent of the parent's ordinary
27: `subagent:<immediate session>` lane. An ordinary spawn from the same parent can
28: start while its Swarm lane is full. Ordinary children spawned by a collector use
29: that collector's own session lane. Each running collector costs one model stream
30: and one Code Mode worker isolate; tune the Swarm cap for the Gateway's resources.
31: 
32: `maxChildrenPerAgent` is a separate admission limit on active children per
33: session (default `5`); increasing execution concurrency does not raise that
34: limit. Collector admission instead uses Swarm's `maxChildrenPerGroup` (default
35: `50`) and `maxTotalPerGroup` (default `200`); raising execution concurrency does
36: not raise either group limit. [Codex-native subagents](/plugins/codex-harness) use Codex's own scheduler
37: and limits independently of these OpenClaw queues.
38: 
39: Suspended completion deliveries do not block new work. Native subagents, ACP
40: sessions, and visible sessions retain their normal active-run limits and
41: authorization checks independently of the delivery backlog.
42: 
43: If a completed child's ownership changes while a reply reactivates it, that
44: continuation ends with a normal error before the model starts. Your message stays
45: in the child session's history, and the current child owner remains unchanged.
46: Inspect the session before sending another instruction.
47: 
48: OpenClaw warns when the delivery backlog reaches 25. Within a Gateway process,
49: unchanged backlog counts do not repeat the warning every sweep. A count change
50: at or above 25, or a return to that threshold after recovery, produces a new
51: warning. The backlog size does not discard results or change their retention.
52: 
53: When completion delivery expires while the requester is busy, OpenClaw hands
54: the result to a later requester wake. If that wake also ends without delivering
55: it, the delivery is recorded as failed right away instead of staying suspended;
56: the result and the earlier blocked-delivery notice are kept.
57: 
58: A suspended delivery expires after seven days. The warning records its run and
59: session identifiers, original delivery error, and suspension time. Expiry ends
60: automatic delivery; it does not turn a successful child execution into a failure.
61: For a retained run, `/subagents info <runId>` shows the captured result, discarded
62: delivery status, and original error, even after the run leaves the recent list.
63: Inspect that result or available child session history and ask the requester to
64: continue. Cleanup and retention still apply: `cleanup: "delete"` can remove the
65: run, and hidden session cleanup can remove its transcript. Expiry does not promise
66: that deleted results remain recoverable.
67: 
68: ## Liveness and recovery
69: 
70: OpenClaw does not treat `endedAt` absence as permanent proof that a
71: sub-agent is still alive. When the reading process can verify a current
72: execution owner or an exact queued collector reservation, an unended run keeps
73: counting regardless of age. Persisted metadata alone does not establish that
74: ownership in another process. Other unended runs stop counting as active/pending
75: after the stale-run window
76: (2 hours, or the configured run timeout plus a short grace period,
77: whichever is longer). These retained counts govern `/subagents list`,
78: status summaries, descendant completion gating, and per-session concurrency
79: checks; they are not proof that an executor is live.
80: 
81: Normal completion uses that execution's wait or lifecycle result, then follows
82: completion delivery and retry. A collector that yields retains its terminal timing
83: and reply even if a later turn advances the child session. Retained routing
84: metadata does not keep the child running.
85: 
86: A graceful Gateway shutdown records the top-level requesters of running children,
87: then cancels the children through the ordinary abort path. They settle terminally
88: and quietly, without completion announcements or failure notices to their parents
89: during shutdown. Only the root requester receives the standard resume input at
90: startup. Children are not independently resumed, and the Gateway does not adopt
91: old child tasks or reconstruct requester completion turns.
92: 
93: The parent uses its transcript and the existing sub-agent tools to inspect prior
94: work, then can send a fresh instruction to a retained child or spawn a replacement.
95: Check whether files or external actions already changed before repeating work.
96: New execution uses current authority and the session's current tool policy.
97: 
98: If a requester wake is refused because the child's completion owner changed,
99: that attempt ends instead of retrying indefinitely. The same requester and wake
100: generation can still record a result already delivered after child cleanup. Otherwise, OpenClaw records failed delivery and attempts to append a
101: short notice to the requester session. If that session is unavailable, the failure
102: is logged without retrying the wake. Retained wakes converge on their next
103: attempt; no manual database edits are needed.
104: 
105: A crash or `SIGKILL` cannot write a shutdown marker. Startup can still resume an
106: eligible root requester from its persisted run identity in the immediately preceding
107: Gateway lifetime. Children do not resume independently. Inspect their saved work
108: before sending a fresh instruction to the same retained child session. A stopped
109: execution is not a yielded pause, and a replacement does not inherit workspace or
110: publication ownership. If the root cannot resume, send a new message to continue.
111: Reversible suspension does not mark or cancel children.
112: See [Restart recovery](/gateway/restart-recovery).
113: 
114: Registry hydration, resource cleanup, and normal retention remain separate from
115: execution resumption. Persisted records alone do not prove a live executor, grant
116: permissions, or launch another model turn. Already-produced outbound messages and
117: media keep their delivery queue.
118: 
119: When shutdown begins, an active retention sweep finishes its current cleanup
120: instead of draining the entire expired backlog. Remaining run records stay saved
121: for cleanup after restart, including partially cleaned collector groups.
122: 
123: When a detached cleanup attempt logs `subagent cleanup finalize failed`, its
124: retries use bounded backoff in the current Gateway process. If those retries are
125: exhausted, the run remains recorded with incomplete cleanup; inspect the warning
126: to identify the failing operation. Unrelated
127: sub-agent completions do not restart failed cleanup or reset its retry budget.
128: Descendant completion still wakes the current requester ancestors waiting on that
129: work. These cleanup retries are separate from [completion delivery](/tools/subagents/announce).
130: 
131: When required registration has an unknown outcome or retained registry state
132: forbids deleting the child session, a Gateway-hosted ordinary spawn's error keeps
133: the child's session and run identifiers. If the first cancellation attempt also
134: fails, the error reports unconfirmed termination and whether Gateway cleanup was
135: scheduled. The Gateway makes at most one tracked follow-up cancellation attempt,
136: rechecking the exact run owner before dispatch. If termination still cannot be
137: confirmed, it logs a warning and keeps the child's admission slot until the
138: child controller retires or Gateway shutdown takes over. The child session stays
139: intact. Provisional cleanup runs once; a failed collector launch keeps its FIFO
140: slot when its failure cannot be settled, until shutdown.
141: Cleanup already in progress remains joined. Inspect the retained child and
142: cleanup error before retrying the spawn.
143: 
144: <Note>
145: If a sub-agent spawn fails with Gateway `PAIRING_REQUIRED` /
```

<a id="oc2"></a>

### OC2

[openclaw/docs/tools/subagents/tool-reference.md:260](/Users/zzp/zzp/oss-ref/openclaw/docs/tools/subagents/tool-reference.md:260)（核查行 260–300）

```text
260: </ParamField>
261: <ParamField path="worktree" type="boolean" default="false">
262:   Provision a managed git worktree for a hidden or visible native sub-agent. Acceptance returns before checkout and setup finish; the first turn waits for the managed workspace. ACP does not support this option.
263: </ParamField>
264: For a same-agent repository-only parent, a cloud-profile child inherits an independent
265: repository workspace instead of creating a Gateway checkout. It keeps the parent
266: repository URL, selected ref, accepted base and checkpoint; setup permission is
267: limited by both parent and caller. Omit `worktreeName` and `worktreeBaseRef`. The
268: Gateway creates the child without an initial turn, then dispatches it before
269: sending its task. A disk-authoritative parent exports current private Git history
270: and working files while its workspace is quiesced. The child gets its own
271: checkpoint, never the parent’s disk or old initialization mirror. The parent
272: keeps its disk and staging index; the child starts with the exported HEAD and
273: working files, not a copy of the parent’s staging index.
274: 
275: <ParamField path="worktreeName" type="string">
276:   Optional managed-worktree name matching `[a-z0-9][a-z0-9-]{0,63}`. Pass a lowercase slug, not a branch name such as `codex/review`; OpenClaw supplies the `openclaw/` branch prefix. Invalid names are rejected before child creation. Used with `worktree: true` and `runtime: "subagent"`; hidden native children ignore this selector when `worktree` is false or omitted.
277: </ParamField>
278: <ParamField path="worktreeBaseRef" type="string">
279:   Optional git base ref for the managed worktree. Omit to use the fetched or cached default branch from `origin`, or the primary checkout's current `HEAD` commit when no `origin` remote is configured. An unavailable configured `origin` never falls back to local `HEAD`. Used with `worktree: true` and `runtime: "subagent"`; hidden native children ignore this selector when `worktree` is false or omitted.
280: </ParamField>
281: 
282: <Warning>
283: `sessions_spawn` does **not** accept channel-delivery params (`target`,
284: `channel`, `to`, `threadId`, `replyTo`, `transport`). Native sub-agents report
285: their latest assistant turn back to the requester; external delivery stays with
286: the parent/requester agent.
287: </Warning>
288: 
289: With `visible: true`, `group`, `model`, `cwd`, `projectId`, `projectGitUrl`, and a same-agent `context: "fork"` are supported. Reserve this durable mode for a separate session the user requests or needs to revisit and steer independently; it appears in the sidebar when the web UI is available and still works without it. Internal QA, coding, review, and test lanes stay ordinary subagents even when they produce a PR or report or need isolated source work. Hidden native workers can request a managed worktree with `worktree: true`; an isolated checkout does not require a sidebar session. Pass `group` to place the new session in that sidebar group atomically; omitted or blank values leave it ungrouped. A sandboxed target restricts `cwd` to that agent's workspace. Non-admin callers may use `cwd` only inside a configured agent workspace. With `worktree: true`, omitting `cwd`, `projectId`, and `projectGitUrl` inherits the same-agent parent's live managed repository or directly selected registered project and creates a separate worktree. Other spawns use the target agent workspace. For another repository, omit `cwd` and select exactly one of `projectId` or `projectGitUrl`; both reuse the existing New session preparation flow at ordinary write scope. Add `worktree: true` for a separate managed worktree. Project selection does not bypass the target sandbox or grant permission to run worktree setup scripts. Do not replace a rejected persistent spawn with the synchronous `openclaw agent` CLI, whose command deadline defaults to 600 seconds. Thread binding, `mode: "session"`, thinking overrides, `lightContext`, and attachment staging are unavailable on this path because visible sessions are persistent dashboard sessions created through `sessions.create`. The default `mode: "run"`, empty `attachments`, and an empty `attachAs.mountPath` are accepted without changing that behavior. The new dashboard child inherits the requester's effective tool-policy ceiling before its first turn, except for an operator-configured [deny-only target delegation grant](/tools/subagents/tool-policy#delegate-tools-to-a-coding-agent). Session listing and addressing obey `tools.sessions.visibility`; the default `all` scope covers sessions across agents on the Gateway for unsandboxed callers. Cross-agent access is on by default and governed by `tools.agentToAgent`; use `allow` to restrict agent pairs or set `enabled: false` to block ordinary cross-agent access (requester-owned native subagent and ACP child sessions stay reachable under `tree` or `all`). Set `agent` for same-agent-only access, `tree` for current plus spawned scope (main retains its same-agent exception), or `self` for current-session-only access. Sandbox spawned-only clamps still apply. Cross-agent owned children are included by `tree`, not `agent`; preserve explicit `tree` for that workflow. See [Session tools](/concepts/session-tool#visibility) and [Managed worktrees](/concepts/managed-worktrees).
290: 
291: Hidden native children accept `projectId`, `worktree: true`, `worktreeName`, and `worktreeBaseRef`, including with `completionTarget: "parent"`. They keep the native subagent registry, completion routing, and `cleanup` behavior. Managed preparation records the same session worktree binding used by visible sessions; the first turn starts only when that checkout is ready.
292: 
293: If a call fails with `Parameters require visible=true`, omit the named `group` or `projectGitUrl` to keep the hidden runtime. Cloud placement profiles also require a visible worktree session. These errors include the exact corrected visible call, with incompatible completion, threading, attachment, swarm, and ACP-only options removed. Use that call only when a separate persistent session is intended. ACP cannot use managed-worktree parameters; select `runtime: "subagent"` or omit those parameters.
294: 
295: A visible spawn normally retains the requesting agent as its creator; a required sandbox instead preserves the parent's creator provenance. Its initial owner is the verified active human requester only when that person matches the parent session's human owner; otherwise it is the requesting agent. The accepted result doubles as a receipt with `childSessionKey`, `runId`, a Control UI `sessionUrl` (omitted when the Control UI is disabled), and an `owner` record. When acknowledging the spawn in a channel, put the session URL on the first line and `Owner: <label>` on the second so the user can open the session and see who is responsible. Owners can be reassigned later; see [Multi-user mode](/concepts/multi-user#agent-spawned-sessions).
296: 
297: ### Task names and targeting
298: 
299: `taskName` is a model-facing handle for orchestration, not a session key.
300: Use it for stable child names such as `review_subagents`,
```

<a id="oc3"></a>

### OC3

[openclaw/docs/tools/subagents/tool-reference.md:510](/Users/zzp/zzp/oss-ref/openclaw/docs/tools/subagents/tool-reference.md:510)（核查行 510–545）

```text
510: List entries include the native `runId`, child `sessionKey`, status, outcome,
511: and delivery status. A yielded child remains `waiting` until its continuation.
512: For an external wait, its controlling parent can send a continuation with
513: `sessions_send`; yielding itself does not schedule external work.
514: 
515: A yielded child that only an external continuation can resume also reports
516: `pausedForMs`, the milliseconds since it yielded, in list entries and in
517: `action: "wait"` run snapshots. The list text appends it, for example
518: `waiting for external continuation, paused 1d 18h`. The age comes from the
519: recorded yield time (`endedAt`). It is absent for running or finished runs,
520: parents waiting on children, and collectors. It is read-only: it does not expire
521: the wait, change when anything settles, or say whether a continuation was sent
522: or received.
523: 
524: Use `action: "cancel"` with a returned `runId` to stop that native run and its
525: descendants. Cancellation requires current controller authority; read access to
526: history or completion results does not grant control. ACP session controls,
527: not this tool, own ACP cancellation.
528: 
529: Messages and control have distinct effects. `sessions_send` with
530: `mode: "steer"` injects guidance into an active supported run and rejects an
531: idle target. `mode: "followup"` starts or queues another turn without steering.
532: `mode: "notify"` only queues context for the target's next turn, returning
533: `status: "queued"`, `durability: "process"`, and `runStarted: false`; it neither
534: wakes the target nor proves the message was read. This uses the existing
535: bounded system-event queue: notifications do not survive a Gateway restart,
536: and older queued events can be evicted when the queue fills. Exact-incarnation
537: access grants cannot enqueue notifications beyond their lifetime. Omitting
538: `mode` preserves automatic routing. Its
539: `targetDisposition` describes admission, while its `delivery.status` describes
540: the later reply delivery. Neither proves completion. At the Gateway,
541: `chat.send` with `queueMode: "steer"` gives guidance at the supported runtime
542: boundary; `queueMode: "interrupt"` replaces active execution. The deprecated
543: `sessions.steer` RPC retains its documented interrupt behavior. An operator's
544: `sessions.send` to a paused native child resumes its existing task and original
545: completion audience. Use cancellation when the task itself should stop.
```

<a id="he1"></a>

### HE1

[hermes-agent/tools/delegate_tool.py:552](/Users/zzp/zzp/oss-ref/hermes-agent/tools/delegate_tool.py:552)（核查行 552–668）

```text
552: def delegate_task(
553:     goal: Optional[str] = None, context: Optional[str] = None, tasks: Optional[list[dict[str, Any]]] = None,
554:     max_iterations: Optional[int] = None, role: Optional[str] = None, background: Optional[bool] = None,
555:     output_schema: Optional[dict[str, Any]] = None, images: Optional[list[str]] = None, action: Optional[str] = None,
556:     subagent_id: Optional[str] = None, message: Optional[str] = None, parent_agent=None,
557:     credentials_cfg: Optional[dict[str, Any]] = None,
558: ) -> str:
559:     """Spawn child agents (single ``goal`` or ``tasks=[...]`` batch) or control running ones. ``action``
560:     list/steer/stop run synchronously and bypass the pause gate, depth limit and async dispatch. ``role`` is legacy
561:     (per-task beats top-level; capability is depth-derived). Returns JSON with one results entry per task, or a
562:     dispatch handle when running in the background."""
563:     if parent_agent is None:
564:         return tool_error("delegate_task requires a parent agent context.")
565: 
566:     normalized_action = (action or "").strip().lower()
567:     if normalized_action in _CONTROL_ACTIONS:
568:         return _handle_control_action(normalized_action, subagent_id, message, parent_agent)
569:     if normalized_action and normalized_action != "spawn":
570:         return tool_error(f"Unknown action '{action}'. Use spawn (default), list, steer, or stop.")
571: 
572:     # Operator kill switch (TUI / delegation.pause RPC): blocks NEW spawns only.
573:     if is_spawn_paused():
574:         return tool_error(
575:             "Delegation spawning is paused. Clear the pause via the TUI "
576:             "(`p` in /agents) or the `delegation.pause` RPC before retrying."
577:         )
578: 
579:     top_role = _normalize_role(role)
580:     # background applies to single tasks AND batches: a batch is ONE async unit
581:     # that joins on every child and re-enters as a single consolidated message.
582:     background = is_truthy_value(background, default=False) if background is not None else False
583: 
584:     depth = getattr(parent_agent, "_delegate_depth", 0)
585:     max_spawn = _get_max_spawn_depth()
586:     if depth >= max_spawn:
587:         return tool_error(
588:             f"Delegation depth limit reached (depth={depth}, max_spawn_depth={max_spawn}). Raise "
589:             f"delegation.max_spawn_depth in config.yaml if deeper nesting is required (no hard ceiling, but each level "
590:             f"multiplies API cost)."
591:         )
592: 
593:     cfg = _load_config()
594:     default_max_iter = cfg.get("max_iterations", DEFAULT_MAX_ITERATIONS)
595:     # Caller-supplied max_iterations is ignored: the config value is authoritative
596:     # so budgets stay predictable (kwarg kept for internal callers/tests).
597:     if max_iterations is not None and max_iterations != default_max_iter:
598:         logger.debug(
599:             "delegate_task: ignoring caller-supplied max_iterations=%s; using delegation.max_iterations=%s from config",
600:             max_iterations, default_max_iter,
601:         )
602:     max_children = _get_max_concurrent_children()
603:     task_list, err = _normalize_task_list(goal, context, tasks, output_schema, top_role, max_children)
604:     if not err:
605:         task_schemas, err = _coerce_task_schemas(task_list, output_schema)
606:     if not err:
607:         task_images, err = _coerce_task_images(task_list, images)
608:     if not err:
609:         # One route per task from the active delegation provider (delegation.backend), or from credentials_cfg
610:         # (internal callers only, e.g. /review → auxiliary.review: a per-call routing owner shaped like the
611:         # delegation section, kept together with its fallback policy through child construction). Explicit-pin
612:         # preflight failures (e.g. pinned delegation.command missing from PATH) refuse the spawn loudly (#80450).
613:         routes, err = _routes_for(task_list, cfg, credentials_cfg, parent_agent)
614:     if err:
615:         return tool_error(err)
616:     # Fail closed per task: a task its backend cannot route is refused alone (its entry carries the error); the call
617:     # is a tool error only when no task can run.
618:     runnable = [r for r in routes if not r.error]
619:     if not runnable:
620:         return tool_error(" ".join(dict.fromkeys(r.error for r in routes)))
621:     refused = [r.refused_entry(i) for i, r in enumerate(routes) if r.error]
622:     # Batch-level model/provider labels (transcript headers, completion block): blank when tasks took different
623:     # routes, so each child reports what it actually runs on.
624:     creds = runnable[0].creds if all(r.creds == runnable[0].creds for r in runnable) else dict.fromkeys(runnable[0].creds)
625:     err = _oneshot_spawn_budget(parent_agent, len(runnable))
626:     if err:
627:         return tool_error(err)
628: 
629:     overall_start = time.monotonic()
630:     # Live transcripts: cache/delegation/live/<id>/task-<n>.log per task, a side channel with zero effect on message
631:     # content or prompt caching. Best-effort: on failure live_paths is empty and delegation proceeds.
632:     #
633:     # The transcripts' profile home is resolved from stable parent-owned
634:     # state (the parent's per-profile SessionDB path), NOT ambient
635:     # get_hermes_dir(): this thread may have crossed a raw threading.Thread
636:     # boundary that dropped the session's _HERMES_HOME_OVERRIDE ContextVar,
637:     # and process-wide HERMES_HOME is unstable under concurrent
638:     # multi-profile workers — either way transcripts could land in the
639:     # wrong profile (#91996). state.db sits directly under the home, so
640:     # its parent IS the home; None falls back to today's ambient resolve
641:     # (with a warning — that fallback is exactly the #91996 failure mode).
642:     _live_home = _parent_live_home(parent_agent)
643: 
644:     from tools.delegation_live_log import create_live_transcripts
645:     live_deleg_id, live_writers, live_paths = create_live_transcripts(
646:         task_list, context, model=creds.get("model"), provider=creds.get("provider"),
647:         home=_live_home,
648:     )
649:     if refused:  # settled before anything runs: transcripts and manifest show the refusal (async units skip them)
650:         _settle_refused_transcripts(refused, live_deleg_id, live_writers, _live_home)
651:     _announce_batch(parent_agent, len(task_list), live_deleg_id)
652:     origin = _capture_origin()
653: 
654:     children, err = _build_children(
655:         task_list, task_schemas, routes, top_role=top_role, max_iterations=default_max_iter, parent_agent=parent_agent,
656:         live_deleg_id=live_deleg_id, live_writers=live_writers, task_images=task_images,
657:     )
658:     if err:
659:         return tool_error(err)
660:     batch = _Batch(
661:         task_list, children, parent_agent, creds, context, top_role, max_children,
662:         live_deleg_id, live_writers, live_paths, *origin, overall_start,
663:         live_home=_live_home, refused=refused,
664:     )
665:     return _run_batch(batch, background)
666: 
667: 
668: # ── OpenAI function-calling schema ──────────────────────────────────────────
```

<a id="he2"></a>

### HE2

[hermes-agent/tools/delegate_tool_dispatch.py:432](/Users/zzp/zzp/oss-ref/hermes-agent/tools/delegate_tool_dispatch.py:432)（核查行 432–496）

```text
432: def _dispatch_background(batch: _Batch) -> str:
433:     """Dispatch the call as independent async units (see ``_units_of``) and return the tool result JSON. Every unit
434:     of one call shares ONE pool slot (``slot_key``), so grouping never changes capacity accounting. Falls back to
435:     running synchronously (with an explanatory ``note``) when the session cannot receive detached completions or the
436:     async pool is at capacity."""
437:     from tools.delegate_tool import _get_max_async_children
438:     wake_sid = _resolve_async_wake_sid(
439:         batch.origin_wake_sid, batch.origin_session_history_delivery,
440:         oneshot_session=getattr(batch.parent_agent, "_oneshot_session", None) is True,  # agent_is_oneshot's pin
441:     )
442:     if wake_sid is None:
443:         logger.info("delegate_task: async delivery unsupported on this session runtime; running the batch synchronously instead.")
444:         return _run_sync_with_note(batch, "no_async")
445: 
446:     parent_agent = batch.parent_agent
447:     session_key, origin_ui_session_id = _resolve_async_session_key(parent_agent, batch.origin_ui_session_id)
448:     routing = dict(
449:         session_key=session_key, origin_ui_session_id=origin_ui_session_id, origin_session_id=wake_sid,
450:         parent_session_id=getattr(parent_agent, "session_id", None), max_async_children=_get_max_async_children(),
451:     )
452: 
453:     units = [replace(unit, refused=[]) for unit in _units_of(batch)]
454:     dispatched: list[tuple[_Batch, str]] = []
455:     inline_results: list[dict] = []
456:     slot_key: Optional[str] = None
457:     for k, unit in enumerate(units):
458:         # One unit keeps the live-transcript directory's id so the returned delegation_id matches
459:         # cache/delegation/live/<id>/; several units suffix it (-1, -2, ...) and the call keeps the bare id.
460:         unit_id = batch.live_deleg_id if len(units) == 1 else (f"{batch.live_deleg_id}-{k + 1}" if batch.live_deleg_id else None)
461:         unit.unit_id = unit_id = unit_id or _new_delegation_id()  # fixed before the runner can start
462:         # The worker can start before admission returns. Detach only this unit:
463:         # unsubmitted units must still receive parent stops while a fallback runs.
464:         for _, _, child in unit.children:
465:             _detach_child(parent_agent, child)
466:         dispatch = _dispatch_unit(unit, unit_id, slot_key, routing)
467:         if dispatch.get("status") == "dispatched":
468:             slot_key = slot_key or dispatch["delegation_id"]
469:             dispatched.append((unit, dispatch["delegation_id"]))
470:             continue
471:         _restore_parent_cancellation(unit)
472:         if not dispatched:
473:             logger.info(
474:                 "delegate_task: async pool at capacity (%s); running the whole batch synchronously instead.",
475:                 dispatch.get("error", "rejected"),
476:             )
477:             return _run_sync_with_note(batch, "at_capacity")
478:         # Later units of an admitted call share its slot and cannot be capacity-rejected; a scheduler failure runs
479:         # the unit inline so no task is silently dropped.
480:         logger.warning("delegate_task: unit %d/%d not accepted (%s); running it inline.", k + 1, len(units), dispatch.get("error"))
481:         inline_results.extend(_execute_and_aggregate(unit)["results"])
482:     payload = _dispatched_payload(batch, dispatched)
483:     if inline_results:
484:         payload["inline_results"] = inline_results
485:     return json.dumps(payload, ensure_ascii=False)
486: 
487: def _run_batch(batch: _Batch, background: bool) -> str:
488:     """Tool result JSON: a dispatch handle (background) or the joined combined results."""
489:     from tools.delegate_tool import session_joins_delegation
490:     # Every unit of this call shares task_list, so its last joined unit emits the call's one row.
491:     begin_delegation_run(
492:         batch.task_list, subagents=len(batch.children), depth=getattr(batch.parent_agent, "_delegate_depth", 0) + 1,
493:     )
494:     if background and not session_joins_delegation(batch.parent_agent):
495:         return _dispatch_background(batch)
496:     return json.dumps(_execute_and_aggregate(batch), ensure_ascii=False)
```

<a id="he3"></a>

### HE3

[hermes-agent/website/docs/user-guide/features/delegation.md:208](/Users/zzp/zzp/oss-ref/hermes-agent/website/docs/user-guide/features/delegation.md:208)（核查行 208–233）

```text
208: 
209: The dispatch handle lists each unit (`units[].delegation_id`, `group`, `task_indexes`); unit ids are the call's id suffixed `-1`, `-2`, …, and every unit of one call shares a single slot of `delegation.max_concurrent_children`, so grouping never changes capacity accounting (the worker pool grows to the number of live units so no unit waits behind a full pool). An orchestrator subagent waits for its whole batch in the current turn so it can synthesize the results.
210: 
211: - **Maximum concurrency:** 10 tasks by default (configurable via `delegation.max_concurrent_children` or the `DELEGATION_MAX_CONCURRENT_CHILDREN` env var; floor of 1, no hard ceiling). Batches larger than the limit return a tool error rather than being silently truncated.
212: - **Thread pool:** Uses `ThreadPoolExecutor` with the configured concurrency limit as max workers
213: - **Progress display:** In CLI mode, a tree-view shows tool calls from each subagent in real-time with per-task completion lines. In gateway mode, progress is batched and relayed to the parent's progress callback. CLI and TUI completion notices use task-first titles such as `Subagent Task Completed: Review changes`; multi-task groups use the group name and task count. Unsuccessful or incomplete work gets a corresponding status label. These compact notices do not replace the full results delivered to the parent agent.
214: - **Result ordering:** Within a unit, results are sorted by task index to match input order regardless of completion order; `TASK i/N` labels index the whole call
215: - **Cancellation:** Follow-up messages and stopping the current turn (Ctrl+C, Esc, the Desktop/TUI Stop button, an ACP cancel) do not cancel a top-level background batch. The `/stop` command (gateway or CLI) or closing/resetting the owning session ends its background children and every synchronous descendant beneath them; each stopped child still returns as a completion with `status="interrupted"` and its partial output
216: 
217: Synchronous single-task delegation from an orchestrator runs directly without thread pool overhead.
218: 
219: ### Durable background completions
220: 
221: When a background delegation finishes, Hermes stores its completion event in
222: the active profile's `state.db` before publishing it to the normal fresh-turn
223: queue. If Hermes restarts after completion but before delivery, the pending
224: event is restored and routed through the same ownership checks. Competing
225: consumers use a durable claim, so only the consumer that successfully accepts
226: the synthetic turn acknowledges delivery; failed attempts release the claim for
227: retry.
228: 
229: This does not resume child execution after a crash. A delegation whose owner
230: process disappears while it is still running is recorded as `unknown`, because
231: Hermes cannot prove whether its external side effects happened. Pending and
232: delivered records are bounded and profile-local.
233: 
```

<a id="he4"></a>

### HE4

[hermes-agent/website/docs/user-guide/features/delegation.md:530](/Users/zzp/zzp/oss-ref/hermes-agent/website/docs/user-guide/features/delegation.md:530)（核查行 530–565）

```text
530: The parent agent orchestrates its own running children with the same `delegate_task` tool it spawned them with — no separate control tool:
531: 
532: ```json
533: {"action": "list"}
534: {"action": "steer", "subagent_id": "sa-0-1a2b3c4d", "message": "focus on pricing instead"}
535: {"action": "stop",  "subagent_id": "sa-0-1a2b3c4d"}
536: ```
537: 
538: - **`list`** returns the conversation's live children: `subagent_id`, goal, status, `running_seconds`, `accepting_steer`, and the live transcript path. Ids also come back in the spawn dispatch response as `subagent_ids`.
539: - **`steer`** queues a course correction into a running child without stopping it (delivery semantics below).
540: - **`stop`** ends a child early at its next iteration boundary; the partial result still re-enters the conversation as a normal completion message.
541: 
542: Control actions run synchronously in-turn (never backgrounded), are scoped to the caller's own spawn tree — a conversation can never see or control another session's children — and never consume the per-turn subagent spawn cap, so `stop` keeps working even after the cap is hit.
543: 
544: ### From the TUI / gateway (session-facing)
545: 
546: `steer_subagent(subagent_id, text)` in `tools/delegate_tool_registry.py` is the redirection-side mirror of `interrupt_subagent()`: it queues text into a live child through the same mechanism as [`/steer`](../../reference/slash-commands.md) — the text is appended to the child's last tool result at its next iteration boundary, the in-flight tool call is never cut, and the child sees it as an out-of-band user message. Programmatic hosts reach it through the session-scoped `subagent.steer` gateway RPC, which sits beside `subagent.interrupt`:
547: 
548: ```json
549: {"method": "subagent.steer", "params": {"session_id": "owning-ui-session", "subagent_id": "sa-0-1a2b3c4d", "text": "focus on pricing instead"}}
550: ```
551: 
552: Subagent ids come from `delegation.status` (or `list_active_subagents()`) — the same place `subagent.interrupt` gets them. The gateway accepts steering only from the exact live UI/gateway session that spawned the child. A missing, foreign, ambiguous, or stale/recycled session identity is rejected; knowing a global subagent id is not authority. Direct in-process callers retain the unscoped helper contract deliberately.
553: 
554: **Queued is not delivered, but it is never synthetic success.** A `"queued"` response means the text was accepted before the child's completion boundary, not necessarily that the child has seen it. Acceptance and completion are synchronized: either the child can still consume the text, or its exact text is drained into the result as `pending_steer`. Calls after closure return `"rejected"`. If a child accepted the steer but had already produced its final answer, the completion entry the parent receives retains it as `missed_steer`, with a note appended to the summary:
555: 
556: ```
557: [steer did not land — the subagent finished before it could be delivered: focus on pricing instead]
558: ```
559: 
560: So the parent (or the operator driving it) can tell a steered child from one that finished on the old instructions, and re-issue the guidance as a follow-up instead of trusting that it landed.
561: 
562: ## Live Transcripts
563: 
564: Every `delegate_task` dispatch also creates one **append-only, human-readable log per task** so you (or the parent agent) can watch a subagent work in real time instead of waiting for the consolidated summary:
565: 
```

<a id="he5"></a>

### HE5

[hermes-agent/tools/delegate_tool_config.py:41](/Users/zzp/zzp/oss-ref/hermes-agent/tools/delegate_tool_config.py:41)（核查行 41–61）

```text
41: # callback via ThreadPoolExecutor(initializer=...): deny by default, approve when
42: # delegation.subagent_auto_approve is true. Both warn for audit. Gateway sessions
43: # are unaffected (they resolve approvals via tools/approval.py's per-session queue).
44: def _subagent_auto_deny(command: str, description: str, **kwargs) -> str:
45:     """Auto-deny (safe default): returns 'deny' so the child sees a recoverable refusal."""
46:     logger.warning(
47:         "Subagent auto-denied dangerous command: %s (%s). Set delegation.subagent_auto_approve: true to allow.",
48:         command, description,
49:     )
50:     return "deny"
51: 
52: def _subagent_auto_approve(command: str, description: str, **kwargs) -> str:
53:     """Auto-approve (opt-in YOLO via delegation.subagent_auto_approve): returns 'once'."""
54:     logger.warning("Subagent auto-approved dangerous command: %s (%s)", command, description)
55:     return "once"
56: 
57: def _get_subagent_approval_callback():
58:     """Callback for subagent worker threads per delegation.subagent_auto_approve (default False)."""
59:     if is_truthy_value(_cfg().get("subagent_auto_approve", False)):
60:         return _subagent_auto_approve
61:     return _subagent_auto_deny
```

<a id="he6"></a>

### HE6

[hermes-agent/tools/delegate_tool_dispatch.py:114](/Users/zzp/zzp/oss-ref/hermes-agent/tools/delegate_tool_dispatch.py:114)（核查行 114–167）

```text
114: def _record_finished_child(batch: _Batch, entry: Any, honor_parent_interrupt: bool) -> None:
115:     """Detached (background) unit: durably record a child on the unit's own row the moment it finishes, so an owner
116:     death before the unit's join — or anywhere before its durable completion write, the whole remaining window for a
117:     one-child unit — loses only children still running, never finished work (#116000). Best-effort by construction:
118:     ``record_unit_child`` never raises into the join."""
119:     if not honor_parent_interrupt and batch.unit_id and isinstance(entry, dict):
120:         record_unit_child(batch.unit_id, entry)
121: 
122: def _run_children_parallel(batch: _Batch, results: list, *, honor_parent_interrupt: bool) -> None:
123:     """Run the batch's children in parallel, appending entries to ``results`` (sorted by task_index on return, one
124:     completion line printed per child). Polls futures with a short ``wait()`` timeout instead of ``as_completed()``
125:     so a wedged child cannot block the parent forever after an interrupt; on parent interrupt the still-pending
126:     children are reported ``interrupted`` and abandoned (they already got the interrupt signal)."""
127:     # Daemon workers (tools.daemon_pool): the `with` block still joins normally, but if the parent is interrupted
128:     # while a child is wedged, the abandoned worker must not block interpreter exit.
129:     from tools.daemon_pool import DaemonThreadPoolExecutor
130:     parent_agent, n_tasks = batch.parent_agent, len(batch.task_list)
131:     task_labels = [t["goal"][:40] for t in batch.task_list]
132:     spinner_ref = getattr(parent_agent, "_delegate_spinner", None)
133:     _tag = format_batch_tag(batch.live_deleg_id, parent_agent)
134:     # Fabricated entries for still-pending / raised futures carry the correct _delegate_role.
135:     _child_by_index = {i: child for (i, _, child) in batch.children}
136:     n_here = len(batch.children)  # a per-group unit runs a subset; ``n_tasks`` keeps the call-wide ``i/N`` slot
137: 
138:     def _entry_of(future, idx):
139:         if not future.done():
140:             return _fabricated_entry(
141:                 idx, "interrupted", "Parent agent interrupted — child did not finish in time", _child_by_index.get(idx),
142:             )
143:         try:
144:             return future.result()
145:         except Exception as exc:
146:             return _fabricated_entry(idx, "error", str(exc), _child_by_index.get(idx))
147: 
148:     executor = DaemonThreadPoolExecutor(max_workers=batch.max_children)
149:     # ``with`` would join every worker on exit, so a child wedged in an
150:     # uninterruptible call defeats the interrupt fast-path: the poll loop marks
151:     # it interrupted and returns, then the join hangs forever. Shutdown without
152:     # waiting on the interrupt path instead (same shape as moa_loop).
153:     interrupted = False
154:     try:
155:         futures = {executor.submit(contextvars.copy_context().run, batch.run_child, i, t, child): i for i, t, child in batch.children}
156:         pending = set(futures)
157:         while pending:
158:             if honor_parent_interrupt and getattr(parent_agent, "_interrupt_requested", False) is True:
159:                 results.extend(_entry_of(f, futures[f]) for f in pending)
160:                 interrupted = True
161:                 break
162:             done, pending = _cf_wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
163:             for future in done:
164:                 entry = _entry_of(future, futures[future])
165:                 results.append(entry)
166:                 # Detached unit: a crash before the join must not lose children that already finished.
167:                 _record_finished_child(batch, entry, honor_parent_interrupt)
```

<a id="he7"></a>

### HE7

[delegate_tool_child_run.py:445](/Users/zzp/zzp/oss-ref/hermes-agent/tools/delegate_tool_child_run.py:445)

```text
445: def _create_isolated_worktree(parent_agent: Any, parent_task_id: Any, subagent_id: Optional[str]):
446:     """Opt-in worktree isolation: own git worktree off the parent's HEAD (the
447:     child's terminal starts there). Git-only, local-backend-only; failures
448:     degrade silently to the shared workspace. Returns the worktree info or None."""
449:     from tools.delegate_tool import _get_worktree_isolation, _resolve_workspace_hint
450:     if not _get_worktree_isolation():
451:         return None
452:     with _quiet("worktree isolation setup failed: %s"):
453:         from tools import subagent_worktree
454:         if not subagent_worktree.local_backend_active():
455:             logger.debug("worktree isolation skipped: non-local terminal backend")
456:             return None
457:         _parent_cwd = None
458:         with _quiet(None):
459:             from tools.terminal_tool import get_session_cwd as _gsc
460:             _parent_cwd = _gsc(parent_task_id)
461:         return subagent_worktree.create_subagent_worktree(
462:             _parent_cwd or _resolve_workspace_hint(parent_agent), subagent_id=subagent_id,
463:         )
464:     return None
```
