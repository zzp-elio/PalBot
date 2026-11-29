"""Entrypoint and Telegram transport transactions with an isolated HOME."""

import asyncio
import logging
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from telegram import Update
from telegram.error import BadRequest, RetryAfter, TimedOut

from palbot import __main__
from palbot import runtime as runtime_module
from palbot.channels import telegram as telegram_module
from palbot.channels.telegram import TelegramConfig, TelegramEntrance
from palbot.channels.telegram_inbox import TelegramInbox
from palbot.channels.tui import PalBotApp, TurnUpdate
from palbot.context.session import append_items, load_history
from palbot.media import store as media
from palbot.runtime import Runtime, TurnView, open_runtime
from palbot.tasks.coordinator import V1TaskCoordinator
from palbot.tasks.jobs import SharedShellJobs
from palbot.tasks.task_messages import AgentInbox
from palbot.tasks.task_schema import V1_SCHEMA_V11
from palbot.tasks.task_store import TaskStoreError, V1TaskStore
from palbot.tasks.worker_shell import group_alive
from tests.test_runtime import reply, turn, until
from tests.test_telegram import _FAKE_TOKEN, _OWNER, attach_fake_bot, fake_environment
from tests.test_telegram_durable_inbox import incoming
from tests.test_telegram_media import media_update, photo, png
from tests.test_v1_worker import delegate, wait_for


@contextmanager
def inbox_runtime(path, client=None):
    store = V1TaskStore(path / "v1.sqlite", path / "tasks")
    runtime = Runtime(client, "fake", path / "main.jsonl", [], agent_inbox=AgentInbox(store))
    try:
        yield store, runtime
    finally:
        runtime.close()
        store.close()


def messages(store):
    with store._database() as db:
        return [dict(row) for row in db.execute("SELECT * FROM agent_messages ORDER BY message_id")]


@pytest.mark.parametrize("mode", ["tui", "telegram", "cli"])
def test_production_entry_uses_one_v1_backend_and_preserves_old_files(monkeypatch, tmp_path, mode):
    fake_environment(monkeypatch, tmp_path, telegram=False)
    home = Path.home() / ".palbot"
    home.mkdir(exist_ok=True)
    old_db = home / "tasks.sqlite"
    old_db.write_bytes(b"untouched fixture")
    path = tmp_path / "main.jsonl"
    append_items(path, [{"role": "user", "content": "旧历史不是新待办", "message_id": "1"}])
    start = path.read_bytes()
    with open_runtime(mode) as runtime:
        assert runtime.v1_tasks.store is runtime.agent_inbox.store is runtime.jobs.store
        assert isinstance(runtime.jobs, SharedShellJobs)
        assert runtime.v1_tasks.dispatch is runtime.v1_dispatch
        store = runtime.agent_inbox.store
        assert store.db_path == home / "tasks-v1.sqlite"
        with store._database() as db:
            assert {row[0] for row in db.execute(
                "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'",
            )} == {"tasks", "task_runs", "agent_messages", "shell_jobs", "telegram_cursors"}
            assert db.execute("SELECT 1 FROM sqlite_schema WHERE type='view'").fetchone() is None
        runtime.start(TurnView())
        assert not runtime.agent_inbox.pending() and path.read_bytes() == start
    assert store._closed and old_db.read_bytes() == b"untouched fixture"
    with open_runtime(mode) as reopened:
        assert len(reopened.history) == 1
        assert not reopened.agent_inbox.pending()


