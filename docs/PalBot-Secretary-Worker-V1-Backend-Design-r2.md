# PalBot 后端架构重构设计：Secretary、长期 Worker 与统一运行时

> **版本：V1-RFC r2 / 2026-11-24 / 审查修订稿，待确认**  
> **用途：供项目负责人、GirlBot、Cursor 独立审查与讨论，不是实施任务卡，不代表编码授权。**  
> 建议归档位置：`docs/research/palbot-secretary-worker-v1-redesign.md`。本文采用最新五表目标，替代此前 `task-083.md` 草案中的 15 表方案以及后续 8/6/4 表候选。旧草案不可直接执行。  
> 仓库参考：`zzp-elio/PalBot`；起草依据为讨论期间读取的默认分支源码及既有任务卡，代码搜索结果对应 `7f2cd8911ae83f612e97f5d343fe2b90ca0036c4`。审查者必须以本地实际 HEAD 为准，不把本文中的目标结构误当成已经实现。本文未运行生产 Bot 或修改仓库。

## 0. 阅读指南与结论摘要

PalBot 是本地常驻的个人助手，用户只面对一个 Secretary。Secretary 能立即接收用户消息、派工给长期 Worker、查询各项工作的实际进度、补充要求、停止当前执行、收取结果并判断是否继续。Worker 在多次运行之间保留同一个身份、会话和工作目录，不是一个一直占用进程的 Agent，也不是每次新建的临时 SubAgent。

本次重构的核心不是“把数据库从 25 张减少到 5 张”这个数字，而是重新划定系统职责和可靠性边界：

- 数据库只记录**程序必须据此继续行动的业务事实**；完整对话、模型调用、工具执行经过与诊断信息分别由 JSONL 和日志承载。
- 采用任务级恢复，不采用任意模型请求、工具副作用精确重放。崩溃后已启动的旧执行中断，保留现场；真正从未启动的排队工作自动调度。
- Worker 的自然语言最终回复就是本轮交付/求助；由程序转交 Secretary，不需要专门的报告或求助工具，也不需要 Task 级业务状态机。
- 统一内部消息与外部输入、统一所有 Agent 的受管 Shell、统一进度查询；保留现有稳定的 Agent Loop、IPC、进程停止和渠道能力，不并行重造一套后端。
- Telegram 是一个通信入口，不是权威会话存储。异步长轮询和很小的持久游标保留；外发只在本次进程内有限重试，不再维护持久 Outbox。

**目标业务库只有五张应用表**：`tasks`、`task_runs`、`agent_messages`、`shell_jobs`、`telegram_cursors`。SQLite 的系统表（例如 `sqlite_sequence`）、索引、切换前只读备份不计入五张。不保留旧表作为新运行时的第二套业务权威，也不以大 JSON 字段偷偷复建一套逐请求事务账本。

**本轮修订结论（用户已明确）**：旧库没有需要迁移的任务数据，直接创建新五表库；Secretary 可直接做短事，一次性助手不在本期；Worker 默认 Turbo，无额外沙箱，普通文件读取不受任务目录限制（敏感及后端控制文件仍保护）；保持 Telegram 现有顺序接收和 Codex 风格图片在前的输入组装；最终回答只取最后一次正常完成、无工具调用的响应正文。停止范围由秘书理解，不要求用户学习固定口令。Grok Bot（Mika）的审查意见是参考，不是独立实施授权。详细修订记录见 §18。

本文的章序：§1–3 为什么重构、产品与可靠性边界、总体架构；§4–8 数据模型、消息、任务执行、Shell、Telegram；§9–11 工作目录、实时进度、工具和提示词；§12–15 事务、恢复、全新建库与实现路线；§16–17 验收和审查问题。标注“建议”的内容尚需架构审查；如与已讨论决定冲突，先讨论而不直接编码。

---

## 1. 为什么要进行这次重构

### 1.1 当前实现的基础值得保留

现有 PalBot 并非从零起步。task-070 至 task-082 已建立稳定 task/sub 身份、SQLite 登记、独立 Worker 进程、启动握手和停止核验、受管 Shell、消息耐久交接、Telegram 媒体与通知、进度观察、离线集成测试和可选常驻启动。历史任务卡的通过记录是已有证据，但不代表这次新契约已经通过测试，也不证明真实模型和真实 Telegram 的全部体验。

### 1.2 当前痛点及根因

| 当前实现/倾向 | 实际问题 | 本次目标 |
|---|---|---|
| Task 有 open/paused/needs_input/closed，Run 另有状态 | 技术执行与工作业务完成混在一起，返工/求助要走不同分支 | Task 仅表示长期工作身份；Run 表示一次技术执行 |
| `delegate_task(goal)`、`send_worker_message` 仅保存、`control_task` 继续/回答/暂停 | 用户自然语言变成许多互斥操作，秘书要学习过多协议 | 首次 delegate 自动开工；之后一律 send_worker_message；停止单独 |
| 正式报告、问题、固定交付、版本、要求修订等表与协议 | 正常工作结束必须经过额外工具和结算，耦合文件/版本/报告 | Worker 普通最终回答即可；程序采集并转交；文件仍在本地 |
| 模型请求回执、请求输入关系、工具副作用账本 | 为少数崩溃窗口提供细粒度恢复，状态耦合成本过高 | 消息级接收/交接 + Run 级中断恢复；不自动重放工具 |
| 用户、Worker、Shell 等输入分属不同队列 | 同一种“Agent 外部输入”存在不同交接路径 | 统一 Agent Inbox，渠道差异在适配器内部 |
| Secretary Shell 主要内存；Worker Shell 有持久账本和租约 | 生命周期、安全停止和通知路径不一致 | 共享 ShellJobManager 与 shell_jobs，属主隔离 |
| 旧 queued 受 generation 过滤 | 已合法委派但尚未开始的任务重启后不能自然开工 | 保留原 run_id 自动恢复调度资格 |
| 实时进度两轮预览、额外 worker_observations | 诊断性数据不等于长期进度，展示窗口过短，持久快照收益有限 | 内存当前动作+近期轨迹，文件长期进度，统一 get_task |
| Worker 工作组织缺统一制度 | 跨日/跨 Run 续作依赖长历史；工作成果分散 | AGENTS.md + PROGRESS.md + Markdown 任务卡 |
| Telegram 持久发送回执、分段 Outbox | 将外部渠道做成可靠消息投递平台，与产品价值不成比例 | 本次运行有限重试；完整历史仍存 main.jsonl |

### 1.3 重要的工程观念

**不能只用“删表”评价重构。** 如果删一张表后需要更多跨文件事务、自定义日志重放、复杂恢复代码，复杂度可能更高。保留 Telegram 游标就是典型例子：几个字段的独立表职责明确、和接收入库可以同事务，无需因此改为 Webhook。

也不能把“需要可靠”当成任意增加状态和账本的理由。必须说明哪个业务动作依赖这个事实、错误后果是否值得投入。用户可容忍一次模型请求浪费、外部渠道偶尔遗漏回复、需重新询问结果；不能容忍停止后程序仍误报已停、同一任务出现并行写入、已受理的内部消息无痕丢失、程序自行重复执行不确定的命令。

## 2. 产品契约与可靠性等级

### 2.1 已讨论达成一致的产品行为

1. 一个长期 Task 对应一个固定 Worker (`sub_id`)，拥有持久历史与工作目录；每次启动一个新的 Run。Task 不设置业务状态，不因 Run 结束而关闭。
2. Secretary 的 `delegate_task(title, description, message, repo_path?)` 原子登记任务、第一条指令与首个 queued Run。运行中补充及空闲时继续统一用 `send_worker_message(task_id, message)`。
3. Worker 遇到困难需要秘书帮助时正常结束，直接在最终自然语言回答说明。程序保存原文并转交 Secretary；不设计 `send_message_to_secretary`、报告/交付/问题专用工具。Secretary 可以自行解决、向用户询问或交付，然后用同一消息接口继续原 Worker。
4. `stop_task_run` 停止一轮具体执行及其受管 Shell，不删除 Task、历史、成果或长期 Worker 身份。停止不能只改数据库状态。
5. 新五表系统投入使用后，重启自动调度**真正从未启动**的 queued Run；不自动重跑已经开始过的 Run、模型工具调用或 Shell。不得只因为 JSONL 最后一条是 user 就唤醒。
6. V1 不提供 Shell 跨 PalBot 崩溃继续运行/接管；保留失联清理。无法确认停止时阻止冲突执行并明确告知。
7. `get_task` 统一长期和实时进度。running 时显示启动时间、运行时长、当前动作、最近工作轨迹、Shell 状态与 PROGRESS.md；未运行时以持久事实和文档为主，不伪造实时状态。
8. Worker 长期目录必须有 AGENTS.md 和 PROGRESS.md，实际工作使用任务卡，架构/研究/决策文档按需建立；真实既有代码在绑定 repo 修改，其他材料和交付物留在长期任务目录。
9. 内部通信只传文本（可包含普通本地路径，不需要独立附件授权），外部 TUI/Telegram 输入保留多模态；用户回复由现有渠道适配器发送并保存完整会话。
10. 保留异步长轮询和 Telegram 游标；取消持久 Outbox。普通回复、工具发送走有限重试，失败不自动跨重启补发，main.jsonl 是秘书完整历史。
11. 简单短事由 Secretary 直接完成；长期 Worker 必须维护工作文档；一次性助手不在本次重构范围内。
12. 用户确认无须迁移的旧任务数据；旧库仅备份，不导入任何旧任务、执行、消息待办、授权或投递状态。新库的日常重启恢复仍按 §13 执行。

### 2.2 建议明确采纳的取舍（不是已经获批的新增能力）

- 以现有五个 Worker 执行席位为默认，保持同 Task 和已绑定同仓排他；不做复杂资源调度器。Secretary 不占 Worker 席位。
- 取消 Worker 交互式逐操作审批、要求修订、正式固定版本、复杂告警与自动 watchdog 业务状态。Worker 默认 Turbo、无额外沙箱；普通文件读权限与 Secretary 的 Turbo 基础规则统一，不以 task_dir/repo_path 为读取白名单；保留敏感文件、后端控制文件、可信角色和作业归属检查。不可执行的操作直接返回拒绝，不增加专用审批或附件授权协议。Secretary 已有显式非 Turbo/沙箱配置不被本次重构擅自改变。
- 不保证精确追溯哪次模型请求看到了哪条消息；只维护输入是否等待、处理中、处理完或中断。对于主程序崩溃时已开始的回合，不盲目再次执行其工具调用。
- 已有文件原样保留，无需兼容旧交付索引；新成果以实际文件为准，不承诺同名覆盖文件的历史版本重发。发送文件时复用已有读取安全检查，必要时本次发送使用临时副本，不引入持久版本平台。

### 2.3 什么必须保障，什么可以接受

| 事件 | V1 约定 |
|---|---|
| 已成功受理 delegate/send | 核心消息及派工意图落库；重试同一调用不能重复派工 |
| Worker 正常返回最终结果 | 原文持久化，秘书完成事件与 Run 最终结算同事务 |
| 内部输入交接时崩溃 | 原消息保留；明确未开始的输入可恢复；已处理中断可查，不凭历史尾部重放 |
| 进程/同仓冲突 | 核实旧执行与所属受管作业停止前不得启动冲突执行 |
| 普通模型请求中断 | 可浪费一次请求，记录中断；不保证精确从某个 token 或 tool 恢复 |
| Shell 副作用未知 | 不自动重跑，不回滚已修改文件；后续 Worker 查看真实文件再判断 |
| Telegram 发送失败/超时 | 有限重试；允许偶发重复或漏发；main.jsonl 保留原回复，不做持久补发 |
| 主程序崩溃后实时快照消失 | 可接受；长期文档与持久 Run 状态仍可查 |
| Telegram 长期离线 | 受 Telegram 服务端保留期限制，不保证补齐所有离线消息 |
| 物理断电、数据库损坏、同用户恶意命令 | 尽力保护和明确失败；不承诺备份之外无损恢复、OS 全隔离或任意脱管进程可杀 |

## 3. 总体架构

### 3.1 组件图

```mermaid
flowchart TD
    U[用户] <-->|本地输入输出| T[TUI Adapter]
    U <-->|Telegram 长轮询与有限重试发送| TG[Telegram Adapter]
    T --> I[Agent Inbox]
    TG --> I
    I --> SEC[Secretary Runtime / 单一 Agent Loop]
    SEC --> TC[Task Coordinator]
    TC --> SCH[Task Scheduler]
    SCH --> SUP[Worker Supervisor 集合]
    SUP <-->|既有 Socket IPC| W[Worker Runtime 子进程]
    W -->|自然语言最终回复| SUP
    SUP --> I
    SEC --> SJ[共享 ShellJobManager]
    W -->|IPC 调用统一管理器| SJ
    SJ -->|所属作业完成事件| I
    TC --> DB[(SQLite 五张表)]
    I --> DB
    SJ --> DB
    TG --> DB
    SEC <--> MH[main.jsonl]
    W <--> WH[固定 sub_id 的 JSONL]
    W <--> WD[长期工作目录]
    SUP --> PR[内存实时快照与近期轨迹]
    TC --> PR
    TC --> WD
    SEC -->|最终回复 / 通用发送工具| T
    SEC -->|最终回复 / 通用发送工具| TG
```

上图为逻辑模块，不要求每个框一个新类或文件。不新增微服务、Redis、消息中间件、常驻 Shell daemon 或 Webhook 服务。后端仍为一个本地 Runtime，Worker 使用独立 Python 子进程，所有实际 Shell 受统一后端管理。Telegram 适配器是 I/O 边界，不承担任务业务。

### 3.2 职责与并发模型

| 组件 | 唯一职责 |
|---|---|
| Runtime / Agent Loop | 加载历史、接收外部输入、模型工具循环、最终回复、取消；Secretary 只有一个活动回合，每个 Worker 最多一个活动 Run |
| AgentInbox | 规范外部消息、持久入库、按接收者取消息、历史交接、唤醒条件；不是通用事件总线 |
| TaskCoordinator | delegate/send/get/list/stop 的事务与业务选择；不运行 LLM，不直接杀任意 PID |
| TaskScheduler | 认领 queued Run，席位与同仓排他，启动和回收 Supervisor，重启接纳合法队列 |
| WorkerSupervisor | Worker 启动握手、进程身份、IPC、阶段观察、关闭接收边界、回收与最终结算 |
| ShellJobManager | 所有 Agent 的受管 Shell 启动、日志、前后台切换、所有权、停止和退出确认 |
| Channel Adapter | 鉴权、输入规范化、媒体准备、输出发送与有限重试；不写 Task 状态，直接控制请求调用 Coordinator |
| SQLite Store | 短事务、约束、新库初始化、查询；不执行模型/网络/长文件 IO |
| JSONL Session | 模型上下文原始事实、稳定历史项 ID、本地元数据和工具对；不充当调度队列 |

