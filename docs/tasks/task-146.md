---
id: task-146
title: 浏览器能力 V1 接入与交互可靠性验收
status: done
depends_on: [task-145]
created: 2026-11-30
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

task-145 已由 ChatGPT 独立复审，认可每个使用浏览器的 Agent 独立 stdio Playwright MCP + 同一用户授权的 Chrome Profile + 官方 Extension 的主路线。标签归属、合成登录共享、人工接管和生命周期已有实测。关键阻塞：0.6.0 Extension 的隐藏页点击两种传输均每轮 0/3 成功，关闭 --background 每轮也仅 1/3；人工切换目标 tab 后点击成功。不能把隔离成功当作并行交互成功，也不能认为关闭后台模式就已解决问题。

用户明确需求：秘书和 Worker 各有自己的多标签页、共享本机 Chrome 登录、可以并行工作；默认可视，开始工作时展示浏览器，用户可以移动窗口、切换软件或最小化，尽可能继续工作，不要持续抢回焦点；遇到登录/授权由用户介入。用户委托技术取舍，不要求所有物理点击必须同一时刻执行。不能把需要人工逐次切 tab 当成正常操作体验。

本卡是实施卡，先过真实交互可靠性门槛，再进入生产设计审查与实现。未经阶段审查确认不得抢跑写生产代码；若关键能力无合理解法，标 blocked 并汇报证据与产品取舍。

## 参考的 OSS 实现

- 复用 [task-145 报告](../research/palbot-playwright-extension.md)、[task-144 报告](../research/palbot-browser-mcp-concurrency.md) 及[第一轮方案](../research/palbot-browser-operation.md)，不再开展无关全量 OSS 调研。
- 本地 `/Users/zzp/zzp/oss-ref/` 中官方 Playwright / playwright-mcp / playwright-cli / python-mcp-sdk。实验基线 MCP 0.0.86、核心 8124fc39233c4c349b9dbebd4abc4103738eae81、Extension 商店 0.6.0 / 对照源码 51d5cd20bb1654713353bf40c674533227d7e22b。实际版本及变更依据写入报告；允许对照官方已修复版本。
- 重点追踪核心 `packages/playwright-core/src/tools/mcp/browserModel.ts`、`backend/context.ts`、`backend/snapshot.ts`、`backend/response.ts`，Extension `packages/extension/src/clientSession.ts`、`connectionBroker.ts`，及 Playwright core 的 locator/actionability、稳定性等待、CDP 输入实现。官方 `tests/extension/extension.spec.ts:224–245` 的后台用例只验证导航、观察、切 tab，不证明后台点击。核对相关官方 issue/修复和测试，不假设原因。
- 现有 PalBot `src/palbot/core/agent.py`、`tooling/tools.py`、`tooling/security.py`、`tasks/worker_main.py`、`tasks/worker_runtime.py`、`tasks/worker_protocol.py`、`media/store.py`、`context/wire.py`、Runtime 与 Inbox 生命周期。精确接线按实际源码及已有调研确定，复用现有回合控制和工具输出限制。

## 如何做（技术实现）

### 阶段 A：交互可靠性硬门槛（先做）

