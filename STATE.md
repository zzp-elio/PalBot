# PalBot · STATE.md

> 项目状态的**唯一来源**。每张任务卡一行：`- [task-xxx](docs/tasks/task-xxx.md) | 状态 | 标题`。
> 状态取值：`todo` | `doing` | `done` | `blocked`，必须与卡片 frontmatter 的 `status` 一致。
> 改代码前：先建卡、在这里加链接、把状态改成 `doing`。提交前运行 `scripts/check_tasks.py`。

## 当前焦点

- 2026-12-01 [task-146](docs/tasks/task-146.md) 阶段 A 的[实测和选型](docs/research/palbot-browser-interaction-reliability.md)待独立复审。上游草案解决后台常规点击，正式版本、后台网页弹出标签与真实最小化仍是接入门槛。

- 2026-11-30 [task-145](docs/tasks/task-145.md) 调研及实测完成。[报告](docs/research/palbot-playwright-extension.md)推荐每 Agent 独立 stdio MCP 和同一 Chrome Profile 上的官方 Extension。三路标签归属、登录复用及人工接管有实测，后台点击的可用性需纳入实施验收。方案待独立复审。

- 2026-11-30 [task-144](docs/tasks/task-144.md) 浏览器 MCP 调研已验收。三路独立会话通过，单连接存在并发竞态，共享 Chrome 的标签需另立归属边界。登录、1/2/3/5 路资源和进程回收见[实测报告](docs/research/palbot-browser-mcp-concurrency.md)。生产接入待讨论。

- 2026-11-30 [task-143](docs/tasks/task-143.md) 已验收。超长普通工具结果预览上限为 1,000 字符，`read_file` 的 10,000 字符分页继续生效。定向 111 项、隔离全量 1,114 项通过。见[决定 054](docs/decisions/054-超长工具输出预算.md)。

