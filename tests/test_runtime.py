"""单会话、现有 Agent 与两个入口之间的验收。"""

import asyncio
import logging
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage
from textual.widgets import Input

from palbot.channels.tui import AssistantMessageCard, PalBotApp, UserMessageCard
from palbot.context.session import load_history
from palbot.context.wire import format_recorded_time
from palbot.core.agent import SYSTEM_PROMPT
from palbot.media.stt import Transcriber
from palbot.runtime import Runtime, TurnView, instance_lock
from palbot.tasks.jobs import TaskNotification
from palbot.tooling import tools
from palbot.tooling.security import SessionApprovals


def reply(text, *, phase=None):
    return ResponseOutputMessage(
        id="fake", type="message", role="assistant", status="completed", phase=phase,
        content=[{"type": "output_text", "text": text, "annotations": []}],
    )


def turn(*items):
    for idx, item in enumerate(items):
        yield SimpleNamespace(type="response.output_item.done", item=item, output_index=idx)
    yield SimpleNamespace(type="response.completed")


async def until(check, timeout=4):
    async def wait():
        while not check():
            await asyncio.sleep(0.01)
    await asyncio.wait_for(wait(), timeout=timeout)


def test_tui_and_telegram_share_backend_and_refresh(tmp_path, monkeypatch, telegram_tasks):
    from tests.test_telegram import attach_fake_bot, owner_update

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "one.txt").write_text("shared file")
    skill = Path.home() / ".palbot" / "skills" / "fixture" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: fixture\ndescription: fixture shared skill\n---\n")
    monkeypatch.setattr(tools, "_WORKSPACE", workspace)
    monkeypatch.setattr(tools, "_APPROVAL_MEMORY", SessionApprovals())
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "default")
    monkeypatch.setattr(tools, "_SANDBOX_TERMINAL", True)
    memory = tools.get_approval_memory()
    session = tmp_path / "custom.jsonl"
    requests = []
    window = threading.Event()
    release = threading.Event()

    def create(**request):
        assert load_history(session)[-1]["role"] == "user" or len(requests) == 2
        requests.append(request)
        assert tools.get_workspace() == workspace
        assert tools.get_approval_memory() is memory
        assert tools.is_sandbox_terminal_enabled()
        assert tools.get_permission_mode() == "default"
        if len(requests) == 1:
            return turn(reply("TUI 的回复"))
        if len(requests) == 2:
            window.set()
            assert release.wait(4)
            return turn(
                reply("过程文字", phase="commentary"),
                reply("工具轮次的文字"),
                ResponseFunctionToolCall(
                    type="function_call", call_id="call-fake", name="read_file",
                    arguments='{"path":"one.txt"}',
                ),
            )
        return turn(reply("Telegram 的回复"))

    client = SimpleNamespace(
        base_url="https://fake.invalid/v1", responses=SimpleNamespace(create=create),
    )
    stt = Transcriber("none", (), 1, tmp_path / "models", tmp_path / "transcripts")
    runtime = Runtime(
        client, "shared-model", session, [], transcriber=stt, agent_inbox=telegram_tasks,
    )

    async def drive():
        app = PalBotApp(runtime=runtime)
        bot, adapter = attach_fake_bot(runtime)
        async with app.run_test() as pilot:
            try:
                inp = app.query_one(Input)
                inp.value = "同一个输入"
                await pilot.press("enter")
                await until(lambda: len(requests) == 1 and not app.is_busy)
                assert [card.text_buffer for card in app.query(AssistantMessageCard)] == [
                    "TUI 的回复",
                ]

                await adapter.on_message(owner_update("同一个输入"), None)
                await until(window.is_set)
                await adapter.on_message(owner_update("排队插话"), None)
                assert len(requests) == 2
                [pending] = telegram_tasks.pending()
                assert pending.content["text"] == "排队插话"
                assert pending.dedupe_key.startswith("tg:")
                assert "排队插话" not in session.read_text()
                release.set()
                await until(lambda: any("Telegram 的回复" == msg for msg in bot.texts))
                assert not runtime.busy
                assert [card.text_buffer for card in app.query(AssistantMessageCard)] == [
                    "TUI 的回复",
                ]
                assert bot.texts == ["过程文字", "Telegram 的回复"]

                before = session.read_bytes()
                inp.value = "/refresh"
                await pilot.press("enter")
                last_user = str(list(app.query(UserMessageCard))[-1].render())
                assert last_user == "❯ 你\n排队插话"
                assert [card.text_buffer for card in app.query(AssistantMessageCard)] == [
                    "TUI 的回复", "过程文字", "工具轮次的文字", "Telegram 的回复",
                ]
                assert session.read_bytes() == before and len(requests) == 3
            finally:
                release.set()
                runtime.stop()

    try:
        asyncio.run(drive())
    finally:
        runtime.close()

    first, second, third = requests
    history = load_history(session)
    original_users = [item for item in history if item.get("role") == "user"]
    expected_users = []
    for item in original_users:
        prefix = format_recorded_time(item["recorded_at"])
        assert prefix
        expected_users.append({"role": "user", "content": f"{prefix} {item['content']}"})
    assert [item["content"] for item in original_users] == ["同一个输入", "同一个输入", "排队插话"]
    assert first["input"][-1] == expected_users[0]
    assert second["input"][-1] == expected_users[1]
    assert first["tools"] == second["tools"] == third["tools"] == [
        *tools.TOOLS, tools.SUBAGENT_SPAWN_TOOL, *tools.CRON_TOOLS,
    ]
    assert first["model"] == second["model"] == third["model"] == "shared-model"
    assert first["instructions"] == second["instructions"] == third["instructions"]
    assert SYSTEM_PROMPT in first["instructions"]
    assert "fixture shared skill" in first["instructions"]
    assert [item for item in third["input"] if item.get("role") == "user"] == expected_users
    assert "shared file" in third["input"][-2]["output"]
    assert history == runtime.snapshot()
    restarted = Runtime(client, "shared-model", session, history, agent_inbox=telegram_tasks)
    try:
        assert restarted.snapshot() == runtime.snapshot()
        assert restarted.cache_key == runtime.cache_key
    finally:
        restarted.close()


