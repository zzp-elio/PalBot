---
id: task-081
title: 后台任务全链路验收与发布说明
status: done
depends_on: [task-079]
created: 2026-11-19
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

各模块通过不等于老板交代一件事就能可靠交付。本卡把正常用法串起来，验证承诺与限制，给Mika和老板一份可重复的验收证据，而不是再加新功能。

依赖：[task-079](task-079.md)。这是t1090提前编排的实施卡，只有本卡被用户转交才执行；后续卡不自动开工。

## 参考的 OSS 实现

复用固定版本13目录筛查及四OSS控制流程账本；不新增大调研。模型理解评测与确定性程序测试分层，避免把假模型工具选择等同自然语言能力。 证据入口：[生命周期审计](../research/palbot-worker-lifecycle-oss-audit.md)、[能力审计](../research/palbot-background-capability-audit.md)、[进度专题](../research/palbot-worker-progress-design.md)、[控制流程账本](../research/task-067-oss-control-flows.md)。固定版本阅读证据不等于运行验证。

## 如何做（技术实现）

本轮统一口径以[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)为准；旧决定正文保留历史，新契约直接落实在下述规则。

输入：[主设计](../research/palbot-secretary-and-workers-design.md)、[完整路线与共同契约](../research/palbot-background-implementation-roadmap.md)、[决定034](../decisions/034-后台汇报由秘书路由Telegram.md)、前卡实际实现及执行记录；当前状态只认STATE。 Worker默认与Shell边界按[038 默认与Shell边界](../decisions/038-Worker默认Turbo且不额外启用沙箱.md)；037旧提议不构成启用条件。

1. 以路线的需求→卡→验收映射逐项回指真实测试和用户说明；前卡已测结果可复用但关键跨层场景必须串一次。新增集成夹具只用fake模型/fake TG、临时HOME/项目和真实自建Worker子进程，启动入口也注入假组件，禁止触及真实配置/网络。
2. 正常长链：Telegram交调研→秘书派工后继续闲聊→Worker问一句→准确答复后原人续做→交一版→第二天同任务再改→旧版可读→五班与同仓排队→正常停手保存。状态task/sub/run、正文和通知关联全程可审计。
3. 交接矩阵选关键崩点，不另建生产框架：消息ACK前后、run完成撞追加、审批否决/晚到、Shell组长先退、强停/父退出、DB/文件失败、TG回执unknown、重启不续工及直接状态/强停入口。复用各卡失败注入，证明“未确认不能声称成功”的边界。
4. 同步用户使用文档/架构已实现范围，不重写历史决定。区分单元/集成实际结果、Mac真实夹具、尚待用户真实TG手测；真实手测只给清单不擅自执行。自然语言找昨天任务/何时派工单列人工对话评估，不把mock作为证明。
5. 如全量pytest受离线依赖/环境限制，记录精确命令与失败归因，不能删测试/装新依赖伪通过。性能记录仅描述假组件观测，不给真实模型秒级承诺。Optional082、记忆/压缩/完整TUI客户端不作为本期验收缺陷。

6. 核心依赖到079，080辅助查看独立、不阻Telegram发布；其未实施须准确列为辅助能力未验，不假称完成。正常验收必须包含“先记一下，配图用第二张”“先停，图用第二张”“昨天那份再补一节”“我回复的就是这条提问”，最后一条用真实格式fake Telegram reply_to元数据验证问题映射，不靠文字猜。

## 要创建或修改的文件

新增/整合 `tests/test_background_workflow.py` 与安全可重复夹具，复用前卡测试不复制成另一套实现；同步README/用户文档、主设计实现映射、路线证据链接、本卡/STATE。若发现业务缺陷先报告最小修复，不借验收卡无边界改架构。

## 验收标准

- 默认与边界沿038：Worker为Turbo且不套沙箱；默认Shell不依赖Seatbelt可用性，角色/受控文件路径/单次审批/受管作业归属仍验收。现有可选沙箱分支不等于Worker默认；不要求无沙箱Shell证明目录隔离或可强停任意脱管进程。
- 四句日常话术分别断言纯存不启动、材料+暂停原子、原task/sub续做、TG原生reply精确question；再测旧queued续做只一班。
- 074启用闸门的三报告/三输入崩点、TG关闭阻塞、基础进度、审批撞退出、双图与旧版、超5事件冷却汇报全部回归；080未done不阻本卡核心验收。

