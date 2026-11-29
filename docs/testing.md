# PalBot · 测试架构与测试用例指南（testing.md）

> 本文档用于清晰记录 PalBot 的测试设计原则、各测试模块的实际价值，以及它们各自防范的翻车场景。
> 保持极简设计，不堆砌无意义的覆盖率。

---

## 一、测试设计哲学与铁律

1. **绝对离线与真实隔离**：
   - 单元测试与集成测试**严禁访问外部真实网络**，避免 CI/CD 受制于网络抖动、API 额度或模型响应波动；
   - 采用轻量可控的假客户端（`FakeClient` / `FakeStreamClient`），精确模拟 OpenAI Responses API 的 SSE 事件流与异常；
2. **痛感先行（每个测试都有现实代价）**：
   - 绝不为“形式覆盖率”堆砌测试；
   - 每一个测试用例都 1:1 锚定历史上真实踩过的坑（如加密推理 400 崩溃、未配对工具调用、网络乱序串味、Ctrl+C 脏写）。
3. **自包含与免维护**：
   - 使用 pytest 原生 fixture（如 `tmp_path`、`monkeypatch`、`capsys`）；
   - 测试数量和用时以 `uv run pytest` 的输出为准。

---

## 二、测试文件速查清单与防护场景

以下模块覆盖从消息协议到 CLI、TUI 和后台任务的主要回归：

