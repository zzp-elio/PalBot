"""通过真实 PTB 请求层和假 Telegram 验证入站确认边界。"""

import asyncio
import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
from telegram import Update
from telegram.ext import Application, MessageHandler, filters
from telegram.request import HTTPXRequest

from palbot import task_messages
from palbot.media import MediaStore
from palbot.runtime import Runtime
from palbot.session import load_history
from palbot.task_store import TaskStore
from palbot.tasks import TaskCoordinator
from palbot.telegram import TelegramConfig, TelegramEntrance
from palbot.telegram_media import MediaRejected, _Attachment, _download
from tests.test_telegram import _FAKE_TOKEN, _OWNER, owner_update


def incoming(uid, text, *, owner=_OWNER):
    data = owner_update(text, chat_id=owner, user_id=owner).to_dict()
    data["update_id"] = uid
    data["message"]["message_id"] = uid + 100
    return Update.de_json(data, None)


@pytest.fixture
def inbox_runtime(tmp_path):
    with closing(TaskStore(tmp_path / "db" / "tasks.sqlite", tmp_path / "tasks")) as store:
        coordinator = TaskCoordinator(store)
        runtime = Runtime(None, "fake", tmp_path / "main.jsonl", [], tasks=coordinator)
        try:
            yield runtime
        finally:
            runtime.close()


@pytest.mark.parametrize("failure", ["before_commit", "after_commit"])
def test_offset_follows_durable_owner_envelope(inbox_runtime, monkeypatch, failure):
    runtime = inbox_runtime
    owner = incoming(24, "已收但不要自动重放")
    stranger = incoming(25, "过滤此正文", owner=123)
    updates = [owner.to_dict()]
    offsets = []
    adapter = TelegramEntrance(TelegramConfig(_FAKE_TOKEN, _OWNER), runtime, lambda _: None)
    adapter._scope = f"12345:{_OWNER}"
    accept = adapter._inbox.receive

    async def request(_self, url, method, request_data=None, **_kwargs):
        if url.endswith("/getMe"):
            result = {"id": 12345, "is_bot": True, "first_name": "Fake", "username": "fake_bot"}
        else:
            assert url.endswith("/getUpdates")
            offset = request_data.parameters.get("offset")
            offsets.append(offset)
            if offset is not None and offset > 24:
                with runtime.tasks.store._database() as db:
                    assert db.execute(
                        "SELECT state FROM telegram_envelopes WHERE update_id=24",
                    ).fetchone()
            result = [item for item in updates if offset is None or item["update_id"] >= offset]
        return 200, json.dumps({"ok": True, "result": result}).encode()

    def fail(scope, uid, envelope):
        if failure == "after_commit":
            accept(scope, uid, envelope)
        raise sqlite3.OperationalError("fixture interruption")

    monkeypatch.setattr(HTTPXRequest, "do_request", request)

    async def exercise():
        app = Application.builder().token(_FAKE_TOKEN).build()
        app.add_handler(MessageHandler(filters.ALL, adapter.on_message))
        async with app:
            monkeypatch.setattr(adapter._inbox, "receive", fail)
            with pytest.raises(sqlite3.OperationalError):
                await adapter._poll_once(app)
            assert runtime._input.empty()
            monkeypatch.setattr(adapter._inbox, "receive", accept)
            await adapter._poll_once(app)
            if failure == "before_commit":
                queued, _ = runtime._input.get_nowait()
                assert queued.source_message_ids == [f"tg:{_OWNER}:124"]
            else:
                assert runtime._input.empty()
            updates.append(stranger.to_dict())
            await adapter._poll_once(app)
            await adapter._poll_once(app)
            assert runtime._input.empty()

    asyncio.run(exercise())
    expected = None if failure == "before_commit" else 25
    assert offsets == [None, expected, 25, 26]
    with runtime.tasks.store._database() as db:
        (row,) = db.execute("SELECT * FROM telegram_envelopes").fetchall()
        assert row["update_id"] == 24 and "过滤此正文" not in row["envelope"]
        assert db.execute("SELECT count(*) FROM telegram_inputs").fetchone()[0] == 1


@pytest.mark.parametrize("after_jsonl", [False, True])
def test_jsonl_handoff_recovery_keeps_one_original_id(inbox_runtime, monkeypatch, after_jsonl):
    runtime = inbox_runtime
    adapter = TelegramEntrance(TelegramConfig(_FAKE_TOKEN, _OWNER), runtime, lambda _: None)
    update = incoming(24, "只交接一次")
    assert adapter._inbox.receive("fixture", 24, adapter._envelope(update))
    asyncio.run(adapter.on_message(update, None))
    queued, view = runtime._input.get_nowait()
    append = task_messages.append_durable_item

    def fail(path, item):
        if after_jsonl:
            append(path, item)
        raise OSError("fixture fsync interruption")

    monkeypatch.setattr(task_messages, "append_durable_item", fail)
    from palbot.task_messages import TurnReceipts

    runtime._turn_receipts = TurnReceipts(runtime.tasks.messages, telegram=True)
    with pytest.raises(OSError):
        runtime._accept([(queued, view)], view)
    monkeypatch.setattr(task_messages, "append_durable_item", append)
    runtime.tasks.messages.recover_history_handoffs()
    runtime.tasks.messages.recover_history_handoffs()
    (saved,) = load_history(runtime.session_path)
    assert saved["source_message_ids"] == [f"tg:{_OWNER}:124"]
    assert runtime.tasks.messages.unhandled_telegram_ids() == {f"tg:{_OWNER}:124"}
    assert not adapter._inbox.receive("fixture", 24, adapter._envelope(update))
    assert runtime._input.empty()


def test_download_rejects_path_escape_without_transport(tmp_path):
    class Bot:
        base_file_url = "https://fixture.invalid/file"

        async def get_file(self, _file_id):
            return SimpleNamespace(file_size=None, file_path=f"{self.base_file_url}/x/%2e%2e/y")

    with pytest.raises(MediaRejected):
        asyncio.run(_download(Bot(), object(), _Attachment("id", None, "x.jpg", "image"),
                              tmp_path / "target"))
    assert not (tmp_path / "target").exists()


def test_media_atomic_publish_rejects_symlink_and_disk_full(tmp_path, monkeypatch):
    media = tmp_path / "media"
    media.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (media / "blobs").symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError, match="重定向"):
        MediaStore(media, durable=True)
    assert list(outside.iterdir()) == []
    (media / "blobs").unlink()
    store = MediaStore(media, durable=True)

    def full(_fd):
        raise OSError("fixture disk full")

    monkeypatch.setattr("palbot.media.os.fsync", full)
    with pytest.raises(OSError, match="disk full"):
        store.save_file(b"fixture", filename="fixture.png", durable=True)
    assert not list(store.blobs_dir.iterdir()) and not list(store.meta_dir.iterdir())
