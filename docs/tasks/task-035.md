---
id: task-035
title: default 模式 Shell 审批：参考 OpenCode 逐段判断、危险参数审批、弹窗原样显示
status: done
depends_on: [task-034]
created: 2026-11-11
---

开始前先读 AGENTS.md 和 STATE.md。

> 用户于 2026-11-11 拍板：复合命令照 OpenCode 拆开逐段判断（取代 task-028 的「带 `&&` `|` `;` 一律审批」）；规则判断照抄 OpenCode「最后命中的规则生效」；只读命令的危险参数清单照抄 letta-code；不移植 OpenCode 的 shell 扫描器；mode 与沙箱正交。行号基于 2026-11-11 的工作区（含 task-034 未提交改动）。

> 用户授权审查，合理后实施。审查确认需准确区分：本卡借鉴 OpenCode 的逐段权限聚合与规则顺序，以及 Letta Code 的部分危险参数，并不移植它们完整的 Shell 解析和逐参数判断；已记住的会话授权仍先于普通审批规则（安全底线除外），按本卡范围留待 task-036。开源版本和本机复现见 [task-035 调研](../research/task-035-shell-permissions.md)。

> 审查中发现 `find . '-delete'` 这样的带引号参数会被宽匹配漏掉，用户明确选择本次也应审批。使用标准库 `shlex.split` 对每段做不执行命令的词法拆分，原始与去引号后的规则结果都为 ALLOW 才放行；拆分失败则 ASK。不实现完整 Shell 解释器或 Letta 的逐参数语义分析。

> 用户进一步确认：现有危险底线应在所有模式下对能识别的复合命令逐段检查；只使用已有底线清单，其他 Turbo / manual 行为不变。无法拆分的复杂语法仍只能进行既有整句底线检查，不能宣称完整防护。

## 为什么做

1. **只读白名单太粗，危险参数被一起放过。** `src/palbot/security.py:156-178` 的 `DEFAULT_READONLY_PATTERNS` 用整条命令前缀通配：
   - `"git branch*"` 放行 `git branch -D main`（删分支）；
   - `"git diff*"` 放行 `git diff --output=~/.zshrc`（把 diff 写进任意文件）；
   - `"find *"` 放行 `find . -delete` 和 `find . -exec rm {} \;`。后者还因为 `has_unquoted_shell_operators` 的反斜杠分支（`security.py:119-121`）直接跳过 `\` 后面的字符，`\;` 不算操作符，整条被当成单条命令走白名单；
   - `"ls*"`、`"date*"` 这类没有空格的前缀还会匹配 `lsof` 这类别的命令。
2. **复合命令一律审批，审批疲劳。** `security.py:382-383` 只要有未加引号的 `&&`、`|`、`;` 就 ASK，连 `git status && git diff`、`ls src | wc -l` 都弹窗。
3. **审批弹窗显示的和真正执行的不一致。** `src/palbot/tui.py:530`、`:538` 用 `Static(self.command)`，Textual 把命令当 markup 解析：`echo [red]x` 显示成 `echo x`；`cat [/tmp/x]` 直接抛 `MarkupError`，弹窗打不开。
4. **规则每次都重新编译。** `ToolPolicyEvaluator.__init__`（`security.py:334-335`）每构造一次就编译一遍；`tools.py:93-94` 的 `get_command_classifier()` 每次调用都新建一个。
5. **文档和代码对不上。**
   - `security.py:6` docstring 写 default 下「拼接命令、外部写操作……需人机审批」，而代码 `security.py:394-397` 在 default 下写文件一律放行；
   - 决定 003 第 32 行「破坏性写操作（写文件、安装依赖、跑测试）弹卡片」，与第 52 行「文件工具一律直接放行」矛盾；第 53 行仍写「含拼接符一律审批」；
   - `docs/tasks/task-028.md:86-88` 验收第 2 条写「default 读工作区外部文件触发审批」，与现在代码不符。

## 参考的 OSS 实现

版本：OpenCode `893e8dc`（2026-11-05），letta-code `233c003`（2026-11-04）。

| 项目 | 文件:行 | 机制 | PalBot 照抄什么 |
|---|---|---|---|
| **OpenCode** | `/Users/zzp/zzp/oss-ref/opencode/packages/core/src/permission.ts:94-104` `evaluate()` | 规则摊平后 `findLast`：**最后一条**匹配的规则生效；都不匹配默认 `ask` | 规则表 + 最后命中生效 + 默认 ASK |
| OpenCode | 同文件 `:176-178` `denied()`、`:184-189` `evaluateInput()` | 先查 deny（任一 resource 被 deny 就拒绝）；再逐个 resource 判断，**有一个 ask 结果就是 ask**，全部 allow 才 allow | Safety Floor 最先查；复合命令每段都 allow 才 allow |
| OpenCode | `/Users/zzp/zzp/oss-ref/opencode/packages/core/src/util/wildcard.ts:3-14` `match()` | `*`→`.*`，`?`→`.`；以 `" *"` 结尾时尾部参数可选；正则 flag 在非 Windows 上只有 `"s"`，**区分大小写** | 通配语义；规则匹配改为区分大小写 |
| OpenCode | `/Users/zzp/zzp/oss-ref/opencode/packages/core/src/tool/plugin/shell.ts:118-129` 调用 `ShellParse.scan()`（`packages/core/src/shell/parse.ts:162`） | 先把命令拆成多条简单命令，每条作为一个 resource 去匹配 | 复合命令拆开逐段判断（不移植 2565 行的 `shell/scan.ts`） |
| OpenCode 文档 | `/Users/zzp/zzp/oss-ref/opencode/packages/web/src/content/docs/permissions.mdx:92`、`:259` | 「last matching rule winning」，兜底 `"*"` 放最前；`"grep *"` 与 `"grep"` 的区别 | 规则表书写顺序 |
| **letta-code** | `/Users/zzp/zzp/oss-ref/letta-code/src/permissions/read-only-shell.ts:110-120` `UNSAFE_FIND_OPTIONS`；`:122` rg 的 `--pre`；`:126-132` `UNSAFE_GIT_FLAGS`；`:374-393` `hasUnsafeGitFlags`（另把 `-c`、`--config-env` 视为不安全）；`:395` 起 `isReadOnlyGitBranchArgs`；`:317-356` `isSafeFindInvocation` | 只读命令的危险参数清单。OpenCode 默认 bash 全 allow，没有只读白名单这一层 | 危险参数清单（本卡只做宽匹配，不做逐参数解析） |

## 如何做（技术实现）

### 1. 判断顺序（`run_shell`）

```
整条命令 → 整句 Safety Floor（DENY）
        → 能拆段时，每段及去引号文本先查现有 Safety Floor（所有模式均 DENY）
        → Turbo 放行；manual 审批；default 按会话记忆和规则继续判断
             None（有重定向/命令替换/换行/引号不闭合）→ ASK
             每段原文及 shlex 去引号后的文本均查 evaluate_rules()：全部 ALLOW → ALLOW；任一 ASK → ASK
