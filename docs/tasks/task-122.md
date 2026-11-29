---
id: task-122
title: 定时规则加载故障隔离
status: done
depends_on: [task-121]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

体检 F2：crons.json 损坏时 CronScheduler.start 抛出错误，Runtime.start 在秘书线程启动前调用，整个入口受阻。正常写入已原子替换，不假设高频损坏，仅修可选功能故障隔离。

## 参考的 OSS 实现

[体检报告](../research/palbot-v1-engineering-audit.md) §OSS 对照：nanobot 955b1edd99 nanobot/cron/service.py:461–485 定时器独立启停。复用现有 PalBot scheduler 与 Runtime 启停边界，不移植调度架构。

## 如何做（技术实现）

crons.py:165–183、runtime.py:241–261。定时规则文件读取、解析、必要结构/调度校验或启动相关 I/O 失败时安全禁用当前定时能力，记录脱敏明确原因并通过启动入口向用户说明，其他服务照常启动。缺失文件仍为正常初次启动；保持损坏文件原样，不把损坏/不可读当作空规则；所有定时管理工具（create/list/cancel）明确不可用，不允许覆盖原文件。不必新增运行状态机，可用已有可选 scheduler 或轻量错误状态；核对 agent.py 的 V1_SECRETARY_TOOLS 与 prompt（即使 scheduler None 也可能宣称可用），既有到期 Inbox 与停机不补跑规则不改，不清理已入箱事件。关闭未启动 scheduler 安全。只捕获合理的输入/I/O 故障，不把任意内部编程错误吞掉；如必须调整结构校验，仅覆盖实际会造成启动或执行失败的字段，不引入新 schema 框架。

## 要创建或修改的文件

src/palbot/crons.py、runtime.py；必要时 agent.py/tools.py（定时工具可用性及提示）；tests/test_crons.py、test_v1_runtime.py、test_v1_entrypoints.py 或现有对应测试；README 必要说明；本卡、STATE.md。

## 验收标准

- [x] 截断 JSON、不匹配的结构与调度、错误触发时间、读取及启动写入失败均有日志和入口提示，秘书完成假模型回合，Worker 调度及记忆线程正常启动。
- [x] create/list/cancel 明确不可用，失败文件字节不变。修回有效文件后重启可用，未启动线程可关闭。
- [x] 已登记的到期输入仍消费，到期去重、一次性/周期/不补跑、权限与 Worker 工具隔离回归通过。

每卡运行对应隔离定向回归、Ruff、任务一致性与 diff 检查；三卡全部完成后统一运行隔离全量（不要求每卡重复全量），记录实际失败与限制，禁止隐藏偶发失败：

```sh
sh scripts/test_background_workflow.sh tests
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不自动修复/清空/重命名规则文件，不迁移 SQLite、不做备份恢复系统、不把真实核心账本错误降级为无数据。

## 备注

依据[决定049](../decisions/049-V1工程收口首批故障隔离.md)。

V1 工具表原先会在调度器缺失时仍提供管理工具。改为根据 Runtime 注入的同一个调度器组装工具与提示，保留对已入箱 `cron_due` 的说明。日志与用户提示仅含错误类型。

隔离定向 `tests/test_crons.py tests/test_v1_runtime.py tests/test_v1_entrypoints.py tests/test_worker_tools.py tests/test_task_tool_guidance.py` 为 53 项通过，6 条既有 PTB 弃用提示。Ruff、任务一致性和 diff 检查通过。
