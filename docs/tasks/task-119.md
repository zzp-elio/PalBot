---
id: task-119
title: 被动记忆召回增加保守跳过决策
status: done
depends_on: [task-118]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

每批 Inbox 现有辅助请求强制 search_memory，即使问候也进行 MIRIX 两路检索；用户希望在明确不需要历史时跳过。先保留独立规划，减少无效检索，不承诺省去规划模型耗时。

## 参考的 OSS 实现

既有[V1设计](../research/palbot-mirix-memory-v1.md)的单次辅助调用、主动检索与错误降级，以及[V1验收](../research/palbot-mirix-memory-v1-validation.md)的阶段耗时。固定 MIRIX 9077e4b rest_api.py:4341–5195 已有 query 检索；PalBot memory.py:405–440 为当前强制 planner。见[本轮源码核对](../research/palbot-interaction-followup-2026-11-29.md)。认领时核实 oss-ref 中相关 Agent 记忆选择机制及实际中转对 schema 的支持；不另造一个分类模型。

## 如何做（技术实现）

同一次现有辅助模型请求允许返回 search(query) 或明确 skip。建议只供规划器使用的严格函数 schema（action 为 search/skip，query 在 search 时为非空有界字符串、skip 时为空），继续强制一个合法结构化决策；实际 schema 以中转支持为准，不增加第二次生成请求。不改正常秘书 search_memory 工具。Prompt 要求仅在明确不需历史时 skip（普通问候、纯当前上下文可答且不需要个性化的任务等），历史指代/偏好/延续任务/个性化及不确定时 search。不要使用固定短词黑名单。沿用完整有效上下文/Core、触发边界、20/10/30 秒预算、锚点、取消、迟到丢弃和下批清除旧召回。合法 skip 不访问 MIRIX，不注入空错误提示或旧召回。错误/非法决策仍按既有降级，不伪造合法 skip。INFO 记明确 skipped 与失败/空检索区分；DEBUG 继续脱敏限长 query/ID。正常秘书可主动检索作为补充。

## 要创建或修改的文件

src/palbot/memory.py、agent.py（仅规划工具接线所需）、tools.py（若 schema 放此）、现有 secretary memory prompt（若说明需要）、tests/test_memory_passive.py、tests/test_memory.py、tests/test_agent.py 或对应测试，README.md、本卡、STATE.md、必要的调研补记。

## 验收标准

- [x] 合法 skip：规划只调用一次 SDK，MIRIX 零调用、正常回复继续，旧投影清除，日志为 skipped。合法 search：一次 SDK 规划后原有 embedding/BM25/graph union 及注入路径不变。
- [x] malformed/错误/超时/取消/迟到不是合法 skip；不新增等待、不泄露正文，不污染下一批。已有主动记忆工具、Core、插话及压缩回归通过。
- [x] 使用假模型验证契约；如进行真实模型性能和决策质量对照，只用合成材料与隔离环境，分报规划、检索、首字，说明实际样本而非预设收益。明确仍有规划调用延迟。

```sh
sh scripts/test_background_workflow.sh tests
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不移除现有主动检索、Core 或被动开关；不另增 LLM、模型配置、硬编码词表、检索重排或大规模延迟优化；不触碰正式库。

## 备注

依据[决定047](../decisions/047-显式记忆与按需被动召回.md)。真实使用反馈后再考虑更轻量的规划或全自主检索。

范围补记。最终回归复核发现上一卡的同步消费者在清除唤醒信号时可能覆盖同时到来的停止信号。补 `src/palbot/memory_sync.py` 中的停机复查和 `tests/test_memory_sync.py` 并发回归，保证空闲消费者可退出。

验收。最终隔离全量 1091 项通过，停机修正后的记忆定向 43 项通过。合法 skip 在单次规划后直接继续，旧投影已清除。测试覆盖 search、非法参数、未完成、取消和迟到。实际 Responses 中转只用一条合成问候核对严格函数结构，返回合法 skip。规划调用仍在，正式记忆库使用不在本次验收范围。
