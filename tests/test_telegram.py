"""离线验证 Telegram 的鉴权、审批、收发及长轮询生命周期。"""

import asyncio
import json
import logging
import os
import signal
import sys
import threading
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from openai.types.responses import ResponseFunctionToolCall, ResponseReasoningItem
from telegram import Update
from telegram.error import BadRequest, Forbidden, InvalidToken, NetworkError, TimedOut
from telegram.request import HTTPXRequest

from palbot import runtime as runtime_module
from palbot.__main__ import main
from palbot.channels import telegram as telegram_module
from palbot.channels.telegram import TelegramConfig, TelegramEntrance, load_telegram_config
from palbot.channels.tui import PalBotApp, SystemNoticeCard
from palbot.config import Config
from palbot.context.session import load_history
from palbot.logs import setup_logging
from palbot.runtime import Runtime, TurnView
from palbot.tooling import tools
from palbot.tooling.security import SessionApprovals
from tests.test_runtime import reply, turn, until

_FAKE_TOKEN = "99999:fake-PalBot-test-token"
_OWNER = 54321
_UPDATE_IDS = count(1)


@pytest.fixture(autouse=True)
def no_telegram_network(monkeypatch):
    async def blocked(*_args, **_kwargs):
        pytest.fail("Telegram tests must not use the network")

    monkeypatch.setattr(HTTPXRequest, "do_request", blocked)


class FakeBot:
    def __init__(self):
        self.sent = []
        self.failure = None
        self.send_chat_action = AsyncMock()
        self.set_my_commands = AsyncMock()
        self.edit_message_text = AsyncMock()
        self.edit_message_reply_markup = AsyncMock()

    @property
    def texts(self):
        return [entry["text"] for entry in self.sent]

    async def send_message(self, **message):
        failure = self.failure(message) if self.failure else None
        if isinstance(failure, Exception):
            raise failure
        if failure:
            raise NetworkError(f"fake network error from bot{_FAKE_TOKEN}")
        self.sent.append(message)
        return SimpleNamespace(message_id=len(self.sent), text=message["text"])

    async def shutdown(self):
        pass


def attach_fake_bot(runtime, report=lambda _: None):
    bot = FakeBot()
    adapter = TelegramEntrance(TelegramConfig(_FAKE_TOKEN, _OWNER), runtime, report)
    adapter._loop = asyncio.get_running_loop()
    adapter._app = SimpleNamespace(bot=bot)
    return bot, adapter


def owner_update(text, *, number=None, chat_id=_OWNER, user_id=_OWNER, chat_type="private"):
    number = next(_UPDATE_IDS) if number is None else number
    return Update.de_json({
        "update_id": number,
        "message": {
            "message_id": number, "date": 0, "text": text,
            "chat": {"id": chat_id, "type": chat_type},
            "from": {"id": user_id, "is_bot": False, "first_name": "Fixture"},
        },
    }, None)


def callback(data, message_id, *, user_id=_OWNER, chat_type="private"):
    number = next(_UPDATE_IDS)
    query = SimpleNamespace(
        id=str(number), data=data, message=SimpleNamespace(message_id=message_id),
        answer=AsyncMock(),
    )
    return SimpleNamespace(
        update_id=number,
        effective_chat=SimpleNamespace(id=_OWNER, type=chat_type),
        effective_user=SimpleNamespace(id=user_id), callback_query=query,
    )


@pytest.mark.parametrize("value", ["", "fixture-invalid"])
def test_bad_configuration_is_safe(monkeypatch, value):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", _FAKE_TOKEN)
    monkeypatch.setenv("OWNER_ID", value)
    config, notice = load_telegram_config()
    assert config is None and "OWNER_ID" in notice and _FAKE_TOKEN not in notice
    monkeypatch.setenv("OWNER_ID", str(_OWNER))
    config, notice = load_telegram_config()
    assert config.owner_id == _OWNER and notice is None
    assert _FAKE_TOKEN not in repr(config) and str(_OWNER) not in repr(config)
    model_config = Config(_FAKE_TOKEN, "https://fake.invalid", "fake", Path("."), Path("main"))
    assert _FAKE_TOKEN not in repr(model_config)


