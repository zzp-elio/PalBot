"""中途正文只走当前入口，历史只保存工具调用和结果。"""

import asyncio
import json
import threading
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from openai.types.responses import ResponseFunctionToolCall
from textual.widgets import Input

from palbot.channels import cli
from palbot.channels.tui import AssistantMessageCard, PalBotApp, ToolCallCard
from palbot.context.session import load_history
from palbot.core.agent import run_tool
from palbot.core.turn_control import TurnControl
from palbot.runtime import Runtime, TurnView
from palbot.tooling import tools
from tests.test_runtime import reply, turn, until
from tests.test_telegram import attach_fake_bot, owner_update

_TEXT = "我会先核对测试和依赖。"


def message_call(call_id="message-1", text=_TEXT):
    return ResponseFunctionToolCall(
        type="function_call", name=tools.SEND_USER_MESSAGE, call_id=call_id,
        arguments=json.dumps({"text": text}, ensure_ascii=False),
    )


def test_tool_schema_and_invalid_inputs(shell_jobs):
    card = Path("docs/tasks/task-060.md").read_text()
    revision = card.split("### 工具文案修订（task-061，2026-11-15）")[1]
    description_line, text_line, *_ = revision.strip().splitlines()
    first_sentence = description_line.split("`")[3]
    param_description = text_line.split("`")[3]
    [schema] = [tool for tool in tools.TOOLS if tool["name"] == tools.SEND_USER_MESSAGE]
    assert schema["description"].startswith(first_sentence)
    assert "及时的回复用户可以提升用户体验" in first_sentence
    assert schema["parameters"]["required"] == ["text"]
    assert set(schema["parameters"]["properties"]) == {"text"}
    assert schema["parameters"]["properties"]["text"]["description"] == param_description
    assert "必要的英文术语保留" in param_description
    deliver = Mock(return_value=True)
    for arguments in ('{"text": "  "}', '{"text": 2}', '{}', '{"text":"正文","chat_id":1}', "["):
        call = message_call().model_copy(update={"arguments": arguments})
        assert run_tool(call, jobs=shell_jobs, deliver_message=deliver).startswith("未送达：")
    control = TurnControl()
    control.cancel()
    assert "已取消" in run_tool(message_call(), control, jobs=shell_jobs, deliver_message=deliver)
    deliver.assert_not_called()
    assert "没有可用" in run_tool(message_call(), jobs=shell_jobs)


def test_cli_prints_mid_turn_message_once(tmp_path, monkeypatch, capsys):
    rounds = iter([turn(message_call()), turn(reply("最终答复"))])
    client = SimpleNamespace(responses=SimpleNamespace(create=lambda **_: next(rounds)))
    runtime = Runtime(client, "fake", tmp_path / "main.jsonl", [])

    @contextmanager
    def open_runtime(_ui):
        try:
            yield runtime
        finally:
            runtime.close()

    monkeypatch.setattr(cli, "open_runtime", open_runtime)
    monkeypatch.setattr(cli, "input_reader", lambda q: (q.put("开始"), q.put(None)))
    cli.main()
    output = capsys.readouterr().out
    assert output.count(_TEXT) == 1
    assert output.index(_TEXT) < output.index("最终答复")
    assert runtime.snapshot()[2]["output"].startswith("已送达。")


def test_tui_live_refresh_and_restart_render_success_by_call_id(tmp_path):
    session = tmp_path / "main.jsonl"
    requests = []
    released = threading.Event()
    bad_call = message_call("broken").model_copy(update={"arguments": "{"})

    def create(**request):
        requests.append(request)
        if len(requests) == 1:
            return turn(message_call(), message_call("message-2"), bad_call)

        def streamed_reply():
            assert released.wait(4)
            yield SimpleNamespace(type="response.output_text.delta", delta=_TEXT)
            yield from turn(reply(_TEXT))

        return streamed_reply()

    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    runtime = Runtime(client, "fake", session, [])

    async def drive():
        app = PalBotApp(runtime=runtime)

        def cards():
            return [card.text_buffer for card in app.query(AssistantMessageCard)]

        async with app.run_test() as pilot:
            try:
                app._handle_text_delta("已有流式正文")
                field = app.query_one(Input)
                field.value = "开始"
                await pilot.press("enter")
                await until(lambda: len(requests) == 2)
                assert cards() == ["已有流式正文", _TEXT, _TEXT]
                assert app._current_assistant_card is None
                assert all(card._completed for card in app.query(AssistantMessageCard))
                assert not app.query(ToolCallCard)
                assert len(runtime.snapshot()) == 7
                for wire_item in requests[1]["input"][1:]:
                    assert wire_item["type"] in ("function_call", "function_call_output")
                released.set()
                await until(lambda: not runtime.busy and len(cards()) == 4)
                assert cards() == ["已有流式正文", _TEXT, _TEXT, _TEXT]
                before = session.read_bytes()
                field.value = "/refresh"
                await pilot.press("enter")
                assert cards() == [_TEXT, _TEXT, _TEXT]
                assert not app.query(ToolCallCard) and session.read_bytes() == before
                assert len(requests) == 2
            finally:
                released.set()

        restarted = PalBotApp(session_path=session, history=load_history(session))
        async with restarted.run_test():
            assert [card.text_buffer for card in restarted.query(AssistantMessageCard)] == [
                _TEXT, _TEXT, _TEXT,
            ]
            assert not restarted.query(ToolCallCard)

    try:
        asyncio.run(drive())
    finally:
        released.set()
        runtime.close()
    saved = load_history(session)
    assert saved == runtime.snapshot()
    assert [item["type"] for item in saved[1:7]] == [
        "function_call", "function_call", "function_call",
        "function_call_output", "function_call_output", "function_call_output",
    ]
    assert json.loads(saved[1]["arguments"]) == {"text": _TEXT}
    assert all(item["output"].startswith("已送达。") for item in saved[4:6])
    assert saved[6]["output"].startswith("未送达：")


