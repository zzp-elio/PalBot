# Telegram 无界面运行与可选 LaunchAgent

尚未创建 Bot 或配置身份？先看 [Telegram 接入指南](telegram-setup.md)。

PalBot 可以直接在终端运行 `--telegram`。用户级 LaunchAgent 是可选的登录会话部署方式，使用同一个后端入口。本文交付的是 [plist 占位模板](org.palbot.telegram.plist.example) 和验证说明。真实路径、安装和启用需另行选择。

## 手动运行与配置

保留原来的 `uv run palbot --telegram`。要固定密钥环境文件，用 PalBot 自己的参数，放在 `palbot` 之后。

```sh
uv run palbot --telegram --env-file /absolute/path/to/private/palbot.env
```

| 来源 | 作用 |
| --- | --- |
| 启动进程的 `HOME` | 普通配置读取该 HOME 下的 `.palbot/config.toml`。实例锁及新账本 `.palbot/tasks-v1.sqlite` 也使用该 HOME。 |
| `--env-file` | 只在 `--telegram` 可用，接受绝对路径。缺失、不可读或非普通文件会退出并指出路径。遇到错误不会搜索其他目录的 `.env`。 |
| 省略 `--env-file` | 延续原有 dotenv 搜索。已经设置的进程环境变量仍优先于文件值。 |
| 普通设置 | TOML 中已写的键优先，其次是旧环境变量，最后是内置默认。若依赖 `workspace`、`session_path` 的相对路径或工作目录默认值，其解析仍可随工作目录变化。部署时可在 TOML 中给这两项选绝对路径。 |

密钥和身份可按 [`.env.example`](../../.env.example) 放在私有文件，建议只给本用户读写权限。TOML 不接收密钥字段。HOME 由启动环境提供，显式密钥文件含 HOME 会提示移除，避免锁与配置落到不同目录。参数只传文件路径，模板也只包含路径。保留旧普通环境变量兼容，请把新环境的普通设置写在 TOML。

原交互 TUI 和兼容 CLI 沿用原启动方式。另一个终端可用 `--history` 查看公共历史，必要时加 `--history-file /absolute/path/to/session.jsonl`。查看历史时不用 `--env-file`，它不会启动第二个后端。

## 模板里的路径

| 字段 | 后续选择实际路径时的含义 |
| --- | --- |
| `ProgramArguments` 前两个元素 | 已有 uv 环境的绝对 Python 路径和同一 checkout 的 `src/palbot/__main__.py`。解释器和入口须来自同一 checkout 所用环境。 |
| `WorkingDirectory` | 显式工作目录。用于既有相对路径和工作目录默认值。 |
| `EnvironmentVariables.HOME` | 要使用的用户 HOME。手动启动同一实例时也应使用这个 HOME。 |
| `--env-file` 后的元素 | 密钥环境文件的绝对路径。没有依赖登录 shell 展开变量或 `~`。 |

`RunAtLoad` 表示将来经用户启用并加载模板时启动一次。模板没有 `KeepAlive` 或 watchdog。手动入口和同 HOME 的用户服务实例不能同时运行，按原单实例锁拒绝第二次启动。机器睡眠、关机或断网时无法保证在线。

独立入口遇到无法继续的 Telegram 渠道错误时会记录原因、清理运行时并以非零状态退出。可恢复的网络错误仍会重试。TUI 同时使用 Telegram 时，渠道失败只报告错误，本地对话仍可继续。

手动运行时用 Ctrl+C 或向该 PalBot 进程发送 SIGTERM 走正常退出。进程先停止派工并向 Worker 发出停止请求，再关闭 Telegram，受管作业清理完成后才关闭账本。只有受管作业在回收和停写核对范围内。Worker 默认 Turbo，Shell 默认无额外 OS 沙箱。

同一个 V1 账本重启时会继续已登记的待办并核对未结算班次。Telegram 发送尝试只存在于当前进程，原回复可在共同历史中查阅。从旧部署升级前请按[后台任务指南](../guide/06-background-workflow.md#从旧库切换)核实停写和备份。

模板可用 `plutil -lint docs/deployment/org.palbot.telegram.plist.example` 做静态解析。模板已有静态检查和假组件验收，实际服务安装和长期在线效果须在所选 Mac 上另验。