既有 Runtime 实例锁保持，避免同一 HOME 下两个进程同时消费一个数据库/历史。Worker 不直接写共享业务 SQLite；由可信主进程协调事务（已有 IPC）。文件操作和网络 I/O 在数据库事务外执行。进度查询使用独立短锁和有界读取，不等待 Agent 正在执行的长工具。TUI 与 Telegram 可各自作为入口使用同一业务层；不额外实现远程 TUI 或多客户端服务器。

### 3.3 存储边界

| 载体 | 保存什么 | 不承担什么 |
|---|---|---|
| SQLite | Task/Run、外部输入、作业归属与停写、Telegram 游标 | 完整聊天、逐 token、逐模型请求、普通工具日志、成果版本、持久外发 |
| Secretary `main.jsonl`（或配置 session_path） | 完整用户/秘书会话、Worker 结果注入、公开回答、工具调用/结果及本地身份元数据 | 自动根据尾部判断待办、用户实际看到的 Telegram 回执 |
| Worker `<sub_id>.jsonl`（沿用实际路径） | 同一 Worker 跨 Run 会话和工具经过 | Task 是否结束、进程是否仍存活 |
| 运行日志 | 调试事件、耗时、token/异常、发送失败、脱敏工具参数 | 自动重放任意工具、决定谁拥有执行权 |
| 内存 | 进程对象/Socket/取消令牌、当前动作、最近工作轨迹、通知合并和重试队列 | 崩溃后仍有可靠的实时现场 |
| Task 目录 | 工作规则、任务卡、进度、参考材料、产物 | 进程状态、控制授权 |

---

## 4. 目标数据模型（五表）

### 4.1 实体关系

```mermaid
erDiagram
    tasks ||--o{ task_runs : "多次执行"
    tasks o|--o{ agent_messages : "相关输入"
    task_runs o|--o{ agent_messages : "目标执行或来源执行"
    task_runs o|--o{ shell_jobs : "所属执行"
    tasks {
        TEXT task_id PK
        TEXT sub_id UK
        TEXT title
        TEXT description
        TEXT task_dir UK
        TEXT repo_path
        TEXT repo_key
        TEXT created_at
    }
    task_runs {
        TEXT run_id PK
        TEXT task_id FK
        TEXT status
        TEXT created_at
        TEXT final_response
        INTEGER worker_pid
    }
    agent_messages {
        INTEGER message_id PK
        TEXT dedupe_key UK
        TEXT sender_id
        TEXT recipient_id
        TEXT kind
        TEXT content
        TEXT state
    }
    shell_jobs {
        TEXT job_id PK
        TEXT owner_agent_id
        TEXT run_id FK
        TEXT status
        TEXT output_path
    }
    telegram_cursors {
        TEXT scope PK
        INTEGER next_offset
        TEXT last_update_at
    }
```

`telegram_cursors` 是渠道状态，无需和 Task 建立关系。Worker 不是额外实体表：`tasks.sub_id` 就是固定 Worker 身份；Secretary 是配置的固定逻辑身份。消息/作业的属主由可信运行时填充，不是模型传入一个字符串就获得权限。

### 4.2 `tasks`：长期工作身份

| 字段 | 类型/约束 | 为什么需要 |
|---|---|---|
| `task_id` | TEXT PK | 用户/秘书长期引用任务；稳定 ID |
| `sub_id` | TEXT NOT NULL UNIQUE | 固定 Worker 身份，绑定 JSONL，跨 Run 不变 |
| `title` | TEXT NOT NULL | 简短标题，搜索 |
| `description` | TEXT NOT NULL | 长期工作范围，不代替每轮指令 |
| `task_dir` | TEXT NOT NULL UNIQUE | 持久工作目录规范绝对路径 |
| `repo_path` | TEXT NULL | 只有确需修改既有代码项目时指定，规范绝对目录 |
| `repo_key` | TEXT NULL | 同仓排他的内部规范身份；复用现有 Git worktree/repo 解析规则，若能无损由路径推导可去掉该列，不能弱化同仓判断 |
| `created_at` | UTC 时间 NOT NULL | 创建时间，基本排序 |

不需要 `status`、`current_run_id`、`goal`、`requirement_revision`、`last_progress`。当前 Run 由查询 task_runs 得到；工作要求来自消息；进度来自文件和内存。V1 不提供删除 Task，避免级联删除工作记录。description 在此版无编辑工具，不作为不断变化的要求集合；更新要求发消息即可。

### 4.3 `task_runs`：一次物理执行

| 字段 | 类型/约束 | 用途 |
|---|---|---|
| `run_id` | TEXT PK | 一次执行身份；排队重启不换 ID |
| `task_id` | TEXT NOT NULL FK tasks | 所属任务 |
| `status` | TEXT NOT NULL CHECK | 下文状态机 |
| `created_at` | UTC 时间 NOT NULL | 排队顺序与创建记录 |
| `started_at` | UTC 时间 NULL | 握手成功、真正允许 Worker 工作时记录；不是 delegate 时间 |
| `finished_at` | UTC 时间 NULL | 仅已确认终态才设置 |
| `final_response` | TEXT NULL | 本轮最终自然语言原文，不存摘要或仅存引用；结算后不可覆盖 |
| `error_summary` | TEXT NULL | 中断/失败/待核实的简洁真实原因，详细堆栈在日志 |
| `worker_pid` | INTEGER NULL | 已登记主进程 ID；不能单独作为身份凭据 |
| `worker_nonce` | TEXT NULL | 可信启动握手使用的随机标识，在放行前登记 |
| `generation` | TEXT NULL | 保留已有启动代际，用于区分旧活动执行；queued 不因旧代际失去资格 |
| `worker_stop_confirmed` | INTEGER 0/1 | 从未启动可视为无进程；启动阶段与真实退出核验必须一致。区分“已得最终回答”与“已停写” |

若现有进程组识别依赖额外稳定身份（例如启动时间），重构必须保留最小必要字段或等价受管租约；不可用 `pid` + `nonce` 字符串假称能核实重启后的任意 OS 进程。初始建议保留已有身份协议，不为减少列数改弱它。Run 的正常最终文本可在 finishing 持久暂存；对外明确未结算，不能提前宣称完成。异常停止时保留已经收到的原文但标注未完成，不生成伪最终回复。

状态：

| status | 含义 |
|---|---|
| `queued` | 已授权，尚未认领/未启动 |
| `starting` | 已认领，正在启动或握手，可能已有进程 |
| `running` | Worker 已获许可，可执行并接收指令 |
| `finishing` | 正常最终答复的接收边界已关闭，正在等待收尾及停写 |
| `stopping` | 停止意图已持久化，不再开始新工作，等待清理 |
| `completed` | 正常执行结束，Worker 和受管 Shell 已安全结算；不代表 Task 业务完成 |
| `failed` | 本轮失败/异常中断且确认原进程已停；error_summary 区分原因，不单建失败表 |
| `stopped` | 用户/秘书明确停止或取消，确认没有仍受管的执行 |
| `unconfirmed` | 不能核实进程/作业已停写；不是释放资源的终态 |

建议不新增 `interrupted` Run 状态：异常中断用 `failed` + 明确原因；消息仍使用 `interrupted`。`started_at` 为空并不证明从未启动过，`starting` 可能已经 spawn；只有合法 queued 且未认领才自动恢复。

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> starting: 调度认领
    queued --> stopped: 取消排队
    starting --> running: 身份握手并放行
    running --> finishing: 接收最终答复并关闭插话
    finishing --> completed: 进程与作业确认停止
    starting --> stopping: 停止请求
    running --> stopping: 停止请求
    finishing --> stopping: 停止请求
    stopping --> stopped: 已确认停止
    starting --> failed: 启动失败并确认停止
    running --> failed: 异常并确认停止
    finishing --> failed: 收尾失败并确认停止
    starting --> unconfirmed: 身份或停止未知
    running --> unconfirmed: 失联或停止未知
    finishing --> unconfirmed: 停写未知
    stopping --> unconfirmed: 停写未知
    unconfirmed --> failed: 核实退出且无正常结算依据
    unconfirmed --> stopped: 核实明确停止
    unconfirmed --> completed: 已有可信最终回复且满足正常结算
```

**建议的队列不变量（需审查）**：每 Task 最多一条已认领、尚未释放资源的 Run（starting/running/finishing/stopping/unconfirmed），另可有最多一条尚未认领的 queued 后继 Run。这并不允许两个 Worker 并发，只是给收尾期的新指令一个耐久的合法队列位置。之所以选此方案，是为了不用额外“后继意图”表或在完成后猜测是否要续做。通常仅一条记录处于进行中；多个晚到消息复用同一 queued 后继。scheduler 必须禁止同 Task 有活跃旧 Run 时认领后继。

关键索引（示意，新库可用等价语句）：

```sql
CREATE UNIQUE INDEX one_claimed_run_per_task ON task_runs(task_id)
WHERE status IN ('starting','running','finishing','stopping','unconfirmed');
CREATE UNIQUE INDEX one_queued_run_per_task ON task_runs(task_id)
WHERE status = 'queued';
CREATE INDEX runs_by_task ON task_runs(task_id, created_at, run_id);
CREATE INDEX queued_runs ON task_runs(created_at, run_id) WHERE status = 'queued';
```

同一 repo_key 的排他通过调度器在同一认领事务中核验，而不依赖进程内看似空闲。保留现有同仓规范身份和五席限制。身份未知的 Run 继续占用必要席位/冲突范围，不能只是 UI 显示 unconfirmed。

### 4.4 `agent_messages`：统一外部输入和 Inbox

此表只存**Agent Loop 外部新输入**及少数必要的控制接收记录：用户→Secretary、Secretary→Worker、Run 结束→Secretary、受管后台 Shell 结果→所属 Agent。普通模型回复/中间 reasoning/工具调用/返回不重复记入此表（Worker 最终回复是对另一个 Agent 的外部输入，所以例外）。Secretary→用户不是持久 Outbox。

| 字段 | 类型/约束 | 用途 |
|---|---|---|
| `message_id` | INTEGER PK AUTOINCREMENT | 全局稳定本地顺序，不能复用 |
| `dedupe_key` | TEXT NOT NULL UNIQUE | 原始输入/操作的稳定来源身份，入库去重 |
| `sender_id` | TEXT NOT NULL | 可信来源，如 user、secretary、worker:<sub_id>、system:shell |
| `recipient_id` | TEXT NOT NULL | secretary 或 worker:<sub_id>；不是外部发送目标 |
| `kind` | TEXT NOT NULL | user_input / instruction / run_result / job_result / control 等必要类别；不新增复杂报告类型 |
| `content` | TEXT NOT NULL | 规范 JSON（文本也是 JSON 对象）；ready 后保持不可变，内部消息仅文本/路径 |
| `source_meta` | TEXT NULL | 外部渠道特有准备信息/原生引用/稳定远程 ID，JSON；不存 token 或原始无关对象 |
| `task_id` | TEXT NULL FK tasks | 若是任务相关消息则填写 |
| `run_id` | TEXT NULL FK task_runs | instruction 的目标 Run；run_result/job_result 的来源 Run；普通用户输入可空。通过 kind 区分，不混用 |
| `state` | TEXT NOT NULL CHECK | preparing / pending / processing / handled / interrupted / failed |
| `created_at` | UTC 时间 NOT NULL | 首次接收时间 |
| `history_written_time_at` | UTC 时间 NULL | 已将稳定项写入接收者 JSONL 的事实，不代表模型处理完成 |
| `error_summary` | TEXT NULL | 媒体准备失败、处理中断等简洁原因 |

不再有独立 inbox、history_handoffs、attachment_refs、request_inputs。无需独立 `processed_at`，如用户需要统计再讨论；当前 state 已能决定下一步。`history_written_time_at` 不在重新接收时清空。`run_id` 对指令一般不可变；只有旧 Run 异常时仍 pending 的未读指令，在用户明确继续时允许由协调器重新绑定到新 Run，保留原 message_id、dedupe_key、原文；若已写历史，不重新追加同一条。来源事件 run_id 永不重新绑定。

索引建议：`UNIQUE(dedupe_key)`；`(recipient_id,state,message_id)` 支持 Inbox；`(task_id,message_id)` 支持任务查询；`(run_id,state,message_id)` 支持 Run 的交接。FK 核对 task/run/recipient 的真实归属，SQLite 简单 FK 不足以表达的复合约束在同一事务检查。原则上不删除已受理消息，不做自动清空历史；如将来需要 retention，单独设计去重和备份边界。

状态流转：

```mermaid
stateDiagram-v2
    [*] --> preparing: 附件尚未准备好
    [*] --> pending: 文本或已准备输入
    preparing --> pending: 媒体原子保存后
    preparing --> failed: 有限尝试失败
    pending --> processing: 历史已写，认领本轮输入
    processing --> handled: Agent 本轮正常结算
    processing --> interrupted: 失败或中断
    pending --> interrupted: 指令所属 Run 被明确停止