| 测试文件 | 测试的核心内容 | 防范的真实翻车场景（痛感） |
| :--- | :--- | :--- |
| **`tests/test_tui.py`** | Textual 现代双视口 TUI 应用、三段式布局、底部固定 Composer 输入、多槽并发卡片渲染（思考与正文物理隔离）、忙碌插话排队反馈、Ctrl+C 中断、提示词缓存展示、上下方向键（↑ / ↓）输入历史回放与双模入口 | ① 传统单行 CLI 光标随流式吐字满屏乱晃；<br/>② 思考流与正文流同时到达无法并列渲染；<br/>③ 忙碌打字插话丢失或未即时反馈；<br/>④ 终端频繁打命令无法回溯上一条输入导致低效；<br/>⑤ 缺乏类似 Claude Code / OpenCode 的专业终端质感。 |
| **`tests/test_agent.py`** | 核心 Agent 循环、多轮工具调度、中途插话（多条排队插话原子合并为单条规范 user 轮次）、缓存 Key 保留、推理密文失效自愈 | ① 56 个工具回合后仍可正常答复，第 51 轮取消后停止请求与工具执行，并保留调用配对和实际轮数日志；<br/>② 中转站换账号报 400（墓碑自愈重试一次）；<br/>③ 中途插话破坏前缀导致缓存失效；<br/>④ 连续分段插话产生多个离散 user 气泡破坏轮次交替与模型注意力。 |
| **`tests/test_stream.py`** | 流装配器（`TurnAssembler`）、槽位隔离（`OutputSlot`）、思考逐字流式、异槽缓冲防交错 | ① 网络交错导致不同 item 的字打在同一行变成乱码；<br/>② 思考与正文排版粘连；<br/>③ 中途 Ctrl+C 打断导致未完成文本错乱拼盘。 |
| **`tests/test_stream_lifecycle.py`** | 8 大极端流生命周期的全流程集成测试（打断、网络断流、上游 503 报错、乱序 3-1-2-0 到达、原子落盘时序） | ① 纯思考中途按 Ctrl+C 导致历史留下半截垃圾数据；<br/>② 上游网络断流导致状态假死（抛 `StreamIncompleteError`）；<br/>③ 流中途写盘导致失败后产生不可逆的脏数据。 |
| **`tests/test_wire.py`** | 协议适配层（`to_wire`、`build_input`、`LOCAL_KEYS`、墓碑过滤） | ① 将本地字段（如 `interrupted`）发给 API 触发官方网关 `400 Extra inputs`；<br/>② 回传带 `id` 的消息破坏官方父子调用配对；<br/>③ 过滤失效的旧推理项。 |
| **`tests/test_session.py`** | 会话历史 JSONL 单文件持久化、未配对工具调用的自动安全修补 | ① 进程重启后历史丢失；<br/>② 用户在工具执行中途按 Ctrl+C，导致 `function_call` 缺乏对应的 `output`，下次请求直接触发官方 400 配对报错。 |
| **`tests/test_tools.py`** | 文件与 Shell 工具、模式审批、沙箱路径检查和输出处理 | 所有模式都拒绝敏感文件。沙箱开启时，文件工具也会拒绝工作区外路径。 |
| **`tests/test_input.py`** | 后台 daemon 线程异步采集 stdin、线程安全队列、退出命令拦截、插话提取、TTY 硬件回显隔离（`suppress_echo`）、中断/退出安全还原、底层输入缓冲冲刷（`flush_pending_tty_input`） | ① 主线程阻塞在 `input()` 导致无法响应 Ctrl+C；<br/>② 用户在模型忙碌时打字被丢弃；<br/>③ 退出命令 `/exit` 误发给模型；<br/>④ 流式吐字时键盘按键争抢光标导致界面文字撕裂揉碎；<br/>⑤ 程序退出后终端 TTY 损坏失去回显。 |
| **`tests/test_cli.py`** | 命令行交互终端 REPL、流式打字与整句打印切换、排队输入回放、流式回显抑制与插话捕获反馈集成 | ① 流式打字末尾漏换行导致界面黏连；<br/>② 中断后残留的排队输入被静默吞掉；<br/>③ 用户中途插话缺乏明确确认反馈。 |
| **`tests/test_config.py`** | 配置加载（TOML 校验与优先级、`.env` 密钥、旧环境变量回退、默认路径） | ① 配置拼错或缺失时给不出明确提示；<br/>② 新配置覆盖规则破坏旧启动方式。 |
| **`tests/test_smoke.py`** | 极简冒烟测试（包导入、结构完整性） | 环境损坏或模块语法错误在最早阶段被拦截。 |
| **`tests/test_security.py`** | Shell 拆段、权限模式、底线及精确授权 | 防止只读判断或权限优先级回退。 |
| **`tests/test_logs.py`** | 用临时目录验证 TUI/CLI 日志、工具实际参数、脱敏截断、真实成败和轮转 | 防止凭证或对话正文落盘，并避免把工具失败记成成功。 |
| **`tests/test_sandbox.py`** | Seatbelt 规则生成、路径转义和规则顺序 | 避免错误规则开放本应保护的路径。 |
| **`tests/test_sandbox_live.py`** | 在 macOS 的 sandbox-exec 中执行本地命令 | 验证实际文件访问与证书限制，需 macOS 原生沙箱。 |
| **`tests/test_tui_approval.py`** | TUI 审批弹窗、按键和授权回调 | 防止取消、拒绝和本会话授权被误处理。 |
| **`tests/test_turn_control.py`** | 取消令牌、关闭流和取消等待审批 | 确保协作式中断能解除阻塞。 |
| **`tests/test_media.py`** | 媒体识别、压缩和内容寻址存储 | 防止媒体重复保存和错误识别。 |
| **`tests/test_tools_multimodal.py`** | 文件工具返回图片和音频、写入媒体存储 | 防止多模态读绕过权限或让会话膨胀。 |
| **`tests/test_wire_multimodal.py`** | 将本地媒体引用装配成 API 输入 | 处理缺失附件并避免把本地字段发给 API。 |
| **`tests/test_multimodal_dual_basket.py`** | 用户文字与附件独立暂存，提交时合并 | 防止多附件与正文串位或被提前发送。 |
| **`tests/test_v1_store.py`、`test_v1_inbox.py`、`test_v1_runtime.py`** | 五表、统一 Inbox、秘书回合注入和历史 | 防止受理重复、消息错序和旧历史被当成新待办。 |
| **`tests/test_v1_worker.py`、`test_v1_jobs.py`** | 真实临时 Worker/Shell、班次边界、共享管理和停写 | 防止并发重写、退出后留作业、重启误执行旧班。 |
| **`tests/test_v1_entrypoints.py`、`test_v1_workflow.py`** | 生产装配、Telegram 游标与媒体、真实临时 Worker/Shell 全链 | 防止入口脱节、发送失败造成内部重放，以及卸载后更新状态栏。 |

