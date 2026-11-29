# PalBot V1 工程体检 · 初始扫描与审查范围

2026-11-29。基线 [5458ba4](https://github.com/zzp-elio/PalBot/commit/5458ba4c6fabc0cda53a0940a194b307901ec8aa)。ChatGPT 已读取远端 44 个顶层 Python 模块，按源码文本统计行数、导入边与部分关键定义，再核查项目树、README、pyproject、AGENTS、STATE 和既有日志审查。此为初始静态索引，不是完成逐行审计；没有运行测试、访问正式数据或读取本机 oss-ref。全量 AST、真实调用和本机验收由 task-120 补足。

## 已确认的初始证据

- Git 树 44 个顶层 Python 模块、tests 下 65 个文件、118 张任务卡；STATE 中 117 done、1 todo（042），无 doing。最近 1091 项隔离测试通过为 task-119 的 Codex 验收记录，不是本轮实测。
- tools.py 1746 行（文件、Shell、权限状态、网页、工具 schema、路由）；tui.py 1577（卡片、历史、输入、录音、交互入口）；agent.py 1256（系统提示、run_tool、流读取、agent_loop）；telegram.py 1124；runtime.py 1026（入口共用协调、初始化和运行）；task_store.py 824；jobs.py 744；logs.py 631；session.py 584；memory_sync.py 566。行数仅提示审查，不作为拆分门槛。
- 源码依赖候选环（含延迟导入及 TYPE_CHECKING，不能等同启动循环错误）：logs.py:27 → sandbox.py:11 → output.py:77 异常路径局部导入 logs；logs.py:316 局部从 tools 导入 SENSITIVE_ENV_KEYS，而 tools.py:30 导入 logs。tasks.py:139 局部导入 worker_runtime，worker_runtime.py:26 导入 tasks；tasks.py:17–18 对 task_notifications 的类型导入与后者:14 的运行导入不同。jobs.py:547–548 局部导入 task_messages/worker_progress，task_messages 又导入 jobs。核查依赖方向、职责和真实影响，勿将合法延迟导入一概列为缺陷。
- runtime.py:175–177 保留可选非 AgentInbox 分支，:643 附近 _accept_v1、:832 _accept 并存，agent.py:1216 step、jobs.py TaskInbox/ShellJobs/SharedShellJobs，session.py 的普通与 durable append 路径，是核实历史兼容层/测试夹具的候选；不可直接认定无用，更不可先删除。检查正式 open_runtime、直接构造 Runtime 的测试、CLI 与其他入口、Worker 依赖及重启语义。
- README 已介绍日志、记忆、压缩、后台任务，但 STATE 路线图仍有早期后台工作、插话持久化、出站语音等历史描述，与后续任务可能重复；042 待裁决备忘；098 当前焦点重复记录。核对决策替代关系，不重写历史决定。参考既有 [日志 V2 独立审查](palbot-observability-v2-independent-review.md) 的历史债务清单，区分远端和本机未跟踪的 083 等。
- 根目录未见 LICENSE、CONTRIBUTING、.github 工作流；pyproject 已写 version 0.1.0，并不等于已经发布；依赖包含 STT/音视频/Telegram/PG 等。后续开源发布前核实实际授权、干净安装、平台要求、依赖必要性及是否存在本地或外部 CI；不在审查中擅选许可证或变更依赖。

## 全量审查分区（不预设目录重构）

| 分区 | 文件或能力 |
| --- | --- |
| Agent 执行 | agent、stream、wire、input、turn_control、tools、prompts、skills、builtin_skills |
| 宿主生命周期和入口 | __main__、runtime、cli、tui、telegram、telegram_inbox、telegram_format、telegram_media |
| 会话与记忆 | session、compaction、memory、memory_sync、media、stt、tts |
| 后台账本与进程 | task_schema、task_store、task_messages、task_notifications、tasks、worker_main、worker_runtime、worker_documents、worker_progress、worker_protocol、worker_shell、jobs、subagents、crons |
| 公共能力 | config、logs、output、sandbox、security、tool_context、tavily_search、__init__ |
| 项目设施 | tests 全部、scripts、pyproject、uv.lock、配置模板、文档、历史任务/决定、GitHub 发布与安装 |

需追踪生产入口→Runtime→Inbox→agent_loop→模型/工具→耐久历史→前端回复；后台派工→Worker→Shell/子助手→结算/汇报；记忆同步/召回与压缩；cron/媒体；停机及恢复。至少产出真实依赖图、关键生命周期与所有候选证据。分类为确定缺陷（可复现或具体路径）、维护债务（明确影响）、已接受取舍（对应决定）、待核实/风格偏好。优先级基于用户日常使用与维护成本，非 LOC/复杂度数字。

## OSS 参考及限制

复用既有调研而非重新发明架构： [Pi agent loop](pi-agent-loop.md)、[控制流](task-067-oss-control-flows.md)、[后台停止](oss-stop-and-background-work.md)、[日志 V2 独立审查](palbot-observability-v2-independent-review.md)（Pi d57c2d2 apps/p2/src/runtime/logs.ts:85–95,129–157,198–243；OpenCode 893e8dc4 packages/util/src/observability/logging.ts:16–69；nanobot 955b1ed nanobot/utils/log_config.py:19–55）。这些证据适用于现有职责/生命周期/日志对照，不证明应照搬其目录结构。Codex 本机核对与本项目相近的 Pi、nanobot、OpenCode、Codex 等实际源码和 README/测试/发布组织方式，记录版本、路径与适用理由；只补缺失证据，不要求盲目全面复制其他项目。

## 本阶段交付

单独详细体检报告 docs/research/palbot-v1-engineering-audit.md，附完整模块覆盖矩阵、调用/依赖图、证据分级清单、孤立/重复候选及保留理由、实测基线和建议的小批实施顺序。先审查后讨论、后建具体修复卡。不要在这阶段修改业务代码或重启正式服务。