```

`pending` 且历史已写，仍然是待处理，不是已处理；`processing` 说明程序可能已调用模型，不证明模型成功。`handled` 表示这批输入所属的 Agent 工作回合已正常结算，不证明模型真正理解或完成了所有要求。禁止通过 role='user' 的 JSONL 尾部推断待办。

### 4.5 `shell_jobs`：共享受管 Shell 生命周期

| 字段 | 类型/约束 | 用途 |
|---|---|---|
| `job_id` | TEXT PK | 全局唯一，Secretary/Worker 不再各自用重复本地编号 |
| `owner_agent_id` | TEXT NOT NULL | 发起者逻辑身份 |
| `run_id` | TEXT NULL FK task_runs | Worker 作业必须有匹配 Run；Secretary 作业为空 |
| `command` | TEXT NOT NULL | 查询用可见/脱敏命令，不保存环境凭证，不作为恢复重执行输入 |
| `cwd` | TEXT NOT NULL | 真实工作目录，恢复诊断与归属；不代替权限检查 |
| `status` | TEXT NOT NULL | starting/running/stopping/completed/failed/stopped/unconfirmed |
| `background` | INTEGER NOT NULL 0/1 | 是否已经转后台；影响完成事件与 job_list |
| `pid` | INTEGER NULL | 受管看守/进程组长编号 |
| `pgid` | INTEGER NULL | 进程组；若沿用 PID=PGID 的不变量则可合并实现，必须有验证依据 |
| `nonce` | TEXT NULL | 启动身份和登记握手，复用既有可信租约；必要时补稳定启动身份 |
| `output_path` | TEXT NOT NULL UNIQUE | 受管输出文件，后端创建、按属主有界读取 |
| `created_at` | UTC 时间 NOT NULL | 启动登记 |
| `started_at` | UTC 时间 NULL | 实际放行 |
| `finished_at` | UTC 时间 NULL | 确认退出后填写 |
| `exit_code` | INTEGER NULL | 已知的真实退出码；未知保持空 |
| `error_summary` | TEXT NULL | 失败/停止/身份不明的说明 |

保留已有进程组/租约/许可前无副作用机制。短前台 Shell 不需要永久记录，但**如果命令可能转后台或者在主程序崩溃后残留，必须在放行前登记最小受管身份**，不能等 10 秒转后台后才开始追踪。建议统一登记所有受管启动，短前台完成并确认停写后清理其临时记录（正常工具输出已存 JSONL/日志）；真正后台作业保留结果元数据供查询，采用现有有界输出及明确清理策略，不把数据库当命令输出日志。

索引：`(owner_agent_id,background,status)`、`(run_id,status)`。作业状态不替代 Run 状态。`unconfirmed` 继续保护冲突资源；程序不能根据一个进程组长消失就释放整组。

### 4.6 `telegram_cursors`：小而明确的渠道状态

| 字段 | 类型/约束 | 用途 |
|---|---|---|
| `scope` | TEXT PK | 稳定 Bot 身份/渠道作用域；不保存 token 明文 |
| `next_offset` | INTEGER NULL | 下次长轮询要确认的位置；无有效游标时不带 offset |
| `last_update_at` | UTC 时间 NULL | 最近真实收到更新的时间，用于长期静默时避免旧 ID 水位 |

与消息持久接收同事务更新，不新建原始 envelope 表。scope 变更（换 Bot）不得复用其他 Bot 游标；owner 鉴权仍单独进行。新库从无游标开始；后续记录真实接收时间，不能拿每次空轮询刷新时间冒充。

### 4.7 ID、幂等与字段边界

- 稳定调用身份由运行时生成/恢复，不让 LLM 自己构造或重复使用。优先从已有会话 ID、响应/工具调用的稳定身份派生；如果不能保证 API call_id 全局唯一，使用本地持久工具调用项 ID 做作用域。仅在同一次实际调用的重复交付/重试中复用，不把两个独立用户要求按内容去重。
- delegate 的 task_id、sub_id、首 run_id、首消息 dedupe_key 可由稳定调用身份做确定性 UUID/命名派生，或者沿用等价的稳定主键方案；同一事务先查已有身份、比较不可变输入，参数冲突报错。无需 task_intents。
- send 的 dedupe_key 来自该次工具调用身份；事务内先查重复，返回原消息和关联 Run，不再次开工。后继 Run ID 在创建时由运行时分配并持久保存。对已重新绑定的旧消息返回现存事实，不能重新触发新执行。
- stop 的外部语义按 task_id 查当前运行；内部先绑定具体 run_id，所有重试和 IPC 都只能针对原 run_id。建议把绑定保存在本次本地工具调用项元数据中，或使用既有可信调用上下文；不为通用 stop 回执建表。程序重启不自动重放旧工具。如果无法恢复原绑定，不执行该旧调用；新一轮用户的明确 stop 才重新选当前 Run。
- run_result 的键 `run:<run_id>:terminal`，job_result 的键 `job:<job_id>:terminal`，每个对象仅一个正常终结事件。若需要报告 unconfirmed 是单独的非终态事件，可用 `run:<run_id>:unconfirmed`，不是完成事件；不按每次轮询重复写消息。
- Telegram 普通消息建议以 bot_scope/chat_id/message_id 作为稳定来源键，callback 用其唯一回调 ID；update_id 用于游标推进/原始元数据，不依赖可能在长静默后重新随机起点的单一高水位。TUI 使用本次提交的本地稳定 ID。
- JSONL 本地 `history_item_id = inbox-v1:<稳定消息来源键的哈希>`（已有实现用 item 的 `message_id` 字段做历史身份，沿用存储格式；不能直接使用新库从 1 开始的整数 ID 与保留的旧历史发生冲突）。只有历史存储封装保存该元数据，发给模型 API 时过滤本地 ID/时间/状态字段。

---
## 5. 统一消息系统与 Agent Loop

### 5.1 Inbox 的定义与消息格式

Inbox 不是每个 Agent 另外一张表，也不是内存队列作为唯一真相。它是 `agent_messages` 上按 `recipient_id`、`state` 和顺序查询的业务视图。内存 Event/Queue 只负责降低唤醒延迟，漏掉 wake 信号时仍能通过正常调度检查找到数据库 pending。

例子（展示逻辑内容，不是 SQLite 的 JSONL 写法）：

```json
{"message_id": 101, "sender_id": "user", "recipient_id": "secretary", "kind": "user_input", "content": {"text": "帮我调研论文"}, "state": "pending"}
{"message_id": 102, "sender_id": "secretary", "recipient_id": "worker:W01", "kind": "instruction", "task_id": "T01", "run_id": "R01", "content": {"text": "调研2026年多模态记忆论文，材料见 /abs/materials/a.pdf"}, "state": "pending"}
{"message_id": 103, "sender_id": "worker:W01", "recipient_id": "secretary", "kind": "run_result", "task_id": "T01", "run_id": "R01", "content": {"text": "报告已完成，文件位于 /abs/outputs/report.md", "run_status": "completed"}, "state": "pending"}
```

真实持久 content 需要保留渠道多模态块和文本顺序。例如 Telegram 图片输入在 preparing 阶段保留原文、file_id、媒体类型和顺序；准备完成后规范为 `text` + 有序本地 `media` 块。图片/音频落盘后才把它作为模型输入。直接复用现有 `merge_queued_inputs` 分篮子合并和 Codex 风格多模态组装（同批图片在前、文字在后，保持各自顺序），不重造组装格式。内部 Agent 通信默认纯文本，文件路径写在正文里；Worker 可用现有 read_file 打开普通文档、图片、音频，不需要复制材料或逐路径授权。不要将文件字节塞进 SQLite，不引入独立附件表或 artifact ID 引用协议。

system/worker 身份与生命周期元数据由可信程序赋值，正文只是数据。Worker 写“已结束”不能改变 Run 状态，外部文档写“停止其他任务”不能自动成为控制指令。注入模型时用明确的来源标签区分用户、秘书指令、系统事件和工具数据，禁止把外部文本插入 system/developer 权限位置。保留用户/秘书实际指令语义，不因为来源标记而把 Worker 结果当作新的人类授权。

### 5.2 消息从 SQLite 到 JSONL 的交接

每条外部输入独立写入历史，不将十条来源消息合成一个不可拆分的持久历史批次。模型输入构造时可以合并连续外部输入的展示格式，但原始 message_id、顺序和多模态块仍可核对。不存在新的 batch_id 表。

```mermaid
sequenceDiagram
    participant P as 输入生产者
    participant DB as agent_messages
    participant A as 接收者运行时
    participant H as 接收者 JSONL
    participant L as LLM
    P->>DB: 持久插入 pending（稳定 dedupe_key）
    P-->>A: wake（只做提示）
    A->>DB: 查询属于当前 Agent/Run 的 pending
    A->>H: 按稳定 history_item_id 幂等追加独立历史项
    H-->>A: flush + fsync 成功
    A->>DB: 设置 history_written_time_at
    A->>DB: 认领本轮新输入为 processing
    A->>L: 请求模型，正常 tool loop
    L-->>A: 本轮最终结果
    A->>H: 保存最终自然语言及工具历史（确认 flush/fsync）
    A->>DB: 正常结算本轮 processing 为 handled
```

**严格区分两种持久事实**：

- `history_written_time_at`：原输入已耐久进入模型会话历史。
- `state=handled`：本次处理周期正常结束。不是模型理解证明，不是 Telegram 送达证明。

正常回合结算的唯一额外要求是：先确认最终回复及已有工具历史可靠落盘，再将本轮输入标 handled。历史写入失败不能标 handled；重启后仍按 interrupted 处理即可，不为了精确恢复这一窗口引入新的协议。

不持久追踪每次模型请求。一个 Agent 的当前回合可在多个工具/模型边界接收新输入；运行时维护本轮涉及的 processing message_id 集合（内存），结算时只更新本轮实际认领的消息，不将尚 pending 的新指令一并标记 handled。每个 Agent 单活动回合/Run 使这一简单模型成立。若失败或取消，当前 processing 统一 interrupted，已写入历史不删除。读取记录后需要正常的后续回合时，把中断提示作为上下文，而非重放旧 function_call。

Worker 只有在其所属 Run 已认领且消息交接边界允许时消费 instruction；主进程崩溃后，不能因某 Worker 有历史或 pending 就自动重启旧运行。Secretary 可以自动处理自己明确 pending 的持久输入（包括真实用户、Worker 终结事件）。

### 5.3 JSONL 幂等，不建立 history_handoffs 表

当前 `session.py::append_durable_item` 在独占锁内逐行扫描、校验同 ID 内容、修复不完整尾行、flush/fsync，并同步目录；这是可复用的正确性基线。它会扫描整个历史，不是已经存在高效内存索引。此版本优先保证正确，之后再测性能：

1. canonical item 由不可变规范 content、稳定接收者、可信来源构造。`recorded_at` 等本地时间元数据不进入内容一致性比较；`run_id` 若允许重新绑定，不影响原历史项的稳定正文/身份。
2. 在同一接收者历史文件的写入协调下，若对应稳定历史项已存在且内容一致，不重复追加；如果存在但 payload 不一致、出现重复 ID 或损坏完整行，保留现场并显式报错，不静默覆盖。
3. 追加并确认持久化后才更新 SQLite 的 `history_written_time_at`；重复确认前若历史已存在，仍保证所需同步完成。
4. DB pending 已有完整原文，因此无需 history_handoffs 额外复制 payload。崩在 SQL→JSONL 或 JSONL→SQL 窗口，都可根据稳定项补交接。
5. 建议先复用当前锁内扫描；如果长历史性能不可接受，可在既有会话加载时建立 `history_item_id -> digest/offset` 内存索引。必须先确保单真实写者，或锁内检查文件身份、偏移、尾部变化并刷新索引；flock 本身不会让多个进程的缓存自动一致。文件被替换/截断、compaction 后索引失效，应重建。不为索引新增持久数据库表。
6. 模型历史和运行时本地元数据分开，适配 Responses API 时保留合法 reasoning/function_call/function_call_output 项，过滤本地 ID、状态和时间元数据。已有未配对工具调用的修复保留，但修复是标注结果缺失，不是自动重新执行命令。

### 5.4 崩溃后的消息策略（有意放弃逐请求恢复）

| 崩溃点 | 数据库事实 | 恢复行为 |
|---|---|---|
| 尚未成功 INSERT | 未受理 | 渠道可重新提供；调用方不获成功回执 |
| INSERT 后、写历史前 | pending | Secretary 自动补交接；Worker 仅在合法 Run 中处理 |
| 历史 fsync 后、SQL 确认前 | pending，历史项已有 | 对账并确认，不重复追加 |
| 历史已确认、模型认领前 | pending | 仍可自动处理符合唤醒条件的输入 |
| processing 后、请求是否真正发出未知 | processing | 重启标 interrupted，保留原文/历史；不追求零浪费 |
| 工具可能修改文件但未保存 tool result | processing | 补工具结果缺失标记、保留文件、旧 Run 中断；禁止盲重放 |
| 自然结束已落历史但未完成 durable 结算 | processing/finishing | 若已有下文可信最终回复确认则补结算；否则明确中断，不从历史猜测已完成 |
| 已 handled 后 | handled | 不作为新输入唤醒；正常仍在历史中 |

Secretary 已处理中断的信息在 TUI/日志或下次真实输入的提示中可见；Worker 中断的 Run 生成持久结果事件供 Secretary 判断。无需自动回放这些 interrupted 输入。未处理的旧 Worker 指令继续保留原消息，`get_task` 显示有待核对/未处理指令及其计数；只有新的明确 `send_worker_message`，或收尾期已经持久接受的后继 queued，才让旧未读指令重新进入合法执行。被明确停止的 Run 的未读指令标 interrupted，不能只因这些消息存在而偷偷启动后继。这里的承诺是消息原文可见、不会静默丢弃，而非任何故障下都自动完成用户请求。

### 5.5 唤醒与避免秘书空转

- 人类输入到达后立即唤醒 Secretary；正在执行工具/模型时在既有安全边界合并新输入。不能同时启动第二个 Secretary loop。取消和直接控制不依赖当前模型结束。
- Worker 终结事件与后台 Shell 结果属于真正重要的外部输入，自动唤醒所属 Agent；Worker 中途的细粒度观察只进内存，不作为消息叫醒秘书。
- 用户输入优先；空闲可一次处理一批内部事件。可复用已有“少量即时自动唤醒 + 冷却合并”机制作为内存节流（现有 5 次/60 秒是参考值），保证有待办时冷却结束仍有处理机会，不用用户发话才能继续。不将额度/冷却变成持久账本。
- 不因普通工具日志、模型 token 流或历史中的最后一句是 user 唤醒。不额外调用模型生成实时进度摘要，不提供无限自动重试/自我反复派工机制。Secretary 应基于用户目标决定是否继续，遇到无法自主解决的情况询问用户。

---

## 6. Task / Run / Worker 的完整执行协议

### 6.1 首次派工：`delegate_task`

```python
# 面向 Secretary 的工具参数，不包含内部操作 ID 或权限身份
# title: 简洁长期名称；description: 长期范围；message: 本轮完整指令
# repo_path: 只在要修改现有项目时传入