def test_unauthorized_updates_are_silent(tmp_path, telegram_tasks):
    def create(**_request):
        pytest.fail("unauthorized update reached the model")

    runtime = Runtime(SimpleNamespace(responses=SimpleNamespace(create=create)), "fake",
                      tmp_path / "main.jsonl", [], agent_inbox=telegram_tasks)

    async def drive():
        bot, adapter = attach_fake_bot(runtime)
        runtime.start(adapter.view)
        try:
            await adapter.on_message(owner_update("群聊", chat_id=-17, chat_type="group"), None)
            await adapter.on_message(owner_update("别人", chat_id=7, user_id=7), None)
            await adapter.on_message(owner_update("伪造", user_id=7), None)
            await adapter.on_message(owner_update(None), None)
            await asyncio.sleep(0)
            assert not bot.texts and not runtime.busy
            assert not runtime.snapshot() and not runtime.session_path.exists()
        finally:
            runtime.close()

    asyncio.run(drive())


def test_shared_commands_cancel_and_cannot_quit(tmp_path, monkeypatch, telegram_tasks):
    for name in ("_PERMISSION_MODE", "_SANDBOX_TERMINAL"):
        monkeypatch.setattr(tools, name, getattr(tools, name))

    window = threading.Event()
    release = threading.Event()

    class SlowStream:
        def __iter__(self):
            window.set()
            assert release.wait(4)
            yield from turn(reply("已取消"))

        def close(self):
            release.set()

    seen = []

    def create(**request):
        seen.append(request)
        return SlowStream()

    runtime = Runtime(SimpleNamespace(responses=SimpleNamespace(create=create)), "fake",
                      tmp_path / "main.jsonl", [], agent_inbox=telegram_tasks)

    async def drive():
        bot, adapter = attach_fake_bot(runtime)
        app = PalBotApp(runtime=runtime)
        async with app.run_test() as pilot:
            try:
                for mode in ("turbo", "default", "manual"):
                    await adapter.on_message(owner_update(f"/{mode}"), None)
                    assert tools.get_permission_mode() == mode
                await adapter.on_message(owner_update("/mode default"), None)
                await adapter.on_message(owner_update("/mode"), None)
                await adapter.on_message(owner_update("/sandbox on"), None)
                assert tools.get_permission_mode() == "default"
                assert tools.is_sandbox_terminal_enabled()
                app.query_one("#prompt-input").value = "/sandbox off"
                await pilot.press("enter")
                assert not tools.is_sandbox_terminal_enabled()
                await adapter.on_message(owner_update("/exit"), None)
                await adapter.on_message(owner_update("/quit"), None)
                await until(lambda: bot.texts.count("请在运行 PalBot 的终端里退出。") == 2)
                assert not seen and not runtime.snapshot()

                await adapter.on_message(owner_update("开始"), None)
                await until(window.is_set)
                await adapter.on_message(owner_update("/cancel", user_id=17), None)
                assert not release.is_set()
                await adapter.on_message(owner_update("/cancel"), None)
                await until(lambda: "已中断本回合。" in bot.texts)
                (message,) = seen[0]["input"]
                assert message["role"] == "user"
                assert message["content"].partition("] ")[2] == "开始"
                assert "recorded_at" not in message
                assert "当前审批模式: default" in " ".join(bot.texts)
                assert all(item.get("content") != "/cancel" for item in runtime.snapshot())
            finally:
                release.set()

    try:
        asyncio.run(drive())
    finally:
        runtime.close()


