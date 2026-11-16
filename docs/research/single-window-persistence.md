# 单窗口个人 Agent 的对话持久化设计笔记（给 PalBot）

> 调研日期：2026-11-05（Asia/Shanghai）
> 目的：PalBot 是「一个窗口、一条永不结束的对话」的本地 Python 秘书，不是多会话 coding CLI。本文回答：磁盘上存什么、发给模型什么、`/clear` 该怎么理解、现在用 JSONL 还是 SQLite、以后压缩怎么挂上去、崩溃怎么不丢数据。
> 标【未确认】的地方是没在源码/官方文档里直接核实的推断。

---

## 0. 先把几个词说清楚

- **单窗口 / 主会话（main session）**：用户眼里永远只有一条对话，像跟秘书聊 Telegram，不像 Claude Code / Pi 那种「每个目录很多 session」。
- **原始日志（raw log / transcript）**：磁盘上完整、按时间追加的对话记录。工具调用、工具结果、用户消息都在，压缩也不删。
- **工作上下文（working context）**：真正塞进下一次模型请求的那一小段。通常 = 最近若干条消息，或者「最近一次压缩摘要 + 摘要之后的消息」。
- **压缩 / 压缩检查点（compaction）**：上下文快满时，把旧消息总结成一段摘要，写进日志；以后发给模型时用摘要顶替旧原文。磁盘上的旧原文一般还在。
- **重置边界（reset boundary）**：用户说「忘掉刚才聊的、重新开始」时，在日志里打一个标记。之后工作上下文从标记之后开始；旧日志可归档、可搜索，但不进模型。
- **只追加（append-only）**：只往文件末尾写新行，不回头改旧行。程序中途崩了，最多丢最后不完整的一行。

---

## 1. 为什么单窗口会改变设计

多会话 coding agent（Pi、Claude Code、Codex）的默认心智是：

- 每个任务 / 每个目录一个 session 文件；
- `/new` = 开新文件；
- `/resume` = 选一个旧文件接着聊。

单窗口个人 agent（OpenClaw 的 main session、Meta Muse 的「一条主聊天」、OpenAI Dots 的「跟一个助手持续共事」）的默认心智是：

- **永远只有一条活着的对话**；
- 跨渠道、跨设备、跨重启，用户期望「接着上次聊」；
- 「清空」不是删库，而是「这段工作告一段落，模型从空白再开始」，但人可能还想翻旧记录。

所以持久化要拆成两层，不能混成一个文件既当「全部历史」又当「发给模型的内容」：

| 层 | 存什么 | 谁读 |
|---|---|---|
| 原始日志 | 每一次用户输入、模型输出、工具调用/结果、压缩摘要、重置标记 | 重启恢复、审计、以后搜索 / 记忆检索 |
| 工作上下文 | 从「最近一次压缩或重置」往后的有效消息 | 每次 `responses.create` |

