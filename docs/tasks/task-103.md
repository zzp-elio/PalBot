---
id: task-103
title: 秘书正常压缩、紧急保护与空闲 Dream
status: done
depends_on: [task-102]
created: 2026-11-27
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

共用引擎接到秘书后，需要让空闲整理与普通请求串行，保留实时入箱、渠道路由、cron 和显式停止。遇到超限时只恢复尚未交付输出的那次模型请求，继续使用既有 Inbox 结算。

## 参考的 OSS 实现

- 本机 OpenCode `314842df` 的 `packages/core/src/session/compaction.ts` 以最近实测 usage 为锚点；本机 Hermes `04be1bc0` 的 `agent/context_compressor.py::_on_summary_failure` 处理摘要失败。PalBot 采用单一冷却时间与有限重试。
- 本机 OpenMausBot `77d4299` 的 `docs/verification/context-compaction.md` 记录空闲整理等待权衡。PalBot 复用现有线程和 Inbox，来信先排队。 [本地证据与差异](../research/context-compaction-v1-review-20261127.md#oss-对照和验证范围)

## 如何做（技术实现）

1. 共享 Agent Loop 在取信后、发送普通请求前可选接压缩；本卡只为秘书启用。保护初始批次和本步注入得到的稳定消息 ID，去重命中也纳入；同一步重发沿用当前批次。不新增收件或认领协议。
2. 600K 以上、900K 以下的普通前置压缩经过单一冷却；900K 或明确上下文超限绕过冷却。默认最多两次摘要调用，已知无合法切点可直接退出。普通压缩失败可继续请求，紧急失败结束本回合。只对符合条件的明确超限重发一次普通请求，维持既有 stale-reasoning 一次自愈，两个额度互不重置。
3. 秘书 Runtime 的空闲轮询在用量达到 400K、持续空闲满初值 30 分钟且冷却到期时复核 Inbox。小查询覆盖秘书的有效 `preparing/pending/processing`，含被通知冷却隐藏的项。正常活动与忙碌重置空闲计时，后台 Worker 正在运行不单独阻塞 Dream。
4. Dream 与秘书普通请求串行。已有入口照常入箱，当前尝试继续；首次失败发现有待处理来信或到期消息，进入失败冷却并回到正常收件。显式取消和停服用现有控制与流超时，提交前确认控制和会话仍允许写。普通 view 生命周期与 claim/finish 继续由原回合管理。

## 要创建或修改的文件

- `src/palbot/agent.py`、`runtime.py`、`task_messages.py`、`compaction.py`。复用 `turn_control.py` 的现有停止能力。
- 新增 `tests/test_compaction_runtime.py`，必要时补下列相关用例。同步本卡和 `STATE.md`。

## 验收标准

- [x] 判断 399999/400000、599999/600000、899999/900000 边界。无有效用量不自动触发。普通失败保持投影且在冷却内不反复请求；900K 前台压缩绕过冷却，失败报告当前回合，其他任务正常。
- [x] 明确超限且无输出时成功维护只重发同一请求一次，即使用量未知。已有可见输出或回放仍失败时走原结算。两种错误顺序组合验证超限和 stale-reasoning 各自单次额度，工具与 Inbox 认领均无重复。
- [x] 假时钟验证 1799/1800 秒、准备中媒体、pending 的冷却通知和处理中消息。Dream 中真人消息和到期提醒经原路径入箱，当前尝试无自动取消；第一次失败且已有来信时跳过第二次。维护无聊天回合副作用，提交前的显式停止或停服阻止写入。与 Worker 汇报组合在 104 验证。
- [x] 落盘待认领的旧位置来信被本次重领时即使内存列表无增长，也能作为保护 ID。TUI 和 Telegram 在现有渠道规则下继续交付，已有通知与 cron 去重/结算不受影响。

```sh
PYTHONPATH="$PWD/src:$PWD/tests" uv run pytest tests/test_compaction_runtime.py tests/test_agent.py tests/test_v1_runtime.py tests/test_v1_inbox.py tests/test_stream_lifecycle.py tests/test_runtime.py tests/test_telegram_durable_inbox.py tests/test_v1_entrypoints.py
uv run ruff check .
uv run python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不增加线程、自动取消 Dream、硬总时限、独立调度器、逐请求 token 估算、SQLite 字段和新的消息交付追踪。

## 备注

- [决定 044](../decisions/044-上下文压缩与空闲Dream.md) §4、§6–7。2026-11-27 定向 118 项通过，3 条既有 Telegram 依赖弃用警告，ruff、任务一致性与差异检查通过。
