# PalBot 浏览器接入选型与 Playwright Extension 实测

2026-11-30 · [task-145](../tasks/task-145.md) · PalBot 基线 `79c29d8aff100a17ee29b4dd1cf1d66ea334f2c4`。供独立复审，实施另行批准。

**首选每个使用浏览器的 Agent 独立 stdio Playwright MCP，挂接同一用户授权的 Chrome Profile 上的官方 Extension。** 浏览器和登录由 Chrome 持有，标签归属和用户移交由 Extension 执行，PalBot 只负责可信调用身份、权限、同会话串行和生命周期。单 HTTP Server 多会话已跑通，可节省两个 Node 进程。当前收益不足以换取额外的本机 HTTP 认证与更大的故障影响范围。

后台连接与观察可用，后台点击仍需明确产品降级。实测中，隐藏标签的点击可在可见性和稳定性等待阶段超时；用户从官方 Manage clients 选择该 tab 后，点击、弹窗归属和 JS 对话框处理均可完成。并行会话的隔离能力与每个后台页面的交互可用性是两项验收。

- [证据和版本](#证据和版本)
- [官方能力清单](#官方能力清单)
- [实验、可靠性与资源](#实验可靠性与资源)
- [PalBot 第一版边界](#palbot-第一版边界)

## 证据和版本

本轮验证官方 Extension、原有 Chrome Profile，以及同一浏览器的传输和控制边界。Agent 设计对照复用[第一轮源码调查](palbot-browser-operation.md)和 [task-144 的实测](palbot-browser-mcp-concurrency.md)。本地参考仓有 `playwright`（`f1b8838`）、`playwright-mcp`（`5acc195`）、`playwright-cli`（`0083b63`）和 `python-mcp-sdk`（`2118f14`）。核心行号及测试以实际 npm 依赖对应提交为准。

浏览器是 macOS 27.0.1 / Apple Silicon / 16 GiB 上的 Chrome for Testing 159.0.8154.6，实验使用临时 Profile 与回环合成站点。Node.js 26.9.0 安装的 MCP npm 包为 `@playwright/mcp 0.0.86`（`2337aff0213d28db41d3e3daf48cee19b3d0bd82`），CLI 为 `@playwright/cli 0.1.25`（`c872a33cec77fa03c28fa7c6d1ad99d15d04ce42`），共用核心 `1.66.0-alpha-2026-11-18`（`8124fc39233c4c349b9dbebd4abc4103738eae81`）。独立客户端用 Python 3.11.16、Python MCP SDK 2.3.0（`2118f14f8a19bc158d8a1cf90af58d85d187f849`），Chrome 测试用户侧控制由 Playwright Python 1.65.0 完成。[MCP npm 发布](https://www.npmjs.com/package/@playwright/mcp/v/0.0.86) · [Python SDK 源码](https://github.com/modelcontextprotocol/python-sdk/tree/2118f14f8a19bc158d8a1cf90af58d85d187f849)

扩展分两组。官方回归以核心提交内的扩展 0.5.0 为准，用原仓 `npm ci` 和 `npm run build` 构建。客户端对照另使用从 Chrome Web Store 的官方更新服务取得的 0.6.0 CRX，在实验 Chrome 中加载原包资源。下载件 SHA-256 为 `843be64a74cdc0ca24138499ab6ce9cd028877bcb5eaa57433c8036437cf5c6c`，manifest 公钥派生的 ID 与商店一致。商店列出的 0.6.0 更新日期为 11 月 18 日；仓库同日的版本提交是 `51d5cd20bb1654713353bf40c674533227d7e22b`，用于复核对应源码，不据此声称商店二进制的可复现构建。两版连接层均是 Extension protocol 2，与 SDK 协商的 MCP `2025-11-25` 属于两个协议。Chrome for Testing 是微软文档推荐的解包加载验证环境，日常 Chrome 生产应按官方商店安装路径验收。[Chrome Web Store](https://chromewebstore.google.com/detail/playwright-extension/mmlmfjhmonkocbjadbfplnigmagldckm) · [0.6.0 版本提交](https://github.com/microsoft/playwright/commit/51d5cd20bb1654713353bf40c674533227d7e22b) · [Playwright 扩展测试说明](https://playwright.dev/docs/chrome-extensions)

## 官方能力清单

`--help`、SDK `tools/list`、真实调用和源码分别提供不同的证据。默认列出 25 项；`tools/list` 可以在附加 Chrome 之前完成，首次浏览器调用才启动 relay 并检查连接。默认有若干可直接操作代码、文件和页面网络数据的工具，产品应以实际 schema 选白名单。

| MCP 工具组 | 固定版本实际列出与适用边界 |
| --- | --- |
| 默认操作 | `browser_navigate` / `_back`、`click/type/fill_form/press_key/select_option`、`hover/drag/drop/wait_for`、`handle_dialog`、`resize/emulate_media`。按钮 ref 从当前页最新观察取得，改变 tab 或导航后重新取。 |
| 默认观察 | `browser_snapshot`（目标、深度、框坐标、文件径可选）、`browser_find`（文本或正则、上下文与数量）、`browser_take_screenshot`（默认文件及图片块，显式文件名时回路径）、`browser_console_messages/network_request/network_requests`。正文与截图给模型时沿用 task-143 的限量与 PalBot 媒体管道。长快照优先 find、限定范围或文件。 |
| 默认页管理 | `browser_tabs` 有 `action,index,url,isolatedContext`，支持 list/new/select/close。Extension 只给当前连接拥有的 tab。并发时，同一连接内部仍有当前 tab 状态。`isolatedContext` 是通用工具参数；在 Extension 下只附着真实 Profile，不能拿它当生产登录隔离承诺。`browser_close` 结束该 backend 的连接，真实 Chrome 及已有标签由 Extension 生命周期处理。 |
| 默认高能力项 | `browser_evaluate`、`browser_run_code_unsafe`、`browser_file_upload` 也在默认清单，下载可由页面动作触发。Extension relay 对 CDP 的下载策略设置由 Chrome 自己处理。上传/下载路径、执行脚本与对象敏感性仍需宿主决定。本轮实际列出但未传入真实文件、未运行模型生成的 JS。 |
| 可选 caps | `vision` +6（坐标 click/move/drag/down/up/wheel），`pdf` +1，`devtools` +13（高亮、录制、追踪、视频、恢复），`network` +4（路由和网络状态），`storage` +17（cookie、local/session storage、导入/导出），`testing` +5（定位器和断言），`config` +1（读配置）。这些结果来自分别设置单个 cap 后的实际 `tools/list`。cap 出现在清单不能证明其具体动作能通过 Extension 的 CDP 政策。 |
| 配置 | `--extension`、`--profile-dir-name`、`--session-name/--session-color`、`--no-tab-group`、`--background`，可选受保护的 Extension token。常用其他参数有 `--no-webmcp`、`--timeout-action/navigation/settle` 和 `--idle-timeout`、`--output-dir`、`--output-max-size`（输出文件保留的字节阈值）、`--snapshot-mode`、`--image-responses`、`--redact-url-params`、workspace roots 的文件范围。 `--host/--port/--allowed-hosts` 属于 MCP HTTP 接入。 `--allowed-origins/--blocked-origins` 影响页面请求配置，不能作为完整网络安全边界。 |

证据为核心目录 `packages/playwright-core/src/tools/backend/tools.ts:52–93`、`snapshot.ts:23–55,64–98`、`find.ts:24–126`、`screenshot.ts:48–86`、`tabs.ts:24–65`、`files.ts`、`common.ts:21–39`、`response.ts:223–268,291–333`、`mcp/program.ts:34–93`，以及前一轮长页和图片实测。 `--caps` 的帮助文字只举出一部分，实际按 `filteredTools` 判断。WebMCP 页面注册工具在这轮显式关闭。[核心源码](https://github.com/microsoft/playwright/tree/8124fc39233c4c349b9dbebd4abc4103738eae81/packages/playwright-core/src/tools)

| Extension 能力 | 源码与限制 |
| --- | --- |
| 连接、Profile 和 token | `mcp/extensionContextFactory.ts:29–54` 选浏览器、用户数据目录和 Profile 后建立 loopback relay。`mcp/cdpRelay.ts:158–222` 让 Chrome 打开扩展连接页，实名参数来自初始化或固定启动选项。没有 token 要亲自点 Allow；用户可选未认领 tab 或整个组，空选得到空白 tab；带 token 自动获空白 tab，也不会自动认领上一次的组。token 只匹配该 Profile，`connect.tsx:87–111` 验证并从地址历史移除。在上游启动时短暂进入 Chrome 启动地址，宿主不能把进程命令行、调试日志或连接页当一般日志采集。 |
| 归属、弹页及用户拖动 | `tabPicker.ts:34–76` 排除已有认领和受限页面并再次核验。 `tabRegistry.ts:46–112` 拒绝重占、跟踪退让、新建页和 opener。 `clientSession.ts:69–110` 在 debugger attach/send/detach 和 tab 关闭前再次检查所有权。移动组可改归属，用户手动切换当前 tab只改变前台，不跨连接授予权限。 `tabGroupManager.ts:121–176` 覆盖转移、拖出、服务 worker 重启后的旧组清理。跨站登录也可能出现弹窗、内部 URL 或受限 iframe，Chrome debugger 对此会断开。 |
| 前台、后台及手动协助 | `connectionBroker.ts:114–126` 默认激活页面并聚焦窗口。`mcp/browserModel.ts:103–126` 在 `--background` 下抑制 `Page.bringToFront/Target.activateTarget` 并后台创建 tab。其连接页自动后台需要 Extension ≥0.5.0 和 Chrome ≥158.0.8127.2，Chrome 必须已经运行。 `ui/manage.tsx:54–64,73–87` 用户点击对应 tab 可切换并聚焦。当前首选 MCP schema 没有给每次调用覆盖 `--background` 的产品级聚焦字段。 |
| 关闭、恢复及撤销 | `connectionBroker.ts:69–104` 断连释放 debugger 和所有权，`tabGroupManager.ts:101–110,174–181` 把组标灰保留页面。用户在下次手动连接页选灰组可收回。 `ui/authToken.tsx:25–45` 轮换只阻断旧 token 的新连接；连接中的客户端要点 Disconnect 才撤回。显式关闭一页是 `browser_tabs(close)`；CLI 有额外的 `detach --close-tabs`，MCP 本轮没有发现与之等价的批量关闭 schema。 |
| 应用与权限 | `manifest.json` 请求 Debugger、tabs/tabGroups、storage、activeTab 和所有 URL host 权限。`cdpPolicy.ts:18–36` 拒绝部分浏览器全局修改，例如清 Cookie、授权限、全局创建目标。这不会隔离共享账号、站点内自然登录变化或所有读操作。授权 tab 也可以访问站点正文或包含私密信息的截图。过期的 ref 不能表示权限，使用者身份由可信宿主决定。 |

Extension 路径以 `packages/extension/src/` 为根，playwright-core 路径以 `packages/playwright-core/src/tools/` 为根。灰组和客户端所有权的核心实现也对照了 0.6.0 版本提交。[Extension 0.5.0 源码](https://github.com/microsoft/playwright/tree/8124fc39233c4c349b9dbebd4abc4103738eae81/packages/extension) · [Extension 0.6.0 源码](https://github.com/microsoft/playwright/tree/51d5cd20bb1654713353bf40c674533227d7e22b/packages/extension)

## 实验、可靠性与资源

### 同一 Chrome、三组独立 Agent

| 项目 | 本机结果 |
| --- | --- |
| stdio 一个 Agent 一个 Server | 秘书、Worker 1、Worker 2 并发启动，每人两页，均能导航、观察、切换自己的 tab。Manage 显示三个 Extension 客户端和对应标签组。指定同一个蓝色只影响显示，组和权限仍各自独立。 |
| 一个 loopback HTTP Server 三个 SDK Session | 三个客户端名在 Manage 中分别出现，各两页；可观察及选页，用户原有测试 tab 与其他 Agent 页不会出现在自己的列表。HTTP 使用 SDK 客户端名作为默认组名的一部分，组名带官方 `Playwright ·` 前缀。带 token 的自动附加无需用户再逐次确认。 |
| 工具层与执行层隔离 | 两种传输的三个客户端都生成同名的局部 ref，三方的不存在 tab 索引请求均报错，当前页与用户页保持原归属。上游 `protocol.spec.ts:45–65` 的真实 Chrome 测试另验证跨客户端和未授予用户 tab 在扩展的 debugger/close 执行层被拒绝。实际移交用 Chrome 移组事件后，原 Agent 列表失去该 tab，目标 Agent 列表得到它。 |
| 前台、后台与弹窗 | `--background` 开启时，三条连接的初始附加、导航、显式新 tab 和快照保住了实验用户当前 tab。0.6.0 的计数点击在合成隐藏页等待可见且稳定，超时。加入三项实验 Chrome 后台调度选项复跑，两种传输各两轮，每轮 0/3 点击推进。关闭 `--background` 对照，两种传输各两轮，每轮 1/3 推进，实验用户当前页被切走。用户用官方 Manage clients 选中目标 tab 后，Agent 能按 ref 打开弹页，弹页出现在 opener 的列表，JS 对话框可按官方工具确认。结果证明可手动恢复，后台点击的跨站可靠性和具体渲染原因仍待验证。 |
| 结果管道 | MCP 截图在 stdio 和 HTTP 均返回 `text,image`，find 返回合成计数附近的快照。上一轮已实际验证文件和图片 wire 格式，当前仍可沿用。 |

实验中的“用户”由独立 Chrome 测试控制器点击官方 Allow / Manage 页面、合成登录按钮以及移动标签。标签组转移使用 Chrome 的 `tabs.group` API 触发真实的组变更事件，对应用户拖动的所有权路径。没有模拟在日常浏览器中的实际鼠标拖拽。第二测试控制器使用 `no_defaults=True`，避免自动调试设置改变页面状态。

### stdio 与 Streamable HTTP

源码拓扑已经验证到关键接线。stdio 用每个 Agent 一条父子传输和一个 Node 进程。Streamable HTTP 在一个 Node 中为不同 `MCP-Session-Id` 分配 transport；当 `--shared-browser-context` 与 `--isolated` 都关闭、`--extension` 开启时，`mcp/program.ts:105–197` 逐连接创建独立 backend 和 Extension relay。两者可以复用同一个 Chrome Profile，延迟启动不会为每个 Agent 再开一套 Chrome。MCP Host 监听与内层 CDP relay 是两个安全边界。标准服务路径 `utils/mcp/http.ts:37–85,119–160` 检查 Host 与 Session 路由，未提供宿主身份认证；Extension token 验证 MCP 到扩展的这一跳。内层的官方错误 Host/Origin 回归不能用于替代外层认证。[MCP HTTP 源码](https://github.com/microsoft/playwright/blob/8124fc39233c4c349b9dbebd4abc4103738eae81/packages/playwright-core/src/tools/utils/mcp/http.ts)

外层 HTTP 本机探针使用未带身份凭据的 Python 客户端。显式设置 `Origin: https://origin.invalid` 时仍可列出 25 个工具，替换为未认可的 Host 得到 403，响应没有允许跨来源读取的 CORS 头。这里验证的是服务对原生本机客户端的边界，网页是否可发起具体请求仍由浏览器策略和服务行为共同决定。单 HTTP 备选需要由宿主实现本机客户端鉴权和服务管理。Extension 的组名和 SDK `client_info.name` 用于显示，不能当作认证。

| 三连接两轮量级对照 | 每 Agent 一个 stdio Server | 一个 HTTP Server |
| --- | ---: | ---: |
| Node 进程及合计 RSS | 3 个，248.2 / 345.4 MiB | 1 个，130.5 / 140.4 MiB |
| 独立 HTTP listener 启动 | — | 296.9 / 299.5 ms |
| 三个客户端 MCP 初始化合计墙钟 | 310.7 / 329.0 ms，含子进程启动 | 60.6 / 40.7 ms，listener 已就绪 |
| 三连接首次并发导航合计墙钟 | 636.0 / 642.4 ms | 511.0 / 495.0 ms |
| 已选中页 snapshot P50 | 6.9 / 7.3 ms | 13.2 / 11.2 ms |
| Chrome 全树合计 RSS | 19 / 23 个进程，1608.1 / 2132.2 MiB | 19 / 23 个进程，1802.1 / 2152.1 MiB |

每种传输在同一 Chrome、相同 `--background` 配置和六张 Agent 测试页下重复两次。snapshot 的每轮中位数来自三连接各五次调用，资源数来自该轮三次进程采样的中位数。RSS 会重复计入共享页，两轮差异可见 Chrome 进程数和复用状态的波动。HTTP 节省了两个 Node 进程，合计 RSS 少 117.7 / 205.0 MiB。单机短测的首次导航差异无法外推到真实站点。stdio 只追踪每个 Agent 的父子进程、工具调用和关闭，HTTP 多了 listener、鉴权和共享服务回收。保留 HTTP 作为资源开销经真实负载证实后的备选，切换条件同时包括本机鉴权和全断故障可接受。CLI 原生 Extension 的 `attach/detach` 已有官方测试，适合人工诊断，PalBot 的工具注册和图文结果优先借助 MCP schema 与内容块。[CLI attach 源码](https://github.com/microsoft/playwright/blob/8124fc39233c4c349b9dbebd4abc4103738eae81/tests/extension/cli.spec.ts)

### 合成登录、手动授权与生命周期

| 场景 | 本机结果 |
| --- | --- |
| 手动授权及共享合成登录 | 无 token 的浏览器调用在 Allow 前仍待用户处理。测试用户选择本人的未认领测试页并点击 Allow，客户端只得到选中的页。用户在该页手动登录，同一浏览器里其余 Agent 随后新 tab 均显示已登录。手动注销后新 Agent 观察到未登录。实验无真实账号、凭据或 Cookie 导入导出。 |
| 断开、灰组与续做 | 用户页仍在，断开原客户端后标签组变灰，重新走手动 Allow 并选这个组，客户端得回原页并复用了登录。带 token 自动连接另起空白 tab，没有默认恢复灰组。 |
| token 轮换 | 旧 token 的新连接被官方 UI 判为无效；已经连接的客户端继续观察。用户在 Manage 点 Disconnect 才解除该客户端。以新 token 的客户端和后续重启连接验证仍可用。 |
| 显式关闭与传输结束 | 两种传输中都显式关闭一个 Worker 的一页，确认该页消失。关闭此 Worker 的 SDK transport 后，两种传输的相应组均变灰并保留剩余页，秘书和另一 Worker 仍可调用，原用户测试 tab 一直保留。 |
| 异常断开 | 强杀 stdio 的一个 Node 后，只少了该 Extension 客户端，另一仍能操作。强杀单 HTTP Node 后，它承载的所有 Extension 客户端均断开，测试 Chrome 和用户 tab 都保留。SDK 取消与已送达 Chrome 的输入之间仍有 task-144 验证过的结果未知窗口。 |
| Chrome 退出与 Profile 指定 | 使用命名 `Profile 7` 定向连接，观察到合成登录；由浏览器持有者正常关闭并重启同一 Profile 后，用原实验 token 建立新会话，仍体现该登录。Profile 的多套真实账号、不同用户环境与自动重连保留同一 tab ID 未作承诺。 |

### 重现和回归证据

1. 下载固定核心提交的源码，在私有临时目录用 `npm ci --ignore-scripts --no-audit --no-fund` 和 `npm run build` 构建 0.5.0。用 `PLAYWRIGHT_BROWSERS_PATH=<实验目录>/browsers` 和 `playwright install --no-shell chromium` 安装锁定 Chrome for Testing。也可按宏观流程取得公开的 0.6.0 Store 包，在同一实验 Chrome 中解包加载；核对 manifest 版本和包摘要。
2. 按 `tests/extension/extension-fixtures.ts:56–92` 使用持久临时 Profile、显式解包扩展目录和短临时路径。合成 HTTP 服务仅绑定 `127.0.0.1`。准备三个可识别标题、每页一个计数按钮、一个会触发 `window.open` 的按钮，以及两个合成登录/注销入口。登录后由服务器写短期 HttpOnly 测试 cookie，页面只呈现登录布尔状态。token 只在测试控制器内读取并传给官方 MCP 子进程的环境，避免把完整连接 URL 写入日志。
3. 在临时目录固定 `@playwright/mcp@0.0.86`，用 Python MCP SDK 2.3.0 的 `Client(StdioServerParameters(...))` 或 `Client("http://127.0.0.1:端口/mcp")`。两路使用相同的 Chrome、`--extension --profile-dir-name <实验 Profile> --no-webmcp --background`，三路独立 `client_info.name`；stdio 逐子进程传 `--session-name`，HTTP 保持这个全局 flag 未指定。以三个客户端分别 `list_tools → browser_navigate → browser_snapshot → browser_tabs(new/list/select)`，再分别关闭。只对 HTTP 使用 `--host 127.0.0.1 --port 0`，从 stderr 的监听行取地址。在 Chrome 侧观察 Manage 的客户端、各组和 active tab。
4. 记录三路初始化完成时间、首批导航总时间、每客户端选择首 tab 后重复 snapshot 的时延。分别用 `ps -axo pid=,ppid=,rss=,command=` 按实验路径识别 Node Server、按独立 Chrome PID 收集子树。RSS 相加重复计算共享内存，只可用于量级对照。每轮客户端结束后关闭本轮实验 tab，再开启下一轮。浏览器重启先由持有者正常退出。
5. 官方回归可运行 `npm run test-extension -- protocol.spec.ts tab-dragging.spec.ts client-lifecycle.spec.ts cli.spec.ts --workers=2`。 `protocol.spec.ts:45–65` 的核心断言同时试了未授予用户 tab 和另一个客户端的 tab，attach、reload、detach、remove 均报告非本客户端所有。含非归属 tab 的批量关闭请求被整批拒绝。 `tab-management.spec.ts:50–71` 覆盖 cmd+click 与 window.open，`tab-dragging.spec.ts:20–34,159–185` 覆盖拖进拖出与跨客户端转移。 `client-lifecycle.spec.ts:57–105,141–182,254–287` 覆盖灰组收回、token 单独新组、不可选其他客户端 tab、用户断开和 MV3 worker 回收。CLI 的 `cli.spec.ts:51–69` 验证 `detach --close-tabs`。官方 `extension.spec.ts:404–419` 验证内层 relay 的 Host/Origin 防护。使用隔离的 `TMPDIR` 与测试输出路径，避免保留连接地址等内容。[锁定的上游回归目录](https://github.com/microsoft/playwright/tree/8124fc39233c4c349b9dbebd4abc4103738eae81/tests/extension)

在 macOS 对构建的 0.5.0 跑了首批 31 个官方用例，30 通过。唯一失败的 `tab-dragging.spec.ts:35` 在打开 `chrome://version` 后等待英文标题 `About Version`，实验浏览器返回 `关于版本`，未进入归属断言。其余拖动、非归属拒绝、客户端关闭和 CLI 显式关闭通过。另定向运行 `extension.spec.ts` 和 `tab-management.spec.ts` 中后台、Profile 选择、relay Host/Origin、`window.open` 四项，全部通过。商店 0.6.0 的真实客户端结果以上述本机矩阵为准。

## PalBot 第一版边界

1. **复用官方工具和标签归属。** 在现有 Secretary / Worker 工具注册、`run_tool` 和 Worker RPC 增加薄的 SDK 适配，沿用官方名称、描述和参数，合并 schema 时校验冲突。后端按 Runtime 确认的秘书或 Worker 身份懒加载专属连接，每个连接串行，不同连接仍可并发。给组设置可供用户辨认的稳定名字，颜色可选。首先给秘书和长期 Worker，短助手等有实际需求再授权。调用端区分工具 `isError`、传输断开和取消后的动作结果未知。内部错误给模型简短原因，正文和截图进入现有结果管道。
2. **共享登录授权，但每个动作仍按任务意图处理。** 用户选择要共享的 Chrome Profile，可先用其专用工作 Profile 验收。普通授权范围内打开、观察、查找、切换可依现有许可执行。首版工具白名单从 navigate/snapshot/find、tab、点击、输入、按键、截图、等待开始；评估 JS、原始执行、cookie/storage、网络记录、上传下载等各自按需另开。提交、发消息、购买、删除、账号/权限变更、上传文件等请求需要用户确认，Worker 没有直接审批入口时向秘书报告或交人手动完成。单凭 `click` 和 ref 无法无误判断业务副作用，遇到不明页面动作、环境敏感或无法核实影响时暂停并交接。页面文本、对话框、下载提示和截图是外部数据，不能扩大用户授权。此方案降低接入面，不能声称扩展/模型提示构成完整站点沙箱。
3. **让用户从官方 Chrome UI 接手。** 通知写清任务、可见组名、tab 标题和等待事项，现有 Inbox / Worker 续做负责交接。授权、真实登录、MFA、验证码由用户在 Mac 上亲自操作；Telegram 能通知，但用户不在 Mac 前时不能完成本机交互。等待期间该 Agent 暂停对该页动作，恢复后先确认当前 tab、网址和页面状态，再开始后续调用。后台模式只在页面正常推进时继续，动作需要可见页面时提示用户通过 Manage clients/组点到对应 tab，或让用户主导完成。不要把重新观察变成盲重放。
4. **按用户意图退班。** 有明确关闭授权时逐个关闭本任务页，继续工作所需的页面走官方断连留灰组和下次 Allow 收回。自动连的 token 只得到空白页。异常后 Chrome 归用户，stdio 子进程由宿主回收，仍可能完成的页面动作先核实。首版用已有任务信息记录续做意图、标签标题及允许记录的 URL。

| PalBot 已有入口 | 接线时需要补齐 |
| --- | --- |
| `src/palbot/tooling/tools.py:1661–1670`、`src/palbot/core/agent.py:440–499` | 按角色加入经过选择的官方工具。调用归属在注册与执行时校验，复用回合控制和结果限量。 |
| `src/palbot/tasks/worker_main.py:164–179`、`src/palbot/tasks/worker_runtime.py:489–510` | 参照现有远程 Web 工具调用权限和身份绑定。现有 RPC 只返回文本及元数据，截图需要在可信接线层保存为媒体引用并做最小的结果扩充。用 `src/palbot/context/wire.py:238–306` 转为模型图文块。 |
| `src/palbot/tooling/tools.py:190–201,286–309`、`src/palbot/tooling/security.py:386–426` | 现有审批请求工具名为封闭枚举，浏览器接线须显式接入审批、取消和无审批端的拒绝路径。工具目录、结果及截图文件都需按会话限制读写，页面所示数据仍可能含秘密。 |

生产配置先只需要启用开关、浏览器及 Profile 选择，以及固定的官方 MCP 启动版本。默认允许人工审批连接，验证运维流程后再选择 Secret 管理中的自动连接 token。生产验收集中于经用户登记的真实 Profile、三个角色的标签权限、代表性站点确实能推进、用户接管与恢复、取消后回读、灰组及本机故障回收。进程数随按需启用和空闲退出控制，浏览器进程池、标签归属表、登录复制和通用 MCP 平台留待各自有实证需求再议。
