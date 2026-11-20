"""使用自建旧库核对同库迁移、备份及失败原子性。"""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from palbot.runtime import instance_lock
from palbot.task_store import TaskStore, TaskStoreError
from palbot.tasks import TaskCoordinator


@pytest.fixture
def v7(tmp_path):
    path = tmp_path / "state" / "tasks.sqlite"
    root = tmp_path / "tasks"
    with closing(TaskStore(path, root)) as store:
        tasks = TaskCoordinator(store)
        record = store.register_task(
            scope="old", intent_id="old", generation=tasks.generation,
            title="旧任务", goal="原目标",
        )
        task_id, run_id = record["task_id"], record["run_id"]
        work = Path(tasks.get_task(task_id)["task_dir"])
        work.mkdir(parents=True)
        working = work / "handoff.txt"
        working.write_text("第一版固定内容")
        with store._write() as db:
            db.execute("UPDATE runs SET status='running' WHERE run_id=?", (run_id,))
        artifact = tasks.artifacts.snapshot(
            task_id, run_id, working, revision=1, creator=record["sub_id"],
        )
        tasks.artifacts.commit_run_report(
            task_id, run_id, "old-delivery", kind="delivery", text="第一版", revision=1,
            artifact_ids=(artifact["artifact_id"],),
        )
        tasks.artifacts.reconcile_pending_report(
            task_id, "old-delivery", confirm_exit=lambda *_: True,
        )
        working.write_text("工作文件已改")
        with store._write() as db:
            db.execute("DROP TABLE recovery_issues")
            db.execute("DROP TABLE worker_observations")
            db.execute("PRAGMA user_version=7")
    return path, root, record, artifact["artifact_id"]


def test_v7_migration_preserves_bindings_delivery_and_wal(v7, tmp_path, monkeypatch):
    path, root, record, artifact_id = v7
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    originals = {
        tmp_path / "home" / ".palbot" / "main.jsonl": b'{"role":"user","content":"old"}\n',
        tmp_path / "home" / ".palbot" / "media" / "image.bin": b"old media",
        tmp_path / "home" / ".palbot" / "config.toml": b'model = "old"\n',
    }
    for original, data in originals.items():
        original.parent.mkdir(parents=True, exist_ok=True)
        original.write_bytes(data)
    # 保持 WAL 连接开启，使用 SQLite 在线备份才会读到这笔已提交数据。
    with instance_lock(), closing(sqlite3.connect(path)) as old:
        with old:
            old.execute("UPDATE tasks SET title='WAL 中的标题'")
        assert path.with_name(path.name + "-wal").stat().st_size > 0
        with closing(TaskStore(path, root)) as store:
            (backup,) = store.backup_root.glob("*.sqlite")
            with closing(sqlite3.connect(backup)) as copy:
                assert copy.execute("PRAGMA user_version").fetchone() == (7,)
                assert copy.execute("SELECT title FROM tasks").fetchone() == ("WAL 中的标题",)
            tasks = TaskCoordinator(store)
            loaded = tasks.get_task(record["task_id"])
            assert loaded["sub_id"] == record["sub_id"] and loaded["run_id"] == record["run_id"]
            assert tasks.artifacts.resolve_delivery_artifact(
                record["task_id"], "old-delivery", artifact_id,
            ).read_text() == "第一版固定内容"
    assert all(original.read_bytes() == data for original, data in originals.items())


@pytest.mark.parametrize("point", ["backup", "before_schema_commit"])
def test_failed_migration_leaves_old_data_and_can_retry(v7, monkeypatch, point):
    path, root, record, _ = v7

    def fail(*_):
        raise OSError("模拟存储无法同步")

    with monkeypatch.context() as injected:
        if point == "backup":
            injected.setattr("palbot.task_store.sync_directory", fail)
        else:
            injected.setattr(TaskStore, "_validate_schema", staticmethod(fail))
        with pytest.raises(TaskStoreError, match="拒绝写入"):
            TaskStore(path, root)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (7,)
        assert db.execute("SELECT sub_id FROM tasks").fetchone() == (record["sub_id"],)
        assert db.execute(
            "SELECT 1 FROM sqlite_schema WHERE name='recovery_issues'",
        ).fetchone() is None
    with closing(TaskStore(path, root)) as store:
        assert store.get_task(record["task_id"])["sub_id"] == record["sub_id"]


@pytest.mark.parametrize("failure", ["zero", "garbage", "missing-main", "missing-v8-table"])
def test_refuses_corruption_without_empty_replacement(tmp_path, failure):
    path = tmp_path / "tasks.sqlite"
    if failure == "missing-main":
        path = path.with_name(path.name + "-wal")
    if failure == "missing-v8-table":
        with closing(TaskStore(path, tmp_path / "task-root")) as store, store._write() as db:
            db.execute("DROP TABLE recovery_issues")
    else:
        path.write_bytes(b"" if failure == "zero" else b"damaged fixture header")
    before = path.read_bytes()
    with pytest.raises(TaskStoreError):
        TaskStore(tmp_path / "tasks.sqlite", tmp_path / "task-root")
    assert path.read_bytes() == before
    if failure == "missing-main":
        assert not (tmp_path / "tasks.sqlite").exists()
