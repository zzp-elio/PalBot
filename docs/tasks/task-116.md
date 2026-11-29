---
id: task-116
title: Telegram、媒体及日志 V2 验收
status: done
depends_on: [task-115]
created: 2026-11-28
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

远端收件、入箱、媒体准备、出站确认和重复错误难区分。正式 Docker 三个依赖容器未配置日志轮转上限。

## 参考的 OSS 实现

本机参考根为 `/Users/zzp/zzp/oss-ref/`。OpenMausBot `connector/src/log.ts:1–23` 与 `apps/docs/content/docs/troubleshooting/logs.mdx:9–39` 的角色日志与排障指引，OpenClaw `src/gateway/server-methods/logs.ts:6–17` 的有界查看。 版本、比较与保留边界见[独立审查](../research/palbot-observability-v2-independent-review.md#oss-对照)。

## 如何做（技术实现）

记录 Telegram 持久接收、媒体准备、发送队列与实际回执，认领关联使用 inbox 身份。补 STT/TTS 阶段、耗时及失败，抑制 polling/typing 重复诊断。完成隔离业务验收与短运行指南。为正式 Compose postgres/redis/neo4j 写轮转上限并校验渲染结果，在维护窗口重建才生效。

## 要创建或修改的文件

`src/palbot/{telegram,telegram_inbox,telegram_media,stt,tts,wire,logs,runtime}.py`，`tests/{test_telegram,test_telegram_media,test_telegram_durable_inbox,test_v1_entrypoints,test_v1_workflow,test_stt,test_tts,test_logs}.py`，`README.md`、`docs/deployment/mirix-local.md`，本机 `~/.palbot/mirix/compose.yaml`，本卡与 `STATE.md`。

## 验收标准

- [x] 测试可区分重复、媒体失败、限流与部分确认、发送结果未知及 STT 缓存和超时。隔离全量通过，Compose 显示四个服务的日志轮转设置，经容器 ID 对照确认正式进程未被切换。

```sh
sh scripts/test_background_workflow.sh tests/test_telegram.py tests/test_telegram_media.py tests/test_telegram_durable_inbox.py tests/test_v1_entrypoints.py tests/test_v1_workflow.py tests/test_stt.py tests/test_tts.py tests/test_logs.py
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check
```

另运行 `sh scripts/test_background_workflow.sh tests` 与正式 Compose 只读复核。

## 不要做的事

不重建正式容器，不扩大到 V1 工程收口、发布或目录重构。

## 备注

依据[决定 046](../decisions/046-日志V2与运行关联.md)和[日志 V2 实施设计](../research/palbot-observability-v2-design.md)。


验收记录。2026-11-29：Telegram、STT/TTS 与日志共 125 项隔离定向测试通过，隔离全量 1064 项通过。使用假模型与假 Telegram，真实 Worker 和 Shell 贯穿 SQLite、认领、结算、通知及渠道回执。Docker Compose 四项为 json-file / 10m × 3，渲染结果的其余配置一致，四个现有容器 ID、运行状态与当前日志配置均未切换。API 已应用上限，依赖容器等计划维护重建。真实对话观察留日常使用。
