"""后台重要通知的时间预算、耐久回执和恢复。"""

from contextlib import closing
from pathlib import Path

import pytest

from palbot.task_messages import insert_message
from palbot.task_notifications import TaskNotifications
from palbot.task_outbox import SendResult
from palbot.task_store import TaskStore
from palbot.tasks import TaskCoordinator
from palbot.worker_runtime import WorkerSupervisor


def test_cooldown_drains_important_events_without_user_and_never_replays_unknown(tmp_path):
    with closing(TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        receipt = store.register_task(scope="fixture", intent_id="events",
                                      generation=tasks.generation, title="任务", goal="目标")
        tid, run_id = receipt["task_id"], receipt["run_id"]
        with store._write() as db:
            for i in range(8):
                insert_message(db, tid, f"important-{i}", target="secretary", source="worker",
                               kind="failure", text=f"任务事件 {i}", run_id=run_id)
            insert_message(db, tid, "quiet", target="secretary", source="worker",
                           kind="note", text="普通记录", run_id=run_id)
        now = [0.0]
        notices = TaskNotifications(tasks, tmp_path / "main.jsonl", clock=lambda: now[0])
        for _ in range(5):
            assert len(notices.stage()) == 1
        assert not notices.stage()
        now[0] = 59.999
        assert not notices.stage()
        now[0] = 60
        assert len(notices.stage()) == 3
        assert not notices.stage()
        ready = tasks.outbox.ready(now=now[0])
        assert len(ready) == 8 and "task-event:quiet" not in ready
        first, second, *_ = ready
        assert tasks.outbox.claim_outbox(first, now=60)
        tasks.outbox.send_next(second, now=60,
                               transport=lambda _: SendResult("definite_failure", "限流", 65))
        tasks.outbox.recover_sending()
        assert tasks.outbox.parts(first)[0]["status"] == "unknown"
        assert first not in tasks.outbox.ready(now=100)
        assert second not in tasks.outbox.ready(now=64)
        assert second in tasks.outbox.ready(now=65)


@pytest.mark.parametrize("point", ["before_report", "signed", "settled", "invalid", "live"])
def test_report_recovery_then_outbox_once(tmp_path, monkeypatch, point):
    with closing(TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        receipt = store.register_task(
            scope="fixture", intent_id="report", generation=tasks.generation,
            title="任务", goal="目标",
        )
        tid, run_id = receipt["task_id"], receipt["run_id"]
        with store._write() as db:
            db.execute("UPDATE tasks SET status='closed' WHERE task_id=?", (tid,))
            db.execute("UPDATE runs SET status='running' WHERE run_id=?", (run_id,))
            db.execute(
                "INSERT INTO worker_executions (run_id,nonce,revision,stopped,pid)"
                " VALUES (?, 'fixture', 1, ?, ?)", (run_id, int(point != "live"), 671),
            )
        root = Path(tasks.get_task(tid)["task_dir"])
        root.mkdir(parents=True)
        (root / "file.txt").write_text("固定字节")
        artifact = tasks.artifacts.snapshot(
            tid, run_id, Path("file.txt"), revision=1, creator=receipt["sub_id"],
        )
        if point != "before_report":
            tasks.artifacts.commit_run_report(tid, run_id, "result", kind="delivery", text="交稿",
                                              revision=1, artifact_ids=(artifact["artifact_id"],))
        if point == "settled":
            tasks.artifacts.reconcile_pending_report(tid, "result", confirm_exit=lambda *_: True)
        if point == "invalid":
            (tasks.artifacts.root / artifact["artifact_id"] / "file.txt").write_text("篡改")
        if point == "live":
            monkeypatch.setattr("palbot.worker_runtime.group_alive", lambda pid: pid == 671)
        current = TaskCoordinator(store)
        supervisor = WorkerSupervisor(current)
        awaiting = supervisor.recover()
        notices = TaskNotifications(current, tmp_path / "main.jsonl")
        if point in ("before_report", "invalid", "live"):
            assert not notices.stage()
            assert not current.get_task(tid)["deliveries"]
            if point == "live":
                assert awaiting == [run_id]
            elif point == "invalid":
                assert awaiting == []
                assert current.get_task(tid)["outcome"] == "interrupted"
                assert current.store.recovery_issues(tid)[0]["kind"] == "report"
        else:
            assert awaiting == [] and supervisor.recover() == []
            assert len(notices.stage()) == 1
            assert not notices.stage()
            assert len(current.outbox.ready(now=0)) == 1
        assert current.get_task(tid)["status"] == "closed"
