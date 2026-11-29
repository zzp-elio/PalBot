---
id: task-141
title: 发布前展示与最终验收
status: done
depends_on: [task-140]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

ChatGPT 已负责 README；最终展示和 CI 需与实际许可及发布状态一致。

## 参考的 OSS 实现

复用[候选发布验收](../research/palbot-v1-release-readiness.md)、[目录迁移验收](../research/palbot-v1-package-layout-plan.md)、[工程体检 OSS 对照](../research/palbot-v1-engineering-audit.md#oss-对照)。nanobot 955b1edd99 LICENSE 与 nanobot/agent/tools/sandbox.py:101–130；Pi d57c2d2191 .github/workflows/ci.yml:23–34、nanobot 955b1edd99 .github/workflows/ci.yml:52–65 的构建和隔离验证。根据本卡实际事项补充必要来源，不复制其他项目架构。

## 如何做（技术实现）

保留 ChatGPT 新 README 的结构、定位、功能表、架构与快速启动，不重新写一版；仅按实际 LICENSE、发布状态、链接、事实错误及已脱敏真实演示做必要调整。确认许可落地后加入相应徽章。设置候选仓库简介与 Topics（准确、非夸张；权限不足报告）；截图可选，必须来自真实合成环境。最终运行隔离全量、Ruff、任务检查、diff、离线 build，核验 wheel 许可/资源与既有合成链路；确认 GitHub Actions 对最终提交通过，报告实际结果，不能用旧 SHA 的绿灯代替。准备 Release Notes 和最终公开检查单。

继续保留独立反审与否决权。只做发布必需事项，不再重构业务；不擅自覆盖、删除、stash、提交或推送原工作区修改；不操作正式服务或真实 SQLite、JSONL、MIRIX 数据。逐卡独立提交、按实际状态登记，最终统一隔离全量；公开前的未决事项必须明确报告。

## 要创建或修改的文件

README.md 最小更新、可选脱敏 docs/assets、发布报告、必要管理文档、本卡与 STATE；不改业务。

## 验收标准

- [x] 测试、构建、CI、展示与许可实际核实；列发布候选 SHA、已知限制、未确认项目，未通过时不发布。
- [x] 运行相关定向检查及任务一致性、diff 检查；141 统一运行全量隔离、Ruff、构建与 CI 核对。

## 不要做的事

不扩大到功能开发、重构、正式实例升级或未授权的数据/历史操作。不泄露凭据或私人资料，不为交差强行公开。

## 备注

[决定053](../decisions/053-V1正式开源与发布.md)；[发布方案](../research/palbot-v1-public-release-plan.md)。用户希望一次派发。若卡片有重大阻断，按 AGENTS 标 blocked，不绕过依赖；可先完成不依赖该阻断的只读准备并如实报告。


README 最小调整仅涉及 MIT 徽章与项目状态；仓库简介、七个 Topics 和 GitHub MIT 识别已核对。649cfef 本机及 GitHub CI 均 1110 项通过，Ruff、任务检查、离线构建通过。独立 wheel 验证两份许可、资源和真实 Worker/Shell 合成链路。正式打 Tag 前另核对将发布提交自身的 CI。[预检 CI](https://github.com/zzp-elio/PalBot/actions/runs/46258765974)。
