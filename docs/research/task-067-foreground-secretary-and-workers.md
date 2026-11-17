# 前台秘书可交互、后台任务与子 Agent：调研（task-067）

- 日期：2026-11-17（北京时间，UTC+8）
- 性质：**仅调研**。本文不构成实施批准，也不预定技术方案。
- 对应任务卡：[task-067](../tasks/task-067.md)
- PalBot 源码核对：本机 `/Users/zzp/zzp/PalBot`，HEAD `3ede54f`（`docs: 同步 task-065 完成状态并记下后续产品方向`）。工作区另有未提交的 task-066 日志改动与未跟踪的 `assert/`，本文未改这些实现文件。
- 开源参考均为只读本地目录 `/Users/zzp/zzp/oss-ref/`，未 clone、未改写。版本见第 4 节。
- 未启动 PalBot，未读取真实 `.env`、真实日志或会话，未调用付费 API，未 commit / push。
- 本文把陈述分成 **事实**、**推断**、**建议**。闭源产品只写公开行为，不猜测内部架构，也不把本助手的隐藏机制当作公开证据。

- 修订：2026-11-17 17:48–18:10（北京时间，UTC+8）按用户要求补充第二轮：先核对「我们 OSS」即 `/Users/zzp/zzp/oss-ref/` 的完整名单与相关度，再系统阅读 OpenAI / Anthropic / Google 一手文章，并纠正上一轮对高度相关 bot 的遗漏。新增内容从第 13 节起，不删除上一轮正文；被确认或修正的结论见第 19 节。

- 修订：2026-11-17 18:00–18:20（北京时间，UTC+8）补查 LangChain 官方 **Deep Agents**（项目名如此，不是 DeepSeek Super-agent）。未在 `oss-ref` 中找到该仓库，本轮不新 clone，依据官方博客与文档正文；未做运行时实测。

- 修订：2026-11-17 18:08–18:20（北京时间，UTC+8）按用户要求，用 LC-03 原文与 PalBot 已采纳决定、现有代码逐项对照，写入第 24 节。不改业务代码，不表示实施获批。

- 修订：2026-11-17 19:33–19:55（北京时间，UTC+8）补记 t1032 任务查询建议，并调研 t1033：共享工作区、是否需要 DAG、长任务如何用项目文档与检查点跨窗口续接。写入第 25 节。仍为探讨，未定案、未实施。

- 修订：2026-11-17 21:49（北京时间，UTC+8）按 t1035 补写各实现的完整控制流程（第 26 节），并另写未批准的设计草案 [palbot-secretary-and-workers-design.md](palbot-secretary-and-workers-design.md)。仍不改业务代码，不实施。
- 修订：2026-11-17 22:06（北京时间，UTC+8）对照用户经 Codex 完成的只读笔记 [task-067-oss-control-flows.md](task-067-oss-control-flows.md)，写入第 27 节，并收紧设计草案若干控制点。仍不改业务代码，不实施。
- 修订：2026-11-17 22:24（北京时间，UTC+8）按 t1041 将设计草案第 10 节三项落为已拍板，并澄清任务目录与绑定已有项目的分工。仍不改业务代码，不实施。

## 恢复阅读导航

读这份活文档时，先看本节，再按需跳转。旧正文仍保留，作为证据细节。

**当前结论（研究建议 + 未批准的设计草案）：** 完整控制流程对照见第 26 节，Codex 只读深挖与收紧见第 27 节和 [task-067-oss-control-flows.md](task-067-oss-control-flows.md)；PalBot 应如何跑，见独立草案 [palbot-secretary-and-workers-design.md](palbot-secretary-and-workers-design.md)（尚未批准实施）。仍建议：对用户只有一个秘书入口；长工作委派后秘书结束回合；Task 由程序落盘并与 worker 映射；秘书用 list/get 查询，不把实时状态写入 system prompt 或用户记忆；每个任务有默认目录但不强制文档三件套；同项目首版串行写入；不上完整 DAG；程序触发检查点、模型填写内容；通知克制并指向精确任务；记忆与个性化后置。新核清的控制点见第 26.6 节：先返回 id 仍可能堵住前台；Run/Session 结束不等于 Task 完成；完成可投递不等于执行可恢复。Grok Bot 只作体验参照。这些尚未构成实施批准。

**未决问题：** 设计草案第 10 节三项已于 2026-11-17 t1041 拍板（目录在 `~/.palbot/tasks/<id>/`；worker 继承权限模式，Turbo 下日常自动放行；允许绑定仓外已有项目，但不把任务资料建进 PalBot 源码树）。整体方案仍待你批准后才实施。不引入 LangGraph / LangSmith 运行时。

**本轮新增：** 第 27 节对照 Codex 笔记，收紧「看起来异步仍会阻塞 / 误恢复」的控制点；独立笔记见 [task-067-oss-control-flows.md](task-067-oss-control-flows.md)。第 26 节及更早章节仍保留为证据细节。

