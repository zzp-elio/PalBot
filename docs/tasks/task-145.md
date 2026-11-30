---
id: task-145
title: Playwright 官方 Extension 能力核查与最终接入选型
status: done
depends_on: [task-144]
created: 2026-11-30
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

task-144 已验证独立 MCP 会话并发、普通 CDP 附加、登录状态及资源回收，但未验证微软官方 Playwright Extension。官方扩展已经提供多客户端、标签归属检查、共享现有 Profile、自动授权连接和后台操作，可能直接满足 PalBot 的需求，避免自行实现标签管理和登录同步。

用户确认的产品需求：秘书与 Worker 都能操作本机用户已有 Chrome；每个 Agent 可拥有多个标签页，并发时不能误操作其他 Agent 的标签；共享用户选择的 Chrome Profile 内现有网站登录状态，尽量不打扰用户正常浏览；需要登录、验证码、MFA 或授权时通知用户手动完成并继续；暂只接浏览器，不接其他 MCP 服务。网站账号能力共享不等于每项高风险动作已获授权。

用户明确委托 ChatGPT 与 Codex 负责技术选型：MCP Server 数量、通信方式、连接归属等均不是产品硬约束。以功能正确、可靠、简单、维护成本和实际效率综合取舍，不为省几个进程增加不必要的复杂度。

## 参考的 OSS 实现

直接复用 [第一轮调研](../research/palbot-browser-operation.md) 与 [task-144 实测](../research/palbot-browser-mcp-concurrency.md)，无需重新广泛调查其他 Agent。重点检查本地 oss-ref 中官方 Playwright、playwright-mcp、playwright-cli 和 MCP Python SDK，固定实际实验版本，记录发布包与核心提交对应关系。

