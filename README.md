<h1 align="center">PalBot</h1>

<p align="center"><strong>一个对话窗口，多项后台任务，持续跟进。</strong></p>
<p align="center">Your personal agent, across tasks and across time.</p>

<p align="center">
  <a href="https://github.com/zzp-elio/PalBot/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/zzp-elio/PalBot/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white">
  <img alt="macOS Apple silicon" src="https://img.shields.io/badge/macOS-Apple%20silicon-555555?logo=apple&logoColor=white">
  <img alt="Responses API" src="https://img.shields.io/badge/API-Responses-555555">
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/License-MIT-green.svg"></a>
</p>

<p align="center">
  <a href="#为什么做-palbot">为什么做 PalBot</a> ·
  <a href="#核心能力">核心能力</a> ·
  <a href="#快速启动">快速启动</a> ·
  <a href="#架构">架构</a> ·
  <a href="#开发与测试">开发与测试</a>
</p>

---

PalBot 是一个运行在 Mac 上的个人技术秘书。

它不以替代专业的 Coding Agent 为目标，而是关注另一件事：**让一个助手持续理解你的工作，协调多个任务，并在合适的时候主动回来汇报。**

## 为什么做 PalBot

当一个 Agent 开始执行耗时任务时，你不应该只能等待它结束，或者再开一个互不相干的会话。

PalBot 将负责交流的秘书与执行长任务的 Worker 分开。你可以随时询问进度、补充要求、调整方向，也可以在同一个窗口里聊完全不同的事情。任务告一段落后，结果回到秘书；需要继续时，原 Worker 可以沿用自己的任务资料和会话，开启下一班。

下面是一个使用场景示意，并非真实模型对话截图：

> **你：** 帮我调研一下这个开源项目，整理一份架构分析。  
> **PalBot：** 已交给后台 Worker，你可以继续处理其他事情。
>
> **你：** 另外，帮我看看今天这个项目的测试情况。  
> **PalBot：** 好的，我来检查。
>
> *后台 Worker 完成初稿后，秘书收到结果并主动跟进。*
>
> **你：** 让刚才那个 Worker 再重点分析一下它的记忆模块。

[查看实际合成演示与复现命令 →](docs/guide/synthetic-background-demo.md)

演示来自隔离集成测试：真实 Worker 进程、受管 Shell、SQLite 与 JSONL，模型及 Telegram 网络使用替身。它验证的是程序接线与任务闭环，而不是模型理解能力。

## 核心能力

| 能力 | 说明 |
| --- | --- |
| **一个持续的对话窗口** | TUI 与 Telegram 私聊共享秘书和会话，支持流式正文、插话、中断与只读历史查看。 |
| **后台任务与跨班续做** | 长期 Worker 独立进程执行；支持派工、排队、跟进、续做与主动汇报。 |
| **一次性委派与受管 Shell** | 短任务交给轻量子助手；长命令可转入后台，查询输出、跟踪完成状态并停止。 |
| **长期记忆** | 可接入独立 MIRIX 服务，支持自动记忆同步、按需召回、主动检索与显式记忆。 |
| **长上下文管理** | 根据实际模型用量触发压缩，保留近期完整响应组；空闲时可进行 Dream 整理，原始会话仍可查看。 |
| **多模态交互** | 图片、音频附件、本地语音转写、语音回复与 Telegram 文件交付。 |
| **定时任务与 Skills** | 一次性或周期定时任务；每轮刷新技能清单，按需加载 Markdown Skills。 |
| **执行控制与可观测性** | 工具审批、敏感路径规则、可选 macOS Seatbelt 沙箱、脱敏及关联日志。 |

## 架构

```mermaid
flowchart TB
    U["用户 · TUI / Telegram / CLI"] <-->|"持续对话"| R["秘书 Runtime"]
    R <-->|"输入 / 结果"| I[("SQLite Inbox & 任务账本")]
    R -->|"派工 / 控制"| W["长期 Worker · 独立进程"]
    W -->|"结果与状态"| I
    R --> S["一次性子助手"]
    W --> S
    S -.->|"最终结果回派出者"| R
    S -.->|"最终结果回派出者"| W
    R --> A["共享 Agent Loop"]
    W --> A
    S --> A
    A --> M["Responses API"]
    A --> T["工具与受管 Shell"]
    R --> H[("各自的 JSONL 会话")]
    W --> H
    R <-->|"可选记忆同步与检索"| L["MIRIX"]
```

**三种执行角色，一套共享 Agent Loop。**

- **秘书**负责用户交互、任务协调、结果消费与长期记忆。
- **长期 Worker**拥有独立任务资料、会话和执行班次，可跨时间续做。最多五个长期班次并发，同一 Git 仓库的路径别名与 worktree 共享写入席位。
- **一次性子助手**在内存中完成短任务，最终结果或失败返回派出者，不占用长期 Worker 席位。

SQLite 保存已受理消息、任务、班次和作业状态；JSONL 记录秘书与 Worker 各自的会话。重启后恢复已登记待办并核对未结算班次，不自动重放已中断的模型和工具调用。

[后台任务与恢复机制](docs/guide/06-background-workflow.md) · [技术指南](docs/guide/README.md)

## 快速启动

