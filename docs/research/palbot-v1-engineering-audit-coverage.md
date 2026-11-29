# PalBot V1 体检 · 逐文件覆盖矩阵

基线 `58b32f61799b15094804060665cd350002c8f430`。对应[体检主报告](palbot-v1-engineering-audit.md)。

矩阵固定以 Git 跟踪路径为全集，不计临时夹具和本次新增文件。Python 行数以实际文本分行，测试数为静态函数数，真实展开项及执行结果见主报告。依赖 E/L/T 分别代表模块执行期、函数内、类型检查。语义检查见每行及主报告的分级；文档行反映目录、标题、链接和适用性核对。

## 源码与导入边

44 个模块逐行列出。带行号的源码锚点为本轮可复核入口，完整依赖按作用域列在右栏。

| 模块 | 行数 | 本轮核查 | 内部直接依赖 |
| --- | ---: | --- | --- |
| [__init__.py](../../src/palbot/__init__.py) | 3 | 包标识，未启动资源；wheel 烟雾 | — |
| [__main__.py](../../src/palbot/__main__.py) | 98 | 入口参数、只读分流、信号管道；F1 | L cli, runtime, telegram, tui |
| [agent.py](../../src/palbot/agent.py) | 1256 | 共享角色 prompt、模型请求工具循环、流结果与 step 兼容；M1/M2 | E compaction, config, crons, input, jobs, logs, media, memory, output, skills, stream, stt, task_messages, task_store, tasks, tool_context, tools, tts, turn_control, wire |
| [cli.py](../../src/palbot/cli.py) | 164 | 兼容 REPL、终端回显、审批、Runtime 装配；保留 pipe 入口 | E input, jobs, runtime, tools, turn_control |
| [compaction.py](../../src/palbot/compaction.py) | 378 | 阈值、完整工具组、summary 与投影；真实窗口待验 | E logs, session, task_messages, turn_control, wire |
| [config.py](../../src/palbot/config.py) | 320 | TOML/环境优先级、旧字段、密钥隔离与路径 | — |
| [crons.py](../../src/palbot/crons.py) | 253 | 日历规则、原子文件、tick 到期入箱；F2/R2 | E logs |
| [input.py](../../src/palbot/input.py) | 167 | 终端读入、回显收尾、历史插话合并；CLI 当前使用 | — |
| [jobs.py](../../src/palbot/jobs.py) | 744 | 旧 ShellJobs 与共享 Shell supervisor 状态、写入及停写；M1/R2 | E logs, output, task_schema, tool_context, worker_protocol, worker_shell · T task_store · L task_messages, worker_progress |
| [logs.py](../../src/palbot/logs.py) | 631 | 格式、敏感字段、关联、轮转；M2 | E sandbox · T config · L tools, turn_control |
| [media.py](../../src/palbot/media.py) | 512 | 持久/非持久媒体、hash、文本和附件双篮；F3/R1 | E session |
| [memory.py](../../src/palbot/memory.py) | 476 | MIRIX REST 与只读 Core、主动检索与被动规划 | E config, logs, turn_control |
| [memory_sync.py](../../src/palbot/memory_sync.py) | 566 | 游标恢复、导出、批量回执、remember 队列和停止 | E jobs, logs, media, memory, session, tools |
| [output.py](../../src/palbot/output.py) | 160 | 工具落盘、有界读、保留路径、异常日志 | L logs |
| [runtime.py](../../src/palbot/runtime.py) | 1026 | 装配、Inbox、回合控制、外部服务、关闭；F1/F3/F5 | E agent, compaction, config, crons, input, jobs, logs, media, memory, memory_sync, output, session, skills, stt, subagents, task_messages, task_notifications, task_store, tasks, tavily_search, tools, tts, turn_control |
| [sandbox.py](../../src/palbot/sandbox.py) | 209 | Seatbelt profile 与可访问根；真实 Mac 回归 | E output |
| [security.py](../../src/palbot/security.py) | 499 | 命令检查、敏感路径、模式优先级；保持既有边界 | — |
| [session.py](../../src/palbot/session.py) | 584 | JSONL 追加、修复、摘要/原文、只读查看；F4 | E logs, output |
| [skills.py](../../src/palbot/skills.py) | 179 | YAML frontmatter、安装、刷新与按需加载 | E logs |
| [stream.py](../../src/palbot/stream.py) | 373 | Responses 终止事件、槽位、最终输出快照 | — |
| [stt.py](../../src/palbot/stt.py) | 323 | 模型下载、片段解码、单执行器、超时与缓存；R1 | E logs · T config |
| [subagents.py](../../src/palbot/subagents.py) | 183 | 短线程、有界调度、父级结果与共享作业关闭 | E agent, jobs, logs, task_messages, task_store, tool_context, tools, turn_control |
| [task_messages.py](../../src/palbot/task_messages.py) | 366 | Inbox 状态、跨存储耐久交接、读入投影；F4 | E input, jobs, session, task_store, tool_context |
| [task_notifications.py](../../src/palbot/task_notifications.py) | 212 | 长期派工线程、停机、跟进与 run 状态 | E jobs, logs, subagents, task_store, tasks, tool_context, tools, worker_runtime |
| [task_schema.py](../../src/palbot/task_schema.py) | 139 | 五表 SQL 与版本/约束 | — |
| [task_store.py](../../src/palbot/task_store.py) | 824 | 事务、任务文档、恢复、对齐旧 schema；拒绝错误库 | E task_schema, worker_documents |
| [tasks.py](../../src/palbot/tasks.py) | 211 | 协调器、工作环境、写席与 Worker 路由 | E logs, output, task_store, tool_context, tools, worker_documents, worker_progress · T task_notifications · L worker_runtime |
| [tavily_search.py](../../src/palbot/tavily_search.py) | 165 | 同步 Web 适配器、参数、超时和关闭 | — |
| [telegram.py](../../src/palbot/telegram.py) | 1124 | 私聊授权、轮询、持久输入、出站、审批与关闭；F1 | E logs, media, output, runtime, task_messages, task_store, telegram_format, telegram_inbox, telegram_media, tools, turn_control |
| [telegram_format.py](../../src/palbot/telegram_format.py) | 41 | 短文 Markdown 转实体，长文回落 | — |
| [telegram_inbox.py](../../src/palbot/telegram_inbox.py) | 106 | 更新偏移、媒体 preparing/retry/完成与防重 | E task_store, tasks |
| [telegram_media.py](../../src/palbot/telegram_media.py) | 183 | 媒体 envelope、下载上限、真实验证、耐久文件 | E media |
| [tool_context.py](../../src/palbot/tool_context.py) | 146 | 角色、有界权限、上下文和受保护路径 | E security |
| [tools.py](../../src/palbot/tools.py) | 1746 | 工具 schema、路由、庞大 I/O 与交互全局入口；M2 | E config, crons, jobs, logs, media, output, sandbox, security, skills, tool_context, tts, turn_control · L media, output, session, tavily_search |
| [tts.py](../../src/palbot/tts.py) | 135 | 短语音合成、时长/格式、上传及降级 | E logs, output, turn_control |
| [tui.py](../../src/palbot/tui.py) | 1577 | 事件与卡片、听写、历史观察、输入与审批；F3/F5 | E config, jobs, logs, media, runtime, session, stream, stt, tools, turn_control · L telegram |
| [turn_control.py](../../src/palbot/turn_control.py) | 87 | 协作式取消、流关闭、审批等待 | — |
| [wire.py](../../src/palbot/wire.py) | 335 | 本地项过滤、原生图像/已有转写、Responses 投影 | E logs, media, session · T stt |
| [worker_documents.py](../../src/palbot/worker_documents.py) | 39 | 任务首卡与文档契约，耐久写入 | E session |
| [worker_main.py](../../src/palbot/worker_main.py) | 262 | 子进程 loop、手摇握手/RPC、模型、压缩和退出 | E agent, compaction, logs, session, tool_context, tools, turn_control, worker_progress, worker_protocol |
| [worker_progress.py](../../src/palbot/worker_progress.py) | 138 | 阶段与公开读取，保持进度证据来源 | E logs, output, task_store, tools |
| [worker_protocol.py](../../src/palbot/worker_protocol.py) | 41 | socket 行协议读写、解析与 EOF | — |
| [worker_runtime.py](../../src/palbot/worker_runtime.py) | 510 | 长期监督、进程回收、RPC、隔离工具可用性 | E jobs, logs, output, session, subagents, task_messages, task_store, tasks, tool_context, tools, turn_control, worker_progress, worker_protocol, worker_shell |
| [worker_shell.py](../../src/palbot/worker_shell.py) | 84 | 进程组存活确认和退出协调，不与模型线程共享生命周期 | E worker_protocol |

