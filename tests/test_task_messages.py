import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest

from palbot import session
from palbot.input import QueuedInput, merge_queued_inputs
from palbot.task_store import _SCHEMA, TaskStore, TaskStoreError
from palbot.tasks import TaskCoordinator
from palbot.wire import to_wire
from tests.test_task_store import register


@pytest.fixture
def ledger(tmp_path):
    with closing(TaskStore(tmp_path / "state" / "tasks.sqlite", tmp_path / "tasks")) as store:
        yield store


def enqueue(messages, task, message_id="first", **kwargs):
    return messages.enqueue_task_message(
        task["task_id"], message_id,
        **({"target": "secretary", "source": "user", "kind": "requirement", "text": "第一句"}
           | kwargs),
    )


def test_v1_upgrade_preserves_original_binding_and_receipt(tmp_path):
    path = tmp_path / "old.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(_SCHEMA + "PRAGMA user_version=1;")
        db.execute(
            "INSERT INTO tasks (task_id,sub_id,title,status,task_dir)"
            " VALUES ('original','worker','旧任务','paused',?)", (str(tmp_path / "task"),),
        )
        db.execute("INSERT INTO task_requirements VALUES ('original',1,'旧目标')")
        db.execute(
            "INSERT INTO runs (run_id,task_id,generation,source,status)"
            " VALUES ('one','original','boot-1','delegate','queued')",
        )
        db.execute("INSERT INTO task_intents VALUES ('old','call','digest','one')")
    with closing(TaskStore(path, tmp_path / "tasks")) as upgraded:
        result = upgraded.get_task("original")
        assert (result["sub_id"], result["run_id"], result["goal"], result["status"]) == (
            "worker", "one", "旧目标", "paused",
        )
        assert TaskCoordinator(upgraded).messages.pending("secretary") == []
        with upgraded._database() as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == 5
            assert db.execute("SELECT run_id FROM task_intents WHERE intent_id='call'").fetchone()[
                0
            ] == "one"


def test_handoff_keeps_image_order_and_metadata_local(ledger, tmp_path):
    tasks = TaskCoordinator(ledger)
    task = register(ledger)
    left = tmp_path / "one.png"
    right = tmp_path / "two.png"
    first = enqueue(tasks.messages, task, attachment_refs=(str(left),))
    second = enqueue(tasks.messages, task, "second", text="第二句", attachment_refs=(str(right),))
    assert first["sequence"] == 1 and second["requirement_revision"] == 3
    assert enqueue(tasks.messages, task, attachment_refs=(str(left),)) == first
    merged = merge_queued_inputs([
        QueuedInput(first["text"], [left], [first["message_id"]]),
        QueuedInput(second["text"], [right], [second["message_id"]]),
    ])
    assert merged.attachments == [left, right]
    assert merged.source_message_ids == ["first", "second"]
    content = {
        "role": "user",
        "content": [
            {"type": "input_text", "text": merged.text},
            *({"type": "input_image", "image_url": f"https://fake.invalid/{p.name}"}
              for p in merged.attachments),
        ],
    }
    history = tmp_path / "secretary.jsonl"
    sources = tuple(merged.source_message_ids)
    tasks.messages.write_history(history, "merged", sources, content)
    tasks.messages.write_history(history, "merged", sources, content)
    assert tasks.messages.pending("secretary") == []
    (record,) = session.load_history(history)
    assert record["source_message_ids"] == list(sources)
    assert "message_id" not in to_wire(record)
    assert "source_message_ids" not in to_wire(record)
    assert [x["image_url"] for x in record["content"][1:]] == [
        "https://fake.invalid/one.png", "https://fake.invalid/two.png",
    ]
    with pytest.raises(TaskStoreError, match="不同的会话"):
        tasks.messages.write_history(history, "merged", ("second", "first"), content)


