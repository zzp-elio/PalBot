---
id: task-069
title: Telegram 独立入口响应 SIGTERM 并复用退出清理
status: done
depends_on: [task-068]
created: 2026-11-19
---

开始前先读 AGENTS.md 和 STATE.md。

本卡是 Telegram 常驻运行边界的最小切口：既有 `--telegram` 不缺运行入口，缺的是 SIGTERM 能进入受控退出。只准备本卡，用户转交并明确要求执行后再认领；不因上一卡完成而自动编码后续架构。

## 为什么做

`src/palbot/__main__.py:5–26` 已用唯一 Runtime 启动无界面 Telegram，但永久等 Event，只捕获 KeyboardInterrupt。没有 SIGTERM 处理，Mac 上终端或将来的服务管理器发正常终止信号时，Python 默认直接退出，不保证走上下文的清理。

当前已有 `runtime.stop()`、`Runtime.close()`、`TelegramListener.close()` 与实例锁，不能重复造一套守护服务。要补的是把 SIGTERM 导向现有停止和资源释放，并证明不会误启动 TUI、不绕过实例锁、不丢下入口线程。

## 参考的 OSS 实现

先读 [本卡证据笔记](../research/task-069-telegram-shutdown-signals.md) 和 [决定 029](../decisions/029-Telegram独立入口的退出信号.md)。

- nanobot `955b1edd9938fea1480e331178bbdce7301b75e2`，`/Users/zzp/zzp/oss-ref/nanobot/nanobot/cli/gateway_runtime.py:166–216`：SIGINT/SIGTERM 先登记 shutdown Event，提供 handler 恢复；借通知和统一收尾，不搬其多任务强制取消和网关框架。
- Hermes `1fcc57e6d23052e46265efc30b57c7e9a971e08b`，`/Users/zzp/zzp/oss-ref/hermes-agent/gateway/run_bootstrap.py:628–640`：主线程统一登记停止信号；只借主线程边界，不搬重启、接管、标记文件或 watchdog。
- 复用 task-067 控制流程账本中 OpenClaw 的 shutdown 对照，区分正常清理和硬杀不能走清理的事实；本卡不采纳启动后自动恢复任务。

## 如何做（技术实现）

1. 在 `--telegram` 的主线程生命周期中接 SIGTERM，转换成停止请求并唤醒现有等待；保持 Ctrl+C 的现有退出体验。信号回调只做轻量通知，不在 handler 中 join、网络操作、关闭 client、拿 Runtime 锁或跑资源清理。
2. 正常控制流先调用 `runtime.stop()` 停收/取消当前秘书回合，再退出 Telegram 和 Runtime 的上下文，复用现有清理与实例锁。异常也经 finally 清理，不能只给 KeyboardInterrupt 分支加补丁。重复收到停止请求应幂等，不能再次异常打断清理；本卡不新增「第二次信号自动强杀」语义。
3. 退出或初始化异常后恢复原信号处理器，限制影响于独立 Telegram 模式。不在模块 import 时全局装 handler，不改变 TUI/兼容 CLI 的信号行为。信号发生在注册后、等待前或部分启动时不能漏掉；已请求停止后不再启动新的主回合/轮询，已经取得的资源走现有上下文释放。
4. 保留真实启动错误的非成功结果，不把配置/初始化异常吞成正常停止。SIGTERM 的正常受控退出可返回成功；不声称 SIGKILL、断电或卡住的 SDK 请求也能优雅结束。
5. 单元测试使用 fake Runtime / fake Telegram 与安全的信号回调模拟。再用独立 Python 测试子进程和临时 HOME 验证真实 SIGTERM，内部入口组件全部替换成假对象，不启动真实 Bot、模型或 PTB 网络轮询。父测试设置有限等待和 finally 回收子进程，不能无界等待或给 pytest 主进程发送终止信号。
6. 更新既有 `test_headless_switch_and_help`；如等待函数需要参数化，连同假入口测试一起最小调整。复用现有 Runtime 取消、ShellJobs 回收与第二实例被挡的回归，不重做其实现。不借本卡改模型取消能力或保证期限。

## 要创建或修改的文件

- 修改 `src/palbot/__main__.py`：独立 Telegram 入口的停止信号与 finally 边界。
- 修改 `tests/test_telegram.py`：现有 headless/帮助路径及轻量假对象回归。
- 可新增 `tests/test_entrypoint_signals.py`：隔离信号子进程夹具与 handler 恢复测试；若已有测试文件足够则不新增。
- 修改 `docs/testing.md`、`README.md`：只同步独立入口退出方式和真实限制，不写成部署/恢复机制已完成。
- 修改 `STATE.md`、本卡：认领、实际验收和未验证项。029 如需补执行事实只追加实施记录。
- Runtime、Telegram、工具、配置和权限模块原则上不改。如发现本卡无法在该边界完成，先记具体原因交用户/Mika，不顺手扩大成生命周期重构。

## 验收标准

