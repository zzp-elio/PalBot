import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from palbot import task_artifacts
from palbot.task_store import TaskStore, TaskStoreError
from palbot.tasks import TaskCoordinator
from tests.test_task_store import register


def running(store, intent_id="first"):
    task = register(store, intent_id)
    with store._write() as db:
        db.execute("UPDATE runs SET status='running' WHERE run_id=?", (task["run_id"],))
    return task


def snapshot(tasks, task, text="第一版"):
    workspace = Path(tasks.get_task(task["task_id"])["task_dir"])
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "report.md").write_text(text)
    return tasks.artifacts.snapshot(
        task["task_id"], task["run_id"], Path("report.md"), revision=1, creator=task["sub_id"],
    )


def report(tasks, task, artifact, report_id="version-one", *, kind="delivery"):
    return tasks.artifacts.commit_run_report(
        task["task_id"], task["run_id"], report_id, kind=kind, text="工作报告", revision=1,
        artifact_ids=(artifact["artifact_id"],),
    )


def settle(tasks, task_id, report_id="version-one"):
    return tasks.artifacts.reconcile_pending_report(task_id, report_id,
                                                   confirm_exit=lambda *_: True)


@pytest.mark.parametrize("phase", ["file_only", "signed", "settled"])
@pytest.mark.parametrize("intent", ["paused", "closed"])
def test_reopen_at_three_report_boundaries(tmp_path, phase, intent):
    db_path = tmp_path / "private" / "tasks.sqlite"
    root = tmp_path / "tasks"
    with closing(TaskStore(db_path, root)) as store:
        tasks = TaskCoordinator(store)
        task = running(store)
        task_id = task["task_id"]
        artifact = snapshot(tasks, task)
        with store._write() as db:
            db.execute("UPDATE tasks SET status=? WHERE task_id=?", (intent, task_id))
        if phase != "file_only":
            assert not report(tasks, task, artifact)["settled"]
        if phase == "settled":
            assert settle(tasks, task_id)["delivery_id"] == "version-one"

    with closing(TaskStore(db_path, root)) as store:
        tasks = TaskCoordinator(store)
        assert tasks.get_task(task_id)["status"] == intent
        if phase == "file_only":
            assert tasks.artifacts.pending_reports() == []
            with pytest.raises(TaskStoreError, match="交付尚未确认"):
                settle(tasks, task_id)
            detail = tasks.get_task(task_id)
            assert detail["deliveries"] == []
            assert detail["unconfirmed_artifacts"] == [artifact]
            assert "交付尚未确认" in detail["unconfirmed_artifacts_message"]
            assert tasks.messages.pending("secretary") == []
            return
        pending = tasks.artifacts.pending_reports()
        assert bool(pending) == (phase == "signed")
        original_events = tasks.messages.pending("secretary")
        assert settle(tasks, task_id)["delivery_id"] == "version-one"
        assert settle(tasks, task_id)["settled"]
        detail = tasks.get_task(task_id)
        assert detail["execution"] == "ended" and detail["status"] == intent
        assert [d["version"] for d in detail["deliveries"]] == [1]
        (event,) = tasks.messages.pending("secretary")
        assert event["report_id"] == "version-one" and event["run_id"] == task["run_id"]
        if original_events:
            assert original_events == [event]


