# PalBot v0.1.0 发布核验

依据[决定 053](../decisions/053-V1正式开源与发布.md)。现有 GitHub 仓库保留完整开发历史。用户明确确认 PalBot 自有内容以 MIT 授权，版权行为 `Copyright (c) 2026 zzp-elio`，并确认历史中两条非匿名提交身份及普通开发路径可以公开。nanobot 固定上游的 MIT 许可和版权通知原样保留。

## 隐私及第三方核查

- 复扫时远端可见引用仅有 `main` 及指向它的 `HEAD`。仓库无 Fork、PR、议题、Tag、Release 或 Actions 制品，未见独立 Wiki 或 Pages 内容。之前发现的图片仅在本地工具检查点引用中，不在拟公开主线的可达对象内。只推送指定主线与发布 Tag。
- 以已加入 PalBot MIT 的 `87bbbcd` 为预检点，Git 可达 121 个提交、1,588 个具名 blob。Gitleaks 8.30.1 对历史补丁、跟踪树快照和已有三次 Actions 日志全脱敏扫描，零告警。自定义规则匹配的 token 和 DSN 来自合成测试，环境模板和文档的密钥赋值均为占位内容。未识别出真实凭据或真实会话、库、运行日志、图片及模型权重。后续发布差异和最终候选 CI 日志仍须复扫。公开后 Actions 日志也对外可见。[GitHub 可见性说明](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/managing-repository-settings/setting-repository-visibility)
- 纳入构建的是 PalBot 源码、提示词、内置技能及两份许可。依赖包、模型权重、MIRIX 和其他服务保持单独交付。原有第三方证据见[候选验收](palbot-v1-release-readiness.md)。已确认的 nanobot 重合通过完整上游许可和来源注明处理，本次复查未发现新增权属问题。
- `.gitignore` 验证了 `.env`、`.env.local`、`.env.production.local` 和部署 `*.env` 的忽略规则，同时保留根目录和子目录下的 `.env.example` 及配置样例。

## 原工作区保护与升级

原工作区共有 10 项跟踪文件变化（含两个删除）及 10 项未跟踪文档，暂存区为空。所有内容的本机指纹与上批一致。与候选差异相交的文件是 `STATE.md`、`docs/decisions/README.md`、`docs/research/README.md`，无未跟踪路径冲突。只读试算确认直接套用补丁会在 `STATE.md` 失败。进程和默认 Telegram LaunchAgent 只做了只读查询。

日常浏览和开发可在 VS Code 打开发行 worktree。原目录所有本地文档保留。若另行决定整合原文档，先在私有目录分别备份跟踪补丁和未跟踪文件，校验备份，再在独立 worktree 逐项合并三处相交文档。原目录在无写入进程、工作树干净并核对备份后才能快进。

正式升级时从新干净目录检出已验证的发布 Tag，先 `uv sync --locked` 验证依赖与帮助入口。由用户安排停写、SQLite 一致备份以及会话 JSONL 和配置备份，再切换正式启动入口。完整步骤见[后台任务与恢复指南](../guide/06-background-workflow.md)。

## 候选验收

- 本机候选 `649cfef` 隔离全量 1110 项通过，耗时 129.67 秒，6 条既有 PTB 弃用提示。570 个测试进程、198 个进程组均无残留。Ruff、141 张任务卡一致性及 diff 检查通过。
- 离线构建 sdist/wheel，实查 SPDX MIT、PalBot 根 LICENSE、nanobot 完整许可及四份包内资源。在无源码路径的临时环境验证两种帮助入口、资源和技能安装、旧 JSONL 只读、默认 Worker 与 Shell 子进程、SQLite/JSONL 结算及秘书回报。51 个模块各有唯一安装来源。
- README 只更新 MIT 徽章和项目状态段，架构图、快速启动及其余内容与 ChatGPT 版一致。GitHub 当时已识别 MIT，仓库简介和七个 Topics 已核对。
- `649cfef` 的 GitHub Actions 实际通过，1110 项、6 条既有提示，离线构建通过，日志脱敏复扫零告警。[预检 CI](https://github.com/zzp-elio/PalBot/actions/runs/46258765974)

## 正式发布

现有 [PalBot 仓库](https://github.com/zzp-elio/PalBot) 已于 2026-11-29 公开，开发历史保留。`v0.1.0` 是附注 Tag，解引用指向 `19d195bdae010fb3eee09563d983b59799827fad`。该精确提交的 [GitHub Actions](https://github.com/zzp-elio/PalBot/actions/runs/46259102207) 通过 Ruff、141 张任务卡一致性、1110 项隔离全量及离线构建，6 条既有 PTB 弃用提示。该次 CI 日志和发布差异复扫零告警。

[正式 Release](https://github.com/zzp-elio/PalBot/releases/tag/v0.1.0) 不是草稿或预发行。匿名 Git 查询、Release 页面和源码下载均通过，GitHub 源码归档中两份许可与仓库内容逐字节一致。Release 使用 GitHub 提供的源码归档。安装和生产切换按上方升级步骤由用户另行安排。
