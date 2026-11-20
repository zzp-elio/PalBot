"""仓库身份、持久认领和调度闸门。"""

import os
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from threading import Barrier

import pytest

from palbot.task_notifications import TaskDispatch
from palbot.task_store import TaskStore, repository_key
from palbot.tasks import TaskCoordinator
from palbot.worker_runtime import WorkerSupervisor


def git(path, *args):
    return subprocess.run(
        ["git", "-C", str(path), *args], check=True, timeout=4, capture_output=True,
    )


@pytest.fixture
def worktrees(tmp_path):
    repo = tmp_path / "project"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=test@invalid",
        "commit", "--allow-empty", "-qm", "fixture")
    alias = tmp_path / "alias"
    alias.symlink_to(repo, target_is_directory=True)
    worktree = tmp_path / "worktree"
    git(repo, "worktree", "add", "--detach", str(worktree))
    return repo, alias, worktree


def test_repository_key_matches_git_common_dir(worktrees, tmp_path, monkeypatch):
    repo, alias, worktree = worktrees
    subdir = worktree / "docs"
    subdir.mkdir()
    non_git = tmp_path / "plain"
    non_git.mkdir()
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "unrelated"))
    assert {repository_key(path) for path in (repo, alias, worktree, subdir)} == {
        str((repo / ".git").resolve()),
    }
    assert repository_key(non_git) == str(non_git.resolve())


def test_v5_migration_normalizes_running_and_queued_repositories(worktrees, tmp_path):
    repo, _, worktree = worktrees
    db_path = tmp_path / "db" / "tasks.sqlite"
    root = tmp_path / "tasks"
    with closing(TaskStore(db_path, root)) as store:
        first, second = [
            store.register_task(scope="test", intent_id=str(i), generation="old",
                                title=str(i), goal="目标", repo_path=path)
            for i, path in enumerate((worktree, repo))
        ]
        with store._write() as db:
            db.execute("UPDATE runs SET status='running' WHERE run_id=?", (first["run_id"],))
            db.execute(
                "INSERT INTO worker_executions (run_id,nonce,repo_key,revision) VALUES (?,?,?,1)",
                (first["run_id"], "old", str(worktree)),
            )
            db.execute("ALTER TABLE tasks DROP COLUMN repo_key")
            db.execute("DROP INDEX runs_dispatch")
            db.execute("DROP INDEX runs_active_workers")
            db.execute("DROP TABLE telegram_envelopes")
            db.execute("DROP TABLE telegram_cursors")
            db.execute("DROP TABLE recovery_issues")
            db.execute("DROP TABLE worker_observations")
            db.execute("PRAGMA user_version=5")
    with closing(TaskStore(db_path, root)) as store, store._database() as db:
        expected = repository_key(repo)
        assert {row[0] for row in db.execute("SELECT repo_key FROM tasks")} == {expected}
        assert db.execute("SELECT repo_key FROM worker_executions").fetchone()[0] == expected
        assert store.queue_reason(second["run_id"], "old") == "repository_busy"
        assert store.next_worker("old") is None
        assert store.queue_reason(second["run_id"], "new") == "previous_generation"


@pytest.fixture
def scheduler(tmp_path):
    now = [1.0]
    with closing(TaskStore(tmp_path / "db" / "tasks.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        dispatch = TaskDispatch(tasks, WorkerSupervisor(tasks), model="fake", api_key="fake",
                                base_url="https://fixture.invalid", environment=os.environ,
                                clock=lambda: now[0])
        try:
            yield tasks, dispatch, now
        finally:
            dispatch.close()


def test_atomic_claim_failure_and_fake_rate_limit(scheduler, tmp_path, monkeypatch):
    tasks, dispatch, now = scheduler
    receipt = tasks.delegate_task(
        session_path=tmp_path / "main", call_id="queued", workspace=tmp_path,
        title="临时任务", goal="目标",
    )
    rid = receipt["run_id"]
    first = dispatch._supervisors[0]
    dispatch.defer_starts_until(5.0)
    assert not dispatch.schedule_one() and dispatch.queue_reason(rid) == "rate_limit"
    assert not first.stopping.is_set() and first.finished.is_set()
    now[0] = 5.0
    original = tasks.store._write
    spawned = []

    @contextmanager
    def fail_commit():
        with original() as db:
            yield db
            raise sqlite3.OperationalError("fixture disk full")

    monkeypatch.setattr(tasks.store, "_write", fail_commit)
    monkeypatch.setattr(first, "_supervise", lambda *_args: spawned.append(rid))
    with pytest.raises(sqlite3.OperationalError, match="disk full"):
        dispatch.schedule_one()
    assert not spawned and first.finished.is_set()
    assert not tasks.store.active_worker_ids()
    assert tasks.get_task(receipt["task_id"])["execution"] == "queued"


def test_contending_dispatch_calls_do_not_double_claim(scheduler, tmp_path, monkeypatch):
    tasks, dispatch, _ = scheduler
    first = dispatch._supervisors[0]
    kids = []
    started = Barrier(2, timeout=4)

    def finish_without_process(worker, *_args):
        kids.append(worker.run_id)
        first._record_exit(worker.run_id, "failed")
        assert first.reconcile(worker.run_id, _finishing=True)
        first.finished.set()
        started.wait()

    monkeypatch.setattr(first, "_supervise", finish_without_process)
    item = tasks.delegate_task(
        session_path=tmp_path / "main", call_id="one", workspace=tmp_path,
        title="一次", goal="目标",
    )
    barrier = Barrier(3, timeout=4)

    def schedule():
        barrier.wait()
        return dispatch.schedule_one()

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(schedule) for _ in range(2)]
        barrier.wait()
        assert sorted(future.result(5) for future in attempts) == [False, True]
        started.wait()
    rid = item["run_id"]
    assert kids == [rid] and first.reconcile(rid) and first.reconcile(rid)
    assert tasks.get_task(item["task_id"])["outcome"] == "failed"
    assert not tasks.store.active_worker_ids()