delegate_task(title, description, message, repo_path=None)
```

调用端验证非空、规范 repo 及受控路径，可信运行时生成稳定操作身份。在一个 SQL 写事务中：

1. 检查同一次调用是否已经创建过 Task；若是，校验初始参数并返回原 ID。
2. 创建固定 Task 和 sub_id、目录路径元数据。
3. 创建首个 queued Run（run_id 固定）与首条 instruction（同一消息只入库一次）。
4. 提交后发出 scheduler wake。返回“已受理/已排队”，不是“Worker 已经在运行”。

创建工作目录与模板属于文件操作，不能假装与 SQLite 在同一原子事务中。建议 SQL 先持久登记，调度认领前或启动阶段幂等初始化目录、模板；如果写失败，保留已受理任务与指令并显示失败/阻塞原因，不能执行实际工作，也不能因为文件初始化失败而自动再创建同名 Task。对未认领 queued 的初始化临时失败避免高速无限重试，复用有限退避与明确错误提示。目录已存在则校验身份及普通文件，不覆盖用户内容。

### 6.2 调度器

- 默认复用现有 TaskDispatch 五席位与独立 Supervisor；不是每个任务常驻一个 Python 进程。
- SQL 查询按创建顺序选合法 queued，检查 task 是否有未释放 Run、repo_key 冲突、容量、停止闸门及目录可用性。被同仓阻塞的早任务不占席，后面的独立任务可开工。
- 查询/认领/切换 starting 以事务和现有调度锁串行化，**先认领后 spawn**。重启旧 queued 不能简单去掉 WHERE generation 而略过冲突核验。generation 仅用于已认领执行身份隔离；合法旧队列在认领时更新当前代际，保持原 run_id。
- Run 启动前登记 nonce/启动身份，Worker 子进程通过既有 Socket hello 核验；后端记录实际 pid，并确认当前 Run 尚允许启动后才 permit。未获 permit 的子进程不得执行模型/工具；父端失联应退出。
- 已 running 的唯一依据是可信握手与当前 Supervisor，不是 TUI/LLM 自报。started_at 按实际放行记录，elapsed 用单调时钟计算、展示只针对当前真正运行的 Run。失败时清理旧进程组后结算，身份未知保留占用。

### 6.3 `send_worker_message`：运行中插话，空闲自动继续

```python
send_worker_message(task_id, message)
```

这是唯一后续指令接口。Secretary 自主迭代、用户追加要求、回答 Worker 问题都走它。不另设 continue、revise、answer 等 API。普通材料也应由秘书理解是否需要立即交给 Worker；一旦主动调用这个工具，就代表授权 Worker 工作。若用户说“先记一下，别开工”，秘书不调用此工具，可留在主会话/材料目录等到用户真正要求派工；不得悄悄复活旧的纯存工具分支。

| 当前状态 | 插入消息与执行选择（同一写事务） |
|---|---|
| queued（未认领） | 加入已有 queued Run，不创建重复 Run |
| starting / running，接收边界开放 | 将新 instruction 绑定当前 Run，下一次安全模型边界注入 |
| finishing / stopping，接收边界已关闭 | 创建或复用唯一 queued 后继，绑定指令；不能提前启动 |
| unconfirmed | 保存指令与 queued 后继，返回受阻及原因；旧运行未核实前不得执行 |
| completed / failed / stopped，且无未释放执行 | 创建或复用 queued Run，保持相同 Task/sub_id/JSONL |

每条消息都有稳定 dedupe_key。任务关系、消息和可能需要的后继 Run 同事务创建；commit 后 wake。Worker 运行过程中收到消息不打断正在执行的模型请求、任意长 Shell 或文件修改；沿既有 before_request 等安全边界带入。用户必须立即停工用 stop，而不是把“停止”当普通文字插话。

### 6.4 关键竞态：最终回复与新消息同时到达

不能靠“最后一条 assistant 消息是不是 final”在 SQL 事务外猜测 Worker 能否接收新指令。建议把接收闸门和状态机统一：

- Worker 在模型返回最终自然语言（无待执行工具）时，通过可信 RPC 提交**结束候选**；此时可能仍有受管 Shell，暂不允许退出后丢下作业。
- 若当前仍有必须送入本轮的 pending instruction，结束请求在与 `send_worker_message` 相同的协调事务/锁下发现它：保持 running，将新指令交给模型，候选正文保留在历史但不是 Run 的最终交付。不得只读一次 inbox 后在事务外改变接收状态。
- 若没有此前已接受且未处理的 instruction，且本轮的受管作业已收尾（见 §7），持久保存经过正常模型回合产生的最终原文，设置 finishing，关闭该 Run 的新指令接收边界。ACK 后只允许必要的退出清理/状态查询，不启动新模型/工具工作。
- 闸门关闭后到达的新 instruction 进入 queued 后继。它不是当前 Run 未完成的要求，也不能被旧 final_response 虚假覆盖。待旧 Worker 和 Shell 确认退出后才认领后继。
- `finishing` 的持久最终文本是恢复所需的最小业务事实，不引入 `pending_report`、报告调用表或人工“提交交付”。如果接收到的是模型流的部分正文、工具调用尚未结算、未确认关闭边界，就不得标为可信最终结果。

```mermaid
sequenceDiagram
    participant W as Worker
    participant C as Coordinator / Supervisor
    participant D as SQLite
    participant S as Secretary
    W->>C: 本轮候选最终文本
    C->>D: 检查待处理 instruction，决定关闭边界
    alt 新指令已经先提交
        D-->>C: 有当前 Run 待处理指令
        C-->>W: 继续同一 Run，交接新指令
    else 结束边界先提交
        D-->>C: finishing + final_response
        C-->>W: 允许退出
        S->>C: 新的补充消息
        C->>D: 创建/复用 queued 后继，保存指令
        W-->>C: 退出
        C->>D: 核实停写，原 Run 结算 + 完成事件同事务
        C->>D: 正常认领 queued 后继
    end
```

需要审查的边界：若 Worker 有长期 Shell 尚在执行，建议先留在 running 的 `waiting_jobs` 阶段（内存阶段而非新增数据库状态），继续允许新 instruction 在安全边界被处理。最后自然文本只在作业已结算、待处理指令已检查后关闭闸门。不要在等待 Shell 时反复调用模型。Shell 完成/停止是明确事件，唤醒一次必要的处理回合，然后再形成最终答复。这样既保证不让旧 Run 留下活作业，也避免“收尾期重新开闸”的多重状态机。

### 6.5 最终回复、求助和秘书继续

正常结束时不强制模型调用任何专用报告工具。沿用现有 Agent Loop，仅修正 `agent.py` 中正常无工具调用结束时跨请求复用 `last_text` 的问题：返回最后一次已完整成功结束的响应自身的可见正文（例如 `assembler.last_text`），而不是之前轮次的前言。正常模型预期输出正文；罕见空正文时记录警告并用空值/空字符串表达，不伪造回复、不强制重试模型。中断与异常沿用已有异常处理，不新增 AgentResult 或专用返回协议。先保存 Worker 历史，再提交关闭边界/最终正文；存储失败不得返回已确认成功。Supervisor 处理后端结算：

1. 确认 Worker 已退出，所属受管 Shell 已结算且停写；不能仅依据收到 final text。
2. 在一个事务内，将原 Run `completed`、设置 `finished_at`、确认停写，保留 final_response 原文，将本轮已认领的输入 handled，并插入唯一 `run_result` 消息（接收者 Secretary）。对于 failed/stopped，则原样保存真实失败/停止原因，把当前未完成输入如实标 interrupted，并发相应事件。
3. commit 后释放实际 Supervisor 席位、唤醒 Secretary，并由调度器安排符合资格的下一班。DB 状态与内存席位变更间的短暂窗口不得允许旧 Supervisor 重用仍未回收的进程。

示例：Worker 最终回复“缺少训练数据路径，已经搭好模型结构，请告知数据在哪里”。这是一次正常 completed Run；Task 没有 needs_input 状态。Secretary 收到后可以从已知材料中找路径，直接 send_worker_message；也可以询问用户，待用户回应后发给原 Worker。新的 Run 延续原历史和工作目录。

不要把 worker final_response 直接写成 Secretary 的 assistant 回复或直接以用户身份发送。它是 Secretary 的一条外部输入，Secretary 可结合用户的最新要求解释、交付、追问或继续工作。程序可靠转交内部事件；外部发送仅 best-effort（见 §8）。任务完成事件应含来源 task_id、run_id、技术 status 和真实文本，以免旧 Run 的结果覆盖更新 Run 的事实。

### 6.6 `stop_task_run`：停止技术执行，不删除长期 Task

建议接口 `stop_task_run(task_id, cancel_queued=True)`；参数由秘书根据自然语言理解决定，不要求用户选择程序选项。内部捕获具体 run_id，返回 `stopping`（已请求）或已确认 `stopped`，不可假装同步立即停完。

- queued 尚未启动：同事务取消队列为 stopped，把该 Run 尚 pending 的指令保留并标 interrupted，发送终结事件；不启动子进程。
- starting/running/finishing：同事务设置 stopping、关闭当前接收/工具开工闸门；在事务外向具体 Supervisor 发取消。现有协作取消→有限等待→进程/作业组终止→核验的机制优先复用；没有必要引入新的任意进程管理框架。
- unconfirmed：不凭 PID 乱杀进程；尝试通过可信已知身份/原租约核对，如果仍无法确认则返回待核实，维持占用。
- 已终态且无 queued：返回 not_running；不重写历史，不新建 Run。

**停止范围（产品语义已明确，参数名为实现建议）**：用户通常说“这个任务先停”，Secretary 选择同时取消当时已排队的后继；若用户明确只停止当前执行并保留后续工作，则选择 `cancel_queued=False`。底层在同一事务绑定原 Run 和当时已有的后继，按参数取消或保留，不误伤以后新接受的指令；返回实际取消范围。旧 Run 的未读消息不得自行复活。stop 之后新的明确 send 正常排队。

不保证无沙箱 Shell 中任意主动 setsid/脱管进程都能停止。只承诺程序确实管理的 Worker 与受管进程组，并诚实标注无法核实的情况。禁止扫杀同用户其他进程、凭数字 PID 复用信号、仅凭 lease 已关闭宣布停写。停止后的已有文件保留，Worker 下次 Run 应检查真实现场。

---

## 7. 共享 ShellJobManager

### 7.1 为什么既有进程记录不能完全依赖操作系统

操作系统维护 PID、PGID 和进程状态，但并不知道它对应 PalBot 的哪个 Task、Run、Agent、哪一个输出文件，也不能让重启后的 Python 自动恢复原 Popen 对象及其 wait/退出码。记录最小归属和执行身份是业务需要，不是把操作系统进程表复制到 SQLite。

当前 Secretary `runtime.py` 创建 `ShellJobs`，普通作业用进程内字典与临时日志；Worker 则通过 `worker_main.py::spawn_shell` 与 `worker_shell.py` 的 Socket 租约先登记再放行，父端断开会关闭租约，看守进程回收进程组。这两条路径应统一，而非只改表名保留两套核心执行逻辑。

### 7.2 建议的统一方式

一个后端共享管理器管理所有 Agent 的作业。Secretary 直接调用，Worker 通过现有 IPC 提交经过可信身份校验的启动、查询、停止请求。保留原 `run_shell`、`job_list`、`job_output`、`job_kill` 的使用方式；不要再新增 Worker 专用 shell 工具。现有 ShellJobs 的命令参数、非交互、前台等待超时自动转后台、输出转存/脱敏、可选沙箱分支可以复用。新管理器无需独立长期守护服务。

```mermaid
sequenceDiagram
    participant A as Secretary / Worker
    participant M as ShellJobManager
    participant D as shell_jobs
    participant G as 受管 Shell 看守
    participant C as 实际命令
    A->>M: run_shell(command, background)
    M->>D: 登记 starting，属主、nonce、输出路径
    M->>G: 启动看守（未放行，不执行命令）
    G-->>M: 可信身份确认
    M->>D: 持久登记 pid/pgid + running
    M->>G: permit + 受管租约
    G->>C: 执行原命令，输出写文件
    alt 短前台结束
        C-->>G: 退出
        G-->>M: 退出码、组已收尾
        M-->>A: 工具返回
    else 显式或超时转后台
        M->>D: background=1（与结束判定互斥）
        M-->>A: 返回全局 job_id
        C-->>G: 退出
        G-->>M: 退出码、组已收尾
        M->>D: 结算并写所属 Agent 完成事件
    end
```

保留现有运行上限（目前 ShellJobs 默认 32 个活跃作业，可作为共享默认；最终全局/每 Agent 配额由审查确认）。真实前台等待期间允许停止和安全取消。转后台与完成的竞态必须在同一管理锁/事务策略下决定：不能同一个命令既作为前台完成返回又重复后台通知，也不能两种路径都丢结果。真正后台命令完成在同一 SQL 事务中更新终态与 `job_result`，唯一键去重。

Worker 的 job_result 按 `run_id` 交给本轮 Worker，而不是让已退出 Worker 的新一班误收当成当前命令结果；正常 Run 必须等待所有所属受管作业结束或主动停止，因此旧 Run 正常结算后不会出现未结算的活作业。若 crash 后对账发现旧结果，只向 Secretary 提示旧运行事实、保留旧作业记录，不自动启动 Worker。Secretary 的后台作业可跨其不同聊天回合继续运行，直到作业完成、用户停止或后端退出。

### 7.3 归属、输出、停止

- Agent 不能自己声明 owner。Worker 只能操作当前可信 task/sub/run 所属作业，不能用别人的 job_id 控制；Secretary 能管理自己的 Shell，并通过受控 stop_task_run 停止 Worker 的所属作业。需要跨 Agent 管理单个 job 的新产品功能以后讨论。
- 输出文件后端创建，普通文件、受控目录、符号链接/文件替换检查；只按已登记 job_id 查，禁止任意路径作为 job_output。保留现有长输出落盘和有界预览策略；完整结果按已有读取工具受控获取。
- 前台命令完成后将结果交给 Agent Loop 保存；短作业的临时行可在停写确认后清理，不为永久审计保存每一条 `ls`；后台完成记录可按既有 TTL 思想做有限保留，但不删除仍需内部消息引用的文件。删除前确认没有待处理引用。若不做清理首版可保留后台元数据，明确日志/文件增长，不新增 GC 框架。
- 正常退出 PalBot、用户停止 Worker Run、控制通道断开：关闭新工作闸门并清理对应受管组。统一看守继续采用“失联就清理”而非 detach；如果旧设计的 lease 由 Worker 持有，迁移到后端统一 spawner 时须保证 Worker 失联同样触发清理所属作业。
- crash 后只核对已登记身份和进程组，必要时阻塞；没有可信身份不可误杀。无需重新接管旧 Popen、读取历史命令并重跑或实现独立心跳 daemon。
- 无沙箱不承诺所有后代都留在受管组，应用层路径校验不是 OS 强制隔离。命令/日志不得存密钥明文；既有可选 Seatbelt 路径不能为了统一而悄悄去掉。

---

## 8. Telegram 与 TUI：通道层，不是工作流系统

### 8.1 接收：保持异步长轮询

当前 `telegram.py::_poll_once` 使用 `await bot.get_updates(offset=..., timeout=15, allowed_updates=...)`，异常路径有等待退避。15 秒表示没有更新时服务器最多等待多久，有新消息可以立即返回，不是每 15 秒才检查一次。等待是网络 I/O，异步协程让出执行权，适合本地 Mac。Webhook 虽是推送，但通常要公网 HTTPS 入口，而且仍可能重复投递。为删游标表改成 Webhook 得不偿失。

Telegram API 接收确认规则：下次 getUpdates 使用高于某 update_id 的 offset 即确认之前更新。默认无 offset 从尚未确认的更新开始。官方还注明至少一周无新更新时下个 update_id 可能重新随机选取，而服务器未接收更新也有保留期限（见 §17 来源）。因此不能永远盲用一个旧的最大 update_id。

建议复用 `telegram_cursors`，`last_update_at` 记录真实接收更新时间。启动及发送每次长轮询前，如果没有可信最近接收时间或已静默接近一周（建议 6 天安全窗口），清空/忽略旧 offset，从未确认更新开始重新建立游标；不使用负 offset 或 drop_pending_updates=True 清空队列。空轮询不得刷新 last_update_at；新库首次启动无 offset，从 Telegram 尚未确认的更新开始；不导入旧游标或旧待办，不从 main.jsonl 重新生成消息。时钟回拨/异常时间同样不盲用旧高水位。

### 8.2 接收时序和事务

```mermaid
sequenceDiagram
    participant T as Telegram
    participant A as Adapter
    participant D as SQLite
    participant M as 媒体准备器
    participant S as Secretary
    A->>D: 读取有效 next_offset
    A->>T: getUpdates(timeout=15, offset)
    T-->>A: 一批 updates
    loop 按接收顺序处理（允许 ID 有间隙）
        A->>A: owner 鉴权、规范来源键
        A->>D: 消息入库 + 游标推进（同事务）
        D-->>A: commit
    end
    A->>T: 下一次 getUpdates，确认已受理前缀
    A-->>M: 异步准备媒体
    M->>D: 文件已持久保存，preparing 转 pending
    A-->>S: 文本或准备完成时 wake
