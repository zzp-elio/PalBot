# task-069：Telegram 独立入口退出信号的窄范围证据

2026-11-19（北京时间），本机静态核查；未启动 Bot、参考项目或网络请求。本笔记只补正常服务退出，不重新调研整个 Worker 生命周期。

## 现有事实与缺口

- `src/palbot/__main__.py:5–26`：`Event().wait()` 永久等待，只有 `except KeyboardInterrupt: runtime.stop()`；没有 SIGTERM handler。
- `src/palbot/runtime.py:141–161,402–442`：已有停收/取消、ShellJobs 清理、受限 join、关闭历史写入和实例锁的上下文。不要把它描述成已实现任意阻塞 SDK 的瞬时中断。
- `src/palbot/telegram.py:169–180,243–271`：已有独立入口线程及轮询/发送收尾。
- `tests/test_telegram.py:458–478` 只模拟等待函数抛 KeyboardInterrupt；`tests/test_runtime.py:205–232` 已覆盖第二实例在加载环境和修复历史前被拒。因此不新造 headless 入口或单例锁，只补 SIGTERM 和真实测试信号的闭环。

## 源码证据与取舍

| 来源 | 核实范围 | 借鉴 / 不借鉴 |
| --- | --- | --- |
| nanobot `955b1edd9938fea1480e331178bbdce7301b75e2` | `nanobot/cli/gateway_runtime.py:166–216` `_install_gateway_shutdown_handlers`，SIGINT/SIGTERM 设置 Event，提供 restore | 借轻量通知和恢复。它第二次信号取消任务的机制不照搬。 |
| Hermes `1fcc57e6d23052e46265efc30b57c7e9a971e08b` | `gateway/run_bootstrap.py:628–640`，仅主线程安装 SIGINT/SIGTERM 回调 | 借主线程边界，不复制 SIGUSR1 重启、接管或服务管理。 |
| OpenClaw（复用证据，非本轮重读源码） | [task-067 控制流程账本](task-067-oss-control-flows.md#oc1)，`f77032845` 的正常 shutdown/硬退出对照 | 区分优雅退出和强杀保证；不复制自动恢复 root。 |

```python
# nanobot gateway_runtime.py:185–190,208–216（节选）
shutdown_requested = True
# ...
shutdown_event.set()
shutdown_signals = [signal.SIGINT, signal.SIGTERM]
# ...
def restore() -> None:
    # 原实现移除 loop handlers 并恢复 fallback 的 previous_handlers
    ...
return restore
```

```python
# Hermes run_bootstrap.py:631–638（节选）
if threading.current_thread() is threading.main_thread():
    handlers = [(sig, shutdown_signal_handler, (sig,)) for sig in (signal.SIGINT, signal.SIGTERM)]
    # ...
    loop.add_signal_handler(sig, handler, *args)
```

这是机制证据，不是要求把同步 PalBot 改成 asyncio 服务。建议在独立入口用轻量停止通知，正常控制流先停 Runtime 再退出现有上下文。初始化期间收到信号需记住请求，但不声称能立刻打断每个阻塞初始化函数。测试用 fake 服务和临时 HOME 的子进程，不启动正式 Bot；真实进程信号测试由父进程设超时并回收。

实施前边界见 [决定 029](../decisions/029-Telegram独立入口的退出信号.md)、[task-069](../tasks/task-069.md)。未验证实际 launchd、真实 Telegram 网络收尾或被 SIGKILL 后的情况。
