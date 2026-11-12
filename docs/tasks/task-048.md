---
id: task-048
title: 拆不开的命令也按边界检查安全底线
status: done
depends_on: [task-045]
created: 2026-11-12
---

开始前先读 AGENTS.md 和 STATE.md。

> 来源：[task-042](task-042.md) 第 9 条。用户 2026-11-12 决定：防的是 LLM 手抖，不是黑客；只补「危险词已经写在句子里、只是不在开头」这一步，然后停止。决定见 [018](../decisions/018-拆不开的命令按边界检查底线.md)。
> 本卡与 [task-047](task-047.md) 都会改 `security.py`，不要并行做。
> 只调用判定函数做验收，不要执行这些命令。

## 为什么做

安全底线规则（如 `diskutil erase*`、`mkfs*`）按整条命令的开头锚定。`split_shell_segments` 遇到 `$()`、反引号、换行等会返回 `None`，此时只对整串做开头检查。危险动作写在中间时，Turbo 会直接放行。default 对拆不开的命令会先问，没有这个问题。这是模型写复合命令时可能「手抖」写出来的形状，不是刻意绕过。

已知会放行的例子（复审只测判定、不执行；b20cbed 基线已如此，不是后来引入的）：

- `echo $(diskutil eraseDisk JHFS+ x disk2)` 在 Turbo 为 ALLOW（default 为 ASK）
- 含未引用换行再跟 `mkfs /dev/x` 的命令，在 Turbo 为 ALLOW

能拆开的 `ls; mkfs /dev/x` 三种模式都已是 DENY，不必改。

## 参考的 OSS 实现

- PalBot 现有：`security.py` 的 `split_shell_segments`、`SAFETY_FLOOR_PATTERNS`（`pattern_to_regex` 首尾锚定）、`evaluate` 在拆开后对每段做底线检查。本卡是让「拆不开」时也对句子内部的命令边界做同样的底线匹配。
- Codex（`/Users/zzp/zzp/oss-ref/codex/codex-rs/core/src/command_canonicalization.rs`）和 letta-code 的 shell 解析是完整解析器。**不要移植完整解析器**，只在拆不开时按边界截出候选片段，交给已有的 `is_safety_floor_command`。
- 决定 003 已写明：同一权限下，字符串检查防不住所有等价写法（例如再写一个 Python 再运行）。本卡不追那些绕法。

## 如何做（技术实现）

1. 当 `split_shell_segments` 返回 `None` 时，在整串里按命令边界取出候选片段，对每个片段做已有的 `is_safety_floor_command`（以及如有需要、与现有一致的敏感命令检查）。边界包括：行首、`;`、`&`、`|`、换行、`(`、反引号、`$()` 之后。命中则 DENY。未命中则行为与现在相同：Turbo 放行，default / manual 询问（除非本会话已精确授权）。
2. 能拆开的命令保持现有逐段检查，不必改这条路。
3. **不要**把 Turbo 下拆不开的命令改成询问。
4. **不要**为了追 Python、编码变换等绕法而增加新的底线模式。
5. 更新 [guide/05](../guide/05-security-and-permissions.md) 中「Turbo 遇到拆不开的命令时只做整串底线检查、内部不会逐段检查」的表述，改为：拆不开时也会在命令边界上检查已有底线；命中则拒绝；未命中时 Turbo 仍放行。不要改旧决定 003 的正文（开头可保留指向 018 的说明）。

## 要创建或修改的文件

- `src/palbot/security.py`
- `tests/test_security.py`
- `docs/guide/05-security-and-permissions.md`
- `STATE.md`（本卡状态）
- 决定 018 已写好，不改其政策正文。

## 验收标准

只调用判定函数，不执行命令。

1. `echo $(diskutil eraseDisk JHFS+ x disk2)`：Turbo 和 default 均为 DENY（现在 Turbo 是 ALLOW）。
2. 含未引用换行再跟 `mkfs /dev/x` 的命令（与 042 复审同一类）：Turbo 和 default 均为 DENY。
3. `ls; mkfs /dev/x`：三种模式仍为 DENY。
4. 拆不开但没有底线词的命令，例如 `echo $(date)`：Turbo 仍为 ALLOW；default 仍为 ASK（与现在一致）。
5. 普通已能拆开、且不含底线的只读命令，行为不变。
6. `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 通过；`git diff --check` 无问题。

## 不要做的事

- 不要把 Turbo 改成「拆不开就询问」。
- 不要写完整 Shell 解析器，不要移植 Codex / letta 的解析器。
- 不要追其他绕法（Python 脚本、编码后再执行、变量替换后才出现的危险词等），也不要为它们加测试当作本卡缺陷。
- 不要在本卡做「审阅模型」（那是路线图上的未来调研，不是本卡）。

## 备注

- 讨论结论：防御 LLM 手抖；只补句子里已经写出来的危险词，然后停。未来若用快速审阅模型按意图判断，另做调研，见 STATE 路线图。
- 敏感命令正则（如文本中出现 `rm -r`）本来就是在整串上搜索，有的写法可能已经被拒绝。本卡补的是**锚定在开头的底线规则**（`diskutil`、`mkfs` 等）在中间出现时看不见的问题。实施时用测试把两类分清即可，不必重写敏感正则。
- 验收 1–3：仅调用判定函数。命令替换、反引号、换行、分隔符和括号处命中底线时三种模式均拒绝，会话精确授权不能覆盖。能拆段的原有拒绝仍有效。
- 验收 4–5：无害命令替换保持 Turbo 放行、default 和 manual 询问，精确授权仍有效。普通引号内的文字、转义分隔符和替换结果的同词后缀不会当成独立命令检查，原有只读拆段结果不变。
- 验收 6：pytest 402 项通过，Ruff、check_tasks、全局及本卡文件的 git diff --check 通过。
- 导读和细则均同步说明拆段失败后的底线检查。
- 复审补丁：成功拆段后，也对每个原始片段调用已有的边界提取器。三个带括号的示例仅通过 `evaluate` 验证，Turbo 和 default 均拒绝。`echo $(date)` 与 `ls; git status` 保持原有判定，指南已同步。全量 pytest 414 项通过，Ruff、check_tasks 和 git diff --check 通过。
