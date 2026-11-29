"""离线验收当前回合的单文件投递。"""

import asyncio
import json
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from openai.types.responses import ResponseFunctionToolCall
from telegram.error import BadRequest, NetworkError, TimedOut
from textual.widgets import Input

from palbot.channels import telegram as telegram_module
from palbot.channels.tui import AssistantMessageCard, PalBotApp, ToolCallCard
from palbot.context.session import load_history
from palbot.core.agent import run_tool
from palbot.runtime import Runtime, TurnView
from palbot.tooling import tools
from tests.test_runtime import turn, until
from tests.test_telegram import attach_fake_bot, owner_update

_LOCAL_ONLY = "当前入口不支持文件投递；未上传，文件仍在本机"
_UNKNOWN = "Telegram 送达结果未知，请核对已发送的片段。"


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr(tools, "_WORKSPACE", workspace)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "turbo")
    monkeypatch.setattr(tools, "_SANDBOX_TERMINAL", False)
    monkeypatch.setattr(tools, "_APPROVAL_MEMORY", tools.SessionApprovals())
    monkeypatch.setattr(tools, "_APPROVAL_HANDLER", None)
    return workspace


def file_call(path="sample.png", **options):
    return ResponseFunctionToolCall(
        type="function_call", name=tools.SEND_USER_FILE, call_id="file-1",
        arguments=json.dumps({"path": path, **options}, ensure_ascii=False),
    )


def test_file_schema_and_invalid_inputs(shell_jobs):
    card = Path("docs/tasks/task-061.md").read_text()
    description = card.split("### F. 工具 description")[1].split("```")[1].strip()
    [schema] = [tool for tool in tools.TOOLS if tool["name"] == tools.SEND_USER_FILE]
    assert schema["description"] == description
    params = schema["parameters"]
    assert params["required"] == ["path"]
    assert {key: value["type"] for key, value in params["properties"].items()} == {
        "path": "string", "caption": "string", "as_document": "boolean",
    }
    deliver = Mock(return_value=True)
    for args in ('{', '[]', '{}', '{"path":"sample.png","chat_id":1}'):
        call = file_call().model_copy(update={"arguments": args})
        assert run_tool(call, jobs=shell_jobs, deliver_file=deliver).startswith("未送达：")
    for call in (
        file_call(" "), file_call(1), file_call("https://example.invalid/sample.png"),
        file_call("sample.png", as_document=1), file_call("sample.png", caption=[]),
    ):
        assert run_tool(call, jobs=shell_jobs, deliver_file=deliver).startswith("未送达：")
    deliver.assert_not_called()


def test_file_permission_and_regular_file_checks(workspace, monkeypatch, shell_jobs):
    (workspace / "report.txt").touch()
    (workspace / "folder").mkdir()
    sensitive = workspace / ".env"
    sensitive.touch()
    (workspace / "alias.txt").symlink_to(sensitive)
    deliver = Mock(return_value=True)
    for path, expected in (
        (".env", "权限拒绝"), ("alias.txt", "权限拒绝"),
        ("unknown", "不存在"), ("folder", "不是普通文件"),
    ):
        call = file_call(path)
        for callback in (deliver, None):
            result = run_tool(call, jobs=shell_jobs, deliver_file=callback)
            assert result.startswith("未送达：") and expected in result
    outside = workspace.parent / "outside.txt"
    outside.touch()
    monkeypatch.setattr(tools, "_SANDBOX_TERMINAL", True)
    result = run_tool(file_call(str(outside)), jobs=shell_jobs, deliver_file=deliver)
    assert result.startswith("未送达：沙箱拦截")

    monkeypatch.setattr(tools, "_PERMISSION_MODE", "manual")
    approve = Mock(return_value="reject")
    monkeypatch.setattr(tools, "_APPROVAL_HANDLER", approve)
    call = file_call("report.txt")
    result = run_tool(call, jobs=shell_jobs, deliver_file=deliver)
    assert result.startswith("未送达：权限拒绝")
    approve.assert_called_once_with(
        tools.ApprovalRequest("read_file", str(workspace / "report.txt")),
    )
    deliver.assert_not_called()
    approve.return_value = "once"
    assert run_tool(call, jobs=shell_jobs, deliver_file=deliver) == "已送达。"
    deliver.assert_called_once_with(tools.UserFile(workspace / "report.txt", "", False), None)


def test_no_callback_does_not_apply_telegram_limits(workspace, shell_jobs):
    with (workspace / "sample.png").open("wb") as stream:
        stream.truncate(telegram_module._DOCUMENT_LIMIT + 1)
    call = file_call(caption="甲" * 1025)
    assert run_tool(call, jobs=shell_jobs) == _LOCAL_ONLY


