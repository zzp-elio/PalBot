# PalBot 前台秘书与后台 Worker：设计草案

- 状态：**调研后的设计草案，尚未批准实施。** 本文不授权改 Runtime、不交给 Codex 开工，也不构成对 [决定 024](../decisions/024-单后端多入口与Telegram私聊.md) 的偷偷推翻。
- 日期：2026-11-17（北京时间，UTC+8）
- 来源任务：[task-067](../tasks/task-067.md)
- 对照账本：[task-067-foreground-secretary-and-workers.md](task-067-foreground-secretary-and-workers.md)（来源短 ID 在第 23、25、26、27 节）；Codex 只读深挖笔记：[task-067-oss-control-flows.md](task-067-oss-control-flows.md)（2026-11-17，四个仓库 HEAD 与笔记一致，已对照并收紧本文若干控制点）
- 实现若获批，按用户要求交给 Codex；本文只描述系统应如何跑。

---

## 1. 目标与非目标

**首版要验证的一句话：** 你把一件费时的事交出去后，可以继续正常聊天；回来时，这件事仍然找得到、有进展、有依据、能接着做或取消。

**目标：**

- 对用户只有一个秘书入口（TUI 与 Telegram 共用同一 Runtime、同一主会话）。
- 长工作委派给 worker 后，秘书回合结束，立即可以接下一条消息。
- 任务是可查询的稳定对象：有编号、状态、进展、产物路径，以及关联的 worker。
- 通知克制，且必须指向精确任务，不在你聊别的事时反复打断。
- 每个任务有默认目录；长任务能从检查点和产物恢复，不把可靠性押在聊天摘要上。

**非目标（首版明确不做）：**

- 默认 DAG / 工作流引擎、多 worker 协作、自主循环找事做。
- 每个短任务强制套 `AGENTS.md` / `STATE.md` / 任务卡。
- 记忆与个性化主闭环（后置；不把实时任务状态写入 system prompt 或用户记忆）。
- 猜测 Grok Bot 内部实现。
- 引入 LangGraph / LangSmith Agent Server、企业队列或独立微服务。
- 为每个短任务新建容器或完整项目。

---

## 2. 主路径（先读这段）

用户说了一件需要持续判断、可能跨轮或跨天的工作。秘书确认后，由**程序**创建 Task（稳定 `task_id`）、分配任务目录、记下映射，并启动（或恢复）一个独立的 WorkerSession。工具立刻返回任务编号，秘书用一两句话告诉你「已经在做」，然后结束本回合，重新等待输入。委派不得在同一工具调用里同步等到 worker 结束；队列满或暂时不能启动时，也要立刻返回排队或失败原因，不能悄悄改成同步等待。Hermes 即使 `background=true`，在 join、没有可接收完成事件的唤醒会话、或线程池拒绝且尚未派出时，仍会在同一次调用里同步回退；OpenClaw 的 cloud-worker 也可能先等待 provisioning。这些都不是 PalBot 要学的做法。

Worker 在自己的 transcript 里工作，把资料和产物写进任务目录（coding 则绑定已有项目 cwd），并在程序触发的检查点里填写进展。你中间问无关的事，只走秘书主会话。你说「再加一个对照」，秘书用 `list_tasks` / `get_task` 找到原任务，确认后把追加要求送到同一个 Task；找不到或有歧义就追问，禁止默认发给「最近活跃的那个任务」。追加进入同一 Task 的下一轮，不切断正在执行的工具；已记下不等于已经改道。你取消，程序必须在系统层停止该 Task 的当前 Run，而不能只结束秘书回合。Worker 完成后，结果进入现有完成通知收件箱：若你正聊别的，先保存，不插进当前回答中间；空闲时由秘书向你汇报，通知带精确 `task_id`。第二天或 PalBot 重启后，任务记录和检查点还在；正在跑的进程首版会随 PalBot 退出而停止，状态为 interrupted，秘书可依据检查点与产物再派一次 Run，而不是从零开始。