- 已核对核心提交 8124fc39233c4c349b9dbebd4abc4103738eae81 的 [Extension README](https://github.com/microsoft/playwright/blob/8124fc39233c4c349b9dbebd4abc4103738eae81/packages/extension/README.md)、[tabRegistry.ts](https://github.com/microsoft/playwright/blob/8124fc39233c4c349b9dbebd4abc4103738eae81/packages/extension/src/tabRegistry.ts)、[clientSession.ts](https://github.com/microsoft/playwright/blob/8124fc39233c4c349b9dbebd4abc4103738eae81/packages/extension/src/clientSession.ts)、[cdpPolicy.ts](https://github.com/microsoft/playwright/blob/8124fc39233c4c349b9dbebd4abc4103738eae81/packages/extension/src/cdpPolicy.ts)：重复认领被拒绝、操作前强制检查所属 tab、限制部分浏览器全局状态修改。该边界不等于站点权限隔离。
- 核查 `packages/extension/src/` 的 broker、client session、registry、group、picker、断开及后台行为，定位对应官方回归测试（以实际测试目录为准）；检查扩展发布版本和 Chrome 兼容条件。
- `packages/playwright-core/src/tools/mcp/program.ts`、`mcp/browserFactory.ts`、`mcp/extensionContextFactory.ts`、`utils/mcp/server.ts`、`utils/mcp/http.ts`：stdio 单传输、HTTP 独立 session 路由、每连接 backend 创建与释放、Extension 附加路径。单进程 HTTP + Extension 在源码上是候选，尚未实测，不提前认定可用或更优。
- MCP Python SDK、PalBot 现有 Agent Loop / Worker RPC / 权限 / 多模态 / Inbox / 进程回收路径沿用 task-144 证据；必要时参考 Nanobot 和 DeepSeek Harness 已调查的 MCP 生命周期与权限实现。

## 如何做（技术实现）

本卡仅做专项调研、隔离实测和可落地的最终技术选型，不接入生产代码。

1. 完整能力清单：以固定版本官方文档、源码、实际 --help、tools/list 和测试为证据，系统梳理 MCP 工具、参数/结果、可选 caps、配置及 Extension 全部相关能力。重点包括快照/find/截图、tab 多页操作、前后台、选 Profile、连接确认/token、命名/颜色、标签组移交、弹窗、新 tab、断开/关闭/恢复、上传下载及存储/脚本能力。明确哪些能力是默认、可选、受 Extension 限制或尚无官方接口；不把文档声明当作本机实测。保留官方 schema，不自行重定义浏览器业务工具。
2. 同一个浏览器的并发隔离：使用独立实验 Chrome Profile 和合成站点，安装或加载与实验版本相匹配的官方扩展。在同一 Chrome 实例中模拟秘书及至少两个 Worker；每个 Agent 创建至少两个 tab，验证并发导航、观察、点击、切换、多 tab 协作、弹出页归属、拒绝跨客户端操作及用户未授权 tab 不可操作。分别核查工具层和扩展实际执行层；相同裸 ref 可在不同页面出现，不可将其误当全局 ID。验证人手动切换或拖动 tab/分组时的行为及边界。
3. 通信方式对照：分别实测每 Agent 独立 stdio MCP Server + Extension，以及单个仅本机监听的 HTTP MCP Server + 多个独立 Streamable HTTP Session + Extension（不启用会破坏独立扩展归属的共享选项）。核实每 session 是否有独立 Extension client、可区分身份、独立 tab 权限与断开语义。测量实际进程、内存（注明 RSS 重复计数）、首次连接/常用操作延迟、部署与接线复杂度、故障影响范围。HTTP 需要核查本机端口访问、认证及网页来源边界；不得将可控制登录态的服务暴露到网络。若官方不支持某组合或不能可靠隔离，记录失败证据，不自行开发一套协议或扩展补丁。CLI + Extension 作为必要时的官方对照，不扩大为又一轮全量研究。
4. 登录与人工介入：只用合成站点及实验 Profile 验证已登录状态是否自然共享、用户手动登录后其他 Agent 新 tab 是否复用、退出/账户切换对其他 Agent 的影响。验证手动批准、token 自动连接（token 仅在受保护环境传递）、token 撤销及 Profile 定向选择。实测 --background 是否抢占前台，登录或授权时能否通过已有官方能力将指定 tab 调到用户面前，用户能否手动接管并完成后继续，密码/验证码不经模型；若不能自动聚焦，允许通过标签组指引用户手动点击。结合现有 Inbox 与 Worker 跨班机制给出最小等待/恢复流程，不引入新的工作流平台。停止等待期间 Agent 不应继续操作该登录页；恢复先重新观察。远程 Telegram 用户不在 Mac 前时明确体验边界。
5. 生命周期和安全：验证单 Agent 正常关闭、任务结束、用户断开/转移 tab、Chrome 关闭重开、扩展断线、MCP Server 崩溃或取消后其他 Agent 与用户原有 tab 是否保留；分别核对扩展连接、分组、tab、Node 进程的清理及可恢复状态。官方默认断开保留灰色组与显式关闭 tab 不是一回事，按归属和用户操作意图决定，不杀用户 Chrome。记录网页 prompt injection、共享账号业务副作用、敏感数据/截图与 token 风险；浏览器全局 CDP 限制不是完整权限沙箱。对照现有 permission mode/审批接口，提出简单且真实可执行的授权方案（普通操作、明确高风险动作、用户确认、无法凭 ref 自动识别的局限），不承诺软提示能阻止所有危险操作。
6. 最终建议：根据实验明确推荐一种主路线及理由、备选与切换条件，给出 PalBot 最小生产接线、按需启动/断开、可信 Agent 身份绑定、秘书/Worker/短助手范围、用户人工接管、配置和验收边界。通信方式由证据决定，不要求最少 Server 进程；优先官方已有能力，必要宿主适配与浏览器业务工具封装分开。说明哪些问题应在第一版解决、哪些留待真实需求，不新增标签归属表、登录状态同步、资源池、通用 MCP 平台等不必要架构。报告完成后交 ChatGPT 独立审查并讨论，实施需另获批准。

## 要创建或修改的文件

- 新建 `docs/research/palbot-playwright-extension.md`，包含能力清单、官方源码/测试证据、实验方法与结果、选型及第一版最小接线建议。
- 更新 `docs/research/README.md`、`STATE.md` 和本卡认领/验收记录。
- 实验脚本及依赖放隔离临时目录；报告保留脱敏且可复现步骤。如需额外仓内文件，先按 AGENTS.md 记录理由。

## 验收标准

- [x] 官方能力清单覆盖上述范围，注明版本、源码、测试与实际观察，明确未验证项和适用条件。
- [x] 同一 Chrome、至少三个独立 Agent、每个至少两个 tab 的并行操作和跨归属拒绝有真实证据，覆盖用户手动操作与多页切换。
- [x] stdio 与 HTTP + Extension 分别实测，报告比较实际资源、延迟、复杂度、安全及故障边界。
- [x] 合成登录共享、手动登录/授权后续做、后台观察及交互受限、连接批准及重连/撤销均有证据。
- [x] 正常及异常断开、tab/组保留与关闭、故障影响范围均有证据，已清理实验进程及临时授权材料。
- [x] 给出明确推荐及可审查的最小实施方案，区分需求、技术决策与尚待验证项。
- [x] 执行 `uv run python scripts/check_tasks.py`、本地文档链接检查及 `git diff --check`，结果见备注。

## 不要做的事

不接入生产代码，不安装扩展到用户日常 Profile 或访问真实账号（如需真实环境验证，另获用户明确授权），不复制/输出 Cookie、token 或凭证，不关闭用户浏览器或干预正式 PalBot 服务，不暴露可控制浏览器的 HTTP 服务到外部网络。不重新封装官方浏览器工具、不自建扩展、不引入通用 MCP 市场/插件平台，不接 GitHub 等其他 MCP 服务。不追求仅在进程数或延迟上的单项最优，不照搬复杂架构。保护原 checkout 未提交修改，优先独立 worktree；若无法真实测试某项，明确报告限制，不伪造通过。

## 备注

2026-11-30 用户批准本轮专项调研，委托技术选型而非指定 stdio/HTTP 或 Server 数量。用户明确要求共享本机浏览器的登录状态、并发标签隔离及人工协作体验。task-144 之前未覆盖官方 Extension，此卡是补齐关键证据而非推翻既有实验。生产接入仍待独立审查及用户批准。

2026-11-30 已完成[专项报告](../research/palbot-playwright-extension.md)。两种传输均通过三连接双标签的归属验证，推荐每 Agent 独立 stdio。隐藏页点击超时，人工切到前台后恢复。官方回归 35 项中 34 项通过，1 项停在英文 Chrome 内部页标题的等待。实验目录及临时授权材料已移除，未发现残留实验进程。任务一致性检查通过（144 张），本次新增及变更的本地文档链接检查和 diff 空白检查通过。提交仅含调研及任务文档，等待 ChatGPT 独立复审后再议实施。