目前实际验收的平台为 **macOS Apple silicon**。需要 [uv](https://docs.astral.sh/uv/getting-started/installation/) 和支持 **OpenAI Responses API 流式输出**的模型服务。项目默认使用 Python 3.11。

### 1. 安装

```bash
git clone https://github.com/zzp-elio/PalBot.git
cd PalBot
uv sync --locked
```

### 2. 配置模型

```bash
mkdir -p "$HOME/.palbot"
cp -n config.example.toml "$HOME/.palbot/config.toml"
cp -n .env.example .env
```

编辑 `~/.palbot/config.toml`，将占位值替换为自己的模型服务配置：

```toml
model = "your-model-name"
base_url = "https://your-provider.example.com/v1"

# 首次试用建议指定专用测试目录（先创建该目录）
# workspace = "~/projects/palbot-playground"

# 纯文字试用可先关闭本地语音模型下载
stt_provider = "none"
```

在项目的 `.env` 或进程环境中设置：

```dotenv
PALBOT_API_KEY=your-api-key
```

### 3. 开始对话

```bash
uv run palbot
```

默认打开交互式 TUI。首次使用可以让 PalBot 阅读一个测试项目，或将一个调研任务委派到后台。

### 可选能力

| 功能 | 配置与说明 |
| --- | --- |
| Telegram | 设置 `TELEGRAM_BOT_TOKEN` 和 `OWNER_ID`；可随 TUI 使用，也可运行 `uv run palbot --telegram`。[部署指南](docs/deployment/telegram-headless.md) |
| MIRIX | 默认关闭。接入独立记忆服务，配置 API、身份与 Core 只读连接。[部署指南](docs/deployment/mirix-local.md) |
| 本地语音转写 | `stt_provider = "local"`，首次启动可能下载约 838 MB 的语音模型。 |
| 联网搜索 | 配置 `TAVILY_API_KEY`。 |
| Skills | 将 `SKILL.md` 放入 `~/.palbot/skills/<name>/`；内置 `skill-creator` 首次启动安装，已有副本保留。 |

完整选项见 [config.example.toml](config.example.toml) 和 [.env.example](.env.example)。

> [!IMPORTANT]
> PalBot 会执行本地工具，并将相关上下文发送给你配置的模型服务。本地运行不等于完全离线。默认审批模式为 `default`，终端沙箱默认关闭；Worker 默认 Turbo。请先在专用工作区试用，勿交付不可信或未经确认的操作。沙箱不是完整的安全隔离边界。[权限与沙箱说明](docs/guide/05-security-and-permissions.md)

## 常用操作

| 命令 | 用途 |
| --- | --- |
| `uv run palbot` | 交互 TUI |
| `uv run palbot --telegram` | 独立 Telegram 后端（Mac 需在线） |
| `uv run palbot --cli` | 兼容终端入口 |
| `uv run palbot --history` | 只读查看会话 |
| `/tasks` | 查看后台任务 |
| `/task <任务ID>` | 查看任务详情 |
| `/task_stop <任务ID> <班次ID>` | 请求停止指定班次 |

同一 HOME 的交互入口与独立 Telegram 后端共用实例锁。后端运行期间可单独打开历史查看器，按 Ctrl+R 刷新；查看器退出不会关闭后端。需要指定会话文件时使用 `--history-file`。

忙碌时 Ctrl+C 中断当前回合；闲置时退出 TUI。正常退出会尝试完成清理，强制终止与断电不保证清理完成。后台任务及旧库切换见 [运行指南](docs/guide/06-background-workflow.md)。

## 源码导航

```text
src/palbot/
├── core/       # Agent Loop、流式事件、回合控制
├── context/    # JSONL、上下文压缩、模型输入投影
├── tasks/      # SQLite Inbox、Worker、子助手、Shell
├── memory/     # MIRIX 客户端与记忆同步
├── channels/   # TUI、Telegram、CLI
├── media/      # 多模态存储、语音转写与合成
├── tooling/    # 工具、审批、沙箱与 Skills
└── runtime.py  # 运行时装配与协调
```

## 查看运行日志

```bash
tail -F "$HOME/.palbot/logs/palbot.log"
tail -F "$HOME/.palbot/logs/workers/<run-id>.log"
```

通过 `turn`、`run_id` 和 `message_id` 关联回合、班次及消息。MIRIX 召回诊断见 [部署排障](docs/deployment/mirix-local.md#正式实例排障)。

## 开发与测试

```bash
uv sync --locked
uv run ruff check .
uv run python scripts/check_tasks.py
sh scripts/test_background_workflow.sh tests
```

完整回归使用隔离源码、临时 HOME、合成数据及服务替身。CI 在 macOS 上检查锁定依赖、代码规范、任务索引、隔离全量与安装包构建。

[GitHub Actions 验收记录](https://github.com/zzp-elio/PalBot/actions/workflows/ci.yml) · [测试与验收说明](docs/testing.md)

## 更多文档

| 文档 | 内容 |
| --- | --- |
| [使用与技术指南](docs/guide/README.md) | 后台工作、Agent Harness、会话与安全机制 |
| [技术决定](docs/decisions/README.md) | 设计取舍与演进记录 |
| [调研笔记](docs/research/README.md) | 开源对照、源码证据与工程验收 |
| [STATE.md](STATE.md) | 开发进度与任务索引 |

## 项目状态

PalBot v0.1.0 以 macOS Apple silicon 为验收平台，已完成隔离回归与独立安装包验证；Linux、Windows 和 Intel Mac 尚未作为本次候选验收平台。真实模型服务、Telegram 和 MIRIX 的表现取决于各自的配置及运行环境。

项目采用 [MIT License](LICENSE)，并保留 [nanobot 第三方许可](LICENSES/nanobot-MIT.txt)。版本说明见 [v0.1.0 Release](https://github.com/zzp-elio/PalBot/releases/tag/v0.1.0)。

