"""日志验收读取实际文件，模型调用使用假流。"""

import asyncio
import json
import logging
import re
import stat
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import httpx2
import openai
import pytest
from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage
from textual.widgets import Input

from palbot import runtime as runtime_module
from palbot.channels import cli, tui
from palbot.config import load_config, load_environment
from palbot.context.session import append_items
from palbot.core.agent import RequestHistory, StreamFailedError, agent_loop, run_tool
from palbot.core.turn_control import TurnControl, TurnInterrupted
from palbot.logs import MAX_ARG_VALUE_CHARS, event, format_tool_args, setup_logging, worker_log_path
from palbot.tasks.jobs import ShellJobs
from palbot.tooling import tools
from palbot.tooling.sandbox import is_seatbelt_available
from palbot.tooling.tavily_search import TavilyError
from palbot.tooling.tools import ApprovalRequest, FileDeliveryError

logger = logging.getLogger(__name__)
_USER_TEXT = "PALBOT_PRIVATE_USER_BODY"
_ASSISTANT_TEXT = "PALBOT_PRIVATE_ASSISTANT_BODY"
_FILE_TEXT = "PALBOT_PRIVATE_WRITE_BODY"
_EDIT_TEXT = "PALBOT_PRIVATE_EDIT_BODY"
_STDOUT = "PALBOT_PRIVATE_TOOL_STDOUT"


def test_structured_redaction_and_safe_setup_failure(log_home, capsys):
    directory = log_home / ".palbot" / "logs"
    directory.parent.mkdir()
    directory.write_text("阻挡日志目录")
    setup_logging({"LOG_FIXTURE_KEY": "fake-nested-full-secret"})
    setup_logging({})
    event(logger, "demo", error="fake-nested-full-secret")
    assert capsys.readouterr().err == "PalBot 诊断日志暂时无法写入。\n"
    root = logging.getLogger()
    root.removeHandler(next(h for h in root.handlers if h.name == "palbot-unavailable"))
    directory.unlink()
    setup_logging({"LOG_FIXTURE_KEY": "fake-nested-full-secret"})
    event(logger, "demo.nested", values={"list": ["fake-nested-full-secret"],
                                        "password": "unregistered-secret"})
    content = _log_path(log_home).read_text()
    assert "pid=" in content and "role=secretary" in content
    assert "event=demo.nested" in content and "已隐藏" in content
    assert "fake-nested-full-secret" not in content and "unregistered-secret" not in content


def test_worker_rotation_is_independent_and_private(log_home):
    run_id = "1" * 32
    setup_logging({}, worker={"run_id": run_id, "task_id": "task", "sub_id": "sub"}, max_bytes=200)
    for serial in range(10):
        event(logger, "fixture.worker", seq=serial, note="x" * 100)
    path = worker_log_path(run_id)
    files = sorted(path.parent.glob("*.log*"))
    assert files == [path, path.with_suffix(".log.1"), path.with_suffix(".log.2")]
    assert all(stat.S_IMODE(item.stat().st_mode) == 0o600 for item in files)
    assert "role=worker" in path.read_text() and f"run_id={run_id}" in path.read_text()
    assert not _log_path(log_home).exists()


def test_message_and_tts_preview_only_reports_length(log_home, shell_jobs):
    setup_logging({})
    body = "不写入工具日志的消息内容"
    for tool in ("send_user_message", "text_to_speech"):
        run_tool(_tool(tool, tool, text=body), jobs=shell_jobs)
    content = _log_path(log_home).read_text()
    assert "tool=send_user_message" in content and "tool=text_to_speech" in content
    assert f"text_chars={len(body)}" in content and body not in content


