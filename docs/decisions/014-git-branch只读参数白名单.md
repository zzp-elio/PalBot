# 014 git branch 只读参数白名单

- 状态：已采纳
- 日期：2026-11-11
- 局部替代 [决定 009](009-Shell复合命令审批.md) 的 `git branch` 规则。

Git 2.49 接受长选项的唯一前缀，也接受合并的短选项。原规则先放行所有 `git branch`，再排除写操作选项，因此会漏掉缩写、合并参数和无选项的创建操作。[复审记录与 Letta 源码出处](../research/task-035-shell-permissions.md)

default 模式下，对拆段并去引号后的 `git branch` 参数采用 Letta Code `233c003` 的只读白名单。无参数时允许列出分支，已知只读选项按其参数规则处理，其余交给审批。Git 通用审批规则优先适用。创建分支的 `git branch newname` 现在需要审批。manual、Turbo 和会话精确授权沿用既有顺序。
