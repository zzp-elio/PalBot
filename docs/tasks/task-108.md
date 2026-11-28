---
id: task-108
title: 秘书原始 JSONL 异步记忆同步
status: done
depends_on: [task-107]
created: 2026-11-28
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

必须从原始日志提炼历史，不能在压缩后丢掉未同步的原文，也不能阻塞回复。Codex 的回执/时间/历史起点反例已由用户决定按轻量方式收口。

## 参考的 OSS 实现

nanobot `955b1edd` memory.py/gateway_runtime.py 的独立进度与完成回执、Pi `d57c2d2` session-manager 的 append-only 投影、Hermes 外部记忆串行更新；MIRIX add_sync、conversation_content.py、memory_tools.py 的 occurred_at override。PalBot 已有决定 044 及 task-105 STT 缓存。

证据与适用范围：[审查收口](../research/palbot-mirix-memory-v1-review-resolution.md)、[Codex 第一轮报告](../research/palbot-mirix-memory-v1-independent-review.md)、[详细设计 r2](../research/palbot-mirix-memory-v1.md)。

## 如何做（技术实现）

- 新 `memory_sync.py`（或现有 memory.py 内聚实现）持久化 Cursor/Target byte offset 与简单绑定；首次启用修复后 EOF，恢复已有状态。单线程 Event/Condition，网络不持锁，原子状态写，失败退避，不创建队列。
- `_turn()` 正常收尾后检查 Target 之后有效材料粗估 >=8192，更新 EOF Target；不要求 response_boundary，不加新标记。`Compactor.maintain` 真实计划前可选秘书 hook 强制登记全部耐久 EOF，不等 MIRIX；所有触发类型覆盖。
- 解析原始 item 信封，逐条带 ts/source；保留用户/助手正文、图像、已有 STT 文本、普通工具和后台通知。识别并跳过压缩/边界、reasoning、主动搜索 call/result；不上传任意文件、原音频或密文。普通批次不传 occurred_at。
- 后台 add_sync 返回 success+processed 推进，明确失败不推进；接受遗漏/重复。重启恢复登记目标，未登记短尾等下一事件；没有年龄触发。

## 要创建或修改的文件

新增 `src/palbot/memory_sync.py`、`session.py`（只读辅助）、`runtime.py`、`compaction.py`（可选 hook）、`memory.py`；`tests/test_memory_sync.py`（新增）、`tests/test_compaction_runtime.py`、`tests/test_session_compaction.py`、`tests/test_v1_runtime.py`；本卡与 STATE。

## 验收标准

- [x] 首次启用不回填，EOF 包括旧取消尾；旧状态恢复，不重置。
- [x] 正常 Turn End 无最终 response_boundary 也能登记；未达 8K 不触发；空轮询不扫描日志。
- [x] 压缩开始立即登记 EOF、不等远端，后台提取时压缩并继续新增消息，Cursor 不覆盖新 Target，跨 compaction 跳过摘要。
- [x] 多字节偏移、失败/丢回执重试、关闭、重启、仅过滤记录、普通工具对和主动工具对、时间与 STT/图片来源；旧日志不修改。
- [x] 用 fake client 验证已知 processed 风险不导致无界重试，未回执不推进；同进程一个同步请求在途。

```sh
uv run pytest tests/test_memory_sync.py tests/test_memory.py tests/test_compaction_runtime.py tests/test_session_compaction.py tests/test_v1_runtime.py
uv run ruff check .
uv run python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不新增 SQLite 表、提取任务队列、Turn End 持久标记、年龄触发、事务幂等协议或 MIRIX 内部改造。

## 备注

依据[决定 045](../decisions/045-秘书长期记忆接入MIRIX.md)。用户已明确本轮架构取舍；本机核对编号及当前工作树后按 AGENTS.md 一次认领一张卡。实际测试结果尚未产生；不得提前勾选验收项。

2026-11-28 本机定向回归 66 项通过，ruff、任务一致性和差异检查通过。验证首次 EOF、普通收尾不依赖 Response Boundary、压缩前登记与并发推进、跨压缩、失败及重启、停止后禁止迟到更新、仅过滤行、损坏行、图片及已有转写。隔离端到端与实际模型结果留 task-110。
