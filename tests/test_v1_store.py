import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

from palbot.core.agent import run_tool
from palbot.tasks import task_store
from palbot.tasks.coordinator import V1TaskCoordinator
from palbot.tasks.task_messages import AgentInbox, record_cron_due, record_subagent_result
from palbot.tasks.task_schema import V1_SCHEMA, V1_SCHEMA_V10, V1_SCHEMA_V11, V1_SCHEMA_V12
from palbot.tasks.task_store import TaskStoreError, V1TaskStore
from palbot.tooling.tool_context import JobOwner
from tests.test_task_scheduler import git


@pytest.fixture
def store(tmp_path):
    with_store = V1TaskStore(tmp_path / "v1.sqlite", tmp_path / "tasks")
    try:
        yield with_store
    finally:
        with_store.close()


def delegate(store, operation_id="first", *, title="调研", repo_path=None):
    documents = (
        {"agents_md": "记录证据", "progress_md": "尚未开工", "task_md": "核对三份资料"}
        if repo_path is None else {}
    )
    return store.delegate(operation_id=operation_id, title=title, description="长期范围",
                          message="首轮工作", repo_path=repo_path, **documents)


def counts(store):
    with store._database() as db:
        return tuple(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                     for table in ("tasks", "task_runs", "agent_messages"))


def invoke(coordinator, name, *, operation_id="one", **arguments):
    item = SimpleNamespace(
        name=name, call_id=operation_id, arguments=json.dumps(arguments, ensure_ascii=False),
    )
    return run_tool(item, jobs=None, tasks=coordinator, operation_id=operation_id)


def start(store, receipt, nonce="nonce"):
    claimed = store.claim_next_run(generation="test", nonce=nonce)
    assert claimed["run"]["run_id"] == receipt["run_id"]
    assert store.mark_run_started(receipt["run_id"], nonce=nonce, pid=100)


@pytest.mark.parametrize("status", ["queued", "starting", "running", "failed"])
def test_update_task_is_immediately_visible_without_delivering_an_instruction(store, status):
    record = delegate(store)
    task_id, run_id = record["task_id"], record["run_id"]
    if status == "starting":
        store.claim_next_run(generation="test", nonce="start")
    if status in ("running", "failed"):
        start(store, record)
    if status == "failed":
        store.settle_run(run_id, "failed", stop_confirmed=True, error_summary="fixture")
    tasks = V1TaskCoordinator(store)
    tasks.dispatch = SimpleNamespace(wake=Event())
    secretary = AgentInbox(store)
    worker = AgentInbox(store, f"worker:{record['sub_id']}", run_id=run_id)
    def inbox_and_run():
        with store._database() as db:
            instructions = db.execute(
                "SELECT * FROM agent_messages WHERE kind='instruction' AND task_id=?", (task_id,),
            ).fetchall()
        return secretary.pending(), [dict(row) for row in instructions], store.get_run(run_id)

    before = inbox_and_run()
    pending_worker = worker.pending() if status == "running" else None
    assert before[2]["status"] == status

    def update(key, **fields):
        return json.loads(invoke(tasks, "update_task", operation_id=key, task_id=task_id, **fields))

    assert update("rename", title="  新名\r\n") == {
        "task_id": task_id, "title": "  新名\r\n", "description": "长期范围",
    }
    assert tasks.list_tasks("新名")["tasks"][0]["title"] == "  新名\r\n"
    assert not tasks.list_tasks("调研")["tasks"]
    assert update("scope", description="  新范围\r\n")["title"] == "  新名\r\n"
    assert tasks.list_tasks("新范围")["tasks"][0]["task_id"] == task_id
    final = update("both", title="最终标题", description="最终说明")
    assert update("rename", title="  新名\r\n") == final
    assert "同一消息标识已用于不同参数" in invoke(
        tasks, "update_task", operation_id="rename", task_id=task_id, title="冲突",
    )
    current = store.get_task(task_id)
    assert {key: current[key] for key in final} == final
    assert current["workspace_path"] == record["workspace_path"]
    assert inbox_and_run() == before
    if status == "running":
        assert worker.pending() == pending_worker
    assert not tasks.dispatch.wake.is_set()
    with store._database() as db:
        assert [(row["kind"], row["state"]) for row in db.execute(
            "SELECT kind,state FROM agent_messages WHERE kind='control'",
        )] == [("control", "handled")] * 3


