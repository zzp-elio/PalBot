# PalBot · STATE.md

> 项目状态的**唯一来源**。每张任务卡一行：`- [task-xxx](docs/tasks/task-xxx.md) | 状态 | 标题`。
> 状态取值：`todo` | `doing` | `done` | `blocked`，必须与卡片 frontmatter 的 `status` 一致。
> 改代码前：先建卡、在这里加链接、把状态改成 `doing`。提交前运行 `scripts/check_tasks.py`。

## 当前焦点

- task-008：模型中途说的话（commentary）及时显示给用户。
- 之后按顺序做 task-009 → task-012，一次一张。
- 已决定：现阶段不做 `/clear`。单窗口秘书默认连续对话，开发时要重来就手动挪走 `~/.palbot/main.jsonl`；上下文过长交给以后的压缩来解决。

## 任务索引

- [task-001](docs/tasks/task-001.md) | done | 项目骨架：uv、src/palbot 包结构、pytest、.env.example
- [task-002](docs/tasks/task-002.md) | done | 最小 agent loop：CLI REPL + 3 个简单工具（OpenAI 原生消息格式）
- [task-003](docs/tasks/task-003.md) | done | 修复中转站下加密推理回传导致的 400
- [task-004](docs/tasks/task-004.md) | done | 打印每次请求的提示词缓存命中
- [task-005](docs/tasks/task-005.md) | done | 单窗口对话历史持久化 + API 报错不崩
- [task-006](docs/tasks/task-006.md) | done | Ctrl+C 只中断当前回合 + edit_file 工具
- [task-007](docs/tasks/task-007.md) | done | 来一条写一条：每条历史项产生时立即落盘
- [task-008](docs/tasks/task-008.md) | todo | 模型中途说的话（commentary）及时显示给用户
- [task-009](docs/tasks/task-009.md) | todo | 回传推理 + 固定 prompt_cache_key
- [task-010](docs/tasks/task-010.md) | todo | 流式输出 + 中断处理
- [task-011](docs/tasks/task-011.md) | todo | 用户插话：在回合边界插入用户消息
- [task-012](docs/tasks/task-012.md) | todo | 后台线程读输入，忙的时候也能打字插话

## 路线图（尚未建卡）

> 以下只是需求级计划，没有卡片，也没有定技术方案。轮到时先调研、在 `docs/decisions/` 记录决定，再建卡、移到上面的"任务索引"。

- 调研并实现：输入与事件处理，做到后台工作时也能随时秒回
- 调研并实现：后台任务，以及完成后主动通知用户
- 调研并实现：任务系统，能感知多个任务及其进展
- 调研并实现：agent team / 子 agent
- 调研并实现：权限控制
- 调研并实现：长期记忆（用户与项目）
- 调研并实现：Skills
- 调研并实现：上下文压缩与 prompt cache
- 调研并实现：定时任务
- 调研并实现：聊天渠道接入（如 Telegram）
- 调研并实现：崩溃恢复
- 以后再做：并行执行工具
- 以后再做：实时显示工具参数
- 以后再做：逐字显示推理摘要
- 以后再做：插话持久化（排队中的插话在重启后恢复）