一次短查询、或只需要后台跑一条命令的工作，**不打开 worker**：前者秘书自己做；后者走现有 `ShellJobs`。

---

## 3. 主要实体与存放

程序维护映射和生命周期；模型不负责「记住编号」。推荐单进程下用 SQLite 做登记簿（崩溃时映射不丢，对照 OpenMausBot 的 `runtime.db`，见第 26 节 OM-02），用普通目录保存产物（可打开、可备份、不把大文件塞进数据库）。PalBot 已有 `palbot.lock`，同一时刻只有一个进程写库。

| 实体 | 是什么 | 建议存放 | 理由 |
| --- | --- | --- | --- |
| **Task** | 长期业务对象：目标、状态、目录、关联会话 | `~/.palbot/tasks.sqlite` 一行 + `~/.palbot/tasks/<task_id>/` | 查询、跨天、重启后仍在；目录给人看、给 worker 写 |
| **Run** | 一次执行：开始、结束、结果、所用检查点 | 同一 SQLite 的 `runs` 表 | 一次失败或取消不等于任务消失；可审计 |
| **WorkerSession** | 这次（或可恢复的）执行上下文 | `~/.palbot/workers/<session_id>.jsonl`，Task 上挂 `worker_session_id` | 不写入用户主会话 `~/.palbot/main.jsonl` |
| **任务目录** | 默认产物与检查点位置 | `~/.palbot/tasks/<task_id>/` | 默认不污染用户仓库；需要时再绑定项目 |
| **项目 cwd** | 真正改代码的地方 | 任务字段 `project_cwd`（可空） | 已有仓库不要为了「每任务一个目录」而复制一份 |
| **检查点** | 可接手的结构化进度 | `~/.palbot/tasks/<task_id>/checkpoint.json`（可保留一份最新 + 历史） | 压缩或崩溃后的权威恢复源；transcript 作复盘 |

**Task 建议字段：** `task_id`，`title`，`goal`，`status`（queued / running / needs_input / completed / failed / cancelled / interrupted），`artifact_dir`，`project_cwd`（可选），`worker_session_id`（可选），`current_run_id`，`last_progress`（短摘要），`checkpoint_at`，`updated_at`，`created_at`，`cancel_requested`。

**Run 建议字段：** `run_id`，`task_id`，`worker_session_id`，`started_at`，`ended_at`，`outcome`，`error_code`，`checkpoint_path`。

**WorkerSession：** `session_id`，`task_id`，`transcript_path`，以及仅运行时存在的进程内 handle（不落盘为「还活着的 pid 就是任务」）。

第 10 节三项已于 2026-11-17（t1041）拍板：默认任务目录在 `~/.palbot/tasks/<task_id>/`；worker 继承当前权限模式（你惯用 Turbo，则日常自动放行，安全底线仍生效）；允许绑定 PalBot 仓库以外的已有项目，但只有任务目标就是改那个仓库时才绑定，不把任务资料建进 PalBot 源码树。

状态约定：`running` 表示有进行中的 Run；`needs_input` 表示在等你审批或确认；`interrupted` 表示 PalBot 退出或进程被停，任务本身未完成。**Session / Run 结束，不等于 Task 完成**（Comma 文档，CM-01）。

---

## 4. 完整控制流程

### 4.1 状态图

```mermaid
stateDiagram-v2
    [*] --> queued: 程序创建 Task
    queued --> running: 启动或恢复 Run
    running --> needs_input: 审批 / 需要你决定
    needs_input --> running: 你回答后继续
    running --> running: 追加要求进入同一 Task
    running --> completed: worker 正常结束且检查点声明完成
    running --> failed: 执行失败
    running --> cancelled: 你取消
    running --> interrupted: PalBot 退出或 Run 被停
    interrupted --> running: 依据检查点再派 Run
    failed --> running: 你要求重试或追加
    cancelled --> [*]
    completed --> running: 你对已完成任务追加（新 Run）
```

### 4.2 主时序（长任务 + 中间插话 / 追加 / 取消 + 回流）

