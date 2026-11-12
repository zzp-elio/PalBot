"""一次回合的协作式停止信号，不依赖具体界面。"""

import logging
import socket
import threading
from typing import Any

logger = logging.getLogger(__name__)


class TurnInterrupted(Exception):
    """回合被用户停止；started 表示当前工具已经开始执行。"""

    def __init__(self, *, started: bool = False, elapsed: float | None = None) -> None:
        self.started = started
        self.elapsed = elapsed
        super().__init__("回合已中断")


def _interrupt_stream(stream: Any) -> None:
    """尽量唤醒网络读取；真实流由读取线程负责关闭。"""
    response = getattr(stream, "response", None)
    extensions = getattr(response, "extensions", {})
    network = extensions.get("network_stream") if isinstance(extensions, dict) else None
    get_extra_info = getattr(network, "get_extra_info", None)
    if callable(get_extra_info):
        try:
            sock = get_extra_info("socket")
            if sock is not None:
                sock.shutdown(socket.SHUT_RDWR)
                return
        except Exception:
            logger.debug("event=stream.shutdown_failed", exc_info=True)

    # 假流或其他不暴露 socket 的流可能自行支持跨线程关闭。
    close = getattr(stream, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            logger.debug("event=stream.interrupt_close_failed", exc_info=True)


class TurnControl:
    """跨线程传递当前回合的停止请求。"""

    def __init__(self) -> None:
        self._cancelled = threading.Event()
        self._lock = threading.Lock()
        self._stream: Any = None

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    def cancel(self) -> None:
        """请求停止，并尝试唤醒正在读取的流。"""
        with self._lock:
            self._cancelled.set()
            stream = self._stream
        if stream is not None:
            _interrupt_stream(stream)

    def bind_stream(self, stream: Any) -> None:
        """登记当前流；若取消先到达，立即请求中止。"""
        with self._lock:
            self._stream = stream
            cancelled = self.cancelled
        if cancelled:
            _interrupt_stream(stream)

    def unbind_stream(self, stream: Any) -> None:
        """只移除当前登记的流。"""
        with self._lock:
            if self._stream is stream:
                self._stream = None

    def raise_if_cancelled(self, *, started: bool = False) -> None:
        if self.cancelled:
            raise TurnInterrupted(started=started)

    def wait(self, event: threading.Event, poll: float = 0.1) -> bool:
        """等待审批；取消优先于审批结果。"""
        while not self.cancelled:
            if event.wait(poll):
                return not self.cancelled
        return False
