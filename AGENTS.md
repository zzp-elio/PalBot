# PalBot · AGENTS.md

> 本文件是项目的**静态核心**：定位、需求、待调研问题、规范、工作方式。
> 不写运行日志、不写进度、不写技术方案。项目状态只看 `STATE.md`，技术决定只看 `docs/decisions/`。

## 1. 产品定位

PalBot 是一个跑在本地的 personal agent：**像一个同事，只有一个永远不关的聊天窗口**。
它不跟 Claude Code 比谁写代码更强，它的工作是跨任务、跨时间的**派活、跟进、汇报**，像一个"技术超强的秘书"。

## 2. 需求（PalBot 必须做到）

1. **单一窗口**：一个永远不关的对话窗口，用起来像一个同事 / 秘书。
2. **多任务感知**：同时知道有哪些任务、各自进展到哪一步，问一句就能讲清楚。
3. **随时秒回**：后台工作在跑时，也能马上回复用户。
4. **可以插话**：用户能在它干活的中途补充、纠正或叫停。
5. **主动汇报**：后台任务 / 子 agent 完成后，主动把结果告诉用户。
6. **长期记忆**：记得用户本人和各个项目，跨会话不忘。
7. **Skills**：可以加载和积累可复用的技能。
8. **定时任务**：能创建定时 / 周期任务，到点自动执行。
9. **本地运行**：跑在用户自己的 Mac 上。
10. **模型无关**：不绑定模型供应商，用 OpenAI SDK 的 Responses API（见 docs/decisions/001）；API key、base_url、模型名全部来自配置，代码里不写死。

## 3. 待调研的技术问题

本地可参考的内容在/Users/zzp/zzp/oss-ref/，同时可以联网去检索其他可参考的内容，如果高度相关，那么git clone到/Users/zzp/zzp/oss-ref/。
每个决定记录在 `docs/decisions/`。决定之前不要写相关实现。
调研笔记放在 `docs/research/`。

## 4. 代码规范

- **Python 3.11+，uv 管理环境**：每个项目一个 uv 环境，一律 `uv run ...`；不用 conda，不用全局 pip。
- **高内聚、低耦合**：一个函数只做一件事。
- **先写最直白的代码**：抽象和接口等真正需要时再加（记录在 docs/decisions/）；函数短小；不使用模块级可变全局状态（常量可以）。
- **注释**：简体中文，适量、清楚，写"为什么"。公开函数要有类型标注。
- **测试**：pytest；单元测试不访问网络，LLM 一律用假客户端。
- **密钥**：API key 只从环境变量读取；`.env` 在 `.gitignore` 里，仓库只提交 `.env.example`。

## 5. 目录约定

```
AGENTS.md / STATE.md      # 静态核心 / 唯一状态来源
docs/tasks/task-xxx.md    # 任务卡
docs/decisions/           # 技术决定（一个决定一个文件）
docs/research/            # 调研笔记
scripts/check_tasks.py    # 任务卡与 STATE.md 一致性检查
src/palbot/  tests/       # 源码 / 测试
```

## 6. 任务系统规则（必须遵守）

1. **先有卡，先讨论，审核后再动手**：任何代码改动都对应一张 `docs/tasks/task-xxx.md`，并在 `STATE.md` 里有链接。建立任务卡时，必须先调研并参考开源实现（`/Users/zzp/zzp/oss-ref/`），把设计方案和任务卡交给用户审核讨论；**严禁未与用户讨论、未经用户明确同意就自作主张直接编码执行**。
2. **认领**：用户审核确认同意后，动手前把卡片 frontmatter 的 `status` 改为 `doing`，同步 `STATE.md`。
3. **一次只做一张卡**；`depends_on` 里的卡全部 `done` 才能认领。
4. **自测**：逐条核对"验收标准"，运行卡片里的测试命令。
5. **完成**：改为 `done` 并同步 `STATE.md`；卡住改为 `blocked`，在卡片"备注"写原因。
6. **提交前**运行 `uv run python scripts/check_tasks.py`（环境建好前用 `python3`），通过再 commit。
7. **不超范围**：卡片没要求的不做；需要新功能先在 `STATE.md` 路线图加一行，再建卡。

