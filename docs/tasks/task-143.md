---
id: task-143
title: 缩减超长工具输出预览并明确长行续读
status: done
depends_on: [task-051]
created: 2026-11-30
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

普通结果超过 10,000 字符就落盘，但仍向模型发送接近 10,000 字符的预览。长行提示还会把未读完的当前行标为已展示，模型容易直接跳到下一行。

## 参考的 OSS 实现

复用 [task-051](task-051.md#参考的-oss-实现)，另见[本轮证据](../research/palbot-tool-output-preview.md)。Codex 的 `truncate_middle_with_marker` 先扣除标记，Nanobot 的 `maybe_persist_tool_result` 先扣除路径和提示，Hermes 的 `head_tail_split` 统一分配头尾，OpenCode 的 `truncate` 避免重复裁剪，Pi 的 `read.ts` 把普通分页与首行超限分开。

## 如何做（技术实现）

沿用 `deliver_tool_output` 的落盘与保留机制，超过 10,000 字符时扣除全部说明再按 20:80 生成不超过 1,000 字符的预览。检查秘书、Worker RPC、同进程助手与旧式后台通知，Worker 的路径提示一起纳入预算。受管 Shell 回执引用原现有作业，作业输出通过现有工具读取。保留 `read_file` 的分页、媒体和公开历史行为，明确行内剩余如何读取，再进入下一行。

## 要创建或修改的文件

- `src/palbot/tooling/output.py`、`tools.py`，以及 `core/agent.py` 的 `run_tool` 交付边界、`tasks/worker_runtime.py` 的工具 RPC 交付。
- `tests/test_output.py`、`tests/test_jobs.py`、`tests/test_web_search.py`、`tests/test_web_fetch.py`。
- `STATE.md`、决定及索引、调研及索引、`docs/guide/05-security-and-permissions.md`、`docs/testing.md`。

## 验收标准

- [x] 9,999、10,000 字符原样，10,001 字符起落盘。预览及说明最多 1,000 字符，头尾正文约 20:80，原始与省略长度可核对。
- [x] 已脱敏文件的路径、权限、过期、取回与降级行为经测试。Secretary 和 Worker 的普通输出交付及 Shell 通知经核对。
- [x] 普通 `read_file` 页在 10,000 字符内主动减少行数；长行连续执行真实 Shell 区间命令时从首个未显示字符读起，成功结果计入退出码和换行仍不超限。
- [x] 运行 `sh scripts/test_background_workflow.sh tests`、Ruff、任务一致性与 diff 检查。

## 不要做的事

不改 Agent Loop、上下文压缩、会话持久化、权限规则或 Shell 作业协议。不增加配置项，不接入浏览器。

## 备注

用户于 2026-11-30 明确批准实施此设计，见[决定 054](../decisions/054-超长工具输出预算.md)。

定向 111 项通过。隔离全量 1,114 项通过，6 条既有 Telegram 库弃用提示。Shell 同一行的首个续读段在退出码和换行计入后恰为 10,000 字符，后续分段可拼回整行。受管 Shell 完成回执原有的独立 4 KiB 尾部和原始日志生命周期沿用。阈值以脱敏后交付字符串计数，脱敏替换本身仍可能增加字符串长度。
