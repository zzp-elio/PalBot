import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier, Event

import pytest

from palbot.task_store import TaskStore, TaskStoreError


@pytest.fixture
def store(tmp_path):
    with closing(TaskStore(tmp_path / "private" / "tasks.sqlite", tmp_path / "tasks")) as ledger:
        yield ledger


def register(store, intent_id="call_1", **options):
    fields = {
        "scope": "secretary", "intent_id": intent_id, "generation": "boot-1",
        "title": "PalBot 报告", "goal": "比较两份设计",
    } | options
    return store.register_task(**fields)


def rows(store, sql, params=()):
    with closing(sqlite3.connect(store.db_path)) as db:
        return db.execute(sql, params).fetchall()


def test_register_and_reopen_without_starting_anything(store, tmp_path):
    first = register(store)
    second = register(store, "call_2", title="第二件事")
    assert first["status"] == "open" and first["execution"] == "queued"
    assert first["task_id"] != second["task_id"] and first["sub_id"] != second["sub_id"]
    store.close()
    with pytest.raises(TaskStoreError, match="已关闭"):
        register(store)

    with closing(TaskStore(store.db_path, store.task_root)) as reopened:
        assert register(reopened, generation="boot-2") == first
        detail = reopened.get_task(first["task_id"])
        assert detail["run_id"] == first["run_id"]
        assert detail["sub_id"] == first["sub_id"]
        assert detail["execution"] == "queued"
        assert detail["repo_path"] is None and detail["goal"] == "比较两份设计"
        assert detail["task_dir"] == str(tmp_path / "tasks" / first["task_id"])
        assert reopened.get_task(second["task_id"])["task_dir"] == str(
            tmp_path / "tasks" / second["task_id"],
        )
        assert not store.task_root.exists()
        assert [task["task_id"] for task in reopened.list_tasks("palbot")["tasks"]] == [
            first["task_id"],
        ]
        assert rows(store, "SELECT generation, started_at FROM runs") == [
            ("boot-1", None), ("boot-1", None),
        ]
        assert rows(store, "PRAGMA user_version") == [(3,)]
        assert rows(store, "PRAGMA journal_mode") == [("wal",)]


def test_registration_is_idempotent_under_concurrent_calls(store):
    ready = Barrier(2, timeout=3)

    def duplicate():
        ready.wait()
        return register(store)

    with ThreadPoolExecutor(max_workers=2) as pool:
        left = pool.submit(duplicate)
        right = pool.submit(duplicate)
        assert left.result(timeout=5) == right.result(timeout=5)

    with pytest.raises(TaskStoreError, match="不同参数"):
        register(store, goal="另一个目标")
    assert rows(store, "SELECT count(*) FROM tasks") == [(1,)]
    assert rows(store, "SELECT count(*) FROM runs") == [(1,)]


def test_concurrent_continue_replaces_only_old_unstarted_run(store):
    original = register(store)
    task_id = original["task_id"]
    ready = Barrier(2, timeout=3)

    def continue_task(label):
        ready.wait()
        return store.queue_continue(
            task_id, scope="secretary", intent_id=label, generation="boot-2", message=label,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        left = pool.submit(continue_task, "补充 A")
        right = pool.submit(continue_task, "补充 B")
        current = left.result(timeout=5)
        assert current == right.result(timeout=5)
    assert current["task_id"] == task_id and current["sub_id"] == original["sub_id"]
    assert current["run_id"] != original["run_id"]
    assert store.queue_continue(
        task_id, scope="secretary", intent_id="补充 A", generation="boot-2", message="补充 A",
    ) == current
    assert rows(store, "SELECT status, outcome, started_at FROM runs ORDER BY rowid") == [
        ("ended", "superseded_before_start", None), ("queued", None, None),
    ]
    requirements = rows(store, "SELECT revision, text FROM task_requirements ORDER BY revision")
    assert requirements[0] == (1, "比较两份设计")
    assert {text for _, text in requirements[1:]} == {"补充 A", "补充 B"}
    assert len(requirements) == 3


@pytest.mark.parametrize("status", ["starting", "running", "unknown_generation"])
def test_continue_does_not_override_an_unconfirmed_run(store, status):
    original = register(store)
    if status == "unknown_generation":
        # 直接制作不可信代际记录，用来模拟持久身份信息缺失。
        with closing(sqlite3.connect(store.db_path)) as db, db:
            db.execute("UPDATE runs SET generation=''")
    else:
        with closing(sqlite3.connect(store.db_path)) as db, db:
            db.execute("UPDATE runs SET status=?", (status,))
    with pytest.raises(TaskStoreError, match="尚未确认停止"):
        store.queue_continue(
            original["task_id"], scope="secretary", intent_id="again", generation="boot-2",
        )
    assert rows(store, "SELECT run_id FROM runs") == [(original["run_id"],)]


def test_write_failure_rolls_back_registration_and_continue(store):
    original = register(store)
    with closing(sqlite3.connect(store.db_path)) as db, db:
        db.execute(
            "CREATE TRIGGER fail_intent BEFORE INSERT ON task_intents "
            "BEGIN SELECT RAISE(ABORT, 'fixture'); END",
        )
    with pytest.raises(sqlite3.IntegrityError, match="fixture"):
        register(store, "new")
    with pytest.raises(sqlite3.IntegrityError, match="fixture"):
        store.queue_continue(
            original["task_id"], scope="secretary", intent_id="again", generation="boot-2",
            message="不得留下半条要求",
        )
    assert rows(store, "SELECT status FROM runs") == [("queued",)]
    for table in ("tasks", "task_requirements", "task_intents"):
        assert rows(store, f"SELECT count(*) FROM {table}") == [(1,)]


def test_repo_paths_are_normalized_without_locking_the_repo(store, tmp_path, monkeypatch):
    repo = tmp_path / "project"
    repo.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(repo, target_is_directory=True)
    waits = Event()
    release = Event()
    original_resolve = type(alias).resolve

    def resolve(path, *args, **kwargs):
        if path == alias:
            waits.set()
            assert release.wait(5)
        return original_resolve(path, *args, **kwargs)

    monkeypatch.setattr(type(alias), "resolve", resolve)
    with ThreadPoolExecutor(max_workers=2) as pool:
        slow = pool.submit(register, store, repo_path=alias)
        try:
            assert waits.wait(3)
            fast = pool.submit(register, store, "fast", repo_path=repo).result(timeout=3)
        finally:
            release.set()
        first = slow.result(timeout=5)

    assert first["task_id"] != fast["task_id"]
    assert first["execution"] == fast["execution"] == "queued"
    assert store.get_task(first["task_id"])["repo_path"] == str(repo.resolve())
    assert not list(repo.iterdir())
    with pytest.raises(TaskStoreError, match="已有目录"):
        register(store, "missing", repo_path=tmp_path / "missing")
    assert rows(store, "SELECT count(*) FROM tasks") == [(2,)]


def test_unknown_schema_is_rejected_without_creating_task_tables(tmp_path):
    path = tmp_path / "task.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA user_version=123")
    with pytest.raises(TaskStoreError, match="不支持"):
        TaskStore(path, tmp_path / "tasks")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT name FROM sqlite_schema").fetchall() == []
