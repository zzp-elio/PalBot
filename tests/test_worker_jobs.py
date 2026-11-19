import time
from types import SimpleNamespace

from palbot.jobs import COMPLETED_JOB_TTL, ShellJob, ShellJobs
from palbot.worker_shell import group_alive
from tests.test_worker_loop import launch, setup, wait_for

__all__ = ["setup"]


def test_background_result_is_handed_back_to_original_run(setup, tmp_path):
    tasks, supervisor = setup
    worker, _ = launch(setup, tmp_path, "shell")
    assert supervisor.finished.wait(12), supervisor.snapshot()
    assert tasks.get_task(worker.task_id)["outcome"] == "reported_delivery"
    with tasks.store._database() as db:
        result = db.execute("SELECT * FROM worker_jobs WHERE run_id=?", (worker.run_id,)).fetchone()
    assert result["stopped"] and "job-output" in result["summary"]
    assert (supervisor.root / worker.run_id / "1.log").read_text() == "job-output"
    receipt = tasks.messages.receipt(f"{worker.run_id}:job:1")
    assert receipt["run_id"] == worker.run_id and receipt["accepted_at"]


def test_unacknowledged_worker_output_survives_old_ttl(tmp_path, monkeypatch):
    clock = [0.0]
    timers = []

    def timer(delay, callback, *, args):
        return SimpleNamespace(
            start=lambda: timers.append((clock[0] + delay, callback, args)),
        )

    monkeypatch.setattr("palbot.jobs.threading.Timer", timer)
    jobs = ShellJobs(lambda _notice: None)
    worker_output, secretary_output = tmp_path / "worker.log", tmp_path / "secretary.log"
    for output in (worker_output, secretary_output):
        output.write_text("结果")
    for name, output, lease in (
        ("worker", worker_output, SimpleNamespace()),
        ("secretary", secretary_output, None),
    ):
        job = ShellJob(name, "fake", None, output, tmp_path, lambda path: path.read_text(),
                       time.monotonic(), lease=lease)
        jobs._finish(job, 0)
    clock[0] += COMPLETED_JOB_TTL + 1
    for deadline, callback, args in timers:
        if clock[0] >= deadline:
            callback(*args)
    assert not secretary_output.exists()
    assert worker_output.read_text() == "结果"


def test_pause_keeps_job_controls_for_cooperative_cleanup(setup, tmp_path):
    tasks, supervisor = setup
    worker, _ = launch(setup, tmp_path, "pause")
    counter = worker.task_dir / "counter"
    wait_for(counter.exists)
    supervisor.pause(worker)
    assert supervisor.finished.wait(12), supervisor.snapshot()
    detail = tasks.get_task(worker.task_id)
    assert detail["outcome"] == "stopped" and detail["status"] == "paused"
    saved = counter.read_bytes()
    time.sleep(0.15)
    assert counter.read_bytes() == saved


def test_pause_while_report_is_pending_allows_job_cleanup(setup, tmp_path):
    tasks, supervisor = setup
    worker, _ = launch(setup, tmp_path, "pause_after_delivery")
    counter = worker.task_dir / "counter"
    wait_for(lambda: counter.exists() and supervisor.snapshot()["stage"] == "waiting_jobs")
    assert tasks.artifacts.pending_reports()
    supervisor.pause(worker)
    assert supervisor.finished.wait(12), supervisor.snapshot()
    detail = tasks.get_task(worker.task_id)
    assert detail["outcome"] == "reported_delivery" and detail["status"] == "paused"
    assert len(detail["deliveries"]) == 1
    assert detail["last_checkpoint"]["text"] == "已收尾"
    assert supervisor.job_results(worker.run_id)[0]["stopped"]


def test_force_stops_group_after_command_leader_exits(setup, tmp_path):
    tasks, supervisor = setup
    worker, _ = launch(setup, tmp_path, "write")
    counter = worker.task_dir / "counter"
    wait_for(counter.exists)
    assert supervisor.snapshot()["stage"] in ("request", "tool", "waiting_jobs")
    supervisor.force_stop(worker.run_id)
    assert supervisor.finished.wait(12), supervisor.snapshot()
    assert tasks.get_task(worker.task_id)["outcome"] == "interrupted"
    with tasks.store._database() as db:
        row = db.execute("SELECT pid,stopped FROM worker_jobs").fetchone()
    assert row["stopped"] and not group_alive(row["pid"])
    saved = counter.read_bytes()
    time.sleep(0.15)
    assert counter.read_bytes() == saved


def test_approval_before_exit_queues_once_and_returns_old_job_result(setup, tmp_path):
    import os
    from dataclasses import replace

    tasks, supervisor = setup
    worker, _ = launch(setup, tmp_path, "approval_setup")
    wait_for(lambda: (tmp_path / "approval_setup.txt").exists()
             and (tmp_path / "approval_setup.txt").read_text().endswith(":2"))
    supervisor.update_policy(worker.run_id, revision="stricter", mode="manual")
    (tmp_path / "approval-ready").touch()
    wait_for(lambda: supervisor.snapshot()["stage"] == "waiting_jobs")
    with tasks.store._database() as db:
        pending = db.execute("SELECT request_id FROM worker_approvals").fetchone()
    if pending is None:
        raise AssertionError("假执行未提出审批")
    request_id = pending[0]
    tasks.approvals.decide(worker.task_id, request_id, "once")
    assert supervisor.finished.wait(12), supervisor.snapshot()
    approval = tasks.approvals.get(worker.task_id, request_id)
    successor = approval["successor_run_id"]
    assert successor and tasks.approvals.decide(worker.task_id, request_id, "once") == successor
    with tasks.store._database() as db:
        assert db.execute("SELECT COUNT(*) FROM runs WHERE task_id=?",
                          (worker.task_id,)).fetchone()[0] == 2
        result = db.execute("SELECT summary FROM worker_jobs WHERE run_id=?",
                            (worker.run_id,)).fetchone()[0]
    assert "setup" in result
    supervisor.start(
        replace(worker, run_id=successor, permission_mode="manual", policy_revision="stricter"),
        model="fake", environment=os.environ, approval_id=request_id,
        entrypoint=("-c", "from tests.test_worker_loop import fake_child; fake_child()",
                    "normal", str(tmp_path / "successor")),
        import_path=os.pathsep.join([os.getcwd(), os.environ["PYTHONPATH"]]),
    )
    assert supervisor.finished.wait(12), supervisor.snapshot()
    assert (worker.task_dir / "approved").read_text() == "approved value"
    assert tasks.approvals.get(worker.task_id, request_id)["consumed_at"]