def test_jsonl_sync_and_sqlite_ack_failures_are_retryable(ledger, tmp_path, monkeypatch):
    messages = TaskCoordinator(ledger).messages
    task = register(ledger)
    enqueue(messages, task)
    history = tmp_path / "session.jsonl"
    item = {"role": "user", "content": "会议材料"}

    def broken_sync(_fd):
        raise OSError("fixture fsync failed")

    with monkeypatch.context() as patch:
        patch.setattr(session.os, "fsync", broken_sync)
        with pytest.raises(OSError, match="fsync"):
            messages.write_history(history, "input-1", ("first",), item)
    assert messages.receipt("first")["accepted_at"] is None
    with ledger._write() as db:
        db.execute(
            "CREATE TRIGGER fixture_fail_ack BEFORE DELETE ON task_inbox "
            "BEGIN SELECT RAISE(ABORT, 'fixture ack'); END",
        )
    with pytest.raises(sqlite3.IntegrityError, match="fixture ack"):
        messages.write_history(history, "input-1", ("first",), item)
    assert [m["message_id"] for m in messages.pending("secretary")] == ["first"]
    assert messages.receipt("first")["accepted_at"] is None
    assert len(history.read_bytes().splitlines()) == 1
    with ledger._write() as db:
        db.execute("DROP TRIGGER fixture_fail_ack")
    ledger.close()
    with closing(TaskStore(ledger.db_path, ledger.task_root)) as reopened:
        replay = TaskCoordinator(reopened).messages
        replay.recover_history_handoffs()
        replay.recover_history_handoffs()
        assert len(history.read_bytes().splitlines()) == 1
        assert replay.receipt("first")["accepted_at"] is not None
        assert replay.pending("secretary") == []


@pytest.mark.parametrize("crash", ["history", "request", "effect"])
def test_interruption_never_claims_input_handled_or_replays_effect(ledger, tmp_path, crash):
    task = register(ledger)
    messages = TaskCoordinator(ledger).messages
    enqueue(messages, task)
    effects = []
    messages.write_history(
        tmp_path / "session.jsonl", "input-1", ("first",), {"role": "user", "content": "hi"},
    )
    if crash != "history":
        assert messages.start_request("try-1", ("first",))
    if crash == "effect":
        messages.finish_request("try-1")
        assert messages.begin_effect("try-1", "call", "params")
        effects.append("fake side effect")
    ledger.close()
    with closing(TaskStore(ledger.db_path, ledger.task_root)) as reopened:
        messages = TaskCoordinator(reopened).messages
        messages.recover_interrupted()
        receipt = messages.receipt("first")
        assert receipt["accepted_at"] and not receipt["handled"]
        if crash == "history":
            assert receipt["attempts"] == []
        else:
            assert not messages.start_request("try-1", ("first",))
            with pytest.raises(TaskStoreError, match="未结算"):
                messages.start_request("try-2", ("first",))
        if crash == "request":
            assert receipt["attempts"][0]["status"] == "unknown"
        if crash == "effect":
            assert receipt["attempts"][0]["effects"][0]["status"] == "unknown"
            assert messages.begin_effect("try-1", "call", "params") is None
            with pytest.raises(TaskStoreError, match="工具结果"):
                messages.mark_handled("try-1", "some-result")
        assert effects == (["fake side effect"] if crash == "effect" else [])
        assert reopened.get_task(task["task_id"])["execution"] == "queued"


def test_handled_requires_settled_effect_and_outbound_intent(ledger, tmp_path):
    from palbot.task_outbox import OutboxPart

    tasks = TaskCoordinator(ledger)
    task = register(ledger)
    enqueue(tasks.messages, task)
    msg = tasks.messages
    msg.write_history(tmp_path / "history", "h", ("first",), {"role": "user", "content": "hi"})
    assert msg.start_request("req", ("first",))
    msg.finish_request("req")
    effect_id = msg.begin_effect("req", "call", "args")
    msg.finish_effect(effect_id, "tool-output")
    with pytest.raises(TaskStoreError, match="出站意图"):
        msg.mark_handled("req", "final", outbox_ids=("notice",))
    tasks.outbox.enqueue("notice", (OutboxPart("text", {"text": "done"}),))
    msg.mark_handled("req", "final", outbox_ids=("notice",))
    assert msg.receipt("first")["handled"]


def test_jsonl_repairs_partial_tail_but_preserves_bad_middle_line(tmp_path):
    path = tmp_path / "history"
    path.write_bytes(b'{"role":"user","content":"old"}\n{"type":')
    item = {"role": "user", "content": "new", "message_id": "one"}
    session.append_durable_item(path, item)
    assert [entry["content"] for entry in session.load_history(path)] == ["old", "new"]
    path.write_bytes(b'bad\n' + path.read_bytes())
    broken = path.read_bytes()
    with pytest.raises(ValueError, match="损坏"):
        session.append_durable_item(path, item)
    assert path.read_bytes() == broken

    path.write_bytes(b'{"role":"user","content":"complete without newline"}')
    session.append_durable_item(path, item)
    assert [entry["content"] for entry in session.load_history(path)] == [
        "complete without newline", "new",
    ]