- 全链正常场景可用一条离线pytest命令重复跑，五班满载秘书仍响应；同任务跨日身份与固定版保持、默认不限轮与显式取消仍正确。
- 关键故障场景均有真实断言，不只检查日志打印/exit0；临时进程最终全回收、测试网络被阻断、真实HOME无写入。
- 运行070–079相关回归，080已完成时再加其独立回归及可用的全量pytest、ruff、任务规范、diff检查；每项列实际pass/skip/fail，不引用Codex自报代替执行。
- 输出用户验收步骤及明确未实现范围；仅在依赖卡均done且Mika审查后建议发布，不自动commit/push/启动真实Bot。

按路线离线隔离说明，用既有环境 `uv run --no-sync --offline --no-env-file pytest ...`，子进程有限超时/finally回收；另跑ruff、`python3 scripts/check_tasks.py`、`git diff --check`。缺依赖不安装，隔离方案不误伤Mac Seatbelt夹具；实际未测边界写明，不用假API代替真机/真实渠道证明。

## 不要做的事

不新增调度器/大功能、不把真实API手测算成已做，不为凑全绿删边界测试，不夹带记忆、压缩、软件工厂或部署安装。

不读真实.env/日志/live session/assert，不请求付费或真实API，不启动实际Bot/Codex、不装依赖；不擅自commit/push。只可运行隔离假组件和自己创建的有超时测试子进程。

## 备注

追加审查收口依据：[036收口协议](../decisions/036-后台交代续做与可靠交接收口.md)。

对应技术决定：[实施契约](../decisions/034-后台汇报由秘书路由Telegram.md)。

完成后本卡追加实现边界、实际命令结果/未验证项、共用接口签名，更新STATE、对应决定实施记录和用户说明；不改写已完成任务/旧决定正文。不在路线另维护一份实时状态。交Mika独立审查后由用户决定是否提交及交下一卡。若需改变既定产品范围先报告；纯工程落地与测试不再推给用户设计。


### 081 验收范围备注

只增加跨层测试和发布验收说明。测试在临时 HOME 调用生产 `open_runtime("telegram")`，在配置、模型、Telegram 传输和子解释器假模型入口注入夹具；调度、实际 Worker、受管 Shell、账本和固定交付使用现有实现。README 链接发布验收用户指南，主设计与路线只增实现映射和测试证据，决定 034 只追加实施记录。不扩展共享生产接口。

可重复夹具增加 `scripts/test_background_workflow.sh`，只复制必要源码、测试和公开模板，复用已有 uv 环境，在独立 HOME 中注入 Python 审计。默认只运行 081 专项，允许给 pytest 传指定用例以复用同一隔离环境。验收用户指南放在 `docs/guide/06-background-workflow.md`。

### 081 执行记录 · 待 Mika 独立审查

**基线与范围**：HEAD `1d1710dd9c3a27cfbc7718785663791256ac28be`。081 复用 schema 9 和现有生产实现，新增两个跨层用例及隔离运行脚本。未改生产源码。080 作为独立已完成能力跑回归，081 依赖仍是 079。

**本轮核对的接线**

- `Runtime.submit(text, view, attachments=None, *, source_ids=(), question_reply=None, telegram_prepared=False)`。假传输送入真实格式 Telegram Update，经过 `_poll_once` 先持久登记信封与游标；`TelegramInbox.prepare/handoff` 完成媒体交接，Runtime 使用原 source IDs。新 update ID 携带已见 message ID 不再入模。
- `TaskCoordinator.control_task(task_id, action, *, intent_id, message="", attachments=(), question_id=None)`。秘书对仅存材料调用 `send_worker_message`，由协调器走 `message`；续做、停手、回答经 `control_task`。`question_for_reply(owner, message_id)` 依赖已发回执；引用把原 question ID 带给秘书，答复不进入审批。
- `TaskDispatch` 使用五个单班 `WorkerSupervisor`，按 run 调用 `progress(task, *, recorded=None, include_recent=False, include_output=False)`、`signal_pause(run_id)`、`force_stop(task_id, run_id)`。`get_worker_progress(*, sub_id=None, task_id=None, run_id=None, include_recent=False, include_output=False)` 校验归属；Supervisor 的对应入口是 `progress_view(run_id, *, include_recent=False, include_output=False)`。有界现场不占执行锁，不请求模型、扫描历史或哈希文件。schema 9 的 `worker_observations` 保存最后事实和监控指纹，重启显示 `last_recorded` 来源。两轮公开预览合计 ≤4 KiB，当前所属 Shell 末尾 ≤10 行及 4 KiB，输出脱敏。
- `read_history_readonly(path) -> ReadonlyHistory` 返回 `items/bad_lines/partial_tail/missing/error`，不修写、不去重。`run_history_viewer(session_path=None)` 只在独立 `--history` 模式激活。无显式路径时 `load_history_path()` 只读 HOME 普通 TOML；显式绝对路径不读取配置。与 Telegram 共存使用两个进程，同次混用参数仍拒绝。
- `resolve_delivery_artifact(task_id, delivery_id, artifact_id)` 核验明确指定版本。正常链使用真实上传准备、假发送，比对重发旧版和当前工作文件。重启选择最近有效固定内容的判据另外沿用 078，详情、`checkpoint_id`、自建 Worker 拿到的字节一致。