@pytest.mark.parametrize("changes, error", [
    ({}, "本次未修改任何任务"), ({"title": ""}, "本次未修改任何任务"),
    ({"title": "可用", "description": " \r\n"}, "本次未修改任何任务"),
    ({"title": None}, "title 必须是字符串"), ({"description": 1}, "description 必须是字符串"),
    ({"task_id": " "}, "task_id 必须是非空文字"), ({"task_id": 2}, "task_id 必须是非空文字"),
    ({"task_id": "absent", "title": "可用"}, "找不到该任务"),
    ({"title": "可用", "repo_path": "/example"}, "repo_path"),
])
def test_bad_update_preserves_all_existing_rows(store, changes, error):
    record = delegate(store)
    task_id = record["task_id"]
    before = store.get_task(task_id)
    tasks = V1TaskCoordinator(store)
    tasks.dispatch = SimpleNamespace(wake=Event())
    assert error in invoke(tasks, "update_task", **({"task_id": task_id} | changes))
    assert store.get_task(task_id) == before and counts(store) == (1, 1, 1)
    assert not tasks.dispatch.wake.is_set()


def test_new_schema_is_exact_and_reopens(store):
    with store._database() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 13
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


def test_v11_to_v13_keeps_all_message_fields_and_unused_sequence_ids(tmp_path):
    path = tmp_path / "v11.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript(V1_SCHEMA_V11)
        db.execute("PRAGMA user_version=11")
        db.execute(
            "INSERT INTO tasks(task_id,sub_id,title,description,task_dir) VALUES(?,?,?,?,?)",
            ("task", "sub", "旧任务", "旧说明", str(tmp_path / "old")),
        )
        db.execute("INSERT INTO task_runs(run_id,task_id,status) VALUES('run','task','queued')")
        db.execute(
            "INSERT INTO agent_messages(message_id,dedupe_key,sender_id,recipient_id,kind,content,"
            "source_meta,task_id,run_id,state,created_at,history_written_time_at,error_summary)"
            " VALUES(7,'old','secretary','worker:sub','instruction',?,?,'task','run','handled',"
            " '2026-11-01','2026-11-02','保留备注')",
            ('{"text":"原文"}', '{"operation":"delegate"}'),
        )
        db.execute(
            "INSERT INTO agent_messages(dedupe_key,sender_id,recipient_id,kind,content,state)"
            " VALUES('inbox','user','secretary','user_input',?,'pending')", ('{"text":"旧输入"}',),
        )
        db.execute("UPDATE sqlite_sequence SET seq=42 WHERE name='agent_messages'")
        old = db.execute("SELECT * FROM agent_messages ORDER BY message_id").fetchall()
    store = V1TaskStore(path, tmp_path / "tasks")
    try:
        with store._database() as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == 13
            assert [tuple(row) for row in db.execute(
                "SELECT * FROM agent_messages ORDER BY message_id",
            )] == old
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
        claimed = store.claim_next_run(generation="fixture", nonce="migration")
        assert claimed["run"]["run_id"] == "run"
        assert store.mark_run_started("run", nonce="migration", pid=100)
        started = AgentInbox(store).pending()[-1]
        assert started.kind == "run_started" and started.message_id == 43
        with store._write() as db:
            assert record_subagent_result(db, "secretary-short", "completed", "秘书结果") == 44
            assert record_subagent_result(
                db, "worker-short", "failed", "工人失败", parent=JobOwner("task", "sub", "run"),
            ) == 45
            assert record_cron_due(db, "cron-fixture", "2026-11-26T08:00:00+08:00", "提醒") == 46
            with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
                db.execute(
                    "INSERT INTO agent_messages"
                    " (dedupe_key,sender_id,recipient_id,kind,content,state)"
                    " VALUES('bad','worker:sub','secretary','run_started','{}','pending')",
                )
        secretary_result, cron = AgentInbox(store).pending()[-2:]
        assert secretary_result.content["text"] == "秘书结果"
        assert cron.kind == "cron_due" and cron.content["text"].endswith("提醒")
        worker = AgentInbox(store, "worker:sub", run_id="run")
        assert worker.pending()[-1].content["text"] == "工人失败"
    finally:
        store.close()
    reopened = V1TaskStore(path, tmp_path / "tasks")
    reopened.close()


