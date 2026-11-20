import json
import os
import socket
import struct
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from palbot.runtime import Runtime
from palbot.session import load_history
from palbot.tool_context import ToolContext
from palbot.worker_protocol import MAX_FRAME, receive
from tests.test_runtime import turn
from tests.test_worker_loop import _call, launch, setup, wait_for

__all__ = ["setup"]


@pytest.mark.parametrize("frame", [
    struct.pack("!I", MAX_FRAME + 1), struct.pack("!I", 100) + b"{",
])
def test_invalid_protocol_frame(frame):
    left, right = socket.socketpair()
    with left, right:
        left.sendall(frame)
        left.shutdown(socket.SHUT_WR)
        with pytest.raises(ValueError):
            receive(right)


def test_runtime_stop_precedes_blocked_telegram_close(setup, tmp_path):
    tasks, supervisor = setup
    worker, _ = launch(setup, tmp_path, "write")
    counter = worker.task_dir / "counter"
    wait_for(counter.exists)
    runtime = Runtime(None, "fake", tmp_path / "session.jsonl", [], workers=supervisor)
    closing_telegram = threading.Event()
    release = threading.Event()

    def close_entrypoint():
        runtime.stop()
        closing_telegram.set()
        assert release.wait(10)
        runtime.close()

    thread = threading.Thread(target=close_entrypoint)
    thread.start()
    try:
        assert closing_telegram.wait(4)
        assert supervisor.finished.wait(8)
        assert tasks.get_task(worker.task_id)["outcome"] == "interrupted"
        assert thread.is_alive()
    finally:
        release.set()
        thread.join(12)
    assert not thread.is_alive()


@pytest.mark.parametrize("phase", ["registration", "handshake"])
def test_stop_during_worker_start_with_telegram_close_blocked(setup, tmp_path, monkeypatch, phase):
    tasks, supervisor = setup
    receipt = tasks.store.register_task(
        scope="test", intent_id=phase, generation=tasks.generation, title="任务", goal="目标",
    )
    worker = ToolContext(receipt["task_id"], receipt["sub_id"], receipt["run_id"],
                         Path(tasks.get_task(receipt["task_id"])["task_dir"]), "test")
    witness = tmp_path / "model-started"
    entered, resume = threading.Event(), threading.Event()
    closing_telegram, release_telegram = threading.Event(), threading.Event()
    original_write = tasks.store._write

    @contextmanager
    def gated_write():
        starts_here = threading.current_thread().name.startswith("worker-start")
        if not entered.is_set() and starts_here == (phase == "registration"):
            entered.set()
            assert resume.wait(5)
        with original_write() as db:
            yield db

    monkeypatch.setattr(tasks.store, "_write", gated_write)
    runtime = Runtime(None, "fake", tmp_path / "session.jsonl", [], workers=supervisor)

    def close_entrypoint():
        runtime.stop()
        closing_telegram.set()
        assert release_telegram.wait(13)
        runtime.close()

    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="worker-start") as pool:
        start = pool.submit(
            supervisor.start, worker, model="fake", environment=os.environ,
            entrypoint=("-c", "from tests.test_worker_loop import fake_child; fake_child()",
                        "write", str(witness)),
            import_path=os.environ["PYTHONPATH"],
        )
        try:
            assert entered.wait(5)
            close = pool.submit(close_entrypoint)
            assert supervisor.stopping.wait(5)
            resume.set()
            start.result(timeout=5)
            assert closing_telegram.wait(5)
            assert supervisor.finished.wait(8)
            assert not close.done()
            assert not witness.exists() and not (worker.task_dir / "counter").exists()
            with tasks.store._database() as db:
                assert db.execute("SELECT 1 FROM worker_jobs").fetchone() is None
                assert db.execute("SELECT started_at FROM runs").fetchone()[0] is None
            assert tasks.get_task(worker.task_id)["outcome"] == "interrupted"
        finally:
            resume.set()
            release_telegram.set()
        close.result(timeout=5)


def report_files_child():
    from palbot.worker_main import main

    denied = json.loads(sys.argv[1])
    rounds = 0

    def create(**_request):
        nonlocal rounds
        rounds += 1
        if rounds == 1:
            return turn(*[
                call for index, path in enumerate(denied)
                for call in (
                    _call("read_file", f"read-{index}", path=path),
                    _call("report_to_secretary", f"report-{index}", kind="note",
                          text="受保护文件", artifact_refs=[path]),
                )
            ])
        if rounds == 2:
            return turn(_call("report_to_secretary", "checkpoint", kind="note",
                              text="阶段进度", artifact_refs=["result.txt"]))
        return turn(_call("report_to_secretary", "delivery", kind="delivery",
                          text="正式交付", artifact_refs=["result.txt"]))

    main(int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5],
         lambda: SimpleNamespace(responses=SimpleNamespace(create=create)))