**端到端断言**

- 假 Telegram 交代调研后收到登记事实。首班在受控屏障内等待时，秘书已正常回另一条消息。问题通知的 Telegram message ID 反查原 question，原生引用送入模型后按脚本答复。task/sub 不变、本班变更、答复只有一条、审批表仍空，首次固定交付确实收到。
- 「先记一下，配图用第二张」经假下载、真实媒体验证和入库，保持双图顺序且不开班。推进主历史和 Telegram 时间一天后用「昨天那份再补一节」，真实子解释器得到两图，使用同一 task/sub 交第二版。旧版按 ID 重发仍是第一版字节。另一用例用跨代旧 queued 任务检验无新授权零开工，发送新意图和重复 update 只认领一班。
- 七任务夹具检查五班实跑、两班排队、秘书仍可聊天。空出一个席位后，后排独立任务越过同仓队头先开工。「先停，图用第二张」先注入 SQLite 停手消息写失败，检查材料、状态和停手一起回滚，受管作业仍在执行。正常请求保存两图和暂停，Worker 经收尾工具停止所属 Shell，保存检查点并报告 stopped；确认原作业停写后，才运行同仓下一班。
- 完整 [需求与故障矩阵](../research/palbot-background-implementation-roadmap.md#081-实现与验收证据)由本卡正常链加前卡注入回归构成。每格链接具体用例和状态/副作用判据，包括 ACK、三输入/三报告、075 三轮竞态、原审批、组长先退、父退出、强停、存储失败、已成功前缀与 unknown、恢复不重放、直接任务控制、先停全班再关 Store，以及 079 提醒与冷却、默认 Turbo/不限轮和显式取消。
- 本卡未发现需修改生产代码的故障。初跑三次各有一个新夹具失败，分别修正夹具把「已安排重发」当作已发送、对照了另一入口的停手提示而且重复给出同一个 Shell 调用、把 stopped 收尾报告本身当作可续做检查点的假设。最终等待假传输收到固定字节，并用持久问答回执和明确的 note 检查点验证预期。

[用户上手、真实 Telegram 待验步骤和可重复离线命令](../guide/06-background-workflow.md)已写入 README 导航。请 Mika 先做独立离线审查。发布与真实手测仍由用户另行决定。

**本轮实际验证**（Darwin arm64，Python 3.11.16，PTB 22.8，pytest 9.2.0）

| 执行 | 通过 | 跳过 | 失败 | 用时 |
| --- | ---: | ---: | ---: | ---: |
| 081 专项 `sh scripts/test_background_workflow.sh` | 2 | 0 | 0 | 12.61s |
| 070–079 关键路径 + 080 TUI/CLI 历史及传统回归 | 431 | 0 | 0 | 158.49s |
| 仓内全量 `sh scripts/test_background_workflow.sh tests` | 952 | 0 | 0 | 179.26s |
| Mika 既有仓外 073–080 独立故障用例复跑 | 54 | 0 | 0 | 41.18s |

2 项专项和 431 项关键用例属于 952 项仓内全量的重叠子集。54 项来自 080 审查临时副本的 11 个 `test_review_*.py`，独立复制到本轮临时副本，不计入仓内全量。6 条警告来自既有 Telegram `retry_after` 类型弃用。最终执行均无跳过或失败。统计耗时是当地 Mac 的假组件与夹具运行观测。

关键子集命令（在仓库根目录运行）

```sh
sh scripts/test_background_workflow.sh tests/test_task_*.py tests/test_worker_*.py \
  tests/test_telegram*.py tests/test_agent.py tests/test_entrypoint_signals.py \
  tests/test_history_viewer.py tests/test_session_readonly.py tests/test_runtime.py \
  tests/test_tui*.py tests/test_cli.py tests/test_jobs.py tests/test_logs.py
```

Ruff（`uv run --no-sync --offline --no-env-file ruff check src tests scripts --no-cache`）、任务检查（82 卡）、`git diff --check`、运行脚本 shell 语法和新增未跟踪文件行尾检查均通过。路线 41 个测试行锚点核对可解析。

**隔离与进程见证**：各轮用单独的固定 `--basetemp`、临时源码和 HOME。对父 Python 和使用最小环境的子解释器均验证 IP 与 DNS 审计拒绝，无真实出网探测；此机制不覆盖任意命令的 OS 网络权限。核对专项探索及最终复跑共七轮，从临时账本的随机 nonce、所属作业路径和夹具 PID 文件去重得到 388 个 PID、367 个账本进程组。通过 `getpgid` 和信号 0 核对，见证范围内无残留。清单保存在当轮专项目录 `palbot-workflow.OgFu4IcH/process-witness-results.json`。

**仍待验证**：真实 Telegram、真实模型、真实终端/设备体验，以及秘书找「昨天那份」、判断是否派工、识别自然语言意图和真实响应时延。测试未穷尽物理断电、远端发送结果未知或任意脱离管理的进程。070 的 TUI 退出竞态与 078 审查时的 TUI 通知偶发分别未归因，本轮通过不能代替归因。未启动真实 Bot、未发布或实施 082。

## 独立审查记录（2026-11-20，Asia/Shanghai）

基线 `1d1710dd9c3a27cfbc7718785663791256ac28be`。独立审完整卡、生产接线和需求映射；未自行修改业务代码。确认本卡只新增测试与文档。真实格式 Telegram reply 先交秘书、同 task/sub 续做、run/材料/固定版本/通知、五席同仓公平及协作停手均有实际状态/字节断言，不把假模型脚本当自然语言理解证明。

| 独立执行范围 | pass | skip | fail | 备注 |
| --- | ---: | ---: | ---: | --- |
| 仓内全量首次 | 951 | 0 | 1 | `test_jobs.py:344` 既有 TUI 通知末条 `#6` 断言偶发，未归因 |
| 同一通知用例定向复跑三次 | 3 | 0 | 0 | 同一个用例三轮，不是 3 个不同测试 |
| 仓内全量第二次 | 952 | 0 | 0 | 170.59s；不声称每轮稳定 |
| 081/任务/续做竞态/五席/持久 TG/恢复/079/080 关键子集 | 107 | 0 | 0 | 96.76s，属于全量重叠子集 |
| 文档正常全链命令 | 1 | 0 | 0 | 原脚本 `sh scripts/test_background_workflow.sh tests/test_background_workflow.py::test_telegram_background_workflow`，11.74s；属于重叠复跑 |
| 既有仓外 073–080 独立回归 | 54 | 0 | 0 | 37.93s，未计入仓内全量 |
| 新增仓外对抗与隔离自检 | 3 | 0 | 0 | 4.69s：原生引用原问题并暂停/两图只保存不答复或批准；真实文件已发送但回执超时后重启不重发成功前缀或 unknown；最小子环境继承 DNS/TCP 拒绝 |

仓内 Ruff、82 卡检查、脚本 `sh -n`、41 个测试行锚点与 `git diff --check` 均通过。没有 skip。所有执行使用既有 uv、临时源码、独立 HOME 和固定 basetemp；Python 审计阻断继承至最小子环境，不是任意 Shell 的 OS 禁网或文件沙箱。

证据：`/Users/zzp/palbot-081-review-kizj9p6v/`；独立脚本在其 `source/tests/test_review_081.py`；复现正常链另外保留 `/private/tmp/palbot-workflow.v036vL6Z`。`process-cleanup.json` 关联 Popen PID、随机 nonce 账本及文档链运行：1186 个见证候选 PID、462 个真实账本进程组（含文档链 11 组）均无存活，563 个 SQLite 库只读核对；6 个故意非数据库/空文件夹具单列排除。

限制：真实 TG、真实模型/NLU、真实终端体验、物理断电和任意脱管进程未验；070 退出竞态与旧 TUI 通知偶发分别未归因。未访问真实 `.env`、日志、live session 或 `assert/`，未启真实 Bot/Codex、未安装依赖或触碰运行实例。保护原混合 STATE/主设计/路线规划与其他 dirty；只精确暂存本卡记录。按 t1095 仅本地提交、不推送。082 仍可选，只读卡和现有接口给后续启动提示，不实施、不安装服务。
