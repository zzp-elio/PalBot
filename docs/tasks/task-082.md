---
id: task-082
title: 可选常驻部署模板与显式配置路径
status: done
depends_on: [task-081]
created: 2026-11-19
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

核心派工已经可用后，老板若希望不用手动开终端，可选择用户级常驻方式；这不是后台任务本身的前置，也不应顺手替用户安装服务。

依赖：[task-081](task-081.md)。这是t1090提前编排的实施卡，只有本卡被用户转交才执行；后续卡不自动开工。本卡可选，不阻挡核心081交付。

## 参考的 OSS 实现

复用069关于nanobot/Hermes的退出证据、现有--telegram路径和主设计引用的Apple launchd文档；模板正确不冒充真实部署运行过。 证据入口：[生命周期审计](../research/palbot-worker-lifecycle-oss-audit.md)、[能力审计](../research/palbot-background-capability-audit.md)、[进度专题](../research/palbot-worker-progress-design.md)、[控制流程账本](../research/task-067-oss-control-flows.md)。固定版本阅读证据不等于运行验证。

## 如何做（技术实现）

本轮统一口径以[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)为准；旧决定正文保留历史，新契约直接落实在下述规则。

输入：[主设计](../research/palbot-secretary-and-workers-design.md)、[完整路线与共同契约](../research/palbot-background-implementation-roadmap.md)、[决定035](../decisions/035-常驻部署仅可选且配置来源显式.md)、前卡实际实现及执行记录；当前状态只认STATE。 Worker默认与Shell边界按[038 默认与Shell边界](../decisions/038-Worker默认Turbo且不额外启用沙箱.md)；037旧提议不构成启用条件。

1. 只提供可选用户级LaunchAgent模板/手动运行说明，不写入 ~/Library/LaunchAgents、不执行launchctl/bootstrap。手动--telegram原行为继续保留，不新造daemon或自启脚本框架。
2. 模板使用占位绝对解释器、程序位置、WorkingDirectory、HOME和显式环境文件路径；不把密钥值写TOML/plist/命令行。复用config.load_environment(dotenv_path)，如需新增 --env-file 路径参数，只增加显式选择，不改变016默认优先级/现有CLI兼容；缺显式文件明确失败不误读别的项目.env。
3. 模板保持038的Worker默认Turbo、不额外套沙箱，不偷偷改秘书现有权限/可选沙箱设置或以Seatbelt为服务启动前置。示例仅说明最小环境和正常退出，沿029已有SIGTERM清理与073Worker收尾。sleep/关机/断网不承诺持续在线；服务重新启动仍遵循重启不自动续工、unknown不重发，不用KeepAlive自动循环掩盖失败。
4. 用假组件启动受控测试进程验证cwd变化/显式配置/重复启动锁/TERM退出，模板只做解析检查；安装和真实长期运行由用户另授权且可跳过本卡，不作为081核心发布前置。

5. TOML严格沿现有 `_read_settings()`：从进程指定HOME的 `.palbot/config.toml` 读取，不新增--config。--env-file仅用于密钥环境文件，不决定TOML；模板HOME/WorkingDirectory各自显式。两个cwd、同HOME须读同TOML；换HOME才换TOML，环境文件优先级沿016，不写真实值。

## 要创建或修改的文件

适配 `__main__.py`/`config.py` 仅必要显式路径参数；新增 `docs/deployment/telegram-headless.md` 和无密钥 `.plist.example` 模板、`tests/test_headless_config_paths.py`。035/016实施记录仅追加、本卡/STATE/CLI帮助。

## 验收标准

- 从两个不同临时cwd运行假入口，指定HOME固定TOML与显式--env-file各自指向同一测试值；默认旧用法保持。所有.env仅测试生成的假文件，不读用户真实文件。
- 解析模板，绝对路径字段明确且无真实秘密；不安装/启用服务。假子进程TERM正常结束释放临时锁，已有069/073回归。
- 定向 `pytest -q tests/test_headless_config_paths.py`加config/CLI回归。记录“模板与假组件通过，真实安装/长期在线未验收”。

按路线离线隔离说明，用既有环境 `uv run --no-sync --offline --no-env-file pytest ...`，子进程有限超时/finally回收；另跑ruff、`python3 scripts/check_tasks.py`、`git diff --check`。缺依赖不安装，隔离方案不误伤Mac Seatbelt夹具；实际未测边界写明，不用假API代替真机/真实渠道证明。

## 不要做的事

不安装LaunchAgent、不改真实设置/密钥、不把部署设核心依赖，不自动重跑业务、不承诺睡眠仍在线，不做完整TUI通信。

不读真实.env/日志/live session/assert，不请求付费或真实API，不启动实际Bot/Codex、不装依赖；不擅自commit/push。只可运行隔离假组件和自己创建的有超时测试子进程。

## 备注

追加审查收口依据：[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)。

对应技术决定：[实施契约](../decisions/035-常驻部署仅可选且配置来源显式.md)。

