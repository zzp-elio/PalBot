# 记忆系统与上下文压缩：参考备忘（尚未建卡）

> 2026-11-12（北京时间）讨论记录。这不是技术方案，也不是决定；路线图里「记忆系统」和「上下文压缩」仍未建卡。轮到时先按本文对照开源实现做正式调研，再在 `docs/decisions/` 拍板、建卡。当前先把 045、042 收完，不要提前动手实现。

PalBot 目标见 `AGENTS.md` 第 6 条：记得用户本人和各个项目，跨会话不忘。现状只有会话历史 `~/.palbot/<会话>.jsonl`，没有长期记忆，也没有上下文压缩。task-036/038 的「记住」是审批命令，和这里说的记忆不是一回事。

## 两件事要分开

- **长期记忆**：从经验里得到、存到会话外面、以后可以再读的知识（用户偏好、项目约定、已验证的规则）。
- **上下文压缩（compaction）**：同一段对话窗口满了以后，用摘要替换旧轮次，好继续聊。这不是长期记忆。

Anthropic 在 [The components of agent memory](https://www.anthropic.com/research/components-of-agent-memory)（2026-11-06，Lance Martin）里把「agent memory」严格限定为前者，并明确排除：改模型权重、单次对话里的 in-context learning，以及 compaction。PalBot 路线图把这两项分开，与之一致，正式调研时也不要合并成一张含糊的卡。

## 设计原则（Anthropic 这篇文章）

正式调研时把这篇文章当作详细的原则参考，而不是可照抄的代码。要点：

1. **记忆是对未来的预测。** 写下一条规则，等于打赌以后还用得上。该记的是环境不会自动告诉你的东西（策略、已验证的规则、踩过的坑），不是每一步的原始状态。
2. **克制比堆得全更重要。** 他们用玩《宝可梦》说明：Sonnet 3.7 写了 413 个文件，记忆不断过时，模型忙着整理记忆，只拿到 1 个徽章；更克制的模型只留大约 9 个文件加一份 `global.md`（当前目标、计划、自己定的记忆规则），走得更远。
3. **告诉模型记忆是干什么用的，不要先规定必须怎么写。** 「只记失败」这种固定规则会削弱更强的模型。较弱的模型则往往不会主动读记忆、不会去验证猜想，需要更明确的提示。PalBot 不一定总跑最强模型，这一条在写提示词时要考虑。
4. **注入每轮上下文的顶层必须小。** 错误的笔记如果被注入，会污染之后每一次会话。Claude Code 的做法：只把 `MEMORY.md` 的前 200 行或 25 KB 注入，当作目录，其余按需去读。
5. **Dreaming（睡眠时间整理）** 的用处是：对照原始会话记录纠错、建 wiki 这类索引、把重要笔记提升到顶层、跨会话补洞。文章直接引用了 Letta 和 Berkeley 的 sleep-time compute。注意：wiki 也可能长得比原文还大、什么都没抽象，不能默认「多整理就更好」；dreaming 有计算成本，要控制节奏。什么时候在会话里写、什么时候放到后台整理，文章当作未决问题。

## 实现对照（轮到时再逐个读源码）

本地参考在 `/Users/zzp/zzp/oss-ref/`（只读）。不要只参考其中一个。

| 对象 | 位置 | 用来对照什么 |
|---|---|---|
| Letta Code | `oss-ref/letta-code`（[GitHub](https://github.com/letta-ai/letta-code)） | **实现上的第一批对照。** MemGPT 同一拨人做的 coding agent：根记忆文件（如 `MEMORY.md`）进系统提示词，其余按目录推迟加载，用 Memory 工具一层层打开；有 compaction；记忆可用 git 跟踪（MemFS）。与 PalBot「记得用户和各个项目」最对口。第一版不要把 MemFS、dreaming、Cloud、mods 整套搬过来。 |
| Hermes | `oss-ref/hermes-agent` | **更简单、可能更接近第一版。** 两个有字数上限的文件：`MEMORY.md`（约 2200 字符）和 `USER.md`（约 1375 字符），存在 `~/.hermes/memories/`，会话开始时注入提示词；Agent 用 `memory` 工具增删改。文档：`website/i18n/zh-Hans/docusaurus-plugin-content-docs/current/user-guide/features/memory.md`。压缩见同目录的 context-compression 文档。 |
| OpenClaw | `oss-ref/openclaw` | 同样是个人助手里的记忆与压缩，和 Hermes 一起作为「先抄成熟的、不要过度设计」的对照。 |
| EverOS | 尚未克隆；[GitHub](https://github.com/EverMind-AI/EverOS) | 本地优先的 Markdown 记忆运行时。Raven 的跨会话记忆主要走它。正式调研时对照 EverOS 本身，不要把整个 [Raven](https://github.com/EverMind-AI/Raven) 宿主搬进 PalBot。Raven 的 [`evolver`](https://github.com/EverMind-AI/Raven/tree/main/evolver) 更相关的是 RSI 研究（搜索策略目前是人手写的 SOP，不是把搜索策略放进搜索空间），不是 PalBot 记忆的第一参考。 |
| Pi、Codex、Hermes 的 compaction | `oss-ref/pi`（如 `packages/coding-agent/docs/compaction.md`）、`oss-ref/codex`、`oss-ref/hermes-agent` | **上下文压缩**更该先看这些，它们和 PalBot 现在的会话模型更近。 |

## 动手条件

在 task-045（配置与密钥分离）和 task-042（待讨论事项）收完之前，不建记忆或压缩的实现卡，也不改相关代码。轮到时：按 `AGENTS.md` 先调研、讨论、拍板，再写卡。