原生文件入口及动态身份另外复核。 `__main__` 的 CLI/TUI/Telegram 分流，`runtime.connect_workers` 的 `-m palbot.worker_main`，共享作业的 `-m palbot.worker_shell`，`tool_context` 角色树，`tools.TOOL_HANDLERS` 的注册，和 pyproject console script 都不等同顶部 import。

## 测试逐文件

| 文件 | 静态测试函数 | 核查的主要合同 | 源码锚点（跨文件引用） |
| --- | ---: | --- | --- |
| [__init__.py](../../tests/__init__.py) | 0 | 包占位，无收集用例 | 本文件/临时子进程 |
| [conftest.py](../../tests/conftest.py) | 0 | autouse 临时 HOME / 禁模型下载和辅助 Shell；进程启动前还需外层隔离 | jobs, stt |
| [test_agent.py](../../tests/test_agent.py) | 38 | 共享执行，工具、取消、推理重试、响应流 | agent, media, memory, sandbox, stt, tools, turn_control |
| [test_cli.py](../../tests/test_cli.py) | 9 | 兼容 CLI，假终端、输入、关闭或回显 | cli, config, runtime, tools |
| [test_compaction.py](../../tests/test_compaction.py) | 7 | 阈值、安全切点、材料和假摘要 | compaction, session, turn_control |
| [test_compaction_runtime.py](../../tests/test_compaction_runtime.py) | 11 | 秘书真实临时库，紧急和 Dream 流程 | agent, compaction, memory, runtime, session, stt, task_messages, task_store |
| [test_compaction_worker.py](../../tests/test_compaction_worker.py) | 4 | Worker 临时会话及跨班次摘要 | runtime, session, task_messages, task_store, tool_context, worker_main, worker_protocol |
| [test_config.py](../../tests/test_config.py) | 14 | 临时 TOML 与环境校验，旧键优先级 | config |
| [test_crons.py](../../tests/test_crons.py) | 6 | 假时钟，持久规则、补跑策略、Runtime 唤醒 | agent, crons, runtime, task_messages, task_schema, task_store, tasks, tool_context, tools |
| [test_entrypoint_signals.py](../../tests/test_entrypoint_signals.py) | 4 | 真实子进程信号与假 Runtime/TG；F1 缺终止通道反例 | __main__, cli, runtime, telegram, tui |
| [test_headless_config_paths.py](../../tests/test_headless_config_paths.py) | 8 | 双 HOME/cwd 与显式路径 | __main__, runtime, task_store, telegram, tools, tui |
| [test_history_viewer.py](../../tests/test_history_viewer.py) | 6 | 只读 TUI，回调替身与临时文件 | __main__, session, tui |
| [test_input.py](../../tests/test_input.py) | 12 | 队列、批合并与 tty 回显 | input |
| [test_jobs.py](../../tests/test_jobs.py) | 12 | 旧 ShellJobs 和真实 echo、TUI 通知；F5 | agent, cli, config, jobs, runtime, sandbox, session, tools, tui, turn_control |
| [test_logs.py](../../tests/test_logs.py) | 19 | 事件与 traceback、轮转、脱敏、真实临时文件 | agent, cli, config, jobs, logs, runtime, sandbox, session, tavily_search, tools, tui, turn_control |
| [test_media.py](../../tests/test_media.py) | 5 | 临时附件、mime、压缩、引用/缓存 | media |
| [test_memory.py](../../tests/test_memory.py) | 6 | 假 HTTP/Pg，Core/Graph/检索回执 | agent, config, logs, memory |
| [test_memory_passive.py](../../tests/test_memory_passive.py) | 11 | 假 planner、跳过、迟到、投影 | agent, compaction, memory, runtime, session, task_messages, task_store, tools, turn_control |
| [test_memory_sync.py](../../tests/test_memory_sync.py) | 19 | 临时 JSONL 位点、故障与异步 remember | agent, compaction, media, memory, memory_sync, runtime, session, stt, task_messages, task_store, tool_context, tools |
| [test_multimodal_dual_basket.py](../../tests/test_multimodal_dual_basket.py) | 12 | 文本和附件分开组织；含旧 step | agent, media, tui, wire |
| [test_output.py](../../tests/test_output.py) | 10 | 磁盘截断、权限、保留、分段 | agent, cli, config, output, runtime, tools, tui |
| [test_runtime.py](../../tests/test_runtime.py) | 4 | 直接构造旧 Runtime，回调、单回合/跨入口 | agent, jobs, runtime, security, session, stt, tools, tui, wire |
| [test_sandbox.py](../../tests/test_sandbox.py) | 6 | 生成 profile、路径与参数，文本规则检查 | sandbox |
| [test_sandbox_live.py](../../tests/test_sandbox_live.py) | 20 | 实际 macOS sandbox-exec，宿主能力限定 | output, sandbox, tools |
| [test_security.py](../../tests/test_security.py) | 34 | 命令拆分、权限和路径政策 | sandbox, security, tools |
| [test_session.py](../../tests/test_session.py) | 7 | 历史读写、原有文件兼容与工具配对 | session, wire |
| [test_session_compaction.py](../../tests/test_session_compaction.py) | 13 | 维护条目、恢复和原始历史 | agent, runtime, session, task_messages, task_store, tool_context, turn_control, worker_main, worker_protocol |
| [test_session_readonly.py](../../tests/test_session_readonly.py) | 7 | 只读视图、文件未变化与坏行 | config, session |
| [test_skills.py](../../tests/test_skills.py) | 8 | 扫描、验证、内置安装和 prompt 来源 | agent, cli, runtime, skills, tools, tui |
| [test_smoke.py](../../tests/test_smoke.py) | 1 | 包导入与结构最低检查 | 本文件/临时子进程 |
| [test_stream.py](../../tests/test_stream.py) | 7 | Responses 事件槽位和终止 | stream |
| [test_stream_lifecycle.py](../../tests/test_stream_lifecycle.py) | 18 | 流中断、错序、异常时落盘顺序 | agent, stream, wire |
| [test_stt.py](../../tests/test_stt.py) | 10 | 替身引擎和下载，真实模型未运行 | cli, config, media, runtime, stt, tui, wire |
| [test_subagents.py](../../tests/test_subagents.py) | 5 | 并发上限、父级结果、关闭；假模型 | runtime, task_messages, task_store, tool_context, tools |
| [test_task_scheduler.py](../../tests/test_task_scheduler.py) | 1 | 正式持久协调规则、同仓/队列调度 | task_store |
| [test_task_tool_guidance.py](../../tests/test_task_tool_guidance.py) | 5 | 工具字段、主管文案和上下文合同，部分文本快照易受文案改动 | agent, session, task_store, tasks, tool_context, tools |
| [test_telegram.py](../../tests/test_telegram.py) | 18 | 假 PTB 收发、审批、重试、入口回调 | __main__, config, logs, runtime, security, session, task_messages, task_store, telegram, tools, tui |
| [test_telegram_durable_inbox.py](../../tests/test_telegram_durable_inbox.py) | 2 | 真实临时 SQLite、offset、防重、媒体阶段 | media, telegram_media |
| [test_telegram_format.py](../../tests/test_telegram_format.py) | 7 | Markdown 转实体、长度边界 | telegram_format |
| [test_telegram_media.py](../../tests/test_telegram_media.py) | 6 | 媒体入站、保存、STT 接线，外部下载替身 | media, runtime, session, telegram, telegram_media, tools, tui |
| [test_tools.py](../../tests/test_tools.py) | 30 | 工具功能、权限、程序输出和历史 | agent, skills, task_store, tasks, tools, turn_control |
| [test_tools_multimodal.py](../../tests/test_tools_multimodal.py) | 5 | 文件工具双篮、媒体落盘以及权限合同 | media, session, tools, wire |
| [test_tts.py](../../tests/test_tts.py) | 6 | 生成音频、假模型/假上传及错误路径 | agent, config, runtime, tool_context, tools, tts, turn_control |
| [test_tui.py](../../tests/test_tui.py) | 25 | Textual 组件、原交互、状态和卡片 | __main__, agent, input, runtime, sandbox, session, stream, tools, tui, turn_control |
| [test_tui_approval.py](../../tests/test_tui_approval.py) | 7 | TUI 交互与审批取消、临时环境 | security, tools, tui, turn_control |
| [test_tui_dictation.py](../../tests/test_tui_dictation.py) | 8 | 真 UI + 假麦克风，语音插入和退出 | tui |
| [test_turn_control.py](../../tests/test_turn_control.py) | 3 | 取消、等待和流关闭合同 | turn_control |
| [test_user_file.py](../../tests/test_user_file.py) | 6 | 文件投递边界、失败回复和快照 | agent, runtime, session, telegram, tools, tui |
| [test_user_message.py](../../tests/test_user_message.py) | 4 | 中途正文与历史不重复 | agent, cli, runtime, session, tools, tui, turn_control |
| [test_v1_entrypoints.py](../../tests/test_v1_entrypoints.py) | 9 | 生产装配与假 TG，输出/审批/送达重试 | __main__, jobs, runtime, session, task_messages, task_schema, task_store, tasks, telegram, telegram_inbox, tui, worker_shell |
| [test_v1_inbox.py](../../tests/test_v1_inbox.py) | 4 | 新持久输入读写、认领、中断、去重 | session, task_messages, task_store |
| [test_v1_jobs.py](../../tests/test_v1_jobs.py) | 7 | 新共享进程管理，实际临时 Shell 与回收 | jobs, task_messages, task_store, tool_context, tools, worker_shell |
| [test_v1_runtime.py](../../tests/test_v1_runtime.py) | 7 | V1 生产合流、用户输入、通知与记忆，临时账本 | agent, memory, runtime, session, task_messages, task_store |
| [test_v1_store.py](../../tests/test_v1_store.py) | 26 | SQLite schema、迁移、状态恢复和持久事务 | agent, task_messages, task_schema, task_store, tasks, tool_context |
| [test_v1_worker.py](../../tests/test_v1_worker.py) | 19 | 实际 Worker 子进程 RPC、停止、续班和终止落盘 | agent, logs, runtime, session, task_messages, task_store, tools, worker_main, worker_runtime, worker_shell |
| [test_v1_workflow.py](../../tests/test_v1_workflow.py) | 2 | 生产端到端假渠道/模型、真实本地账本/进程 | logs, runtime, session, worker_shell |
| [test_web_fetch.py](../../tests/test_web_fetch.py) | 18 | SDK/HTTP 替身、工具边界及兼容 Runtime 构造 | agent, output, runtime, security, tavily_search, tools, turn_control |
| [test_web_search.py](../../tests/test_web_search.py) | 18 | Tavily 替身、注入和错误封装 | agent, output, runtime, security, tavily_search, tools, turn_control |
| [test_wire.py](../../tests/test_wire.py) | 11 | 协议投影、内部字段/旧记录与缓存 | agent, session, wire |
| [test_wire_multimodal.py](../../tests/test_wire_multimodal.py) | 4 | 图像水合和音频投影契约 | media, wire |
| [test_worker_jobs.py](../../tests/test_worker_jobs.py) | 1 | Worker 归属的真实临时 Shell、组和停写 | jobs |
| [test_worker_process.py](../../tests/test_worker_process.py) | 1 | 真实临时子进程与环境/RPC 停止 | worker_protocol |
| [test_worker_progress.py](../../tests/test_worker_progress.py) | 2 | 公开进度裁剪、有界读取和证据 | worker_progress |
| [test_worker_sandbox.py](../../tests/test_worker_sandbox.py) | 3 | 固定工作环境、权限与沙箱合约 | agent, tool_context, tools |
| [test_worker_tools.py](../../tests/test_worker_tools.py) | 3 | 工作目录、工具白名单、文件与状态合同 | agent, tool_context, tools |