```mermaid
sequenceDiagram
    actor User
    participant Sec as 秘书主会话
    participant RT as Runtime / 任务表
    participant W as WorkerSession
    participant Dir as 任务目录或项目 cwd
    participant Inbox as 完成通知收件箱

    User->>Sec: 帮我做一件长工作
    Sec->>RT: delegate（目标、可选项目路径）
    RT->>RT: 创建 Task、目录、Run、worker_session_id
    RT-->>Sec: 立即返回 task_id
    Sec-->>User: 已开始，并给出编号或简称
    Note over Sec: 本回合结束，秘书重新可聊
    RT->>W: 启动独立 loop（不写 main.jsonl）

    User->>Sec: 晚上吃什么
    Sec-->>User: 直接回答（不进 worker）

    User->>Sec: 昨天那份再加一个对照
    Sec->>RT: list_tasks / get_task
    alt 唯一匹配
        Sec->>RT: append_task(task_id, 补充)
        RT->>W: 把补充送进同一会话或下一轮
    else 歧义或没有
        Sec-->>User: 追问是哪一项
    end

    W->>Dir: 写产物
    RT->>Dir: 触发检查点（程序发起，模型填写）
    W->>RT: 更新 last_progress / 完成或失败

    alt 你取消
        User->>Sec: 取消那项任务
        Sec->>RT: cancel_task(task_id)
        RT->>W: 停止当前 Run
        RT-->>Sec: 已取消
    else 正常完成
        W->>Inbox: 完成事件（带 task_id）
        alt 秘书空闲
            Inbox->>Sec: 唤醒有限回合，向用户汇报
        else 秘书正忙
            Inbox->>Inbox: 先保存，不打断当前回答
        end
        Sec-->>User: 结论、产物路径、依据
    end
```

### 4.3 第二天或进程重启后

```mermaid
sequenceDiagram
    actor User
    participant Sec as 秘书
    participant RT as 任务表
    participant Dir as 检查点与产物
    participant W as 新的或恢复的 Run

    Note over RT: PalBot 退出时停止运行中的 Run，Task 标 interrupted
    User->>Sec: 继续昨天的调研
    Sec->>RT: list_tasks / get_task
    RT->>Dir: 读 checkpoint 与产物列表
    alt worker transcript 仍在且可续
        RT->>W: 恢复同一 WorkerSession，并注入检查点
    else 历史不可用或过大
        RT->>W: 新 Run，只带检查点、目标与产物路径
    end
    W->>Dir: 先核对文件 / git，再接着做
```

恢复权威顺序：检查点与磁盘／git 实况 > 任务表摘要 > worker transcript。不承诺零损失；崩溃只能回到最后一次成功检查点，并核对现场（不自动重放中断的副作用）。

重启后不得把「任务表里还是 running，或缺少 endedAt」当成 worker 仍在跑：登记簿恢复不等于执行器还活着。首版随 PalBot 退出杀掉 Run，状态改为 interrupted。再次派发前，程序先核对检查点和磁盘／git／已记录的对外副作用：若有已知对外动作，不自动把同一 Run 重放一遍。OpenMausBot 只在没有已知向外动作时允许有条件的一次 rerun，且「没有记录」不等于「没有发生」。Comma Loop「每小时最多从检查点重载三次」只适用于 Loop，不得套到普通 Task。

### 4.4 不打开 worker 的路径

- **短工具循环**（一次搜索、读一个链接、改一两处且可在当前上下文完成）：秘书在主回合自己做，不创建 Task。判断依据是「不必跨次续接、副作用小、恢复成本低」，不是耗时几秒。
- **一条长命令、不需要连续判断**：现有 `run_shell` → `ShellJobs`（决定 019）。秘书仍可立刻继续聊（命令在跑，完成走同一收件箱）。这不是 worker，退出即无，不能当跨天任务。

若秘书判断失误、把长工作自己做了，仍会占住前台——首版靠工具说明和模型选择，不做自动升级为 worker 的隐藏魔法。

---

## 5. 秘书工具与责任分工

