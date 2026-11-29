---
id: task-122
title: 定时规则加载故障隔离
status: todo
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

- [ ] 截断 JSON、实际不匹配的结构/规则、读取失败等合成情况：主秘书可完成假模型回合，Worker/记忆正常启动或用既有接线夹具验证；有明确故障提示与日志。
- [ ] create/list/cancel 不误报成功或空规则，原文件字节不变；未启动线程正常关闭。不存在文件/合法规则仍按原合同运行，恢复有效文件后重启可用。
- [ ] 既有到期登记去重、一次性/周期/不补跑、权限与 Worker 工具回归通过。定向隔离验收。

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
