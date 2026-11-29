---
id: task-131
title: Agent核心与工具目录整理
status: done
depends_on: [task-130]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

Agent 循环、流、取消与工具模块可按职责导航；根 runtime 是产品装配点，保持稳定，避免为了分层而改造共享核心。

## 参考的 OSS 实现

复用[体检 OSS 对照](../research/palbot-v1-engineering-audit.md#oss-对照)：nanobot 955b1edd99 nanobot/cron/service.py:461–485 的独立生命周期，OpenMausBot 7117517bcf server/runtime/runtime.ts:130–154 的事务边界，Hermes 1fcc57e6d2 tools/delegate_tool_child_run.py:1–15 的短任务边界，Pi d57c2d2191 apps/p2/src/runtime/logs.ts:119–143 的宿主日志边界。已有证据用于功能边界，不能据此宣称其完整目录设计适合 PalBot；task-128 需在本机 oss-ref 中补查相关项目的包/入口/资源组织与实际导入，记录 commit/path/适用理由，再按确认的迁移清单实施。；既有[Pi agent loop](../research/pi-agent-loop.md) 与[控制流](../research/task-067-oss-control-flows.md)，以 128 的实际包组织核查为准。

## 如何做（技术实现）

按 128 清单移动 core（agent/stream/turn_control）与 tooling（tools/tool_context/output/sandbox/security/skills/tavily_search），根 __main__/runtime/config/logs/input/crons 保留，除 import 路径调整。tools.py/agent.py 不按行数拆分，不改权限全局、tool schema/handler、模型请求或日志事件。agent.py 的秘书记忆 prompt 由原相对路径改为包根资源读取，优先已有 compaction 的 importlib.resources 模式，文本与原行为保持；skills 资源根不变。核对 logs/sandbox/output/tools 间既有局部导入，不在 __init__ 聚合导出。所有真实引用、patch 字符串、scripts 同步。日志 __name__ 改变时核对过滤与诊断，不更改事件字段/脱敏。

Codex 继续拥有独立反审与否决权。候选目录不是强制命令：有证据表明移动成本、风险或新增包级耦合高于收益时可保留原路径或缩小该组，记清原因、实际路径及引用，不必逐项等待确认；若必须修改业务行为、公开接口、持久合同或引入新架构才可移动，否决该项并另报讨论。不以目录美观、文件数量或 LOC 为目标。

## 要创建或修改的文件

src/palbot/ 上述候选模块、新 core/tooling __init__.py，以及受路径变更影响的 src/tests/scripts、必要现行导航；本卡、STATE、计划。仅必要资源定位修订，原资源文件不搬不改。

## 验收标准

- [x] 三角色共享 Agent Loop、模型流终止/工具配对、插话/中断、审批/权限/沙箱、Shell/文件/web/Skills、日志及脱敏定向测试通过；模型工具集与 prompt 内容保持。
- [x] 正式入口与子进程可真实运行隔离用例；记忆提示词与 compaction 两份提示词、内置 skill 可读取；未触碰正式环境。
- [x] 只移动和更新引用，不引入业务改写；定向验收、独立提交。

逐卡定向隔离回归、Ruff、任务一致性与 diff 检查，独立 commit；全批最后统一运行隔离全量，不要求每卡重跑全量。

```sh
sh scripts/test_background_workflow.sh tests
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不拆大文件、不增加 facade/DI/抽象层、不强行消环、不改配置或外部命令、不重新清理旧 Runtime。

## 备注

[决定051](../decisions/051-V1源码目录按职责整理.md)。保留模块没有惩罚，证据优先。

完成 core、tooling 的 9 个模块迁移。唯一资源定位改动为秘书记忆提示词改用 importlib.resources 从 palbot 根读取，提示词及内置技能字节不变。首次定向命令引用了不存在的测试文件，未执行用例；修正清单后 584 项通过。AST 核对 44 个原源码、65 个测试与 3 个 Python 脚本，差异限路径、导入排序及已登记的资源定位。
