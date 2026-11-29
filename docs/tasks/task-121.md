---
id: task-121
title: Telegram独立入口失效退出
status: todo
depends_on: [task-120]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

独立 Telegram 模式的线程异常结束后主进程仍阻塞等信号，用户无法访问却显示服务存活。体检 F1 真实适配器+假 InvalidToken 已复现。

## 参考的 OSS 实现

复用 [task-069 调研](../research/task-069-telegram-shutdown-signals.md)、[体检 OSS 对照](../research/palbot-v1-engineering-audit.md)（Codex recorder 的 shutdown/失败传播、Hermes 独立生命周期；本轮沿用 PalBot 已有信号管道及 ExitStack，不引入新的宿主框架）。本机 oss-ref 核实相关版本路径如有必要补证据。

## 如何做（技术实现）

__main__.py:39–51 / telegram.py:235–276。让 headless 主线程能获知 Telegram 服务线程终止，复用既有信号唤醒/清理；实现选最小直白回调或等价机制，避免重复写管道、资源已关闭后通知、启动前后失效竞态。主动 SIGINT/SIGTERM 正常退出；非预期终止（含不可恢复启动异常）给安全诊断并非零退出。普通网络重试不触发退出；TUI 混合入口只报告错误，保留本地秘书。无需证明首次轮询成功才打印启动或增加额外 ready 协议，文案不要虚报渠道已连接。

## 要创建或修改的文件

src/palbot/__main__.py、telegram.py；如接线确需小改 tui.py；tests/test_entrypoint_signals.py、test_telegram.py、test_v1_entrypoints.py 或对应测试；README/部署说明必要补充；本卡、STATE.md。

## 验收标准

- [ ] 独立模式用真实 TelegramEntrance 配合假网络/Runtime 复现不可恢复失败，主进程非零退出且走原清理、实例锁释放，不再假活；覆盖启动时和运行中失效。
- [ ] 正常 SIGINT/SIGTERM（含启动过程中、忙碌）回归通过；暂时网络失败后重试不退出；TUI+Telegram 失效后本地可用；不泄露 token。
- [ ] 无额外监督进程、无额外重启或改正式 LaunchAgent。运行定向隔离回归并记录实际结果。

每卡运行对应隔离定向回归、Ruff、任务一致性与 diff 检查；三卡全部完成后统一运行隔离全量（不要求每卡重复全量），记录实际失败与限制，禁止隐藏偶发失败：

```sh
sh scripts/test_background_workflow.sh tests
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不加 watchdog、健康检查服务、自动重启或通用生命周期框架，不改受管 Shell、任务恢复、Telegram 入出箱和重试协议。

## 备注

依据[决定049](../decisions/049-V1工程收口首批故障隔离.md)；用户批准一次派发 121–123，逐卡实施，最终全量一次。