@pytest.mark.parametrize(
    "decision", ["once", "session", "reject", "timeout", "cancel", "send_error"],
)
def test_telegram_headless_approval(decision, tmp_path, monkeypatch, telegram_tasks):
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_APPROVAL_MEMORY", SessionApprovals())
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "manual")
    monkeypatch.setattr(telegram_module, "APPROVAL_TIMEOUT", 0.2 if decision == "timeout" else 3)
    monkeypatch.setattr(telegram_module, "_TYPING_INTERVAL", 0.01)
    requests = []
    release = threading.Event()
    resumed = threading.Event()

    def create(**request):
        requests.append(request)
        if len(requests) % 2:
            return turn(ResponseFunctionToolCall(
                type="function_call", call_id=f"fake-{len(requests)}", name="write_file",
                arguments='{"path":"approval.txt","content":"approved"}',
            ))
        resumed.set()
        assert release.wait(4)
        return turn(reply("处理完成"))

    runtime = Runtime(SimpleNamespace(responses=SimpleNamespace(create=create)), "fake",
                      tmp_path / "main.jsonl", [], agent_inbox=telegram_tasks)

    async def drive():
        errors = []
        bot, adapter = attach_fake_bot(runtime, errors.append)
        if decision == "send_error":
            bot.failure = lambda msg: bool(msg.get("reply_markup"))
        if decision == "reject":
            bot.edit_message_text.side_effect = NetworkError(_FAKE_TOKEN)
        runtime.start(adapter.view)
        try:
            await adapter.on_message(owner_update("开始"), None)
            if decision != "send_error":
                await until(lambda: bool(bot.sent))
                assert "entities" not in bot.sent[0] and "parse_mode" not in bot.sent[0]
                markup = bot.sent[0]["reply_markup"]
                buttons = markup.inline_keyboard[0]
                assert [b.text for b in buttons] == ["允许一次", "本会话允许", "拒绝"]
                action = decision if decision in ("once", "session", "reject") else "once"
                data = next(b.callback_data for b in buttons if b.callback_data.endswith(action))
                outsider = callback(data, 1, user_id=17)
                await adapter.on_callback(outsider, None)
                outsider.callback_query.answer.assert_not_called()
                wrong_message = callback(data, 2)
                await adapter.on_callback(wrong_message, None)
                wrong_message.callback_query.answer.assert_awaited_once_with("审批已失效。")
                assert adapter._typing is None
                calls = bot.send_chat_action.await_count
                await asyncio.sleep(0.03)
                assert bot.send_chat_action.await_count == calls
                if decision == "cancel":
                    await adapter.on_message(owner_update("/cancel"), None)
                elif decision != "timeout":
                    clicked = callback(data, 1)
                    await adapter.on_callback(clicked, None)
                    clicked.callback_query.answer.assert_awaited_once()

                await until(lambda: bot.edit_message_text.await_count == 1)
                fields = bot.edit_message_text.await_args.kwargs
                status = {
                    "once": "已允许一次", "session": "本会话已允许", "reject": "已拒绝",
                    "cancel": "审批已取消", "timeout": "审批已过期",
                }[decision]
                assert fields["chat_id"] == _OWNER and fields["message_id"] == 1
                assert fields["text"] == f"{status}\n\n{bot.texts[0]}"
                assert fields["reply_markup"] is None
                assert fields["link_preview_options"].is_disabled
                assert "entities" not in fields and "parse_mode" not in fields
                if decision == "reject":
                    bot.edit_message_reply_markup.assert_awaited_once_with(
                        chat_id=_OWNER, message_id=1, reply_markup=None,
                    )
                old_button = callback(data, 1)
                await adapter.on_callback(old_button, None)
                old_button.callback_query.answer.assert_awaited_once_with("审批已失效。")
                if decision == "cancel":
                    assert adapter._typing is None
                else:
                    await until(resumed.is_set)
                    await until(lambda: bot.send_chat_action.await_count > calls)

            release.set()
            expected = "已中断本回合。" if decision == "cancel" else "处理完成"
            await until(lambda: expected in bot.texts and not runtime.busy)
            assert adapter._typing is None
            path = tmp_path / "approval.txt"
            assert path.exists() == (decision in ("once", "session"))
            assert tools.get_approval_memory().is_path_allowed("edit", str(path)) == (
                decision == "session"
            )
            output = next(item["output"] for item in load_history(runtime.session_path)
                          if item.get("type") == "function_call_output")
            if decision in ("timeout", "send_error", "reject"):
                assert "权限拒绝" in output
            if decision in ("timeout", "cancel"):
                assert not any("审批已" in text for text in bot.texts)
            if decision == "send_error":
                assert len(errors) == 1 and "送达结果未知" in errors[0]
                assert _FAKE_TOKEN not in " ".join(errors)
            if decision == "session":
                await adapter.on_message(owner_update("再来一次"), None)
                await until(lambda: bot.texts.count("处理完成") == 2)
                assert sum(bool(msg.get("reply_markup")) for msg in bot.sent) == 1
        finally:
            release.set()
            runtime.close()

    asyncio.run(drive())


