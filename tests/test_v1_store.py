import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from palbot import task_store
from palbot.task_messages import AgentInbox
from palbot.task_store import TaskStoreError, V1TaskStore
from palbot.tasks import V1TaskCoordinator
from tests.test_task_scheduler import git


@pytest.fixture
def store(tmp_path):
    with_store = V1TaskStore(tmp_path / "v1.sqlite", tmp_path / "tasks")
    try:
        yield with_store
    finally:
        with_store.close()


def delegate(store, operation_id="first", *, title="调研", repo_path=None):
    return store.delegate(operation_id=operation_id, title=title, description="长期范围",
                          message="首轮工作", repo_path=repo_path)


def counts(store):
    with store._database() as db:
        return tuple(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                     for table in ("tasks", "task_runs", "agent_messages"))


def start(store, receipt, nonce="nonce"):
    claimed = store.claim_next_run(generation="test", nonce=nonce)
    assert claimed["run"]["run_id"] == receipt["run_id"]
    assert store.mark_run_started(receipt["run_id"], nonce=nonce, pid=100)


def test_new_schema_is_exact_and_reopens(store):
    with store._database() as db:
        rows = db.execute(
            "SELECT type,name FROM sqlite_schema WHERE type IN ('table','view')"
            " AND name NOT LIKE 'sqlite_%'",
        )
        assert {tuple(row) for row in rows} == {("table", name) for name in (
            "tasks", "task_runs", "agent_messages", "shell_jobs", "telegram_cursors",
        )}
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    record = delegate(store)
    reopened = V1TaskStore(store.db_path, store.task_root)
    try:
        assert delegate(reopened) == record
        assert counts(reopened) == (1, 1, 1)
    finally:
        reopened.close()


def test_wrong_schema_is_rejected_without_overwrite(tmp_path):
    legacy = tmp_path / "old.sqlite"
    with sqlite3.connect(legacy) as db:
        db.execute("CREATE TABLE tasks (task_id TEXT PRIMARY KEY, status TEXT)")
        db.execute("PRAGMA user_version=9")
    before = legacy.read_bytes()
    with pytest.raises(TaskStoreError, match="不支持"):
        V1TaskStore(legacy, tmp_path / "new-tasks")
    assert legacy.read_bytes() == before
    assert not (tmp_path / "old.sqlite.backups").exists()

    v1 = V1TaskStore(tmp_path / "bad.sqlite", tmp_path / "new-tasks")
    with v1._write() as db:
        db.execute("DROP INDEX one_claimed_run_per_task")
        db.execute("CREATE VIEW old_view AS SELECT * FROM tasks")
    v1.close()
    before = v1.db_path.read_bytes()
    with pytest.raises(TaskStoreError, match="结构"):
        V1TaskStore(v1.db_path, tmp_path / "new-tasks")
    assert v1.db_path.read_bytes() == before


def test_delegate_is_atomic_and_same_call_is_idempotent(store):
    with store._write() as db:
        db.execute("""
            CREATE TRIGGER fail_first BEFORE INSERT ON agent_messages
            BEGIN SELECT RAISE(ABORT, 'fixture'); END
        """)
    with pytest.raises(sqlite3.IntegrityError, match="fixture"):
        delegate(store)
    assert counts(store) == (0, 0, 0)
    with store._write() as db:
        db.execute("DROP TRIGGER fail_first")
    before_retry = set(store.task_root.iterdir())
    # 两个独立连接工厂靠 SQL 事务线性化，而非只靠进程内锁。
    other = V1TaskStore(store.db_path, store.task_root)
    try:
        with ThreadPoolExecutor(2) as pool:
            receipts = list(pool.map(delegate, (store, other)))
        assert receipts[0] == receipts[1]
        assert counts(store) == (1, 1, 1)
        assert set(store.task_root.iterdir()) == before_retry | {Path(receipts[0]["task_dir"])}
    finally:
        other.close()
    with pytest.raises(TaskStoreError, match="不同参数"):
        delegate(store, title="不同")
    record = receipts[0]
    assert record["status"] == "queued"
    with store._database() as db:
        message = db.execute("SELECT * FROM agent_messages").fetchone()
    assert (message["task_id"], message["run_id"], message["recipient_id"]) == (
        record["task_id"], record["run_id"], f"worker:{record['sub_id']}",
    )


