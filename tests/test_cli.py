import queue
import threading

import pytest

from palbot import runtime as runtime_module
from palbot.channels import cli
from palbot.channels.cli import cli_approval_handler, flush_pending_tty_input, suppress_echo
from palbot.config import Config
from palbot.input import drain_queue_steer, drain_queued_inputs
from palbot.tooling.tools import ApprovalRequest


def test_drain_queue_steer_filters_empty_and_stops_at_exit():
    q = queue.Queue()
    q.put("第一句")
    q.put("   ")
    q.put("第二句")
    q.put("/exit")
    q.put("不应该被取出的句子")

    messages, want_exit = drain_queue_steer(q)

    assert [item.text for item in messages] == ["第一句", "第二句"]
    assert want_exit is True
    # 验证 /exit 后面的内容依然留在队列中
    assert q.get_nowait() == "不应该被取出的句子"


def test_drain_queue_steer_with_quit():
    q = queue.Queue()
    q.put("修改文件")
    q.put("/quit")

    messages, want_exit = drain_queue_steer(q)
    assert [item.text for item in messages] == ["修改文件"]
    assert want_exit is True


def test_drain_queue_steer_normal():
    q = queue.Queue()
    q.put("你好")
    q.put("顺便做下这个")

    messages, want_exit = drain_queue_steer(q)
    assert [item.text for item in messages] == ["你好", "顺便做下这个"]
    assert want_exit is False
    assert q.empty()


def test_drain_queued_inputs_multiple_lines():
    q = queue.Queue()
    q.put("第1行")
    q.put("第2行")
    q.put("第3行")

    lines, want_exit = drain_queued_inputs(q)
    assert [item.text for item in lines] == ["第1行", "第2行", "第3行"]
    assert want_exit is False
    assert q.empty()


def test_drain_queued_inputs_with_eof_none():
    q = queue.Queue()
    q.put("某条消息")
    q.put(None)

    lines, want_exit = drain_queued_inputs(q)
    assert [item.text for item in lines] == ["某条消息"]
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

    assert [item.text for item in msgs] == ["不要写成死循环"]
    assert want_exit is False


def test_cli_approval_shows_session_scope(monkeypatch, capsys):
    def choose_session(prompt):
        assert "[a] 本会话允许" in prompt
        return "a"

    monkeypatch.setattr("builtins.input", choose_session)
    request = ApprovalRequest("run_shell", "printf example")
    assert cli_approval_handler(request) == "session"
    output = capsys.readouterr().out
    assert "printf example" in output and "重启后失效" in output


@pytest.mark.parametrize("command", ["/mode", "/permission", "/permissions"])
def test_cli_only_mode_shows_permission_status(tmp_path, monkeypatch, capsys, command):
    config = Config(
        api_key="fake-key", base_url="https://example.invalid", model="fake-model",
        workspace_dir=tmp_path, session_path=tmp_path / "session.jsonl",
    )
    monkeypatch.setattr(runtime_module, "load_config", lambda: config)
    monkeypatch.setattr(runtime_module, "load_environment", dict)
    monkeypatch.setattr(runtime_module, "setup_logging", lambda *args, **kwargs: None)
    monkeypatch.setattr(runtime_module, "OpenAI", lambda **kwargs: object())
    monkeypatch.setattr("palbot.media.store.DEFAULT_MEDIA_DIR", tmp_path / "media")
    # 等 CLI 进入空闲读输入的分支，避免把斜杠命令作为排队的旧输入合并。
    waiting = threading.Event()
    monkeypatch.setattr(cli, "flush_pending_tty_input", waiting.set)

    def read_input(q):
        waiting.wait(5)
        q.put(command)
        q.put(None)

    seen = []

    def fake_agent(_client, _model, history, *_args, **_kwargs):
        seen.extend(history)

    monkeypatch.setattr(cli, "input_reader", read_input)
    monkeypatch.setattr(runtime_module, "agent_loop", fake_agent)
    cli.main()

    assert ("当前审批模式" in capsys.readouterr().out) == (command == "/mode")
    assert [(item["role"], item["content"]) for item in seen] == (
        [] if command == "/mode" else [("user", command)]
    )