@pytest.mark.parametrize(("version", "schema"), [(11, V1_SCHEMA_V11), (12, V1_SCHEMA_V12)])
def test_corrupt_structure_is_rejected_before_migration(tmp_path, version, schema):
    path = tmp_path / "bad.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript(schema)
        db.execute("DROP INDEX messages_by_run")
        db.execute(f"PRAGMA user_version={version}")
    original = path.read_bytes()
    with pytest.raises(TaskStoreError, match="结构"):
        V1TaskStore(path, tmp_path / "tasks")
    assert path.read_bytes() == original


def test_unsupported_v10_is_rejected_without_rewrite(tmp_path):
    path = tmp_path / "v10.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript(V1_SCHEMA_V10)
        db.execute("PRAGMA user_version=10")
    original = path.read_bytes()
    with pytest.raises(TaskStoreError, match="版本：10"):
        V1TaskStore(path, tmp_path / "tasks")
    assert path.read_bytes() == original


def test_second_migration_failure_rolls_back_v11_to_v12(tmp_path, monkeypatch):
    path = tmp_path / "v11.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript(V1_SCHEMA_V11)
        db.execute("PRAGMA user_version=11")
    original = path.read_bytes()
    check_schema = V1TaskStore._check_schema
    steps = []

    def fail_v13_check(self, db, schema):
        check_schema(self, db, schema)
        version = db.execute("PRAGMA user_version").fetchone()[0]
        steps.append((version, schema))
        if schema == V1_SCHEMA:
            raise TaskStoreError("第二步模拟失败")

    monkeypatch.setattr(V1TaskStore, "_check_schema", fail_v13_check)
    with pytest.raises(TaskStoreError, match="第二步模拟失败"):
        V1TaskStore(path, tmp_path / "tasks")
    assert steps == [
        (11, V1_SCHEMA_V11), (11, V1_SCHEMA_V12),
        (12, V1_SCHEMA_V12), (12, V1_SCHEMA),
    ]
    assert path.read_bytes() == original


@pytest.mark.parametrize("terminal, enter_running", [
    ("failed", False), ("stopped", False), ("failed", True), ("stopped", True), ("completed", True),
])
def test_run_started_only_on_running_and_separate_from_terminal(
    store, tmp_path, terminal, enter_running,
):
    receipt = delegate(store)
    run_id, task_id = receipt["run_id"], receipt["task_id"]
    store.claim_next_run(generation="fixture", nonce="hello")
    inbox = AgentInbox(store)
    assert store.get_run(run_id)["status"] == "starting" and not inbox.pending()
    if enter_running:
        assert store.mark_run_started(run_id, nonce="hello", pid=100)
        assert not store.mark_run_started(run_id, nonce="hello", pid=100)
        [event] = inbox.pending()
        assert (event.kind, event.dedupe_key, event.task_id, event.run_id, event.sender_id) == (
            "run_started", f"run:{run_id}:started", task_id, run_id, f"worker:{receipt['sub_id']}",
        )
        assert event.content == {"text": "任务「调研」的班次已开工。", "run_status": "running"}
        item = event.history_item()
        assert item["input_source"] != "user" and "<task-notification>" in item["content"]
        assert run_id in item["content"] and "状态 running" in item["content"]
    if terminal == "stopped":
        assert store.request_stop(task_id)["status"] == "stopping"
        assert not store.mark_run_started(run_id, nonce="hello", pid=100)
    if terminal == "completed":
        worker = AgentInbox(store, f"worker:{receipt['sub_id']}", run_id=run_id)
        [instruction] = worker.pending()
        worker.write_history(tmp_path / "worker.jsonl", instruction)
        worker.claim([instruction.message_id])
        assert store.begin_finishing(run_id, "完成")
    error = None if terminal == "completed" else "夹具结算"
    result = store.settle_run(run_id, terminal, stop_confirmed=True, error_summary=error)
    assert store.settle_run(run_id, terminal, stop_confirmed=True, error_summary=error) == result
    events = inbox.pending()
    assert [event.kind for event in events] == (["run_started"] if enter_running else []) + [
        "run_result",
    ]
    assert events[-1].dedupe_key == f"run:{run_id}:terminal"


