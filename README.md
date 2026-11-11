# PalBot

PalBot 是一个运行在本地的单窗口 personal agent，像一个常驻的技术秘书，负责跨任务、跨时间的派活、跟进与汇报。

## 常用命令

先把 [`.env.example`](.env.example) 复制为 `.env`，填写 `PALBOT_API_KEY`、`PALBOT_BASE_URL` 和 `PALBOT_MODEL` 三项必填配置。可选项见模板。

```bash
uv sync                              # 同步环境与依赖
uv run pytest                        # 运行测试
uv run ruff check .                  # 代码风格与规范检查
uv run palbot                        # 启动 PalBot（默认 TUI；加 --cli 或 stdin 不是终端时使用 CLI）
uv run python scripts/check_tasks.py # 检查任务卡与状态一致性
```