- 2026-11-29 原 [PalBot 仓库](https://github.com/zzp-elio/PalBot) 已正式公开，[v0.1.0](https://github.com/zzp-elio/PalBot/releases/tag/v0.1.0) Tag 指向 `19d195b`，发布提交 CI 1110 项通过。task-138～142 均完成，许可、隐私及工作区保护详见[发布核验](docs/research/palbot-v1-public-release-verification.md)。正式服务升级另行安排。

- 用户已确认 PalBot 自有内容的 MIT 授权及版权主体，同意现有 Git 历史中的非匿名提交身份与普通开发路径随仓库公开。[task-138](docs/tasks/task-138.md) 已核验 PalBot 与 nanobot 两份许可进入构建产物。最终隐私复扫、验收与发布继续按 139～142 执行，原工作区本地文档保留。

- 2026-11-29 ChatGPT 独立确认 133–137 候选验收及 GitHub CI 1110 项通过；用户确认直接开源现有仓库并由 ChatGPT 主导 README。新版 README 已提交，登记[决定053](docs/decisions/053-V1正式开源与发布.md)、[发布方案](docs/research/palbot-v1-public-release-plan.md)与 task-138～142。先核实许可与第三方通知、公开隐私范围、原工作区保护、最终 CI；真实阻断未解决不得公开。Codex 保留反审权，不重新设计 README、不改业务、不部署正式服务。

- task-133～137 候选验收已完成。隔离全量 1110 项通过，独立 wheel 的资源及 Worker/Shell 回报链通过。[发布验收](docs/research/palbot-v1-release-readiness.md)记录公开前的隐私、第三方通知和许可待决事项。

- 2026-11-29 ChatGPT 独立复审 128–132 认可收口（1110 项及 wheel 本机验收未独立复跑）。用户确认进入文档测试与发布准备，[决定052](docs/decisions/052-V1文档测试与发布准备.md)、[预审范围](docs/research/palbot-v1-release-preparation-scope.md)，task-133～137 一次派发、逐卡提交、最终统一验收。原 checkout 落后且有未提交修改，先只读核查并保护，未经确认不覆盖；独立 worktree 可继续。许可证/公开/Release/生产升级另行决定。

- [任务索引](#任务索引)记录执行状态。[使用指南](docs/guide/README.md)、[测试](docs/testing.md)、[技术决定](docs/decisions/README.md)和[调研证据](docs/research/README.md)分开查阅。
- [task-042](docs/tasks/task-042.md) 保留待讨论。用户数据、部署升级和发布事项按相关任务/决定单独确认。

<details>
<summary>历史验收与审查记录</summary>

- 2026-11-29 task-128～132 源码目录整理完成，待 ChatGPT 独立复审。[路径映射、目录树与验收结果](docs/research/palbot-v1-package-layout-plan.md)。37 个模块迁入七个子包，根入口、Runtime 装配、用户数据路径和包内资源原位。隔离全量 1110 项通过，6 条既有 PTB 弃用提示，测试进程见证无残留；独立 wheel 的资源、真实 Worker/Shell 和秘书收件工作流通过。

- 2026-11-29 ChatGPT 独立复审 task-124～127，认可保守清理结果（本机 1110 项未独立复跑）；不再强制退役旧 Runtime。用户认可适度目录整理，登记[目录预审](docs/research/palbot-v1-package-layout-review.md)、[决定051](docs/decisions/051-V1源码目录按职责整理.md)及 task-128～132。先复查全部路径与 OSS 证据，按职责分组、动态入口与资源同步，保留所有业务合同；Codex 可否决不安全迁移。一次派发、逐卡提交、最终隔离全量与独立 wheel 验收，暂不拆大文件/调整架构或发布。

- 2026-11-29 task-124～127 保守清理完成，待 ChatGPT 独立复审。[调用审查、删留清单、测试迁移和保护矩阵](docs/research/palbot-v1-legacy-cleanup-plan.md)。仅退役 Telegram 无账本收件分支和三处无调用的包装或转发。保留 Runtime/TUI 便利构造及秘书、长期 Worker、短助手共享能力。隔离全量 1110 项通过，6 条既有 PTB 弃用提示，Ruff、任务一致性、diff、离线构建及入口检查通过，测试进程见证无残留。
- 2026-11-29 ChatGPT 已独立静态复审 task-121～123，认可继续开发（本机 1111 项未独立复跑）。用户批准[决定050](docs/decisions/050-V1旧秘书路径保守退役.md)、[旧秘书预审](docs/research/palbot-v1-legacy-cleanup-review.md)及 task-124～127 保守清理批次。先逐符号核查白名单、迁移有效测试，再退役旧秘书分支及确认无用辅助接口。TaskInbox/ShellJobs/TaskNotification/drain_notifications/merge_queued_inputs 等共享功能保留。Codex 有权反审、缩小和否决删除候选，无须为安全保留逐项等确认；证据不足不删。逐卡独立提交、最终统一隔离全量。目录整理/发布仍另议。

- 2026-11-29 决定049首批故障隔离已完成。[task-121](docs/tasks/task-121.md) Telegram 独立入口失效退出、[task-122](docs/tasks/task-122.md) 损坏定时规则隔离、[task-123](docs/tasks/task-123.md) 纯文字链路隔离分别通过定向 84、53、184 项。统一隔离全量 1111 项通过，6 条既有 PTB 弃用提示，Ruff、任务一致性与差异检查通过。等待 ChatGPT 批量复审。

- 2026-11-29 用户认可[体检独立复审](docs/research/palbot-v1-engineering-audit-review.md)及[决定049](docs/decisions/049-V1工程收口首批故障隔离.md)，批准 task-121～123 首批小修复，一次派发，逐卡认领、定向验收和独立提交，最后统一隔离全量。F4 观察、F5 待旧架构/测试治理，R1/R2 暂不做；后续模块化、文档和发布另批讨论。

- 2026-11-29 [task-120](docs/tasks/task-120.md) 全项目工程体检已完成。[审查报告](docs/research/palbot-v1-engineering-audit.md) 与[逐文件覆盖矩阵](docs/research/palbot-v1-engineering-audit-coverage.md) 以 `58b32f6` 为基线。首轮隔离全量 1090 通过、1 项旧 TUI 测试偶发失败，复跑 1091 通过。三个故障路径已用合成数据复现，等待用户和 ChatGPT 审查，再决定是否建后续修复或整理任务。

- 2026-11-29 真实使用反馈：用户确认新增显式异步记忆、按需被动检索及 Telegram 原生 commentary。见[本轮调研](docs/research/palbot-interaction-followup-2026-11-29.md)、[决定047](docs/decisions/047-显式记忆与按需被动召回.md)、[决定048](docs/decisions/048-Telegram原生Commentary展示.md)。task-117 至 task-119 均已验收，隔离全量 1091 项通过；不扩大到工程收口。MIRIX 内部记忆查看直接使用既有 /memory/components 与只读数据库，不另建功能卡。

- [决定 046](docs/decisions/046-日志V2与运行关联.md) 已实施。[task-112](docs/tasks/task-112.md) 至 [task-116](docs/tasks/task-116.md) 均已验收，隔离全量 1064 项通过。[运行日志入口](README.md#查看运行日志)和 [MIRIX 排障指南](docs/deployment/mirix-local.md#正式实例排障)已更新。正式 Compose 已为四个服务配置轮转，API 已生效，三个依赖服务留待计划维护重建。

- [task-111](docs/tasks/task-111.md) `done`。已有语音转写计入长期记忆的 8K 触发和 32K 批次估算。定向 57 项、隔离全量 1056 项通过。

- [task-110](docs/tasks/task-110.md) `done`。秘书长期记忆 V1 完成，隔离全量 1053 项通过。合成数据跑通压缩、重启恢复、主动与自动召回、Worker 汇报及故障降级。真实等待和图/BM25 对照见 [V1 验收](docs/research/palbot-mirix-memory-v1-validation.md)。

- [task-109](docs/tasks/task-109.md) `done`。实际 Inbox 认领驱动固定投影，61 项定向回归通过。合成自动召回正确，首字 28.76 秒，等待体验留 task-110 对照。

- [task-108](docs/tasks/task-108.md) `done`。秘书后台同步和压缩前登记接通，66 项定向回归通过。

- [task-107](docs/tasks/task-107.md) `done`。秘书 Core 快照与主动检索接通，78 项定向回归通过。

- [task-106](docs/tasks/task-106.md) `done`。固定 MIRIX 版本的薄适配层已通过 46 项定向回归，隔离合成数据真实写入并召回，确认图写读、Core 只读和 Procedural 零条目。

- [决定 045](docs/decisions/045-秘书长期记忆接入MIRIX.md) 已采纳。秘书长期记忆按 [task-106](docs/tasks/task-106.md) 至 [task-110](docs/tasks/task-110.md) 实施。设计与取舍见 [r2](docs/research/palbot-mirix-memory-v1.md) 和[审查收口](docs/research/palbot-mirix-memory-v1-review-resolution.md)。

- [task-105](docs/tasks/task-105.md) `done`，秘书的压缩摘要材料现可复用已有 STT 缓存，定向回归 81 项通过。

- 上下文压缩 V1 [task-101](docs/tasks/task-101.md)–[task-104](docs/tasks/task-104.md) 均为 `done`。秘书自动压缩与 Dream、长期 Worker 跨班接续已接通。隔离全量 1026 项通过，真实中转三组小阈值验证通过。范围和用量见 [task-104 验收](docs/tasks/task-104.md)。

- [决定 044](docs/decisions/044-上下文压缩与空闲Dream.md) 已采纳。101 的 154 项定向回归通过；当时的既有提示词行序断言已由 102 收窄为固定时间说明检查。102 与 103 分别通过 62 项和 118 项定向测试。

- [task-100](docs/tasks/task-100.md) `done`，十个带可选字段的工具统一显式声明 `strict: false`。已通过 Mika 独立审查；隔离回归 239 通过、0 失败、0 跳过，ruff 与 diff 检查通过。仅本地提交不推送；新增九个工具的真实中转行为待实测。

- [task-098](docs/tasks/task-098.md) `done`，仅 `create_cron` 显式发送 `strict: false`。隔离回归 53 通过；用户实测一次性提醒已成功，随后范围扩大见 [task-100](docs/tasks/task-100.md)。

- [task-098](docs/tasks/task-098.md) `done`，每秒检查定时到期，补清 `create_cron` 的字段省略与相对时间说明。已通过 Mika 独立审查；隔离回归 52 通过、0 失败、0 跳过，ruff 与 diff 检查通过。仅本地提交不推送。

- [task-097](docs/tasks/task-097.md)–[task-099](docs/tasks/task-099.md) `done`，已通过 Mika 独立审查：一次性子助手回原父级、上海时区定时规则与秘书短语音；已有 v11 账本打开时依次升至 v12 和 v13。整批隔离回归 593 通过、0 失败、0 跳过，ruff、任务一致性与 diff 检查通过。仅本地提交不推送；真实模型、Telegram 语音气泡、定时触发与部署未验。

- [task-092](docs/tasks/task-092.md)–[task-096](docs/tasks/task-096.md) `done`，已通过 Mika 独立审查：秘书可改标题和说明，班次进入 running 走 Inbox 开工通知，派工/续做回执重读真实状态，Worker 可用网页工具，秘书请求刷新最近五条近况及先接待指引，get_task 现场纳入公开推理摘要；v10→11 迁移已验。整批隔离回归 521 通过、0 失败、0 跳过，ruff、任务及 diff 检查通过。仅本地提交不推送；真实模型、渠道、网页和部署未验。
- [task-091](docs/tasks/task-091.md) `done`，已通过MIK-18 Mika独立审查：task_md独立首卡/message启动prompt、新环境三正文必需/已有目录禁填、可信initial_documents与完整few-shot实际装配已核；独立169项回归及2条审查反例合计171过/0失败/0跳，ruff/任务/链接/diff与提交树另检。仅本地正常提交不push；真实NLU/Telegram/用户终端/长期在线和部署未验，不开新卡或启动后续执行者。

- [task-090](docs/tasks/task-090.md) `done`，已通过Mika独立审查：可信本Task公开会话只读有界兜底、软进度和三层主管说明已接通；相关隔离353过/0失败/0跳，另2条审查反例通过，ruff/任务/提交树与diff检查通过。088–090既定实现与离线验收完成，仅本地正常提交不push；真实NLU/TG/用户终端/实例与部署未验，不新增卡或自动操作。

- [task-089](docs/tasks/task-089.md) `done`，按[决定041](docs/decisions/041-秘书工作环境需求溯源与精简.md)精简返修已通过Mika独立审查：相关仓库回归308过/0失败/0跳，另2条独立反例通过；首轮2条测试顺序失败已由HEAD最小对照同样复现，详见本卡。send原目录续做、秘书读写/Shell补材料保留；已有目录误传合法正文不拦截。仅本地正常提交不push，090仍为后续规划；真实NLU/渠道/终端未验。

- 用户 t1187/t1188 的 [task-087](docs/tasks/task-087.md) `done`，已通过 Mika 独立审查：秘书工作流、五工具与13参数说明已核对，隔离相关回归90过/0失败/0跳过，ruff及任务一致性通过；仅本地提交不推送，不代表真实NLU/渠道试用已验。R2基线 `2170378` 已按t1184推送，未操作真实运行或切换。
- [task-086](docs/tasks/task-086.md) `done`。R2三卡重构实现与离线验收经Mika独立审查通过；统一TUI/TG生产入口并退役旧协议。独立全量837项、定向255项（重叠）、新增仓外正常链2项通过，0失败/跳过，3条PTB弃用警告。085迟到TUI回调最小修复及回归通过。仅本地提交不推送；真实NLU/TG/终端/长期在线、停旧实例/备份/切库及部署均未执行，须用户另行授权；不自动开后续卡。

- [task-085](docs/tasks/task-085.md) `done`。按 R2 完成真实独立 Worker 与共享 Shell，Mika 独立审查通过：定向204项、独立反例2项通过；全量1006过/1失败/0跳过，失败为共同既有 TUI 卸载后完成回调边界，非本卡阻断，详见085备注。未真实接线渠道或部署，086待后续；仅本地提交、不推送。

- [task-084](docs/tasks/task-084.md) `done`。按获批 R2 完成五表、统一 Inbox 与秘书循环，Mika 独立审查通过；隔离全量988项、定向124项（重叠）与新增独立3项通过。真实 Worker/Shell 与统一渠道仍为后续工作，未切库或部署。

- [task-082](docs/tasks/task-082.md) `done`。独立审查通过：可选 LaunchAgent 占位模板与 `--telegram --env-file` 真实入口贯通、显式错误不回退、进程环境及 HOME TOML 优先级保留。独立按模板 argv 验证中文/空格路径、两 cwd/两 HOME、错误后真实锁释放及 TERM 关闭顺序；080 只读和原交互回归通过。隔离仓内全量 968 项、重叠关键子集 189 项、既有仓外独立 57 项、新增独立对抗 10 项均通过，无跳过/失败。747 个见证候选 PID、313 个关联账本组及其他候选组无存活。模板仅静态解析，未选择实际部署路径、安装或启用服务；真实安装/长期在线、TG/模型/终端体验未验收，070 退出及旧 TUI 通知偶发分别未归因。按 t1095 仅本地提交不推送；本路线末卡，不启动后续任务。

- [task-081](docs/tasks/task-081.md) `done`。独立审查通过：假 TG/模型接真实生产 Runtime、持久收发、临时 Worker/Shell 连续全链，任务/原负责人/班次/材料/固定版本及五席同仓公平实际断言；四句交代只证明程序接线，不冒充真实语言理解。隔离仓内最终全量 952 项通过，关键子集 107 项及文档正常链 1 项为重叠复跑；既有独立 54 项、新增业务对抗 2 项及继承审计自检 1 项另行通过。首次全量 951 过、1 个既有 TUI 通知断言偶发失败，定向三次和第二次全量通过，仍未归因；070 退出竞态另列未归因。1186 个见证候选 PID、462 个关联账本进程组无残留。真实 TG/模型/终端体验未测；未改生产源码，按 t1095 仅本地提交不推送，未实施或部署可选 082。

- [task-080](docs/tasks/task-080.md) `done`。经 Mika 独立审查通过：独立历史查看不启动后端、不加载密钥环境或持主实例锁，历史 hash/mtime 与空 HOME 无新增写入；半行/损坏行/原子替换、贴底与阅读位置及原交互 TUI 回归已核验。隔离仓内全量 950 项、专项和 TUI/CLI 等子集 114 项通过；既有独立 47 项与本轮新增独立 7 项另行通过。531 个见证 PID、182 个账本关联进程组均无残留。真实 TG/模型及实际终端体验未测，070 退出竞态和 TUI 通知偶发分别未归因。按 t1095 仅本地提交、不推送；未实施 081。

- [task-079](docs/tasks/task-079.md) `done`。经 Mika 独立审查通过：短锁只读现场、两轮公开预览、当前所属 Shell 有界尾读、证据型提醒去重与 5+60 秒冷却已核验。同库 schema 9。隔离全量 933 项仓内用例通过，既有独立回归 073–078 共 40 项、本轮新增独立对抗 7 项及仓内专项 10 项通过。见证候选 PID 1056 个均无存活。真实 TG/模型未测，070 退出竞态及 TUI 通知偶发现象分别未归因。按 t1095 仅本地提交、不推送；未实施 080。

- [task-078](docs/tasks/task-078.md) `done`。经 Mika 独立复审通过：上轮选版阻断已修，真实 Worker 固定副本与详情/登记一致。隔离全量 956 项（923 仓内＋33 既有独立）、新增独立对抗 7 项、仓内专项 30 项及静态检查通过。固定目录与 PID 见证去重 504 个，均无存活。真实 TG/模型未测，070 退出竞态及 TUI 通知偶发现象分别未归因。按 t1095 仅本地提交、不推送；未实施 079。

- [task-077](docs/tasks/task-077.md) `done`。经 Mika 独立审查通过：隔离全量 914 项（893 仓内＋21 既有独立回归）、新增独立对抗 5 项、仓内专项 13 项及静态检查通过。持久 offset、媒体顺序、分段/文件回执和直接控制已核验。真实 TG/模型未测，070 TUI 退出竞态仍未归因。按 t1095 仅本地提交、不推送；未实施 078。

- [task-076](docs/tasks/task-076.md) `done`。经 Mika 独立复审通过：隔离全量 898 项（880 仓内＋18 既有独立回归），新增本卡独立对抗 3 项、仓内专项 10 项及静态检查通过。五席预占、受管作业持席、未知身份闸门和按 run 控制已核对。真实模型/TG 未测，070 TUI 退出竞态仍未归因。按 t1095 仅本地提交、不推送；未实施 077。

- [task-075](docs/tasks/task-075.md) `done`。经 Mika 独立复审通过：三轮返修场景、073/074 回归及退出分流已核对。隔离全量 888 项（870 仓内＋18 独立夹具）、075 专项 33 项及静态检查通过。真实模型/TG 未实测，070 TUI 偶发退出竞态仍未归因。按 t1095 仅本地提交、不推送；未实施 076。

- [task-074](docs/tasks/task-074.md) `done`。单Worker Telegram闭环及两处返修经Mika独立复审通过：暂停后继续实际同人再交付，原生引用先交秘书判断。隔离全量841项（837仓内+4项073独立回归）、新增074独立夹具3项、仓内专项17项及静态检查通过。真实模型/TG未实测；保留070偶发TUI竞态未归因限制。按t1095仅本地提交、不推送，未实施075。

- [task-073](docs/tasks/task-073.md) `done`。内部单班Worker、受管Shell和报告恢复经Mika独立复审通过：启动/停服竞态与父端成果保护两处修复已实测。专项4项、全量824项（820仓内用例+4临时夹具）、ruff/任务检查通过。按t1095仅本地提交、不推送；生产派工及074尚未实施，保留070的TUI偶发退出竞态未归因记录，不称每次全量稳定。

- [task-072](docs/tasks/task-072.md) `done`。Worker 默认 Turbo、不加沙箱；受控工具、最小环境及单次审批接口经 Mika 独立审查通过。本轮隔离全量 791 项通过，加强子进程隔离后含 8 项临时夹具的 799 项通过，补充后台 Shell 交接后专项 9 项通过；ruff/任务检查通过。生产 Worker/审批路由未接入，073未实施；070 的 TUI 偶发退出竞态仍未归因，不称每次全量稳定。按 t1095 仅本地提交、不推送。

- [task-071](docs/tasks/task-071.md) `done`。同库可靠交接、处理回执、报告签收/结算、固定成果和最小 outbox 已实现，Mika 独立审查通过。本轮隔离全量 772 项（43.99 秒）、独立故障夹具 7 项通过；不等于真实 Worker/TG 接线或每次全量稳定，保留 070 的 TUI 偶发竞态未定记录。按用户 t1095 持续授权仅本地提交，不推送，未实施 072。

- [task-070](docs/tasks/task-070.md) `done`。SQLite 任务登记、稳定 task/sub 绑定和秘书查询已实现，当前只登记不执行；Mika 独立审查通过。提交前隔离定向回归 124 项通过；上轮最终独立全量 746 项通过，但 TUI 偶发退出竞态归因未定，不能声称每次全量稳定。用户 t1094 授权本地提交，不推送，该提交未实施 071。

- [task-069](docs/tasks/task-069.md) 已完成独立 Telegram 入口的 SIGTERM 退出清理，依据 [决定 029](docs/decisions/029-Telegram独立入口的退出信号.md)。Mika 独立定向隔离回归 84 项通过，审查已通过；Codex 自报全量 734 项（未独立重跑全量）。用户 t1089 授权本地提交，不推送；未实施后台 Worker。

- [task-068](docs/tasks/task-068.md) 已完成默认取消模型循环固定 50 轮上限，依据 [决定 028](docs/decisions/028-默认不限制模型工具循环轮数.md)。Mika 独立隔离回归 95 项通过；Codex 记录全量 722 项通过（未独立重跑全量）。用户 t1081 授权本地提交，不推送；后台架构未在本卡实施。

- task-001 ~ task-041、task-043 ~ task-056 已完成并提交（HEAD `0a53147`）。[task-057](docs/tasks/task-057.md) 至 [task-063](docs/tasks/task-063.md) 已审查通过，纳入本次提交：共享 Runtime 与 Telegram owner 私聊（文本、图片、语音），入口展示改善，通用中途正文与文件投递，短回复排版，以及用户消息记录时间前缀。决定见 [024](docs/decisions/024-单后端多入口与Telegram私聊.md)、[025](docs/decisions/025-回合中途正文工具不复制历史消息.md)、[026](docs/decisions/026-用户消息记录时间前缀.md)。061 真机文件发送尚未收到确认，不以真机已验收计。[task-042](docs/tasks/task-042.md) 仍为待讨论备忘。权限、沙箱和运行日志见 [权限与沙箱指南](docs/guide/05-security-and-permissions.md)，配置入口见 [README](README.md)。 [task-064](docs/tasks/task-064.md) 已实现基础 `web_search`，用户已确认真机搜索成功（异常路径与 Telegram 入口未全部实测）。[task-065](docs/tasks/task-065.md) 已实现 `web_fetch(url)`，用户于 2026-11-16 16:56（北京时间）确认真机网页读取成功（异常路径、Telegram 入口与搜索后读取的组合流程未全部实测）。[task-066](docs/tasks/task-066.md) 已增强工具调用日志：记录脱敏后的实际参数，并如实记录成败；待独立只读审查。[task-067](docs/tasks/task-067.md) 已完成「前台秘书可交互、后台任务与子 Agent」调研，见 [调研报告](docs/research/task-067-foreground-secretary-and-workers.md)；仅调研，不表示实施获批。 2026-11-17 傍晚（北京时间）已在同一报告中补充 OSS 全名单对照与 OpenAI/Anthropic/Google 一手文章；仍不表示实施获批。 同日稍后补查 LangChain 官方 Deep Agents 文章与文档，写入报告第 21–23 节及来源短 ID；仍仅为调研。 随后用同一来源 LC-03 与现行决定、代码做逐项对照，写入第 24 节；仍不表示实施获批。 同日晚间补记任务查询建议，并调研共享工作区、DAG 是否必要与长任务文档续接，写入第 25 节；仍仅为调研。同日稍后补写第 26 节完整控制流程，并另写未批准的设计草案 [docs/research/palbot-secretary-and-workers-design.md](docs/research/palbot-secretary-and-workers-design.md)；仍仅为调研与方案，不表示实施获批。 同日 22:05 后对照 Codex 只读笔记 [docs/research/task-067-oss-control-flows.md](docs/research/task-067-oss-control-flows.md)，已将若干控制点收紧写入设计草案与报告第 27 节；仍仅为调研与方案，不表示实施获批。 同日 t1041 已拍板设计草案第 10 节三项（任务目录、Turbo 继承、仓外项目仅在改该仓库时绑定）；方案整体仍待批准实施。

</details>

## 任务索引

- [task-001](docs/tasks/task-001.md) | done | 项目骨架：uv、src/palbot 包结构、pytest、.env.example
- [task-002](docs/tasks/task-002.md) | done | 最小 agent loop：CLI REPL + 3 个简单工具（OpenAI 原生消息格式）
- [task-003](docs/tasks/task-003.md) | done | 修复中转站下加密推理回传导致的 400
- [task-004](docs/tasks/task-004.md) | done | 打印每次请求的提示词缓存命中
- [task-005](docs/tasks/task-005.md) | done | 单窗口对话历史持久化 + API 报错不崩
- [task-006](docs/tasks/task-006.md) | done | Ctrl+C 只中断当前回合 + edit_file 工具
- [task-007](docs/tasks/task-007.md) | done | 来一条写一条：每条历史项产生时立即落盘
- [task-008](docs/tasks/task-008.md) | done | 模型中途说的话（commentary）及时显示给用户
- [task-009](docs/tasks/task-009.md) | done | 回传推理 + 固定 prompt_cache_key
- [task-010](docs/tasks/task-010.md) | done | 流式输出 + 中断处理
- [task-011](docs/tasks/task-011.md) | done | 用户插话：在回合边界插入用户消息
- [task-012](docs/tasks/task-012.md) | done | 后台线程读输入，忙的时候也能打字插话
- [task-013](docs/tasks/task-013.md) | done | 回合级原子落盘、消息 ID 剥离与流装配模块抽离
- [task-014](docs/tasks/task-014.md) | done | 流事件 output_index 槽位解复用与架构细粒度解耦
- [task-015](docs/tasks/task-015.md) | done | 工作区沙箱限制与通配符分级权限控制（含 macOS 原生 Seatbelt）
- [task-016](docs/tasks/task-016.md) | done | 逐字流式显示推理摘要与终端平滑过渡
- [task-017](docs/tasks/task-017.md) | done | 基于活跃槽位锁与异槽缓冲的终端流式防交错渲染
- [task-018](docs/tasks/task-018.md) | done | 终端输入回显隔离与防光标跳动
- [task-019](docs/tasks/task-019.md) | done | 多条排队插话原子合并与对话轮次规范化
- [task-020](docs/tasks/task-020.md) | done | 基于 Textual 构建现代终端双视口 TUI
- [task-021](docs/tasks/task-021.md) | done | TUI 提示词缓存命中显示与轻量用量感知
- [task-022](docs/tasks/task-022.md) | done | TUI 前端美化与输入历史回溯
- [task-023](docs/tasks/task-023.md) | done | TUI 极客陪伴灵动风格升级与主标识统一
- [task-024](docs/tasks/task-024.md) | done | 修复 TUI 历史会话结构化 Content 解析与完整内容恢复
- [task-025](docs/tasks/task-025.md) | done | 多模态基础：MediaStore 资产管理与 Responses API 图片音频交互
- [task-026](docs/tasks/task-026.md) | done | TUI 交互式审批弹窗接入、/mode 动态权限与 /sandbox 沙箱开关
- [task-027](docs/tasks/task-027.md) | done | 支持 Agent 自主读取本地多模态文件与 Tool Result 视觉回传
- [task-028](docs/tasks/task-028.md) | done | 全面重构权限系统：全工具统一模式匹配、全局沙箱屏障与优雅解耦
- [task-029](docs/tasks/task-029.md) | done | 多模态双篮子架构：UI 附件解耦、Codex 风格元数据包络与直发大模型
- [task-030](docs/tasks/task-030.md) | done | TUI 渲染引擎重构：卡片生命周期密封、富文本防穿透与流式解耦优化
- [task-031](docs/tasks/task-031.md) | done | 流中断语义修正与流内错误事件、refusal 处理
- [task-032](docs/tasks/task-032.md) | done | 协作式中断：Ctrl+C 真正停住回合（取消令牌与界面解耦）
- [task-033](docs/tasks/task-033.md) | done | Shell 可用的环境变量与工具输出隐藏
- [task-034](docs/tasks/task-034.md) | done | Seatbelt 沙箱按 nanobot 重写（本土化：~/.palbot 屏蔽、工具链只读路径可配置、内核拒读敏感文件）
- [task-035](docs/tasks/task-035.md) | done | default 模式 Shell 审批：参考 OpenCode 逐段判断、危险参数审批、弹窗原样显示
- [task-036](docs/tasks/task-036.md) | done | 「记住」按 OpenCode 重做：按项目持久化、逐段查记忆、弹窗显示将记住的规则
- [task-037](docs/tasks/task-037.md) | done | TUI 卡片不再把外部文本当 markup 解析（修复 MarkupError 崩溃）
- [task-038](docs/tasks/task-038.md) | done | 「记住」改为只记完整命令、仅本会话有效；敏感路径不分大小写
- [task-043](docs/tasks/task-043.md) | done | 037/038 的小尾巴：附件文件名、顶栏路径不再当 markup 解析；shell 侧 .env.example 豁免不分大小写（P0，排在 039 前）
- [task-039](docs/tasks/task-039.md) | done | 沙箱里第三方库自带的 CA 证书不再被误挡（.venv、site-packages、.cache 下的 .pem）
- [task-040](docs/tasks/task-040.md) | done | git branch 改为只读参数白名单（修复长参数缩写绕过危险参数例外）
- [task-041](docs/tasks/task-041.md) | done | 文档整批更新（guide/05 重写、testing、STATE 路线图、README、guide 与 research 索引、已完成卡追加备注）
- [task-044](docs/tasks/task-044.md) | done | 日志系统第一版：~/.palbot/logs/palbot.log 轮转文本日志，记录关键运行事件（含 reasoning_stale），顺带修 agent.py:276 print 和 .gitignore:9
- [task-045](docs/tasks/task-045.md) | done | 普通配置改由 ~/.palbot/config.toml 提供，.env 只放密钥和身份
- [task-046](docs/tasks/task-046.md) | done | 插话把附件一起交给模型
- [task-047](docs/tasks/task-047.md) | done | default 下改启动脚本和会话文件先审批
- [task-048](docs/tasks/task-048.md) | done | 拆不开的命令也按边界检查安全底线
- [task-049](docs/tasks/task-049.md) | done | 删除 /permissions 别名和多余的 workspace_dir 参数
- [task-050](docs/tasks/task-050.md) | done | 后台 shell 任务第一版：10 秒转后台、完成通知、内存任务表
- [task-051](docs/tasks/task-051.md) | done | 长工具输出落盘与 read_file 分段读，并收尾 task-050 审查问题
- [task-052](docs/tasks/task-052.md) | done | Skills 第一版：扫描 ~/.palbot/skills、系统提示列清单、read_file 按需加载、内置 skill-creator
- [task-053](docs/tasks/task-053.md) | done | 临时文件放进工作区 .palbot/tmp：系统提示告知路径、沙箱 TMPDIR 指向它、启动清理过期文件
- [task-054](docs/tasks/task-054.md) | done | 音频一律本地转写成文字再发给模型（sherpa-onnx Qwen3-ASR），修复音频让会话每轮 400
- [task-055](docs/tasks/task-055.md) | done | TUI 粘贴媒体路径自动暂存附件，点 × 后状态栏与待发列表同步
- [task-056](docs/tasks/task-056.md) | done | TUI 按钮语音听写：录音转写插入输入框，不自动发送
- [task-057](docs/tasks/task-057.md) | done | 共享运行时与 Telegram owner 私聊（文本、审批、单实例）
- [task-058](docs/tasks/task-058.md) | done | Telegram 图片与语音进入主会话（复用 MediaStore、转写与最小相册聚合）
- [task-059](docs/tasks/task-059.md) | done | Telegram 入口改善展示：输入状态、审批卡片、关闭链接预览与命令菜单
- [task-060](docs/tasks/task-060.md) | done | 通用 send_user_message 工具：当前回合中途向 owner 展示正文
- [task-061](docs/tasks/task-061.md) | done | 通用 send_user_file 工具：当前回合向 owner 交付本地单文件
- [task-062](docs/tasks/task-062.md) | done | Telegram 适配层短消息常见排版（成熟库 + 长文纯文本）
- [task-063](docs/tasks/task-063.md) | done | 给用户消息附加记录时间前缀（请求组装时注入，不改原文）
- [task-064](docs/tasks/task-064.md) | done | 用官方 tavily-python 接入基础 web_search 函数工具
- [task-065](docs/tasks/task-065.md) | done | 用官方 tavily-python Extract 接入通用 web_fetch(url)
- [task-066](docs/tasks/task-066.md) | done | 工具调用日志增强：记录实际参数并如实记录成败
- [task-067](docs/tasks/task-067.md) | done | 调研前台秘书可交互、后台任务与子 Agent（不实施）
- [task-068](docs/tasks/task-068.md) | done | 默认取消模型工具循环固定轮数上限
- [task-069](docs/tasks/task-069.md) | done | Telegram 独立入口响应 SIGTERM 并复用退出清理
- [task-070](docs/tasks/task-070.md) | done | 持久任务登记与秘书查询
- [task-071](docs/tasks/task-071.md) | done | 可靠任务交接与版本化成果存储
- [task-072](docs/tasks/task-072.md) | done | Worker受控工具与任务权限边界
- [task-073](docs/tasks/task-073.md) | done | 单班Worker受控执行与Shell归属
- [task-074](docs/tasks/task-074.md) | done | Telegram秘书与单Worker正常派工闭环
- [task-075](docs/tasks/task-075.md) | done | 同任务持续插话续做与停止竞态
- [task-076](docs/tasks/task-076.md) | done | 五班并发与同仓公平排队
- [task-077](docs/tasks/task-077.md) | done | Telegram持久收件与完整投递交接
- [task-078](docs/tasks/task-078.md) | done | 重启接手与后台数据保留迁移
- [task-079](docs/tasks/task-079.md) | done | 只读工人进度与证据型提醒
- [task-081](docs/tasks/task-081.md) | done | 后台任务全链路验收与发布说明
- [task-080](docs/tasks/task-080.md) | done | TUI辅助历史查看且保留原交互
- [task-082](docs/tasks/task-082.md) | done | 可选常驻部署模板与显式配置路径
- [task-084](docs/tasks/task-084.md) | done | V1五表与统一Inbox接入秘书循环
- [task-092](docs/tasks/task-092.md) | done | 秘书可修改后台任务标题和说明
- [task-093](docs/tasks/task-093.md) | done | 班次真正开工通知与派工回执真实状态
- [task-094](docs/tasks/task-094.md) | done | Worker 打开网页搜索与抓取
- [task-095](docs/tasks/task-095.md) | done | 秘书请求近况一览与中途先接待用户
- [task-096](docs/tasks/task-096.md) | done | get_task 现场进度纳入公开推理摘要
- [task-097](docs/tasks/task-097.md) | done | 一次性子助手（内存短跑，结果回父级）
- [task-098](docs/tasks/task-098.md) | done | 秘书定时任务（落盘规则与进程内调度）
- [task-099](docs/tasks/task-099.md) | done | 秘书文字转语音（Telegram 语音气泡）
- [task-100](docs/tasks/task-100.md) | done | 带可选字段的工具显式声明 Responses strict
- [task-101](docs/tasks/task-101.md) | done | JSONL 写入可靠性、闭合响应边界与真实用量
- [task-102](docs/tasks/task-102.md) | done | 共享压缩引擎、安全切分与双角色 Prompt
- [task-103](docs/tasks/task-103.md) | done | 秘书正常压缩、紧急保护与空闲 Dream
- [task-104](docs/tasks/task-104.md) | done | 长期 Worker 压缩、跨班次恢复与端到端验收
- [task-105](docs/tasks/task-105.md) | done | 压缩摘要材料复用已有语音转写缓存
- [task-106](docs/tasks/task-106.md) | done | MIRIX 固定版本部署与薄适配层
- [task-107](docs/tasks/task-107.md) | done | 秘书 Core 快照与主动记忆检索
- [task-108](docs/tasks/task-108.md) | done | 秘书原始 JSONL 异步记忆同步
- [task-109](docs/tasks/task-109.md) | done | 每批 Inbox 被动检索与固定位置投影
- [task-110](docs/tasks/task-110.md) | done | MIRIX 长期记忆端到端验收与调参
- [task-111](docs/tasks/task-111.md) | done | 记忆提取的 Token 估算计入已有语音转写
- [task-112](docs/tasks/task-112.md) | done | 日志基础与 Worker 按班次留存
- [task-113](docs/tasks/task-113.md) | done | 长期记忆同步与召回诊断
- [task-114](docs/tasks/task-114.md) | done | 模型请求与上下文维护诊断
- [task-115](docs/tasks/task-115.md) | done | 后台账本与通知日志关联
- [task-116](docs/tasks/task-116.md) | done | Telegram、媒体及日志 V2 验收
- [task-117](docs/tasks/task-117.md) | done | Telegram 原生 Commentary 正文展示
- [task-118](docs/tasks/task-118.md) | done | 秘书异步 remember 显式记忆
- [task-119](docs/tasks/task-119.md) | done | 被动记忆召回增加保守跳过决策
- [task-120](docs/tasks/task-120.md) | done | V1 工程体检：全项目只读审查与收口方案
- [task-121](docs/tasks/task-121.md) | done | Telegram独立入口失效退出
- [task-122](docs/tasks/task-122.md) | done | 定时规则加载故障隔离
- [task-123](docs/tasks/task-123.md) | done | 纯文字链路与媒体存储解耦
- [task-124](docs/tasks/task-124.md) | done | 旧秘书退役调用审查与保护清单
- [task-125](docs/tasks/task-125.md) | done | 旧秘书测试迁移至持久Runtime
- [task-126](docs/tasks/task-126.md) | done | 按白名单退役旧秘书执行分支
- [task-127](docs/tasks/task-127.md) | done | 确认无用的辅助接口与测试文档收口
- [task-128](docs/tasks/task-128.md) | done | 目录边界复核与迁移清单
- [task-129](docs/tasks/task-129.md) | done | 渠道与上下文记忆媒体目录整理
- [task-130](docs/tasks/task-130.md) | done | 任务账本与Worker执行目录整理
- [task-131](docs/tasks/task-131.md) | done | Agent核心与工具目录整理
- [task-132](docs/tasks/task-132.md) | done | 目录迁移全量验收与现行导航
- [task-133](docs/tasks/task-133.md) | done | 原工作区核查与安全同步准备
- [task-134](docs/tasks/task-134.md) | done | 现行文档与测试治理
- [task-135](docs/tasks/task-135.md) | done | 无凭据基础CI
- [task-136](docs/tasks/task-136.md) | done | README与项目展示准备
- [task-137](docs/tasks/task-137.md) | done | 发布安全与候选版本验收
- [task-138](docs/tasks/task-138.md) | done | 项目许可与第三方版权通知
- [task-139](docs/tasks/task-139.md) | done | 公开历史与隐私最终核查
- [task-140](docs/tasks/task-140.md) | done | 原工作区安全收口方案
- [task-141](docs/tasks/task-141.md) | done | 发布前展示与最终验收
- [task-142](docs/tasks/task-142.md) | done | V1正式公开与Release
- [task-143](docs/tasks/task-143.md) | done | 缩减超长工具输出预览并明确长行续读
- [task-144](docs/tasks/task-144.md) | done | 浏览器 MCP 最小接入与多 Agent 会话隔离实测
- [task-145](docs/tasks/task-145.md) | done | Playwright 官方 Extension 能力核查与最终接入选型
- [task-146](docs/tasks/task-146.md) | blocked | 浏览器能力 V1 接入与交互可靠性验收
- [task-042](docs/tasks/task-042.md) | todo | 待讨论事项汇总（备忘卡：日志、输出隐藏长度下限、/permissions、插话附件、全局状态等）

## 路线图（尚未建卡）

> 以下只是需求级计划，没有卡片，也没有定技术方案。轮到时先调研、在 `docs/decisions/` 记录决定，再建卡、移到上面的"任务索引"。

2026-11-16：后续方向上，后台任务与子 Agent 互相耦合，宜一并考虑；定时任务相对独立。文档（尤其 `docs/` 下任务卡、决定与调研）随代码保持最新；`docs/guide/` 可等产品更成熟后再集中更新。继续使用现有简略任务系统，不升级为企业级流程。

- 浏览器操作已完成[开源调研](docs/research/palbot-browser-operation.md)、[MCP 实测](docs/research/palbot-browser-mcp-concurrency.md)与[Extension 选型](docs/research/palbot-playwright-extension.md)。V1 接入等待 [task-146 交互可靠性](docs/research/palbot-browser-interaction-reliability.md)复审和验收。
- 调研并实现：输入与事件处理，做到后台工作时也能随时秒回。相关调研（未批准实施）见 [task-067](docs/tasks/task-067.md) / [调研报告](docs/research/task-067-foreground-secretary-and-workers.md)
- 后台任务第一版见 [task-050](docs/tasks/task-050.md)；以下为第一版不做、以后再做：实时终端界面（与 050 的输出文件共用）、后台命令的交互输入、退出后恢复后台任务（落盘）
- 调研并实现：任务系统，能感知多个任务及其进展。与子 Agent 一并由 task-067 调研，实施另议
- 调研并实现：agent team / 子 agent，但是我觉得什么事情应该直接交给当前正在跟我对话的这个“主”Agent，什么事情应该使用agent team，这个是一个应该讨论的事情，要不要设计为Agentic的形式让Agent自己判断？相关调研见 task-067，实施另议
- 权限等后续事项见 [task-042](docs/tasks/task-042.md) 待讨论备忘，已裁决事项拆入 [task-046](docs/tasks/task-046.md) 至 [task-049](docs/tasks/task-049.md)
- 调研并实现：用一个速度很快的审阅模型判断命令是否该执行（防 LLM 手抖，不是防黑客；需先详细调研，现在不定方案）
- 长期记忆 V1 已移入任务索引 task-106～110。旧历史回填、明确忘记及自动整理另议。
- Skills 第一版见 [task-052](docs/tasks/task-052.md)（[决定 021](docs/decisions/021-Skills第一版.md)）；以下为第一版不做、以后再做：产品说明书 skill（palbot-guide，等 PalBot 稳定后）、skill 安装器与自动学习、项目级 skill、手动调用 `/skill:名字`
- 定时任务第一版见 [task-098](docs/tasks/task-098.md)；规则落盘、进程在才触发、关机不补跑。
- 聊天渠道第一版见 [task-057](docs/tasks/task-057.md) 与 [task-058](docs/tasks/task-058.md)（[决定 024](docs/decisions/024-单后端多入口与Telegram私聊.md)）：同一后端与主会话接入 Telegram owner 私聊；058 覆盖图片、语音/音频和最小相册聚合，普通文档与视频暂不做。[task-059](docs/tasks/task-059.md) 只改善 Telegram 展示层（输入状态、审批卡片、关闭链接预览、命令菜单与本地说明），不改后端。[task-060](docs/tasks/task-060.md) 增加通用中途正文工具，历史不复制 message，见 [决定 025](docs/decisions/025-回合中途正文工具不复制历史消息.md)。[task-061](docs/tasks/task-061.md) 增加通用出站文件工具（第一版只发本地单文件：图片默认预览，需要原文件时用 `as_document`；Telegram 适配层上传，工具经通用回调注入；TUI/CLI 保留普通工具记录、不专门展示路径。实现时收尾 060 文案与测试预期）。[task-062](docs/tasks/task-062.md) 只在 Telegram 适配层为短回复做常见排版（成熟库 + entities，长文仍纯文本拆分），不改历史或后端。以下为第一版不做、以后再做：群聊、webhook、把 TUI 旧对话补发到 Telegram、入站普通文档与视频、出站语音或相册、URL 下载、微信/QQ 等其他渠道、多槽渲染不同的 item 流、Telegram 正文流式，以及表格/公式/长文格式化拆分等完整排版
- 用户消息记录时间见 [task-063](docs/tasks/task-063.md) 与 [决定 026](docs/decisions/026-用户消息记录时间前缀.md)；以下暂不做：地点感知（不要把本机或服务器所在地说成用户位置）、系统提示里的走动时钟、单独的当前时间工具
- 调研并实现：崩溃恢复（进程级；会话层的未配对调用修复与逐条落盘已由 005/007 完成）
- 出站语音第一版见 [task-099](docs/tasks/task-099.md)：秘书工具合成并在合适时机发送，Telegram 为语音气泡，不做 Auto-TTS。图片、视频及更广的多模态出站仍以后再做。
- 以后再做：并行执行工具（含调研 Responses API 的并行工具调用）
- 以后再做：实时显示工具参数
- 以后再做：插话持久化（排队中的插话在重启后恢复）
- 以后再做：多模型与多存储的适配器解耦（六边形架构/中间层抽象，待出现第二个真实 SDK 或存储需求时再实施，遵循三次法则）
- 以后可能做：按模型能力分流多模态（[task-054](docs/tasks/task-054.md) 只针对当前不支持原生音频的 GPT，把音频转写成文字，不是去掉音频能力；存储层保留原始音频块。将来接入 Gemini 这类全模态模型时，在发请求前的组装阶段按模型能力决定直传原始音频还是转写，video 等新模态同理；届时再定模型能力表和云端转写）
- 可能会做的：自进化机制，比如context管理和记忆系统（比如压缩机制、记忆提取、管理或者检索机制等）的自进化（我意思是直接改变程序代码）。
- [task-085](docs/tasks/task-085.md) | done | Worker与共享Shell完整流程
- [task-086](docs/tasks/task-086.md) | done | V1统一TUI与Telegram入口并退役旧任务协议
- [task-087](docs/tasks/task-087.md) | done | 补清秘书后台任务使用说明与工具字段语义
- [task-088](docs/tasks/task-088.md) | done | 两类Worker工作环境与无文档硬门禁启动
- [task-089](docs/tasks/task-089.md) | done | 秘书业务目录检查纠偏与原目录续做（精简返修）
- [task-090](docs/tasks/task-090.md) | done | 多源进度证据与秘书跨工具主管说明收口
- [task-091](docs/tasks/task-091.md) | done | 新环境三份启动正文必需与已有目录仅启动prompt

### 一次性子助手（已拍板，见 task-097）

2026-11-26（Asia/Shanghai）：t1231–t1234 已拍板薄形状，并与定时任务、文字转语音一并建卡，见 [task-097](docs/tasks/task-097.md)、[task-098](docs/tasks/task-098.md)、[task-099](docs/tasks/task-099.md)。以下取代 2026-11-23「仅记录、尚未建卡」备忘中与拍板冲突的部分（尤其「轻量不等于无管理」里的取消协议、副作用检测和重启恢复）；那些复杂边界按用户决定不做。

- 不进长期任务体系，不建 Task，不占 `WORKER_LIMIT=5`。秘书和 Worker 可派，子助手自己不能再派。
- 对话只在内存，不落盘；结果只取最后一句回复或失败原因，经 Inbox 送回派出它的父级。PalBot 退出即结束，不做恢复。
- 工具与当前 Worker 相同（文件、Shell、网页），另加的派助手工具不在子助手白名单内。权限默认 turbo，不开 Seatbelt（决定 038）。并发默认 3，独立于五班座位。

### V1 工程收口与质量治理（候选验收完成）

2026-11-28：用户确认将全项目工程体检与 GitHub 开源呈现列入后续计划。目标不是增加功能，而是让 PalBot 在保持现有行为和稳定性的前提下，源码清晰、易于维护、易于理解和部署，可作为高质量个人开源项目展示。可将 v0.1.0 作为候选发布里程碑（版本号及发布时间待定）。

推进顺序：

1. 先完成[日志 V2 巡检与改进](docs/research/palbot-observability-v2-audit.md)，通过正式实例真实使用和运行验收建立可观测的稳定基线。
2. **全身大体检（先只读审查）**：扫描全部源码、测试、配置、依赖、脚本与文档；形成模块依赖图、循环依赖/高耦合与职责过重清单、历史遗留和冗余候选清单，按实际影响分级并给出文件、调用关系、复现或测试证据。检查异常处理、资源生命周期、并发、命名、类型、注释及测试有效性。区分真实缺陷、已接受的取舍和风格偏好。
3. **历史遗留清理**：核实旧入口、废弃接口、兼容层、无调用代码、重复实现、无效配置、未使用依赖与失效测试，确认动态调用、插件入口和外部合同后再删除。保留真实有用的兼容性和历史记录，不按静态工具结果盲删。
4. **模块化整理**：task-128～132 按真实依赖整理为 channels、context、core、media、memory、tasks、tooling；保留根装配和资源。实际边界及安装包验证见[迁移验收](docs/research/palbot-v1-package-layout-plan.md)。
5. **文档与测试收口**：核对 README、AGENTS、STATE、guide、deployment、testing、历史任务与技术决定，整理过期路线图，保留已完成卡片及决定的原文。确认实际启动、配置、日志、MIRIX 运维和主要功能说明准确；检查测试重复、脆弱实现细节断言及关键流程覆盖，不以测试数量为唯一指标。
6. **GitHub 开源发布准备**：清晰的产品定位、快速启动、真实 TUI/Telegram 截图或演示、准确的架构图、功能说明、依赖与平台限制、LICENSE/贡献说明/CI/版本发布（先核实已有内容）。参考 Pi、nanobot、OpenCode 等成熟项目的组织与展示方式，但保留 PalBot 本地个人秘书的定位和简洁性。演示资料只使用合成数据并移除凭据、私人会话与本地身份信息。

执行边界：[task-120](docs/tasks/task-120.md) 已完成只读体检；task-121～123 已完成；124～127 已完成，经调用审查退役证实无用的 Telegram 接线和辅助包装，保留有独立合同的旧 Runtime/TUI 构造。128～132 已完成源码目录整理和安装包验证；133～137 已完成文档、CI、合成展示和候选验收，正式许可、公开范围及发布仍待用户确认。保留现有业务合同、会话/任务/记忆持久数据和已确认的设计取舍。每阶段运行对应回归及项目隔离全量测试、Ruff、任务一致性和 diff 检查，必要时进行本机合成验收。发布版本须待实际稳定性、文档及开源授权核实后另行决定。





