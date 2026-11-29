---
id: task-134
title: 现行文档与测试治理
status: done
depends_on: [task-133]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

现行 README 和 testing 指南仍以旧开发习惯为主；历史焦点重复、部分说明不区分旧 Runtime 和正式 V1，且推荐测试命令需明确隔离。

## 参考的 OSS 实现

复用 [体检报告](../research/palbot-v1-engineering-audit.md)、[核心功能保护矩阵](../research/palbot-v1-legacy-cleanup-plan.md#必须保护的功能矩阵)、[目录迁移验收](../research/palbot-v1-package-layout-plan.md)。复用 [工程体检 OSS 对照](../research/palbot-v1-engineering-audit.md#oss-对照) 与 [目录迁移验收](../research/palbot-v1-package-layout-plan.md)：nanobot 955b1edd99 .github/workflows/ci.yml:52–65、Pi d57c2d2191 .github/workflows/ci.yml:23–34、open-duet 601282f77d .github/workflows/ci.yml:64–75、letta-code 233c003449 .github/workflows/ci.yml:179–185。参考隔离、锁定依赖、无凭据 PR 测试与构建，按本机 oss-ref 实际源码补充与当前任务直接相关的证据，不照搬发布架构。

## 如何做（技术实现）

核查 7 子包实际行为、config.example.toml/.env.example、README、docs/guide、deployment、testing、AGENTS、STATE、决定索引。以当前源码为准修正现行说明，区分正式持久 Runtime 和旧测试便利构造；推荐已有隔离脚本作为完整测试命令，明确 uv sync 与测试边界、macOS sandbox/音频、MIRIX 可选及实际已知局限。整理 STATE 当前焦点和待办（保留任务索引与历史决定/卡正文，不擅自完成 042 或其他待裁决任务），提供研究导航而非重写历史。抽查已有重复/脆弱测试，只有明确证据、等价合同且低成本才调整；F5 已在 125 迁移，勿重复修。没有必要则不改测试，避免扩大生产重构。

Codex 保留独立反审、缩小范围和否决权；不合理或无法安全验证的候选可保留并记录，不能为交差修改业务、删有效测试、掩盖失败或扩大权限。逐卡认领、定向验收、独立提交；最后统一隔离全量。正式服务、真实用户数据、未提交资料、密钥和本机配置不参与测试或公开材料。

## 要创建或修改的文件

docs/guide/、docs/testing.md、docs/deployment/、现行索引、AGENTS/STATE、必要 README 段；若确需测试小改先记录证据和等价合同；本卡。

## 验收标准

- [x] 现行命令、链接、配置和主要合同可核对；明确隔离全量与联机诊断区别、旧数据与重启边界；有效历史和待办保留。测试改动如有需定向通过并记录，不以覆盖率或数量为目标。
- [x] 按卡定向检查、Ruff（如涉及代码）、任务一致性与 diff；最终 137 统一隔离全量。

## 不要做的事

不重构业务、不改真实数据、不擅自清理原工作区、不引入无必要的设施或改变产品行为；不擅自决定许可、公开发布或上传私人信息。

## 备注

[决定052](../decisions/052-V1文档测试与发布准备.md)；[预审范围](../research/palbot-v1-release-preparation-scope.md)。

测试文档以隔离脚本为主，区分正式持久 Runtime、组件便利构造与联机诊断；更新部署、指南和索引，并把旧验收折叠保留。487 个现行仓库内链接、plist、Ruff、任务一致性与 diff 检查通过，定向 66 项通过。复查 F5 已使用持久通知验收，保留现有测试与产品代码。