def test_background_notification_wakes_recent_entrance(tmp_path):
    tui_notices = []
    telegram_notices = []
    telegram_replies = []
    window = threading.Event()
    release = threading.Event()
    requests = []

    def create(**request):
        requests.append(request)
        if len(requests) == 1:
            window.set()
            assert release.wait(4)
        return turn(reply("任务总结"))

    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    runtime = Runtime(client, "fake", tmp_path / "main.jsonl", [])
    tui = TurnView(notification=tui_notices.append)
    telegram = TurnView(notification=telegram_notices.append, reply=telegram_replies.append)
    runtime.start(tui)

    async def drive():
        runtime.submit("从 TUI 开始", tui)
        await until(window.is_set)
        assert "当前审批模式" in runtime.command("/mode", telegram)
        release.set()
        await until(lambda: not runtime.busy)
        notice = TaskNotification("任务 #7 完成")
        runtime.post_notification(notice)
        await until(lambda: telegram_replies == ["任务总结"])
        assert telegram_notices == [notice] and not tui_notices
        stored_notice = next(
            item for item in runtime.snapshot() if item.get("input_source") == "task_notification"
        )
        recorded_at = stored_notice["recorded_at"]
        assert format_recorded_time(recorded_at)
        assert stored_notice == {**notice.history_item(), "recorded_at": recorded_at}

    try:
        asyncio.run(drive())
    finally:
        release.set()
        runtime.close()


def test_second_process_exits_before_loading_or_repairing_session(tmp_path):
    session = tmp_path / "session.jsonl"
    # 启动若绕过锁，load_history 会补写缺失的工具结果。
    session.write_text(
        '{"type":"item","item":{"type":"function_call","call_id":"fake"}}\n',
    )
    before = session.read_bytes()
    marker = tmp_path / "boot"
    script = f"""
from pathlib import Path
from palbot import runtime
from palbot.__main__ import main
def load_environment():
    Path({str(marker)!r}).touch()
    return {{}}
runtime.load_environment = load_environment
main()
"""
    with instance_lock():
        second = subprocess.run(
            [sys.executable, "-c", script, "--telegram"],
            capture_output=True, text=True, check=False, timeout=5,
        )
        assert second.returncode != 0 and "PalBot 已在运行" in second.stderr
        assert not marker.exists()
        assert session.read_bytes() == before
    with instance_lock():
        assert not marker.exists()


def test_runtime_approval_without_an_interactive_view_fails_closed(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "manual")
    monkeypatch.setattr(tools, "_APPROVAL_MEMORY", SessionApprovals())
    counter = 0

    def create(**_request):
        nonlocal counter
        counter += 1
        if counter == 1:
            return turn(ResponseFunctionToolCall(
                type="function_call", call_id="no-entrance", name="write_file",
                arguments='{"path":"must-not-write","content":"test"}',
            ))
        return turn(reply("权限错误"))

    runtime = Runtime(SimpleNamespace(responses=SimpleNamespace(create=create)), "fake",
                      tmp_path / "main.jsonl", [])
    done = threading.Event()
    view = TurnView(finished=done.set)
    runtime.start(view)
    try:
        with caplog.at_level(logging.INFO):
            runtime.submit("触发工具", view)
            assert done.wait(4)
        assert not (tmp_path / "must-not-write").exists()
        assert "权限拒绝" in runtime.snapshot()[-2]["output"]
    finally:
        runtime.close()
