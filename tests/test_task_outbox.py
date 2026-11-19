import sqlite3
from contextlib import closing

import pytest

from palbot.task_outbox import OutboxPart, SendResult
from palbot.task_store import TaskStore, TaskStoreError
from palbot.tasks import TaskCoordinator
from tests.test_task_store import register

_OUTBOUND = (
    OutboxPart("text", {"text": "第一段"}), OutboxPart("file", {"artifact_id": "fixed"}),
)


def test_outbox_receive_ack_is_atomic_with_enqueue(tmp_path):
    with closing(TaskStore(tmp_path / "store.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        task = register(store)
        tasks.messages.enqueue_task_message(
            task["task_id"], "notice", target="secretary", kind="note", source="worker", text="hi",
        )
        with store._write() as db:
            db.execute(
                "CREATE TRIGGER broken_intent BEFORE INSERT ON task_outbox_parts "
                "BEGIN SELECT RAISE(ABORT, 'fixture'); END",
            )
        with pytest.raises(sqlite3.IntegrityError, match="fixture"):
            tasks.outbox.enqueue("notice-out", _OUTBOUND, source_message_id="notice")
        assert tasks.outbox.parts("notice-out") == []
        assert tasks.messages.pending("secretary")[0]["accepted_at"] is None
        with store._write() as db:
            db.execute("DROP TRIGGER broken_intent")
        assert tasks.outbox.enqueue("notice-out", _OUTBOUND, source_message_id="notice") == (
            "notice-out"
        )
        assert tasks.outbox.enqueue("attempt-replay", _OUTBOUND, source_message_id="notice") == (
            "notice-out"
        )
        assert tasks.messages.pending("secretary") == []
        assert tasks.messages.receipt("notice")["accepted_at"]


def test_partial_delivery_unknown_after_effect_is_not_resent(tmp_path):
    path = tmp_path / "store.sqlite"
    root = tmp_path / "tasks"
    remote = []
    with closing(TaskStore(path, root)) as store:
        outbox = TaskCoordinator(store).outbox
        outbox.enqueue("out", _OUTBOUND)

        def send(part):
            assert outbox.parts("out")[0]["status"] == "sending"
            remote.append(part)
            return SendResult("sent", "remote-1")

        assert outbox.send_next("out", now=0, transport=send).status == "sent"
        file = outbox.claim_outbox("out", now=1)
        remote.append(OutboxPart(file["kind"], file["payload"]))

    with closing(TaskStore(path, root)) as store:
        outbox = TaskCoordinator(store).outbox
        outbox.recover_sending()
        assert [p["status"] for p in outbox.parts("out")] == ["sent", "unknown"]
        assert outbox.send_next("out", now=100, transport=remote.append) is None
        assert tuple(remote) == _OUTBOUND
        assert outbox.clear_sent_payloads("out") == 1
        assert outbox.clear_sent_payloads("out") == 0
        assert outbox.parts("out")[0]["receipt"] == "remote-1"
        assert outbox.enqueue("out", _OUTBOUND) == "out"
        with pytest.raises(TaskStoreError, match="不同结算"):
            outbox.complete_outbox("out", 1, file["claim_id"], SendResult("sent", "late"))


def test_only_definite_failure_can_retry_after_backoff(tmp_path):
    with closing(TaskStore(tmp_path / "store.sqlite", tmp_path / "tasks")) as store:
        outbox = TaskCoordinator(store).outbox
        outbox.enqueue("out", _OUTBOUND)
        first = outbox.claim_outbox("out", now=0)
        outbox.complete_outbox(
            "out", 0, first["claim_id"], SendResult("definite_failure", "rate limited", 10),
        )
        assert outbox.claim_outbox("out", now=9) is None
        later = outbox.claim_outbox("out", now=10)
        assert later["part"] == 0 and later["claim_id"] != first["claim_id"]
        with pytest.raises(TaskStoreError, match="已失效"):
            outbox.complete_outbox("out", 0, first["claim_id"], SendResult("sent", "stale"))
        outbox.complete_outbox("out", 0, later["claim_id"], SendResult("sent", "remote"))

        def timeout(_part):
            raise TimeoutError

        assert outbox.send_next("out", now=11, transport=timeout).status == "unknown"
        assert outbox.claim_outbox("out", now=30) is None


def test_claim_without_completed_send_recovers_to_unknown_but_pending_does_not(tmp_path):
    path = tmp_path / "store.sqlite"
    root = tmp_path / "tasks"
    with closing(TaskStore(path, root)) as store:
        outbox = TaskCoordinator(store).outbox
        outbox.enqueue("untouched", _OUTBOUND)
        outbox.enqueue("claimed", _OUTBOUND)
        outbox.claim_outbox("claimed", now=0)
    with closing(TaskStore(path, root)) as store:
        outbox = TaskCoordinator(store).outbox
        outbox.recover_sending()
        assert [p["status"] for p in outbox.parts("claimed")] == ["unknown", "pending"]
        assert outbox.claim_outbox("untouched", now=1)["part"] == 0