**反面教材**：Codex 有用户报告，压缩时把 rollout JSONL **原地改写**，几十万条记录变成几百条，可见聊天历史一起没了（[openai/codex#44363](https://github.com/openai/codex/issues/44363)）。结论：**压缩只改「发给模型的视图」，不要改写或截断原始日志。**

---

## 2. 磁盘上存什么 vs 每轮发给模型什么

### 2.1 共识做法

几乎所有成熟系统都是：

```text
磁盘：完整只追加日志（+ 可选的压缩/重置标记）
      │
      │  启动 / 每轮前投影
      ▼
内存：working context（摘要 + 尾部消息）
      │
      │  API 请求
      ▼
模型：只看到 working context（外加系统提示词、工具定义）
```

### 2.2 各系统怎么做（有证据的）

#### OpenClaw（最接近「单窗口个人秘书」）

- 产品默认：所有私信汇入 **一条 main session**（`agent:<id>:main`），手机、电脑、Slack 同一条脑。文档：[The main session](https://docs.openclaw.ai/concepts/main-session)。
- 磁盘两层：会话元数据 + **append-only 转录**，现在落在 per-agent SQLite；旧版曾是 JSONL，已迁走。文档：[Session state on disk](https://docs.openclaw.ai/reference/session-management-compaction/store)。
- 压缩：在转录里追加一条 `compaction` 记录，带 `firstKeptEntryId`；之后模型只看「摘要 + firstKept 之后」。原文仍在库里。文档：[Compaction](https://docs.openclaw.ai/reference/session-management-compaction/compaction)。
- `/new` / `/reset`：在现有会话上记一条 **reset 边界**，默认保留可搜索的旧转录；可选把尾部刷进 `MEMORY.md` / 日报。不是物理删除。文档：[Session schema](https://docs.openclaw.ai/reference/session-management-compaction/schema)、[main session](https://docs.openclaw.ai/concepts/main-session)。
- 默认 **不做** 按天自动重置；靠压缩把活上下文压住。

#### Hermes Agent（NousResearch）

- `~/.hermes/state.db`（SQLite WAL）：`sessions` + `messages` + FTS5 全文检索。文档：[Session Storage](https://hermes-agent.nousresearch.com/docs/developer-guide/session-storage)。
- 早期是 per-session JSONL，后换成 SQLite（并发多渠道 gateway 需要）。
- 压缩：默认 **in-place**——同一 `session_id` 上把旧行标 `active=0`，插入新摘要 + 保留尾部为 `active=1`；旧行仍可搜。见 [issue #38763](https://github.com/NousResearch/hermes-agent/issues/38763) 与配置文档里的 `compression.in_place: true`。
- 单用户个人助手场景下，一个 Telegram chat 对应一条长 session，靠压缩续命，而不是天天 `/new`。

#### Pi（earendil-works/pi，PalBot 当参考答案）

- 路径：`~/.pi/agent/sessions/.../<timestamp>_<id>.jsonl`。文档：[Session File Format](https://pi.dev/docs/latest/session-format)、源码 `packages/coding-agent/src/core/session-manager.ts`（本机 clone commit `d57c2d2`）。
- 每行一个 entry：`message` / `compaction` / `model_change` / …；树结构用 `id` + `parentId`（PalBot 现阶段不需要树）。
- 压缩 entry 含 `summary` + **必填** `firstKeptEntryId`。重建上下文：取路径上**最近一条** compaction，用它的 summary，再接上从 `firstKeptEntryId` 到叶子的条目。
- 写入：`appendFileSync` 追加一行；偶发整文件 rewrite（迁移等）。crash 时最多坏最后一行。
- Pi 本身是**多 session** coding agent；单窗口产品（见下文 PiAssistant）往往固定一个 `main.jsonl`。

#### Claude Code

- `~/.claude/projects/<path>/<session>.jsonl`，只追加。官方：[Manage sessions](https://code.claude.com/docs/en/sessions)。
- 压缩：追加 `system` + `subtype: compact_boundary`，紧接着一条带 `isCompactSummary: true` 的 user 记录；resume 时从**最后一个** boundary 的摘要 + 之后未总结消息继续。磁盘旧行保留，默认约 30 天清理。第三方拆解：[chatrecall 指南](https://chatrecall.dev/guides/claude-code-compact-context-loss/)、[format notes](https://github.com/renrenmimi/AgentTape/blob/main/docs/format-notes.md)。
- `/clear`：开空上下文；**旧 session 仍可 `/resume`**。这是「上下文重置，日志保留」的典型语义。

#### Codex CLI

- `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl`。格式说明（第三方对照源码）：[txcript codex.md](https://raw.githubusercontent.com/skillsynchq/txcript/main/docs/formats/codex.md)；源码 `codex-rs/rollout/`。
- 设计意图是完整 rollout；压缩本应只影响模型侧。但有 destructive rewrite 的真实事故报告（见上），PalBot **不要学「压缩 = 改写同一文件」**。

#### Letta / MemGPT（「一个永生 agent」）

- 产品模型：每个 agent **一条永续消息线程** + 分层记忆。博客：[Agent Memory](https://www.letta.com/blog/agent-memory/)。
  - **Message buffer**：当前窗口里的最近消息（短时）。
  - **Core memory**：钉在系统提示里的可编辑块（人设、用户偏好）。
  - **Recall memory**：整段对话史落库，可搜索，不在窗口里。
  - **Archival memory**：刻意写入的长期知识库。
- 启发：单窗口不是「无限塞进 context」，而是 **日志永续 + 窗口有界 + 长期记忆另存**。PalBot 现在不做 memory/skills，但日志格式要能将来当 recall 的原料。

---

## 3. 和 Dots / Muse 同类的开源单窗口产品

闭源参考（只作产品心智，**落盘细节未公开**）：

- **Meta Muse**：刻意做成「一条主聊天，像跟人聊」；可打断、可并行丢任务；后来才加 side chats。设计文：[How We Designed Muse](https://introducing.muse.ai/)。【未确认】服务端如何存 transcript / compaction。
- **OpenAI Dots**：always-on 个人 agent，跨 ChatGPT / Slack / Teams 带上下文。官方：[Introducing dots](https://openai.com/index/introducing-dots/)。【未确认】持久化实现。

下面是**已核实存在**、且文档里写清了「单线程 / 主会话 + 本地持久化」的开源对照：

| 项目 | 像什么 | 会话怎么存 | 压缩 / 清空 | 链接 |
|---|---|---|---|---|
| **OpenClaw** | 最接近 Muse/Dots 的自托管版：多 IM → 一条 main session | SQLite 转录 + 会话行；旧 JSONL 已迁 | 转录内 `compaction`；`/new`=`reset` 边界，旧转录可搜 | [main session](https://docs.openclaw.ai/concepts/main-session) |
| **nanobot** (HKUDS) | 轻量自托管个人 agent；可 `unifiedSession` 跨渠道共用一条 | `~/.nanobot/sessions/<id>/sessions.sqlite3`（已从 JSONL 迁 SQLite） | Dream 巩固 MEMORY；session 与 memory 分离 | [concepts.md](https://raw.githubusercontent.com/HKUDS/nanobot/main/docs/concepts.md) |
| **Hermes Agent** | Gateway 多渠道 + CLI；会话可很长 | `~/.hermes/state.db`，FTS5 | 默认同 session in-place compact | [session-storage](https://hermes-agent.nousresearch.com/docs/developer-guide/session-storage) |
| **PiAssistant** (rhjoh) | 网关持有 **一个** Pi RPC 会话，Telegram/Web/TUI 共用 | 固定 `~/personal_assistant/sessions/main.jsonl`；`/session/new` **归档**再开新 | 靠 Pi 自带 compaction；new = 归档旧文件 | [README](https://raw.githubusercontent.com/rhjoh/PiAssistant/main/README.md) |
| **pi-telegram-agent** | 单用户 Telegram + Pi SDK 最小壳 | `data/<chatId>/*.jsonl`（Pi SessionManager） | Pi auto-compaction；`/reset` 清 session 重来 | [README](https://raw.githubusercontent.com/analyticalmonk/pi-telegram-agent/main/README.md) |
| **Jeeves** (eddmann) | Telegram-only 个人管家，刻意学 OpenClaw 做小 | `workspace/sessions/*.jsonl` 只追加；超 1MB 轮转编号文件 | 写入 `{"@@compaction":true}` 标记；`get()` **从后往前**找最后一个标记，只加载之后；标记前仍索引可搜 | [ARCHITECTURE.md](https://raw.githubusercontent.com/eddmann/jeeves/main/docs/ARCHITECTURE.md) |
| **little-goblin / goblin v2** | 单操作者、App + 可选 Telegram；话题/滚动 DM = 会话 | 机器状态在 SQLite（WAL）；对话是 conversation 的 durable event history | `/compact`；DM 有 rolling + `/new`/`/back`；组话题当会话 | [DESIGN.md](https://raw.githubusercontent.com/bermudi/little-goblin/main/DESIGN.md)、[README](https://raw.githubusercontent.com/bermudi/little-goblin/main/README.md) |
| **NekoBot** (j3ttt) | Claude Agent SDK + IM 网关 | 每 `channel:chat_id` → Claude `session_id`，`resume=session_id` | 分层 memory（core/active/archive/journal.jsonl），不是自管 JSONL | [GitHub](https://github.com/j3ttt/nekobot) |
| **agent-stoat** (elemein) | 本地 persistent 模式（自承学 OpenClaw） | 会话目录 + `MEMORY.md` / 日报；【未确认】transcript 精确格式 | 4AM 巩固记忆并清上下文；有 compaction preset | [GitHub](https://github.com/elemein/agent-stoat) |

**对 PalBot 最有用的开源对照**：

1. **Jeeves 的 compaction marker**：JSONL 里打标记，加载时从尾部找最后标记——实现极小，和「单文件长对话」完美匹配。
2. **PiAssistant 的 `main.jsonl`**：单窗口 = 固定一个文件路径，不要 session picker。
3. **OpenClaw `/new` = 边界而非删除**：清空不等于丢档案。

---

## 4. `/clear` 在单窗口里该是什么意思

三种常见语义：

| 语义 | 磁盘 | 模型下次看到 | 适合 |
|---|---|---|---|
| **A. 物理删除** | 删文件 / 清空表 | 空 | 隐私「烧掉」；日常慎用 |
| **B. 归档后新开**（PiAssistant `/session/new`） | 旧 `main.jsonl` 挪到 `archived/`，新空文件 | 空 | 还想保留完整旧文件 |
| **C. 上下文重置边界**（OpenClaw `/new`、Claude `/clear` 可 resume、Jeeves 的 marker 思想） | 追加一条 `reset` / 等价标记；旧行不动 | 空（或只留系统提示） | **单窗口默认推荐** |

PalBot 建议：**默认 C**；需要时再提供「归档并新开」或「彻底删除」作为显式危险操作。

用户说 `/clear` 时的体验文案建议：「已清空当前上下文；完整记录仍在本地日志里。」避免让人以为电脑把聊天物理删了。

---

## 5. 这一阶段：JSONL 还是 SQLite？

| | JSONL | SQLite |
|---|---|---|
| 实现量 | 十几行 append + 读回 | schema、迁移、连接 |
| 崩溃安全 | 追加一行；坏最后一行可跳过 | WAL 事务更强，但代码多 |
| 人眼调试 | `tail -f` / `jq` 直接看 | 要 SQL |
| 并发多写 | 单进程够用；多进程抢文件麻烦 | WAL 适合 gateway 多渠道 |
| 全文检索 | 以后另建索引，或扫文件 | FTS5 现成（Hermes/Jeeves/nanobot） |
| 业界趋势 | Pi / Claude / Codex / Jeeves 会话层 | OpenClaw / Hermes / nanobot 在「多渠道 gateway」后迁 SQLite |

**PalBot 现在是单进程 CLI、一个窗口 → 选 JSONL。**

理由：

1. 和「最简单先做」一致；Pi 决策文档也说会话先 JSONL。
2. 单写者，没有 Hermes/OpenClaw 那种多 adapter 抢写。
3. 压缩用「追加 marker」就能挂上，**不必迁库**。
4. 真要 FTS / 多渠道时，再像 nanobot 那样一次性 import JSONL → SQLite（它们就是这么走的）。

---

## 6. 以后压缩怎么挂，避免迁格式

关键约定：**日志永远只追加；压缩 = 再追加一种记录；加载时从尾部找最新检查点。**

推荐记录类型（线性，不要树）：

```text
header     → 文件第一行，元数据
item       → 一条发给 API 的 history 项（message / function_call / function_call_output）
compaction → 摘要 + 说明「从哪之后的 item 仍保留在上下文」
reset      → /clear 边界
```

加载算法（和 Jeeves / Pi / Claude 同源）：

1. 读完全部合法行（跳过坏行）。
2. 从后往前找**最后一个** `compaction` 或 `reset`。
3. 若是 `reset`：工作上下文 = 该标记之后的所有 `item`（通常为空或很少）。
4. 若是 `compaction`：工作上下文 = `[摘要做成的一条 user/system 消息]` + 标记里声明保留的尾部 `item` + 标记之后的新 `item`。
5. 若都没有：工作上下文 = 全部 `item`（早期会话很短时）。

这样：

- 现在不做压缩 → 文件里只有 `header` + `item`，加载 = 全读。
- 以后加压缩 → 只多写 `compaction` 行，**零迁移**。
- `/clear` → 写 `reset`，同样零迁移。

---

## 7. 崩溃安全与残缺一轮

### 7.1 写入规则

1. **每产生一个 history 项就立刻 append 一行**（用户消息、function_call、function_call_output、最终 reply 各一行），不要等整轮结束再写。
2. 每行 `json.dumps(..., ensure_ascii=False) + "\n"`，用追加模式打开；Python 里可 `f.flush()`；可选 `os.fsync`（PalBot 单机可先 flush）。
3. 读回时：某行 `json.loads` 失败 → **跳过并打日志**（典型是进程在写一半时被杀）。

### 7.2 残缺 turn（有 function_call 无 output）

API / Ctrl+C / 杀进程都可能导致：日志末尾是 `function_call`，没有对应 `function_call_output`。

OpenAI Responses / ChatCompletions 都要求 call 与 output 配对，否则下一轮 400。

**加载时修复（建议）：**

- 从工作上下文末尾往前看，收集未配对的 `call_id`；
- 为每个补一条 `function_call_output`，内容类似 `"错误：该工具调用在上次运行中断，未产生结果。"`；
- **补的这条也 append 进日志**，避免每次启动都「假修复」。

Claude Code 文档也写明：resume 时**不会重跑**崩溃时正在执行的工具，而是让模型在下一轮用户消息里看到未完成状态。

---

## 8. 写入路径与加载路径（图）

```mermaid
flowchart TD
  subgraph write [运行中写入]
    U[用户输入] --> W1[append type=item role=user]
    W1 --> L[agent_loop]
    L --> API[responses.create]
    API --> FC{有 function_call?}
    FC -->|是| W2[append function_call]
    W2 --> T[执行工具]
    T --> W3[append function_call_output]
    W3 --> API
    FC -->|否 最终回复| W4[append message assistant]
    W4 --> Idle[回到提示符]
    Clear["/clear"] --> WR[append type=reset]
    WR --> Idle
    Future["以后: 上下文将满"] --> WC[append type=compaction]
    WC --> Idle
  end

  subgraph load [启动加载]
    R[打开 ~/.palbot/main.jsonl] --> P[逐行 json.loads<br/>坏行跳过]
    P --> Fix[末尾未配对 function_call<br/>补 interrupted output 并落盘]
    Fix --> Scan[从后往前找最后 compaction/reset]
    Scan -->|无标记| All[working = 全部 item]
    Scan -->|reset| After[working = 标记后 item]
    Scan -->|compaction| Sum[working = 摘要 + 保留尾部 + 之后 item]
    All --> Mem[内存 history]
    After --> Mem
    Sum --> Mem
  end
```

---

## 9. PalBot 现在的最小推荐设计

### 9.1 文件位置

```text
~/.palbot/
  main.jsonl          # 唯一活会话（单窗口）
  archived/           # 可选：将来「归档并新开」时把旧 main 挪过来
```

环境变量可覆盖：`PALBOT_SESSION_PATH`（默认 `~/.palbot/main.jsonl`）。

不要做 session 列表、不要默认按时间戳开新文件——那是多窗口心智。

### 9.2 行格式示例

```jsonl
{"type":"header","version":1,"created_at":"2026-11-05T11:00:00+08:00","model":"gpt-5.1"}
{"type":"item","ts":"2026-11-05T11:01:02+08:00","item":{"type":"message","role":"user","content":"帮我列一下今天待办"}}
{"type":"item","ts":"2026-11-05T11:01:05+08:00","item":{"type":"function_call","call_id":"call_1","name":"run_shell","arguments":"{\"command\":\"date\"}"}}
{"type":"item","ts":"2026-11-05T11:01:06+08:00","item":{"type":"function_call_output","call_id":"call_1","output":"Thu Nov 5 ..."}}
{"type":"item","ts":"2026-11-05T11:01:08+08:00","item":{"type":"message","role":"assistant","content":"今天是 ..."}}
{"type":"reset","ts":"2026-11-05T12:00:00+08:00","reason":"user_/clear"}
{"type":"compaction","ts":"2026-11-05T18:00:00+08:00","summary":"用户在讨论 PalBot 持久化……","keep_last_n":12}
```

说明：

- `item.item` 直接复用现在内存里传给 Responses API 的 dict（已不含 reasoning）。
- `compaction.keep_last_n` 或 `first_kept_ts` 二选一即可；线性日志用 `keep_last_n` 更简单。【实现时定一个，写进任务卡】
- 不在 JSONL 里存加密 reasoning（当前中转站决策）；字段预留也不必要，免诱惑。

### 9.3 加载伪代码（约 15 行量级）

```python
def load_history(path: Path) -> list[dict]:
    entries = []
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # 崩溃留下的半行

    # 找最后检查点
    cut = 0  # entries 下标：从这里之后的 item 进入候选
    summary = None
    keep_last_n = None
    for i in range(len(entries) - 1, -1, -1):
        t = entries[i].get("type")
        if t == "reset":
            cut = i + 1
            break
        if t == "compaction":
            cut = i + 1
            summary = entries[i]["summary"]
            keep_last_n = entries[i].get("keep_last_n")
            break

    items = [e["item"] for e in entries[cut:] if e.get("type") == "item"]
    if keep_last_n is not None and summary is not None:
        # 压缩前的尾部：简化版 —— 只保留标记后的 items；
        # 若实现「标记前仍保留 N 条」，需在写 compaction 时把 N 条之前的 item 仍算进 keep。
        items = items[-keep_last_n:] if keep_last_n else items
        items = [{"type": "message", "role": "user",
                  "content": f"[此前对话摘要]\n{summary}"}] + items

    history = repair_unpaired_calls(items)  # 补 interrupted output，并 append 到文件
    return history
```

写入：

```python
def append_entry(path: Path, entry: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        f.flush()
```

在 `agent_loop` 里：每往内存 `history` append 一项，就 `append_entry(..., {"type":"item", "ts":..., "item": that})`。

### 9.4 `/clear` 语义（现在就定）

1. 往 `main.jsonl` append：`{"type":"reset","ts":"...","reason":"user_/clear"}`。
2. 内存 `history.clear()`。
3. 打印：已清空上下文；完整记录仍在 `~/.palbot/main.jsonl`。
4. **不**删文件、**不**重命名（归档当后续可选命令，例如 `/archive`）。

### 9.5 和当前阶段其它需求的衔接

| 需求 | 和持久化的关系 |
|---|---|
| API 报错不退出 | 本轮已 append 的 item 留在盘上；catch 后回到提示符，history 内存与磁盘一致 |
| Ctrl+C 打断一轮 | 停模型/工具；对未完成的 function_call 写 interrupted output（内存 + 磁盘）；不退出进程 |
| `/clear` | 见上 |
| `edit_file` 工具 | 无关持久化格式 |
| 以后 compaction | 只多一种 `compaction` 行 + 加载分支 |
| 以后长期记忆 | 日志当 recall 原料；MEMORY.md 另存——**不要**把记忆塞进 JSONL 当唯一真相 |

---

## 10. 现在明确不做（延后）

- Session 树 / `parentId` / `/tree` 分支（Pi 有，单窗口用不到）
- SQLite + FTS（等真有搜索「三个月前说的那句话」再做）
- 多文件 session picker / `--resume` 选会话（单窗口无「选」）
- 加密 reasoning 回传（中转站限制，见决策 001）
- Dream / MEMORY.md / skills（用户声明本阶段不做）
- 按天自动 `/new`（OpenClaw 也是 opt-in；秘书场景默认连续更好）
- 把 working context 和 raw log 拆成两个文件（一个 JSONL + marker 已够；Codex 事故说明「一个文件但压缩时改写」才危险，不是「一个文件」本身危险）

---

## 11. 未能核实的事项

1. **Meta Muse / OpenAI Dots** 服务端 transcript 与 compaction 的具体存储格式——无公开技术文档。
2. **OpenClaw** `/new` 在 SQLite 里 `reset` 行的精确字段列表——文档描述了行为与 `reset` 类型，未在本环境打开其 sqlite schema 源码逐列核对。
3. **Jeeves** `@@compaction` 标记后「紧跟的 compacted messages」是否仍含 tool 配对修复——架构文档有写 orphan tool_result 修复，未跑其测试。
4. **nanobot** 当前 main 是否已默认 SQLite（文档与 PR 均指向 SQLite；本地未 clone 验证版本号）。
5. **Pi** `appendFileSync` 是否每条都 `fsync`——源码见 append；是否 fsync【未确认】。
6. **agent-stoat** persistent 模式的 transcript 文件格式——README 未写清到行级。
7. 中转站是否会对超长 JSONL 回放的请求做特殊限制——与格式无关，上线后用缓存行观察即可。

---

## 12. 一句话结论

单窗口秘书 = **一个只追加的 `main.jsonl`（完整真相）+ 内存里由「最后一次 reset/compaction」投影出的 working context（模型所见）**；`/clear` 只打 reset 边界；压缩以后同样只追加，不改写历史。这和 OpenClaw main session、Jeeves marker、Pi/Claude compaction boundary 同一家族，又保持 PalBot 现在「几十行 Python」的体量。

## 13. 模型可见的用户消息时间（2026-11-15）

- **Hermes Agent**，本机源码 commit `1fcc57e6d23052e46265efc30b57c7e9a971e08b`。`_hmwa_apply_message_timestamp` 分别返回用于 Agent 的 `message_text`、干净的 `persist_user_message` 和独立的 `persist_user_timestamp`。回放时 `_build_gateway_agent_history` 从 `msg.get("timestamp")` 取时间，按开关渲染。开关默认关闭，括号前缀包含星期、秒和时区缩写。[入站处理](https://github.com/NousResearch/hermes-agent/blob/1fcc57e6d23052e46265efc30b57c7e9a971e08b/gateway/run_turn_prepare.py#L600-L629) [历史回放](https://github.com/NousResearch/hermes-agent/blob/1fcc57e6d23052e46265efc30b57c7e9a971e08b/gateway/run.py#L1282-L1298) [默认开关](https://github.com/NousResearch/hermes-agent/blob/1fcc57e6d23052e46265efc30b57c7e9a971e08b/gateway/run.py#L1219-L1230) [前缀格式](https://github.com/NousResearch/hermes-agent/blob/1fcc57e6d23052e46265efc30b57c7e9a971e08b/gateway/message_timestamps.py#L103-L137)
- **OpenClaw**，本机源码 commit `f77032845236b5f6093c81b12be9bc4bbf69c3da`。`buildTemporalContextText` 从 `Date.now()` 构造 `Current date`，并写入 `Time zone`。Telegram 把 `msg.date * 1000` 得到的 `messageTimestamp` 交给 `formatInboundEnvelope`。[运行时日期](https://github.com/openclaw/openclaw/blob/f77032845236b5f6093c81b12be9bc4bbf69c3da/src/agents/date-time.ts#L65-L77) [Telegram 时间来源](https://github.com/openclaw/openclaw/blob/f77032845236b5f6093c81b12be9bc4bbf69c3da/extensions/telegram/src/bot-message-context.session.ts#L201) [入站信封](https://github.com/openclaw/openclaw/blob/f77032845236b5f6093c81b12be9bc4bbf69c3da/extensions/telegram/src/bot-message-context.session.ts#L409-L422)

对 PalBot 的适用范围见[决定 026](../decisions/026-用户消息记录时间前缀.md)。Hermes 的回放说明已有时间元数据可以在请求边界渲染。PalBot 使用信封 `ts` 作为记录时间，精确到分钟并保留原始 UTC 偏移。OpenClaw 的运行时日期和 Telegram 平台时间是另外两种时间来源。以上为固定版本的静态源码核对，实际对话中模型如何使用时间仍需人工试聊。
