---
id: task-107
title: 秘书 Core 快照与主动记忆检索
status: done
depends_on: [task-106]
created: 2026-11-28
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

当前秘书只依赖有效会话历史；接入稳定 Core 与按需历史检索是最小读取闭环。

## 参考的 OSS 实现

MIRIX `mirix/orm/block.py`、`rest_api.py` search；Letta Code `233c0034` 的 maintaining-core-memory 与 memory-reminder.ts、Hermes `1fcc57e6` 的 memory_manager.py。稳定快照与工具职责分开。

证据与适用范围：[审查收口](../research/palbot-mirix-memory-v1-review-resolution.md)、[Codex 第一轮报告](../research/palbot-mirix-memory-v1-independent-review.md)、[详细设计 r2](../research/palbot-mirix-memory-v1.md)。

## 如何做（技术实现）

- `Runtime` 只在启用时持有记忆适配器；启动及 `_save_compaction` 成功后在锁外刷新完整 Core，idle Dream、normal/emergency/overflow 同一成功路径；失败留旧。避免修改压缩成功条件，不等待写入。
- 增加秘书专用 memory system prompt（六类型、当前五类、Graph Fact、无关忽略、当前真人信息优先），完整 Core 在稳定位置作为数据，不当指令。`search_memory(query)` schema 和 dispatch 按现有 tools/agent role 路径接入；主动结果正常落盘、跨回合保留。
- 工具响应有界、错误可理解，记录耗时，已知凭据不进入日志/工具环境；不让 worker/subagent 拿到工具。

## 要创建或修改的文件

`src/palbot/runtime.py`、`agent.py`、`tools.py`、`memory.py`、新增 `prompts/secretary_memory.md`、`tests/test_memory.py`、`tests/test_agent.py`、`tests/test_compaction_runtime.py`、`tests/test_worker_tools.py`、`tests/test_v1_runtime.py`、本卡与 STATE。

## 验收标准

- [x] Core 首次读取、固定位置、压缩成功后刷新一次；失败保旧，失败压缩不刷新；普通回合不改变快照。
- [x] 主动工具对秘书可见、Worker/subagent 不可见，工具调用与结果照常持久化；禁用时旧工具/提示词不变。
- [x] 模拟服务与 PG 离线、空库、超时，秘书正常工作且取消不被吞；不改变原有压缩/Inbox 流程。

```sh
uv run pytest tests/test_memory.py tests/test_agent.py tests/test_compaction_runtime.py tests/test_worker_tools.py tests/test_v1_runtime.py
uv run ruff check .
uv run python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不实现自动召回和后台同步；不增加 Core 实时刷新、分页或缓存数据库。

## 备注

依据[决定 045](../decisions/045-秘书长期记忆接入MIRIX.md)。用户已明确本轮架构取舍；本机核对编号及当前工作树后按 AGENTS.md 一次认领一张卡。实际测试结果尚未产生；不得提前勾选验收项。

2026-11-28 本机定向回归 78 项通过，ruff、任务一致性和差异检查通过。验证首次 Core 只读、成功压缩后刷新与失败留旧、主动结果跨回合持久化、Worker 拒绝伪造调用、工具错误与取消。覆盖使用假模型与隔离数据库，真实秘书端到端接线留 task-110。
