---
id: task-067
title: 调研前台秘书可交互、后台任务与子 Agent（不实施）
status: done
depends_on: []
created: 2026-11-17
---

开始前先读 AGENTS.md 和 STATE.md。

> 来源：用户 2026-11-17 要求对「后台任务 + 子 Agent / always-on / 前台随时可交互 / 跨天回到同一 worker」做深入调研，先不编码。产品方向上，后台任务与子 Agent 一并考虑，定时任务暂不纳入。
> **本卡只覆盖调研与文档索引，不表示实施已获批准，也不授权改 Runtime 或新增工具。** 后续若实施，应另建实施卡并交给 Codex。

## 为什么做

现有开发任务卡不是运行时 Task System，现有后台 Bash 也不是 worker。若直接开工，容易把这三层混在一起。需要先用可核对的官方文档和开源实现，分清概念、对照 PalBot 真实限制，并列出轻量候选与必须由用户拍板的分歧。

## 交付

已完成：中文调研报告 [docs/research/task-067-foreground-secretary-and-workers.md](../research/task-067-foreground-secretary-and-workers.md)。

报告包含：名称核实（DeepSeek Super-agent、Meta Muse、Manus Cue 为独立产品、Grok Bot、Anthropic / Claude Code、OpenAI Codex）；5 个相关实现的深挖；Task / Run / Worker 与后台 Bash 的区分；与 PalBot Runtime、插话、ShellJobs、决定 019/024 的对照；时序与状态图；两种轻量候选；分阶段建议；4 个待用户决策项。未改业务代码，未 commit / push。

## 不要做的事

- 不要在本卡下实现委派、多会话 Runtime、任务表或新工具。
- 不要把调研结论写成已经采纳的决定。
- 不要重写 `docs/guide/` 或已完成任务卡正文。
- 不要提交或覆盖未提交的 task-066 日志改动，也不要触碰真实 `.env`、日志、会话或锁。


## 补充研究（2026-11-17）

同一调研报告已追加第 13–20 节：核对「我们 OSS」完整名单，补读 OpenMausBot / Comma / 记忆相关实现，以及 OpenAI、Anthropic、Google 一手文章。本卡仍只覆盖调研，不表示实施获批。

同一报告稍后追加第 21–23 节：LangChain 官方 Deep Agents（与 DeepSeek Super-agent 区分）、主张→来源对照表，以及带来源短 ID 的账本。仍不表示实施获批。
同一报告再追加第 24 节：按 LC-03 原文与现行决定、代码逐项对照，区分理念一致与已实现。仍不表示实施获批。
同一报告再追加第 25 节：记录 t1032 任务查询建议，并调研共享工作区、DAG 是否必要、长任务如何用文档和检查点续接。仍不表示实施获批。

同一报告再追加第 26 节：按完整控制流程对照 OpenMausBot、OpenClaw、Hermes、Comma 与官方异步子 Agent / 长任务文档，并另写未批准的设计草案 [docs/research/palbot-secretary-and-workers-design.md](../research/palbot-secretary-and-workers-design.md)。仍不表示实施获批。

同一报告再追加第 27 节：对照 Codex 只读笔记 [docs/research/task-067-oss-control-flows.md](../research/task-067-oss-control-flows.md)，并收紧设计草案中易阻塞或误恢复的控制点。仍不表示实施获批。

2026-11-17 t1041：设计草案第 10 节三项已拍板，见 [palbot-secretary-and-workers-design.md](../research/palbot-secretary-and-workers-design.md) 第 10 节。仍不表示整体方案已批准实施。
