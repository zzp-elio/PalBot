# V1 文档、测试与发布准备 · 预审范围

基线 [193c4ca](https://github.com/zzp-elio/PalBot/commit/193c4cac33ffbcd1a484c62234dce3593676dbfd)。ChatGPT 独立核对 128–132 完整生产差异、测试非路径改动候选和资源 blob SHA，37 个原模块迁移、7 个空子包、资源不变；1110 全量与独立 wheel 端到端为 Codex 本机报告，未独立复跑。

当前用户 VS Code 截图显示 main*、17↓ 0↑、20 项更改。Codex 多次报告独立 worktree，原 checkout 保留未提交资料。远端可核实，本机路径和修改内容无法由 ChatGPT 直接读取；133 只读查明、保护和提供安全同步方案，不把用户同意进入下一阶段视为同意覆盖本地资料。独立工作区可以继续后续任务。

远端根目录没有 LICENSE、CONTRIBUTING、.github。pyproject 版本 0.1.0 不代表已经发布；uv_build 与锁文件存在。README 已有主要功能说明但快速上手与项目定位可改善；docs/testing.md 既有 uv run pytest 又有隔离脚本，需明确推荐方式。scripts/test_background_workflow.sh 使用已有 .venv、源码副本、临时 HOME、Python audit hook、子进程见证；适合 CI 复用，不能声称全面 OS 沙箱。既有指南与历史证据保持，避免再次全项目重构。

本批 133–137 合并文档/测试、最小 CI、展示和发布准备。参考 [工程体检 OSS 对照](palbot-v1-engineering-audit.md#oss-对照) 与 [目录迁移验收](palbot-v1-package-layout-plan.md)，本机补具体 README/CI 证据。许可证、仓库公开与 tag/release 均未获得具体授权，先调查并提出选项，用户另行决定。Codex 保留独立反审、缩小范围和否决权；不合理或无法安全验证的候选可保留并记录，不能为交差修改业务、删有效测试、掩盖失败或扩大权限。逐卡认领、定向验收、独立提交；最后统一隔离全量。正式服务、真实用户数据、未提交资料、密钥和本机配置不参与测试或公开材料。
