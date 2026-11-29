---
id: task-142
title: V1正式公开与Release
status: done
depends_on: [task-141]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

用户明确同意直接公开现有仓库，目标为首个 v0.1.0 GitHub Release。

## 参考的 OSS 实现

复用[候选发布验收](../research/palbot-v1-release-readiness.md)、[目录迁移验收](../research/palbot-v1-package-layout-plan.md)、[工程体检 OSS 对照](../research/palbot-v1-engineering-audit.md#oss-对照)。nanobot 955b1edd99 LICENSE 与 nanobot/agent/tools/sandbox.py:101–130；Pi d57c2d2191 .github/workflows/ci.yml:23–34、nanobot 955b1edd99 .github/workflows/ci.yml:52–65 的构建和隔离验证。根据本卡实际事项补充必要来源，不复制其他项目架构。

## 如何做（技术实现）

仅在 138–141 完成、版权授权和非匿名身份/敏感历史披露已明确确认、最终候选 CI 成功且不存在未解决公开阻断时，使用用户授权的仓库权限把现有仓库设为 Public，创建 v0.1.0 tag 和 GitHub Release，准确说明 macOS 支持边界、能力、配置、测试与已知限制。先确认 tag 不存在、目标 SHA 正确、现有公开范围；若 GitHub 权限不足或仍需用户确认则停在 private 并标 blocked，提供操作步骤。不发布 PyPI、不自动部署、不上传未经授权的二进制/日志/真实数据。若需先更新发布状态或 tag 目标，确保最终提交的 CI 真实通过；事后核对仓库可见性、tag 与 release 对应 SHA。

继续保留独立反审与否决权。只做发布必需事项，不再重构业务；不擅自覆盖、删除、stash、提交或推送原工作区修改；不操作正式服务或真实 SQLite、JSONL、MIRIX 数据。逐卡独立提交、按实际状态登记，最终统一隔离全量；公开前的未决事项必须明确报告。

## 要创建或修改的文件

发布说明、必要 README 状态/徽章、STATE、本卡，及经授权的 GitHub 仓库可见性、tag/Release。

## 验收标准

- [x] 发布操作前所有门槛有明确证据；公开后提供真实仓库和 Release 地址及 CI、tag SHA；未公开则如实报告原因，不虚报。
- [x] 运行相关定向检查及任务一致性、diff 检查；141 统一运行全量隔离、Ruff、构建与 CI 核对。

## 不要做的事

不扩大到功能开发、重构、正式实例升级或未授权的数据/历史操作。不泄露凭据或私人资料，不为交差强行公开。

## 备注

[决定053](../decisions/053-V1正式开源与发布.md)；[发布方案](../research/palbot-v1-public-release-plan.md)。用户希望一次派发。若卡片有重大阻断，按 AGENTS 标 blocked，不绕过依赖；可先完成不依赖该阻断的只读准备并如实报告。


原仓库已公开，保留完整历史。附注 Tag v0.1.0 解引用为 19d195bdae010fb3eee09563d983b59799827fad，[精确提交 CI](https://github.com/zzp-elio/PalBot/actions/runs/46259102207) 与匿名访问均验证成功。[正式 Release](https://github.com/zzp-elio/PalBot/releases/tag/v0.1.0) 已发布，GitHub 源码包携带两份原样许可。原工作区 20 项修改仍与实施前指纹一致，未启动或重启服务。
