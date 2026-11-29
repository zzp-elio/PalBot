---
id: task-135
title: 无凭据基础CI
status: done
depends_on: [task-134]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

没有 .github/workflows；1110 项本机隔离测试已稳定，多轮手工验收适合用最小 CI 保持可信。

## 参考的 OSS 实现

复用 [工程体检 OSS 对照](../research/palbot-v1-engineering-audit.md#oss-对照) 与 [目录迁移验收](../research/palbot-v1-package-layout-plan.md)：nanobot 955b1edd99 .github/workflows/ci.yml:52–65、Pi d57c2d2191 .github/workflows/ci.yml:23–34、open-duet 601282f77d .github/workflows/ci.yml:64–75、letta-code 233c003449 .github/workflows/ci.yml:179–185。参考隔离、锁定依赖、无凭据 PR 测试与构建，按本机 oss-ref 实际源码补充与当前任务直接相关的证据，不照搬发布架构。

## 如何做（技术实现）

建立单一 GitHub Actions workflow（push main、pull_request，适当 workflow_dispatch；只读 contents 权限，不用 pull_request_target、密钥、外部模型/Telegram/MIRIX），优先实际支持的 macOS runner 和锁定 Python/uv 版本，先核对 uv.lock、.python-version、音频依赖及官方 action 版本可用性。uv sync --locked 后跑 Ruff、check_tasks、现有隔离全量脚本、离线 build 或合理构建检查。允许安装阶段联网但测试阶段隔离，明确 audit hook 不是通用 OS 网络沙箱；如 runner 有音频/Seatbelt 差异，报告并按现有能力条件处理，不默默跳过核心测试，不为 CI 改生产行为。无 matrix、无自动发布、无覆盖率平台。核对 Actions 当前权限及实际 run；不等待用户批准以外的设置变更，不擅自更改仓库设置。

Codex 保留独立反审、缩小范围和否决权；不合理或无法安全验证的候选可保留并记录，不能为交差修改业务、删有效测试、掩盖失败或扩大权限。逐卡认领、定向验收、独立提交；最后统一隔离全量。正式服务、真实用户数据、未提交资料、密钥和本机配置不参与测试或公开材料。

## 要创建或修改的文件

新增 .github/workflows/ci.yml、必要 docs/testing.md、README CI 链接（确有可用 run 才声称状态），本卡、STATE；如需最小测试脚本移植先记录理由。

## 验收标准

- [x] 工作流 YAML 和实际本机等价命令验证；远端有运行则记录链接/真实结论，未启用或未完成则明确 pending/未验证。不能伪称 CI 通过。不接真凭据、无自动发布。
- [x] 按卡定向检查、Ruff（如涉及代码）、任务一致性与 diff；最终 137 统一隔离全量。

## 不要做的事

不重构业务、不改真实数据、不擅自清理原工作区、不引入无必要的设施或改变产品行为；不擅自决定许可、公开发布或上传私人信息。

## 备注

[决定052](../decisions/052-V1文档测试与发布准备.md)；[预审范围](../research/palbot-v1-release-preparation-scope.md)。

单一 macos-15 ARM64 工作流，Python 3.11.16、uv 0.12.10，checkout 不保留认证、contents 只读。核对官方 runner 标签、两个 action tag 和提交，actionlint 通过。新环境用空缓存完成锁定安装、Ruff、任务检查、54 项隔离定向及离线构建。GitHub Actions 已启用，首次托管运行须等本批统一推送。参考本机 nanobot 955b1edd99 .github/workflows/ci.yml:82–104、Pi d57c2d2191 .github/workflows/ci.yml:18–34、Open Duet 601282f77d .github/workflows/ci.yml:94–102 的安装和验证边界。官方来源：[runner](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)、[checkout](https://github.com/actions/checkout/releases/tag/v7.0.1)、[setup-uv](https://github.com/astral-sh/setup-uv/releases/tag/v10.3.3)。