## 工程文件、配置、脚本和包资产

| 文件 | 行数 | 审查点 |
| --- | ---: | --- |
| [.env.example](../../.env.example) | 16 | 六个允许的身份或密钥名，仅样例，和 load_environment 对照 |
| [.gitignore](../../.gitignore) | 13 | .venv、.env、本地数据、缓存和构建结果 |
| [.python-version](../../.python-version) | 1 | 固定 3.11，README 最小安装入口 |
| [AGENTS.md](../../AGENTS.md) | 96 | 规范索引及版本化决定/卡片，当前有效 |
| [README.md](../../README.md) | 84 | 第一次上手、各入口和故障说明，和代码入口对照 |
| [STATE.md](../../STATE.md) | 259 | 当前阶段及任务状态；M4 历史路线混排 |
| [config.example.toml](../../config.example.toml) | 33 | TOML 允许键、默认值、可选功能和密钥分离 |
| [pyproject.toml](../../pyproject.toml) | 43 | 发布元数据、14 个运行依赖、uv_build、pytest/Ruff |
| [uv.lock](../../uv.lock) | 1763 | 55 条分布记录、直接传递关系、包版本和分辨环境 |
| [check_tasks.py](../../scripts/check_tasks.py) | 207 | 119 卡和 STATE，依赖、单 doing、标准字段 |
| [probe_responses_stream.py](../../scripts/probe_responses_stream.py) | 198 | 需密钥的实时 Responses 观测工具，未运行 |
| [test_background_workflow.sh](../../scripts/test_background_workflow.sh) | 87 | 离线全量夹具、临时 HOME 与进程见证，已运行 |
| [verify_live_flow.py](../../scripts/verify_live_flow.py) | 88 | 联机模型诊断脚本，与隔离命令区分，未运行 |
| [secretary_compaction.md](../../src/palbot/prompts/secretary_compaction.md) | 11 | 秘书摘要材料，历史当数据，核压缩共享装配 |
| [secretary_memory.md](../../src/palbot/prompts/secretary_memory.md) | 14 | 检索/记忆的秘书指引，开关变化依配置 |
| [worker_compaction.md](../../src/palbot/prompts/worker_compaction.md) | 9 | Worker 接班摘要合同，材料而非再执行任务 |
| [SKILL.md](../../src/palbot/builtin_skills/skill-creator/SKILL.md) | 42 | frontmatter、内置安装、按需加载，wheel 内存在，发布前核授权出处 |
| [org.palbot.telegram.plist.example](../deployment/org.palbot.telegram.plist.example) | 25 | RunAtLoad/绝对参数、无 KeepAlive，只解析模板 |

## 文档逐文件

相对链接数按简易 Markdown 文本提取，仅核对文件存在性。候选栏包括部分正则、代码片段与工作区外链接，只用于定位人工复核，不能当成正式断链报告。标题用于定位，状态由卡 frontmatter 与 STATE 校验。历史行不宣布其中每个历史功能仍然现行。

