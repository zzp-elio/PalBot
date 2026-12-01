# 启用 Chrome 浏览器工具

PalBot 的秘书和长期 Worker 可以并行使用同一个获授权的 Chrome Profile。每个 Agent 有自己的官方 Playwright MCP 连接和标签组。Chrome 持有网站登录状态，扩展登记各连接的标签。功能默认关闭。

## 安装与开启

1. 准备 Chrome 和 Node.js 20 或更新版本。在准备共享的 Chrome Profile 中，从 Chrome Web Store 安装 [微软官方 Playwright Extension](https://chromewebstore.google.com/detail/playwright-extension/mmlmfjhmonkocbjadbfplnigmagldckm)。在 `chrome://version` 的 Profile Path 中确认最后一段，例如 `Default` 或 `Profile 2`。
2. 在 PalBot 源码目录执行 `uv sync --locked`，再运行 `uv run python scripts/setup_browser_mcp.py`。安装产物位于 `~/.palbot/browser-mcp`。安装脚本也可用 `--install-dir` 输出到其他目录用于验收。
3. 编辑 `~/.palbot/config.toml`，填入 `browser_enabled = true` 和 `browser_profile_dir = "Default"`，按实际 Profile 修改后重启 PalBot。独立 Chrome 可配置 `browser_user_data_dir` 与 `browser_executable`。浏览器启动时保持可视。
4. 首次使用每个 Agent 时，在 Chrome 的官方连接页面确认 Agent 和要共享的页面，再点 Allow。重新接手留存的页面时，可在官方选页界面选相应灰色标签组。Chrome 已打开后，PalBot 后续通过官方后台模式操作。

浏览器连接按需启动。需要关闭这项功能时将 `browser_enabled` 设为 false 并重启。结束浏览器工作可要求秘书执行断开。断开和退出会回收对应的 MCP 进程，Chrome 和标签保持原状。

手动连接是默认方式。选用自动连接时，把同一 Profile 的 Playwright Extension token 设为受保护环境文件中的 `PALBOT_BROWSER_EXTENSION_TOKEN`。PalBot 只将其交给自己的浏览器 MCP 子进程。使用自动连接时，可以在任务开始前自行展示 Chrome，再切回原应用。令牌轮换后，已连接的客户端需通过扩展 Manage clients 或 PalBot 断开。

## 使用和接手

- 普通导航、查看、查找和截图按当前权限执行。点击、输入、按键、表单、确认对话框或关闭标签都需要当次审批，因为页面上的按钮和 ref 无法描述账号副作用。Worker 可以在现有用户入口请求该次审批。入口不可用或已有审批时，Worker 会报告并可按新指示继续。
- 需要人工登录、验证码或二次验证时，按回报找到 Chrome 的 Agent 标签组并手动完成。恢复后先抓新快照并核对 URL 和目标，Worker 可通过现有任务消息续做。
- 用户可以移动窗口和切换应用。最小化后的持续操作暂不保证。页面自己弹出的标签可能抢焦点或没有归到正确连接，遇到弹出页或标签列表有意外变化时在 Chrome 手动处理。恢复需要重新核对标签并观察，收到结果未知时先检查页面实际状态。
- 文本和截图可能包含网页信息。浏览器结果沿用工具预览和会话媒体存储，截图引用随会话保存。用户确认的任务和当次操作是授权依据。

## 当前版本与替换条件

安装使用锁定的 `@playwright/mcp@0.0.86`、`playwright-core@1.66.0-alpha-2026-11-18` 和商店版 Extension 0.6.0。npm 依据锁文件校验下载包。PalBot 校验原始 JS，应用 [微软 PR #44101](https://github.com/microsoft/playwright/pull/44101) 的单条运行时修改，核验更新后的 SHA-256，再从官方 MCP 提取工具 schema。补丁来自提交 `4e325fd97cbedbd3599a8eb2d9ab60987283b4bc`，源码使用 Apache-2.0。npm 的缓存随安装临时目录清除。

更换包版本后需要重新验证补丁适用性和安装摘要。含等价修复的正式版本通过并行、焦点及生命周期回归后，可以去掉临时补丁并更新锁定版本。若本机提示安装不匹配，先将现有的 PalBot 专用安装目录移到备份位置，再执行安装。[决定 055](../decisions/055-浏览器V1接入.md) · [联机验收](../testing.md#浏览器联机验收)
