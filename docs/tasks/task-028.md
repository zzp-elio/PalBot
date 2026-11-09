---
id: task-028
title: 全面重构权限系统：全工具统一模式匹配、全局沙箱屏障与优雅解耦
status: done
depends_on: [task-015, task-026, task-027]
created: 2026-11-09
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

1. **`safe_path` 硬编码导致 Turbo 模式形同虚设（痛感现场）**：
   用户在 TUI 中切换为 `/turbo` 模式，期望像 Claude Code / OpenCode 一样自由访问 Mac 上的临时截图（如 `/var/folders/.../截屏.png`）或其它目录。然而 `tools.safe_path()` 内部硬编码调用 `validate_workspace_path()`，完全无视 `permission_mode`，任何工作区外的路径直接抛出 `PermissionError`，导致模型调用 `read_file` 彻底翻车。
2. **文件工具缺少人机交互审批通道（Asymmetry 缺陷）**：
   在 `default` 安全模式下，Shell 命令拥有完整的审批流（`ApprovalModal` 弹窗），但文件工具（`read_file`, `write_file`, `edit_file`）在遇到工作区外路径时没有任何审批机会，直接硬编码崩溃报错，用户无法授权读取外部文件。
3. **`split_commands` 暴力切分破坏引号内部命令结构**：
   使用简单的 `split(";")` 与 `replace("&&", ";")`，会将包含引号的复合命令（如 `bash -lc 'p="..."; if ...; then ...; fi'`）从引号内部腰斩，生成语法残缺的伪命令切片，导致合法的只读复合命令被误判并拦截。
4. **敏感后缀误杀常规文件**：
   `is_sensitive_path` 中硬编码拦截所有 `.jsonl` 后缀文件，导致用户在进行常规数据处理（如 NLP 数据集 `data.jsonl`）时被系统判定为“敏感凭证”而遭到拦截。
5. **TOOLS 描述硬编码“相对路径”误导模型**：
   `TOOLS` 中对 `path` 的参数描述仅写为“相对路径”，导致模型在收到用户的绝对路径时误以为不可使用文件工具，进而降级调用危险的 `run_shell` 命令。

## 参考的 OSS 实现

1. **`opencode` (`packages/core/src/permission.ts` & `tool-read.test.ts`)**：
   - **`external_directory` 独立动作策略**：将“跨越工作区边界访问外部路径”抽象为 `external_directory` 权限动作。
   - **模式分流机制**：
     - 在 `turbo`（全速）模式下，`external_directory` 自动评估为 `allow`；
     - 在 `default`（安全）模式下，`external_directory` 默认评估为 `ask`（弹出审批，允许本次或记住该目录）；
     - 无论何种模式，硬编码的敏感凭证（如 `.env`, `id_rsa`, `~/.ssh`）作为 Safety Floor 始终绝对 `deny`。
2. **`open-duet` 与 `pi`**：
   - 交互审批统一抽象：文件读取、文件写入与 Shell 命令均挂载到全局审批处理器上；
   - 目录记忆支持：用户同意某外部路径时，可记住该父级目录通配符（如 `/var/folders/*`），避免高频重复弹窗。

## 如何做（技术实现）

### 1. `src/palbot/security.py`：扩展路径安全判定与引号感知命令切分
- **修复 `split_commands(command: str) -> list[str]`**：
  引入带引号状态机的切分逻辑，只在单双引号外部识别 `;`、`&&`、`||`，保护包含分号的脚本命令（如 `python -c "a=1; b=2"` 或 `bash -c '...'`）不被切碎。
- **重构路径与敏感凭证检查机制**：
  - 精准化敏感文件过滤：移除对全局 `.jsonl` 的无差别拦截，改为只防护 `main.jsonl`（或会话持久化专属路径）；保留 `.env` 变体、私钥 `id_rsa*` 等高危模式。
  - 新增 `check_path_safety(path: Path | str, action: str = "read", mode: str = "default", workspace: Path | str | None = None, memory: ApprovalMemory | None = None) -> tuple[str, Path]`：
    - 返回 `(verdict, resolved_path)`，其中 `verdict` 为 `"allow" | "ask" | "deny"`；
    - 若命中敏感凭证（Safety Floor），任何模式下均绝对返回 `"deny"`；
    - 若路径位于当前工作区内部：
      - `action == "read"`：`default` 与 `turbo` 返回 `"allow"`，`manual` 返回 `"ask"`；
      - `action in ("write", "edit")`：`turbo` 与 `default` 返回 `"allow"`，`manual` 返回 `"ask"`；
    - 若路径位于当前工作区外部（`external_directory`）：
      - 检查 `memory.is_path_remembered(resolved_path)`，若已记住直接 `"allow"`；
      - 若 `mode == "turbo"`：直接返回 `"allow"`；
      - 若 `mode in ("default", "manual")`：返回 `"ask"`。
- **扩展 `ApprovalMemory`**：
  - 增加 `remember_path(pattern: str)` 与 `is_path_remembered(path: Path)`，支持会话内记忆已授权的外部目录。