@pytest.mark.parametrize(
    ("name", "as_document", "size", "caption", "problem", "attempts", "expected"),
    [
        ("sample.PNG", False, 10, 1024, None, ("photo",), "已送达。"),
        ("sample.png", True, 10, 0, None, ("document",), "已送达。"),
        ("report.pdf", False, 10, 0, None, ("document",), "已送达。"),
        ("sample.png", False, 10 * 1024 * 1024 + 1, 0, None, ("document",), "已送达。"),
        ("sample.png", False, 50 * 1024 * 1024 + 1, 0, None, (), "未送达：文件超过"),
        ("sample.png", False, 10, 1025, None, (), "未送达：Telegram 文件说明"),
        ("sample.png", False, 10, 0, "missing", (), "未送达：文件不存在"),
        ("sample.png", False, 10, 0, "open", (), "未送达：无法访问"),
        ("sample.png", False, 10, 0, "dimensions", ("photo", "document"), "已送达。"),
        ("sample.png", False, 10, 0, "too_big", ("photo", "document"), "已送达。"),
        ("sample.png", False, 10, 0, "fallback_failed", ("photo",) + ("document",) * 3, _UNKNOWN),
        ("sample.png", False, 10, 0, "unknown", ("photo",), "未送达：文件上传失败"),
        ("sample.png", False, 10, 0, "network", ("photo",) * 3, _UNKNOWN),
        ("sample.png", False, 10, 0, "timed_out", ("photo",) * 3, _UNKNOWN),
        ("report.pdf", False, 10, 0, "no_confirmation", ("document",), "未送达：入口未确认"),
    ],
)
def test_upload_routing_and_explicit_fallback(
    workspace, monkeypatch, shell_jobs, name, as_document, size, caption, problem,
    attempts, expected,
    telegram_tasks,
):
    path = workspace / name
    with path.open("wb") as stream:
        stream.write(b"fixture")
        stream.truncate(size)
    runtime = Runtime(None, "fake", workspace / "session.jsonl", [], agent_inbox=telegram_tasks)
    seen = []
    opened = []

    if problem == "open":
        original_open = telegram_module.read_regular

        def open_file(source):
            if source == path:
                raise PermissionError
            return original_open(source)

        monkeypatch.setattr(telegram_module, "read_regular", open_file)

    async def drive():
        bot, adapter = attach_fake_bot(runtime)

        async def upload(kind, file, options):
            seen.append(kind)
            assert options["chat_id"] == adapter.config.owner_id
            assert options["caption"] == ("甲" * caption or None)
            assert options["parse_mode"] is None
            assert options["write_timeout"] > tools.MESSAGE_TIMEOUT
            assert file.filename == name
            stream = file.input_file_content
            opened.append(stream)
            assert stream.read(7) == b"fixture"
            if problem == "network" and len(seen) == 1:
                path.write_bytes(b"changed after snapshot")
            if kind == "photo" and problem:
                raise {
                    "dimensions": BadRequest("Bad Request: PHOTO_INVALID_DIMENSIONS"),
                    "too_big": BadRequest("PHOTO_TOO_BIG"),
                    "fallback_failed": BadRequest("Photo_invalid_dimensions"),
                    "unknown": BadRequest("Bad Request: chat not found"),
                    "network": NetworkError("response lost"),
                    "timed_out": TimedOut(),
                }[problem]
            if problem == "fallback_failed":
                raise NetworkError("response lost")
            return None if problem == "no_confirmation" else SimpleNamespace(message_id=1)

        async def send_photo(*, photo, **options):
            return await upload("photo", photo, options)

        async def send_document(*, document, **options):
            return await upload("document", document, options)

        async def missing(file, control):
            file.path.unlink()
            return await adapter._send_user_file(file, control)

        bot.send_photo = send_photo
        bot.send_document = send_document
        if problem == "missing":
            monkeypatch.setattr(adapter, "_send_user_file", missing)
        result = await asyncio.to_thread(
            run_tool, file_call(name, caption="甲" * caption, as_document=as_document),
            jobs=shell_jobs, deliver_file=adapter.view.deliver_file,
        )
        assert result.startswith(expected)
        assert tuple(seen) == attempts
        assert all(stream.closed for stream in opened)
        assert all(Path(stream.name) != path and not Path(stream.name).exists()
                   for stream in opened)

    try:
        asyncio.run(drive())
    finally:
        runtime.close()


