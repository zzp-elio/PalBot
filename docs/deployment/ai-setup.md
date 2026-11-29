# AI 安装指南 / Setup with an AI assistant

将本文件交给具有本机终端权限的 AI 编码助手，按步骤完成安装；不需要先阅读内部任务卡或研究档案。

示例请求：

> 请阅读 PalBot 的 docs/deployment/ai-setup.md，按我的目标安装并验证 PalBot。先运行基础 TUI，再按需接入 Telegram 与 MIRIX。遇到需要我提供的模型凭据、账户操作或已有数据变更时先询问。不要把秘密输出到聊天或日志。

## 1. 确认环境与目标

- 当前正式验收平台是 macOS Apple silicon、Python 3.11；使用 uv 与锁定依赖。检查现有 uv、Git、网络和（若启用 MIRIX）Docker Compose；不擅自安装系统级组件或停止已有服务。
- 询问用户希望启用基础 TUI、Telegram、MIRIX 中的哪些能力。前两者共享 PalBot 后端；MIRIX 是独立服务，不随 PalBot 安装。
- 检查是否已有 ~/.palbot、PalBot 进程、Telegram Bot、MIRIX 实例或运行中的 Worker。已有部署按[后台任务与升级指南](../guide/06-background-workflow.md)处理，禁止直接覆盖配置、删除卷、清空数据库或启动第二个相同实例。
- 用户需要提供支持 Responses 流式输出的模型名、base URL 与 API Key。MIRIX 另需可用的生成及嵌入服务；不要由 Responses 可用性推断这两项可用。凭据通过用户本地安全方式填写，不要求把值粘贴到 AI 对话。

## 2. 安装基础 PalBot

在新目录安装；若已有仓库，先核实状态，不覆盖未提交修改。

```sh
git clone https://github.com/zzp-elio/PalBot.git
cd PalBot
uv sync --locked
mkdir -p "$HOME/.palbot"
cp -n config.example.toml "$HOME/.palbot/config.toml"
cp -n .env.example .env
chmod 600 .env
uv run palbot --help
```

按 [配置模板](../../config.example.toml) 填 model、base_url、已创建的专用 workspace；密钥只写本地 .env 或进程环境。第一次纯文字试用设置 stt_provider = "none"；需要音频时再启用本地转写。默认不启用记忆与终端沙箱，Worker 默认 Turbo；请向用户解释[执行权限](../guide/05-security-and-permissions.md)。

```sh
uv run palbot
```

交互终端运行上述命令，验证正常文字问答。若 AI 的终端非 TTY，则不能把兼容 CLI 的行为当作 TUI 验收；请用户在真正交互终端验证。不要将 --help 成功等同模型连接成功。

## 3. 按需开启两项能力

| 目标 | 执行文档 |
| --- | --- |
| Telegram 手机端 | [Telegram 从零接入](telegram-setup.md) |
| MIRIX 长期记忆 | [MIRIX 安装与接入](mirix-setup.md)，配合[本机部署技术说明](mirix-local.md) |

优先使用 TUI 验证核心能力，无需等 Telegram 接入。不要在用户真实对话中随意试写 MIRIX；先使用专用合成测试资料，且经用户同意后发送到所选模型服务。

## 4. 交付验收

- 基础对话、后台派工、用户继续聊天、任务完成结果回报；使用可丢弃的项目目录和合成任务。
- Telegram（若启用）：新 Bot 私聊、普通消息、审批与任务查询；确认 owner 限制，验证实际网络而非只看日志。
- MIRIX（若启用）：健康检查、身份与只读 Core、独立合成 add/search 及 PalBot 真实召回；不要把服务健康、配置 enabled 或 HTTP 200 当成已成功记忆。
- 输出已安装版本、启动命令、启用能力、实际通过的检查及未验证项；不输出密钥、DSN、完整私有日志。配置路径可告知用户。正式运行和启动项按用户授权执行。

开发者离线回归入口：[测试与验收](../testing.md)。安装产品不要求运行全量测试或阅读 AGENTS.md、STATE.md、历史任务卡。
