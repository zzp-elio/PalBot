# PalBot

PalBot 是一个运行在本地的单窗口 personal agent，像一个常驻的技术秘书，负责跨任务、跨时间的派活、跟进与汇报。

## 常用命令

将 [`.env.example`](.env.example) 复制为项目目录下的 `.env`，填写 `PALBOT_API_KEY`。
创建 `~/.palbot/` 目录并将 [`config.example.toml`](config.example.toml) 复制为 `~/.palbot/config.toml`，填写服务的 `model` 和 `base_url`。可选设置见模板。旧环境变量仍可为 TOML 中未填写的设置提供值。

```bash
uv sync                              # 同步环境与依赖
uv run pytest                        # 运行测试
uv run ruff check .                  # 代码风格与规范检查
uv run palbot                        # 启动 PalBot（默认 TUI；加 --cli 或 stdin 不是终端时使用 CLI）
uv run python scripts/check_tasks.py # 检查任务卡与状态一致性
```

在终端运行 `uv run palbot --telegram` 可单独使用 Telegram 私聊。按 `Ctrl+C`，或向 PalBot 进程发 `SIGTERM`（例如 `kill -TERM <PalBot进程PID>`），都会触发已有的退出清理。PalBot 会请求取消当前回合、关闭 Telegram 并回收受管 Shell 作业。强制终止或断电可能跳过清理，SDK 请求卡住时也可能无法立即停止。

## 登记后台任务

可以请秘书「先记下这件事，目标是……」，之后再问「有哪些登记过的任务」或按原标题查。秘书会保留任务编号、固定负责人编号和原目标，重启后仍可查。当前版本只提供登记和查询，看到「尚未开工」表示任务已经记下，后台执行还未接通。只有明确要修改某个已有项目时才需要指定仓库目录。

## Skills

将技能放在 `~/.palbot/skills/<name>/SKILL.md`，在文件开头的 YAML frontmatter 写入 `name` 和 `description`。PalBot 每轮刷新清单，按需读取对应的技能文件。

首次启动会安装 `skill-creator`，已有目录会保留。要停用自动安装，在 `~/.palbot/config.toml` 中设置 `builtin_skills = false`。已安装的副本可手动删除。

## 语音转写

附加音频或用 `read_file` 读取音频后，PalBot 会先在本机转写，再把文字发给对话模型。首次启动会下载约 838 MB 的 Qwen3-ASR 模型，可按 Ctrl+C 跳过本次下载。

在 `~/.palbot/config.toml` 中设置 `stt_provider = "none"` 可停用新的转写和模型下载。已有转写仍可从缓存读取。用 `stt_hotwords` 可替换默认热词表。
