# Telegram 接入指南

Telegram 是 PalBot 的可选远程交互入口。基础 TUI、后台任务与 MIRIX 不依赖 Telegram。手机上的私聊消息由运行在 Mac 上的 PalBot 处理，Mac 需在线；不需要部署 Webhook 或公网入站端口。

## 1. 创建 Bot

在 Telegram 中打开官方 [@BotFather](https://t.me/BotFather)，发送 /newbot，按提示创建 Bot 并保存 Token。Token 相当于 Bot 的密码，只填本机私有配置，不要发给其他人、AI 对话或提交仓库。建议用一个专属于 PalBot 的新 Bot。[官方教程](https://core.telegram.org/bots/tutorial)

## 2. 确认自己的数字用户 ID

打开刚创建的 Bot 私聊并发送 /start。PalBot 的 OWNER_ID 是允许操作 Bot 的 Telegram 用户数字 ID，不是用户名、Bot ID 或手机号。

可在尚未运行 PalBot 的新 Bot 上用官方 Bot API 查询。以下命令在已安装 uv 的 PalBot 仓库运行，只打印私聊发送者 ID，不打印 Token 或消息正文。已有 webhook、轮询程序或真实消息的 Bot 不要直接使用此方法；先确认现有用途，避免干扰。

```sh
uv run python - <<'PY'
import getpass
import json
import urllib.request
import urllib.error

token = getpass.getpass("Bot token (hidden): ").strip()
try:
    url = "https://api.telegram.org/bot" + token + "/getUpdates"
    with urllib.request.urlopen(url, timeout=15) as response:
        data = json.load(response)
    ids = {
        item["message"]["from"]["id"]
        for item in data.get("result", [])
        if item.get("message", {}).get("chat", {}).get("type") == "private"
        and item.get("message", {}).get("from", {}).get("id") is not None
    }
    print("Private sender IDs:", sorted(ids))
except urllib.error.HTTPError as exc:
    print("Telegram HTTP status:", exc.code)
except Exception as exc:
    print("Telegram request failed:", type(exc).__name__)
PY
```

确认显示的 ID 确实属于本人；多个 ID 时不要自动选择。空列表时确认已向正确的新 Bot 发送私聊消息后再查询。长轮询与 Webhook 互斥，不能让两个消费者同时读取同一个 Bot 的更新。[Bot API FAQ](https://core.telegram.org/bots/faq)

## 3. 填写配置

在项目本地 .env 中保留已有模型配置，再添加：

```dotenv
TELEGRAM_BOT_TOKEN=your-bot-token
OWNER_ID=your-numeric-user-id
```

将两个占位值替换为实际值（OWNER_ID 必须是整数）。不要将它们写入普通 TOML。

## 4. 选择运行方式

**TUI + Telegram：**

```sh
uv run palbot
```

配置有效时，启动 TUI 的同一进程也会启动 Telegram 长轮询。

**仅 Telegram：**

```sh
uv run palbot --telegram
```

需要保持此进程运行。两种模式不要同时启动；同一 HOME 有实例锁。Telegram 独立后端运行时可另开只读历史：

```sh
uv run palbot --history
```

可选登录时启动和独立密钥文件：[无界面运行与 LaunchAgent](telegram-headless.md)。用户没有要求常驻系统服务时不自动安装 LaunchAgent。

## 5. 验证

在本人 Bot 私聊发送普通消息，确认模型正常回复；再交付一项可丢弃的后台任务并使用 /tasks 查询。验证正文、引用、审批、任务结果、图片/音频或文件交付中实际需要的能力。TUI 与 Telegram 都可使用核心后端功能；Telegram 独有的语音气泡、文件投递和原生引用属于渠道能力。

- 没有回复：确认 Mac 在线、Token、OWNER_ID、模型服务和 Telegram 网络可达；查看本地 PalBot 日志，不复制完整私有日志。
- 冲突：检查是否还有同一 Bot 的轮询进程或 webhook。不要未经同意清空更新或删除现有 webhook。
- Token 泄露：通过 BotFather 撤销并更换，更新本地配置后再启动。

本指南依据 PalBot v0.1.0 入口和官方 Bot API 整理；实际 Bot 注册与网络测试由使用者完成。
