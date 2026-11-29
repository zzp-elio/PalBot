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

## 查看运行日志

```sh
tail -F ~/.palbot/logs/palbot.log
run_id='填入班次ID'
rg -F "run_id=$run_id" ~/.palbot/logs/palbot.log
tail -F "$HOME/.palbot/logs/workers/$run_id.log"
```

用 `turn` 串起一轮 Inbox、模型请求、工具和回复，用 `run_id` 追踪长期 Worker，用 `message_id` 对照后台通知和入箱。主日志最多保留四份、每份约 5 MiB。Worker 每班最多三份、每份约 1 MiB，保留活跃和停写待核实班次，以及最近 30 个已确认结束的班次。

`~/.palbot/config.toml` 默认 `log_level = "INFO"`。排查召回时改为 `"DEBUG"` 并重启 PalBot，可查看主动、被动检索的脱敏限长 Query 和结果 ID。正式 MIRIX 的服务与图检索日志见[部署排障指南](docs/deployment/mirix-local.md#正式实例排障)。

## 只读查看会话历史

Telegram 后端运行时，可在另一个终端打开历史查看器。

```sh
uv run palbot --history
uv run palbot --history --history-file /absolute/path/to/session.jsonl
```

省略文件路径时，查看器使用当前 HOME 的 `~/.palbot/config.toml` 中的 `session_path`，默认是 `~/.palbot/main.jsonl`。若后端通过环境变量设置了会话路径，或在不同目录中使用相对路径，请显式指定实际 JSONL 的绝对路径。

按 Ctrl+R 或点「刷新」查看新记录。退出历史窗口只关闭查看器。需要发消息和处理审批时，使用 Telegram，或在可以独占 Runtime 时启动原交互 TUI。查看器能显示已写进共同历史的记录，Telegram 专有的帮助或审批气泡可能不在其中。

## 长期记忆

启用 MIRIX 后，可以在对话中明确说「请记住……」。记忆工具受理后立即返回已安排，后台在当前写入结束后的批次边界优先提交。显式待办只在当前进程内保留，退出时尚未提交的内容仍有原始会话可供普通同步。主日志的 `memory.remember_queued` 和 `memory.remember_acknowledged` 分别表示本地受理与收到 MIRIX 回执。

收到新信息后，秘书沿用一次被动召回规划。明确无需历史时直接跳过 MIRIX 检索，仍需等待这次规划。涉及偏好、旧任务或历史指代时可召回，也可由秘书主动检索。

## 上下文压缩

秘书和长期 Worker 使用最近一次完整响应的实际输入与输出用量。按 1M 窗口设计，600K 起在普通请求前尝试压缩，900K 起遇失败会结束当前回合或班次并报错。秘书在达到 400K 且连续空闲 30 分钟后也可整理上下文。整理期间来信照常入箱，完成后按原路径处理。

压缩将较早的对话总结为历史摘要，并保留约 20K 的完整近期响应组。原始 JSONL 仍可完整查看，包含摘要的维护记录会由历史查看器和 Worker 公开现场略过。长期 Worker 续班沿同一会话继续。

阈值依据上一次响应的用量，下一次请求可能因来信和工具输出变长。压缩需要中转服务提供可核对的终止输出。写入结果不确定时，秘书聊天室会暂停追加，重启时用磁盘记录恢复。详细约定见[决定 044](docs/decisions/044-上下文压缩与空闲Dream.md)。

## TUI 与 Telegram 后台任务

交互 TUI 和同进程的 Telegram 私聊使用同一个秘书。可以请秘书把长任务交给后台 Worker，再继续聊天。最多五班同时执行，其余排队。同一 Git 仓库的路径别名和 worktree 共享写入席位，前一班和所属受管 Shell 确认停写后才会放行下一班。

- 追加要求或回答 Worker 的问题时可用自然语言。Worker 结束后，秘书收到内部结果并继续处理。明确要求续做时，同一个 Worker 沿用原任务资料和历史开启后续班次。
- 两个入口都支持 `/tasks`、`/task <任务ID>` 和 `/task_stop <任务ID> <班次ID>`。停止命令只作用于指定班次，返回停止请求或停写核对结果。
- Telegram 保留文字、图片、音频和原生引用。媒体准备期间直接命令仍可使用。回复发出前会先写入会话历史，Telegram 采用当前进程内的有限重试。遇到送达未知时，可以用只读历史查看原回复。

## 新任务库与重启

任务库默认用 `~/.palbot/tasks-v1.sqlite`。V1 重启会继续已登记的待办和媒体准备，并核对未结算班次及其受管作业。中断中的模型和工具请求不会自动重放。选定库的结构错误时启动会报错并保留该文件。

从旧部署切换前，请按[后台任务指南](docs/guide/06-background-workflow.md#从旧库切换)停服、核实停写并备份旧账本。原会话可继续查看。旧任务和待办留在原账本内。

## Skills

将技能放在 `~/.palbot/skills/<name>/SKILL.md`，在文件开头的 YAML frontmatter 写入 `name` 和 `description`。PalBot 每轮刷新清单，按需读取对应的技能文件。

首次启动会安装 `skill-creator`，已有目录会保留。要停用自动安装，在 `~/.palbot/config.toml` 中设置 `builtin_skills = false`。已安装的副本可手动删除。

## 语音转写

附加音频或用 `read_file` 读取音频后，PalBot 会先在本机转写，再把文字发给对话模型。首次启动会下载约 838 MB 的 Qwen3-ASR 模型，可按 Ctrl+C 跳过本次下载。

在 `~/.palbot/config.toml` 中设置 `stt_provider = "none"` 可停用新的转写和模型下载。已有转写仍可从缓存读取。用 `stt_hotwords` 可替换默认热词表。
