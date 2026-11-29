---
id: task-139
title: 公开历史与隐私最终核查
status: done
depends_on: [task-138]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

用户选择直接公开现有仓库、保留完整开发历史；候选扫描仍发现非匿名邮箱及本机路径，需明确公开范围。

## 参考的 OSS 实现

复用[候选发布验收](../research/palbot-v1-release-readiness.md)、[目录迁移验收](../research/palbot-v1-package-layout-plan.md)、[工程体检 OSS 对照](../research/palbot-v1-engineering-audit.md#oss-对照)。nanobot 955b1edd99 LICENSE 与 nanobot/agent/tools/sandbox.py:101–130；Pi d57c2d2191 .github/workflows/ci.yml:23–34、nanobot 955b1edd99 .github/workflows/ci.yml:52–65 的构建和隔离验证。根据本卡实际事项补充必要来源，不复制其他项目架构。

## 如何做（技术实现）

复用并更新 task-137 脱敏扫描，查主线及所有将公开的 refs、提交元数据、已删除历史、敏感内容和附件；确认可访问 refs 范围与可见性影响。普通开发路径不做无意义重写，但具体非匿名邮箱、私人身份资料或其他真实敏感内容须向用户说明范围并取得明确确认（本机私下报告，不把实际值写入新提交）。真实凭据、私密会话、第三方权属不明等须处理后方可公开。检查 .gitignore 对其他常用 dotenv 文件保护，保留示例；未经授权不重写历史、force push、轮换密钥或删除分支。

继续保留独立反审与否决权。只做发布必需事项，不再重构业务；不擅自覆盖、删除、stash、提交或推送原工作区修改；不操作正式服务或真实 SQLite、JSONL、MIRIX 数据。逐卡独立提交、按实际状态登记，最终统一隔离全量；公开前的未决事项必须明确报告。

## 要创建或修改的文件

必要 .gitignore、脱敏发布检查报告、本卡和 STATE；详细私人信息只在本机报告。

## 验收标准

- [x] 复扫收据、公开 refs 范围、用户确认项和阻断清单齐全；不能以无人关注为由跳过真实敏感信息检查。
- [x] 运行相关定向检查及任务一致性、diff 检查；141 统一运行全量隔离、Ruff、构建与 CI 核对。

## 不要做的事

不扩大到功能开发、重构、正式实例升级或未授权的数据/历史操作。不泄露凭据或私人资料，不为交差强行公开。

## 备注

[决定053](../decisions/053-V1正式开源与发布.md)；[发布方案](../research/palbot-v1-public-release-plan.md)。用户希望一次派发。若卡片有重大阻断，按 AGENTS 标 blocked，不绕过依赖；可先完成不依赖该阻断的只读准备并如实报告。


用户明确同意两条非匿名身份、Git 显示名和普通本机路径随完整开发历史公开。预检未发现真实凭据或会话资料；主线历史、跟踪树与已完成 Actions 日志的脱敏复扫、公开 refs 和 dotenv 忽略核查见[发布核验](../research/palbot-v1-public-release-verification.md)。最终候选再扫发布差异和 CI 日志。