@pytest.mark.parametrize("cancel", [False, True])
def test_native_commentary_is_delivered_before_the_final_request_finishes(
    tmp_path, cancel, telegram_tasks,
):
    entered, release = threading.Event(), threading.Event()
    commentary = "完整的中途说明"
    final = "最终回复"
    calls = []

    def initial_stream():
        yield SimpleNamespace(type="response.output_text.delta", delta="仅增量", output_index=0)
        yield from turn(
            reply(commentary, phase="commentary").model_copy(update={"id": "comment-1"}),
            reply(commentary, phase="commentary").model_copy(update={"id": "comment-2"}),
            reply("  ", phase="commentary"),
            ResponseReasoningItem(id="reason", type="reasoning", summary=[
                {"type": "summary_text", "text": "仅推理摘要"},
            ]),
            reply("普通工具轮次正文"),
            ResponseFunctionToolCall(
                type="function_call", call_id="read-jobs", name="job_list", arguments="{}",
            ),
        )

    def create(**request):
        calls.append(request)
        if len(calls) == 1:
            return initial_stream()
        entered.set()
        assert release.wait(4)
        return turn(reply(final, phase="final_answer"))

    runtime = Runtime(SimpleNamespace(responses=SimpleNamespace(create=create)), "fake",
                      tmp_path / "main.jsonl", [], agent_inbox=telegram_tasks)
    local = []
    view = TurnView(text=lambda *args: local.append(args), reply=local.append)

    async def drive():
        bot, adapter = attach_fake_bot(runtime)
        runtime.start(view)
        try:
            await adapter.on_message(owner_update("开始处理"), None)
            await until(entered.is_set)
            await until(lambda: bot.texts == [commentary, commentary])
            assert adapter._typing is not None and adapter._turn_active
            if cancel:
                assert runtime.cancel()
            release.set()
            ending = "已中断本回合。" if cancel else final
            await until(lambda: bot.texts == [commentary, commentary, ending])
            assert not adapter._turn_active and adapter._typing is None
        finally:
            release.set()
            runtime.close()

    asyncio.run(drive())
    history = load_history(runtime.session_path)
    displayed = [item for item in history if item.get("phase") == "commentary"
                 and item["content"][0]["text"] == commentary]
    assert [item["id"] for item in displayed] == ["comment-1", "comment-2"]
    assert not local and len(calls) == 2


def test_long_reply_and_send_failure_keep_jsonl(tmp_path, caplog, telegram_tasks):
    text = "**原样**" + "中" * 8200
    requests = []

    def create(**request):
        requests.append(request)
        return turn(reply(text))

    runtime = Runtime(SimpleNamespace(responses=SimpleNamespace(create=create)), "fake",
                      tmp_path / "main.jsonl", [], agent_inbox=telegram_tasks)

    async def drive():
        errors = []
        bot, adapter = attach_fake_bot(runtime, errors.append)
        runtime.start(TurnView())
        try:
            await adapter.on_message(owner_update("长回复"), None)
            await until(lambda: len(bot.sent) == 3)
            assert [len(msg) for msg in bot.texts] == [4096, 4096, len(text) - 8192]
            assert "".join(bot.texts) == text
            assert all("entities" not in msg and "parse_mode" not in msg for msg in bot.sent)
            assert all(msg["link_preview_options"].is_disabled for msg in bot.sent)
            bot.failure = lambda msg: msg["text"] == text[:4096]
            await adapter.on_message(owner_update("发送失败"), None)
            await until(lambda: bool(errors))
            assert "发送失败" in errors[0] and "送达结果未知" in errors[0]
            entries = load_history(runtime.session_path)
            assert entries[-2]["content"] == "发送失败"
            assert entries[-1]["content"][0]["text"] == text
        finally:
            runtime.close()

    asyncio.run(drive())
    assert _FAKE_TOKEN not in caplog.text and "Telegram 发送失败" in caplog.text


class FakeApplication:
    def __init__(self):
        self.events = []
        self.polled = threading.Event()
        self.bot = FakeBot()
        self.bot.id = 12345
        self.bot.get_updates = self.get_updates
        self.bot.delete_webhook = AsyncMock()

    def add_handler(self, _handler):
        pass

    def add_error_handler(self, _handler):
        pass

    async def __aenter__(self):
        self.events.append("initialize")
        return self

    async def __aexit__(self, *_args):
        self.events.append("shutdown")

    async def start(self):
        self.events.append("start")

    async def get_updates(self, *, allowed_updates, **_kwargs):
        assert allowed_updates == ["message", "callback_query"]
        if not self.polled.is_set():
            self.events.append("poll")
            self.polled.set()
            raise NetworkError(f"https://fake.invalid/bot{_FAKE_TOKEN}")
        await asyncio.Future()

    async def stop(self):
        self.events.append("stop")


def install_fake_application(monkeypatch, fake):
    class Builder:
        def __getattr__(self, name):
            if name == "build":
                return lambda: fake
            return lambda *_args: self

    monkeypatch.setattr(telegram_module.Application, "builder", Builder)