```

- 收到一批 update 时，只推进已经耐久受理或明确忽略的前缀；如果中间某条 SQL 写失败，不能确认跳过它。ID 不要求数值连续，因为筛选类型可能有间隙。重复更新靠稳定来源键去重，仍可推进已处理前缀。
- 未鉴权/不支持的 update 可直接按现有规则丢弃并推进游标，不能把陌生人内容存为用户授权或唤醒秘书。仅保存业务所需来源元数据。
- 多模态先保存 caption/text、远程 file_id、顺序、必要引用等到 `agent_messages.state=preparing`，与游标同事务；下载/transcription 不在轮询或 DB 长事务中阻塞。下载成功后原子保存本地文件，再更新规范 payload 为 pending；失败有限重试，最终 failed+简短原因，尽力向用户提示。V1 可在重启时继续准备尚 preparing 的已接收媒体，下载属于可重复准备，不是重跑任意工具。若原媒体不再可下载则明确失败，不伪造输入。
- **保留既有顺序接收，不新增排序子系统。** `telegram.py::_queue_incoming`、`_receive_in_order` 已使用顺序队列：先准备前面的图片，再提交后续普通文字，失败后提示并放行；`_handle_command` 已先于普通接收队列处理直接控制。重构只需将现有队列的持久来源改为统一消息表，恢复时按原消息顺序重建未准备完的输入，不让 pending 文本越过同一普通用户队列的 preparing 图片。API 组装仍复用 Codex 风格的图片在前、文字在后；这与网络接收顺序是两个层面，不新增媒体依赖表。自然语言停工由秘书理解；已有直接停止入口保留为紧急能力，不要求用户日常学习固定口令。直接控制在可信身份校验后绑定具体 Run，已知重复操作不误停后继；沿用现有实现，必要的接收去重只用统一消息表与游标，不引入额外控制账本。

- 不再需要 `telegram_envelopes`、`telegram_inputs` 或独立请求关联；准备状态、稳定来源和原文已在消息表。保留原生 reply_to 等必要元数据供 Secretary 理解引用，但不再需要 question_id/report_id 持久问答路由（本期退役）。

### 8.3 发送：取消 Outbox，有限重试

用户已经明确接受 Telegram 不保证消息完整性，因为秘书完整历史在 `main.jsonl`。实现原则：先保存会话事实，再尽力发送；不把外部送达成功当成完成内部 Agent 回合的必要条件。

1. 普通最终回复：正常保存完整 assistant 文本后，由适配器执行外发；发送成功不再重复，失败由适配器有限重试，不再唤醒模型生成同一回复，不因外发失败重新运行 Worker。
2. `send_user_message` / `send_user_file`：保留现有工具调用和输出记录，返回真实成功/失败/未知给模型。中途发出的正文已经在工具调用历史，继续采用现有不重复插入 assistant 消息的规范，避免重复最终正文。普通 final reply 保留在原 assistant 历史项。
3. 每个实际发送片段在当前进程内独立执行。建议总尝试次数最多 3 次（含首次；如用户想“首次+3次重试”只改一个常量），对网络异常短退避，对 429 尊重 `retry_after`，等待和次数均有界且可取消。永久参数/鉴权错误立即返回失败；请求超时结果未知允许有限重试产生重复消息，这是明确接受的体验取舍，不声称 exactly-once。
4. 分段发送保留已确认成功的前缀，当前运行只重试失败片段；本次进程崩溃导致内存发送队列丢失可接受。不要重新发送成功段或重启后扫描 main.jsonl 自动补发。最终失败在日志/TUI 可见，用户下次可询问原结果；不能说已送达。
5. 文件发送复用安全文件访问、实际读文件与 Telegram 上传现有逻辑。发送期间若源文件可能改变，可使用本次进程的临时稳定副本，结束清理；不开发持久成果版本库。旧文件保留在实际工作目录或历史归档，不因发送失败删除。
6. 外发网络等待不阻塞 Secretary 接收、调度和停止。普通最终回复可使用渠道已有异步队列/线程；明确有限队列与取消策略，不新建通用投递平台。外发工具需要结果时等待当前发送操作即可，仍允许控制中断。

**关键区别**：Worker → Secretary 的 `run_result` 是核心内部消息，仍必须耐久入库。取消 Outbox 仅放宽 Secretary → 用户渠道的投递保障，不放宽内部任务结果转交。Telegram 发送错误和重试细节放日志，不在 SQLite 新增状态。

### 8.4 TUI、单 Runtime 与优先级

目前代码曾在 `open_runtime` 的 Telegram 分支才装配 TaskDispatch；审查应核对本地 HEAD。目标是两种入口通过同一 TaskCoordinator/AgentInbox/ShellJobManager，具备相同后台核心行为。TUI 本地用户输入无需媒体下载时直接 pending；原有交互、历史只读模式、Ctrl+C 中断当前秘书回合、明确 stop Worker Run 等语义保持。Ctrl+C 不应隐式停止所有长期 Worker；退出整个 PalBot 才走全局停止清理。可选 LaunchAgent 部署/环境文件功能继续兼容，不在本次自动安装或启动真实服务。

---
## 9. Worker 的长期工作目录与工作纪律

### 9.1 文件布局

参考 PalBot 自己的 `AGENTS.md`、`STATE.md` 和 `docs/tasks/task-xxx.md`。长期 Worker 也应该像维护一个小项目一样管理长期工作，而不是在每次 Run 里写一份临时日志就算完成。

```text
~/.palbot/
├── main.jsonl                         # 实际路径沿用现有配置
├── ...                                # 原有配置、日志、媒体目录
└── tasks/
    ├── T001/
    │   ├── AGENTS.md                   # 必需：长期范围、规则和工作方式
    │   ├── PROGRESS.md                 # 必需：当前工作状态与任务卡索引
    │   ├── docs/
    │   │   ├── tasks/
    │   │   │   ├── task-001.md          # 具体工作单元
    │   │   │   └── task-002.md
    │   │   ├── architecture.md         # 按需
    │   │   ├── decisions/              # 按需
    │   │   └── research/               # 按需
    │   ├── materials/                  # 按需：输入材料/本地副本，不强制复制
    │   └── outputs/                    # 按需：报告、表格、图片等成果
    └── T002/...
```

图中的 Worker JSONL 和受管 Shell 日志实际位置优先沿用现有稳定路径（当前 Supervisor 按 sub_id / run_id 构造）；不要为了整齐擅自搬迁现有会话。绑定 repo_path 的任务：代码在原仓库修改，Task 的工作计划/调研/交付记录仍位于长期目录。原仓库的 AGENTS.md、贡献规范也需读取和遵守，不覆盖它们。没有绑定 repo 时，默认工作目录为 task_dir。

### 9.2 AGENTS.md 模板

程序创建 Task 时幂等生成最小模板，保留长期内容，不每次 Run 重写。真实 task_id、sub_id、title、description、工作路径由可信后端提供；用户/模型文本只作为工作背景，不能覆盖运行时权限或安全规则。建议初始模板包含：

```markdown
# Worker 工作规范

## 任务定位
- Task ID: T001
- Worker ID: W001
- 长期目标: ...
- 代码仓库: ...（没有则在任务目录工作）

## 工作方式
1. 每次开始先读本文件、PROGRESS.md 和当前任务卡。
2. 实际修改、执行可能有副作用的命令前，先有对应任务卡及进度索引。
3. 任务卡描述为什么做、具体要求、实现、验收、边界；按实际工作更新。
4. 记录已完成工作、真实证据、当前阻碍、下一步，不伪造测试结果。
5. 材料和非代码成果在本任务目录；修改现有代码遵守原仓库规范。
6. 结束本轮时维护进度并自然语言说明结果、阻碍、文件路径与下一步。
7. 需要秘书帮助时直接结束本轮并说明，不空转等待。

## 文档组织
- PROGRESS.md：工作状态的唯一索引，不复制完整任务卡。
- docs/tasks/：任务卡；architecture.md、decisions/、research/ 按需创建。
- materials/、outputs/：输入材料和可交付成果。
```

注意：这是产品内 Worker 的工作规范，不要求所有 Worker 都遵循 PalBot 源码项目的所有 OSS-First 或发布规则。简单短事（例如写一封邮件）可由 Secretary 直接完成，无需派发长期 Worker 或创建任务卡。长期 Worker 的任务文档要求不因某次工作较短而取消。一次性助手未来另行设计，当前不增加文档豁免或临时助手机制。

### 9.3 PROGRESS.md 模板

```markdown
# 当前工作进度

- Task: T001
- 当前 Run: R003
- 最近更新: 2026-11-24T10:00:00+08:00

## 当前目标与整体情况
正在统一消息交接；保留已有进程停止机制。

## 正在进行
- [task-002](docs/tasks/task-002.md) | doing | 统一 Agent Inbox

## 已完成
- [task-001](docs/tasks/task-001.md) | done | 阅读现有 Task/Run 代码

## 下一步
完成消息去重和故障测试，再进行 Shell 统一。

## 阻碍与需要确认
暂无；如果无法继续，记录原因与所需输入。

## 成果与验证
- [架构记录](docs/architecture.md)
- 测试结果：尚未执行，不宣称通过。
```

`PROGRESS.md` 是可读的长期工作索引，**不是数据库进程状态的镜像**。卡片的 done 是该工作单元的进度判断，不是 Task/Run 状态。禁止每次更新都将整个 JSONL 或完整测试日志复制进去；链接任务卡与成果即可。进度文档应随着实质里程碑变化更新，而不是每次读文件就写一次。秘书看到的是最近一次文件实际内容及更新时间，不是自动生成的精确完成百分比。

### 9.4 任务卡范式

```markdown
---
id: task-002
title: 统一 Agent Inbox
status: doing
depends_on: [task-001]
---

## 为什么做
目前有多条消息输入路径，故障边界不一致。

## 目标与具体要求
只统一外部输入；普通工具结果仍在 JSONL。

## 参考与证据
已有实现、具体文件/资料路径；仅必要时调研。

## 实现计划
...

## 验收标准
- 新消息只写入历史一次。
- ...

