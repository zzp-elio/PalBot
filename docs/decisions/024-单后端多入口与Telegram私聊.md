# 024 单后端多入口与 Telegram 私聊

- 状态：已采纳
- 日期：2026-11-14

## 背景

PalBot 的定位是「一个永远不关的聊天窗口、一个秘书」（`AGENTS.md` 需求 1，指南《单窗口持久化》）。用户已确认下一步接入 Telegram，并反复强调：**Telegram 只是换一个给同一个 PalBot 发消息的入口，其他一切都一样**；那一端要尽量做薄，不要另写一套 Agent。典型用法是在家用 TUI，外出时家里的 Mac 继续运行同一个 PalBot 进程、用 Telegram 私聊。同一时刻主要只用一个入口。相关调研见 [telegram-single-session-entrances](../research/telegram-single-session-entrances.md)。

## 调研了哪些项目

- nanobot `nanobot/channels/telegram/runtime.py`：默认长轮询、按 4096 拆分、可选代理、发送者白名单；配对和群策略面向多用户，第一版不采用。
- Hermes：`python-telegram-bot[webhooks]==22.8`；`hermes_state_telegram.py` 按 `chat_id` 绑定**不同** session，与 PalBot 单主会话相反，只借鉴入口身份必须显式校验。其 Telegram 准入测试用假 Update、禁止真实网络，并断言未授权不下载文件。
- 官方 Bot API / FAQ：长轮询不必公网回调；不能任意拉取旧聊天；未确认更新最多 24 小时；`getFile` 20 MB、上传 50 MB。

## 选项

1. 为 Telegram 单独建 session，以后再同步。实现简单，但违背「只有一个主秘书」。
2. 抽出一个常驻 HTTP/WebSocket 服务，TUI 和 Telegram 都当客户端。能隔离进程，但第一版过重，也引入两套写历史的风险。
3. 在同一进程抽出共享 Runtime：TUI 与 Telegram 都只是入口，所有回合、工具、权限和历史只发生在 Runtime 里。另提供无界面启动开关，仍是同一个 Runtime，而不是第二个后台进程。

## 决定

采用选项 3。

- **唯一后端、唯一主会话**（配置中的 `session_path`，默认 `~/.palbot/main.jsonl`）。不按渠道或 Telegram `chat_id` 另建主 session。现有会话路径与工作区配置保留；代码里本来就没有运行时切会话或切工作区路径的界面，第一版不新增，也不删除现有的 `/mode`、`/sandbox` 等运行中可改状态。
- **Telegram 是薄适配层**：只做 owner 私聊身份校验、消息的传输转换（收发文本/媒体、超长拆分、下载文件），以及展示和审批交互。它不得包含另一份 `agent_loop`、系统提示词、工具筛选、历史、权限规则或回合调度；一律调用唯一 Runtime。
- **同一套后端能力**：同一模型与 `base_url`、同一 `build_system_prompt()`（含 Skills）、同一 `TOOLS`、同一工作区、同一条 history、同一权限模式与沙箱、同一 `SessionApprovals`、同一套插话、取消和后台任务。同一输入不因入口改变交给模型的语义。平台限制只影响展示和传输（例如 4096 拆分、不把工具过程刷到 Telegram 窗口、不补发旧气泡），工具记录仍完整写入会话。
- **默认同一进程**：若已配置机器人 token 和 owner 身份，现有 TUI 启动时在同一进程内开启长轮询。退出该进程（包括关掉 TUI）时，长轮询一并停止。这是本地进程边界，不是再留一个 Telegram 守护进程。需要不打开 TUI 时，用无界面开关单独启动**同一个** Runtime；启动时对 `~/.palbot/palbot.lock` 加独占锁，防止两个进程同时写历史、同时 `getUpdates`。
- **第一版只接受 owner 的私聊**。群聊和非 owner 的消息静默忽略，不回复任何敏感内容。鉴权必须发生在下载文件、写入媒体库或进入 `agent_loop` 之前。发送失败、审批超时或没有可用入口时拒绝该操作，绝不静默放行。
- **发给模型的上下文只来自 PalBot JSONL**。不把 Telegram 客户端里的旧气泡当作可回放历史，也不把 TUI 旧对话补发到 Telegram。
- **仍打开的 TUI 按需刷新**：用最小的本地机制（例如 `/refresh`）从 Runtime 的内存快照重建或增量渲染可见历史，不退出重启，不再次 `append_items`，不触发新回合。第一版不做轮询定时器、事件总线或两个界面的实时镜像；进行中的流式半段刷新也不做。
- **共享状态命令**（现有的 `/mode`、`/turbo`、`/default`、`/manual`、`/sandbox`）由 Runtime 统一分派，TUI 与 Telegram 走同一实现，不把这些命令发给模型。`/cancel` 取消当前回合，语义与现在一致。`/exit`、`/quit` 只表示本地 TUI 的退出生命周期，**不是** Telegram 上的远程关机；Telegram 侧不新增关闭 PalBot 的命令。
- 审批沿用现有权限模型和 `ApprovalDecision`（允许一次 / 本会话允许 / 拒绝），只是呈现方式按入口不同。后台任务通知沿用 `TaskInbox`，送到最近一次用户发言的入口，避免人在外面时结果只出现在家里的 TUI。
- 回复等整段完成后发送，超过 4096 字拆分。发送失败不得回滚已落盘的会话。库使用 `python-telegram-bot`（第一版钉在 22.8，带 `socks` extra 以便可选代理）。密钥只从环境变量读取，禁止写入 TOML、日志、URL 和任务文档。
- **task-057 与 task-058 只是施工顺序**：先接通文本进出、运行时抽取、审批、刷新和共享命令；再接入图片与语音（仍用现有媒体组装与转写）。057 单独完成不算整个 Telegram 入口的最终验收。不承诺设备睡眠或关机后仍在线。能否访问 Telegram 由用户运行环境决定。

## 理由

用户要的不是「再做一个 Telegram 机器人」，而是给同一个 PalBot 加一个尽量简单的收发入口。选项 1 会把记忆拆成两份。选项 2 超过当前「自己用、家里 Mac 常驻」的需要，也容易变成第二套写历史的进程。共享 Runtime 加薄适配层，能保持能力一致，又不必先做服务化。把审批和后台通知送到实际在用的入口，是为了外出时不被绑在家里的 TUI 上；TUI 用按需刷新而不是实时镜像，则对应「同一时刻主要用一个入口」。

### 080 只读历史边界

`--history` 可在独立进程与 `--telegram` 后端并行。查看器只读一个已选会话文件，退出只关闭自身。默认交互 TUI 仍属于唯一 Runtime，仍需持有原实例锁。显式 `--history-file` 使用后端实际写入的绝对路径，缺省只读当前 HOME 的普通配置。范围和验证见 [task-080](../tasks/task-080.md)。
