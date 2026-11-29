# V1 源码目录整理 · 迁移与验收记录

基线 `8b5540b`。源码、测试、脚本和打包配置与上一批验收的 `889b5a7` 一致。依据[决定 051](../decisions/051-V1源码目录按职责整理.md)、[目录预审](palbot-v1-package-layout-review.md)和[核心合同矩阵](palbot-v1-legacy-cleanup-plan.md#必须保护的功能矩阵)。

## 调用关系复核

对 44 个包根 Python 文件、65 个测试 Python 文件和 3 个 Python 脚本枚举 AST 导入，包括局部导入和类型引用；再搜模块名字符串、`-m`、`__file__`、资源、补丁目标、日志过滤、CLI 打包、Shell 测试脚本及现行文档。按来源和目标去重，源码有 178 条顶层直接导入边，无环。计入局部导入及 `TYPE_CHECKING` 后共 196 条边，有两组既有循环引用。一组连通 Agent、子助手、派工与 Worker 管理，另一组涵盖日志、Shell、账本、媒体、会话和工具。包内直接引用原子模块，包初始化留空，保留原导入时机，不把这两组局部引用提升到加载时。目录分组用于导航，无新增运行层级。

原路径与确认去向相对于 `src/palbot/`。计数包含直接或局部的 Python import，字符串路径单独核对。

| 原文件（包根） | 确认去向 | 任务 | 源码调用模块数 | 测试/脚本引用文件数 |
| --- | --- | --- | ---: | ---: |
| `__init__.py` | `__init__.py` | 保留 | 0 | 0 |
| `__main__.py` | `__main__.py` | 保留 | 0 | 6 |
| `agent.py` | `core/agent.py` | 131 | 3 | 28 |
| `cli.py` | `channels/cli.py` | 129 | 1 | 8 |
| `compaction.py` | `context/compaction.py` | 129 | 3 | 5 |
| `config.py` | `config.py` | 保留 | 7 | 12 |
| `crons.py` | `crons.py` | 保留 | 3 | 1 |
| `input.py` | `input.py` | 保留 | 4 | 3 |
| `jobs.py` | `tasks/jobs.py` | 130 | 10 | 7 |
| `logs.py` | `logs.py` | 保留 | 22 | 5 |
| `media.py` | `media/store.py` | 129 | 8 | 11 |
| `memory.py` | `memory/client.py` | 129 | 3 | 6 |
| `memory_sync.py` | `memory/memory_sync.py` | 129 | 1 | 2 |
| `output.py` | `tooling/output.py` | 131 | 11 | 4 |
| `runtime.py` | `runtime.py` | 保留 | 4 | 29 |
| `sandbox.py` | `tooling/sandbox.py` | 131 | 2 | 7 |
| `security.py` | `tooling/security.py` | 131 | 2 | 6 |
| `session.py` | `context/session.py` | 129 | 11 | 26 |
| `skills.py` | `tooling/skills.py` | 131 | 3 | 2 |
| `stream.py` | `core/stream.py` | 131 | 2 | 3 |
| `stt.py` | `media/stt.py` | 129 | 4 | 6 |
| `subagents.py` | `tasks/subagents.py` | 130 | 3 | 0 |
| `task_messages.py` | `tasks/task_messages.py` | 130 | 7 | 17 |
| `task_notifications.py` | `tasks/task_notifications.py` | 130 | 2 | 0 |
| `task_schema.py` | `tasks/task_schema.py` | 130 | 2 | 3 |
| `task_store.py` | `tasks/task_store.py` | 130 | 11 | 21 |
| `tasks.py` | `tasks/coordinator.py` | 130 | 5 | 5 |
| `tavily_search.py` | `tooling/tavily_search.py` | 131 | 2 | 3 |
| `telegram.py` | `channels/telegram.py` | 129 | 2 | 6 |
| `telegram_format.py` | `channels/telegram_format.py` | 129 | 1 | 1 |
| `telegram_inbox.py` | `channels/telegram_inbox.py` | 129 | 1 | 1 |
| `telegram_media.py` | `channels/telegram_media.py` | 129 | 1 | 2 |
| `tool_context.py` | `tooling/tool_context.py` | 131 | 9 | 11 |
| `tools.py` | `tooling/tools.py` | 131 | 13 | 31 |
| `tts.py` | `media/tts.py` | 129 | 3 | 1 |
| `tui.py` | `channels/tui.py` | 129 | 1 | 18 |
| `turn_control.py` | `core/turn_control.py` | 131 | 13 | 14 |
| `wire.py` | `context/wire.py` | 129 | 2 | 9 |
| `worker_documents.py` | `tasks/worker_documents.py` | 130 | 2 | 0 |
| `worker_main.py` | `tasks/worker_main.py` | 130 | 0 | 3 |
| `worker_progress.py` | `tasks/worker_progress.py` | 130 | 4 | 1 |
| `worker_protocol.py` | `tasks/worker_protocol.py` | 130 | 4 | 3 |
| `worker_runtime.py` | `tasks/worker_runtime.py` | 130 | 2 | 1 |
| `worker_shell.py` | `tasks/worker_shell.py` | 130 | 2 | 4 |

## 保留项与边界

- 根 `__main__.py` 仍负责命令分流，`runtime.py` 仍装配三入口并保留旧构造。根 `config.py`、`logs.py` 分别由入口、工具和 Worker 共用。日志 ContextVar 及全局过滤器留在原模块。
- `input.py` 服务 CLI、Agent 插话和持久任务消息投影，归入某一个入口会误导调用方。独立定时服务 `crons.py` 调用账本和投影，保留原位。根 `__init__.py` 与公开命令保持现有布局。否决按层级拆散 `agent.py`、`tools.py` 或把短助手并入长期 Worker。
- `memory.py`、`media.py`、`tasks.py` 迁至各自子包的 `client.py`、`store.py`、`coordinator.py`。原模块不与同名包并存，无转发或 `sys.modules` 别名，模块内可变状态仍有唯一归属。核对 `tools` 的工作区/权限/审批状态，`logs` 的 ContextVar，以及 `media.store` 的默认目录；测试给相同模块对象或调用绑定打补丁。
- 包根保留 `prompts/secretary_memory.md`、`prompts/secretary_compaction.md`、`prompts/worker_compaction.md`、`builtin_skills/skill-creator/SKILL.md`。压缩和技能已有包根资源读取；`agent.py:898` 迁移时借用 `compaction.py:314` 的 `importlib.resources` 方式。提示词和技能文本、用户技能路径均保持原样。
- `palbot` console script 和 `python -m palbot` 保留；`__main__.py` 路径仍适用 LaunchAgent，`--telegram`、`--cli`、`--history` 等参数照常。TUI 源文件直启和 Worker/Shell `-m` 不是 README 或部署文档的公开入口。会话、账本、媒体、模型缓存、配置和日志的磁盘位置与格式保持。
- 检查 `Runtime.connect_workers` 与 `V1TaskDispatch` 两个 Worker 默认入口，以及 `SharedShellJobs` 的 Shell guard 字符串，原名分别见基线 `runtime.py:209`、`task_notifications.py:34`、`jobs.py:502`。Worker `_spawn_worker`、环境白名单和 socket FD 传递由原实现执行。Shell `worker_shell.py` 仅依赖协议模块启动，包初始化必须保持空。独立 wheel 验收需实际见证两个默认入口。
- 字符串补丁和 logger 目标按原查找位置映射。重点包括 `test_tui`、`test_headless_config_paths`、`test_history_viewer` 的入口，`test_telegram_media`、`test_tools_multimodal` 的媒体，`test_worker_jobs` 的 Timer，以及 `test_agent`、`test_sandbox`、`test_security`、`test_tools`、`test_web_fetch` 的核心和工具。日志过滤使用上下文字段与标准日志级别，SDK 另设名称阈值；PalBot 的模块日志名随 `__name__` 改变，事件名与脱敏规则保持。
- 所有测试、脚本和资产原位。现行源码链接主要见 `docs/guide/README.md`、`01` 至 `05` 技术指南。历史任务、决定和研究引用可按当时 commit 查阅。

## 本机开源对照

| 项目及版本 | 核对源码与适用范围 |
| --- | --- |
| nanobot `955b1edd99` | `nanobot/__main__.py:1` 与 `pyproject.toml:121–123` 让模块/console 入口汇合。 `nanobot/agent/loop.py:20–34` 对子模块直接导入，`agent/skills.py:12–24,49` 从 `skill_metadata.py:7` 定位包内技能，`pyproject.toml:140–142` 明确收入资源。适用 PalBot 的入口及资源验证，不复制其工具组织。 |
| Hermes Agent `1fcc57e6d2` | `tools/delegate_tool_child_run.py:563,739,932` 分别在使用时引入委派上下文与图片路由；`1150` 的关闭边界包含子进程与 HTTP 客户端。支持保留现有局部导入和短跑生命周期。 |
| MIRIX `9077e4b` | `mirix/__main__.py:10` 与 `pyproject.toml:124–137` 分管启动及随包提示词，支持验收构建产物中的内容。PalBot 的 uv_build 不照搬 setuptools 配置。 |
| Pi `d57c2d2191`、OpenMausBot `7117517bcf`、Codex `529d965d80` | Pi `packages/agent/src/index.ts:1–5` 和 OpenMausBot `server/runtime/index.ts:2–8` 显式聚合对外模块；Codex `codex-rs/core/src/lib.rs:65,92,142,228,258` 区分 agent/context/sandbox/tools/tasks。职责分组有参考价值。PalBot 的内部导入循环使 eager 聚合不适用。 |
| Letta Code `233c003`、OpenClaw `f77032845` | Letta Code `src/agent/subagents/index.ts:123,503–504` 区分子助手配置和工作目录；OpenClaw `src/process/supervisor/index.ts:7,18–24` 明确进程共享实例。PalBot 保留自己的子助手/Worker 生命周期及已存在的唯一模块状态。 |

## 分批验证

| 卡 | 迁移范围 | 关键验收 |
| --- | --- | --- |
| 129 | channels、context、memory、media | 正式入口、Telegram 停止和多媒体、历史只读/恢复、压缩/Dream、MIRIX 主动和被动、remember、媒体故障隔离 |
| 130 | tasks | 真实默认 Worker/Shell 入口、进程见证、派工续做与同仓席位、账本与通知、停止 RPC、短助手与父级、Cron/Worker 压缩 |
| 131 | core、tooling | 共享循环、流式/中断、权限与沙箱、工具、日志、三份提示词与内置技能、真实后台子进程 |
| 132 | 导航及验证 | 基线对照、完整隔离测试、离线构建、wheel 外部工作目录实测入口/资源/真实 Worker 和 Shell |
## 最终目录树

```text
src/palbot/
├── __init__.py
├── __main__.py
├── config.py
├── crons.py
├── input.py
├── logs.py
├── runtime.py
├── channels/
│   ├── __init__.py
│   ├── cli.py
│   ├── telegram.py
│   ├── telegram_format.py
│   ├── telegram_inbox.py
│   ├── telegram_media.py
│   └── tui.py
├── context/
│   ├── __init__.py
│   ├── compaction.py
│   ├── session.py
│   └── wire.py
├── core/
│   ├── __init__.py
│   ├── agent.py
│   ├── stream.py
│   └── turn_control.py
├── media/
│   ├── __init__.py
│   ├── store.py
│   ├── stt.py
│   └── tts.py
├── memory/
│   ├── __init__.py
│   ├── client.py
│   └── memory_sync.py
├── tasks/
│   ├── __init__.py
│   ├── coordinator.py
│   ├── jobs.py
│   ├── subagents.py
│   ├── task_messages.py
│   ├── task_notifications.py
│   ├── task_schema.py
│   ├── task_store.py
│   ├── worker_documents.py
│   ├── worker_main.py
│   ├── worker_progress.py
│   ├── worker_protocol.py
│   ├── worker_runtime.py
│   └── worker_shell.py
├── tooling/
│   ├── __init__.py
│   ├── output.py
│   ├── sandbox.py
│   ├── security.py
│   ├── skills.py
│   ├── tavily_search.py
│   ├── tool_context.py
│   └── tools.py
├── prompts/
│   ├── secretary_compaction.md
│   ├── secretary_memory.md
│   └── worker_compaction.md
└── builtin_skills/skill-creator/SKILL.md
```

## 实际改动与定向测试

| 卡 | 提交 | 收据 |
| --- | --- | --- |
| 128 | `6537067` | 完成只读清单和本机 OSS 复核 |
| 129 | `8c05e7f` | 15 个模块。首轮 479 通过、1 失败，修回测试中被误替换的 LaunchAgent 文件名及 label 后，该文件 16 项复跑通过。部署模板无改动。 |
| 130 | `9f6d0b7` | 13 个模块。251 项定向通过。真实默认 Worker 模块核对 hello、正常取消、拒绝错误许可；假模型集成使用真实 Worker 实现和 Shell guard，345 个见证 PID、141 个进程组均无残留。 |
| 131 | `261db41` | 9 个模块。定向命令初次包含不存在的测试文件，修正选择后 584 项通过。 |

Git 识别 37 次重命名，新增 7 个空的子包标识，7 个根模块原位。以 `8b5540b` 的原模块为输入，逐文件还原指定导入映射、字符串路径和资源替换，对照 44 个源码文件、65 个测试文件和 3 个 Python 脚本的 AST。导入比较保留函数/类和条件作用域；忽略同一导入组的排序差异。原有实现、测试用例和断言在这些已知替换外一致。包内资产、依赖锁、配置示例和 LaunchAgent 模板逐字节一致。

秘书记忆提示词的读取由相对 `__file__` 改为 `files("palbot").joinpath("prompts", "secretary_memory.md")`，读取编码和裁剪方式照旧。三个 `-m` 字符串和基于模块限定名的 logger/monkeypatch 随目录更新。现行指南更新源码链接，历史记录沿对应 commit 阅读。

## 安装包验证

离线使用锁定依赖创建独立临时 venv，再安装当次构建的 wheel。

```sh
uv build --offline --no-sources --out-dir "$scratch/dist"
UV_PROJECT_ENVIRONMENT="$scratch/wheel-env" uv sync --offline --frozen --no-install-project
uv pip install --offline --no-deps --python "$scratch/wheel-env/bin/python" \
    "$scratch/dist/palbot-0.1.0-py3-none-any.whl"
(cd "$scratch/run" && env -i HOME="$scratch/home" PATH=/usr/bin:/bin \
    "$scratch/wheel-env/bin/palbot" --help)
(cd "$scratch/run" && env -i HOME="$scratch/home" PATH=/usr/bin:/bin \
    "$scratch/wheel-env/bin/python" -m palbot --help)
```

- sdist、wheel 构建与 wheel 安装通过，两种帮助入口均退出 0。wheel 含 51 个 Python 模块和 4 项资源；四项资源与源码逐字节相同。
- 使用临时 HOME、仓外工作目录、空 `PYTHONPATH` 和假模型。在新 venv 内安装临时审计夹具，拦截 Python IP/DNS 及源码/正式私有目录读取。通过实际 `agent_loop` 检查秘书记忆 prompt 进入模型请求，两种 `generate_summary` 核对各自压缩 prompt，再通过 `install_builtin_skills` 和 `load_skills` 安装并读取 `skill-creator`。合成旧 JSONL 可只读读取，原字节相同。
- 使用 `Runtime.connect_workers` 的默认启动参数派发临时 SQLite 任务。审计见证真实启动 `python -m palbot.tasks.worker_main` 和 `python -m palbot.tasks.worker_shell`。Worker 模型替身发出 `printf wheel-shell-ok`，实际工具结果进入下一次模型请求及 Worker JSONL，班次以 `wheel-worker-ok` 完成，秘书收到 SQLite 入箱结果并落入 JSONL、回复 `wheel-parent-ok`。两个 PID 和进程组结束后均无残留。导入全部 51 个规范名称，模块文件来自临时 wheel 环境且各唯一；旧工具和子进程模块名不可导入。
- 首轮 wheel 工作流替身用 tuple 充当终止输出，触发已有的流边界检查。改用与 API 相同的 list 后工作流通过；模块路径核对也统一解析 macOS 的 `/tmp` 与 `/private/tmp` 后复跑通过。两处修正只在临时验收夹具。
- LaunchAgent 的 `src/palbot/__main__.py` 位置、plist 内容和 label 与基线相同，`plutil -lint` 通过。验证范围为本地合成数据与替身，生产 Telegram、模型中转和 MIRIX 不参与。

## 统一隔离验收

`sh scripts/test_background_workflow.sh tests` 首跑 1110 项通过，149.75 秒，6 条既有 PTB 弃用提示。比基线的 1110 项相同，无新增或删除测试。570 个见证 PID、198 个独立进程组均无残留。Ruff、131 张任务卡一致性、基线 diff 和 80 个现行源码链接通过。源码对照与上述 wheel 收据覆盖[既有核心合同矩阵](palbot-v1-legacy-cleanup-plan.md#必须保护的功能矩阵)，task-132 用本提交记录结果。