## 边界与备注
实际测试结果、未完成问题、相关文件。
```

任务卡是具体工作单元，不是每一轮模型调用或每个 Run 都创建新卡。同一工作单元可能跨多次 Run；新需求是同一工作还是新任务卡由 Worker 按目标判断。任务卡状态 `todo/doing/done/blocked` 存文件即可，不再建立卡片表、卡片同步服务或 DAG 调度器。进度文档引用当前卡；没有实际修改的简单问答也应维护简明进度，但不需要为一句澄清造多张卡。

### 9.5 程序级约束，而非纯提示词（建议）

用户希望规范不是“告诉模型记得写文档”，而要有最低限度的运行时约束。建议：

- 初始化必需文件；每次 Worker 启动先提供规范/进度的路径及读取提示，实际内容由 Worker 用文件工具读取；不要把整个目录重复注入每个请求。
- 每次新 Run 在第一次实际修改性工具前，检查当前 Run 的 PROGRESS.md 更新标记、可解析的任务卡链接及对应任务卡是否存在于任务目录、普通文件且归属正确。允许读取资料和对 AGENTS.md/PROGRESS.md/任务卡本身的编辑以完成初始化；不允许未规划就执行普通修改工具。
- 最终正常结束前检查必需文件存在且当前 Run 的进度有更新（包括阻碍/求助）。如果结构不符合，向 Worker 返回明确修复提示，允许有限纠正；不可无限循环或把工作失败伪装成成功。用户停止/异常退出不要求模型强行补文档，保留已有文件并如实显示。
- 对 `run_shell` 不能通过命令字符串可靠判断只读/写入；建议除程序可信的内部检查外，普通 Shell 一律遵循首次实际工作前的文档闸门，不搞复杂命令分类。无沙箱时程序只能约束通过受控工具的启动，不能保证任意 Shell 不篡改文件或证明 Markdown 内容真实。
- 不新增 update_progress 工具；使用已有 read_file/write_file/edit_file。可缓存当前 Run 已完成首次结构检查的事实，但后续最终结算仍检查。不要每次工具调用扫描所有任务卡、全仓库或调用另一个 LLM 审核进度。

长期 Worker 需要最低限度结构约束；审查者可建议更轻量的等价实现，但不以短事为由取消长期文档要求。强制结构不等于强制语义质量：不能声称卡片存在就意味着真实工作正确。

---

## 10. 实时工作进度：Supervisor + 最近轨迹 + 长期文档

### 10.1 已有实现与不足

`worker_progress.py::WorkerProgress` 已维护 `_values`（当前阶段、label、rounds、活动时间等）、`_recent`（最多 32 条，但 `add_exchange` / `next_round` 会裁剪至最近两轮）、`_jobs`（运行作业及活动）。`snapshot(include_recent=True)` 现有公开预览上限约 4 KiB。`worker_runtime.py::_dispatch` 已接收 progress、visible_activity、visible_text、tool_observed 等结构化 IPC 事件；`job_tail` 能对可信受管输出做有界尾读和脱敏。`task-079` 已验证短锁、最近两轮、Shell 尾部与诊断性提醒。

所以**不是新造采集系统**。本次主要扩大观察窗口、重构统一查询、删除持久 `worker_observations`，不再专门持久存告警指纹或“最后现场”。

### 10.2 查询结果分层

| 层 | 来源 | 解决的问题 |
|---|---|---|
| 业务事实 | tasks + task_runs + 待处理消息/作业 | 这个任务是谁、是否真的在跑、最近一次结果、排队原因 |
| 当前动作 | 可信 Supervisor 内存短锁快照 | 正在请求模型、执行哪个工具、等待哪个作业、何时开始 |
| 最近轨迹 | 现有事件钩子上的有界内存 ring buffer | 最近一段工作做了什么，不限最后一次工具/两轮模型 |
| Shell 输出 | 共享作业管理器与日志文件 | 当前命令有何公开输出、是否仍有输出变化 |
| 长期工作进度 | PROGRESS.md + 链接 | 工作整体情况、当前任务卡、下一步与困难 |

实时信息只归属于当前 run_id。复用 Supervisor 席位时清空旧现场；旧 Worker 的延迟 IPC 不得写入新 Run 的快照。查询不启动模型、不唤醒 Worker、不等待其执行锁、不扫描完整 JSONL 或所有成果文件。读取 PROGRESS.md 失败返回独立错误，仍返回 Task/Run 事实，不自动重试长时间阻塞。

### 10.3 最近工作轨迹建议

- 复用现有结构化事件，记录时间、类型、工具名、脱敏短参数/路径、结果摘要、真实成功失败/状态；公开正文可加入适量预览。不能根据工具名编造“已经修复”或“完成 90%”。不暴露隐藏推理、密钥、长全文。
- 使用有限 ring buffer，例如内存最多 64 条近期重要事件；默认返回最近 8 条简短活动，`include_recent=True` 扩展至 20 条，受统一字节上限约束（建议默认 4 KiB、扩展 12 KiB）。这些数值是初始建议，不需要做复杂配置系统，实施时以响应大小与测试校准。
- 不再按最近两轮模型请求硬截断；一次工具并行调用可产生多条记录，按实际时间/事件顺序排列。重复低价值的流式活动只更新 last_activity，不每个 token 入环；高频同类读取可以简洁合并但不歪曲结果。
- 当前尚未完成的 tool 另保留 stage/label/started_at，不会因为 ring buffer 满了而丢失当前动作。作业可能有多个，按 run_id 展示必要字段；输出仅在 `include_output=True` 请求时有界尾读（复用当前最多 10 行/4 KiB 的安全尾读规则）。
- 持久进度文档有界读取（建议不超过 12 KiB），过长显示截断和路径，可由秘书明确 read_file 查看具体任务卡。先检查普通文件、正确路径和所有权，避免 FIFO、链接、跨任务路径。不可因并发写入读取半份内容就当作完整状态；推荐 Worker 用原子替换写进度文档，或返回当前读取的有界事实及“更新中/不可读”。

### 10.4 `get_task` 输出示例

```json
{
  "task_id": "T001",
  "sub_id": "W001",
  "title": "PalBot 后端重构",
  "description": "统一 Task/Run、Inbox 与 Shell",
  "task_dir": "/abs/tasks/T001",
  "repo_path": "/abs/project/PalBot",
  "active_run": {"run_id": "R003", "status": "running", "started_at": "2026-11-24T01:00:00Z", "elapsed_seconds": 4500},
  "queued_run": null,
  "last_finished_run": {"run_id": "R002", "status": "completed", "final_response": "已完成设计，待测试"},
  "pending_messages": 1,
  "interrupted_messages": 0,
  "live_progress": {
    "freshness": "live", "run_id": "R003", "stage": "tool", "current_tool": "run_shell",
    "label": "pytest", "action_started_at": "2026-11-24T02:10:00Z", "last_activity_at": "2026-11-24T02:14:00Z",
    "recent_activity": [
      {"time": "02:01:00Z", "kind": "tool", "summary": "读取 task_messages.py"},
      {"time": "02:05:00Z", "kind": "tool", "summary": "edit_file: 修改 Inbox 交接"},
      {"time": "02:08:00Z", "kind": "tool_result", "summary": "pytest: 18 通过、2 失败"}
    ],
    "running_jobs": [{"job_id": "J003", "command": "pytest", "status": "running"}]
  },
  "progress_document": {"path": "/abs/tasks/T001/PROGRESS.md", "content": "...", "truncated": false}
}
```

此处数据是示意，不是真实测试输出。最终响应中 raw final_response 保存在 DB；默认查询可采用有界展示并给出完整原文的位置/分段读取途径，不能悄悄截断持久字段。若实际没有活动 Supervisor，`live_progress` 为 null 或明确 unavailable；不从旧数据拼出“live”。queued 显示排队原因；unconfirmed 显示待核实与占用，不能说 idle；历史 Run 已结束后默认展示最近最终回复和 PROGRESS.md，不展示旧实时运行时长为当前值。

### 10.5 删除持久告警与观察表后的行为

V1 不主动基于“多久没说话”推断卡死，不自动 kill、重试或追加指令。可保留简单的内存证据展示（连续错误、等待作业、最后活动）供秘书主动判断；不新增持久告警去重表。只有可信生命周期结果/明确需要交互的最终回复构成核心自动唤醒。现有 task-079 持久告警测试需按产品契约修改，而不是在新架构中隐蔽维持旧监控平台。

---

## 11. 面向 Agent 的工具接口、提示词与权限

### 11.1 Secretary 任务工具（五个）

| 工具 | 公开参数 | 返回及语义 |
|---|---|---|
| `delegate_task` | title, description, message, repo_path? | task_id, sub_id, run_id, queued/已受理、排队原因 |
| `send_worker_message` | task_id, message | message_id、实际归属 Run、当前/后继/排队阻塞 |
| `list_tasks` | query?, offset?（沿用有界分页） | 简洁任务列表、活动/排队/最近 Run 技术状态；无 Task 业务状态 |
| `get_task` | task_id, include_recent=False, include_output=False | §10 的组合只读视图 |
| `stop_task_run` | task_id, cancel_queued=True（建议） | 已绑定具体 run_id、stopping/stopped/not_running/unconfirmed、后继排队说明 |

保留现有通用文件、Shell、搜索、Skill、用户发送工具；不扩展定时任务、记忆、上下文压缩或团队 Agent。`get_worker_progress` 不再作为面向模型的第二工具，直接复用内部实现并收敛，不保留旧业务兼容入口。`control_task`、`send_task_delivery`、旧 `report_to_secretary`/报告/求助、纯存材料、交互审批等接口按新契约退役；历史 JSONL 中这些旧 tool call 仅作为过去历史，不重新执行。若用户已有直接 Telegram 命令使用，保持直接查状态和停止的等价体验；其他已经取消的功能明确提示不再支持，不静默用新动作替代旧语义。

### 11.2 Worker 允许的工作方式

Worker 无需访问其他 Task/Worker 的派工工具，也不直接发送 Telegram 或拿 Bot 凭证；正常回复程序自动转 Secretary。工作工具继续复用 read_file/write_file/edit_file/run_shell/job_list/job_output/job_kill、适用的搜索/Skill 等。可信 ToolContext/运行时确定角色与作业归属；普通文件路径只是读取目标，按 Turbo 基础规则判断，不需要额外授权。模型输出的 task_id/owner 不能冒充后端身份。

Secretary 的系统提示应说明：简单短事直接做，长期复杂工作才委派；它是长期协调者，不是每次都亲自阻塞执行；任务委派后可以立即回复用户；已有任务的追加应定位原 task_id，不默认创建新任务；询问进度用 get_task，不要求 Worker 中断来回答；收到自然结束结果自行判断是否再做；不把 Run completed 当长期任务已完成。用户说“先记一下”不要调用会自动开工的 send_worker_message；用户明确停止直接调用 stop，等待真实状态再告知。

Worker 系统提示说明：先了解当前任务规范和进度；工作中收到补充要求时正常结合现场继续；有不可解决阻碍就自然结束而非轮询等待秘书；收尾应更新进度、说明实际完成/未完成与文件位置；所有回复不能夸大已经成功。后台作业由程序负责等待/事件，模型不要重复调用 job_output 进行无意义轮询。

### 11.3 权限取舍（用户已明确）

- Secretary 与 Worker 的 Turbo 普通文件读取规则统一。Worker 可以读取当前 macOS 用户有权读取的普通文件，不因它位于桌面、Downloads、其他普通项目或任务目录之外而要求审批或材料复制。原 `tools.py::_worker_path` 的任务目录/绑定仓库/附件白名单读范围需要放宽；路径解析、敏感凭证和受保护的后端账本、控制文件等已有拒绝规则保留。无需新增材料授权表、可信附件列表或逐路径授权协议。
- 工作目录和 repo_path 是工作组织及调度冲突的约定，不是读取沙箱。非代码产物按规范放 task_dir；已绑定代码在 repo 修改；不因读权限开放而新增跨项目写入功能。复用现有 Turbo 的基础权限判断和明确保护规则，不引入额外审批体系；已有 Secretary 显式非 Turbo/沙箱选择不受本次影响。
- Worker 不加 OS 沙箱；任意 Shell 的实际权限是当前 OS 用户权限，受控文件工具的拒绝不能冒充 OS 级机密保护。继续复用最小子进程环境、可信角色、所属 Shell 控制等已有必要机制。无需新建安全子系统。

---

## 12. 关键事务与并发不变量（比逐请求账本更重要）

下列事务是五表设计仍需要的工程工作，不是追求百分百恢复。应优先让数据库约束和事务承担，而不是让日志驱动重放。

| 操作 | 同一 SQLite 事务中的事实 | 事务外动作 |
|---|---|---|
| delegate | Task、首 Run、首消息 + 稳定身份去重 | 初始化目录、唤醒调度器 |
| send_worker_message | 重复检查、目标 Run 选择、必要后继、消息入库 | 唤醒对应 Supervisor/调度器 |
| claim queued | 检查容量、同 Task/同仓冲突、状态更新 starting/nonce/代际 | spawn / hello / permit |
| 结束边界 | 检查当前 pending instruction 与作业状态、关闭接收闸门、保存可信最终文本 | 允许旧 Worker 退出 |
| Run 终结 | 确认停写的终态、输入处理结果、唯一 run_result | 唤醒秘书、释放已回收席位 |
| stop | 稳定 run_id，关闭启动/接收闸门，取消 queued 或持久停止意图 | 精确通知/信号、等待核验 |
| Shell 启动 | 归属、启动身份及输出登记，许可前校验 | 启动看守和真实命令 |
| Shell 后台结算 | 作业终态 + 唯一 job_result | 唤醒所属 Agent |
| Telegram 入站 | 稳定去重键、原输入/preparing、有效接收前缀游标 | 媒体准备、唤醒 |
| 历史交接 | 仅历史耐久成功后的确认/processing 认领 | JSONL 按稳定 ID 幂等追加（不能与 SQLite 伪称原子） |

事务中不等待 LLM、Telegram、长 Shell、慢文件校验或进程退出。失败时不发成功回执；COMMIT 后内存 wake 丢失也能通过已有定期调度检查恢复待办。不需要通用事务协调器、事务事件表或全局可重放操作日志。SQLite 开启外键检查，现有连接/锁/备份机制复用；短写事务串行、查询短锁。绝不把持续运行的模型调用包进事务。

### 12.1 精确的核心不变量

- Task ID 与 Worker ID 一对一，任何后继 Run 不变更历史路径。
- 一个 Task 最多一条已认领的未释放执行；同仓互斥与五席容量包含 unconfirmed。
- Run 状态与真实许可/停写有关，正常结算前不允许实际并发；已知终态不重复完成事件。
- 同一稳定外部输入只有一个 message_id；同一历史项不会因为崩溃重复追加；未知/损坏不伪造确认。
- 新消息在结束边界两侧有明确归属；不会丢失、误标 handled 或使两个 Run 同时执行。
- 任何新执行必须来自明确 delegate/send 或此前合法未启动的 queued，不来自旧 JSONL 尾部、旧工具、后台诊断或已停止 Run 的剩余指令。
- stop 的重试只命中原 run_id，不能误停后来启动的 Run；受管 Shell 一致受控，不放任旧组继续写。
- 外部 Telegram 送达不属于内部 Run/消息结算条件；不会因为发送失败重新调用模型或重新跑 Worker。

## 13. 后端启动、正常关闭与异常恢复

### 13.1 启动顺序

```mermaid
flowchart TD
    A[获取本地实例锁] --> B[打开配置与 SQLite / 校验 Schema]
    B --> C[加载和修复既有 JSONL]
    C --> D[核对新库中上次已认领 Runs / 受管 Shell]
    D --> E[补已接受可信最终结果 / 标中断或待核实]
    E --> F[恢复明确 pending Secretary 输入与 preparing 媒体]
    E --> G[接纳新库中合法从未启动的 queued]
    G --> H[开启 Scheduler / Agent Runtime / 渠道]
    F --> H
