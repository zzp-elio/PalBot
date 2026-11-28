---
id: task-111
title: 记忆提取的 Token 估算计入已有语音转写
status: done
depends_on: [task-110]
created: 2026-11-28
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

对长期记忆 V1 提交 `33a81444fd73805226b76d0c488bce9d134df464` 做静态复审，发现 [memory_sync.py:48–64](../../src/palbot/memory_sync.py#L48-L64) 的 `_estimated_tokens` 对普通 content 中的音频引用只按空 text 字段估算，独立音频项也未读取转写；工具输出列表则按原始引用字符串估算。而实际 `_content_parts` 会读 STT 缓存并导出转写正文。连续长语音可能延迟 8K 正常提取，积压批次的 32K 软预算也可能低估实际材料。这是估算和实际导出不一致，不是 MIRIX 提取算法的问题。尚未独立运行反例，实施时先用合成缓存复现。

## 参考的 OSS 实现

复用 [task-105](task-105.md) 与 [本地语音转写调研 §4](../research/stt-local.md#4-开源项目的转写入口与兜底)：本机 `/Users/zzp/zzp/oss-ref/nanobot`（955b1ed）`nanobot/channels/weixin/runtime.py:1241–1251` 将转写文本作为模型材料；本机 Codex（529d965）`codex-rs/core/src/context_manager/normalize.rs:394` 对不可用音频使用占位。沿用 PalBot task-105 已实现的只读 STT 缓存入口，以及当前记忆导出 `_content_parts` 的媒体 ID 校验与缺失占位。已有调研足以支撑此次局部修复，无需重新审计所有记忆系统。

## 如何做（技术实现）

1. 在 `MemorySync` 的估算路径复用现有 `read_transcript` 回调（仅缓存读取）；让有缓存的音频按实际导出的文字粗估，缺失、无效 ID、不可读或空白缓存继续按现有占位估算。覆盖用户消息 content 中音频、旧式独立音频项，以及已有支持的工具输出音频列表（按实际截断规则计量）。保持普通文本、图片和其他工具的既有软估算规则。
2. 8K 检查 `_meets_threshold` 与 32K 批次切分 `_batch` 使用同一估算逻辑。继续跳过 reasoning、维护记录与主动检索结果等不提交的内容；无需为了估算读取图片二进制、重新转写或构造完整导出 payload。工具配对及允许单条超出软预算的现有行为不变。
3. 继续使用事件驱动 Turn End / 压缩前 Flush，保持 Cursor、Target、持久化与回执合同不变。优先最小改动，可复用短小的音频文本转换辅助函数，不新增服务和状态。

## 要创建或修改的文件

- `src/palbot/memory_sync.py`
- `tests/test_memory_sync.py`
- 本卡及 `STATE.md`。

## 验收标准

- [x] 用临时日志、假客户端和合成长转写复现旧估算低估；修复后累计转写达到软阈值的正常回合会登记 Target，无需等压缩；低于阈值仍不登记。
- [x] 积压多条长转写时按相同粗估规则分批，正常批次约受 32K 软预算约束，原有工具配对不被破坏。
- [x] 用户音频、独立音频、工具输出音频均覆盖；缓存缺失或无效时不阻塞正常同步；验证没有调用 ASR、没有联网、没有修改原始日志或转写缓存。
- [x] 现有同步、压缩和多模态回归通过。

```sh
uv run pytest tests/test_memory_sync.py tests/test_compaction_runtime.py tests/test_stt.py tests/test_wire_multimodal.py
uv run ruff check .
uv run python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不改变 8K/32K 软预算，不引入精确 tokenizer、定时提取、重新 ASR、复杂队列、额外模型调用或 MIRIX 源码改动。不顺手改被动检索、16KB 返回预算、主动检索取消、AutoDream、部署编排及 Core 刷新策略；这些是已接受的取舍或待实际使用观察的事项。

## 备注

用户要求将修复建议直接写入 GitHub，交由原 Codex 会话按项目规范核对后实施。当前仅静态审查，不代表已修复或已通过测试。若本地已有同等修复，以实际代码和测试证据为准，不重复开发。

2026-11-28 实施验收。修复前三条新增回归均失败，分别复现累计语音超过 8K 后 Target 仍为 0、语音积压只提交一批、空白缓存被误作转写。修复后定向回归 57 项及禁止 IP 网络的隔离全量 1056 项通过。全量有 3 条 Telegram 依赖弃用提示。Ruff、任务一致性及差异检查通过。
