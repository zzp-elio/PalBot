import queue

from palbot.cli import (
    cli_approval_handler,
    drain_queue_steer,
    drain_queued_inputs,
    flush_pending_tty_input,
    suppress_echo,
)
from palbot.tools import ApprovalRequest


def test_drain_queue_steer_filters_empty_and_stops_at_exit():
    q = queue.Queue()
    q.put("第一句")
    q.put("   ")
    q.put("第二句")
    q.put("/exit")
    q.put("不应该被取出的句子")

    messages, want_exit = drain_queue_steer(q)

    assert messages == ["第一句", "第二句"]
    assert want_exit is True
    # 验证 /exit 后面的内容依然留在队列中
    assert q.get_nowait() == "不应该被取出的句子"


def test_drain_queue_steer_with_quit():
    q = queue.Queue()
    q.put("修改文件")
    q.put("/quit")

    messages, want_exit = drain_queue_steer(q)
    assert messages == ["修改文件"]
    assert want_exit is True


def test_drain_queue_steer_normal():
    q = queue.Queue()
    q.put("你好")
    q.put("顺便做下这个")

    messages, want_exit = drain_queue_steer(q)
    assert messages == ["你好", "顺便做下这个"]
    assert want_exit is False
    assert q.empty()


def test_drain_queued_inputs_multiple_lines():
    q = queue.Queue()
    q.put("第1行")
    q.put("第2行")
    q.put("第3行")

    lines, want_exit = drain_queued_inputs(q)
    assert lines == ["第1行", "第2行", "第3行"]
    assert want_exit is False
    assert q.empty()


def test_drain_queued_inputs_with_eof_none():
    q = queue.Queue()
    q.put("某条消息")
    q.put(None)

    lines, want_exit = drain_queued_inputs(q)
    assert lines == ["某条消息"]
    assert want_exit is True


def test_cli_exports_suppress_echo_and_flush_pending():
    """验证 cli 模块正确导出并集成了终端防护上下文与冲刷工具。"""
    assert callable(suppress_echo)
    assert callable(flush_pending_tty_input)


def test_drain_queue_steer_with_echo_suppressed_environment():
    """验证在回显抑制环境下排空插话队列的逻辑与格式规范。"""
    q = queue.Queue()
    q.put("不要写成死循环")

    with suppress_echo():
        msgs, want_exit = drain_queue_steer(q)

    assert msgs == ["不要写成死循环"]
    assert want_exit is False


def test_cli_approval_shows_save_scope_and_rejects_unavailable_always(monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda prompt: "a")
    request = ApprovalRequest("run_shell", "run_shell", "python3 a.py", None)
    assert cli_approval_handler(request) == "reject"
    assert "不能长期记住" in capsys.readouterr().out
    request = ApprovalRequest("run_shell", "run_shell", "pytest", ["pytest *"])
    assert cli_approval_handler(request) == "always"
    assert "pytest *" in capsys.readouterr().out
