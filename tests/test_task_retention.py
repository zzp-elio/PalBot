"""确保持久引用优先于旧 TTL 和发送副本清理。"""

import os
from contextlib import closing
from pathlib import Path

from palbot.output import RESULT_DIR, TMP_DIR, clean_tool_results, prepare_tmp_dir
from palbot.task_outbox import OutboxPart, SendResult
from palbot.task_store import TaskStore
from palbot.tasks import TaskCoordinator
from palbot.telegram_inbox import TelegramInbox


def old_file(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("需要保留的证据")
    os.utime(path, (1, 1))
    return path


def test_spool_cleanup_preserves_live_and_unknown_references_and_receipts(tmp_path):
    with closing(TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        spool_root = tasks.artifacts.root / "telegram-outgoing"

        def add(label):
            path = old_file(spool_root / f"tg:file:{label}" / "copy")
            return path, OutboxPart("file", {"spool": path.relative_to(spool_root).as_posix()})

        shared, part = add("shared")
        sent, another_part = add("sent")
        orphan, _ = add("only-disk")
        unknown, unknown_part = add("unknown")
        foreign = old_file(tmp_path / "foreign" / "file")
        (spool_root / "tg:file:link").symlink_to(foreign.parent, target_is_directory=True)
        tasks.outbox.enqueue("shared-pending", (part,))
        for identity, pending in (("shared-sent", part), ("sent", another_part),
                                  ("attempt", unknown_part)):
            tasks.outbox.enqueue(identity, (pending,))
            claimed = tasks.outbox.claim_outbox(identity, now=10)
            if identity != "attempt":
                tasks.outbox.complete_outbox(
                    identity, 0, claimed["claim_id"], SendResult("sent", "tg:7:9"),
                )
        tasks.outbox.recover_sending()
        tasks.outbox.retain_payloads(spool_root, cutoff=10)
        assert not sent.exists() and not orphan.exists()
        assert shared.exists() and unknown.exists() and foreign.exists()
        assert tasks.outbox.parts("sent")[0]["receipt"] == "tg:7:9"
        assert tasks.outbox.enqueue("sent", (another_part,)) == "sent"
        assert tasks.outbox.parts("attempt")[0]["status"] == "unknown"
        assert tasks.outbox.ready(now=50) == ["shared-pending"]


def test_workspace_cleanup_respects_message_media_job_and_fixed_delivery(tmp_path):
    with closing(TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        counted_media = old_file(tmp_path / TMP_DIR / "upload.png")
        loose = old_file(tmp_path / TMP_DIR / "loose")
        job_output = old_file(tmp_path / RESULT_DIR / "job.txt")
        unreferenced = old_file(tmp_path / RESULT_DIR / "loose.txt")
        received = store.register_task(scope="t", intent_id="intent", generation=tasks.generation,
                                       title="任务", goal="目标")
        task_id, run_id = received["task_id"], received["run_id"]
        working = Path(store.get_task(task_id)["task_dir"]) / "result.txt"
        old_file(working)
        with store._write() as db:
            db.execute("UPDATE runs SET status='running' WHERE run_id=?", (run_id,))
            db.execute("INSERT INTO worker_executions(run_id,nonce,revision) VALUES(?, 'n', 1)",
                       (run_id,))
            db.execute("INSERT INTO worker_jobs(run_id,job_id,call_id,pid,output_path)"
                       " VALUES(?, '1', 'test', 123, ?)", (run_id, str(job_output)))
        frozen = tasks.artifacts.snapshot(
            task_id, run_id, working, revision=1, creator=received["sub_id"],
        )
        tasks.artifacts.commit_run_report(
            task_id, run_id, "pending", kind="delivery", text="回报", revision=1,
            artifact_ids=(frozen["artifact_id"],),
        )
        inbox = TelegramInbox(store)
        assert inbox.receive("5:7", 1, {"input_id": "tg:7:1", "text": "媒体"})
        assert inbox.prepare(("tg:7:1",), [counted_media])
        clean_tool_results(tmp_path, retained=store.retained_paths())
        prepare_tmp_dir(tmp_path, retained=store.retained_paths())
        assert counted_media.exists() and job_output.exists()
        assert not loose.exists() and not unreferenced.exists()
        assert tasks.artifacts.pending_reports()[0]["report_id"] == "pending"
        tasks.control_task(task_id, "close", intent_id="close")
        tasks.artifacts.reconcile_pending_report(task_id, "pending", confirm_exit=lambda *_: True)
        assert working.exists()
        assert tasks.artifacts.resolve_delivery_artifact(
            task_id, "pending", frozen["artifact_id"],
        ).exists()


def test_only_processed_telegram_payload_is_cleared(tmp_path):
    with closing(TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        inbox = TelegramInbox(store)
        for message_id in (1, 2, 3):
            mid = f"tg:7:{message_id}"
            assert inbox.receive("5:7", message_id, {"input_id": mid, "text": mid})
            tasks.messages.write_telegram_history(
                tmp_path / "main.jsonl", mid, (mid,), {"role": "user", "content": mid},
            )
        ids = ("tg:7:1", "tg:7:2")
        tasks.messages.start_request("processed", ids, telegram=True)
        tasks.messages.finish_request("processed")
        tasks.messages.mark_handled("processed", "result")
        inbox.clear_consumed_payloads()
        assert [row["message_id"] for row in inbox.unhandled("5:7")] == ["tg:7:3"]
        with store._database() as db:
            assert [row[0] for row in db.execute(
                "SELECT envelope FROM telegram_envelopes WHERE state='handled'",
            )] == ["{}", "{}"]
        assert inbox.offset("5:7") == 4
        assert not inbox.receive("5:7", 3, {"input_id": "tg:7:3", "text": "重复"})
