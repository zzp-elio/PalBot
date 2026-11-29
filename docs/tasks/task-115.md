---
id: task-115
title: 后台账本与通知日志关联
status: done
depends_on: [task-114]
created: 2026-11-28
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

派工、Worker、结果、短助手、Shell 与 cron 的主要事实分散在账本和线程内，无法顺着一次任务排障。

## 参考的 OSS 实现

本机参考根为 `/Users/zzp/zzp/oss-ref/`。nanobot `nanobot/utils/log_config.py:19–55` 的稀疏上下文，sandbox-runtime `README.md:302` 的调用 ID，PalBot 070–099 所引用 OSS 原始交接证据。 版本、比较与保留边界见[独立审查](../research/palbot-observability-v2-independent-review.md#oss-对照)。

## 如何做（技术实现）

给初次 claim、插话及其结算复用 turn。真实派工、许可、工作/结果登记、stop 和停写确认从现有事务后记录。补子助手生命周期、Shell 归属、cron 创建/取消/到期/推进行为。抑制重复调度异常。

## 要创建或修改的文件

`src/palbot/{logs,runtime,agent,task_messages,task_store,tasks,task_notifications,worker_runtime,worker_main,subagents,jobs,tools,crons}.py`，`tests/{test_logs,test_crons,test_v1_runtime,test_v1_worker,test_task_scheduler,test_v1_jobs,test_v1_workflow,test_subagents}.py`，本卡与 `STATE.md`。

## 验收标准

- [x] 通过真实临时 Worker/Shell 将登记、claim、结算、通知和同一 turn 对齐。覆盖 stop、中断、故障降级、cron 去重与空轮询。

```sh
sh scripts/test_background_workflow.sh tests/test_v1_runtime.py tests/test_v1_worker.py tests/test_task_scheduler.py tests/test_v1_jobs.py tests/test_v1_workflow.py tests/test_subagents.py tests/test_crons.py tests/test_logs.py
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不新增状态表，不改既有账本或恢复语义。

## 备注

依据[决定 046](../decisions/046-日志V2与运行关联.md)和[日志 V2 实施设计](../research/palbot-observability-v2-design.md)。


验收记录。2026-11-29：81 项隔离后台测试逐项通过。首次运行有一项因测试夹具禁用文件 Handler 无法读取主日志，启用测试专用 Handler 后以真实 Worker 和 Shell 复验通过。核对同一回合的 Inbox 认领、派工回执和结算，及班次、Shell 停写和结果通知的关联。
