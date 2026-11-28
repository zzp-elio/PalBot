# 代表性记忆方法补调研（2026-11-26）

这份补篇接在 [记忆与上下文压缩：oss-ref 与公开资料调研](memory-and-compaction-oss-audit-20261126.md) 之后，专门补「代表性记忆方法」。上一份已经把 oss-ref 里的产品和压缩、握手时机写过了；这里不再重写那份报告，也不把旧结论再抄一遍。

这份材料只做调研观察，不锁定 PalBot 的 v1 方案。文中「作者说法」来自论文摘要、官方文档或仓库说明；「观察」是读完之后的对照，不是产品要求。

盒子里的同一份文件在 `/workspace/palbot-memory-compression-research-20261126/memory-systems.md`。PalBot 仓库里这份是新增文件：`docs/research/memory-systems-audit-20261126.md`。

## 1. 检索范围与入选依据

检索时间是 2026-11-26（Asia/Shanghai）。先读已有材料：盒子报告 `report.md`、PalBot 未提交的 oss-audit、以及盒子里浅克隆的 EverOS v1.8.0（`d2b7478`）。然后用网页检索「agent memory system 2025 2026」「长期记忆 代理」「Mem0 MIRIX MemOS Graphiti Letta Zep LangMem A-MEM Hindsight」一类词，再逐个打开官方文档、论文摘要/正文关键节和仓库说明。源码仓库很大时，以官方文档、论文和关键架构说明为主，不做完整 clone 审计。没有在用户电脑上新克隆仓库。

用户第一时间点名、必须写透的是：EverOS、Mem0、MIRIX 2.0、MemOS、Letta、Zep。他自己说名单说不全，所以另外补了一轮真正有代表性、并且上述清单没覆盖的方法。入选标准很窄：必须实际读过可核对的公开资料；必须能回答「解决什么问题、怎么写怎么存怎么读、和压缩是什么关系、开源与本地情况、对 PalBot 的观察」。第三方博客或排行榜只用来发现名字，不当作实现证据。

自行补上并写进正文的是：

- LangMem（LangChain）：把「热路径里用工具记」和「后台自动抽取」说得很清楚，和握手时机直接相关。
- A-MEM（论文 *A-Mem: Agentic Memory for LLM Agents*，arXiv:2502.12110）：用卡片笔记式的动态链接和演化，是 2025 年常被对照的方法。
- MemoryOS（BAI-LAB，EMNLP 2025，arXiv:2506.06326）：名字极易和 MemOS 混淆，必须分开写；它把短中长期记忆做成一套分层，和「压缩 / 记忆两套机制」的讨论很近。
- Hindsight（Vectorize）：2026 年文档较完整的生产向记忆库，Hermes / OpenClaw 可把它当作记忆提供者。
- 综述 *Memory in the Age of AI Agents*（arXiv:2512.13564）：当作地图，不当作可接入的产品。

