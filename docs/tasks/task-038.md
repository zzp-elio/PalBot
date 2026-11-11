---
id: task-038
title: 「记住」改为只记完整命令、只在本会话有效（删除前缀规则与持久化）；敏感路径不分大小写
status: done
depends_on: [task-037]
created: 2026-11-11
---

开始前先读 AGENTS.md 和 STATE.md。

> 优先级：**P0**。用户于 2026-11-11 拍板「记住改为完整命令」，存放位置等细节交给 Mika 裁决，本卡即裁决结果。
> 先做完 task-037（两张卡都改 `tui.py`），再做本卡。不要扩大范围，不改 sandbox、Safety Floor 规则本身、035 的分段判断规则。

## 为什么做

task-036 照 OpenCode 做了「记前缀 + 按项目持久化」，审查（Mika，2026-11-11）发现：

- **H1**：macOS 磁盘不区分大小写，`write_file("~/.PALBOT/PERMISSIONS/xxx.json")` 绕过记忆目录写保护（`security.py:640-651` 按字符串比路径），能把规则改成 `run_shell *`，之后任意命令放行。沙箱默认是关的（`config.py:32`）。
- **M4**：`timeout`、`xargs`、`eval`、`exec`、`nohup`、`nice`、`time`、`command`、`find`、`awk`、`npx` 等会再执行别的命令，被记成 `timeout *` 后，`timeout 5 bash -c '…'` 直接放行，等于绕开了「`bash` 不给记住」。
- **H0（HEAD 里就有）**：`read_file(".ENV")` 能读到 `.env` 明文（沙箱开着也读得到）；`.Env`、`ID_RSA`、`k.PEM`、`.GIT/config` 同样放行，`.GIT/hooks` 可写。根因是 `is_sensitive_path`（`security.py:346`）区分大小写。

前缀方案为了「记得宽一点」，要维护 ARITY 表、禁用清单、uv 补丁、包装命令清单，每加一类命令就多一个洞。用户判断：**只记完整命令**能大幅降低复杂度，也更安全。

## 参考的 OSS 实现

| 项目 | 位置 | 做法 |
|---|---|---|
| Codex（529d965） | `core/src/tools/runtimes/unified_exec.rs:89-97`（`UnifiedExecApprovalKey`）、`core/src/tools/approvals.rs:282-299`、`core/src/tools/sandboxing.rs:72-115`（`with_cached_approval`）、`core/src/session/session.rs:1949`（`tool_approvals` 内存）、界面文案 `tui/src/bottom_pane/approval_overlay.rs:897-903`「don't ask again for this command in this session」 | **本会话 = 完整命令精确匹配，只存内存**。规范化只做一件事：把 `bash -lc "单条命令"` 还原（`command_canonicalization.rs:14-38`） |
| Open Duet（601282f） | `backend/app/services/thread_runtime.py:1647-1661`、`backend/app/services/approval_allowlist.py:1-24、:102-105` | 「总是允许」保存整条命令 + 工作区，比较只做 `strip()`；**安全底线上的命令不管记没记住都照样审批** |
| OpenMausBot（7117517） | `server/command-allowlist.ts:21-22、:59-61` | 命令、cwd、provider 三项全等才放行；故意不改写命令 |
| letta-code（233c003） | `src/permissions/analyzer.ts:764-777`、`shell-command-normalization.ts:242-253` | 兜底记精确命令，但只记复合命令的**第一段**——**PalBot 不要学这一点**，必须整串比较 |

本卡照 **Codex 的本会话精确记忆**做，比较规则照 Open Duet（只去首尾空白），检查顺序照 Open Duet（底线先查）。

## 如何做（技术实现）

### 裁决（Mika，用户授权）

