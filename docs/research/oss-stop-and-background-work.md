# 开源项目如何停止当前工作和后台任务

记录日期：2026-11-10。问题来自 task-032 的讨论：用户在 PalBot 干活时按停止，正在回答、正在执行的工具和将来的后台任务各会怎样？本文是**调研记录，不是设计决定或施工许可**。

## 先看结论

1. **停止不是把界面上的“忙碌”关掉。** 多个项目把停止请求传给当前执行过程，再由模型请求、工具及其资源处理取消。例如 Pi 向当前运行过程发送 `AbortSignal`，并把它传给工具；Codex 向当前执行任务发送取消信号。
2. **不同工具需要不同的停止动作。** 还未开始的工具可以不启动；正在运行的命令通常需要结束它对应的进程或进程组；已经写到文件或发出去的请求不会因为按停止自动撤销。最后一句是对这些操作性质的解释，不是说项目实现了通用回滚。
3. **“发出停止请求”和“工作已停止”是两件事。** DeepSeek Harness 的 job 区分 `stopping` 和最终状态（例如 `killed`，但也可能在停止生效前已经 `completed`）；OpenCode 会先接受停止请求，让清理继续进行，并在下一次执行前等待清理。不同项目的状态语义并不完全一致，不能只看一个状态名称。
4. **后台任务让停止的“范围”变成产品问题。** Nanobot 的 `/stop` 会取消当前会话关联的活跃子任务；Open Duet 可按某个 job 及其后代来取消；Comma 对正在执行和正在等待自己启动的工作分别处理。不能假定“停止当前回答”必然保留或必然停止所有后台任务。
5. **当前 PalBot 不应直接照搬别人的网络取消代码。** Hermes 对不同请求使用监控线程、连接中止等处理；本机实验证明，对当前 PalBot SDK 组合，跨线程 `stream.close()` 不能保证一秒内唤醒阻塞读取。详细环境和复现见 [task-032 中断边界与本机 SDK 验证](task-032-interruptibility.md)。

## 一个具体例子

假设你对助手说：“改一下项目，然后运行测试。”

| 按停止的时机 | 参考实现中的处理思路 | 需要如实理解的边界 |
| --- | --- | --- |
| 模型还在想，尚未调用工具 | 给当前运行过程发取消信号，尝试中止网络请求。Pi、Codex 和 Hermes 都有相应的取消路径。 | 要看实际网络库能否解除阻塞，不能仅凭“发送了信号”就保证瞬间结束。 |
| 工具尚未启动 | Pi 在执行工具前检查 signal；若已取消就返回中止结果。 | 没开始的后续操作可以不做，但之前完成的操作仍然存在。 |
| 测试命令正在运行 | Pi 和 Comma 分别终止与命令关联的进程树或进程组；Comma 先发终止信号，等待后必要时再强制结束。 | 只针对实现能管理到的进程；已经完成的文件修改不会自动撤销，独立脱离管理的进程也不能一概保证结束。 |
| 你在它忙的时候又发了一条消息 | Pi 交互界面按 `Escape` 停止时，会把排队消息放回输入框；OpenCode 在特定 `resume` 路径下恢复可提升的插话，普通下一轮消息继续排队。 | 两种都是产品选择。不能由此决定 PalBot 在停止后应自动发送、退回编辑框还是采用其他方式。 |

这里的 Pi 示例实际使用的是 **Escape**，并非声称 Pi 的 Ctrl+C 使用了同一条路径。表格中的实现依据见下文各项目记录。

## 有后台任务之后，为什么范围需要说清楚

假设你跟秘书说：“让小王查资料，让小李跑测试。”随后秘书正在窗口里给你汇报，你说“停一下”：

- 一种理解是：**只停秘书这次汇报**，小王、小李继续工作。
- 另一种理解是：**停掉这次安排出去的整件事**，连相关工作一起停。
- 还有一种明确指令：“**只停小李的测试**”，让小王继续查资料。

