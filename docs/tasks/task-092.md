---
id: task-092
title: 秘书可修改后台任务标题和说明
status: done
depends_on: [task-091]
created: 2026-11-26
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

用户 t1220 问秘书现在能不能改后台任务的 title 和 description。当前五个工具里，这两字段只在 `delegate_task` 创建时写入，之后没有修改入口；`send_worker_message` 只能给 Worker 发后续指示。t1221/t1222 确认值得先做这个窄能力：秘书一开始概括不准，或用户后来想换个更顺口的名字，都很常见。

本卡依据[决定043](../decisions/043-后台任务改名开工通知工人网页与近况一览.md)第 1 条，只做改标题和说明。删除、开工通知、工人网页、近况一览和 `send_user_message` 说明由后续 093–095 实施，本卡不得提前做。

当前核对基线 `838081691d858820015a24ba3ed2146b5b52178b`：`tasks` 表已有 `title`/`description` 非空 CHECK；`list_tasks` 摘要含 title 与班次快照；`get_task` 含完整 title/description。没有更新接口，也没有顶层 Task.status。

## 参考的 OSS 实现

复用[四项目控制流程核查](../research/task-067-oss-control-flows.md)已有版本、绝对路径与逐行证据，不重新扫全仓；只读参考根 `/Users/zzp/zzp/oss-ref/`：

- OpenClaw `f77032845`，OC2/OC3：无效参数在写库前拒绝；受理事实与执行分开。
- Hermes `1fcc57e6`，HE1/HE2：参数与返回效果写清。

这些证据支持“创建后的元数据修改应是窄接口、失败不产生副作用”。**改名是用户产品决定，不伪称 OSS 已有同名 `update_task`。**

## 如何做（技术实现）

### 1. 新增秘书工具 `update_task`

在现有 `V1_TASK_TOOLS` / `V1_TASK_TOOL_NAMES` / `tasks.run_tool` 接线中增加第六个秘书任务工具，名称锁定为 `update_task`，不要改成 patch/rename 等别名，也不要塞进 `delegate_task`。Worker 工具清单不得出现此工具。

模型可见输入（沿用现有自动 `operation_id`，不把内部 ID 做成模型字段）：

| 字段 | 合同 |
|---|---|
| `task_id` | 必填，非空文字，校验与 `get_task`/`send_worker_message` 对齐；未知任务走现有 TaskStoreError 文本路径，不编造成功回执 |
| `title` | 可选。若出现，必须是 string，且 `strip()` 后非空，与创建时“必须是非空文字”对齐。通过后**原样保存**（含首尾空白），不另做格式检查 |
| `description` | 可选。规则同 title，与创建时对齐，原样保存 |

- 至少提供 `title` 或 `description` 之一；两个都不出现，或出现的字段是空串/纯空白，必须在写库前拒绝，说明需要非空 title 和/或 description，**本次未修改任何任务**。
- 只改提供且通过校验的字段；未出现的字段保持原值。不能用空串、空白或 null 清空字段。显式 null 与错误类型沿用现有任务工具合同（出现则必须是 string），不要伪装成本条业务错误。
- 不接受 repo_path、message、状态、目录或其他字段。出现未知参数按现有工具参数校验处理。
- 不发明任务状态机，不按 queued/running/已结束限制能否改名；只要任务存在即可改。正在跑的 Worker 不必通知，也不要因此向 Worker Inbox 写入 instruction。
- 不做历史版本，不新增表或列。

工具 description 须写清：用于纠正已有后台任务的短名称或长期目标说明；只改这两字段，列表和查询会立刻看到新值；不会通知正在运行的 Worker，也不会改工作目录或班次。

### 2. 写库、回执、查询立刻可见

在现有 coordinator → store 写事务中更新对应行。成功回执至少包含：

```json
{
  "task_id": "实际任务编号",
  "title": "更新后的标题，或未改时的原标题",
  "description": "更新后的说明，或未改时的原说明"
}
```

不要编造 run_id，不要改变班次、目录、消息或调度。同一成功调用之后，`list_tasks`（含按新旧标题/说明检索）和 `get_task` 必须立即返回新值；不要缓存旧标题。

幂等：接入现有 `run_tool` 的 `operation_id` / `task-call:{operation_id}` 去重。同一标识且同一参数重放，返回当时任务的当前 title/description，不再次误报失败。同一标识用于不同参数则拒绝，与现有派工/续做对齐。去重记录**不得**进入秘书或 Worker 的 pending Inbox，不得写成 `instruction`/`run_result`，也不得喊醒 Worker。若需落盘，使用不会进入日常待处理队列的已有消息类型（例如 `kind=control` 且 `state=handled`，或同等已有路径），并在测试中证明不会因此领取一条“改名通知”。不要为幂等新表。

### 3. 说明随本卡接口补齐

本卡就把 `update_task` 写进秘书 system（任务工具负责改已有任务的标题和说明；需要现状仍用 `get_task`）和工具 schema。字段计数按本卡结束后的六个任务工具更新相关测试与注释（在原 16 个模型输入字段上增加本卡 3 个：`task_id`/`title`/`description`）。不要把这部分留到 095。不要在本卡写开工通知、网页工具、近况一览或 `send_user_message` 新用法。创建合同（042/091）不变。

