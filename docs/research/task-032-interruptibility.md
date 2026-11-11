# task-032：中断边界与本机 SDK 验证

记录日期：2026-11-10。本文记录任务卡审查与本机实验；用户随后授权实施 [task-032](../tasks/task-032.md)，技术决定见 [005](../decisions/005-当前回合的协作式中断.md)。

## 现状和任务卡的可核对证据

- 调研时的 [`PalBotApp.action_interrupt_or_quit`](../../src/palbot/tui.py) 忙碌时只将 `is_busy` 设为 `False` 并显示已中断；`agent_loop` 没有接收到取消信号。随后用户输入会按空闲状态启动新 worker，两个回合可能同时使用同一份历史。task-032 实施后这一描述不再是现状。
- 原任务卡计划传递取消信号、关闭当前流，等 worker 退出后才回到空闲。其 1 秒验收场景使用假流；它本身不能证明本机 SDK 的阻塞网络读取能在 1 秒内退出。
- 任务卡约定忙时 `/exit` 等回合结束，`Ctrl+Q` 则请求取消并约 3 秒后强退；这两种退出行为不同，见下方真实 TUI 验证。
- 普通文件工具见 [`tools.py`](../../src/palbot/tools.py) 的 `write_file` / `edit_file`：它们直接做同步文件操作。任务卡只要求这些工具主要在执行前检查取消，不能据此声称已开始的写入会立即停止或自动回滚。
- 参考的 Hermes 版本 `1fcc57e6d23052e46265efc30b57c7e9a971e08b`：`agent/chat_completion_helpers.py:1042-1056` 的注释称其 stream handle 可以跨线程关闭，同时强调不从外部线程关闭 client；`3765-3776` 则对 socket 关闭竞态有额外说明。该注释不能单独证明 PalBot 使用的 SDK 在阻塞读取时一定立刻唤醒。

## 本机流关闭实验

环境：macOS 27.0.1 arm64，Python 3.11.16，`openai` 3.45.0，`httpx2` 2.16.0。只连接本机 HTTP 服务器，不访问模型服务。服务器先发一个增量、暂停；读取线程收到首个增量后继续等；另一个线程调用 `Stream.close()`。一秒后服务器继续发送并结束。实验将客户端超时设为 4 秒、自动重试设为 0，以缩短等待。

```bash
uv run python - <<'PY'
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from openai import OpenAI

release, first, reader_done, close_done = [threading.Event() for _ in range(4)]
result = {}

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, fmt, *args): pass
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        def emit(text):
            event = {"type": "response.output_text.delta", "output_index": 0,
                     "content_index": 0, "item_id": "msg_1", "sequence_number": 0,
                     "delta": text}
            data = ("data: " + json.dumps(event) + "\n\n").encode()
            self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
            self.wfile.flush()
        try:
            emit("first")
            release.wait(5)
            emit("second")
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
            result["server_finished"] = True
        except OSError as exc:
            result["server_error"] = type(exc).__name__
        self.close_connection = True

server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
server.daemon_threads = True
threading.Thread(target=server.serve_forever, daemon=True).start()
client = OpenAI(api_key="local", base_url=f"http://127.0.0.1:{server.server_port}/v1",
                timeout=4, max_retries=0)
stream = client.responses.create(model="test", input="test", stream=True)
def reader():
    try:
        for event in stream: first.set()
    except BaseException as exc:
        result["reader_error"] = type(exc).__name__
    finally:
        reader_done.set()
def closer():
    start = time.monotonic()
    try: stream.close()
    except BaseException as exc: result["close_error"] = type(exc).__name__
    finally:
        result["close_seconds"] = round(time.monotonic() - start, 3)
        close_done.set()
threading.Thread(target=reader, daemon=True).start()
assert first.wait(2)
time.sleep(0.15)
start = time.monotonic()
threading.Thread(target=closer, daemon=True).start()
assert close_done.wait(1)
result["reader_stopped_within_1s"] = reader_done.wait(1)
release.set()
result["reader_finished_after_server_release"] = reader_done.wait(4)
result["total_seconds_after_close"] = round(time.monotonic() - start, 2)
print(result)
client.close()
server.shutdown()
server.server_close()
PY
```

一次运行的原始结果：

```text
{'close_seconds': 0.0, 'reader_stopped_within_1s': False, 'server_finished': True, 'reader_error': 'APITimeoutError', 'reader_finished_after_server_release': True, 'total_seconds_after_close': 3.85}
```

