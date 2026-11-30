# PalBot 浏览器 MCP 并发、登录与回收实测

2026-11-30 · [task-144](../tasks/task-144.md) · 实验基线 `2423919f12759e955df751b77eb73718a0499a00`。生产接入方案待讨论。

**建议下一轮优先验证直接接官方 Playwright MCP 的最小版本。** 保留官方工具名、描述和参数，只做 Responses 协议适配、工具白名单、可信会话绑定、请求串行和回收。三条独立 stdio 连接能让秘书和两个 Worker 同时操作各自的浏览器。共享 Chrome 的不同 tab 可以共享登录，却允许任一连接改用另一个 tab。需要同账号并行时，优先讨论用授权的 storageState 初始化各自的 Context，接受浏览器本地状态不同步以及网站服务端会话仍可联动失效。

- [版本与源码证据](#版本与源码证据)
- [实测矩阵](#实测矩阵)
- [资源与进程回收](#资源与进程回收)
- [PalBot 最小接线与待决问题](#palbot-最小接线与待决问题)

## 版本与源码证据

复用[前一轮调研](palbot-browser-operation.md)对 14 个本地 checkout、工具和观察方式的核对，本轮只复核会话归属、并发、登录与回收。实测为 macOS 27.0.1、Apple Silicon 8 核、16 GiB、Chrome 158.0.8127.38、Node 26.9.0、CPython 3.11.16，安装 `@playwright/mcp@0.0.86`、`@playwright/cli@0.1.25`、`mcp==2.3.0`。前两者共用 `playwright-core@1.66.0-alpha-2026-11-18`（`8124fc39233c4c349b9dbebd4abc4103738eae81`）；两个 npm 发布提交分别是 `2337aff0213d28db41d3e3daf48cee19b3d0bd82` 和 `c872a33cec77fa03c28fa7c6d1ad99d15d04ce42`。Python SDK 的 `v2.3.0` 对应 `2118f14f8a19bc158d8a1cf90af58d85d187f849`，源码也已检出到本地参考目录。[固定版本 Playwright 核心](https://github.com/microsoft/playwright/tree/8124fc39233c4c349b9dbebd4abc4103738eae81/packages/playwright-core/src/tools) · [Python SDK v2.3.0](https://github.com/modelcontextprotocol/python-sdk/tree/2118f14f8a19bc158d8a1cf90af58d85d187f849)

- 官方 [#40585](https://github.com/microsoft/playwright/issues/40585) 是给每个工具加 `sessionId` 的提案，已关闭。维护者建议启动多个 MCP Server 或用 CLI。此评论发表于 2026-05-04，范围是单连接复用问题。当前实测的 25 个 schema 仍无 `sessionId`，但 `browser_tabs` 的 `isolatedContext` 可以在同一工具会话内创建命名 Context。该会话仍共用一份 tab 列表和当前 tab，不能视为 Agent 所有权隔离。HTTP Server 则可在一个 Browser 内按连接创建独立 Context，属于另一种拓扑。证据为 `mcp/program.ts:105–195`、`backend/tabs.ts:25–64` 和 `backend/context.ts:208–245,452–507`，路径相对 `packages/playwright-core/src/tools/`。[维护者原文](https://github.com/microsoft/playwright/issues/40585#issuecomment-4374124775)
- `mcp/browserFactory.ts:118–145,193–238` 分别启动独立 Browser、附加 CDP、启动持久 Profile。持久 Profile 锁拒绝并发启动；默认目录按浏览器、工作区派生，两个 stdio 客户端即使是不同 Agent，只指定同一个工作区也可能打到同一路径。`mcp/config.ts:344–347` 传入 `storageState`，`backend/storage.ts:21–40` 用 Browser Context 导出，属于额外 storage 能力。默认 `browser_close` 对共享 Context 明确拒绝，见 `backend/common.ts:25–38`。
- `backend/browserBackend.ts:89–144` 校验并派发请求，`backend/navigate.ts:25–42` 取当前 tab 做导航，`backend/response.ts:291–333` 在序列化时再次取当前 tab。源码没有给一个会话的工具调用包互斥。CLI 也在 `cli-daemon/daemon.ts:98–145` 从本机 socket 异步调用同一 backend。会话名隔离 daemon，宿主仍须约束同一会话的动作顺序。命名和工作区回退键见 `cli-client/registry.ts:167–206`。
- Python SDK 的 `src/mcp/client/client.py:430–481,756–814,951–977` 把连接、协商、工具发现和结果收敛到 `Client`，`client/stdio.py:203–215,249–302` 在退出时先关 stdin，子进程仍活着才升级杀它的进程组。v2 的请求取消能发给服务端，已派发给浏览器或网站的输入是否仍发生要单独观察。[SDK 取消与迁移说明](https://py.sdk.modelcontextprotocol.io/migration/)

### 成熟 Agent 的边界

| 本地仓库与提交 | 本轮补查的源码事实 |
| --- | --- |
| Hermes Agent `1fcc57e6d23052e46265efc30b57c7e9a971e08b` | `tools/browser_use_cli.py:55–89,336–351,805–824` 发现命名 daemon 附加同一个外部 CDP 时会落在首 tab，所以尝试先新建自己的 tab。其目的是避免抢同一页面，共享 Profile 的登录仍共享。 `browser_session.py:176–244,310–371` 用 profile 和当前路由缓存、检查代际，`browser_session_lifecycle.py:108–158,296–354` 按所有权回收，最后一个使用者离开才关共享本地 Profile。此处借鉴归属与清理，保留前一轮关于 `browser_exec` 的对照。 |
| OpenClaw `f77032845236b5f6093c81b12be9bc4bbf69c3da` | `extensions/browser/src/browser-tool-session-tabs.ts:39–121` 按 session/profile/target 追踪 tab。`browser/session-tab-registry.ts:98–136,365–404` 依 idle 活动和归属清理，容量边界有拒绝而不覆盖现有记录的测试（`session-tab-registry.sqlite.test.ts:348`）。`browser-tool-dispatch.ts:399–419,451–471` 在导航后中断旧 ref 批次和限制自动重试，`browser/pw-session-connection.ts:186–299` 给适配层释放规定等待上限。tab 跟踪上限与全局 Browser 数分别看待。 |
| OpenCode `893e8dc43f05e872d4cac603486ce8a7181170fa` | `packages/plugin-browser/src/connection.ts:19–55,214–257` 按 session、connection、request 绑定，状态转换有 semaphore。工具等待超时是结果未知，见 `machine.ts:10–16,661–674`。该 semaphore 保护状态转换，不能据此声称所有物理操作在全局串行。桌面端沿用自己的 Electron partition。 |
| OpenMausBot `7117517bcfb6e4e688ba6bb02db8fda68e6fe828` | Chrome 路线 `server/browser/engines.ts:35–43,91–100` 有桌面 6、服务机 4、容器 2 的可改上限。`server/browser-lane.ts:3–33` 每个 session 有等待上限，`browser/service.ts:323–370` 判断当前在用与空闲后做退让；`server/browser-processes.ts:110–168` 以进程标记、路径和身份识别孤儿。适合借鉴有证据再引入容量政策和定向清理。 |
| Open Duet `601282f77d9d6566929d62572400daf88e0c230c` | `backend/app/computers/local_browser_guard.py:22–38,132–152` 有部署档位下的浏览器 1/4 和 tab 4/8 上限，托管模式另有空闲超时，退让跳过人工正持有的会话。`local_browser.py:110–190` 按 Agent 单独分目录、socket 和端口，`desktop-image/od-browser:121–151` 特意由所有者发 CDP `Browser.close` 让持久 Profile 刷盘。 |
| Comma `66ab3dc92475005aea9afd123df36a28e4ef86ab` | `clients/apps/electron/src/main/modules/browser-sidebar/index.ts:64,980–1008,2268–2285` 用持久 Electron partition、精确 tab 和窗口队列，按调用持有/释放 debugger，超时停止本次 command。窗口队列是局部并发边界，不能拿来证明每 Agent 有独立 cookie jar。 |
| DeepSeek Harness `4b399c39a6d1479cd84ca591b4d7c88e24d38a96` | `packages/experimental/browser-use-playwright-mcp/src/index.ts:27–51` 清除继承的 Playwright 选项，隔离 launch、独占 attach。`browser-use-runtime/src/mcp.ts:97–168` 每个 Session 绑定一个 stdio 资源，对外来 Agent 拒绝调用，显式释放并关闭自动重连。并发测试 `tests/resources.spec.ts:143–170` 验证一个 Session 排队时另一个仍可运行。适合复用小边界，当前无须把实验插件体系搬进 PalBot。 |
| Nanobot `955b1edd9938fea1480e331178bbdce7301b75e2` | `nanobot/agent/tools/mcp.py:548–624,659–701,708–761,1117–1164` 分页拉 schema，服务前缀和白名单约束名字，结果图片从文本分开。有可靠只读或幂等证据才重试，结果不确定时提示先检查。这是通用 MCP 接入参考，浏览器无需引入它的 OAuth 与资源目录。 |

## 实测矩阵

以下事实来自临时目录的真实浏览器调用。浏览器只访问回环 HTTP 合成页，页面含标题、按钮计数、表单输入、登录状态和 tab 专属标记。Cookie 为随机合成值、`HttpOnly`、持久有效期；JS 另外写独立 Local Storage 值。服务端有自己的会话状态，能单独撤销或过期。输出只记 `a/b/none` 和有效性标签。

### Python SDK 最小路径、图像与上下文

以 `--headless --isolated --no-webmcp` 启动官方 server，stdio 协商得到 `2025-11-25`，server 为 `Playwright`；`list_tools` 一页 25 项。真实调用导航、观察、表单、点击、tab 选择和关闭。非法参数、无效 ref 都作为 `is_error=True` 的工具结果返回；关闭或损坏传输则可能抛出 `MCPError`，应分别处理。此版本截图默认返回 `text` 和 `image`，检测到 20,062 字节 PNG。通过现有 PalBot `MediaStore.save_file` 和 `context.wire.to_wire`，生成 1280×720 的 `function_call_output.output=[input_text,input_image]`。OpenAI SDK 的本地类型验证通过，历史里只保存媒体引用，wire 请求才含 data URL。实验没有向真实模型供应商发请求。

将工具转成 `type=function, name, description, parameters=input_schema, strict=false`，25 个 schema 均通过 JSON Schema 检查和 OpenAI SDK 本地工具参数类型验证。没有改写官方描述、参数和名称，当前浏览器工具名与 PalBot 的既有工具名无冲突。正式注册时发现重名应一致地拒绝或加命名空间，再由可信路由表还原官方名字。MCP 的工具错误、协议错误是两种状态；`structured_content` 这次截图未提供，按类型接收，未把整个 MCP JSON 或 base64 并入正文。

| 发送内容的估算依据 | UTF-8 字节 |
| --- | ---: |
| 25 项官方 schema 转 Responses，紧凑 JSON | 19,304 |
| 11 项验证用 schema，保留描述和参数 | 8,760 |
| 同版本 CLI 安装包内的官方 Skill 正文 | 16,122 |
| CLI 合成页单次 `open` / 显式 `snapshot` 实际输出 | 300 / 413 |

11 项为导航、快照、查找、点击、输入、按键、tab、截图、关闭、下拉选择、等待。字节与供应商实际输入 token 不同，模型请求中的 schema 可能反复随请求发送或命中供应商缓存，CLI Skill 则可按需读取但正文可能继续留在历史。MCP 本次 `instructions` 为空，官方 schema 已足够让测试调用脚本完成操作。真实模型能否稳定自行选择工具、何时刷新 ref、是否误用文件与超时，需要后续模型行为验收。宿主用很短的权限与恢复说明即可，暂不要求另外加载浏览器操作 Skill。

### 独立、共享与竞争

| 结构 | 实测 |
| --- | --- |
| 三个 Agent、三个 stdio MCP Server，各用 `--isolated` | 三方并发导航、各自填写内容与点击、打开第二 tab 并切回。三份列表各两个 tab，均无其他 Agent 的标题或输入。三个本地按钮都叫 `e5`。把秘书拿到的裸 `e5` 发给 Worker，Worker 自己变为计数 2，秘书仍是 1。ref 必须随当前会话、页面与页面代际理解。 |
| 同一个 stdio MCP Client 并发两个请求 | tab A 导航到延迟页。服务已接到请求时让另一调用选择 tab B，切换先返回。导航确实发生在 A，随后该导航回执的 Page 标题却是 B。这同时证明请求重叠和回执竞态，应在**单个会话**串行。 |
| 单一 MCP Client 的两个命名 Context | 用 `browser_tabs(action=new, isolatedContext=…)` 建两个 Context 后，第一个登录 a，第二个仍未登录。两边的 tab 同时出现在列表里，可直接切回第一个。隔离的是网页存储，tab 可见性和当前选择仍由同一个 Client 管理。 |
| 三个 CLI 命名会话 | 以三个不同名字，分别经官方 CLI 完成 open/snapshot、ref 点击、tab-new/list/select、close。三方均有独立两 tab，也都生成 `e5`。同名会话共享 daemon 和当前 tab，命名应取自可信 Agent 身份；仅改变 cwd 在未找到 `.playwright` 时会退回包键。 |
| 一个持久 Chrome、三条 CDP 附加连接 | 三条连接初始都看同一页。逐个新建 tab 后，三条连接各自保持自己的当前 tab，但每条连接都列出全部 tab，可以显式选择另一个 Agent 的 tab。关闭一个附加客户端未关闭外部 Chrome，剩余连接仍能观察。独立 tab 便利了并行，本次官方接口没有建立授权隔离。 |

### 登录共享三种候选

| 候选 | 更新、注销与重启 |
| --- | --- |
| 一个专用持久 Profile，多 Agent 各开 tab | 所有连接看见同一 cookie 和 Local Storage。A 切换为登录 b 后，B 重新观察得到 b，A 注销后 B 重新观察得到 `none/invalid/none`。浏览器所有者用 CDP `Browser.close` 让专用 Chrome 正常退出，重启同一 Profile 后读取到 `a/valid/a`。只发 SIGTERM 紧接着重启的对照读到 `none/invalid/a`，本次没有完整持久化 cookie。已打开页面的文案更新仍由网站自身决定。 |
| 一个授权 storageState 文件，初始化两个 `--isolated` Context | 两方都是 `a/valid/a`。A 更新到 `b/valid/b` 或只清除本地状态，B 仍是 `a/valid/a`。关闭重建 A 用旧种子重新得到 a；A 向网站注销共同的 a 后，B 仍携带 cookie a 和 local a，但服务端已是 invalid。再次从原 JSON 重建也得到 `a/invalid/a`。临时文件为 0600。 |
| 各自独立持久 Profile | Profile 1 登录 a，Profile 2 同时仍是 `none/invalid/none`。两边正常关闭重开后保持原状态。对 Profile 1 重复启动第二个独立 Chrome 时，官方 MCP 返回 Profile 已占用；服务端把其会话标为过期后，Profile 1 本地状态还在，服务端拒绝。 |

合成登录说明 cookie/Local Storage 的传播和持久化，尚未覆盖 IndexedDB、Session Storage、系统钥匙串、站点 MFA、设备绑定或真实同账号策略。storageState 是授权材料的副本。应由用户选择专用浏览器资料、使用范围和可共享的任务，后端把目录或种子保存在工作区外的受保护位置，读入时只给服务器固定文件路径。模型无需看到 seed 文件、cookie 值、浏览器私人目录或调试端口。用户撤销授权时，关闭对应会话并处理共享种子；站点侧注销仍由站点控制。

## 资源与进程回收

### 实验方法

每轮启动 N 个有各自 stdio 的 MCP Client，握手结束后并发发出首个导航。启动墙钟从首批导航发出计到全数返回，因此含 Browser 的延迟启动，计时不含 Node 初始化、SDK 握手和安装。空闲页没有主动任务。活动页每个有 80 条合成列表，`setInterval` 每 85ms 运行约 12ms 的 JS，客户端在相同窗口做五轮 `browser_snapshot` 和 `browser_find`。按 1、2、3、5、5、3、2、1 的次序重复。每阶段每约 0.45 秒取进程样本，取六个区间中位数。

从 `ps -axo pid=,ppid=,rss=,time=,command=` 按独有的 run 目录识别 Node server，沿 PPID 收集实际子树。RSS 为样本中各进程 RSS 之和（MiB），包含共享页重复计数，仅用于对照规模。CPU 以相邻样本中同一 PID 的累计 CPU 时间差 / 墙钟计算，100% 为一核。短命进程可能漏采，Node、Chrome 主进程和 Chrome helpers 计在同一子树中。此实验没有测真实网站峰值、长时间内存变化或 PalBot/模型其他工作负载。

| 并发会话 | 首批导航墙钟（秒，两轮） | 快照 / 查找 p50（毫秒，两轮中位） | 空闲 / 活动 RSS 合计（MiB，两轮中位） | 空闲 / 活动 CPU（% 单核，两轮中位） | Node / Chrome 主进程 / Chrome 进程共计 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 0.54 / 0.62 | 8.8 / 6.5 | 790 / 812 | 1.7 / 17.2 | 1 / 1 / 7 |
| 2 | 0.97 / 0.90 | 7.3 / 8.1 | 1,527 / 1,513 | 4.4 / 36.5 | 2 / 2 / 14 |
| 3 | 1.41 / 1.33 | 15.3 / 9.4 | 2,128 / 2,061 | 11.1 / 57.1 | 3 / 3 / 21 |
| 5 | 2.97 / 2.10 | 13.3 / 10.1 | 3,386 / 3,540 | 10.5 / 84.3 | 5 / 5 / 35 |

Chrome 进程共计包含主进程。八轮正常关闭后，所记录的子树均清空。五路未触发上游并发限制，但单机短测没有给出生产并发上限。 本轮实验自有进程、临时授权材料、Profile 和 CLI 会话记录均已清理。

### 生命周期

| 操作 | 实测 |
| --- | --- |
| 正常关闭 | 对 Worker 1 调 `browser_close` 后按该客户端退出 stdio，其 9 个观察到的进程均退出，秘书和 Worker 2 仍可观察。另一个会话直接退出 SDK context，原先观察的 9 个进程也全部退出。 |
| SDK 等待超时 | `read_timeout_seconds=0.30` 约 0.302 秒返回 `MCPError`。合成服务在响应前已经计入一次副作用。稍后快照显示导航已完成，另一 Agent 正常。 |
| 取消请求 | 服务端确认收到浏览器请求后，取消 SDK 等待 task，约 0.011 秒看到 `CancelledError`，服务端副作用仍为 1，下一次快照看到新页面。取消的精确时刻与页面执行进度有关，不能把客户端取消解释成站点回滚。 |
| Node server 被 SIGKILL | SDK 返回 `MCPError`，其他会话继续工作。该会话先前观测 9 个进程，关闭客户端后等 5 秒仍有 4 个 Chrome 相关子进程。实验按快照中的 PID 和命令核对身份后定向清理，最终无实验进程残留。正常关闭的通过结果不能覆盖此反例。 |
| 断线、跨班 | 这是设计推断。活的浏览器和当前 tab/ref 都是运行时状态；跨班只需可信绑定、经授权的 Profile/seed 标识、最后确认的 URL 或业务进度。重开后先观察，已有副作用按业务证据判断。进程异常后由能确定所有权的一方回收，附加现有 Chrome 的客户端只断开自身连接。 |

### 复现入口

使用权限为 0700 的临时目录安装上述版本，浏览器地址指向一个自己持有的回环站点。以下为实际 SDK 协商、调用和三路并发核心。实验另用上述表格描述的合成端点、Chrome 关闭方式和进程采样重复测试。

```sh
npm install --ignore-scripts --no-audit --no-fund @playwright/mcp@0.0.86 @playwright/cli@0.1.25
uv run --no-project --python 3.11 --with 'mcp==2.3.0' python probe.py
```

```python
import asyncio
from pathlib import Path
from mcp import Client, StdioServerParameters

async def probe(owner, url):
    output = Path(owner).resolve()
    output.mkdir(exist_ok=True, mode=0o700)
    program = Path("node_modules/@playwright/mcp/cli.js").resolve()
    chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    temp = output / "tmp"
    temp.mkdir(exist_ok=True, mode=0o700)
    args = [str(program), "--headless", "--isolated", "--no-webmcp",
            "--output-dir", str(output), "--executable-path", chrome]
    config = StdioServerParameters(command="node", args=args, cwd=str(output),
                                   env={"TMPDIR": str(temp)})
    async with Client(config) as client:
        names = [tool.name for tool in (await client.list_tools()).tools]
        assert "browser_snapshot" in names
        for name, arguments in (("browser_navigate", {"url": url}),
                                ("browser_snapshot", {}), ("browser_close", {})):
            result = await client.call_tool(name, arguments)
            assert not result.is_error, (owner, name, result)
        print(owner, client.protocol_version, len(names))

async def main():
    await asyncio.gather(*(probe(name, f"http://127.0.0.1:8000/?id={name}")
                           for name in ("secretary", "worker-one", "worker-two")))

asyncio.run(main())
```

对 storageState 的实验在种子 server 增加 `--caps storage`，登录后用 `browser_storage_state` 导出。两个新 server 各用 `--isolated --storage-state <同一经过授权的文件>`。持久实测将 `--isolated` 换成不同的 `--user-data-dir`，测试锁时重复填同一个目录。共享实测先用旧目录由所有者启动回环 CDP，三个只传 `--cdp-endpoint` 的 server 分别执行 `browser_tabs {action:"new"}` 和 select。动作取消对照用一个服务器先记账、再延迟 1.45 秒响应的 `/commit-slow`，客户端超时或取消后再次观察。用 `browser_snapshot` 确认页面名和 counter，单连接竞争按“服务收到慢导航 → 同客户端选择第二 tab → 检查导航回执与实际 tab”执行。用 `--session` 命名 CLI 会话，在同一临时工作区建立 `.playwright` 标记；复跑可设 `PWTEST_DAEMON_SESSION_DIR` 把此版本的 CLI 注册记录留在临时目录。关闭时逐名调用 `close`。

## PalBot 最小接线与待决问题

| 现有代码 | 最小接线候选 |
| --- | --- |
| `src/palbot/tooling/tools.py:1661–1699`、`core/agent.py:440–549,805–836,1141–1184` | 只加一个 MCP 连接与结果适配模块，使用 SDK，读官方工具列表并选择白名单。在现有角色工具清单加入动态 schema，用现有 `run_tool` 的 dispatch 和 `function_call_output`。沿用每回合顺序执行工具的 loop。必要时给同一浏览器会话加宿主侧串行保护，覆盖其他入口和后台操作。 |
| `tasks/worker_main.py:164–179`、`tasks/worker_runtime.py:409–438,489–511`、`tasks/worker_protocol.py:13–39` 和 `runtime.py` | 复用 Worker RPC 的可信 `ToolContext` 和监督端所有权。秘书和每个使用浏览器的 Worker 都拥有各自会话，宿主用身份选连接，模型参数里无需加 `sessionId`。Worker 当前 RPC 返回文字及状态，若截图需要跨进程，传其媒体引用或受控路径，避免经 1 MiB 帧直接塞任意 base64。Runtime 停服、Worker 退班可触发关闭。 |
| `media/store.py:146–227`、`context/wire.py:238–306`、`tooling/output.py:117–159` | 复用已实测的图文输出。外部文本加数据来源提示，文本/诊断共用预算。浏览器长快照优先 find、指定深度或保存到该会话的受控文件。沿用图像和普通工具结果的存储与注水，浏览器文件需由可信返回路径校验。 |
| `core/turn_control.py:44–89` 和 `tooling/security.py:386–509` | 在现有审批和停止入口传递可校验的调用身份、浏览器轨道及操作授权。只开放必要官方 schema，`--no-webmcp`；代码执行、Cookie/Storage 导出、文件上传、个人 Profile 附加需要明确功能授权，暂不纳入。SDK 取消连接到现有停止信号，超时或断线返回结果未知，依据读到的状态收尾。现有 Shell 命令许可不能替代浏览器授权与外部导航边界。 |

**改动量判断。** 协议握手、工具发现和图文结果的核心已由 SDK/Playwright 完成，预计需要一个小适配模块，外加 `core/agent.py`、`tooling/tools.py`、Runtime 与 Worker RPC 的几个现有接线点；界面和会话持久化架构没有直接接入需求。复杂点是工具权限定义、生命周期与异常进程归属验证，不能用能跑通几次调用的 demo 衡量。不要把 Worker 的 5 个席位直接当作浏览器上限或五个预启动 Browser。

**CLI 仍是可用对照。** 它已有按名字的独立会话、快照和截图。现有 Shell + 官方 Skill 可用来验证工作流，且暂不需要接进 MCP；日常使用仍须约束任意命令、身份和路径，脱离短命令进程的 daemon 也需负责关闭。MCP 提供现成参数 schema、可识别错误和图片块，适合希望让秘书和 Worker 用相同工具接口的运行时。若下一轮权限或异常回收的成本超出预期，再拿同一合成脚本对照 CLI，而无需重造另一套浏览器操作工具。

**并发与登录的待决选择。** 同一 MCP 会话应串行，多个独立会话可同时工作。先按真正需要浏览器的任务延迟启动并及时关闭，观察真工作负载、机器余量和启动时延。出现内存压力、长期资源增长、账号并发限制，或拒绝服务时再定全局预算或排队。现有证据支持各自持久 Profile，以及明确授权时用一份 storageState 初始化多个独立会话。共享 Chrome+tab 仅在用户确实要求即时同登录态、且愿意把浏览器作为共享资源时再谈，可靠的标签归属、动作串行与人工接管会增加工程成本。真实模型、网站登录、MCP 执行时的 Seatbelt 与网络边界、全量失败清理和长期资源占用留给后续验收。