def fake_environment(monkeypatch, tmp_path, *, telegram=True):
    if telegram:
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", _FAKE_TOKEN)
        monkeypatch.setenv("OWNER_ID", str(_OWNER))
    config = Config(
        "fake-key", "https://fake.invalid", "fake",
        tmp_path, tmp_path / "main.jsonl", stt_provider="none",
    )
    monkeypatch.setattr(runtime_module, "load_environment", dict)
    monkeypatch.setattr(runtime_module, "load_config", lambda: config)
    monkeypatch.setattr(runtime_module, "OpenAI", lambda **_: object())
    monkeypatch.setattr(runtime_module, "setup_logging", lambda *_, **__: None)
    for name in ("_WORKSPACE", "_PERMISSION_MODE", "_SANDBOX_TERMINAL", "_APPROVAL_MEMORY"):
        monkeypatch.setattr(tools, name, getattr(tools, name))


@pytest.mark.parametrize("configured", [False, True])
def test_tui_startup_and_shutdown_share_process(monkeypatch, tmp_path, configured, caplog):
    fake_environment(monkeypatch, tmp_path, telegram=configured)
    fake = FakeApplication()
    install_fake_application(monkeypatch, fake)
    threads = []

    def run(app):
        async def drive():
            async with app.run_test() as pilot:
                if configured:
                    await until(fake.polled.is_set)
                    threads.extend(
                        thread for thread in threading.enumerate()
                        if thread.name == "palbot-telegram"
                    )
                    assert len(threads) == 1 and threads[0] is not threading.main_thread()
                    await until(lambda: any("轮询失败" in str(card.render())
                                            for card in app.query(SystemNoticeCard)))
                else:
                    assert not fake.events
                    assert "Telegram 未启用" in str(app.query_one(SystemNoticeCard).render())
                await pilot.press("ctrl+q")
        asyncio.run(drive())

    monkeypatch.setattr(PalBotApp, "run", run)
    from palbot.channels.tui import main as tui_main
    with caplog.at_level(logging.WARNING):
        tui_main()
    if configured:
        assert fake.events == ["initialize", "start", "poll", "stop", "shutdown"]
        assert not threads[0].is_alive()
        assert "Telegram 轮询失败" in caplog.text and _FAKE_TOKEN not in caplog.text
    else:
        assert not fake.events


