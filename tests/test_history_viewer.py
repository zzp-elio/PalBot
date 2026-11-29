"""Textual 假驱动验证和后端并行的只读入口。"""

import asyncio
import json
import os
import subprocess
import sys

import pytest
from textual.containers import VerticalScroll
from textual.widgets import Input, Static

from palbot import __main__ as entrypoint
from palbot.channels import tui
from palbot.context import session
from tests.test_runtime import until
from tests.test_session_readonly import fingerprint, forbid


def write_history(path, *items):
    path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in items))


def rendered(app, selector):
    return str(app.query_one(selector, Static).render())


def test_explicit_cli_viewer_skips_config_backend_and_other_history(tmp_path, monkeypatch):
    home = tmp_path / "explicit-viewer-home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    selected = tmp_path / "chosen [literal].jsonl"
    write_history(
        selected,
        {"role": "user", "content": "/quit [literal]"},
        {"role": "assistant", "content": "正在检查。"},
        {"type": "function_call", "name": "send_user_file",
         "call_id": "file", "arguments": '{"path":"report [draft].md"}'},
        {"type": "function_call_output", "call_id": "file", "output": "已登记 report [draft].md"},
    )
    decoy = tmp_path / "unselected.jsonl"
    decoy.write_text('{"role":"user","content":"wrong history"}\n')
    monkeypatch.setenv("PALBOT_SESSION_PATH", str(decoy))
    before = fingerprint(selected)
    for hook in (
        "palbot.config.load_environment", "palbot.config.load_config", "palbot.config._read_toml",
        "palbot.config.load_dotenv", "palbot.config.dotenv_values",
        "palbot.runtime.load_environment", "palbot.runtime.OpenAI", "palbot.runtime.instance_lock",
        "palbot.runtime.open_runtime", "palbot.channels.telegram.open_telegram",
        "palbot.channels.tui.OpenAI", "palbot.channels.tui.open_runtime",
        "palbot.channels.tui.Runtime",
        "palbot.context.session.load_history", "palbot.context.session.append_items",
    ):
        monkeypatch.setattr(hook, forbid)
    opens = []
    actual_open = session.os.open

    def check_open(path, flags, *args, **kwargs):
        if str(path).endswith(".jsonl"):
            assert path == selected and flags & os.O_ACCMODE == os.O_RDONLY
            opens.append(path)
        return actual_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(session.os, "open", check_open)

    def run_fake(app):
        async def exercise():
            async with app.run_test() as pilot:
                assert app.session_path == selected
                assert not app.query(Input)
                assert "不能发送指令" in rendered(app, "#history-readonly")
                assert "4 条历史" in rendered(app, "#history-status")
                assert "/quit [literal]" in str(app.query_one(tui.UserMessageCard).render())
                assert app.query_one(tui.AssistantMessageCard).text_buffer == "正在检查。"
                tool_cards = " ".join(str(card.render()) for card in app.query(tui.ToolCallCard))
                assert "send_user_file" in tool_cards and "report [draft].md" in tool_cards
                await pilot.press("enter")
                assert app.is_running
                await pilot.press("ctrl+q")
        asyncio.run(exercise())

    monkeypatch.setattr(tui.HistoryViewerApp, "run", run_fake)
    monkeypatch.setattr(sys, "argv", ["palbot", "--history", "--history-file", str(selected)])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    entrypoint.main()
    assert opens == [selected]
    assert fingerprint(selected) == before
    assert not list(home.iterdir())


def test_cli_without_file_displays_configured_history(tmp_path, monkeypatch):
    home = tmp_path / "home"
    settings = home / ".palbot" / "config.toml"
    settings.parent.mkdir(parents=True)
    settings.write_text('session_path = "~/custom.jsonl"\n')
    configured = home / "custom.jsonl"
    write_history(configured, {"role": "user", "content": "共同历史"})
    write_history(settings.parent / "main.jsonl", {"role": "user", "content": "默认文件"})
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(sys, "argv", ["palbot", "--history"])

    def run_fake(app):
        async def exercise():
            async with app.run_test():
                assert app.session_path == configured
                assert "共同历史" in str(app.query_one(tui.UserMessageCard).render())
        asyncio.run(exercise())

    monkeypatch.setattr(tui.HistoryViewerApp, "run", run_fake)
    entrypoint.main()


@pytest.mark.parametrize("args", [
    ["--history-file", "/fixture.jsonl"],
    ["--history", "--history-file", "relative.jsonl"],
    ["--history", "--telegram"],
    ["--history", "--cli"],
])
def test_history_arguments_do_not_fall_through_to_another_mode(monkeypatch, args):
    monkeypatch.setattr(sys, "argv", ["palbot", *args])
    monkeypatch.setattr(entrypoint, "_run_telegram", forbid)
    monkeypatch.setattr(tui, "main", forbid)
    monkeypatch.setattr(tui, "run_history_viewer", forbid)
    with pytest.raises(SystemExit) as stopped:
        entrypoint.main()
    assert stopped.value.code == 2


