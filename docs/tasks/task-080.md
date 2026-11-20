---
id: task-080
title: TUI辅助历史查看且保留原交互
status: done
depends_on: [task-077]
created: 2026-11-19
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

Telegram后端在运行时，本地偶尔想看共同历史，应直接读main.jsonl而不是启动第二个后端；现有可发消息的TUI仍保留给独占调试使用。

依赖：[task-077](task-077.md)。这是t1090提前编排的实施卡，只有本卡被用户转交才执行；后续卡不自动开工。

## 参考的 OSS 实现

OpenCode `893e8dc` TUI退出与后端生命周期分离只借边界；本项目已有JSONL和TUI渲染即可，不照搬其完整客户端/服务协议。见能力审计与024。 证据入口：[生命周期审计](../research/palbot-worker-lifecycle-oss-audit.md)、[能力审计](../research/palbot-background-capability-audit.md)、[进度专题](../research/palbot-worker-progress-design.md)、[控制流程账本](../research/task-067-oss-control-flows.md)。固定版本阅读证据不等于运行验证。

## 如何做（技术实现）

本轮统一口径以[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)为准；旧决定正文保留历史，新契约直接落实在下述规则。

输入：[主设计](../research/palbot-secretary-and-workers-design.md)、[完整路线与共同契约](../research/palbot-background-implementation-roadmap.md)、[决定034](../decisions/034-后台汇报由秘书路由Telegram.md)、前卡实际实现及执行记录；当前状态只认STATE。

1. 增加显式history-only入口（例如 --history），只解析必要历史路径配置、不load_environment/创建模型client/Telegram/Runtime/主实例锁。默认原TUI启动行为不改，唯一Runtime锁仍阻止同时开第二交互后端。只读模式可以与--telegram共存。
2. 为session增加真正不写的JSONL reader：只读打开，忽略当前未完尾行并标明稍后刷新，中间坏行有可见提示，不调用writer修尾/去重/补消息。文件不存在显示无历史；权限错误明确显示，不创建 ~/.palbot/目录。
3. 复用现有TUI消息卡片渲染/字面文本规则；按需手动refresh或轻量文件变化刷新，不搞socket hello/snapshot/subscribe/重连。文件被原子替换或追加时保持合理阅读位置，不写回。显示正文/工具/文件引用仍沿main已有覆盖，不承诺所有TG帮助/审批气泡都在。
4. history-only输入区明确不可发指令，且与原交互模式区分；退出viewer不停止Runtime。不能为了只读新模式把原交互TUI永久改成只读。更复杂双入口同时插话无缝路由仍不承诺。

5. 本卡与078/079可分别准备，实际仍一次认领一张；不作为081 Telegram核心发布前置。允许显式 --history-file /absolute/path 指定后端实际session_path；无参数时仅只读解析指定HOME的config.toml/session_path，不加载密钥环境。不要假定所有后端都写默认main.jsonl；显式路径不读其它历史文件。

## 要创建或修改的文件

适配 `__main__.py` 显式模式、`session.py` 只读reader、`tui.py` 渲染复用；新增 `tests/test_history_viewer.py`、`test_session_readonly.py`。同步024边界说明仅追加/034实施记录、本卡/STATE和CLI帮助。

## 验收标准

- 后端临时session_path设为非默认文件，viewer显式--history-file只读到正确文件；未指定按同HOME普通配置解析，绝不读取真实HOME。080未实施时081核心依赖仍成立。

- monkeypatch所有模型/client/Runtime/锁/环境读取为报错，history-only仍可读临时main；读前后文件hash/mtime不变，临时HOME无新写入。
- 活writer追加半行/补齐、原子替换、中间坏行、缺文件、权限失败都可控显示/刷新，不修写；不会把TUI渲染内容当命令。
- Viewer退出不关后端；原交互TUI输入、Ctrl+C、审批/文件展示及第二Runtime锁测试仍通过。
- 定向 `pytest -q tests/test_history_viewer.py tests/test_session_readonly.py`和已有TUI/CLI回归，全为Textual假驱动/临时历史，不读真实main。

按路线离线隔离说明，用既有环境 `uv run --no-sync --offline --no-env-file pytest ...`，子进程有限超时/finally回收；另跑ruff、`python3 scripts/check_tasks.py`、`git diff --check`。缺依赖不安装，隔离方案不误伤Mac Seatbelt夹具；实际未测边界写明，不用假API代替真机/真实渠道证明。

## 不要做的事

不造GUI或完整远程客户端，不修改main.jsonl作索引、不为读历史启动open_runtime，不删现有TUI交互，不承诺双入口混聊路由。

不读真实.env/日志/live session/assert，不请求付费或真实API，不启动实际Bot/Codex、不装依赖；不擅自commit/push。只可运行隔离假组件和自己创建的有超时测试子进程。

## 备注

追加审查收口依据：[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)。

对应技术决定：[实施契约](../decisions/034-后台汇报由秘书路由Telegram.md)。

完成后本卡追加实现边界、实际命令结果/未验证项、共用接口签名，更新STATE、对应决定实施记录和用户说明；不改写已完成任务/旧决定正文。不在路线另维护一份实时状态。交Mika独立审查后由用户决定是否提交及交下一卡。若需改变既定产品范围先报告；纯工程落地与测试不再推给用户设计。

### 执行范围备注

- `config.py` 仅抽取共用的只读 TOML 解析，并增加历史查看路径解析。viewer 仅读取该 HOME 的 `session_path` 和默认路径；显式文件参数跳过配置。后端的环境回退入口保留原语义。
- viewer 与 `--telegram` 在两个进程中并行运行，单次命令仍只选一种入口。刷新只重新读所选文件，采用现有 Textual 卡片和 Ctrl+R/刷新按钮。相关说明同步 README，保留已完成卡及旧决定正文。