System prompt **只说明工具用法与路由规则**，不粘贴实时任务表。用户记忆（以后）只保存偏好。

| 工具 | 谁调用 | 程序做什么 | 模型做什么 |
| --- | --- | --- | --- |
| `list_tasks` | 秘书 | 返回近期任务的短列表：id、标题、状态、更新时间、一句话进展 | 根据用户说法挑选候选 |
| `get_task` | 秘书 | 返回目标、状态、目录、产物、检查点摘要、关联 session | 确认是不是同一件事 |
| `delegate_task` | 秘书 | 创建 Task/目录/Run/会话，立即返回 id | 写清目标、约束、是否绑定项目 |
| `append_task` | 秘书 | 把补充写入任务并送达当前或下次 Run | 仅在确认 task_id 后调用 |
| `cancel_task` | 秘书 | 置取消、停 Run | 确认取消对象 |
| （可选）`list_runs` | 秘书 | 列出某任务的执行历史 | 排障或向用户说明 |

规则：

- 映射由程序维护；模型负责意图（新建 / 追加 / 取消 / 只是聊天）。
- 两个候选都像，必须追问，禁止猜着发给错误 worker，也禁止默认发给最近活跃的任务。
- `append_task` 只在确认 `task_id` 后调用；若当前 Run 正在执行某工具，追加进入下一轮，不切断该工具。秘书可说明：已记下，但不等于已经改道。
- `cancel_task` 必须在程序层停止该 Task 的当前 Run。只结束秘书回合、或只取消本次秘书工具调用，都不够。
- 创建 Task 与第一条指令应在同一程序步骤提交；中途失败不留下空任务。
- 已完成任务仍可被 `list_tasks` 查到，以便「再加一个对照」开新 Run。
- Worker **默认没有** `send_user_message` / 文件投递；只对任务目录（及绑定的项目 cwd）和自己的 transcript 工作。对用户说话是秘书的责任。
- Worker 继承当前全局权限模式，不单独更松或更紧。Turbo 下与秘书一样自动放行，仅安全底线一票否决，通常不会出现审批。若日后切到 default/manual，任务进入 `needs_input`，等当前秘书回答结束后再单独送出带 task_id 的审批，不插入半句回复；无法送达或超时则危险操作默认拒绝。不把审批写进用户记忆。

---

## 6. 工作区与检查点

创建 Task 时，程序就建立 `artifact_dir`。短任务可以几乎不往里面写；不预先生成一套空的 `AGENTS.md` / `STATE.md` / 任务卡。

- **新建项目式工作：** 任务目录可以直接当作项目根，worker 需要时再创建自己的文档结构。
- **修改已有仓库：** 仅当这件事的目标就是改那个已有项目时，才设置 `project_cwd` 为该仓库路径（可以在 PalBot 仓库以外）。任务目录只放检查点、说明和与仓库分离的笔记；**不要复制整个仓库，也不要把任务资料建到 PalBot 源码树里。** 秘书看见任务，靠的是任务表和 `list_tasks` / `get_task`，不是把文件放进 PalBot 工作区。
- **首版同一 `project_cwd` 同时只允许一个可写 Run**（可与跨项目串行策略一起实施：若第二项也要写同一路径，则排队或请用户确认）。跨不同项目的并行是后续范围。
- 工作目录不是沙箱。权限、Seatbelt、私有路径审批仍走现有体系（决定 003、007、017）。Worker 继承同一权限模式，不自动更松。

检查点：

- 由**程序**在一轮结束、压缩前（以后）、Run 结束或取消前触发；**模型填写内容**（做到哪、下一步、产物路径、未决问题）。
- 程序可检查文件是否写出、必填字段是否存在，不能单凭字段断言进度为真。完成前应能指向实际产物，coding 任务建议核对 git 状态。
- 对 OpenMausBot、Comma、OpenClaw、Hermes 的只读核查，未找到「强制写出并校验业务进度文档内容正确」的机制。程序触发检查点、模型填内容、程序只检查文件和必填字段，是 PalBot 主动加上的约束，不是这些项目已经保证的能力。
- 文档会过时。不承诺零损失。

