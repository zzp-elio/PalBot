<p align="center">
  <img src="docs/assets/hero.svg" alt="PalBot — Built for long-term collaboration" width="100%">
</p>

<h1 align="center">为长期协作而生的个人 Agent。</h1>
<p align="center"><strong>Persistent Memory · Background Tasks</strong></p>
<p align="center">基于 MIRIX 的长期记忆与独立后台任务系统，构建持续协作的个人 Agent。</p>

<p align="center">
  <a href="https://github.com/zzp-elio/PalBot/releases/latest"><img alt="Release" src="https://img.shields.io/github/v/release/zzp-elio/PalBot?style=flat-square&color=6355b5"></a>
  <a href="https://github.com/zzp-elio/PalBot/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/zzp-elio/PalBot/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white">
  <img alt="macOS Apple silicon" src="https://img.shields.io/badge/macOS-Apple%20silicon-363c4d?style=flat-square&logo=apple&logoColor=white">
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/License-MIT-398b70?style=flat-square"></a>
</p>

<p align="center">
  <a href="#核心体验">核心体验</a> &nbsp;·&nbsp;
  <a href="#快速启动">快速启动</a> &nbsp;·&nbsp;
  <a href="#架构">架构</a> &nbsp;·&nbsp;
  <a href="docs/guide/README.md">文档</a> &nbsp;·&nbsp;
  <a href="https://github.com/zzp-elio/PalBot/releases/latest">Release</a>
</p>

---

## 核心体验

### 01 · 后台任务系统

<p align="center"><img src="docs/assets/collaboration.svg" alt="示意：秘书协调并行 Worker 和子助手，后台结果回到同一个对话窗口" width="100%"></p>

在一个持续的对话中调度多个独立 Worker，无需等待长任务结束。支持并行执行、随时追加要求、任务进度查询、跨班续做与主动汇报。SQLite 任务账本持久化任务及执行状态，同一 Git 仓库的写入任务按席位协调。

[实际合成演示与复现 →](docs/guide/synthetic-background-demo.md)

### 02 · MIRIX 长期记忆

<p align="center"><img src="docs/assets/memory.svg" alt="示意：保留原始会话，通过上下文压缩管理模型输入，并可接入 MIRIX 长期记忆" width="100%"></p>