def test_refresh_handles_partial_tail_replace_and_keeps_scroll(tmp_path):
    path = tmp_path / "live.jsonl"
    write_history(path, *({"role": "user", "content": f"第 {i} 行 [普通文字]"} for i in range(30)))
    with path.open("ab") as writer:
        writer.write(b'bad json\n{"role":"assistant","content":"fresh')
    before = fingerprint(path)

    async def exercise():
        app = tui.HistoryViewerApp(path)
        async with app.run_test(size=(90, 24)) as pilot:
            await pilot.pause()
            scroll = app.query_one("#chat-scroll", VerticalScroll)
            assert scroll.max_scroll_y > 20 and scroll.scroll_y == scroll.max_scroll_y
            assert "跳过 1 条损坏记录" in rendered(app, "#history-status")
            assert "末行尚未写完整" in rendered(app, "#history-status")
            assert len(app.query(tui.UserMessageCard)) == 30
            assert not app.query(tui.AssistantMessageCard)
            assert fingerprint(path) == before
            scroll.scroll_to(y=12, animate=False, immediate=True)
            await pilot.pause()
            assert scroll.scroll_y == 12

            with path.open("ab") as writer:
                writer.write(b' text"}\n')
            after_append = fingerprint(path)
            await pilot.press("ctrl+r")
            await until(lambda: bool(app.query(tui.AssistantMessageCard)))
            await pilot.pause()
            assert app.query_one(tui.AssistantMessageCard).text_buffer == "fresh text"
            assert scroll.scroll_y == 12
            assert "末行尚未写完整" not in rendered(app, "#history-status")
            assert fingerprint(path) == after_append

            replacement = path.with_name("replacement.jsonl")
            write_history(replacement, {"role": "user", "content": "新版本"})
            os.replace(replacement, path)
            replaced = fingerprint(path)
            await pilot.click("#history-refresh")
            await until(lambda: len(app.query(tui.UserMessageCard)) == 1)
            await pilot.pause()
            assert "新版本" in str(app.query_one(tui.UserMessageCard).render())
            assert scroll.scroll_y == scroll.max_scroll_y == 0
            assert "跳过" not in rendered(app, "#history-status")
            assert fingerprint(path) == replaced

    asyncio.run(exercise())


def test_viewer_missing_or_unreadable_is_visible_and_keeps_last_read(tmp_path, monkeypatch):
    path = tmp_path / "empty" / "main.jsonl"
    actual_open = session.os.open

    async def exercise():
        app = tui.HistoryViewerApp(path)
        async with app.run_test() as pilot:
            assert "没有历史" in rendered(app, "#history-status")
            assert not path.parent.exists()
            path.parent.mkdir()
            write_history(path, {"role": "user", "content": "已读"})
            await pilot.press("ctrl+r")
            await until(lambda: bool(app.query(tui.UserMessageCard)))

            def denied(candidate, *args, **kwargs):
                if candidate == path:
                    raise PermissionError(13, "fixture denied")
                return actual_open(candidate, *args, **kwargs)

            monkeypatch.setattr(session.os, "open", denied)
            await pilot.press("ctrl+r")
            await until(lambda: "fixture denied" in rendered(app, "#history-status"))
            assert "上次读取的历史" in rendered(app, "#history-status")
            assert "已读" in str(app.query_one(tui.UserMessageCard).render())

    asyncio.run(exercise())


def test_viewer_exits_without_stopping_fake_backend_holding_runtime_lock(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "backend-home"))
    selected = tmp_path / "backend-custom.jsonl"
    ready, release, alive = (tmp_path / name for name in ("ready", "release", "alive"))
    script = """
import json, os, sys, time
from pathlib import Path
from palbot.runtime import instance_lock
history, ready, release, alive = map(Path, sys.argv[1:])
with instance_lock():
    history.write_text(json.dumps({"role":"user", "content":"from active backend"}) + "\\n")
    ready.write_text(str(os.getpid()))
    until = time.monotonic() + 15
    while not release.exists() and time.monotonic() < until:
        time.sleep(0.02)
    alive.touch()
"""
    command = [sys.executable, "-c", script, *map(str, (selected, ready, release, alive))]
    backend = subprocess.Popen(command)
    try:
        async def exercise():
            await until(ready.exists, timeout=6)
            app = tui.HistoryViewerApp(selected)
            async with app.run_test() as pilot:
                assert "from active backend" in str(app.query_one(tui.UserMessageCard).render())
                await pilot.press("ctrl+c")
            assert not app.is_running

        asyncio.run(exercise())
        assert int(ready.read_text()) == backend.pid and backend.poll() is None
        release.touch()
        assert backend.wait(timeout=5) == 0 and alive.exists()
    finally:
        release.touch()
        if backend.poll() is None:
            try:
                backend.wait(timeout=5)
            except subprocess.TimeoutExpired:
                backend.kill()
                backend.wait(timeout=5)
