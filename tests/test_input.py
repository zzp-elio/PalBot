"""测试 input 模块：队列排空、插话过滤、退出感知与终端 TTY 回显隔离。"""

import io
import queue
import sys
import termios
from unittest.mock import MagicMock

from palbot.input import (
    QueuedInput,
    drain_queue_steer,
    drain_queued_inputs,
    flush_pending_tty_input,
    input_reader,
    set_terminal_echo,
    suppress_echo,
)


def test_drain_queue_steer_extracts_texts_and_ignores_empty_lines():
    q = queue.Queue()
    q.put("   ")
    q.put("第一句插话")
    q.put("")
    q.put("第二句插话  ")

    texts, want_exit = drain_queue_steer(q)
    assert texts == [QueuedInput("第一句插话"), QueuedInput("第二句插话")]
    assert want_exit is False
    assert q.empty()


def test_drain_queue_steer_handles_exit_command():
    q = queue.Queue()
    q.put("你好")
    q.put("/exit")
    q.put("被丢弃的后续")

    texts, want_exit = drain_queue_steer(q)
    assert texts == [QueuedInput("你好")]
    assert want_exit is True


def test_drain_queue_steer_handles_eof():
    q = queue.Queue()
    q.put(None)  # EOF 信号

    texts, want_exit = drain_queue_steer(q)
    assert texts == []
    assert want_exit is True


def test_drain_queued_inputs_handles_quit():
    q = queue.Queue()
    q.put("line 1")
    q.put("/quit")

    lines, want_exit = drain_queued_inputs(q)
    assert lines == [QueuedInput("line 1")]
    assert want_exit is True


def test_queue_keeps_attachments_without_text(tmp_path):
    attachment = QueuedInput("", [tmp_path / "photo.png"])
    q = queue.Queue()
    q.put(QueuedInput("  "))
    q.put(attachment)
    q.put("第二条")

    assert drain_queued_inputs(q) == ([attachment, QueuedInput("第二条")], False)


def test_input_reader_reads_lines_and_puts_none_on_eof(monkeypatch):
    fake_stdin = io.StringIO("你好\n再见\n")
    monkeypatch.setattr(sys, "stdin", fake_stdin)

    q = queue.Queue()
    input_reader(q)

    assert q.get_nowait() == "你好"
    assert q.get_nowait() == "再见"
    assert q.get_nowait() is None  # EOF 终结符


def test_set_terminal_echo_noops_when_not_atty(monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    mock_tcsetattr = MagicMock()
    monkeypatch.setattr(termios, "tcsetattr", mock_tcsetattr)

    set_terminal_echo(False)
    set_terminal_echo(True)

    mock_tcsetattr.assert_not_called()


def test_set_terminal_echo_modifies_echo_flag_when_tty(monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdin, "fileno", lambda: 0)

    # 模拟 termios 属性列表：[iflag, oflag, cflag, lflag, ispeed, ospeed, cc]
    initial_attrs = [0, 0, 0, termios.ECHO | termios.ICANON, 0, 0, []]
    monkeypatch.setattr(termios, "tcgetattr", lambda fd: list(initial_attrs))

    calls = []

    def fake_tcsetattr(fd, when, attrs):
        calls.append((fd, when, list(attrs)))

    monkeypatch.setattr(termios, "tcsetattr", fake_tcsetattr)

    # 禁用 ECHO
    set_terminal_echo(False)
    assert len(calls) == 1
    assert (calls[0][2][3] & termios.ECHO) == 0

    # 启用 ECHO
    set_terminal_echo(True)
    assert len(calls) == 2
    assert (calls[1][2][3] & termios.ECHO) == termios.ECHO


def test_suppress_echo_context_manager_restores_on_normal_exit(monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdin, "fileno", lambda: 0)

    initial_attrs = [0, 0, 0, termios.ECHO, 0, 0, []]
    monkeypatch.setattr(termios, "tcgetattr", lambda fd: list(initial_attrs))

    set_calls = []

    def fake_tcsetattr(fd, when, attrs):
        set_calls.append((when, list(attrs)))

    monkeypatch.setattr(termios, "tcsetattr", fake_tcsetattr)

    with suppress_echo():
        # 进入上下文时关闭 ECHO
        assert len(set_calls) == 1
        assert (set_calls[0][1][3] & termios.ECHO) == 0

    # 退出上下文时以 TCSADRAIN 严格恢复原始属性
    assert len(set_calls) == 2
    assert set_calls[1][0] == termios.TCSADRAIN
    assert (set_calls[1][1][3] & termios.ECHO) == termios.ECHO


def test_suppress_echo_context_manager_restores_on_exception(monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdin, "fileno", lambda: 0)

    initial_attrs = [0, 0, 0, termios.ECHO, 0, 0, []]
    monkeypatch.setattr(termios, "tcgetattr", lambda fd: list(initial_attrs))

    set_calls = []

    def fake_tcsetattr(fd, when, attrs):
        set_calls.append((when, list(attrs)))

    monkeypatch.setattr(termios, "tcsetattr", fake_tcsetattr)

    try:
        with suppress_echo():
            raise KeyboardInterrupt("模拟 Ctrl+C")
    except KeyboardInterrupt:
        pass

    # 验证发生异常/中断时依然 100% 恢复原始属性
    assert len(set_calls) == 2
    assert set_calls[1][0] == termios.TCSADRAIN
    assert (set_calls[1][1][3] & termios.ECHO) == termios.ECHO


def test_flush_pending_tty_input_calls_tcflush_when_tty(monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdin, "fileno", lambda: 0)

    mock_tcflush = MagicMock()
    monkeypatch.setattr(termios, "tcflush", mock_tcflush)

    flush_pending_tty_input()
    mock_tcflush.assert_called_once_with(0, termios.TCIFLUSH)


def test_flush_pending_tty_input_noops_when_not_atty(monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)

    mock_tcflush = MagicMock()
    monkeypatch.setattr(termios, "tcflush", mock_tcflush)

    flush_pending_tty_input()
    mock_tcflush.assert_not_called()
