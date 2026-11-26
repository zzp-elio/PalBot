---
id: task-094
title: Worker 打开网页搜索与抓取
status: done
depends_on: [task-093]
created: 2026-11-26
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

用户 t1222 明确希望给 Worker 打开网页搜索和网页内容抓取。当前 `web_search`/`web_fetch` 已在 `TOOLS`、`TOOL_HANDLERS` 和秘书路径中实现，权限评估（含 Turbo 直接放行、安全底线仍拒绝）也已覆盖这两个工具，但 `WORKER_TOOL_NAMES` 只包含文件工具、`run_shell` 与作业查看/读输出/停止，`execute_worker_tool` 会拒绝名单外的名称。Worker 默认 Turbo 且不额外沙箱（决定038），打开后这两个工具会直接执行、不问用户。

本卡依据[决定043](../decisions/043-后台任务改名开工通知工人网页与近况一览.md)第 3 条。依赖 093 只为串行改 `tools.py`/`agent.py`，功能上只依赖现有工人工具清单与网页实现。不要并入改名、开工通知、近况一览或 `send_user_message` 说明。

当前核对基线：`tools.py` 中 `WORKER_TOOL_NAMES = WORKER_FILE_TOOLS | {run_shell, job_list, job_output, job_kill}`；`V1_WORKER_TOOLS` 从 `TOOLS` 按该名单过滤；`agent.py` 工人循环使用 `V1_WORKER_TOOLS`，秘书使用 `V1_SECRETARY_TOOLS`（已含网页工具）。工人仍无 `send_user_message`/`send_user_file` 和秘书任务工具。

## 参考的 OSS 实现

不重新扫全仓。网页能力复用 PalBot 已有搜索/抓取实现与 `security.py` 评估，不对照 OSS 重写搜索栈。本卡是用户对工人工具清单的产品决定。

## 如何做（技术实现）

### 1. 按现有注册把两个工具加入工人清单

把 `web_search` 与 `web_fetch` 加入 `WORKER_TOOL_NAMES`，从而使 `V1_WORKER_TOOLS` 与 `execute_worker_tool` 允许它们。不要复制或重写 `web_search`/`web_fetch` 实现，不要改搜索后端、默认结果条数或抓取解析。秘书路径保持已有网页工具，不要拆成两套实现。

工人仍然**不能**拥有：`send_user_message`、`send_user_file`、以及全部秘书任务工具（含 092 的 `update_task`）。文件工具边界、敏感路径和安全底线保持现状。

### 2. 权限：Turbo 直接执行，底线仍拒绝

不要为 Worker 单独改默认权限模式，也不要额外打开沙箱。沿用 038：Worker 默认 Turbo、`sandbox_terminal=False`。`security.py` 已在安全底线之后对 Turbo 返回 ALLOW，因此工人调用这两个工具时不应再向用户询问。本卡若发现工人路径没有走到统一 `evaluate`，必须接到现有评估，而不是新写一套放行逻辑。

测试须固定：Turbo 工人对普通查询/URL 不触发向用户的审批；安全底线仍拒绝的情况继续拒绝。不要承诺“工人可以访问任意内网/凭证”。秘书自身仍是更谨慎的 default（本卡不改秘书权限默认）。

### 3. 说明随本卡接口补齐

工人 system 可补一句：需要查阅公开网页资料时使用 `web_search`/`web_fetch`，结果交给秘书，不要尝试给用户发消息。不要把秘书任务工具说明抄进工人上下文。秘书说明不必展开工人网页细节，但不要再暗示工人完全不能上网（若现有文本有此暗示，改掉）。工具 schema 正文若已通用，可保持，不必为工人再写第二份互相冲突的 description。

## 要创建或修改的文件

- `src/palbot/tools.py`：工人名单纳入两个网页工具；不改处理器实现。
- `src/palbot/agent.py`：工人 instructions 短补；确认工人 `available_tools` 实际包含二者，且不含发用户消息和任务工具。
- 若工人执行路径有额外允许名单，一并按本卡接通，备注实际文件。
- 定向测试：工人工具清单、`execute_worker_tool` 允许网页工具并拒绝 `send_user_message`/`delegate_task`；Turbo 不询问；安全底线仍拒绝。网页调用可 mock 网络，不打真实外网，不启产品实例。
- 本卡实施记录与 STATE。038 历史正文不重写。

## 验收标准

| 场景 | 必须观察到 |
|---|---|
| 工人 available_tools | 含 `web_search` 与 `web_fetch`，名称与秘书侧同一 schema 来源；不含 send_user_message/send_user_file 与全部 V1 任务工具 |
| execute_worker_tool 允许网页工具 | 名称在名单内可进入现有处理器（网络用替身/夹具）；不再因“非工人工具”直接拒绝 |
| 工人调用 send_user_message 或 delegate_task 等 | 仍拒绝 |
| Turbo 工人普通 web_search/web_fetch | 不向用户发起审批；安全底线拒绝例仍为拒绝 |
| 秘书 | 仍拥有这两个工具；秘书默认权限模式不被本卡改成 Turbo |
| 文件/敏感路径/危险删盘底线 | 工人文件与 Shell 原回归不倒退 |
| 工人实际请求 | 发出的 tools 列表含二者；system 若有补句，只在工人分支出现 |

## 不要做的事

不重写搜索/抓取实现，不新增搜索供应商，不给工人发用户消息或任务工具，不改 Worker 默认模式或额外开沙箱，不改秘书默认权限。不做删除、近况一览或开工通知（已由前卡负责则不要重做）。不恢复文档硬门禁。不打真实外网作为必过验收，不碰真实实例与用户账本。

保护全部既有 dirty/index/083/规划。只做本卡。

## 备注

- 用户已接受：工人默认 Turbo，打开网页工具后不会先问用户。
- 本轮写卡未实施代码、未启动执行者、未 commit/push。一次只本卡，完成交 Mika 独立审查。
- 实施记录由执行者追加，并写明哪些网页测试走了网络替身。

- 实施落点补充：Worker 子进程没有搜索服务和密钥，`runtime.py` / `task_notifications.py` 将现有服务引用交给监督器，由 `worker_main.py` / `worker_runtime.py` / `tool_context.py` 复用私有 RPC 调用原网页处理器。继续用 Worker 的可信权限身份，沿用原工具参数与限制；无需把搜索密钥扩散到子进程。

### 2026-11-26 实施记录

- 同一工具定义加入 Worker 模型清单。生产 Worker 复用当前 Runtime 的网页服务，私有 RPC 按可信 ToolContext 经现有网页参数校验及权限评估。真实临时 Worker 在秘书仍为 default 时通过两个网络替身完成查询和抓取，无审批回调。替身未收到本机地址或带登录凭证 URL。直接工具测试另核 default 秘书仍需问、非 Turbo Worker 无自动许可。角色测试核验全部秘书工具及发用户消息/文件禁用。
- `sh scripts/test_background_workflow.sh tests/test_security.py tests/test_task_tool_guidance.py tests/test_web_search.py tests/test_web_fetch.py tests/test_worker_sandbox.py tests/test_worker_tools.py tests/test_v1_worker.py::test_real_worker_web_tools_reuse_runtime_network_doubles` 为 230 通过、0 失败、0 跳过。ruff、任务检查与 diff 检查通过。真实搜索供应商/网络、真实模型和用户渠道未测。