1. 仅使用隔离实验 Chrome Profile、官方 Extension 与回环合成站点；复现 task-145 固定版本的 0/3、1/3。区分普通用户 Chrome 与 Chrome for Testing、实验控制器/调试器配置、后台节流、窗口焦点、标签可见性、元素稳定性、页面响应和 MCP 返回状态。记录动作前后页面实际计数、URL/状态、错误阶段、可见性及重复次数；不能只依据工具返回是否报错。
2. 以单 Agent 单 tab、单 Agent 多 tab、三 Agent 各两 tab 分层实验。分别覆盖前台、浏览器失焦、切换其他软件、最小化、隐藏 tab；真实点击、输入、按键、表单、导航、弹窗、对话框及快照，验证观察与操作仍在正确 tab。区分初始展示、用户主动最小化与 Agent 持续抢焦点；明确哪些是官方可控制行为，哪些是 Chrome 限制。用正常交互而非静态页面快照作为通过依据。
3. 先查官方已有配置、正确调用顺序、已知问题及修复；优先原生 Playwright/MCP/Extension 路径。可将显式选中本会话已有 tab 后调用原生 click 作为对照，核查是否真的激活页面及完成返回快照。不得以强制点击、任意 JS 执行、DOM 事件注入或绕开归属/动作安全检查作为默认补丁。实验若涉及这些路径仅限隔离诊断，报告真实语义差异。
4. 仅当证据表明前台竞争是根因且原生能力不足时，试验最小的跨 Agent UI 交互临界区：在宿主可信层串行必要的选页/激活与交互完成（含相关结果采集），释放后其他 Agent 可继续，LLM 推理、非冲突工具、后台任务本身不全局串行。先验证此方式是否真能自动推进、没有焦点持续争夺、能取消并避免锁跨模型回合/人工等待；不先建设调度器，不让模型自行承担互斥，不盲重试可能已执行的动作。若官方工具无法在不引入较大复杂度下同时满足默认可视和后台工作，记录限制与可接受的降级候选，由用户确认，不能静默改变需求。
5. 在合成环境至少重复三轮，每轮三个 Agent 各两页，执行实际交互序列，按步骤验证目标页面状态和无跨归属副作用，输出成功数、超时原因、延迟和焦点影响。可比较不同前后台配置及官方修复版本，但不要追求与产品无关的性能极限。无人工逐次切换才能算自动操作通过。最小化若无法做到持续可靠操作，应明确 blocked 或请用户确认降级。只在用户明确授权后对指定真实 Profile/非敏感网站做安全验收，不复制真实登录数据，不做破坏性操作。
6. 将实验、推荐及尚未解决的问题沉淀到新报告，先交 ChatGPT 审查。若通过，提出具体最小实施方案与决定文件候选，确认实际修改清单和验收后再进入阶段 B。若失败，不改生产代码，提交可核对证据并将本卡标 blocked；不以新一轮漫无目的调研代替结论。

### 阶段 B：通过阶段 A 且经审查批准后接入

2026-12-01 用户接受明确的 V1 降级并批准阶段 B，按 [决定 055](../decisions/055-浏览器V1接入.md) 执行。允许固定发布包加微软原始焦点仿真补丁，不再等待官方合并；暂不保证真实最小化及网页弹出新页的自动归属、无抢焦点，遇到不确定目标暂停并人工接管。正常隐藏页及切换应用的自动交互和跨 Agent 安全仍为硬验收。优先复用实验成果，不重复完整调研。

1. 按已验证方案写新的不可变技术决定。每个获授权且实际使用浏览器的秘书/长期 Worker 按需建立独立 stdio MCP Client/Server，使用同一用户指定 Chrome Profile 官方 Extension；官方 schema 直接注册，最小 SDK 适配、可信调用身份、会话内串行、不同 Agent 独立。只有实验证明必要才新增短时交互互斥机制。短助手默认不新增浏览器能力。固定版本，不重写工具或 Extension，不建立资源池。
2. 默认可视；优先官方窗口行为，提供经过验证的最小配置；用户自行移动/最小化/切软件。仅在验证支持时承诺后台持续交互，不在每次工具调用无条件抢焦点。标签组名称可区分角色/任务，不以展示名称作为认证。
3. 最小工具白名单按官方实际 schema 选择，覆盖正常网页操作及必要的对话框；默认排除任意代码执行、敏感存储、网络记录、上传等非必要能力，关闭 WebMCP；复用现有工具许可/审批机制。明确共享账号副作用、网页 prompt injection 与 ref 无法可靠识别业务风险的边界。明确高风险动作需用户确认，Worker 没有可靠审批渠道时转秘书/人手完成。不得声称提示词或标签隔离是账号安全沙箱。
4. 复用现有 Inbox/任务续做，通知用户具体标签组、等待事项；用户手动登录/MFA/授权时暂停相关页的操作，恢复后重新观察，不要求把密码验证码发给模型。自动 token 仅在安全配置且用户授权后使用，默认手动批准；不得泄露进程启动地址/凭据。灰组恢复由官方 Allow 选择，不自造 tab ID 持久化。按任务结束和用户意图处理页与连接，异常回收专属子进程，不杀用户 Chrome；结果未知先核实、不盲重放。
5. 复用 tool output 的 1000 字符超长预览/完整结果存储与现有媒体引用、wire 和 Worker RPC 约束；MCP 工具错误、传输错误、用户中断与动作结果未知区分处理。文件/截图路径有边界，禁止把隐私内容写到普通日志。文档说明安装、授权、实际限制、默认可视及关闭/恢复方式；提供无需浏览器时原功能完全不受影响的默认禁用/按需策略。

