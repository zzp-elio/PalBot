# V1 源码目录整理 · 独立预审

2026-11-29，基线 [889b5a7](https://github.com/zzp-elio/PalBot/commit/889b5a7d54f9e989ee3bdade9e5bf7fe5df74240)。上一批净减少 135 行生产代码，ChatGPT 核对了实际删除与测试迁移，认可收口；1110 项通过来自 Codex 本机报告，未独立复跑。旧 Runtime/TUI 便利构造和短助手共享内存机制继续保留，不重启历史退役。

## 事实与痛感

源码树 44 个顶层 Python 模块，另有 prompts/ 三个提示词、builtin_skills/ 内置 skill。依据[体检覆盖矩阵](palbot-v1-engineering-audit-coverage.md)的基线导入边（旧基线、须复查当前），及本轮读取 agent/runtime、任务/Worker、logs/sandbox、compaction/skills、部署与打包配置：核心运行依赖多个领域；任务账本与 Worker/Shell 形成紧密协作；媒体、历史、wire 投影相互使用；logs 有局部 tools 导入，jobs 有局部 task_messages/worker_progress 导入，不能靠包 __init__ 聚合导出把它们变成启动期循环。目录是导航，不等于建立严格层级依赖。不要以移动文件为借口拆函数、调整状态或强行消环。

## 候选分组（44 个既有模块全列，待 128 复核）

| 目标 | 原模块（未注明则保留文件名） |
| --- | --- |
| 根（保持） | __init__.py, __main__.py, runtime.py, config.py, logs.py, input.py, crons.py |
| core/ | agent.py, stream.py, turn_control.py |
| context/ | session.py, compaction.py, wire.py |
| memory/ | memory.py → client.py, memory_sync.py |
| media/ | media.py → store.py, stt.py, tts.py |
| channels/ | cli.py, tui.py, telegram.py, telegram_format.py, telegram_inbox.py, telegram_media.py |
| tasks/ | tasks.py → coordinator.py, task_messages.py, task_notifications.py, task_schema.py, task_store.py, jobs.py, subagents.py, worker_documents.py, worker_main.py, worker_progress.py, worker_protocol.py, worker_runtime.py, worker_shell.py |
| tooling/ | tools.py, tool_context.py, output.py, sandbox.py, security.py, skills.py, tavily_search.py |

保留根 runtime 作为装配入口，config/logs 为公共能力，input 被 CLI 与持久消息投影共享，crons 暂为独立组件。tools.py 不拆分，task/worker/job 放同一包而非过多层级；保留原文件名，仅 memory.py/media.py/tasks.py 与新包同名时用清晰的 client/store/coordinator 模块名（候选）。包 __init__.py 最小、无资源初始化/聚合导入。原 prompts/ 和 builtin_skills/ 继续留包根，tests 与 scripts 不移动，不建空目录。采用直接绝对导入，不默认保留旧模块 shim；若某旧路径为真实受支持外部入口则保留原路径或最小兼容，不能擅自破坏公开使用。

## 必须核对的非静态导入

- runtime.py:209 Worker 默认 entrypoint ("-m", "palbot.worker_main")；jobs.py:502 Shell guard [sys.executable, "-m", "palbot.worker_shell", ...]；worker_runtime.py:139,280 组装子进程与 PYTHONPATH。若迁移，实际字符串、测试入口、脚本都须随之改，并在真正子进程验收，不改参数/FD/握手/进程组协议。
- agent.py:898 通过 Path(__file__).with_name("prompts") 找 secretary_memory.md；移入 core 会改变相对路径，优先复用 compaction.py:314 的 importlib.resources.files("palbot").joinpath("prompts", ...)；保留文本与编码，实测 wheel 中读取成功。
- skills.py:159 resources.files("palbot").joinpath("builtin_skills", "skill-creator")，保持资源根；pyproject.toml 使用 uv_build，入口 palbot.__main__:main，不改命令。docs/deployment/telegram-headless.md:28 还支持直接执行 src/palbot/__main__.py 的 LaunchAgent，保留该路径。
- tests 的 monkeypatch 字符串、mock 导入、fixture 绑定、-m subprocess、直接路径读取与 scripts/verify_live_flow.py:12–14 等都需核查；同一模块不能被双重加载产生重复全局配置/权限/日志上下文。scripts/test_background_workflow.sh:84 使用 checkout/src 的隔离 PYTHONPATH，保持本质；不能为通过测试把 checkout 偷偷加入安装包验收。
- 检查 logger 名称（__name__ 变化）、可能的日志过滤/外部配置、异常名称、打包资源、导入期副作用；保持日志事件名/级别、脱敏及实际用户可见合同，模块全限定名随路径变化要说明，不全仓重命名字符串。
- 只更新当前 README/guide/testing/deployment 和 AGENTS 目录示意（必要时）；历史任务/决定/研究正文及当时路径保持原样，以基线 SHA 可追溯；不批量替换历史引用或真实用户配置/会话/账本路径。

## OSS 与局限

复用[体检 OSS 对照](../research/palbot-v1-engineering-audit.md#oss-对照)：nanobot 955b1edd99 nanobot/cron/service.py:461–485 的独立生命周期，OpenMausBot 7117517bcf server/runtime/runtime.ts:130–154 的事务边界，Hermes 1fcc57e6d2 tools/delegate_tool_child_run.py:1–15 的短任务边界，Pi d57c2d2191 apps/p2/src/runtime/logs.ts:119–143 的宿主日志边界。已有证据用于功能边界，不能据此宣称其完整目录设计适合 PalBot；task-128 需在本机 oss-ref 中补查相关项目的包/入口/资源组织与实际导入，记录 commit/path/适用理由，再按确认的迁移清单实施。

ChatGPT 已核对上述动态入口及资源读取的实际源码，未执行完整 AST 图、全量引用或本机 oss-ref；128 必须补足。用户认可适度目录整理，不批准功能或架构重写。

Codex 继续拥有独立反审与否决权。候选目录不是强制命令：有证据表明移动成本、风险或新增包级耦合高于收益时可保留原路径或缩小该组，记清原因、实际路径及引用，不必逐项等待确认；若必须修改业务行为、公开接口、持久合同或引入新架构才可移动，否决该项并另报讨论。不以目录美观、文件数量或 LOC 为目标。
