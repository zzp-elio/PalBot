---
id: task-049
title: 删除 /permissions 别名和多余的 workspace_dir 参数
status: done
depends_on: [task-045]
created: 2026-11-12
---

开始前先读 AGENTS.md 和 STATE.md。

> 来源：[task-042](task-042.md) 第 3 条和第 8 条里的清理项。用户 2026-11-12 决定：不做「查看和撤销本会话记住的命令」；删掉 `/permissions` 和 `/permission` 别名，只留 `/mode`。`workspace_dir` 是无调用方的兼容残留，一并删掉。
> 不新建决定。改动很小，不碰审批逻辑。

## 为什么做

TUI 和 CLI 里 `/permissions`、`/permission` 只是 `/mode` 的别名，显示当前审批模式和沙箱开关，并不是「已记住的命令」清单。名字容易让人以为能管理记忆，没有别的用处。另外，`ToolPolicyEvaluator.__init__` 的 `workspace_dir` 参数在 src 和 tests 里都没有调用方，是 038 之后留下的别名。

## 参考的 OSS 实现

无需新查。这是删除本项目里多余的别名和未使用参数，不引入新行为。

## 如何做（技术实现）

1. 在 `tui.py` 和 `cli.py` 去掉对 `/permissions`、`/permission` 的特殊处理，只保留 `/mode`（以及已有的 `/mode <manual|default|turbo>`、`/turbo`、`/default`、`/manual`）。状态栏或帮助文案里如果提到这两个别名，一并改成只提 `/mode`。
2. 删除 `ToolPolicyEvaluator.__init__` 的 `workspace_dir` 参数及「workspace 为空时回退到 workspace_dir」的分支，只保留 `workspace`。先 `rg workspace_dir` 确认 src、tests、文档中没有调用方再删。
3. 面向用户的现行文档（如 guide/05、README）若把 `/permissions` 写成 `/mode` 的别名，改成只写 `/mode`。**不要改写**已完成任务卡和旧决定的正文（决定 010 里「暂不提供 `/permissions` 管理界面」是历史记录，只在必要时加一句指向现状即可，不要改旧文）。

删掉之后，用户如果再输入 `/permissions`，按现有「未识别的斜杠命令」同样处理即可（交给模型或已有提示），不必专门做迁移提示。

## 要创建或修改的文件

- `src/palbot/tui.py`、`src/palbot/cli.py`、`src/palbot/security.py`
- 相关测试（`tests/test_tui.py`、`tests/test_security.py`，以及若 CLI 有覆盖别名的测试）
- 现行用户文档中提到该别名的位置（实施时用 `rg` 列出并改）
- `STATE.md`（本卡状态）

## 验收标准

1. TUI / CLI 输入 `/permissions` 或 `/permission` 不再显示权限模式状态卡片（不再走 `/mode` 分支）。`/mode` 本身行为不变。
2. 源码和测试中不再出现把这两个词当作斜杠命令处理的分支；`rg "/permissions"|/permission` 在 `src/` 里应没有命令处理代码（文档和历史决定除外）。
3. `ToolPolicyEvaluator` 不再接受 `workspace_dir`；只传 `workspace` 的现有测试仍通过。
4. `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 通过；`git diff --check` 无问题。

## 不要做的事

- 不要做查看或撤销「记住」命令的界面（用户明确不做）。
- 不要新增 `/approvals` 或其他管理命令。
- 不要改审批记忆、安全底线、沙箱。
- 不要改写旧决定和已完成任务卡的正文。

## 备注

- 讨论结论：查看和撤销本会话记住的命令，维持现状，退出重开即清空；别名删除，以免名称误导。
- 开工复核：产品调用已使用 `workspace`，`tests/test_security.py` 仍有三处旧参数调用，同步迁移。`tests/test_cli.py` 补 CLI 命令分发回归验证。
- 验收 1–2：TUI 和 CLI 测试确认 `/mode` 继续显示状态，两个旧别名走普通用户输入。检索源码和现行指南无旧命令分支或用法，旧权限目录说明保留。
- 验收 3：签名只剩 `mode`、`workspace`、`memory`，文件路径判定的现有测试通过。
- 验收 4：pytest 408 项通过，Ruff、check_tasks 和 git diff --check 通过。