## 要创建或修改的文件

- 阶段 A：新建 `docs/research/palbot-browser-interaction-reliability.md`；更新 `docs/research/README.md`、本卡、`STATE.md`。临时实验脚本放隔离目录，报告保留脱敏复现方法。
- 阶段 B：已采纳 `docs/decisions/055-浏览器V1接入.md`，同步 `docs/decisions/README.md`。
- 配置、依赖与受管安装：`src/palbot/config.py`、`pyproject.toml`、`uv.lock`；可新增 `scripts/setup_browser_mcp.py`（或等价的单一专用安装脚本）与固定版本、上游补丁资源，实际文件路径在开工时记入本卡。只在确有必要时新增配套包资源，不提交 node_modules。
- 最小 SDK 适配：可新增 `src/palbot/tooling/browser_mcp.py`，接入 `src/palbot/tooling/tools.py`、`src/palbot/tooling/tool_context.py`、`src/palbot/tooling/security.py`、`src/palbot/core/agent.py`、`src/palbot/runtime.py`、`src/palbot/tasks/worker_main.py`、`src/palbot/tasks/worker_runtime.py`、`src/palbot/tasks/worker_protocol.py`；必要时仅最小扩充 `src/palbot/media/store.py`、`src/palbot/context/wire.py`。优先复用现有 Inbox/任务路径，具体提示词、任务协调或入口文件确需修改时先在本卡备注写明理由与路径。
- 测试：可新增 `tests/test_browser_mcp.py`，并按实际接线调整 `tests/test_agent.py`、`tests/test_config.py`、`tests/test_runtime.py`、`tests/test_security.py`、`tests/test_v1_worker.py`、`tests/test_worker_tools.py`、`tests/test_wire_multimodal.py`；离线单测不访问真实网络，单独做隔离端到端。
- 文档：`README.md`、`docs/testing.md`、`docs/guide/05-security-and-permissions.md`、`docs/guide/06-background-workflow.md`，可新增 `docs/deployment/browser-setup.md`，以及本卡、`STATE.md`、阶段 A 报告的追加验收记录。其余文件如确有必要先按 AGENTS.md 记录理由。

## 验收标准

- [x] 阶段 A：复现或解释 task-145 失败，实际证据区分标签归属、动作等待、焦点及页面状态，核查官方支持及修复。
- [x] 阶段 A：单 Agent 及三 Agent 各两 tab 常规隐藏页和切应用交互已实测；最小化未验证、网页 popup 归属不稳定，2026-12-01 用户明确接受 V1 降级（不是两项测试通过），按决定 055 保留限制。
- [x] 阶段 A：报告已由 ChatGPT 独立审查，用户批准临时上游补丁、V1 范围及阶段 B；决定 055 与本卡明确生产接线范围。
- [x] 阶段 B：固定包与补丁可复现安装、错误版本拒绝启用、不影响用户全局安装、正式版本替换路径清晰；以最终安装产物重跑三 Agent 各两页至少三轮的点击/输入/表单/导航与焦点实验，不以阶段 A 代替实际集成验收。最小化及 popup 限制如实记录，人工接管和归属不确定的安全停止必须验证。
- [x] 阶段 B：秘书和至少两个 Worker 通过实际 PalBot 工具路径并行操作、独立会话与归属、共享合成登录、人工接管恢复及用户窗口行为符合阶段 A 确认的产品边界。
- [x] 阶段 B：真实 SDK 文本/长输出/图片传递，权限审批、无审批端拒绝、错误/取消/未知结果、单 Agent 异常及资源回收通过定向测试；用户 Chrome 和无关页不被关闭。
- [x] 阶段 B：禁用浏览器时无额外常驻进程且原功能正常；文档完整，记录真实端到端实验、定向测试、隔离全量回归、`uv run python scripts/check_tasks.py`、文档链接与 `git diff --check` 实际结果。

