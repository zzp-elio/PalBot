---
id: task-132
title: 目录迁移全量验收与现行导航
status: done
depends_on: [task-131]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

源码测试绿不代表安装包资源、动态入口或现行文档正确。最终统一验收迁移前后业务等价与实际可导航性。

## 参考的 OSS 实现

[体检 OSS 对照](../research/palbot-v1-engineering-audit.md#oss-对照)：Pi d57c2d2191 .github/workflows/ci.yml:23–34 构建分步，nanobot 955b1edd99 .github/workflows/ci.yml:52–65 隔离测试；task-128 记录实际包与资源布局。复用已有本机离线构建/隔离脚本。

## 如何做（技术实现）

对照 889b5a7 和实际 128–131 最终 HEAD，输出全量旧→新路径、保留/否决项、移动与非机械改动清单；通过 rename-aware diff/必要 AST 对比识别业务改动，检查旧引用、双加载、循环与打包内容，不为追求数字重构。只更新现行 README、docs/guide、docs/testing、部署、AGENTS 目录说明中受影响部分（如确需更新）；历史任务、研究、决定正文和基线证据不改，说明历史路径按对应 commit 阅读。测试保留原位置。运行统一隔离全量、Ruff、任务一致性、diff、离线 uv build --offline --no-sources。在临时 HOME 从解包 wheel 或隔离安装 wheel、远离 checkout/src 且无其 PYTHONPATH 的方式实测命令 --help、包内三份 prompt/skill、真实内部 Worker/Shell 子进程至少一条合成工作流（复用隔离夹具/假外部服务，禁止真实密钥、真实正式服务）；若环境阻塞，记录实际限制不伪称安装包端到端。核查现有 launchd 指向 __main__.py 路径不变，读旧历史和当前数据格式不变。

Codex 继续拥有独立反审与否决权。候选目录不是强制命令：有证据表明移动成本、风险或新增包级耦合高于收益时可保留原路径或缩小该组，记清原因、实际路径及引用，不必逐项等待确认；若必须修改业务行为、公开接口、持久合同或引入新架构才可移动，否决该项并另报讨论。不以目录美观、文件数量或 LOC 为目标。

## 要创建或修改的文件

计划文档与验收记录、本卡、STATE、现行受影响 README/docs/guide/docs/testing/docs/deployment/AGENTS；仅修迁移遗漏的 import、资源或包装路径（明确说明），不得扩大业务范围；临时构建产物不提交。

## 验收标准

- [x] 全量保护矩阵沿用 task-127，1110 项基线不以数量作为唯一判据，原则上无测试删除；有差异逐项说明。隔离全量、Ruff、任务一致性与 diff 通过，测试进程无残留，首轮失败和复跑如实记录。
- [x] sdist/wheel 离线构建，独立于源码树验证包命令、资源及子进程真实启动；明确未做真实网络/模型/MIRIX 验证。公开命令、配置/数据路径、业务语义不变。
- [x] 提供最终目录树、原新路径表、否决及保留清单、所有 SHA、定向和全量结果、实际改动证据；推送后交 ChatGPT 独立复审，未解决的阻断如实登记。

逐卡定向隔离回归、Ruff、任务一致性与 diff 检查，独立 commit；全批最后统一运行隔离全量，不要求每卡重跑全量。

```sh
sh scripts/test_background_workflow.sh tests
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不改生产服务、不部署、不做下一批 README 全面重写/开源许可/CI/发布；不删除历史档案，不新增功能，不隐瞒包装验证限制。

## 备注

[决定051](../decisions/051-V1源码目录按职责整理.md)；最终验收后再讨论测试/文档治理与公开发布。

隔离全量首跑 1110 项通过，6 条既有 PTB 提示，570 个见证 PID 和 198 个进程组无残留。离线构建并独立安装 wheel，实际通过两种 --help、三份 prompt、内置技能、旧 JSONL、真实 Worker 和 Shell 合成链路，以及 51 个模块唯一来源验证。Ruff、任务一致性、diff、80 个源码链接和 LaunchAgent 静态检查通过。初次夹具失败与复跑证据见[迁移验收](../research/palbot-v1-package-layout-plan.md)。
