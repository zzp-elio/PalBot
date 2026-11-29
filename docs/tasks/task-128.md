---
id: task-128
title: 目录边界复核与迁移清单
status: done
depends_on: [task-127]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

模块平铺影响可读性，但包迁移涉及动态入口、资源路径、全局状态与测试，先核实完整引用及最小分组。

## 参考的 OSS 实现

复用[体检 OSS 对照](../research/palbot-v1-engineering-audit.md#oss-对照)：nanobot 955b1edd99 nanobot/cron/service.py:461–485 的独立生命周期，OpenMausBot 7117517bcf server/runtime/runtime.ts:130–154 的事务边界，Hermes 1fcc57e6d2 tools/delegate_tool_child_run.py:1–15 的短任务边界，Pi d57c2d2191 apps/p2/src/runtime/logs.ts:119–143 的宿主日志边界。已有证据用于功能边界，不能据此宣称其完整目录设计适合 PalBot；task-128 需在本机 oss-ref 中补查相关项目的包/入口/资源组织与实际导入，记录 commit/path/适用理由，再按确认的迁移清单实施。

## 如何做（技术实现）

读取[目录预审](../research/palbot-v1-package-layout-review.md)，在当前 HEAD 对 44 个源码模块及全部相关测试、scripts、打包配置、部署命令、现行文档建立原→新路径清单（含保留项）。AST/文本结合检查模块级/局部/TYPE_CHECKING、动态 import/-m、__file__/resources、mock/monkeypatch、logger/过滤、入口路径及所有资产。复查包级依赖，避免 __init__ eager imports；区分外部公开命令与内部 import。核对 OSS 后确认最小分组、分卡范围和每项回归，特别检查模块名与包名同名风险、历史/正式数据路径不变；不移代码。每个原模块恰有一个去向，不能遗漏或重复。

Codex 继续拥有独立反审与否决权。候选目录不是强制命令：有证据表明移动成本、风险或新增包级耦合高于收益时可保留原路径或缩小该组，记清原因、实际路径及引用，不必逐项等待确认；若必须修改业务行为、公开接口、持久合同或引入新架构才可移动，否决该项并另报讨论。不以目录美观、文件数量或 LOC 为目标。

## 要创建或修改的文件

新增 docs/research/palbot-v1-package-layout-plan.md，本卡、STATE.md。只读审查，无业务代码或测试修改。

## 验收标准

- [x] 逐文件表覆盖全部 44 个既有模块（HEAD 变化则记录实际数）、资源、动态命令、测试替换点、引用修订和保留理由；标注来源版本和 OSS 对照。
- [x] 明确 129–131 每批实际范围、风险与验证路径；列出不移动/否决项、公开命令和持久合同；无无法解释的包级循环风险或重复模块加载方案。
- [x] 仅文档提交，任务一致性、diff 通过。Codex 认可安全范围后可直接继续 129，无需逐项确认。

## 不要做的事

不实际搬文件、不修改测试、不重新定义架构，不动正式数据/服务。

## 备注

[决定051](../decisions/051-V1源码目录按职责整理.md)；用户批准连续执行，保守否决同上一批。

在 8b5540b 对 44 个模块完成 AST 与非静态路径复核，补查本机 OSS。逐文件去向、保留依据、动态入口、资源和回归路径见[迁移清单](../research/palbot-v1-package-layout-plan.md)。本卡仅提交文档。