开源项目并没有统一答案。Nanobot 当前 `/stop` 路径偏向取消当前会话范围内的活跃工作；Open Duet 的 job 取消接口能选择一个 job，并查找它的后代；Comma 对 session 当前执行以及其正在等待的自有 job 有区分。它们的“会话”“job”与这里的“小王、小李”只是帮助理解的类比，不应当把各项目内部对象视为完全等价。

基于 DeepSeek Harness 的 `dsh-superagent` 原型更具体地把一件工作表示为 Ticket，每个 Ticket 有自己的 worker session 和目录；worker 的一轮结束后，若其 shell job 或子 agent 还在，Ticket 仍可保持工作状态，结果会唤醒同一个 worker。Assignment 结束时，它请求停止该 worker 拥有的 shell job、释放其子 agent，后续 Assignment 等待清理流程；代码也有有界等待和错误处理，因此不能保证任意外部任务一定停止。**这是原型的规则，不是我们已经决定采用的 PalBot 规则。**

这个例子带来的判断是：未来的秘书要能分清“我此刻在说什么”和“我派出去的哪件事还在做”，才能按用户意思控制工作。具体停止哪些工作、如何确认，以及插话如何处理，都仍需和用户讨论。

## 查证方法与证据

以下均是 2026-11-10 读取 `/Users/zzp/zzp/oss-ref/` 本地源码得到的**代码观察**；这些仓库的已跟踪文件检查时均无本地改动。每项给出检查时的 commit、路径和对应代码行为，行号相对于该 commit。没有启动各项目做端到端测试；代码注释和文档是实现线索，不能单独当作所有运行环境均符合预期的实测证明。目录内 12 个项目均已检索；下列是与问题相关且核对过的具体入口，不表示穷尽各项目的所有取消路径。

### Pi — 当前执行、工具与排队消息

commit `d57c2d21916eaad1158031526ac6ec860eae5f14`。

- `packages/agent/src/agent.ts:344-351,517-538`：每次运行创建 `AbortController`，`abort()` 对当前运行的 controller 调用 `abort()`；已有运行时拒绝再开始另一次。
- `packages/agent/src/agent-loop.ts:250-265,736-772,831-850`：模型流被中止时结束循环；工具执行前检查 signal；实际调用 `tool.execute` 时传入同一个 signal。
- `packages/coding-agent/src/core/tools/bash.ts:125-147,160-172`：Unix 命令在独立进程组启动，接到 abort 时调用 `killProcessTree`，等待子进程结束。
- `packages/coding-agent/src/modes/interactive/interactive-mode.ts:3153-3157,4834-4850,4872-4890`：交互界面的 `Escape` 在流式运行中调用 `restoreQueuedMessagesToEditor({ abort: true })`，把 steering 和 follow-up 内容合并回输入框，再调用 session abort。
- `packages/agent/src/agent.ts:363-376`：清空两个队列发生在 `reset()`，不能据此推断所有 run 结束或所有 abort 都会清队列；旧笔记对应表述已修正。

### Codex — 先请求取消，再等待异步任务收尾

commit `529d965d80a36f7b5d9d9ab218d88daf41106748`。

- `codex-rs/core/src/tasks/mod.rs:192-208,1032-1079`：执行任务接收 `CancellationToken`；停止时先 `cancel()`，等一段时间后对 Tokio task handle 调用 `abort()` 并 await。
- 同文件 `:75` 的宽限时间为 100 毫秒；`:617-640` 注释解释让任务先观察取消、再释放等待中的审批，避免把停止误记为用户拒绝审批。
- **限制**：这是 Rust/Tokio 的任务行为，不等于 Python 可以安全地从外部杀死任意线程，也不证明所有外部进程都会随 task handle 结束。

### Nanobot — Python 会话停止会覆盖关联子任务

commit `955b1edd9938fea1480e331178bbdce7301b75e2`。

