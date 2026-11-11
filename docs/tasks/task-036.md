---
id: task-036
title: 「记住」按 OpenCode 重做：按项目持久化、逐段查记忆、弹窗显示将记住的规则
status: done
depends_on: [task-035]
created: 2026-11-11
---

开始前先读 AGENTS.md 和 STATE.md。

> 用户 2026-11-10 拍板「记住」照抄 OpenCode、按项目持久化（取代草稿里「本会话有效、不落盘」）；2026-11-11 把其余细节交给 Mika 决定，本卡记录的就是最终决定。行号基于 2026-11-11 中午的工作区（含 task-034/035 未提交改动）；实现时以函数名为准，行号可能已变。OSS 版本：OpenCode `893e8dc`（2026-11-05），Codex `529d965`（2026-11-05），letta-code `233c003`。

> 用户于 2026-11-11 授权先审查、合理后执行。审查后保留项目持久化和用户明确选择的宽规则语义，并补齐下列实现边界：保存时使用文件锁避免并发丢规则；前缀比较保留参数边界，解释器选项及可执行文件绝对路径不能绕过禁用前缀；工作区包含记忆文件时禁用长期记住并提示；文件工具的全范围授权和星号含义必须在弹窗中说清楚。证据见 [task-036 调研](../research/task-036-approval-memory.md)。

> 优先级：P3。Turbo 下不弹窗，「记住」只在 default 和 manual 下有用。

## 为什么做

1. **按了「记住」基本没用。**
   - manual 模式：`ToolPolicyEvaluator.evaluate()`（`src/palbot/security.py:399-401`）在查记忆**之前**就 `return ASK`。记住 `git status *` 之后，manual 下 `git status` 仍然弹窗。
   - 文件：`ApprovalMemory.remember_directory()`（`security.py:312-316`）写进 `extra_allowed_roots`，但 `is_directory_remembered()`（`:318-323`）没有任何调用方。记住 `/tmp` 后读 `/tmp/a.txt` 仍然 ASK。
2. **记住的前缀可能过宽。** `extract_command_prefix`（`security.py:112-121`）对不在 `SUBCOMMAND_TOOLS` 里的命令只取第一个词：批准一次 `python3 -c "…"` 会记成 `python3 *`，以后任意 Python 代码自动执行；`bash -c …` 记成 `bash *`。前缀由界面计算（`tui.py:650-661`、`cli.py:66-77`），界面和安全逻辑耦合。
3. **弹窗不告诉用户会记住什么。** `ApprovalModal`（`tui.py:509-559`）只写「记住此类 [a]」「记住目录 [a]」；文件弹窗还写着「访问以下外部文件」，与「mode 不管工作区内外」不符。
4. **记忆在拆段之前查（task-035 记录的漏洞）。** `security.py:405-408` 整条命令先查记忆：记住 `git status *` 后，`git status && rm a.txt` 被整条放行（`*` 能匹配 `&& rm a.txt`）。
5. **重启就丢。** 记忆只在内存里，与用户「照 OpenCode 按项目持久化」的决定不符。
6. **无人使用的兼容壳。** `remember()` / `is_remembered()`（`security.py:294-303`）、`CommandClassifier`（`:434-454`）、`validate_workspace_path`（`:457` 起）、`tools.py:93-94` 的 `get_command_classifier()`。

## 参考的 OSS 实现