def test_delegate_keeps_exact_bodies_and_never_initializes_again(store, tmp_path):
    coordinator = V1TaskCoordinator(store)
    fields = {"agents_md": "长期约定\r\n", "progress_md": "", "operation_id": "seed",
              "workspace": tmp_path}
    first = coordinator.delegate_task("题目", "长期范围", "首卡原文\n", **fields)
    folder = Path(first["task_dir"])
    card = folder / "docs/tasks/task-001.md"
    assert first["workspace_path"] == str(folder) and folder.is_absolute()
    assert (folder / "AGENTS.md").read_bytes() == "长期约定\r\n".encode()
    assert (folder / "PROGRESS.md").read_bytes() == b""
    assert card.read_bytes() == "首卡原文\n".encode()
    assert coordinator.get_task(first["task_id"])["workspace_path"] == str(folder)

    (folder / "AGENTS.md").write_text("秘书已修改")
    card.write_text("Worker 已修改")
    (folder / "PROGRESS.md").unlink()
    with pytest.raises(TaskStoreError, match="不同参数"):
        coordinator.delegate_task(
            "题目", "长期范围", "首卡原文\n", **(fields | {"progress_md": "新"}),
        )
    reopened = V1TaskStore(store.db_path, store.task_root)
    try:
        tasks = V1TaskCoordinator(reopened)
        assert tasks.delegate_task("题目", "长期范围", "首卡原文\n", **fields) == first
        sent = tasks.send_worker_message(first["task_id"], "继续", operation_id="continue")
        for field in ("task_dir", "workspace_path", "sub_id"):
            assert sent[field] == first[field]
        assert card.read_text() == "Worker 已修改"
        assert (folder / "AGENTS.md").read_text() == "秘书已修改"
        assert not (folder / "PROGRESS.md").exists()
    finally:
        reopened.close()


def test_directory_write_failure_is_visible_without_queue_or_overwrite(store, monkeypatch):
    real_open = Path.open

    def deny_progress(path, *args, **kwargs):
        if path.name == "PROGRESS.md":
            assert counts(store) == (0, 0, 0)
            raise OSError("模拟写入失败")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", deny_progress)
    with pytest.raises(TaskStoreError, match="模拟写入失败"):
        delegate(store)
    assert counts(store) == (0, 0, 0) and not list(store.task_root.iterdir())
    assert store.claim_next_run(generation="test", nonce="none") is None

    occupied = store.task_root / "occupied"
    occupied.mkdir()
    original = occupied / "AGENTS.md"
    original.write_text("原有文件")
    monkeypatch.setattr(task_store, "uuid4", lambda: SimpleNamespace(hex="occupied"))
    with pytest.raises(TaskStoreError, match="File exists"):
        delegate(store)
    assert original.read_text() == "原有文件" and counts(store) == (0, 0, 0)


@pytest.mark.parametrize("custom_docs", [False, True])
def test_existing_directory_ignores_initialization_fields(store, tmp_path, custom_docs):
    external = tmp_path / "existing"
    external.mkdir()
    original = {"AGENTS.md": b"custom rules\r\n", "PROGRESS.md": b"custom progress\n"} if (
        custom_docs
    ) else {}
    for name, body in original.items():
        (external / name).write_bytes(body)
    tasks = V1TaskCoordinator(store)
    arguments = dict(title="检查", description="工作范围", message="开工要求", repo_path="existing")
    context = dict(operation_id="one", workspace=tmp_path, stop_targets=None)
    record = tasks.run_tool("delegate_task", {
        **arguments, "agents_md": "误传的工作约定", "progress_md": "误传的进度",
    }, **context)
    assert record["status"] == "queued"
    assert record["workspace_path"] == str(external.resolve())
    assert not list(Path(record["task_dir"]).iterdir())
    assert {path.name for path in external.iterdir()} == original.keys()
    assert all((external / name).read_bytes() == body for name, body in original.items())
    assert tasks.run_tool("delegate_task", arguments, **context) == record
    assert counts(store) == (1, 1, 1)


@pytest.mark.parametrize("field, value", [("agents_md", None), ("progress_md", 42)])
def test_existing_directory_still_validates_initialization_argument_types(
    store, tmp_path, field, value,
):
    tasks = V1TaskCoordinator(store)
    with pytest.raises(TaskStoreError, match=f"{field} 必须是字符串"):
        tasks.run_tool(
            "delegate_task",
            {"title": "检查", "description": "工作范围", "message": "开工",
             "repo_path": str(tmp_path), field: value},
            operation_id="bad", workspace=tmp_path, stop_targets=None,
        )
    assert counts(store) == (0, 0, 0)