完成后本卡追加实现边界、实际命令结果/未验证项、共用接口签名，更新STATE、对应决定实施记录和用户说明；不改写已完成任务/旧决定正文。不在路线另维护一份实时状态。交Mika独立审查后由用户决定是否提交及交下一卡。若需改变既定产品范围先报告；纯工程落地与测试不再推给用户设计。


### 082 范围备注

`runtime.py` 只扩展 `open_runtime` 的可选环境文件参数，并在原实例锁内传给 `load_environment`。显式参数仅供 `--telegram`，要求绝对路径。历史查看模式在读环境前拒绝它。已有 `tests/test_config.py` 的「显式缺文件等于空」断言改为验证无参默认搜索找不到文件时仍为空，显式失败与真实入口的覆盖放在本卡新增测试。模板放在 `docs/deployment/`。不修改 081 夹具脚本，082 的临时副本另复制本卡公开部署模板。

### 082 执行记录 · 待 Mika 独立审查

基线 HEAD `39f9f729d96a6762559fd0f615afab4ad667a11f`。只实施可选部署模板、说明及入口参数。未变更调度、恢复、outbox、进程归属和 Worker 权限策略。

- `main()` 新增仅支持 `--telegram` 的 `--env-file 绝对路径`，传给 `_run_telegram(dotenv_path=None)`，再交 `open_runtime(ui, *, task_db_path=None, task_root=None, dotenv_path=None)` 在已持有的实例锁内加载。默认无参调用沿用现有路径。其他模式及相对路径在创建后端前报参数错误。CLI 帮助说明普通配置从 HOME 读取。
- `load_environment(dotenv_path: Path | str | None = None)` 无参行为沿旧规则。显式文件用非阻塞打开并核对普通文件类型，读取同一份字节供 dotenv 原值脱敏与环境加载。缺失与权限异常分别退出，目录、FIFO 及无法解码的文件明确失败。选定文件含 HOME 会报错，防止影响主实例锁与 TOML 的目录。已存在的环境变量优先；TOML > 环境 > 默认仍按普通键生效，TOML 不承载密钥。
- 新增 [部署模板](../deployment/org.palbot.telegram.plist.example) 与 [使用说明](../deployment/telegram-headless.md)。解释器、程序、工作目录、HOME、密钥文件均用绝对路径占位。模板静态解析，登录会话日后经用户选择加载时只启动一次。没有自动重跑或 watchdog，未执行真实安装和服务管理。
- 子进程使用假 client/TG，实际执行 CLI、Runtime、dotenv、HOME TOML、SQLite 和实例锁。两个 cwd 各自放假 `.env` 和普通配置干扰，显式选定仍读同一份凭据和 HOME TOML，换 HOME 才切普通配置。分别验旧默认发现、进程环境优先、旧普通环境回退、失败时无回退和问题文件不泄露值。在旧实例持锁时，第二实例先报锁冲突而不读指定不存在文件。真实 SIGTERM 使假后端结束，证实先停派、TG 关闭后账本才关，同一 HOME 可再次启动。
- `--history` 与 `--env-file` 混用被拒，单独历史查看仍绕过环境、模型客户端、Telegram、Runtime 和主锁；真实只读 reader 的 hash/mtime 和 HOME 无写入回归保留。081 正常全链和 073–080 关键边界用原夹具复跑。

**本轮实际验证**（Darwin arm64，Python 3.11.16，python-dotenv 1.2.4，PTB 22.8，pytest 9.2.0）

| 执行 | 通过 | 跳过 | 失败 | 用时 |
| --- | ---: | ---: | ---: | ---: |
| 082 专项 `tests/test_headless_config_paths.py` | 16 | 0 | 0 | 13.43s |
| 专项加普通配置、入口信号、080 查看器与 CLI | 92 | 0 | 0 | 18.39s |
| 069/073 退出与 073–081 后台关键回归 | 125 | 0 | 0 | 111.68s |
| 仓内全量 `tests` | 968 | 0 | 0 | 190.65s |
| Mika 既有仓外 073–081 独立夹具 | 57 | 0 | 0 | 43.85s |

16 项包含在 92 项中，92 项和 125 项均是 968 仓内用例的重叠复跑。57 项从 081 审查副本的 12 个 `test_review_*.py` 单独复制、运行，不计入仓内全量。其 6 条警告来自既有 PTB `retry_after` 弃用。

测试执行留在 `/private/tmp/palbot-082.R7FstZKo/`。仓内测试由临时副本中的 `uv run --no-sync --offline --no-env-file pytest -o addopts= -q --tb=short --basetemp=<本轮固定目录>` 运行。关键子集的实际选择如下（`run-tests.sh` 在上述临时目录）。

```sh
sh /private/tmp/palbot-082.R7FstZKo/run-tests.sh critical \
  tests/test_entrypoint_signals.py tests/test_worker_process.py tests/test_worker_effect_boundary.py \
  tests/test_task_followups.py tests/test_task_control_races.py tests/test_worker_concurrency.py \
  tests/test_telegram_durable_inbox.py tests/test_telegram_durable_outbox.py \
  tests/test_telegram_task_controls.py tests/test_task_recovery.py \
  tests/test_worker_monitor.py tests/test_worker_progress.py tests/test_history_viewer.py \
  tests/test_session_readonly.py tests/test_background_workflow.py
```