| 照抄的点 | 出处（`/Users/zzp/zzp/oss-ref/` 下） | 要点 |
|---|---|---|
| 工具给出 `save`，用户只选 once / always / reject | `opencode/packages/core/src/tool/plugin/shell.ts:118-129`（`save: parsed.commands.map((command) => command.save)`） | shell 每段一条 save |
| 前缀算法 | `opencode/packages/core/src/shell/parse.ts:21-159` `ARITY`；`:160` `PREFIX_LENGTH`；`:225-226` ``conventional = `${selected.join(" ")} *` ``；`:603-609` `prefix()` | 取前 `PREFIX_LENGTH`(=3) 个词，从最长往短查 ARITY，命中取 arity 个词，都没命中取 1 个 |
| 不提供「总是」的前缀 | `codex/codex-rs/core/src/exec_policy.rs:59-148` `BANNED_PREFIX_SUGGESTIONS`；`:1040-1047` 判断 | 前缀词表**恰好等于**某项才禁止 |
| 记住的规则 = allow，追加在规则表末尾；deny 先查 | `opencode/packages/core/src/permission.ts:159-167` `savedRules`（`effect: "allow"`）；`:176-178` `denied()`；`:184-189` `evaluateInput`（先 `denied` 再 `[...rules, ...savedRules]`，任一 resource 为 ask 则 ask） | 记忆盖不过 deny，能盖过 ask |
| 选 always 时写入存储 | `opencode/packages/core/src/permission.ts:340-345`（`saved.add({ projectID: location.project.id, action, resources: save })`） | 立即落库 |
| 存储层 | `opencode/packages/core/src/permission/saved.ts:59-84`（`list` 按 project_id 过滤；`add` 每个 resource 一行、`onConflictDoNothing`）；`:86-113` `update` / `remove`；`opencode/packages/core/src/permission/sql.ts:7-20`（表 `permission`：`id`、`project_id`、`action`、`resource`、时间戳；`(project_id, action, resource)` 唯一索引；项目删除级联删除） | 一条记录 = (项目, 动作, 模式) |
| 数据库位置 | `opencode/packages/core/src/database/database.ts:69-80`（相对路径放到全局 data 目录，`restrictToOwner` 设 0600，`:87-101`）；`opencode/packages/util/src/global-roots.ts:5,13`（`$XDG_DATA_HOME` 或 `~/.local/share/opencode`）；`opencode/packages/cli/src/database-path.ts:4` | 存在用户目录，不在项目里 |
| 项目 ID | `opencode/packages/core/src/project.ts:309-315`（`.git/opencode` 缓存）、`:316-323`（git remote 哈希）、`:348-351`（根提交）、`:453-458`（非 git：`Hash.fast("directory:" + 目录)`） | 按项目区分 |
| 撤销 | `opencode/packages/protocol/src/groups/permission.ts:44-81`（`permission.saved.list/update/remove` HTTP 接口） | 有接口和 UI，PalBot 本卡不做 UI |
| 弹窗文案 | `opencode/packages/tui/src/util/permission.ts:154-160` `permissionAlwaysLines`；`opencode/packages/tui/src/routes/session/permission.tsx:224-245` | `save == ["*"]` 时写「以后总是允许 <动作>」；否则逐行列出模式 |
| 文件工具「总是」记 `*` | `opencode/packages/core/src/file-write.ts:74-79`（`action: "edit", save: ["*"]`）；`opencode/packages/core/src/file-access.ts:150-153`（`action: "read", save: ["*"]`） | 写和改共用 `edit` |

**OpenCode 的文档与代码不一致**：`opencode/packages/web/src/content/docs/permissions.mdx:200` 写 always 只对「当前会话」有效，代码却按项目落库。PalBot 照代码。

OpenCode 每次判断都从数据库重新 `list`（`permission.ts:160`），没有内存缓存。PalBot 没有数据库，改为启动时加载一次、写入时同时更新内存和文件（见下）。

## 讲解

**「记住」安全吗？** 取决于记住的是什么：
- `git status *`：安全，只读；
- `uv run pytest *`：可以接受，只能跑 pytest；
- `python3 *`、`bash *`、`uv run python *`：等于交出整台电脑，所以**不给记住按钮**。

**判断顺序（PalBot 照搬 OpenCode）：**

```
整条命令 / 每段 → Safety Floor、敏感凭证（DENY，记忆盖不过）
              → Turbo：ALLOW
              → 拆段（035 的 split_shell_segments + shlex）；拆不开 → ASK
              → 每段（原文和去引号文本）用「模式基础规则 + 已记住的 allow 规则（追加在末尾）」做最后命中
              → 全部 ALLOW 才 ALLOW，否则 ASK
ASK → 弹窗：允许本次 / 总是允许（列出将记住的模式；save 为 None 时没有这个按钮）/ 拒绝
总是允许 → 立即写入 ~/.palbot/permissions/<项目>.json 并更新内存 → 执行
```