- `nanobot/command/builtin.py:148-162` 的 `/stop` 调用 `_cancel_active_tasks`；`nanobot/agent/loop.py:958-994` 取消会话当前任务，并调用 `subagents.cancel_by_session(key)` 和 `terminate_by_owner(key)`；`nanobot/agent/subagent.py:964-973` 按 owner 匹配该会话的运行子任务。该路径还处理已排队输入，不能据此说它只停当前回答。
- `nanobot/agent/subagent.py:402-425` 可按 task id 取消所属任务；取消后有界等待，代码注释明确说明未真正退出的工作仍被跟踪、占用其位置。
- `nanobot/agent/tools/shell.py:513-540,719-752`：在启用 `process_tree` 时，Unix 上以新 session 启动进程树，清理时使用 `os.killpg`。这不是说每个工具都能由 `asyncio.Task.cancel()` 自动结束。
- `nanobot/agent/loop.py:1436-1437,1491-1496`：循环将输入分发为任务，并优先处理命令，以便响应 `/stop`。

### Comma — 当前执行、等待的工作与独立 job

commit `66ab3dc92475005aea9afd123df36a28e4ef86ab`。

- `systems/station/src/sessions/actor.ts:326-336,905-925`：如果 session 正忙，调用当前 session 的 `abort()`；如果正等待自己启动的工作，结束等待并调用 `stopJobs(this.key)`。这是特定 session 的路径，不能概括成停止所有无关任务。
- `systems/station/src/jobs/jobs.ts:40-44,453-479,502-506`：可按 job id 停止；先向进程组发 `SIGTERM`，有界等待后仍存活则发 `SIGKILL`，并处理结果；页面操作还会在适用时告诉对应 agent。

### Open Duet — 按 job 和派生关系确定停止范围

commit `601282f77d9d6566929d62572400daf88e0c230c`。

- `backend/app/team/jobs.py:271-295`：`cancel(job_id)` 先以给定 id 为起点，通过 `parent_id` 找子孙 job；对命中的记录结算，再查其活动 turn 并调用 `ctx.abort()`。代码先结算记录、后发 turn 中止，因此不能把其记录状态简单解释为所有执行已经彻底结束。
- `backend/app/rooms/service.py:432-451`：停止 room 工作时可选定 `agent_id`；未启动的 queued 工作与已开始的工作处理不同。

### DeepSeek Harness — job 的请求、等待与最终结果

commit `fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159`。

- `packages/jobs/jobs/src/index.ts:115-129,153-176`：接口按 job id 和 caller 所属 session 管理访问；`kill` 请求取消并进入停止过程，`wait` 等待结果或超时，取消等待本身与取消 job 分开。
- `packages/jobs/jobs/src/types.ts:157-170` 定义 producer 的 `cancel` 和完成清理后的 `done`；注释明确若 teardown 取消抛错，记录可能变失败，但不能声称工作已停止。
- `packages/jobs/jobs-local/src/index.ts:332-342,484-493`：本地实现将 `kill` 派给指定 job，先调用工作提供者的 cancel，再设为 `stopping`；拒绝移除仍未终结的 job。`packages/jobs/jobs-local/tests/jobs.spec.ts:465-498` 写明了停止后以 `killed` 结算、以及工作抢先以 `completed` 结束的两种情形；本次未运行这些测试。`packages/jobs/tool-jobs/README.zh.md:30-36` 描述三个工具的对外语义。

### dsh-superagent 原型 — 一件 Ticket 一份 worker 归属

commit `8c32a9dc5d72c033816c6a8110b37f40cf94fba4`。

- `README.md:1-7` 明确这是研究原型，并非 DeepSeek 官方产品，也不与论文或内部版本完全相同。
- `docs/003-execution.md:23-47` 描述 Ticket 对应 worker session 与目录、后台工作维持 worker slot、完成唤醒、Assignment 结束时的清理；还描述了超时和交还给人的例外，不应概括为所有后台工作永远同进同退。
- `src/executor/dsh.ts:350-385`：Assignment 结束后取消关联 worker 的当前运行并启动该 Ticket 的后台清理；新的相关执行可以等待该清理。
- `src/executor/background.ts:106-118,136-164`：通过 session 找到其 shell jobs 并请求 kill；对子 agent 调用 `drainChildren` 并有界等待。此处将原文的 subagent 处理称为“释放/排空”，不未经验证地声称能杀掉任意外部进程。

### OpenCode — 接受停止和清理完成分开

commit `893e8dc43f05e872d4cac603486ce8a7181170fa`。

