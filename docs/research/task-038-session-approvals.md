# task-038 本会话精确审批

- Codex `529d965d80a3` 的 `codex-rs/core/src/tools/runtimes/unified_exec.rs:89-97` 定义包含命令参数数组、工作目录和权限等字段的键。 `codex-rs/core/src/tools/approvals.rs:282-299` 生成该键，`codex-rs/core/src/tools/sandboxing.rs:72-115` 仅把 `ApprovedForSession` 放入内存，`codex-rs/core/src/session/session.rs:1949` 初始化该内存。PalBot 采用同样的会话期限，使用完整 Shell 字符串与切换工作区时清空的现有生命周期。
- Open Duet `601282f77d9d` 的 `backend/app/services/approval_allowlist.py:102-105` 在 `EXACT` 分支返回 `command == rule_command.strip()`，对待判命令也先调用 `strip()`。PalBot 采用此比较方法。Open Duet 还保留持久化和另行添加前缀规则的能力，见 [task-036 调研](task-036-approval-memory.md)。
- OpenMausBot `7117517bcfb6` 的 `server/command-allowlist.ts:59-61` 对命令、cwd、provider 三个字段逐一用 `===` 比较。Letta Code `233c0034492b` 的 `src/permissions/analyzer.ts:764-777` 兜底返回 `Bash(${analysisCommand})`。相关旧方案与其他项目的对照见 [task-036 调研](task-036-approval-memory.md)。

PalBot 的 default 基础表允许 `git status *`，因此用 manual 验证变体没有命中记忆。精确授权作用于完整字符串，带复合命令时任何一段变化都会导致记忆不命中。命令语义仍受执行时的文件、环境和工作目录影响。

完成时全量测试输出为 `273 passed`。TUI 测试用假模型执行两次相同的 `printf`，第一次按 `a`，第二次直接运行。变更参数后再次出现审批。文件路径测试使用临时目录和假内容。
