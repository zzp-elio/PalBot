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

## 只读查看会话历史

Telegram 后端运行时，可在另一个终端打开历史查看器。

```sh
uv run palbot --history
uv run palbot --history --history-file /absolute/path/to/session.jsonl
```

省略文件路径时，查看器使用当前 HOME 的 `~/.palbot/config.toml` 中的 `session_path`，默认是 `~/.palbot/main.jsonl`。若后端通过环境变量设置了会话路径，或在不同目录中使用相对路径，请显式指定实际 JSONL 的绝对路径。

按 Ctrl+R 或点「刷新」查看新记录。退出历史窗口只关闭查看器。需要发消息和处理审批时，使用 Telegram，或在可以独占 Runtime 时启动原交互 TUI。查看器能显示已写进共同历史的记录，Telegram 专有的帮助或审批气泡可能不在其中。

## Telegram 后台任务

[后台任务用法、离线全链与真实 Telegram 人工验收](docs/guide/06-background-workflow.md)说明了日常交代、查证和发布前还需人工验证的项目。

使用 `--telegram` 时，可以请秘书把长任务排到后台，再继续聊天。最多五班同时执行，满了就排队。秘书保留任务编号和固定负责人，只有明确要修改已有项目时才绑定仓库目录。

- 「先记一下，图用第二张」保存材料。「昨天那份再补一节」让原负责人继续。「先停，图用第二张」同时保存材料和暂停，Worker 收尾期间仍可查进度。
- 引用 Telegram 里的 Worker 问题可定位原问题。你仍可以在回复里答问题、补材料或叫停。需要工具审批时使用通知里的 `/task_approve` 或 `/task_reject`。
- `/tasks` 列出任务，`/task <任务ID>` 查看现场、上次检查点和班次 ID。需要强停时使用 `/task_stop <任务ID> <班次ID>`。
- 同一个 Git 仓库的多个目录和 worktree 共用写入席位。前一班和它启动的受管 Shell 都确认停写后，下一班才会开工，其他项目可以继续。这个限制约束 PalBot 的派工。
- 交付后还能找秘书发送指定旧版。重启会核对和补交接已保存的结果，旧任务需要新的继续意图才会开新班。
- 新交付会说明本版依据到第几条要求。晚到的材料留在原任务，暂停或收起时的答复和批准也先保存。协作收尾时，等本班和所属作业停写后才会显示已停止。
- 交付签收后如果你明确要求继续，原负责人会在旧班和所属作业退出后接着做。同一段等待期间的多条继续要求合并到一班。若暂停或收起了一班还没开工的审批任务，明确继续时仍会核对并执行有效的原批准。需要重新审批时，秘书会说明原操作没有执行。
- Telegram 收件先记下内容和附件定位，再确认给 Telegram。附件准备期间仍可用任务命令查看或强停。重启后用 `/inbox` 查看尚待核对的旧消息，需要继续时再发新消息。
- `/outbox` 可查待发和结果待核对的分段。若 Telegram 没有返回可验证回执，请先在聊天里确认是否已经收到，再明确要求重发。

TUI 仍可登记和查询任务。Worker 默认 Turbo，Shell 沿用受管进程回收，默认关闭额外的操作系统沙箱。

如果想知道工人此刻在做什么，可以直接问秘书近况、最近两轮公开摘要或所属 Shell 的输出尾部。Telegram 的 `/task <任务ID>` 显示当前阶段、轮数和待交接消息。只有反复出现的错误等证据才会产生候选提醒，正常长命令的持续输出只更新进度。

## 后台任务重启与恢复

重启后，PalBot 会核对旧班是否停写、报告是否已经签收、固定成果是否可读。已经签收且核验无误的交付会补入原任务；已结算的交付只补原来的通知。旧消息可在 `/inbox` 查看，旧外发的未知结果可在 `/outbox` 核对。要接手旧排队或旧输入，请发新的明确指示。旧批准不会转成新一班的授权。

`/task <任务ID>` 会显示已知的恢复缺口。旧班或受管 Shell 仍在写，或身份无法核实，会保留席位。交付文件缺失或校验失败时，会保留版本编号和签收记录，并提示最近可验证的旧版（若有）。只有文件的情况显示为交付尚未确认。已确认送达的通知保留收据，未知外发的副本留待核对。

升级旧任务账本前，PalBot 会在持有实例锁时，将包含已提交 WAL 内容的备份保存到原库旁的 `tasks.sqlite.backups/`。迁移失败会回滚，发现坏库或发现只剩日志或备份时会停止打开账本。需要人工恢复时，先停服并保存现有数据库、WAL 和备份，以便选择正确版本核对。旧正文、媒体、配置、任务成果和用户仓库保留。过期且已无引用的发送副本会在启动时清理。

## Skills

将技能放在 `~/.palbot/skills/<name>/SKILL.md`，在文件开头的 YAML frontmatter 写入 `name` 和 `description`。PalBot 每轮刷新清单，按需读取对应的技能文件。

首次启动会安装 `skill-creator`，已有目录会保留。要停用自动安装，在 `~/.palbot/config.toml` 中设置 `builtin_skills = false`。已安装的副本可手动删除。

## 语音转写

附加音频或用 `read_file` 读取音频后，PalBot 会先在本机转写，再把文字发给对话模型。首次启动会下载约 838 MB 的 Qwen3-ASR 模型，可按 Ctrl+C 跳过本次下载。

在 `~/.palbot/config.toml` 中设置 `stt_provider = "none"` 可停用新的转写和模型下载。已有转写仍可从缓存读取。用 `stt_hotwords` 可替换默认热词表。