@pytest.mark.parametrize("return_state", ["queued", "starting", "running"])
def test_tool_receipts_refresh_status_after_schedule_race(store, tmp_path, return_state):
    tasks = V1TaskCoordinator(store)
    arguments = dict(title="开工", description="目标", message="先做", repo_path=str(tmp_path))

    def queue_reason(run_id):
        if store.get_run(run_id)["status"] == "queued" and return_state != "queued":
            store.claim_next_run(generation="fixture", nonce="race")
            if return_state == "running":
                assert store.mark_run_started(run_id, nonce="race", pid=100)
        # 模拟更早采集的队列原因，即使诊断先过时，回执状态仍要如实。
        return "capacity"

    tasks.dispatch = SimpleNamespace(
        wake=Event(), queue_reason=queue_reason, notify_input=lambda _: None,
    )
    result = json.loads(invoke(tasks, "delegate_task", **arguments))
    assert result["status"] == return_state
    assert ("queue_reason" in result) == (return_state == "queued")
    assert json.loads(invoke(tasks, "delegate_task", **arguments)) == result
    if return_state == "running":
        sent = json.loads(invoke(
            tasks, "send_worker_message", operation_id="send", task_id=result["task_id"],
            message="补充要求",
        ))
        assert sent["run_id"] == result["run_id"] and sent["status"] == "running"
        assert "queue_reason" not in sent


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


@pytest.mark.parametrize("repo", [{}, {"repo_path": ""}, {"repo_path": " \t\n"}])
def test_delegate_keeps_exact_bodies_and_never_initializes_again(store, repo):
    coordinator = V1TaskCoordinator(store)
    wake = Event()
    fields = dict(title="题目", description="长期范围", message="  先读取首卡\r\n",
                  agents_md="  长期约定\r\n", progress_md="\r\n当前进度  \r\n",
                  task_md="  首卡原文，不是 YAML\r\n  ")

    def wake_after_commit():
        with store._database() as db:
            row = db.execute("SELECT * FROM agent_messages").fetchone()
        assert counts(store) == (1, 1, 1)
        info = store.get_task(row["task_id"])
        files = info["initial_documents"]
        for key, field in (("agents_path", "agents_md"), ("progress_path", "progress_md"),
                           ("first_task_path", "task_md")):
            assert Path(files[key]).read_bytes() == fields[field].encode()
        assert json.loads(row["content"]) == {"text": fields["message"]}
        assert json.loads(row["source_meta"]) == {
            "operation": "delegate", "requested_repo_path": None,
            **{field: fields[field] for field in ("agents_md", "progress_md", "task_md")},
        }
        wake.set()

    coordinator.dispatch = SimpleNamespace(
        wake=SimpleNamespace(set=wake_after_commit), queue_reason=store.queue_reason,
    )
    first = json.loads(invoke(coordinator, "delegate_task", **fields, **repo))
    folder = Path(first["task_dir"])
    card = folder / "docs/tasks/task-001.md"
    assert first["workspace_path"] == str(folder) and folder.is_absolute()
    assert first["status"] == "queued" and first["scheduler_ready"] and wake.is_set()
    assert first["initial_documents"] == {
        "agents_path": str(folder / "AGENTS.md"),
        "progress_path": str(folder / "PROGRESS.md"),
        "first_task_path": str(card),
    }
    assert first["queue_reason"] is None and "acknowledgement" not in first
    assert first["blocked_by_run_id"] is None and first["blocked_by_status"] is None

    (folder / "AGENTS.md").write_text("秘书已修改")
    card.write_text("Worker 已修改")
    (folder / "PROGRESS.md").unlink()
    reopened = V1TaskStore(store.db_path, store.task_root)
    try:
        tasks = V1TaskCoordinator(reopened)
        summary = json.loads(invoke(tasks, "get_task", task_id=first["task_id"]))
        assert summary["workspace_path"] == str(folder)
        assert summary["queued_run"]["run_id"] == first["run_id"]
        assert summary["initial_documents"] == first["initial_documents"]
        for repeat in ({}, {"repo_path": ""}, {"repo_path": " \t\n"}):
            replay = json.loads(invoke(tasks, "delegate_task", **fields, **repeat))
            assert not replay["scheduler_ready"] and replay["acknowledgement"]
            assert all(replay[key] == first[key] for key in (
                "task_id", "run_id", "sub_id", "message_id", "status", "initial_documents",
            ))
        conflict = invoke(tasks, "delegate_task", **(fields | {"task_md": "另一份首卡"}))
        assert "同一操作标识已用于不同参数" in conflict
        assert counts(store) == (1, 1, 1) and list(store.task_root.iterdir()) == [folder]
        sent = tasks.send_worker_message(first["task_id"], "继续", operation_id="continue")
        for field in ("task_dir", "workspace_path", "sub_id"):
            assert sent[field] == first[field]
        assert card.read_text() == "Worker 已修改"
        assert (folder / "AGENTS.md").read_text() == "秘书已修改"
        assert not (folder / "PROGRESS.md").exists()
    finally:
        reopened.close()


