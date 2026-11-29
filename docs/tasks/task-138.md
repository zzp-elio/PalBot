---
id: task-138
title: 项目许可与第三方版权通知
status: done
depends_on: [task-137]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

候选报告已确认 nanobot Seatbelt 路径列表重合，需保留 MIT 通知；PalBot 自身许可证未落地。

## 参考的 OSS 实现

复用[候选发布验收](../research/palbot-v1-release-readiness.md)、[目录迁移验收](../research/palbot-v1-package-layout-plan.md)、[工程体检 OSS 对照](../research/palbot-v1-engineering-audit.md#oss-对照)。nanobot 955b1edd99 LICENSE 与 nanobot/agent/tools/sandbox.py:101–130；Pi d57c2d2191 .github/workflows/ci.yml:23–34、nanobot 955b1edd99 .github/workflows/ci.yml:52–65 的构建和隔离验证。根据本卡实际事项补充必要来源，不复制其他项目架构。

## 如何做（技术实现）

MIT 为用户当前讨论的首选，核实权属、版权主体及许可授权；如尚未明确，请用户确认，不猜测版权人。按固定上游版本保留完整 copyright 与 MIT 文本，必要时在 sandbox.py 标注来源并设置随 sdist/wheel 的第三方通知；核查其他已知来源、依赖及内置资产。仅修改许可、通知、打包元数据必要项，不改沙箱逻辑。核对 MIT 和第三方通知实际进入构建产物。

继续保留独立反审与否决权。只做发布必需事项，不再重构业务；不擅自覆盖、删除、stash、提交或推送原工作区修改；不操作正式服务或真实 SQLite、JSONL、MIRIX 数据。逐卡独立提交、按实际状态登记，最终统一隔离全量；公开前的未决事项必须明确报告。

## 要创建或修改的文件

LICENSE（权属与许可确认后）、第三方许可文件、sandbox.py 仅注释、pyproject.toml 必要许可元数据、构建验证、任务卡和 STATE。

## 验收标准

- [x] 版权人及许可有依据，第三方通知完整且源码与构建产物可核验；未确认权属则报告并阻断公开，不代签。
- [x] 运行相关定向检查及任务一致性、diff 检查；141 统一运行全量隔离、Ruff、构建与 CI 核对。

## 不要做的事

不扩大到功能开发、重构、正式实例升级或未授权的数据/历史操作。不泄露凭据或私人资料，不为交差强行公开。

## 备注

[决定053](../decisions/053-V1正式开源与发布.md)；[发布方案](../research/palbot-v1-public-release-plan.md)。用户希望一次派发。若卡片有重大阻断，按 AGENTS 标 blocked，不绕过依赖；可先完成不依赖该阻断的只读准备并如实报告。


已从 nanobot 955b1edd9938fea1480e331178bbdce7301b75e2 原样保留完整 MIT 通知，标明 Seatbelt 来源；源码包、wheel 逐字节核对，沙箱 AST 相同。43 项定向、1110 项本机隔离全量和独立 wheel 的三份提示词、内置技能、真实 Worker/Shell 工作流通过。项目自身 MIT 授权及版权主体仍待用户明确确认，保留 LICENSE 与徽章未落地。139～142 保持待开始，预先只读核查不视为认领。现有主线及两次 Actions 日志脱敏扫描无凭据告警，两条非匿名提交身份的公开授权待确认。

用户确认 PalBot 自有内容可按 MIT 授权，版权行为 `Copyright (c) 2026 zzp-elio`，并确认历史非匿名身份及普通开发路径可随现有历史公开。根 LICENSE 和 Python 协议元数据已落地；nanobot 固定上游的完整许可保持原字节。离线构建后两种包均含两份许可，且元数据列出 MIT 和两个 License-File。锁文件、Ruff、任务和 diff 检查通过。
