---
id: task-101
title: JSONL 写入可靠性、闭合响应边界与真实用量
status: done
depends_on: []
created: 2026-11-27
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

写盘报错后，秘书内存和 JSONL 可能给同一响应算出不同的历史位置。中转缺少单项完成事件时，成功终止标志也可能掩盖漏掉的工具项。解决这两处基础问题后，才能把稳定的切分位置和普通请求用量交给压缩引擎。[反例](../research/context-compaction-v1-review-20261127.md)

## 参考的 OSS 实现

- 本机 Pi `8d94085` 的 `packages/coding-agent/src/core/session-manager.ts` 用 `firstKeptEntryId` 恢复原文位置。PalBot 引用已持久化的完整响应边界，复用现有线性 JSONL。
- 本机 Codex `8727186a` 的 `codex-rs/core/src/context_manager/history.rs` 将真实统计作为用量锚点。PalBot 只保存 API 本次输入和输出。 [文件与行号](../research/context-compaction-v1-review-20261127.md#oss-对照和验证范围)

## 如何做（技术实现）

1. 增加顶层 `response_boundary` 和 `compaction` 维护记录及会话加载结果。原 item、只读列表和 Inbox 去重沿用原接口。检查点按稳定 ID 引用边界，读取时恢复最近检查点以后最新的有效 usage。
2. 耐久 append 共用既有锁、尾行修复和同步规则。正常逐条追加只检查文件末尾，原有 Inbox 去重扫描保留。区分文件追加结果不确定与后续 SQLite 操作失败。前者结束当前操作，秘书禁用该会话后续追加并提示重启，Worker 走既有班次失败路径。重启或再开班按文件本身恢复，原进程不试图自动重发或重建位置。
3. 有边界记录的普通会话仅核对终止快照中完成项的数量、顺序、类型及可比 ID，工具项核对 `call_id` 和工具名。缺项或冲突走原未完成机制。快照缺失时保留旧普通回合行为，该响应不给新的边界/用量。完整响应的输出和整批工具结果成功持久化后才落边界，然后才允许插话注入；取消或断流沿原路径结算。保留 UI 对 input/cache 的原有回调。
4. 将 Worker 当前班次数据移入 instructions，保留已有字段及权限约束。只读工具现场在有限尾段内跳过维护记录，普通记录仍用现有 64 KiB 窗口和页大小。完整窗口和扫描上限见决定 044。

## 要创建或修改的文件

- `src/palbot/session.py`、`stream.py`、`agent.py`、`runtime.py`、`worker_main.py`。仅在需要转发文件写入错误时调整 `task_messages.py` 或 `worker_runtime.py` 的现有错误路径。
- 新增 `tests/test_session_compaction.py`。补充下列命令覆盖的基线测试文件。同步本卡和 `STATE.md` 的执行状态。

## 验收标准

- [x] 一次普通 item 的故障注入使写入结果不确定，后续会话追加被拒绝；重启恢复后可继续写入，内存和磁盘位置一致。半行可修、完整无换行可补、完整坏行保留并报错。边界或检查点写入异常时当前进程不发布失败结果，重启只认格式合法、顺序有效且成功同步的记录。
- [x] 无工具响应和多工具响应的边界都在全部输出落盘后。终止快照含缺失或冲突工具、断流、取消、写盘失败的反例没有假边界，也没有缺失工具执行。快照缺失的既有普通请求兼容。
- [x] 595000 输入加 10000 输出恢复为 605000，缓存不重复计。无效字段不会冒充零。有效检查点后用量为未知，下一条有效边界恢复；普通原文顺序及稳定 ID 去重一致。
- [x] 两班使用各自当前的 Worker 运行信息，原历史无临时位置。只读历史和 Worker 现场略过维护记录且无摘要泄漏；给短正文后的尾部追加 70 KiB 检查点，前一条正文仍可在公开现场读取。超过有限扫描范围可报告无现场。

```sh
PYTHONPATH="$PWD/src:$PWD/tests" uv run pytest tests/test_session_compaction.py tests/test_session.py tests/test_session_readonly.py tests/test_history_viewer.py tests/test_stream.py tests/test_stream_lifecycle.py tests/test_agent.py tests/test_v1_inbox.py tests/test_v1_runtime.py tests/test_v1_worker.py
uv run ruff check .
uv run python scripts/check_tasks.py
git diff --check
```

## 不要做的事

本卡不启用摘要或自动压缩。普通追加不做新增全文件扫描，不新增事务日志、索引、旧格式迁移或原地恢复协议。

## 备注

- [决定 044](../decisions/044-上下文压缩与空闲Dream.md) §2–4。
- Inbox 的文件写入与 SQLite 确认分两步。若后一步失败，秘书仍需接收已同步的原文位置，避免后续边界出现偏移。仅为此在 `task_messages.py` 的现有交接方法提供落盘回调，保留认领和监督协议。
- 2026-11-27 卡片定向回归 154 项通过。用 `sh scripts/test_background_workflow.sh tests` 运行隔离全量回归，984 通过、1 失败。失败为 `tests/test_wire.py::test_system_prompt_has_fixed_recorded_time_explanation` 的既有系统提示词行序断言，已在未改动的 `ee9476a` 快照中单项复现。隔离见证的 548 个 PID 和 191 个进程组无残留。ruff、任务一致性与差异检查通过。真实中转及自动压缩留待后续卡。
