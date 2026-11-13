# PalBot 调研：各开源 Agent 的内置 / 随包 Skill

- 日期：2026-11-13（Asia/Shanghai）
- 范围：只读。Mac 上的 `/Users/zzp/zzp/oss-ref/`（machineId `43a0cf0c-e0a8-43e5-a83f-1dd64cc6137f`）加上联网对照官方仓库与文档。未改 Mac 上的任何文件。
- 目的：看各家里置了哪些 skill，哪些对「单用户、Python、macOS、CLI/TUI、用 `read_file` + 需审批的 `run_shell`」的 PalBot 真能提升体验；哪些只适合别的产品。
- 本地清单来自各仓库里的 `SKILL.md`（行数是该文件行数；`scripts/`、`references/`、`assets/` 等按同目录判断）。联网来源写在各节。

## 1. 先看结论

各家策略分成三档，不是「内置越多越好」：

| 策略 | 代表 | 默认给用户什么 |
|---|---|---|
| 几乎不内置，只提供加载机制 | Pi、OpenCode | 0 个面向用户的通用 skill。技能放用户/项目目录，或从目录/插件安装。 |
| 只内置「关于自己」的元 skill | Codex（5 个系统 skill）、nanobot（11 个，偏薄）、Letta（27 个，偏平台功能） | 教模型如何写 skill、如何装 skill、如何查本产品文档；再加少量与本产品工具绑定的说明书。 |
| 大礼包：生活/办公/开发库默认拷进用户目录 | Hermes（44 个默认 bundled + 142 个可选）、OpenClaw（约 50 个 bundled，按二进制/环境过滤）、Comma（82 个产品集成） | 目录一上来就很长。很多条目依赖特定 CLI、OAuth 或该产品自己的工具。 |

对 PalBot 第一版，更接近 **Codex / nanobot / Pi**：默认只带最少的元 skill，通用能力靠用户以后自己攒，而不是把 PDF、天气、GitHub、小红书做成内置。

**建议默认只内置 `skill-creator`。** 唯一值得再商量的是一个很薄的 `palbot-guide`（产品说明书 skill）。PDF / Office、marketplace 安装器、天气、定时任务等，第一版不要写进代码。

---

## 2. 总览

