"""检查普通正文、工具发送和假网络不确定边界。"""

import asyncio
from threading import Event
from types import SimpleNamespace

import pytest
from telegram.error import TimedOut

from palbot.task_outbox import OutboxPart, SendResult
from palbot.tools import FileDeliveryError, UserFile
from tests.test_runtime import reply, turn
from tests.test_telegram import _FAKE_TOKEN, _OWNER, attach_fake_bot
from tests.test_telegram_durable_inbox import inbox_runtime, incoming

__all__ = ["inbox_runtime"]


def test_multisegment_unknown_preserves_successful_prefix(inbox_runtime):
    runtime = inbox_runtime
    outbox = runtime.tasks.outbox

    async def exercise():
        bot, adapter = attach_fake_bot(runtime)
        attempted = []
        send = bot.send_message

        async def transport(**kwargs):
            attempted.append(kwargs["text"])
            if len(attempted) == 2:
                raise TimedOut("fake")
            return await send(**kwargs)

        bot.send_message = transport
        with pytest.raises(FileDeliveryError) as exc:
            await adapter._send_user_message("x" * 9000, None)
        assert exc.value.error_code == "delivery_unknown"
        rows = outbox.unresolved()
        assert {row["status"] for row in rows} == {"pending", "unknown"}
        identity = rows[0]["outbox_id"]
        parts = outbox.parts(identity)
        assert [part["status"] for part in parts] == ["sent", "unknown", "pending"]
        assert parts[0]["receipt"] == "tg:54321:1"
        outbox.recover_sending()
        await adapter._deliver_task_outbox_once()
        assert len(attempted) == 2 and len(bot.sent) == 1
        with outbox.store._database() as db:
            assert db.execute(
                "SELECT payload FROM task_outbox_parts WHERE outbox_id=? AND part=0", (identity,),
            ).fetchone()[0] is None

    asyncio.run(exercise())


def test_file_sent_before_receipt_failure_recovers_unknown(inbox_runtime, tmp_path, monkeypatch):
    runtime = inbox_runtime
    outbox = runtime.tasks.outbox
    file = tmp_path / "report.txt"
    file.write_text("固定字节")
    complete = outbox.complete_outbox

    async def exercise():
        bot, adapter = attach_fake_bot(runtime)
        received = []

        async def send_document(*, document, **_options):
            received.append(document.input_file_content.read().decode())
            return SimpleNamespace(message_id=113)

        bot.send_document = send_document

        def fail(*_args):
            raise OSError("fixture before receipt commit")

        monkeypatch.setattr(outbox, "complete_outbox", fail)
        with pytest.raises(FileDeliveryError, match="待核对"):
            await adapter._send_user_file(UserFile(file, "", True), None)
        assert outbox.unresolved()[0]["status"] == "sending"
        monkeypatch.setattr(outbox, "complete_outbox", complete)
        outbox.recover_sending()
        await adapter._deliver_task_outbox_once()
        assert outbox.unresolved()[0]["status"] == "unknown"
        assert received == ["固定字节"]
        file.write_text("新一版")
        assert await adapter._send_user_file(UserFile(file, "", True), None)
        assert received == ["固定字节", "新一版"]

    asyncio.run(exercise())


def test_final_text_intent_and_definite_failed_part_retries(inbox_runtime):
    runtime = inbox_runtime
    outbox = runtime.tasks.outbox

    async def exercise():
        bot, adapter = attach_fake_bot(runtime)
        adapter._loop = None
        adapter.view.enqueue_reply("turn-fixture", "最终答复")
        adapter.view.enqueue_reply("turn-fixture", "最终答复")
        assert bot.texts == []
        claimed = outbox.claim_outbox("tg:turn:turn-fixture", now=0)
        outbox.complete_outbox(
            "tg:turn:turn-fixture", 0, claimed["claim_id"],
            SendResult("definite_failure", "明确未发", 1),
        )
        outbox.enqueue("live-notice", (OutboxPart("text", {"text": "任务通知"}),))
        await adapter._deliver_task_outbox_once()
        await adapter._deliver_task_outbox_once()
        assert bot.texts == ["最终答复", "任务通知"]
        assert outbox.parts("tg:turn:turn-fixture")[0]["receipt"] == "tg:54321:1"

    asyncio.run(exercise())


@pytest.mark.parametrize("fail_outbox", [False, True])
def test_turn_receipt_waits_for_final_text_intent(inbox_runtime, monkeypatch, fail_outbox):
    from palbot.telegram import TelegramConfig, TelegramEntrance

    runtime = inbox_runtime
    runtime.client = SimpleNamespace(
        responses=SimpleNamespace(create=lambda **_req: turn(reply("最终答复"))),
    )
    adapter = TelegramEntrance(TelegramConfig(_FAKE_TOKEN, _OWNER), runtime, lambda _: None)
    finished = Event()
    adapter.view.finished = finished.set
    update = incoming(24, "请回答")
    assert adapter._inbox.receive("fixture", 24, adapter._envelope(update))
    enqueue = runtime.tasks.outbox.enqueue

    def inspect(identity, parts, **kwargs):
        if identity.startswith("tg:turn:"):
            with runtime.tasks.store._database() as db:
                (request,) = db.execute("SELECT status,handled_at FROM request_attempts").fetchall()
                assert tuple(request) == ("finished", None)
            if fail_outbox:
                raise OSError("fixture final outbox failure")
        return enqueue(identity, parts, **kwargs)

    monkeypatch.setattr(runtime.tasks.outbox, "enqueue", inspect)
    runtime.start(adapter.view)
    asyncio.run(adapter.on_message(update, None))
    assert finished.wait(5)
    with runtime.tasks.store._database() as db:
        (request,) = db.execute("SELECT status,handled_at FROM request_attempts").fetchall()
        assert request["status"] == "finished"
        assert (request["handled_at"] is None) == fail_outbox
        assert bool(db.execute(
            "SELECT 1 FROM task_outbox WHERE outbox_id LIKE 'tg:turn:%'",
        ).fetchone()) != fail_outbox
