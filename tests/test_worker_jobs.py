import time
from types import SimpleNamespace

from palbot.tasks.jobs import COMPLETED_JOB_TTL, ShellJob, ShellJobs


def test_unacknowledged_worker_output_survives_old_ttl(tmp_path, monkeypatch):
    clock = [0.0]
    timers = []

    def timer(delay, callback, *, args):
        return SimpleNamespace(
            start=lambda: timers.append((clock[0] + delay, callback, args)),
        )

    monkeypatch.setattr("palbot.tasks.jobs.threading.Timer", timer)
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
