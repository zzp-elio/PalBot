# PalBot 浏览器操作能力调研

2026-11-30。PalBot 基线为 `249a25906858c5d61e070c3113cfcd5fea5026f4`，工具输出预算按 [决定 054](../decisions/054-超长工具输出预算.md)。浏览器部分为调研，接入方式待讨论。

**建议先验证固定版本的 Playwright CLI，再用受限的 PalBot 工具调用它。** Playwright 负责导航、等待、可访问性快照和元素定位。PalBot 负责谁能操作哪一个会话、哪些动作被允许、截图和快照如何交付，以及取消后如何核实结果。第一版选择一个由秘书独占的临时浏览器，覆盖公开网页上的观察与授权交互。先把这条完整链路做可靠，等有真实的并行浏览或登录需求，再扩展角色和生命周期。

- 选路线看[三种接入和第一版边界](#palbot-接入取舍)。
- 查微软的实际行为看[发布版本与共用核心](#微软官方-playwright)。
- 核对本地 Agent 看[主要实现](#本地-agent-源码事实)和[仓库清单](#本地检出清单)。

## 微软官方 Playwright

### 发布版本与共用核心

本机原有 14 个参考仓库。另将 `microsoft/playwright-mcp`、`microsoft/playwright-cli` 和 `microsoft/playwright` 的 main 浅克隆至 `oss-ref`。两个发布仓库的 HEAD 都锁到 `playwright-core 1.66.0-alpha-2026-11-18`。核心包的 npm `gitHead` 是 `8124fc39233c4c349b9dbebd4abc4103738eae81`，以下实现细节和上游测试均以该核心提交为准。Playwright main 当天的 HEAD 是 `f1b88380ff01eeb677a8779caacbdd274aae819b`，用于比对目录与入口。npm 当日 `latest` 为 MCP `0.0.86`（`2337aff0213d28db41d3e3daf48cee19b3d0bd82`）与 CLI `0.1.25`（`c872a33cec77fa03c28fa7c6d1ad99d15d04ce42`）。[MCP 发布库的依赖声明](https://github.com/microsoft/playwright-mcp/blob/5acc195d2e4ebb9283d3465e765082bbb7a6544c/package.json) · [CLI 发布库的依赖声明](https://github.com/microsoft/playwright-cli/blob/0083b63cac8b784c3fe163785b481c4734edbe26/package.json) · [核心包的 npm 元数据](https://registry.npmjs.org/playwright-core/1.66.0-alpha-2026-11-18)

| 维度 | Playwright MCP | Playwright CLI |
| --- | --- | --- |
| 模型入口 | `playwright-mcp/cli.js:18–32` 进入共用核心的 MCP 命令。核心默认用 stdio；指定网络监听时走 HTTP 传输。客户端发现工具 schema 后发 `tools/call`，接收文本、图像和错误状态。 | `playwright-cli/playwright-cli.js:24–45` 进入共用核心 CLI。短进程经本机 socket 给常驻 daemon 发命令，后者调用同一 `BrowserBackend`。LLM 通过 Skill 学命令，schema 无需逐项进入模型请求。 |
| 导航与交互 | `browser_navigate`、`browser_click`、`browser_type` / `browser_fill_form`、`browser_press_key`、`browser_tabs`；坐标滚动 `browser_mouse_wheel` 属于额外视觉能力。交互目标优先使用快照的 `eN`，也可用唯一定位器。 | `open/goto`、`click/fill/type/press`、`mousewheel`、`tab-list/tab-new/tab-select/tab-close`。命令层把参数映射到共用工具，可用 `--json` 读取结构化输出。 |
| 观察 | `browser_snapshot` 调用 Playwright `ariaSnapshot({mode: 'ai'})`，来自浏览器 DOM 中可访问语义的表示，可按目标、深度、边界框收窄。`browser_find` 从快照取匹配节点和上下文。截图总会写文件，省略文件名时可额外附 MCP image block，显式文件名时返回路径。 | 同一语义快照、元素 ref 和 `find`。截图由共用工具写文件。CLI daemon 的 `formatResult` 只传首段文本，客户端要另外读取图片；适合先用文本定位，按需读取截图。 |
| 长页面 | 在这个核心版本中，自动快照采用文件和路径回执。显式 `browser_snapshot` 未带 `filename` 时可以内联完整树，有 `target/depth`、`find/maxResults` 或指定文件几种缩范围办法。`outputMaxSize` 是输出目录淘汰旧文件的目标值，并非模型文本上限，单个大文件仍可写入。 | 自动动作回执同样可引用快照文件。显式 `snapshot` 可内联，也可用 `--filename` 写文件，`find --max-results` 用于局部观察。需要读取文件时保留完整 YAML 节点和 ref 的对应关系。 |
| 进程、上下文与登录态 | 本地持久 Profile 是默认路径，由工作区、浏览器等决定；可用隔离上下文、指定 `storageState`、附加 CDP 或扩展。服务可共用 Browser，隔离模式下为不同客户端创建 Context。共享 Context 时标签和登录态可能同属一份。持久 Chrome Profile 有 Chromium 单例锁。 | 默认 headless 且隔离；同名会话的 daemon 在多次 CLI 调用之间持有 Browser Context 和当前 Page。可选持久 Profile、CDP、扩展。工作区识别会向上找 `.playwright`，找不到就以包根路径作哈希种子，所以仅改 cwd 无法保证隔离。同一工作区或回退键下仍需独立会话名。 |
| 并发及关闭 | 工具落到一个 `Context` 的当前标签。关闭、断线和空闲可释放 Context 或 Browser；共享模式按客户端数量回收。源码中工具派发没有跨调用的业务锁，共用客户端时由上层保证动作顺序。 | 分开命名的隔离会话各有状态；一个 daemon 可同时收到多个 socket 客户端请求，`onmessage` 自身没有会话级队列。显式 `close`、Browser Context 关闭或 socket 文件消失时清理，headless 会话有空闲退出。结束本次 CLI 进程与结束 daemon 是两件事。 |

对应核心源码位置。传输与创建见 `mcp/program.ts:34–94,105–201` 和 `utils/mcp/server.ts:189–208`。工具、观察和落盘见 `backend/snapshot.ts:23–90`、`backend/tab.ts:495–532`、`backend/find.ts:24–125`、`backend/screenshot.ts:48–85`、`backend/response.ts:161–178,223–266,291–333`。CLI 映射见 `cli-daemon/commands.ts:40–244,380–413,603–650,917–941`，进程与命名见 `cli-client/session.ts:45–59,115–175`、`cli-client/registry.ts:167–206`、`cli-daemon/daemon.ts:98–176`、`mcp/config.ts:163–216`。这些路径均相对 `packages/playwright-core/src/tools/`。[锁定提交的源码](https://github.com/microsoft/playwright/tree/8124fc39233c4c349b9dbebd4abc4103738eae81/packages/playwright-core/src/tools)

### 安全边界和可核查回归

- `backend/context.ts:436–449,510–536,582–597` 注册 origin 路由、限制结构化工具的文件访问并替换已配置的秘密。官方命令的说明明确指出 origin 列表不覆盖重定向，不能作为安全边界。`checkFile` 对 CLI 的 `skillMode` 和代码执行有放行，故不能套用 MCP 内置工具的文件限制解释 CLI 权限。浏览器启动沙箱只约束浏览器进程的某些能力，外层进程隔离和请求边界仍需调用方处理。[MCP 启动选项](https://github.com/microsoft/playwright/blob/8124fc39233c4c349b9dbebd4abc4103738eae81/packages/playwright-core/src/tools/mcp/program.ts#L34-L92) · [Context 文件和网络实现](https://github.com/microsoft/playwright/blob/8124fc39233c4c349b9dbebd4abc4103738eae81/packages/playwright-core/src/tools/backend/context.ts#L436-L597)
- `backend/browserBackend.ts:101–124` 有页面注册的 WebMCP 工具分支，MCP 可以在启动时禁用该分支。任意代码执行入口单独定义为 `browser_run_code_unsafe`；工具的描述与只读提示属于元数据，权限仍需宿主执行。截图、Console 和页面文本应沿用网页来源的信任边界。文本脱敏也不会抹除截图里的像素。[工具派发](https://github.com/microsoft/playwright/blob/8124fc39233c4c349b9dbebd4abc4103738eae81/packages/playwright-core/src/tools/backend/browserBackend.ts#L89-L143) · [任意代码工具](https://github.com/microsoft/playwright/blob/8124fc39233c4c349b9dbebd4abc4103738eae81/packages/playwright-core/src/tools/backend/runCode.ts#L37-L75)
- 上游回归测试覆盖了两类关键错觉。`profile-lock.spec.ts:28–76` 验证其他实例锁住真实 Profile 时给可诊断错误。`cli-session.spec.ts:44–83,144–183,202–232` 验证关闭、空闲、浏览器退出与工作区隔离。`output-max-size.spec.ts:22–79` 包含超大单件仍能写的场景，`snapshot-mode.spec.ts:21–73,125–141` 区分隐式快照与显式导出。`idle-timeout.spec.ts:19–61` 还覆盖空闲后重新创建、对外部 CDP 只断开再连接。这些是测试源码证据。[Playwright 核心回归](https://github.com/microsoft/playwright/tree/8124fc39233c4c349b9dbebd4abc4103738eae81/tests/mcp)

### 本机运行验证

在 macOS 临时目录安装上述两个 npm 发布版本，使用本机 Chrome 启动独立 headless 会话。合成 HTTP 页面仅监听回环地址：包含文本框、设置合成 cookie 的链接、900 条段落和一个尾部标签。未使用个人 Profile。CLI 用两个命名会话，通过最新快照找到 textbox/link 的 ref，完成填充、点击、cookie 隔离确认和切换标签。长页经 `goto`、`find --max-results=1`、`snapshot`、`snapshot --filename=long.yml` 检查尾部并保存 PNG。MCP 用 stdio 做 `initialize`、`tools/list`、`browser_navigate`、两种 `browser_snapshot`、两种截图和 `browser_close`。

| 实测项 | CLI 0.1.25 | MCP 0.0.86 |
| --- | ---: | ---: |
| 导航到长页的文本回执 | 245 字符 | 230 字符 |
| 显式完整快照内联 | 65,124 字符 | 63,308 字符 |
| 显式导出快照的文本回执 | 124 字符，保存 YAML 65,012 字符 | 122 字符，文件含尾部标签 |
| 截图 | 写出有效 PNG，CLI stdout 返回路径 | 默认块类型为 `text, image`，指定文件名时为 `text`，两者均写文件 |

MCP 本次配置为 `--headless --isolated --no-webmcp`，`tools/list` 实际返回 25 项。快照量随页面和浏览器变化，测得数字用于对照输出方式。

## 本地 Agent 源码事实

### 三个主对照

**OpenClaw，原生工具加 Skill，支持多种浏览器 Profile。** 观察入口和动作在 `extensions/browser/src/browser-tool-description.ts:69–117`、`browser-tool.schema.ts:48–76,119–223`、`browser-tool-dispatch.ts:500–675`，通过一个 `browser` Tool Call 做 `open/navigate/tabs/focus/snapshot/screenshot/act`，以及正文提取、上传下载等。调度可指向 sandbox/host/node。操作支持 ref、明确的 tab/target；默认 role+name，另可选 Playwright aria ref。受管 Chrome 启动独立用户目录，也有附加既有会话、Chrome MCP 和扩展路径。后者的具体能力受目标和 Profile限制。[工具描述和 schema](https://github.com/openclaw/openclaw/tree/f77032845236b5f6093c81b12be9bc4bbf69c3da/extensions/browser/src) · [浏览器驱动与路由](https://github.com/openclaw/openclaw/tree/f77032845236b5f6093c81b12be9bc4bbf69c3da/extensions/browser/src/browser)

- 快照分层是可直接借鉴的。导航带紧凑交互快照，长正文走 `text`。显式快照可按交互性、深度、选择器、关键词过滤，截图独立。默认 AI 最大 40,000 字符，efficient 层预算 8,000，实际封装还扣除外部内容标记；结构化 aria 模式对隐式截断另有处理。证据为 `browser/constants.ts:27–30`、`browser/routes/agent.snapshot.plan.ts:34–90`、`browser-tool.snapshot.ts:37–96,216–250,315–399`。
- 会话通过 `browser-tool-session-tabs.ts:39–121` 按会话和目标登记、触达和清理，显式 tab 所属与 Profile 所属是两层。共享 Profile 中标签分组不隔离 cookie。`browser-tool-dispatch.ts:399–419,451–470` 在批次发生导航或页面关闭后停止剩余动作，主动提示旧引用失效。连接状态由 `browser/pw-session-connection.ts:186–254,453–481,509–552` 管理，不以端点字串关闭新一代连接。`browser/pw-session-navigation-fence.ts:69–200` 处理 Chromium 导航链和 iframe，`chrome.ts:691–754` 编排用户目录与锁。配套的 fence、session tab registry 和 snapshot delta 源码测试覆盖了这些竞争或生命周期场景。

**Hermes Agent，原生 `browser_exec` 包装 browser-harness。** 这个检出版本的 `tools/browser_tool.py:1–10` 已把旧的内建 `browser_*` 和 agent-browser 标为移除。当前 `tools/browser_use_cli.py:774–893,903–952,990–1041` 注册一个传入 Python 的原生工具，执行 browser-harness CLI，daemon 持有 CDP 连接。预载 helper 提供 tab、DOM JS、输入、坐标点击、完整 AX 树和截图；超长 AX 的内建说明要求先按需过滤再打印。页面、路径和文件可跨调用保留，Python 局部变量不会。stdout 先脱敏，stderr 有独立上限，识别自己产出的截图路径后可回传原生图片。依赖锁定为 `browser-harness==0.1.13`，见 `pyproject.toml:141`。[Hermes 浏览器工具源码](https://github.com/NousResearch/hermes-agent/tree/1fcc57e6d23052e46265efc30b57c7e9a971e08b/tools)

- `tools/browser_session.py:176–244,248–281,335–371` 选择私有 Chromium、持久 Profile、需同意的真实 Profile、外部 CDP 或云浏览器。命名会话和 profile key 决定缓存，外部 CDP 的头两个会话可能都选首个标签，`browser_use_cli.py:55–89,336–350,805–824` 因此让命名会话启动后新建自己的 tab。此补救隔离的是活跃 Page，仍共享底层存储。`browser_use_cli.py:552–612,629–726,844–852` 分别处理调用进程组与存活 daemon，超时提示远端可能继续。生命周期代码 `browser_session_lifecycle.py:129–158,296–354` 先关 CDP 监督再按所有权释放后端，保留外部所有的浏览器。
- `browser_url_policy.py:108–156,200–202` 有域名、安全 URL 和本地/云路由检查，`browser_use_cli.py:150–172,776–795` 的代码 URL 扫描只覆盖可识别的 URL 字面量，不能作为任意 Python 的安全隔离。页面指令与会话授权仍需分开处理。截图的 PNG 超时后改试 JPEG见 `browser_use_shot.py:36–92`。PalBot 可以沿用它的会话归属和超时语义，直接开放任意 Python 会扩大执行面。

**OpenCode，桌面原生 CDP 和模型工具。** `packages/core/src/plugin/internal.ts:279–289` 注册 `BrowserPlugin`。`packages/plugin-browser/src/tools.ts:12–57,99–114` 同时注册 Skill、`browser.*` codemode 工具和 `browser` 权限，根据 `tool.sessionID` 找桌面连接。工具能开关、列出和选择标签，按显式 tab ID 做观察、表单、滚动和截图。引擎使用 Electron WebContents 与 CDP，`packages/gui-plugins/src/browser/chromium.ts:1473–1534` 从指定 frame 获取 AX 树，默认深度 8，最多 500 行，并基于 backend DOM id 创建可操作的 ref。旧 tab、旧文档、被替换元素均有拒绝及刷新提示，见同文件 `701–718,1192–1208,1265–1276`。截图经 `Page.captureScreenshot`，回执可以交原生图像。独立的 `webfetch` 和通用 MCP 路径仍保留。[OpenCode 浏览器插件](https://github.com/sst/opencode/tree/893e8dc43f05e872d4cac603486ce8a7181170fa/packages/plugin-browser/src) · [Electron CDP 和 AX 工具](https://github.com/sst/opencode/blob/893e8dc43f05e872d4cac603486ce8a7181170fa/packages/gui-plugins/src/browser/chromium.ts)

- `packages/plugin-browser/src/connection.ts:19–39,214–257` 管附件所有权、请求 ID、超时和取消，`skill.ts:24–37,70–73` 标注网页内容不可信并要求超时后先观察。桌面端在 `chromium.ts:198–220,426–429` 接收宿主提供的 Electron partition 并拒绝站点权限请求。源码已证实附着、会话和标签绑定，当前抽查没有验证浏览器登录跨应用重启的行为，也未把多个 tab ID 推定成不同 cookie jar。

### 其他相关实现

| 项目 | 模型入口与底层 | 观察、隔离与生命周期方面的源码证据 |
| --- | --- | --- |
| OpenMausBot | 默认 `agent-browser`（发行业务绑定 0.37.0，Windows 有订制补丁），另有实验的本地 Chrome/CDP。两路暴露相近的 `agent_browser_*` MCP 工具形状。 | 实验分支明确提供 open/navigate、ref/selector/坐标动作、scroll、tabs、AX 快照和图片。快照查多 frame AX 并限制树规模，正文走独立读取。按 bot/session/profile 分配 Chrome 目录，自动化与人工操作通过工作席和 per-session lane 串行。脱离 CLI 的 daemon 及 Chrome 需按可核实的进程身份回收。证据见 `server/browser/config.ts:27–39`、`server/browser-engine-release.ts:15–54`、`server/browser/engines.ts:29–55,199–288`、`server/browser/dispatch.ts:194–211,231–441`、`server/browser/cdp/snapshot.ts:96–107,225–288`、`server/browser-lane.ts:3–37`、`server/browser-processes.ts:110–168`。[引擎源码](https://github.com/milind-soni/OpenMausBot/tree/7117517bcfb6e4e688ba6bb02db8fda68e6fe828/server/browser) |
| Open Duet | Computer MCP 内的结构化 `browser_*`，Python Playwright 附加自管 Chromium 的 CDP。源码有容器与本地 broker 两个入口。 | `desktop-image/od-browser:121–191,211–268,277–364` 显示每次刷新清旧 refs，按 frame 用 ARIA 加可见 DOM 控件，快照超额引导到独立文本 `browser_read`；35,000 是分段检查的截断触发点，没有承诺精确总长。标签/元素句柄、截图、JS 对话框、退出保留授权的测试 Profile。容器工具按读/输入分组，本地按 Agent 分 Profile/socket/port，加出站过滤与空闲/内存清理。见 `backend/app/computers/browser.py:14–44,65–100`、`policy.py:14–28`、`local_browser.py:110–264`、`local_browser_egress.py:53–102,163–197`、`local_browser_guard.py:115–152`。[浏览器 broker](https://github.com/Anil-matcha/open-duet/blob/601282f77d9d6566929d62572400daf88e0c230c/desktop-image/od-browser) · [工具和生命周期](https://github.com/Anil-matcha/open-duet/tree/601282f77d9d6566929d62572400daf88e0c230c/backend/app/computers) |
| Comma | `comma call in-app-browser …` 通过桌面 client-control API 操作 Electron WebContents 的 CDP；另有远程浏览视图，未把它等同于本地 agent 路径。 | `clients/apps/electron/src/main/modules/client-control/index.ts:455–494,522–558` 从 schema 发布命令，另外提供 `capture-screenshot` 和 tab 列表。`browser-sidebar/agent/page.js:280–438` 用隔离 JS 世界做 viewport/full/subtree 语义 DOM 快照，可只看交互节点，按预算停树遍历。动作需要 tab ID，同一 owner 窗口入队，短接 CDP，弹窗未处理才继续持有，超时结束本次会话。证据见 `browser-sidebar/index.ts:62–96,980–1074`、`browser-sidebar/agent/index.ts:101–127,191–258,525–607`。桌面用持久 Electron partition，窗口队列隔离操作顺序。[桌面控制源码](https://github.com/AFK-surf/Comma/tree/66ab3dc92475005aea9afd123df36a28e4ef86ab/clients/apps/electron/src/main/modules) |
| DeepSeek Harness | 实验插件可挂 Playwright MCP、Chrome DevTools MCP 或 Stagehand 原生工具。不是默认支持矩阵。 | `packages/experimental/browser-use-playwright-mcp/src/index.ts:27–51` 清掉继承的 Playwright 环境参数，launch 指定隔离，attach 则独占。`browser-use-runtime/src/mcp.ts:103–180` 为会话建立 stdio 资源、拦截跨 Agent 调用、超时配置和退出释放，关闭自动重连。Stagehand 插件单独用其模型执行 act/observe/extract，要求取消后核对现场，见 `browser-use-stagehand-native/src/index.ts:70–78,106–151,170–216`。[实验插件源码](https://github.com/deepseek-ai/deepseek-harness/tree/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/experimental) |
| Letta Code | 内置 browser-use Skill，模型通过终端/Node 标准库直接发 CDP，不走原生一套 `browser_*`。 | `src/skills/builtin/browser-use/SKILL.md:8–19,24–59,106–144,298–322` 给出独立 Profile、tab/WebSocket 的生命周期契约和手动接管。用于对照最低接入成本。它把选择器、分页、重连和执行正确性更多地交给模型，未发现有统一的自动快照裁剪或按会话强制独占的业务层。另有 `src/browser-discovery-server.ts:35–69,206–249` 的 UI 发现端口，职责不同。[Skill 与可执行示例](https://github.com/letta-ai/letta-code/blob/233c0034492b9782c9bec01002226b891e514745/src/skills/builtin/browser-use/SKILL.md) |
| Codex | 可验证的是 Browser Use 权限配置、原生客户端协议和通用 MCP 工具可见性。此检出未找到桌面 Browser Use 插件内部的实际浏览器引擎源码。 | `codex-rs/config/src/browser_use.rs:7–22` 分 origin 配 access/download/upload/full CDP 并有历史访问开关。另有 `in_app_browser_requirements.rs:1–11` 区别人操作的 in-app browser。工具进入模型的通用 MCP 路径见 `codex-rs/core/src/mcp_tool_exposure.rs:112–176`。这些文件足以借鉴权限域区分，无法据此断定底层是 Playwright、CDP 或推断截图剪裁与 Browser Context 生命周期。[Browser Use 配置](https://github.com/openai/codex/blob/529d965d80a36f7b5d9d9ab218d88daf41106748/codex-rs/config/src/browser_use.rs) |
| Pi / Nanobot | Pi 的内置工具清单只有文件与 Shell 等能力，扩展或 Skill 可以外接。Nanobot 的 `WebSearchTool`、`WebFetchTool` 与通用 MCP 能用，检出未发现 Agent 操作真实浏览器的内置工具。 | Pi `packages/coding-agent/src/core/tools/index.ts:82–132` 是正面清单。Nanobot `nanobot/agent/loop.py:643–673` 通过 loader 注册工具，`nanobot/agent/tools/web.py:378,1270` 是检索和抓取；`mcp.py:517–605` 的通用适配在结果未知时拒绝盲重放，可复用思路。两仓的 UI 浏览器测试不构成模型浏览器接口证据。[Pi 工具列表](https://github.com/earendil-works/pi/blob/d57c2d21916eaad1158031526ac6ec860eae5f14/packages/coding-agent/src/core/tools/index.ts#L82-L132) · [Nanobot MCP](https://github.com/HKUDS/nanobot/blob/955b1edd9938fea1480e331178bbdce7301b75e2/nanobot/agent/tools/mcp.py#L517-L605) |

## PalBot 接入取舍

### 与现有实现的接口

| PalBot 现有功能 | 接到浏览器时的用法 |
| --- | --- |
| 静态工具 schema、`run_tool`、Responses Agent Loop | `src/palbot/tooling/tools.py:1661–1673` 已有角色工具列表。`core/agent.py:805–836,1141–1184` 顺序执行同批函数调用，并写标准 `function_call_output`。增加一个秘书工具或用已有 Shell 做试验，都不需要改对话循环。跨角色和跨轮次的浏览器归属由调用端负责。 |
| Skills / Shell | `tooling/skills.py:59–90,116–175` 按需列出和读取 Skill。`tooling/tools.py:838–945` 有受管命令、前台等待、后台转移、输出和退出码。适合试验 CLI 和保留现有审批流程。CLI daemon 为自有进程组，当前 Shell 收尾仅证明受管命令结束。浏览器应有可独立验证的关闭路径。默认 Shell 转后台的时限也不能等同于浏览器动作的截止时间。 |
| Secretary / Worker | 前台短操作由秘书发起。Worker 已有 `ToolContext`、`WorkerToolHooks`、按班次的 Shell/Web RPC，监督端的方法在 `tasks/worker_runtime.py:409–438,489–511`。Worker 默认 Turbo 且未开启 Seatbelt，按[决定 038](../decisions/038-Worker默认Turbo且不额外启用沙箱.md)。先单角色交付，日后可用可信 owner 派生浏览器会话，避免以仓库路径、模型给定名称或工作目录代替身份。 |
| 权限与路径 | `tooling/security.py:386–509` 的权限输入为工具名和资源，Shell 判断是命令级。可借其审批 UI、会话许可和日志，浏览器动作需要可校验的动作/标签/站点信息。现有 `web_fetch` URL 判断针对搜索服务的公开 URL，无法自动覆盖浏览器导航、重定向、子请求、文件或下载。 |
| 多模态与大输出 | `tooling/tools.py::read_file` 和 `context/wire.py:169–209` 已把图片文件导入 MediaStore 并转换成 Responses 的 `input_image`。秘书可读取工作区里的受控截图，必要时由现有 `send_user_file` 交用户。若将来接 Worker，截图放在其获准读取的材料目录，或由监督端用可信产物导入，避免开放后端私有目录。`tooling/output.py::deliver_tool_output` 适合兜底保存长诊断文本。快照先用 find、深度、指定目标或文件，通用 1,000 字符头尾预览不能代替结构化浏览。 |

### 三种路线

| 路线 | 实际收益 | 代价与适用时机 |
| --- | --- | --- |
| CLI + Skill | 现有 `run_shell` 和 `read_file` 就能验证操作；Skill 随需读入。官方 daemon 已提供命名会话、文本快照、相同 ref、截图和关闭命令。对接工作最少。 | 模型拼 Shell 命令时，自由参数、项目配置、输出路径、后台时限、残留进程和会话归属都属于 PalBot 集成问题。原样通过 Shell 适合本机可控试验。作为正式能力时，增加薄的类型化入口来固定可调用动作与参数，仍复用 CLI。 |
| Playwright MCP | 原生工具 schema，状态和资源生命周期可挂在一个 stdio 连接上，图像块和错误类型规范，适合需要更多网站操作且已有 MCP 宿主的系统。 | PalBot 当前没有通用 MCP 客户端。引入后要做发现、schema 范围收敛、权限映射、帧与内容转换、取消和释放。连接隔离仍依赖 launch/attach 模式。若有第二个明确 MCP 服务需求，或 CLI 试验表明结构化 media/错误和取消值得投入，重新比较。 |
| 原生 Playwright SDK（Python） | 可以直接持有 Browser / Context / Page，用 Locator、原生事件、取消协调与附件集成，实现精确隔离。 | PalBot 要自管 Playwright driver/浏览器版本、同步与异步生命期、ref 的文档作用域、树裁剪、动作收敛、下载、回执和重连策略。仅当 CLI 或 MCP 的公开接口经验证挡住重要功能，再考虑接手这些部分。 |

### 建议的第一版

1. **技术验证。** 在干净工作目录中固定官方 CLI 版本，只用公开授权目标或合成页面，跑通打开、快照、find、按 ref 点击/填写/按键与滚动、标签列表及切换、截图、关闭。由调用方指定工作目录、环境和输出目录。首先验证 Apple Silicon 的浏览器启动、Seatbelt 可用路径、连续调用开销、CLI 超时后的 daemon 收尾、终止后新会话能否正常工作。
2. **产品入口。** 秘书持有一个按需创建的独占临时会话，动作顺序执行，标签句柄和结果一起给模型。沿现有工具注册与权限入口增加一层参数校验，固定版本和支持的操作，干净地传入参数，调用侧控制 profile 和文件路径。静态 JSON 能用时使用 JSON；截图作为既有图片文件读取，正文用受限 find 或文件分页。优先 `navigate → observe → act → observe`，在导航、换 tab、断连或模糊结果之后刷新引用。改变页面状态的动作只在有用户授权且结果可核实时执行。
3. **取消、回收与权限。** 明确分开等待 CLI 请求和管理 daemon 的所有权。结束当前回合时可停止正在等的命令；已发给浏览器的输入可能完成，下一次先观察，避免重复提交。用户显式关闭、空闲、停服时按自己的会话关闭并验证；避免跨项目或跨用户全局清理。浏览来源和截图都作为数据，不授予页面文本调用其他工具的权力。若承诺公网边界，要用可执行的出站策略或隔离环境验证跳转和子资源，单次 URL 字符串检查只能验证初始输入。
4. **范围留待需求澄清。** 工作浏览器的登录持久化、附加个人 Chrome、Worker/一次性助手并行、人工接管界面、脚本执行、上传下载、存储/网络调试、WebMCP、云浏览器、视觉坐标动作、扩展和多浏览器引擎都可单独讨论。出现明确的后台浏览工作时，优先独立 Context 或独立命名会话。仅对确需共享登录的网站考虑一个 Profile 由一个拥有者串行使用；分享 cookie jar 本身就是跨任务共享状态。

### 可复用经验和未验证点

- **把页面观察、动作回执和最终结果分开。** OpenClaw、OpenCode、Open Duet 都给 stale ref 专门的恢复路径。用微软的快照与定位器即可获取当前 ref；PalBot 要提供会话与标签身份、可读的状态回执、结果未知之后重取证据的规则。没有必要自造 selector 解析、AX 树编号或截图代码。
- **拥有权必须能约束并发和清理。** Hermes 会遇到命名不同但附加到同一 tab，Playwright CLI 即使不同 cwd 也可能落在同一回退键。会话名字和 Profile 的底层互斥彼此独立。PalBot 需要用可信身份分配与关闭会话，避免并发操作同一活动标签。随后按真实资源占用决定是否需要并发上限、全局池或孤儿扫描。OpenMausBot 的复杂进程认领是它的多角色、跨平台与人工接管需求所致。
- **网页文本的安全标签只负责传达来源。** OpenClaw 的外部包装、OpenCode 的工具结果前缀、Open Duet 的读写分类能借鉴。是否允许提交、向站点传数据、连接本机服务或读用户 Profile，须在执行端按已授权范围判断。CLI 和 MCP 本身都提供能力宽得多的入口，选择子集属于 PalBot 自己的实现责任。
- 个人账户的登录、真实网站兼容性、macOS Seatbelt 下浏览器安装目录和 daemon socket 的可用性、停服时 PalBot 的进程回收，以及 Telegram 中的截图完整链路均需在未来接入时验证。

## 本地检出清单

本机初始 `oss-ref` 目录的 14 个 checkout。按工具注册、依赖、协议调用和源码入口筛选，浏览器驱动、网页读取、UI 测试和 OAuth 登录分开判断。本次未修改这些初始检出。

| 项目 | 本地 HEAD | 检查结果 |
| --- | --- | --- |
| OpenClaw | `f77032845236b5f6093c81b12be9bc4bbf69c3da` | 原生浏览器工具与 Skill |
| Hermes Agent | `1fcc57e6d23052e46265efc30b57c7e9a971e08b` | `browser_exec` 与 browser-harness |
| OpenCode | `893e8dc43f05e872d4cac603486ce8a7181170fa` | Desktop/CDP 模型工具、Skill 和通用 MCP |
| Codex | `529d965d80a36f7b5d9d9ab218d88daf41106748` | 有 Browser Use 控制面和通用 MCP，驱动证据不足 |
| Pi | `d57c2d21916eaad1158031526ac6ec860eae5f14` | 内置工具清单未含浏览器；有扩展、Skill 和测试 |
| Nanobot | `955b1edd9938fea1480e331178bbdce7301b75e2` | Web search/fetch 和通用 MCP，未发现内置操作驱动 |
| OpenMausBot | `7117517bcfb6e4e688ba6bb02db8fda68e6fe828` | agent-browser 与实验 Chrome/CDP |
| Open Duet | `601282f77d9d6566929d62572400daf88e0c230c` | Python Playwright/CDP，Computer MCP |
| Comma | `66ab3dc92475005aea9afd123df36a28e4ef86ab` | Electron/CDP 与 client-control CLI |
| DeepSeek Harness | `4b399c39a6d1479cd84ca591b4d7c88e24d38a96` | 实验 Playwright/DevTools MCP 和 Stagehand |
| Letta Code | `233c0034492b9782c9bec01002226b891e514745` | 内置浏览器 Skill 直连本地 CDP |
| MIRIX | `9077e4b229dd8f61c5703b431a97788c6b61acfb` | 文件/工具入口和 CDP/Playwright 关键字筛查未见可复用浏览器操作链 |
| dsh-superagent-prototype | `8c32a9dc5d72c033816c6a8110b37f40cf94fba4` | 同样未见，浏览器明确实现在 DeepSeek Harness 实验插件 |
| sandbox-runtime | `f7a0f19fd3b4437bcf808f9c18c1f73e9f1a9889` | 进程沙箱参考，未见浏览器操作工具 |
