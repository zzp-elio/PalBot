---
id: task-117
title: Telegram 原生 Commentary 正文展示
status: done
depends_on: [task-116]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

Telegram 当前只显示最终回复；Runtime 已有 phase-aware view.text，Telegram TurnView 未注册，原生 commentary 在长任务时不可见。

## 参考的 OSS 实现

复用[task-060](task-060.md)与[决定025](../decisions/025-回合中途正文工具不复制历史消息.md)中已有 Codex OSS 对照：本机 oss-ref/codex/codex-rs/prompts/templates/persistent_mode.md、core/src/tools/user_messaging.rs 的中途说明与最终回复分离。此次复用的是展示边界，不是工具协议。PalBot 自身现成的 TurnView、StreamAssembler 和 Telegram FIFO 是更直接的实现参考；行号与固定版本见[本轮调研](../research/palbot-interaction-followup-2026-11-29.md)。

## 如何做（技术实现）

在 TelegramEntrance.view 注册 text 回调，只对非空 phase=commentary 的完整 message 调用现有 post（可以复用格式化路径），保留 turn/delivery 日志关联。不要用 reply 或 notice 导致提前结束 typing；最终回复仍由 Runtime 聚合、结算后发出。按 item 完成事件而非 delta 展示；沿用已有流式中断和有限出站队列语义，已经发出的 commentary 不撤回、不重发。TUI 不改；send_user_message 独立保留。

## 要创建或修改的文件

src/palbot/telegram.py；如确有必要的小范围回调接线 src/palbot/runtime.py；tests/test_telegram.py、tests/test_v1_entrypoints.py、tests/test_v1_workflow.py 或已有对应回归；本卡、STATE.md；必要时 README.md。

## 验收标准

- [x] 假 Responses 先后产生两条 commentary、工具调用及最终正文；Telegram 在最终回复前按顺序收到每个完整 commentary 一次，最终回复一次。
- [x] 不转发 reasoning、普通非 commentary 的中途正文或 delta；空文本不发。typing 在回合结束前保持原语义；已有 send_user_message 与最终投递回归不退化。
- [x] 同文不同 item 可合法各发一次；不复制 JSONL，不向其他入口广播；取消/发送失败沿用原路径及日志。

```sh
sh scripts/test_background_workflow.sh tests
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不做 Telegram token 流式、消息编辑、跨渠道广播、持久出站队列、文本内容去重或历史重写。

## 备注

依据[决定048](../decisions/048-Telegram原生Commentary展示.md)。用户反馈优先，完成后按 118、119 继续。

共享入口原有回归 `tests/test_runtime.py` 的 Telegram 断言随已批准的展示行为更新，仍检查 TUI 不接收私聊回合。

验收。Telegram 和共享 Runtime 定向 38 项通过，隔离全量 1066 项通过。假流在最终请求阻塞期间正常投递两个独立 commentary，验证相同正文各发一次、取消、typing 和历史配对。

复核补记。端到端夹具使用已注册的 `job_list` 工具，覆盖实际工具成功回执。
