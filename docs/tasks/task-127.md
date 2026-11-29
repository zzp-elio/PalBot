---
id: task-127
title: 确认无用的辅助接口与测试文档收口
status: done
depends_on: [task-126]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

退役后可能留少数仅旧秘书使用的包装接口、辅助方法、测试和过时现行说明。收口目的是减少真实维护负担，不清除有历史价值或仍在使用的东西。

## 参考的 OSS 实现

[独立预审](../research/palbot-v1-legacy-cleanup-review.md)、task-124 调用审查与本项目已验证 V1 测试；体检 OSS 对照 nanobot 955b1edd99 .github/workflows/ci.yml:52–65 的隔离测试、Pi d57c2d2191 .github/workflows/ci.yml:23–34 的独立构建验收。按项目现有规范做小范围清理，不额外重构。

## 如何做（技术实现）

基于 126 实际结果重搜全部引用，仅处理 124 已批准白名单中确认无用的辅助接口（如 step、TaskInbox 唤醒计数、drain_steer 的旧秘书注入、CLI re-export、输入队列 helper 等，都是候选而非命令；仍在共享/测试/外部合同使用则保留）。必要测试先确认等价合同；已过时、纯验证退役内部实现且无独立价值的测试可删，逐条记录原用途与替代/删除理由。不为删几十行引入新 API/复杂抽象，不顺手重排目录。只更新实际退役影响的 README/guide/testing/STATE 当前说明；已完成历史卡及决定正文按 AGENTS 原样保留。最终检查构建/入口及核心保护矩阵，提供本批完整 diff、删/留清单与每卡 SHA，统一隔离全量及常规检查。

本批用户明确授权 Codex 独立反审任务卡：清理候选不是删除命令。先查证生产、测试、动态/外部调用与历史合同；发现仍有用途、证据不足、复杂度反而增加或有行为风险时，可直接缩小范围、保留或否决该项，记录具体文件/调用/测试与理由，不为交差强删。无需为安全的保留决定逐项等待用户；如需改变业务合同、引入新设计或扩大删除范围则停止该项并报告，未经批准不实施。若某卡所有候选均被否决，可按审查完成、无代码改动记 done（写明证据与为何不做）；若验收条件确实无法满足则 blocked，并遵守依赖，不虚报后续完成。

## 要创建或修改的文件

src/palbot/agent.py、input.py、jobs.py、runtime.py、cli.py、tui.py、telegram.py 中明确白名单的剩余无用符号（无证据不改）；相关测试及 README.md/docs/testing.md/docs/guide 当前受影响段；计划文档、本卡、STATE。不得扩大到所有文档/所有依赖/发布设施。

## 验收标准

- [x] 逐项列实际删除、保留、否决理由、对应调用与测试，确认无断引用；无删除量/测试数量目标，测试减少必须有清晰合同解释。
- [x] 保护矩阵至少涵盖持续对话、共享 TUI/TG/CLI、插话/中断/流式/Commentary、图片/音频/语音、权限/沙箱/Skills/日志脱敏、后台 Worker 派工/续做/同仓席位/停写/汇报、短助手、Shell、cron、JSONL/SQLite 重启恢复、压缩/Dream、MIRIX 主被动召回/同步/remember、121–123 故障隔离。使用现有真实本机隔离测试验证关键合同，不要求调用生产外部服务。
- [x] 124–127 最终全量测试、Ruff、task 一致性与 diff 检查通过或如实记录 blocker；进程见证无残留，必要时离线 build/--help 烟雾。报告实际基线与最终 SHA、测试数变化/首轮失败、未验证范围。任务按真实结果登记；推送后交 ChatGPT 独立审查。

每卡独立认领、定向验收、更新状态和提交；本批最终统一运行隔离全量，不机械要求测试数量不减。保留首轮失败证据，说明复跑理由，不隐藏失败。

```sh
sh scripts/test_background_workflow.sh tests
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不修改正式服务或私人数据、不删历史研究/兼容读取/迁移、不重构目录、不调整依赖/权限/记忆策略、不做下一批发布工作。不能通过跳过测试或减少功能获得绿色结果。

## 备注

[决定050](../decisions/050-V1旧秘书路径保守退役.md)；任务卡不是机械指令。用户批准 Codex 否决不合理项，按实际风险缩小范围优先，批次完成后再讨论模块化。

W3 补充文件 `src/palbot/telegram_media.py`。task-126 删除了 `receive_attachments` 的唯一调用方 `TelegramEntrance._receive_media`，重新搜索仓库只剩定义。仅删除适配包装，正式持久收件继续调用 `media_descriptor`、`download_attachments`，不改验证、下载、同步或重试。

按 W2–W4 仅删除三个位置的包装或转发。共享处理及旧 Runtime/TUI 便利构造按 K1–K4 保留。持久收件、多模态、Shell 与兼容 CLI 定向测试 89 项通过。[批次审查及合同对照](../research/palbot-v1-legacy-cleanup-plan.md)。

从 `652814a` 开始的本批统一隔离全量首跑 1110 项通过，6 条既有 PTB 弃用提示。测试数从前批 1111 降为 1110，仅退役一个旧 `step` 签名参数实例。570 个见证 PID、198 个进程组均无残留。Ruff、任务一致性、diff、离线构建和 wheel 入口 `--help` 通过。用合成会话、假模型和假 Telegram 传输验收，MIRIX 使用现有离线回归。