### 2. `src/palbot/tools.py`：文件工具接入动态权限模式与审批流
- **重构 `safe_path(path: str, action: str = "read") -> Path`**：
  - 接收操作类型 `action`（"read" / "write" / "edit"）；
  - 调用 `check_path_safety(path, action=action, mode=get_permission_mode(), workspace=get_workspace(), memory=get_approval_memory())`；
  - 若为 `"deny"`：抛出 `ToolPermissionError("权限拒绝：禁止访问敏感凭证或受保护文件")`；
  - 若为 `"ask"`：
    - 调用审批处理器 `handler = get_approval_handler()`；
    - 若 `handler` 存在且返回 `True`，放行通过；若返回 `False`，抛出 `ToolPermissionError("权限拒绝：用户拒绝了该文件操作")`；
    - 若 `handler` 不存在（非交互环境），抛出 `ToolPermissionError("权限拦截：该文件操作需要用户审批，当前处于未授权状态")`；
  - 若为 `"allow"`：返回解析后的绝对 `Path`。
- **更新 `TOOLS` 元数据描述**：
  - 将 `read_file`、`write_file`、`edit_file` 中的参数描述从 `"相对路径"` 更新为 `"文件路径（支持工作区相对路径或系统绝对路径）"`，消除模型不敢传绝对路径的困扰。

### 3. `src/palbot/tui.py` 与 `src/palbot/cli.py`：通用审批弹窗与状态栏守护
- **扩展 `ApprovalModal` 与 `cli_approval_handler`**：
  - 支持显示多样化审批内容（不仅是终端命令，还包括 `[文件读取] /path/to/file`、`[文件写入] /path/to/file`）；
  - 当用户选择 `[a] 本会话记住` 时：若为外部文件路径，自动记住父级目录通配符（如 `/var/folders/6c/*` 或 `/Users/zzp/Desktop/*`）；若为终端命令，记录命令前缀通配符。
- **修复 TUI 状态栏在流式用量更新时丢失 `[<mode> · <sandbox>]` 的问题**：
  - 提取统一的 `_render_status_text(state_desc: str)`，无论刷新缓存用量还是轮次结束，始终保留当前激活的 `[turbo · 沙箱:关]` 等关键标识。

## 要创建或修改的文件

- 修改：`src/palbot/security.py`（引号状态机命令切分、`check_path_safety`、`ApprovalMemory` 外部目录记忆、去除 `.jsonl` 误杀）
- 修改：`src/palbot/tools.py`（`safe_path` 接入分级模式与审批回调、更新 `TOOLS` 描述）
- 修改：`src/palbot/tui.py`（通用审批弹窗文本支持、外部路径记忆、状态栏模式标识持久展示）
- 修改：`src/palbot/cli.py`（CLI 通用审批回调支持外部路径审批）
- 测试：`tests/test_security.py`（覆盖外部路径在 turbo/default/manual 下的判定、引号命令切分测试）
- 测试：`tests/test_tools.py`（覆盖文件工具在 turbo 下读写外部文件、在 default 下触发审批弹窗、敏感文件坚决拦截）
- 测试：`tests/test_tui_approval.py`（覆盖外部文件访问审批弹窗与目录记忆测试）

## 验收标准

1. **Turbo 模式外部文件畅通无阻**：
   - 切换到 `turbo` 模式后，`read_file`、`write_file` 访问 `/tmp/...` 或系统外部文件直接放行，不再抛出 `越界访问沙箱外部` 错误；
   - 坚守 Safety Floor：即便在 `turbo` 模式下，尝试读取 `.env`、`~/.ssh/id_rsa` 等凭证依然坚决 `deny` 拦截。
2. **Default 模式外部文件受控审批**：
   - 在 `default` 模式下，读取工作区内部文件自动放行无需审批；
   - 读取工作区外部文件（如 `/var/folders/.../截屏.png`）触发审批弹窗；用户点击 `[y]` 放行，点击 `[a]` 记住该目录，点击 `[n]` 拦截。
3. **复合命令带引号正常解析**：
   - `split_commands("bash -lc 'echo a; echo b'")` 不会在单引号内部拆分，完整保留为一条子命令；
   - 不再因脚本代码中的分号而导致命令被碎尸误判。
4. **常规 `.jsonl` 文件不再误报**：
   - 读取或写入工作区内的 `dataset.jsonl` 正常放行，不再被判定为敏感凭证。
5. **TUI 界面状态栏标识稳定展示**：
   - 对话结束后或用量更新后，状态栏上的 `[turbo · 沙箱:关]` 或 `[default · 沙箱:关]` 始终可见。
6. **自动化回归测试全部通过**：
   - `uv run pytest` 全绿通过；
   - `uv run ruff check .` 无警告与报错；
   - `uv run python scripts/check_tasks.py` 严格通过。

## 不要做的事

- 不要引入复杂的操作系统级 ACL 或第三方 RBAC 库，保持纯 Python 标准库最直白实现（三次法则）；
- 不要为了支持外部路径而放宽 Safety Floor 对敏感私钥和凭证的绝对拦截；
- 不要破坏现有的 `is_seatbelt_available` 或其他既有接口签名。

## 备注

- 外部路径在 `ApprovalMemory` 中记忆时，默认以父级目录加通配符形式存储（例如 `/var/folders/6c/*`），极佳地平衡安全性与交互疲劳感。
