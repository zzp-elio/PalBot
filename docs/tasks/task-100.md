---
id: task-100
title: 带可选字段的工具显式声明 Responses strict
status: done
depends_on: [task-098]
created: 2026-11-26
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

秘书调用一次性 `create_cron` 时反复带上空的 `cron`，被既有的二选一校验拒绝。task-098 的单工具试验显式发送 `strict: false` 后，用户报告实际调用成功。一次成功支持继续验证同类工具，尚不足以确认中转如何处理所有 schema。

PalBot 的公共工具声明还有九个工具依赖真正省略可选字段。例如 `update_task` 省略某字段会保留原值，`delegate_task` 使用已有目录时要求省略所有初始化正文，`run_shell` 省略 `background` 时沿用默认模式。

## 参考的 OSS 实现

- OpenCode 本地基线 `893e8dc43f05e872d4cac603486ce8a7181170fa`。在 `/Users/zzp/zzp/oss-ref/opencode/packages/ai/src/protocols/open-responses.ts:473`，`lowerTool` 把原 `inputSchema` 发送为 `parameters`，并明确设置 `strict: false`。
- Codex 本地基线 `529d965d80a36f7b5d9d9ab218d88daf41106748`。在 `/Users/zzp/zzp/oss-ref/codex/codex-rs/core/src/tools/handlers/shell_spec.rs:88`，`exec_command` 显式设置 `strict: false` 并单独给出必填列表。可选参数仍在 schema 中被描述。
- [OpenAI Function calling](https://developers.openai.com/api/docs/guides/function-calling#strict-mode) 说明 Responses 可能为未显式声明 strict 的 schema 启用严格模式，并把属性作为必填字段。显式关闭 strict 可以保留非严格调用。

## 如何做（技术实现）

由 `tools.py::_tool` 生成声明时，对有 `optional` 字段的工具显式附上 `strict: false`，继续发送现有的属性类型和必填列表。task-098 的 `create_cron` 由同一规则覆盖。其余九个工具如下。

- 秘书任务工具为 `delegate_task`、`update_task`、`list_tasks`、`get_task`、`stop_task_run`。
- 通用工具为 `read_file`、`run_shell`、`send_user_file`、`web_search`。角色仍按现有白名单取得各自的工具。

## 要创建或修改的文件

- `src/palbot/tools.py`
- `tests/test_crons.py` 的 Responses HTTP 替身断言，以及必要的现有工具回归断言
- 本卡执行记录与 `STATE.md`

## 验收标准

- 通过 HTTP 替身检查 SDK 发出的秘书请求，十个有可选字段的工具都包含 JSON 布尔值 `strict: false`。固定参数工具的原声明保持一致。
- 检查 Worker 和子助手实际使用的共享工具声明和各自白名单。
- 跑现有回归，确认省略字段保留现有默认值及业务检查。覆盖一次性提醒省略 `cron`、已有目录派工省略初始化字段、只改任务标题以及普通 Shell 参数。
- 使用已有环境与隔离临时数据；跑相关定向 pytest、ruff、任务一致性和 diff 检查。真实模型及中转的表现另按实际证据记录。

## 不要做的事

不调整固定参数工具的 strict 策略，不添加空串兼容，不改工具权限、后端校验或业务行为。不操作真实模型、实例和用户数据。不暂存、不提交、不推送。

## 备注

- 建卡 HEAD 为 `0feff33716b9df7bfc18df6c14c83e8c0a0614db`。task-098 的单工具试验在工作区，实施时先检查当时的实际状态并保护全部既有改动。
- 本卡为待审核方案。确认范围后再实施。

### 2026-11-26 实施记录

- 用户确认将规则扩展到名单中的九个工具。开工 HEAD `0feff33716b9df7bfc18df6c14c83e8c0a0614db`，承接工作区内已通过用户实测的 `create_cron` 单工具试验。

- 公共 `_tool` 只在有可选字段时附加 `strict: false`。`create_cron` 的独立声明并入同一规则。六组工具注册表与开工快照逐项比较，确认仅九个声明增加该字段，`create_cron` 的最终声明与试验版一致，必填列表、字段说明和固定参数工具保持原有合同。
- HTTP 替身读真实 SDK 序列化请求，分别核对秘书的十个显式 opt-out、Worker/子助手的三个共享声明以及角色名单。既有回归覆盖提醒省略 `cron`、拒绝空串、使用已有目录派工、只修改标题、Shell 默认行为、文件发送和网页搜索。
- `sh scripts/test_background_workflow.sh tests/test_crons.py tests/test_task_tool_guidance.py tests/test_v1_store.py tests/test_v1_runtime.py tests/test_tools.py tests/test_user_file.py tests/test_web_search.py tests/test_worker_tools.py tests/test_subagents.py tests/test_v1_worker.py tests/test_task_scheduler.py tests/test_v1_jobs.py`，239 通过、0 失败、0 跳过。ruff、任务一致性和 diff 检查通过。
- 测试见证的 264 个 PID 和 79 个进程组均无残留。新增九个工具的真实 OpenLux 行为待实测，真实实例与数据未操作。
