---
id: task-112
title: 日志基础与 Worker 按班次留存
status: done
depends_on: [task-111]
created: 2026-11-28
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

Worker 子进程 stdout/stderr 丢弃且无 handler。日志初始化失败会阻止启动，嵌套事件字段也有绕过脱敏的已复现路径。

## 参考的 OSS 实现

本机参考根为 `/Users/zzp/zzp/oss-ref/`。Hermes `hermes_logging.py:75–107,253–287,351–398` 的私有本地轮转与上下文，OpenCode `packages/util/src/observability/logging.ts:16–69` 的 channel 路径与键值字段，Pi `apps/p2/src/runtime/logs.ts:85–157` 的脱敏和有界留存。 版本、比较与保留边界见[独立审查](../research/palbot-observability-v2-independent-review.md#oss-对照)。

## 如何做（技术实现）

复用日志 handler，健全初始化、写入错的有限安全提示及结构脱敏。主日志带 PID、角色与时区，Worker 用许可中的配置和已有班次身份写独立文件。账本确认停写的班次保留最近 30 组。记录启动配置、真实 Worker 进程登记和许可、清理后的退出证据。工具参数只有发送正文和 TTS 使用字符数。

## 要创建或修改的文件

`src/palbot/{logs,runtime,agent,task_notifications,worker_runtime,worker_main,task_store}.py`，`tests/{test_logs,test_v1_worker}.py`，本卡与 `STATE.md`。

## 验收标准

- [x] 日志路径损坏仍可启动，安全提示有界。真实 Worker 并行写独立日志，验证权限、轮转和只回收已确认旧班次。通用正文参数、短助手和 cron 预览仍可查，目标发送类正文只留字符数。

```sh
sh scripts/test_background_workflow.sh tests/test_logs.py tests/test_v1_worker.py tests/test_config.py
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不转发标准输出，不增日志进程，不改调度与许可权威。

## 备注

依据[决定 046](../decisions/046-日志V2与运行关联.md)和[日志 V2 实施设计](../research/palbot-observability-v2-design.md)。


验收记录。隔离定向 85 项通过，含五个真实并行 Worker 独立落盘、保留上限、权限、嵌套脱敏及坏路径。

范围补记。两种出站工具的正文策略由 `src/palbot/agent.py` 的既有 `run_tool` 日志入口执行，验收见 `tests/test_logs.py`。