对照实验不提前关闭流：读线程收到 `first` 和 `second`，服务器结束后正常退出。**本次观察**：跨线程 `close()` 自己立即返回，但阻塞的读取在 1 秒内未退出；即使服务端随后发送并结束，读取最终仍在约 4 秒超时。它证明当前本机组合存在不符合任务卡“立刻唤醒”预期的场景；不代表其他系统、版本或所有连接均如此。

## 补充：关闭状态与正在等待的读取

2026-11-10 再次使用同一机器、同一 SDK 和本机 HTTP 服务，观察关闭后读取线程停在什么地方。`stream.close()` 立即返回，`stream.response.is_closed` 为 `True`，约 0.2 秒后读取线程仍未退出。检查线程栈，末尾为：

```text
httpcore2/_sync/http11.py:200    self._network_stream.read(...)
httpcore2/_backends/sync.py:127   self._sock.recv(max_bytes)
```

这次服务端随后结束响应，读取线程仍在实验设置的约 3 秒超时后以 `APITimeoutError` 退出。`openai/_streaming.py:131-137` 中 `Stream.close()` 调用 `response.close()`；`httpx2/_models.py:958-969` 设置 `is_closed = True` 并向底层调用 close。**实测事实是：上层响应已标记关闭，同时先前开始的底层读取尚未返回。**这不能单凭线程栈确定 Mac 内核中发生的全部机制，也不能推广到所有网络库或 HTTPS 环境。

读取线程栈可通过在上方实验的 import 中加入 `import sys, traceback`，将启动读线程的语句改为 `reader_thread = threading.Thread(target=reader, daemon=True); reader_thread.start()`，然后在 `reader_done.wait(1)` 与 `release.set()` 之间加入：

```python
print("response closed:", stream.response.is_closed)
frame = sys._current_frames().get(reader_thread.ident)
if frame is not None and not reader_done.is_set():
    print("".join(traceback.format_stack(frame)[-12:]))
```

另外做了一个**本机对照实验**：仍在本机 HTTP 上等待首个增量之后，通过底层 socket 的 `shutdown(SHUT_RDWR)` 中止连接，再等待读取线程。一次运行结果是 `reader_stopped_within_1s=True`、`elapsed_seconds=0.0`，读取线程报 `APIConnectionError`。可在上方原实验中加入 `import socket`，把启动 `closer` 和等待 `close_done` 的两行替换为：

```python
network_stream = stream.response.extensions["network_stream"]
sock = network_stream.get_extra_info("socket")
sock.shutdown(socket.SHUT_RDWR)
```