任务卡 frontmatter：`id`、`title`、`status`（todo | doing | done | blocked）、`depends_on`（列表）、`created`（YYYY-MM-DD）。
正文第一句固定为"开始前先读 AGENTS.md 和 STATE.md。"。
任务卡正文必须严格包含以下标准化章节：
1. `## 为什么做`：痛感先行，阐明当前代码缺陷、翻车场景或架构瓶颈；
2. `## 参考的 OSS 实现`：指明参考的本地开源项目（`/Users/zzp/zzp/oss-ref/`）、对应文件路径、关键代码逻辑与为什么这么做；
3. `## 如何做（技术实现）`：架构与数据流流转、状态机设计、关键接口契约；
4. `## 要创建或修改的文件`：清晰列出改动文件范围（创建/修改/测试）；
5. `## 验收标准`：逐条明确、可量化验证的测试判据；
6. `## 不要做的事`：明确边界与防过度设计红线；
7. `## 备注`：技术取舍、依赖说明或后续演进提示。

## 7. 工作方式（给编码 agent）

- 每次开新会话：先读 `AGENTS.md` 和 `STATE.md`，再读当前任务卡。
- **讨论与审核前置**：先出卡片并结合开源实现（`/Users/zzp/zzp/oss-ref/`）与用户讨论技术方案，经用户审核批准后方可开工，绝不抢跑执行。
- 只改卡片列出的文件；要改别的文件，先在卡片"备注"里写理由。
- 卡片没写清楚就停下来问，不要自己发明接口或架构。
- 常用命令：`uv sync`、`uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py`。

## 8. 参考实现（只读，设计前先查，严禁闭门造车）

- **严禁闭门造车（OSS-First 铁律）**：设计任何技术方案、数据流或交互逻辑前，**严禁凭空空想，第一动作必须先查参考实现**：遇到任何交互、协议、状态管理的设计难题，第一反应绝不是自己发明规则，而是第一时间用 grep/find 去 /Users/zzp/zzp/oss-ref/（Codex, Nanobot, OpenCode, OpenClaw 等）检索成熟项目是怎么写的、踩过哪些坑。任务卡必须写透 OSS 溯源： 在建立任何新任务卡（Task）时，必须在 ## 参考的 OSS 实现 章节中明确列出参考的文件路径与核心机制，经过对比验证后再动手。
- **不要仅仅参考一个或者少部分开源产品**：通过参考和对比oss-ref文件夹下的所有开源产品去参考来实现待完成的功能。
- **绝不针对上游架构缺陷在下游打局部补丁**：当遇到逻辑别扭、切词复杂、不断打补丁的场景时，必须反思上游数据结构和状态设计（例如多模态独立分篮子 vs 单字符串混合通道），对齐顶尖开源的系统级解法。拒绝在破车上打补丁，直面架构根因： 遇到“解析复杂”、“切词翻车”等别扭的实现时，必须反思是不是数据流和状态设计本身就错了（比如把两个模态强行揉在了一个字符串里）。宁可重构上游分篮子，也不在下游写恶心的正则。

设计任何技术细节前，先看成熟开源项目怎么做、为什么这么做，不要凭感觉定。本机已浅克隆到 `/Users/zzp/zzp/oss-ref/`（只读，不要修改；更新用 `git pull`）：

| 本地目录 | GitHub | 为什么参考 |
|---|---|---|
| `pi/` | https://github.com/earendil-works/pi | 极简 agent loop、会话 JSONL、压缩 |
| `codex/` | https://github.com/openai/codex | 会话记录、补未配对调用、权限 |
| `openclaw/` | https://github.com/openclaw/openclaw | 单一主会话、聊天渠道、定时任务 |
| `hermes-agent/` | https://github.com/NousResearch/hermes-agent | 防崩溃写盘、记忆、Skills、后台任务 |
| `nanobot/` | https://github.com/HKUDS/nanobot | 轻量 Python 个人 agent，体量最接近 PalBot |
| `open-duet/` | https://github.com/Anil-matcha/open-duet | Python 个人 agent：记忆、定时任务、执行前审批 |
| `OpenMausBot/` | https://github.com/milind-soni/OpenMausBot | 开源版 Grok Bot 类产品 |
| `letta-code/` | https://github.com/letta-ai/letta-code | 长期记忆（原 MemGPT） |
| `comma/` | https://github.com/AFK-surf/Comma | Elixir 写的常驻助理，单一连续对话（sessionless），思路与 PalBot 最像 |
| `opencode/` | https://github.com/sst/opencode | TypeScript 写的开源编码 agent（终端 + 桌面），多模型、工具与会话管理成熟 |

项目对比见 `docs/research/personal-agent-oss.md`。
