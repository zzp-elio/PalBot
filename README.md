# PalBot

PalBot 是运行在 Mac 上的技术秘书。用同一个对话窗口交代任务、追问进度或补充要求，后台 Worker 独立执行，结束后由秘书汇报。

例如，请秘书调研一个项目，同时继续聊另一件事。Worker 交回初稿并提出一个问题后，可以接着原来的会话回复，让原 Worker 续做。实际派工、对话、汇报和停写记录来自隔离合成测试。[合成演示](docs/guide/synthetic-background-demo.md)

- **持续对话**。TUI 和已配置的 Telegram 私聊可以共用一个秘书与会话，支持插话、正文流式展示和媒体附件。
- **后台执行**。长期 Worker 用独立班次处理任务、跨班续做。一次性子助手适合短活。受管 Shell 作业可跟踪和停止。
- **跨时间跟进**。支持定时及周期任务、可复用 Skills、上下文压缩，以及通过独立 MIRIX 服务启用的长期记忆。

## 快速启动

当前验证平台为 macOS Apple silicon。需要 [uv](https://docs.astral.sh/uv/getting-started/installation/) 和支持 **OpenAI Responses API 流式输出**的模型服务。项目默认使用 Python 3.11。在仓库根目录执行：

```sh
uv sync --locked
mkdir -p "$HOME/.palbot"
cp -n config.example.toml "$HOME/.palbot/config.toml"
cp -n .env.example .env
```

在 `~/.palbot/config.toml` 中填写模型的 `model`、`base_url`。可将 `workspace` 指定为一个专用测试目录，默认使用启动时的工作目录。把 `PALBOT_API_KEY` 写入本地 `.env` 或进程环境。正常对话会向所选模型服务发送相关上下文。

```sh
uv run palbot
```

在终端中默认打开 TUI。兼容终端入口为 `uv run palbot --cli`。同一 HOME 的交互入口和独立 Telegram 后端共用实例锁。

| 可选能力 | 配置入口 |
| --- | --- |
| Telegram 私聊 | 在环境中设置 `TELEGRAM_BOT_TOKEN` 和 `OWNER_ID`。可随 TUI 使用，也可运行 `uv run palbot --telegram`。[独立运行指南](docs/deployment/telegram-headless.md) |
| 长期记忆 | 默认关闭。配置单独的 MIRIX API、身份和 Core 只读连接后启用。[MIRIX 配置与运维](docs/deployment/mirix-local.md) |
| 本地语音转写 | 默认使用本地模型，首次启动可能下载约 838 MB。纯文字试用可先在 TOML 中设 `stt_provider = "none"`。[配置样例](config.example.toml) |
| Skills | 从 `~/.palbot/skills/<name>/SKILL.md` 读取，每轮刷新清单。首次启动会安装随包的 `skill-creator`，已有副本保留。 |

## 架构

```mermaid
flowchart LR
    User["TUI / Telegram 私聊 / 兼容 CLI"] --> Runtime["秘书 Runtime"]
    Runtime --> Core["共享 Agent 循环与工具"]
    Runtime --> Ledger[("SQLite 任务账本和 Inbox")]
    Runtime --> History[("JSONL 会话记录")]
    Runtime -->|"派工与 RPC"| Worker["长期 Worker 独立进程"]
    Worker -->|"结果入箱"| Ledger
    Worker -->|"自身历史"| History
    Runtime --> Child["一次性子助手 · 内存"]
    Worker --> Child
    Child -->|"最后结果回派出者"| Parent["秘书或 Worker"]
    Runtime --> Shell["受管 Shell"]
    Worker --> Shell
    Child --> ChildShell["独立受管 Shell"]
    Worker --> Core
    Child --> Core
    Core --> Model["Responses 模型服务"]
    Runtime -.->|"可选 API 和 Core 只读连接"| MIRIX["独立 MIRIX 实例"]
```

SQLite 保存已受理输入、任务、班次和作业状态。重启会恢复已登记待办并核对未结算班次，已中断的模型请求和工具调用保留事实而不自动重放。最多五个长期班次并发，同一 Git 仓库的别名和 worktree 共享写入席位。独立 Telegram 模式仍依赖本机在线。[后台任务、停写与升级](docs/guide/06-background-workflow.md)

## 只读查看会话历史

```sh
uv run palbot --history
uv run palbot --history --history-file /absolute/path/to/session.jsonl
```

默认读取配置中的会话路径。Telegram 后端运行期间可以另开历史窗口，按 Ctrl+R 刷新。会话包含持久回复，入口专用气泡可能只存在于 Telegram。上下文压缩为模型准备摘要，原始会话仍可查看。[压缩与 Dream](docs/decisions/044-上下文压缩与空闲Dream.md)

## 查看运行日志

```sh
tail -F "$HOME/.palbot/logs/palbot.log"
tail -F "$HOME/.palbot/logs/workers/<run-id>.log"
```

用 `turn` 串联回合、模型请求和工具，用 `run_id` 查 Worker，用 `message_id` 对照入箱。权限、日志脱敏和轮转见[权限与沙箱指南](docs/guide/05-security-and-permissions.md)。MIRIX 运维和 DEBUG 召回日志见[部署排障](docs/deployment/mirix-local.md#正式实例排障)。

## 开发与项目状态

```sh
sh scripts/test_background_workflow.sh tests
```

完整回归使用临时 HOME、合成数据及服务替身。构建、定向回归和联机诊断见[测试与验收](docs/testing.md)。源码导航见[使用与技术指南](docs/guide/README.md)，开发进度见 [STATE.md](STATE.md)。当前为 V1 候选阶段，发布计划和项目许可待确认。