## 不要做的事

不新增通用 MCP 平台、其他 MCP 服务、浏览器池、Cookie 同步、标签归属表、自定义 Extension 或浏览器业务工具封装。不为追求并行或视觉效果掩盖点击失败，不在生产中默认绕过 actionability 或注入任意 JS。不用全 Agent 生命周期锁解决局部交互冲突，不在模型推理、用户授权等待期间持有 UI 锁。不操作真实账号或安装到用户日常 Profile（需另获明确授权），不泄露 token/凭据，不杀用户 Chrome；保护原 checkout 未提交修改，优先独立 worktree。阶段 A 未过或未完成设计审查，不进入阶段 B。

## 备注

2026-11-30：用户委托下一步推进。ChatGPT 已核对 task-145 的报告和官方后台用例，认可 stdio + Extension 选型；默认可视，用户自主最小化，避免持续抢焦点是用户新确认的产品需求。现阶段不预设失败根因、不预选全局锁；先通过小规模针对性实测。阶段 B 具体设计、文件清单与实施批准仍待阶段 A 审查。

2026-12-01 阶段 A 实验结束，[可靠性报告与推荐](../research/palbot-browser-interaction-reliability.md)待 ChatGPT 独立复审。原版三轮复现后台 0/3、默认模式 1/3。官方草案恢复隐藏页的动画帧和可信输入，三 Agent 双页在隐藏标签和切应用状态各三轮 18/18，定向官方测试 2/2。正式版本仍缺修复，后台网页弹出标签的归属和焦点不稳定，当前环境未确认真实最小化。第二项验收保持未通过，阶段 B 等正式方案、复审和用户批准。

验收检查覆盖 145 张卡与 STATE.md 一致性、新增或变更的 6 个本地链接及 Git diff 空白检查。已清理实验进程、临时 Profile 和授权材料。

2026-12-01 ChatGPT 独立复审核对 main `ad60bef`、完整报告、微软 Issue #44096 / PR #44101 的实际 diff 和状态，认可根因及主路线。用户明确接受固定官方包加原始临时补丁、popup 人工接管与最小化暂不保证，并授权实施。按[决定 055](../decisions/055-浏览器V1接入.md)解除阻塞，状态回到 todo 供 Codex 认领。原始实验结果不改写；不再等待上游发布，不重复阶段 A 的全量调查，但最终安装与真实 PalBot 接线必须验收。仍未获日常真实 Profile 测试授权。

阶段 B 认领。新增 `scripts/setup_browser_mcp.py` 和 `scripts/browser_mcp/package-lock.json`、`scripts/browser_mcp/package.json` 固定官方安装产物；原 PR 的单条运行时改动由安装脚本应用并校验。新增浏览器专用 SDK 适配和隔离联机验收脚本 `scripts/verify_browser_mcp.py`，供重跑真实 Chrome 与 PalBot 工具路径。运行和测试文件沿用本卡范围。

补列 `src/palbot/tasks/task_notifications.py`，只传递 Runtime 的浏览器配置及审批回调到既有 Worker 监督席位。补列 `src/palbot/channels/tui.py`、`src/palbot/channels/telegram.py` 和 `config.example.toml`，使现有审批界面明确浏览器单次授权，并提供默认关闭的配置示例。

2026-12-01 阶段 B 完成，[集成验收记录](../research/palbot-browser-interaction-reliability.md#2026-12-01-阶段-b-集成验收)待 ChatGPT 独立复审。正式安装产物在真实 Chrome for Testing 上通过三路三轮共 18 页实际工具链交互，9 张截图通过 Responses 输入校验，确认长快照 1,000 字符预览、共享合成登录、用户窗口焦点、人工接管、弹出页暂停、单连接断开、已派发调用取消及 Node 回收。错误安装版本被拒绝。定向既有链路 249 项、浏览器定向 13 项、最终隔离全量 1,127 项通过，只有 6 条已有 Telegram SDK 弃用提示。任务一致性、更新文档链接、Ruff、diff 检查、离线 sdist/wheel 构建通过。实验 Profile、模拟钥匙串、临时授权和进程均已清理。