def test_checkpoint_allows_same_run_to_continue_and_old_version_remains_readable(tmp_path):
    with closing(TaskStore(tmp_path / "private" / "tasks.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        task = running(store)
        task_id = task["task_id"]
        checkpoint = snapshot(tasks, task, "半份报告")
        receipt = report(tasks, task, checkpoint, "checkpoint", kind="note")
        assert receipt["checkpoint_id"] == "checkpoint"
        assert tasks.get_task(task_id)["execution"] == "running"
        saved = tasks.get_task(task_id)["last_checkpoint"]
        assert saved["checkpoint_id"] == "checkpoint" and saved["artifacts"] == [checkpoint]
        assert tasks.messages.pending("secretary") == []
        assert tasks.get_task(task_id)["deliveries"] == []
        first = snapshot(tasks, task)
        assert first["run_id"] == checkpoint["run_id"] == task["run_id"]
        report(tasks, task, first)
        settle(tasks, task_id)
        later = store.queue_continue(
            task_id, scope="secretary", intent_id="again", generation="run-2",
        )
        with store._write() as db:
            db.execute("UPDATE runs SET status='running' WHERE run_id=?", (later["run_id"],))
        second = snapshot(tasks, later, "第二版")
        report(tasks, later, second, "version-two")
        settle(tasks, task_id, "version-two")
        assert [d["version"] for d in tasks.get_task(task_id)["deliveries"]] == [1, 2]
        path = tasks.artifacts.resolve_delivery_artifact(
            task_id, "version-one", first["artifact_id"],
        )
        assert path.read_text() == "第一版"
        with pytest.raises(TaskStoreError, match="成果引用"):
            tasks.artifacts.resolve_delivery_artifact(task_id, "version-one", second["artifact_id"])


def test_rejects_escaping_or_cross_task_artifact(tmp_path):
    with closing(TaskStore(tmp_path / "private" / "tasks.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        left = running(store)
        right = running(store, "other")
        artifact = snapshot(tasks, right)
        workspace = Path(tasks.get_task(left["task_id"])["task_dir"])
        workspace.mkdir(parents=True)
        other_path = Path(tasks.get_task(right["task_id"])["task_dir"]) / "report.md"
        (workspace / "link.md").symlink_to(other_path)
        os.link(other_path, workspace / "hard.md")
        for path in (Path("link.md"), other_path):
            with pytest.raises(TaskStoreError, match="路径"):
                tasks.artifacts.snapshot(
                    left["task_id"], left["run_id"], path, revision=1, creator=left["sub_id"],
                )
        with pytest.raises(TaskStoreError, match="硬链接"):
            tasks.artifacts.snapshot(
                left["task_id"], left["run_id"], Path("hard.md"),
                revision=1, creator=left["sub_id"],
            )
        with pytest.raises(TaskStoreError, match="不属于"):
            report(tasks, left, artifact)
        with pytest.raises(TaskStoreError, match="找不到"):
            tasks.artifacts.resolve_delivery_artifact(left["task_id"], "not-a-delivery",
                                                      artifact["artifact_id"])


def test_report_remains_pending_when_process_or_artifact_is_unverified(tmp_path):
    with closing(TaskStore(tmp_path / "private" / "tasks.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        task = running(store)
        artifact = snapshot(tasks, task)
        receipt = report(tasks, task, artifact)
        assert report(tasks, task, artifact) == receipt
        with pytest.raises(TaskStoreError, match="原内容冲突"):
            report(tasks, task, artifact, kind="question")
        with pytest.raises(TaskStoreError, match="尚未确认退出"):
            tasks.artifacts.reconcile_pending_report(task["task_id"], "version-one",
                                                     confirm_exit=lambda *_: False)
        path = tasks.artifacts.root / artifact["artifact_id"] / artifact["name"]
        path.write_text("坏数据")
        with pytest.raises(TaskStoreError, match="校验失败"):
            settle(tasks, task["task_id"])
        assert tasks.get_task(task["task_id"])["execution"] == "running"
        assert tasks.messages.pending("secretary") == []


def test_snapshot_sync_or_db_failure_never_returns_accepted_reference(tmp_path, monkeypatch):
    with closing(TaskStore(tmp_path / "private" / "tasks.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        task = running(store)

        def broken_sync(_path):
            raise OSError("fixture directory sync failed")

        with monkeypatch.context() as patch:
            patch.setattr(task_artifacts, "sync_directory", broken_sync)
            with pytest.raises(OSError, match="sync failed"):
                snapshot(tasks, task)
        with store._write() as db:
            db.execute(
                "CREATE TRIGGER fixture_artifact BEFORE INSERT ON task_artifacts "
                "BEGIN SELECT RAISE(ABORT, 'fixture db'); END",
            )
        with pytest.raises(sqlite3.IntegrityError, match="fixture db"):
            snapshot(tasks, task)
        with store._database() as db:
            assert db.execute("SELECT count(*) FROM task_artifacts").fetchone()[0] == 0
        (orphan,) = list(tasks.artifacts.root.glob("*/report.md"))
        assert orphan.read_text() == "第一版"
        assert (Path(tasks.get_task(task["task_id"])["task_dir"]) / "report.md").exists()