```

安全底线先于模式和会话记忆；支持拆分时逐段检查，不能拆分时仅按原有整句规则检查。除已列入底线的可拆分复合命令外，Turbo 和 manual 行为不变。

### 2. `src/palbot/security.py`

- **`DEFAULT_SHELL_RULES: tuple[tuple[str, PermissionEffect], ...]`** 取代 `DEFAULT_READONLY_PATTERNS`，按 OpenCode 惯例从宽到严书写：

  ```
  ("*", ASK)                                   # 兜底
  # 只读命令（统一写成 "命令 *"，尾部参数可选）
  ("git status *" / "git diff *" / "git log *" / "git show *" / "git branch *",  ALLOW)
  ("ls *" / "dir *" / "pwd *" / "cat *" / "head *" / "tail *" / "grep *" / "rg *" / "find *"
   / "echo *" / "wc *" / "which *" / "whoami *" / "date *",  ALLOW)
  ("python --version" / "python3 --version" / "uv --version" / "node --version",  ALLOW)
  # 例外（写在后面，所以优先）——清单照抄 letta-code
  ("git* --output*" / "git* --ext-diff*" / "git* --textconv*" / "git* --exec*" / "git* --paginate*"
   / "git -c*" / "git* --config-env*",  ASK)
  ("git branch* -d*" / "git branch* -D*" / "git branch* --delete*" / "git branch* -m*" / "git branch* -M*"
   / "git branch* --move*" / "git branch* -c*" / "git branch* -C*" / "git branch* --copy*",  ASK)
  ("find* -exec*" / "find* -execdir*" / "find* -ok*" / "find* -okdir*" / "find* -delete*"
   / "find* -fls*" / "find* -fprint*",  ASK)
  ("rg* --pre*",  ASK)
  ```

  例外规则在参数前**带一个空格**（`git branch* -c*`，不是 `git branch *-c*`）：要求参数以 ` -c` 开头，所以 `--show-current`、`--contains` 和分支名 `feature-Dx` 都不会误中。
- **模块加载时编译一次**：`_COMPILED_SHELL_RULES`、`_COMPILED_SAFETY_FLOOR` 写成模块级常量（元组，不可变）。`ToolPolicyEvaluator.__init__` 不再编译。
- **`pattern_to_regex(pattern, *, ignore_case=False)`**：默认改成区分大小写（照 OpenCode；shell 参数本来区分大小写，`-c` 和 `-C`、`-d` 和 `-D` 是不同参数）。**Safety Floor 编译时传 `ignore_case=True`，保持现状**：macOS 默认文件系统不区分大小写，`RM -RF /` 真的会执行 `/bin/rm`，底线不能因此变弱。
- **`evaluate_rules(command, rules) -> PermissionEffect`**：`for regex, effect in reversed(rules): if regex.match(cmd): return effect`，都不匹配返回 ASK。
- **`split_shell_segments(command) -> list[str] | None`**：在 `split_commands`（`security.py:57-99`）的引号感知扫描上改写：
  - 引号外按 `&&`、`||`、`;`、`|` 切段；空段丢弃；
  - 单引号内一切按字面；双引号内遇到 `$(` 或反引号 → `None`；
  - 反斜杠：`\` 和后一个字符原样留在当前段里，后一个字符**不当作操作符**（`find . -exec rm {} \;` 是一整段，交给 `find* -exec*` 判 ASK）；`\` 在末尾或后面是换行 → `None`；
  - 引号外遇到 `>`、`<`、`$(`、反引号、换行（`\n` `\r`）、单个 `&`（后台）、`|&` → `None`；
  - Bash 的 `$'...'` / `$"..."` 不是 `shlex` 的普通引号，按不支持的语法处理并审批，避免误判参数；
  - 引号不闭合 → `None`。
  - 拿新函数取代 `split_commands` 和 `has_unquoted_shell_operators`（两者只在本文件和 `tests/test_security.py` 用到），删除旧函数，测试改调新函数（保留原来的引号感知用例）。
- **`ToolPolicyEvaluator.evaluate()` default 分支**（`security.py:376-388`）：把第 382-388 行换成上面的拆段判断。第 379-380 行的会话记忆检查**原样保留，位置不动**（task-036 处理）。
- **docstring**（`security.py:1-8`）改成：mode 只管「这类动作放行、问你还是拒绝」，不看路径在不在工作区；空间范围只由沙箱管（见决定 003）；default 的描述写成「只读命令放行；复合命令拆开逐段判断；重定向和命令替换要审批；只读命令的危险参数要审批；文件工具非敏感文件放行」。

### 3. `src/palbot/tui.py`

`ApprovalModal.compose()` 第 530、538 行：`Static(self.command, id="approval-cmd-box")` → `Static(Text(self.command), id="approval-cmd-box")`。`Text` 已在第 26 行导入；`rich.text.Text` 不解析 markup。其他卡片已经 `escape`（`tui.py:460-491`），不动。

### 4. 文档

- 按 `docs/decisions/README.md` 保留历史决定 003 的正文；新增决定 009 记录本卡的现行规则与沙箱关闭时文件工具可操作工作区外文件的边界，并在 003 开头注明局部替代关系。
- `docs/tasks/task-028.md`：只在「备注」末尾追加一行，说明原有外部路径审批验收与旧拆分函数已被当前实现和决定 009 局部替代。不改 status，不改历史内容。
- 完成后同步 STATE.md 和其他受影响的 docs（如 `docs/research/agent-permissions-and-security.md` 里描述 PalBot 现状的段落，如有）。

## 要创建或修改的文件

- 修改：`src/palbot/security.py`
- 修改：`src/palbot/tui.py`（只改 `ApprovalModal` 两行）
- 创建：`docs/decisions/009-Shell复合命令审批.md`、`docs/research/task-035-shell-permissions.md`；更新 `docs/research/README.md` 和历史调研的现状说明，保存固定版本源码证据与适用范围。
- 修改：`docs/decisions/003-权限控制与安全体系.md` 开头的局部替代说明、`docs/tasks/task-028.md`（只追加备注）、`STATE.md`
- 测试：`tests/test_security.py`、`tests/test_tui_approval.py`

## 验收标准

1. default 模式下以下命令为 **ASK**：`git branch -D main`、`git branch --delete x`、`git branch -m a b`、`git branch -c a b`、`git diff --output=~/.zshrc`、`git -c core.pager=x log`、`find . -delete`、`find . -exec rm {} \;`、`find . -execdir sh -c x \;`、`rg --pre x foo`、`echo hi > a.txt`、`cat $(ls)`、`echo "$(ls)"`、`git status && rm a.txt`、`sleep 1 & ls`、`git status && \`（末尾反斜杠）、`echo 'unclosed`。
   包含带引号和转义参数的等价写法，如 `find . '-delete'`、`git diff '--output=/tmp/x'` 和 `git branch '-D' main`。
2. default 模式下以下命令为 **ALLOW**：`git status`、`git diff HEAD~1`、`git status && git diff`、`git status; git log`、`ls src | wc -l`、`git branch`、`git branch -a`、`git branch --show-current`、`git branch --contains HEAD`、`find . -name '*.py'`、`grep -rn foo src`、`grep 'a | b' file.txt`；原有的引号感知用例（如 `bash -lc 'echo a; echo b'` 不在引号内拆开）继续通过。
3. 区分大小写：`pattern_to_regex("git -c*")` 不匹配 `git -C /tmp status`；`git branch --show-current`、`git branch --contains HEAD` 不被 `-c` 例外误中；Safety Floor 仍不区分大小写（`RM -RF /` 为 DENY）。
4. `rm -rf /` 在三种模式下都是 DENY；`git status && rm -rf /`、`echo safe && rm -rf /`、`echo safe && diskutil eraseDisk` 也都在三种模式下 DENY；已记住命令也不能覆盖可拆分段的底线。
5. Turbo 下第 1 条的命令全部 ALLOW（Turbo 语义不变），Safety Floor 仍 DENY；manual 下 `git status` 仍 ASK。
6. 规则只编译一次：monkeypatch `security.pattern_to_regex` 计数后，新建 `ToolPolicyEvaluator` 并连续 `evaluate("run_shell", ...)` 100 次，计数为 0（会话记忆为空时）。
7. 弹窗：`ApprovalModal("echo [red]x")` 渲染出的命令框文本与原命令一字不差（含 `[red]`）；`ApprovalModal("cat [/tmp/x]")` 打开不抛 `MarkupError`。
8. `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 全部通过。

## 不要做的事

- 不移植 OpenCode 的 shell 扫描器（`packages/core/src/shell/scan.ts`，2565 行）；不支持「重定向也能单独放行」。
- 不加 `external_directory` 这类「工作区外就审批」的动作（mode 不管空间范围）。
- 不加 OpenCode 的 `doom_loop`。
- 不改变普通 Turbo、manual 的放行或审批行为；仅按用户确认让现有 Safety Floor 覆盖可拆分复合命令的每一段，不改底线清单。
- 不改「记住」（`ApprovalMemory`、它的检查位置和持久化都留给 task-036）。
- 不照 letta 做逐参数解析（见备注）。

## 备注

- **宽匹配是「宁可多问」的取舍。** 已知漏网：合并短参数（如 `git branch -vD x`）不会命中 `-D` 例外；`git branch newname`（新建分支）仍放行（与现状相同）。已知误报：例外规则可能多问一些无害命令（如 `git log --exec-path` 一类）。将来误报或漏网多了，再照 letta `isReadOnlyGitBranchArgs` / `isSafeFindInvocation` 改成逐个参数判断。
- 重定向一律 ASK 的代价：`git status 2>&1`、`ls > /dev/null` 也要审批。
- letta 的 rg 清单里还有 `--hostname-bin`、`-z/--search-zip`，本卡按用户确认的清单只加 `--pre`。
- `pattern_to_regex` 默认改成区分大小写后，`ApprovalMemory` 里记住的模式也随之区分大小写（与 OpenCode 一致）。
- 已记住的命令模式仍先于逐段普通审批规则，但不能覆盖安全底线：例如若已记住 `git status *`，`git status && touch file` 可能直接放行；这是既有行为，不应把本卡描述成对所有已授权命令都逐段进行普通审批。审批记忆的范围留待 task-036 讨论。
- 新增决定 009 与调研记录是为遵守项目的历史决定不可改写与调研证据留存规则；决策范围不超出本卡。
- 审查时补充 `git branch --copy`：它是卡片已列出的 `-c` / `-C` 的长选项，同样可能创建分支，属于现有危险参数范围。
- 验证：`uv run pytest` 共 262 项通过，`uv run ruff check .` 和 `uv run python scripts/check_tasks.py` 通过；使用假模型、临时文件和 TUI 测试验证审批文字与拒绝操作。已知合并短参数问题也在临时 Git 仓库中复现，证据见 [task-035 调研](../research/task-035-shell-permissions.md)。
- 复审 M2 发现 Git 长选项缩写也会漏过原规则，已在 [task-040](task-040.md) 按 Letta Code 的只读白名单修复。见 [决定 014](../decisions/014-git-branch只读参数白名单.md)。
- 审批记忆的演进见 task-036 和 task-038，现行规则见决定 011。