**快速跳转：** [执行摘要](#1-执行摘要) · [名称核实](#3-名称核实事实候选与未确认) · [OSS 对照](#4-深入对照的-5-个实现) · [PalBot 现状](#6-palbot-现状真实结构可复用点不变约束) · [候选方案](#8-两种轻量候选比较不定案) · [待讨论](#10-请用户决定的-4-个真正分歧) · [第二轮 OSS 与三家文章](#13-第二轮修订说明来源怎么查查了什么) · [LangChain Deep Agents](#21-langchain-官方-deep-agents不是-deepseek-super-agent) · [主张对照表](#22-主张来源palbot-含义便于快速恢复) · [来源账本](#23-来源账本短-id) · [LC-03 与 PalBot 逐项对照](#24-lc-03-与-palbot-逐项对照理念一致不等于已实现) · [工作区、DAG 与文档续接](#25-任务查询共享工作区与长任务文档续接t1032t1033) · [完整控制流程](#26-完整控制流程深挖与设计草案t1035) · [Codex 笔记对照](#27-codex-只读笔记对照与设计收紧t1038) · [OSS 控制流程笔记](task-067-oss-control-flows.md) · [设计草案](palbot-secretary-and-workers-design.md)


## 1. 执行摘要

用户要的不是「再加几个工具」，而是把 PalBot 从「一个会插话排队的单回合秘书」推进到「前台随时能聊，耗时工作由可恢复的 worker 跟进，隔天还能回到同一项任务」。这与当前产品里已经存在的两样东西都不是同一层：

- `docs/tasks/` 是开发用的轻量任务卡，不是运行时 Task System。
- `ShellJobs`（[决定 019](../decisions/019-后台shell任务第一版.md)）是后台 Bash 进程表，不是子 Agent / worker。

公开产品和开源实现里，和这一目标最接近的不是「工具名叫 Task」，而是同时具备这三件事：**前台会话不被长工作占死、工作作为可标识的业务对象存在、后续输入能路由回同一执行上下文**。DeepSeek 的 Super-agent 原型（Ticket + Assignment + Executor Session）、OpenClaw 的 `sessions_spawn` / `sessions_yield` / 可恢复 session、Claude Code 文档里的 Projects（把后续工作交给「已经在做这块的 thread」），都比单纯的 subagent 工具更贴近。Hermes 的 `delegate_task` 很强，但官方工具说明写明：必须跨过本会话活下去的工作，应走 cron 或后台终端；进程退出会打断整棵子 Agent 树。

两个值得并列比较、现在不必拍板的轻量方向是：

1. **持久 Task 绑定可恢复 worker / session**：任务是长期业务对象，worker 会话可在重启后按同一任务继续或再派一次执行。
2. **按 Task 开临时 run，主要靠任务记录、摘要和工件恢复上下文**：不一定保留完整模型历史，成本更低，连续性较弱。

建议首版先做「单 worker 委派 + 完成唤醒 + 取消 + 任务关联」，再做跨天可恢复映射，并发和多 worker 稍后。定时任务按已有产品方向独立暂不纳入。前台「随时可回」不能承诺硬实时。后续若实施，应交 Codex，本轮只产出调研。

## 2. 调研范围、方法与明确不做

范围来自用户 2026-11-17 的正式要求：personal / always-on agents；核实 DeepSeek SuperAgent、Grok / Grok Bot、Muse、以及语音转写中的「Astroptic」（需核实，不可当事实）；核心是前台 chat / 秘书随时可交互，耗时工作下放 worker，跨多天持续跟进，第二天新要求能回到原 worker，维护任务→worker 映射；对照 Claude Code（转写为 Cloud Code）的相关能力；并研究简单任务是否只需后台 `run_shell` 或前台直接执行。后台任务与子 Agent 一并研究；定时任务独立，本文只在对照时提到，不纳入首版建议。

方法：

- 官方产品页与文档以 2026-11-17 打开的原文为准。
- 开源实现优先已有本地 checkout，记录 commit 与路径；需要时对照其公开仓库 URL，不拉新 checkout。
- PalBot 只在既有 Mac 路径只读核对。

本次不做：编码实现、预定决策、重写 `docs/guide/`、改已完成任务卡正文、上企业级 DAG / 队列平台、真实付费试用闭源产品。

## 3. 名称核实：事实、候选与未确认

### 3.1 DeepSeek Super-agent / SuperAgent / DeepAgent

**事实：**

- 2026-11-01 前后，DeepSeek Harness 团队发表了设计文章 *Exploring Super-agent Design: Towards a More Autonomous Agent System*（中文原题常见写法为「Super-agent 设计探索」）。原型仓库 README 点名了这篇文章，并声明：**这是研究原型，不是正式 DeepSeek 产品**；公开代码经过改编，与内部版本及文章中的部分设计不完全相同；文章里有些内容仍是方向，并未在原型中实现。
  - 仓库：<https://github.com/deepseek-ai/dsh-superagent-prototype>（部分页面也以 `deepseek-ai/dsh-superagent` 出现）
  - 本地只读：`/Users/zzp/zzp/oss-ref/dsh-superagent-prototype`，commit `8c32a9d`（2026-10-31，`feat: add the dsh-superagent research prototype`）
  - DeepSeek Harness 产品页：<https://www.deepseek.com/en/harness/>
- 原型把自己描述为：面向一个 GitHub 仓库的主动编码 Agent，监听 GitHub，可选飞书；被允许的人提出工作后，打开一个 work item，在**自己的 agent session 和目录**里做，并在原对话里回复（例如开 PR）。主 Session 负责评估与调度，Executor Session 实际执行。

**未作为本调研主证据的材料：** 网上有第三方英文机翻和二次解读（例如 teapawt.org、helmcode.com）。它们有助于定向，但架构细节以仓库自带 `docs/001-domain.md`、`docs/003-execution.md`、`docs/007-architecture.md` 为准。

**关于「DeepAgent」：** 公开检索还能看到与 DeepSeek 无直接关系的「Deep Agent / DeepAgent」产品（例如深演智能的营销智能体平台）。**不能**把这些名字和 DeepSeek Super-agent 原型当成同一件事。用户说的「deepseek 的 superagent」与上述原型、文章是对得上的。

### 3.2 Muse，以及是否实为 Manus

**事实：Muse 是 Meta 在 2026-09-08 发布的真实产品**，官方稿：[Introducing Muse: The World’s First Personal AI Agent Built for Everyone](https://about.fb.com/news/2026/09/introducing-muse-personal-ai-agent/)。公开行为包括：

- 定位为 personal AI agent，不只回答问题，还会办事、跟进目标和长期计划。
- 运行在 Muse Secure VM（独立云虚拟机，自带浏览器）上。
- 可在 Muse 应用或 WhatsApp 里像给人发消息一样对话。
- **耗时任务在人关掉应用后仍可继续**，有变化或需要批准（发邮件、付款等）时再回来。
- 有 Sentinel 代理做出口控制，敏感动作要人确认，并提供审计记录。
- 闭源，官方未公开「秘书 Session + worker Session + 任务映射表」这类内部调度结构。

**事实：Manus 也是独立产品。** 2026 年 9 月前后的公开报道把 Manus 2.0 的 Cue 描述为面向个人代理、可与 Meta Muse 对照的独立应用（例如 InfoWorld，2026-09-29，<https://www.infoworld.com/article/4228301/metas-ex-launches-agent-rival-to-metas-muse.html>）。本轮未打开 Manus 官方博客做一次源核对，因此 **Cue 的细节只作「存在同名竞品」的旁证，不拿来推断 PalBot 架构**。

**建议：** 用户说的是「Muse」。不必强行纠正为 Manus。两者在 2026 年都是真实的 always-on / personal agent 方向产品。若用户其实想看 Manus Cue，可以下次单独按官方原文补一节。

### 3.3 Grok Bot / always-on

**事实：** Grok Bot 是 xAI 的正式产品，官方页：

- 介绍：[Introducing Grok Bot](https://x.ai/news/introducing-grok-bot)
- 产品页：<https://x.ai/bot>

公开表述包括：always-on agents / AI teammates；有自己的（官方后文也写「Bots share a persistent cloud computer」）云电脑；人离开后工作不中断；做完或需要批准再回来；可同时跑多个 Bot，也可把一个 Bot 放在「管其他 Bot」的位置；可在桌面、手机、Slack 等处继续同一线程。1.0 更新还强调了更主动地发现可接手的工作。这些都是产品宣传与文档中的**公开行为**。

**明确不做的推断：** 不根据这些句子还原其 Router / Worker / 任务表实现，也不把本助手内部机制当作 Grok Bot 的证据。

### 3.4 「Astroptic」与 Anthropic

**事实：** 公开检索没有名为 Astroptic 的、可与本主题对应的产品或公司。按读音和上下文，最可能是 **Anthropic**。

Anthropic / Claude Code 与本主题直接相关、且有官方文档的能力是（2026-11-17 打开）：

| 能力 | 官方文档 | 公开要点 |
| --- | --- | --- |
| Subagents | [Create custom subagents](https://code.claude.com/docs/en/sub-agents)、[Subagents in the SDK](https://code.claude.com/docs/en/agent-sdk/subagents) | 在**同一会话内**做隔离上下文的委派；可前台阻塞或后台并行；结果以完成通知回到主会话。文档写明：「Subagents work within a single session。」 |
| 并行方式总览 | [Run agents in parallel](https://code.claude.com/docs/en/agents) | 官方把 subagents、agent view、agent teams、Projects、dynamic workflows 分成不同问题，并写明：**后台 bash 不是 agent**。 |
| Agent view / background sessions | [Manage multiple agents with agent view](https://code.claude.com/docs/en/agent-view) | 研究预览。独立的完整 Claude Code 会话在后台跑，可用 `claude agents` 查看、peek、attach。Agent view 输入框里**每条新提示都会新开一个 session**，跟进需 peek / attach，不是自动「秘书路由」。 |
| Agent teams | [Orchestrate teams of Claude Code sessions](https://code.claude.com/docs/en/agent-teams) | 实验特性，默认关闭；共享任务列表、成员互发消息；官方警告恢复、任务协调和关闭行为有已知限制；一个 session 只有一个 team，且不能跨 session 共享。 |
| Projects | [Let Claude coordinate ongoing work with Projects](https://code.claude.com/docs/en/claude-projects) | 公开 beta。一个持续对话里，Claude 为每项工作开 thread（通常是云会话）；**可把后续输入交给已经在做这块的 thread**，也可当场回答短问题。云 thread 在合上笔记本后仍可继续；本机 thread 只在电脑醒着时运行。 |

没有发现名为 Astroptic 的 always-on 产品可引用。若用户指的是另一家，需要补充准确名称后再核。

### 3.5 OpenAI Codex / Agents API

**事实（官方）：**

- [Introducing the Codex app](https://openai.com/index/introducing-the-codex-app/)（2026-02-02）：桌面应用作为多 agent 指挥中心，按项目组织并行 thread，支持 worktree 隔离，Automations 可定时在后台跑，结果进入审查队列。
- [Codex for (almost) everything](https://openai.com/index/codex-for-almost-everything/)（2026-04-16）：Automations 可**复用已有 conversation thread**，让 Codex 在数天或数周的长期任务上自己安排后续工作并醒来；并提到 proactive 建议。
- [Run long horizon tasks with Codex](https://developers.openai.com/blog/run-long-horizon-tasks-with-codex)：强调长程工作靠循环 + **外部化状态**（仓库、文件、文档、worktree），而不是一个永不结束的巨型提示。
- [Introducing the Agents API](https://openai.com/index/introducing-the-agents-api/)（2026-09-10）：把 Codex 同款 harness 以 API 提供，含上下文压缩、并行 subagents。
- 本地 Codex checkout `/Users/zzp/zzp/oss-ref/codex`，commit `529d965`（2026-11-05）。Python SDK 文档写明 `thread_start` / `thread_resume("thr_123")`，线程 ID 可持久恢复：`sdk/python/docs/getting-started.md`。

Codex 更像「人在应用里并行管理多条 thread，并可把例行工作交给 automation」，不一定是「一个秘书 LLM 负责语义路由」。这对 PalBot 有参考价值，但不能直接等同用户设想的秘书调度。

## 4. 深入对照的 5 个实现

选择标准：与「前台不阻塞、后台可跟进、能路由/恢复」直接相关，而不是泛泛的 Agent 框架。本地版本如下。

| 实现 | 本地路径 | Commit / 日期 | 公开入口 |
| --- | --- | --- | --- |
| DeepSeek dsh-superagent-prototype | `/Users/zzp/zzp/oss-ref/dsh-superagent-prototype` | `8c32a9d`（2026-10-31） | <https://github.com/deepseek-ai/dsh-superagent-prototype> |
| Claude Code / Agent SDK（官方文档） | 无完整产品源码可核对 | 2026-11-17 打开的文档 | 见 3.4 各 URL |
| Hermes `delegate_task` | `/Users/zzp/zzp/oss-ref/hermes-agent` | `1fcc57e6`（2026-11-05） | 本地 `tools/delegate_tool.py` |
| OpenClaw session tools | `/Users/zzp/zzp/oss-ref/openclaw` | `f77032845`（2026-11-04） | `docs/concepts/session-tool.md`、`docs/concepts/session.md`、`docs/concepts/main-session.md` |
| OpenAI Codex（官方 + 本地 SDK） | `/Users/zzp/zzp/oss-ref/codex` | `529d965`（2026-11-05） | 见 3.5 |

Pi（本地 `/Users/zzp/zzp/oss-ref/pi`，`d57c2d2`，2026-11-05）有成熟的 session resume / fork / clone，p2 也是「一个 session 一个 Durable worker」。它更偏会话生命周期，而不是秘书路由任务，故只作对照，不单列深挖。

### 4.1 DeepSeek Super-agent 原型（最接近用户草图）

**事实（`docs/001-domain.md`、`docs/003-execution.md`、`docs/007-architecture.md`）：**

- 核心对象不是「一个叫 Task 的工具」，而是领域模型：`Trigger` → `Eval` → `Ticket`（带不可变 `Mandate`）→ `Assignment` → 域外的 `Executor`。
- **Ticket 是授权工作的业务对象**，有自己的状态，不跟随 Executor Session 的状态。一个 Ticket 在生命周期里可以有多个 Assignment。
- **Assignment 是 Ticket 与某次 Executor 实例的绑定**。这正是「任务→worker 映射」的显式化。
- 主 Session（文档中文：主 Session；代码/提示词里称 `orchestrator`）负责评估、接单、调度和回复；Executor Session（`worker-<ticket id>`）在以 Ticket 短名命名的目录里干活。
- 人在 Ticket 已订阅的 Thread 上跟进时，**不必再走 Eval**，消息扇出到原 Ticket；人明确停止后不再接收。只为上下文而跟随的 Thread **不会**恢复已结束的 Ticket，也没有跟进所有权。
- Ticket 结束后仍保留 Subscriptions，人后来在这些 Thread 上留言，可在同一 Mandate 下恢复，除非人已经停止它。
- 主机重启：正在跑的 Assignment 以 “host restarted” 结束，再按恢复说明启动新的 Assignment（先检查目录、git、GitHub，再考虑是否重复外部动作）。Session、目录、订阅和部分已存储工作可保留。
- 持久化是一个 SQLite：`<stateDir>/orchestrator.sqlite`，有 `ticket`、`thread`、`assignment` 相关字段、`effect` 队列、`outbox` 等。这是可检查的真实表，不是只靠模型记忆。
- 主 Session 工具是 `orchestrator_read` / `orchestrator_route` 等应用工具，用于读和路由，而不是用正则扫用户原话直接派工。
- 后台 shell 与 worker 是分层的：worker 预设会把前台 shell 在约 5 秒后转后台，以便 worker **自己的**下一轮还能收新消息。Shell job 完成可唤醒同一个 Executor；这不能替代 Ticket。
- 失败、取消、人工 Attention、以及「超出 Mandate 的请求交回主 Session」都有明确规则。Executor 决定自己 Threads 上的跟进是否仍在范围内；超出范围或属于别的 Ticket 的请求交还。主 Session 对这种跟进默认只在人要求停止时才另外介入。

**对 PalBot 的启发（推断）：** 用户说的「维护任务和子 Agent 的映射」「第二天精确调度回原 worker」，在概念上几乎就是 Ticket + Assignment，而不是「再做一个会自己长跑的主会话」。PalBot 不必搬来 Source / Policy / Mandate 这整套团队级授权模型。

**不宜照搬（建议）：** GitHub/飞书 Source、评估策略版本、PR 自动合并、多 Source 身份、无界增长的审计库，都超过个人秘书首版。原型自己也声明不是生产产品。

### 4.2 Claude Code：必须拆开的几层

**事实：** 官方总览明确反对把「能同时做几件事」看成单一 Task System。和 PalBot 最相关的分层是：

1. **Session 内 subagent**：隔离上下文、可并行、可后台；权限提示打到主会话；完成后以通知进入后续回合。**作用域是当前 session。** 适合「研究一下别把主对话撑爆」，不保证隔天仍是同一个 subagent 进程或同一段完整历史。
2. **Background session / agent view**：独立的完整会话，离开终端后继续，之后可以 attach。这更接近「有一个可回来的 worker 会话」，但 agent view 的默认输入是**新开 session**，跟进要人（或另一个协调层）明确指向已有行。
3. **Projects**：一个持续对话做协调，把相关后续交给已有 thread，短问题当场答。这是官方文本里最接近「秘书 + 任务映射 + 跨天」的产品行为。云端可在关机后继续；本机不行。
4. **Agent teams**：更重的多会话协作，实验中，恢复有已知问题。不适合 PalBot 首版模板。
5. **Background bash**：官方写明只跑一条 shell，不生成 agent。

**建议：** 用户把「现在的 Task System」比作 Claude Code，需要轻轻纠正两点：PalBot 的任务卡只是开发流程；Claude Code 自己也不是单一 Task System。若对标，应对标「Projects 的路由 + 可恢复 thread」，而不是只对标 `/tasks` 或 Agent 工具。

### 4.3 Hermes `delegate_task`

**事实（`tools/delegate_tool.py` 模块说明与工具描述字符串）：**

- 为子任务生成独立 `AIAgent`、新对话、自己的 `task_id` / terminal session / 文件缓存；父级只看到委派调用和最终摘要，看不到子级中间工具和推理。
- 顶层委派通常在后台跑，结果作为新消息在**父级回合之间**送达；工具说明要求父级不要轮询，做完不依赖子结果的事后结束回合。可用 `list` / `steer` / `stop` 控制仍在跑的子 Agent。
- 子 Agent 不知道父对话，必须把所需上下文经 `context` 传入。
- 明确的反例：「Durable work that must survive this session -> cronjob or terminal(background=True, notify=True)」；`/stop`、`/new` 或进程退出会打断正在跑的整棵子 Agent 树，并返回带部分输出的 `interrupted`。
- 子 Agent 不能向用户提问；也不能把「已上传成功」一类自评当已核实事实。
- 注册表用 `subagent_id`、`delegation_id`、`owner_agent_session_id` 做控制权校验，并处理压缩轮换后的 session 谱系。

**推断：** Hermes 把「当前会话里的并行/隔离推理」和「必须活过本会话的工作」分成两条路。这和 PalBot 已有的后台 Bash、以及用户要的跨天任务，正好是三层，不能合成一个工具。

### 4.4 OpenClaw：个人网关里的主会话 + 可生成的子会话

**事实：**

- 默认产品形态更接近「一个常驻 Gateway + 主/Home 会话」。新会话、群活动、子 Agent 结果、心跳都会汇总到主会话（`docs/concepts/main-session.md`）。
- 会话工具（`docs/concepts/session-tool.md`）包括 `sessions_spawn`、`sessions_yield`、`sessions_send`、`sessions_list` / `history` / `search`、`subagents` 等。
- `sessions_spawn`：为后台任务创建独立 session，默认隔离上下文；接受后返回 `runId` 和 `childSessionKey`，不等待结束。
- `sessions_yield`：结束当前回合，以便下一条消息可以是子 Agent 完成公告。这是「前台把控制权还回来」的显式动作。
- `sessions_send` 支持 `steer`（给正在跑的 run 加指导）、`followup`（另开一回合）、以及在 `sessions_yield` 暂停后 `resume`（保留任务身份和完成回传对象）。
- 会话默认可长期复用，也可配置按天或按空闲重置；重置后，旧会话上排队的系统通知会被丢弃，以免污到新会话第一条提示。
- **Gateway 重启：** 优雅停止会给每个正在跑的 root session 写标记；子 Agent **不会独立恢复**，由 root 收到一条恢复输入，再检查文件、进程、子 Agent 和外部动作。崩溃/SIGKILL 没有关机标记，启动时靠已持久化的非终态 run 身份恢复合格的 root。重启不能证明外部动作只发生一次。
- 后台 `exec` / `process` 是进程管理（`docs/gateway/background-process.md`），与子 Agent 会话分开；普通长命令默认只在内存里，跨 Gateway 重启要另开 durable process。

**推断：** OpenClaw 是个人 always-on 助手里，和 PalBot「一个秘书、多个入口、可派后台会话」最像的已有实现之一。它用 session / run 标识做编排，完成公告回到发起会话。若 PalBot 要跨天「同一个 worker」，还需要自己决定：session 是否自动重置、重启后是否只恢复 root、以及要不要另做比 session 更稳定的 Task 记录（OpenClaw 的 task 身份出现在 spawn/resume 路径里，但并不等于 DeepSeek 那种独立 Ticket 域模型）。

### 4.5 Codex：持久 thread + 外部化项目记忆

**事实：** 产品层把长期工作组织成可并行、可恢复的 thread，并用 Automations 让已有 thread 在之后自己醒来。开发者文章强调把规格、计划、状态写成模型可反复读的 Markdown，作为 durable project memory。SDK 层有明确的 `thread` id 与 `thread_resume`。

**推断：** 「跨天继续」在 Codex 实践里，常常等于「thread 记录还在 + 仓库/文档还在」，而不是「同一个进程一直活着」。这与 DeepSeek「Ticket 状态独立于 Session」是同一类教训。

**建议：** PalBot 若做长期任务，应一开始就把任务说明、进度、工件路径写成可检查的记录，即使首版 worker 还保留对话历史。只靠模型上下文跨天，成本和遗忘风险都会上升。

## 5. 必须分清的概念

下列区分是后续方案比较的前提，不是实施细节。

### 5.1 异步 I/O ≠ 前台可交互 ≠ 异步 Agent

- **异步 I/O**：网络或磁盘不阻塞操作系统线程。PalBot 今天即使全是同步 SDK 调用，也可以把 shell 丢到后台进程。这解决不了「主 Agent 还在多轮工具循环里，用户新问题无法被立即回答」。
- **前台可交互**：用户发来与当前长工作无关的话，秘书能在合理时间内另开一轮回答，而不是只显示「已排队插话」，等到当前工具循环的边界或回合结束。
- **异步 Agent**：另有一个（可暂停、可恢复的）执行上下文在推进任务。它可能此刻并不占着一个操作系统进程。

### 5.2 Bash job 不是 worker

`run_shell` 转后台后，得到的是一个进程编号、输出文件和完成通知。它没有自己的模型上下文，不能理解「第二天请按新要求改」，也不能被语义路由。Worker / 子 Agent 是带对话与工具循环的执行会话。后台 Bash 仍应保留，作为 worker 或前台内部的长命令机制。

### 5.3 Task、Run、Worker / Session

| 概念 | 含义 | 跨天是否必须活着 |
| --- | --- | --- |
| Task | 长期业务对象：目标、状态、授权范围、关联入口、绑定的执行上下文 | 记录必须落盘；不必是进程 |
| Run / Assignment | 一次具体执行：开始、结束、退出原因、本轮输入 | 结束后只留记录 |
| Worker / Session | 某次或某一系列执所使用的模型历史与工作目录 | 进程可以死；会话文件或摘要可以留 |

用户说的「任务→worker 映射」，应对齐 Task 到 Session（或到可再创建的 Session 模板），而不是对齐「当前还在跑的 PID」。

### 5.4 跨天跟进不要求进程永远活着

Muse / Grok Bot 宣传「关掉应用后还在工作」，那是因为它们有云端计算机。PalBot 当前定位是家里 Mac 上的本地进程（[决定 024](../decisions/024-单后端多入口与Telegram私聊.md)）：退出进程后，现有 `ShellJobs` 会被杀掉，也没有恢复后台任务的落盘设计。跨天继续更可行的定义是：**任务记录仍在，下次进程起来后能恢复或再派 worker，并把新要求接到同一 Task。** 若用户还要求「关机后仍继续跑」，那是另一项基础设施决策（本机常驻、另外的计算环境），超出本轮应先澄清的语义。

### 5.5 Resume 的几种语义，以及成本和正确性

| 恢复方式 | 优点 | 成本与风险 |
| --- | --- | --- |
| 完整模型历史原样接着聊 | 细节连续性最好 | 上下文与费用持续增长，压缩后仍可能偏题 |
| 摘要 + 任务日志 + 工件（文件、补丁、已打开的页面） | 重启友好，费用更可控 | 摘要可能丢约束；需把关键事实外置 |
| 只保留任务状态，新开空白 worker 再读任务文件 | 实现简单 | 「原 worker 记得我们昨天怎么取舍」的感觉弱 |
| 仅进程级续跑，不落盘 | 实现最少 | 与「隔天 / 重启后继续」不相容 |

**建议：** 「精准回到原 worker」应先定义为「回到同一 Task 及其约定的恢复策略」，再决定要不要保证同一段完整聊天历史。这是第 10 节要请用户看的分歧之一。

## 6. PalBot 现状：真实结构、可复用点、不变约束

### 6.1 现在是什么

**事实：**

- **唯一 Runtime、唯一主会话。** TUI 与 Telegram 只是入口，回合、工具、权限和历史都在同一个 `Runtime` 里，会话默认 `~/.palbot/main.jsonl`。进程用 `~/.palbot/palbot.lock` 互斥。[决定 024](../decisions/024-单后端多入口与Telegram私聊.md)，代码 `src/palbot/runtime.py`。
- **同一时刻只有一条回合线程。** `Runtime._run` 在唯一后台线程里取输入、开 `TurnControl`、调用 `agent_loop`。`busy` 的定义是「当前有 control，或输入队列非空」。
- **忙碌时用户消息会排队，但不是并行秘书回合。** `submit()` 把消息放入同一输入队列。CLI 和 TUI 会在各自界面提示，Telegram 不另发回执。模型要等到当前这批工具结果全部落盘后，才把插话合并进**同一主历史**继续本回合（`agent.py` 中说明：工具调用与结果之间不能插消息；若本回合已经只剩最终回答，插话留到下一回合）。因此：消息不会丢，但**不能在长工具循环进行时立刻另答一件无关的事**。这正是用户要解决的问题。
- **后台 Bash 已存在，且明确不做子 Agent。** [task-050](../tasks/task-050.md) / 决定 019：约 10 秒转后台，内存表，最多 32 个运行中任务，完成后用带标签的用户消息通知；空闲可自动开回合，连续唤醒上限 5 次；正式退出时杀掉进程；第一版不落盘恢复。完成通知入口预留了以后给子 Agent 复用，但机制本身不是 worker。
- **开发任务卡不是运行时任务系统。** `STATE.md` 与 `docs/tasks/` 是给开发者和编码代理用的卡片索引。它不能在运行中把「昨天那件事」调度到某个 worker。
- 现有日志（含未提交的 task-066）已能按 `turn_id` / `call_id` 串工具调用。还没有 `task_id` / `worker_session_id` / `run_id` 这些运行时任务字段。

### 6.2 哪些可复用，哪些不够

可复用：

- 完成通知收件箱、忙碌时注入 / 空闲时有限次唤醒、不要让模型轮询结束状态。
- 入口无关的审批与「通知送到最近在用的入口」。
- 中途正文 / 文件投递工具（决定 025、task-060/061），若规定「只有秘书对用户说话」，这些工具应留在前台，不要默认给 worker。
- 后台 Bash 作为长命令机制，给未来的 worker 或前台继续用。
- 会话 JSONL 落盘、权限模式、沙箱、日志脱敏。

明显不够：

- 没有第二套可并行的 agent loop / worker session。
- 没有运行时 Task 记录，也没有任务→session 映射表。
- 插话仍进入主会话同一条历史，长任务会污染秘书上下文，也会拖住秘书。
- `ShellJobs` 退出即无，不能承担跨天任务。
- 单一 `history` 若直接给 worker 用，会破坏「主会话仍唯一、对用户只有一个秘书记忆」的产品承诺，也会把 worker 的中间过程写进用户主对话。

### 6.3 哪些像是应保持的约束，哪些要和用户再确认

**建议视为仍然有效、但要把范围说清楚的约束：**

- 对用户而言，仍只有一个秘书、一份主对话。TUI 与 Telegram 继续共享这个前台，不按渠道再造一个人格。
- 保持轻量，不上企业队列、DAG 编排或独立微服务集群。
- 文档（任务卡、决定、调研）随设计推进更新；guide 仍可等产品更成熟。
- 代码实现若进入开发，按用户 2026-11-17 的要求交给 Codex；本文件只做调研。

**需要和用户重新讨论的，不是对 024 的偷偷推翻，而是一次范围澄清：** 「唯一主会话」应继续约束**面向用户的秘书记忆**；若要前台随时可聊，worker 几乎必须有**单独的执行会话/历史**，否则长任务仍会占住同一条 loop，或把中间过程写进主对话。这是第 10 节的架构分歧，不是已经批准的改动。

## 7. 时序场景与权责

下面用 PalBot 的具体说法举例。图为文本 mermaid，不是图像。

### 7.1 目标时序（建议中的产品行为，不是现有实现）

场景：用户先说「A：根据官方文档写一篇 PalBot 日志排障说明，可能要读好几页」；秘书确认并交给 worker；用户马上问「B：晚上吃什么」；用户又补充「A 先只写搜索和网页读取这两段」；worker 完成时用户正聊晚饭；第二天用户说「把故障排查那节也补上」；期间 PalBot 进程重启过。

```mermaid
sequenceDiagram
    actor User
    participant Secretary as 前台秘书主会话
    participant Tasks as 任务表(可校验)
    participant Worker as Worker会话或一次Run
    User->>Secretary: 任务A（写日志排障说明）
    Secretary->>Tasks: 创建 Task-A 并记录绑定
    Secretary->>Worker: 委派 Run-1（目标、约束、工作目录）
    Secretary-->>User: 已接手A，可继续说别的
    User->>Secretary: 任务B（晚上吃什么）
    Secretary-->>User: 直接回答B（不进 Worker）
    User->>Secretary: 改A：先只写搜索和读取
    Secretary->>Tasks: 查到 Task-A
    Secretary->>Worker: 把补充作为同一Task的输入
    Note over Worker: 若正在跑，则steer或排队；结束后再开Run
    Worker-->>Secretary: Run-1 完成（正文/工件路径/摘要）
    Note over Secretary: 若正在回答B，先结束本轮，再报告A<br/>不抢当前答复
    Secretary-->>User: A 已完成，并给出结果位置
    Note over Tasks,Worker: 进程重启：进程与未落盘Bash结束<br/>Task-A 记录仍在
    User->>Secretary: 第二天：给A补故障排查
    Secretary->>Tasks: 仍路由到 Task-A
    Secretary->>Worker: 按恢复策略继续（同一会话或新Run+任务文件）
    Worker-->>Secretary: Run-2 完成
    Secretary-->>User: 补丁已写好
```

任务状态可以很轻：

```mermaid
stateDiagram-v2
    [*] --> Open: 秘书创建Task
    Open --> Running: 派出Run/Worker
    Running --> Running: 用户补充或steer
    Running --> Waiting: Run结束但任务未关闭
    Waiting --> Running: 第二天继续或重启后再派
    Running --> Blocked: 需要审批或人工决定
    Blocked --> Running: 用户批准或回答
    Running --> Done: 秘书或用户确认完成
    Running --> Cancelled: 用户取消
    Waiting --> Done: 用户确认可以结束
    Done --> Running: 用户明确再打开
```

### 7.2 今天实际会发生什么（事实）

同一例子里，若秘书自己用多轮 `web_fetch` 和写文件来做 A，则：

- 用户发 B 会看到「已排队插话」，但要等到 A 的当前工具批次结束，B 才会进入**同一**主历史；
- A 的中间抓取结果也会留在主会话里，第二天的「只是问一句晚饭」仍可能带着那一大段上下文；
- 若 A 里有一条超过 10 秒的 shell，进程可转后台，但秘书只要还在继续调工具，前台就仍忙；
- 退出 PalBot 后，后台 shell 被杀掉，没有任务对象可在第二天自动接上。

### 7.3 权责与边界（建议，供方案比较）

- **路由歧义：** 先查可校验的任务表（进行中 / 最近完成、标题、用户是否点名）。只有一条高置信匹配则交给它；多条或零条时，秘书应问一句，而不是用正则/关键词硬猜，也不是把新要求默默开成无关的新任务。LLM 负责语义理解，写入和匹配必须以表里的 `task_id` 为准。
- **用户纠正：** 「不是那个，是昨天写说明的那个」应更正映射并留下记录，而不是让两个 worker 同时各写一份。
- **取消：** 取消的是 Task 还是当前 Run，必须说清楚。首版建议：取消 Task 则停止其当前 Run，并拒绝再自动唤醒；已写出的文件不自动回滚，由秘书说明现状。
- **并发：** 同一 Task / 同一 worker 上的 Run 串行。不同 Task 是否并行是产品决策；首版更稳妥的是先只允许一个活动 worker，避免抢同一工作区文件。若以后并行，需要工作目录隔离或文件所有权约定。共享工作区冲突不能只靠模型自觉。
- **审批：** worker 若触发需批准的工具，批准请求应回到用户当前入口（沿用「最近在用的入口」）。批准结果交回那个 Run，不要另开一个互不相认的对话。worker 不应自己发明一套 Telegram 发送路径。
- **谁对用户说话：** 首版建议只有秘书向用户发消息。worker 默认没有 `send_user_message` / `send_user_file`。完成、失败、需要批准，都作为内部事件回到秘书，再由秘书组织措辞。避免两个角色同时在 Telegram 里抢答。
- **前台还做多少短工具：** 不要用固定秒数一刀切。建议原则：单次查询、读一个已给的链接、改一两处已知文件、或一条可转后台的 shell，前台可以直接做；需要多轮探索、会长时间占住工具循环、或需要隔离上下文以免污染主对话时，再委派。10 秒只是 Bash 让出前台的阈值，不是「该不该开 worker」的阈值。也不要让用户先按一排复杂按钮才能委派；由秘书判断，必要时用一句话确认。

## 8. 两种轻量候选（比较，不定案）

两者都假设：面向用户的秘书主会话仍只有一份；调度由 LLM 做语义判断，但任务映射是真实可检查的存储。都不需要 DAG 服务或企业队列。

### 候选 A：单前台调度 + 持久 Task 绑定可恢复 worker / session

- 创建 Task 时分配稳定 `task_id`，并绑定 `worker_session_id`（或等价会话路径）。
- 后续跟进优先打开同一 worker 会话（或在其结束后再派新 Run，但仍写入同一 Task）。
- 进程重启后，Task 与会话文件还在即可继续；正在跑的 Run 按「已中断，先检查工件再继续」恢复，而不是假设进程没死。
- 更接近 DeepSeek 的 Ticket + Assignment，以及 Claude Projects / OpenClaw 里「保留身份再 resume」的路径。
- **优点：** 最贴近「回到原 worker」；昨天的取舍还在对话里。
- **代价：** 要管理 worker 会话生命周期、压缩、残留历史和存储；实现和测试都重一些。

### 候选 B：按 Task 开临时 Run，主要靠任务记录恢复上下文

- Task 仍然持久（目标、状态、关键约束、工件路径、简短日志）。
- 每次执行是新的 worker Run / 短会话，启动时读取任务文件和必要工件，而不是默认装载完整旧历史。
- 更接近 Codex 文章中的 durable project memory，以及「跨天不等于同一段模型历史还在」。
- **优点：** 重启简单，费用更易封顶，实现面更小。
- **代价：** 「原 worker 记得我们怎么讨论的」较弱；若任务文件写得差，第二天容易丢约束。可通过可选地附上上一次摘要来补，但仍不是完整历史。

### 对照摘要

| 维度 | 候选 A | 候选 B |
| --- | --- | --- |
| 与用户原话的贴合 | 更高（同一 worker） | 需把「原 worker」解释成「原任务」 |
| 成本 | 随历史增长 | 更易控制 |
| 重启后正确性 | 依赖会话恢复策略 | 依赖任务文件质量 |
| 与现有 PalBot | 需新增会话存储，但主会话仍唯一 | 新增更少，但仍需并行/可让出的执行环 |
| 适合首版的部分 | 映射表、取消、完成唤醒都可以先做轻 | 若用户更在意成本与简单，可直接从 B 起步 |

**混合是可能的：** 任务表按 A，默认恢复策略按 B，仅为仍在进行、且会话还不太大的任务保留完整 worker 历史。这是实现细节，不必现在定。

无论 A 还是 B，前台都需要「把长工作放下后立即能开新回合」。这是 Runtime 层的共同前置，不是候选差异。

## 9. 分层最小阶段（研究建议，未定稿）

优先级按「先让前台空出来，再让任务找得回来」排列，而不是先做多 worker 平台。

### 第 0 步（建议先保留，不改代码）

- 先提交或继续使用中的日志增强（task-066）与现有后台 Bash，不阻塞本设计。
- 明确本调研 ≠ 开工。若要实施，再建实施卡并交给 Codex。

### 第 1 步：单 worker 委派 + 完成唤醒 + 取消

**建议列为首版必需：**

- 秘书可以把一项长工作交给一个 worker，然后立刻（在模型与网络延迟允许的范围内）回答无关的新消息。
- 有稳定 `task_id`，用户和日志都能引用。
- 完成 / 失败会唤醒秘书，且不打断秘书正在说出的话；当前回合结束后再报告。
- 用户可以取消。
- worker 默认不能直接给用户发消息；审批回到当前入口。
- 日志能串起 `task_id`、`run_id`、委派、唤醒、取消和失败分类。

**建议暂缓：** 多 worker 并行、agent team、主动盯着外部事件干活、定时任务、worker 自己再开一层复杂子 Agent 树、跨设备云执行。

### 第 2 步：可恢复映射（跨天、重启后）

- Task 记录落盘。
- 第二天的跟进能路由到同一 Task。
- 重启后不丢任务状态；对可能已发生的外部副作用先检查再继续。
- 在候选 A/B 中选定恢复策略。

### 第 3 步：有限并发与冲突

- 若第 1、2 步用得顺，再考虑两个 Task 并行。
- 先规定工作区隔离或「同时只允许一个写者」。
- 仍不必上通用队列中间件。

### 测试 / 验收场景（建议）

1. 委派 A 后立即问 B，秘书能回答 B，且 A 仍在推进。
2. 在 A 进行中修改 A，补充到达同一 Task，而不是另起无关任务。
3. A 完成时用户正在聊 B：先结束 B 的答复，再报告 A，不出现两段话对打。
4. 取消 A 后，不再出现 A 的完成唤醒，或唤醒里明确是「已取消」。
5. 路由歧义时询问用户。
6. 进程重启后，进行中的 Task 仍可被引用并继续（第 2 步）。
7. worker 触发审批时，当前入口能处理，结果回到原 Run。
8. 前台短工具（如一次 `web_search`）不必强制委派。

### 日志与隐私

- 最少字段：`task_id`、`run_id`、`worker_session_id`（如有）、路由结果（命中 / 询问 / 新建）、唤醒原因、取消、审批。
- worker 历史和任务文件可能含敏感内容，沿用现有脱敏与权限；不要把 worker 全文默认写进主会话或主日志。
- 预算：worker 会成倍消耗 token。首版应用活动 worker 数量上限（建议先为 1）和可见的失败/取消，而不是无限自动重试。

### 不能承诺的事

- 前台「随时秒回」不是硬实时：还受模型延迟、网络、审批等待影响。
- 本机进程退出后，未另做常驻基础设施就不能继续执行，只能恢复记录。
- 不能保证识别任务描述里夹带的任意秘密。

## 10. 请用户决定的 4 个真正分歧

下列问题无法仅靠再查源码得出答案。已经能核实的事实不再问一遍。

1. **「回到原 worker」是指完整会话历史，还是同一 Task 加可检查的任务记录 / 摘要 / 工件？** 这是候选 A 与 B 的核心差别，也直接决定费用和隔天正确性。
2. **是否接受：对用户仍只有一个秘书主会话，但 worker 使用单独的执行会话 / 历史？** 否则很难同时做到「主对话不被污染」和「长工作时仍能另答一件事」。这是对决定 024「唯一主会话」的范围澄清，不是默认推翻。
3. **谁可以向用户说话？** 首版建议只有秘书发消息，worker 只向秘书报告。若用户希望 worker 直接推完成通知，需要另定防抢答规则。
4. **关机或退出 PalBot 后，是否要求工作仍继续执行？** 若「是」，则超出「本地单进程 Runtime」的现有前提，要另谈常驻方式或外部执行环境。若「否」，跨天等于「记录可恢复」，与第 1 问一起就能定首版。

并发上限（先 1 个还是 2–3 个）可以在第 1 步之后按使用情况再定，不必现在作为架构前提。

## 11. 结论、不确定性与下一步

**结论（建议）：**

- 用户的架构直觉是对的：要前台随时可聊，就必须把长工作从秘书的唯一回合循环里拿出去，并用可校验的任务映射保证隔天还能接上。
- 现有开发任务卡和后台 Bash 都做不到这一点，但通知、审批、入口和日志都可以复用。
- 最值得学的不是把某个工具名叫 Task，而是 DeepSeek 把 Task 与 Assignment 分开、OpenClaw / Claude Projects / Codex 把身份与恢复做持久、以及各家都把「后台 shell」和「子 Agent」分开。
- 用轻量两阶段即可开始：先单 worker 委派与完成唤醒，再做可恢复映射。不必先做团队编排或定时系统。

**仍不确定：**

- Muse、Grok Bot、Manus Cue 的内部调度无法从公开材料核实。
- 「Astroptic」仍只是对 Anthropic 的读音推断。
- DeepSeek 文章里未在原型实现的部分，不以二次解读当作已实现。
- OpenClaw 与 Hermes 的部分路径非常深，本轮核对了文档与关键源码，但没有做运行时实验。
- PalBot 未提交的 task-066 不在本次代码改动范围内；其审查结论仍以当时记录为准。

**下一步（建议，待用户看完第 10 节再定）：** 不写实现代码。用户就 4 个分歧表态后，再写一页决定并拆实施任务卡，交给 Codex。

## 12. 来源

官方与产品页（2026-11-17 打开）：

- <https://github.com/deepseek-ai/dsh-superagent-prototype>
- <https://www.deepseek.com/en/harness/>
- <https://about.fb.com/news/2026/09/introducing-muse-personal-ai-agent/>
- <https://x.ai/news/introducing-grok-bot>
- <https://x.ai/bot>
- <https://code.claude.com/docs/en/sub-agents>
- <https://code.claude.com/docs/en/agents>
- <https://code.claude.com/docs/en/agent-view>
- <https://code.claude.com/docs/en/agent-teams>
- <https://code.claude.com/docs/en/claude-projects>
- <https://code.claude.com/docs/en/agent-sdk/subagents>
- <https://openai.com/index/introducing-the-codex-app/>
- <https://openai.com/index/codex-for-almost-everything/>
- <https://developers.openai.com/blog/run-long-horizon-tasks-with-codex>
- <https://openai.com/index/introducing-the-agents-api/>

旁证（不作为架构依据）：

- <https://www.infoworld.com/article/4228301/metas-ex-launches-agent-rival-to-metas-muse.html>

本地开源路径与 commit 见第 4 节。PalBot 主要核对：`src/palbot/runtime.py`、`src/palbot/agent.py`、`src/palbot/jobs.py`，以及决定 019、024 和 `STATE.md` 路线图。


## 13. 第二轮修订说明：来源怎么查、查了什么

用户在 2026-11-17 指出上一轮「从哪里调研的」交代不够清楚，并要求：先把 **我们 OSS 里高度相关的几个 bot** 对应上，再去网上读超级大厂（尤其 OpenAI、Anthropic、Google）关于异步 agent 的文章；目标不只是后台并行，而是完整的 **personal agent**：及时回复、记住用户很多东西、个性化回复，再加上长期工作。Grok Bot 是羡慕的闭源产品，只作体验参考，不猜内部实现。

「我们 OSS」不是泛泛的开源世界。PalBot `AGENTS.md` 写明本地参考在 **`/Users/zzp/zzp/oss-ref/`**，高度相关的项目才允许 clone 进去，且该目录只读。本轮先列出该目录的全部条目与当前 HEAD，再按与 personal agent 的真实相关度分层精读，而不是只重复上一轮已看过的五个实现。

本轮仍不写代码、不交 Codex 实施、不 commit / push，不启动 PalBot，不读真实 `.env` / 日志 / 会话。未提交的 task-066 与既有 067 文档、`assert/` 均未改业务代码。

### 13.1 来源账本（本轮实际打开的材料）

| 类别 | 做了什么 | 可信度 |
| --- | --- | --- |
| 本地 OSS | 列出 `/Users/zzp/zzp/oss-ref/` 全部 13 个目录，核对 `git remote` 与 `git log -1`；精读 OpenMausBot、Comma、Hermes 记忆、OpenClaw 记忆、Letta Code 核心记忆、DeepSeek 原型（沿用上一轮并复核路径）；对其余仓库读 README 并判断相关度，未假装深挖 | 一手源码/文档，版本钉死到 commit |
| 官方文章 | 用抓取工具直接读正文，不只看搜索摘要。OpenAI / Anthropic / Google 各有与本题直接相关的深度材料，见第 16 节 | 一手；日期以文首或文内刊出时间为准 |
| 上一轮 URL | 2026-11-17 17:48 后再核：DeepSeek 原型、Harness、Muse、Grok Bot、Claude Code agents/projects 均 HTTP 200。`https://openai.com/index/codex-for-almost-everything/` 本机 urllib 返回 403，随后用抓取工具再次读到正文，仍视为有效，但不把 403 解释成文章不存在 | 复核通过，附限制说明 |
| 既有 PalBot 调研 | 读了 `docs/research/agent-memory-references.md`（2026-11-12 备忘）。记忆原则与 Letta/Hermes/OpenClaw 分工此前已记下，本轮补的是源码级与官方文章级证据，而不是另起一套记忆方案 | 项目内已有共识，不是新发明 |
| 二手 | 仅在需要定向时使用；架构结论不以 InfoWorld 等报道为依据。OpenMausBot README 提到的「OpenAI dots」本轮未打开官方页，**不当作已核实产品** | 不升格为一手 |
| 明确不做 | 不推测 Grok Bot / Muse 内部调度；不把本助手的隐藏机制当证据；不把 A2A 协议当成运行时；不把 Responses `background` 模式当成持续任务系统 | — |

## 14. 「我们 OSS」完整名单与相关度

目录位置：`/Users/zzp/zzp/oss-ref/`（在 PalBot 仓库之外，只读）。2026-11-17 现场列出的条目、origin 与 HEAD 如下。

| 目录 | Origin | HEAD（短哈希与日期） | 与本题的相关度 | 本轮处理 |
| --- | --- | --- | --- | --- |
| `OpenMausBot` | https://github.com/milind-soni/OpenMausBot.git | `7117517`（2026-11-05） | **核心。** README 自称开源的 Grok Bot alternative，并对标 Meta Muse、Cue by Manus；有 bot/task、记忆、通知与主动例程 | 精读文档与关键模块路径 |
| `comma` | https://github.com/AFK-surf/Comma.git | `66ab3dc`（2026-10-27） | **核心。** 自称 sessionless personal agent；有 Router / Worker / 持久 Task，且明确 Task ≠ Session | 精读架构与后台执行文档 |
| `hermes-agent` | https://github.com/NousResearch/hermes-agent.git | `1fcc57e6`（2026-11-05） | **核心。** 用户长期视为优秀个人助手实现；有委派、记忆文件、cron | 上一轮已看委派；本轮补记忆 |
| `openclaw` | https://github.com/openclaw/openclaw.git | `f77032845`（2026-11-04） | **核心。** 个人网关 + 主会话 + 子会话 + 分层记忆与 dreaming | 上一轮已看会话工具；本轮补记忆 |
| `letta-code` | https://github.com/letta-ai/letta-code.git | `233c003`（2026-11-04） | **核心（记忆）。** PalBot 既有备忘已把它列为记忆实现的第一对照 | 本轮读核心记忆 skill 与 prompt 规则 |
| `dsh-superagent-prototype` | https://github.com/deepseek-ai/dsh-superagent-prototype.git | `8c32a9d`（2026-10-31） | **核心（任务映射）。** 研究原型，不是正式产品 | 上一轮已深挖，本轮复核路径 |
| `nanobot` | https://github.com/HKUDS/nanobot.git | `955b1ed`（2026-11-05） | **补充。** 有 personal agent 指南、cron、late-result 路由 | 读指南标题与定位，未做全仓架构深挖 |
| `open-duet` | https://github.com/Anil-matcha/open-duet.git | `601282f`（2026-11-05） | **补充。** 命名 AI 同事、工作区与例程，更偏团队工作区 | 只读 README，未深挖 |
| `pi` | https://github.com/earendil-works/pi.git | `d57c2d2`（2026-11-05） | **补充。** 会话 resume / fork / compaction，不是秘书路由系统 | 沿用既有调研，不重复展开 |
| `codex` | https://github.com/openai/codex.git | `529d965`（2026-11-05） | **补充。** 编码 agent 的持久 thread / resume，官方产品另有 automations 与 memory preview | 上一轮已看 SDK；本轮补官方文章 |
| `opencode` | https://github.com/sst/opencode.git | `893e8dc`（2026-11-05） | **较低。** 编码助手，后台作业与 PalBot 已有 Bash 调研更相关 | 本轮不深挖 |
| `deepseek-harness` | https://github.com/deepseek-ai/deepseek-harness.git | `fcc0ad4621`（2026-11-04） | **较低/支撑。** Super-agent 原型的运行底座，不是个人秘书产品 | 不单独当 personal agent 方案 |
| `sandbox-runtime` | https://github.com/anthropics/sandbox-runtime.git | `f7a0f19`（2026-11-09） | **不相关（本题）。** 沙箱运行时，不是 bot | 排除 |

**上一轮的主要遗漏（修正）：** 在「我们 OSS」已经放着 **OpenMausBot** 和 **Comma** 的情况下，第一轮几乎没有把它们当作与 Grok Bot / personal agent 最对口的开源对照。这不能用「时间不够」带过：用户说的「把我们 OSS 里高度相关的几个 bot 对应一下」，首先就应该从这份目录全名单开始。

## 15. OSS 逐项证据对照（本轮加深）

### 15.1 OpenMausBot：开源侧最接近「Grok Bot 那种体验」的对照

**事实（仓库 README 与文档，commit `7117517`）：**

- 自我定位：*The open-source Grok Bot alternative: your own team of AI bots, in a chat app.* 并写明是独立项目，受 Grok Bot 启发，也对标 Meta Muse、OpenAI dots、Cue by Manus；**不隶属于** xAI / Meta / OpenAI / Manus。
- 产品形态是「侧栏里每个 bot 都是真实 agent」，可有自己的个性、模型、电脑和已连接应用；像联系人一样对话，看它们工作，重要动作再批准。
- **记忆**（`docs/memory.md`）：默认在任务之间保留笔记，是运行 OpenMausBot 的那台电脑上的 Markdown 文件，而不是另存到别处。布局为 `~/.openmausbot/workspaces/<botId>/MEMORY.md` 加 `memory/<topic>.md`、`archive.md` 和按日日志。每轮只把 **`MEMORY.md` 的前 200 行或 24 KB（先到为准）** 注入系统提示；主题文件和日志不自动装入，由 bot 按需读取。写盘权限 `0600`，原子写入，疑似密钥会在落盘前替换成 `«redacted N chars»`。用户可在界面里编辑、查看加载预算、查看变更日志并一键撤销。有「让该 bot 使用记忆」开关。
- **通知与主动性**（`docs/notification-and-proactivity-qa.md`）：**主动性必须是显式触发**（Auto 模式继续当前任务、Routine、Webhook），「不增加会凭空发明工作或在没有这些路径时发消息的后台轮询」。通知由 harness 统一管：需要批准/提问、需要人手接管、有非空结果时的完成、例程失败。每条通知带 **bot ID 和精确的 task thread ID**；点击必须切到那个 bot **并且切到那个 task**，打开当时碰巧在看的任务算失败。窗口已聚焦时抑制桌面通知。
- 相关实现路径包括：`server/memory-store.ts`、`server/memory-upkeep.ts`、`server/memory-journal.ts`、`server/notify.test.ts`。

**对 PalBot 可借鉴：** 「完成通知要点到具体任务」；记忆用小预算文件而不是把全部笔记塞进提示词；主动性默认克制、必须有可见触发。这些都正好对着用户要的及时回复、记住很多东西、又不要吵。

**不可照搬：** 多 bot 团队、每 bot 一台云电脑、完整例程/webhook 平台、移动端推送，都远超 M1 Pro 16GB 个人项目的首版预算。也不能因为它对标 Grok Bot，就把 Grok Bot 的未公开内部当成已经在这个仓库里实现了。

### 15.2 Comma：个人 agent 里把 Task 和 Session 分开写得最清楚的对照

**事实（`docs/architecture/DOMAIN_CONCEPTS.md`、`docs/salix/tasks-background-execution.md`、`docs/agent-runtime.md`，commit `66ab3dc`）：**

- README 定位：*The sessionless, relentless personal agent.* 工作、记忆和上下文在电脑、手机和云环境之间连续；把目标拆成 Tasks，用 agentic loop 做完。
- 领域表写明：**Agent Task 是持久的被委派工作，由 `agent_task` Conversation 表示，它不是 Runtime Session。** Task 生命周期由 `Conversation.status` 拥有；**Session 终止并不等于 Task 完成。**
- 后台执行文档写明：**每个 Task 有一个 Worker；Router 负责委派并拥有状态；Worker 发布消息。** Worker 的提问卡到达 Router，Router 在等人回答时把 Task 设为 `escalated`，恢复工作后再设为 `active`。消息不会自动重开 Task。
- `docs/agent-runtime.md`：**Agent 拥有身份、配置和 station 绑定；Session 拥有历史和控制状态。不要把活着的进程或 connector-run ID 当成稳定的 Agent 身份。** Router 协调意图并委派普通 Worker Task。规范 Router 在通用 `wait_for` 里可以把位置让给排队的人类请求；正在跑的异步工具并不占用那个位置，其持久调用记录在让出后仍在。
- 这也是一个很重的系统（Salix、Station/VMM、Loop Task、大量守卫和形式化材料）。文档本身已经是生产级产品模型，不是一份可抄到 PalBot 的最小实现。

**对 PalBot 可借鉴：** 这是开源里对「任务→worker 映射、任务活得比一次 session 更久、秘书（Router）不因 worker 忙着就丢掉用户插话」写得最硬的一组规则，比「工具名叫 Task」有用得多。它独立印证了上一轮的概念三分法。

**不可照搬：** VMM / Cloud VM、Station、Loop、IFC、多渠道卡片和整套 Salix 控制面。对个人 PalBot，应只借用概念和少量不变量，而不是移植这个产品。

### 15.3 Hermes 记忆：更接近第一版的个人笔记

**事实（`tools/memory_tool_store.py`，commit `1fcc57e6`；中文文档 `website/i18n/zh-Hans/docusaurus-plugin-content-docs/current/user-guide/features/memory.md`）：**

- 模块说明写的是「有界、文件支撑的策展记忆（MEMORY.md / USER.md）」。
- `MemoryStore.__init__` 默认 **`memory_char_limit=2200`，`user_char_limit=1375`**（约在该文件第 188 行）。会话开始时加载这两个文件，作为冻结进系统提示的快照。
- 文档把 `memory` 与 `user` 分成两个目标：前者是 agent 的个人笔记，后者是用户档案；并区分该主动保存什么、该跳过什么、满了怎么处理、以及 `session_search` 与 memory 的差别。记忆不是把整段聊天记录当档案。

这与 PalBot 既有备忘 `agent-memory-references.md` 一致，本轮用源码行号钉死了容量上限。委派工具上一轮已说明：必须活过本会话的工作不要只靠 `delegate_task`。

### 15.4 OpenClaw 记忆：分层、来源、压缩前冲刷、dreaming

**事实（`docs/concepts/memory.md`、`docs/concepts/memory-architecture.md`，commit `f77032845`）：**

- 四个相关文件：`USER.md`（稳定偏好与关系，单独小预算）、`MEMORY.md`（长期、非档案事实与决定）、按日的 `memory/YYYY-MM-DD.md`（工作层，默认不整份注入每轮）、可选 `DREAMS.md`（整理记录，供人看）。
- 明确：`MEMORY.md` 不是原始逐字稿、不是每日流水、也不是穷尽档案。日笔记里有用的内容由默认 dreaming 提炼进 `MEMORY.md`。
- 压缩前有一次静默的 memory flush，提醒模型先把重要上下文写到耐久记忆；这次整理对话是私有副本，不会出现在之后的用户可见回合里。
- Dreaming 默认开启，走定时整理，有评分/频率/多样性门槛，并有污点门（不信任或系统派生的候选不得进入巩固提示）。这是后台整理，不是前台聊天的一部分。
- 架构文档还有「两条召回路」：一条始终开启、零次模型调用；一条才升级。另有项目范围记忆和「前瞻意图」（standing intents）。

**可借鉴：** 偏好与事实分层、注入要小、任务过程写在日笔记/任务文件而不是全部写进用户档案、压缩前先落记忆、整理放后台。  
**不可首版照搬：** 完整 dreaming 管道、污点门与 wiki 层对第一版过重；既有备忘已建议 Hermes/OpenClaw 的简单模式先做。

### 15.5 Letta Code：核心记忆就是被修订的提示词，不是日志

**事实（`src/skills/builtin/maintaining-core-memory/SKILL.md`，commit `233c003`）：**

- 核心记忆是 agent 系统提示里可编辑的部分。每一次改动都应视为**修订提示词，而不是往日志里追加**：「通常是锐化、合并或替换已有原则，只有现有原则吸收不了时才新增。」
- `$MEMORY_DIR` 根目录的 Markdown 编进系统提示：除 `MEMORY.md` 外的根文件（如 `human.md`、`persona.md`）按文件名排序，再跟根 `MEMORY.md`；其余目录以 deferred-memory 索引形式存在，按需打开。

这与 Anthropic「顶层必须小、错误笔记会污染之后每一次会话」完全同向。PalBot 若做记忆，第一版更该学「少而可改、可被用户看见和删除」，而不是先上 MemFS / Cloud / 全套 dreaming。

### 15.6 其余补充项（诚实边界）

- **DeepSeek 原型：** 上一轮结论维持，路径与 commit 复核无误。它强在 Ticket / Assignment，弱在不是面向个人日常记忆的产品。
- **nanobot：** 有 `docs/guides/build-a-personal-ai-agent.md`，以及 commit 信息里的 durable late-result 路由。本轮确认它与个人 agent 有关，但没有把它的运行时逐模块拆完，**不把未读部分写进方案**。
- **open-duet / pi / Codex 本地树 / OpenCode / deepseek-harness：** 见第 14 节相关度。它们可以在具体子问题上参考，但不是这次「完整 personal agent」的第一对照。

## 16. OpenAI、Anthropic、Google 官方材料对照

每条都直接读过正文。表格回答「它到底支持什么论证、不支持什么论证」。

### 16.1 Anthropic

| 标题 | 日期 | 链接 | 支持什么 | 不支持什么 |
| --- | --- | --- | --- | --- |
| Building always-on agents | 文内无更精确日刊，2026-11-17 访问；作者 William Hu | https://claude.com/resources/articles/building-always-on-agents | **Always-on 是用户体验，不是进程一直醒着。** 大部分时间在睡，被事件叫醒，跑完一个 run，把该留的写下来再睡。五个原语：事件收件箱、定时器、记忆、权限、发件箱。记忆应分开存：用户指令、用户笔记、已对用户说过的话、**任务进度**；每类都有「开场只加载索引/小文件、细节按需读」的建议。只存查不到的东西，能指向外部系统就存指针。收件箱应是真相来源，同一 inbox 同时只有一个 active worker。主动性靠定时器（跟进或日程），定时器到期后是往 inbox 塞事件，而不是直接开跑。Outbox 用来控制对用户说话的节奏，建议先安静，再慢慢争取注意力。权限上，无人值守运行风险最大， deferred tool call 可以结束当前 run、等人批准后再用新 run 恢复 | 不是 PalBot 实现说明书，也没有规定必须用某个队列产品。它不证明「一直推理」才叫 always-on |
| The components of agent memory | 2026-11-06，Lance Martin | https://www.anthropic.com/research/components-of-agent-memory | **记忆 ≠ 压缩 ≠ 改权重 ≠ 单次对话内学习。** 记忆是对「未来用得上什么」的预测。顶层注入必须小，错误笔记会进入以后每次会话。Dreaming / sleep-time 用来事后纠错、建索引、提升重要笔记；什么时候当场写、什么时候后台整理，文中仍是未决问题 | 不是可抄代码。也不是「把所有聊天都向量化就等于记住了用户」 |
| Effective harnesses for long-running agents | 2025-11-26，Justin Young | https://www.anthropic.com/research/effective-harnesses-for-long-running-agents | 跨多个上下文窗口时，压缩不够。失败模式包括一次想做太多、以及后来的实例看到有进展就宣布完工。他们用 initializer + 后续增量 agent，把进度写到 `claude-progress.txt`、功能清单和 git，让下一次会话靠**工件**而不是完整旧窗口接着做。文内脚注：这里的「两个 agent」其实只是初始用户提示不同，系统提示和工具可以相同 | 这是长程编码实验，不是个人秘书产品设计。不能由此推出 PalBot 必须上多 agent 团队 |
| Effective context engineering for AI agents | 2025-09-29 | https://www.anthropic.com/research/effective-context-engineering-for-ai-agents | 上下文是有限注意力预算，有 context rot。长程手段包括压缩、结构化笔记、多 agent。原则是找到尽可能小的高信号 token 集 | 不等于「记忆系统」；压缩解决的是同一段对话如何继续 |
| How we built our multi-agent research system | 约 2025-06 发表的工程文，2026-11-17 再打开 | https://www.anthropic.com/research/multi-agent-research-system | 研究场景下 orchestrator-worker 并行检索有效；Lead 要把计划写入 Memory，因为窗口截断后计划不能丢。早期失败包括简单问题派出太多子 agent | **并行研究 ≠ 跨天个人任务系统。** 不能把它当成 PalBot 秘书架构的默认形态 |

### 16.2 OpenAI

| 标题 | 日期 | 链接 | 支持什么 | 不支持什么 |
| --- | --- | --- | --- | --- |
| Dreaming: Better memory for a more helpful ChatGPT | 2026-06-04 | https://openai.com/index/chatgpt-memory-dreaming/ | 产品层把「记住偏好、项目和约束，让以后的对话不必从零开始」当作记忆目标。只靠对话中的显式 “remember …” 不够，也容易过时。Dreaming 是**后台整理**，从许多对话里合成当前记忆，并强调要随时间失效（例如旅行已经结束）。用户可在记忆摘要页查看、修改、规定什么时候该提起什么话题。评估包括：只说一次就能带走、遵守偏好与约束、时间流逝后答案仍然对 | 这是 ChatGPT 产品记忆，**未公开内部存储与检索实现**，不能当 PalBot 的架构图。大规模 dreaming 的算力成本也不适合直接搬到本机 16GB |
| Context Engineering for Personalization（Cookbook） | 文内为 Agents SDK 示例，2026-11-17 访问 | https://developers.openai.com/cookbook/examples/agents_sdk/context_personalization | 给出可落地的轻量模式：结构化状态 + 会话中提炼笔记 + 结束时合并到全局笔记（去重、冲突、遗忘）+ 下次开跑再注入。明确写了 consolidation 是最容易出错的一步，遗忘不是 bug | 这是示例，不是平台保证。不要把它理解成必须上托管 Memory API |
| Background mode（Responses API 文档） | 2026-11-17 访问 | https://developers.openai.com/api/docs/guides/background | 让**一次模型响应**在服务端异步跑完（可数分钟），客户端轮询或断线后续传，避免超时 | **这不是持续任务系统，也不是前台秘书+worker。** 它解决的是单次 completion 太长，不解决「隔天回到同一项工作、记住用户、个性化」 |
| The next evolution of the Agents SDK | 2026-04-15 | https://openai.com/index/the-next-evolution-of-the-agents-sdk/ | SDK 把 harness 与 compute 分开，状态外置后沙箱丢失可用快照恢复，从而谈 durable execution；并提到可配置 memory、子 agent 路由到隔离环境 | 这是开发者基础设施，默认很重（多种云沙箱）。durable execution ≠ 已经有一个 personal agent 产品 |
| Introducing the Agents API | 2026-09-10 | https://openai.com/index/introducing-the-agents-api/ | 托管 Codex 同款 harness，强调长会话压缩和并行 subagents，工作可跨小时 | 托管 API，不是本地 PalBot 方案；subagents 主要服务一次复杂任务，不自动等于跨天 Task |
| Codex for (almost) everything | 2026-04-16；本轮再次抓取到正文 | https://openai.com/index/codex-for-almost-everything/ | Automations 可复用已有 thread，在数天或数周上自己醒来继续；memory preview 记偏好、纠正和收集成本高的信息；也可主动建议接下来做什么 | 面向 Codex 桌面工作流，不是个人秘书的完整设计；内部如何路由未公开 |

另：Agents SDK「Running agents」文档区分 `result.history`、应用自己管的 `session`、Conversations API、`previous_response_id`，并强调**批准是暂停的 run，不是新开一轮**。这与「会话状态」和「跨会话记忆」不是同一层。

### 16.3 Google

| 标题 | 日期 | 链接 | 支持什么 | 不支持什么 |
| --- | --- | --- | --- | --- |
| Build Long-running AI agents that pause, resume, and never lose context with ADK | 2026-05-12 | https://developers.googleblog.com/en/build-long-running-ai-agents-that-pause-resume-and-never-lose-context-with-adk/ | 真实工作常有大量**空闲等待**（等人签字、等物流），状态聊天机器人扛不住。应把状态做成显式、耐久、与原始聊天记录解耦；用事件把 agent 唤醒，而不是轮询或堵住线程。文中把三项架构转变之一写成 “Durable memory schemas instead of dumping raw JSON into a vector database”（这是教程里的对比建议，不是禁令式表述）。空闲期可以休眠（甚至 scale-to-zero） | 教程偏企业入职流程和 Cloud 运行时，不是个人电脑上的秘书。不能据此要求 PalBot 上 Agent Runtime |
| Remember this: Agent state and memory with ADK | 2025-08-01 | https://cloud.google.com/blog/topics/developers-practitioners/remember-this-agent-state-and-memory-with-adk | **Session 内状态（scratchpad）与跨会话长期记忆必须分开。** 默认内存会话在进程重启后消失；生产要把 session 存到外部数据库。长期记忆若直接回放全部旧对话，会淹没模型。Vertex Memory Bank 用模型抽取关键信息再检索；`user:` / `app:` 前缀只适合少量简单设置 | Memory Bank 是托管服务。关键字检索整段旧会话，文中自己也说不适合生产规模 |
| Architect a personalized multi-agent system with long-term memory | 2026-03-31 | https://cloud.google.com/blog/topics/developers-practitioners/multi-agent-architecture-and-long-term-memory-with-adk-mcp-and-cloud-run | 再次强调：换一个 session ID 会重置工作状态；跨会话的风格偏好走 Memory Bank。短时状态与长期偏好不是同一个桶 | 这是 Cloud 示例应用，不是个人 PalBot 的必选架构 |
| Announcing the Agent2Agent Protocol (A2A) | 2025-04-09 | https://developers.googleblog.com/a2a-a-new-era-of-agent-interoperability/ | A2A 是**不同框架的 agent 之间如何互操作的协议** | **协议不是运行时，更不是任务系统或记忆系统。** PalBot 首版若只有一个秘书，不必先接入 A2A |

### 16.4 必须分开的三组概念（官方材料合力支持）

1. **一次模型后台响应**（OpenAI Responses `background=true`）≠ **持续任务系统**（Task 记录 + 可唤醒的 run）。
2. **协议**（A2A、MCP）≠ **运行时**（谁调度、谁落盘、谁对用户说话）。
3. **Session / 短时状态** ≠ **跨会话记忆** ≠ **任务进度**。Anthropic always-on 文把「任务进度」单列；Google ADK 把 session state 与 Memory Bank 分开；OpenClaw / Hermes 把 `USER.md` 与 `MEMORY.md` 分开。**不要把任务状态写成用户偏好，也不要把向量数据库直接等于记忆，更不要把 always-on 理解成不停推理。**

## 17. 对照 PalBot：已经有什么、还缺什么

以用户要的四件事来映射，而不是再堆名词。PalBot 事实仍以 HEAD `3ede54f` 及既有决定为准；记忆相关以 `docs/research/agent-memory-references.md` 为准。

| 用户体验 | PalBot 现在 | 缺口 | 轻量方向（建议，未定案） |
| --- | --- | --- | --- |
| 1. 及时回复；前台不被长工作占死 | 忙碌时可插话排队，但插话进入**同一**主历史，且要等当前工具批次结束；后台 Bash 只让出命令，不让出秘书回合 | 没有可并行的 worker 执行环；长任务会拖住也能污染主对话 | 秘书主会话保持唯一；长工作放到独立执行上下文；完成后再回流。体验目标就是你刚才测到的「调研时仍能被搭话」 |
| 2. 长期任务身份、跟进、完成回流 | 开发任务卡不是运行时任务；`ShellJobs` 退出即无；通知机制可复用 | 没有 `task_id`、没有任务→worker 映射、没有「点开这条通知就回到那项任务」 | 先做一张很轻的任务表 + 完成/失败唤醒；通知必须带任务编号。不必先做 Comma 那套 Salix |
| 3. 记住很多东西：写什么、何时写、来源、冲突、遗忘 | 只有主会话 JSONL；审批记忆不是个人记忆；没有 USER/MEMORY 文件，也没有遗忘/更正入口 | 跨会话会忘；也还没有「偏好 / 事实 / 任务状态」分桶 | 第一版对齐 Hermes：两个有预算的文件 + 可看见、可改、可删；任务进度另写，不进用户偏好。Dreaming 往后放 |
| 4. 个性化回复，但不是把所有记忆全塞进提示词 | 尚无策展后的偏好注入 | 没有「开场只带小而准的用户模型」 | 只注入小预算的 `USER.md` / 等价物，其余按需检索或读取。这正是个性化，而不是更长的上下文 |
| 5. 主动性、通知时机、权限和花费 | 后台命令完成可有限次唤醒；没有例程心跳 | 若过早做主动，容易吵、也容易费钱 | 按 OpenMausBot / Anthropic：主动必须显式触发；先安静；通知要能回到具体任务。定时任务仍可独立后做 |
| 6. 跨天与重启 | 会话历史可落盘；后台进程退出即停 | 没有任务记录恢复；没有「先检查再继续」的 run 恢复 | 先保证记录还在，进程不必一直活着。关机后仍要继续跑，是另一项基础设施，不要偷偷当作已承诺 |
| 7. 工具执行与后台 Bash 的边界 | 10 秒转后台的 Bash 已可用 | 容易把 Bash、一次性子 agent、长期 Task 混成一个按钮 | 短操作前台做；一条长命令走 Bash；需要连续判断或多工具的工作再委派 worker |

## 18. 「Personal agent 还要怎么做」：机制、理由、最小顺序

下面是研究建议，**不是实施批准**，也不是已经选定的架构。

**机制上，一个对得起「及时、记得住、个性化、能跟进长期工作」的个人秘书，至少有四层，而且不要并成一层：**

1. **前台循环**：永远代表「现在这个人正在和我说话」。它必须能在 worker 忙碌时另开一轮回答。理由：你要的体验已经在这次对话里被测到了；官方 always-on 文也把「事件进来后尽快被处理，且不要两个 worker 抢同一个 inbox」写成原语。
2. **任务层**：用可检查的 `task_id` 记住「那件还没做完的事」、它绑了谁、做到哪、结果放哪。理由：Comma 和 DeepSeek 都把 Task 写成比 Session / 进程更稳的对象；隔天说「继续昨天那个」先找 Task，再恢复或再派 worker。
3. **记忆层**：只把对未来有用的偏好、约束、关于你的稳定事实写到会话外面，并且允许你改正和删除。理由：三家官方和 Hermes/OpenClaw/Letta 都反对「全量回放」或「只会记一句 remember」。任务状态不要写进偏好文件，否则「正在写那篇说明」会变成一种错误的人格记忆。
4. **个性化注入**：每轮只带一小份高信号用户模型，需要细节再去读。理由：上下文有 rot；Anthropic 和 OpenMausBot 都给顶层设了硬预算。个性化来自**选对的那几条**，不是来自记得更多。

**Always-on 的正确含义**（官方原文支持）：对你来说它一直在；对系统来说它大部分时间在睡，被消息、完成事件或（以后才做的）显式定时器叫醒。这不是不停推理，也不是必须上一套云电脑。

**建议的最小顺序（按收益，照顾 M1 Pro 16GB 和低预算）：**

1. 先把「长工作时前台仍能聊」做对——这是体验门槛，也是你已经在用的检验标准。
2. 再加很轻的任务身份、取消、完成回流和可引用的任务编号；通知要能回到那项任务。
3. 然后做最小记忆（可见、可改、可删的用户偏好/事实文件，小预算注入），并与任务状态分开放。此时个性化才会开始像「记得你」，而不是「这轮聊天还没忘」。
4. 上下文压缩单独做，不要和记忆做一张含糊的卡（这点既有备忘已经说清）。
5. 主动性、例程、dreaming、多 worker 并行都往后。先安静、先可信，再考虑主动提醒。

Grok Bot 仍然是体验参照：随时能聊、记得你、长任务有人跟、做完或要批准再出现。内部实现不猜；开源里更该看 OpenMausBot 的通知/记忆预算，以及 Comma 把 Task 从 Session 里拆出来的做法，再用 Hermes 那样的小文件记忆做第一版。

## 19. 上一轮哪些被确认、哪些被修正

**确认（仍成立）：**

- PalBot 的 `docs/tasks/` 不是运行时 Task System；`ShellJobs` 不是 worker；插话不等于前台可并行回答另一件事。
- 应区分 Task / Run / Worker-Session；跨天不要求进程一直活着。
- DeepSeek 原型、Claude Code 分层（subagents ≠ Projects ≠ 后台 bash）、Hermes 委派活不过会话退出、OpenClaw 的 spawn/yield、Codex thread resume，这些判断在复核 URL 与本地 commit 后仍然成立。
- Muse、Grok Bot 官方页仍可打开；继续只写公开行为。
- 「Astroptic」仍无对得上的产品名，Anthropic 仍是最可能的所指；且 Anthropic 现在有一篇更直接的 always-on 文章，比只引用 Claude Code 文档更贴题。
- 候选 A/B、先单 worker 再可恢复映射、四道待讨论题，作为「后台任务+子 Agent」的讨论框架仍可用；本轮把它们放进更大的 personal agent 图里，而不是推翻。

**修正与补充：**

- **来源交代不够，本轮补上账本和目录全名单。** 这是用户质疑的核心，不是措辞问题。
- **遗漏了 OSS 里与 Grok Bot / personal agent 最对口的 OpenMausBot，以及把 Task≠Session 写得很硬的 Comma。** 上一轮把深挖集中在 Hermes 委派、OpenClaw 会话工具、DeepSeek、Claude、Codex，方向没错，但名单不完整。
- **遗漏了 PalBot 自己已经写下的记忆对照（Letta 优先，Hermes/OpenClaw 作简单第一版，Anthropic 2026-11-06 文为原则）。** 讨论「还要怎么做」时必须接上这份备忘，而不是好像记忆是全新题目。
- **官方文章上一轮偏产品介绍页，本轮补了真正讲机制的文章：** always-on 原语、记忆与 dreaming、长程 harness、Responses background 与 durable execution 的差别、ADK 的暂停恢复以及 session/memory 分层、A2A 只是协议。
- OpenAI Codex 文章本轮本机直连曾 403，已用抓取工具复核正文，不撤回引用，但记下访问限制。
- 上一轮「两种候选」仍然只覆盖任务/worker 层；完整 personal agent 还要加上记忆与个性化注入，且这两层可以、也建议比多 worker 平台更早以最小形式出现。

## 20. 本轮新增来源清单

官方文章与文档（均在 2026-11-17 打开并阅读正文）：

- https://claude.com/resources/articles/building-always-on-agents
- https://www.anthropic.com/research/components-of-agent-memory
- https://www.anthropic.com/research/effective-harnesses-for-long-running-agents
- https://www.anthropic.com/research/effective-context-engineering-for-ai-agents
- https://www.anthropic.com/research/multi-agent-research-system
- https://openai.com/index/chatgpt-memory-dreaming/
- https://developers.openai.com/cookbook/examples/agents_sdk/context_personalization
- https://developers.openai.com/api/docs/guides/background
- https://openai.com/index/the-next-evolution-of-the-agents-sdk/
- https://openai.com/index/introducing-the-agents-api/
- https://openai.com/index/codex-for-almost-everything/
- https://developers.googleblog.com/en/build-long-running-ai-agents-that-pause-resume-and-never-lose-context-with-adk/
- https://cloud.google.com/blog/topics/developers-practitioners/remember-this-agent-state-and-memory-with-adk
- https://cloud.google.com/blog/topics/developers-practitioners/multi-agent-architecture-and-long-term-memory-with-adk-mcp-and-cloud-run
- https://developers.googleblog.com/a2a-a-new-era-of-agent-interoperability/

本地 OSS（路径、远程与 HEAD 见第 14 节），关键文件包括：

- `OpenMausBot/docs/memory.md`、`docs/notification-and-proactivity-qa.md`、`server/memory-upkeep.ts`
- `comma/docs/architecture/DOMAIN_CONCEPTS.md`、`docs/salix/tasks-background-execution.md`、`docs/agent-runtime.md`
- `hermes-agent/tools/memory_tool_store.py`、上述中文 memory 文档
- `openclaw/docs/concepts/memory.md`、`docs/concepts/memory-architecture.md`
- `letta-code/src/skills/builtin/maintaining-core-memory/SKILL.md`

项目内既有：`docs/research/agent-memory-references.md`、`AGENTS.md`（oss-ref 路径）。


## 21. LangChain 官方 Deep Agents（不是 DeepSeek Super-agent）

项目官方名称是 **Deep Agents**（开源包 `deepagents`，文档称它为 agent harness）。它与 DeepSeek 的 *dsh-superagent-prototype* / Super-agent 设计文章不是同一件事，只是名字相近。本地 `/Users/zzp/zzp/oss-ref/` 在 2026-11-17 核实时**没有**该仓库；本轮按用户要求不新 clone，以下均来自官方博客与文档正文，**未经本机运行或源码逐行核实**。

### 21.1 有，具体是哪几篇（先列一手）

官方起始文章与后续直接相关文章（均已打开正文）：

| 短 ID | 标题 | 作者 / 机构 | 日期 | URL |
| --- | --- | --- | --- | --- |
| LC-01 | Deep Agents | Harrison Chase，LangChain | 2025-07-30 | https://www.langchain.com/blog/deep-agents |
| LC-02 | Doubling down on Deep Agents | The LangChain Team | 2025-10-28 | https://www.langchain.com/blog/doubling-down-on-deepagents |
| LC-03 | Context Engineering: How Deep Agents Remember | Jess Weng，LangChain | 2026-10-14 | https://www.langchain.com/blog/context-engineering-deep-agents-remember |
| LC-12 | Introducing Managed Deep Agents | Victor Moreira，LangChain | 首发 2026-05-13 私有测试；文首写 Updated November 2, 2026，现为 LangSmith Cloud 公开 beta | https://www.langchain.com/blog/introducing-managed-deep-agents |

与本题直接相关的官方文档（访问日期均为 2026-11-17，北京时间；文内多无单独发布日）：

| 短 ID | 标题 | URL | 本轮用来核对什么 |
| --- | --- | --- | --- |
| LC-04 | Deep Agents overview | https://docs.langchain.com/oss/python/deepagents/overview | harness 分层、默认同步 `task` 子 Agent、规划为可选、HITL |
| LC-05 | Subagents | https://docs.langchain.com/oss/python/deepagents/subagents | 同步子 Agent：堵住监督者直到完成；无状态；适合隔离上下文 |
| LC-06 | Async subagents | https://docs.langchain.com/oss/python/deepagents/async-subagents | 后台子 Agent：立即返回 task ID；监督者可继续与用户交互 |
| LC-07 | Memory | https://docs.langchain.com/oss/python/deepagents/memory | 跨会话文件记忆；State 与 Store 后端；后台整理 |
| LC-08 | Context engineering（文档） | https://docs.langchain.com/oss/python/deepagents/context-engineering | 默认文件系统只在单 thread 内；跨 thread 要 CompositeBackend + Store |
| LC-09 | Persistence | https://docs.langchain.com/oss/python/langgraph/persistence | checkpointer（thread 内短时状态）vs store（跨 thread 长期记忆） |
| LC-10 | Checkpointers | https://docs.langchain.com/oss/python/langgraph/checkpointers | `thread_id` 不是自动 resume；故障恢复与节点重放规则 |

另检索到但本轮只读了标题/摘要、**不以正文细节作依据**的页面：https://www.langchain.com/blog/deep-agents-vs-langchain-vs-langgraph（2026-08-06，Sydney Runkle）；https://docs.langchain.com/oss/python/deepagents/frontend/todo-list（前端 todo 展示）。LC-02 已说明三者关系，足够本轮使用。

### 21.2 官方自己怎么分层（事实）

LC-01 把「deep agents」定义为能在更长时域上规划并执行复杂开放任务的 agent。核心循环仍是「模型循环调工具」，差别是四件套：**详细系统提示、规划工具、子 Agent、文件系统**。规划工具在该文中被明确写成 Claude Code 那种 Todo list：「Funnily enough - this doesn’t do anything! It’s basically a no-op. It’s just context engineering strategy to keep the agent on track.」

LC-02 / LC-04 把栈分成三层（这是官方用语，不是我们的发明）：

- **LangGraph**：agent **runtime**（持久执行、流式、中断、checkpointer/store）
- **LangChain**：agent **framework**（核心循环，提示和工具需自建）
- **Deep Agents**：agent **harness**（在前两者之上，内置规划、文件系统、子 Agent 等）

LC-02 起，文件系统不再只存在 LangGraph state 里，而有可插拔 Backend：State、Store（跨 thread）、真实本地文件系统，以及按目录路由的 CompositeBackend（例如把 `/memories/` 指到可跨会话保存的存储）。

### 21.3 `write_todos` 是不是长期任务表？（事实 + 边界）

**事实：**

- LC-01（2025-07-30）把规划工具说成几乎是 no-op，作用是把计划留在上下文里，让模型别跑偏。
- LC-04 写明：从 **v0.7** 起，任务规划改为**可选**；要传入 `TodoListMiddleware` 才会有 `write_todos` 工具。任务状态为 `pending` / `in_progress` / `completed`，**持久化在 agent state 里**，用于组织「这次执行」的多步工作。

**推断 / 对 PalBot 的含义：** 即使后来写入了 state，它仍然是**当前这次 run / 当前 thread 里的计划清单**，不是 Comma / DeepSeek 那种跨天业务 Task，也不承担「任务→worker 映射」。不要看到工具名带 task/todo 就当成运行时任务系统。若配了 checkpointer，这份 todos 可以随 thread 留下来，那也只是该 thread 的状态，不是秘书调度层。

### 21.4 同步子 Agent、异步子 Agent，以及「前台会不会被占死」（事实）

官方把这两层分得很清楚，本轮必须分开写。

**同步子 Agent（LC-04、LC-05）：**

- 默认有 `general-purpose` 子 Agent 和 `task` 工具，除非关掉。
- 监督者**等到子 Agent 完成后才继续**；结果作为工具返回值一次性交回。
- 「Stateless messaging: Subagents are stateless and cannot send multiple messages back.」
- 可以并行，但 LC-06 对照表写的是 **Parallel but blocking**。
- 适用：隔离嘈杂工作、不让中间检索撑爆主上下文。不适用：长任务进行中还要跟用户聊天、中途加指令、单独取消一个子任务。

**异步子 Agent（LC-06）：**

- 官方导语原句：让监督者启动后台任务后**立即返回**，「The supervisor can continue interacting with the user while subagents work concurrently.」
- 对照表：立即返回 task ID；跑在服务器上的**自己的 thread**；可用 `update_async_task` 中途加指令、`cancel_async_task` 取消；**Stateful -- maintains state on its own thread across interactions**。
- 完成/失败/需要输入：在 **Agent Server** 上会通知监督者；否则监督者自己调 `check_async_task`。
- **明确前置条件：** 「Async subagents run on any server that implements the Agent Protocol, such as LangSmith Agent Server or a self-hosted Agent Protocol server。」通知和 webhook **需要 Agent Server**。
- 文档建议在提示词里写：启动异步子 Agent 后 **ALWAYS return control to the user**，不要立刻去 `check_async_task`。

**边界（事实 + 推断分开）：**

- **事实：** 「Python/JS 里几个函数是 async」≠ 官方这套异步子 Agent。后者依赖 Agent Protocol 服务器上的独立 thread。
- **事实：** 只使用默认同步 `task` 工具，并不能得到「前台秘书不被长任务占死」。
- **推断：** 若 PalBot 不引入 Agent Server 或自建等价调度，Deep Agents 的开源 harness **不会自动**提供我们要的前台可交互；需要自己补「委派后归还前台、完成再唤醒」这一层。LC-06 描述的产品行为，与我们的目标很贴近，但运行时前提不轻。

LC-12 写：生产里的主动、多人、跨重启的 thread、跨会话记忆和定时，通常要跑在生产运行时上；Managed Deep Agents 把这些放到 LangSmith Agent Server。定时（schedules）按既有产品方向，本轮只记录存在，不纳入 PalBot 首版建议。

### 21.5 持久化：thread、checkpointer、store，以及恢复怎么重放（事实）

LC-09 原文明示两套互补系统：

- **Checkpointer：** 按 **thread** 保存图状态快照。用于对话连续、人在回路、时间旅行、故障恢复。这是 thread 范围内的短时记忆。
- **Store：** 图状态之外的键值数据，跨 thread。用于偏好、事实、共享知识。

「Most applications can use both: a checkpointer tracks the current thread, and a store tracks durable information across threads.」

LC-10 原句：**「Reusing a thread ID alone does not mean that execution resumes。」** `thread_id` 标识已保存状态；是新输入、还是 `invoke(None)` 继续未完成工作、还是 `Command(resume=…)` 回答中断，取决于调用方式。新输入不会清空 thread，而是用 reducer 合并后再从入口走。`InMemorySaver` / `MemorySaver` 在进程重启后丢失。

关于中断恢复：LangGraph 中断文档（本轮在检索与 LC-10 说明中核对到的规则，完整中断专页以官方 Interrupts 文档为准）写明，用 `Command(resume=…)` 恢复时，**被中断的节点会从该节点开头重新执行**。因此节点里 `interrupt()` 之前若已有外部副作用，恢复时可能再跑一遍，需要幂等或把副作用放在确认之后。LC-10 同时说明：同一 super-step 里已成功节点的 pending writes 在恢复时不必重跑；这与「单个被中断节点从开头再执行」不是同一层，不要混为一谈。

LC-07 / LC-08 / LC-03 把 Deep Agents 的记忆写成**文件**：默认工作文件在 agent state，**只在单一 thread 内存活**；跨会话要把 `/memories/` 一类路径路由到 `StoreBackend`。LC-03：记忆是你能控制的纯文本文件，更换模型或供应商时可以带走；开场加载并注入系统提示，学到值得保留的内容再写回。LC-07 还提到更新可发生在对话中，或对话之间的 **background consolidation**。技能是按需加载，记忆文件则常被设置为开场就加载，因此仍然要控制体积。并发写同一文件可能 last-write-wins。

**对 PalBot：** 这与上一轮「session 状态 ≠ 跨会话记忆 ≠ 任务进度」一致，也与 Hermes/OpenClaw 的小文件记忆同向。LangGraph 的 checkpointer 很适合「同一 worker thread 的恢复」，store 很适合「用户偏好」；**两者都还不是业务 Task 表**。不要默认上向量库。In-memory 检查点不能当作跨天方案。

### 21.6 和现有方案比，要修正什么、不用推翻什么

**不用推翻：** 第 8 节两种轻量候选、先单 worker 再可恢复映射、任务状态不要写成用户偏好、前台「随时可回」不能承诺硬实时——仍然成立。

**需要修正或补强的判断：**

1. 不能再说「LangChain 这边没有和后台子 Agent 对应的官方材料」。有，而且 LC-06 把「监督者启动后继续和用户聊」写进了产品文档。
2. 也不能反过来认为 `pip install deepagents` 就自带这套体验。默认同步 `task` 会堵住监督者；异步层要 Agent Protocol 服务器，通知还要 Agent Server。
3. 对 PalBot 首版，**不建议**为了这套能力先引入整个 LangGraph / LangSmith / Managed Deep Agents 栈（M1 Pro 16GB、本地单进程、低预算）。更应借鉴其分层定义，自己用现有 Runtime + 轻量任务表实现最小闭环；若将来用户明确希望托管运行时，再另议。
4. 权限与成本：LC-04 的 `interrupt_on` 可在敏感工具前暂停；异步子 Agent 会成倍消耗模型和线程资源，官方自己也提到 worker 池耗尽会排队。 PalBot 若借鉴，仍应对活动 worker 数量设上限。
5. 本轮全部为文档事实，**未实测**取消、通知、恢复重放和幂等行为。

### 21.7 与 DeepSeek Super-agent 的区分（事实）

| | LangChain Deep Agents | DeepSeek Super-agent 原型 |
| --- | --- | --- |
| 是什么 | 开源 harness + 可选的 LangSmith 托管 | 研究原型，面向一个 GitHub 仓库的主动编码 agent |
| 官方来源 | LC-01 及文档 | 本地 `dsh-superagent-prototype`，README 声明不是正式产品 |
| 任务对象 | `write_todos` 是本次执行计划；异步子 Agent 有 task ID 和独立 thread，但是否等于跨天业务 Task 取决于你是否另建任务层和 Store | Ticket + Mandate + Assignment 是领域对象 |
| 前台不阻塞 | 仅异步子 Agent + Agent Protocol 服务器这一路明确支持 | 主 Session 调度，Executor 另开会话 |
| 不能混称 | 不要叫 DeepAgent / DeepSeek Deep Agents | 不要叫 LangChain Super-agent |

## 22. 主张→来源→PalBot 含义（便于快速恢复）

下表只收录有一手依据的主张。F = 原文事实或可直接转述；I = 我们的推断/建议。来源短 ID 见第 23 节。

| ID | 主张 | 来源 | 对 PalBot 的含义 |
| --- | --- | --- | --- |
| C01 | 现有 `docs/tasks/` 不是运行时任务系统；`ShellJobs` 不是 worker | PalBot 决定 019、代码 `runtime.py` / `jobs.py`（见第 6 节） | 还缺任务身份与 worker 上下文 |
| C02 | 跨天继续应先找 Task，再恢复或再派执行；不必进程一直活着 | F：Comma DOMAIN_CONCEPTS 618–619 行；DeepSeek Ticket；Anthropic always-on 文说 always-on 是体验 | 记录要落盘；退出进程不等于丢任务 |
| C03 | always-on 是用户体验，agent 大部分时间在睡、被叫醒后再干活 | F：AN-01 原文 “not actually ‘always on.’ This is just a description of the user experience.” | 不要做成不停推理 |
| C04 | 默认同步子 Agent 会堵住监督者，直到完成 | F：LC-05 / LC-04 / LC-06 对照表 | 只加一个 `task` 工具，解决不了「随时能聊」 |
| C05 | 官方确有异步子 Agent：立即返回 task ID，监督者可继续与用户交互；但要跑在 Agent Protocol 服务器的独立 thread 上；通知依赖 Agent Server | F：LC-06、LC-12 | 目标行为有现成描述；PalBot 若不用该运行时，就要自己补调度、完成唤醒和取消 |
| C06 | `write_todos` / 规划工具是本次执行的计划（早期文称 no-op，现为可选 state） | F：LC-01、LC-04 | 不能当跨天任务表 |
| C07 | `thread_id` 标识已存状态，单独复用并不等于 resume；checkpointer ≠ store | F：LC-09、LC-10 | 会话恢复、跨会话记忆、业务任务要分开放 |
| C08 | 回答中断时，被中断节点会从该节点开头再执行，副作用需要幂等 | F：LC-10 及 Interrupts 规则 | 若做恢复，批准前不要先产生不可逆外部动作 |
| C09 | 记忆宜为可控制的小文件，开场只注入有限内容，细节按需读；不要把全部历史塞回模型 | F：OM-01、OC-01、HE-01、LC-03、LC-07、AN-02、GO-02 | 第一版用可见可改的小文件，不先上向量库 |
| C10 | 一篇 ADK 教程建议用耐久记忆模式，而不是把原始 JSON 倒进向量库 | F：GO-01 原文 “Durable memory schemas instead of dumping raw JSON into a vector database” | 只能写成教程建议，不能写成「ADK 明确禁止向量库」 |
| C11 | ChatGPT Dreaming 是后台根据聊天历史策展记忆，并关注过时；未公开内部实现 | F：OA-01 | 可借鉴「事后整理、允许过期」，不要照搬云端 dreaming |
| C12 | 简单短操作前台做，长命令走后台 Bash，需连续判断的工作再委派 worker | I：第 7.3、第 8 节，结合 LC-05「何时不要用子 Agent」 | 不必事事开子 Agent |
| C13 | Grok Bot / Muse 只作公开体验参照，不猜内部 | F：仅有官方产品页，无实现源码 | 开源对照看 OpenMausBot、Comma 和上述文档 |

## 23. 来源账本（短 ID）

访问日期未另行注明的，均为 2026-11-17（北京时间，UTC+8）。本表收录前轮与本轮已读正文的来源，避免只追加新链接而丢失旧账本。

### LangChain / LangGraph（本轮新增）

| ID | 标题 | 机构 | 日期 | URL | 关键论点 | 适用边界 |
| --- | --- | --- | --- | --- | --- | --- |
| LC-01 | Deep Agents | LangChain，Harrison Chase | 2025-07-30 | https://www.langchain.com/blog/deep-agents | 提出 Deep Agents；四件套；Todo 规划在该文是 no-op 的上下文策略；发布 `deepagents` 包 | 概念文；当时的虚拟文件系统是 LangGraph state |
| LC-02 | Doubling down on Deep Agents | LangChain | 2025-10-28 | https://www.langchain.com/blog/doubling-down-on-deepagents | 0.2：可插拔 Backend、Store、本地磁盘、CompositeBackend；harness / framework / runtime 分层 | 未详细写异步子 Agent |
| LC-03 | Context Engineering: How Deep Agents Remember | LangChain，Jess Weng | 2026-10-14 | https://www.langchain.com/blog/context-engineering-deep-agents-remember | 卸出大结果、摘要、技能按需、子 Agent 隔离、长期记忆为文件 | 讲上下文与记忆，不是任务调度 |
| LC-04 | Deep Agents overview | LangChain Docs | 访问 2026-11-17 | https://docs.langchain.com/oss/python/deepagents/overview | harness 能力总览；默认同步 `task`；v0.7 规划可选；HITL | 文档，未实测 |
| LC-05 | Subagents | LangChain Docs | 访问 2026-11-17 | https://docs.langchain.com/oss/python/deepagents/subagents | 同步、阻塞、无状态、隔离上下文 | 明确把长任务/中途转向交给 LC-06 |
| LC-06 | Async subagents | LangChain Docs | 访问 2026-11-17 | https://docs.langchain.com/oss/python/deepagents/async-subagents | 立即返回、监督者可继续聊、独立 thread、可更新/取消；需 Agent Protocol；通知需 Agent Server | **仅文档，未实测** |
| LC-07 | Memory | LangChain Docs | 访问 2026-11-17 | https://docs.langchain.com/oss/python/deepagents/memory | 文件记忆；对话中或后台整理；按用户/agent 分域 | 默认不等同跨会话，要配 Store |
| LC-08 | Context engineering | LangChain Docs | 访问 2026-11-17 | https://docs.langchain.com/oss/python/deepagents/context-engineering | 默认文件在单 thread；跨 thread 用 CompositeBackend + Store | 未整页逐段摘录，要点已与 LC-03 交叉核对 |
| LC-09 | Persistence | LangChain Docs | 访问 2026-11-17 | https://docs.langchain.com/oss/python/langgraph/persistence | checkpointer vs store；内存实现重启即失 | 运行时机制，不是业务 Task |
| LC-10 | Checkpointers | LangChain Docs | 访问 2026-11-17 | https://docs.langchain.com/oss/python/langgraph/checkpointers | 复用 `thread_id` 不等于 resume；pending writes 与节点重跑规则 | 中断「从节点开头再执行」以 Interrupts 文档为准，见 C08 |
| LC-12 | Introducing Managed Deep Agents | LangChain，Victor Moreira | 2026-05-13；文内 Updated 2026-11-02 | https://www.langchain.com/blog/introducing-managed-deep-agents | 托管在 LangSmith；异步子 Agent 在后台跑、主 agent 继续说话；记忆/定时/沙箱为项目文件 | 托管方案；定时不纳入 PalBot 首版 |

### 前轮仍有效的核心来源（不丢）

| ID | 标题 / 对象 | 机构或位置 | 日期 | URL 或路径 | 关键论点 | 适用边界 |
| --- | --- | --- | --- | --- | --- | --- |
| AN-01 | Building always-on agents | Anthropic，William Hu | 文内无更细发布日；访问 2026-11-17 | https://claude.com/resources/articles/building-always-on-agents | always-on 是体验；收件箱/定时器/记忆/权限/发件箱 | 不是实现说明书 |
| AN-02 | The components of agent memory | Anthropic，Lance Martin | 2026-11-06 | https://www.anthropic.com/research/components-of-agent-memory | 记忆 ≠ 压缩；顶层要小；dreaming 事后整理 | 不是可抄代码 |
| AN-03 | Effective harnesses for long-running agents | Anthropic，Justin Young | 2025-11-26 | https://www.anthropic.com/research/effective-harnesses-for-long-running-agents | 压缩不够；靠进度文件和工件跨窗口 | 编码实验 |
| AN-04 | Effective context engineering for AI agents | Anthropic | 2025-09-29 | https://www.anthropic.com/research/effective-context-engineering-for-ai-agents | 上下文是有限注意力预算 | 不等于记忆系统 |
| AN-05 | How we built our multi-agent research system | Anthropic | 约 2025-06；访问 2026-11-17 | https://www.anthropic.com/research/multi-agent-research-system | 研究场景的编排 | ≠ 跨天个人任务系统 |
| OA-01 | Dreaming: Better memory for a more helpful ChatGPT | OpenAI | 2026-06-04 | https://openai.com/index/chatgpt-memory-dreaming/ | 后台策展记忆、关注过时 | 未公开内部架构 |
| OA-02 | Background mode | OpenAI Docs | 访问 2026-11-17 | https://developers.openai.com/api/docs/guides/background | 一次响应异步跑完 | ≠ 持续任务系统 |
| OA-03 | Codex for (almost) everything | OpenAI | 2026-04-16 | https://openai.com/index/codex-for-almost-everything/ | Automations 可复用 thread | 本机曾 403，后抓取到正文 |
| OA-04 | The next evolution of the Agents SDK | OpenAI | 2026-04-15 | https://openai.com/index/the-next-evolution-of-the-agents-sdk/ | durable execution、状态外置 | 开发者基础设施 |
| OA-05 | Introducing the Agents API | OpenAI | 2026-09-10 | https://openai.com/index/introducing-the-agents-api/ | 托管长会话与子 Agent | 托管 API |
| GO-01 | Build Long-running AI agents… with ADK | Google | 2026-05-12 | https://developers.googleblog.com/en/build-long-running-ai-agents-that-pause-resume-and-never-lose-context-with-adk/ | 显式耐久状态；instead of dumping raw JSON into a vector database | 教程建议，非禁令 |
| GO-02 | Remember this: Agent state and memory with ADK | Google | 2025-08-01 | https://cloud.google.com/blog/topics/developers-practitioners/remember-this-agent-state-and-memory-with-adk | session 状态 ≠ 跨会话记忆；整段回放会淹没模型 | **没有**写向量库那一句 |
| GO-03 | Announcing A2A | Google | 2025-04-09 | https://developers.googleblog.com/a2a-a-new-era-of-agent-interoperability/ | 互操作协议 | 不是运行时 |
| OM-01 | OpenMausBot 记忆与通知文档 | 本地 oss-ref，origin https://github.com/milind-soni/OpenMausBot.git | HEAD `7117517`（2026-11-05） | `docs/memory.md`、`docs/notification-and-proactivity-qa.md` | 小预算注入；通知指向精确 task；主动须显式触发 | 主要依据文档 |
| CM-01 | Comma 领域与运行时文档 | 本地 https://github.com/AFK-surf/Comma.git | HEAD `66ab3dc`（2026-10-27） | `docs/architecture/DOMAIN_CONCEPTS.md` 618–619 行等 | Task ≠ Session；每 Task 一个 Worker | 产品很重，不能整套搬 |
| HE-01 | Hermes MemoryStore | 本地 https://github.com/NousResearch/hermes-agent.git | HEAD `1fcc57e6`（2026-11-05） | `tools/memory_tool_store.py` 第 188 行，默认 2200/1375 字符 | 有界文件记忆 | 委派默认活不过会话退出 |
| OC-01 | OpenClaw memory 文档 | 本地 https://github.com/openclaw/openclaw.git | HEAD `f77032845`（2026-11-04） | `docs/concepts/memory.md` | USER/MEMORY 分层；dreaming 后台整理 | 完整 dreaming 不宜首版 |
| LT-01 | Letta 核心记忆 skill | 本地 https://github.com/letta-ai/letta-code.git | HEAD `233c003`（2026-11-04） | `src/skills/builtin/maintaining-core-memory/SKILL.md` 第 6–7 行 | 修订提示词，不是追加日志 | 不搬整套 MemFS |
| DS-01 | dsh-superagent-prototype | DeepSeek 研究原型 https://github.com/deepseek-ai/dsh-superagent-prototype | HEAD `8c32a9d`（2026-10-31） | 仓库 `docs/001-domain.md` 等 | Ticket / Assignment | 不是正式产品，不是 LangChain Deep Agents |

其余前轮链接（Claude Code、Muse、Grok Bot 产品页等）仍见第 12 节与第 16 节，不在此重复展开。

第 26 节新增短 ID 见该节末表：OM-02、OC-02、HE-02、CM-02、CX-01。设计草案：[palbot-secretary-and-workers-design.md](palbot-secretary-and-workers-design.md)。


## 24. LC-03 与 PalBot 逐项对照（理念一致不等于已实现）

对照对象仍是同一篇已登记来源 **[LC-03](#23-来源账本短-id)**：[Context Engineering: How Deep Agents Remember](https://www.langchain.com/blog/context-engineering-deep-agents-remember)，Jess Weng，LangChain，2026-10-14。2026-11-17 18:08（北京时间，UTC+8）再次用公开网页拉取并核对正文，不另编来源 ID。本节区分三种状态：**已实现且同向**、**理念同向但未落地**、**未有或范围明显更窄**。记忆、子 Agent、上下文压缩若只出现在调研或路线图里，一律不算已实现。未改业务代码，也不是建议换成 Deep Agents 框架。

### 24.1 原文实际在讲什么

文首 Key Takeaways 有三句：长任务会堆积超出窗口的上下文，产生 “context rot”；Deep Agents 用**五项技术**把内容移出当前窗口但**不删除**；记忆是「你能控制的纯文本文件」，换模型或供应商也能带走。

正文把手段分成两类（小标题 *Understanding context engineering techniques*）：「Preventing unnecessary information from entering the context window」和「Managing and filtering what’s already in the context window」。随后列出五项：

1. **Offloading：** “large tool results and user messages are saved to the filesystem, and the model sees a preview.”
2. **Summarization：** “when the conversation nears the context limit, older messages are condensed into a summary.”
3. **Skills：** “task know-how loads only when the model decides it's relevant.”
4. **Subagents：** “noisy work runs in a separate context window, and only the result comes back.”
5. **Long-term memory：** “what the agent learns is saved to a file that carries over to the next conversation.”

文末 *Context engineering strategies to keep in mind* 再收成原则：大输入应卸出而不是截断（“Truncation is lossy; offloading keeps it retrievable.”）；压缩应可找回原文；专长按需加载；嘈杂工作隔离；记忆归你所有；阈值应可调。实现上，这些在 Deep Agents 里是挂到循环各点的 middleware；PalBot 没有这套中间件，也不因此需要换框架。

### 24.2 逐项对照

| 原文技术 | 原文支持 | 与 PalBot | 依据（实现 / 决定，不是设想） |
| --- | --- | --- | --- |
| 1. 大工具结果卸出到文件系统，模型只看预览，需要时再读回 | 小标题 *Offloading: keeping it out the context window*；FilesystemMiddleware：约 2 万 token 以上写入 `/large_tool_results/{tool_call_id}`，「The model sees only a short preview (the first and last few lines) plus the file path」，再用 `read_file` 分页 | **已实现，且理念同向；范围更窄，细节不同** | [决定 020](../decisions/020-长工具输出落盘与分段读取.md) 已采纳。`src/palbot/output.py` 中 `MAX_OUTPUT_CHARS = 10_000`（按字符，不是 token）；超限写入工作区 `.palbot/tool-results/`，预览是开头约四成加结尾约六成，并用 `read_file` 的 offset/limit 分段读。`src/palbot/agent.py` 的 `finish()` 对多数工具走 `deliver_tool_output`；按决定，`read_file` 自身结果不再写盘。保留 30 天，过期会删，不是无限可回。 |
| 1b. 过长的用户／人工消息同样卸出 | 同节：「Oversized user/human messages… at a higher threshold (50,000 tokens) and are saved to /conversation_history/.」 | **未有** | 未发现对超长用户消息做「预览 + 全文另存」的实现。用户原文进入唯一主会话 `~/.palbot/main.jsonl`（[决定 024](../decisions/024-单后端多入口与Telegram私聊.md)）。日志里对工具参数的截断（task-066，未提交）只用于排障日志，不把会话里的用户正文改成可回读预览。 |
| 2. 接近窗口上限时把旧消息总结，最近消息保留原文；摘要可回读 | 小标题 *Summarization: compacting what's already there*：「once usage hits 85%, older messages are condensed into a summary」；「It's recoverable. The summarized messages are written to /conversation_history/{session_id}.md。」 | **理念同向，未实现** | [决定 020](../decisions/020-长工具输出落盘与分段读取.md) 写明「模型看过之后再缩短旧结果属于上下文压缩……与本决定无关」。`STATE.md` 路线图仍是「调研并实现：上下文压缩（与长期记忆分开）」。正式备忘 [agent-memory-references.md](agent-memory-references.md)（2026-11-12）写现状「没有长期记忆，也没有上下文压缩」。代码中无 compaction / 摘要检查点。单窗口会把历史越积越长，这个问题比原文「每周一次竞品分析」的单次 run 更尖锐，但目前仍靠全量历史。 |
| 3. Skills / 渐进披露：先只注入名字和描述，全文按需读 | 小标题 *Skills: load information only when it's needed*：「This is called progressive disclosure: the model sees a “menu” up front and pulls in the full recipe when it needs it」 | **已实现，且高度同向** | [决定 021](../decisions/021-Skills第一版.md)、[task-052](../tasks/task-052.md)。`src/palbot/skills.py` 每轮只扫描 `SKILL.md` 的 frontmatter，把名字、描述、绝对路径放进系统提示（清单上限 8000 字符）；模型用现有 `read_file` 读全文。这与原文「先菜单、后食谱」一致，只是没有 LangChain 的 SkillsMiddleware 之名。差异：只有用户级 `~/.palbot/skills/`，内置仅 `skill-creator`，不做项目级 skill、安装器或自动学习。 |
| 4. 用子 Agent 隔离嘈杂工作，主 Agent 只收回最终结果 | 小标题 *Subagents: isolate the noisy work*：「The subagent does that work in its own context window and returns only the final result so that the main agent never sees the “noise”.」 | **理念同向，未实现** | 这正是 task-067 在调研的一层，而且原文这里讲的是**同步、为了隔离上下文**的子 Agent，并不自动等于「前台不被占死」。异步可交互见 LC-06，另当别论。现状：工作仍在唯一前台循环里完成；[决定 019](../decisions/019-后台shell任务第一版.md) 的 `ShellJobs` 只是后台 Bash，不是独立上下文的 worker。 |
| 5. 长期记忆为你控制的 Markdown 文件：开场加载、注入提示、学到再写回；换模型可带走 | 小标题 *Long-term memory: persist across conversations* 与 *Swap the model, keep the memory*：「In Deep Agents, long-term memory is a markdown file。」「Because memory is a plain file in your own store (not something a provider holds onto)」 | **理念同向，未实现** | `AGENTS.md` 需求 6 和 [agent-memory-references.md](agent-memory-references.md)、本报告第 17–18 节、C09 都倾向「可见可改的小文件 + 有限注入」，不先上向量库。但代码里没有 `MEMORY.md` / `USER.md` 这类跨会话记忆文件，也没有开场注入用户偏好的实现。现状只有会话历史。task-036 / 038 的「记住」是审批规则，不是用户记忆。 |

### 24.3 总体判断（直接回答「是不是大部分都一样」）

**不能说「现在的设计理念大部分都已经一样」，更不能说大部分都已经做成。** 更准确的说法是：

- **方向上有重叠，而且重叠集中在一句总原则：** 不要把所有东西一直留在当前窗口里；移出去时最好还能找回，而不是直接丢掉。原文 “Truncation is lossy; offloading keeps it retrievable.” 与决定 020 的选择一致；“Know-how should load on demand.” 与决定 021 一致；“You should own the memory.” 与已有记忆调研一致。
- **五项技术里，真正已经落地的只有两项：** 长工具结果卸出（还不含超长用户消息），以及 Skills 的渐进披露。
- **三项仍未落地：** 上下文压缩（可恢复摘要）、用子 Agent 隔离嘈杂工作、跨会话的文件记忆。这些是路线图或本研究的议题，不是当前 Runtime 行为。
- **实践差距比「理念像不像」更要紧。** PalBot 是一条几乎不结束的主会话，context rot 会随日常使用累积；原文示例却是一次竞品分析 run。没有压缩和记忆，单靠工具结果预览，长对话仍会把窗口撑满。工具卸出按 1 万字符截预览、30 天后删除全文，和原文按约 2 万 token、写入可长期使用的文件系统也不完全等同。
- **最值得借鉴、且不必换框架的，是把这五项看成分工，而不是做成套中间件：** 卸出管「这一次太大」；压缩管「整段对话慢慢涨」；Skills 管「不必每次都带上的专长」；子 Agent 管「已知会很吵的工作」；记忆管「下次还用得上的偏好和事实」。PalBot 已有前两块里的「卸出 + Skills」，下一步若补，应先补对单窗口最急的压缩，或按已有产品顺序先做前台可交互和最小记忆，而不是引入 LangChain middleware / Deep Agents SDK。

本节只对照 LC-03 这篇讲上下文与记忆的文章，不覆盖 LC-06 的异步子 Agent 调度。后者仍见第 21.4 节。


## 25. 任务查询、共享工作区与长任务文档续接（t1032 / t1033）

以下是探讨建议，不是已采纳决定，更不是实施批准。t1032 讨论如何记住任务与 worker 的对应关系，以及通知、工作区线索；t1033 讨论 worker 是否像共享工作区的多线程／多进程、要不要做成 Claude Code 那样的 DAG 任务系统，以及长任务是否必须靠项目文档抵抗压缩丢细节。本轮核对了官方文档和本地 `oss-ref` 正文，未新 clone，未实测运行时。

### 25.1 t1032：对应关系怎么记（建议 / 待决定）

用户倾向：秘书用 `list_tasks` / `get_task` 这类工具按需查看任务对照和进度，而不是把映射写进 system prompt 或用户记忆；工作区文件能提供线索，但不能单独充当实时状态；个性化可以主动，但不能经常打扰。这些与第 17–18 节、C09、OM-01 的通知原则相容。

**建议（未定案）：**

1. **任务→worker 映射由程序落盘。** 创建任务时生成稳定 `task_id`，保存标题、目标、工作目录或项目路径、关联 `worker_session_id`、状态、最近进展、更新时间、产物路径。格式（任务目录还是 SQLite）待定。绑定由程序维护；模型只负责判断用户指的是哪一项。
2. **秘书通过查询工具了解现状。** 例如「昨天那份调研再加一个对照」：先 `list_tasks` 看近期摘要，再 `get_task(task_id)` 读目标、进展和关联会话，确认后再把追加要求送到原 worker。两份都像时要问用户。已完成任务也要能查到，因为「再加一个对照」可能是在继续已完成的工作。
3. **system prompt 只说明工具怎么用；用户记忆保存偏好，不承担实时任务状态。** 否则任务一变，提示词和记忆就会过时。
4. **工作区文件是线索和成果，不是导航的唯一来源。** 看目录往往能看出最近在写什么，但看不出完成、取消、等待确认，或属于哪个 worker。任务记录负责导航，项目文件负责保存实际产物，两者互相链接，不重复保存整份内容。
5. **了解进度，不等于每次进度都打扰用户。** worker 在关键节点更新任务记录；秘书靠查询和完成事件获取状态，不必轮询。完成交付、必须你决定、重要失败才提醒；普通中间进展安静记录，等你问「做到哪了」再说。你正在聊别的事时，不应被无关进展反复打断。通知必须指向精确任务（OM-01）。

### 25.2 共享工作区：像线程，但不等于进程隔离或沙箱

用户的直觉对了一半。多个 worker 若指向同一项目目录，确实很像多线程共享同一块堆内存：各自有独立的执行上下文（类似线程栈），但文件、git 索引、端口、锁是共享资源。写冲突、半成品互相覆盖、测试互相干扰，都是共享资源问题，不是「开了几个 Agent」就能自动消失的。

但这个类比到此为止：

- **独立 worker 会话 ≠ 独立操作系统进程，更 ≠ 目录隔离。** 可以是同一进程里的另一条历史，cwd 仍然是用户的项目。
- **共享 cwd ≠ 权限沙箱。** OpenClaw 官方写明：workspace 是默认工作目录，不是硬沙箱；相对路径相对它解析，绝对路径仍可能到达主机其他位置，除非另开 sandbox（`oss-ref/openclaw/docs/concepts/agent-workspace.md`，HEAD `f77032845`）。
- **git worktree 隔离的是代码树和分支，不是凭证、网络或宿主机权限。** Claude Code 的 worktree 检查拦的是指向主 checkout 的编辑、工作目录和可解析的 git 重定向；文档同时承认：`cp` 或重定向这类不跑 git、直接写入主仓库的命令，不一定被这些检查拦住，仍走普通权限和 sandbox 规则（[CC-03](https://code.claude.com/docs/en/worktrees)）。

对 PalBot 首版的轻量建议：

- **不要默认让所有 worker 都对同一目录可写**；也不要每个短任务都新建项目或容器。
- **把三件事分开：**
  - **task artifact dir**：这项任务的状态、检查点、报告，属于任务对象；
  - **project cwd**：真实要改的项目或资料目录；
  - **worker transcript**：这次执行的对话历史，便于复盘，但不是唯一事实源。
- **同一项目同一时刻一名 writer、或对该目录串行化**，是更稳的轻量候选。跨项目可以并行。同一仓库要多个 writer 时，再可选 worktree，并单独安排合并／审查步骤。用户或秘书读结果时，也需要有版本或快照意识：看到的文件未必是「最终已合并」状态。
- PalBot 现在的后台 Bash（决定 019）已经和前台共享工作区，而且没有 worktree；若将来多个文件写者同时跑，冲突会先出现在这一层。

### 25.3 要不要做成 Claude Code 那样的 DAG？建议：首版不必

先按官方材料核实，而不是把「Code 的 Task System 就是 DAG 引擎」当成前提。

**事实（Claude Code）：**

- 工具层有 `TaskCreate` / `TaskGet` / `TaskList` / `TaskUpdate`。官方说明 `TaskUpdate` 可更新「status, dependencies, details」。`TodoWrite` 从 v2.1.142 起默认关闭，改由上述 Task 工具承担（[CC-02](https://code.claude.com/docs/en/tools)）。
- Agent teams（实验性，默认关闭，需 `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1`）使用**共享任务列表**：任务有 pending / in progress / completed；「A task can also depend on other tasks and shows as blocked in the task list until they're completed.」完成一项后，依赖它的任务会自动解除阻塞。文档也写明：队友有时忘了勾完成，依赖任务会被卡住；团队范围是**当前 session**，「You can't … share a team across sessions.」（[CC-01](https://code.claude.com/docs/en/agent-teams)）
- 本轮在公开的 tools 参考页中**没有找到**参数名 `blockedBy` / `blocks`。因此只能依据「有依赖、可显示 blocked」，不能把具体字段名写成官方 API。
- 子 Agent、后台子 Agent、worktree 是另一层：默认同步子 Agent 在自己的上下文里干活并交回结果；后台子 Agent 有不同工具集；`isolation: worktree` 给并行编辑单独 checkout（[CC-04](https://code.claude.com/docs/en/sub-agents)、[CC-03](https://code.claude.com/docs/en/worktrees)）。它们都可以在没有 agent teams 的情况下使用。
- 官方比较写得很直白：对**顺序任务、同一文件修改、或依赖很多的工作**，单一 session 或普通子 Agent 更有效；agent teams 适合可独立并行的探索，而且更耗 token（CC-01）。另有「dynamic workflows」用脚本编排大量子 Agent，那是更重的一条产品线，不是个人秘书首版该搬的东西。

**建议：** DAG／依赖关系**不是**异步的前提，也**不能**解决文件冲突或上下文丢失。PalBot 首版用「稳定任务表 + 可选的轻依赖（例如 blocked_by 列表）」就够了，相当于线性 todo 加上偶尔的先后关系。完整工作流引擎（阶段、扇出、重试图、跨 session 团队）只有在经常要编排许多可并行、又互相卡住的步骤时才值得升级。普通小任务给简单指令、在本次上下文里做完即可，不必进依赖图。

### 25.4 长任务跨窗口：别人实际怎么做

用户的担忧是对的：**子 Agent 上下文有限；只靠压缩续命会丢细节；需要跨次续接的工作，必须把关键进度放到窗口外面。** 但自动压缩并不保证模型仍能看到全部细节，也不保证「原始 transcript 会完整回到上下文」——即使磁盘上还留着原文。

| 来源 | 做法 | 证据与边界 |
| --- | --- | --- |
| Anthropic 长程 harness（[AN-03](https://www.anthropic.com/research/effective-harnesses-for-long-running-agents)，2025-11-26） | 压缩不够。失败模式包括一次做太多、半成品无文档、以及后来的实例看到有进展就宣布完工。方案是 initializer 写下 `init.sh`、`claude-progress.txt`、功能清单（实验中用 JSON，且尽量只改 `passes`）和初始 git commit；后续 session 先读进度、git log、功能清单，做完一项再提交并更新进度。脚注说明所谓两个 agent 其实只是初始提示不同 | 编码实验，不是个人秘书产品。功能清单很重，不该套到每次小搜索上 |
| Claude Code 记忆／压缩／恢复（[CC-05](https://code.claude.com/docs/en/memory)、[CC-06](https://code.claude.com/docs/en/context-window)、[CC-07](https://code.claude.com/docs/en/sessions)、[CC-04](https://code.claude.com/docs/en/sub-agents)） | 项目根 `CLAUDE.md` 和 auto memory 在压缩后从磁盘重新注入；只在对话里说的指示可能消失。压缩后最多再读 5 个最近编辑过的文件，过大的只留路径。恢复已压缩会话时，用最后一次摘要 + 未被总结的后续消息，**被总结掉的消息不会再加载**。崩溃时正在跑的工具不会自动重跑；随进程一起结束的后台子 Agent / Bash / workflow 只留下「没做完」的说明，不会自动重启。新的子 Agent 调用默认是新实例；要用 `SendMessage` 才能恢复同一 agent 的完整历史 | 文档事实。不能把「可以 resume」理解成崩溃后一切自动接上，或压缩后细节都还在窗口里 |
| Codex 项目文档与 ExecPlan（[OA-07](https://developers.openai.com/blog/run-long-horizon-tasks-with-codex)、[OA-06](https://developers.openai.com/cookbook/articles/codex_exec_plans)） | 长程靠循环 + **外部化状态**（仓库、文件、文档、worktree），不是一个永不结束的巨型提示。实验中用 `Prompt.md` / `Plan.md` / `Implement.md` / `Documentation.md` 冻结目标和里程碑。Cookbook 的 ExecPlan 要求计划是自包含活文档：「It should always be possible to restart from only the ExecPlan and no other work。」常通过 `AGENTS.md` 指向 `.agent/PLANS.md`。worktree 用于隔离并行 run | OA-07 自称这是一次实验而非生产规范。ExecPlan 是约定和提示词，不是 Codex 内置强制运行时。适合 coding 或跨小时工作，不适合所有小任务 |
| Deep Agents 文件后端（[LC-13](https://docs.langchain.com/oss/python/deepagents/backends)、[LC-14](https://docs.langchain.com/oss/javascript/deepagents/backends)） | **默认**文件系统在 LangGraph state 里，随 thread / checkpointer 存活，**不跨 thread**。要真正落到磁盘需 `FilesystemBackend`；跨会话记忆走 Store 或把 `/memories/` 路由出去。官方 JS 文档写明：该 backend **由监督者和子 Agent 共享**，子 Agent 写入的文件在其执行结束后仍留在 agent state，供监督者和其他子 Agent 使用 | 文档，未跑 SDK。默认「文件」不等于项目仓库里的持久文档。共享 backend 也意味着默认同 thread 内会共享虚拟文件，仍可能冲突 |
| OpenClaw（本地文档，HEAD `f77032845`） | 工作区是 agent 的家目录，与 `~/.openclaw/` 配置／会话分开；可用 `AGENTS.md`、`USER.md`、`MEMORY.md` 等文件。压缩时磁盘保留全文，「Compaction only changes what the model sees」；但送给摘要模型的长工具结果会做 2000 字投影，「Text in the omitted middle can still be lost」。提供商原生压缩「does not have to retain every original user message」。另有 managed worktrees：给任务单独 checkout 和快照；现有设备文件夹与 managed worktree 不同，不会被自动克隆或清理 | 主要是文档声明。工作区线索有用，但仍把记忆、会话、工作目录分开 |
| Hermes（本地文档，HEAD `1fcc57e6`） | 默认上下文引擎是 **「built-in lossy summarization」**。`compression.in_place: true`（默认）会改写同一 session 的可见消息列表，压缩前的轮次被 soft-archive（`active=0, compacted=1`），仍可用 `session_search` 搜索，号称不删除。默认还有有界的 `MEMORY.md` / `USER.md`（HE-01） | 可搜索 ≠ 自动回到上下文。默认明确是有损摘要 |
| Comma（本地文档，HEAD `66ab3dc`，CM-01） | Task 不是 Runtime Session；「Session termination does not establish Task completion。」每个 Task 一个 Worker。云端模型里，「Each Task's Session starts with an empty workspace of its own」。另有 checkpoint：`loop.state.put` 在下次 load 时返回；故障从 checkpoint 恢复，每小时最多三次后失败。「Recovery never repeats an interrupted effect automatically.」 | 文档很重，且是他们的容器／Session 工作区模型，不能直接搬到 PalBot 这台共享的用户电脑上。说明「任务身份」和「某次执行的目录」可以分开 |

OpenMausBot（OM-01）再次相关的是：记忆有预算、通知必须指向精确 task thread，而不是靠「看一眼磁盘就知道全部状态」代替任务记录。Grok Bot 有自己的电脑，可以看它的工作区；PalBot 连着你的电脑，工作区线索同样有用，但仍需要独立的任务状态。

共同模式不是 DAG，而是：**窗口外的进度／计划／产物 + 可选的会话恢复 + 对压缩保持诚实。**

### 25.5 分层建议：检查点要程序化，文档会过时

长任务不能全靠 worker「自觉写文档」。建议把责任分成两层（仍为探讨）：

1. **程序维护的结构化检查点**（属于 task artifact / 任务记录）：目标、当前状态、下一步、产物路径、关联 worker、必要时的 git HEAD 或快照。在一轮结束、关键变更后、压缩前写入。崩溃后只能回到**最后一次检查点**，并对照工作区文件和 git 状态是否一致；中断的副作用不要自动重放（Comma 的这条原则值得参考）。不承诺零损失。
2. **项目或任务文档中的人类可读进度**：关键目标、决策、进展、下一步、证据路径和必要版本。transcript 用来复盘细节，但不是唯一事实源。压缩、崩溃、换 worker 之后，应以检查点和文档为准，再决定是否打开旧历史。

 PalBot 已有「`AGENTS.md` 放静态规则 + `STATE.md` 放单一当前状态 + `docs/tasks/` 放任务卡」的开发习惯。运行时任务应沿用这个分工：**不要再发明第二套企业级状态表。** 通用小任务不必强套 coding 三件套（`AGENTS` / `STATE` / 功能清单）。

分类不要按「是否小于几秒」，而按：**要不要跨次续接、有没有文件或外部副作用、恢复成本、是否共享可写资源。**

可讨论的例子：

- **一次小搜索或两页对比：** 一次 run，指令简单，自身上下文足够，不必写项目进度，也不必新建工作区。
- **跨天文章调研：** 给任务一个 artifact dir（例如已有 `docs/research/` 下的调研文档），每轮结束写检查点：问题、已读来源、结论、下一步。压缩或隔天之后先读文档，而不是指望旧对话还在窗口里。
- **绑定现有项目的 coding：** 用现有 project cwd 和项目文档（`AGENTS.md`、`STATE.md` 或等价物）。短修复不必分 worktree。大范围并发修改再考虑 worktree，并明确合并步骤。开始前读状态和 git，结束后更新状态并提交或至少留下可核对的 diff。

### 25.6 仍未决的边界

- 任务记录用目录文件还是 SQLite，尚未选。
- 首版是否允许同一仓库多个可写 worker；若允许，worktree 与合并流程如何约束。
- 检查点的最小字段和写入时机（每轮结束 / 压缩前 / 工具批次后）尚未拍板。
- 崩溃后「文件已改但检查点未写」由谁核对、如何向用户说明损失。
- 第 10 节原有的四道架构分歧仍然有效。

本节材料仍只用于讨论。不交给 Codex 实施。


### 本轮新增来源（t1033，短 ID 不与前轮重复）

| ID | 标题 | 机构 | 日期 | URL 或路径 | 关键论点 | 适用边界 |
| --- | --- | --- | --- | --- | --- | --- |
| CC-01 | Orchestrate teams of Claude Code sessions | Anthropic / Claude Code Docs | 访问 2026-11-17 | https://code.claude.com/docs/en/agent-teams | 实验性团队；共享任务列表可有依赖并显示 blocked；默认关闭；不能跨 session 共享团队；顺序或同文件工作更宜单 session／子 Agent | 文档；有已知限制（状态滞后、恢复和关闭行为） |
| CC-02 | Tools reference | Claude Code Docs | 访问 2026-11-17 | https://code.claude.com/docs/en/tools | `TaskCreate/Get/List/Update`；Update 含 dependencies；未在该页找到 `blockedBy`/`blocks` 字段名 | 只依据公开参考，不编造参数名 |
| CC-03 | Run parallel sessions with worktrees | Claude Code Docs | 访问 2026-11-17 | https://code.claude.com/docs/en/worktrees | 并行编辑可用 worktree；检查不覆盖所有写主仓库的 shell 命令；worktree ≠ 凭证／网络隔离 | 编码产品的隔离手段 |
| CC-04 | Create custom subagents | Claude Code Docs | 访问 2026-11-17 | https://code.claude.com/docs/en/sub-agents | 默认同 cwd；`isolation: worktree` 可选；新调用默认新实例，resume 需 SendMessage 才保留完整历史 | 与 agent teams 独立 |
| CC-05 | How Claude remembers your project | Claude Code Docs | 访问 2026-11-17 | https://code.claude.com/docs/en/memory | `CLAUDE.md` 与 auto memory 压缩后从磁盘再注入；只在对话里说的指示可能消失 | 不是任务状态表 |
| CC-06 | Explore the context window | Claude Code Docs | 访问 2026-11-17 | https://code.claude.com/docs/en/context-window | 压缩后重读最多 5 个最近文件；被总结内容退出窗口 | 不保证细节全留在上下文 |
| CC-07 | Manage sessions | Claude Code Docs | 访问 2026-11-17 | https://code.claude.com/docs/en/sessions | 恢复压缩会话不重新加载已总结消息；崩溃中的工具不自动重跑；随进程结束的后台工作不会自动重启。部分要点来自该页检索摘要与正文，长页未逐段抄录 | 文档，未实测 |
| OA-06 | Using PLANS.md for multi-hour problem solving | OpenAI Cookbook | 访问 2026-11-17 | https://developers.openai.com/cookbook/articles/codex_exec_plans | ExecPlan 须自包含，应能只靠该文档重启；经 `AGENTS.md` 指向 `PLANS.md` | 约定／提示，不是强制运行时 |
| OA-07 | Run long horizon tasks with Codex | OpenAI | 访问 2026-11-17 | https://developers.openai.com/blog/run-long-horizon-tasks-with-codex | 外部化状态（仓库、文件、文档、worktree）；文内示例为一次实验 | 不是生产规范说明书 |
| LC-13 | Deep Agents Backends（Python） | LangChain Docs | 访问 2026-11-17 | https://docs.langchain.com/oss/python/deepagents/backends | 默认文件在 thread 内的 graph state，不跨 thread；真实磁盘需 FilesystemBackend | 未实测 |
| LC-14 | Deep Agents Backends（JavaScript） | LangChain Docs | 访问 2026-11-17 | https://docs.langchain.com/oss/javascript/deepagents/backends | 检索与官方页说明：backend 由监督者和子 Agent 共享，子 Agent 写入在结束后仍留在 state。完整长页有一段未在首次抓取可见部分逐字复核，引用时以此页为准 | 文档，未跑 SDK |

前轮 AN-03、CM-01、OC-01、HE-01、OM-01 在本节继续复用，不另编号。OpenClaw 工作区／压缩／managed worktrees 与 Hermes 有损压缩的路径见第 25.4 节，版本仍是第 14 节登记的 HEAD。


## 26. 完整控制流程深挖与设计草案（t1035）

- 日期：2026-11-17 21:49（北京时间，UTC+8）
- 性质：仍为调研与**未批准**的设计草案。本轮不改业务代码，不交给 Codex 实施 PalBot，不 commit / push。
- 独立可读方案：[palbot-secretary-and-workers-design.md](palbot-secretary-and-workers-design.md)（文首标明尚未批准实施）。
- 本轮原则：每一步「别人怎么做」标注证据类型——**文档声明**、**代码/类型实证**、**我们归纳**。不能从相似性默认出完整流程。未逐步追踪到的实现，直接标缺口。
- 并行说明：用户同意把部分 OSS 深挖分给本机 Codex，笔记约定写在仓库外的 `/tmp/palbot-codex-task067/task-067-oss-control-flows.md`。本轮结束时该文件尚不存在，下文只使用本助手已在 `oss-ref` 与官方页核对的证据，不引用尚未写出的并行笔记。

核对版本（2026-11-17，与第 14 节一致，本轮再次确认 HEAD）：OpenMausBot `7117517`；Comma `66ab3dc`；hermes-agent `1fcc57e6`；openclaw `f77032845`。本机另有 Codex 仓库 `529d965`，只补了「外部状态优先」的模板句，不以它推断完整调度器。`oss-ref` 中没有 Claude Agent SDK 或 LangChain Deep Agents 源码，这两处只依据官方文档。

### 26.1 OpenMausBot：Assignment 是工作对象，唤醒有严格不变量

**证据：** 文档声明为主，辅以类型与不变量测试代码。关键路径：`docs/runtime-contract.md`（全文合约），`server/runtime/types.ts`（`Status`、`InboxKind`），`server/runtime/invariants.ts`（I1–I10 的断言实现）。本轮**未**把 `server/runtime/runtime.ts` 的调度循环逐步跑通，因此「合约已被代码执行」只核实到类型与不变量套件，不宣称运行时逐步实证。

文档声明的生命周期（`runtime-contract.md` 第 30–32 行）：

```text
queued ──admit──> running ──turn ends──> completed | failed | cancelled
                  │  └──handed out work──> waiting ──children settled──> resume ──> running
                  └──question for the person──> needs_input ──answer──> running
```

存储（同文档第 25 行，文档声明）：SQLite `DATA_DIR/runtime.db`，表为 `assignments`、append-only 的 `assignment_events`、以及作为唤醒通道的 `inbox`。每次状态变更与事件写在同一事务里。

秘书如何不被占住、结果如何回来（文档声明 + 不变量代码）：

- 工具 `coordinate_bots` 把工作交给其他 bot；`assignment_status(id?)` 只读查询，文档写明「never blocks a bot」（第 122–123 行）。
- 运行中的后续消息进入该次 turn 的 **steer**（同文档对线程消息的说明：工作正在跑时，消息交给 running turn）。
- **I2**（`runtime-contract.md` 第 102 行；`invariants.ts` 检查 reports 必须为 1、wakes 不得超过 1）：终端结果对 `reply: resume` 恰好一次 report、最多一次 wake。
- **I9**（合约第 109 行；`invariants.ts` 约 116–119 行）：只在所有者空闲时唤醒，且仅在 terminal / `needs_input` / `stalled`。
- 重启策略（合约第 70–79 行）：对「已开始但尚未有对外副作用」的 cut turn 最多重跑一次；若 host 报告已经向外发送/推送/付款，则立即 `failed(interrupted)`，不重跑。**I8** 限制重启重跑至多一次。

```mermaid
sequenceDiagram
    actor User
    participant Chief as 请求方 bot / 对话
    participant RT as runtime.db Assignment
    participant Child as 被指派 bot
    User->>Chief: 提出一项工作
    Chief->>RT: coordinate_bots（enqueue）
    RT-->>Chief: 立即收下，assignment id
    Note over Chief: 请求方可继续；不等待子工作结束
    RT->>Child: admit 后 run 一个 turn
    alt 运行中补充
        Chief->>Child: 同线程消息作为 steer
    else 需要人决定
        Child->>RT: needs_input
        RT->>User: 仅在空闲时 wake（I9）
    end
    Child->>RT: completed 或 failed（终端只写一次）
    RT->>Chief: 至多一次 resume wake（I2）
```

**缺口：** 多 bot / Chief / room 的完整权限继承、以及 `parkedSeats` 内存丢失后的座位恢复，合约自己也列为剩余项（第 143 行）。PalBot 不应照搬多 bot 房间模型，应吸收：持久 Assignment、查询工具、空闲才唤醒、对外副作用不盲目重放。

### 26.2 OpenClaw：先返回 runId，会话结束不等于任务完成

**证据：** 文档声明。`docs/concepts/session-tool.md`（`sessions_spawn` / `sessions_send` / `sessions_yield` / `subagents`），`docs/concepts/subagent-yield-handoff.md`（registry、重启篱笆）。本轮**未**逐步追踪 Gateway TypeScript 实现。

关键控制点（均为文档声明）：

- 创建与标识：`sessions_spawn` 「returns a `runId` and `childSessionKey` when startup is accepted, **without waiting** for the child task to finish」（`session-tool.md` 第 532 行）。
- 上下文所有权：默认 hidden、隔离上下文；`visible: true` 才是可被用户再 steer 的受监督子会话；`sessions_create` 用于用户明确要求的独立会话。
- 秘书如何让出前台：`sessions_yield` 「End the current turn and wait for follow-up sub-agent results」（第 48 行）；文档还写「Yield closes the old execution, not the delegated work」（`subagent-yield-handoff.md` 相关「Progress after yield」节，约第 305 行）。
- 追加路由：未完成工作应先 `sessions_history`，再用 `sessions_send`，`mode: "followup"` 开新一轮，`mode: "steer"` 引导正在跑的工作；不要直接再 spawn 替换（`session-tool.md` 第 114–122 行）。
- 完成语义：**「A run outcome does not establish that the overall task is complete or that the session is unusable」**（第 117–118 行）。状态 `queued|running|done|failed|timeout|killed` 描述的是**最近一次 run**。
- 工作区：`worktree: true` 可选托管 checkout（第 541 行）。列出的 `workspaceDir` **不证明 checkout 仍在磁盘上**（第 112 行）。工作区是默认 cwd，不是硬沙箱（`docs/concepts/agent-workspace.md`，前轮 OC-01 已引用相关工作区边界）。
- 取消：`subagents` 用 `runId` 做 `wait` / `cancel`（第 528 行）。
- 恢复：yield-handoff 文档描述 registry 持久化、重启后完成义务与 delivery fence；并写明 persistence 失败时的结算规则。这是文档中的恢复设计，本轮未做崩溃实验。

```mermaid
sequenceDiagram
    participant Sec as 当前会话
    participant GW as Gateway / 子 Agent registry
    participant Child as childSession
    Sec->>GW: sessions_spawn
    GW-->>Sec: 立即返回 runId、childSessionKey
    Sec->>GW: sessions_yield（结束本回合，保留完成义务）
    Note over Sec: 会话可接新消息；委派工作继续
    alt 追加或转向
        Sec->>Child: sessions_send followup 或 steer
    else 取消
        Sec->>GW: subagents cancel(runId)
    end
    Child->>GW: 本次 run 结束（done/failed/...）
    GW->>Sec: 完成事件唤醒已 yield 的义务
    Note over GW: run 结束 ≠ 业务任务完成
```

**缺口：** OpenClaw 的稳定对象更偏 **session / run**，没有像 Comma 那样单独的跨产品「个人 Task」表。压缩与 tool-result 摘要的丢失细节见第 25.4 节，本轮未重核整页 compaction 文档。

### 26.3 Hermes：可先返回 handle，但进程退出不等于可恢复执行

**证据：** 文档声明 + 工具函数签名。`website/docs/user-guide/features/delegation.md`；`tools/delegate_tool.py` 中 `def delegate_task(...)`（约第 552 行）文档字符串写明：后台运行时返回 dispatch handle，`action` 为 `list/steer/stop`。本轮未把 ThreadPool 完成入队路径逐步跑通。

关键控制点：

- 启动与上下文：`delegate_task` 派生「isolated context」的子 `AIAgent`；子 Agent **从空白会话开始**，必须把路径、错误、约束写进 `goal` / `context`（delegation.md 第 9、82–83 行）。
- 秘书是否被占住：**不是始终异步。** 在支持后续投递的会话里，顶层调用「returns a handle immediately」（第 11 行，及第 684–685 行警告框）。但 `delegation.gateway_mode: auto` 且 messaging 关闭了 interim messages 时，**parent waits in the `delegate_task` call**（第 640–643 行）。`-Q` / oneshot 也会在同一回合 join 子任务（第 602–604 行）。这是必须写进对照的分叉，不能默认「有 delegate 就不会堵住前台」。
- 工作区：默认共享 cwd；`delegation.worktree_isolation` 默认 false，选择开启后才给 git worktree；非 git、docker/ssh 或创建失败时 **silently degrade to shared workspace**（第 710–743 行）。
- 进度：每个任务有一份 append-only 可读日志（约第 564 行）；这是观察手段，不是跨进程的 Task 表。
- 完成与重启（第 219–232、684–697 行，文档声明）：完成事件先写入 profile 的 `state.db`，重启后**未投递的已完成结果**可恢复。**「A Hermes process restart does not resume a running child. Its attempt becomes `unknown`.」** 必须跨会话/重启活下去的工作，文档要求改走 `cronjob` 或 `terminal(background=True, notify_on_complete=True)`。
- 取消：普通跟进消息或停当前回合，默认不取消顶层后台 batch；`/stop` 或关闭/重置拥有该工作的 session 会打断子树，结果为 `interrupted`（第 215、687–692 行）。
- 权限：子 Agent 继承父级 toolsets / API key，模型不能在单次调用里放宽（第 703、708 行）。Leaf 不能 `send_message` / `cronjob` / `memory` 等。

```mermaid
sequenceDiagram
    participant Parent as 父会话
    participant Tool as delegate_task
    participant Child as 子 AIAgent
    Parent->>Tool: delegate_task(goal, context)
    alt 支持后台投递的会话
        Tool-->>Parent: 立即返回 handle
        Note over Parent: 可继续聊天
        Child-->>Parent: 完成后作为新消息进入队列
    else gateway_mode auto 且无 interim，或 oneshot
        Tool-->>Parent: 同一工具调用内等待结果
        Note over Parent: 本回合被占住
    end
    Note over Child: 进程重启：运行中的 child 变为 unknown，不自动 resume
```

**缺口：** 没有与 PalBot 目标对等的跨天 Task 实体。完成后可投递 ≠ 执行可恢复。本轮未在 delegation.md 核到「单次工具调用不要 delegate」的逐字句；短工作不委派是 PalBot 自己的建议（见设计草案第 4.4 节），依据是子 Agent 从空白会话起步的成本，而不是 Hermes 的一条禁令。

### 26.4 Comma：Task 是耐久业务对象，Session 只是执行上下文

**证据：** 文档声明，产品基础设施很重，本轮**未**追踪 Elixir 运行时。不能把文档中的云主机/容器模型搬到 PalBot。

已核到的原文（不要改写成未出现的句子）：

- `docs/architecture/DOMAIN_CONCEPTS.md` 约第 618 行：*「Agent Task | Durable delegated work represented by an agent_task Conversation. It is not a Runtime Session.」*
- `docs/architecture/PRODUCT_MODEL.md`：Task lifecycle 的权威是 Conversation `status`（约第 26 行）；「Worker → Worker Runtime Session 为 0:N，目标 Worker 按 Task 使用新 Session」（约第 129 行）；多个用户 Chat 与 Task 通知共享 **Router** 的长期执行上下文（约第 127 行）。
- `docs/salix/tasks-background-execution.md` 第 16–17 行：*「Each Task has one Worker. Routers delegate commands and own status.」* 一次 create 写入提交新 Task 及其第一条 command；失败则不留下 Task。第 24 行：Provider 卡片和客户端超时**不能**完成、取消或重开 Task。第 91 行：`loop.state.put` 检查点在下次 load 时作为 `config.state` 返回。
- `docs/compute-devices.md` 第 96 行：每个 Task 的 Session 在 `/workspace/.comma/station/sessions/` 下从**空工作区**开始——这是它们的容器/VM 模型，不是「在用户同一台电脑上共享家目录」的模型。
- `docs/agent-runtime.md` 第 115 行：*「Recovery never repeats an interrupted effect automatically.」*

**我们归纳（非原文）：** 结束某次 Runtime Session，并不等于完成 Task；Task 状态由 Router / Conversation 持有。前轮若出现「session termination does not complete a Task」这种表述，应视为归纳，本轮未找到这句逐字原文。

```mermaid
sequenceDiagram
    actor User
    participant Router as Router / Conversation
    participant Task as 耐久 Task
    participant WS as Worker Runtime Session
    User->>Router: 提出工作
    Router->>Task: 一次写入创建 Task + 首条 command
    Router->>WS: 为该 Task 启动或复用 Worker Session
    Note over Router: Router 继续拥有对外状态，可再服务用户
    WS->>Task: 发布 Messages；loop.state.put 检查点
    alt 需要人
        WS->>Router: 问题卡片，Task 标为 escalated / Needs input
        Router->>User: 向发起者询问
    else 完成或失败
        WS->>Router: Worker 结果
        Router->>Task: 由 Router 写入对外 status
        Router->>User: 通知（含精确 Task）
    end
```

**缺口：** Comma 的工作区隔离依赖 station/VM，和 PalBot 共享本机目录不是同一前提。任务创建、升级、Loop、Cloud VM 的完整分支极长，本轮只核到与「Task ≠ Session、一 Task 一 Worker、检查点、不自动重放副作用」直接相关的部分。

### 26.5 官方文档里能核清的控制流（只写已核实部分）

**LangChain Deep Agents 异步子 Agent（LC-06，文档声明，未跑 SDK）：** 默认 `task` 子 Agent 是同步、阻塞、无状态的（LC-05）。异步版本立即返回任务编号，子 Agent 在独立 thread 上有状态，可更新指令与取消；监督者可继续与用户交互。通知与可靠后台运行依赖 Agent Protocol / Agent Server，不是「函数写成 async」就等于前台可响应。`write_todos` 仍是一次执行内的计划清单，不是跨天 Task 表。默认文件后端在 thread 的 graph state 里，不自动等于磁盘上的任务目录（LC-13 / LC-14）。

```mermaid
sequenceDiagram
    participant Sup as 监督者
    participant AP as Agent Server / Protocol
    participant Sub as 异步子 Agent thread
    Sup->>AP: 启动异步子 Agent
    AP-->>Sup: 立即返回 task id
    Note over Sup: 可继续与用户对话
    opt 追加或取消
        Sup->>AP: 更新指令 / 取消该 id
    end
    Sub->>AP: 完成后通知（需服务端设施）
    AP->>Sup: 结果回到监督者
```

**Anthropic 长任务 harness（AN-03）与 always-on（AN-01）：** always-on 是体验，Agent 可以休眠再被唤醒。跨窗口续跑靠进度文件、功能清单、Git 和初始化脚本，不能只靠压缩聊天。这解决「下次如何接着做」，不单独解决「秘书会不会被占住」。

**OpenAI Codex ExecPlan（OA-06）与 long horizon（OA-07）：** ExecPlan / 外部化状态是约定：后续执行者应能主要靠计划文档和仓库实况接手。OA-07 文内示例是一次实验，不是生产调度规范。本机 `oss-ref/codex` `529d965` 中 `codex-rs/ext/goal/templates/goals/continuation.md` 有对应句：*「Use the current worktree and external state as authoritative.」* 这支持「检查点 + 产物优先于旧对话」，但不足以画出 Codex 产品内部的完整委派状态机。

**Claude Code（CC-01–CC-07，仅文档，未实测）：** `TaskCreate/Get/List/Update` 存在，Update 可改 dependencies；agent teams 实验性、默认关、不能跨 session 共享。官方建议顺序或同文件工作用单 session / 普通子 Agent。新的 subagent 调用默认是新实例，要保留完整历史需 SendMessage。压缩后不重新加载已总结消息；崩溃中的工具不自动重跑；随进程结束的后台工作不会自动重启。worktree 隔离的是 checkout，不是凭证和网络，且不能挡住所有写回主仓库的 shell。

**Google ADK（GO-01 / GO-02）：** 强调显式可暂停/恢复的耐久状态，以及 session 状态 ≠ 跨会话记忆。用于核对概念分层，不是 PalBot 要引入的框架。

### 26.6 本轮新搞清的控制流程点（供设计直接引用）

这些不是上一轮已经交付过的浅层要点（Task / Run / Worker 三分、异步 ≠ 默认同步子 Agent、映射应落盘等），而是把「控制流如何转弯」核清楚之后的结论：

1. **「先返回一个 id」仍可能堵住前台。** OpenClaw 的 `sessions_spawn` 与 Deep Agents 异步子 Agent 是「接受即返回」。Hermes 则取决于会话类型和 `gateway_mode`：同一 `delegate_task` 既可以立即返回 handle，也可以在工具调用内等待。PalBot 必须规定：委派工具在程序层立即返回，并且秘书**结束本回合**；不能只加一个看起来像异步的工具名。
2. **Run 结束、Session 结束、Task 完成是三件不同的事。** OpenClaw 原文写明 run outcome 不等于 overall task complete。Comma 原文写明 Agent Task 不是 Runtime Session，对外 status 由 Router / Conversation 持有。PalBot 若只保存「某个 worker 进程还活着」，第二天会丢事。
3. **完成可投递，不等于执行可恢复。** Hermes 能在重启后补投已写进 `state.db` 的完成事件，但明确不 resume 运行中的 child，并标为 `unknown`。OpenMausBot 对已产生对外副作用的 cut turn 拒绝重跑。Comma 写明不自动重放中断的副作用。PalBot 首版应与现有 ShellJobs 一致：进程退出则停止 Run，任务与检查点保留，再派时从检查点核对现场，而不是假装 worker 一直活着。
4. **追加必须走「查已有工作 → followup/steer」，而不是再 spawn 一份。** OpenClaw 把这一点写进工具说明；OpenMausBot 对运行中工作走 steer，对停住的问题走答题。这直接支持秘书的 `list_tasks` / `get_task` / `append_task`。
5. **空闲才唤醒、同一结果只醒一次** 是可抄的产品纪律（OpenMausBot I2/I9），和 PalBot 已有的完成收件箱、连续唤醒上限是同一类问题。
6. **独立上下文默认并不给出独立可写工作区。** Hermes 默认共享 cwd，worktree 失败还会静默退回共享；Deep Agents 默认还共享 backend；Claude / OpenClaw 的 worktree 是可选项且不是沙箱。这巩固首版「同项目串行写入」而不是先上 DAG 或自动 worktree。
7. **检查点是约定 + 程序触发，不是模型自觉就能保证。** Anthropic / Codex 都把进度放到窗口外的文件；Comma 提供 `loop.state.put`。文档会过时，恢复仍以磁盘 / git 实况为准。

### 26.7 对 PalBot 方案的指向

完整逻辑与技术方案见独立草案 [palbot-secretary-and-workers-design.md](palbot-secretary-and-workers-design.md)。它把上述控制点收成：一个秘书入口、程序落盘的 Task↔worker 映射、委派后立即结束秘书回合、默认任务目录但不强制文档三件套、检查点由程序触发、通知克制并带精确任务编号。草案状态是调研后方案，**尚未批准实施**。

### 本轮新增来源（短 ID 不与前轮重复）

| ID | 标题 / 对象 | 位置与版本 | 日期 | 路径或 URL | 关键论点 | 适用边界 |
| --- | --- | --- | --- | --- | --- | --- |
| OM-02 | OpenMausBot runtime contract 与不变量 | 本地 oss-ref，HEAD `7117517` | 访问 2026-11-17 | `docs/runtime-contract.md`；`server/runtime/types.ts`；`server/runtime/invariants.ts` | Assignment + SQLite；I2/I8/I9；steer；查询工具不阻塞 | 未逐步追踪 `runtime.ts` |
| OC-02 | OpenClaw session 工具与 yield 交接 | 本地 openclaw，HEAD `f77032845` | 访问 2026-11-17 | `docs/concepts/session-tool.md` 第 114–122、532、541 行等；`docs/concepts/subagent-yield-handoff.md` | spawn 立即返回 runId；run ≠ 任务完成；yield 结束的是当前执行不是委派工作 | 文档，未追踪 Gateway 实现 |
| HE-02 | Hermes delegation 与 `delegate_task` | 本地 hermes-agent，HEAD `1fcc57e6` | 访问 2026-11-17 | `website/docs/user-guide/features/delegation.md`；`tools/delegate_tool.py` 约第 552 行 | handle 或同调用等待是分叉；重启不 resume 运行中 child；默认共享 cwd | 未逐步追踪线程池完成路径 |
| CM-02 | Comma Task / Session / 检查点 / 恢复 | 本地 comma，HEAD `66ab3dc` | 访问 2026-11-17 | `docs/architecture/DOMAIN_CONCEPTS.md` 约 618 行；`PRODUCT_MODEL.md`；`docs/salix/tasks-background-execution.md`；`docs/agent-runtime.md` 第 115 行；`docs/compute-devices.md` 第 96 行 | Task 不是 Runtime Session；一 Task 一 Worker；`loop.state.put`；不自动重放中断副作用 | 文档；空工作区属于其 station/VM 模型 |
| CX-01 | Codex continuation 模板（外部状态优先） | 本地 oss-ref/codex `529d965` | 访问 2026-11-17 | `codex-rs/ext/goal/templates/goals/continuation.md` | 以当前 worktree 与外部状态为权威 | 模板句，不是完整调度实现 |

前轮 LC-05/LC-06、AN-01/AN-03、OA-06/OA-07、CC-01–CC-07、GO-01/GO-02 在本节继续有效。

## 27. Codex 只读笔记对照与设计收紧（t1038）

- 性质：只读对照。不构成实施批准。
- 笔记：[task-067-oss-control-flows.md](task-067-oss-control-flows.md)，用户经 Codex 于 2026-11-17 22:05（北京时间）写入；四个仓库 origin 与 HEAD 为 OpenMausBot `7117517`、Comma `66ab3dc`、OpenClaw `f77032845`、Hermes `1fcc57e6`，与第 26 节一致。
- 笔记本身声明：未运行产品或测试；文档声明不等于实现已全部验证；未做故障注入或并发测试。

**不需要推翻的：** 第 26.6 节五条主控制点，以及设计草案的主路径（程序落盘 Task、委派后结束秘书回合、追加进同一任务、退出停 Run 但保留检查点、同项目串行写入）仍然成立。

**需要收紧、已写入设计草案的：**

1. **「返回 id」和 `background=true` 都不是不阻塞保证。** 笔记用代码实证写明：Hermes 只有 background 且 session 不 join 才走后台派发；没有可接收完成事件的唤醒会话时同步执行；线程池拒绝且尚未派出时整个 batch 同步回退。OpenClaw 的 cloud-worker 可能先等 provisioning。Comma 的 active Router 不能 yield；OpenMausBot 同一 conversation 的运行中回合串行，宿主 `canStart` 仍能延迟派发。PalBot 必须规定：委派在程序层立即返回（排队或失败也立刻返回），并且不得有隐藏的同步回退。
2. **追加要指向指定 Task，且 queued 不等于已改道。** Comma 写明追加到指定 Task，不选最近活跃 Task。Hermes 的 steer 进入下一 iteration 的工具结果，不切断正在执行的工具。取消必须在程序层停止该 Task 的 Run：Hermes 当前 turn 的 stop 或 followup 不会取消顶层 background batch。
3. **重启恢复要比「再派一次」更谨慎。** OpenClaw：registry hydration ≠ live executor，不能只见缺少 endedAt 就认定后台仍在工作；启动只恢复 root，孩子不独立 resume。OpenMausBot：有已知向外副作用则不以同一 cut turn 重跑；「没有记录」不等于「没有发生」。Comma Loop 的每小时三次重载不得套到普通 Task。
4. **四个项目都未找到强制校验业务进度文档内容的机制**；PalBot 的程序触发检查点是主动约束。也未找到统一的跨 worker 文件写锁，这巩固首版同项目串行写入。
5. **危险审批失败应关闭。** Hermes 子 agent 审批回调有默认拒绝 / 显式自动批准路径，不能把所有 worker 写成可直接询问用户。PalBot 仍由秘书侧送达审批；无法送达或超时时，危险操作默认拒绝。

**明确仍是空白、不装作已经核完：** Comma 与 OpenClaw 主链主要依据文档；OpenMausBot 宿主到引擎上下文恢复、Hermes worktree 清理与 durable ledger SQL、OpenClaw 物理存储映射，笔记本身标为未完成追踪。没有运行时或故障注入证据，不能为「秒回」或「零损失」背书。

对应设计草案修订见 [palbot-secretary-and-workers-design.md](palbot-secretary-and-workers-design.md) 第 2、4.3、5、6、11–13 节。三项仍待拍板的分歧未变。

### 本轮新增来源（短 ID 不与前轮重复）

| ID | 标题 / 对象 | 位置与版本 | 日期 | 路径或 URL | 关键论点 | 适用边界 |
| --- | --- | --- | --- | --- | --- | --- |
| CF-01 | 四个 OSS 完整控制流程只读笔记 | PalBot 文档，对照 oss-ref 上述四个 HEAD | 2026-11-17 | [task-067-oss-control-flows.md](task-067-oss-control-flows.md) | 返回 id 仍可能阻塞；steer 不切断当前工具；hydration ≠ live executor；无统一文件写锁；无强制进度文档校验 | 静态阅读，非运行验证；部分主链仍是文档声明 |