---

## 7. 与现有 PalBot 的接口（不能默默推翻）

| 现有机制 | 首版怎么接 |
| --- | --- |
| 唯一 `Runtime`、唯一面向用户的主会话 `~/.palbot/main.jsonl`、`palbot.lock`（决定 024） | 保持。Worker 使用**单独** jsonl。这是对 024 的范围澄清：唯一主会话约束的是秘书与用户的对话，不是「整个进程里只能有一份模型历史」。 |
| 同一时刻一条秘书回合线程、`TurnControl`、忙碌插话进入同一主历史（`runtime.py` / `agent.py`） | 长工作必须在委派后结束秘书回合，否则仍会占住前台。插话机制继续服务秘书回合，不负责并行再开一条用户人格。 |
| `ShellJobs`（决定 019） | 保留给长命令。完成通知收件箱复用；增加 `task_id` 一类标签，供任务完成与 shell 完成共用通道。ShellJobs 仍不落盘、退出即杀。 |
| 审批与审批记忆（决定 003、010、011） | Worker 的危险工具同样审批；记忆仍按项目、按完整命令，且不是用户偏好记忆。 |
| 中途正文与文件投递（决定 025） | 留在秘书。 |
| 日志（决定 015、027 / task-066） | 在现有 `turn_id` / `call_id` 上增加 `task_id`、`run_id`、`worker_session_id`；失败如实记录。 |
| Skills、长工具输出落盘（决定 020、021） | 秘书与 worker 都可用；worker 的大输出落在自己的工作区规则里。 |

Worker 的 agent loop 应复用现有工具执行、权限和日志，而不是另写一套「无人管的 bash」。但它必须是**可并行于秘书回合**的第二条执行通道，否则本设计不成立。

---

## 8. 首版范围与显式延迟

**首版做：**

- 一个秘书 + 同时最多一个运行中的 worker。
- 任务表、默认任务目录、list/get/delegate/追加/取消。
- 完成回流、取消、interrupted 后再派。
- 最小检查点（程序触发，模型填写）。
- 同项目串行写入。
- 与 ShellJobs、审批、日志的衔接。

**明确推迟：**

- 记忆与个性化注入。
- 主会话上下文压缩（秘书侧仍会越用越长，已知缺口，但不阻塞本闭环）。
- 多 worker、worktree、DAG、定时与主动循环。
- PalBot 退出后 worker 仍继续跑（需守护进程）。
- 自动把「秘书自己做了太久」升级为 worker。

---

## 9. 验收场景与观测性

至少覆盖这些场景（单元或模拟，不调用付费 API 也可测协议）：

1. 委派长任务后，立即再发无关消息，秘书能在 worker 结束前回答。
2. 「再加一个对照」命中唯一任务，补充进入同一 Task，不新建重复任务。
3. 两个标题相近的任务，秘书追问，不误派。
4. 取消后 Run 停止，任务为 cancelled，worker 不再写入。
5. 完成后若秘书忙碌，通知先入收件箱，不插入当前工具结果配对中间；空闲时汇报且带 task_id。
6. 模拟进程退出：Run 停止，Task 为 interrupted，重启后 list/get 仍在，检查点可读，再派不从零编造进度。
7. 短搜索不创建 Task；长 sleep 类命令走 ShellJobs 而非 worker。
8. Worker 触发需审批的写操作时，用户侧能看到精确任务并作答。
9. 已完成任务仍可被查出并追加，开新 Run。

日志：每次委派、追加、取消、检查点、完成、失败都应能用 `task_id` + `run_id` + `call_id` 串起来（延续 task-066）。不把密钥、完整网页正文、完整产物写入日志。

---

## 10. 已拍板的三项（2026-11-17，t1041）

其余推荐仍写在正文里，不再问一遍：SQLite 登记簿、退出则停止 Run 但保留任务、检查点优先于 transcript、worker 不对用户直接说话、权限不放宽、不同时跑多个可写 worker。本节三项已按你的选择落定，整体方案仍须你批准后才实施。