模式基础规则：manual 为 `[("*", ASK)]`；default 为 task-035 的 `DEFAULT_SHELL_RULES`（文件工具 default 下本来就 ALLOW）。

**例子：**

| 被审批的命令 | 每段的 save | 「总是允许」 |
|---|---|---|
| `git checkout -b feat` | `git checkout *` | 有 |
| `git stash pop` | `git stash pop *`（`git stash` 是 3） | 有 |
| `npm run build` | `npm run build *` | 有（禁的是恰好 `npm run`） |
| `uv run pytest -x` | `uv run pytest *`（PalBot 补的 arity） | 有 |
| `uv run python -c x` | 前缀 `uv run python`，在 PalBot 补的禁用清单里 | **无** |
| `python3 a.py` | 前缀 `python3`（不在 ARITY，取 1 个词），Codex 禁 | **无** |
| `python a.py` | `python a.py *`（OpenCode `python: 2`） | 有，只覆盖跑 `a.py` |
| `rm build.log` / `sudo ls` / `env A=1 ls` | 前缀 `rm` / `sudo` / `env`，Codex 禁 | **无** |
| `pytest && git push origin main` | `pytest *`、`git push *` | 有，列两行 |
| 某段被禁，如 `pytest && rm a` | 其中一段为 None | **无**（整条都不给） |
| `echo x > a.txt` | 035 判定拆不开 | **无** |
| manual 下 `write_file a.py` | `*`（动作 `edit`） | 有，文案「以后总是允许在本项目编辑文件」 |

## 如何做（技术实现）

### 1. `src/palbot/security.py`：前缀与禁用清单

- `ARITY: dict[str, int]`：**从 OpenCode `parse.ts:21-159` 整表原样搬运**，再加 PalBot 自补（注释标明「PalBot 补」）：`"uv": 2`、`"uv run": 3`、`"uvx": 2`（与 OpenCode 的 `npx: 2` 同类）。不补 `python3`。
- `PREFIX_LENGTH = max(ARITY.values())`（=3）。
- `BANNED_PREFIXES: frozenset[tuple[str, ...]]`：**从 Codex `exec_policy.rs:59-148` 搬运，去掉 Windows 项**（`cmd`、`cmd.exe`、`powershell*`、`pwsh*`、`py`、`py -3`、`pyw`、`pythonw`）。再加 PalBot 自补：`("uv", "run")`、`("uv", "run", "python")`、`("uv", "run", "python3")`、`("uv", "run", "bash")`、`("uv", "run", "sh")`、`("uv", "run", "node")`。`("uv","run")` 与 Codex 禁 `npm run` / `pnpm run` / `yarn run` / `bun run` 同理（光 `uv run` 会记成 `uv run *`）。
- `command_prefix(tokens) -> list[str]`：照抄 `prefix()`。
- `command_save_pattern(segment: str) -> str | None`：
  1. `shlex.split(segment)`，失败或空 → `None`；
  2. 第一个词是变量赋值（`NAME=...`）→ `None`（PalBot 保守补丁，否则会记成 `A=1 *`）；
  3. `prefix = command_prefix(tokens[:PREFIX_LENGTH])`；
  4. `tuple(prefix) in BANNED_PREFIXES` → `None`；
  5. PalBot 补：`prefix[:2] == ["uv","run"]` 且第 3 个词以 `-` 开头（如 `uv run --with x python -c …`）→ `None`；
  6. 返回 `shlex.join(prefix) + " *"`。
- 审查修正：展示与匹配用 `shlex.join(prefix)` 保留带空格的参数边界，并对当前段使用同一规范形式匹配持久规则；前缀含 `*`、`?`、`$` 或 `~` 时不给「总是」，避免把参数误当通配符或变量。识别绝对路径的可执行文件名；对 Python 解释器选项、`git` 全局选项、`uvx` 选项和 npm 等 `run` 的前置选项不提供宽泛的永久授权，例如不生成 `python -m *`、`git -c *` 或 `uvx --from *`。`uv run` / `uvx` 后的工具若属于同一份宽泛解释器或包装器禁用清单，也不提供永久授权。普通 `python a.py *`、`git checkout *` 等仍符合原验收。
- `save_patterns(command: str) -> list[str] | None`：用 035 的 `split_shell_segments`；返回 `None` 或任一段为 `None` → `None`；否则按顺序去重返回。
- 删除 `extract_command_prefix` 和 `SUBCOMMAND_TOOLS`（`rg` 确认只剩测试使用，测试改为新函数）。