@pytest.mark.parametrize("case", ["success", "cancel", "timeout", "no_callback"])
def test_file_waits_for_current_entrance_and_preserves_tool_pair(
    case, workspace, monkeypatch, telegram_tasks,
):
    path = workspace / "sample.png"
    path.write_bytes(b"fake-file-content")
    monkeypatch.setattr(tools, "MESSAGE_TIMEOUT", 0)
    monkeypatch.setattr(telegram_module, "_FILE_TIMEOUT", 0.5 if case == "timeout" else 5)
    follow_up = threading.Event()
    finish = threading.Event()
    requests = []

    def create(**request):
        requests.append(request)
        if len(requests) == 1:
            return turn(file_call(caption="*说明* fake-secret"))
        follow_up.set()
        assert finish.wait(4)
        return turn()

    runtime = Runtime(
        SimpleNamespace(responses=SimpleNamespace(create=create)),
        "fake", workspace / "session.jsonl", [], dotenv_data={"DEMO_KEY": "fake-secret"},
        agent_inbox=telegram_tasks,
    )

    async def drive():
        bot, adapter = attach_fake_bot(runtime)
        sending = asyncio.Event()
        confirmed = asyncio.Event()
        upload_closed = asyncio.Event()

        async def send_photo(**kwargs):
            assert kwargs["caption"] == "*说明* [已隐藏:DEMO_KEY]"
            assert kwargs["photo"].input_file_content.read() == b"fake-file-content"
            sending.set()
            try:
                await confirmed.wait()
                return SimpleNamespace(message_id=1)
            finally:
                upload_closed.set()

        bot.send_photo = AsyncMock(side_effect=send_photo)
        bot.send_document = AsyncMock()
        runtime.start(adapter.view)
        try:
            if case == "no_callback":
                runtime.submit("开始", TurnView())
            else:
                await adapter.on_message(owner_update("开始"), None)
                await asyncio.wait_for(sending.wait(), 3)
                assert len(runtime.snapshot()) == 2 and not follow_up.is_set()
                assert adapter._typing is None
                if case == "success":
                    confirmed.set()
                elif case == "cancel":
                    assert runtime.cancel()
                await asyncio.wait_for(upload_closed.wait(), 3)

            if case == "cancel":
                await until(lambda: not runtime.busy)
                assert not follow_up.is_set()
            else:
                await until(follow_up.is_set)
                assert requests[0]["tools"] == requests[1]["tools"] == [
                    *tools.TOOLS, tools.SUBAGENT_SPAWN_TOOL, *tools.CRON_TOOLS,
                ]
                assert [item["type"] for item in requests[1]["input"][1:]] == [
                    "function_call", "function_call_output",
                ]
            if case in ("success", "timeout"):
                await until(lambda: adapter._typing is not None)
            if case == "no_callback":
                bot.send_photo.assert_not_awaited()
                assert not bot.sent
            else:
                bot.send_photo.assert_awaited_once()
            bot.send_document.assert_not_awaited()

            snapshot = runtime.snapshot()
            user, call, output = snapshot
            history = load_history(runtime.session_path, durable=True)
            if case == "cancel":
                assert user["interrupted"] is True
                assert telegram_tasks.interrupted_history_ids() == {user["message_id"]}
                assert history == [
                    {k: v for k, v in user.items() if k != "interrupted"}, call, output,
                ]
            else:
                assert history == snapshot
            assert call["type"] == "function_call" and output["type"] == "function_call_output"
            assert call["call_id"] == output["call_id"] == "file-1"
            assert json.loads(call["arguments"])["path"] == "sample.png"
            raw = runtime.session_path.read_text()
            assert "base64" not in raw and "fake-file-content" not in raw
            expected = {
                "success": "已送达。",
                "cancel": "未送达：回合已取消。",
                "timeout": _UNKNOWN,
                "no_callback": _LOCAL_ONLY,
            }
            assert output["output"] == expected[case]
            finish.set()
            await until(lambda: not runtime.busy and adapter._typing is None)
        finally:
            finish.set()
            confirmed.set()
            runtime.close()

    asyncio.run(drive())


def test_tui_uses_ordinary_tool_cards_live_and_after_reload(workspace):
    (workspace / "sample.png").touch()
    rounds = iter([turn(file_call()), turn()])
    client = SimpleNamespace(responses=SimpleNamespace(create=lambda **_: next(rounds)))
    session = workspace / "session.jsonl"

    def check_cards(app):
        rendered = [str(card.render()) for card in app.query(ToolCallCard)]
        assert len(rendered) == 2
        assert "send_user_file" in rendered[0] and "sample.png" in rendered[0]
        assert _LOCAL_ONLY in rendered[1]
        assert not app.query(AssistantMessageCard)

    async def drive():
        app = PalBotApp(client=client, session_path=session)
        assert app.turn_view.deliver_file is None
        async with app.run_test() as pilot:
            field = app.query_one(Input)
            field.value = "开始"
            await pilot.press("enter")
            await until(lambda: not app.is_busy and len(app.query(ToolCallCard)) == 2)
            check_cards(app)
            field.value = "/refresh"
            await pilot.press("enter")
            check_cards(app)

        restarted = PalBotApp(session_path=session, history=load_history(session))
        async with restarted.run_test():
            check_cards(restarted)

    asyncio.run(drive())