1. **默认任务目录：** `~/.palbot/tasks/<task_id>/`。避免资料误进 PalBot 或其他项目的 git。
2. **Worker 审批：** 继承当前全局权限模式。你惯用 Turbo，因此日常 worker 与秘书一样自动放行，仅安全底线一票否决，通常不会弹出审批。若日后切到 default/manual：等当前秘书回答结束后，再单独送出带 task_id 的审批，不插入半句回复；无法送达或超时则危险操作默认拒绝。
3. **绑定 PalBot 以外的项目路径：** 允许，但只在任务目标就是修改那个已有仓库时使用。默认仍把检查点和资料放在 `~/.palbot/tasks/<task_id>/`。秘书靠任务表看见工作，不把任务文件夹建进 PalBot 源码树。

---

## 11. 机制溯源（别人怎么做，对应本文哪一步）

细节与引文在调研账本第 26、27 节，以及 [task-067-oss-control-flows.md](task-067-oss-control-flows.md)。这里只列「本方案采用的控制点 ← 来源」。

| 本方案机制 | 主要依据 |
| --- | --- |
| 委派后立即返回，且不得隐藏同步回退；秘书结束回合再接新消息 | LC-06；OpenClaw `sessions_spawn` 接受即返回 runId（OC-02），但 cloud-worker 可能先等 provisioning。Hermes `background=true` 在 join、无唤醒会话或线程池拒绝时仍会同步回退。Comma 的 active Router 不能 yield；OpenMausBot 同一 thread 的运行中回合串行。PalBot 要学的是「接受即返回」，不是这些回退路径。 |
| Task 与某次 Run/Session 分开，会话结束 ≠ 任务完成 | Comma DOMAIN_CONCEPTS / CM-01；OpenClaw 亦写明 run outcome 不等于 overall task complete（OC-02） |
| 程序落盘的工作记录 + 查询工具，不靠 prompt 记状态 | OpenMausBot Assignment + `assignment_status` / `coordinate_bots`（OM-02）；用户 t1032 |
| 完成只醒一次、且仅在所有者空闲时唤醒 | OpenMausBot 不变量 I2、I9（OM-02）；PalBot 已有收件箱与连续唤醒上限（决定 019） |
| 追加进同一工作而非盲目新建；指向明确任务，不默认最近活跃项；steer 不切断当前工具 | OpenClaw：按已有 child identity 追加，不能把新 spawn 当恢复。Comma：追加到指定 Task，不选最近活跃 Task。Hermes：steer 进入下一轮工具结果，queued 不等于已交付。OpenMausBot 对运行中工作可 steer。 |
| 检查点与产物，而不是只靠压缩 | AN-03；OA-06/OA-07；Claude 压缩后不重新加载已总结消息（CC-06/CC-07） |
| 默认共享目录、并行写入要额外隔离 | Hermes 默认共享 cwd，worktree 为选择开启（HE-02）；Claude worktree ≠ 沙箱（CC-03）；OpenClaw workspace 不是硬沙箱（OC-01） |
| 进程重启不把「还在跑」当成已恢复；取消必须真正停 Run | Hermes：重启不 resume 运行中 child，记 unknown；当前 turn 的 stop 不会取消顶层 background batch。OpenClaw：registry hydration ≠ live executor，启动只恢复 root。OpenMausBot：已知向外副作用则不以同一 cut turn 重跑，「没有记录」不等于未发生。决定 019 退出即杀。 |
| 中断副作用不自动重放 | Comma：Recovery never repeats an interrupted effect automatically（CM-01） |
| 短工作不委派 | Hermes delegation 指南：单次工具调用不要 delegate（HE-02） |

---

## 12. 明确缺口