---

## 三、常用测试与规范检查命令

在本地终端运行：

```bash
# 1. 运行全部单元与集成测试
uv run pytest

# 2. 运行代码规范检查
uv run ruff check .

# 3. 运行任务卡与 STATE.md 强一致性检查
uv run python scripts/check_tasks.py
```

### Telegram 独立入口退出回归

`tests/test_entrypoint_signals.py` 在临时 HOME 里用假 Runtime 和假 Telegram 启动测试子进程。测试只向自己创建的进程发送真实 `SIGTERM` 或 `SIGINT`，核对停收和取消、关闭顺序及实例锁能否重新取得。另用模拟回调覆盖启动中停止、重复信号与处理器恢复。`tests/test_telegram.py` 使用假的 Telegram 应用验证实际适配器的关闭流程。测试期间不接真实 Telegram、模型 API 或正在运行的 PalBot。真实网络收尾和 SDK 卡住时的退出耗时需要另行验证。

```bash
uv run --no-sync --offline --no-env-file pytest tests/test_entrypoint_signals.py tests/test_telegram.py tests/test_runtime.py tests/test_agent.py
```

### V1 后台任务隔离回归

脚本使用已有 `.venv`，在源码副本、临时 HOME、任务库与会话中运行。Python 测试进程的 IP 网络、DNS、原工作区和真实 PalBot 私有目录访问受审计拦截。夹具只启动受控的 Worker 和 Shell，记录进程见证以供退出后核对。

```sh
sh scripts/test_background_workflow.sh
sh scripts/test_background_workflow.sh tests
```

Telegram 入口夹具使用实际 SQLite 收件账本和假的 Telegram 应用。真实 Shell 的 TUI 通知验收分别核对会话 JSONL、界面卡片和 SQLite 待处理状态。达到连续自主唤醒限制后，第六条通知留在账本，用户发来新消息后才进入模型上下文和界面。

### 安装包验证

用 `uv build --offline --no-sources` 构建 sdist 和 wheel，把 wheel 安装到临时环境后，从源码树之外运行 `palbot --help` 和 `python -m palbot --help`。包内资源与真实子进程的验证方式见[目录迁移验收](research/palbot-v1-package-layout-plan.md#安装包验证)。

### 上下文压缩

离线用临时 JSONL、任务库和假模型。验证响应组闭合、写入故障、原文投影、正常触发、紧急重试、Dream 期间输入入箱和 Worker 跨班。可在隔离夹具中运行专项或全量。

```sh
sh scripts/test_background_workflow.sh tests/test_session_compaction.py tests/test_compaction.py tests/test_compaction_runtime.py tests/test_compaction_worker.py
sh scripts/test_background_workflow.sh tests
```

真实中转用独立临时目录、合成会话和测试进程内的低阈值。分别观察秘书摘要、保留真实工具调用及结果后的重新请求，以及同一 Worker 会话跨两个班次。核对输出预算、终止输出快照、用量和推理项回放。短历史的验证覆盖协议与调用链，窗口容量仍需另测。实际结果见 [task-104](tasks/task-104.md)。

### MIRIX 长期记忆

离线覆盖 REST 与只读 Core、JSONL 字节游标、压缩前登记、迟到写回和自动召回固定投影。项目隔离脚本全量覆盖共用入口、后台任务和禁用记忆路径。

```sh
sh scripts/test_background_workflow.sh tests/test_memory.py tests/test_memory_sync.py tests/test_memory_passive.py
sh scripts/test_background_workflow.sh tests
```

真实服务使用独立实例和合成会话。先写入两次不同日期的事实及一次更正，触发压缩，收集 sidecar 和回执。用空短期上下文再次提问，并用关闭记忆的会话作对照。记录首响、用量与证据，模拟端口断开和回合停止。运行方式与测量结果见 [本机部署](deployment/mirix-local.md) 和 [V1 验收](research/palbot-mirix-memory-v1-validation.md)。