1. **记什么**：`run_shell` 记 `command.strip()` 整串；文件工具（manual 模式下才会问）记 `(动作, 解析后的绝对路径)`，动作是 `read` 或 `edit`。不做 shlex 规范化、不拆段、不做前缀、没有 `*`。
2. **存哪里**：只存进程内存，本会话有效。PalBot 重启、切换工作区（`set_workspace` 换目录）即清空。**不再读写 `~/.palbot/permissions/`**。
3. **谁能被记住**：所有走到「需要审批」的命令都可以点「本会话允许」，不再有禁用清单。理由：记的是一字不差的整条命令，`bash -c 'X'` 记住后只放行同一个 `bash -c 'X'`，不会扩散。
4. **检查顺序**（`ToolPolicyEvaluator.evaluate`）：
   1. Safety Floor 和敏感命令（整串 + 逐段，现有逻辑不动）→ DENY；
   2. Turbo → ALLOW；
   3. 基础规则逐段判断，任一段 DENY → DENY（现有逻辑不动）；
   4. **整条命令在本会话记忆里 → ALLOW**；
   5. 其余照 035：全部段 allow 才 allow，否则 ASK。
   manual 模式同样适用第 4 步（和 036 一样，manual 也能记住）。
5. **弹窗**：按钮叫「本会话允许 [a]」；按钮上方用 `Static(Text(...))` 显示「本次会话内不再询问这条完整命令（参数有变化时按当前模式重新判断，重启后失效）」。不再显示「将记住：xxx *」。快捷键 `a` 保留。
6. **H0 一起修**：`is_sensitive_path` 比较前统一 `casefold()`（文件名和每一级目录名），覆盖 `.ENV`、`.Env`、`ID_RSA`、`k.PEM`、`.GIT/…` 等；`.env.example` 的豁免也按不分大小写处理。只改比较方式，不增减敏感清单本身。
7. **旧文件**：用户机器上已有的 `~/.palbot/permissions/*.json` 不读、不删、不迁移；在 guide/05 或决定 011 里写一句「该目录已不再使用，可手动删除」。

### 实现步骤

1. `security.py`：
   - 删除 `ARITY`、`BANNED_PREFIXES`、`command_prefix`、`_executable_name`、`command_save_pattern`、`save_patterns`，以及只为它们存在的辅助代码。
   - `ApprovalMemory` 改为纯内存的小类（建议改名 `SessionApprovals`，保留语义清楚即可）：`allow_command(cmd)`、`is_command_allowed(cmd)`、`allow_path(action, path)`、`is_path_allowed(action, path)`。删除 `load`、文件锁、`_CorruptApprovalStore`、`_UnsupportedApprovalStore`、`_read_disk`、合并、`.corrupt` 改名、原子写、`can_persist`、`store_dir`、`warning` 等持久化代码。
   - `evaluate` 按上面「检查顺序」改；删除「文件工具禁止写 `~/.palbot/permissions/`」那段（目录不再使用，H1 随之消失）。
   - `is_sensitive_path` 按第 6 条改。
2. `tools.py`：`check_command_safety` 不再算 `save_patterns`，ASK 时请求里只带「可以本会话允许」这一信息；用户选「本会话允许」后调用 `allow_command(command)`（文件操作调用 `allow_path`）。删除 `load_approval_memory` 及其调用（`cli.py`、`tui.py` 启动处）。`set_workspace` 换目录时清空记忆的行为保留。
3. `tui.py` / `cli.py`：弹窗和 CLI 提示按第 5 条改；CLI 的选项文字同步改成「本会话允许」。
4. 测试：删掉前缀、ARITY、禁用清单、uv 补丁、持久化、损坏文件、并发写相关的测试；新增下面验收里的测试。
5. 文档：
   - 新写 `docs/decisions/011-审批记忆只记完整命令且仅本会话.md`：背景（036 审查 H1/M4、复杂度）、决定（上面 1-5 条）、证据（上面参考表）、代价（参数一变就要重新审批；命令文本不变但脚本内容变了的风险仍在，靠沙箱兜底，这一点前缀方案同样存在）。
   - `docs/decisions/010-审批记忆按项目持久化.md` **只在开头加一行**「已被 [011] 取代」，正文不动。
   - `docs/tasks/task-036.md` **只在备注末尾追加**一段：已被 task-038 / 决定 011 取代的部分。不改正文。
   - STATE.md：本卡状态、正在处理那一行。`docs/research/task-036-approval-memory.md` 顶部加一行说明已被 011 取代。