def test_report_and_requirement_remain_ordered_and_saved_concurrently(ledger):
    tasks = TaskCoordinator(ledger)
    task = register(ledger)
    task_id, run_id = task["task_id"], task["run_id"]
    with ledger._write() as db:
        db.execute("UPDATE runs SET status='running' WHERE run_id=?", (run_id,))
    tasks.artifacts.commit_run_report(
        task_id, run_id, "report", kind="delivery", text="交付摘要", revision=1,
    )
    ready = Barrier(2, timeout=3)

    def settle():
        ready.wait()
        return tasks.artifacts.reconcile_pending_report(task_id, "report",
                                                        confirm_exit=lambda *_: True)

    def add():
        ready.wait()
        return enqueue(tasks.messages, task, target="worker", text="补上第二张图")

    with ThreadPoolExecutor(max_workers=2) as pool:
        report = pool.submit(settle)
        append = pool.submit(add)
        assert report.result(timeout=5)["settled"]
        assert append.result(timeout=5)["requirement_revision"] == 2
    (delivery,) = tasks.artifacts.deliveries(task_id)
    assert delivery["requirement_revision"] == 1
    (event,) = tasks.messages.pending("secretary")
    (addition,) = tasks.messages.pending("worker", task_id=task_id)
    assert {event["sequence"], addition["sequence"]} == {1, 2}
    assert tasks.get_task(task_id)["execution"] == "ended"


def test_message_db_failure_does_not_advance_requirement_revision(ledger):
    task = register(ledger)
    messages = TaskCoordinator(ledger).messages
    with ledger._write() as db:
        db.execute(
            "CREATE TRIGGER fixture_fail_enqueue BEFORE INSERT ON task_inbox "
            "BEGIN SELECT RAISE(ABORT, 'fixture enqueue'); END",
        )
    with pytest.raises(sqlite3.IntegrityError, match="fixture enqueue"):
        enqueue(messages, task)
    assert messages.pending("secretary") == []
    with ledger._write() as db:
        db.execute("DROP TRIGGER fixture_fail_enqueue")
    assert enqueue(messages, task)["requirement_revision"] == 2


def test_recover_history_from_saved_payload_before_any_file_write(ledger, tmp_path, monkeypatch):
    messages = TaskCoordinator(ledger).messages
    task = register(ledger)
    enqueue(messages, task)
    path = tmp_path / "history"

    def crash_before_append(*_args):
        raise OSError("fixture before JSONL write")

    with monkeypatch.context() as patch:
        patch.setattr("palbot.task_messages.append_durable_item", crash_before_append)
        with pytest.raises(OSError, match="before JSONL"):
            messages.write_history(path, "source", ("first",), {"role": "user", "content": "hi"})
    assert not path.exists()
    assert messages.pending("secretary")
    ledger.close()
    with closing(TaskStore(ledger.db_path, ledger.task_root)) as reopened:
        messages = TaskCoordinator(reopened).messages
        messages.recover_history_handoffs()
        assert session.load_history(path)[0]["content"] == "hi"
        receipt = messages.receipt("first")
        assert receipt["history_written_at"] is not None and receipt["attempts"] == []
        assert not receipt["handled"]


def test_process_exit_between_effect_and_receipt_recovers_without_replay(ledger, tmp_path):
    task = register(ledger)
    messages = TaskCoordinator(ledger).messages
    enqueue(messages, task)
    messages.write_history(
        tmp_path / "history", "h", ("first",), {"role": "user", "content": "hi"},
    )
    ledger.close()
    proof = tmp_path / "fake-effect"
    script = """
import os
import sys
from pathlib import Path
from palbot.task_store import TaskStore
from palbot.tasks import TaskCoordinator

db_path, task_root, proof = map(Path, sys.argv[1:])
messages = TaskCoordinator(TaskStore(db_path, task_root)).messages
assert messages.start_request('request', ('first',))
messages.finish_request('request')
assert messages.begin_effect('request', 'call', 'params')
proof.write_text('one effect')
os._exit(37)
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(ledger.db_path), str(ledger.task_root), str(proof)],
        capture_output=True, timeout=5, check=False,
    )
    assert result.returncode == 37, result.stderr
    with closing(TaskStore(ledger.db_path, ledger.task_root)) as reopened:
        messages = TaskCoordinator(reopened).messages
        messages.recover_interrupted()
        receipt = messages.receipt("first")
        assert not receipt["handled"]
        assert receipt["attempts"][0]["effects"][0]["status"] == "unknown"
        assert messages.begin_effect("request", "call", "params") is None
        assert proof.read_text() == "one effect"