def test_report_checks_same_protected_paths_as_worker_file_tools(setup, tmp_path):
    tasks, supervisor = setup
    repo = tmp_path / "repo"
    supervisor.root = repo / "worker-state"
    explicit = repo / "excluded"
    for directory in (supervisor.root, explicit, repo / ".palbot"):
        directory.mkdir(parents=True)
    protected = supervisor.root / "other-worker.jsonl"
    hard_source = explicit / "hardlink-source.txt"
    files = (protected, explicit / "nested.txt", repo / "private.txt", repo / ".palbot" / "x",
             tmp_path / "outside.txt", hard_source)
    for path in files:
        path.write_text("受保护的测试内容")
    (repo / "symbolic").symlink_to(protected)
    (repo / "multi-link").hardlink_to(hard_source)
    (repo / "result.txt").write_text("已冻结的内容")
    denied = [str(protected), "excluded/nested.txt", "private.txt", ".palbot/x",
              "../outside.txt", "symbolic", "multi-link"]
    receipt = tasks.store.register_task(
        scope="test", intent_id="report", generation=tasks.generation, title="任务", goal="目标",
        repo_path=repo,
    )
    worker = ToolContext(
        receipt["task_id"], receipt["sub_id"], receipt["run_id"],
        Path(tasks.get_task(receipt["task_id"])["task_dir"]), "test", repo_path=repo,
        protected_paths=(explicit, repo / "private.txt"),
    )
    supervisor.start(
        worker, model="fake", environment=os.environ,
        entrypoint=("-c", "from tests.test_worker_process import report_files_child;"
                    "report_files_child()", json.dumps(denied)),
        import_path=os.environ["PYTHONPATH"],
    )
    assert supervisor.finished.wait(12), supervisor.snapshot()
    history = load_history(supervisor.root / f"{worker.sub_id}.jsonl")
    outputs = {item["call_id"]: item["output"] for item in history
               if item.get("type") == "function_call_output"}
    for index in range(len(denied)):
        assert "权限拒绝" in outputs[f"call-read-{index}"]
        assert "权限拒绝" in outputs[f"call-report-{index}"] or (
            "成果路径不在本任务" in outputs[f"call-report-{index}"]
        )
    detail = tasks.get_task(worker.task_id)
    saved = tasks.artifacts.report_receipt(worker.task_id, f"{worker.run_id}:call-checkpoint")
    assert saved["checkpoint_id"] and saved["settled"]
    (delivery,) = detail["deliveries"]
    assert detail["last_checkpoint"]["checkpoint_id"] == delivery["delivery_id"]
    assert detail["last_checkpoint"]["text"] == "正式交付"
    (artifact,) = delivery["artifacts"]
    assert tasks.artifacts.unconfirmed_artifacts(worker.task_id) == []
    (repo / "result.txt").write_text("工作文件已改")
    fixed = tasks.artifacts.resolve_delivery_artifact(
        worker.task_id, delivery["delivery_id"], artifact["artifact_id"],
    )
    assert fixed.read_text() == "已冻结的内容"


def test_wrong_nonce_never_gets_execution_permit(setup, tmp_path):
    tasks, supervisor = setup
    fixture = (
        "import os,socket,sys;"
        "from palbot.worker_protocol import send;"
        "send(socket.socket(fileno=int(sys.argv[1])),dict(kind='hello',version=1,"
        "pid=os.getpid(),run_id=sys.argv[3],nonce='wrong'))"
    )
    worker, _ = launch(setup, tmp_path, "bad", entry=("-c", fixture))
    assert supervisor.finished.wait(8)
    assert tasks.get_task(worker.task_id)["outcome"] == "failed"


def test_unknown_old_job_retains_repository_seat(setup, tmp_path, monkeypatch):
    from palbot.task_store import TaskStoreError

    tasks, supervisor = setup
    repo = tmp_path / "repo"
    repo.mkdir()
    old = tasks.store.register_task(
        scope="test", intent_id="old", generation="old", title="旧任务", goal="目标",
        repo_path=repo,
    )
    old_run = old["run_id"]
    with tasks.store._write() as db:
        db.execute("UPDATE runs SET status='running' WHERE run_id=?", (old_run,))
        db.execute(
            "INSERT INTO worker_executions (run_id,nonce,repo_key,revision,stopped)"
            " VALUES (?,?,?,1,1)", (old_run, "fixture", str(repo)),
        )
        db.execute(
            "INSERT INTO worker_jobs (run_id,job_id,call_id,pid,output_path) VALUES (?,?,?,?,?)",
            (old_run, "1", "shell", 123, str(tmp_path / "old.log")),
        )
    observed = []
    monkeypatch.setattr(
        "palbot.worker_runtime.group_alive", lambda pid: observed.append(pid) or True,
    )
    assert supervisor.recover() == [old_run] and observed == [123]
    new = tasks.store.register_task(
        scope="test", intent_id="new", generation=tasks.generation, title="新任务", goal="目标",
        repo_path=repo,
    )
    context = ToolContext(
        new["task_id"], new["sub_id"], new["run_id"],
        Path(tasks.get_task(new["task_id"])["task_dir"]), "test", repo_path=repo,
    )
    with pytest.raises(TaskStoreError, match="未确认停写"):
        supervisor.start(context, model="fake", environment={})
    monkeypatch.setattr("palbot.worker_runtime.group_alive", lambda _pid: False)
    assert supervisor.recover() == []
    assert tasks.get_task(old["task_id"])["outcome"] == "interrupted"


