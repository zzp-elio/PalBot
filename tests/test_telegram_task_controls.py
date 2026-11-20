"""媒体、模型和 owner 直接任务控制的交错。"""

import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from palbot.runtime import Runtime
from palbot.telegram import MediaRejected
from tests.test_runtime import reply, turn, until
from tests.test_telegram import _OWNER, attach_fake_bot
from tests.test_telegram_durable_inbox import incoming
from tests.test_worker_e2e import components

__all__ = ["components"]


@pytest.mark.parametrize("blocked", ["download", "transcription"])
def test_direct_controls_bypass_blocked_media_and_model(components, tmp_path, monkeypatch, blocked):
    tasks, supervisor, dispatch = components
    model_waits, release_model = threading.Event(), threading.Event()
    requests = []

    def create(**request):
        requests.append(request)
        model_waits.set()
        assert release_model.wait(8)
        return turn(reply("收到"))

    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    runtime = Runtime(client, "fake", tmp_path / "main.jsonl", [],
                      tasks=tasks, workers=supervisor, task_dispatch=dispatch)
    record = tasks.delegate_task(
        call_id="task", session_path=runtime.session_path, workspace=tmp_path,
        title="临时工", goal="写作",
    )

    async def exercise():
        media_waits, release_media = asyncio.Event(), asyncio.Event()
        release_transcription = threading.Event()
        loop = asyncio.get_running_loop()
        audio = tmp_path / "fixture.oga"
        audio.write_bytes(b"fake audio checked by fixture")

        def transcribe(*_args):
            loop.call_soon_threadsafe(media_waits.set)
            assert release_transcription.wait(8)
            return None, "timeout"

        async def prepare(*_args):
            if blocked == "transcription":
                return [audio]
            media_waits.set()
            await release_media.wait()
            raise MediaRejected("模拟附件永久失败")

        if blocked == "transcription":
            runtime.transcriber = SimpleNamespace(
                unavailable_reason=lambda: None, transcribe=transcribe,
            )
        monkeypatch.setattr("palbot.telegram.receive_attachments", prepare)
        bot, adapter = attach_fake_bot(runtime)
        adapter._scope = "fixture"
        data = incoming(2, "placeholder").to_dict()
        data["message"].pop("text")
        data["message"]["voice"] = {
            "file_id": "fixture-voice", "file_unique_id": "stable", "duration": 1,
            "mime_type": "audio/ogg",
        }
        from telegram import Update

        media = Update.de_json(data, None)
        def button(update_id, owner=_OWNER):
            query = SimpleNamespace(
                id=str(update_id), data=f"task-stop:{record['run_id']}",
                message=SimpleNamespace(message_id=90), answer=AsyncMock(),
            )
            return SimpleNamespace(
                update_id=update_id, callback_query=query, message=None,
                effective_chat=SimpleNamespace(type="private", id=owner),
                effective_user=SimpleNamespace(id=owner),
            )

        if blocked == "transcription":
            stop = button(5)
        else:
            stop = incoming(5, f"/task_stop {record['task_id']} {record['run_id']}")
        update_source = [incoming(1, "让秘书忙起来"), media, incoming(3, "这不是附件标题"),
                         incoming(4, f"/task {record['task_id']}"), stop, stop]
        offsets = []

        async def get_updates(*, offset, **_options):
            offsets.append(offset)
            return [update for update in update_source if offset is None
                    or update.update_id >= offset]

        async def process(update):
            if update.callback_query:
                await adapter.on_callback(update, None)
            else:
                await adapter.on_message(update, None)

        bot.get_updates = get_updates
        adapter._app.process_update = process
        runtime.start(adapter.view)
        try:
            await until((tmp_path / "worker-entered").exists, timeout=7)
            await adapter._poll_once(adapter._app)
            await asyncio.wait_for(media_waits.wait(), timeout=2)
            await until(model_waits.is_set)
            await adapter._poll_once(adapter._app)
            assert offsets == [None, 6]
            await until(supervisor.finished.is_set, timeout=5)
            assert tasks.get_task(record["task_id"])["outcome"] == "interrupted"
            assert adapter._receiver is not None and not adapter._receiver.done()
            assert not release_media.is_set() and not release_model.is_set()
            if blocked == "transcription":
                stop.callback_query.answer.assert_awaited_once_with("已请求强停。")
                fresh = tasks.control_task(record["task_id"], "continue", intent_id="fresh")
                assert fresh["run_id"] != record["run_id"]
                await until(lambda: tasks.get_task(record["task_id"])["execution"] == "running")
                alien, stale = button(6, 123), button(7)
                update_source.extend((alien, stale))
                await adapter._poll_once(adapter._app)
                alien.callback_query.answer.assert_not_awaited()
                stale.callback_query.answer.assert_awaited_once_with("该班已结束或不是当前班。")
                assert not supervisor._stop.is_set()
            else:
                await until(lambda: any("已请求强停" in text for text in bot.texts))
            release_media.set()
            release_transcription.set()
            release_model.set()
            await until(lambda: any("这不是附件标题" in str(req["input"]) for req in requests))
            leftovers = adapter._inbox.unhandled("fixture")
            assert any(row["message_id"] == f"tg:{_OWNER}:102" and row["state"] == "failed"
                       for row in leftovers)
        finally:
            release_media.set()
            release_transcription.set()
            release_model.set()
            receiver = adapter._cancel_incoming()
            if receiver:
                await asyncio.gather(receiver, return_exceptions=True)
            adapter.close()
            runtime.close()

    asyncio.run(exercise())