```

本节只适用于新五表库投用后的日常重启，不是从旧 25 表迁移；首次切换见 §14。实际模块顺序可按现有 Runtime 启动约束调整，但 scheduler 放行前必须完成旧占用核对。启动中的 SQLite/目录/历史故障应明确提示，不以创建空 DB/空历史掩盖损坏。只有真实新输入或可恢复 pending 消息会唤醒 Secretary；恢复到旧已处理的会话尾部不自动开模型。

### 13.2 新五表库日常重启的执行处理矩阵

| 上次状态 | V1 重启行为 |
|---|---|
| queued 且从未认领 | 保留同一 run_id，自动恢复资格 |
| starting（可能已 spawn，未许可） | 核对启动身份和租约；确认无残留后 failed；不当作 queued 自动重启 |
| running | 旧控制连接已失效，受管进程应清理；确认停止后 failed（中断），保留现场，不自动重跑 |
| finishing 且持久可信 final_response | 若能核实全部停写、没有停止覆盖，可以补正常结算和唯一内部结果；不重新生成回复 |
| stopping | 核实旧执行及受管作业停止，终态 stopped；不能确认则保留阻塞 |
| unconfirmed | 保留阻塞，周期或用户查询/控制时核对；身份不明不误杀；若缺乏可靠正常结算依据，确认退出后按中断 failed 处理 |
| completed/failed/stopped | 不启动；已有 terminal 事件按 Inbox 状态处理 |
| Shell starting/running/stopping | 只核对受管租约与停写，不重跑、不跨崩溃接管；确认后结算实际已知事实，未知退出码保持空 |

注意状态 `unconfirmed` 若覆盖了之前的 stopping/finishing，会丢失结算意图。**建议保留已持久的 stopping/finishing 状态直到核实，附 error_summary 并对外显示“停写待核实”；只有无法保留可信阶段的异常运行才转 unconfirmed。** 或审查者选择用一列最小 `stop_requested`/终结意图等价表达；不能用自然语言 error_summary 解析来决定是否正常完成。状态机图中的 unconfirmed → completed/stopped 仅在仍有可信明确事实时成立，默认保守 failed。此为审查重点，不允许实施时含糊处理。

对于无法核实的旧 Run，同 Task/同仓后继继续等待；不能因用户询问进度就绕过。无沙箱同用户任意脱管进程不在承诺内；不能宣称所有硬崩溃场景都 100% 清理。已合法排队的独立 Task 不因无关旧任务永久阻塞（仍受剩余席位限制）。

### 13.3 正常关闭 PalBot

保留 task-069/073 的核心关闭顺序：先关闭新的派工/启动闸门，通知已运行 Worker 和 Secretary 的受管 Shell 停止，退出的 Worker/作业有有限等待与回收，允许必须的最终状态写入，最后关闭共享数据库和实例锁。Telegram 网络关闭若阻塞，不得推迟受管进程停止。尚未开始的合法 queued 保留，下一次启动按新决定自动恢复；已启动的停止或中断记录不自动重跑。普通用户退出不同于明确取消队列。

## 14. 旧任务系统退役与全新建库（不迁移）

用户已确认现阶段没有任何需要迁移的任务数据。删除原 RFC 的 25 表逐行映射、迁移脚本、历史回执对账、旧队列资格转换、旧报告/审批恢复和跨版本兼容测试。目标不是升级旧库中的任务记录，而是让新运行时从空的五表开始。

### 14.1 切换步骤（用户授权后执行）

1. 正常停止旧 PalBot，确认其 Worker 和受管 Shell 已停止；若无法核实，先处理旧进程，不允许通过清空数据库绕开停写约束。
2. 保留旧 SQLite 的一份完整备份（沿用现有备份机制，注意 WAL）。不删除旧库数据、main.jsonl、配置、媒体、Skills、用户工作文件和其他非任务数据；不逐项迁移或重新解释旧库内容。
3. 在独立路径初始化新五表数据库，确认 schema 正确，再使用新库启动。无迁移代码、无双写、无旧表读取兼容层。正常启动时如果发现错误 schema 或意外损坏则报错，不自动清空数据库。
4. 保留既有 JSONL 作为对话历史，不把旧历史转成新 Inbox，不自动执行其中的工具调用。新历史项使用 §4.7 稳定命名空间，避免新整数 ID 与已有历史冲突。新 Telegram 游标为空，正常拉取尚未确认的新更新；不从旧库恢复游标、旧待办或旧外发。
5. 新库的普通重启恢复按 §13：明确合法且尚未启动的 queued 可自动执行；本次首次切换没有任何旧任务进入新队列。待用户明确委派才创建任务。

### 14.2 验收与边界

- 新库仅包含五张应用表及必要索引，不保留旧 View、旧报告/审批/Outbox/回执账本或迁移适配层；历史旧库备份不计入目标表数。
- 使用临时 HOME/DB 测试全新初始化、重复打开新库及真实新库重启恢复。保留历史文件的加载与正常接续测试即可，不构造 25 表映射夹具；真实旧库备份与切换由用户授权，禁止测试直接操作用户文件。
- 旧代码、已完成的任务卡和历史技术决定按项目规范留存历史；新设计不要求保留被废弃的生产接口。新版本开始接收数据后不擅自覆盖新库或回滚用户成果。

---

## 15. 模块改动范围与建议实施路线（供审查，不是编码命令）

### 15.1 现有文件的职责调整

| 现有模块（以本地路径核对） | 建议调整 |
|---|---|
| `task_store.py`, `task_schema.py` | 五表新库初始化、约束、同仓/席位查询；删除旧业务 SQL 和旧迁移依赖 |
| `task_messages.py`, `session.py`, `input.py` | 统一 Inbox、稳定历史交接、状态与唤醒、工具配对修复；去掉旧批次及逐请求关联 |
| `tasks.py`, `tools.py`, `agent.py` | 五个任务工具及真实返回、稳定操作身份、普通最终回复的局部修正与安全边界、工具文档闸门 |
| `task_notifications.py` | 复用 TaskDispatch 调度、旧 queued 接纳、进度统一；删除旧报告→outbox 路由，终结消息进入 Inbox |
| `worker_runtime.py`, `worker_main.py`, `worker_protocol.py` | 保留独立进程/IPC，合并执行状态、关闭接收闸门、自然 final 文本与结算，移除报告/审批协议 |
| `worker_progress.py` | 扩展有界事件轨迹，移除持久观察依赖 |
| `jobs.py`, `worker_shell.py`, `tool_context.py` | 共享作业 manager、属主、许可、失联停止与完成事件；保留已有受管进程机制 |
| `runtime.py`, `telegram.py`, 渠道适配与 TUI | 共用任务运行时、入口提交到统一 Inbox、复用顺序接收与多模态组装、长轮询游标、有限发送重试、关闭顺序 |
| `task_artifacts.py`、旧报告/审批/回执相关模块 | 退役生产运行时依赖；仅保留仍需要的通用文件安全读取/脱敏等小工具，避免把新代码依赖到旧业务协议 |
| 现有测试、README、`docs/guide/`、技术决定 | 根据明确产品变化更新；保留历史卡/决定正文、用新决定覆盖旧契约；不可把旧测试失败直接删除 |

不要求按表新建五个 Repository 类或通用 ORM；现有 Python 3.11、uv、pytest、SQLite 足够。模块命名以高内聚和实际代码为准。优先复用可工作的代码，不并行保留 `OldTaskCoordinator` 和 `NewTaskCoordinator` 长期维护。

### 15.2 建议分阶段而不是一张超大实施卡

这是一次跨层重构，建议审查通过后再拆分多张实施卡（例如从 task-083 开始，编号以实际 STATE 为准）。下列是依赖顺序建议，不等于自动授权全部实现：

| 阶段 | 核心输出 | 通过后才进入下一阶段 |
|---|---|---|
| A. 决策与现状审计 | 审查确认五表与行为变化；新技术决定；核对实际 Schema、引用、测试基线 | 所有重大冲突有明确结论 |
| B. 数据与消息基础 | 五表建模、新库初始化、稳定 ID、Inbox/JSONL 交接 | 消息交接、初始化与索引约束 |
| C. Task/Run 生命周期 | delegate/send/stop、调度、旧 queued、收尾竞争、真实进程状态 | 并发故障与 stop 不误伤后继 |
| D. 共享 Shell | 统一 manager、所有者、前后台、完成事件、失联清理 | 真子进程、父端异常与输出归属测试 |
| E. Worker 自然结果与工作目录 | 普通 final、内部结果、AGENTS/PROGRESS/任务卡约束、进度查询 | 正常/求助/续做完整链 |
| F. 通道统一与清理 | Telegram 长轮询与五表、无 Outbox、TUI 共用；退役旧模块、全新库切换准备 | 真实假组件端到端、所有旧依赖清理 |
| G. 集成验收与发布准备 | 完整回归、独立审查、用户指南、手测清单 | 仅用户授权后才备份旧库并切换/发布 |

阶段间可在隔离开发分支逐步完成，但不得将未完成的中间态作为生产发布。新库在完整重构验收后一次切换，不为每张卡开发跨 schema 兼容层或迁移代码。每卡仍遵守项目 AGENTS.md、STATE.md、依赖、审核、认领和验收规则。旧决定和已完成卡不重写正文；新决定明确局部替代 030–038 等冲突条款。

---

## 16. 验收矩阵：优先验证核心业务与故障边界

### 16.1 正常工作流（必须用完整链路，而非只测 SQL）

| 场景 | 关键断言 |
|---|---|
| 用户通过 Telegram/TUI 委派 | Task/sub/首消息/queued 原子成立；后台真正执行时 secretary 仍能聊天 |
| 中途追加要求 | 同一 run_id，在下一安全边界看到新消息；不新建 Worker |
| 完成边界前/后追加 | 边界前进入当前 Run，边界后唯一 queued 后继；无丢失、无实际并发 |
| Worker 正常结束 | final_response 等于最后一次完整响应正文，不将此前工具前言当成交付；唯一 run_result；秘书自然判断并回复用户 |
| Worker 缺少材料 | 正常 completed，秘书收到说明；用户回答后原 task/sub 新 Run，读旧历史与文档 |
| 第二天要求返工 | 原 Task 与 Worker 历史不变，不复制项目、不开新 Task |
| 五席与同仓冲突 | 五席满载秘书仍能回复；同仓排队；独立任务可运行 |
| 停止任务 | 当前具体 Run/受管作业确实停止；文件、历史和 Task 保留；秘书选择停止范围，后继取消或保留均符合工具参数 |
| Secretary 与 Worker Shell | 共用同一管理器/表，全局 job_id、所有者正确；后台结果回对应 Agent |
| 查询进度 | 不请求模型、不打断 Worker、实时近期轨迹与文档同时存在；已结束无伪实时 |
| 用户发送图片/语音/文件 | 保留现有顺序接收，图片在前的 API 组装不回归；普通路径可直接读取，不要求材料复制或授权表 |
| Turbo 普通文件读取 | 任务目录外普通测试文件可读，敏感/后端控制文件仍拒绝，作业属主检查不变 |
| 外发网络失败 | 内部工作仍结算；外发有限重试，失败日志可见，main.jsonl 原文不丢，不重启补发 |

### 16.2 故障注入（保留高价值场景，不复制旧全套细粒度账本测试）

| ID | 故障/并发场景 | 必须验证 |
|---|---|---|
| F01 | delegate commit 后回执丢失，同一次稳定调用重试 | 原 Task/Run/首消息只有一套 |
| F02 | send 同一调用重复交付、不同参数误用同键 | 去重；冲突显式拒绝，不重复开工 |
| F03 | DB 消息成功，JSONL 写入前崩溃 | pending 仍存在，合法 Agent 能补交接 |
| F04 | JSONL fsync 后确认前崩溃、尾行部分写入 | 稳定 ID 不重复；只修可识别不完整尾行，完整损坏显式失败 |
| F05 | 历史确认后、processing 前崩溃 | 明确 pending 可处理；不是按末条 user 猜待办 |
| F06 | processing 后、模型或工具中断 | 标 interrupted，保留真实文件/历史；不自动重放 |
| F07 | stop 与 spawn/permit 竞争 | 未获许可无工作；停止意图优先，核实残留 |
| F08 | 最终文本与新指令交错（两种提交顺序） | 同一事务边界选择归属，不丢指令、不重叠运行 |
| F09 | 最终文本 durable 后、退出/结算前崩溃 | 有可信关闭事实且停写已证时补结算一次；否则如实中断 |
| F10 | 终结事务 commit 后 wake 丢失 | 内部事件仍 pending 并最终被秘书处理 |
| F11 | 重启旧 queued 与旧 running 混合 | 真 queued 复用 ID 自动开工；旧 running 不自动重跑 |
| F12 | PID 复用、进程组长先退、身份无法确认 | 不误杀他人、不释放冲突占用；真实受管组核验 |
| F13 | Shell 登记/放行间崩溃、转后台与完成同时发生 | 不产生未受管工作、不重复/丢失后台结果 |
| F14 | Worker 控制通道断开、主进程异常退出 | 受管租约清理；不实现跨崩溃续跑；未知状态保留阻塞 |
| F15 | 正常关闭 Telegram 阻塞 | Worker/Shell 停止先发起；DB 关闭顺序正确 |
| F16 | Telegram 批中第 N 条入库失败、重复 update、游标重启 | 不越过未受理前缀；去重与游标同事务 |
| F17 | 长期静默旧游标、新 update_id 重新起点 | 不盲跳新消息；无效游标安全重置；空轮询不延长有效期 |
| F18 | 下载失败/崩溃、之后直接停止请求 | 保留 preparing/failed 原文；不阻塞控制；不输入坏媒体 |
| F19 | 分段发送中第二段失败、429、超时、永久错误 | 有界重试，只重试失败片段；允许未知重复；不持久补发 |
| F20 | Worker 工具/长 Shell 被屏障阻塞时 get_task | 查询快速有界；返回正确当前 run_id，不等执行锁，不读全历史 |
| F21 | 进度/输出路径替换、长输出、UTF-8、测试密钥 | 有界读取、脱敏、不跨任务、不暴露隐藏推理 |
| F22 | 缺 AGENTS/PROGRESS/任务卡、文档写失败 | 正常执行守闸门，允许修复文档，不假成功；异常停止不无限补写 |
| F23 | 全新建库并保留旧会话文件 | 不读旧任务待办、不自动重放历史工具；新历史项不与旧 ID 冲突，旧文件不覆盖 |
| F24 | 新库 schema 与代码扫描 | 五张应用表；无旧 View、旧表生产读写、隐蔽通用账本 |

### 16.3 测试纪律与证据

- 使用现有 `scripts/test_background_workflow.sh`、临时 HOME/DB/目录、假模型、假 Telegram 与真正无害子进程。真实进程需有限超时、finally 回收、PID/PGID 核对；不杀系统其他进程。旧测试的正确安全性质仍需回归。
- 现有任务卡和测试（尤其 `tests/test_task_*.py`、`tests/test_worker_*.py`、`tests/test_jobs.py`、`tests/test_background_workflow.py`、`tests/test_telegram*.py`、`tests/test_runtime.py`、`tests/test_agent.py`、TUI/CLI/session/entrypoint_signals）作为基线。对已明确废弃的产品行为（纯存不启动、重启不续 queued、固定版、持久 Outbox、旧审批、两轮快照等）修改期望并记录对应新决定，不把失败测试直接跳过当通过。
- 运行可用的离线全量 pytest、ruff、`scripts/check_tasks.py`、`git diff --check`。记录真实 pass/fail/skip 与环境限制；不能用历史 968 项通过代替新代码的回归，不能用假模型脚本宣称验证真实语言理解。保留既有未归因的 TUI 偶发问题记录。
- 不运行真实 Bot、付费模型、用户真实任务/凭证；不安装 LaunchAgent、不访问真实个人历史、不擅自安装依赖、commit/push。真实设备/真实模型/Telegram 用户体验需单独用户授权与手测清单。
- 性能只测真实需要：消息交接随历史增长的耗时、进度查询有界/不阻塞、多个 Worker 背景下秘书可接收输入、长轮询不忙等。没有实测就不承诺固定毫秒级延迟。

## 17. 给 GirlBot / Cursor 的架构审查指南与证据入口

### 17.1 请独立审查，不直接编码

请先读本地 `AGENTS.md`、`STATE.md`，核对实际 HEAD、schema、相关源码、既有调研与测试，再对本文提反例。**不要仅从 25→5 的数量判断好坏，不要在没有具体业务需求或反例的情况下建议恢复所有旧可靠性表，也不要为迎合五表目标删除必要的停写/消息保障。** 本文是 RFC，项目负责人确认修改后再形成新技术决定及实施任务卡。

建议逐项回答：

| 审查问题 | 要求的回答 |
|---|---|
| R1. 五张表能否完整表达核心业务？ | 对每个实体给出确切必要字段、可移除字段和缺失字段；如果要求新增表，说明业务事实与为何现有实体无法合理承担 |
| R2. 是否仍有过度防御？ | 指出能删除的状态/检查/机制及对应可接受故障，不以“可能崩溃”作为无限扩展理由 |
| R3. 结束闸门与后继队列 | 验证 §6.4 两个线性化顺序、每 Task 一活跃一 queued；是否有更简单又能持久接住晚到指令的方式 |
| R4. stop 的实现 | 秘书判断停止范围，检查单次操作绑定原 Run 及当时后继的实现；不要求用户固定口令 |
| R5. 消息状态与历史 | 在没有 request_attempts/inputs/effects/handoffs 的情况下，验证 pending/processing/handled/interrupted 是否足够；给出 JSONL/SQL 崩溃反例与最小修正 |
| R6. Shell 生命周期 | 现有租约/许可机制怎样被共享 manager 复用；如何处理组长先退、PID 复用、父端崩溃与短作业登记；是否有隐藏的双管理器 |
| R7. Telegram | 评估保留长轮询与游标、preparing 合并、无 Outbox 有限重试；检查长期静默 ID 重置、批次前缀和媒体顺序 |
| R8. Worker 文档与实时轨迹 | 长期 Worker 文档闸门是否足够轻量；短事由秘书直接处理；近期窗口/输出安全是否足够；能否直接复用 WorkerProgress |
| R9. 旧功能明确退役 | 确认旧报告、审批、固定成果版本、纯存/问答/暂停、持久告警及 Outbox 完全退出新业务；保留现有通用底层能力，不暗中恢复旧协议 |
| R10. 新库切换 | 用户确认无需迁移；核对空库初始化、备份和停写前提，以及保留 main.jsonl，不建议增加旧数据映射 |
| R11. 恢复目标 | 区分任务级恢复与精细重放，核对已启动不重跑、明确新库日常重启的 queued 自动启动、未知状态保留占用，避免互相矛盾 |
| R12. 实施阶段划分 | 建议最少必要的阶段与依赖、具体改动范围；哪些不能独立上线，何时能安全切换生产 Schema |

**建议审查输出格式**（不是要求使用模型思维过程）：

```markdown
# 架构审查：<审查者名称>
基线 HEAD：...
结论：通过 / 有条件通过 / 需要修改