### 2. `src/palbot/security.py`：`ApprovalMemory` 持久化

- 存储位置：`~/.palbot/permissions/<工作区目录名>-<sha256(工作区 resolve 后的路径)[:12]>.json`，例如 `~/.palbot/permissions/PalBot-1a2b3c4d5e6f.json`。目录名只为方便人找文件，区分靠哈希。
- 为什么放这里：
  - OpenCode 也存在用户目录（数据库在 `~/.local/share/opencode`），不在项目里；
  - **不能放工作区**：工作区是 agent 可写的，等于让 agent 给自己授权；
  - task-034 的 Seatbelt 已拒绝 `~/.palbot`（`sandbox.py:101` 起；拒绝规则在工作区放行之后，见决定 007），开沙箱时 agent 的 shell 读写不了；
  - **文件工具不受 Seatbelt 管**（决定 007：文件工具只由 `safe_path` 检查）。沙箱关闭时 default 下 `write_file` 可写工作区外任意非敏感文件（决定 009 边界），工作区是 `~` 时沙箱开也挡不住。所以本卡在 `ToolPolicyEvaluator.evaluate()` 加一条：`write_file` / `edit_file` 的目标在记忆目录 `~/.palbot/permissions/` 之内 → 所有模式 DENY（读不拦，读到规则无害）。shell 关沙箱时写这个目录仍要走审批（重定向、`cp`、`python3 -c` 都是 ASK），Turbo 除外——Turbo 本来就是全放行。
- 文件格式（UTF-8，缩进 2）：

  ```json
  {
    "version": 1,
    "workspace": "/Users/zzp/zzp/PalBot",
    "rules": [
      {"action": "run_shell", "pattern": "git status *", "created": "2026-11-11T12:30:00+08:00"},
      {"action": "edit", "pattern": "*", "created": "2026-11-11T12:31:00+08:00"}
    ]
  }
  ```

  字段对应 OpenCode 的 `permission` 表（`project_id` → 文件本身，`action`、`resource` → `pattern`，时间戳）。`action` 取值：`run_shell`、`read`（read_file）、`edit`（write_file / edit_file，照 OpenCode 合并）。`(action, pattern)` 去重，对应 OpenCode 的唯一索引。
- `ApprovalMemory`：
  - 字段 `rules: list[tuple[str, str]]`（action, pattern）、`path: Path | None`（`None` 表示纯内存，测试和未初始化时用）、`warning: str | None`；
  - `ApprovalMemory.load(workspace, store_dir=None)`：`store_dir` 默认 `Path.home() / ".palbot" / "permissions"`；文件不存在 → 空；
  - `add(action, patterns)`：先更新内存；有 `path` 时**立即原子写**：`mkdir(parents=True, mode=0o700)`，使用同目录锁文件对「读取、合并、替换」加锁，写同目录临时文件、`chmod 0o600`（照 OpenCode `restrictToOwner`），`os.replace`。只重读而不加锁并不能避免两个进程同时覆盖，见调研记录。写失败 → 内存里仍生效，`warning` 记下原因并在界面提示，不崩；
  - `rules_for(action) -> list[str]`；
  - **加载时机**：启动时，`cli.py:48` 和 `tui.py:1303` 的 `set_workspace(config.workspace_dir)` 之后调用 `tools.load_approval_memory(config.workspace_dir)`，把 `_APPROVAL_MEMORY` 换成从文件加载的实例；有 `warning` 时 CLI 打印、TUI 显示一条系统提示。运行中不再重读（OpenCode 每次重读是因为有数据库，PalBot 不需要）；
  - **文件损坏**（JSON 解析失败、顶层不是对象、`rules` 不是列表）：把原文件改名为 `.corrupt`，若同名备份已存在则用不冲突的后缀保留，`warning` 提示，本次从空开始。单条记录字段缺失、动作不受支持或不是字符串 → 跳过这条并在 `warning` 里计数；版本或工作区不匹配时不能载入规则。
  - **目录冲突**：如果记忆文件会落在当前工作区内部（如把整个家目录设为工作区），无法同时满足卡片的「不放工作区」与固定位置要求。此时禁用长期记住、显示原因，仍可允许本次，不偷偷改存放位置。
  - 删除 `remembered_commands`、`extra_allowed_roots`、`remember`、`remember_command`、`is_remembered`、`is_command_remembered`、`remember_directory`、`is_directory_remembered`；`clear()` 保留（只清内存，测试用）。
