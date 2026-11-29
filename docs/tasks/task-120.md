---
id: task-120
title: V1 工程体检：全项目只读审查与收口方案
status: todo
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

- [ ] 覆盖矩阵逐项列明全部 44 个基线源码模块、提示词/skill、65 个基线 tests 文件及项目设施；若 HEAD 变化报告实际数量/范围，不把抽样冒充全面审查。
- [ ] 提供真实依赖/关键业务数据流、候选循环和已接受取舍；按实际影响分级，明确事实、推断和待证伪；无证据不宣称 dead code 或缺陷。
- [ ] 隔离全量、Ruff、任务一致性与 diff 检查有原始摘要、运行环境和失败/限制；不得伪称验证本机正式服务。至少核查当前运行日志可观测性与已观察/未观察的稳定性证据。
- [ ] 文档、依赖、测试、开源发布缺口逐项记录，提出必要而可执行的分批候选方案。报告交用户与 ChatGPT 审查，所有业务代码保持不变。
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