@pytest.mark.parametrize("channel", ["tui", "telegram"])
@pytest.mark.parametrize("blocked", ["file", "mkdir"])
def test_text_turn_replies_with_unavailable_media(monkeypatch, tmp_path, channel, blocked):
    fake_environment(monkeypatch, tmp_path, telegram=False)
    media_dir = tmp_path / "media-unavailable"
    monkeypatch.setattr(media, "DEFAULT_MEDIA_DIR", media_dir)
    if blocked == "file":
        media_dir.write_bytes(b"keep this fixture")
    else:
        mkdir = Path.mkdir

        def deny_media_mkdir(path, *args, **kwargs):
            if path.is_relative_to(media_dir):
                raise PermissionError("fixture media directory cannot be created")
            return mkdir(path, *args, **kwargs)

        monkeypatch.setattr(Path, "mkdir", deny_media_mkdir)

    path = tmp_path / "main.jsonl"
    append_items(path, [{"role": "assistant", "content": "已有文字历史"}], durable=True)
    requests = []

    def create(**kwargs):
        requests.append(kwargs["input"])
        return turn(reply("纯文字最终答复"))

    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    monkeypatch.setattr(runtime_module, "OpenAI", lambda **_: client)

    async def drive():
        with open_runtime(channel) as runtime:
            store = runtime.agent_inbox.store
            if channel == "telegram":
                bot, adapter = attach_fake_bot(runtime)
                runtime.start(adapter.view)
                await adapter.on_message(incoming(1, "故障下的纯文字"), None)
                await until(lambda: "纯文字最终答复" in bot.texts)
                assert adapter._inbox.offset(adapter._scope) == 2
            else:
                replies, notices = [], []
                view = TurnView(reply=replies.append, notice=notices.append)
                runtime.start(view)
                picture = tmp_path / "picture.png"
                picture.write_bytes(png("red"))
                assert not runtime.submit("附件保存应失败", view, [picture])
                assert notices and not messages(store) and not requests
                runtime.submit("故障下的纯文字", view)
                await until(lambda: replies == ["纯文字最终答复"])
                assert len(notices) == 1
            [incoming_row] = messages(store)
            assert incoming_row["state"] == "handled"

    asyncio.run(drive())
    [request] = requests
    assert request[0]["content"] == "已有文字历史"
    assert request[-1]["content"].endswith("故障下的纯文字")
    _, user, answer = load_history(path, durable=True)
    assert user["content"] == "故障下的纯文字"
    assert answer["content"][0]["text"] == "纯文字最终答复"
    if blocked == "file":
        assert media_dir.read_bytes() == b"keep this fixture"
    else:
        assert not media_dir.exists()


def test_telegram_runtime_opens_existing_v11_ledger(monkeypatch, tmp_path):
    fake_environment(monkeypatch, tmp_path, telegram=False)
    home = Path.home() / ".palbot"
    home.mkdir(exist_ok=True)
    ledger = home / "tasks-v1.sqlite"
    with sqlite3.connect(ledger) as db:
        db.executescript(V1_SCHEMA_V11)
        db.execute("PRAGMA user_version=11")
        db.execute("INSERT INTO telegram_cursors(scope,next_offset) VALUES('fixture',41)")

    with open_runtime("telegram") as runtime:
        store = runtime.agent_inbox.store
        assert store.db_path == ledger
        with store._database() as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == 13
            assert db.execute("SELECT next_offset FROM telegram_cursors").fetchone()[0] == 41


def test_selected_wrong_schema_is_rejected_without_client_or_rewrite(monkeypatch, tmp_path):
    fake_environment(monkeypatch, tmp_path, telegram=False)
    path = tmp_path / "wrong.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE old_tasks (value TEXT)")
        db.execute("PRAGMA user_version=9")
    before = path.read_bytes()
    monkeypatch.setattr(runtime_module, "OpenAI", lambda **_: pytest.fail("未知库不应创建客户端"))
    with pytest.raises(TaskStoreError, match="不支持"):
        with open_runtime("tui", task_db_path=path):
            pytest.fail("旧结构被接受")
    assert path.read_bytes() == before