@pytest.mark.parametrize("existing", [False, True])
def test_new_instruction_and_final_boundary_pick_the_correct_run(store, tmp_path, existing):
    project = tmp_path / "project"
    if existing:
        project.mkdir()
    record = delegate(store, repo_path=project if existing else None)
    run_id, task_id = record["run_id"], record["task_id"]
    queued = store.send_worker_message(task_id, "排队追加", operation_id="queued")
    assert queued["run_id"] == run_id
    start(store, record)
    worker = AgentInbox(store, f"worker:{record['sub_id']}", run_id=run_id)
    earlier = store.send_worker_message(task_id, "补充", operation_id="early")
    assert earlier["run_id"] == run_id
    assert not store.begin_finishing(run_id, "候选")
    messages = worker.pending()
    for message in messages:
        worker.write_history(tmp_path / "worker.jsonl", message)
    worker.claim([message.message_id for message in messages])
    assert store.begin_finishing(run_id, "最终正文")
    late = store.send_worker_message(task_id, "晚到", operation_id="late")
    assert late["run_id"] != run_id
    assert late["status"] == "queued"
    assert late["blocked_by_run_id"] == run_id
    for receipt in (queued, earlier, late, store.get_task(task_id)):
        for key in ("task_id", "sub_id", "task_dir", "workspace_path"):
            assert receipt[key] == record[key]
    assert store.send_worker_message(task_id, "晚到", operation_id="late") == late
    with pytest.raises(TaskStoreError, match="不同参数"):
        store.send_worker_message(task_id, "其他文字", operation_id="late")
    assert store.claim_next_run(generation="other", nonce="other") is None
    with pytest.raises(TaskStoreError, match="停写"):
        store.settle_run(run_id, "completed", stop_confirmed=False)
    result_id = store.settle_run(run_id, "completed", stop_confirmed=True)
    assert store.settle_run(run_id, "completed", stop_confirmed=True) == result_id
    [result] = AgentInbox(store).pending()
    assert result.message_id == result_id
    assert result.run_id == run_id
    assert result.content == {"text": "最终正文", "run_status": "completed"}
    with store._database() as db:
        assert {row[0] for row in db.execute(
            "SELECT state FROM agent_messages WHERE run_id=? AND kind='instruction'", (run_id,),
        )} == {"handled"}
    claimed = store.claim_next_run(generation="other", nonce="other")
    assert claimed["run"]["run_id"] == late["run_id"]


@pytest.mark.parametrize("cancel_queued", [True, False])
def test_stop_captures_original_scope_and_retry_never_touches_next_run(store, cancel_queued):
    record = delegate(store)
    run_id, task_id = record["run_id"], record["task_id"]
    start(store, record)
    worker = AgentInbox(store, f"worker:{record['sub_id']}", run_id=run_id)
    [instruction] = worker.pending()
    worker.write_history(store.db_path.with_suffix(".jsonl"), instruction)
    worker.claim([instruction.message_id])
    assert store.begin_finishing(run_id, "尚未结算的文本")
    old_next = store.send_worker_message(task_id, "早已排队", operation_id="old-next")["run_id"]
    stop = store.request_stop(task_id, cancel_queued=cancel_queued)
    assert stop["status"] == "stopping"
    assert stop["cancelled_run_ids"] == ([old_next] if cancel_queued else [])
    new_next = store.send_worker_message(task_id, "此时再追加", operation_id="new-next")["run_id"]
    assert (new_next != old_next) == cancel_queued
    assert not store.mark_run_started(run_id, nonce="nonce", pid=100)
    with pytest.raises(TaskStoreError, match="不能结算"):
        store.settle_run(run_id, "completed", stop_confirmed=True)
    store.settle_run(run_id, "stopped", stop_confirmed=True, error_summary="确认停写")
    assert store.get_run(run_id)["final_response"] == "尚未结算的文本"
    start(store, {"run_id": new_next}, nonce="new")
    retried = store.request_stop(task_id, target=stop["target"])
    assert retried["run_id"] == run_id
    assert retried["cancelled_run_ids"] == stop["cancelled_run_ids"]
    assert store.get_run(new_next)["status"] == "running"