def test_recovery_does_not_queue_or_wait_for_a_stale_approval(setup):
    from palbot.tasks import TaskCoordinator
    from palbot.tool_context import WorkerOperation
    from palbot.worker_runtime import WorkerSupervisor

    tasks, _ = setup
    old = tasks.store.register_task(
        scope="test", intent_id="old", generation=tasks.generation, title="旧任务", goal="目标",
    )
    task_id, run_id = old["task_id"], old["run_id"]
    context = ToolContext(task_id, old["sub_id"], run_id,
                          Path(tasks.get_task(task_id)["task_dir"]), "original")
    with tasks.store._write() as db:
        db.execute("UPDATE runs SET status='running' WHERE run_id=?", (run_id,))
    approval = tasks.approvals.authorize(
        context, "call", WorkerOperation.from_arguments("run_shell", {"command": "true"}), True,
    )
    tasks.approvals.decide(task_id, approval, "once")
    with tasks.store._write() as db:
        db.execute(
            "INSERT INTO worker_executions (run_id,nonce,revision,stopped,approval_id)"
            " VALUES (?, 'old', 1, 1, ?)", (run_id, approval),
        )
    restarted = WorkerSupervisor(TaskCoordinator(tasks.store))
    assert restarted.recover() == []
    assert tasks.get_task(task_id)["status"] == "open"
    assert tasks.get_task(task_id)["outcome"] == "interrupted"
    assert tasks.approvals.get(task_id, approval)["successor_run_id"] is None


@pytest.mark.parametrize("phase", ["file", "signed", "settled"])
def test_reconcile_report_boundaries_without_replaying_model(setup, phase):
    tasks, supervisor = setup
    receipt = tasks.store.register_task(
        scope="test", intent_id=phase, generation=tasks.generation, title="任务", goal="目标",
    )
    task_id, run_id = receipt["task_id"], receipt["run_id"]
    with tasks.store._write() as db:
        db.execute("UPDATE runs SET status='running' WHERE run_id=?", (run_id,))
        db.execute("UPDATE tasks SET status='paused' WHERE task_id=?", (task_id,))
        db.execute(
            "INSERT INTO worker_executions (run_id,nonce,revision,stopped) VALUES (?, ?, 1, 1)",
            (run_id, "fixture"),
        )
    working = Path(tasks.get_task(task_id)["task_dir"])
    working.mkdir(parents=True)
    (working / "report.txt").write_text("已保存")
    artifact = tasks.artifacts.snapshot(
        task_id, run_id, Path("report.txt"), revision=1, creator=receipt["sub_id"],
    )
    if phase != "file":
        tasks.artifacts.commit_run_report(
            task_id, run_id, "report", kind="delivery", text="交付", revision=1,
            artifact_ids=(artifact["artifact_id"],),
        )
    if phase == "settled":
        tasks.artifacts.reconcile_pending_report(task_id, "report", confirm_exit=lambda *_: True)
    assert supervisor.reconcile(run_id)
    assert supervisor.reconcile(run_id)
    detail = tasks.get_task(task_id)
    assert detail["status"] == "paused"
    if phase == "file":
        assert detail["outcome"] == "interrupted"
        assert detail["unconfirmed_artifacts"]
        assert tasks.messages.pending("secretary") == []
    else:
        assert detail["outcome"] == "reported_delivery"
        assert len(detail["deliveries"]) == 1
        assert len(tasks.messages.pending("secretary")) == 1


def test_parent_abrupt_exit_disconnects_worker_and_stops_its_job(tmp_path):
    import subprocess
    import sys

    script = """
import os
import sys
from pathlib import Path
from palbot.task_store import TaskStore
from palbot.tasks import TaskCoordinator
from palbot.worker_runtime import WorkerSupervisor
from tests.test_worker_loop import launch, wait_for

root = Path(sys.argv[1])
tasks = TaskCoordinator(TaskStore(root / "store.sqlite", root / "tasks"))
supervisor = WorkerSupervisor(tasks)
worker, _ = launch((tasks, supervisor), root, "write")
counter = worker.task_dir / "counter"
wait_for(counter.exists)
(root / "counter-path").write_text(str(counter))
os._exit(39)
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path)],
        capture_output=True, timeout=12, check=False,
    )
    assert result.returncode == 39, result.stderr
    from pathlib import Path

    counter = Path((tmp_path / "counter-path").read_text())
    from contextlib import closing

    from palbot.task_store import TaskStore
    from palbot.tasks import TaskCoordinator
    from palbot.worker_runtime import WorkerSupervisor

    with closing(TaskStore(tmp_path / "store.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        supervisor = WorkerSupervisor(tasks)
        with store._database() as db:
            (run_id,) = db.execute("SELECT run_id FROM worker_executions").fetchone()
        wait_for(lambda: supervisor.reconcile(run_id))
        before = counter.read_bytes()
        threading.Event().wait(0.15)
        assert counter.read_bytes() == before