def test_batch_commits_prefix_and_handles_cursor_expiry(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger="palbot.channels.telegram")
    with inbox_runtime(tmp_path) as (store, runtime):
        async def drive():
            bot, adapter = attach_fake_bot(runtime)
            seen = []
            original = adapter._inbox.receive
            failed = False
            batch = [
                incoming(11, "第一条"), incoming(12, "第二条"), incoming(15, "陌生人", owner=17),
            ]

            async def get_updates(**kwargs):
                seen.append(kwargs["offset"])
                return [item for item in batch
                        if kwargs["offset"] is None or item.update_id >= kwargs["offset"]]

            def inject(scope, update_id, envelope):
                nonlocal failed
                if not failed and update_id == 12:
                    failed = True
                    raise sqlite3.OperationalError("fixture write failure")
                return original(scope, update_id, envelope)

            monkeypatch.setattr(bot, "get_updates", get_updates, raising=False)
            monkeypatch.setattr(adapter._inbox, "receive", inject)
            with pytest.raises(sqlite3.OperationalError):
                await adapter._poll_once(adapter._app)
            assert adapter._inbox.offset(adapter._scope) == 12
            assert [msg.content["text"] for msg in runtime.agent_inbox.pending()] == ["第一条"]
            await adapter._poll_once(adapter._app)
            assert seen == [None, 12] and adapter._inbox.offset(adapter._scope) == 16
            assert len(messages(store)) == 2
            with store._write() as db:
                db.execute("UPDATE telegram_cursors SET last_update_at=?", (time.time() + 30,))
            assert adapter._inbox.offset(adapter._scope) is None
            with store._write() as db:
                db.execute("UPDATE telegram_cursors SET last_update_at=1")
            batch[:] = [incoming(11, "第一条"), incoming(3, "新编号")]
            # update_id 回绕后以远端消息 ID 去重，停在实际受理前缀。
            await adapter._poll_once(adapter._app)
            assert seen[-1] is None
            assert sorted(msg.content["text"] for msg in runtime.agent_inbox.pending()) == [
                "新编号", "第一条", "第二条",
            ]

            receipts = [record.palbot_fields for record in caplog.records
                        if record.msg == "telegram.receipt"]
            first = next(entry for entry in receipts if entry["outcome"] == "accepted")
            duplicate = next(entry for entry in receipts if entry["outcome"] == "duplicate")
            assert first["message_id"] == duplicate["message_id"]
            assert first["state"] == "pending"
            assert any(entry["outcome"] == "ignored" for entry in receipts)

        asyncio.run(drive())


def test_direct_stop_rolls_back_with_cursor_and_old_target_cannot_stop_successor(tmp_path):
    with inbox_runtime(tmp_path) as (store, _):
        tasks = V1TaskCoordinator(store)
        inbox = TelegramInbox(store, tasks)
        task = store.delegate(
            operation_id="first", title="任务", description="范围", message="开工",
            agents_md="遵守停手指令", progress_md="等待开工", task_md="执行用户任务",
        )
        task_id, run_id = task["task_id"], task["run_id"]
        scope = "fixture:owner"
        stop = {"kind": "control", "source_id": "callback:old", "text": "", "media": None,
                "meta": {}, "stop": (None, run_id)}
        with store._write() as db:
            db.execute("CREATE TRIGGER refuse_cursor BEFORE INSERT ON telegram_cursors "
                       "BEGIN SELECT RAISE(ABORT, 'fixture cursor write failed'); END")
        with pytest.raises(sqlite3.IntegrityError, match="fixture cursor write failed"):
            inbox.receive(scope, 101, stop)
        assert inbox.offset(scope) is None and store.get_run(run_id)["status"] == "queued"
        assert all(row["kind"] != "control" for row in messages(store))
        with store._write() as db:
            db.execute("DROP TRIGGER refuse_cursor")
        assert inbox.receive(scope, 101, stop).stop["status"] == "stopped"
        successor = tasks.send_worker_message(task_id, "继续", operation_id="next")["run_id"]
        assert not inbox.receive(scope, 102, stop).accepted
        stale_click = {**stop, "source_id": "callback:new"}
        assert inbox.receive(scope, 103, stale_click).stop["run_id"] == run_id
        assert inbox.offset(scope) == 104 and store.get_run(successor)["status"] == "queued"


