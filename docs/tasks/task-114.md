---
id: task-114
title: 模型请求与上下文维护诊断
status: done
depends_on: [task-113]
created: 2026-11-28
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

现有回合统计看不出普通请求、自动召回规划和摘要请求各用了多少时间和 Token，也难追踪压缩计划与首次压缩后真实用量。

## 参考的 OSS 实现

本机参考根为 `/Users/zzp/zzp/oss-ref/`。Codex `codex-rs/core/src/client.rs:2560–2615` 使用已取得的上游 ID，Pi `packages/coding-agent/src/core/session-manager.ts` 的追加检查点见现有压缩 OSS 调研。 版本、比较与保留边界见[独立审查](../research/palbot-observability-v2-independent-review.md#oss-对照)。

## 如何做（技术实现）

在实际 SDK 请求开始与结束记录用途、应用轮次/尝试、真实用量、可见首字和终止验证。日志串起 compaction 触发、计划、尝试、取消/失败、已耐久检查点及其后首个普通请求的真实 usage。

## 要创建或修改的文件

`src/palbot/{logs,agent,stream,memory,memory_sync,compaction,runtime,worker_main}.py`，`tests/{test_agent,test_logs,test_stream,test_compaction,test_compaction_runtime,test_compaction_worker,test_memory_passive}.py`，本卡与 `STATE.md`。

## 验收标准

- [x] 覆盖无正文、缺使用量、缺终止快照、正常/失败/取消、重试、摘要保存与后续正常边界。不把 SDK 内部重试推测为实际次数。

```sh
sh scripts/test_background_workflow.sh tests/test_agent.py tests/test_logs.py tests/test_stream.py tests/test_compaction.py tests/test_compaction_runtime.py tests/test_compaction_worker.py tests/test_memory_passive.py
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不改变模型请求参数、压缩触发和原会话格式。

## 备注

依据[决定 046](../decisions/046-日志V2与运行关联.md)和[日志 V2 实施设计](../research/palbot-observability-v2-design.md)。


验收记录。2026-11-29：118 项隔离测试通过。核对 Responses 请求起止配对、实际 usage、首个可见文字以及压缩新边界的持久化记录。Ruff、任务卡一致性与 diff 检查通过。
