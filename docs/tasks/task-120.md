---
id: task-120
title: V1 工程体检：全项目只读审查与收口方案
status: done
depends_on: [task-119]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

PalBot 已完成主要功能与日志收口，真实使用后需要降低维护复杂度并为开源发布做准备。用户明确要求全身大体检，先读真实代码、查历史兼容和文档、判断影响，不以完美主义驱动重构。初始扫描见[审查范围及证据](../research/palbot-v1-engineering-audit-scope.md)。

## 参考的 OSS 实现

本机参考根 /Users/zzp/zzp/oss-ref/。复用 [Pi agent loop](../research/pi-agent-loop.md)、[OSS 控制流对照](../research/task-067-oss-control-flows.md)、[后台停止](../research/oss-stop-and-background-work.md)、[日志 V2 独立审查](../research/palbot-observability-v2-independent-review.md) 已有证据（Pi d57c2d2 apps/p2/src/runtime/logs.ts；OpenCode 893e8dc4 packages/util/src/observability/logging.ts；nanobot 955b1ed nanobot/utils/log_config.py）。本机补充相关 OSS 的模块边界、测试/依赖与发布组织源码证据，具体 commit、文件路径、核心机制及适用性记入报告。不得因为参考项目有分层就照搬。

## 如何做（技术实现）

1. 固定基线 SHA，核对工作树与远端、历史任务/决定及未提交文件的归属。正式使用日志只在本机按需只读检查脱敏的事件/计数，记录可复核统计，不提交私密正文，不接触凭据或真实历史内容。无真实压缩样本就说明，不人工触发正式大压缩。
2. 遍历所有生产源码、提示词/内置 skill、测试、脚本、配置、依赖与 docs。建立 AST 导入图，区别 top-level、局部、TYPE_CHECKING、动态导入；核对主要调用链、依赖环与职责，不把环或大文件机械当 bug。检查资源生命周期、持久化、并发、退出/恢复、异常降级、安全与脱敏。
3. 核实历史遗留、废弃路径、重复实现、未调用函数、过时配置及依赖候选。追踪公开 API、entry point、测试和动态引用；特别关注初始扫描中的旧 Runtime/Inbox 分支、ShellJobs 与 SharedShellJobs、session 持久化路径，勿预设删除。识别已明确接受的有限重复、队列、退出等取舍，不重新追求 exactly-once。
4. 检查测试覆盖真实合同、测试隔离、重复/脆弱夹具、故障场景及全量基线。用现有隔离脚本/临时 HOME；禁止真实模型、Telegram 或正式 MIRIX/SQLite/JSONL 写入，不擅自安装或变更依赖。
5. 核查 README、STATE、决策/任务链接、指南与实际配置/启动一致性，识别历史文档与现行文档；检查开源准备（许可证、平台/安装、CI、演示安全、发布流程）。不提前选择许可证、发布版本或生成展示材料。
6. 输出分级、可追溯的审查报告及小批候选修复/整理顺序。每项说明证据、实际影响、最小建议、需保留合同、测试及是否需用户决定。先给 ChatGPT 独立审查，再由用户讨论决定具体修复任务，不在本卡中实现。

## 要创建或修改的文件

新增 docs/research/palbot-v1-engineering-audit.md；本卡与 STATE.md 的状态和验收记录；必要的纯调研证据附件（脱敏、精简，不能含本机私密数据）。不修改业务代码、测试、运行配置、依赖或正式服务。临时分析脚本与测试产物不提交，除非另有明确批准。

## 验收标准

- [x] [覆盖矩阵](../research/palbot-v1-engineering-audit-coverage.md) 逐项列明基线全部 350 个跟踪文件，含 44 个源码模块、65 个测试文件及提示词、Skill 和工程设施。
- [x] [体检报告](../research/palbot-v1-engineering-audit.md) 提供实际导入边和主链交接图，区分缺陷、维护债务、既有合同与待证伪项。
- [x] 两轮隔离全量、Ruff、任务一致性与 diff 检查均有记录。首轮 1090 通过、1 个旧 TUI 通知测试失败，复跑 1091 通过，定向三次通过。正式日志只读聚合，缺少真实压缩和 Worker 班次样本。
- [x] 报告含测试、文档、依赖及发布准备的分批候选，交用户及 ChatGPT 审查。业务代码、正式服务与数据未改动。
```sh
sh scripts/test_background_workflow.sh tests
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不修代码、不移动目录、不删旧接口/测试/历史文档、不改权限、数据库、压缩与记忆合同；不重启 PalBot/Docker/MIRIX、不提前部署 MIRIX PR、不引入企业级框架或强制重构，不因代码长度或覆盖率机械优化。遇到严重问题单独报告，不未经批准顺手修。

## 备注

用户 2026-11-29 确认启动全项目工程体检。此卡仅审查，非后续代码方案批准；之前 042 和本地历史草稿归属待审查。不要求等 MIRIX 上游 PR 合并，正式部署与图恢复另按 MIRIX 管理分支推进。

2026-11-29 审查基线为 `58b32f61799b15094804060665cd350002c8f430`。使用独立 worktree 保留原工作树的未提交文档与草稿。实证 Telegram headless 通道死亡后主进程仍等待、损坏 cron 文件阻断启动、媒体目录异常阻断普通文字三项故障。wheel 和 sdist 可离线构建，包内资产与帮助入口通过，未验证全新主机安装。后续修复、兼容清理、目录或公开发布均等待讨论，不在本卡实施。