@pytest.mark.parametrize("preparation", ["ok", "rejected", "network", "http"])
def test_restart_prepares_media_before_text_and_preserves_native_quote(
    tmp_path, monkeypatch, preparation, caplog,
):
    caplog.set_level(logging.INFO)

    avatar = tmp_path / "image.png"
    avatar.write_bytes(png("red"))
    media = media_update(10, photo=photo("red"), caption="前图")

    def attach_quote():
        data = incoming(20, "后文").to_dict()
        data["message"]["reply_to_message"] = incoming(19, "引用正文").message.to_dict()
        return Update.de_json(data, None)

    with inbox_runtime(tmp_path) as (store, runtime):
        adapter = TelegramEntrance(TelegramConfig(_FAKE_TOKEN, _OWNER), runtime, lambda _: None)
        for update in (media, attach_quote()):
            adapter._inbox.receive(adapter._scope, update.update_id, adapter._envelope(update))
        assert not runtime.agent_inbox.pending()
        assert [row["state"] for row in messages(store)] == ["preparing", "pending"]

    requests = []

    def create(**kwargs):
        requests.append(kwargs["input"])
        return turn(reply("收到图片和文字"))

    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    with inbox_runtime(tmp_path, client) as (store, runtime):
        async def drive():
            bot, adapter = attach_fake_bot(runtime)
            entered, release = asyncio.Event(), asyncio.Event()
            attempts = 0

            async def prepare(_bot, descriptors, *, album):
                nonlocal attempts
                attempts += 1
                assert not album and [item["file_id"] for item in descriptors] == ["red"]
                entered.set()
                await release.wait()
                if preparation == "rejected":
                    raise telegram_module.MediaRejected("测试附件不可用")
                if preparation == "network" and attempts == 1:
                    raise httpx.ReadTimeout("fixture network failure")
                if preparation == "http":
                    request = httpx.Request("GET", "https://fixture.invalid/media")
                    response = httpx.Response(404, request=request)
                    response.raise_for_status()
                return [avatar]

            monkeypatch.setattr(telegram_module, "download_attachments", prepare)
            runtime.start(adapter.view)
            adapter._queue_preparing()
            try:
                await asyncio.wait_for(entered.wait(), timeout=3)
                await adapter.on_message(incoming(21, "/help"), None)
                await until(lambda: any("/cancel" in line for line in bot.texts))
                assert not requests
            finally:
                release.set()
            await until(lambda: any("收到图片和文字" in line for line in bot.texts))
            assert len(requests) == 1
            assert "后文" in str(requests[0]) and "引用正文" in str(requests[0])
            assert all("telegram_reply" not in item for item in requests[0])
            assert attempts == (2 if preparation == "network" else 1)
            if preparation in {"rejected", "http"}:
                assert "input_image" not in str(requests[0])
                assert messages(store)[0]["state"] == "failed"
            else:
                assert "input_image" in str(requests[0])
                assert str(requests[0]).index("前图") < str(requests[0]).index("后文")
                assert messages(store)[0]["state"] == "handled"
            status = ("failed" if preparation in {"rejected", "http"} else "prepared")
            diagnostic = next(record.palbot_fields for record in caplog.records
                              if record.msg == f"telegram.attachment_{status}")
            assert diagnostic["message_ids"] == [messages(store)[0]["message_id"]]
            assert diagnostic["count"] == 1 and diagnostic["elapsed_ms"] >= 0
            assert "fixture.invalid/media" not in str(diagnostic)

        asyncio.run(drive())


@pytest.mark.parametrize(
    "failure", ["timeout", "429", "rate_limited", "permanent", "timeout_then_rejected"],
)
def test_text_retry_keeps_confirmed_prefix_and_reports_actual_result(tmp_path, failure, caplog):
    caplog.set_level(logging.INFO)
    with inbox_runtime(tmp_path) as (store, runtime):
        async def drive():
            bot, adapter = attach_fake_bot(runtime)
            attempts = []
            prefix = "甲" * telegram_module.MESSAGE_LIMIT
            suffix = "乙" * 20

            def fault(data):
                text = data["text"]
                attempts.append(text)
                if text != suffix:
                    return None
                if failure == "permanent" or (
                    failure == "timeout_then_rejected" and attempts.count(suffix) > 1
                ):
                    return BadRequest("fixture")
                if failure in {"timeout", "timeout_then_rejected"}:
                    return TimedOut()
                if failure == "rate_limited":
                    return RetryAfter(100)
                return RetryAfter(0) if attempts.count(suffix) == 1 else None

            bot.failure = fault
            if failure in {"timeout", "timeout_then_rejected"}:
                with pytest.raises(telegram_module.FileDeliveryError, match="未知"):
                    await adapter._send(prefix + suffix, confirm=True)
            elif failure == "rate_limited":
                with pytest.raises(telegram_module.FileDeliveryError) as exc:
                    await adapter._send(prefix + suffix, confirm=True)
                assert exc.value.error_code == "rate_limited"
            else:
                result = await adapter._send(prefix + suffix, confirm=True)
                assert (result is not None) == (failure == "429")
            assert attempts.count(prefix) == 1
            assert attempts.count(suffix) == {
                "permanent": 1, "429": 2, "rate_limited": 1, "timeout": 3,
                "timeout_then_rejected": 2,
            }[failure]
            assert bot.texts.count(prefix) == 1 and not messages(store)

            result = next(record.palbot_fields for record in caplog.records
                          if record.msg == "telegram.delivery_finished")
            assert result["fragments_planned"] == 2
            assert result["fragments_confirmed"] == (2 if failure == "429" else 1)
            assert result["outcome"] == {
                "permanent": "failed", "429": "confirmed", "rate_limited": "rate_limited",
                "timeout": "delivery_unknown", "timeout_then_rejected": "delivery_unknown",
            }[failure]
            for record in caplog.records:
                if record.msg == "telegram.delivery_retry":
                    assert record.palbot_fields["delivery_id"] == result["delivery_id"]
            assert prefix not in caplog.text and suffix not in caplog.text

        asyncio.run(drive())