### 2026-11-20 执行记录 · 待 Mika 独立审查

- 基线 `6b1acbcd1db1e4d6e7850644fd09c35f962c4a87`。`palbot --history [--history-file 绝对路径]` 启动独立 `HistoryViewerApp`。显式路径优先且跳过配置，无该参数只用 `load_history_path()` 解析当前 HOME 的 TOML `session_path`，缺省使用 `~/.palbot/main.jsonl`。依原后端语义，相对 TOML 路径仍相对各进程的启动目录。后端路径若来自环境覆盖，使用显式绝对路径。
- `read_history_readonly(path) -> ReadonlyHistory` 以只读、非阻塞方式打开普通文件，按打开时的大小读取，避免活写入不断延长本次刷新。不抓写锁、不创建目录。完整的坏行计数，只有换行收口的记录才显示，未收口尾行提示稍后刷新。缺文件显示无历史，打开或读取失败提示原因，界面可保留上一份已读内容。交互入口的修复逻辑仍在 `load_history` 内。
- 查看器和交互 TUI 共用消息、工具结果和文件引用渲染。没有消息输入及审批入口；正文中的命令样式只展示。Ctrl+R 或按钮手动刷新，贴底时跟随新内容，翻阅时恢复原滚动偏移并按新内容长度收敛。原子替换时重新打开同路径。文件引用只读历史里的记录；Telegram 专有气泡和后台实时进度没有新增历史镜像。
- Textual 假驱动验证显式路径、默认配置、损坏完整行、活写入的 UTF-8 半行及补齐、原子替换、滚动位置、读权限错误和关闭边界。阻断环境加载、客户端、Runtime、Telegram、主实例锁和历史写路径后仍可正常查看，实际比较了历史文件哈希及 mtime，显式路径的独立 HOME 为空。临时子进程持真实实例锁模拟活 writer，查看器退出时子进程仍在运行，测试放行后确认已经退出。
- 080 专项 17 项通过（3.00 秒）。Mika 留存的仓外独立用例 47 项复跑通过（40.15 秒，6 个既有 PTB 弃用警告）。首轮专项的两处断言误把 pytest 预建临时 HOME 当作了 viewer 创建，调整夹具后专题全通过。测试使用既有 uv、独立 HOME、临时副本、固定 basetemp 及继承式 Python TCP/DNS 审计阻断。
- 真实 Telegram、模型与实际终端的人工体验未实测。Python 审计未覆盖 OS 级全命令网络，070 的 TUI 退出竞态与既有 TUI 通知偶发失败分别未归因。081 的依赖仍为 079。
- 最终隔离全量 950 项仓内用例通过（172.93 秒，含 17 项专项）；既有 TUI/CLI、退出信号和 073–079 关键回归另跑 338 项通过（148.97 秒，属仓内全量子集）。CLI 帮助、Ruff、82 张任务卡一致性、diff 及新增文件尾空格检查通过。四个固定 basetemp 内据随机 nonce 班次/作业登记及写入者见证核对 311 个自建 PID，其中 309 个受管组，均已退出。仅实施 080，未暂存、提交或推送。

### 2026-11-20 Mika 独立审查 · 通过

- 审查基线 `6b1acbcd1db1e4d6e7850644fd09c35f962c4a87`；未自行修改业务代码。隔离目录 `/Users/zzp/palbot-080-review-qg_5t5vq`。
- 新解释器从 CLI 导入到 Textual 假驱动打开并退出 viewer，拦截环境加载、模型 client、Runtime、Telegram、主实例锁和历史 writer；显式历史路径跳过配置及其他历史，独立 HOME 零新增，历史 hash/mtime 不变。未指定路径时只读 HOME 的普通 TOML；异常配置不修写。`--telegram` 与 `--history` 的共存是两进程并行；同次命令混用被拒绝，未启动任何后端。默认原交互入口保留。
- 独立验证 UTF-8 半行/补齐、重复记录不去重、损坏完整行、打开时文件长度界限、原子替换、字面文本、贴底跟随和翻阅位置。真实 Textual 键盘与按钮刷新事件不会用旧结果覆盖新记录；仅并发直接调用内部 action 的探索不属于现有事件入口，不计为生产竞态。保留作者的权限错误、活 writer 持实例锁、退出 viewer 不停后端测试，并在本轮仓内实跑。
- 隔离全量 950 项仓内用例通过（181.04 秒）；080 专项及原 TUI/CLI、会话、Runtime、审批、文件与退出信号合并子集 114 项通过（29.80 秒，含 17 项 080 专项，不与全量重复计数）。既有 073–079 独立回归 47 项通过（44.54 秒，6 个 PTB 弃用警告），本轮新增独立 7 项通过（2.30 秒）。首次子集命令误写不存在的测试文件，收集失败后改正重跑；最终数字来自改正后的真实执行。Ruff、82 张任务卡和 diff 检查通过。
- 仅既有 uv、临时源码副本、独立 HOME、可继承 Python TCP/DNS 审计阻断；不是 OS 级全命令禁网。固定 basetemp 与 Popen 见证核对 531 个 PID 均已退出，265 个临时数据库中关联到见证的 182 个班次/作业进程组均不存在。证据为 `process-cleanup.json`。
- 真实 Telegram/模型、物理断电和真实终端人工体验未测；070 TUI 退出竞态和此前 TUI 通知偶发现象分别未归因。无关规划和未读 `assert/` 保留。未实施 081，按 t1095 仅本地提交，不推送。