@pytest.fixture
def log_home(tmp_path, monkeypatch):
    root = logging.getLogger()
    handlers = root.handlers[:]
    loggers = [root, *(logging.getLogger(name) for name in ("openai", "httpx", "httpcore"))]
    levels = [log.level for log in loggers]
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    monkeypatch.setenv("HOME", str(tmp_path))
    for name in (
        "PALBOT_API_KEY", "PALBOT_BASE_URL", "PALBOT_MODEL", "PALBOT_LOG_LEVEL", "LOG_FIXTURE_KEY",
    ):
        # 即使原本没有该变量，dotenv 加载后也能由 monkeypatch 还原。
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    for name, value in {
        "PALBOT_WORKSPACE": str(tmp_path), "PALBOT_SESSION_PATH": str(tmp_path / "session.jsonl"),
        "PALBOT_PERMISSION_MODE": "default", "PALBOT_SANDBOX_TERMINAL": "false",
    }.items():
        monkeypatch.setenv(name, value)
    for name in ("_WORKSPACE", "_PERMISSION_MODE", "_SANDBOX_TERMINAL", "_APPROVAL_HANDLER",
                 "_APPROVAL_MEMORY"):
        monkeypatch.setattr(tools, name, getattr(tools, name))
    tools.set_workspace(tmp_path)
    tools.set_permission_mode("default")
    tools.set_sandbox_terminal(False)
    tools.set_approval_handler(None)
    try:
        yield tmp_path
    finally:
        for handler in root.handlers[:]:
            if handler not in handlers:
                root.removeHandler(handler)
                handler.close()
        for handler in handlers:
            if handler not in root.handlers:
                root.addHandler(handler)
        for log, level in zip(loggers, levels, strict=True):
            log.setLevel(level)


def _dotenv(home: Path, *, legacy_settings: bool = True, **values: str):
    path = home / ".env"
    config = {"PALBOT_API_KEY": "fake-api-key-for-logs"}
    if legacy_settings:
        config.update({
            "PALBOT_BASE_URL": "https://api.example.invalid/v1",
            "PALBOT_MODEL": "fixture-model",
        })
    config.update(values)
    path.write_text("".join(f"{key}={value}\n" for key, value in config.items()), encoding="utf-8")
    return lambda: load_environment(path)