@pytest.mark.parametrize("legacy_documents", [{}, {"agents_md": "旧约定", "progress_md": ""}])
def test_pre_091_delegate_replays_without_backfill(store, legacy_documents):
    coordinator = V1TaskCoordinator(store)
    first = delegate(store, "one")
    meta = {"operation": "delegate", "requested_repo_path": None, **legacy_documents}
    with store._write() as db:
        db.execute("UPDATE agent_messages SET source_meta=? WHERE message_id=?",
                   (json.dumps(meta, ensure_ascii=False, sort_keys=True), first["message_id"]))
    files = first["initial_documents"]
    Path(files["agents_path"]).write_text("Worker 更新后的约定")
    Path(files["progress_path"]).unlink()
    Path(files["first_task_path"]).write_text("旧版写入启动消息后，Worker 编辑的首卡")
    replay = json.loads(invoke(
        coordinator, "delegate_task", title="调研", description="长期范围",
        message="首轮工作", **legacy_documents,
    ))
    assert replay["task_id"] == first["task_id"] and replay["run_id"] == first["run_id"]
    assert replay["initial_documents"] == files and counts(store) == (1, 1, 1)
    assert Path(files["agents_path"]).read_text() == "Worker 更新后的约定"
    assert not Path(files["progress_path"]).exists()
    assert "Worker 编辑" in Path(files["first_task_path"]).read_text()
    with store._write() as db:
        db.execute("UPDATE agent_messages SET source_meta=? WHERE message_id=?",
                   ('{"operation":"delegate"}', first["message_id"]))
    brief = json.loads(invoke(coordinator, "get_task", task_id=first["task_id"]))
    assert brief["workspace_path"] == first["workspace_path"] and brief["initial_documents"] == {}


