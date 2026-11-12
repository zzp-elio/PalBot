---
id: task-047
title: default 下改启动脚本和会话文件先审批
status: done
depends_on: [task-045]
created: 2026-11-12
---

开始前先读 AGENTS.md 和 STATE.md。

> 来源：[task-042](task-042.md) 第 8 条。用户 2026-11-12 决定：Turbo 不变；default 只收紧写和改，不收紧读。决定见 [017](../decisions/017-default下写私有路径需审批.md)。
> 本卡与 [task-048](task-048.md) 都会改 `security.py`，不要并行做，先做完一张再做另一张。

## 为什么做

沙箱关闭（当前默认）时，default 模式下写文件、改文件对非敏感路径直接放行，而且不限于当前项目。敏感路径主要是 `.env` 和密钥，`~/.zshrc`（终端启动就会执行）和 `~/.palbot/main.jsonl`（聊天记录）都不在其中。模型若改这两处，不会先问用户。打开沙箱后，文件工具本来就不能写出工作区，所以本卡管的是沙箱关闭时的 default。

## 参考的 OSS 实现

- **sandbox-runtime**（`/Users/zzp/zzp/oss-ref/sandbox-runtime/src/sandbox/sandbox-utils.ts` 第 21–31 行）用 `DANGEROUS_FILES` 列出 `.zshrc`、`.zprofile`、`.bashrc`、`.bash_profile`、`.profile` 等。PalBot 只借用「启动脚本要额外保护」，**不要**整表搬入（不纳入 `.gitconfig`、`.gitmodules`、`.ripgreprc`、`.mcp.json` 等未讨论的项）。
- PalBot 已有 `is_sensitive_path`（决定 011：文件名不分大小写）和 `evaluate` 里文件工具先拒绝敏感路径、再按模式放行的顺序。本卡在「非敏感、default、写/改」这一支上增加询问，不改变敏感路径的拒绝，也不改变 Turbo。

## 如何做（技术实现）

1. 在 `security.py` 增加私有路径判断（名称建议贴合现有风格）。解析为绝对路径后：
   - 文件名（不分大小写）属于：`.zshrc`、`.zprofile`、`.zshenv`、`.zlogin`、`.bashrc`、`.bash_profile`、`.bash_login`、`.profile`；或
   - 路径落在解析后的 `~/.palbot/` 目录下（含会话文件、`config.toml`、日志等）。
2. 在 `ToolPolicyEvaluator.evaluate` 的文件工具分支：敏感路径仍然先拒绝（所有模式不变）。之后，若是 `write_file` / `edit_file`、模式为 default、命中上款路径，则返回 ASK（若本会话已记住该路径的编辑，走已有记忆，与其他 ASK 相同）。`read_file` 不增加这一层。Turbo 不走这一层。manual 本来就会问，不必特判。
3. 更新 [guide/05](../guide/05-security-and-permissions.md) 里「沙箱关闭时 default 可改工作区外非敏感文件」的表述，写明启动脚本和 `~/.palbot` 的写/改在 default 下要先问；读和 Turbo 不变。在旧决定 003、009 开头已有「被 017 局部取代」的说明，不要改旧决定正文。

## 要创建或修改的文件

- `src/palbot/security.py`
- `tests/test_security.py`
- `docs/guide/05-security-and-permissions.md`
- `STATE.md`（本卡状态）
- 决定 017 已写好，不改其政策正文。

## 验收标准

只调用判定函数，不实际写磁盘、不执行命令。

1. default、沙箱逻辑不介入（只测 `evaluate`）：`write_file` / `edit_file` 针对 `~/.zshrc`、`~/.bashrc`、`~/.profile`、`~/.ZSHRC`（大小写）、`~/.palbot/main.jsonl`、`~/.palbot/config.toml` 均为 ASK；对应路径的 `read_file` 仍为 ALLOW（若该路径不是已有敏感路径）。
2. 同一组路径在 Turbo 下，写/改仍为 ALLOW（不是已有敏感路径的前提下）。`.env`、私钥等敏感路径在 default 和 Turbo 下写/改仍为 DENY。
3. default 下写工作区内外的普通文件（如项目里的 `README.md`、家目录里的 `notes.txt`）仍为 ALLOW。
4. default 下若本会话已记住对该绝对路径的编辑，写/改变为 ALLOW（与现有记忆行为一致）；底线和敏感拒绝仍优先。
5. `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 通过；`git diff --check` 无问题。

## 不要做的事

- 不要改 Turbo，不要收紧读。
- 不要把 sandbox-runtime 的整份 `DANGEROUS_FILES` / `DANGEROUS_DIRECTORIES` 搬过来。
- 不要给 Shell 命令再加一套路径规则：default 下会改文件的终端命令本来就会问。
- 不要改 Seatbelt 规则，不要打开默认沙箱。
- 不要在本卡删除 `workspace_dir` 别名（那是 [task-049](task-049.md)）。

## 备注

- 讨论结论：default 做安全一点；只收紧修改；Turbo 代表完全放手，现有兜底已够。
- `~/.palbot/permissions/` 已停用（决定 011），但仍在 `~/.palbot/` 下，写它在 default 里也会先问，这是目录级规则的自然结果，不必再特判。
- 复核卡片引用：sandbox-runtime `f7a0f19` 的 `src/sandbox/sandbox-utils.ts:21–31` 用 `DANGEROUS_FILES` 列出启动脚本。此处仅采用决定 017 指定的范围。
- 验收 1–4：只用判定函数核对启动脚本的大小写、私有目录、读操作、Turbo、普通路径及会话精确授权。已授权的敏感路径仍拒绝。
- 验收 5：pytest 388 项通过，Ruff、check_tasks、全局及本卡文件的 git diff --check 通过。
