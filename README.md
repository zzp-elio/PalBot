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

## Skills

将技能放在 `~/.palbot/skills/<name>/SKILL.md`，在文件开头的 YAML frontmatter 写入 `name` 和 `description`。PalBot 每轮刷新清单，按需读取对应的技能文件。

首次启动会安装 `skill-creator`，已有目录会保留。要停用自动安装，在 `~/.palbot/config.toml` 中设置 `builtin_skills = false`。已安装的副本可手动删除。
