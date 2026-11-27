---
id: task-104
title: 长期 Worker 压缩、跨班次恢复与端到端验收
status: done
depends_on: [task-103]
created: 2026-11-27
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

长期 Worker 的工具链和稳定会话会跨班次增长。它需要与秘书共用压缩能力，并继续使用本班可信的工作信息。端到端回归需要证明真实调用链没有重复执行工具或改变任务结算。

## 参考的 OSS 实现

- 本机 Pi `8d94085` 的 `compaction.ts::findCutPoint` 与本机 OpenClaw `ef006253e` 的 `summary-checkpoint-prompt.ts::prepareCompactionSummaryRequest` 说明长回合可以保留尾部并总结较早工作；PalBot 以闭合响应组作为最小切分单位。
- 本机 Hermes `04be1bc0` 的 `agent/context_compressor.py::_build_summary_prompt` 提供工作交接视角，使用决定 044 中明确班次身份来源的 Worker Prompt。 [文件与行号](../research/context-compaction-v1-review-20261127.md#oss-对照和验证范围)

## 如何做（技术实现）

1. 长期 Worker 沿同一 `sub_id` 的 JSONL 加载元数据，跨 `agent_loop` 调用保留当前会话用量与冷却。与秘书共用阈值、溢出重发和失败策略，使用 Worker Prompt。动态运行数据从当前 `ToolContext` 提供。
2. 本步防御性检查使用既有 Inbox RPC 返回的稳定 ID，包含已见且去重的 item。整班 `processing` 不作为保留线。等待期间沿用原作业、子助手与进度机制；步骤失败由既有 Worker exit 路径报告，监督端和其他会话照常。
3. 临时数据和假客户端走秘书、长期 Worker、独立子助手及现有 TUI/Telegram 入口的回归。完成离线验收后，经用户授权用独立测试数据和低阈值注入验证实际中转。记录模型、日期、usage、输出预算、错误码样本和是否接受摘要后工具/推理回放及跨班次恢复。

## 要创建或修改的文件

- `src/palbot/worker_main.py`，必要时小改 `agent.py` 或 `compaction.py` 的接线。复用现有监督协议与权限。
- 新增 `tests/test_compaction_worker.py`，必要时补下列相关测试。`README.md`、`docs/testing.md` 在实施完成后写实际行为和验收方法。同步本卡和 `STATE.md`。

## 验收标准

- [x] 长 Worker 工具循环达到 600K 后可压缩，旧输入仍处于整班 `processing` 也能形成切点；本步去重命中的来信仍受保护。断言真实业务工具执行次数、调用结果配对和原始历史顺序。
- [x] 同 `sub_id` 跨两个 `run_id` 加载摘要及有效用量，只使用当前班次的动态运行事实；两个 Worker 和秘书各自隔离。一次性子助手照常，Worker 等待阶段无维护。
- [x] 紧急失败与写盘错误走既有班次失败/停止路径，其他任务和秘书仍继续。秘书 Dream 期间证明 Worker 汇报可入箱、维护结束按原路径消费。Worker 公开现场和历史窗口行为符合 101。
- [x] 全量离线回归和静态检查记录实际结果。真实中转的三组验证覆盖秘书摘要、工具批次后摘要与续跑、Worker 跨班恢复，同时确认终止快照足以形成闭合边界。小阈值试验只验证协议和调用链。

```sh
PYTHONPATH="$PWD/src:$PWD/tests" uv run pytest tests/test_compaction_worker.py tests/test_v1_worker.py tests/test_v1_workflow.py tests/test_worker_tools.py tests/test_subagents.py tests/test_v1_runtime.py tests/test_task_tool_guidance.py
PYTHONPATH="$PWD/src:$PWD/tests" uv run pytest
uv run ruff check .
uv run python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不接入 Worker Dream 或长期记忆，不改变 Worker RPC 和权限范围，不迁移、清理或压测真实个人数据，不将模型推断当成测试结果。

## 备注

- [决定 044](../decisions/044-上下文压缩与空闲Dream.md) §2、§4、§6、§9。
- 2026-11-27 定向 50 项通过。运行 `sh scripts/test_background_workflow.sh tests`，隔离全量 1026 项通过，0 失败、0 跳过，3 条 Telegram 依赖既有弃用警告；见证 549 个 PID 和 191 个进程组，无残留。ruff、任务一致性与差异检查通过。
- 同日约 19:26 使用已配置中转的 `gpt-6.1-terra`，在临时 HOME、JSONL、任务库与合成目录中注入低阈值和低保留预算，共 8 个真实 Responses 请求。三个摘要请求都接受 32K 输出预算，全部普通和摘要响应都带有完整终止快照。用量如下，均为输入加输出。

| 真实场景 | 摘要用量 | 普通请求用量 | 结果 |
| --- | --- | --- | --- |
| 秘书 | 2495 + 43 | 3605 + 20 | 接受以合成 user 摘要开头的普通请求。 |
| 工具批次 | 1775 + 183 | 3547 + 59、2912 + 18 | 真实 `read_file` 对合成文件执行一次，调用及结果在有摘要的请求中成功回放。 |
| Worker 跨班 | 2271 + 146 | 2492 + 57、2535 + 109 | 下一班重开同一会话，复用摘要及一条上一班的推理项。 |

本轮真实请求无服务错误码。超限分类和一次重发由离线注入验证，真实 1M 容量与长历史摘要质量待实测。