def test_directory_write_failure_is_visible_without_queue_or_overwrite(store, monkeypatch):
    real_open = Path.open
    tasks = V1TaskCoordinator(store)
    tasks.dispatch = SimpleNamespace(wake=Event())
    fields = dict(title="检查", description="检查写入失败", message="开工",
                  agents_md="工作约定", progress_md="待开始", task_md="检查目录")

    def deny_progress(path, *args, **kwargs):
        if path.name == "PROGRESS.md":
            assert counts(store) == (0, 0, 0)
            raise OSError("模拟写入失败")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", deny_progress)
    assert "模拟写入失败" in invoke(tasks, "delegate_task", **fields)
    assert counts(store) == (0, 0, 0) and not list(store.task_root.iterdir())
    assert not tasks.dispatch.wake.is_set()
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
def test_existing_directory_preserves_files_without_initializing(
    store, tmp_path, custom_docs, monkeypatch,
):
    external = tmp_path / "existing"
    external.mkdir()
    original = {
        "AGENTS.md": b"custom rules\r\n", "PROGRESS.md": b"custom progress\n",
        "docs/tasks/task-001.md": b"user card\r\n",
    } if custom_docs else {}
    for name, body in original.items():
        path = external / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    monkeypatch.setattr("palbot.tooling.tools._WORKSPACE", tmp_path)
    tasks = V1TaskCoordinator(store)
    arguments = dict(title="检查", description="工作范围", message="开工要求", repo_path="existing")
    record = json.loads(invoke(tasks, "delegate_task", **arguments))
    assert record["status"] == "queued"
    assert record["workspace_path"] == str(external.resolve())
    assert record["initial_documents"] == {}
    info = json.loads(invoke(tasks, "get_task", task_id=record["task_id"]))
    assert info["initial_documents"] == {} and info["workspace_path"] == record["workspace_path"]
    assert not list(Path(record["task_dir"]).iterdir())
    assert {str(path.relative_to(external)) for path in external.rglob("*") if path.is_file()} == (
        original.keys()
    )
    assert all((external / name).read_bytes() == body for name, body in original.items())
    assert json.loads(invoke(tasks, "delegate_task", **arguments)) == record
    assert counts(store) == (1, 1, 1)
    external.rename(tmp_path / "moved")
    assert json.loads(invoke(tasks, "delegate_task", **arguments)) == record


@pytest.mark.parametrize("fields", [
    ("agents_md",), ("progress_md",), ("task_md",), ("progress_md", "task_md"),
    ("agents_md", "progress_md", "task_md"),
])
@pytest.mark.parametrize("body", ["", " \t\n", "实际正文"])
def test_existing_directory_rejects_present_initialization_fields(
    store, tmp_path, fields, body,
):
    external = tmp_path / "existing"
    external.mkdir()
    (external / "AGENTS.md").write_bytes(b"user original\r\n")
    tasks = V1TaskCoordinator(store)
    tasks.dispatch = SimpleNamespace(wake=Event())
    error = invoke(
        tasks, "delegate_task", title="检查", description="工作范围", message="开工",
        repo_path=str(external), **dict.fromkeys(fields, body),
    )
    assert "已有目录只需启动 prompt（message）" in error and "请省略" in error
    assert {key for key in ("agents_md", "progress_md", "task_md") if key in error} == set(fields)
    assert "本次未创建任务、未新增排队，也未写入用户目录" in error
    assert {path.name for path in external.iterdir()} == {"AGENTS.md"}
    assert (external / "AGENTS.md").read_bytes() == b"user original\r\n"
    assert counts(store) == (0, 0, 0) and not store.task_root.exists()
    assert not tasks.dispatch.wake.is_set()


@pytest.mark.parametrize("missing, blank", [
    (("task_md",), ("agents_md", "progress_md")),  # 截图复现
    (("agents_md",), ()), (("progress_md",), ()), (("task_md",), ()), (("message",), ()),
    (("agents_md", "task_md"), ("message",)),
    (("agents_md", "progress_md", "task_md", "message"), ()),
    ((), ("agents_md",)), ((), ("progress_md",)), ((), ("task_md",)),
    ((), ("agents_md", "progress_md", "task_md", "message")),
    ((), ("message",)),
])
def test_new_directory_reports_all_missing_materials_before_wake(store, missing, blank):
    tasks = V1TaskCoordinator(store)
    tasks.dispatch = SimpleNamespace(wake=Event())
    names = {"agents_md": "AGENTS.md：工作约定", "progress_md": "PROGRESS.md：初始进度",
             "task_md": "docs/tasks/task-001.md：首卡", "message": "启动 prompt"}
    arguments = dict(title="检查", description="工作范围", repo_path="")
    arguments.update({key: " \t\r\n" if key in blank else "非空正文"
                      for key in names if key not in missing})
    if missing == ("task_md",) and blank:
        arguments.update(agents_md="", progress_md="")
    error = invoke(tasks, "delegate_task", **arguments)
    assert "新环境启动材料不完整" in error
    assert {key for key in names if f"{key}（{names[key]}）" in error} == set(missing + blank)
    assert "请补齐非空正文后重新调用 delegate_task。本次未创建任务、未新增排队" in error
    assert counts(store) == (0, 0, 0) and not store.task_root.exists()
    assert not tasks.dispatch.wake.is_set()


