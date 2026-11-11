# task-035 调研：复合命令与权限审批

记录日期：2026-11-11。本文记录 [task-035](../tasks/task-035.md) 的审查与证据。下述测试只调用权限分类器，没有执行示例命令；项目当前技术决定见 [009](../decisions/009-Shell复合命令审批.md)。

## 修改前实测

以空审批记忆、新建的 default 分类器判断，结果如下：

```text
'git branch -D example': allow
'git diff --output=/tmp/example': allow
'find . -exec rm {} \\;': allow
'lsof': allow
'git status && git diff': ask
```

前三项有实际修改或执行能力，第四项不是 `ls`，而最后一项由两个常见只读命令组成；这些结果说明原有前缀规则和复合命令统一审批确有可改进之处。另在记忆中加入 `git status *` 后，`git status && touch file` 被分类为 `allow`；这是既有会话记忆优先级，不属于本卡修改范围。

审查宽匹配原方案时，额外测试 `find . '-delete'`、`git diff '--output=/tmp/example'`，均为 `allow`，但引号不会改变 Shell 传给程序的参数。用户选择让这类写法也需要审批，因此在简单分段后使用标准库词法拆分进行额外规则检查；不执行或改写原始命令，也不宣称这是完整 Shell 解析。

补充本机只读对照：`/bin/sh -c "printf '<%s>' $'-delete'"` 输出 `<-delete>`，而 `shlex.split` 会保留前面的 `$`；`$"-delete"` 同样如此。因此遇到这两种 Shell 特殊引号时直接审批，不把标准库的词法结果当成 Shell 已解释的参数。

另对原始和修改中的权限判断做静态复核：`echo safe && diskutil eraseDisk` 没有执行，只调用分类器；保留原 Turbo / manual 行为时，default 按分段结果为 `deny`，manual 为 `ask`，Turbo 为 `allow`。这是既有整条命令匹配与 task-035 保留 Turbo 语义之间的边界，不能把当前底线理解为完整 Shell 解析。

用户随后选择在所有模式下对可拆分的命令逐段检查现有底线。修改后再次只运行分类器，`echo safe && diskutil eraseDisk` 在 default、manual、Turbo 下均为 `deny`；`find . '-delete'` 在 default 下为 `ask`，`git status && git diff` 为 `allow`。无法拆分的复杂语法仍只做原有整句底线检查；普通会话记忆仍可在底线之后覆盖逐段审批规则。

本卡原已明确暂留合并短参数的问题。用隔离的临时 Git 仓库、临时 HOME 和禁用用户/系统 Git 配置的环境验证：`git branch -vD fake-branch` 在 default 模式的分类为 `allow`，而实际运行会删除临时仓库中的假分支。原始结果：`known_combined_flag_decision=allow, deleted_only_fake_branch=True`。没有操作用户项目；该问题按卡片范围暂留，不应把当前规则表称为完整的只读识别。

## 开源证据与区别

- **OpenCode**，commit `893e8dc43f05e872d4cac603486ce8a7181170fa`：`packages/core/src/permission.ts:94-104,176-189` 对单个资源取最后匹配、缺省 ask，对多个资源先检查 deny 再聚合 ask；`packages/core/src/tool/plugin/shell.ts:118-133` 先调用 `ShellParse.scan`，再对解析出的多条命令检查权限；`packages/core/src/util/wildcard.ts:3-14` 在非 Windows 上区分大小写，支持 `*`、`?` 和末尾可选 ` *`。PalBot 借用规则顺序与多段聚合，不移植完整扫描器。
- **Letta Code**，commit `233c0034492b9782c9bec01002226b891e514745`：`src/permissions/read-only-shell.ts:110-132,317-393,395-485,1050-1085,1140-1147` 包含 find、rg、Git 选项，以及对 Git branch 的逐参数判断；`find -exec` 在其实现中还有更细的安全命令判断。PalBot 只按用户确认的部分清单宽匹配，不等同其全部判断。
- **OpenClaw**，commit `f77032845236b5f6093c81b12be9bc4bbf69c3da`：`src/infra/exec-approvals-allowlist.ts:119-160,440-460` 针对可执行文件路径、参数配置和 Shell 包装器做检查；它比本卡按命令文本判断的规则更细，不能宣称能力等价。
- **Codex**，commit `529d965d80a36f7b5d9d9ab218d88daf41106748`：`codex-rs/core/src/exec_policy.rs:934-961` 对可以解析成简单命令的 Shell 输入提取命令供策略处理，不能解析时保留原始命令；不能据此推断它与本卡的审批效果完全相同。
- **Nanobot**，commit `955b1edd9938fea1480e331178bbdce7301b75e2`：`nanobot/agent/tools/shell.py:828-850` 在配置 allow patterns 时要求所有顶层段匹配后才算明确允许。其 allow/deny 优先级与 PalBot 的 Safety Floor 不同，本卡不照搬其优先级。

