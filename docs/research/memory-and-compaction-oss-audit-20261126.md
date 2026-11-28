# 记忆与上下文压缩：oss-ref 与公开资料调研（2026-11-26）

> 调研日期：2026-11-26（Asia/Shanghai）。这是对照开源实现和公开文章的事实梳理，不是 PalBot 技术方案，也不锁定 v1 设计。先前备忘见同目录 [agent-memory-references.md](./agent-memory-references.md)（仓库内路径：`docs/research/agent-memory-references.md`）。本文在其基础上扩展，不替代它。
>
> 约定锚点（只作对照，不视为已拍板的产品要求）：记忆抽取与上下文压缩保持相互独立；压缩前可能先做记忆抽取；Letta Code 优先，Hermes / OpenClaw 作为更简单的第一版对照；Skills v1 已完成；未来希望多模态，v1 先覆盖文本和图片，视频暂不做。

## 1. oss-ref 更新结果

调研对象在用户电脑 `/Users/zzp/zzp/oss-ref/`。按约定只做快进更新，不 `reset --hard`、不改分支、不 push、不改 remote、不丢弃本地修改、不在用户 Mac 上新克隆。

实际目录共 13 个（预期清单之外还有 `deepseek-harness`、`dsh-superagent-prototype`、`sandbox-runtime`），全部处理。`/Users/zzp/zzp/PalBot` 的 git 未改动。

### 1.1 为什么多数浅克隆没能更新工作区

除 `deepseek-harness`、`dsh-superagent-prototype` 外，其余都是 `shallow=true`。对浅克隆执行 `git fetch --depth=1` 后，远程跟踪分支被记为 forced update，本地 tip 与新 tip 在浅历史上没有可见共同祖先，`git merge --ff-only` 报 `refusing to merge unrelated histories`。按约定失败即停、不 force。工作区文件仍停在更新前的 HEAD。

**重要：本次调研读的是 fetch 之后的远程跟踪分支（`origin/main`、`origin/master`、`opencode` 的 `origin/dev`），不是未快进的工作区。** 也就是说，结论对应下表「远程最新」列，并在每节标明短哈希。comma 因工作区有本地修改，只 fetch、未 merge，同样按 `origin/main` 阅读。

EverOS 不在 oss-ref 中。按约定只在盒子浅克隆：`https://github.com/EverMind-AI/EverOS`，HEAD `d2b7478`（2026-11-25 19:58 +0800，chore(release): v1.8.0），路径 `/workspace/palbot-memory-compression-research-20261126/EverOS`。未在用户电脑新建 checkout。

### 1.2 更新一览