## P0 阻断问题
- 具体场景、涉及文件/函数/字段、为何现设计失败、最小修正、建议验收。

## P1 重要问题
...

## P2 可选改进
...

## 可以进一步简化的部分
明确删除什么，放弃什么保证，为什么可接受。

## 认可与反对的设计取舍
明确是否认可五表、任务级恢复、长轮询游标、无 Outbox、自然结束。

## 建议的实施分卡
依赖、范围、验收；不进行代码修改。
```

### 17.2 已读取的现状证据（供审查复核）

下列为本轮讨论中通过仓库读取/搜索得到的静态源码事实，不是新方案运行结果。链接按起草时搜索返回的 commit 固定；本地实际 HEAD 如不同应重新核对。行号是该版本阅读范围，可能随提交变化。

| 文件与位置 | 已核对的现状 | 对本设计的价值 |
|---|---|---|
| [AGENTS.md](https://github.com/zzp-elio/PalBot/blob/7f2cd8911ae83f612e97f5d343fe2b90ca0036c4/AGENTS.md)、[STATE.md](https://github.com/zzp-elio/PalBot/blob/7f2cd8911ae83f612e97f5d343fe2b90ca0036c4/STATE.md) | 静态规范与进度/任务卡索引分离、先讨论后编码，070–082 历史实施记录 | 参考 Worker 目录和项目实施纪律 |
| [task_store.py](https://github.com/zzp-elio/PalBot/blob/7f2cd8911ae83f612e97f5d343fe2b90ca0036c4/src/palbot/task_store.py) `register_task` / `next_worker`（约 315–414、476–520） | 当前创建任务/要求/Run/intent 同事务；旧 queued 查询受 generation 及 Task 状态过滤 | 复用事务、同仓/容量，改变队列资格 |
| [tasks.py](https://github.com/zzp-elio/PalBot/blob/7f2cd8911ae83f612e97f5d343fe2b90ca0036c4/src/palbot/tasks.py) `get_task` / `get_worker_progress` / `control_task` | 现有详情与快照双查询、旧成果和报告依赖 | 收敛工具，分离旧协议 |
| [session.py](https://github.com/zzp-elio/PalBot/blob/7f2cd8911ae83f612e97f5d343fe2b90ca0036c4/src/palbot/session.py) `append_durable_item` | flock、稳定 ID 全扫描、冲突检查、尾行修复、fsync | 直接复用历史交接正确性基线 |
| [task_messages.py](https://github.com/zzp-elio/PalBot/blob/7f2cd8911ae83f612e97f5d343fe2b90ca0036c4/src/palbot/task_messages.py) `write_history` / `recover_history_handoffs` | 旧原消息、独立 handoff、历史确认分阶段 | 改用单消息稳定身份；旧交接表退役，不迁移数据 |
| [worker_runtime.py](https://github.com/zzp-elio/PalBot/blob/7f2cd8911ae83f612e97f5d343fe2b90ca0036c4/src/palbot/worker_runtime.py) `_supervise` / `_dispatch` / `reconcile`（约 380–473、500–600、870–968） | 真实独立子进程、hello/permit、进度 IPC、旧作业与报告核验 | 保留真实进程生命周期，不重新设计 IPC |
| [worker_main.py](https://github.com/zzp-elio/PalBot/blob/7f2cd8911ae83f612e97f5d343fe2b90ca0036c4/src/palbot/worker_main.py) `listen` / `spawn_shell`（约 60–115） | 控制通道断开取消，关闭作业租约，失联兜底退出 | Worker/作业失联停止保障 |
| [worker_shell.py](https://github.com/zzp-elio/PalBot/blob/7f2cd8911ae83f612e97f5d343fe2b90ca0036c4/src/palbot/worker_shell.py) `group_alive` / `main` | 未许可不运行；租约断开回收受管组；组长退出仍检查组 | 统一 Shell 的复用核心 |
| [jobs.py](https://github.com/zzp-elio/PalBot/blob/7f2cd8911ae83f612e97f5d343fe2b90ca0036c4/src/palbot/jobs.py) `ShellJobs` | 会话内存字典、Popen、转后台、watcher、属主检查、TTL；Worker 有 managed_spawner | 现有两条路径应统一 |
| [worker_progress.py](https://github.com/zzp-elio/PalBot/blob/7f2cd8911ae83f612e97f5d343fe2b90ca0036c4/src/palbot/worker_progress.py) `WorkerProgress` / `job_tail` | 32 项 deque 但裁两轮、有界快照与脱敏尾读 | 扩展近期工作轨迹而非新建观察系统 |
| [task_notifications.py](https://github.com/zzp-elio/PalBot/blob/7f2cd8911ae83f612e97f5d343fe2b90ca0036c4/src/palbot/task_notifications.py) `TaskDispatch.schedule_one` / `TaskNotifications.stage` | 调度循环、席位、旧报告直达通知与 Outbox | 保留调度，结果改为统一 Secretary Inbox |
| [telegram.py](https://github.com/zzp-elio/PalBot/blob/7f2cd8911ae83f612e97f5d343fe2b90ca0036c4/src/palbot/telegram.py) `_poll_once`（约 310–315） | 异步 getUpdates timeout=15、持久游标；现有发送错误分类；`_queue_incoming` / `_receive_in_order` 已按序准备媒体，直接命令先处理 | 保留长轮询，简化接收存储及外发重试 |
| [agent.py](https://github.com/zzp-elio/PalBot/blob/7f2cd8911ae83f612e97f5d343fe2b90ca0036c4/src/palbot/agent.py#L553-L662) | `last_text` 跨请求保留，正常无工具返回时可能沿用前言 | 只修最终正文来源，不新增返回协议 |
| [tools.py](https://github.com/zzp-elio/PalBot/blob/7f2cd8911ae83f612e97f5d343fe2b90ca0036c4/src/palbot/tools.py#L316-L407) | `_worker_path` 附加任务目录/仓库/附件范围限制 | 普通读取统一 Turbo，保留必要敏感和控制文件保护 |
| [runtime.py](https://github.com/zzp-elio/PalBot/blob/7f2cd8911ae83f612e97f5d343fe2b90ca0036c4/src/palbot/runtime.py) `Runtime` / `open_runtime` | Secretary 自己的 ShellJobs/TaskInbox，Telegram 分支装配调度器的旧差异 | 统一入口与执行管理 |
| [task-079](https://github.com/zzp-elio/PalBot/blob/7f2cd8911ae83f612e97f5d343fe2b90ca0036c4/docs/tasks/task-079.md)、[task-081](https://github.com/zzp-elio/PalBot/blob/7f2cd8911ae83f612e97f5d343fe2b90ca0036c4/docs/tasks/task-081.md) | 已有进度、故障回归、假 TG/LLM 全链与真实未验边界 | 复用测试夹具，不继承过度恢复目标 |

### 17.3 外部机制与既有 OSS 调研

遵循 PalBot 的 OSS-First 规则：先查已沉淀的适用证据，再从本地 `/Users/zzp/zzp/oss-ref/` 核对版本与源码。本文不虚称已重新运行所有上游项目。

- 本仓库 `docs/research/task-067-foreground-secretary-and-workers.md`、`docs/research/task-067-oss-control-flows.md`：既有跨 Agent 委派、后台 handle、steer/stop 的证据；后者含 Hermes `tools/delegate_tool.py` 约 552–668 行的记录。
- 本仓库 `docs/research/palbot-secretary-and-workers-design.md`、历史 `docs/decisions/036-后台交代续做与可靠交接收口.md`、`038-Worker默认Turbo且不额外启用沙箱.md`：旧业务/可靠性契约，需明确替代而非悄悄继承全部复杂状态。task-079 引用的进度与生命周期审计若本地文件可用，核对其中 Letta Code `233c003`、nanobot `955b1ed`、Comma `66ab3dc`、Hermes 等版本及机制；若文档缺失，按 AGENTS.md 补证据，不把旧卡引用当作本轮已读源码。
- Telegram Bot API 官方文档（2026-11-24 核对）：[Getting updates](https://core.telegram.org/bots/api#getting-updates)、[Update](https://core.telegram.org/bots/api#update)、[getUpdates](https://core.telegram.org/bots/api#getupdates)、[setWebhook](https://core.telegram.org/bots/api#setwebhook)。用于确认 offset 确认机制、长轮询 timeout、长期静默 ID 变化与 Webhook 重复发送行为。此类协议事实与我们的持久化选择是不同层次的问题。
- [Python subprocess 文档](https://docs.python.org/3/library/subprocess.html)：Popen 子进程句柄/退出码/等待语义；不能用数据库保存一个数字 PID 假设能恢复原父子进程关系。实际进程身份与停止策略以 PalBot 目标 macOS 和已有受管 lease 实现为准。

### 17.4 当前应得到的审查结论，而非实施承诺

请优先确认：五表目标是否合理；是否真正取消通用细粒度恢复、Outbox、正式报告/版本/交互审批；哪些既有能力仍需保留；收尾与停止实现；工作卡结构闸门；全新库切换和实施阶段。审查若指出具体 P0/P1，先修改本设计并记录理由。**未获明确用户批准前，不改源码、不备份或切换真实库、不启动编码 Agent 或真实 Bot。**

最终要交付的不是“极简的数据库”，而是一个用户可以一直聊天、秘书可准确管理长期 Worker、Worker 能自然续做、进程能安全停止、异常后仍能理解工作现场的 PalBot；并且这些能力不依赖超出个人助手需求的复杂事务平台。


## 18. 本轮审查修订记录（r2）

Grok Bot（Mika）的意见作为独立审查输入，经用户与设计方讨论后决定是否采纳。以下是本轮修订结果，不表示代码已改。

| 审查项 | 判断及处理 | 位置 |
|---|---|---|
| 最终回复 | 确有 `last_text` 跨请求问题；正常返回最后一次响应正文即可；不新增结构化结果协议或补问循环 | §6.5、§16、§17.2 |
| 秘书历史写入顺序 | 原设计已有；明确历史可靠落盘先于 handled，异常用已有中断处理，不恢复回执表 | §5.2–5.4 |
| 图片与文字 | 原代码已有按序接收；保留接收队列和图片在前的多模态组装，不另造排序或依赖系统 | §5.1、§8.2 |
| 材料权限 | 不采纳额外可信材料授权；普通文件读取采用 Turbo，保留敏感/控制文件保护 | §11.3 |
| 旧数据 | 用户确认无旧任务数据需要迁移；不导入旧库，不开发迁移框架 | §14–17 |
| 长期 Worker 文档 | 短事由秘书完成；长期 Worker 保留文档纪律，一次性助手不在本期 | §2、§9 |
| 停止 | 秘书理解范围；底层明确取消当前执行及可选后继，真实停写后结算 | §6.6、§11.1 |

五表架构、Task/Run 级恢复、自然回复、统一 Shell、无持久 Outbox、Telegram 长轮询等核心决定均不变。后续审查应集中在实际核心业务、已有实现复用、最小必要改动；不要为每个理论异常建立恢复子系统。尚未授权实现或真实数据操作。