Ruff、任务检查（82 卡）、`git diff --check`、新增未跟踪文件行尾、静态 `plutil -lint` 均通过。亦用模板形式的绝对 Python 和入口脚本在隔离副本执行 `--help`，HOME 无写入。交付源文件、测试及模板与隔离副本一致。

**隔离与见证**：已有 uv 环境，临时源码副本、独立 HOME 和按轮固定 `--basetemp`。Mika 既有自检确认 Python TCP/DNS 审计在最小子进程环境可继承，范围限受审计的 Python 调用，不等同 OS 级全命令禁网。按直启见证、测试 PID 文件和任务账本去重核对 760 个 PID、469 个进程组（含 313 个账本组），均无残留。见证由 `popen-pids.jsonl`、各固定目录及 `process-cleanup.json` 保存。

**待验证**：模板与假组件通过，真实安装和长期在线未验收。真实 Telegram、模型及终端体验未测。070 退出竞态与既有 TUI 通知偶发分别未归因。未选择真实路径、安装或启用 LaunchAgent，未修改真实配置或启动项，未启动真实 Bot、未调用真实 API，未 commit/push。可选模板不阻挡 081 核心发布。

## 独立审查记录（2026-11-20，Asia/Shanghai）

基线 `39f9f729d96a6762559fd0f615afab4ad667a11f`。完整核对 082、016/024/029/035/036/038、共同契约、实际入口和模板，无新增阻断。未自行修业务代码。确认本卡只含可选模板/说明、显式 dotenv 参数与最小加载器校验及离线验证，不部署、不增加 daemon 或重启工厂。

| 本轮独立执行范围 | pass | skip | fail | 备注 |
| --- | ---: | ---: | ---: | --- |
| 仓内全量 | 968 | 0 | 0 | 182.88s，排除仓外 `test_review_*.py` |
| 082 专项/配置/CLI/信号/073–081 关键回归 | 189 | 0 | 0 | 116.15s，重叠子集，含全部 16 项 082 专项 |
| 既有仓外 073–081 独立故障回归 | 57 | 0 | 0 | 42.66s，6 条既有 PTB 弃用警告 |
| 本轮新增仓外独立对抗 | 10 | 0 | 0 | 7.21s，未计入仓内全量 |

新增独立对抗在真实模板形式 argv 下执行临时入口、真实 Runtime/SQLite/主锁（仅 client/TG 为假组件）：中文/空格/# 路径，两 cwd/两 HOME，既有进程环境胜过 dotenv 且 HOME TOML 胜过普通环境；缺失/真实权限失败/含 HOME 文件拒绝后，同一 HOME 均可重新取得锁并正常 TERM。核验 Telegram 上下文关闭前停止派工、账本最后关。另将新旧 dotenv 加载语义作对照，包括插值、引号、多行、空值、原值元数据与禁用开关；原子替换选定路径时只读原已打开文件一次。三个早期入口用审计拒绝配置/Runtime/TG/client 导入及秘密文件读取，验证 help 与拒绝的 history/CLI 参数组合均无后端、无 HOME 写入。既有 080 真实只读 viewer/原交互及全部 073–081 回归保留。

真实最终接口：`_run_telegram(dotenv_path: Path | None = None)`；`open_runtime(ui, *, task_db_path=None, task_root=None, dotenv_path: Path | str | None = None)` 在原实例锁内将显式路径交给 `load_environment`；普通设置仍只从指定 HOME 的 `.palbot/config.toml` 读取。无参默认 dotenv 搜索不变；`--env-file` 仅限 Telegram 及绝对路径，history-only 不加载环境。模板解析及 `plutil -lint`、仓内 Ruff、82 卡检查、diff 检查通过。

证据保留 `/Users/zzp/palbot-082-review-jz14azhk/`，新增独立测试为 `source/tests/test_review_082.py`，假传输注入仅在该目录 `guard/review082_stub.py`。各轮独立固定 basetemp，既有 uv、临时源码与 HOME；继承 Python TCP/DNS 审计拒绝（既有独立自检亦通过），不声称 OS 全命令禁网。`process-cleanup.json`：747 个见证候选 PID、313 个随机 nonce 关联账本组和其余候选组均无存活；373 个 SQLite 库只读核对，3 个故意非数据库/空文件夹具单列排除。所有自建测试进程限时并 finally 回收。

未读取真实 `.env`、日志、live session、`assert/`，未装依赖、未请求真实 API/Bot/Codex、未碰运行实例。未写 LaunchAgents 或执行 launchctl/bootstrap。真实安装/启用及实际路径选择仍需另行明确授权；真实安装/长期在线、TG/模型/NLU/终端人工体验未验收。070 退出竞态与既有 TUI 通知偶发仍分别未归因，本轮通过不代替归因。只精确暂存 082，保留混合 STATE 和其他原 dirty，按 t1095 仅本地提交不推送。此为末卡，不创建 083、不启动后续任务、不部署。
