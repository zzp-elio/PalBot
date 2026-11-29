---
id: task-126
title: 按白名单退役旧秘书执行分支
status: done
depends_on: [task-125]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

正式三入口已统一到持久秘书 Runtime；在调用关系和迁移测试证明充分后，删除仅为旧秘书保留的执行分支，减少维护成本。

## 参考的 OSS 实现

复用 task-124 调研、[独立预审](../research/palbot-v1-legacy-cleanup-review.md)、决定039 的持久 Inbox 合同；体检对照 OpenMausBot 7117517bcf server/runtime/runtime.ts:130–154、Codex 529d965d80 codex-rs/rollout/src/recorder.rs:1112–1125,1218–1237 的持久接受与失败边界。仅借鉴职责清晰，不引入其架构。

## 如何做（技术实现）

只执行 124 白名单且 125 已迁移/验明测试的旧秘书候选。复查 HEAD 与删除前引用，确保没有生产/公开合同依赖。优先简化 Runtime(agent_inbox=None) 的旧输入、通知与 _run 分支、_accept/_steer/_drain_inputs 及对应旧构造路径；是否能把 AgentInbox 变为必需参数依赖白名单，不能靠引入隐式数据库、双套 fallback 或新 factory 来掩盖风险。保留正式 open_runtime 装配、三入口及只读历史；保留 V1 _accept_v1/_inject_v1、工具配对、持久历史 fsync/恢复、同入口路由、限流与停止语义。仅在证据充分时删与旧秘书有关的无用条件、参数和导入；agent_loop 三角色共享，不迁移短助手的内存通知或独立 ShellJobs。注意依赖 agent_inbox 的 crons 可选故障、memory 仍可关闭、未接 Worker coordinator 的合法夹具等，不能把所有 Optional 一概消除。

本批用户明确授权 Codex 独立反审任务卡：清理候选不是删除命令。先查证生产、测试、动态/外部调用与历史合同；发现仍有用途、证据不足、复杂度反而增加或有行为风险时，可直接缩小范围、保留或否决该项，记录具体文件/调用/测试与理由，不为交差强删。无需为安全的保留决定逐项等待用户；如需改变业务合同、引入新设计或扩大删除范围则停止该项并报告，未经批准不实施。若某卡所有候选均被否决，可按审查完成、无代码改动记 done（写明证据与为何不做）；若验收条件确实无法满足则 blocked，并遵守依赖，不虚报后续完成。

## 要创建或修改的文件

src/palbot/runtime.py、tui.py、agent.py、telegram.py（仅白名单确认的旧秘书接线及无用分支）；相关定向测试仅用于真实行为回归，不能删除合同。其他文件如需改先在备注写证据和范围；计划、本卡、STATE。

## 验收标准

- [x] 每个实际删除有白名单 ID、生产/动态引用复核及等价测试；报告哪些候选保留及原因，不要求全部删完。
- [x] 生产入口 TUI/Telegram/CLI/只读历史、持久收件箱、插话/取消/通知/恢复、后台派工与多模态/权限、121–123 的故障隔离回归通过。
- [x] 长期 Worker 与一次性子助手真实临时 Shell/RPC/父级通知回归通过；无短助手进入长期账本、占席或丢后台 Shell 结果的退化。压缩/Dream、MIRIX 接线和失败降级定向回归通过。
- [x] 不改变数据库 schema、历史/工具 wire/配置格式、用户合同；逐卡定向验收、独立提交。

每卡独立认领、定向验收、更新状态和提交；本批最终统一运行隔离全量，不机械要求测试数量不减。保留首轮失败证据，说明复跑理由，不隐藏失败。

```sh
sh scripts/test_background_workflow.sh tests
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不删 TaskInbox、TaskNotification、ShellJobs、SharedShellJobs、drain_notifications、merge_queued_inputs 等已证实共享能力；不删整个 agent_loop 或改角色；不搞目录迁移、不改 F4/R1/R2、不新增框架。不因测试通过忽略功能退化。

## 备注

[决定050](../decisions/050-V1旧秘书路径保守退役.md)；仅安全白名单项允许实施，发现问题宁可保留。

仅实施 W1。无账本 Telegram 入口构造现在明确拒绝；正式长轮询原有的持久游标、附件准备与出站路径继续使用。K1–K4 保留，[调用和保护矩阵](../research/palbot-v1-legacy-cleanup-plan.md)记录依据。隔离定向 284 项通过，6 条既有 PTB 弃用提示。
