---
id: task-130
title: 任务账本与Worker执行目录整理
status: done
depends_on: [task-129]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

任务账本、消息、派工、Worker 与 Shell 的实现横跨十余个平铺文件，适合集中导航，但子进程入口与生命周期最不能破坏。

## 参考的 OSS 实现

复用[体检 OSS 对照](../research/palbot-v1-engineering-audit.md#oss-对照)：nanobot 955b1edd99 nanobot/cron/service.py:461–485 的独立生命周期，OpenMausBot 7117517bcf server/runtime/runtime.ts:130–154 的事务边界，Hermes 1fcc57e6d2 tools/delegate_tool_child_run.py:1–15 的短任务边界，Pi d57c2d2191 apps/p2/src/runtime/logs.ts:119–143 的宿主日志边界。已有证据用于功能边界，不能据此宣称其完整目录设计适合 PalBot；task-128 需在本机 oss-ref 中补查相关项目的包/入口/资源组织与实际导入，记录 commit/path/适用理由，再按确认的迁移清单实施。 重点核对本机参考的 Worker/短任务子进程边界；复用决定039/050 和 task-128 记录。

## 如何做（技术实现）

按 128 清单整理 tasks 候选：协调器 tasks.py、task_*、jobs.py、subagents.py 和 worker_*。内部原有局部导入/TYPE_CHECKING 保留时机，绝不为子包统一而合并长期 Worker 与短助手。若移动 worker_main/worker_shell，实际更新 runtime 默认 -m、jobs 守护 -m、测试/脚本/故障替身、文档中的现行路径；保留 sys.executable、PYTHONPATH、握手、FD、控制协议、job/run 标识与回收语义，直接执行入口/兼容约定经核实保留。数据库 schema、迁移与真实用户目录完全不变。不得增加新的持久层或移动数据。

Codex 继续拥有独立反审与否决权。候选目录不是强制命令：有证据表明移动成本、风险或新增包级耦合高于收益时可保留原路径或缩小该组，记清原因、实际路径及引用，不必逐项等待确认；若必须修改业务行为、公开接口、持久合同或引入新架构才可移动，否决该项并另报讨论。不以目录美观、文件数量或 LOC 为目标。

## 要创建或修改的文件

src/palbot/ 上述候选、新 tasks/__init__.py、必要运行/工具/渠道/日志导入与动态模块名；tests、scripts 中对应引用；受影响现行文档；本卡、STATE、计划。若保留入口原路径则记录真实映射。

## 验收标准

- [x] 实际子进程通过新的（或明确保留的）-m 入口，正常/异常停止及进程组回收验证；不只 mock Popen 参数。真实临时 SQLite/JSONL、Worker RPC、Shell guard、派工、续做、停写、同仓席位、重启恢复及父级汇报通过。
- [x] 子助手独立 TaskInbox/ShellJobs/后台通知与仅最终结果入父级合同回归；秘书插话/工具组、通知限流、cron、Telegram 停止/审批、压缩 Worker 及安全路径通过。
- [x] 无新 eager import 环、重复模块对象或资产路径变更；逐卡检查和独立提交。

逐卡定向隔离回归、Ruff、任务一致性与 diff 检查，独立 commit；全批最后统一运行隔离全量，不要求每卡重跑全量。

```sh
sh scripts/test_background_workflow.sh tests
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不改账本、协议、线程/进程架构、权限/沙箱、短助手模型、Shell 行为；不强行合并/拆分任何组件。

## 备注

[决定051](../decisions/051-V1源码目录按职责整理.md)。动态入口若不安全则保留原模块而非强制移动。

完成 tasks 的 13 个模块迁移。实际 Worker 默认 -m 验证 hello 身份、取消、拒绝错误许可和进程组回收。现有假模型的真实 Worker 与真实 Shell guard、账本和恢复等 251 项隔离定向通过，6 条既有 PTB 提示。生产差异限导入和三个 -m 字符串；原许可以及进程、数据与回收协议保持。