| 文件 | 标题或任务名 | 生命周期 | 行数 | 相对链接 / 候选 |
| --- | --- | --- | ---: | ---: |
| [PalBot-Secretary-Worker-V1-Backend-Design-r2.md](../PalBot-Secretary-Worker-V1-Backend-Design-r2.md) | PalBot 后端架构重构设计：Secretary、长期 Worker 与统一运行时 | 设计或历史研究 | 1210 | 0 / 0 |
| [PalBot-Worker-Workspace-and-Secretary-Control-Design.md](../PalBot-Worker-Workspace-and-Secretary-Control-Design.md) | Worker 工作环境与秘书主管能力设计 | 设计或历史研究 | 454 | 18 / 0 |
| [001-使用OpenAI-Responses-API.md](../decisions/001-使用OpenAI-Responses-API.md) | 001 使用 OpenAI Responses API | 版本化决定 | 55 | 0 / 0 |
| [002-自己写loop-Pi只作参考.md](../decisions/002-自己写loop-Pi只作参考.md) | 002 自己写 agent loop，Pi 只作参考 | 版本化决定 | 26 | 0 / 0 |
| [003-权限控制与安全体系.md](../decisions/003-权限控制与安全体系.md) | 003 权限控制与安全分级体系 | 版本化决定 | 75 | 7 / 0 |
| [004-多模态存储与Responses-API图片音频设计.md](../decisions/004-多模态存储与Responses-API图片音频设计.md) | 004 多模态存储与 Responses API 图片音频设计 | 版本化决定 | 50 | 1 / 0 |
| [005-当前回合的协作式中断.md](../decisions/005-当前回合的协作式中断.md) | 005 当前回合的协作式中断 | 版本化决定 | 27 | 2 / 0 |
| [006-shell环境与工具输出隐藏.md](../decisions/006-shell环境与工具输出隐藏.md) | 006 Shell 环境与工具输出隐藏 | 版本化决定 | 29 | 2 / 0 |
| [007-Seatbelt沙箱路径策略.md](../decisions/007-Seatbelt沙箱路径策略.md) | 007 Seatbelt 沙箱路径策略 | 版本化决定 | 39 | 4 / 0 |
| [008-系统证书与敏感路径.md](../decisions/008-系统证书与敏感路径.md) | 008 系统证书与敏感路径 | 版本化决定 | 19 | 3 / 0 |
| [009-Shell复合命令审批.md](../decisions/009-Shell复合命令审批.md) | 009 Shell 复合命令与审批规则 | 版本化决定 | 29 | 6 / 0 |
| [010-审批记忆按项目持久化.md](../decisions/010-审批记忆按项目持久化.md) | 010 审批记忆按项目持久化 | 版本化决定 | 25 | 4 / 0 |
| [011-审批记忆只记完整命令且仅本会话.md](../decisions/011-审批记忆只记完整命令且仅本会话.md) | 011 审批记忆只记完整命令且仅本会话 | 版本化决定 | 11 | 2 / 0 |
| [012-TUI外部文本按字面渲染.md](../decisions/012-TUI外部文本按字面渲染.md) | 012 TUI 外部文本按字面渲染 | 版本化决定 | 8 | 1 / 0 |
| [013-依赖目录中的证书包.md](../decisions/013-依赖目录中的证书包.md) | 013 依赖目录中的证书包 | 版本化决定 | 11 | 3 / 0 |
| [014-git-branch只读参数白名单.md](../decisions/014-git-branch只读参数白名单.md) | 014 git branch 只读参数白名单 | 版本化决定 | 9 | 2 / 0 |
| [015-日志系统.md](../decisions/015-日志系统.md) | 015 日志系统 | 版本化决定 | 20 | 4 / 0 |
| [016-配置文件与密钥分离.md](../decisions/016-配置文件与密钥分离.md) | 016 配置文件与密钥分离 | 版本化决定 | 40 | 1 / 0 |
| [017-default下写私有路径需审批.md](../decisions/017-default下写私有路径需审批.md) | 017 default 下写启动脚本和会话目录需审批 | 版本化决定 | 28 | 3 / 0 |
| [018-拆不开的命令按边界检查底线.md](../decisions/018-拆不开的命令按边界检查底线.md) | 018 拆不开的命令按边界检查安全底线 | 版本化决定 | 26 | 2 / 0 |
| [019-后台shell任务第一版.md](../decisions/019-后台shell任务第一版.md) | 019 后台 shell 任务第一版 | 版本化决定 | 41 | 3 / 0 |
| [020-长工具输出落盘与分段读取.md](../decisions/020-长工具输出落盘与分段读取.md) | 020 长工具输出：开头加结尾预览、全文落盘、read_file 分段读 | 版本化决定 | 42 | 1 / 0 |
| [021-Skills第一版.md](../decisions/021-Skills第一版.md) | 021 Skills 第一版：用户级目录、read_file 按需加载、只内置 skill-creator | 版本化决定 | 52 | 2 / 0 |
| [022-音频本地转写.md](../decisions/022-音频本地转写.md) | 022 音频本地转写 | 版本化决定 | 22 | 2 / 0 |
| [023-TUI按钮语音听写.md](../decisions/023-TUI按钮语音听写.md) | 023 TUI 按钮语音听写 | 版本化决定 | 32 | 1 / 0 |
| [024-单后端多入口与Telegram私聊.md](../decisions/024-单后端多入口与Telegram私聊.md) | 024 单后端多入口与 Telegram 私聊 | 版本化决定 | 44 | 2 / 0 |
| [025-回合中途正文工具不复制历史消息.md](../decisions/025-回合中途正文工具不复制历史消息.md) | 025 回合中途正文工具不复制历史消息 | 版本化决定 | 35 | 3 / 0 |
| [026-用户消息记录时间前缀.md](../decisions/026-用户消息记录时间前缀.md) | 026 用户消息记录时间前缀 | 版本化决定 | 31 | 0 / 0 |
| [027-工具调用日志增强.md](../decisions/027-工具调用日志增强.md) | 027 工具调用日志增强 | 版本化决定 | 52 | 4 / 0 |
| [028-默认不限制模型工具循环轮数.md](../decisions/028-默认不限制模型工具循环轮数.md) | 028 默认不限制模型工具循环轮数 | 版本化决定 | 34 | 2 / 0 |
| [029-Telegram独立入口的退出信号.md](../decisions/029-Telegram独立入口的退出信号.md) | 029 Telegram 独立入口的退出信号 | 版本化决定 | 32 | 2 / 0 |
| [030-任务账本与稳定Worker绑定.md](../decisions/030-任务账本与稳定Worker绑定.md) | 030 任务账本与稳定Worker绑定 | 版本化决定 | 49 | 6 / 0 |
| [031-后台消息交接与版本化成果.md](../decisions/031-后台消息交接与版本化成果.md) | 031 后台消息交接与版本化成果 | 版本化决定 | 61 | 7 / 0 |
| [032-Worker角色能力与审批作用域.md](../decisions/032-Worker角色能力与审批作用域.md) | 032 Worker角色能力与审批作用域 | 版本化决定 | 57 | 8 / 0 |
| [033-受控Worker执行与停止.md](../decisions/033-受控Worker执行与停止.md) | 033 受控Worker执行与停止 | 版本化决定 | 83 | 11 / 0 |
| [034-后台汇报由秘书路由Telegram.md](../decisions/034-后台汇报由秘书路由Telegram.md) | 034 后台汇报由秘书路由Telegram | 版本化决定 | 69 | 11 / 0 |
| [035-常驻部署仅可选且配置来源显式.md](../decisions/035-常驻部署仅可选且配置来源显式.md) | 035 常驻部署仅可选且配置来源显式 | 版本化决定 | 40 | 7 / 0 |
| [036-后台交代续做与可靠交接收口.md](../decisions/036-后台交代续做与可靠交接收口.md) | 036 后台交代续做与可靠交接收口 | 版本化决定 | 37 | 5 / 1 |
| [037-Worker-Shell默认隔离策略待确认.md](../decisions/037-Worker-Shell默认隔离策略待确认.md) | 037 Worker Shell默认隔离策略待确认 | 版本化决定 | 34 | 4 / 0 |
| [038-Worker默认Turbo且不额外启用沙箱.md](../decisions/038-Worker默认Turbo且不额外启用沙箱.md) | 038 Worker默认Turbo且不额外启用沙箱 | 版本化决定 | 45 | 11 / 1 |
| [039-R2五表与统一Agent-Inbox.md](../decisions/039-R2五表与统一Agent-Inbox.md) | 039 R2 五表与统一 Agent Inbox | 版本化决定 | 14 | 8 / 0 |
| [040-Worker工作环境与秘书主管控制.md](../decisions/040-Worker工作环境与秘书主管控制.md) | 040 Worker工作环境与秘书主管控制 | 版本化决定 | 34 | 7 / 0 |
| [041-秘书工作环境需求溯源与精简.md](../decisions/041-秘书工作环境需求溯源与精简.md) | 041 秘书工作环境需求溯源与精简 | 版本化决定 | 31 | 3 / 0 |
| [042-新环境三份启动正文必需.md](../decisions/042-新环境三份启动正文必需.md) | 042 新环境三份启动正文必需 | 版本化决定 | 48 | 5 / 0 |
| [043-后台任务改名开工通知工人网页与近况一览.md](../decisions/043-后台任务改名开工通知工人网页与近况一览.md) | 043 后台任务改名、开工通知、工人网页与近况一览 | 版本化决定 | 69 | 11 / 0 |
| [044-上下文压缩与空闲Dream.md](../decisions/044-上下文压缩与空闲Dream.md) | 044 上下文压缩与空闲 Dream | 版本化决定 | 133 | 7 / 0 |
| [045-秘书长期记忆接入MIRIX.md](../decisions/045-秘书长期记忆接入MIRIX.md) | 决定 045：秘书长期记忆接入 MIRIX V1 | 版本化决定 | 31 | 3 / 0 |
| [046-日志V2与运行关联.md](../decisions/046-日志V2与运行关联.md) | 046 日志 V2 与运行关联 | 版本化决定 | 14 | 2 / 0 |
| [047-显式记忆与按需被动召回.md](../decisions/047-显式记忆与按需被动召回.md) | 047 显式记忆与按需被动召回 | 版本化决定 | 21 | 2 / 0 |
| [048-Telegram原生Commentary展示.md](../decisions/048-Telegram原生Commentary展示.md) | 048 Telegram 原生 Commentary 展示 | 版本化决定 | 16 | 2 / 0 |
| [README.md](../decisions/README.md) | 技术决定（Decision Records） | 决策索引 | 74 | 37 / 0 |
| [mirix-local.md](../deployment/mirix-local.md) | MIRIX 本机部署与 PalBot 接入 | 使用或维护入口 | 71 | 5 / 0 |
| [telegram-headless.md](../deployment/telegram-headless.md) | Telegram 无界面运行与可选 LaunchAgent | 使用或维护入口 | 39 | 3 / 0 |
| [01-response-stream-demuxer.md](../guide/01-response-stream-demuxer.md) | 专题一：Responses API 流式事件解复用与装配引擎 | 使用或维护入口 | 285 | 20 / 0 |
| [02-turn-atomicity-wire.md](../guide/02-turn-atomicity-wire.md) | 专题二：通信协议清洗与回合提交边界 | 使用或维护入口 | 329 | 15 / 0 |
| [03-async-input-steer.md](../guide/03-async-input-steer.md) | 专题三：多线程异步输入与中途插话控制流（Async Steer & Input Queue） | 使用或维护入口 | 258 | 14 / 0 |
| [04-session-self-healing.md](../guide/04-session-self-healing.md) | 专题四：单窗口持久化、未配对调用修复与崩溃自愈（Session Resilience & Append-Only JSONL） | 使用或维护入口 | 254 | 11 / 0 |
| [05-security-and-permissions.md](../guide/05-security-and-permissions.md) | 专题五：工具审批、工作区沙箱与密钥保护 | 使用或维护入口 | 139 | 29 / 0 |
| [06-background-workflow.md](../guide/06-background-workflow.md) | 后台任务与入口 | 使用或维护入口 | 38 | 0 / 0 |
| [README.md](../guide/README.md) | PalBot 官方技术专论与底层能力手册（PalBot Guide） | 使用或维护入口 | 29 | 24 / 0 |
| [README.md](README.md) | 调研笔记 | 研究索引 | 38 | 36 / 0 |
| [agent-memory-references.md](agent-memory-references.md) | 记忆系统与上下文压缩：参考备忘（尚未建卡） | 设计或历史研究 | 38 | 0 / 0 |
| [agent-permissions-and-security.md](agent-permissions-and-security.md) | AI Agent 权限控制与安全体系深度调研与设计决策 | 设计或历史研究 | 122 | 7 / 0 |
| [context-compaction-oss-audit-20261126.md](context-compaction-oss-audit-20261126.md) | OSS 上下文窗口压缩（Context Compaction）深度调研（2026-11-26） | 设计或历史研究 | 253 | 1 / 0 |
| [context-compaction-v1-review-20261127.md](context-compaction-v1-review-20261127.md) | PalBot 上下文压缩 V1 评审 | 设计或历史研究 | 64 | 26 / 0 |
| [context-compaction-v1.md](context-compaction-v1.md) | PalBot 上下文压缩 V1：OSS 对照与证据 | 设计或历史研究 | 84 | 4 / 0 |
| [memory-and-compaction-oss-audit-20261126.md](memory-and-compaction-oss-audit-20261126.md) | 记忆与上下文压缩：oss-ref 与公开资料调研（2026-11-26） | 设计或历史研究 | 601 | 1 / 0 |
| [memory-systems-audit-20261126.md](memory-systems-audit-20261126.md) | 代表性记忆方法补调研（2026-11-26） | 设计或历史研究 | 237 | 2 / 0 |
| [multimodal-agent-design.md](multimodal-agent-design.md) | 多模态能力（图片、音频、视频）调研与系统架构设计 | 设计或历史研究 | 229 | 0 / 0 |
| [oss-stop-and-background-work.md](oss-stop-and-background-work.md) | 开源项目如何停止当前工作和后台任务 | 设计或历史研究 | 144 | 2 / 0 |
| [palbot-background-implementation-roadmap.md](palbot-background-implementation-roadmap.md) | 后台任务完整实施路线与验收映射 | 设计或历史研究 | 53 | 111 / 51 |
| [palbot-interaction-followup-2026-11-29.md](palbot-interaction-followup-2026-11-29.md) | PalBot 真实使用反馈：显式记忆、按需召回与 Commentary | 设计或历史研究 | 19 | 11 / 0 |
| [palbot-mirix-memory-v1-independent-review.md](palbot-mirix-memory-v1-independent-review.md) | PalBot 长期记忆接入 · 独立设计审查 | 设计或历史研究 | 120 | 33 / 0 |
| [palbot-mirix-memory-v1-r1.md](palbot-mirix-memory-v1-r1.md) | PalBot · MIRIX 长期记忆接入 V1 设计草案 | 设计或历史研究 | 373 | 0 / 0 |
| [palbot-mirix-memory-v1-review-resolution.md](palbot-mirix-memory-v1-review-resolution.md) | PalBot MIRIX V1 · 第一轮独立审查收口 | 设计或历史研究 | 26 | 4 / 0 |
| [palbot-mirix-memory-v1-review.md](palbot-mirix-memory-v1-review.md) | PalBot 长期记忆接入 · 独立设计审查任务说明 | 设计或历史研究 | 98 | 0 / 0 |
| [palbot-mirix-memory-v1-validation.md](palbot-mirix-memory-v1-validation.md) | PalBot MIRIX V1 本机验收 | 设计或历史研究 | 41 | 3 / 0 |
| [palbot-mirix-memory-v1.md](palbot-mirix-memory-v1.md) | PalBot · MIRIX 长期记忆接入 V1 接入设计（审查修订 r2） | 设计或历史研究 | 382 | 0 / 0 |
| [palbot-observability-v2-audit.md](palbot-observability-v2-audit.md) | PalBot 运行日志 V2：全项目巡检与轻量改进建议（待讨论） | 设计或历史研究 | 75 | 1 / 0 |
| [palbot-observability-v2-design.md](palbot-observability-v2-design.md) | PalBot 日志 V2 设计方案 | 设计或历史研究 | 83 | 8 / 0 |
| [palbot-observability-v2-independent-review.md](palbot-observability-v2-independent-review.md) | PalBot 日志 V2 独立审查 | 设计或历史研究 | 95 | 51 / 0 |
| [palbot-secretary-and-workers-design.md](palbot-secretary-and-workers-design.md) | PalBot 前台秘书与后台 Worker：设计草案 | 设计或历史研究 | 331 | 11 / 0 |
| [palbot-v1-engineering-audit-scope.md](palbot-v1-engineering-audit-scope.md) | PalBot V1 工程体检 · 初始扫描与审查范围 | 本轮审查输入 | 33 | 5 / 0 |
| [pi-agent-loop.md](pi-agent-loop.md) | Pi agent harness 调研笔记（给 PalBot 的设计参考） | 设计或历史研究 | 248 | 5 / 0 |
| [responses-stream-termination.md](responses-stream-termination.md) | Responses 流终止、拒答与中断：参考实现及证据 | 设计或历史研究 | 39 | 1 / 0 |
| [session-write-timing.md](session-write-timing.md) | 成熟 Agent 何时把对话写盘（调研于 2026-11-05，浅克隆 commit 见下） | 设计或历史研究 | 39 | 0 / 0 |
| [single-window-persistence.md](single-window-persistence.md) | 单窗口个人 Agent 的对话持久化设计笔记（给 PalBot） | 设计或历史研究 | 405 | 1 / 0 |
| [skills-builtin.md](skills-builtin.md) | PalBot 调研：各开源 Agent 的内置 / 随包 Skill | 设计或历史研究 | 310 | 0 / 0 |
| [skills-loading.md](skills-loading.md) | PalBot Skills 调研：开源 Agent 如何实现 Agent Skills（SKILL.md） | 设计或历史研究 | 196 | 1 / 1 |
| [stt-local.md](stt-local.md) | 本地语音转写（STT）：候选模型实测与 sherpa-onnx Qwen3-ASR 证据 | 设计或历史研究 | 56 | 1 / 0 |
| [task-032-interruptibility.md](task-032-interruptibility.md) | task-032：中断边界与本机 SDK 验证 | 设计或历史研究 | 185 | 7 / 0 |
| [task-033-secret-handling.md](task-033-secret-handling.md) | task-033 调研：环境变量和工具输出中的密钥 | 设计或历史研究 | 261 | 3 / 0 |
| [task-034-seatbelt.md](task-034-seatbelt.md) | task-034 调研：macOS Seatbelt 规则与路径重叠 | 设计或历史研究 | 225 | 4 / 1 |
| [task-035-shell-permissions.md](task-035-shell-permissions.md) | task-035 调研：复合命令与权限审批 | 设计或历史研究 | 87 | 6 / 0 |
| [task-036-approval-memory.md](task-036-approval-memory.md) | task-036 调研：按项目记住审批 | 设计或历史研究 | 45 | 3 / 0 |
| [task-037-textual-markup.md](task-037-textual-markup.md) | task-037 Textual 的纯文本渲染 | 设计或历史研究 | 9 | 0 / 0 |
| [task-038-session-approvals.md](task-038-session-approvals.md) | task-038 本会话精确审批 | 设计或历史研究 | 9 | 2 / 0 |
| [task-044-logging.md](task-044-logging.md) | PalBot 日志系统：现状、reasoning_stale 与方案（供讨论） | 设计或历史研究 | 200 | 2 / 0 |
| [task-067-foreground-secretary-and-workers.md](task-067-foreground-secretary-and-workers.md) | 前台秘书可交互、后台任务与子 Agent：调研（task-067） | 设计或历史研究 | 1340 | 26 / 0 |
| [task-067-oss-control-flows.md](task-067-oss-control-flows.md) | 前台秘书、后台 worker 与恢复：四个 OSS 的控制流程核查 | 设计或历史研究 | 1530 | 18 / 18 |
| [task-069-telegram-shutdown-signals.md](task-069-telegram-shutdown-signals.md) | task-069：Telegram 独立入口退出信号的窄范围证据 | 设计或历史研究 | 43 | 3 / 0 |
| [tavily-web-search.md](tavily-web-search.md) | Tavily 官方 SDK 与功能边界（2026-11-16） | 设计或历史研究 | 46 | 1 / 0 |
| [telegram-single-session-entrances.md](telegram-single-session-entrances.md) | Telegram 单主会话、多入口接入调研 | 设计或历史研究 | 114 | 0 / 0 |
| [task-001.md](../tasks/task-001.md) | 项目骨架：uv、src/palbot 包结构、pytest、.env.example | done，任务记录 | 134 | 0 / 0 |
| [task-002.md](../tasks/task-002.md) | 简化为最小 agent loop：4 个源文件 + 3 个小测试 | done，任务记录 | 400 | 1 / 0 |
| [task-003.md](../tasks/task-003.md) | 修复中转站下加密推理回传导致的 400 | done，任务记录 | 56 | 0 / 0 |
| [task-004.md](../tasks/task-004.md) | 打印每次请求的提示词缓存命中 | done，任务记录 | 53 | 0 / 0 |
| [task-005.md](../tasks/task-005.md) | 单窗口对话历史持久化 + API 报错不崩 | done，任务记录 | 68 | 0 / 0 |
| [task-006.md](../tasks/task-006.md) | Ctrl+C 只中断当前回合 + edit_file 工具 | done，任务记录 | 60 | 0 / 0 |
| [task-007.md](../tasks/task-007.md) | 来一条写一条：每条历史项产生时立即落盘 | done，任务记录 | 65 | 0 / 0 |
| [task-008.md](../tasks/task-008.md) | 模型中途说的话（commentary）及时显示给用户 | done，任务记录 | 73 | 0 / 0 |
| [task-009.md](../tasks/task-009.md) | 回传推理 + 固定 prompt_cache_key | done，任务记录 | 117 | 0 / 0 |
| [task-010.md](../tasks/task-010.md) | 流式输出 + 中断处理 | done，任务记录 | 171 | 0 / 0 |
| [task-011.md](../tasks/task-011.md) | 用户插话：在回合边界插入用户消息 | done，任务记录 | 70 | 0 / 0 |
| [task-012.md](../tasks/task-012.md) | 后台线程读输入，忙的时候也能打字插话 | done，任务记录 | 69 | 0 / 0 |
| [task-013.md](../tasks/task-013.md) | 回合级原子落盘、消息 ID 剥离与流装配模块抽离 | done，任务记录 | 91 | 0 / 0 |
| [task-014.md](../tasks/task-014.md) | 流事件 output_index 槽位解复用与架构细粒度解耦 | done，任务记录 | 90 | 0 / 0 |
| [task-015.md](../tasks/task-015.md) | 工作区沙箱限制与通配符分级权限控制（含 macOS 原生 Seatbelt） | done，任务记录 | 95 | 0 / 0 |
| [task-016.md](../tasks/task-016.md) | 逐字流式显示推理摘要与终端平滑过渡 | done，任务记录 | 97 | 0 / 0 |
| [task-017.md](../tasks/task-017.md) | 基于活跃槽位锁与异槽缓冲的终端流式防交错渲染 | done，任务记录 | 100 | 0 / 0 |
| [task-018.md](../tasks/task-018.md) | 终端输入回显隔离与防光标跳动 | done，任务记录 | 117 | 0 / 0 |
| [task-019.md](../tasks/task-019.md) | 多条排队插话原子合并与对话轮次规范化 | done，任务记录 | 99 | 0 / 0 |
| [task-020.md](../tasks/task-020.md) | 基于 Textual 构建现代终端双视口 TUI | done，任务记录 | 130 | 0 / 0 |
| [task-021.md](../tasks/task-021.md) | TUI 提示词缓存命中显示与轻量用量感知 | done，任务记录 | 65 | 0 / 0 |
| [task-022.md](../tasks/task-022.md) | TUI 前端美化与输入历史回溯 | done，任务记录 | 106 | 0 / 0 |
| [task-023.md](../tasks/task-023.md) | TUI 极客陪伴灵动风格升级与主标识统一 | done，任务记录 | 105 | 0 / 0 |
| [task-024.md](../tasks/task-024.md) | 修复 TUI 历史会话结构化 Content 解析与完整内容恢复 | done，任务记录 | 93 | 0 / 0 |
| [task-025.md](../tasks/task-025.md) | 多模态基础：MediaStore 资产管理与 Responses API 图片音频交互 | done，任务记录 | 134 | 0 / 0 |
| [task-026.md](../tasks/task-026.md) | TUI 交互式审批弹窗接入、/mode 动态权限与 /sandbox 沙箱开关 | done，任务记录 | 92 | 0 / 0 |
| [task-027.md](../tasks/task-027.md) | 支持 Agent 自主读取本地多模态文件与 Tool Result 视觉回传 | done，任务记录 | 97 | 0 / 0 |
| [task-028.md](../tasks/task-028.md) | 全面重构权限系统：全工具统一模式匹配、全局沙箱屏障与优雅解耦 | done，任务记录 | 111 | 1 / 0 |
| [task-029.md](../tasks/task-029.md) | 多模态双篮子架构：UI 附件解耦、Codex 风格元数据包络与直发大模型 | done，任务记录 | 92 | 0 / 0 |
| [task-030.md](../tasks/task-030.md) | TUI 渲染引擎重构：卡片生命周期密封、富文本防穿透与流式解耦优化 | done，任务记录 | 115 | 1 / 1 |
| [task-031.md](../tasks/task-031.md) | 流中断语义修正与流内错误事件、refusal 处理 | done，任务记录 | 188 | 1 / 0 |
| [task-032.md](../tasks/task-032.md) | 协作式中断：Ctrl+C 真正停住回合（取消令牌与界面解耦） | done，任务记录 | 191 | 5 / 0 |
| [task-033.md](../tasks/task-033.md) | Shell 可用的环境变量与工具输出隐藏 | done，任务记录 | 65 | 3 / 0 |
| [task-034.md](../tasks/task-034.md) | Seatbelt 沙箱按 nanobot 重写（本土化：~/.palbot 屏蔽、工具链只读路径可配置、内核拒读敏感文件） | done，任务记录 | 160 | 5 / 0 |
| [task-035.md](../tasks/task-035.md) | default 模式 Shell 审批：参考 OpenCode 逐段判断、危险参数审批、弹窗原样显示 | done，任务记录 | 147 | 4 / 0 |
| [task-036.md](../tasks/task-036.md) | 「记住」按 OpenCode 重做：按项目持久化、逐段查记忆、弹窗显示将记住的规则 | done，任务记录 | 211 | 3 / 0 |
| [task-037.md](../tasks/task-037.md) | TUI 卡片不再把外部文本当 markup 解析（修复 MarkupError 崩溃） | done，任务记录 | 97 | 2 / 0 |
| [task-038.md](../tasks/task-038.md) | 「记住」改为只记完整命令、只在本会话有效（删除前缀规则与持久化）；敏感路径不分大小写 | done，任务记录 | 97 | 1 / 0 |
| [task-039.md](../tasks/task-039.md) | 沙箱里第三方库自带的 CA 证书不再被误挡（.venv、site-packages、.cache 下的 .pem） | done，任务记录 | 113 | 3 / 0 |
| [task-040.md](../tasks/task-040.md) | git branch 改为只读参数白名单（修复长参数缩写绕过危险参数例外） | done，任务记录 | 96 | 1 / 0 |
| [task-041.md](../tasks/task-041.md) | 文档整批更新（guide/05 重写、testing、STATE 路线图、README、guide 与 research 索引、已完成卡追加备注） | done，任务记录 | 159 | 2 / 1 |
| [task-042.md](../tasks/task-042.md) | 待讨论事项汇总（备忘卡：日志、输出隐藏长度下限、/permissions、插话附件、全局状态等） | todo，任务记录 | 114 | 12 / 0 |
| [task-043.md](../tasks/task-043.md) | 037/038 的小尾巴：附件文件名、顶栏路径不再当 markup 解析；shell 侧 .env.example 豁免不分大小写 | done，任务记录 | 116 | 2 / 0 |
| [task-044.md](../tasks/task-044.md) | 日志系统第一版（标准库 logging 轮转文本文件，记录关键运行事件） | done，任务记录 | 97 | 4 / 0 |
| [task-045.md](../tasks/task-045.md) | 普通配置改由 ~/.palbot/config.toml 提供，.env 只放密钥和身份 | done，任务记录 | 117 | 2 / 0 |
| [task-046.md](../tasks/task-046.md) | 插话把附件一起交给模型 | done，任务记录 | 63 | 2 / 0 |
| [task-047.md](../tasks/task-047.md) | default 下改启动脚本和会话文件先审批 | done，任务记录 | 63 | 5 / 0 |
| [task-048.md](../tasks/task-048.md) | 拆不开的命令也按边界检查安全底线 | done，任务记录 | 74 | 4 / 0 |
| [task-049.md](../tasks/task-049.md) | 删除 /permissions 别名和多余的 workspace_dir 参数 | done，任务记录 | 57 | 1 / 0 |
| [task-050.md](../tasks/task-050.md) | 后台 shell 任务第一版：10 秒转后台、完成通知、内存任务表 | done，任务记录 | 122 | 3 / 0 |
| [task-051.md](../tasks/task-051.md) | 长工具输出落盘与 read_file 分段读，并收尾 task-050 审查问题 | done，任务记录 | 123 | 1 / 0 |
| [task-052.md](../tasks/task-052.md) | Skills 第一版：扫描 ~/.palbot/skills、系统提示列清单、read_file 按需加载、内置 skill-creator | done，任务记录 | 148 | 3 / 0 |
| [task-053.md](../tasks/task-053.md) | 临时文件放进工作区 .palbot/tmp：系统提示告知路径、沙箱 TMPDIR 指向它、启动清理过期文件 | done，任务记录 | 89 | 0 / 0 |
| [task-054.md](../tasks/task-054.md) | 音频一律本地转写成文字再发给模型（sherpa-onnx Qwen3-ASR），修复音频让会话每轮 400 | done，任务记录 | 218 | 3 / 0 |
| [task-055.md](../tasks/task-055.md) | TUI 粘贴媒体路径自动暂存附件，点 × 后状态栏与待发列表同步 | done，任务记录 | 103 | 2 / 0 |
| [task-056.md](../tasks/task-056.md) | TUI 按钮语音听写：录音转写插入输入框，不自动发送 | done，任务记录 | 117 | 5 / 0 |
| [task-057.md](../tasks/task-057.md) | 共享运行时与 Telegram owner 私聊（文本、审批、单实例） | done，任务记录 | 132 | 3 / 0 |
| [task-058.md](../tasks/task-058.md) | Telegram 图片与语音进入主会话（复用 MediaStore、转写与最小相册聚合） | done，任务记录 | 107 | 5 / 0 |
| [task-059.md](../tasks/task-059.md) | Telegram 入口改善展示：输入状态、审批卡片、关闭链接预览与命令菜单 | done，任务记录 | 133 | 4 / 0 |
| [task-060.md](../tasks/task-060.md) | 通用 send_user_message 工具：当前回合中途向 owner 展示正文 | done，任务记录 | 148 | 4 / 0 |
| [task-061.md](../tasks/task-061.md) | 通用 send_user_file 工具：当前回合向 owner 交付本地单文件 | done，任务记录 | 181 | 2 / 0 |
| [task-062.md](../tasks/task-062.md) | Telegram 适配层短消息常见排版（成熟库 + 长文纯文本） | done，任务记录 | 126 | 3 / 0 |
| [task-063.md](../tasks/task-063.md) | 给用户消息附加记录时间前缀（请求组装时注入，不改原文） | done，任务记录 | 159 | 2 / 2 |
| [task-064.md](../tasks/task-064.md) | 用官方 tavily-python 接入基础 web_search 函数工具 | done，任务记录 | 80 | 0 / 0 |
| [task-065.md](../tasks/task-065.md) | 用官方 tavily-python Extract 接入通用 web_fetch(url) | done，任务记录 | 80 | 0 / 0 |
| [task-066.md](../tasks/task-066.md) | 工具调用日志增强：记录实际参数并如实记录成败 | done，任务记录 | 86 | 4 / 0 |
| [task-067.md](../tasks/task-067.md) | 调研前台秘书可交互、后台任务与子 Agent（不实施） | done，任务记录 | 44 | 4 / 0 |
| [task-068.md](../tasks/task-068.md) | 默认取消模型工具循环固定轮数上限 | done，任务记录 | 81 | 4 / 0 |
| [task-069.md](../tasks/task-069.md) | Telegram 独立入口响应 SIGTERM 并复用退出清理 | done，任务记录 | 76 | 2 / 0 |
| [task-070.md](../tasks/task-070.md) | 持久任务登记与秘书查询 | done，任务记录 | 85 | 10 / 2 |
| [task-071.md](../tasks/task-071.md) | 可靠任务交接与版本化成果存储 | done，任务记录 | 92 | 10 / 2 |
| [task-072.md](../tasks/task-072.md) | Worker受控工具与任务权限边界 | done，任务记录 | 91 | 12 / 2 |
| [task-073.md](../tasks/task-073.md) | 单班Worker受控执行与Shell归属 | done，任务记录 | 116 | 11 / 2 |
| [task-074.md](../tasks/task-074.md) | Telegram秘书与单Worker正常派工闭环 | done，任务记录 | 115 | 12 / 2 |
| [task-075.md](../tasks/task-075.md) | 同任务持续插话续做与停止竞态 | done，任务记录 | 137 | 11 / 3 |
| [task-076.md](../tasks/task-076.md) | 五班并发与同仓公平排队 | done，任务记录 | 93 | 12 / 3 |
| [task-077.md](../tasks/task-077.md) | Telegram持久收件与完整投递交接 | done，任务记录 | 95 | 11 / 3 |
| [task-078.md](../tasks/task-078.md) | 重启接手与后台数据保留迁移 | done，任务记录 | 113 | 11 / 3 |
| [task-079.md](../tasks/task-079.md) | 只读工人进度与证据型提醒 | done，任务记录 | 91 | 11 / 3 |
| [task-080.md](../tasks/task-080.md) | TUI辅助历史查看且保留原交互 | done，任务记录 | 85 | 11 / 3 |
| [task-081.md](../tasks/task-081.md) | 后台任务全链路验收与发布说明 | done，任务记录 | 139 | 14 / 3 |
| [task-082.md](../tasks/task-082.md) | 可选常驻部署模板与显式配置路径 | done，任务记录 | 122 | 14 / 3 |
| [task-084.md](../tasks/task-084.md) | V1五表与统一Inbox接入秘书循环 | done，任务记录 | 98 | 4 / 0 |
| [task-085.md](../tasks/task-085.md) | V1长期Worker与共享Shell完整执行闭环 | done，任务记录 | 96 | 3 / 1 |
| [task-086.md](../tasks/task-086.md) | V1统一TUI与Telegram入口并退役旧任务协议 | done，任务记录 | 87 | 3 / 0 |
| [task-087.md](../tasks/task-087.md) | 补清秘书后台任务使用说明与工具字段语义 | done，任务记录 | 90 | 2 / 0 |
| [task-088.md](../tasks/task-088.md) | 两类Worker工作环境与无文档硬门禁启动 | done，任务记录 | 112 | 4 / 0 |
| [task-089.md](../tasks/task-089.md) | 秘书业务目录检查纠偏与原目录续做（精简返修） | done，任务记录 | 152 | 3 / 0 |
| [task-090.md](../tasks/task-090.md) | 多源进度证据与秘书跨工具主管说明收口 | done，任务记录 | 111 | 3 / 0 |
| [task-091.md](../tasks/task-091.md) | 新环境三份启动正文必需与已有目录仅启动prompt | done，任务记录 | 401 | 3 / 0 |
| [task-092.md](../tasks/task-092.md) | 秘书可修改后台任务标题和说明 | done，任务记录 | 114 | 2 / 0 |
| [task-093.md](../tasks/task-093.md) | 班次真正开工通知与派工回执真实状态 | done，任务记录 | 121 | 2 / 0 |
| [task-094.md](../tasks/task-094.md) | Worker 打开网页搜索与抓取 | done，任务记录 | 78 | 1 / 0 |
| [task-095.md](../tasks/task-095.md) | 秘书请求近况一览与中途先接待用户 | done，任务记录 | 106 | 5 / 0 |
| [task-096.md](../tasks/task-096.md) | get_task 现场进度纳入公开推理摘要 | done，任务记录 | 117 | 3 / 0 |
| [task-097.md](../tasks/task-097.md) | 一次性子助手（内存短跑，结果回父级） | done，任务记录 | 153 | 4 / 0 |
| [task-098.md](../tasks/task-098.md) | 秘书定时任务（落盘规则与进程内调度） | done，任务记录 | 150 | 1 / 0 |
| [task-099.md](../tasks/task-099.md) | 秘书文字转语音（Telegram 语音气泡） | done，任务记录 | 138 | 0 / 0 |
| [task-100.md](../tasks/task-100.md) | 带可选字段的工具显式声明 Responses strict | done，任务记录 | 59 | 0 / 0 |
| [task-101.md](../tasks/task-101.md) | JSONL 写入可靠性、闭合响应边界与真实用量 | done，任务记录 | 54 | 3 / 0 |
| [task-102.md](../tasks/task-102.md) | 共享压缩引擎、安全切分与双角色 Prompt | done，任务记录 | 52 | 2 / 0 |
| [task-103.md](../tasks/task-103.md) | 秘书正常压缩、紧急保护与空闲 Dream | done，任务记录 | 52 | 2 / 0 |
| [task-104.md](../tasks/task-104.md) | 长期 Worker 压缩、跨班次恢复与端到端验收 | done，任务记录 | 62 | 2 / 0 |
| [task-105.md](../tasks/task-105.md) | 压缩摘要材料复用已有语音转写缓存 | done，任务记录 | 48 | 2 / 0 |
| [task-106.md](../tasks/task-106.md) | MIRIX 固定版本部署与薄适配层 | done，任务记录 | 57 | 5 / 0 |
| [task-107.md](../tasks/task-107.md) | 秘书 Core 快照与主动记忆检索 | done，任务记录 | 52 | 4 / 0 |
| [task-108.md](../tasks/task-108.md) | 秘书原始 JSONL 异步记忆同步 | done，任务记录 | 55 | 4 / 0 |
| [task-109.md](../tasks/task-109.md) | 每批 Inbox 被动检索与固定位置投影 | done，任务记录 | 54 | 4 / 0 |
| [task-110.md](../tasks/task-110.md) | MIRIX 长期记忆端到端验收与调参 | done，任务记录 | 57 | 5 / 0 |
| [task-111.md](../tasks/task-111.md) | 记忆提取的 Token 估算计入已有语音转写 | done，任务记录 | 53 | 3 / 0 |
| [task-112.md](../tasks/task-112.md) | 日志基础与 Worker 按班次留存 | done，任务记录 | 49 | 3 / 0 |
| [task-113.md](../tasks/task-113.md) | 长期记忆同步与召回诊断 | done，任务记录 | 47 | 3 / 0 |
| [task-114.md](../tasks/task-114.md) | 模型请求与上下文维护诊断 | done，任务记录 | 47 | 3 / 0 |
| [task-115.md](../tasks/task-115.md) | 后台账本与通知日志关联 | done，任务记录 | 47 | 3 / 0 |
| [task-116.md](../tasks/task-116.md) | Telegram、媒体及日志 V2 验收 | done，任务记录 | 49 | 3 / 0 |
| [task-117.md](../tasks/task-117.md) | Telegram 原生 Commentary 正文展示 | done，任务记录 | 52 | 4 / 0 |
| [task-118.md](../tasks/task-118.md) | 秘书异步 remember 显式记忆 | done，任务记录 | 52 | 4 / 0 |
| [task-119.md](../tasks/task-119.md) | 被动记忆召回增加保守跳过决策 | done，任务记录 | 50 | 4 / 0 |
| [task-120.md](../tasks/task-120.md) | V1 工程体检：全项目只读审查与收口方案 | doing，执行中基线 | 51 | 5 / 0 |
| [testing.md](../testing.md) | PalBot · 测试架构与测试用例指南（testing.md） | 使用或维护入口 | 107 | 3 / 0 |

## 需要定向人工核查的引用簇

- `palbot-background-implementation-roadmap.md` 的 51 条缺失路径候选多为已替代的旧测试名。保留历史，跳转到现行指南的 V1 分区。
- 决定036、038及 task-070～082、085 的部分条目指向未纳入远端的历史研究，正式补录前需核工作树归属。
- `task-041` 与 `task-063` 有真实相对路径写法问题；`STATE.md` 的 `task-xxx.md` 为命名占位。
- `task-067-oss-control-flows.md` 保留当时绝对的本机参考坐标，非 GitHub 可点击源证。迁移到版本固定的公开引用可单独安排。