| 仓库 | remote | 本地分支 | 更新前 HEAD | shallow | 工作区脏文件 | fetch | 工作区是否快进 | 远程最新 HEAD（调研所用） | 说明 |
|---|---|---|---|---|---|---|---|---|---|
| OpenMausBot | `https://github.com/milind-soni/OpenMausBot.git` | `main` | `7117517` Merge PR #4501 train/nov4-d | 是 | 无 | 成功 | 否（ff-only 失败） | `77d4299` This computer and My Cloud together… (#7566) | 工作区仍为旧 tip |
| codex | `https://github.com/openai/codex.git` | `main` | `529d965d` Add ChatGPT token stdin authentication… (#59569) | 是 | 无 | 成功 | 否 | `8727186a` Test hosted root turn suspension… (#64128) | 同上 |
| comma | `https://github.com/AFK-surf/Comma.git` | `main` | `66ab3dc9` Sync Comma source | 是 | `M .vscode/settings.json` | 成功（只 fetch） | 跳过 merge | `b59a2223` Remove macOS signing keychain | 保留本地修改 |
| deepseek-harness | `https://github.com/deepseek-ai/deepseek-harness.git` | `master` | `fcc0ad4621` Merge PR #7873 release-dsh-0.2.2-rc.1 | 否 | 无 | 成功 | 是 | `4b399c39a6` Merge PR #8961 worktree-release-dsh-0.2.3-alpha.2 | 唯一成功快进的大仓 |
| dsh-superagent-prototype | `https://github.com/deepseek-ai/dsh-superagent-prototype.git` | `main` | `8c32a9d` feat: add the dsh-superagent research prototype | 否 | 无 | 成功 | 已是最新 | `8c32a9d` 同左 | — |
| hermes-agent | `https://github.com/NousResearch/hermes-agent.git` | `main` | `1fcc57e6` refactor(bot-mode)… | 是 | 无 | 成功 | 否 | `04be1bc0` fix(gateway): unreadable-config bookkeeping… | 工作区仍为旧 tip |
| letta-code | `https://github.com/letta-ai/letta-code.git` | `main` | `233c003` chore: bump version to 0.34.41 (#5525) | 是 | 无 | 成功 | 否 | `5ea8ffc` chore: bump version to 0.34.71 (#5891) | 工作区仍为旧 tip |
| nanobot | `https://github.com/HKUDS/nanobot.git` | `main` | `955b1ed` test(cron): durable late-result routing… | 是 | 无 | 成功 | 否 | `c360a10` fix(webui): render bare HTML line breaks (#6804) | 工作区仍为旧 tip |
| open-duet | `https://github.com/Anil-matcha/open-duet.git` | `main` | `601282f` Add read-only GitHub PR review tools | 是 | 无 | 成功 | 否 | `fd8fc07` ci: bound the ffmpeg install… | 工作区仍为旧 tip |
| openclaw | `https://github.com/openclaw/openclaw.git` | `main` | `f77032845` fix(ui): mobile session width checks (#193162) | 是 | 无 | 成功 | 否 | `ef006253e` fix: stop status checks from rolling back healthy legacy Git installs | 工作区仍为旧 tip |
| opencode | `https://github.com/sst/opencode.git` | `dev`（跟踪 `origin/dev`） | `893e8dc4` honor MCP startup timeout (#62019) | 是 | 无 | 成功 | 否 | `314842df` fix(data): sparse early days… (#66561) | 工作区仍为旧 tip |
| pi | `https://github.com/earendil-works/pi.git` | `main` | `d57c2d2` fix(p2): guest turns may use the terminal tool again | 是 | 无 | 成功 | 否 | `8d94085` fix(p2-mac): no 'Cannot reach Pi'… | 工作区仍为旧 tip |
| sandbox-runtime | `https://github.com/anthropics/sandbox-runtime.git` | `main` | `f7a0f19` Release v0.0.82 (#816) | 是 | 无 | 成功 | 否 | `0bbebed` Release v0.0.83 (#824) | 与记忆/压缩无关 |

浅克隆以后若仍要让工作区快进到远程最新，需要加深历史或换一种被用户明确允许的更新方式；本轮没有做。

---

## 2. 逐产品调研

阅读范围包括文档、核心实现、技能/提示词和部分测试名。没有记忆或没有压缩的仓库也写明查了什么。路径均相对于该仓库根，并对应上表「远程最新」提交。

### 2.1 Letta Code（优先对照）

**提交：** `origin/main` `5ea8ffc`。官方产品说明还对照了 [Memory & dreaming](https://docs.letta.com/configuration/memory) 与 [Context hierarchy](https://docs.letta.com/v1-sdk/memory/context-hierarchy/)。

#### 有没有长期记忆，有几种

有，而且分层很清楚。提示词 `src/agent/prompts/letta_root_memfs.md` 把「经验」和「学习」分开：

- **Recall memory（经验）**：所有对话的原文历史，由 harness 自动保存，不能改。当前窗口里只有本会话最近消息，加上被挤出窗口的旧消息摘要。缺过去的细节时，用 recall 子代理去搜。
- **Core memory（核心记忆 / 在上下文里的记忆）**：记忆仓库根目录的 Markdown。除根文件 `MEMORY.md`（无 frontmatter，做总览和目录）外，每个根文件（如 `human.md`、`persona.md`）带 `name`/`description` frontmatter，按文件名编译进系统提示词，是「每轮都要带着的自己」。
- **Deferred memory（推迟加载的知识）**：子目录里必须自带 `MEMORY.md` 才算记忆目录；其余 Markdown 也有 frontmatter。系统提示词只列出未打开的目录路径，要用 `Memory` 工具一层层打开。
- **Skills**：`skills/` 不参与记忆目录，走 Skill 工具。
- **Shared memory**：独立 git 仓库（可挂在 Letta Cloud），可挂到多个 agent，检出在本 agent 记忆目录旁边。见 `src/skills/builtin/managing-shared-memory/SKILL.md`。
- 平台级 Letta API 文档还描述 Memory Blocks / Files / Archival Memory / External RAG 这套更早的 MemGPT 分层。Letta Code 本地默认路径已经是 MemFS 文件树（v2 以根 `MEMORY.md` 为标志，见 `src/agent/memory-format.ts`），不要和云 API 的 block 概念混成一套实现。

#### 怎么写入，什么时机

主要是**模型自己改文件并 git commit**，不是每轮后由系统静默抽取。

- 日常学习：agent 认为某件事「以后还用得上」就改核心或推迟记忆，再按 `maintaining-core-memory` 技能的格式提交：`git commit -m "memory(self|dream): …"`，正文写事由，`Sources:` 写对话/消息 ID。提交后才进入**以后的**系统提示词，「当前这场对话仍用开始时那份提示词」（该技能原文）。
- 用户可以明确教它。官方文档写了 `/remember always use pnpm in this repo`，由 agent 决定放哪并提交。本次在 `src/cli/commands/registry.ts` 里没有搜到同名 slash 命令条目（有 `/sleeptime`、`/compact`、`/compaction`）；产品行为以官方文档为准，实现入口可能是会话消息而非独立 registry 项，正式设计时建议再对一下当前 CLI。
- `/init`：`src/skills/builtin/initializing-memory/SKILL.md`，引导检查仓库、工作习惯，并可只读分析历史会话队列；workflow 子代理本身不写记忆。
- **Dreaming / sleeptime**：后台子代理回顾近期对话、整理记忆。触发由 reflection 设置控制，默认 `trigger: "compaction-event"`（压缩发生时），也可 `step-count`（默认每 25 步）或 `off`。见 `src/cli/helpers/memory-reminder.ts` 的 `DEFAULT_REFLECTION_SETTINGS`，以及 CLI `/sleeptime`。官方文档还写可选「Agent reviews before applying」：第二场后台对话审改定稿，多用 token，不问用户批准。
- 另有记忆 git 冲突修复子代理 `src/agent/subagents/builtin/memory.md`（只修冲突，提交不 push）。

#### 存在哪，格式，能否编辑

- 默认路径：`~/.letta/agents/<agentId>/memory`（`src/agent/memory-filesystem.ts`：`MEMORY_FS_ROOT=".letta"`，`agents/<id>/memory`）。也可用 `LETTA_MEMORY_DIR` / `MEMORY_DIR`，本地 backend 则落到本地存储目录。
- Git 跟踪（MemFS）。限制由 `.memfs.config.json` 与 pre-commit hook 执行：核心记忆合计默认最多 65,536 字符，单文件默认 20,000 字符，推迟记忆默认最深 2 层。用户可以直接打开 `$MEMORY_DIR` 或跑 `letta memory`（export / tokens 等，`src/cli/subcommands/memory.ts`）。
- 例子路径：`letta memory tokens --memory-dir ~/.letta/agents/agent-123/memory`。

#### 怎么读回上下文

- 根文件整份编进系统提示词；`<deferred-memory>` 只列未打开目录。
- `Memory` 工具（`src/tools/descriptions/Memory.md`、`src/tools/impl/memory.ts`）：按目录打开 `MEMORY.md` 及下一层文件/子目录，每层最多 10 条、最近改动优先。不要用它打开已经在提示词里的根文件，也不要用它打开 `skills/`。
- 子 agent 会收到父 agent 记忆目录的只读提示（`src/agent/parent-memory-note.ts`）：先看 `MEMORY.md` 和目录，不要随便改。

#### 有没有压缩，触发，压什么，保什么

有，本地实现在 `src/backend/local/compaction.ts`。

- 模式默认 `sliding_window`，窗口比例默认 0.3（`LOCAL_DEFAULT_COMPACTION_MODE`、`LOCAL_DEFAULT_SLIDING_WINDOW_PERCENTAGE`）。还有 `all`、以及让当前模型在自身上下文里写摘要的 `self_compact_*`。
- 自动触发：估算 token 超过「上下文窗口减去储备」。储备是 `min(16384, floor(window * 0.2))`，见 `src/backend/dev/provider-turn-executor.ts` 的 `contextCompactionThreshold` / `shouldCompactForContextPressure`。上下文溢出错误会走 `context_window_overflow` 恢复压缩。
- 手动：`/compact`（可指定 mode）、`/compaction` 配置模式。
- 摘要由模型按提示词写，不是纯规则裁剪。`all` 摘要限约 500 词，`sliding_window` 约 300 词；过长会截断并加 `... [summary truncated to fit]`。送给摘要模型的工具返回会截到 2,000 字符，图片变成 `[Image omitted]`（`compaction-transcript.ts`）。
- 压缩后，被挤出的旧消息从**当前窗口**消失，换成一条带「因记忆限制被隐藏、下面是摘要」的说明。完整经验仍在 recall memory，可用 recall 子代理按摘要里的 lookup hints 找回。
- 压不动（压完仍超限或条数/token 没减少）会报 `LocalIrreducibleContextError` 或 sliding-window 规划错误；溢出恢复路径在保不住预算时可能丢掉更旧消息，并留下警告，但会尽量保住最近一轮。

#### 压缩和记忆是否独立；压缩前是否先抽记忆

相互独立，但默认把 **dreaming 挂在压缩事件上**（`compaction-event`）：先压缩当前窗口，再在后台整理长期记忆。不是「压缩函数内部先写 MEMORY.md」。官方 sleeptime 也可设成按步数，不必绑压缩。

压缩后用户能否回看原文：当前模型窗口里没有被挤出的原文；recall memory / 历史会话仍在，供搜索，不是聊天 UI 里自动展开每一轮原文。具体 UI 是否展示完整 transcript，本轮未把桌面端逐屏点完，设计讨论时应以实际产品界面再对一次。

#### 多会话 / 多代理

记忆属于一个 `agent_id`，跨该 agent 的所有 `conversation_id` 共享。子 agent 默认可读父记忆、不随便写。共享记忆仓库可挂到多个 agent。Dream/reflection 是后台子代理，和主对话分开。

#### 失败与边界；用户能否看见、改、清掉

- 压缩失败或不可再压：抛错或走溢出恢复，不把空摘要当成成功。
- 记忆提交受 hook 限制；冲突由专门子代理修。
- 用户可直接编辑 MemFS、用 `/memory`、`/doctor` 审计放置和提示词体积。官方还有 Cloud 容量上限（Free 5 MiB / Pro 50 MiB 每个记忆仓库），这是托管侧，不是本地格式本身。

#### 对 PalBot 的观察（不是方案）

值得看的：核心/推迟分层、只把小目录放进每轮提示词、用工具按需打开、git 做出处和回滚、压缩与 dreaming 事件解耦又可衔接、明文强调「当前会话提示词不热更新以保护前缀」。不适合整套搬来的：MemFS、Cloud 共享仓、mods、完整 sleeptime 双代理、以及「agent 就是自己那堆 token」的产品哲学——这些比 PalBot 第一版可能需要的要重。

---

### 2.2 Hermes Agent（简单第一版对照）

**提交：** `origin/main` `04be1bc0`。主文档：`website/docs/user-guide/features/memory.md`、`website/docs/developer-guide/context-compression-and-caching.md`、`website/docs/developer-guide/micro-compaction.md`。

#### 长期记忆

有，刻意做得很小、很省事。

- `MEMORY.md`：环境事实、约定、学到的东西，默认 2,200 字符（约 800 token）。
- `USER.md`：用户画像、沟通偏好，默认 1,375 字符（约 500 token）。
- 存在 `~/.hermes/memories/`；若用 profile，则是 `~/.hermes/profiles/<profile>/memories/`。文档明确：**不要让两个 agent 进程写同一个 Hermes home**，否则会互相污染；要共用就走外部 memory provider。
- 另有可插拔的外部 provider（Hindsight、Mem0、Honcho 等，`memory-providers.md`），和内置两个文件可以互为替代。
- `session_search`：搜过去会话（含被压缩软归档的原文），用来补两个小文件装不下的东西。文档把它和记忆文件分成两件事：文件是跨会话随身带的精华，搜索是「旧会话已经不在当前窗口里之后」的补洞。

没有按人物/项目自动分仓库的内置树；项目约定是写进 `MEMORY.md` 的条目。

#### 怎么写入

- 模型调用 `memory` 工具：`add` / `patch` / `remove`，顶层 `target` 为 `"memory"` 或 `"user"`。没有 `read`，因为会话开始时已经整份注入。文档强调：**嘴里说「我记住了」不算数，必须真正调用工具**；小模型经常只口头答应。
- 写入时机是模型自己判断（偏好、更正、约定、环境事实、用户明确要求记住），不是系统每轮后抽取。
- 可选 `memory.write_approval`：非交互 CLI 的写入会暂存，需 `/memory pending`、`/memory approve`。
- 还有后台 review（可用更便宜的辅助模型），以及 `/journey` 学习旅程。文档花了很长篇幅解释 **会话边界**：记忆注入是会话开始时的冻结快照，写盘立刻生效，但**要到下一场会话才会出现在系统提示词里**（为了前缀缓存）。Telegram/Discord 那种「永远不 `/new` 的一条长会话」会让记忆环几乎转不起来，还会反复压缩越来越长的历史。

#### 怎么读回

会话开始时把两个文件渲染进系统提示词，带用量百分比和 `§` 分隔的条目。中途写入不更新当前提示词。满了不会自动压缩记忆文件：超限时工具报错，由模型在同一轮里合并或删除后再试。

#### 压缩

这是 Hermes 里非常厚的一块（`agent/context_compressor.py` 等，官方文档近 900 行）。

- **双系统**：Gateway 会话卫生在约 **85%** 窗口时先挡一把，避免直接打满 API；Agent `ContextCompressor` 默认在约 **50%** 触发（小窗口还有 75% 地板），可配 `threshold`、`threshold_tokens`、按模型覆盖。
- 还有闲时压缩（`idle_compact_after_seconds`，默认关）、手动 `/compress`、工具后触发、预写摘要（`prepare_ahead`）等。
- 算法大致：先廉价修剪旧工具结果（不调模型）→ 选边界并保住尾部 → 模型写结构化摘要（Goal / Constraints / Progress / Decisions / Files / Next Steps / Critical Context，格式接近 Pi）→ 拼回消息。`tail_mode: lean`（默认）只保留很小的原文尾巴（约窗口 2.5%，1 万下限、2.5 万上限），连续性主要靠摘要、机械抽出的标识符索引、以及用户原话摘录；旧工具结果变成一行 stub，带 `session_search` 恢复指针。
- **默认 in-place**：同一 session id 上改写消息列表，被挤出的轮次软归档（`active=0, compacted=1`），可用 `session_search` 找回，不删、不换会话号。
- 失败：失败冷却，避免坏摘要死循环；手动 `/compress` 可清冷却重试；`abort_on_summary_failure` 为真则中止且不丢原文。图片按 provider 实际用量估价（`~/.hermes/cache/image_token_costs.json`）。
- **Micro-compaction**（另文）：滚动压缩工具结果等，明确「用户的话永不被微压缩」。

代码库里有 `tests/agent/test_pre_compress_memory_context.py` 一类测试，说明压缩路径会碰到记忆上下文；**产品文档并没有把「压缩前先强制抽记忆」写成默认主路径**。学习环被设计在「会话结束 / `/new`」而不是压缩瞬间。

#### 多会话 / 多代理与失败

记忆按 profile/home 隔离。压缩与记忆独立，但长会话不切分会同时伤害两者。用户可直接编辑两个 Markdown，也可关 `memory_enabled` / `user_profile_enabled`。

#### 观察

对 PalBot 很有参考价值的「薄第一版」：两个有上限的文件、工具写入、冻结快照、超限报错而不是默默丢掉、软归档加搜索而不是删除。也不适合照搬的：压缩实现已经非常工程化（冷却、lean tail、Codex/Responses 原生压缩、gateway 卫生），以及「必须靠用户经常 `/new`」的产品假设——这和 PalBot 可能出现的长 Telegram 会话正好冲突，文档自己把这个张力写得很清楚。

---

### 2.3 OpenClaw（个人助手对照）

**提交：** `origin/main` `ef006253e`。主文档：`docs/concepts/memory.md`、`memory-architecture.md`、`memory-builtin.md`、`compaction.md`、`dreaming.md`、`docs/cli/memory.md`。

#### 长期记忆

有，明文 Markdown，文档第一句就是「模型只记得写到磁盘上的东西，没有暗藏状态」。默认工作区 `~/.openclaw/workspace`：

- `USER.md`（可选）：稳定偏好、沟通方式，会话开始单独一小笔预算加载。
- `MEMORY.md`：耐用的、非画像类事实和决定，会话开始加载。不是原始 transcript。
- `memory/YYYY-MM-DD.md`（可带 slug）：当日笔记、观察、会话摘要。今天和昨天的日更会在裸 `/new` 或 `/reset` 时自动加载；索引后供 `memory_search` / `memory_get`，不每轮整份注入。
- `DREAMS.md`（可选）：梦境日记，给人看。

另有可插拔记忆插件（内置 memory-core、LanceDB、wiki、Honcho、knowledge provider 等）。Control UI 还能从 Codex / Claude Code / Hermes **导入** Markdown 记忆，放到 `memory/imports/...`，只索引不合并进 bootstrap 的 `MEMORY.md`。

#### 怎么写入

- 模型按提示把该记的写进上述文件（用户说「记住我喜欢 TypeScript」即可）。
- 默认心跳提示**自己不做**记忆维护。
- **Dreaming** 默认开：把短期信号晋升到 `MEMORY.md`。分 Light / Deep / REM；只有 Deep 在过完两道门之后改长期记忆：先按回忆频次、多样性、新近、跨日重复等规则门槛筛选（`untrusted`/`system` 来源直接排除），再让模型改写 `MEMORY.md`。改写必须通过结构校验、不超过 bootstrap 预算、不能丢掉超过限定比例的旧条目，否则退回只追加或干脆本轮不改文件。晋升条目会带 `<!-- trigger: … -->` 和 `<!-- importance: N -->`。
- 调度走 cron；可 `/dream` 或 CLI。关掉 dreaming 不影响已有记忆文件。

#### 怎么存、怎么读

- 文件可直接编辑。`MEMORY.md` 超过 bootstrap 预算时，**磁盘文件保持完整**，注入上下文的副本被截断；医生命令和 `/context` 能看到原始 vs 注入体积。
- 有选中的 memory runtime 时，`MEMORY.md`/`USER.md` 只在 provenance 合格时自动注入；不合格的仍可通过工具显式读取。长会话里合格文件会按预算每轮刷新，以便吃到巩固结果，不必重启。
- 召回分两车道（`memory-architecture.md`）：车道 1 无模型调用——bootstrap 注入、带 30 天半衰期的混合检索、以及写时带的 trigger 短语匹配（≥0.65 分、每轮最多 3 条隐藏注入）；车道 2 才升级到子代理。
- 索引：把 `MEMORY.md`、已有 `USER.md`、`memory/*.md` 切块（默认 400 token、重叠 80）放进每 agent 库。SQLite 默认 `~/.openclaw/agents/<agentId>/agent/openclaw-agent.sqlite`，也可 PostgreSQL。文件变更 1.5 秒防抖再索引。来源分类（owner/agent/untrusted/system）存在数据库，不让 Markdown 正文改写自己的信任级别。

#### 压缩

`docs/concepts/compaction.md`：

- 旧轮次收成一条摘要，写进 session transcript，近期消息原样保留。工具调用和对应 `toolResult` 成对切开。
- **全文仍在磁盘。压缩只改模型下一轮看见的内容。**
- 自动压缩默认开：窗口接近上限，或模型报上下文溢出时先压再重试。内置维护点是「85% 窗口」和「窗口减去压缩储备」里较小的那个。文档举例：100 万窗口在 85 万开始；50 万窗口、2 万储备时在 42.5 万，而不是 48 万。
- 手动 `/compact`，可带焦点说明。
- 内置摘要是**一次**模型请求（拆分 turn、质量复核另计）。送给摘要模型的输入有字符上限（16 万字符，约 4 万 token），按「最新原文 / 用户旧消息 / 最旧 / 均匀抽样」填，并标明省略了多少，禁止臆造。工具结果在摘要输入里会投影到 2,000 或 500 字符，原文仍在 transcript。
- 也支持提供商侧压缩（Anthropic threshold、OpenAI/xAI compact endpoint、Codex V2）和可插拔 compaction provider。原生 ChatGPT 登录路径上，手动 `/compact`（尤其带焦点）和确认溢出仍走客户端摘要。

#### 压缩和记忆：这里有「压缩前先抽记忆」

二者仍是不同机制，但 OpenClaw 把衔接写进了压缩流程：

> Before compaction, OpenClaw can run a **silent memory flush** turn to save durable context.（`compaction.md`「Memory flush」）

- 由 Memory Core 追加到工作区记忆文件，或其他已选插件用自己的工具持久化；可先用只读查找工具核对是否已有。
- 若策略拿掉了全部持久化工具，就跳过 flush，继续压缩。
- **Flush 失败（含重试用尽）不会重置会话，也不会丢掉对话历史。** 该压仍压；需要压却压失败时报告失败并保持对话完整，不自动重开。
- Flush 这一轮会关掉提供商服务端压缩，让抽取看到**未摘要的历史**。

这和 PalBot「两件事独立，压缩前可能先抽取」的锚点最直接对应，值得讨论时单独拿出来看：它是可选维护，失败不挡压缩。

#### 多会话 / 多用户

工作区按 agent；有多用户、provenance、隔离和 `memory forget` / promote 等 CLI（`docs/cli/memory.md`）。Cloud worker 在压缩期间不能把会话所有权转到另一个 session 身份。内置 SQLite 压缩器保持当前 session 身份，不另建 runtime transcript。

#### 观察

作为个人助手，它把「人能打开的 Markdown + 可截断的注入 + 检索 + 默认开着的 dreaming + 压缩前可选 flush」走得很完整，也更重（索引、信任分级、多插件、cron）。第一版若只想抄「成熟但不膨胀」，文件布局和 flush 失败策略比整套评分/门控更容易借鉴。不要把插件生态当成 v1 必选项。

---

### 2.4 Pi

**提交：** `origin/main` `8d94085`。压缩文档：`packages/coding-agent/docs/compaction.md`，实现 `packages/coding-agent/src/core/compaction/`。

在 `packages/coding-agent` 下检索 `MEMORY.md`、`USER.md`、long-term memory、memory tool，**没有**独立的长期记忆产品。Pi 是会话/编码代理的压缩样本，不是跨会话记忆样本。`packages/durable/src/storage/memory.ts`、`packages/telemetry/src/memory.ts` 是进程内存储或遥测，不是用户记忆。

压缩很完整，且和 PalBot 现有会话模型接近：

- 两种摘要：① **Compaction**：`contextTokens > contextWindow - reserveTokens`（默认储备 16,384，可在 `~/.pi/agent/settings.json` 或项目 `.pi/settings.json` 配），或 `/compact [instructions]`。也在工具结果追加后、新用户提示前检查，并可用溢出/`length` 再压一次重试。② **Branch summarization**：`/tree` 换分支时保留上下文。
- 切点：从后往前累加，保留约 `keepRecentTokens`（默认 2 万）的近期投影，再总结更早的部分。有切点规则、用户消息跨度拆分、结构化摘要格式（Goal / Constraints / Progress / Decisions / Next Steps / Critical Context）。
- 摘要是模型写的。扩展钩子：`session_before_compact`、`session_compact_failed`、`session_before_tree`，可换自定义总结器。
- 总结请求会关掉 prompt-cache 写入。失败钩子让扩展能看见失败。

对 PalBot 的观察：压缩触发（窗口减储备）、保留近期 token、结构化摘要、手动带焦点、失败钩子，都很具体。不要从 Pi 寻找长期记忆设计。

---

### 2.5 Codex

**提交：** `origin/main` `8727186a`。记忆：`codex-rs/memories/README.md` 及 `memories/write`、`memories/read`、`ext/memories`。压缩：`codex-rs/core/src/compact.rs`、`tasks/compact.rs`、`state/auto_compact_window.rs`、`prompts/templates/compact/prompt.md`。

#### 长期记忆

有，而且是**启动后在后台跑的两阶段流水线**，不是主对话里当场调用的「memory 工具」为主（另有 `ext/memories` 提供本地 list/read/search/ad-hoc note 工具）。

触发（README「When it runs」）：根会话启动，且会话非 ephemeral、功能开启、**不是子代理会话**、state DB 可用。异步执行 Phase 1 再 Phase 2。

- **Phase 1（按 thread 从 rollout 抽取）**：从 state DB 认领「来源合格、在年龄窗口内、已经闲置够久、没被别人占用、受启动限额约束」的 rollout；并行调模型，产出结构化 `raw_memory`、紧凑 `rollout_summary`、可选 slug；脱敏后写回 DB。失败带重试退避。
- **Phase 2（全局巩固）**：全局锁；按使用次数/`last_usage` 选出一批 stage-1；同步磁盘：`raw_memories.md`、`rollout_summaries/`；记忆根是 git 仓库，初始化在 `~/.codex/memories/.git`；若工作区有变更，再拉一个**无审批、无网络、只许本地写、禁止再委派**的巩固子代理，根据 `phase2_workspace_diff.md` 更新更高层产物（文档写到 `MEMORY.md`、`memory_summary.md`、`skills/` 留给该代理维护）。无变更则直接成功退出。
- 配置侧有 `memories.generate_memories`，会把线程 `memory_mode` 设为 Enabled/Disabled（`codex-rs/core/src/config/mod.rs`）。外部上下文来源可能把 mode 标成 `polluted`。
- 历史表：`codex-rs/state/memory_migrations/0001_memories.sql` 等，另有 `0035_drop_memory_tables.sql`，说明存储形态演进过，阅读时不要把已删除的表结构当成现行设计。
- 用户/工具可读路径：OpenClaw 的导入说明写 Codex 记忆在 `~/.codex/memories`（或 `CODEX_HOME/memories`）的 `MEMORY.md` 与 `memory_summary.md`。

#### 压缩

独立于上述流水线。`compact.rs` 实现 inline auto-compact：用模型写摘要（模板 `prompts/templates/compact/prompt.md`），用摘要前缀识别历史中的摘要消息，保留近期，从头部修剪以尽量保住前缀缓存。有 post-turn 阶段、pending input 插入、自动压缩窗口编号。也有远程/V2、保留工具输出、token 预算、以及 pre-compact / post-compact hooks（`codex-rs/hooks/src/events/compact.rs`）。阈值细节分散在 session 与 token budget 模块，本轮没有把每一个默认百分数都钉死；公开行为是自动在窗口压力下压缩，并可手动触发。子代理与根会话的记忆生成是分开的（子会话不跑记忆流水线）。

#### 观察

这是「会话结束后的闲置 transcript → 后台抽取 → 再巩固成文件」的完整样本，和 Anthropic/Letta 说的 sleep-time 很像，但绑定在 Codex 的 rollout/state DB 上，工程很重。压缩与记忆分离：压缩服务当前 thread 窗口，记忆服务跨 thread 的长期文件。不适合把 Phase 1/2 锁、lease、watermark 整套当作 PalBot v1。可观察的是：子代理不写总记忆、巩固时关掉网络和再委派、用 git 做基线与 diff。

---

### 2.6 OpenCode

**提交：** `origin/dev` `314842df`。压缩文档：`services/site/src/docs/content/compaction.mdx`；实现 `packages/core/src/session/compaction.ts`、`compaction-background.ts`、`compaction-subagents.ts`。记忆：`packages/core/src/plugin/home-memory.ts`。`packages/core/src/environment/memory.ts` 是内存文件系统驱动，不是用户长期记忆。

#### 长期记忆

有一个**默认受 flag 控制**的 Home Memory 插件（`opencode.home-memory`，`Flag.enabled("home_memory")`）。只在当前工作目录就是用户家目录时启用。

- 目录在全局 data 下：`…/memory/<project.id>/`，子目录 `memory/`、`docs/`、`scripts/`；可选项目 overlay 技能目录。
- **不会自动注入正文。** 提示词只告诉模型：这是跨会话工作区，「没有任何内容会自动加载，所以问用户之前、重复劳动之前先来这里看」。
- 写入：模型自己读写这些文件；另有**至多每天一次**的维护：当家目录会话在使用中，插件每小时 tick，若距上次超过一天，就把这段时间的对话（用户和助手文本，长消息截断，总量上限 20 万字符）塞给一场归档会话 “Memory maintenance”，让模型整理、去重、更新技能。维护失败只打日志。
- 这和「每轮注入 MEMORY.md」不是同一条路，更接近「磁盘上有一个工作区 + 偶尔做梦」。

#### 压缩

- 自动默认开。接近上限时把**当前整段对话**送给摘要（为了复用 prompt cache），并在摘要旁保留最近约 **15,000 token**（`compaction.keep.tokens`）。`buffer` 默认 `"15%"` 且至少 16k，表示要留出的空档；`"20%"` 就是窗口 80% 时开压。
- 文档写明：**压缩是有损的**。后续压缩是在已有摘要上更新「自上次检查点以来」的对话。
- 手动：API `POST /api/session/…/compact`，在下一个安全点、等待中的 prompt 之前执行。
- 默认可 `background: true`：提前在后台写摘要，到阈值再换上；重启会丢掉还没应用的预写摘要。若自预写后对话又增长超过阈值约 40%，或对话开头变了，就回退为当场再总结。
- 可换摘要模型（`agents.compaction.model`），失败回退到会话模型。
- 提供商可走 `native` 压缩（如 OpenAI Responses 的加密检查点），只和同一提供商/模型可续；换模型则从原始对话继续。`packages/ai/src/protocols/utils/responses-compaction.ts` 处理这类协议。

子代理压缩见 `compaction-subagents.ts`（有独立处理，本轮未逐行展开；讨论多代理时建议再读）。

#### 观察

压缩策略（留白 buffer、保留最近 N token、后台预写、声明有损、原生检查点不可移植）写得很清楚。Home memory 是「不注入、靠模型去读、每天整理」的另一种极端，和 Claude Code / Hermes 的「小索引进提示词」相反。flag 默认是否对所有用户开启，要以当时运行配置为准，不要假设 OpenCode 开箱即有跨项目记忆。

---

### 2.7 nanobot

**提交：** `origin/main` `c360a10`。文档：`docs/memory.md`、`docs/guides/ai-agent-memory.md`；实现 `nanobot/agent/memory.py`、`nanobot/agent/autocompact.py`。

文档用一张图把两件事接起来，但仍分成两层：

```
Active Chat --/compact 或自动摘要--> history.jsonl --/dream 或定时--> 长期记忆
Active Chat --用户说「记住…」--> 长期记忆
```

- **会话摘要**：`memory/history.jsonl`，聊天变长、空闲、或 `/compact` 时写入。文档写：**完整聊天记录仍然可见**，压缩改的是模型上下文。
- **常驻记忆**（每场对话加载）：工作区 `~/.nanobot/workspace/` 下的 `SOUL.md`（人设）、`USER.md`（偏好）、`memory/MEMORY.md`（核心事实和 wiki 链接）。
- **Wiki**：`memory/wiki/`，按需读。
- Dream：默认在 gateway 运行时按间隔（默认 2 小时，可 cron）审查新摘要，编辑常驻文件和 wiki；全部 git 版本管理。`/dream`、`/dream-log`、`/dream-restore <sha>` 可看和回滚（回滚是记忆文件和 wiki 一起，不是单页）。可用 `prompts/dream.md` 自定义巩固说明。
- 换项目工作区**不换**记忆；要隔离就开多个实例。受限项目聊天可能只读 wiki、不能写记忆文件。
- 空闲压缩：`AutoCompact` 在 `session_ttl_minutes > 0` 时把过期且仍有未归档消息的会话拿去 `consolidator.compact_idle_session`；dream 会话和 `subagent:` 会话不参与。

观察：产品叙事非常接近「先压成摘要，再定期做梦晋升」——和 OpenClaw「压缩前 flush」顺序相反，和 Letta「压缩事件触发 dreaming」相近。用户可见性、git 回滚、项目与记忆解耦，都写得很日常。Dream 默认每 2 小时，计算成本是讨论点。

---

### 2.8 OpenMausBot

**提交：** `origin/main` `77d4299`。文档：`docs/memory.md`、`docs/verification/context-compaction.md`。

记忆是「给每个 bot 的一文件夹 Markdown」，默认开，可在设置里关：

- `~/.openmausbot/workspaces/<botId>/MEMORY.md` 每场对话加载；`memory/<topic>.md` 按需；`memory/archive.md` 归档；`memory/log/YYYY-MM-DD.md` 当日工作日志。
- 多客户场景下，非主会话可以有 `memory/threads/<conversation id>.md`，只在该会话加载（前 100 行或 12 KB），**压缩后会再注入**所以能熬过一次压缩。Upkeep/dream **不会**把这些「一事一记」升进全局 `MEMORY.md`。
- 加载有预算；超了会整理/归档。凭证类内容落盘前打成 `«redacted N chars»`，原子写，权限 0600。
- 写入：模型用记忆工具或文件工具；用户可在 Memory 面板编辑，带冲突保护和变更日记、一键撤销。
- **Memory upkeep**（默认可关）：把该归档的归档、把工作日志归到主题、把关于本人的稳定事实写到全局「About me」（每条标明由哪个 bot 学到，可移除且不再添加）。夜间 tidy（默认凌晨 3 点后）：过期归档、完全重复去重、模型找互相矛盾的条目并划掉而不是删除。健康/饮食等核心行不会被自动搬走。
- 召回：按词重叠把最多 4 条笔记 + 4 段其他会话摘录（共约 6,000 字符）放在用户消息前，不放进系统提示词（以免破坏缓存）。对话里用「Recalled」芯片展示，不暗藏。失败则本轮不用召回，继续聊。
- 有团队记忆完整性检查；dream 保存事实要引用用户原话。

压缩：

- 引擎若自己会压（Claude Code、Codex `nativeCompaction`），OpenMausBot 让它们压，并在 UI 显示引擎的压缩记录。「立即压缩」优先走引擎自己的 `/compact` 或 `thread/compact/start`。
- 其他引擎，或引擎该压却还没压到接近窗口时，用自己的「fold」：全文、分支、附件保留；新会话拿到有界摘要加近期对话。可见、可展开的说明。没有模型摘要时会明白写「只有摘录」。
- **Warm summary**：在上一轮结束后的空闲里预写摘要，避免下一轮用户干等（他们用 Claude Code 在约 16.2 万 token 会话上测到 35–58 秒的开机压缩）。

观察：和 open-duet 同源气味很重（见下）。对人友好的编辑、日记撤销、红action、按会话隔离的事项笔记、压缩后重注入事项笔记、召回可见，都是个人助手场景的具体做法。不要忽略「主会话 vs 一事一会话」这层产品划分。

---

### 2.9 open-duet

**提交：** `origin/main` `fd8fc07`。文档：`docs/MEMORY.md`。实现：`backend/app/services/agent_memory.py`、`memory_capture.py`、`context_compaction.py`、`memory_recall.py` 等。

和 OpenMausBot 几乎是同一套故事，路径不同：

- `<LOCAL_WORKSPACE_ROOT>/agents/<id>/MEMORY.md`（注入前 200 行 / 24 KB）+ `memory/<topic>.md` + `archive.md` + 每日 log。
- 日记和提案在数据目录 `~/.suparagent`（默认）的 `memory-state/`，**故意不放在 agent 工作区**，避免有文件工具的 agent 改自己的审计记录。
- 应用代写时会把 `MEMORY.md` 控制在预算内：超了就把最旧的带日期条目搬到 archive（先搬划掉的、过期的），手写无日期行和健康安全行不搬。
- **提案**：会话安静 2 分钟后，用规则（不是模型）从用户原话里找「记住/从现在起/我喜欢…」，等人接受才写入。
- **Noticed facts（upkeep）**：安静 2 分钟或满 6 轮后，一次快速模型调用阅读这些轮次和现有笔记，直接写入（带 `(noticed)`），可撤销。失败的/停下的/例行任务/过短来回不读。
- 每轮系统提示可带「其他会话近 48 小时最近一句」的简报（最多 10 行、1,400 字符）。
- 无 agent 的对话：无笔记、无召回、无提案，**压缩仍然适用**。

压缩：Claude/Codex 用它们自己的。对「整段回放历史」的引擎（OpenAI 兼容、不能重载会话的 ACP）：到达 `compact_at_tokens`（默认 24,000）或窗口 80% 时，保留最后 4 个来回（必要时减少），更早部分折叠。默认先试模型摘要（20 秒超时，失败则用摘录），全文对用户仍可见。Stop 会取消整轮，不留下半成品折页。

观察：若讨论「自动抽取要不要先给人确认」，open-duet 把「原话提案需确认」和「模型 noticed 直接写但可撤销」分成两条，是很具体的产品选择，不是技术必然。

---

### 2.10 Comma

**提交：** `origin/main` `b59a2223`（工作区未快进，且有 `.vscode/settings.json` 本地修改）。

长期记忆：**有**，走路由角色工具，文件在 agent workspace 的 `/memory/**`：

- `memory.get` / `memory.search` / `memory.write`，路径规则包括 `/memory/semantic/agent.md`、`user.md`、`people.md`、`glossary.md`、`environments/`，以及 Salix 自有的 `/memory/scoped/<name>.md`（按受众隔离，避免把私聊写进群记忆）。
- 当天 episode 只能追加（`today_episode_path`）。实现见 `systems/apps/salix_agent/lib/salix_agent/tools/memory.ex`。另有仅 Router 使用的 `memory.ask_worker`，去历史任务对话里咨询 Worker，不改记忆文件契约。
- `session_memory.ex` 是 **cgroup/BEAM 内存占用采样**，不是用户记忆，检索文件名时不要误判。

压缩：`systems/apps/salix_agent/lib/salix_agent/compaction.ex`，以及 verified kernel 里的 `CompactionHost.lean` / `Query/Compaction.lean`。这是会话工作压缩的形式化/运行时路径，和「个人笔记 MEMORY.md」不是同一层。本轮没有把 Lean 证明细节写成产品说明；若 PalBot 要对照「如何安全切会话」，再单读这些文件。

观察：语义文件预置分类 + 按受众 scoped 路径，是多用户/群聊助手才会痛的点。工具写入、当日日志只追加，和 OpenClaw 日更笔记类似。不要把 cgroup 的 session_memory 写进记忆方案。

---

### 2.11 DeepSeek Harness（dsh）

**提交：** 工作区已快进到 `4b399c39a6`。

**没有内置长期记忆产品。** `docs/user/guide/mcp-memory.md` 讲的是接入第三方 MCP 记忆服务：提示词只加一句「用户让你记住就调写入工具，可能相关就搜索」；验收是 A 会话写入、B 新会话召回。存储、身份、嵌入、许可都是提供商的事。文件名像 `session-reading-memory` 的 Agent Note 其实是「会话已读/未读状态」，与长期记忆无关。

压缩是一等能力缝，但**不是 agent 循环的脊柱**（`docs/subsystems/compaction.md`）：`dsh-compaction` 定义服务，`dsh-compaction-basic` 做后端，`dsh-command-compact` 是人的 `/compact`。事件 `compaction/start|summary|end` 只记日志；真正进入模型表面的是一条带 `surfaceOp: replace` 的 `user/message`。锁覆盖整次操作，崩溃会留下无配对的 start，而不会谎称结束。摘要由后端（如 basic 的 summarizer）生成；也有工具输出修剪、图片卸载等配套包。会话里被替换的范围可从日志重建。`2026-11-09-deferred-system-compaction` 记录了延后系统压缩等演进。

观察：若只关心「压缩如何作为可选能力挂在会话上、如何记录、如何失败可见」，dsh 的能力缝文档很清楚。不要指望它提供 PalBot 要的「记得用户和各个项目」。

---

### 2.12 dsh-superagent-prototype

**提交：** `8c32a9d`，已是最新。命中文件只有 `src/core/memory.ts`（约 50 行）：进程内 Map，存 trigger / thread / ticket / decision，供原型运转。**不是**跨会话用户记忆，也**没有**上下文压缩实现。可记一句「无」并跳过。

---

### 2.13 sandbox-runtime

**提交：** 远程 `0bbebed`。在 `origin/main` 上搜 long-term memory、context compact、compaction，无产品级命中。这是 Anthropic 的沙箱运行时，与本课题无关。

---

### 2.14 EverOS（盒子克隆，非 oss-ref）

**提交：** `d2b7478`（v1.8.0，2026-11-25 19:58 +0800）。文档：`docs/how-memory-works.md`、`docs/multimodal.md`、`docs/reflection.md`、[How Memory Works](https://docs.evermind.ai/open-source/how-memory-works)。按约定只对 EverOS 本身，不把整个 Raven 当对标。

EverOS 是**本地优先的记忆运行时**，不是带聊天压缩的完整助手。源码里出现的 compaction 基本是 LanceDB 物理合并，不是对话窗口摘要。

记忆怎么来：

1. `POST /add` 把消息累进 SQLite 的 per-(session, app, project) 缓冲区。
2. 边界检测触发，或 `POST /flush` 在聊天/任务结束时强制切开，一次抽取 LLM 调用得到 MemCell。
3. **UserMemoryPipeline 同步**写出 episode Markdown，返回时文件已在磁盘上。
4. **AgentMemoryPipeline** 和 Offline Memory Engine（OME）异步派生：atomic_fact、foresight、`user.md` 画像、agent_case、agent_skill；可选 cron `reflect_episodes` 把相关 episode 合成一篇叙事（默认关）。
5. cascade 守护进程看 Markdown 变更，重建 LanceDB（向量 + BM25）。删掉整个 `.index/` 不会丢记忆，可从 `.md` 重建。人可以直接用编辑器改 Markdown，保存后只重嵌那一条。

默认根 `~/.everos/`，再按 `<app_id>/<project_id>/users|agents|knowledge` 分区，避免空间交叉。六种 kind 与三种落盘策略（按日追加、单文件改写、技能目录）见官方表。

多模态（`docs/multimodal.md`）：图片、PDF、音频、办公文档、HTML、邮件在 ingest 时经多模态 LLM **转成文本**，之后与纯文本走同一条抽取→Markdown→索引。检索的是解析后的文本，不是把原视频当作 v1 记忆对象。这和「v1 先覆盖文本和图片」可以对照：EverOS 选择「摄入时转写」，而不是把图片二进制长期放进每轮提示词。

观察：自动抽取 + Markdown 为唯一真相 + 派生索引可重建 + 按 app/project 分区，是「记忆运行时」而不是「助手产品」。PalBot 若只想内嵌一种记忆库，它比整只 Raven 更对口；但它几乎不回答「窗口满了怎么继续这场聊天」。flush 在任务结束时强制抽取，和「压缩前先抽取」是相似时机、不同场景（结束会话 vs 压缩窗口）。

---

## 3. 网络补充（仓库之后）

下列均为公开页面，本轮用抓取核对过可打开（非 404）。作者观点与观察分开写。

### 3.1 Anthropic，Lance Martin，《The components of agent memory》（2026-11-06）

链接：<https://www.anthropic.com/research/components-of-agent-memory>

**作者观点（摘要）：**

- 「Agent memory」是跨会话、可再读的经验知识。明确排除：改权重、单次对话里的 in-context learning、以及 compaction（用摘要替换旧轮以便在新窗口里继续）。
- 记忆往往是对未来的预测：写下一条规则，等于打赌以后还用得上。该记环境不会自动告诉你的东西（已验证规则、坑），不是每一步原始状态。
- 克制比堆全重要。宝可梦评估：Sonnet 3.7 写了 413 个文件、225 个文件夹，只拿到 1 枚徽章；更克制的模型约 9 个文件加一份 `global.md`，拿到 4 枚。
- 在线可以打标签或写笔记，但当下很难知道什么真正 salient。Dreaming（引用 Letta 与 Berkeley 的 sleep-time compute）用空闲回放来纠错、做笔记、建新的记忆表示、或决定下次预加载什么。
- 注入每轮顶层的必须小；错误笔记若被注入会污染之后所有会话。文章与 Claude Code 实践一致的方向是：小目录进上下文，其余按需读。
- 开放问题：当场写 vs 放到 dreaming；如何更新过时记忆并控制 dreaming 节奏（可按访问频率）；transcript 搜索也可以当记忆底座，但和维护型 wiki 一样都会累积错误，需要计算去维护。

**观察：** 与 PalBot 已有备忘一致，且把 compaction 排除在 memory 定义之外。它不提供一套可抄的 API，提供的是评价标准（预测是否兑现、是否克制、顶层是否足够小）。「当场写会分心，做梦又不能立刻用上」是讨论写入时机时最值得原样拿出来的张力。

### 3.2 Letta / MemGPT / Sleep-time compute

- 博客 [Sleep-time Compute](https://www.letta.com/blog/sleep-time-compute/)（2025-04-21）与论文 [arXiv:2504.13171](https://arxiv.org/abs/2504.13171)：在用户空闲时把 raw context 整理成 learned context，主代理不必在对话里兼做记忆管理。Letta 实现是主代理 + sleep-time 代理；核心记忆编辑工具只挂在后者。作者认为这能避免原版 MemGPT 把对话和记忆工具绑在同一个循环里导致的变慢和不可靠。主代理可用更快模型，sleep-time 可用更强、更慢的模型。
- [Context hierarchy](https://docs.letta.com/v1-sdk/memory/context-hierarchy/)：Blocks（建议 <50k 字符、每 agent <20 块，在上下文里）、Files（部分在上下文，可 open/close/search）、Archival（不在上下文，工具检索）、External RAG。重要且必须每次记住的用 block；不太重要的用 archival。
- [Memory & dreaming](https://docs.letta.com/configuration/memory)：与上面 Letta Code 源码一致的产品说明（`/init`、`/remember`、MemFS、dreaming 可在步数或压缩时跑）。

**观察：** 云 API 的 block/archival 和 Letta Code 的 MemFS 是同一家族的不同表面。讨论 PalBot 时要说清指的是哪一层，避免「我们上 Letta」四个字混掉文件树和向量归档。

### 3.3 Claude Code（公开文档）

- 记忆：<https://code.claude.com/docs/en/memory>
- 上下文窗口与压缩后还剩什么：<https://code.claude.com/docs/en/context-window>

**作者/文档观点：**

- 两种跨会话机制：你写的 `CLAUDE.md` / `AGENTS.md`（指令），以及 Claude 自己写的 **auto memory**（学习与更正）。二者都只是上下文，不是强制配置。
- Auto memory 默认在本地会话开启。四种类型（frontmatter `type`）：`user`、`feedback`、`project`、`reference`。能从代码或已有 CLAUDE.md 推导的不写。不是每场都写，只写对未来会话有用的。
- 存储：`~/.claude/projects/<project>/memory/`，同仓库的 worktree 共享。`MEMORY.md` 是目录，另加主题文件。会话开始注入 `MEMORY.md` 的前 **200 行或 25 KB**。可用 `/memory` 开关和编辑；也可设 `autoMemoryDirectory`。
- 子代理可以有自己的 auto memory。
- 压缩：窗口将近满时自动摘要，也有 `/compact`（可带 focus）、idle compaction、`/rewind` 段落摘要、`/autocompact` 调阈值。压缩后从磁盘**重新注入**项目根 CLAUDE.md、auto memory、技能描述等；最多重读 5 个最近改过的文件（超 5,000 token 的只留路径）；技能正文有每技能 5,000、合计 25,000 token 上限。Hooks 早先注入的内容会跟对话一起被摘要掉。完整「会话还在」，但只有对话里说过、没落盘的细节可能丢。

**观察：** 「小目录 + 主题文件 + 压缩后从磁盘再注入」是目前写得最清楚的公开编码助手方案之一。它把「用户写的规则」和「模型学到的笔记」分成两个表面，避免全塞进同一份会无限变长的文件。

### 3.4 ChatGPT Memory 与 Dreaming（公开）

- 帮助中心：[Memory in ChatGPT](https://help.openai.com/en/articles/8590148-memory-in-chatgpt)
- 产品文：[Dreaming: Better memory for a more helpful ChatGPT](https://openai.com/index/chatgpt-memory-dreaming/)（2026-06-04）

**作者观点：** 记忆用来带上偏好、项目和约束，避免每次从头讲。演进大致是：2024-04 上线需强提示的 saved memories；2025-04 增加 reference chat history，并引入第一代 dreaming 在后台对照聊天记录整理；2026-06 宣称以 dreaming 为基础做了更可扩展的合成，并配「记忆摘要页」供人浏览和改。Dreaming 被用来解决过期（例如「我七月在新加坡」在旅行结束后应变成过去式）。Saved memories 与聊天记录引用是不同开关；关引用聊天不会删掉已保存记忆。删除原聊天不会自动删除已保存记忆。官方写明记忆不保留每一处细节，也不适合当精确模板仓库。内部实现未公开。

**观察：** 只引用公开叙述。可讨论的是「列表型 saved memory 会过期」和「后台对照历史做摘要给人看」这两点，不要臆测 ChatGPT 的索引或提示词。

### 3.5 Cursor（仅公开资料，不猜 IDE 内部）

公开文档可以确认的是**对话压缩/摘要**，不是一套仍在卖的「IDE Memories 长期记忆」：

- [Prompting agents](https://cursor.com/docs/agent/prompting)：窗口将近满时，把更早部分压成摘要；上下文环可按类别（系统提示、工具、规则、技能、MCP、子代理、已摘要对话、当前对话）查看。
- [Changelog 1.6](https://cursor.com/changelog/1-6)（2025-09-12）：自动摘要，并加 `/summarize` 手动触发。
- CLI：`/summarize`（`/compress`、`/compact` 为别名）；changelog 多次提到摘要失败应保留原对话、保住用户最近一条原文、后台摘要不要丢了又重做。
- [Hooks](https://cursor.com/docs/hooks) 的 `preCompact`：可观察自动或手动压缩（含用量百分比等），不能阻止或改写压缩行为。

关于已移除的 IDE Memories：Cursor 论坛和现行 Rules 文档表明该功能已拿掉，文档改指向 Rules；这是产品变更，不是本轮要复述的实现。Cloud Automations 另有 Memories 工具（默认 `MEMORIES.md`）的公开说明，范围是自动化运行之间的笔记，不要和 IDE 聊天记忆混为一谈。

**观察：** 从公开材料能借鉴的是压缩失败保原文、保住最新用户请求、以及压缩是可观察事件。不要根据第三方博客去描述 Cursor 内部如何存记忆。

### 3.6 其他 2025–2026 公开设计

- Sleep-time compute 论文（上已列）被 Anthropic、OpenClaw dreaming 文档直接引用。
- OpenClaw / EverOS 文档引用的 Generative Agents（[arXiv:2304.03442](https://arxiv.org/abs/2304.03442)）是「写时打分 + 回忆时衰减」的经典来源；这是研究背景，不是必须实现的产品规格。
- 本轮未把未核对的闭门设计或泄露当作证据。

---

## 4. 跨产品对比

比较时把记忆和压缩分开。没有的产品在该栏写「无」或「仅第三方」。

### 4.1 长期记忆

| 对象 | 有无 | 主要形态 | 谁写、何时写 | 怎么进下一场对话 | 人能否看见/改/清 |
|---|---|---|---|---|---|
| Letta Code | 有 | MemFS：核心文件进提示词，推迟目录按需打开；git | 模型改文件并提交；`/init`、文档中的 `/remember`；dreaming 默认在压缩时或按步数 | 根文件进系统提示词；Memory 工具逐层打开；当前会话提示词不热更新 | 可直接编辑仓库；CLI；hook 限制体积 |
| Hermes | 有 | 两个有上限的文件 + 可选外部 provider + session_search | 模型调 `memory` 工具；可选审批；会话开始冻结快照 | 整份注入系统提示词（受字符上限） | 可编辑 Markdown；可关工具 |
| OpenClaw | 有 | `USER.md`/`MEMORY.md`/日更笔记 + 索引检索 + 默认 dreaming | 模型写文件；dreaming 晋升；压缩前可选 silent flush | 合格文件 bootstrap（可截断）；检索与 trigger 注入 | 可编辑；CLI forget/promote；医生命令看截断 |
| Claude Code（公开） | 有 | 你写的 CLAUDE.md + 模型写的 auto memory 目录 | 模型在工作中自行判断；不是每场都写 | `MEMORY.md` 前 200 行/25KB；主题文件按需 | `/memory` 编辑；文件在用户磁盘 |
| Codex | 有 | `~/.codex/memories` 下巩固文件 + DB 中的 stage-1；git | 根会话启动后后台 Phase1/2，只处理已闲置的 rollout；子代理不跑 | 读路径注入/引用（read crate）；不是简单整文件无上限灌入 | 磁盘文件 + 巩固代理改写 |
| OpenCode | 有条件 | 家目录项目下的 memory/docs/scripts 工作区 | 模型读写；约每天一次维护会话 | **不自动注入**，靠模型去读 | 就是普通文件 |
| nanobot | 有 | SOUL/USER/MEMORY + wiki；摘要在 history.jsonl | 用户让记住就写；`/compact` 先出摘要，Dream 定时或手动晋升 | 常驻文件每场加载；wiki 按需 | 可编辑；git 回滚 Dream |
| OpenMausBot / open-duet | 有 | `MEMORY.md` + 主题文件 + 归档 + 日 log；可有每会话笔记 | 工具/文件写入；安静后提案或 noticed；夜间 tidy；dream（Maus） | 有预算的注入 + 可见的词重叠召回 | 面板编辑、日记撤销、红action |
| Comma | 有 | `/memory/semantic/*` 与 scoped 文件 | 路由工具 get/search/write；当日 episode 只追加 | 工具读取，非本轮未逐项核对是否还有预载 | 工作区文件 |
| EverOS | 有（运行时） | Markdown 为真相，SQLite/LanceDB 可重建 | `/add` 累积，边界或 `/flush` 抽取；OME 异步派生 | `/search`、`/get`，不是聊天产品的系统提示词 | 直接改 md 即真相 |
| Pi / DSH 内置 / dsh-superagent / sandbox-runtime | 无（DSH 可接 MCP） | — | — | — | — |
| ChatGPT（公开） | 有 | saved memories + 历史引用 + dreaming 摘要页 | 对话中保存与后台合成 | 未公开注入细节；用户可在设置管理 | 设置与摘要页 |
| Cursor IDE（公开） | 无仍在售的 Memories；有规则/摘要 | 规则与 `AGENTS.md`；自动化另有笔记工具 | — | 规则进提示 | 规则文件 |

写入时机大约是三条光谱，产品常混用而不是只选一条：

1. **模型在对话里用工具写**（Hermes、Letta 日常、OpenClaw 日常、Comma）。
2. **系统在安静/结束/压缩前自动抽取**（open-duet noticed、EverOS flush、OpenClaw memory flush、OpenMausBot upkeep）。
3. **空闲或启动时做梦巩固**（Letta sleeptime、OpenClaw dreaming、nanobot Dream、Codex Phase1/2、OpenCode 日维护、ChatGPT dreaming、Anthropic 所描述的 dreaming）。

### 4.2 上下文压缩

| 对象 | 有无 | 触发 | 模型摘要还是规则裁 | 压什么 / 保什么 | 用户侧原文还在吗 | 和记忆的衔接 |
|---|---|---|---|---|---|---|
| Letta Code | 有 | 窗口减储备（最多 16,384 或 20%）；溢出恢复；`/compact` | 模型摘要 | 滑窗默认挤出约前 30%；近期留下 | 窗口里换成摘要；recall memory 仍可搜经验 | 默认 dreaming 挂在压缩事件上，不是压缩函数内先写文件 |
| Hermes | 有 | 默认约 50%（小窗 75% 地板）+ gateway 85%；手动/闲时/工具后 | 先规则修剪工具结果，再模型结构化摘要 | lean 模式小尾巴 + 摘要 + 恢复指针 | 软归档在同一 session id，可 session_search | 文档主路径靠会话结束，而非压缩前强制抽取 |
| OpenClaw | 有 | min(85%，窗口-储备)；溢出重试；`/compact` | 模型摘要，输入有抽样上限 | 近期原文；工具对成对保留 | **全文在磁盘**；只改模型下一轮所见 | **压缩前可选 silent flush**；flush 失败不丢历史、不挡压缩 |
| Pi | 有 | 窗口-16,384；`/compact [instructions]`；换分支另有摘要 | 模型结构化摘要 | 默认保留约 2 万 token 近期 | 会话里有 compaction 条目；完整保留策略见会话文件（实现保留投影边界） | 无长期记忆 |
| Codex | 有 | 自动 inline / 手动 / hooks；远程 V2 等 | 模型摘要 | 保近期与缓存前缀；可保留部分工具输出 | rollout/历史另存；压缩改当前 thread 窗口 | 记忆流水线看闲置 rollout，不在 compact() 里写 MEMORY.md |
| OpenCode | 有 | 默认留出 15%（至少 16k）；手动 API | 模型摘要，或提供商 native 检查点 | 默认旁路保留约 15k 近期 | 文档称有损；native 检查点换模型不可用 | 与 home memory 无强制衔接 |
| nanobot | 有 | `/compact`、变长、空闲 TTL | 模型摘要（consolidator） | 摘要进 history.jsonl | 文档：完整聊天仍可见 | **先摘要，再 Dream 读摘要晋升** |
| OpenMausBot / open-duet | 有（或部分交给引擎） | 引擎原生；或接近窗口 / 默认 24k 或 80% | 能则模型摘要，否则摘录 | 保留最后若干来回 | 全文对用户可见，仅改送给引擎的回放 | 压缩后重注入事项笔记；upkeep 按安静时间，不必须绑压缩 |
| DSH | 有（可选能力缝） | 自动压力 + 人的 `/compact` | 后端 summarizer | replace 一段表面事件 | 日志可重建；表面被替换 | 无内置记忆 |
| Comma | 有会话压缩 | 内核/agent compaction 路径 | 实现层，本轮未当作用户文档展开 | 会话工作压缩 | 形式化宿主保证需另读 | 与 `/memory` 文件分开 |
| EverOS / sandbox-runtime / dsh-superagent | 无对话压缩 | — | — | — | — | EverOS 的 `/flush` 是抽取边界，不是窗口摘要 |
| Claude Code（公开） | 有 | 接近上限、`/compact`、idle、rewind | 模型摘要 | 见公开「what survives」表，多从磁盘再注入 | 会话继续；未落盘的对话细节可能丢 | 记忆文件压缩后重新注入，不依赖摘要里还记不记得 |
| Cursor（公开） | 有 | 接近上限、`/summarize` | 摘要（内部未公开） | 公开提到保住最新用户请求 | changelog：失败则保留原对话 | 无公开的压缩前记忆抽取 |

几条反复出现的机制差异（仍然不是推荐）：

- **用户看见的历史 vs 模型看见的窗口。** OpenClaw、nanobot、open-duet、OpenMausBot 都明确：压缩主要改「下次送给模型的东西」，完整对话还在。OpenCode 文档直接说有损。Hermes 软归档可搜。Letta 用 recall memory 补窗口。
- **先规则后模型。** 很多实现先成对保留工具调用、截断旧工具输出、再请模型写摘要（Hermes、OpenClaw、Pi、DSH）。
- **失败策略。** 常见「压失败就保持原对话，不要用空摘要继续」（Cursor changelog、OpenClaw、Letta 的 irreducible 错误、open-duet 的 Stop 取消整轮）。
- **预写摘要。** Hermes `prepare_ahead`、OpenCode background、OpenMausBot warm summary：都为了不让用户在下一句时干等。预写结果在重启后可能作废（OpenCode 写明）。
- **和记忆的顺序。** 至少三种：压缩前 flush（OpenClaw）；压缩后/压缩事件时做梦（Letta、nanobot）；完全靠会话结束或安静抽取（Hermes 文档、open-duet 两分钟安静）。Anthropic 把当场写与做梦的取舍列成未决问题。

### 4.3 多代理、多会话

- 秘书/主代理与 Worker：Comma 的 `memory.ask_worker` 是「问历史任务，不改记忆契约」。Codex 明确子代理会话不跑记忆生成。Letta 子代理只读父记忆提示。Claude Code 允许子代理自有 auto memory。OpenClaw 压缩时不能把所有权转到别的 session 身份。
- 长任务进度在磁盘：多家压缩后依赖「文件还在 / 记忆或笔记还在 / 用户可见的全文还在」，而不是指望摘要里有完整进度。这与 PalBot「长任务交付物住在磁盘」的软约定相容，但各产品并没有把它写成同一套 API。

---

## 5. 值得和用户讨论的问题与开放选项

以下是对照之后自然出现的分歧，不是推荐方案，也不把可选做法写成 PalBot 必须做的产品要求。讨论时建议先把「记忆」和「压缩」分成两张桌，再单独谈二者在时间上怎么衔接。

**建议开场层次：** 先用一个具体场景走一遍时间线（例如：你跟秘书说了饮食偏好和工作习惯，然后同一条 Telegram 会话连着做了两小时编程，窗口要满了，第二天又开了另一场关于同一项目的对话——这时什么应该还在、什么可以只留在磁盘、谁有权改）。用场景对齐「什么时候发生什么」之后，再比较各家的模块，最后才碰到存储格式和是否做梦。不要一上来选仓库或画架构图。

开放问题举例：

1. **两套机制如何独立，又在哪一个时刻握手。** 选项包括：完全分开、各走各的；压缩前做一次可选记忆 flush（OpenClaw：失败不挡压缩、flush 时关掉服务端压缩以看到原文）；压缩成功后再做梦（Letta 默认、nanobot）；只在会话结束或用户 `/new` 时学习（Hermes 文档的主叙事）；安静 N 分钟后抽取（open-duet）。也可以前几种按阶段组合。锚点里「压缩前可能先抽取」只是其中一条选项，尚未锁定。

2. **第一版记忆要有多厚。** 光谱从 Hermes 的两个有上限文件，到 Claude Code / Letta 的「小目录 + 按需打开的主题文件」，再到 OpenClaw/EverOS 的索引、晋升门控和离线引擎。Anthropic 的约束是：每轮顶层必须小，记错且被注入会污染以后所有会话。

3. **谁决定写下什么。** 仅当用户说「记住」；模型在对话里用工具主动写；系统自动抽取（要不要先提案再确认）；后台做梦。open-duet 把「原话提案需确认」和「noticed 直接写但可撤销」分成两条，说明这不一定是单开关。

4. **写入后何时进入当前对话。** 冻结到下一场（Hermes，为了缓存）；每轮刷新合格文件（OpenClaw）；压缩后从磁盘再注入（Claude Code、OpenMausBot 的事项笔记）。这直接影响「我刚让你记住，你下一句为什么还像不记得」。

5. **长会话要不要切边界。** Hermes 写得很清楚：永不 `/new` 的网关会话会让记忆环转不起来，并反复压缩超长历史。PalBot 若以 Telegram 单会话为主，这是产品问题，不只是算法问题。

6. **压缩对用户是否有损。** 多数助手选择「用户仍能回看全文，只有模型窗口被替换」。OpenCode 公开说有损。需要单独说清：聊天记录、磁盘交付物、模型下一轮上下文，这三份各自怎么处理失败和回滚。

7. **秘书、Worker、一次性子助手的记忆是否共享。** 对照里既有「子代理不写总记忆」（Codex），也有「子代理可读父记忆」（Letta），还有「子代理自有记忆」（Claude Code）和「按受众 scoped」（Comma）。没有唯一正确答案，但要先定「谁在读、谁准写、写错了怎么撤」。

8. **多模态 v1。** 文本加图片时，是像 Hermes/Letta 压缩那样在摘要输入里把图改成占位并另存原件，还是像 EverOS 在摄入时把图转写成文本再当记忆？视频本轮各对照里都不是第一等记忆对象。ChatGPT/Claude 的公开材料也没有把「原样视频进长期记忆」写成可抄的方案。

9. **人怎么监督。** 可编辑文件、用量/截断可见、变更日记与撤销、git 历史、审批写入、Dream 回滚、召回内容对用户可见（OpenMausBot 的 Recalled 芯片）——这些是不同强度的监督，可以分期，不必第一版做齐。

10. **失败默认。** 压缩失败是否禁止用空摘要继续；记忆抽取失败是否允许照常压缩；dreaming 失败是否保持上次巩固结果。对照里「失败时保住对话」比「失败时重开会话」更常见。

以上足够进入与用户的设计对话。本文件不选择其中任何一条作为 PalBot v1。

---

## 6. 证据与阅读范围说明

- oss-ref 源码与文档均对远程跟踪分支使用 `git show` / `git grep`，避免把未快进工作区误当成最新。
- 抽取副本曾暂存在调研过程中的临时目录，最终以各仓库官方路径为准引用。
- 网页以本轮成功抓取为准；内部未公开实现不加推测。
- 未写任务卡，未启动 PalBot 实现，未修改 PalBot 其他已有文件。
