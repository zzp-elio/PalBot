---
id: task-129
title: 渠道与上下文记忆媒体目录整理
status: done
depends_on: [task-128]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

渠道、会话、记忆和媒体模块职责相对清楚，优先分组以改善导航，并验证包迁移方法。

## 参考的 OSS 实现

复用[体检 OSS 对照](../research/palbot-v1-engineering-audit.md#oss-对照)：nanobot 955b1edd99 nanobot/cron/service.py:461–485 的独立生命周期，OpenMausBot 7117517bcf server/runtime/runtime.ts:130–154 的事务边界，Hermes 1fcc57e6d2 tools/delegate_tool_child_run.py:1–15 的短任务边界，Pi d57c2d2191 apps/p2/src/runtime/logs.ts:119–143 的宿主日志边界。已有证据用于功能边界，不能据此宣称其完整目录设计适合 PalBot；task-128 需在本机 oss-ref 中补查相关项目的包/入口/资源组织与实际导入，记录 commit/path/适用理由，再按确认的迁移清单实施。 以 task-128 已核对的具体包结构和实际引用为准。

## 如何做（技术实现）

按 128 清单将 channels（cli/tui/telegram 及其辅助）、context（session/compaction/wire）、memory（memory client/sync）、media（store/stt/tts）候选安全迁移。原文件内容原则上仅调整 import、模块定位、资源读取、必要注释；最小 __init__.py；同一提交完成相应全仓 import、TYPE_CHECKING、字符串 patch/引用和测试更新。保留根 prompts、builtin_skills，保留实际会话、媒体、模型缓存、记忆配置路径及原语义。不同包之间沿原真实依赖直接导入；不新增聚合 re-export。旧同名模块和包不得并存导致双加载；如遇不值得迁移则保留。测试文件仍在 tests 原位。

Codex 继续拥有独立反审与否决权。候选目录不是强制命令：有证据表明移动成本、风险或新增包级耦合高于收益时可保留原路径或缩小该组，记清原因、实际路径及引用，不必逐项等待确认；若必须修改业务行为、公开接口、持久合同或引入新架构才可移动，否决该项并另报讨论。不以目录美观、文件数量或 LOC 为目标。

## 要创建或修改的文件

src/palbot/ 上述候选模块、新子包 __init__.py；因引用变更必须调整的其他 src/tests/scripts 文件、受影响现行路径文档（按 128 清单登记），本卡、STATE、计划文档。不得修改未迁移模块的业务逻辑。

## 验收标准

- [x] 新旧映射完整、无双载入，源码 diff 主要为移动和引用；任何非机械差异单列原因。
- [x] TUI/CLI/Telegram 正式入口、历史查看、媒体故障隔离、相册/音频/听写/TTS、JSONL 恢复、压缩/Dream、主动/被动记忆与 remember 定向隔离通过；内置提示词读取和 mock 目标正确。
- [x] 121–123、124–127 保护合同不变，逐卡检查与提交。

逐卡定向隔离回归、Ruff、任务一致性与 diff 检查，独立 commit；全批最后统一运行隔离全量，不要求每卡重跑全量。

```sh
sh scripts/test_background_workflow.sh tests
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不拆 TUI/Telegram 大类、不重写媒体/历史/记忆/压缩，不改用户文件路径和协议；不迁移 tests 目录。

## 备注

[决定051](../decisions/051-V1源码目录按职责整理.md)；所有实际迁移以 128 清单为准。

完成 channels、context、memory、media 的 15 个模块迁移。首轮定向 479 通过、1 失败，原因是迁移工具把测试中的 LaunchAgent 文件名和 label 当成 Python 名称；恢复两个公开标识的原断言，未更改模板和入口。再跑该文件 16 项全部通过。生产差异限导入路径，Ruff、任务一致性和 diff 通过。