def _toml(home: Path, content: str) -> None:
    path = home / ".palbot" / "config.toml"
    path.parent.mkdir(exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _log_path(home: Path) -> Path:
    return home / ".palbot" / "logs" / "palbot.log"


def _done(item):
    return SimpleNamespace(type="response.output_item.done", item=item)


def _complete():
    usage = SimpleNamespace(input_tokens=19, input_tokens_details=SimpleNamespace(cached_tokens=5))
    return SimpleNamespace(type="response.completed", response=SimpleNamespace(usage=usage))


def _tool(name, call_id, **args):
    return ResponseFunctionToolCall(
        type="function_call", call_id=call_id, name=name, arguments=json.dumps(args),
    )


def _reply():
    return _done(ResponseOutputMessage(
        id="msg", type="message", role="assistant", status="completed",
        content=[{"type": "output_text", "text": _ASSISTANT_TEXT, "annotations": []}],
    ))


class _Client:
    base_url = "https://api.example.invalid/v1"

    def __init__(self, outputs):
        self.responses = self
        self.outputs = iter(outputs)

    def create(self, **kwargs):
        value = next(self.outputs)
        if isinstance(value, Exception):
            raise value
        return iter(value)


def test_tui_file_log_tracks_worker_turn_without_content(log_home, monkeypatch, capsys):
    monkeypatch.delenv("PALBOT_SESSION_PATH")
    _toml(log_home, """
model = "fixture-model"
base_url = "https://api.example.invalid/v1"
session_path = "~/tui-session.jsonl"
log_level = "DEBUG"
""")
    load = _dotenv(log_home, legacy_settings=False)
    monkeypatch.setattr(runtime_module, "load_environment", load)
    # 启动修复数量单独记录，启动事件不需要回合 ID。
    session_path = log_home / "tui-session.jsonl"
    append_items(session_path, [
        _tool("read_file", "orphan", path="note.txt").model_dump(mode="json"),
    ])
    client = _Client([
        [
            _done(_tool("write_file", "write-1", path="note.txt", content=_FILE_TEXT)),
            _done(_tool("edit_file", "edit-1", path="note.txt", old_text=_FILE_TEXT,
                        new_text=_EDIT_TEXT)),
            _done(_tool("run_shell", "shell-1", command="echo shell-output")),
            _complete(),
        ],
        [_reply(), _complete()],
    ])
    monkeypatch.setattr(runtime_module, "OpenAI", lambda **kwargs: client)

    def run_in_test(app):
        logger.debug("diagnostic-debug %s", "fake-api-key-for-logs")

        async def drive():
            async with app.run_test() as pilot:
                app.query_one("#prompt-input", Input).value = _USER_TEXT
                await pilot.press("enter")
                for _ in range(200):
                    answered = any(item.get("role") == "assistant" for item in app.runtime.history)
                    if not app.is_busy and answered:
                        return
                    await asyncio.sleep(0.01)
                pytest.fail("TUI 回合未结束")
        asyncio.run(drive())

    monkeypatch.setattr(tui.PalBotApp, "run", run_in_test)
    tui.main()

    text = _log_path(log_home).read_text()
    assert "turn=- palbot.runtime: event=app.start" in text
    assert "turn=- palbot.runtime: event=app.exit" in text
    assert "event=session.repair repaired_count=1" in text
    assert "host=api.example.invalid" in text
    assert "model=fixture-model" in text
    assert f"session={session_path}" in text
    assert "diagnostic-debug [已隐藏:PALBOT_API_KEY]" in text
    assert "fake-api-key-for-logs" not in text
    assert _USER_TEXT in session_path.read_text()
    assert not (log_home / ".palbot" / "main.jsonl").exists()
    worker_lines = [line for line in text.splitlines() if re.search(
        r"event=(turn\.(start|end)|tool\.done|perm\.decision)\b", line,
    )]
    assert len(worker_lines) == 8
    ids = {line.split("turn=", 1)[1].split()[0] for line in worker_lines}
    assert len(ids) == 1 and "-" not in ids
    assert "outcome=completed rounds=2" in text
    req_starts = [line for line in text.splitlines() if "event=model.request_start" in line]
    req_ends = [line for line in text.splitlines() if "event=model.request_end" in line]
    assert len(req_starts) == len(req_ends) == 2
    assert [re.search(r"request_id=(\w+)", line)[1] for line in req_starts] == [
        re.search(r"request_id=(\w+)", line)[1] for line in req_ends
    ]
    assert all("purpose=normal" in line and "boundary=unavailable" in line for line in req_ends)
    assert "first_text_ms=" not in req_ends[0] and "first_text_ms=" in req_ends[1]
    assert "input_tokens=38 cached_tokens=10" in text
    assert "tool=write_file" in text and "call_id=write-1" in text
    assert "note.txt" in text and _FILE_TEXT in text
    assert f"content_chars={len(_FILE_TEXT)}" in text
    assert "tool=edit_file" in text and "call_id=edit-1" in text
    assert _EDIT_TEXT in text
    assert f"new_text_chars={len(_EDIT_TEXT)}" in text
    assert (log_home / "note.txt").read_text() == _EDIT_TEXT
    for body in (_USER_TEXT, _ASSISTANT_TEXT):
        assert body not in text
    assert "[工具]" not in capsys.readouterr().out


def test_cli_keeps_tool_prompt_without_logging_stdout(log_home, monkeypatch, capsys):
    monkeypatch.delenv("PALBOT_SESSION_PATH")
    _toml(log_home, 'session_path = "~/cli-session.jsonl"')
    monkeypatch.setattr(runtime_module, "load_environment", _dotenv(log_home))
    monkeypatch.setattr(cli, "input_reader", lambda q: (q.put(_USER_TEXT), q.put(None)))
    # 预览中只有命令，stdout 内容来自文件而非命令的字面参数。
    (log_home / "output.txt").write_text(_STDOUT)
    client = _Client([
        [_done(_tool("run_shell", "cli-shell", command="cat output.txt")), _complete()],
        [_reply(), _complete()],
    ])
    monkeypatch.setattr(runtime_module, "OpenAI", lambda **kwargs: client)
    cli.main()
    text = _log_path(log_home).read_text()
    assert "event=app.start ui=cli" in text and "event=app.exit ui=cli" in text
    assert "model=[已隐藏:PALBOT_MODEL]" in text
    assert _USER_TEXT in (log_home / "cli-session.jsonl").read_text()
    assert not (log_home / ".palbot" / "main.jsonl").exists()
    assert "tool=run_shell" in text and "call_id=cli-shell" in text
    assert _STDOUT not in text
    assert "[工具] run_shell" in capsys.readouterr().out


def test_preview_and_exception_redact_before_truncation(log_home, monkeypatch, shell_jobs):
    secret = "known-fixture-credential-23456789"
    setup_logging(_dotenv(log_home, LOG_FIXTURE_KEY=secret)())
    sk = "sk-xxxxxxxxxxxx"
    bearer = "Bearer abc"

    def fail(path):
        raise ValueError(f"{secret} {sk} {bearer}")

    monkeypatch.setitem(tools.TOOL_HANDLERS, "read_file", fail)
    long_path = "a" * 400 + secret + "b" * 80
    run_tool(_tool("read_file", "long", path=long_path), jobs=shell_jobs)
    run_tool(_tool("read_file", "tokens", path=f"{secret} {sk} {bearer}"), jobs=shell_jobs)
    text = _log_path(log_home).read_text()
    assert "WARNING" in text and "event=tool.done" in text and "outcome=error" in text
    assert "Traceback (most recent call last):" in text and "ValueError:" in text
    assert secret not in text
    assert sk not in text and bearer not in text
    assert "[已隐藏:LOG_FIXTURE_KEY]" in text and "[已隐藏:凭证]" in text
    assert "[已截断:" in text


def test_shell_outcomes_distinguish_failure_background_denial_and_fallback(
    log_home, monkeypatch, shell_jobs,
):
    setup_logging({})
    tools.set_permission_mode("turbo")
    tools.set_sandbox_terminal(True)
    monkeypatch.setattr(tools, "is_seatbelt_available", lambda: False)
    call = _tool("run_shell", "nonzero", command="false")
    assert "exit_code: 1" in run_tool(call, jobs=shell_jobs)
    monkeypatch.setattr(tools, "SHELL_FOREGROUND_SECONDS", 0.02)
    call = _tool("run_shell", "background", command="sleep 3")
    assert "已转后台" in run_tool(call, jobs=shell_jobs)
    tools.set_permission_mode("manual")
    tools.set_approval_handler(lambda _: "reject")
    call = _tool("run_shell", "denied", command="echo never")
    assert "用户拒绝" in run_tool(call, jobs=shell_jobs)
    text = _log_path(log_home).read_text()
    records = {
        line.rsplit("call_id=", 1)[1]: line
        for line in text.splitlines() if "event=tool.done" in line
    }
    assert "sandboxed=False" in records["nonzero"]
    assert "exit_code=1" in records["nonzero"] and "denied=False" in records["nonzero"]
    assert "outcome=error" in records["nonzero"]
    assert "outcome=background" in records["background"]
    assert "outcome=denied" in records["denied"] and "denied=True" in records["denied"]
    assert "event=sandbox.unavailable tool=run_shell call_id=nonzero" in text
    assert "decision=ask choice=reject mode=manual call_id=denied" in text


@pytest.mark.skipif(not is_seatbelt_available(), reason="需要 macOS 的 sandbox-exec")
def test_shell_reports_when_seatbelt_is_used(log_home, monkeypatch, shell_jobs):
    setup_logging({})
    workspace = log_home / "workspace"
    workspace.mkdir()
    session_path = workspace / "history" / "main.jsonl"
    session_path.parent.mkdir()
    session_path.write_text("test-session-record")
    monkeypatch.delenv("PALBOT_SESSION_PATH")
    _toml(log_home, 'session_path = "~/workspace/history/main.jsonl"')
    tools.set_workspace(workspace)
    tools.set_sandbox_terminal(True)
    monkeypatch.setattr(tools, "DEFAULT_MEDIA_DIR", log_home / ".palbot" / "media")
    result = run_tool(_tool("run_shell", "sandbox-1", command="echo sandbox-ok"), jobs=shell_jobs)
    assert "exit_code: 0" in result and "sandbox-ok" in result
    call = _tool("run_shell", "sandbox-2", command="cat history/main.jsonl")
    denied = run_tool(call, jobs=shell_jobs)
    assert "Operation not permitted" in denied
    assert "test-session-record" not in denied
    text = _log_path(log_home).read_text()
    assert "sandboxed=True" in text and "exit_code=0" in text and "call_id=sandbox-1" in text


def _turn(shell_jobs, client, history, request_history=None):
    return agent_loop(
        client, "fake-model", history, lambda _: None, lambda *_: None, lambda _: None,
        cache_key="test-key", drain_steer=lambda: [], on_usage=lambda *_: None,
        request_history=request_history,
        jobs=shell_jobs,
    )


@pytest.mark.parametrize("outcome", ["completed", "failed", "interrupted"])
def test_reasoning_stale_tracks_actual_retry_stream_result(log_home, outcome, shell_jobs):
    setup_logging({})
    rejected = openai.BadRequestError(
        "upstream may echo " + _USER_TEXT,
        response=httpx2.Response(
            400, request=httpx2.Request("POST", "https://api.example.invalid"),
            headers={"x-request-id": "first-rejection"} if outcome != "failed" else {},
        ),
        body={"code": "invalid_encrypted_content"},
    )

    def broken_stream():
        yield SimpleNamespace(type="response.created")
        if outcome == "interrupted":
            raise TurnInterrupted()
        raise RuntimeError("read failed")

    retry = [_reply(), _complete()] if outcome == "completed" else broken_stream()
    requests = (
        RequestHistory(last_success=time.monotonic() - 2, interrupted=True)
        if outcome == "completed" else RequestHistory()
    )
    history = [
        {"type": "reasoning", "summary": [], "encrypted_content": "never-log-this-ciphertext"},
    ]
    client = _Client([rejected, retry])
    if outcome == "completed":
        assert _turn(shell_jobs, client, history, requests) == _ASSISTANT_TEXT
    else:
        with pytest.raises(RuntimeError if outcome == "failed" else TurnInterrupted):
            _turn(shell_jobs, client, history, requests)
    text = _log_path(log_home).read_text()
    stale, = [line for line in text.splitlines() if "event=reasoning.stale" in line]
    assert "WARNING" in stale and f"retry_outcome={outcome}" in stale
    assert "model=fake-model host=api.example.invalid reasoning_count=1" in stale
    request_id = '""' if outcome == "failed" else "first-rejection"
    assert f"request_id={request_id}" in stale
    if outcome == "completed":
        assert re.search(r"since_success_ms=\d+ interrupted_since_success=True", stale)
        assert not requests.interrupted
    else:
        assert "since_success_ms=unknown interrupted_since_success=unknown" in stale
    assert "never-log-this-ciphertext" not in text and _USER_TEXT not in text
    assert _ASSISTANT_TEXT not in text


def test_stream_invalid_encrypted_content_is_stream_failure(log_home, shell_jobs):
    setup_logging({})
    client = _Client([[SimpleNamespace(
        type="error", code="invalid_encrypted_content", message=_USER_TEXT,
    )]])
    with pytest.raises(StreamFailedError):
        _turn(shell_jobs, client, [])
    text = _log_path(log_home).read_text()
    assert "event=stream.failed" in text and "code=invalid_encrypted_content" in text
    assert "event=reasoning.stale" not in text and _USER_TEXT not in text


@pytest.mark.parametrize("level", ["INFO", "DEBUG"])
def test_log_levels_from_dotenv_and_sdk_stderr_is_removed(log_home, level, capsys):
    root = logging.getLogger()
    sdk_stderr = logging.StreamHandler(sys.stderr)
    root.addHandler(sdk_stderr)
    values = {"PALBOT_LOG_LEVEL": "DEBUG"} if level == "DEBUG" else {}
    dotenv_data = _dotenv(log_home, **values)()
    setup_logging(dotenv_data, level=load_config().log_level)
    logger.debug("diagnostic-debug")
    logger.info("diagnostic-info")
    logging.getLogger("openai._base_client").debug("never-log-sdk-debug")
    logging.getLogger("openai._base_client").info("sdk-retry")
    logging.getLogger("httpx").info("never-log-httpx-info")
    text = _log_path(log_home).read_text()
    assert ("diagnostic-debug" in text) == (level == "DEBUG")
    assert "diagnostic-info" in text and "sdk-retry" in text
    assert "never-log" not in text
    assert not capsys.readouterr().err


def test_rotation_retains_three_private_backups_and_setup_is_idempotent(log_home):
    setup_logging({}, max_bytes=200)
    handlers = logging.getLogger().handlers[:]
    setup_logging({}, max_bytes=200)
    assert logging.getLogger().handlers == handlers
    for i in range(20):
        logger.info("record %d %s", i, "x" * 100)
    path = _log_path(log_home)
    files = sorted(path.parent.glob("palbot.log*"))
    assert [file.name for file in files] == ["palbot.log", "palbot.log.1", "palbot.log.2",
                                             "palbot.log.3"]
    assert all(stat.S_IMODE(file.stat().st_mode) == 0o600 for file in files)
    assert "record 19 " in path.read_text()
    assert "record 0 " not in "".join(file.read_text() for file in files)


@pytest.mark.parametrize("threaded", [False, True], ids=["main", "worker"])
def test_uncaught_exceptions_log_safe_stack_and_display_default_traceback(
    log_home, capsys, threaded,
):
    setup_logging({})

    def crash():
        raise RuntimeError(_USER_TEXT)

    if threaded:
        worker = threading.Thread(target=crash)
        worker.start()
        worker.join(timeout=2)
        assert not worker.is_alive()
        level, event_name = "ERROR", "thread.crash"
    else:
        try:
            crash()
        except RuntimeError as e:
            sys.excepthook(type(e), e, e.__traceback__)
        level, event_name = "CRITICAL", "app.crash"
    text = _log_path(log_home).read_text()
    assert re.search(
        rf"{level} pid=\d+ role=secretary turn=- palbot.logs: "
        rf"event={event_name} error_type=RuntimeError", text,
    )
    assert "Traceback" in text and _USER_TEXT not in text
    stderr = capsys.readouterr().err
    assert stderr.count("Traceback (most recent call last):") == 1
    assert f"RuntimeError: {_USER_TEXT}" in stderr


def _done_line(text: str, call_id: str) -> str:
    matches = [
        line for line in text.splitlines()
        if "event=tool.done" in line and f"call_id={call_id}" in line
    ]
    assert len(matches) == 1, matches
    return matches[0]


def test_tool_args_are_logged_redacted_and_truncated(log_home, shell_jobs):
    secret = "known-fixture-credential-23456789"
    token_field = "super-secret-nested-token"
    setup_logging(_dotenv(log_home, LOG_FIXTURE_KEY=secret)())
    tools.set_permission_mode("turbo")
    long_query = "q" * (MAX_ARG_VALUE_CHARS + 40)
    args = format_tool_args({
        "query": long_query,
        "max_results": 3,
        "url": "https://user:hunter2@example.com/path?token=abc&q=ok",
        "headers": {"Authorization": token_field, "X-Trace": "keep"},
        "command": f"curl --password {secret} https://example.com",
        "data": b"\x00\x01",
    })
    text = args
    assert "max_results" in text and "3" in text
    assert long_query not in text and "[已截断:" in text
    assert "user:hunter2" not in text and "hunter2" not in text
    assert "[已隐藏:url凭证]" in text
    assert "token=abc" not in text and "[已隐藏:查询参数]" in text
    assert "q=ok" in text
    assert token_field not in text and "[已隐藏:Authorization]" in text
    assert "keep" in text
    assert secret not in text
    assert "二进制" in text
    run_tool(
        _tool("web_search", "search-ok", query="今日新闻", max_results=3),
        jobs=shell_jobs,
        search=lambda query, count: [
            {"title": "A", "url": "https://example.com/a", "content": "摘要"},
        ],
    )
    log = _log_path(log_home).read_text()
    call = [
        line for line in log.splitlines()
        if "event=tool.call" in line and "call_id=search-ok" in line
    ]
    start = [
        line for line in log.splitlines()
        if "event=tool.start" in line and "call_id=search-ok" in line
    ]
    done = _done_line(log, "search-ok")
    assert len(call) == 1 and len(start) == 1
    assert "今日新闻" in call[0] and "max_results" in call[0] and "3" in call[0]
    assert "outcome=ok" in done
    assert "今日新闻" in done


def test_business_failures_are_not_logged_as_ok(log_home, shell_jobs):
    setup_logging({})
    tools.set_permission_mode("turbo")
    cases = [
        (
            "quota",
            _tool("web_search", "quota", query="今日新闻"),
            {
                "search": lambda *_: (_ for _ in ()).throw(
                    TavilyError("搜索失败：额度已用尽", "quota"),
                ),
            },
            "quota",
        ),
        (
            "auth",
            _tool("web_search", "auth", query="今日新闻"),
            {"search": lambda *_: (_ for _ in ()).throw(TavilyError("搜索失败：认证无效", "auth"))},
            "auth",
        ),
        (
            "timeout",
            _tool("web_fetch", "timeout", url="https://example.com/a"),
            {"fetch": lambda *_: (_ for _ in ()).throw(TavilyError("读取失败：超时", "timeout"))},
            "timeout",
        ),
        (
            "empty",
            _tool("web_fetch", "empty", url="https://example.com/a"),
            {"fetch": lambda *_: {"content": "   ", "url": "https://example.com/a"}},
            "empty",
        ),
        (
            "unconfigured",
            _tool("web_search", "noconfig", query="今日新闻"),
            {"search": None},
            "unconfigured",
        ),
        (
            "unconfirmed",
            _tool("send_user_message", "unconfirmed", text="hello"),
            {"deliver_message": lambda *a, **k: False},
            "unconfirmed",
        ),
        (
            "msg-timeout",
            _tool("send_user_message", "msg-timeout", text="hello"),
            {"deliver_message": lambda *a, **k: (_ for _ in ()).throw(TimeoutError("entry"))},
            "timeout",
        ),
        (
            "file-timeout",
            _tool("send_user_file", "file-timeout", path="note.txt"),
            {"deliver_file": lambda *a, **k: (_ for _ in ()).throw(TimeoutError("file"))},
            "timeout",
        ),
        (
            "file-unconfirmed",
            _tool("send_user_file", "file-unconfirmed", path="note.txt"),
            {"deliver_file": lambda *a, **k: False},
            "unconfirmed",
        ),
        (
            "file-telegram",
            _tool("send_user_file", "file-telegram", path="note.txt"),
            {
                "deliver_file": lambda *a, **k: (_ for _ in ()).throw(
                    FileDeliveryError("文件上传失败", "telegram_error"),
                ),
            },
            "telegram_error",
        ),
    ]
    (log_home / "note.txt").write_text("file-body", encoding="utf-8")
    for _name, call, kwargs, _code in cases:
        run_tool(call, jobs=shell_jobs, **kwargs)
    text = _log_path(log_home).read_text()
    expected = {
        "quota": "quota", "auth": "auth", "timeout": "timeout", "empty": "empty",
        "noconfig": "unconfigured", "unconfirmed": "unconfirmed",
        "msg-timeout": "timeout", "file-timeout": "timeout",
        "file-unconfirmed": "unconfirmed", "file-telegram": "telegram_error",
    }
    for call_id, code in expected.items():
        line = _done_line(text, call_id)
        assert f"error_code={code}" in line
        assert "outcome=ok" not in line
        assert "outcome=" in line
    assert "event=message.delivery_failed" in text
    assert "event=file.delivery_failed" in text


def test_unknown_search_exception_logs_redacted_stack(log_home, shell_jobs):
    secret = "known-fixture-credential-23456789"
    bot = "123456789:AAHxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
    setup_logging(_dotenv(log_home, TELEGRAM_BOT_TOKEN=bot, LOG_FIXTURE_KEY=secret)())
    tools.set_permission_mode("turbo")

    def boom(_query, _count):
        raise RuntimeError(
            f"{secret} https://api.telegram.org/file/bot{bot}/download"
        )

    message = run_tool(
        _tool("web_search", "boom", query="今日新闻"), jobs=shell_jobs, search=boom,
    )
    assert message == "搜索失败：第三方搜索服务出现未知错误。"
    assert secret not in message and bot not in message
    text = _log_path(log_home).read_text()
    line = _done_line(text, "boom")
    assert "outcome=error" in line and "error_type=RuntimeError" in line
    assert "Traceback (most recent call last):" in text
    assert secret not in text
    assert bot not in text
    assert f"bot{bot}" not in text


def test_cancel_and_approval_rejection_log_terminal_without_start(log_home, shell_jobs):
    setup_logging({})
    tools.set_permission_mode("manual")
    tools.set_approval_handler(lambda _: "reject")
    rejected = run_tool(
        _tool("web_search", "rejected", query="秘密查询"),
        jobs=shell_jobs,
        search=lambda *_: [{"title": "X", "url": "https://x.example", "content": ""}],
    )
    assert "拒绝" in rejected
    control = TurnControl()
    control.cancel()
    with pytest.raises(TurnInterrupted):
        run_tool(
            _tool("web_search", "cancelled", query="今日新闻"),
            jobs=shell_jobs, control=control,
            search=lambda *_: [{"title": "X", "url": "https://x.example", "content": ""}],
        )
    text = _log_path(log_home).read_text()
    denied = _done_line(text, "rejected")
    cancelled = _done_line(text, "cancelled")
    assert "outcome=denied" in denied and "error_code=denied" in denied
    assert "outcome=cancelled" in cancelled
    starts = [line for line in text.splitlines() if "event=tool.start" in line]
    assert all(
        "call_id=rejected" not in line and "call_id=cancelled" not in line
        for line in starts
    )
    assert "event=tool.call" in text and "秘密查询" in text


def test_approval_and_attachment_failures_are_structured(log_home, monkeypatch):
    setup_logging({})
    from palbot.runtime import Runtime

    class FakeView:
        @staticmethod
        def approval(request, control):
            raise RuntimeError("boom")

    runtime = Runtime(
        None, "fixture-model", log_home / "session.jsonl", [],
    )
    runtime._active_view = FakeView()
    runtime._control = TurnControl()
    assert runtime._approve(ApprovalRequest("web_search", "今日新闻")) == "reject"
    text = _log_path(log_home).read_text()
    assert "event=approval.unavailable" in text
    assert "error_type=RuntimeError" in text
    assert "Traceback" in text

    bot = "123456789:AAHxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
    setup_logging(_dotenv(log_home, TELEGRAM_BOT_TOKEN=bot)())
    from palbot.logs import event as log_event
    try:
        raise ConnectionError(f"GET https://api.telegram.org/file/bot{bot}/x")
    except ConnectionError as exc:
        log_event(
            logging.getLogger("palbot.channels.telegram"), "telegram.attachment_failed",
            level=logging.WARNING, exc_info=True, stack_only=True,
            error_type=type(exc).__name__, error_code="receive_failed",
        )
    text = _log_path(log_home).read_text()
    assert "event=telegram.attachment_failed" in text
    assert "error_code=receive_failed" in text
    assert bot not in text
    assert f"bot{bot}" not in text


def test_job_complete_and_stop_record_monotonic_elapsed(log_home):
    setup_logging({})
    notices: list[str] = []
    with ShellJobs(lambda notice: notices.append(notice.text), ttl=0.2) as jobs:
        job = jobs.start(
            "python3 -c 'import time; time.sleep(0.05)'",
            shell=True, cwd=log_home, env={}, command="sleep",
            read_output=lambda path: path.read_text(errors="replace"), sandboxed=False,
        )
        jobs.handoff(job)
        deadline = time.monotonic() + 2
        while job.state == "running" and time.monotonic() < deadline:
            time.sleep(0.01)
        running = jobs.start(
            "python3 -c 'import time; time.sleep(2)'",
            shell=True, cwd=log_home, env={}, command="sleep-long",
            read_output=lambda path: path.read_text(errors="replace"), sandboxed=False,
        )
        jobs.handoff(running)
        time.sleep(0.05)
        jobs.stop(running.id)
    text = _log_path(log_home).read_text()
    complete = [line for line in text.splitlines() if "event=job.complete" in line]
    stopped = [line for line in text.splitlines() if "event=job.stop" in line]
    assert len(complete) == 1 and "elapsed_ms=" in complete[0]
    assert len(stopped) == 1 and "elapsed_ms=" in stopped[0]
    complete_ms = int(complete[0].split("elapsed_ms=", 1)[1].split()[0])
    stop_ms = int(stopped[0].split("elapsed_ms=", 1)[1].split()[0])
    assert complete_ms >= 40
    assert stop_ms >= 0
    assert complete_ms < 5000 and stop_ms < 5000