1. 无 TUI 的假入口子进程就绪后，父进程只向该测试 PID 发 SIGTERM；观察停收/取消请求、Telegram 清理、Runtime 清理及退出顺序，无未捕获信号异常。测试资源均在临时目录，退出后子进程已 wait 回收。
2. 空闲与模拟忙碌各验一次；忙碌时先收到 `runtime.stop()`，再清理入口，不等待模型「自己答完」才发停止请求。不把假对象成功说成真实 SDK 已验证。
3. 通过现有真实 `instance_lock` 配合 fake Runtime/Telegram 的子进程夹具，确认停止后另一个测试进程能取同一临时 HOME 的锁；同时保留第二实例在读配置/修复历史前被拒的既有测试。
4. SIGTERM 发生在进入等待前、部分启动时以及重复停止均不漏请求；退出/异常后 handler 恢复。初始化失败保持原错误，不新增后台重试或自动重启。
5. 现有 Ctrl+C、帮助、缺 Telegram 配置、非 headless 的分派行为保持；默认不限轮的两个新回归也继续通过。
6. 在隔离配置、禁止真实网络、既有 uv 环境中运行 `uv run --no-sync --offline --no-env-file pytest tests/test_telegram.py tests/test_runtime.py tests/test_agent.py`，若新增信号文件一并运行；再按条件运行全量离线测试，结果如实记录。临时副本应包含假测试所需的示例配置/任务资料，pytest 临时目录放在项目副本外，不读真实 `.env`。
7. `uv run --no-sync --offline --no-env-file ruff check src tests scripts --no-cache`、`python3 scripts/check_tasks.py`、`git diff --check` 通过。缺依赖则报告，不联网安装。完成写回同卡供 Mika 独立审查，不自行提交。

## 不要做的事

不运行真实 PalBot/Codex，不调用真实/付费 API，不读真实 `.env`、日志、现网会话或 `assert/`，不碰运行实例或其锁。不得发送信号给非本测试创建的进程。不安装/启动 LaunchAgent，不造新 daemon、IPC/TUI 订阅协议、持久消息队列、SQLite/outbox、Worker、预算、自动重试/强杀或压缩。不得改审批 scope、安全底线、默认不限轮行为；后端退出清理不等于 Worker 日常协作停手，两者不混用。不 commit/push，不夹带他人 dirty 内容。

## 备注

- 前置 task-068 已审查通过并本地提交；本卡为 `todo`，还没有实施。
- 029 只补独立入口的退出信号，不替代 024 的单 Runtime/实例锁/主历史或 005 的当前回合取消契约。
- 不新增需要用户拍板的入口或权限规则；代码若揭示重要产品分歧再报告。启动配置稳定化、适配器死亡检测、可靠消息和 Worker 继续分别落卡，不当作本卡已解决。

### 2026-11-19 执行记录 · 待 Mika 审查

- 在 `src/palbot/__main__.py` 的 `--telegram` 主线程登记 `SIGTERM` 和 `SIGINT`。回调只记停止请求并向私有管道写一个唤醒字节。主线程可以阻塞等待，信号先到也能读到该字节。启动阶段在取得资源、启动 Runtime 和启动 Telegram 之间检查停止请求。正常控制流先调用 `runtime.stop()`，再通过已有上下文关闭 Telegram、Runtime 并释放实例锁。退出后恢复原信号处理器并关闭管道。启动异常仍向调用方传播。处理器中避免加锁的依据见 [Python 信号与线程文档](https://docs.python.org/3/library/signal.html#signals-and-threads)。
- 在 `tests/test_entrypoint_signals.py` 用隔离子进程向空闲和忙碌的假服务发真实 `SIGTERM`，另测真实 `SIGINT`。核对停止和模拟取消先于关闭 Telegram、Runtime，子进程正常返回且被回收。使用现有真实实例锁核对运行期间阻止竞争进程、退出后另一进程可以拿锁。模拟回调覆盖启动中与进入等待前停止、收尾中重复请求、正常和异常退出后恢复处理器，以及 CLI/TUI 分派。补测缺 Telegram 配置退出和已有假应用的轮询收尾。README 和测试指南已同步。
- 定向离线回归 **84 项通过（12.18 秒）**。运行 `uv run --no-sync --offline --no-env-file pytest tests/test_telegram.py tests/test_runtime.py tests/test_agent.py tests/test_entrypoint_signals.py`。覆盖原有的第二实例启动保护、56 轮工具后答复及超过 50 轮后仍能取消。
- 全量离线回归 **734 项通过（44.08 秒）**。使用同一环境运行 `uv run --no-sync --offline --no-env-file pytest`。两轮均在临时源码副本和临时 HOME 内，使用现有 uv 环境，pytest 临时目录放在项目副本外；Python 审计钩子屏蔽 IPv4/IPv6 网络操作和 DNS，并用本地连接探针确认生效。首轮用系统级断网沙箱得到 83 通过、1 失败，失败项是既有 Agent 用例启动嵌套 macOS 沙箱时被系统拒绝。换断网方式后，原失败项在两轮回归中均通过。
- `uv run --no-sync --offline --no-env-file ruff check src tests scripts --no-cache`、`python3 scripts/check_tasks.py`（69 张卡一致）及 `git diff --check` 均通过。
- 未验证真实 Telegram 网络关闭、真实模型 SDK 请求卡住时的表现、实际 launchd 管理、SIGKILL 或断电。既有 Telegram 线程回收没有总等待上限，本卡没有给退出耗时设保证。未触碰运行实例，未安装依赖，也未提交或推送。实现与离线验收已完成，等 Mika 独立审查。

### 2026-11-19 Mika 独立审查与提交记录

本卡实现已完成并经独立审查通过，无阻断代码问题。上文备注的 `todo` /「没有实施」是开卡时的历史说明，当前以 frontmatter 和 STATE.md 的 `done` 为准。Mika 在临时源码副本、独立 HOME、向测试子进程传递的网络阻断下，独立运行四组定向回归：84 项通过（12.88 秒），Ruff、check_tasks、diff 检查通过；Codex 的全量 734 项为其执行记录，未独立重跑全量。未验证真实 Telegram、SDK 卡住、launchd、SIGKILL 或断电。用户 t1089 授权本地提交，不推送。
