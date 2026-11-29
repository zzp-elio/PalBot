---
id: task-113
title: 长期记忆同步与召回诊断
status: done
depends_on: [task-112]
created: 2026-11-28
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

记忆同步进度与上游 HTTP 回执难以区分，主动与后台召回缺统一关联及可见的检索分路。

## 参考的 OSS 实现

本机参考根为 `/Users/zzp/zzp/oss-ref/`。MIRIX `mirix/server/rest_api.py:2959–2976,3056–3065,5066–5075` 的同步 warning 与 Graph Union，Letta Code `hooks/memory_logger.py:114–128,266–294` 的内容边界对照，Codex `codex-rs/core/src/client.rs:2560–2615` 的请求归属。 版本、比较与保留边界见[独立审查](../research/palbot-observability-v2-independent-review.md#oss-对照)。

## 如何做（技术实现）

按已有会话字节区间报告登记、出站、回执、推进、暂停与退避。Core 在真实启动及压缩后刷新，并记录沿用/空快照。主动、被动用关联 ID 串检索、渲染及实际注入。DEBUG 显示脱敏限长 Query 与有界结果 ID，INFO 保留元数据。文档提供正式服务日志排障。

## 要创建或修改的文件

`src/palbot/{memory,memory_sync,runtime,agent,config,logs}.py`，`tests/{test_memory,test_memory_sync,test_memory_passive,test_config,test_agent}.py`，`docs/deployment/mirix-local.md`，本卡与 `STATE.md`。

## 验收标准

- [x] 验证从 EOF/恢复、未达阈值/强制、空批/回执/游标失败、Core 沿旧、两路成功和降级、自动取消与迟到。用假凭证验证 INFO/DEBUG 正文边界及结果 ID 限额。

```sh
sh scripts/test_background_workflow.sh tests/test_memory.py tests/test_memory_sync.py tests/test_memory_passive.py tests/test_config.py tests/test_agent.py
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不改同步预算、保留策略、检索算法、回执及取消合同。不写正式记忆库。

## 备注

依据[决定 046](../decisions/046-日志V2与运行关联.md)和[日志 V2 实施设计](../research/palbot-observability-v2-design.md)。


验收记录。隔离定向 104 项通过，含主动及自动检索 INFO/DEBUG 分级、脱敏限长、结果 ID 上限，以及写游标失败时仍保留旧 Cursor。
