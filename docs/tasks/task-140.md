---
id: task-140
title: 原工作区安全收口方案
status: done
depends_on: [task-139]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

原 checkout 仍有20项文档修改，避免多工作目录长期混乱。

## 参考的 OSS 实现

复用[候选发布验收](../research/palbot-v1-release-readiness.md)、[目录迁移验收](../research/palbot-v1-package-layout-plan.md)、[工程体检 OSS 对照](../research/palbot-v1-engineering-audit.md#oss-对照)。nanobot 955b1edd99 LICENSE 与 nanobot/agent/tools/sandbox.py:101–130；Pi d57c2d2191 .github/workflows/ci.yml:23–34、nanobot 955b1edd99 .github/workflows/ci.yml:52–65 的构建和隔离验证。根据本卡实际事项补充必要来源，不复制其他项目架构。

## 如何做（技术实现）

复用 task-133 的核查，重新查看 worktree/原 checkout/运行进程与远端状态，确定原工作区20项文档的安全归属、两处重叠文档和备份合并方案。仅在用户已明确批准、已安全备份、确认无活跃进程、可无损同步时才实际合并或快进；否则给出具体方案，保留原目录及 worktree，不让此项阻塞独立候选验收。绝不擅自清理 worktree 或重启。

继续保留独立反审与否决权。只做发布必需事项，不再重构业务；不擅自覆盖、删除、stash、提交或推送原工作区修改；不操作正式服务或真实 SQLite、JSONL、MIRIX 数据。逐卡独立提交、按实际状态登记，最终统一隔离全量；公开前的未决事项必须明确报告。

## 要创建或修改的文件

本卡、STATE 或发布报告的脱敏同步状态；本地修改不提交。

## 验收标准

- [x] 原修改无损，报告实际状态及下一步；若未授权同步，明确仍待用户操作，可完成本卡的方案交付。
- [x] 运行相关定向检查及任务一致性、diff 检查；141 统一运行全量隔离、Ruff、构建与 CI 核对。

## 不要做的事

不扩大到功能开发、重构、正式实例升级或未授权的数据/历史操作。不泄露凭据或私人资料，不为交差强行公开。

## 备注

[决定053](../decisions/053-V1正式开源与发布.md)；[发布方案](../research/palbot-v1-public-release-plan.md)。用户希望一次派发。若卡片有重大阻断，按 AGENTS 标 blocked，不绕过依赖；可先完成不依赖该阻断的只读准备并如实报告。


原工作区指纹复核相同，20 项本地文档变化保留，暂存为空。三个相交文件及 STATE 补丁冲突已有只读核查。继续独立 worktree；不同步或修改原目录、不操作服务。[安全方案](../research/palbot-v1-public-release-verification.md#原工作区保护与升级)。