文档格式仍是软约定，不恢复文档硬门禁。

## 要创建或修改的文件

- `src/palbot/tools.py`：新增 `update_task` schema 与说明，纳入 `V1_TASK_TOOLS`。
- `src/palbot/tasks.py`、`src/palbot/task_store.py`：参数校验、更新、回执、operation_id 去重；list/get 读到新值。
- `src/palbot/agent.py`：秘书 instructions 补上该工具的短用法；Worker 分支不得出现。
- 定向测试：复用 `tests/test_v1_store.py`、`tests/test_task_tool_guidance.py` 及实际相关 tasks/agent 夹具；用现有假模型/临时账本，不启真实实例。
- 本卡实施记录、STATE 本卡状态；必要时仅在 043/设计 0B 同步已实施标记。不改 093–095 的待实施合同，不重写 038–042 历史正文。

## 验收标准

按矩阵留证。除特别标注，写路径应走实际 `agent.run_tool → coordinator → store`，不能只测新 helper。

| 场景 | 必须观察到 |
|---|---|
| 只改 title | 成功；库中 title 为原样新值，description 不变；随后 list 摘要与 get 都是新 title；按新 title 能搜到，按旧 title 不再命中该字面（除非说明里仍含） |
| 只改 description | 成功；title 不变；get 立即可见新说明；list 按新说明关键词能命中 |
| 同时改两个字段 | 两字段均为新值；list/get 一致 |
| 缺 title 且缺 description，或提供的字段为空串/纯空白 | 写库前拒绝；任务行字节不变；无新 Inbox/班次/wake Worker |
| 错误类型、显式 null、空/未知 task_id | 沿用原类型/存在性错误；不伪装成“请填非空标题”；不部分写入 |
| 含首尾空白的合法非空 title/description | 原样保存，与创建合同一致，不 strip 后写回 |
| 任务正处于 queued/starting/running/已结束 | 均可改名；Worker 无新 instruction；班次状态与目录不变 |
| 同一 operation_id 同参重放 | 返回当前 title/description，不报“已用于不同参数”，不重复副作用 |
| 同一 operation_id 不同参数 | 拒绝；库中保持第一次成功后的值 |
| 秘书实际工具清单 | 秘书 `available_tools` 含 `update_task` 且说明与合同一致；Worker `V1_WORKER_TOOLS` / `execute_worker_tool` 不含且拒绝该名称 |
| 既有约束未倒退 | 创建/续做/停止/查询原合同回归仍过；不改 schema 版本 |

## 不要做的事

不实现删除或跨表物理清库。不发开工通知，不改派工回执，不给 Worker 打开网页工具，不把近况一览或 `send_user_message` 新用法并进本卡。不新增表/列，不发明 Task.status，不通知正在跑的 Worker，不把改名写成给 Worker 的 instruction。不恢复文档硬门禁，不扩 send 换目录、多 job 聚合或巡检框架。

保护全部既有 dirty/index/083/规划；不读写 `assert/`、`.env`、真实秘密配置、用户 skills、真实任务目录/会话/日志/数据库，不碰真实实例或部署切库。只做本卡。遇阻断先如实记录，不自行改设计。

## 备注

- 本卡是 t1222/t1223 批准范围的第一张。后续 093 依赖本卡，只为串行避免同时改 tools/agent，不是功能上必须先改名才能开工通知。
- 本轮（写卡）只修订公开规划，**未实施源码或测试、未启动执行者、未 commit/push**。用户把本卡正文和启动提示贴到聊天转交后，由 Codex/Antigravity 认领实施，完成交 Mika 独立审查；一次只本卡。
- 实施记录（执行者追加）：改动核对、矩阵证据、命令与 pass/fail/skip、未验项、无关 dirty/index 保护。设计不可行先报告，不自行替换方案。

### 2026-11-26 实施记录

- `agent.run_tool → coordinator → store` 接入 `update_task`。只更新已提供的字段，保持有效正文原样。成功回执给出任务当前值。操作键和修改同事务，去重用 `control/handled`，不会被秘书或 Worker 领取，也不唤醒调度。
- 真实发出的秘书工具清单为六个后台工具、19 个输入字段。验证只改标题、只改说明、同时修改、新旧名称和说明搜索、空白/类型/null/未知任务/越权字段、queued/starting/running/已结束、同参重放与异参冲突、目录和班次不变、Worker 拒绝。账本结构在本卡未变。
- `sh scripts/test_background_workflow.sh tests/test_task_tool_guidance.py tests/test_v1_store.py tests/test_v1_inbox.py tests/test_worker_tools.py` 最终 86 通过、0 失败、0 跳过。首轮 83 通过、3 失败，夹具在非 running 班次错误地直接读取 Worker Inbox，改为对比持久指令并仅在 running 时验证实际领取。ruff、任务一致性与 diff 检查通过。真实模型及渠道未测。按 t1226 交下一张依赖卡继续实施，整批结束交 Mika。