这一对照说明“有方式能让该本机等待退出”：这里使用 SDK 内部网络对象，该次实验只覆盖已建立的本机明文 HTTP；中止造成的连接异常也需要与普通网络故障区分。Python 官方文档说明 socket 的 `close()` 不一定立即关闭连接，并介绍 `shutdown()`：[Python 3.11 socket 文档](https://docs.python.org/3.11/library/socket.html#socket.socket.close)。Hermes 的对应实践及边界见 [OSS 中断调研](oss-stop-and-background-work.md#hermes--python-的模型请求和工具中断路径)。

## 脱离进程组后输出管道仍被占用

2026-11-11 在本机 Darwin 27.0.1、当前 PalBot 工作树下，用临时工作区和实际 `run_shell` 复现：shell 启动一个调用 `os.setsid()` 的 Python 子进程，该子进程写入自己的 PID 后持有 stdout/stderr 并休眠；shell 同时执行 `sleep 20`。收到临时 PID 文件后调用 `TurnControl.cancel()`。仅创建测试进程，不使用模型或网络；实验结束时只清理自己创建的假子进程。

```text
escaped_child_started=True
worker_stopped=True
elapsed_seconds=0.57
outcome=['PermissionError: [Errno 1] Operation not permitted']
```

这是停止路径实际抛出 `PermissionError` 的证据；现有 `agent.py:51-70` 会把普通异常转换成工具错误，而不是走 `TurnInterrupted`。`tools.py:296-305` 的最后一次 `communicate()` 无超时是源码事实；上述实验在抛出 `PermissionError` 后并未执行到那一步，不能将僵尸或无限等待当作本次已观察到的事实。用户要求仅忽略这两种进程组错误、为最后等待加超时并回收原 shell，不追杀已脱离进程组的后代。进程组和有限等待的开源参考见 [OSS 中断调研](oss-stop-and-background-work.md)，尤其 Hermes、Nanobot、Pi 与 Comma 的相应条目；这里的补修没有增加新的子任务管理机制。

补修后，`tests/test_tools.py` 用真正调用 `setsid()` 且占住输出管道的假子进程，分别测试取消与超时；断言得到 `TurnInterrupted` 或超时文字，并确认原 shell 已被回收。两条路径和既有审批等待中断测试通过；全量 `uv run pytest -q`、`uv run ruff check .` 与任务一致性检查均通过。测试自行清理由测试创建的假进程，产品不会主动追杀脱离会话的进程。

## 实施后的本机验证

2026-11-10 用实际 `agent_loop`、本机 HTTP/HTTPS 模拟服务和相同 OpenAI SDK 运行；HTTPS 使用临时自签证书，测试客户端关闭证书校验，仅用于本机测试。服务发送首段后暂停，调用 `TurnControl.cancel()`，原始结果：

```text
http: stopped=True elapsed=0.0s result=['TurnInterrupted'] saved=[{'role': 'assistant', 'content': '半截回答', 'interrupted': True}]
https: stopped=True elapsed=0.001s result=['TurnInterrupted'] saved=[{'role': 'assistant', 'content': '半截回答', 'interrupted': True}]
```

另通过伪终端实际启动 `uv run palbot`，接本机模拟模型：在正文流中 Ctrl+C 后，半截正文落盘且下一条消息得到回复；在真实 `run_shell("echo $$ > pid.txt; exec sleep 20")` 运行时 Ctrl+C 后，进程结束、工具结果落盘，下一条消息得到回复，`/exit` 正常退出。

首次伪终端测试还发现 shell 继承 TUI 的 stdin 时，停止进程后往终端写下一条输入可能报 `OSError(5, 'Input/output error')`。有回合控制的 shell 改为 `stdin=DEVNULL` 后，同一类验证的结果为：

```text
actual TUI: shell stopped; history paired; next response received
actual TUI: /exit completed cleanly
```

随后使用用户已配置的真实模型、临时会话文件和临时工作区再次验证；权限模式为 `manual`，只在检查模型请求的命令严格等于 `echo $$ > pid.txt; exec sleep 20` 后批准。按 Ctrl+C 后确认进程退出、工具中断结果已写入，再发送下一句话并收到回复。未记录模型地址、密钥或对话内容。原始结果：

```text
Real-model TUI: exact test command approved; Ctrl+C stopped process; tool result saved; follow-up answered.
```

Ctrl+Q 对照：模拟服务器收到请求后迟迟不发响应头，即尚无可关闭的流。仅调用 Textual `exit()` 的版本，4.5 秒后进程仍在；`textual/worker.py:325` 使用 `run_in_executor`，`textual/app.py:2350` 使用 `asyncio.run`，与该现象一致。补上超时强退后，在相同场景得到：

```text
Ctrl+Q while headers delayed: 3.3 seconds; process exited; terminal mode restored
```

这些实验只证明所列本机版本和场景，不保证所有代理、TLS 后端或真实供应商均相同；尤其请求还没得到响应头时，普通 Ctrl+C 仍需等请求返回或超时。

## 请求建立阶段的等待

- [`tui.py`](../../src/palbot/tui.py) 的 `main()` 创建 `OpenAI(api_key=..., base_url=...)` 时没有显式传超时或重试设置。
- 本机 `.venv/lib/python3.11/site-packages/openai/_constants.py:6-8` 给出 `DEFAULT_TIMEOUT = httpx2.Timeout(timeout=600, connect=5.0)` 和 `DEFAULT_MAX_RETRIES = 2`；这是本机 SDK 默认值，不是所有服务的实测耗时。
- 另一次本机实验将 read timeout 临时设为 0.3 秒：服务器确认已接收请求，但延迟响应头；客户端约 0.36 秒抛出 `APITimeoutError`。因此“请求尚未返回 stream”不只有建立 TCP 连接的等待，也可能处于等待响应头的读取阶段；不能把任务卡的“连接超时”简单理解成一定几秒结束。

## 实施边界

本卡按用户授权采用已讨论的排队语义：取消后排队消息作为下一回合处理。独立后台任务的停止范围留待后续讨论；已执行的文件和外部操作不会自动回滚。强退进程可能中断尚未完成的工作。