@pytest.mark.parametrize("case", ["success", "partial_failure", "timeout", "cancel", "no_entrance"])
def test_telegram_delivery_waits_and_preserves_tool_pair(
    case, tmp_path, monkeypatch, telegram_tasks,
):
    second_request = threading.Event()
    finish = threading.Event()
    request_count = 0
    text = _TEXT if case != "partial_failure" else "甲" * 4096 + "乙"
    monkeypatch.setattr(tools, "MESSAGE_TIMEOUT", 0.2 if case == "timeout" else 4)

    def create(**_request):
        nonlocal request_count
        request_count += 1
        if request_count == 1:
            return turn(message_call(text=text))
        second_request.set()
        assert finish.wait(4)
        return turn(reply("最终答复"))

    runtime = Runtime(SimpleNamespace(responses=SimpleNamespace(create=create)), "fake",
                      tmp_path / "main.jsonl", [], agent_inbox=telegram_tasks)

    async def drive():
        bot, adapter = attach_fake_bot(runtime)
        pending = asyncio.Event()
        cancelled = asyncio.Event()
        allow_send = asyncio.Event()
        delivery = bot.send_message

        async def send(**msg):
            if msg["text"] == _TEXT:
                pending.set()
                try:
                    await allow_send.wait()
                finally:
                    cancelled.set()
            return await delivery(**msg)

        if case == "partial_failure":
            bot.failure = lambda msg: msg["text"] == "乙"
        else:
            monkeypatch.setattr(bot, "send_message", send)

        runtime.start(adapter.view)
        try:
            if case == "no_entrance":
                runtime.submit("没有入口的回合", TurnView())
            else:
                await adapter.on_message(owner_update("开始"), None)
            if case in ("success", "cancel", "timeout"):
                await asyncio.wait_for(pending.wait(), 3)
                assert len(runtime.snapshot()) == 2 and not second_request.is_set()
                assert not bot.texts
                if case == "success":
                    allow_send.set()
                elif case == "cancel":
                    assert runtime.cancel()
            if case != "cancel":
                await until(second_request.is_set)
                if case == "success":
                    assert bot.texts == [_TEXT]
                    assert bot.sent[0]["link_preview_options"].is_disabled
                    await until(lambda: adapter._typing is not None)
            if case in ("cancel", "timeout"):
                await asyncio.wait_for(cancelled.wait(), 3)
                assert _TEXT not in bot.texts
            if case == "partial_failure":
                assert bot.texts == ["甲" * 4096]
            if case == "no_entrance":
                assert not bot.sent
            before = runtime.snapshot()
            assert len(before) == 3
            assert before[1]["call_id"] == before[2]["call_id"]
            expected = {
                "success": "已送达。",
                "partial_failure": "Telegram 送达结果未知",
                "timeout": "Telegram 送达结果未知",
                "cancel": "未送达：回合已取消",
                "no_entrance": "未送达：当前回合没有",
            }[case]
            assert before[2]["output"].startswith(expected)
            assert load_history(runtime.session_path) == before
            finish.set()
            await until(lambda: not runtime.busy)
            if case not in ("cancel", "no_entrance"):
                await until(lambda: "最终答复" in bot.texts)
            if case == "cancel":
                assert request_count == 1
                await until(lambda: "已中断本回合。" in bot.texts)
            assert adapter._typing is None
        finally:
            finish.set()
            allow_send.set()
            runtime.close()

    asyncio.run(drive())