- 四个 OSS 的完整控制流程已有 Codex 只读笔记（见对照账本），但仍未用真实运行验证。Comma 与 OpenClaw 主链主要是文档声明；OpenMausBot 宿主到引擎上下文恢复、Hermes worktree 清理与 durable ledger SQL、OpenClaw 物理存储映射，笔记本身也标明未完成追踪。未做故障注入或并发测试，不给「秒回」「零损失」背书。
- Worker 第二条执行通道的具体线程或子进程模型，获批后由实施卡决定；本草案只要求「与秘书回合并行，且有独立 transcript」。
- 主会话压缩仍未设计，长聊的秘书窗口仍会膨胀。
- 首版不做「停止等待但让孩子继续跑」这类更细的取消语义（OpenMausBot 有此区分），也不做完成结果的长期保留策略（OpenClaw 投递可暂停最多七天，cleanup/retention 可能删掉结果）。

## 13. Codex 笔记并入后的收紧（2026-11-17）

对照 [task-067-oss-control-flows.md](task-067-oss-control-flows.md) 后，主路径没有推翻，收紧的是这些容易写成「看起来异步、实际会堵或误恢复」的点：不得隐藏同步回退；追加必须指定任务且不切断当前工具；取消必须停 Run；重启不得把缺 endedAt 当成仍在跑；检查点是 PalBot 主动加上的，不是这四个项目已经保证的能力。第 10 节三项已于 t1041 拍板；整体方案仍须批准后才实施。

076 阶段用同一调度器和同一账本安排最多五班。Git 工作树按共同目录串行，前一班停写待核对时可先派其他仓或资料任务。Telegram 列表和详情显示各班进度与排队原因。实际验证范围见 [076](../tasks/task-076.md)，工作状态见 [STATE](../../STATE.md)。

<a id="implemented-background-workflow"></a>

### 19. 已实现映射与发布验收

任务进度以 [STATE](../../STATE.md) 为准。下表以 081 核对的实现为基线，具体判据见[路线证据](palbot-background-implementation-roadmap.md#081-实现与验收证据)，用法及真实 Telegram 人工验收见[后台任务指南](../guide/06-background-workflow.md)。

| 设计章节 | 实际接线与边界 |
| --- | --- |
| §2、§6 入口与进程 | `Runtime/open_runtime` 持唯一实例锁，Telegram 在 `--telegram` 接通派工。五个单班 `WorkerSupervisor` 由一个 `TaskDispatch` 按当前 run 路由；Worker 子解释器独立使用模型客户端。交互 TUI 保留。`--history [--history-file 绝对路径]` 是独立进程的只读文件查看器。 |
| §3、§7、§9 身份、调度与停写 | SQLite schema 9 共用账本。task/sub 固定、run 随班次变化。五席、同 Git 仓库写入串行，身份或旧作业停写不明时保留席位。明确继续才接旧任务；协作暂停保存意图，明确强停按 task/run 核对。Runtime 先停派、通知 Worker，核实后才关账本。 |
| §4、§8 收件与处理 | Telegram 信封与游标先持久化，媒体准备后经 `Runtime.submit(..., telegram_prepared=True)` 交接。JSONL、模型请求、工具效果、处理完成各有回执。原生回复经保存的出站收据定位 question，正文由秘书决定后续动作。 |
| §5、§11 交付与恢复 | 检查点和正式交付固定字节。获准续做时所用的内容基准按入账顺序选最近有效固定内容，执行仍需新的明确授权。按交付 ID 读取只查指定版。旧输入、未知外发及未确认停写供核对。 |
| §10 权限与审批 | Worker 默认 Turbo、不额外启用沙箱，受控工具校验身份、路径、作业和单次审批。Shell 的 OS 权限与已有应用级边界分别解释。 |
| §12–13 现场与通知 | `get_worker_progress` 只读查询，不扫历史或固定成果；`worker_observations` 保存最后现场与提醒指纹。普通 note 安静记录，重要事件由秘书经持久 outbox 给 owner，未知结果待核对。 |
| §15 验收与可选范围 | 081 复用故障注入并新增正常全链。工具选择用脚本验证程序接线，真实模型对话和 Telegram 渠道另列人工核验。082 可选常驻部署、记忆/压缩与完整远程 TUI 客户端留在范围外。 |
