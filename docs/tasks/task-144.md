---
id: task-144
title: 浏览器 MCP 最小接入与多 Agent 会话隔离实测
status: done
depends_on: [task-143]
created: 2026-11-30
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

此前的[浏览器源码调研](../research/palbot-browser-operation.md)已验证官方 Playwright CLI/MCP 的基本操作，但没有解决 PalBot 的真实产品需求：秘书与多个 Worker 都可使用浏览器，且能够在用户授权下利用持久化登录状态。用户倾向直接使用官方 MCP 或 CLI，不自行重定义浏览器工具；目前优先验证 MCP，尚未批准生产接入。需用实际证据厘清 MCP 最小接入成本、并发竞态、登录状态共享和资源消耗，避免凭想象设计浏览器管理系统。

## 参考的 OSS 实现

复用 [2026-11-30 调研报告](../research/palbot-browser-operation.md) 中锁定版本、源码路径和实测。优先在 /Users/zzp/zzp/oss-ref/ 检查以下相关实现；对既有证据足够的部分直接引用，不重复扫仓库。

- Playwright 官方 MCP/CLI 及共用核心：`packages/playwright-core/src/tools/mcp/program.ts`、`backend/context.ts`、`backend/browserBackend.ts`、`cli-client/session.ts`、`cli-daemon/daemon.ts`；核查隔离、持久 Profile、storageState、CDP 附加、当前标签状态和关闭语义。另核对官方多会话讨论 [#40585](https://github.com/microsoft/playwright/issues/40585) 的原文及适用版本。
- Hermes Agent：`tools/browser_session.py`、`tools/browser_use_cli.py`、`tools/browser_session_lifecycle.py`；重点看命名会话、共享外部 Chrome 时的标签分配、生命周期。
- OpenClaw：`extensions/browser/src/browser-tool-session-tabs.ts`、`browser-tool-dispatch.ts`、`browser/pw-session-connection.ts`；重点看 Profile、标签归属、并发及关闭边界。
- OpenCode、OpenMausBot、Open Duet、Comma、DeepSeek Harness 等相关实现：复用原报告所列路径，补查是否有全局或单会话并发上限、队列、资源回收、登录态共享的确切证据。
- 通用 MCP 接入优先参考本地 Nanobot `nanobot/agent/tools/mcp.py`、DeepSeek Harness `packages/experimental/browser-use-runtime/src/mcp.ts` 及官方 MCP Python SDK；核查工具发现、调用、结构化结果、取消和错误。不要自行实现 MCP 协议。

## 如何做（技术实现）

本卡只做补充调研和隔离的最小实验，允许在临时目录、独立环境中写验证脚本，不接入生产代码。

1. 最小 MCP 接入：用官方 Python SDK 与固定版本的 Playwright MCP 通过 stdio 完成 initialize、tools/list、tools/call、关闭。对照 PalBot 现有工具注册、run_tool、Responses 消息与多模态输出、Worker RPC 和权限路径，给出最少需要改动的文件、数据流及预估复杂度。验证官方工具描述和 schema 能否直接转给模型（必要的协议字段转换不等于重定义工具），工具名冲突、文本/图片/错误结果如何处理。对比直接 CLI + 官方 Skill 的成本与上下文占用；不预设必须实现通用 MCP 平台。MCP 是否无需浏览器操作 Skill 要依据实际工具描述验证。
2. 独立会话并发：以秘书和至少两个 Worker 的独立身份模拟三个同时运行的 Agent。采用多个独立 MCP Server 或官方支持的隔离 Context，测试同时导航、观察、按 ref 操作、切换标签，确认互不串页、ref 不串用。与 CLI 命名会话对照，明确服务器、连接、Browser、Context、Profile、Page 的对应关系。记录哪些并发限制是上游强制、哪些由宿主实施；区分全局并发限制和同一会话内串行。
3. 登录态共享：用本地合成登录服务、合成 Cookie/Local Storage，不使用用户真实账户、日常 Chrome Profile 或真实凭据。分别验证 (a) 一个专用持久 Profile + 多 Agent 独立 Tab（可采用上游支持的 CDP 附加路径，若官方接口不支持可靠独立标签绑定则如实记录）；(b) storageState 初始化独立 Context；(c) 各 Agent 独立持久 Profile 作为基线。验证关闭/重启后状态、并行使用同一登录态、状态更新/注销/过期是否互相传播、标签归属和 Profile 锁冲突。说明初始凭据复制不等于实时同步，网站服务端会话限制不由浏览器隔离消除。给出用户授权及凭据文件保护的最小边界，不把状态文件内容交给 LLM。
4. 资源占用：在实际 macOS Apple Silicon 环境测 1、2、3 个并发浏览会话（资源允许时再测 5 个，与现有 Worker 席位对照），记录启动时间、操作延迟、CPU/RSS 的测量方法、浏览器/驱动进程数、空闲与活动状态。优先采用同一合成负载及重复测量；不把共享内存重复计入而冒充精确总占用。若环境不允许，记录真实限制，不强行压测。
5. 生命周期：测试正常退出、关闭某个 Worker 对应的连接、等待超时、取消或模拟异常退出；核对属于该会话的 server/浏览器资源是否释放，其他 Agent 是否仍可正常工作。区分客户端停止等待与浏览器动作已执行，结果不确定时先观察而非盲重放。说明任务跨班续做时哪些状态应持久化、哪些可以重建。不全局 kill 浏览器，不触碰现有 PalBot 正式进程。
6. 结合真实证据提出最小方案：优先比较直接官方 MCP 和直接 CLI + Skill，不建议再封装一套浏览器业务工具；必要的权限、会话绑定、协议适配另行解释。秘书和 Worker 都应可使用浏览器，持久化登录是产品需求，但不提前拍板共享方式、全局并发数、进程池或数据库设计。给出是否有必要限制并发、何时才需要限制的结论；如某方案不可行，说明阻断证据和替代路线。

## 要创建或修改的文件

- 新建 `docs/research/palbot-browser-mcp-concurrency.md`：源码证据、实验步骤、脱敏输出、结果对照、最小接入建议及待决问题。
- 更新 `docs/research/README.md`、本卡和 `STATE.md`（认领、完成状态及调研链接）。
- 验证脚本及 npm/Python 依赖仅放隔离临时目录；可在报告中记录可复现命令或精简脚本，不提交环境、个人数据或登录状态文件。需要额外文件先按 AGENTS.md 记录理由。

## 验收标准

- [x] 明确复用既有报告与补查各 OSS 项目的范围，记录版本/commit、文件与行号，区分源码事实、真实实测、推断及未知。
- [x] 官方 Python MCP SDK 最小工具发现、浏览器操作、结果转换与关闭已实测，给出与 PalBot 现有代码的具体接线点和与 CLI + Skill 的对照。
- [x] 至少三 Agent 独立会话的并发实验有可核对的隔离结果，覆盖页面、标签及 ref；共享 Profile 与 storageState 方案分别验证或记录上游限制及失败证据。
- [x] 资源测量和正常关闭、取消/超时、异常退出及其他会话不受影响的验证结果可复现；清理全部实验自有进程和临时凭据。
- [x] 报告给出最小接入方案、候选会话与登录策略、是否需要限制并发及理由，明确生产实现仍待用户讨论批准。
- [x] 不修改生产源码、依赖锁和正式服务配置；执行 `uv run python scripts/check_tasks.py` 及 `git diff --check`，记录结果。

## 不要做的事

不实施浏览器生产接入，不增加 MCP 通用平台、浏览器工具包装、数据库表、资源池或新权限架构。不使用真实用户账号、凭据或个人 Profile 做实验，不提交 Cookie、storageState、截图敏感信息，不操作现有正式服务。不因个别开源项目复杂实现而照搬设计；不强行限定全局浏览器并发为 1，也不承诺无限并发。调研完成后先汇报，下一张实施卡等待明确批准。

## 备注

用户于 2026-11-30 明确同意本次补充调研并要求在 GitHub 发布任务卡。此前 task-143 已完成；本卡范围是证据补齐与实验，不是新的技术决定。优先核实官方 MCP 已有能力，避免重复实现。若本机实测条件不足，如实记录，不把未运行的验证标作通过。

2026-11-30 实验完成，见[源码、实测证据和接入建议](../research/palbot-browser-mcp-concurrency.md)。已验证三路 MCP/CLI 隔离、单连接竞态、三种登录方式及 1/2/3/5 路资源。强杀 Node 留下 4 个实验自有 Chrome 子进程，已定向清理。官方 SDK 连线、真实浏览器操作、截图接现有 Responses 格式，以及报告里的三路复现代码均通过。不含生产源码或依赖修改。任务一致性、Markdown 本地链接和差异检查通过。