def test_late_tui_turn_update_after_status_unmount(tmp_path):
    async def drive():
        app = PalBotApp(session_path=tmp_path / "main.jsonl")
        delivered = []
        async with app.run_test():
            app._apply_turn_update(TurnUpdate(delivered.append, ("mounted",)))
            await app.query_one("#status-bar").remove()
            app._apply_turn_update(TurnUpdate(app._on_turn_completed, ()))
        assert delivered == ["mounted"]

    asyncio.run(drive())


def install_worker_fixture(monkeypatch, path, scenario, client=None):
    import json
    import os

    fake_environment(monkeypatch, path, telegram=False)
    monkeypatch.setattr(runtime_module, "OpenAI", lambda **_: client)
    (path / "scenario.json").write_text(json.dumps({"mode": scenario}))
    (path / "common.txt").write_text("普通仓外资料")
    connect = Runtime.connect_workers

    def connect_fixture(runtime, **kwargs):
        entrypoint = ("-c", "from tests.test_v1_worker import fixture_entrypoint; "
                      f"fixture_entrypoint({str(path)!r})")
        return connect(runtime, **kwargs, entrypoint=entrypoint,
                       import_path=os.environ["PYTHONPATH"])

    monkeypatch.setattr(Runtime, "connect_workers", connect_fixture)


def test_headless_stop_reaps_worker_and_shell_before_blocked_channel_close(tmp_path, monkeypatch):
    install_worker_fixture(monkeypatch, tmp_path, "waiting")
    opened = threading.Event()
    closing = threading.Event()
    release = threading.Event()
    holder = {}

    @contextmanager
    def entry(mode, **_kwargs):
        with open_runtime(mode, task_db_path=tmp_path / "v1.sqlite",
                          task_root=tmp_path / "tasks") as runtime:
            holder["runtime"] = runtime
            yield runtime

    @contextmanager
    def channel(runtime):
        def start(**_kwargs):
            holder["task"] = delegate(runtime.v1_tasks, tmp_path)
            opened.set()

        try:
            yield SimpleNamespace(view=TurnView(), start=start), None
        finally:
            closing.set()
            assert release.wait(12)

    monkeypatch.setattr(runtime_module, "open_runtime", entry)
    monkeypatch.setattr(telegram_module, "open_telegram", channel)
    # 用真实退出入口的信号处理器触发，传递信号仅限测试进程自己。
    signals = {}
    monkeypatch.setattr(__main__.signal, "signal", lambda sn, fn: signals.setdefault(sn, fn))
    errors = []

    def invoke():
        try:
            __main__._run_telegram()
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=invoke)
    thread.start()
    try:
        assert opened.wait(4)
        runtime = holder["runtime"]
        store = runtime.agent_inbox.store
        run_id = holder["task"]["run_id"]

        def active_job():
            with store._database() as db:
                return db.execute(
                    "SELECT * FROM shell_jobs WHERE run_id=? AND background=1", (run_id,),
                ).fetchone()

        job = wait_for(active_job)
        worker = store.get_run(run_id)["worker_pid"]
        signals[__main__.signal.SIGTERM](__main__.signal.SIGTERM, None)
        assert closing.wait(4)
        wait_for(lambda: not group_alive(worker) and not group_alive(job["pgid"]))
        assert not store._closed
    finally:
        release.set()
        thread.join(timeout=14)
    assert not errors and not thread.is_alive()
    assert holder["runtime"].agent_inbox.store._closed