@pytest.mark.parametrize("field, value, error", [
    ("agents_md", None, "agents_md 必须是字符串"),
    ("progress_md", 42, "progress_md 必须是字符串"),
    ("task_md", None, "task_md 必须是字符串"),
    ("task_md", [], "task_md 必须是字符串"),
    ("repo_path", None, "repo_path 必须是字符串"),
    ("repo_path", {}, "repo_path 必须是字符串"),
    ("repo_path", "bad\0path", "repo_path 必须是合法的目录路径"),
    ("message", None, "message 必须是非空文字"),
    ("message", "", "message 必须是非空启动 prompt"),
    ("title", "", "title 和 description 必须是非空文字"),
    ("description", 42, "title 和 description 必须是非空文字"),
])
def test_delegate_preserves_rejection_of_bad_types_and_fields(store, tmp_path, field, value, error):
    tasks = V1TaskCoordinator(store)
    tasks.dispatch = SimpleNamespace(wake=Event())
    arguments = dict(title="检查", description="工作范围", message="开工要求",
                     repo_path=str(tmp_path))
    assert error in invoke(tasks, "delegate_task", **(arguments | {field: value}))
    assert counts(store) == (0, 0, 0) and not store.task_root.exists()
    assert not tasks.dispatch.wake.is_set()


def test_nonempty_bad_repo_is_never_replaced_with_a_new_directory(store, tmp_path, monkeypatch):
    tasks = V1TaskCoordinator(store)
    tasks.dispatch = SimpleNamespace(wake=Event())
    file = tmp_path / "not-a-directory"
    file.write_text("原文")
    inaccessible = tmp_path / "inaccessible"
    inaccessible.mkdir()
    monkeypatch.setattr(task_store.os, "access", lambda path, mode: False)
    for path in (file, tmp_path / "does-not-exist", inaccessible):
        error = invoke(tasks, "delegate_task", title="检查", description="范围", message="开工",
                       repo_path=str(path))
        assert "工作目录" in error and str(path) in error
    assert file.read_text() == "原文"
    assert counts(store) == (0, 0, 0) and not store.task_root.exists()
    assert not tasks.dispatch.wake.is_set()


@pytest.mark.parametrize("message", [{}, {"message": " \t\n"}])
def test_existing_workspace_also_requires_nonblank_startup_message(store, tmp_path, message):
    tasks = V1TaskCoordinator(store)
    tasks.dispatch = SimpleNamespace(wake=Event())
    error = invoke(tasks, "delegate_task", title="检查", description="范围",
                   repo_path=str(tmp_path), **message)
    assert "message 必须是非空启动 prompt" in error
    assert counts(store) == (0, 0, 0) and not store.task_root.exists()
    assert not tasks.dispatch.wake.is_set()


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
    started, result = AgentInbox(store).pending()
    assert started.kind == "run_started" and started.run_id == run_id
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
                                        workspace=tmp_path, agents_md="工作约定",
                                        progress_md="待执行", task_md="核对材料与验收")
    assert receipt["status"] == "queued"
    assert not receipt["scheduler_ready"]
    assert coordinator.list_tasks("范围")["tasks"][0]["task_id"] == receipt["task_id"]
    summary = coordinator.get_task(receipt["task_id"], include_recent=True)
    assert summary["queued_run"]["run_id"] == receipt["run_id"]
    assert not summary["progress_available"]
    assert coordinator.stop_task_run(receipt["task_id"])["status"] == "stopped"
    assert coordinator.stop_task_run(receipt["task_id"])["status"] == "not_running"