集成 [MIRIX](https://github.com/Mirix-AI/MIRIX) 记忆系统，支持长期记忆构建、后台同步、按需召回、主动检索与显式记忆。原始会话独立保留，上下文压缩与空闲 Dream 负责管理模型上下文。记忆服务独立部署，配置完成后可在 TUI 或 Telegram 中使用。

[启用 MIRIX 长期记忆 →](docs/deployment/mirix-setup.md)

### 更多能力

终端 TUI 与 Telegram 双入口 · 多模态输入 · 本地语音转写 · 定时任务 · Skills · 工具审批与可选沙箱

<sub>图为产品与架构示意。</sub>

## 快速启动

**macOS Apple silicon** · [uv](https://docs.astral.sh/uv/getting-started/installation/) · 支持 OpenAI Responses API 流式输出的模型服务

**交给 AI 安装：** [AI 安装指南](docs/deployment/ai-setup.md)（基础运行、Telegram 与 MIRIX）。

**01 — 安装**

```bash
git clone https://github.com/zzp-elio/PalBot.git
cd PalBot
uv sync --locked
```

**02 — 配置**

```bash
mkdir -p "$HOME/.palbot"
cp -n config.example.toml "$HOME/.palbot/config.toml"
cp -n .env.example .env
```

在 `~/.palbot/config.toml` 中填写模型服务信息：

```toml
model = "your-model-name"
base_url = "https://your-provider.example.com/v1"
stt_provider = "none"  # 纯文字试用；避免首次下载语音模型
```

在本地 `.env` 或进程环境中填写 `PALBOT_API_KEY`。

**03 — 开始对话**

```bash
uv run palbot
```

默认打开 TUI，后台任务、定时任务和上下文压缩无需 Telegram 即可使用。首次试用建议指定专用工作区。

### 启用完整体验

| 扩展 | 安装指南 |
| --- | --- |
| **MIRIX 长期记忆** | [部署与接入](docs/deployment/mirix-setup.md) · 独立记忆服务，clone PalBot 不会自动安装。 |
| **Telegram** | [Bot 创建与接入](docs/deployment/telegram-setup.md) · 配置后可在 TUI 启动时同时使用，也可单独启动。 |

<details>
<summary><strong>可选能力与配置</strong></summary>

| 能力 | 配置 |
| --- | --- |
| 本地语音 | `stt_provider = "local"`，首次启动可能下载约 838 MB 模型。 |
| 联网搜索 | 设置 `TAVILY_API_KEY`。 |
| Skills | 在 `~/.palbot/skills/<name>/SKILL.md` 中定义技能。 |

[配置模板](config.example.toml) · [环境变量模板](.env.example)

</details>

> [!IMPORTANT]
> PalBot 可以执行本地工具，并将相关上下文发送给配置的模型服务。默认审批模式为 `default`，终端沙箱默认关闭，Worker 默认 Turbo。请在可信任务和专用工作区中试用；[权限与沙箱说明](docs/guide/05-security-and-permissions.md)。

## 架构

<p align="center"><img src="docs/assets/architecture.svg" alt="PalBot 系统架构：用户输入、SQLite Inbox、秘书、后台调度器、独立 Worker、一次性 Subagent、JSONL 会话与 MIRIX" width="100%"></p>

[可编辑架构图（Excalidraw 源文件）](docs/assets/architecture.excalidraw) · 下载后在 [Excalidraw](https://excalidraw.com/) 中打开。

| 角色 | 职责 |
| --- | --- |
| **Secretary** | 持续对话、任务协调、结果消费与长期记忆。 |
| **Worker** | 独立进程、独立任务资料与会话，支持跨班续做。 |
| **Subagent** | 内存中的一次性短任务，向派出者返回最终结果。 |

三种角色共享 Agent Loop。SQLite 持久化消息、任务、班次和作业状态，JSONL 保存各自的会话。最多五个长期班次并发，同一 Git 仓库共享写入席位；重启恢复已登记待办，不自动重放中断的模型或工具调用。

[后台任务与恢复机制 →](docs/guide/06-background-workflow.md)

## 使用指南

| 入口 / 能力 | 操作 |
| --- | --- |
| 交互式 TUI | `uv run palbot` |
| 独立 Telegram 后端 | `uv run palbot --telegram` |
| 只读会话历史 | `uv run palbot --history` |
| 任务查询与停止 | `/tasks` · `/task <任务ID>` · `/task_stop <任务ID> <班次ID>` |
| 运行日志 | `~/.palbot/logs/` |

TUI 与 Telegram 使用统一 Agent 后端。TUI 启动时可同时启用 Telegram；独立 Telegram 模式无需打开 TUI，但 Mac 和后端需保持在线。不要同时启动两个后端。支持兼容 CLI（`--cli`）及指定历史文件（`--history-file`）。完整用法、退出与升级操作见 [使用与技术指南](docs/guide/README.md)。

## 开发与测试

```bash
uv sync --locked
uv run ruff check .
sh scripts/test_background_workflow.sh tests
```

CI 使用锁定依赖、临时 HOME、合成数据和服务替身完成隔离回归及构建。v0.1.0 的 [macOS CI](https://github.com/zzp-elio/PalBot/actions/runs/46259102207) 通过 1110 项测试。

<details>
<summary><strong>源码结构与开发过程文档</strong></summary>

```text
src/palbot/
├── core/       # Agent Loop、流式事件、回合控制
├── context/    # 会话、上下文压缩、模型输入投影
├── tasks/      # SQLite Inbox、Worker、子助手、Shell
├── memory/     # MIRIX 与记忆同步
├── channels/   # TUI、Telegram、CLI
├── media/      # 多模态与语音
├── tooling/    # 工具、权限、沙箱、Skills
└── runtime.py  # 运行时装配
```

[AGENTS.md](AGENTS.md)、[STATE.md](STATE.md)、[任务卡](docs/tasks/) 以及 [技术决定](docs/decisions/README.md) 和 [调研记录](docs/research/README.md) 是 PalBot 开发过程中的协作、设计与验收文档，保留用于追溯工程演进，不是运行产品所必需的配置。

[测试说明](docs/testing.md) · `uv run python scripts/check_tasks.py`

</details>

## License

[MIT](LICENSE) · [第三方许可](LICENSES/nanobot-MIT.txt)

当前已验收 macOS Apple silicon；Linux、Windows 和 Intel Mac 尚未作为正式验收平台。真实模型、Telegram 与 MIRIX 的表现取决于服务及配置。

<p align="center">
  <img src="docs/assets/logo.svg" alt="PalBot" width="64">
</p>