def test_headless_switch_and_help(monkeypatch, tmp_path, capsys):
    fake_environment(monkeypatch, tmp_path)
    fake = FakeApplication()
    install_fake_application(monkeypatch, fake)

    def read(fd, size):
        assert fake.polled.wait(3)
        handler = signal.getsignal(signal.SIGINT)
        assert callable(handler)
        handler(signal.SIGINT, None)
        return os.read(fd, size)

    # 仅替换主入口的等待，不影响 Runtime 与 Telegram 的线程同步。
    from palbot import __main__
    monkeypatch.setattr(__main__, "read", read)
    monkeypatch.setattr(PalBotApp, "run", lambda _self: pytest.fail("headless started Textual"))
    monkeypatch.setattr(sys, "argv", ["palbot", "--telegram"])
    main()
    assert "PalBot Telegram 启动中" in capsys.readouterr().out
    assert "poll" in fake.events and fake.events[-1] == "shutdown"
    monkeypatch.setattr(sys, "argv", ["palbot", "--help"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 0 and "--telegram" in capsys.readouterr().out


def test_headless_missing_telegram_config(monkeypatch, tmp_path):
    fake_environment(monkeypatch, tmp_path, telegram=False)
    monkeypatch.setattr(sys, "argv", ["palbot", "--telegram"])

    with pytest.raises(SystemExit, match="Telegram 未启用"):
        main()


def test_startup_failure_keeps_token_out_of_diagnostics(
    monkeypatch, tmp_path, caplog, telegram_tasks,
):
    runtime = Runtime(None, "fake", tmp_path / "main.jsonl", [], agent_inbox=telegram_tasks)
    notices = []
    adapter = TelegramEntrance(TelegramConfig(_FAKE_TOKEN, _OWNER), runtime, notices.append)

    async def fail():
        raise InvalidToken(f"invalid {_FAKE_TOKEN}")

    monkeypatch.setattr(adapter, "_serve", fail)
    adapter.start()
    adapter._thread.join(timeout=3)
    adapter.close()
    assert notices == ["Telegram 服务异常退出（机器人凭证无效）。"]
    assert _FAKE_TOKEN not in caplog.text + " ".join(notices)


def test_tui_keeps_local_turn_after_telegram_exit(monkeypatch, tmp_path):
    from palbot.channels.tui import main as tui_main

    fake_environment(monkeypatch, tmp_path)
    model = SimpleNamespace(responses=SimpleNamespace(create=lambda **_: turn(reply("本地回复"))))
    monkeypatch.setattr(runtime_module, "OpenAI", lambda **_: model)

    async def fail(_channel):
        raise InvalidToken(_FAKE_TOKEN)

    def run(app):
        async def drive():
            async with app.run_test() as pilot:
                await until(lambda: any("服务异常退出" in str(card.render())
                                        for card in app.query(SystemNoticeCard)))
                app.runtime.submit("本地测试", app.turn_view)
                await until(lambda: "本地回复" in str(app.runtime.snapshot()))
                await pilot.press("ctrl+q")

        asyncio.run(drive())

    monkeypatch.setattr(TelegramEntrance, "_poll", fail)
    monkeypatch.setattr(PalBotApp, "run", run)
    tui_main()


@pytest.mark.parametrize("menu_fails", [False, True])
def test_real_ptb_polling_retries_and_confirms_offsets(
    monkeypatch, tmp_path, caplog, menu_fails, telegram_tasks,
):
    """使用 PTB 的实际长轮询，把所有 HTTP 请求拦截到本地。"""
    calls = []
    attempts = 0
    finished = threading.Event()
    reports = []

    async def request(_self, url, method, request_data=None, **_kwargs):
        nonlocal attempts
        api = url.rsplit("/", 1)[-1]
        params = request_data.parameters if request_data else {}
        calls.append((api, params))
        if api == "getMe":
            result = {"id": 12345, "is_bot": True, "first_name": "Fake", "username": "fake_bot"}
        elif api == "deleteWebhook":
            result = True
        elif api == "setMyCommands":
            if menu_fails:
                raise NetworkError(f"failed to reach {url}")
            result = True
        elif api == "sendChatAction":
            result = True
        elif api == "getUpdates":
            attempts += 1
            if attempts == 1:
                raise NetworkError(f"failed to reach {url}")
            if attempts == 2:
                result = [owner_update("实际长轮询", number=1).to_dict()]
            elif not params.get("timeout"):
                result = []
            else:
                await asyncio.Future()
        elif api == "sendMessage":
            owner = owner_update(params["text"]).message
            result = owner.to_dict()
            if params["text"] == "轮询成功":
                finished.set()
        else:
            raise AssertionError(f"unexpected API method {api}")
        return 200, json.dumps({"ok": True, "result": result}).encode()

    monkeypatch.setattr(HTTPXRequest, "do_request", request)
    runtime = Runtime(
        SimpleNamespace(responses=SimpleNamespace(create=lambda **_: turn(reply("轮询成功")))),
        "fake", tmp_path / "main.jsonl", [], agent_inbox=telegram_tasks,
    )
    adapter = TelegramEntrance(TelegramConfig(_FAKE_TOKEN, _OWNER), runtime, reports.append)
    runtime.start(adapter.view)
    adapter.start()
    try:
        assert finished.wait(5)
    finally:
        adapter.close()
        runtime.close()
    assert reports == ["Telegram 轮询失败，正在重试（网络连接失败）。"]
    [menu] = [params for api, params in calls if api == "setMyCommands"]
    assert set(menu) == {"commands"}
    assert [entry["command"] for entry in menu["commands"]] == [
        "mode", "turbo", "default", "manual", "sandbox", "cancel", "start", "help",
    ]
    assert ("Telegram 命令菜单登记失败" in caplog.text) == menu_fails
    assert _FAKE_TOKEN not in caplog.text
    assert any(api == "getUpdates" and params.get("offset") == 2 for api, params in calls)
    assert load_history(runtime.session_path)[0]["content"] == "实际长轮询"
    assert not adapter._thread.is_alive()


def test_start_and_help_stay_local(tmp_path, monkeypatch, telegram_tasks):
    runtime = Runtime(None, "fake", tmp_path / "main.jsonl", [], agent_inbox=telegram_tasks)
    submit = AsyncMock()
    monkeypatch.setattr(runtime, "submit", submit)

    async def drive():
        bot, adapter = attach_fake_bot(runtime)
        for command in ("/start", "/help", "/start@fake_bot payload", "/help@fake_bot"):
            await adapter.on_message(owner_update(command), None)
        await adapter.on_message(owner_update("/help", user_id=5), None)
        await until(lambda: len(bot.sent) == 4)
        assert len(set(bot.texts)) == 1
        assert "同一个 PalBot" in bot.texts[0]
        assert all(f"/{command}" in bot.texts[0] for command in (
            "mode", "turbo", "default", "manual", "sandbox", "cancel", "start", "help",
        ))
        assert "图片、语音或音频" in bot.texts[0] and "/refresh" not in bot.texts[0]
        assert all(message["link_preview_options"].is_disabled for message in bot.sent)
        assert all("entities" not in msg and "parse_mode" not in msg for msg in bot.sent)
        submit.assert_not_called()
        assert not runtime.snapshot() and not runtime.session_path.exists()

    asyncio.run(drive())


def test_exit_cancels_inflight_typing(tmp_path, monkeypatch, telegram_tasks):
    runtime = Runtime(None, "fake", tmp_path / "main.jsonl", [], agent_inbox=telegram_tasks)
    app = FakeApplication()
    install_fake_application(monkeypatch, app)
    typing = threading.Event()
    stopped = threading.Event()

    async def send_action(**_kwargs):
        typing.set()
        try:
            await asyncio.Future()
        finally:
            stopped.set()

    app.bot.send_chat_action.side_effect = send_action
    adapter = TelegramEntrance(TelegramConfig(_FAKE_TOKEN, _OWNER), runtime, lambda _: None)
    adapter.start()
    try:
        assert app.polled.wait(4)
        adapter.view.started()
        assert typing.wait(4)
    finally:
        adapter.close()
    assert stopped.is_set() and adapter._typing is None
    assert not adapter._thread.is_alive()


@pytest.mark.parametrize("failed_turn", [False, True])
def test_typing_renews_and_clears_even_if_send_chat_action_fails(
    tmp_path, monkeypatch, caplog, failed_turn,
    telegram_tasks,
):
    release = threading.Event()
    monkeypatch.setattr(telegram_module, "_TYPING_INTERVAL", 0.01)

    def create(**_request):
        assert release.wait(4)
        if failed_turn:
            raise RuntimeError("假模型错误")
        return turn(reply("最终正文"))

    runtime = Runtime(SimpleNamespace(responses=SimpleNamespace(create=create)), "fake",
                      tmp_path / "main.jsonl", [], agent_inbox=telegram_tasks)

    async def drive():
        bot, adapter = attach_fake_bot(runtime)
        bot.send_chat_action.side_effect = [NetworkError(_FAKE_TOKEN), True, True, True]
        runtime.start(adapter.view)
        try:
            await adapter.on_message(owner_update("开始"), None)
            await until(lambda: bot.send_chat_action.await_count >= 2)
            task = adapter._typing
            adapter.view.started()
            await asyncio.sleep(0)
            assert task is adapter._typing
            assert bot.send_chat_action.await_args.kwargs == {"chat_id": _OWNER, "action": "typing"}
            assert not bot.texts
            release.set()
            expected = "请求异常：RuntimeError: 假模型错误" if failed_turn else "最终正文"
            await until(lambda: bot.texts == [expected])
            assert adapter._typing is None and task.cancelled()
        finally:
            release.set()
            runtime.close()

    asyncio.run(drive())
    assert "Telegram 输入状态发送失败" in caplog.text and _FAKE_TOKEN not in caplog.text


def test_file_log_and_runtime_error_hide_fake_token(monkeypatch, tmp_path, telegram_tasks):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", _FAKE_TOKEN)
    root = logging.getLogger()
    with monkeypatch.context() as patch:
        patch.setattr(root, "handlers", root.handlers[:])
        patch.setattr(root, "level", root.level)
        patch.setattr(sys, "excepthook", sys.excepthook)
        patch.setattr(threading, "excepthook", threading.excepthook)
        setup_logging({}, home=tmp_path)
        log_handler = root.handlers[-1]
        try:
            def fail(**_kwargs):
                raise ValueError(f"fixture error: {_FAKE_TOKEN}")

            runtime = Runtime(SimpleNamespace(responses=SimpleNamespace(create=fail)), "fake",
                              tmp_path / "main.jsonl", [], agent_inbox=telegram_tasks)
            complete = threading.Event()
            output = []
            view = TurnView(notice=output.append, finished=complete.set)
            adapter = TelegramEntrance(TelegramConfig(_FAKE_TOKEN, _OWNER), runtime, output.append)
            adapter._on_poll_error(NetworkError(f"fake error {_FAKE_TOKEN}"))
            runtime.start(view)
            try:
                runtime.submit("开始", view)
                assert complete.wait(3)
            finally:
                runtime.close()
            assert any("fixture error" in line for line in output)
            assert _FAKE_TOKEN not in "\n".join(output)
            log = (tmp_path / ".palbot" / "logs" / "palbot.log").read_text()
            assert "轮询失败" in log and _FAKE_TOKEN not in log
        finally:
            log_handler.close()


def test_only_model_body_uses_formatting_and_history_keeps_raw_markdown(
    tmp_path, monkeypatch, telegram_tasks,
):
    source = f"**正文** <b>原始 HTML</b> `{_FAKE_TOKEN}`"
    model = SimpleNamespace(responses=SimpleNamespace(create=lambda **_: turn(reply(source))))
    runtime = Runtime(model, "fake", tmp_path / "main.jsonl", [], agent_inbox=telegram_tasks)
    monkeypatch.setattr(telegram_module, "_HELP", "**固定帮助**")

    async def drive():
        bot, adapter = attach_fake_bot(runtime)
        runtime.start(adapter.view)
        try:
            await adapter.on_message(owner_update("/help"), None)
            await adapter.on_message(owner_update("开始"), None)
            await until(lambda: len(bot.sent) == 2)
            assert bot.texts[0] == "**固定帮助**"
            text = "正文 原始 HTML [已隐藏:TELEGRAM_BOT_TOKEN]"
            assert bot.texts[1] == text
            assert [entity.type for entity in bot.sent[1]["entities"]] == ["bold", "code"]
            assert _FAKE_TOKEN not in bot.texts[1]
            assert load_history(runtime.session_path)[-1]["content"][0]["text"] == source

            assert await adapter._send_user_message("*中途正文*", None)
            assert bot.texts[2] == "中途正文"
            assert [entity.type for entity in bot.sent[2]["entities"]] == ["italic"]
            adapter.view.notice("**通知** <b>原文</b>")
            await until(lambda: len(bot.sent) == 4)
            assert bot.texts[3] == "**通知** <b>原文</b>"
            assert "entities" not in bot.sent[0] and "entities" not in bot.sent[3]
            assert all("parse_mode" not in msg for msg in bot.sent)
            assert all(msg["link_preview_options"].is_disabled for msg in bot.sent)
        finally:
            runtime.close()

    asyncio.run(drive())


@pytest.mark.parametrize(("error", "fallback"), [
    (BadRequest("Can't parse entities: bad offset"), True),
    (BadRequest("Unsupported start tag"), True),
    (BadRequest("Chat not found"), False),
    (NetworkError("read failed"), False),
    (TimedOut(), False),
    (Forbidden("chat forbidden"), False),
    (InvalidToken("invalid"), False),
])
def test_formatted_send_retries_only_explicit_entity_rejection(
    tmp_path, error, fallback, telegram_tasks,
):
    runtime = Runtime(None, "fake", tmp_path / "main.jsonl", [], agent_inbox=telegram_tasks)

    async def drive():
        reports = []
        bot, adapter = attach_fake_bot(runtime, reports.append)
        attempts = []

        def fail_rendered(message):
            attempts.append(message)
            return error if message.get("entities") else None

        bot.failure = fail_rendered
        unknown = isinstance(error, NetworkError) and not isinstance(error, BadRequest)
        if unknown:
            with pytest.raises(telegram_module.FileDeliveryError, match="送达结果未知"):
                await adapter._send_user_message("**正文**", None)
        else:
            assert await adapter._send_user_message("**正文**", None) is fallback
        assert attempts[0]["text"] == "正文" and len(attempts[0]["entities"]) == 1
        if fallback:
            assert len(attempts) == 2 and bot.texts == ["**正文**"]
            assert "entities" not in attempts[1] and not reports
        else:
            assert len(attempts) == (3 if unknown else 1)
            assert not bot.sent and len(reports) == 1
            assert all(attempt.get("entities") for attempt in attempts)
        assert all("parse_mode" not in msg for msg in attempts)

    asyncio.run(drive())


def test_plain_fallback_sends_raw_once_even_if_formatting_was_requested(tmp_path, telegram_tasks):
    runtime = Runtime(None, "fake", tmp_path / "main.jsonl", [], agent_inbox=telegram_tasks)

    async def drive():
        bot, adapter = attach_fake_bot(runtime)
        original = "<img src='example'>"
        await adapter._send(original, formatted=True)
        assert bot.texts == [original] and "entities" not in bot.sent[0]
        await adapter._send('[不可点](javascript:alert(1))', formatted=True)
        assert bot.texts[-1] == "不可点" and not bot.sent[-1].get("entities")

        attempts = []

        def fail_plain(message):
            attempts.append(message)
            return BadRequest("Can't parse entities")

        bot.failure = fail_plain
        assert await adapter._send(original, formatted=True) is None
        assert len(attempts) == 1 and "entities" not in attempts[0]

    asyncio.run(drive())