- `packages/core/src/session/run-coordinator.ts:16-24,119-125,142-160`：`interrupt` 在请求被接受后返回，清理继续；正在停止的执行拒绝新运行加入，等待清理后再开始下一次。
- `packages/core/src/session/execution.ts:117-130,151-166`：用户中断的结算路径取消该 session 的 jobs；可选 `resume` 路径对 steering 输入和普通排队 prompt 作不同处理。
- `packages/core/src/tool/plugin/shell.ts:221-249`：shell 执行和等待分别注册中断清理，后者调用指定 job 的 cancel。`packages/core/src/job.ts:443-469` 的记录状态可在关闭 scope 之前变为 `cancelled`，所以具体实现的状态含义仍需看清楚。

### Hermes — Python 的模型请求和工具中断路径

commit `1fcc57e6d23052e46265efc30b57c7e9a971e08b`。

- `agent/interrupt_control.py:163-167,192-206,245-265`：记录停止请求，中止登记的网络请求，向工具线程及活动子 agent 传播中断；不同子 agent 是否属于同一业务任务仍需看调用关系。
- `agent/chat_completion_helpers.py:1042-1056,1072-1116`：按请求登记 client 或 stream；对于非 owner 线程关闭 client，使用特定 abort 而不是直接关闭 client。源码注释称 stream handle 可以跨线程关闭，但这不是“必定唤醒所有阻塞读取”的证据。
- 同文件 `:3765-3784,3834-3855,3931-3957`：针对流读取有监控、清理和 best-effort socket shutdown 等逻辑；不同上下文有 worker 或 inline 两种路径。**这些属于 Hermes 自身的复杂实现，不是直接复制进 PalBot 的建议。**

### Letta Code — 子任务有自己的取消控制

commit `233c0034492b9782c9bec01002226b891e514745`。

- `src/tools/impl/task.ts:316-344`：后台任务有自己的 id、状态和 `AbortController`，并登记子 agent 的 abort hook。
- 同文件 `:832-845`：启动阶段临时监听父 signal，并在启动等待结束后移除该监听。仅凭此处不能推断启动以后所有父子中断关系；仍存在另外登记的 abort hook。
- `src/tools/impl/bash.ts:642-657` 将被取消的命令结果标识为用户中断。

### OpenClaw — 来源策略可影响是否停止子任务

commit `f77032845236b5f6093c81b12be9bc4bbf69c3da`。

- `src/auto-reply/reply/commands-session-abort.ts:93-140`：渠道用户停止路径将 session、来源信息和 `stopChildren` 回调交给停止控制器；源码注释限定只有策略要求时才调用子任务停止适配器，并等待停止处理的 outcome。
- `src/auto-reply/reply/abort-operation.ts:266-281`：由 `stopSession` 协调捕获的目标和外部命令的 cancel。仅凭这些入口不能断言每个渠道的停止政策都一样。

### OpenMausBot — 命令/CLI 进程清理

commit `7117517bcfb6e4e688ba6bb02db8fda68e6fe828`。

- `server/procs.ts:194-199,300-312,316-361`：POSIX 下为 CLI 建独立进程组；`killCliTree` 对进程组发 `SIGTERM`，等待后必要时发 `SIGKILL`，并检查结束状态；Linux 有额外的已捕获后代处理。
- 以上只核对了进程管理，不据此推断其整个前台/后台任务取消策略。

## 与 PalBot 现有问题的关系

目前 `src/palbot/tui.py:1008-1009,1196-1203` 的 TUI worker 在线程中运行，忙碌时 Ctrl+C 只把 `is_busy` 设为 false 并显示中断；它没有在该方法内向运行中的 agent 发送停止信号。由此可能出现界面说停了、实际工作仍在继续的情况。

[task-032](../tasks/task-032.md) 当前提出了停止信号、流关闭、进程组和停止中状态，并规定已排队插话在停止后作为下一回合发出。这些是待讨论的卡片设计；上面 OSS 证据说明它们分别有什么参考和边界，**不构成对该卡的批准**。尤其 `stream.close()` 在本机的阻塞行为已有反例，不能仅按卡片现有表述认定已经解决。