检索里还见到、但这次没有深读官方资料、因而不写入对照的名字：Cognee、MemPalace、Honcho、Supermemory、MemU，以及 BAI-LAB 自己声明无关的 [memoryos.com](https://memoryos.com)。不引用没抓到的项目，也不猜内部实现。

几个容易搞错的名字，先写在这里：

- **MIRIX** 和 **MIRIX-2.0** 是同一条产品线的两篇论文、同一座 GitHub 仓库，不是两个无关项目。2.0 是后来加上出处超图和 AutoDream 的那一版。
- **MemOS**（MemTensor，仓库 `MemTensor/MemOS`）和 **MemoryOS**（BAI-LAB，仓库 `BAI-LAB/MemoryOS`）不是同一个东西。更绕的是：MemTensor 的 PyPI 包名就是 [`MemoryOS`](https://pypi.org/project/MemoryOS/)，文档站却叫 MemOS。安装时对错包，就会装错系统。
- **Zep** 是企业托管的上下文层；**Graphiti** 是它开源的时序图谱内核。对 PalBot 这种本地秘书，要对的是 Graphiti，不是整套 Zep 云服务。
- **Letta** 要分开看：平台 / API 里的记忆块与归档，和 Letta Code 里的 MemFS，不是同一套表面。
- **EverOS** 是可接入的记忆运行时，不是整个 Raven 助手产品。

## 2. 用户点名的方法

### 2.1 Mem0

**它要解决什么问题，是什么类型。** Mem0 官方把自己放在「应用和模型中间的记忆层」：应用把对话轮次交给 `add`，下次请求模型前再 `search`，把值得长期用的事实取回来塞进提示词，而不必每次重放整段记录。见 [How Mem0 Works](https://docs.mem0.ai/core-concepts/how-it-works)。它是记忆库 / SDK，不是聊天代理产品，也不负责把一场对话的窗口压短。有两条产品线：开源自托管（`mem0ai`，仓库 [mem0ai/mem0](https://github.com/mem0ai/mem0)）和付费 Platform。

**怎么写入、怎么存、怎么读。** 默认情况下，你送给它的是消息，它存的是抽出来的事实，不是逐字稿；若要原样保存，需显式 `infer=False`。写入流程按官方说明是：先看已有相关记忆以免重复，再用模型抽出偏好、决定、计划等，去重并做向量，同时抽出人名、地点、组织等实体。新算法把自动抽取改成「只追加」：用户说「我从奥斯汀搬到西雅图」，可以写下新事实，而不会在抽取阶段悄悄改掉旧的；要改或删，用显式的 `update` / `delete`。见 How Mem0 Works 与 [Open Source: Migrating to the New Memory Algorithm](https://docs.mem0.ai/migration/oss-v2-to-v3)。检索用语义、关键词、实体、时间等多路信号。官方写得很清楚：Platform 检索里，实体信号由内置 Graph Memory 提供；OSS 只有向量库加可选重排，以及实体重叠加权，**没有图记忆**。图记忆现在是 Platform 内置、默认开启的能力，用来把共现实体连起来、给检索加权，不再需要自备 Neo4j；[Graph Memory](https://docs.mem0.ai/platform/features/graph-memory) 也写明它不保存「谁管理谁」这类带类型的关系边。OSS 配置页同样写着：[Graph memory is not part of OSS in either language](https://docs.mem0.ai/open-source/configuration)。存储上，Platform 代管 SQL、向量和实体库；OSS 要自己选 LLM、嵌入和向量库（官方示例默认常指向 OpenAI，也可换成 Ollama 等，向量库可用本地 Qdrant / pgvector）。

**和上下文压缩的关系。** 官方心智模型里，Mem0 替代的是「把聊天记录越追加越长」，不是「窗口满了先做一场摘要」。抽取时机由应用决定，常见是一轮有用的交互之后 `add`、下一次模型调用之前 `search`。文档没有「压缩前先抽记忆」或「空闲做梦」这类与窗口管理绑定的接口。换句话说，握手要由 PalBot 自己安排；Mem0 只提供记忆的写和读。

**开源、本地、许可、云依赖。** 仓库许可是 Apache-2.0。OSS 可以自托管，但抽取和嵌入仍要有模型：可以用云 API，也可以换成本地模型，并非「装上就完全离线」。图记忆、托管图视图属于 Platform。OSS 从带外部图数据库的旧方案迁到新算法时，外部图集成被移除。

**对 PalBot 的观察与复杂度。** 可借鉴的是接口形状很简单（`add` / `search`），以及「默认存事实、需要时才存原文」「自动抽取只追加，纠正走显式更新」这两条。不适合照搬的是：把 Platform 的图记忆当成开源能力；以及把 Mem0 当成压缩器。整套作为「自己实现记忆层时的对照库」重量适中；若 v1 只是个人本地秘书、还要图检索和托管流水线，接 Platform 就偏服务化，接完整 OSS 也还要自备向量库和抽取模型。这是「可以借想法，也可以当可选库」，不是必须整套迁入。

### 2.2 MIRIX 与 MIRIX-2.0

**名称和版本。** 同一项目、同一仓库 [Mirix-AI/MIRIX](https://github.com/Mirix-AI/MIRIX)，站点 [mirix.io](https://mirix.io/)。2025 年的论文是 *MIRIX: Multi-Agent Memory System for LLM-Based Agents*（[arXiv:2507.07957](https://arxiv.org/abs/2507.07957)），讲六类记忆、多代理协同，并带屏幕观察的个人助手形态。2026 年的论文标题就是 **MIRIX-2.0: Multi-Agent Memory System**（[arXiv:2611.12068](https://arxiv.org/abs/2611.12068)）。仓库 README 现在同时介绍六类记忆、可选的出处超图，以及 Auto-Dream。用户说的「MIRIX2.0」应对准这篇 2.0 论文和当前仓库，不要另找一个同名项目。

**它要解决什么问题，是什么类型。** 2.0 论文摘要说，参数记忆要训练，合并时可能把细节永远写丢，而把所有记录一直留着又会让检索越来越重。MIRIX-2.0 想同时做到准、能落地、费用有界：完整记录作为系统的底账，出处超图做索引，检索带明确预算，合并放在写入路径之外。它既是论文方法，也是可自托管的记忆服务（Docker 起 API 和仪表盘，再用 `mirix-client`）。仓库 README 仍描述「通过屏幕观察和对话建立记忆」的个人助手，但客户端示例已经是标准的 `add` / `retrieve` 记忆 API。README 写明记忆系统的基础感谢了 [Letta](https://github.com/letta-ai/letta)。

**怎么写入、怎么存、怎么读。** [ARCHITECTURE.md](https://raw.githubusercontent.com/Mirix-AI/MIRIX/main/docs/ARCHITECTURE.md) 写的是三层：客户端 SDK → REST → AsyncServer，再由 MetaAgent 调度六类记忆代理：Core（人设和用户画像块）、Episodic（带时间的事件）、Semantic（事实和概念）、Procedural（怎么做，后来还有技能蒸馏）、Resource（文件、链接、资源）、Knowledge Vault（敏感或私密事实）。写入走 `POST /memory/add`，子代理用工具抽出类型化记忆，经 ORM 落到 PostgreSQL。读取用 BM25、向量（pgvector）和模糊匹配。2.0 论文补充：episodic / semantic 记录之上可以建出处超图，用 n 元框架引用原始行；检索在预算内遍历图，不让证据量随历史无限变长。Graph memory 在仓库里默认关闭，打开需要 Neo4j 5.23+，见 README 的 Graph Memory 节。

**和上下文压缩的关系。** 这里其实有两件分开的事。第一，架构文档单独写了**这场对话的上下文窗口管理**：窗口用到 75% 告警，摘要后目标压到约 10%，保留最近 5 条消息，摘要前置、旧消息裁掉。这是 MIRIX 服务内部聊天代理的压缩，不是把长期记忆当成摘要。第二，**AutoDream** 是显式服务调用，不自己定时；论文说它在写入路径之外合并重复锚点，并且「不改写任何记录」，评估协议是每五块以及最后一块之后调用一次。仓库还提供 `POST /memory/auto_dream`，可按 core / episodic / semantic 等模式整理，也可把近期会话蒸馏成程序性技能；打开图记忆时，默认只 refinement 图，除非请求把 `graph_only` 设为 false。AutoDream 更接近「空闲或批量之后的整理」，不是「压缩触发器本身」。两者可以先后发生，但机制是分开的。

**开源、本地、许可、云依赖。** README 写明 Apache-2.0。可以 Docker 本地起一套，长期数据官方强调本地存储。但默认示例里的模型和嵌入是 Google Gemini 云端；换成本地模型要自己配。完整栈包括 PostgreSQL、Redis，可选 Kafka 和 Neo4j，对「一台电脑上的个人秘书」偏重。

**对 PalBot 的观察与复杂度。** 可借鉴的想法包括：记忆按类型分开（画像、事件、事实、办法、资料、敏感项）；完整记录当底账、整理发生在写入之外、整理失败也不毁掉原文；检索设预算。不适合照搬的是：六代理加 Kafka / Neo4j 的服务栈，以及屏幕持续捕获——那已经超出 PalBot 作为个人本地秘书、v1 文本加图片的范围。整套接进来过重；值得拿出来讨论的是类型划分和「整理不改写底账」。

### 2.3 MemOS（MemTensor）

**先把名字说清。** 这里说的是 MemTensor 的 MemOS：仓库 [MemTensor/MemOS](https://github.com/MemTensor/MemOS)，文档 [Architecture](https://memos-docs.openmem.net/open_source/home/architecture/)，论文 *MemOS: A Memory OS for AI System*（[arXiv:2507.03724](https://arxiv.org/abs/2507.03724)）以及较早的 *MemOS: An Operating System for Memory-Augmented Generation (MAG)*（[arXiv:2505.22101](https://arxiv.org/abs/2505.22101)）。README 称产品为 MemOS 2.0 Stardust（星尘）。它和下一节 BAI-LAB 的 MemoryOS 不是同一个项目。PyPI 上的 [`MemoryOS`](https://pypi.org/project/MemoryOS/) 作者是 MemTensor，主页指向 MemOS 文档，这是命名上最容易踩的坑。

**它要解决什么问题，是什么类型。** 论文把记忆当作可管理的系统资源，想统一明文、激活态（KV-cache 一类）和参数级记忆的表示、调度和演化。基本单位是 MemCube：既装内容也装出处、版本等元数据，可以组合、迁移、融合。文档里的 MOS 是编排层，负责跨明文 / 激活 / 参数的调度，以及多用户、多会话；MemCube 像可插拔的记忆盒。它是「记忆操作系统」加开源框架，也有云插件；不是一个聊天客户端。

**怎么写入、怎么存、怎么读。** 文档把明文记忆分成 GeneralTextMemory（向量、非结构化）和 TreeTextMemory（树加跨枝链接，常接 Neo4j）。建议先从 GeneralTextMemory 开始。激活记忆是运行时隐状态和 KV-cache；参数记忆在文档里仍标着 Coming Soon。还有分块、嵌入、向量库（如 Qdrant）、图库、调度器（MemScheduler，异步摄入）和反馈模块。README 还提到多模态（文本、图片、工具痕迹、人设）和可检查、可编辑的图结构 API。面向 Hermes / OpenClaw / DeepSeek Harness 的官方插件，描述是：任务前自动召回，成功一轮后留下新经验；本地插件强调 SQLite、FTS5 + 向量、技能分层演化，并写「100% local, zero cloud dependency」。云插件则是托管服务。

**和上下文压缩的关系。** MemOS 管的是记忆生命周期和调度，不是对话窗口压缩。插件式握手发生在「任务前召回、轮次后保留」，与「压缩前从原文补记忆」可以兼容，但不是同一件事。论文里把高频、语义稳定的明文记忆转成激活记忆以降低延迟，那是推理加速，也不应理解成压缩摘要。

**开源、本地、许可、云依赖。** 仓库和 PyPI 都写 Apache-2.0。可以自托管；本地插件路线明确支持纯本地。完整「操作系统」若打开图库、调度器、多 Cube，依赖会明显变多（文档和可选依赖里出现 Neo4j、Qdrant、Redis 等）。参数记忆和 KV 注入还依赖能接触模型内部的运行方式，对只把模型当 API 用的个人助手并不总是适用。

**对 PalBot 的观察与复杂度。** 可借鉴的是：明文记忆先做起来；记忆可检查、可改正；以及「任务前召回、轮次后写入」这种和代理生命周期对齐的插件时机。不适合一上来就照搬「明文 + KV + 参数」三层操作系统，也不要把 MemOS 和 MemoryOS 混成一个方案。整套 MemOS 接进来过重；本地插件里的混合检索和「用完再沉淀技能」可以当讨论素材。

### 2.4 Zep 与 Graphiti

**两者关系。** 官方对照页 [Zep vs Graphiti](https://help.getzep.com/zep-vs-graphiti.md) 写得很干脆：Graphiti 是开源的时序知识图谱框架，你自己提供图数据库、模型和嵌入，自己做摄入、租户和运维；Zep 是企业统一上下文层，在托管系统里使用 Graphiti，图跑在 Zep 的 Konig 上，并加上观察、专有抽取模型、重排、治理和合规。仓库 [getzep/graphiti](https://github.com/getzep/graphiti) 的 README 说同一句话：Graphiti 是框架，Zep 是把上下文图谱当成托管服务来运营。论文 *Zep: A Temporal Knowledge Graph Architecture for Agent Memory*（[arXiv:2501.13956](https://arxiv.org/abs/2501.13956)）把 Graphiti 称为 Zep 的核心组件，用时序图同时吸收对话和业务数据，并保留历史关系。

**它要解决什么问题，是什么类型。** 要解决的是：传统 RAG 擅长相对静态的文档库，而代理面对的是会变的事实——今天成立、明天作废——还要把对话和结构化业务数据合到一张能按时间问的图里。Graphiti 是记忆 / 上下文图谱运行时；Zep 是托管产品。

**怎么写入、怎么存、怎么读。** Graphiti 把数据收成「情境图」：实体节点（摘要会随时间更新）、带有效时间窗的事实 / 关系边、作为出处的 episode（原始摄入，派生事实都追溯到这里），以及可选的开发者自定义本体。官方总览见 [Graphiti overview](https://help.getzep.com/graphiti/getting-started/overview)。事实会过期或被新事实作废，而不是只追加一句新话、旧话永远并列当「当前真相」。检索是语义 + 关键词 + 图遍历的混合检索。图存储可插拔，官方对照里提到 Neo4j、FalkorDB、Amazon Neptune。写入是持续把 episode 增量编进图，不必为一次更新重算整张图。

**和上下文压缩的关系。** Graphiti / Zep 不负责把当前对话窗口摘要掉。它们提供的是跨会话、可按时间查询的记忆层。应用可以在压缩前或压缩后向图里添加 episode，但框架本身没有「压缩前抽取」钩子。论文关心的是长期检索质量和延迟，不是窗口管理。

**开源、本地、许可、云依赖。** Graphiti 许可是 Apache-2.0，可以自托管；但你要自备图数据库和用于抽取的模型 / 嵌入，默认并不是「一个 SQLite 文件就跑起来」。README 写明遥测默认打开（PostHog，可按环境变量关闭），个人本地部署时值得注意。Zep 本身是云 / BYOK / BYOC 的托管服务，带 SOC 2、HIPAA 等企业能力，对个人秘书通常过重。

**对 PalBot 的观察与复杂度。** 可借鉴的核心想法是：事实带「从何时到何时为真」，变了就作废旧边，而不是让互相矛盾的句子永远平级存放。出处回到 episode，也便于以后核对。不适合照搬的是整套企业 Context Lake，以及一上来就引入 Neo4j 一类图基础设施。若只是「饮食偏好改了，旧偏好不该还当现行事实」，这是可以单独讨论的数据模型，不必把 Graphiti 整库接进来。整套接入过重；「有效期 / 作废」值得拿出来讨论。

### 2.5 Letta：平台 / 云 与 Letta Code

上一份 oss-audit 已经从 Letta Code 源码看过 MemFS、压缩和压缩事件上的 dreaming。这里补产品与论文面，并和记忆库方案放在同一张桌子上。细节仍以那份报告为准，不重复审计代码。

**它要解决什么问题，是什么类型。** Letta 要做的是**有状态的代理**，不是一个可插到任意应用里的薄记忆 SDK。平台概念页（[Introduction to Stateful Agents](https://docs.letta.com/guides/agents/memory)，抓取时重定向到 [v1-sdk/concepts/stateful-agents](https://docs.letta.com/v1-sdk/concepts/stateful-agents)）说：代理在和世界互动时会积累状态；记忆块是可被代理工具和开发者 API 编辑的字符串，挂到代理上就会钉在系统提示里，还可以在多个代理间共享；所有消息都进数据库，即使被压缩 / 逐出窗口，开发者仍可通过 API 取回，代理也可通过检索工具取回。Letta Code 的公开文档 [Memory & dreaming](https://docs.letta.com/configuration/memory) 则把同一家的记忆说成 MemFS：git 备份的记忆文件系统，代理自己查看和编辑，并跨对话共享。两边都是「代理产品 / 运行时」，不是 Mem0 那种外部记忆库。

**怎么写入、怎么存、怎么读。** 平台侧：核心记忆靠内存块常驻上下文，代理用记忆工具改；更长的材料走归档和检索。Code 侧：`/init` 引导记忆，`/remember` 显式教它，记忆目录可直接打开检查；dreaming 用后台子代理回顾近期对话、合并有用的教训并更新记忆。云端还有按仓库体积计的记忆存储额度（文档写 Free 每个记忆库 5 MiB，Pro 50 MiB），并建议笨重材料放到别处、记忆里只留摘要和检索链接。

**和上下文压缩的关系。** 两套机制是分开的，但官方把握手时机写得很直白。Memory & dreaming 页：dreaming 可在「完成一定步数之后」或「上下文窗口被压缩时」运行。这正好对应上次在 Letta Code 里看到的 compaction-event。论文 *Sleep-time Compute: Beyond Inference Scaling at Test-time*（[arXiv:2504.13171](https://arxiv.org/abs/2504.13171)）讲的是更一般的「在用户提问之前，先离线把上下文想一遍、预计算可能有用的量」，用 `rethink_memory` 这类工具改写上下文；产品里的 sleeptime / dreaming 是这条思路在记忆整理上的应用，不要把论文评测任务和 PalBot 的日常秘书场景直接划等号。重要的是：压缩仍是窗口管理；做梦是另一次记忆更新；官方允许把后者挂在前者后面。

**开源、本地、许可、云依赖。** Letta Code 和可自托管的 Letta 栈都能在本地跑，但模型和嵌入通常仍要自备或走云 API。云记忆有配额。这次补篇没有重新抓 Letta 仓库的 LICENSE 文件，许可以仓库内文件为准，不在这里臆测。

**对 PalBot 的观察与复杂度。** 可借鉴的是：记忆块 / 记忆文件让用户能看见、能改；消息被压缩后并不从系统里消失；做梦可以挂在压缩之后，也可以按步数在空闲时跑。Letta Code 的文件型记忆和「可编辑、可版本」跟个人秘书很亲近，上一份报告已经展开。不适合整套迁入的是：把 PalBot 先改造成 Letta 式有状态代理平台，或把 sleep-time 论文里的离线推理栈原样搬来。优先讨论的是时机和「压缩后原文是否还在」，而不是接入 Letta 云。

### 2.6 EverOS（不是整个 Raven）

上一份报告已从盒子克隆读过 EverOS 的记忆轨道和与压缩的关系。这里补它作为「记忆运行时产品」的位置，不把 Raven 当对标，也不重复逐文件审计。阅读版本仍是盒子里的 v1.8.0，`d2b7478`。

**它要解决什么问题，是什么类型。** 仓库 README 把自己定义成「给代理和创造者用的 Python 库、本地优先的记忆运行时」：从第一天起，在不同编程助手、应用和设备之间提供一层可携带的记忆。对话、文件和代理轨迹存成可读的 Markdown，再用本地 SQLite 和 LanceDB 做索引。官方对照表强调：Markdown 是真相源，可直接编辑，监视器会同步索引；用户轨道（episodes / profile）和代理轨道（cases / skills）分开；还有与源文件绑在一起的 Knowledge Wiki。它是记忆库 / 运行时，不是完整的聊天产品。

**怎么写入、怎么存、怎么读。** 本地文档 `docs/api.md` 写：`POST /api/v2/memory/add` 把消息追加到会话缓冲；服务一直攒，直到边界检测认为这段结束，或调用方强制 `/flush`；边界上由模型抽出记忆单元，写入 Markdown 和索引。`defer_extraction` 可以先只缓冲、先不抽。`/flush` 返回时，Markdown 已落盘；索引同步可能稍晚，所以刚 flush 完搜索偶发空结果并不奇怪。设备助手文档建议在安静一段时间或体积到点时 flush，一次会话不要跨两个自然日还从不 flush。检索按 `user_id`、`agent_id`、`app_id`、`project_id`、`session_id` 正交过滤。用户可以直接改 `.md` 文件。

**和上下文压缩的关系。** EverOS 不管 PalBot 这场对话的窗口怎么压缩。它提供的是跨会话记忆的抽取、存储和检索。握手点是「会话边界或空闲时 flush」，由使用它的应用来选择时机。若 PalBot 在窗口快满时调用 flush，那是应用层握手，不是 EverOS 内置的压缩前钩子。文档里偶尔出现的 COMPACT，是画像抽取提示的一种调用类型（见 `docs/custom_instructions.md`），不要理解成对话窗口压缩。

**开源、本地、许可、云依赖。** `LICENSE` 和 `pyproject.toml` 均为 Apache-2.0。本地三件套是 Markdown + SQLite + LanceDB，官方强调不必上 MongoDB、Elasticsearch 或 Redis。抽取仍要调用模型，可用自托管端点，超时和重试在 `docs/configuration.md` 里写得很细。

**对 PalBot 的观察与复杂度。** 在「个人本地、Python、希望记忆能打开看、能手改」这一点上，EverOS 和 PalBot 的口味最接近。可借鉴：Markdown 作底账、会话先缓冲再 flush、用户画像和代理技能分轨、空闲或边界时抽取。不适合的是把整个 Raven 产品行为当成 PalBot 的行为，或把 EverOS 的评测摄入配置直接当成交互设计。工程上它是「可以考虑作为记忆后端库」，仍然不是必须整套替代 PalBot 自己的对话循环；若只借「文件可编辑 + flush 时机」，成本比接一套图操作系统小。

## 3. 自行补上的代表性方法

### 3.1 LangMem

**它要解决什么问题，是什么类型。** [LangMem 概念指南](https://langchain-ai.github.io/langmem/concepts/conceptual_guide/) 把长期记忆写成：从对话里抽出有意义的细节，存下来，改善以后的互动。核心循环是「接受对话和当前记忆 → 让模型决定扩展还是合并 → 得到更新后的记忆」。它是给 LangGraph / LangChain 应用用的记忆框架，不是独立的聊天产品。许可为 MIT（[LICENSE](https://raw.githubusercontent.com/langchain-ai/langmem/main/LICENSE)）。

**怎么写入、怎么存、怎么读。** 概念上分语义（事实，可以是档案或集合）、情景（过去的经验、摘要）、程序（人设和行事规则，常写进提示词或集合）。集合型记忆的难点被直接写出来：多抽会脏、少抽会漏，更新时还要和旧信念对账。更关键的是时机。[Hot Path Quickstart](https://langchain-ai.github.io/langmem/hot_path_quickstart/) 把写入分成两种：热路径里，代理用 `manage_memory` 这类工具自己决定记什么；后台里，记忆从对话里「下意识」自动抽取。指南还强调要把「线程内的短期状态」（checkpointer）和「跨线程的长期库」（Store）分开。存储对核心功能是可选的；接到 LangGraph 时可用分层命名空间和语义检索。

**和上下文压缩的关系。** LangMem 不管窗口压缩。它管的是长期记忆何时形成、由谁形成。这和 PalBot 已经对齐的判断很近：压缩和记忆是两套机制，但可以在某个时刻握手。热路径像「代理当场记下」；后台抽取像「回合后或空闲时补记忆」；若 PalBot 在压缩前跑一轮后台抽取，那是应用把 LangMem 所说的 background 挂在压缩触发器上。

**开源、本地、许可、云依赖。** MIT，开源。示例常使用云模型，存储演示可以是内存库，生产需换持久 Store。它可以纯本地跑，只要模型和存储都在本地；并不是开箱离线。

**对 PalBot 的观察与复杂度。** 这是本轮里，和「握手时机」最直接可讨论的材料。不必接入 LangMem 或 LangGraph，也可以借用那张分类：热路径工具、后台抽取、以及短期线程状态 vs 长期库。整套库接进来会把 PalBot 往 LangGraph 生态拉，对「简单日常使用」可能过重；借概念则很轻。

### 3.2 A-MEM

**它要解决什么问题，是什么类型。** 论文 *A-Mem: Agentic Memory for LLM Agents*（[arXiv:2502.12110](https://arxiv.org/abs/2502.12110)）认为，现有记忆系统多半能存能取，但组织方式偏固定，即便加了图数据库，操作也往往是死的，换任务就不适应。方法跟随 Zettelkasten（卡片笔记）：每条新记忆做成带上下文描述、关键词和标签的笔记，再在历史笔记里找可连的边；新笔记进来时，还可以回头更新旧笔记的上下文，让网络自己演化。它首先是论文方法。作者把评测代码和「生产向」实现分开：[WujiangXu/AgenticMemory](https://github.com/WujiangXu/AgenticMemory)（抓取时重定向到 [WujiangXu/A-mem](https://github.com/WujiangXu/A-mem)）和 [WujiangXu/A-mem-sys](https://github.com/WujiangXu/A-mem-sys)。`A-mem-sys` 的 LICENSE 为 MIT。

**怎么写入、怎么存、怎么读。** 写入时不是把一段话丢进向量库就结束，而是生成结构化笔记、建立链接，并可能改写旧笔记的属性。读回依赖这张相互链接的笔记网，而不是单一相似度排序。论文没有把它表述成对话窗口压缩器。

**和上下文压缩的关系。** 基本是另一套：关注长期笔记如何组织、如何演化。没有看到官方把 A-MEM 挂在「压缩前抽取」上。若在压缩前把当前上下文写成一条笔记，那是应用层的用法。

**开源、本地、许可、云依赖。** 代码开源、MIT。运行依赖用于写笔记和找链接的模型，通常要有 LLM API 或本地模型。它不是托管云记忆产品，但完整演化过程会比较吃模型调用。

**对 PalBot 的观察与复杂度。** 可借鉴的是「新记忆进来时，问问旧记忆要不要改关系或表述」，避免记忆只增不整理。不适合 v1 就上完整的自动演化网络：链接和回写旧笔记一旦出错，用户会很难查。这是「可以借一个想法」，整套方法当作记忆引擎过重。

### 3.3 MemoryOS（BAI-LAB，注意与 MemOS 区分）

**它要解决什么问题，是什么类型。** 论文 *Memory OS of AI Agent*（[arXiv:2506.06326](https://arxiv.org/abs/2506.06326)，EMNLP 2025）和仓库 [BAI-LAB/MemoryOS](https://github.com/BAI-LAB/MemoryOS) 针对的是：固定上下文窗口导致长对话里不连贯、个性化弱。它受到操作系统存储层次的启发，用 Storage、Updating、Retrieval、Generation 四个模块，管理短、中、长期记忆。仓库 README 声明：这个学术项目和 [memoryos.com](https://memoryos.com) 没有关系；当然，它和 MemTensor 的 MemOS 也没有关系，尽管两边都爱用「Memory Operating System」这个说法。许可为 Apache-2.0。

**怎么写入、怎么存、怎么读。** 论文把存储分成三层：短期记忆（STM）用对话页保存当前问答和时间，并用对话链保持连贯；中期记忆（MTM）存放反复出现的主题摘要；长期个人记忆（LPM）存放用户或代理的偏好。更新上，STM 到 MTM 走基于对话链的 FIFO；MTM 到 LPM 用分段页组织，并带热度替换。检索按层做语义查询，再进入生成。换句话说，它把「窗口里还热的对话」和「以后还该记得的画像」放进同一套分层系统里管理。

**和上下文压缩的关系。** 在这套设计里，短期层的淘汰和中期摘要，看起来很像压缩；长期层又很像记忆。作者是把它们做成一个操作系统里的不同层级，而不是两个独立模块再握手。对 PalBot 来说，这恰好是一个对照样本：可以学习「短的东西怎么晋升成长的东西」，但不必接受「压缩和记忆必须做成同一套分层内核」。

**开源、本地、许可、云依赖。** Apache-2.0，代码开源，可在自己的环境里跑，并宣称支持多种 LLM。通常仍要模型 API。另有 MCP 形态方便接到其他应用。它不是企业云记忆产品。

**对 PalBot 的观察与复杂度。** 可借鉴的是晋升规则本身：对话页满了或过时了，先做成主题摘要，反复出现、够热的再进入长期偏好——这和「压缩时顺便补记忆」可以对照着聊。不适合整套接进来当 v1 内核，更不要因为名字像就和 MemOS 混用。工程量属于「论文系统，借层次想法即可」。

### 3.4 Hindsight

**它要解决什么问题，是什么类型。** 官方站点 [hindsight.vectorize.io](https://hindsight.vectorize.io/) 把它定位为「给代理用的长期记忆，并且会学习」。它指出单纯向量检索不够回答带时间的问题，事实之间若没有实体链接就拼不出多跳答案，代理还需要把多条事实巩固成信念。形态是记忆库：提供 `retain` / `recall` / `reflect` 三个主要动作，以及 SDK、MCP 或 HTTP。仓库 [vectorize-io/hindsight](https://github.com/vectorize-io/hindsight) 许可为 MIT。文档写明可托管云、可嵌入本地，或自带 Postgres（pgvector）集群。

**怎么写入、怎么存、怎么读。** 官方强调：Hindsight 不保存对话原文，而是抽成带类型的事实，再往上长。类型包括世界事实、体验事实（银行自己做过的事）、由多条事实巩固且保留证据和历史的观察、用户为常问问题编写的心理模型，以及银行写给自己的 Page（活文档 / wiki）。`recall` 并行走语义、关键词（BM25）、图（实体链接）和时间四路，按名次融合而不是按分数硬比，再用交叉编码器重排，最后按 token 预算裁切。后台工人把原始事实巩固成观察：去重、指向证据、更新时保留历史；尚未巩固完时，`reflect` 会把受影响的观察当过时，先和原始事实核对。`reflect` 是在库上再跑一轮代理循环来给答案，并且只在检索过的 ID 上引用。文档还写：Hermes 和 OpenClaw 可以把 Hindsight 当作记忆提供者——每轮回答前召回，说完后再 retain。

**和上下文压缩的关系。** 又是独立的记忆层。和代理的握手是「轮次前 recall、轮次后 retain」，巩固在后台发生，接近「空闲时整理」。没有看到「压缩前必须先抽」的内置钩子；应用可以把 retain 提前到压缩之前。

**开源、本地、许可、云依赖。** MIT，可本地嵌入或自建 Postgres。云是可选项，不是唯一路径。抽取、巩固、reflect 都会用到模型，本地跑仍然有模型成本。官方数字（如 LongMemEval-S 94.6%）是作者自评，这里只记录，不拿来给 PalBot 排名。

**对 PalBot 的观察与复杂度。** 可借鉴：观察带证据和变更历史；检索按 token 预算而不是死 top-k；Page 作为可浏览的活文档，且「页面不引用页面」以避免循环。不适合 v1 就上四路检索 + 巩固工人 + reflect 循环，这对简单日常使用偏复杂。文档说它不存对话——若 PalBot 希望用户以后还能翻原始说法，就要另留底账，不能只靠抽出来的事实。整套作为记忆提供者工程量不小；借「预算裁切」和「巩固保留历史」则合适。

### 3.5 综述：《Memory in the Age of AI Agents》（地图，不是产品）

*Memory in the Age of AI Agents: A Survey*（[arXiv:2512.13564](https://arxiv.org/abs/2512.13564)）从形式、功能和动态三个方面梳理代理记忆。这次读了摘要和「参数记忆 / 外部记忆」等分类段落，把它当作对照地图：有的方法把记忆写在可编辑的离散单元里（文件、事实、图），有的写进参数。PalBot 作为个人本地秘书，更自然的是前者——用户看得见、改得了、清得掉。综述不是实现，也不应当成「应该接哪一个库」的答案。

## 4. 跨方法对照

先看最清楚的几条异同，再看和压缩的握手。数字基准各家自评口径不同，这里不用分数给 PalBot 做排序。

**它们不是一类东西。** Mem0、Graphiti、EverOS、Hindsight、LangMem 更像「记忆库或运行时」，让宿主应用来决定何时写、何时读。Letta 是有状态代理平台 / 编码代理，记忆是代理自己的一部分。MIRIX 同时是多代理记忆服务，也带个人助手和屏幕观察形态。MemOS 和 MemoryOS 都自称「记忆操作系统」，但一个通往明文 / 激活 / 参数的统一资源层，一个通往短中长期对话分层；名字还撞在一起。

**底账是原文、事实，还是图。** EverOS 和 Letta Code 把可读文件（Markdown / MemFS）当作用户能改的底账。Mem0、Hindsight 默认存抽出的事实，原文要另外说。Graphiti 把 episode 当出处，现行真相在带时间窗的边上。MIRIX-2.0 明确把完整记录当系统底账，整理发生在写入路径之外。A-MEM 的底账是会演化的笔记，旧笔记可能被更新。对「用户以后要核对当时到底说了什么」这件事，底账选择会差得很远。

**写入时机。** 热路径工具：LangMem 的 manage_memory，Letta / Letta Code 的记忆工具和 `/remember`。回合后由应用调用：Mem0 的 `add`，Hindsight 的 `retain`，MemOS 插件的「成功一轮后留下」。会话或空闲边界：EverOS 的 `/flush`，MIRIX 的 AutoDream（批量后显式调用）。压缩时或压缩后：Letta 官方 dreaming 可挂在窗口被压缩时；上一份报告里 OpenClaw 还有压缩前静默 flush 的选项。Graphiti 是持续摄入 episode，不和窗口绑定。MemoryOS 则用分层晋升把短变长。

**和上下文压缩的关系，没有一家把「把旧对话摘要一下」直接当成长期记忆。** 这和上一份报告、以及用户已经对齐的判断一致。差别只在握手是否被产品写进官方时机里：

| 方法 | 压缩是不是另一套 | 官方或文档里看到的握手 |
| --- | --- | --- |
| Mem0 | 是，记忆层不管窗口 | 应用在交互后 `add`、请求前 `search`；无压缩钩子 |
| MIRIX-2.0 | 是：窗口摘要和 AutoDream 分开写 | 内部聊天有 75% 窗口摘要；AutoDream 在写入路径外整理，需显式调用 |
| MemOS | 是 | 插件常见「任务前召回、轮次后保留」 |
| Graphiti / Zep | 是 | 持续摄入 episode；无压缩钩子 |
| Letta | 是 | 官方允许 dreaming 在压缩时或按步数触发；消息逐出后仍在库里 |
| EverOS | 是，它不管窗口 | 会话边界或调用方 `/flush`；应用可把 flush 放在压缩前 |
| LangMem | 是 | 热路径或后台抽取，由应用挂载时机 |
| A-MEM | 是 | 写入时建链、演化；无压缩钩子 |
| MemoryOS（BAI-LAB） | 短中层很像压缩，长期层像记忆，作者做成一套分层 | 用 FIFO / 热度晋升，而不是两个模块握手 |
| Hindsight | 是 | 轮次前 recall、轮次后 retain；后台巩固 |

**本地和个人秘书的合适程度。** 文件型、可手改、依赖较少的，更靠近 PalBot 的使用场景：EverOS、Letta Code 的 MemFS、LangMem 的概念（不一定用库）。Mem0 OSS、Hindsight 嵌入模式、MemOS 本地插件也可以本地跑，但要自备模型，有的还要向量库或 Postgres。Graphiti、MIRIX 全栈、MemOS 全操作系统、Zep 云，基础设施更重。

## 5. 对 PalBot 是否有帮助的观察与开放问题

下面只是观察，不是 v1 决定。

**值得拿出来和用户讨论的想法（不必整套采购）：**

1. **握手时机的几种挂法已经够具体了。** 压缩前从原文补记忆（用户提过的那种，上一份报告里 OpenClaw 也有相近做法）；压缩后或按步数再做梦（Letta 官方选项）；会话结束或空闲 flush（EverOS、Hermes 一类）；每轮后由应用 `add` / `retain`（Mem0、Hindsight、MemOS 插件）；代理在热路径里自己记（LangMem、Letta `/remember`）。可以先选「何时握手」，再谈存成什么。
2. **底账最好和「整理后的记忆」分开。** MIRIX-2.0 的「完整记录不当场改写」、Graphiti 的 episode 出处、EverOS / Letta 的文件底账，都在说同一类事：整理可以失败，用户也要能核对。若只存抽出的事实（Mem0 / Hindsight 默认），原文就要另有地方放。
3. **现行事实会过期。** 饮食偏好改了，旧句子不该和当前偏好平级。Graphiti 的有效期 / 作废，以及 Mem0 新算法「自动抽取只追加、纠正走显式更新」，都是在处理这件事，做法不同。
4. **记忆可以分类，但不一定要六个代理。** 语义 / 情景 / 程序（LangMem、不少论文的共同分法），或用户轨道 vs 代理技能（EverOS），对个人秘书已经够用。MIRIX 的六类更细，也更重。
5. **读回要有预算。** Hindsight 按 token 预算裁切，MIRIX-2.0 强调检索预算不随历史膨胀。这和压缩是互补的：压缩管这场对话的旧消息，预算管从长期库里取回多少。
6. **用户要能看见、改、清。** 文件型和带证据历史的观察，比只能通过 API 看的黑盒向量更符合个人秘书。

**整套接进来过重、或和 v1 口味不太贴的：**

- MIRIX 全栈（多代理、Postgres、Redis、可选 Neo4j / Kafka、屏幕捕获）。
- MemOS 作为「明文 + 激活 + 参数」的操作系统，以及参数记忆、KV 注入这类要钻进模型内部的能力。
- Zep 企业 Context Lake；即便只用 Graphiti，图数据库运维对「简单日常使用」也偏重。
- Hindsight 的四路检索 + 巩固工人 + reflect 循环，若作为 v1 内核。
- A-MEM 的自动演化网络，若在用户还不能方便审阅链接和回写时就启用。
- 把 PalBot 先改造成 Letta 平台，或把 BAI-LAB MemoryOS 的分层内核直接当成压缩模块。
- 不要因为 PyPI 上有一个叫 MemoryOS 的包，就把它当成 BAI-LAB 的论文系统。

**仍然开放、建议讨论时再拍板的问题：**

- v1 的底账是对话原文、Markdown 笔记、抽出的事实，还是某种组合？
- 第一版要不要热路径工具（「请记住这个」），还是先做后台 / 压缩前抽取？
- 事实变更时，是只追加新句、靠检索和提示词判断哪个算现行，还是一开始就做作废 / 有效期？
- 图片在 v1 里是「附件留着、文字说明进记忆」，还是也走多模态抽取？（MIRIX、MemOS、EverOS 都谈论过多模态，但那是能力范围，不是 v1 必做项。）
- 若采用外部库，是当后端（EverOS / Mem0 OSS / 本地插件），还是只借协议自己写薄层？

**建议和用户从哪一层接回讨论。** 不必从「选用哪一个开源库」或「谁的榜分数高」开始。更顺的一层是：已经对齐「记忆和压缩是两套机制、会在某些时刻握手」——下一句就问，PalBot 的第一次握手想挂在哪：压缩前从原文补、压缩后做梦、会话结束 flush，还是每轮后写一条。时机有了，再用同一条下午的 Telegram 对话，看各家会把那句饮食偏好写成文件、事实还是带时间的边，以及旧偏好怎么处理。库和架构的取舍放到这两层之后，才不容易被名字和基准带着走。

## 6. 链接核对与阅读范围

下列链接在 2026-11-26 用 HTTP 抓取，跟随重定向后均为 200，没有把 404 写进正文。`https://docs.letta.com/guides/agents/sleep-time` 返回 404，故不引用；Letta 的做梦说明改用仍有效的 [Memory & dreaming](https://docs.letta.com/configuration/memory)。`https://docs.letta.com/guides/agents/memory` 会重定向到 `https://docs.letta.com/v1-sdk/concepts/stateful-agents`。`https://github.com/WujiangXu/AgenticMemory` 会重定向到 `https://github.com/WujiangXu/A-mem`。`https://docs.evermind.ai` 会重定向到 `/introduction`。

主要依据：Mem0 官方 How it works、OSS 配置、Platform Graph Memory、OSS v2 到 v3 迁移说明；MIRIX 两篇论文、仓库 README 与 ARCHITECTURE.md；MemOS 架构文档、仓库 README、两篇论文、PyPI MemoryOS 项目页；Zep vs Graphiti 官方对照、Graphiti README / LICENSE、Zep 论文；Letta Stateful Agents 与 Memory & dreaming、Sleep-time 论文；EverOS v1.8.0 仓库 README、LICENSE、`docs/api.md` 等；LangMem 概念指南与 Hot Path、LICENSE；A-MEM 论文与 `A-mem-sys` LICENSE；MemoryOS 论文与仓库 README / LICENSE；Hindsight 官方站点与仓库 LICENSE；综述 arXiv:2512.13564。第三方比较文章只用于发现候选，不作为实现证据。

上一份 oss-ref 压缩调研见 [memory-and-compaction-oss-audit-20261126.md](memory-and-compaction-oss-audit-20261126.md)。