def test_failed_unread_is_rebound_only_by_a_new_explicit_instruction(store, tmp_path):
    record = delegate(store)
    run_id, task_id = record["run_id"], record["task_id"]
    start(store, record)
    old_inbox = AgentInbox(store, f"worker:{record['sub_id']}", run_id=run_id)
    [first] = old_inbox.pending()
    path = tmp_path / "worker.jsonl"
    first_item = old_inbox.write_history(path, first)
    store.settle_run(run_id, "failed", stop_confirmed=True, error_summary="已确认中断")
    assert store.claim_next_run(generation="other", nonce="other") is None
    new = store.send_worker_message(task_id, "继续", operation_id="continue")
    start(store, new)
    inbox = AgentInbox(store, f"worker:{record['sub_id']}", run_id=new["run_id"])
    first_again, second = inbox.pending()
    assert first_again.message_id == first.message_id
    assert inbox.write_history(path, first_again) == first_item
    assert len(path.read_text().splitlines()) == 1
    assert second.content["text"] == "继续"


def test_same_repo_blocked_queue_does_not_block_other_tasks(store, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    first = delegate(store, "one", repo_path=repo)
    blocked = delegate(store, "two", repo_path=repo)
    start(store, first)
    for index in range(4):
        independent = delegate(store, f"independent-{index}")
        start(store, independent, nonce=f"nonce-{index}")
    extra = delegate(store, "extra")
    assert store.claim_next_run(generation="test", nonce="extra") is None
    assert store.get_run(blocked["run_id"])["status"] == "queued"
    assert store.get_run(extra["run_id"])["status"] == "queued"
    assert store.get_task(first["task_id"])["repo_key"] == str(repo.resolve())


@pytest.mark.parametrize("mode", ["managed", "legacy_active", "legacy_queued", "legacy_git"])
def test_workspace_slots_include_managed_and_legacy_null_rows(store, tmp_path, mode):
    first = delegate(store, "first")
    workspace = Path(first["workspace_path"])
    other = tmp_path / "alias"
    if mode == "legacy_git":
        git(workspace, "init", "-q")
        git(workspace, "-c", "user.name=Fixture", "-c", "user.email=fixture@invalid",
            "commit", "--allow-empty", "-qm", "fixture")
        git(workspace, "worktree", "add", "--detach", str(other))
    else:
        other.symlink_to(workspace, target_is_directory=True)
    if mode != "managed":
        with store._write() as db:
            db.execute("UPDATE tasks SET repo_path=NULL,repo_key=NULL WHERE task_id=?",
                       (first["task_id"],))
        assert store.get_task(first["task_id"])["workspace_path"] == str(workspace)

    second = delegate(store, "second", repo_path=other)
    assert second["workspace_path"] == str(other.resolve())
    assert Path(second["task_dir"]).is_dir() and not list(Path(second["task_dir"]).iterdir())
    if mode == "legacy_queued":
        with store._write() as db:
            db.execute("UPDATE task_runs SET created_at='2000-01-01' WHERE run_id=?",
                       (second["run_id"],))
        first, second = second, first
    start(store, first)
    assert store.queue_reason(second["run_id"]) == "repository_busy"
    independent = delegate(store, "independent")
    start(store, independent)
    assert store.claim_next_run(generation="test", nonce="blocked") is None
    store.request_stop(first["task_id"])
    store.settle_run(first["run_id"], "stopped", stop_confirmed=True, error_summary="夹具已停止")
    start(store, second)


def test_coordinator_data_contract(store, tmp_path):
    coordinator = V1TaskCoordinator(store)
    receipt = coordinator.delegate_task("标题", "长期范围", "首轮", operation_id="a",
                                        workspace=tmp_path)
    assert receipt["status"] == "queued"
    assert not receipt["scheduler_ready"]
    assert coordinator.list_tasks("范围")["tasks"][0]["task_id"] == receipt["task_id"]
    summary = coordinator.get_task(receipt["task_id"], include_recent=True)
    assert summary["queued_run"]["run_id"] == receipt["run_id"]
    assert not summary["progress_available"]
    assert coordinator.stop_task_run(receipt["task_id"])["status"] == "stopped"
    assert coordinator.stop_task_run(receipt["task_id"])["status"] == "not_running"