| 产品 | 面向用户的内置 skill | 默认启用？ | 证据 |
|---|---|---|---|
| Codex | 5 个系统 skill，安装到 `$CODEX_HOME/skills/.system` | 是（`bundled_skills_enabled` 默认 true） | `codex/codex-rs/skills/src/lib.rs`、`src/assets/samples/` |
| Hermes | bundled 44；optional 142 | 44 个安装时拷到 `~/.hermes/skills/`；optional 需 `hermes skills install official/...` | 本地 `hermes-agent/skills/`、`optional-skills/`；[官方目录](https://hermes-agent.nousresearch.com/docs/reference/skills-catalog) |
| nanobot | 11 个（README 表只写了 7 个，另外还有 cron / image-generation / memory / my） | 是，可用 `disabled_skills` 关掉 | `nanobot/nanobot/skills/README.md`、`agent/skills.py` |
| Letta Code | 27 个 `src/skills/builtin/` | 是，随 harness 注册 | `letta-code/src/skills/builtin/` |
| OpenClaw | `skills/` 50 个 bundled；扩展里另有 29 个频道/插件 skill；`.agents/skills` 54 个是开发 OpenClaw 自己的，不是给终端用户的 | bundled 随安装加载，但按 `requires.bins` / 环境过滤；`coding-agent` 需显式 opt-in | `openclaw/docs/tools/skills.md`、`skills-config.md` |
| OpenCode | 无面向用户的通用库。仓库里 `.opencode/skills` 是开发 OpenCode 自己的 8 个项目 skill；Figma 插件另带 14 个 | 用户 skill 从 `~/.config/opencode/skills` 等目录发现 | [文档](https://opencode.ai/docs/skills/) |
| Pi | 0。只有测试夹具 | — | `pi/packages/coding-agent/docs/skills.md` |
| DeepSeek Harness | 可挂载的 `skill-office`（7 个文档工作流）；`.agents/skills` 22 个、preset 4 个是开发本仓库用的 | Office 是可选包，不是默认生活库 | `deepseek-harness/packages/skill/README.zh.md` |
| Comma / Salix | 82 个系统 skill（地图、外卖、支付、智能家居等） | 随发布包作为只读 builtin 加载 | `comma/resources/salix-system-files/skills/`、`builtin_skills.ex` |
| OpenMausBot | 4 个产品 skill；`.claude/skills` 2 个是开发用 | 产品 skill 随产品 | `OpenMausBot/skills/` |
| dsh-superagent-prototype | 2 个（飞书、GitHub） | 该原型专用 | `dsh-superagent-prototype/skills/` |
| open-duet | 未见 bundled `SKILL.md`；有 marketplace 插件目录 | — | `open-duet/marketplace/catalog.json` |
| Claude Code（联网） | 一组 bundled slash skill（doctor、code-review、batch 等）；`skill-creator` 反而是插件，不是默认捆绑 | 大多默认开，可用 `disableBundledSkills` | [官方 skills 文档](https://code.claude.com/docs/en/skills) |
| Anthropic `anthropics/skills`（联网） | 约 19 个官方示例/文档 skill，**不是** Claude Code 默认全开 | 需安装插件或从仓库取用；claude.ai 会同步部分文档 skill（如 pdf、xlsx） | [github.com/anthropics/skills](https://github.com/anthropics/skills) |
| OpenAI `openai/skills`（联网） | `.system` 与 Codex 系统 skill 对应；`.curated` 约 39 个需 `$skill-installer` 另装 | 系统 skill 默认装；curated 不默认 | [github.com/openai/skills](https://github.com/openai/skills) |

---

## 3. 各产品清单

### 3.1 Codex（本地 `codex/codex-rs/skills/src/assets/samples/`）

启动时若 `bundled_skills_enabled` 为真，会把这 5 个嵌入 skill 写到 `$CODEX_HOME/skills/.system/`（见 `install_system_skills`，`codex-rs/skills/src/lib.rs`）。默认开启，配置写坏时也回退为开启（`skills_config_tests.rs`）。

| 名称 | 用途（一行） | 默认 | 规模 |
|---|---|---|---|
| `skill-creator` | 教模型如何新建或改一个合规 skill | 是 | 229 行；有 `scripts/`、`references/`、`assets/`、`agents/` |
| `skill-installer` | 从 `openai/skills` 的 curated 列表或 GitHub 路径安装到 `$CODEX_HOME/skills` | 是 | 58 行；有 `scripts/`（`list-skills.py`、`install-skill-from-github.py`） |
| `openai-docs` | 查阅 Codex / OpenAI API 文档（本产品说明书） | 是 | 38 行；有 scripts/refs/assets |
| `imagegen` | 用 OpenAI Images API 生成或改图 | 是 | 315 行；有 scripts/refs/assets |
| `review-agent` | 只读、以缺陷为先的代码审查，供其他 agent 委托 | 是 | 57 行；有 `agents/` |

说明：网上有的目录文章还提到 `plugin-creator`。2026-11-05 这份本地 checkout 里，系统 skill 是上面 5 个，没有 `plugin-creator`，多了 `review-agent`。以本地代码为准。

`openai/skills` 的 `.curated`（需 installer，不默认安装）包括：`pdf`、`playwright`、`jupyter-notebook`、`screenshot`、`transcribe`、`speech`、若干 `gh-*` / `figma-*` / Notion / 部署类（`vercel-deploy`、`netlify-deploy` 等）。名单见 2026-11-13 的 [GitHub API](https://api.github.com/repos/openai/skills/contents/skills/.curated)。仓库 README 已标明 deprecated，后续例子转到 OpenAI Plugins 文档。

### 3.2 Hermes Agent（本地 `hermes-agent/skills/`，44 个）

安装时拷到 `~/.hermes/skills/`，`hermes update` 会同步，但尊重本地删除和用户修改。下面按官方分类，用途取自 SKILL.md description。

**Apple（macOS，依赖专用 CLI）**

| 名称 | 用途 | 默认 | 规模 |
|---|---|---|---|
| `apple-notes` | 用 memo CLI 管备忘录 | 是 | 94 行，仅 md |
| `apple-reminders` | 用 remindctl 管提醒 | 是 | 130 行，仅 md |
| `findmy` | 查 Find My / AirTag | 是 | 131 行，仅 md |
| `imessage` | 用 imsg CLI 收发 iMessage/SMS | 是 | 102 行，仅 md |

**把活交给别的 agent / 桌面**

| 名称 | 用途 | 默认 | 规模 |
|---|---|---|---|
| `claude-code` | 把写代码的活交给 Claude Code CLI | 是 | 754 行 |
| `codex` | 交给 Codex CLI | 是 | 151 行 |
| `computer-use` | 先在后台驱桌面，有信号再升级介入 | 是 | 355 行 |
| `hermes-agent` | 使用、配置、扩展 Hermes 自己（产品说明书） | 是 | 228 行；有 references/templates |

**创意**

`architecture-diagram`（148，有 templates）、`ascii-video`（248）、`baoyu-infographic`（237）、`claude-design`（650）、`humanizer`（647）、`manim-video`（275，有 scripts）、`p5js`（558，有 scripts/templates）、`popular-web-designs`（214，有 templates）、`songwriting-and-ai-music`（308）。

**办公与效率**

`email-inbox-triage`（97）、`himalaya`（304，有 refs）、`youtube-content`（96，有 scripts）、`obsidian`（68）、`document-to-action-items`（81）、`google-workspace`（343，有 scripts）、`maps`（195，有 scripts）、`meeting-action-items`（87）、`microsoft-office`（162，有 scripts/tests）、`pdf`（164，有 scripts/tests）、`product-price-monitor`（79）、`teams-meeting-pipeline`（122）、`weekly-review-planning`（81）。

**研究 / 社交 / 开发**

`arxiv`（282，有 scripts）、`competitor-news-monitor`（88）、`grounded-citations`（257）、`xurl`（436）、`codebase-inspection`（116）、`dogfood`（171）、`github`（56，有 scripts）、`requesting-code-review`（285）、`simplify-code`（270）、`spike`（197）、`systematic-debugging`（411）、`test-driven-development`（362）、`sdlc-review`（181）、`blocked-page-recovery`（137，有 scripts）。

**可选库（默认不启用，142 个）** 在 `optional-skills/`，按分类大致是：创意 31、MLOps 23、研究 13、生产力 10、软件开发 10、金融 9、DevOps 7、自治 agent 7、安全 6、Web 开发 5，以及区块链、支付、游戏、健康等。其中和「写 skill」相关的是 `hermes-agent-skill-authoring`（给给仓库贡献官方 skill 的人看的，不是给终端用户的 skill-creator）。用户新建个人 skill 走 Hermes 的 `skill_manage(action='create')` 工具。完整分类名见本地目录；官方可选目录：https://hermes-agent.nousresearch.com/docs/reference/optional-skills-catalog

### 3.3 nanobot（本地 `nanobot/nanobot/skills/`，11 个）

README 写明这些是 built-in，格式从 OpenClaw 改编。全部默认加载，可用 `agents.defaults.disabled_skills` 排除。

| 名称 | 用途 | 默认 | 规模 |
|---|---|---|---|
| `skill-creator` | 创建、更新或打包 skill | 是 | 374 行，有 `scripts/` |
| `clawhub` | 在 ClawHub 上搜索并安装 skill | 是 | 53 行 |
| `nanobot-document` | 用随包文档回答「怎么用 nanobot」 | 是 | 23 行（`references/` 构建时从 `docs/` 生成） |
| `github` | 用 `gh` 管 issue/PR/CI | 是 | 48 行 |
| `weather` | 天气（wttr.in / Open-Meteo） | 是 | 66 行 |
| `summarize` | 总结 URL、YouTube、播客、本地文件 | 是 | 67 行 |
| `tmux` | 控制交互式 tmux 会话 | 是 | 121 行，有 scripts |
| `cron` | 设提醒和周期任务（调本产品的 `cron` 工具） | 是 | 84 行；README 表未列出 |
| `image-generation` | 调本产品的 `generate_image` 工具 | 是 | 66 行；README 表未列出 |
| `memory` | 在历史日志里搜索过去对话 | 是 | 14 行；README 表未列出 |
| `my` | 查看或改运行时状态、记临时笔记（调 `my` 工具） | 是 | 74 行，有 refs；README 表未列出 |

后四个本质是「本产品已有工具的说明书」，不是独立工作流。没有它们，模型也可以猜，但说明书能减少用错工具的情况。

### 3.4 Letta Code（本地 `letta-code/src/skills/builtin/`，27 个）

全部是 harness 内置，偏「让模型会用 Letta 这套平台」。

**元 skill / 产品说明书**

| 名称 | 用途 | 规模 |
|---|---|---|
| `creating-skills` | 写/改 skill（Letta 版 skill-creator） | 392 行，有 scripts/refs |
| `acquiring-skills` | 从 Hermes、ClawHub、GitHub、Letta 社区装 skill | 279 行 |
| `letta-guide` | 查 docs.letta.com（带缓存脚本） | 123 行，有 scripts |
| `context-doctor` | 审计并修复 agent 的 memory / 系统提示 / skill，对应 `/doctor` | 79 行，有 refs |
| `self-configuration` | 查看或修改模型、权限、技能、通道等运行时设置 | 447 行，有 scripts/refs |
| `submitting-feedback` | 把用户同意的反馈发给 Letta 团队 | 37 行 |
| `using-mcp-tools` | `letta mcp` CLI 参考 | 44 行 |
| `customizing-commands` / `customizing-statusline` / `creating-mods` / `generating-mod-envs` / `workflow-authoring` | 改 Letta 的 slash command、状态栏、mod、评测环境和 workflow 脚本 | 70–270 行不等 |

**记忆与多 agent / 多机器**（强依赖 Letta MemFS、Cloud）

`initializing-memory`（225，有 scripts）、`maintaining-core-memory`（122）、`maintaining-deferred-memory`（106）、`managing-shared-memory`（107）、`syncing-memory-filesystem`（178）、`finding-agents`（113）、`messaging-agents`（221）、`managing-agent-webhooks`（325，有 scripts）、`working-across-computers`（122）、`scheduling-tasks`（227）。

**生成类（走 Letta/ElevenLabs API）**

`browser-use`（324）、`image-generation`（125）、`music-generation`（164）、`speech-generation`（221）、`video-generation`（170）。

对 PalBot 来说，大部分是「别的产品的操作系统」，不能直接搬。有借鉴价值的是：`creating-skills`、`acquiring-skills`、产品指南、以及可选的 doctor。

### 3.5 OpenClaw（本地 `openclaw/skills/`，50 个 bundled）

随安装加载，优先级最低（workspace / 项目 / 个人 / managed 都可以覆盖它）。加载时按 `requires.bins`、`requires.env`、`os` 过滤：机器上没有对应 CLI，skill 就不会进目录。`coding-agent` 默认关闭，要在 `skills.entries` 里打开。

| 名称 | 用途 | 默认 | 规模 |
|---|---|---|---|
| `skill-creator` | 编写、修复、校验 Agent Skill | 是（无特殊依赖时） | 40 行，有 scripts |
| `clawhub` | 在 ClawHub 搜、装、更新、发布 skill | 是 | 108 行 |
| `github` / `gh-issues` | `gh` CLI；后者还会拉 issue 并派后台修复 agent | 视 `gh` 是否存在 | 140 / 213 行 |
| `summarize` | 总结/转写 URL、视频、PDF、本地文件 | 是 | 87 行 |
| `weather` | 天气 | 是 | 87 行 |
| `tmux` | 控制 tmux | 视 tmux | 103 行，有 scripts |
| `obsidian` / `bear-notes` / `apple-notes` / `apple-reminders` / `things-mac` | 笔记与待办（各需官方或第三方 CLI） | 视 CLI | 77–119 行 |
| `himalaya` | 终端收发邮件 | 视 himalaya | 79 行 |
| `gog` / `notion` / `trello` / `1password` | 谷歌工作区、Notion、Trello、1Password | 视 CLI/密钥 | 108–150 行 |
| `nano-pdf` | 用 nano-pdf CLI 按自然语言改 PDF | 视 CLI | 38 行 |
| `peekaboo` | macOS UI 截图与自动化 | 视 peekaboo | 119 行 |
| `coding-agent` | 把写代码交给 Codex / Claude Code / OpenCode | **否，opt-in** | 203 行 |
| `spike` | 一次性可行性实验 | 是 | 51 行 |
| `healthcheck` | 审计/加固 OpenClaw 主机（SSH、防火墙、网关） | 是 | 107 行 |
| 其它 | `xurl`、`spotify-player`、`sonoscli`、`openhue`、`camsnap`、`ordercli`、`gifgrep`、`meme-maker`、`diagram-maker`、`visualize`、`whisper`、本地/云 TTS、`mcporter`、`oracle`、`gemini`、`control-ui`、`node-connect`、`create-template` 等 | 多数视二进制 | 见本地清单 |

扩展目录 `extensions/*/skills`（29 个）是频道插件说明书，例如 Slack、WhatsApp、飞书、浏览器、知识库，只在装了对应插件时有意义。

仓库里的 `openclaw/.agents/skills`（54 个，如 `agent-transcript`、`auto-qa`）是 **OpenClaw 自己开发用的项目 skill**。文档写明：从源码安装并不会把这份目录变成全局 bundled 来源。

### 3.6 OpenCode、Pi

- **OpenCode**：用户文档只讲「把 skill 放到 `~/.config/opencode/skills` 或项目 `.opencode/skills`」，用专门的 `skill` 工具加载。本地 `.opencode/skills` 的 8 个（`opencode-dev`、各类测试约定、`sample-skill`）是给开发 OpenCode 的人用的。`packages/plugins/figma/skills` 的 14 个是 Figma 插件附带，不是核心内置。文档优先级里提到 “Built-in skills”，更像产品内部的虚拟 `/builtin/*`（OpenCode / Report / Browser），不是一份通用 SKILL.md 库。
- **Pi**：实现了 Agent Skills 规范，启动时扫描用户/项目目录，把 name+description+路径放进系统提示，需要时再读全文。文档示例是用户自己写的 `pdf-tools/`，仓库里没有随包官方 skill（只有 test fixtures）。这和 PalBot 已选的方案 A 一致。

### 3.7 DeepSeek Harness

- `packages/skill/skill-office`：一套可挂载的 Office 工作流（`office` 路由 + `office-docx` / `pptx` / `xlsx` / `render` / `recalculate` / `export-pdf`）。特点是自带解释器和 LibreOffice sidecar，缺组件时先问再装，不让模型自己乱装包。这是「认真做办公文档」的参考实现，不是必须默认打开的生活 skill。
- `.agents/skills` 与 `packages/preset/agent-preset/skills`：全部是写 DeepSeek Harness 自己的约定（文档文风、堆叠 PR、Cordis 插件）。对 PalBot 用户无直接价值。
- `dsh-superagent-prototype/skills`：`dsh-superagent-feishu`、`dsh-superagent-github`，只服务该原型的编排器。

### 3.8 Comma（82 个系统 skill）

路径：`comma/resources/salix-system-files/skills/`。`SalixAgent.BuiltinSkills` 把它们当作发布包里的只读全局 skill 加载。这是「个人操作系统 / 生活助理」产品，目录覆盖：

- 中国生活：高德/百度地图、12306、美团/饿了么、淘宝/京东/拼多多、滴滴、携程、飞书、小红书、B 站、抖音等
- 海外生活：Uber、DoorDash、Airbnb、Expedia、Instacart 等
- 通用：`github`、`google`、`notion`、`pdfs`、`docs`、`skill-manager`（创建/安装/「把这套存成 skill」）、`agent-migration`、`proactive`、智能家居等

`skill-manager` 的 description 明确触发语包括 **「save this as a skill」**。frontmatter 有 `visibility: toggled`，不一定始终出现在目录里。

这 82 个对 PalBot 的启发是「个人助手可以很宽」，但不应在第一版做成默认内置：每个都绑定 Comma 的连接器和宿主 API。

### 3.9 OpenMausBot、open-duet

- OpenMausBot 产品 skill：`create-verification-skill`（按项目生成验证 skill）、`data-dashboards`、`phone-harness`（真机 Android）、`social-posts`（各平台预览 HTML）。`.claude/skills` 里的 `verify-omb`、`windows-release` 是开发用。
- open-duet：`marketplace/catalog.json` 目前几乎是空的插件市场，没有 bundled skill 库。

### 3.10 Anthropic 官方与 Claude Code（联网，本地 oss-ref 无此仓库）

**`anthropics/skills` 仓库**（https://github.com/anthropics/skills/tree/main/skills）约 19 个文件夹，是官方示例和部分生产用文档 skill，需插件或手动安装，不是「装了 Claude 就全开」：

- 文档类：`docx`、`pptx`、`xlsx`、`pdf`（带 scripts，处理表单、合并拆分、OCR 等容易做错的操作）
- 元 skill：`skill-creator`（写 skill、跑 eval、调 description 触发率）
- 技术：`mcp-builder`、`webapp-testing`、`web-artifacts-builder`、`claude-api`
- 设计/创意：`frontend-design`、`canvas-design`、`algorithmic-art`、`theme-factory`、`brand-guidelines`、`slack-gif-creator`
- 企业沟通：`doc-coauthoring`、`internal-comms`
- 其它：`academy-guide`、`discernment-nudge`（跟官方产品强绑定）

**Claude Code 随会话捆绑的 skill**（官方称为 bundled skills，用 `/名字` 调用；可用 `disableBundledSkills` 关掉）主要是 **编码工作流**，不是文档库。文档点名的包括：

- `/doctor`：检查安装、配置、CLAUDE.md、权限；先报告再改
- `/code-review`、`/simplify`：审查与精简近期改动
- `/batch`：把大规模机械改动拆到 5–30 个隔离 worktree agent 并开 PR
- `/debug`、`/loop`（定时重复）、`/claude-api`
- `/run`、`/verify`、`/run-skill-generator`：启动并在真实应用里验证改动，可把启动配方写成项目 skill
- `/workflow-authoring`（需打开 dynamic workflows）、`/skill-doctor`（看每个 skill 的上下文成本和调用次数）

注意：Claude Code 的 `skill-creator` **不是**默认 bundled，而是官方市场插件 `skill-creator@claude-plugins-official`。这和 Codex / nanobot / OpenClaw「把 creator 做成默认系统 skill」不同。

claude.ai 账号同步的技能里，文档类如 `pdf`、`xlsx` 会进支持同步的会话。这是 Anthropic 账号体系，不是开源 agent 能直接抄的分发方式。

---

## 4. 相关机制（不是 skill 内容，但会影响要不要内置）

| 机制 | 谁在用 | 对 PalBot 的含义 |
|---|---|---|
| **skill-creator / creating-skills / skill-manager** | Codex、nanobot、OpenClaw、Letta、Anthropic、Comma | 几乎所有认真做 skill 的产品都有「教模型怎么写 skill」。第一版最值得内置的就是这个。Comma 还把「把这套存成 skill」写进触发语。 |
| **skill-installer / acquiring-skills / clawhub / Hermes Hub** | Codex（装 `openai/skills`）、Letta（Hermes / ClawHub / GitHub）、OpenClaw 与 nanobot（ClawHub）、Hermes（官方 optional + 社区源） | 有目录才能装。PalBot 第一版没有自己的市场，也没有信任扫描，不该先做安装器。以后若要做，优先「从用户指定的 GitHub 目录拷到用户 skill 目录」，并走 `run_shell` 审批。 |
| **产品说明书 skill** | Codex `openai-docs`、nanobot `nanobot-document`、Letta `letta-guide`、Hermes `hermes-agent` | 用户问「你怎么用 / 配置在哪 / 这个报错是什么」时，比让模型猜更稳。这是除 creator 外最值得考虑的薄内置。 |
| **「学会以后存下来」** | OpenClaw Skill Workshop（默认开的 bundled 插件）：多步工作后把流程写成 learned skill，`/learn`，30 天不用就归档 | 比 skill-creator 更重，还要版本、撤回、减肥。第一版用 creator + 用户一句话「存成 skill」就够。 |
| **按二进制过滤** | OpenClaw `requires.bins` / `os` | 若以后在用户目录放可选 skill，没有 `gh` 就不展示 `github`，可避免目录里一堆点了才能用的空技能。 |
| **可关闭内置** | Codex `bundled_skills_enabled`、nanobot `disabled_skills`、Claude `disableBundledSkills`、OpenClaw `allowBundled` | 内置再少，也最好能关。 |
| **把验证配方写成项目 skill** | Claude `/run-skill-generator`、OpenMausBot `create-verification-skill` | 有价值，但是编码代理功能，不是 PalBot 第一版的范围。 |

---

## 5. 对 PalBot 真正有用的，和只适合别人的

判断标准沿用上次讨论：**模型自己本来就会的，或只是缺环境，不必内置；模型自己做不稳、或希望每次做法一致的，才值得写成 skill。内置还要再加一条：它服务的是 PalBot 所有用户，而不是某个人的习惯。**

### 5.1 建议第一版内置

**`skill-creator`（建议要）**

- 各家几乎都有，而且它是「以后的 skill 能被攒起来」的工具，对应 AGENTS.md 第 7 个目标。
- 内容应覆盖：目录名与 frontmatter 规则、description 怎么写才容易被选中、何时拆 `scripts/` / `references/` / `assets/`、路径相对 skill 根目录、写到**用户级 skill 目录**（你已决定第一版只扫用户级目录）。
- 实现上可参考 nanobot / OpenClaw 的较短版本，或 Codex / Anthropic 里带 `init_skill.py`、`quick_validate.py` 的版本。第一版不必上 Anthropic 那套 eval/benchmark。
- 触发语建议写上「新建 skill / 改 skill / **把刚才这套流程存成 skill**」。

**`palbot-guide`（可选，不是必须）**

- 对标 `nanobot-document` / `openai-docs` / `letta-guide`。
- 价值：用户问配置、权限、如何加 skill、输出溢出怎么办时，模型去读随包文档，而不是背过时的记忆。
- 代价：要决定文档从哪来（例如构建时拷贝 docs，或指向仓库里的固定文件），以及 PalBot 还在高频改功能时文档会不会过时。
- 若第一版想保持「内置越少越好」，可以不做；等文档稳定后再加。

### 5.2 有借鉴价值，但第一版不要内置

| Skill 类型 | 为什么先别内置 | 以后怎么用 |
|---|---|---|
| PDF / Office（Anthropic、Hermes、DeepSeek、openai curated、Comma `pdfs`） | 简单「读一下」模型自己就会；复杂编辑（表单、OCR、XML、公式重算）确实容易做错，但依赖 `pypdf` / LibreOffice 等环境。你之前的判断仍然成立：卡住的是环境，不是缺一份说明书。 | 哪天反复踩坑，再用 skill-creator 把正确做法存到用户目录；或以后提供「可选安装」而不是默认内置。 |
| `skill-installer` / ClawHub | 没有官方目录和扫描，从网上拉 skill 有信任问题。 | 功能做完、有明确来源后再做；默认不要连第三方市场。 |
| `github` / `weather` / `summarize` | 模型通常能直接用 `gh`、curl、yt-dlp；skill 很薄，占目录位置。OpenClaw 用「没有二进制就不展示」还算合理，PalBot 第一版没有这套过滤。 | 用户自己有固定流程再写。 |
| `arxiv`、会议纪要、周回顾 | 对个人研究有用，但是你的习惯，不是所有 PalBot 用户的默认需求。你也说过第二类暂时不用。 | 放用户目录。 |
| macOS 个人：备忘录、提醒、Things | 对 macOS 个人助理很加分，但都依赖额外 CLI（memo、remindctl、imsg）。 | 可选，用户安装 CLI 后再用 skill-creator 写。 |
| doctor / 配置自检 | 体验好，但更像一条内置命令，而不是 skill。PalBot 目前也没有那么多「安装健康」要查。 | 以后做 `/doctor` 或等价命令时再考虑。 |
| cron / 图像生成 / memory | nanobot 里这些是已有工具的说明书。PalBot 还没有对应工具时，写了也没用。 | 先有工具，再决定要不要薄说明书。 |

### 5.3 只适合其他产品，PalBot 不要搬

- 把编码交给 Claude Code / Codex / OpenCode 的委托 skill；Claude `/batch`、worktree 并行改代码。
- Letta 的 MemFS、多 agent 消息、Cloud webhook、跨计算机传送。
- OpenClaw 的网关、Control UI、频道插件、主机加固 `healthcheck`。
- Comma 那一整套外卖/购物/出行连接器，以及 OpenMausBot 的手机线控、HTML 卡片预览。
- Figma 插件 skill、DeepSeek / OpenCode / OpenClaw `.agents` 里的「开发本仓库」skill。
- 强绑特定厂商 API 的音乐/视频/语音生成（ElevenLabs、Suno 等），除非 PalBot 以后真的接了这些接口。
- Anthropic 的 Academy、品牌规范、claude.ai artifact 流程。

---

## 6. 给 PalBot 的建议（供讨论，先不写进任务卡）

1. **第一版只内置 `skill-creator`。** 这和「内置越少越好」、以及你已经认可的雏形一致。它解决的是「如何稳定地积累 skill」，不是替模型做一件它本来就会的事。
2. **不要把 PDF、天气、GitHub、办公套件做成默认内置。** 多家确实内置了 PDF/Office，那是因为他们要么捆绑了运行时（DeepSeek sidecar），要么定位是大而全的个人 OS（Hermes/OpenClaw/Comma）。PalBot 现在不是那个产品形态；说明书也解决不了「机器上有没有工具」。
3. **`palbot-guide` 可以列为「第二候选」，不是第一版必做。** 若要做，就做成很短的路由 + 指向现有文档，不要复制一份容易过时的手册进 skill 正文。
4. **安装器、市场、Skill Workshop 都放到功能稳定之后。** 现在更需要的是：用户级目录 + creator 能写出能被扫到的 skill。
5. **目录问题按你的决定：第一版只放用户级目录。** 内置的 `skill-creator` 属于代码随包，扫描时应能被发现（实现时再定：是启动时拷到用户目录，还是单独一个只读的 bundled 根，用户目录可以覆盖同名）。这一点写任务卡时要写清楚，避免和「只扫用户目录」打架。
6. **实现时预留「能关掉内置 skill」**，即使现在只有一个。Codex / nanobot / Claude 都这样做了。

---

## 7. 证据索引

- 本地根目录：`/Users/zzp/zzp/oss-ref/`
- Codex 系统 skill 嵌入与安装：`codex/codex-rs/skills/src/lib.rs`（`SYSTEM_SKILLS_DIR`、`install_system_skills`）；样本：`codex/codex-rs/skills/src/assets/samples/*/SKILL.md`
- Hermes bundled：`hermes-agent/skills/`；optional：`hermes-agent/optional-skills/`；目录 https://hermes-agent.nousresearch.com/docs/reference/skills-catalog
- nanobot：`nanobot/nanobot/skills/README.md`、各子目录 `SKILL.md`
- Letta：`letta-code/src/skills/builtin/*/SKILL.md`
- OpenClaw：`openclaw/skills/*/SKILL.md`；加载与过滤：`openclaw/docs/tools/skills.md`、`skills-config.md`；Workshop：`openclaw/docs/tools/skill-workshop.md`
- OpenCode 用户文档：https://opencode.ai/docs/skills/ ；仓库项目 skill：`opencode/.opencode/skills/`
- Pi：`pi/packages/coding-agent/docs/skills.md`
- DeepSeek Office：`deepseek-harness/packages/skill/README.zh.md`、`packages/skill/skill-office/assets/*/SKILL.md`
- Comma：`comma/resources/salix-system-files/skills/`、`comma/systems/apps/salix_agent/lib/salix_agent/builtin_skills.ex`
- Anthropic 仓库：https://github.com/anthropics/skills
- Claude Code bundled：https://code.claude.com/docs/en/skills
- OpenAI skills 仓库：https://github.com/openai/skills ；curated 列表（2026-11-13）：https://api.github.com/repos/openai/skills/contents/skills/.curated
