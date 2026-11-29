---
id: task-125
title: 旧秘书测试迁移至持久Runtime
status: done
depends_on: [task-124]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

旧秘书测试直接构造 Runtime(agent_inbox=None)/PalBotApp，可能迫使生产代码维持两套逻辑。先迁移仍有效的测试合同，避免先删除再把测试改绿。

## 参考的 OSS 实现

[独立预审](../research/palbot-v1-legacy-cleanup-review.md)、task-124 白名单/保护矩阵，复用本项目 tests/test_v1_runtime.py、test_v1_workflow.py、test_v1_entrypoints.py 的真实持久夹具；参考体检 OSS 的事务接受与隔离验收（OpenMausBot 7117517bcf server/runtime/runtime.ts:130–154、nanobot 955b1edd99 .github/workflows/ci.yml:52–65）。

## 如何做（技术实现）

先读 task-124 计划。对需要退役的旧秘书路径相关测试，按功能合同逐项迁移至临时 HOME、真实 V1TaskStore + AgentInbox + Runtime，必要时通过 open_runtime/真实 TUI、Telegram 适配器，模型与外部服务用现有假客户端。复用或轻量统一现有 fixture，不建立第二套测试架构；所有权、资源关闭及线程/进程回收要有明确归属。旧测试断言内部内存队列、旧 job ID 等时，按当前已确认的 V1 合同重写等价验收，记录原测试 → 新测试/已有等价测试。F5 以真实耐久写入和 UI 完成条件判断，不用盲目 sleep；保留限流、通知/插话顺序等有价值的行为验证。独立低层测试、短助手 ShellJobs 及不依赖旧秘书的共享 agent_loop 测试不迁移、不删除。仅调整测试，业务代码不因测试便利而改动。

本批用户明确授权 Codex 独立反审任务卡：清理候选不是删除命令。先查证生产、测试、动态/外部调用与历史合同；发现仍有用途、证据不足、复杂度反而增加或有行为风险时，可直接缩小范围、保留或否决该项，记录具体文件/调用/测试与理由，不为交差强删。无需为安全的保留决定逐项等待用户；如需改变业务合同、引入新设计或扩大删除范围则停止该项并报告，未经批准不实施。若某卡所有候选均被否决，可按审查完成、无代码改动记 done（写明证据与为何不做）；若验收条件确实无法满足则 blocked，并遵守依赖，不虚报后续完成。

## 要创建或修改的文件

tests/conftest.py 与 124 确认的直接构造 Runtime/PalBotApp、旧秘书输入/通知相关测试（如 test_runtime.py、test_jobs.py、test_tui*.py、test_multimodal_dual_basket.py、test_telegram.py、test_agent.py 等，仅实际相关项）；必要 tests 支持文件；计划文档、本卡和 STATE。超出范围先记录依据，禁止业务行为修改。

## 验收标准

- [x] 测试合同迁移对照已登记，Telegram 使用真实 SQLite/JSONL，模型与传输使用合成替身。
- [x] TUI、CLI、Telegram、插话、通知和临时 Shell 定向回归通过。F5 等待真实写入及界面完成。
- [x] 保留旧 Runtime 对照、一次性子助手及 Worker 的独立合同。测试迁移提交未改生产源码。

每卡独立认领、定向验收、更新状态和提交；本批最终统一运行隔离全量，不机械要求测试数量不减。保留首轮失败证据，说明复跑理由，不隐藏失败。

```sh
sh scripts/test_background_workflow.sh tests
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不提前删实现、不为保持测试个数复制测试、不删除仍验证共享底层合同的测试、不改变核心生产行为、不在正式服务运行。

## 备注

[决定050](../decisions/050-V1旧秘书路径保守退役.md)；若部分测试迁移不值得或存在风险，保留并解释，126 不删对应依赖。

[迁移对照](../research/palbot-v1-legacy-cleanup-plan.md#测试合同迁移对照)含按入口分类的原断言与替代。首轮 205 通过、5 失败，原因是合成流结束事件及旧工具表和取消标记预期，修正测试证据后隔离定向 210 通过、6 条既有 PTB 弃用提示。通过前未删除生产或测试合同。