## 适用边界

本卡的扫描与规则不是完整 Shell 语法分析，也不能保证所有带副作用的命令都会被发现。合并的 Git 短参数、新建分支和已记住的宽泛会话授权等已知边界详见任务卡；不把实现描述成完整移植上述项目。模式与沙箱独立：沙箱关闭时，default 下文件工具可不经审批修改工作区外的普通文件。

## M2：git 长参数缩写（2026-11-11）

复审原始记录见 [task-040](../tasks/task-040.md)，当时用 Git 2.49 和临时仓库验证命令效果。以下前后判定表中的修改前一列来自该复审，修改后一列由 `tests/test_security.py` 的参数化测试验证。任务执行期间这些写操作只传给权限判定函数。

| 原规则遗漏 | 复审记录的 Git 行为 | 修改前 | 修改后 |
|---|---|---|---|
| 删除、移动、复制和强制选项的长前缀 | Git 接受唯一前缀 | ALLOW | ASK |
| 合并的短选项 | Git 可在一个词中解析多个选项 | ALLOW | ASK |
| 强制移动、上游和编辑描述参数 | 可改变引用或配置 | ALLOW | ASK |
| 无只读选项的分支名 | 新建分支 | ALLOW | ASK |

固定来源：Letta Code `233c0034492b9782c9bec01002226b891e514745` 的 `src/permissions/read-only-shell.ts:395-473` 定义 `isReadOnlyGitBranchArgs`，无参数时返回 true，逐词消费明确的只读选项及其参数，只在出现列表选项后接收模式。`:1137-1147` 在调用该函数前检查 Git 通用限制。PalBot 复用原有拆段和 shlex 词表，用只读判定作为当前段的默认结果，匹配到的 Git 通用审批规则仍优先。这只验证静态词表和测试覆盖的命令，不模拟 Shell 展开或 Git 运行时配置。

实测使用 `git version 2.54.0 (Apple Git-157)`，临时仓库隔离全局和系统 Git 配置。逐条执行 20 个通过白名单的查询及其组合，每次对比 `git branch --list`、`.git/config` 字节和 `git show-ref`，三者均保持一致。测试用例为 `test_allowed_git_branch_commands_preserve_repository_state`。实现见 [决定 014](../decisions/014-git-branch只读参数白名单.md)。

## task-041 导读验证

基于 PalBot `62f1e13` 的行为代码，逐条调用 `ToolPolicyEvaluator.evaluate("run_shell", command)`。没有预置授权，三列顺序为 manual、default、turbo。分类器不执行命令。

```text
ls                          ask   allow allow
git status                  ask   allow allow
cat .env                    deny  deny  deny
rm a.txt                    ask   ask   allow
git branch -D x             ask   ask   allow
uv add requests             ask   ask   allow
curl --version              ask   ask   allow
echo $(printf ok)           ask   ask   allow
mv drafts .cache/drafts     ask   ask   allow
cat ../outside.txt          ask   allow allow
echo one\necho two          ask   ask   allow
```

最后一行的 `\n` 表示实际换行。它和命令替换样本调用 `split_shell_segments()` 均返回 `None`。在 `ToolPolicyEvaluator.evaluate()` 中，此时只有整条命令的底线检查，Turbo 随后返回 ALLOW。default/manual 在无精确授权时返回 ASK。待讨论项见 [task-042](../tasks/task-042.md) 第 9 条。

用 `.env.example` 推荐的只读路径通过 `wrap_seatbelt()` 启动真实 Seatbelt。工作区、文件、分支和外部文件都在同一个临时目录内布置，测试结束后自动清理。`ls`、`git status`、`rm a.txt`、`git branch -D x`、`curl --version`、无害的命令替换和工作区内的目录移动均返回 0。两个测试读取分别返回以下结果：

```text
cat .env: exit_code=1; cat: .env: Operation not permitted
cat ../outside.txt: exit_code=1; cat: ../outside.txt: Operation not permitted
```

实际安装依赖的沙箱结果沿用 [task-039 联网实测](task-034-seatbelt.md#复审后仅豁免-cacertpem)。`curl --version` 只验证程序可启动，网络允许来自 `src/palbot/sandbox.py` 的 `(allow network*)` 规则。

### 决定 014 的 Git 版本说明

原问题复现记录中的 Git 2.49 对应本机 Homebrew Git 2.49.0，task-040 修复后的 20 条只读回归使用 Apple Git 2.54.0（Apple Git-157）。task-041 在同一个临时仓库、禁用系统和全局 Git 配置后，分别使用 `/opt/homebrew/bin/git` 与 `/usr/bin/git` 运行无副作用的 `branch --show-curr` 和 `branch -av`。两版均接受这两个样本，退出码均为 0，输出逐字节一致。前者验证长选项唯一前缀，后者验证合并短选项。结论仅限这些对照样本。决定 014 正文保留 `62f1e13` 的原文。