- **撤销**：本卡不做 UI。卡完成后在文档写明：删掉对应的 JSON 文件，或删掉其中某条 rule，重启 PalBot 生效。以后另开 `/permissions` 卡。

### 3. `src/palbot/security.py`：`ToolPolicyEvaluator.evaluate()`

顺序改为：
1. Safety Floor / 敏感凭证 / 记忆目录写保护 → DENY（035 的整句 + 逐段检查原样保留）；
2. Turbo → ALLOW；
3. `run_shell`：`segments` 或 `unquoted` 为 `None` → ASK；基础规则仍检查每段原文及去引号文本，已记住的 allow 与 `shlex.join(shlex.split(segment))` 的规范形式逐段匹配。保存与匹配都保留参数边界；用户选择的 allow 可以覆盖非底线的 ASK，所有段均放行才 ALLOW；
4. 文件工具：default → ALLOW（不变）；manual → 规则 `[("*", ASK)] + 记住的 read/edit 规则`，匹配目标路径字符串，最后命中；
5. 删除 `security.py:399-401` 的 manual 提前 ASK 和 `:405-408` 的整条查记忆。
- 记住的规则编译缓存在 `ApprovalMemory` 里（`add` 时编译），保证 035 验收 6「规则只编译一次」在记忆为空时仍为 0 次编译。

### 4. `src/palbot/tools.py`

- 新增 `ApprovalRequest` dataclass：`tool`（`run_shell` / `read_file` / `write_file` / `edit_file`）、`action`（`run_shell` / `read` / `edit`）、`display`（原样命令或 `write_file /abs/path`）、`save: list[str] | None`。
- 审批回调签名改为 `handler(request: ApprovalRequest) -> Literal["once", "always", "reject"]`（`tools.py:83-90`）。`check_command_safety`（`:295` 起）用 `save_patterns(command)` 填 `save`；`safe_path`（`:124-133`）在 manual 下 `save=["*"]`。返回 `always` 且 `save` 非空时，**由 tools 侧**调用 `get_approval_memory().add(action, save)`；界面不算前缀。
- 新增 `load_approval_memory(workspace, store_dir=None)`。
- 删除 `get_command_classifier()`，`check_command_safety` 直接用 `ToolPolicyEvaluator(mode=..., workspace=get_workspace(), memory=_APPROVAL_MEMORY)`。

### 5. `src/palbot/tui.py`

- `ApprovalModal.__init__(self, request: ApprovalRequest)`。`request.save is None` → 只有「允许本次 [y]」「拒绝执行 [n]」，`a` 键无效；否则加「总是允许 [a]」，命令框下方用 `Static(Text(...))` 显示：
  - `save == ["*"]`：`将记住：以后在本项目总是允许读取文件`（read）/ `编辑文件`（edit）；
  - 否则第一行 `将记住（本项目，重启后仍有效）：`，后面每行 `- <pattern>`。
- 审查修正：文件操作的 `*` 按动作放行，沙箱关闭时也可涉及工作区外；弹窗和 CLI 必须明确说明。命令模式中的 `*` 表示后面可以使用其他参数，说明选择后未来无需再问，避免只显示符号而掩盖授权范围。
- 文件弹窗标题改为「文件操作审批」，副标题去掉「外部」。
- dismiss 值改为 `once` / `always` / `reject`；`_request_tool_approval`（`tui.py:619-663`）只返回这个值，删除 `:650-661` 的前缀计算和目录记忆。Ctrl+C 中断审批的行为（task-032）不变。

