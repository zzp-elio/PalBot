---
id: task-109
title: 每批 Inbox 被动检索与固定位置投影
status: done
depends_on: [task-108]
created: 2026-11-28
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

仅主动查不满足秘书自动获得历史背景的目标；临时记忆必须不污染原始日志，同时维持同批工具循环中的固定位置。

## 参考的 OSS 实现

MIRIX `evals/task_agent.py` 的 search_memory 与双次检索；Hermes `1fcc57e6` turn_context.py 和 OpenClaw `f7703284` project-memory-bootstrap.ts 的有界前台准备；Pi 的原文与投影分离。PalBot `_accept_v1` 与 `_inject_v1` 的实际认领差异已被 Codex 反例确认。

证据与适用范围：[审查收口](../research/palbot-mirix-memory-v1-review-resolution.md)、[Codex 第一轮报告](../research/palbot-mirix-memory-v1-independent-review.md)、[详细设计 r2](../research/palbot-mirix-memory-v1.md)。

## 如何做（技术实现）

- `_accept_v1` 在 claim 成功后记录实际批次事件，清旧 Memory；不把 pending 保护集当触发信号。首个业务请求前连续认领可合并（实施取舍）；正常运行中每个新接受批次独立检索。
- 保持既有压缩检查，之后用秘书当前完整有效上下文、Core 和真实任务状态强制一次辅助 `search_memory` 函数调用，只构造一个 Query，不执行业务工具，不写 history/usage 边界/UI。调用适配层多路召回，程序去重，无 LLM 过滤。
- 在原文 anchor 后插入合成历史数据；先按 checkpoint 裁剪，再插入临时项，再一次 merge/build_input，避免 stale reasoning 分段。工具循环固定位置，下一批移除；压缩移除锚则丢弃。正常 prompt 明确无关忽略。
- 被动独立开关，测额外耗时，初始总预算 30s（20+10），不声称 SDK read timeout 即硬截止。取消与超时结果不得泄漏至后续批次，失败正常工作。

## 要创建或修改的文件

`src/palbot/runtime.py`、`agent.py`、`compaction.py`、`wire.py`（必要时）、`memory.py`、`prompts/secretary_memory.md`、`tests/test_memory_passive.py`（新增）、`tests/test_v1_inbox.py`、`tests/test_v1_runtime.py`、`tests/test_compaction_runtime.py`、`tests/test_wire.py`；本卡与 STATE。

## 验收标准

- [x] 首批、同渠道插话、通知、cron、重新认领零新增历史均正确触发；未 claim、空轮询、重试不触发。
- [x] 辅助调用只生成参数，无业务工具执行、无 JSONL 写入；正常模型输入保留固定 Memory 位置，下一批替换，失败清旧。
- [x] 压缩和 stale reasoning 投影正确，工具对不被拆开，原始历史/通知/用量不变。
- [x] 假模型与服务慢/错/取消不阻断正常降级；实测前台准备、检索、首响并记录缓存命中；不预判延迟是否可接受。

```sh
uv run pytest tests/test_memory_passive.py tests/test_v1_inbox.py tests/test_v1_runtime.py tests/test_compaction_runtime.py tests/test_wire.py
uv run ruff check .
uv run python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不增 LLM filter、Skip 决策、强行截短有效上下文、每次工具轮重新检索或后台任务持久化。

## 备注

依据[决定 045](../decisions/045-秘书长期记忆接入MIRIX.md)。用户已明确本轮架构取舍；本机核对编号及当前工作树后按 AGENTS.md 一次认领一张卡。实际测试结果尚未产生；不得提前勾选验收项。

2026-11-28 本机定向回归 61 项通过，ruff、任务一致性和差异检查通过。真实隔离秘书与 MIRIX 对合成 Juniper 问题查得正确标识。查询生成 17.204 秒（输入 1216、缓存 1024、输出 81 tokens），双路检索 4.497 秒，自动准备共 21.702 秒，提交至首字 28.76 秒，完成 29.11 秒，业务输入 4066 tokens、缓存 0。单次样本表明体验代价，仍按 r2 保留开关与已确认流程。
