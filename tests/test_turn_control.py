import socket
import threading
from types import SimpleNamespace

import pytest

from palbot.core.turn_control import TurnControl, TurnInterrupted


def test_cancel_before_stream_is_bound_closes_it():
    control = TurnControl()
    closed = threading.Event()
    control.cancel()
    control.bind_stream(SimpleNamespace(close=closed.set))

    assert closed.is_set()
    with pytest.raises(TurnInterrupted):
        control.raise_if_cancelled()


def test_cancel_unblocks_local_socket_read():
    reader_sock, peer_sock = socket.socketpair()
    reading = threading.Event()
    finished = threading.Event()
    closed = []
    network = SimpleNamespace(get_extra_info=lambda name: reader_sock)
    stream = SimpleNamespace(
        response=SimpleNamespace(extensions={"network_stream": network}),
        close=lambda: closed.append(True),
    )
    control = TurnControl()
    control.bind_stream(stream)

    def read() -> None:
        try:
            reading.set()
            reader_sock.recv(1)
        except OSError:
            pass
        finally:
            finished.set()

    thread = threading.Thread(target=read)
    thread.start()
    try:
        assert reading.wait(1)
        control.cancel()
        assert finished.wait(1)
        assert not closed  # 网络流由读取线程关闭，不在调用方关闭。
    finally:
        reader_sock.close()
        peer_sock.close()
        thread.join(1)


def test_approval_wait_returns_false_on_cancel():
    control = TurnControl()
    control.cancel()
    approved = threading.Event()
    approved.set()
    assert control.wait(approved) is False