### 6. `src/palbot/cli.py`

`cli_approval_handler`（`cli.py:54-80`）适配：有 save 时提示里列出「将记住：…」并提供 `[a] 总是允许`；没有 save 时只有 `[y]` / `[n]`，输入 `a` 按拒绝处理并提示。不处理 stdin 抢占。

## 要创建或修改的文件

- 修改：`src/palbot/security.py`、`src/palbot/tools.py`、`src/palbot/tui.py`、`src/palbot/cli.py`
- 测试：`tests/test_security.py`、`tests/test_tools.py`、`tests/test_tui_approval.py`、`tests/test_cli.py`、`tests/test_turn_control.py`（如受签名影响）
- 文档（卡完成后）：新增 `docs/decisions/010-审批记忆按项目持久化.md`，在 003 和 009 开头注明局部替代（003 第 5 条「二级前缀、本会话」，009 边界里「留待 task-036」那句）；新增 `docs/research/task-036-approval-memory.md`（固定版本出处，即上表）并更新 `docs/research/README.md`；`docs/research/agent-permissions-and-security.md` 中描述 PalBot 现状的段落（如「本会话记住」）；STATE.md。

## 验收标准

1. `command_save_pattern`：`git checkout -b x` → `git checkout *`；`git stash pop` → `git stash pop *`；`npm run build` → `npm run build *`；`npm run` → `None`；`ls -la` → `ls *`；`pytest -x` → `pytest *`；`uv run pytest` → `uv run pytest *`；`uv pip install x` → `uv pip *`；`uv run` → `None`；`uv run python -c x` → `None`；`uv run python3 a.py` → `None`；`uv run --with rich python -c x` → `None`；`python a.py` → `python a.py *`；`python -c x` → `None`；`python3 a.py` → `None`；`python3 -c 'x'` → `None`；`bash -lc make` → `None`；`rm a` → `None`；`sudo ls` → `None`；`env FOO=1 ls` → `None`；`FOO=1 pytest` → `None`；`git` → `None`。
2. `save_patterns("pytest && git push origin main") == ["pytest *", "git push *"]`；`save_patterns("pytest && rm a") is None`；`save_patterns("echo a > b") is None`。
3. **manual** 下记住 `("run_shell", "git status *")`：`git status -s` → ALLOW，`git push` → ASK；记住 `("edit", "*")`：manual 下 `write_file` 工作区内文件 → ALLOW，`read_file` 仍 ASK。
4. 记忆盖不过底线：default 和 manual 下记住 `pytest *`、`cat *` 后，`pytest && rm -rf /` → DENY，`cat .env` → DENY；记住 `("edit", "*")` 后写 `.env` → DENY。
5. **逐段查记忆**：default 下记住 `git status *` 后，`git status && rm a.txt` → ASK，`git status && git log` → ALLOW；manual 下记住 `git status *` 后，`git status && git log` → ASK（`git log` 没被记住）。
6. **重启后仍在**：`ApprovalMemory.load(ws, store_dir=tmp)` 后 `add`，再新建 `ApprovalMemory.load(ws, store_dir=tmp)`，规则还在，evaluate 结果一致；同一规则添加两次文件里只有一条。
7. **不同工作区互不影响**：工作区 A 记住的规则，`load(B)` 看不到；两个文件名不同。
8. **记忆文件不在工作区内**：文件路径不是工作区的子路径，默认 `store_dir` 是 `Path.home()/".palbot"/"permissions"`（测试用 monkeypatch 的临时 HOME 验证）；文件权限 0600。
9. 记忆目录写保护：任何模式下 `write_file` / `edit_file` 目标在记忆目录内 → DENY（含 Turbo）。
10. 文件损坏：写入非法 JSON 后 `load` → 记忆为空、`warning` 非空、原文件已改名为 `.corrupt`，不抛异常；之后 `add` 正常写出新文件。
11. 弹窗：`save is None` 时没有「总是允许」按钮，按 `a` 不会 dismiss 成 `always`；`save=["git checkout *"]` 时弹窗文本含 `- git checkout *`；`save=["pytest *","git push *"]` 列两行；manual 文件 `save=["*"]` 显示「以后在本项目总是允许编辑文件」；命令含 `[red]` 时原样显示（035 验收 7 继续通过）。
12. 回调：handler 返回 `always` 后记忆里出现对应规则且文件已写入；返回 `once` 不写；返回 `reject` 抛 `ToolPermissionError`。
13. `rg "remember_directory|is_directory_remembered|extra_allowed_roots|CommandClassifier|validate_workspace_path|get_command_classifier|extract_command_prefix" src tests` 无结果。
14. `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 全部通过。涉及持久审批记忆的测试使用临时 HOME 或临时 `store_dir`，不读写真实 `~/.palbot`。
15. 额外验证：并发写入不丢规则；真实用户家目录覆盖工作区时不提供持久记忆且提示；损坏备份不覆盖旧备份；含空格的脚本路径不会扩大为另一个脚本；`python -m`、绝对路径 shell / Python、`git -c` 和 `uvx --from` 不提供宽泛永久授权；弹窗提示文件授权可能涉及工作区外，保存失败能让用户看到警告。

## 不要做的事

- 不把记忆放进工作区或会话文件。
- 不做「记住目录」。
- 不做 `/permissions` 列表、编辑、撤销 UI（以后另开卡）。
- 不做 letta 的「危险参数（`--force`、`--hard`、`-f`）不给记住」（`letta-code/src/permissions/analyzer.ts` 的 `allowPersistence`，OpenCode 和 Codex 都没有）。
- 不修 CLI 的 stdin 抢占（审查 S8）。
- 不改 Safety Floor 清单、035 的基础规则表和拆段逻辑。

## 备注

- **照抄带来的已知宽度**：记住的 allow 追加在末尾，会盖过 035 的危险参数例外。例如批准过一次 `git branch -m a b` 并选「总是」，记下的是 `git branch *`，以后 `git branch -D main` 也放行。这与 OpenCode 一致，弹窗会明确写出 `git branch *`，由用户决定要不要点。
- **带重定向、命令替换的命令不提供「总是」**：OpenCode 能把重定向拆成单独 resource（`parse.ts` 的扫描器），PalBot 没移植扫描器，只能不给。这是能力受限的简化，不是照抄。
- **PalBot 自补的部分**（不是照抄）：ARITY 加 `uv`、`uv run`、`uvx`；禁用清单加 `uv run` 及 `uv run python/python3/bash/sh/node`；`uv run -…` 和首词是变量赋值时不给记住；记忆目录写保护。原因：用户主要用 uv，OpenCode 表里没有 uv，照抄会把 `uv run pytest` 记成 `uv *`。
- 项目 ID：OpenCode 优先用 git 根提交 / remote，同一仓库的不同克隆共享记忆；PalBot 简化为按工作区真实路径区分，换目录或换克隆记忆不跟随。
- 撤销方法（写进文档）：先退出相关 PalBot 进程，再删除 `~/.palbot/permissions/<目录名>-<哈希>.json` 或其中某条，重启 PalBot，避免正在运行的实例把旧内存规则写回。
- 关联决定：003（第 5 条被局部替代）、007（`~/.palbot` 沙箱屏蔽、文件工具不受 Seatbelt 管）、009（逐段判断），新增 010。
- **完成验证（2026-11-11）**：按验收覆盖项目隔离与重启恢复、逐段审批、授权范围提示、损坏与写入失败、多进程写入和中断；`uv run pytest` 通过 320 项，`uv run ruff check .` 与 `uv run python scripts/check_tasks.py` 通过。测试未使用真实审批记忆文件；开源来源和实验依据见 [task-036 调研](../research/task-036-approval-memory.md)。

- task-038 和 [决定 011](../decisions/011-审批记忆只记完整命令且仅本会话.md) 取代了本卡的前缀匹配、文件通配符和项目级持久化。旧授权文件不再参与审批。
