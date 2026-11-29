---
id: task-137
title: 发布安全与候选版本验收
status: done
depends_on: [task-136]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

代码已可运行不等于可以公开发布。远端根目录未见 LICENSE、贡献指南和 CI（CI 在 135 补齐），本地工作区有未提交资料，历史可能含隐私或第三方来源。

## 参考的 OSS 实现

复用 [工程体检 OSS 对照](../research/palbot-v1-engineering-audit.md#oss-对照) 与 [目录迁移验收](../research/palbot-v1-package-layout-plan.md)：nanobot 955b1edd99 .github/workflows/ci.yml:52–65、Pi d57c2d2191 .github/workflows/ci.yml:23–34、open-duet 601282f77d .github/workflows/ci.yml:64–75、letta-code 233c003449 .github/workflows/ci.yml:179–185。参考隔离、锁定依赖、无凭据 PR 测试与构建，按本机 oss-ref 实际源码补充与当前任务直接相关的证据，不照搬发布架构。 参考现有 [隔离 wheel 端到端验收](../research/palbot-v1-package-layout-plan.md#安装包验证)；针对许可仅调查来源与兼容性，不代用户作法律选择。

## 如何做（技术实现）

检查跟踪文件、可访问 Git 历史、gitignore、配置示例、第三方引用/复制代码及依赖许可证、文档/截图中的私人信息、凭据与本地身份。仅本地扫描，不打印秘密、不要上传疑似值，报告脱敏类别与位置；如发现真实凭据/隐私或许可冲突立即报告并标发布阻断，不自动删历史/force push/轮换凭据。提供许可候选及适用理由，用户未决定前不新增 LICENSE/许可元数据、不更改仓库可见性、不创建 tag/Release 或发布包。准备简明贡献说明候选、候选发布检查单及已知限制；统一隔离全量、Ruff、task check、diff、离线构建、必要 wheel 入口/资源与既有真实 Worker/Shell 合成回归。复查 CI 真实状态，记录当前未验证项、用户待决定项及正式服务升级建议（不操作）。

Codex 保留独立反审、缩小范围和否决权；不合理或无法安全验证的候选可保留并记录，不能为交差修改业务、删有效测试、掩盖失败或扩大权限。逐卡认领、定向验收、独立提交；最后统一隔离全量。正式服务、真实用户数据、未提交资料、密钥和本机配置不参与测试或公开材料。

## 要创建或修改的文件

docs/research/palbot-v1-release-readiness.md、本卡/STATE、必要现行文档；不写 LICENSE、不发布、不修改正式服务；扫描工具临时本地运行，敏感证据不提交。

## 验收标准

- [x] 完整候选发布报告与脱敏安全/许可审查、实际 SHA/CI/全量测试/构建收据、待用户决定事项；未通过的发布门槛明确标注。若发现阻断，记录状态并停发布，不将准备完成等同正式发布。
- [x] 按卡定向检查、Ruff（如涉及代码）、任务一致性与 diff；最终 137 统一隔离全量。

## 不要做的事

不重构业务、不改真实数据、不擅自清理原工作区、不引入无必要的设施或改变产品行为；不擅自决定许可、公开发布或上传私人信息。

## 备注

[决定052](../decisions/052-V1文档测试与发布准备.md)；[预审范围](../research/palbot-v1-release-preparation-scope.md)。

候选验收完成。1110 项全量通过，新环境离线构建、安装包资源与真实 Worker/Shell 合成闭环通过。[发布验收](../research/palbot-v1-release-readiness.md)标记现有路径/提交邮箱与 nanobot 通知的公开阻断。授权、公开历史范围、Tag、Release 和正式服务升级待用户决定。GitHub Actions 首跑待统一推送触发。