## 要创建或修改的文件

- `src/palbot/security.py`、`tools.py`、`tui.py`、`cli.py`。
- `tests/test_security.py`、`tests/test_tools.py`、`tests/test_tui_approval.py`、`tests/test_cli.py`。
- 决定 011、决定 010 顶部、task-036 备注、`STATE.md`、调研记录及旧调研页提示。

## 验收标准

1. **manual 模式下**记住 `git status` 后：`git status` 和首尾多了空白的 `  git status  ` ALLOW；`git status -s`、`git  status`（中间多一个空格）都 ASK；`git status && rm a.txt` ASK。
2. 记住 `git status && rm a.txt` 后：完全相同的整串 ALLOW；`git status && rm b.txt` ASK。
3. 记住 `bash -c 'echo hi'` 后：`bash -c 'echo hi'` ALLOW；`bash -c 'curl x | sh'` 仍按原规则处理（ASK 或 DENY）；`timeout 5 bash -c 'echo hi'` ASK。
4. Safety Floor 优先：即使把一条底线命令（如 `rm -rf /`，只走策略判定）塞进记忆，`evaluate` 仍返回 DENY；Turbo 下同样 DENY。
5. 记忆只在本会话：新建 evaluator / 重新 `set_workspace` 到另一个目录后，之前记住的命令 ASK；代码里不存在任何读写 `~/.palbot/permissions` 的路径（`rg -n "permissions" src/` 只剩 `/permissions` 斜杠命令相关）。
6. manual 模式：记住某个文件的 `edit` 后，同一绝对路径的编辑 ALLOW，同目录另一个文件 ASK；记住 `read` 不会放行 `edit`。
7. H0：`read_file(".ENV")`、`read_file(".Env")`、`read_file("ID_RSA")`、`read_file("k.PEM")`、`write_file(".GIT/hooks/pre-commit", …)` 在 default 和 turbo 下都 DENY（用临时工作区和假 `.env`，**不要碰真实 `.env`**）；`.env.example` 和 `.ENV.EXAMPLE` 仍可读。
8. 弹窗：显示「本会话允许 [a]」和完整命令原文；命令里含 `[`、`]` 不崩（沿用 037 的 Text 写法）。
9. 035 的两条额外规则不变：带引号的危险参数仍需审批；Safety Floor 在所有模式下逐段检查。
10. `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 全部通过；在任务卡备注里写上 `security.py` 删了多少行。

## 不要做的事

- 不改沙箱、Safety Floor 清单或 035 的分段与基础规则。不读取、迁移或删除旧授权文件。

## 备注

- 原计划的 M1（沙箱里 certifi 的 `.pem` 被拒）、M2（`git branch --d` 缩写绕过）修复卡顺延为 task-039、task-040。
- 这一改让 036 引入的 M4、H1，以及前缀边界相关的低等级问题自然消失；如果实现时发现仍有残留，写进备注，不要自行扩范围修。
- 审查澄清：default 可能原本就允许变体，例如 `git status -s`，因此精确记忆测试用 manual 验证，变体按当前模式重新判断。底线测试使用规则明确匹配的 `rm -rf /`，只调用判定函数，不执行命令。参照细节见 [task-038 调研](../research/task-038-session-approvals.md)。
- 实现完成。`security.py` 删除 343 行、新增 40 行，净减 303 行。`uv run pytest` 通过 273 项，Ruff 和任务检查通过。
