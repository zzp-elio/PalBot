---
id: task-105
title: 压缩摘要材料复用已有语音转写缓存
status: done
depends_on: [task-104]
created: 2026-11-27
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

提交 `0551924` 的普通回放可用 `wire._audio_text` 读取语音转写。压缩材料只投影音频引用，原音频移出近期历史后，已有转写可能无法传给摘要模型。这与[决定 044](../decisions/044-上下文压缩与空闲Dream.md) §4–5 的缓存优先规则不一致。

## 参考的 OSS 实现

复用[本地语音转写调研 §4](../research/stt-local.md#4-开源项目的转写入口与兜底)。本地参考库中，nanobot `955b1ed` 的 `nanobot/channels/weixin/runtime.py:1241–1251` 将转写文本作为模型材料，缺失时保留音频引用；Codex `529d965` 的 `codex-rs/core/src/context_manager/normalize.rs:394` 在音频不可用时生成占位，原历史仍可回放。

## 如何做（技术实现）

1. 在现有 STT 提供按媒体哈希只读缓存的入口，与普通转写共用路径规则。秘书将该入口交给压缩器。
2. 投影消息附件、工具结果和独立音频项时，将可用的缓存转写与原音频引用一起传给现有估算和摘要脱敏流程。缓存缺失、空白、损坏或媒体 ID 无效时沿用当前引用占位。

## 要创建或修改的文件

- `src/palbot/stt.py`、`compaction.py`、`runtime.py`。
- `tests/test_compaction_runtime.py`、本卡和 `STATE.md`。

## 验收标准

- [x] 秘书请求中的摘要材料包含已有转写，仍保留音频引用。缺失、空白、不可读缓存及无效 ID 的音频仍为原有占位。
- [x] 测试让 ASR 入口报错以验证压缩未调用它，核对原历史与缓存文件保持原状。

```sh
uv run pytest tests/test_compaction_runtime.py tests/test_compaction.py tests/test_stt.py tests/test_wire_multimodal.py tests/test_telegram_media.py
uv run ruff check .
uv run python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不重新执行 ASR，不修改 JSONL 格式、缓存布局或 Worker 的读取权限，不接入长期记忆。其他 V1 局限留待后续。

## 备注

- 用户对 `0551924` 独立审查后明确要求本卡所述修复。沿用决定 022 和决定 044。
- 2026-11-27 定向回归 81 项通过，覆盖已有缓存、四类占位回退、三种历史音频形态及原始文件。Ruff、任务一致性与差异检查通过。
