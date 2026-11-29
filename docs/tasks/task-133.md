---
id: task-133
title: 原工作区核查与安全同步准备
status: done
depends_on: [task-132]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

用户 VS Code 原工作区显示 17 个远端待拉取提交及 20 项更改；过去数批使用独立 worktree，原工作区被有意保留。当前截图不能证明更改具体内容或 worktree 实际位置。

## 参考的 OSS 实现

复用 [目录迁移验收](../research/palbot-v1-package-layout-plan.md) 的独立 worktree/隔离验证证据；按本机 Git 帮助核实 worktree、status、merge --ff-only 的行为，不引入新的 Git 管理工具。

## 如何做（技术实现）

只读检查原 checkout 与实际执行 worktree：git worktree list、status --short、diff --stat、diff --cached --stat、HEAD、upstream、fetch 后 ahead/behind；查明每项修改的类别、是否已有等价远端内容和冲突风险，不把本地内容或绝对私人路径公开。确认没有正在运行的 PalBot/Worker 使用待变更 checkout；不自行停止服务。若原 checkout 完全干净、无活跃服务、仅落后且用户明确授权实际同步，才允许 git merge --ff-only origin/main；否则提供给用户可执行的安全同步方案，必要时建议本地私有备份（经批准才 stash/备份/应用），不自动解决冲突。不得 stash/reset/clean/discard/checkout 覆盖/删除 worktree、提交本地私人文件或将其推送。当前用户授权调查和后续工程批次，不视为授权丢弃修改。若无法安全同步，保留原目录，继续独立 worktree 执行后续卡；状态可记调查完成、同步待用户决定。

Codex 保留独立反审、缩小范围和否决权；不合理或无法安全验证的候选可保留并记录，不能为交差修改业务、删有效测试、掩盖失败或扩大权限。逐卡认领、定向验收、独立提交；最后统一隔离全量。正式服务、真实用户数据、未提交资料、密钥和本机配置不参与测试或公开材料。

## 要创建或修改的文件

本卡、STATE.md；仅脱敏类别/计数和同步状态，可在最终报告追加，详细本地路径/差异留本机回复，不提交。

## 验收标准

- [x] 实际核对两个 checkout、远端 SHA、本地修改类别及运行状态；明确是否已同步、未同步原因、建议操作及需要用户确认的步骤；原修改与数据原样保留。无业务代码改动。
- [x] 按卡定向检查、Ruff（如涉及代码）、任务一致性与 diff；最终 137 统一隔离全量。

## 不要做的事

不重构业务、不改真实数据、不擅自清理原工作区、不引入无必要的设施或改变产品行为；不擅自决定许可、公开发布或上传私人信息。

## 备注

[决定052](../decisions/052-V1文档测试与发布准备.md)；[预审范围](../research/palbot-v1-release-preparation-scope.md)。同步待用户确认不阻碍后续独立 worktree 的工程工作。

核对原 main 领先 0、落后 18，基线 cdcde25。20 项均为本地文档资料：8 项已跟踪修改、2 项删除、10 项未跟踪；两组删/新增文件确认是原字节的移动。状态文档与决定索引同时被远端更新。暂存区为空；进程与默认 LaunchAgent 标签抽查未发现占用，仍保留原工作区。基于已拉取主线使用独立 worktree。原目录同步需先由用户确认私有备份和冲突处理，当前无需改动。
