# Playwright Extension 交互可靠性实测

2026-11-30 至 2026-12-01 · [task-146 阶段 A](../tasks/task-146.md) · PalBot 基线 `0cafe243b07e9f9d2a2e69298963c2801bee5f5b`。供独立复审。

**task-145 的两组失败复现了同一个问题。** 官方 MCP 连接现有 Chrome 时使用 `noDefaults`，连带跳过了 Playwright 在自管 Chromium 中启用的焦点仿真。隐藏标签不再产出动画帧，普通点击卡在元素稳定性检查，鼠标输入尚未派发。默认模式只把一个标签留在活动状态，另外两个会话依然操作隐藏标签。微软的草案修复让三条独立会话在同一个可视浏览器并行完成交互，并在用户切换到另一应用时保留其焦点。[上游 issue #44096](https://github.com/microsoft/playwright/issues/44096) · [上游草案 #44101](https://github.com/microsoft/playwright/pull/44101)

**建议保留每 Agent 独立 stdio MCP + 官方 Extension，采用包含上游修复的正式版本后再验收。** 可视 Chrome 初次展示后，用官方 `--background` 保留用户焦点。阶段 A 记录为阻塞，正式 MCP 尚未包含点击修复，后台网页弹出标签的归属仍不可靠，最小化也缺少系统状态确认。

## 版本与源码证据

- 回放使用官方 `@playwright/mcp@0.0.86` 发布提交 `2337aff0213d28db41d3e3daf48cee19b3d0bd82`，依赖 `playwright-core@1.66.0-alpha-2026-11-18`，核心提交 `8124fc39233c4c349b9dbebd4abc4103738eae81`。扩展是 Chrome Web Store 0.6.0，CRX 摘要仍为 `843be64a74cdc0ca24138499ab6ce9cd028877bcb5eaa57433c8036437cf5c6c`，对照源码 `51d5cd20bb1654713353bf40c674533227d7e22b`。MCP 使用 Node 26.9.0、Python MCP SDK 2.3.0，独立观察端为 Python 3.11.16 与 Playwright Python 1.65.0。主实验浏览器为 macOS 27.0.1 / Apple Silicon 下的 Chrome for Testing 159.0.8154.6。原始 Profile 为隔离目录，连接和网站数据均由本轮生成。[锁定核心](https://github.com/microsoft/playwright/tree/8124fc39233c4c349b9dbebd4abc4103738eae81) · [Extension 版本](https://github.com/microsoft/playwright/commit/51d5cd20bb1654713353bf40c674533227d7e22b) · [task-145 版本账本](palbot-playwright-extension.md#证据和版本)
- 发布包对照仅在临时副本的 `BrowserModel._attachTab` 中应用微软草案提交 `4e325fd97cbedbd3599a8eb2d9ab60987283b4bc` 的一条运行时改动。官方扩展和 MCP 业务工具全部原样使用。另将同一上游补丁完整应用到锁定核心源码副本，构建后运行官方回归。2026-12-01 核对 npm `latest` 仍为 0.0.86。官方仓 main `f0d64ab8bfb9f6854bb26766d7b6d1beae705f0c` 的 relay 已移到 `server/chromium/crExtensionBrowserModel.ts:214–234`，其中仍无这条命令。工厂仍保留 `noDefaults`，草案在核对时仍标为 Draft。[草案 diff](https://github.com/microsoft/playwright/pull/44101/files) · [官方 main 当时的 attach 源码](https://github.com/microsoft/playwright/blob/f0d64ab8bfb9f6854bb26766d7b6d1beae705f0c/packages/playwright-core/src/server/chromium/crExtensionBrowserModel.ts#L214-L234)

| 源码事实 | 对应本轮观察 |
| --- | --- |
| `tools/mcp/extensionContextFactory.ts:31–50` 以 `noDefaults: true` 附加用户 Profile。 `server/chromium/crPage.ts:545–559` 在默认 Context 跳过 `Emulation.setFocusEmulationEnabled`，同时保护已有浏览器设置，不能为修复单项默认动作而将整个 `noDefaults` 关闭。 | 独立观察端也选择 `no_defaults=True`，避免探针自身开启全局的页面焦点仿真。 |
| `server/dom.ts:420–467` 在发送指针事件前检查可见、可用和稳定性。 `packages/injected/src/injectedScript.ts:695–765` 用 `requestAnimationFrame` 连续采样元素矩形。通过后才走 `server/chromium/crInput.ts` 的 `Input.dispatchMouseEvent`。 | 基线失败页两帧观察间的 `requestAnimationFrame` 增量为 0，错误停在稳定性等待，事件计数保持为 0。独立快照正常，元素 ref 对应正确的会话页。 |
| `tools/backend/context.ts:215–224` 会在显式 `select` 时发 `Page.bringToFront`；`tools/mcp/browserModel.ts:101–126` 在 `--background` 时吞掉该命令和 `Target.activateTarget`，并建非活动标签。扩展 `connectionBroker.ts:114–126` 默认连接时会激活标签并聚焦窗口。 | 选页决定 MCP 当前操作页。这个状态、Chrome 活动标签和 macOS 前台应用可以各自不同。 |
| 草案在完成 `chrome.debugger.attach` 后，仅为所拥有的目标启用焦点仿真。Chromium 两个实验版本的 `EmulationHandler::SetFocusEmulationEnabled` 调用 renderer emulation 并持有 `IncrementCapturerCount`，使用 `stay_hidden=false`、`stay_awake=false`。 | 修复后，浏览器 Tab Strip 仍显示用户页处于活动状态，目标页自己的 `document.visibilityState` 可为 `visible`，`hasFocus()` 可为 true，动画帧恢复。真实前台状态应观察 Chrome 原生标签 API 和 macOS 前台应用，不能凭页面 DOM 焦点判断。 |

Playwright core 路径以 `packages/playwright-core/src/` 为根。修复保留点击的动作检查。页面可见性语义和渲染工作量确实会改变，日常运行适合沿用按需启动和回收。[点击稳定性实现](https://github.com/microsoft/playwright/blob/8124fc39233c4c349b9dbebd4abc4103738eae81/packages/injected/src/injectedScript.ts#L695-L765) · [Chromium 159 焦点仿真实现](https://chromium.googlesource.com/chromium/src/+/refs/tags/159.0.8154.6/content/browser/devtools/protocol/emulation_handler.cc#1051)

## 基线复现

独立 Chrome 实验窗口始终使用合成站点。每次读取 MCP 快照并从本页取 ref，然后用正常的 `browser_click`。观察端在操作前后读取合成页面的动画帧、点击计数和 URL，同时读取 Chrome 的活动标签信息。默认点击上限 3,200 ms。task-145 已分别测过 stdio/HTTP，两个传输共用此 relay，本轮复现只走已选定的 stdio。

| 条件 | 轮次与结果 | 页面和延迟 |
| --- | --- | --- |
| 一条连接一页，目标活动 | 1/1 | `visible`，42 帧，计数 0→1，约 652 ms。 |
| 一条连接一页，目标隐藏 | 0/1 | 0 帧，计数 0→0，约 3.30 s 稳定性等待超时。 |
| 一条连接两页，`--background` 下显式 select 隐藏页 | 0/1 | 选中了正确 MCP 页，Chrome 活动标签仍是用户页。0 帧，计数 0→0，约 3.25 s 超时。 |
| 三条连接，`--background` | 0/3、0/3、0/3 | 九页全部 `hidden`，等待期间各 0 帧，所有计数为 0。用户原标签始终保持活动。 |
| 三条连接，默认模式 | 1/3、1/3、1/3 | 胜出标签顺序为 C、A、A，三次均是 Chrome 当时的活动标签，计数各变为 1，调用约 590–606 ms。其余六个隐藏页各 0 帧，计数为 0。 |

一条典型失败记录为 `before.visibility=hidden, delta.frames=0, before.count=0, after.count=0, error="waiting for element to be visible, enabled and stable"`。每轮会话都能正确拿到各自的页面。另在原版做一次串行 `select → snapshot → click` 对照。默认模式为 3/3，通过时逐个切换活动标签，点击 591–620 ms。带 `--background` 时仍为 0/3，维持用户标签。因此简单串行只对真实活动页轮换有效，用户正在浏览时仍会改动活动页。草案恢复了每页渲染，常规交互无需互斥。

## 草案修复后的实际交互

全流程每轮三个客户端，每人两页。先用官方 `browser_tabs(select)` 选页，抓新 snapshot，再依次点击计数、逐键输入、填充第二字段、点入该字段、按 Enter。每页必须计数、Enter 和表单各发生一次，字段值与各自的标签名相符，并收到多个 `isTrusted` 输入事件。每个 Agent 自己调用有序，三个 Agent 同时进行，无跨 Agent 锁。Chrome 原生 `tabs.query` 核对活动标签，macOS 的 `NSWorkspace.didActivateApplicationNotification` 核对焦点变化，仅记录隔离浏览器与测试应用的进程匹配。

| 可视窗口状态 | 成功页 / 测试页 | 焦点观察 |
| --- | --- | --- |
| Chrome 当前应用，活动页是用户原实验页 | 6/6、6/6、6/6 | 用户页持续活动，各轮 Chrome 自身新增激活事件 0。 |
| 移动且缩小隔离窗口 | 6/6 | 移动后继续完成六页，用户页保持活动。 |
| 用户切到另一个可视 Mac 测试应用 | 6/6、6/6、6/6 | 测试应用一直是前台，Chrome 新增激活事件 0。 |
| Chrome 保持普通窗口状态的一轮额外对照 | 6/6 | 用户页保持活动。该轮不计为最小化或真实恢复后的通过。 |

各连接只列出自己的标签，原用户实验页未被点击或提交。单页、同连接两页的隐藏标签对照也各 1/1，耗时约 612 和 632 ms。全流程从选页至表单回读，包含多次快照。隐藏标签 18 页中位数 2.58 s，切换应用 18 页中位数 2.61 s。其他应用是同一桌面上的小窗口，完全遮挡和跨 macOS 桌面尚未验证。动作检查也有反例。每帧来回移动的按钮在 195 个动画帧中从未收到点击，约 3.28 s 后仍报告稳定性超时。

另做两轮三 Agent 的对话框和导航测试，分别处于源标签隐藏、切到其他应用。第一遍的独立 Playwright 观察端未注册 `dialog` 监听，MCP 后续处理提示没有打开的模态。Playwright 会自动 dismiss 未有人处理的对话框。为观察端加只记录类型的被动监听后，六页的 `alert` 与 `confirm` 均由 MCP 报告并确认，合成站点记录六次 `confirm=true`。同六页随后经链接导航至各自 URL，6/6。单 Agent 活动页上的点击、两种对话框、弹出页及真实导航完整通过。[Playwright 对话框规则](https://playwright.dev/python/docs/dialogs)

**网页触发的新标签仍有独立缺口。** 一次扩展测试中，事件后的 MCP 列表出现另一合成页的弹出标签名。之后去掉对话框，单独测试后台 `window.open`，一个 Agent 1 次、三个 Agent 各 3 轮，共打开 10 页。Chrome 前台由测试应用切回 Chrome 共 4 次，每轮一次，10 个新页均未出现在发起会话的 MCP 列表。Chrome `tabs.onCreated` 上报的 `openerTabId` 指向原来活动的用户实验页或另一弹出页。浏览器 UI 却仍把这些页显示在对应标签组。活动页正对照 1/1，Chrome 上报实际发起页，MCP 能看到弹出页。 `packages/extension/src/tabRegistry.ts:106–110` 根据 Chrome 的 opener 查找归属，`tabGroupManager.ts:121–146` 的分组显示与 registry 归属存在不同事件路径。判断是 Chrome 对后台创建页报告的 opener 与脚本源不一致，单独修复动作等待不会消除这类缺口。实验未对错误归属页执行业务动作。[官方归属代码](https://github.com/microsoft/playwright/blob/51d5cd20bb1654713353bf40c674533227d7e22b/packages/extension/src/tabRegistry.ts#L106-L110) · [官方活动页 popup 用例](https://github.com/microsoft/playwright/blob/8124fc39233c4c349b9dbebd4abc4103738eae81/tests/extension/tab-management.spec.ts#L50-L69)

在完整构建的核心源码候选中，官方“保留已有媒体仿真且可点隐藏页”及“后台不主动展示标签”两项均通过（6.1 s）。后者只覆盖官方导航、快照与选页的前台行为。[上游测试变更](https://github.com/microsoft/playwright/pull/44101/files)

### 最小化测试与结论边界

实验使用独立浏览器所有者通过 CDP 请求 `Browser.setWindowBounds`，用扩展窗口 API 复核，并用 macOS 屏幕窗口列表比对独立 Chrome 进程。三次三会话尝试和无 MCP 对照均仍报告 `normal`，无 MCP 对照的原窗口仍在屏幕列表。使用真实实验窗口的标题栏按钮、窗口菜单与快捷键再试，之后以独立 CDP 读回仍是 `normal`。移动实验窗口到主屏范围后再次尝试也没有取得已最小化的状态。因此本轮无法判定最小化后能否继续交互。Chrome 窗口正常但标签隐藏、Chrome 应用失去焦点、Chrome 窗口真最小化是三个独立验收状态。

普通 Google Chrome 158.0.8127.38 也以独立 Profile 试启动。其解包扩展启动参数未使 0.6.0 加载，符合 Playwright 文档所述品牌 Chrome 移除了此加载方式。常规 Chrome 的商店安装路径和窗口最小化需在后续经授权用独立 Profile 验收。既有日常 Profile 未参与。[Chrome 扩展实验指南](https://playwright.dev/docs/chrome-extensions)

## 接入建议与放行条件

- **工作方式。** 默认可视，启动时展示已获授权的 Chrome 工作窗口。初次展示是一次显式的工作入口动作，后续交互都用官方 `--background`，允许用户自行移动窗口、切软件或尝试最小化。用户原窗口已在前台时无须切回来。首次展示后常规工具调用保持焦点不变，登录或授权时通过官方 Manage clients 引导用户接手。MCP 当前无可对 `--background` 单次覆盖的工具参数，首次展示和人工接管留给产品的显式用户动作。
- **前置条件。** 用包含点击修复的正式 MCP 和匹配的商店扩展，在普通 Chrome 隔离 Profile 重跑。最小化时要求窗口管理器和 Chrome 确认窗口状态，并核验操作及恢复。对网页新开页独立验收归属与焦点。关注官方可用的修复和最新组合，避免派生扩展或长期维护临时补丁。正式验收通过后，再申请在用户允许的真实 Profile 和非敏感网站做小规模操作验收。
- **最小 PalBot 接线。** `src/palbot/config.py` 定义可关闭且版本固定的浏览器设置，`src/palbot/runtime.py` 管理秘书所用浏览器连接的生命周期。 `src/palbot/tooling/tools.py` 提供经过批准的官方 `tools/list` 子集并关闭 WebMCP，`src/palbot/core/agent.py::run_tool` 复用现有会话取消与文本预算。 `src/palbot/tasks/worker_main.py`、`worker_runtime.py`、`worker_protocol.py` 补齐可信 Worker 路由、结果和浏览器会话生命周期。各 Agent 按需建立自己的官方 stdio Client，回合内顺序执行该连接的工具，多个会话并行。权限复用 `src/palbot/tooling/security.py`，截图沿用 `src/palbot/media/store.py` 与 `src/palbot/context/wire.py`。借现有 Inbox/Worker 续做承接人工登录，连接或操作异常后先观察再决定下一步。实现文件清单和决定文件待阶段审查确定。[task-145 初始接线审计](palbot-playwright-extension.md#palbot-第一版边界)
- **验收安排。** 跑三个 Agent 各两页三轮，验证正式包的页面状态、焦点、变动窗口、最小化和恢复，覆盖真实点击、输入、表单、导航、弹窗和对话框。再走实际秘书/Worker 工具链，在 `tests/test_agent.py`、`tests/test_v1_worker.py`、`tests/test_worker_tools.py`、`tests/test_wire_multimodal.py` 对接相关行为，覆盖关闭和取消、用户接管、权限、长文本、截图和禁用模式，最后跑卡片要求的隔离全量。若正式版本仍受限，可由用户决定是否接受切应用和移窗、最小化时暂停、弹出页由用户明确接管的范围。

复审重点为正式修复的版本条件、后台弹出页的归属和焦点，以及真实最小化的验收标准。阶段 B 待这些条件及用户批准。

## 复现要点

1. 安装上文锁定的 npm 和 Python 包，在临时 Chrome for Testing Profile 加载同摘要的商店扩展包。从扩展 Manage 页面读取实验 token，仅放子进程环境。原样发布包和临时修复副本共用一套浏览器、扩展、MCP 参数及合成站点。复现实验修复只应用官方 PR 的 `BrowserModel._attachTab` 变更，保留所有 `noDefaults` 逻辑。
2. 回环站点为每个 URL 提供命名标题、独立计数按钮、两个文本字段、带 Enter 的表单、普通链接，以及可触发 alert 和 `window.open` 的按钮。页面以 `requestAnimationFrame`、原生 `isTrusted` 及逐页状态作为独立证据。另保留一个未分配给任何客户端的用户实验页。监测端只读实验页面状态和 Chrome 原生焦点信息。
3. Python MCP SDK 逐 Agent 建立 `Client(StdioServerParameters(...))`，传 `--extension --no-webmcp --profile-dir-name Default --timeout-action 3200`，按组加 `--background`。用唯一标签页标题和组名验证归属。显式选页后重取快照。点击超时时先复查同页计数及是否收到事件。切软件用一次独立 Mac 测试应用激活，之后记录系统前台转移。
4. 上游回归在隔离目录对固定源提交应用官方 PR diff，运行 `npm ci --ignore-scripts --no-audit --no-fund`、`npm run build`，再运行 `npm run test-extension -- extension.spec.ts --grep 'client does not reset the emulation|background does not show' --workers=1`。所有 Profile 和输出位于私有实验目录。

## 2026-12-01 阶段 B 集成验收

实施基线为 PalBot `7818cbb`，按[决定 055](../decisions/055-浏览器V1接入.md)使用锁定发布包与上游 PR #44101 的运行时修改。正式安装脚本通过 npm lock 构建独立安装，原始核心 SHA-256 为 `ca14765f60a3bb3976ccd698f2d5dccf440fcec74c1ca0a1d12f637abea48194`，补丁后为 `aec7d641d27ef32a41ba5386d2d5c54357141bc22bf675354f9451926d856e16`。重复安装验证成功。修改 MCP 版本号的隔离副本被拒绝。

从这一安装产物启动真实 Chrome for Testing 159.0.8154.6、商店 Extension 0.6.0 与 Python MCP SDK 2.3.0。测试使用临时 Chrome Profile 和模拟钥匙串。模型响应由假客户端提供，秘书 Runtime 和 Worker 子进程走实际 PalBot 工具注册、执行、审批、历史和 Responses 输入。站点只在回环地址提供合成数据。运行方式见[浏览器联机验收](../testing.md#浏览器联机验收)。

| 实测项目 | 集成结果 |
| --- | --- |
| 三路三轮，每路两页 | 每轮 6/6，合计 18 页。逐页验证真实可信点击、按键、表单数据和页面 URL，使用同一合成登录状态。每轮原用户标签仍活动且无业务动作，另一个 macOS 测试应用保持前台。 |
| 审批和输出 | 每轮从既有审批入口批准 18 次操作，共 54 次。9 张截图以本地引用写入会话，实际 Responses 输入展开为图片。长快照在 PalBot 产生 1,000 字符预览并保留全文。未知标签索引被拒绝。 |
| 人工接管、对话框与弹出页 | 从官方 Allow 选页验证合成登录。同一页人工导航后，目标状态变化触发暂停。再次授权灰色组后重新观察到预期 URL。真实对话框经工具确认。可见的 popup 被识别后暂停，其页面计数保持为 0。 |
| 异常与回收 | 一条真实待处理导航中终止其 Node，PalBot 返回结果未知，旁路会话与 Chrome 继续使用。另一待处理导航被取消后，其 Node 回收。各班次退出与秘书关闭后，受管 MCP Node 数为 0，Chrome 仍可用。 |

正式 Chrome 的日常 Profile 未参与验收。页面弹出页可能对相应 MCP 连接不可见，真实最小化后的交互仍按阶段 A 已批准的边界处理。扩展与正式包的替换条件见[安装说明](../deployment/browser-setup.md#当前版本与替换条件)。
