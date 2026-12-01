# 调研笔记

参考项目、版本和证据见各篇。

笔记只是参考资料：规则以 `AGENTS.md` 为准，状态以 `STATE.md` 为准，技术决定以 `docs/decisions/` 为准。

## 当前证据入口

- [工程体检](palbot-v1-engineering-audit.md)和[逐文件审查矩阵](palbot-v1-engineering-audit-coverage.md)记录源码证据和基线。
- [核心合同保护矩阵](palbot-v1-legacy-cleanup-plan.md#必须保护的功能矩阵)用于判断测试的实际价值。
- [源码目录迁移验收](palbot-v1-package-layout-plan.md)记录安装包资源和 Worker/Shell 隔离验证。
- [日志 V2 独立审查](palbot-observability-v2-independent-review.md)涵盖实际日志链路和排障。
- [V1 发布准备范围](palbot-v1-release-preparation-scope.md)记录本批边界。

## 专题记录

- [工具结果预览与全文取回证据](palbot-tool-output-preview.md)
- [PalBot 浏览器操作能力调研](palbot-browser-operation.md)比较本地 Agent、微软 Playwright CLI/MCP，记录长快照实测和第一版接入建议。
- [PalBot 浏览器 MCP 并发、登录与回收实测](palbot-browser-mcp-concurrency.md)核对官方 Python SDK、三种登录路线、1/2/3/5 路资源和接入取舍。
- [PalBot 浏览器接入选型与 Playwright Extension 实测](palbot-playwright-extension.md)对照官方扩展的标签归属与人工接管、同一 Chrome 下的 stdio/HTTP 实测，以及第一版拟采用的方案。
- [PalBot 浏览器交互可靠性实测](palbot-browser-interaction-reliability.md)复现后台点击失败，对照微软草案的焦点仿真，并记录失焦、网页弹出标签和最小化的放行条件。
- [Responses 流终止、拒答与中断：参考实现及证据](responses-stream-termination.md)
- [task-032：中断边界与本机 SDK 验证](task-032-interruptibility.md)
- [开源项目如何停止当前工作和后台任务](oss-stop-and-background-work.md)
- [task-033：环境变量和工具输出中的密钥](task-033-secret-handling.md)
- [task-034：Seatbelt 路径规则、开源证据与本机实验](task-034-seatbelt.md)
- [task-035：复合命令审批规则与开源证据](task-035-shell-permissions.md)
- [task-036：按项目记住审批与开源证据](task-036-approval-memory.md)
- [Agent 权限与安全实现对照](agent-permissions-and-security.md)
- [多模态 Agent 设计](multimodal-agent-design.md)
- [Pi 的 Agent 循环](pi-agent-loop.md)
- [会话写盘时机](session-write-timing.md)
- [单窗口会话持久化](single-window-persistence.md)
- [task-037：Textual 外部文本按字面渲染（决定 012）](task-037-textual-markup.md)
- [task-038：本会话精确审批（决定 011）](task-038-session-approvals.md)
- [task-039：依赖目录证书包的实测（决定 013）](task-034-seatbelt.md#m1依赖目录证书包被误挡2026-11-11)
- [task-040：Git 分支只读白名单的实测（决定 014）](task-035-shell-permissions.md#m2git-长参数缩写2026-11-11)
- [task-044：日志系统调研与方案（决定 015）](task-044-logging.md)
- [Skills 加载机制对照（决定 021）](skills-loading.md)
- [各开源 Agent 内置哪些 skill（决定 021）](skills-builtin.md)
- [本地语音转写候选实测与 sherpa-onnx Qwen3-ASR（task-054）](stt-local.md)
- [记忆系统与上下文压缩：参考备忘（尚未建卡）](agent-memory-references.md)
- [OSS 上下文窗口压缩（Context Compaction）深度调研（2026-11-26）](context-compaction-oss-audit-20261126.md)：覆盖 `oss-ref/` 全 13 仓，重点拆解 Codex 四模式引擎与 Hermes/OpenClaw/OpenCode/Pi/DSH/Comma 等对照
- [上下文压缩 V1 的 OSS 对照](context-compaction-v1.md) 收录 Pi 等七个项目的固定远程版本证据和 V1 的适用边界。
- [PalBot 上下文压缩 V1 评审（2026-11-27）](context-compaction-v1-review-20261127.md) 记录本机版本、故障注入反例、采用的简化处理和已知局限。
- [task-067：前台秘书可交互、后台任务与子 Agent（仅调研，不表示实施获批）](task-067-foreground-secretary-and-workers.md)（含 OSS 对照、三家官方文章，以及 LangChain Deep Agents 来源账本）
- [task-067 设计草案：前台秘书与后台 Worker（调研后方案，尚未批准实施）](palbot-secretary-and-workers-design.md)
- [task-067：四个 OSS 完整控制流程只读笔记（Codex，尚未批准实施）](task-067-oss-control-flows.md)
- [task-068 固定轮数复核](pi-agent-loop.md#2026-11-19固定轮数与退出条件复核task-068)：Pi / nanobot 与既有 Hermes 证据对照；[决定 028](../decisions/028-默认不限制模型工具循环轮数.md)。
- [task-069 Telegram 独立入口退出信号](task-069-telegram-shutdown-signals.md)：已有入口缺少 SIGTERM 清理的源码依据与窄范围开源对照。

- [秘书长期记忆 V1（r2）](palbot-mirix-memory-v1.md) 是实施设计。[审查收口](palbot-mirix-memory-v1-review-resolution.md) 记录用户取舍。[Codex 独立审查](palbot-mirix-memory-v1-independent-review.md)、[初稿 r1](palbot-mirix-memory-v1-r1.md) 与[原审查委托](palbot-mirix-memory-v1-review.md) 供追溯。
- [秘书长期记忆 V1 本机验收](palbot-mirix-memory-v1-validation.md) 记录隔离服务、压缩与重启恢复、真实首响和图/BM25 对照。
