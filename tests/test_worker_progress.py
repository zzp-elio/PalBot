"""用真实临时 Worker 和 Shell 核对只读现场、归属与有界预览。"""

import json
import os
import shlex
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from palbot.task_notifications import TaskDispatch
from palbot.task_store import TaskStore, TaskStoreError
from palbot.tasks import TaskCoordinator
from palbot.worker_progress import PREVIEW_BYTES, job_tail
from palbot.worker_runtime import WorkerSupervisor
from palbot.worker_shell import group_alive
from tests.test_runtime import reply, turn
from tests.test_worker_concurrency import child_options, delegate
from tests.test_worker_loop import _call, wait_for

SECRET = "fixture-result-token-079-opaque"
HIDDEN = "hidden-chain-should-not-enter-progress"


def progress_child():
    from palbot.worker_main import main

    root = Path(sys.argv[1])
    rounds = 0

    def create(**_):
        nonlocal rounds
        rounds += 1
        (root / "worker.pid").write_text(str(os.getpid()))
        if rounds <= 2:
            return turn(reply(f"第{rounds}轮公开摘要", phase="commentary"),
                        _call("write_file", rounds, path="item.txt", content=str(rounds)))
        if rounds == 3:
            hidden = {"type": "reasoning", "id": "secret-reasoning",
                      "summary": [{"type": "summary_text", "text": HIDDEN}]}
            program = """import os, sys, time
from pathlib import Path
base = Path(sys.argv[1])
(base / 'shell.pid').write_text(str(os.getpid()))
deadline = time.monotonic() + 12
while not (base / 'release').exists() and time.monotonic() < deadline:
    print('长行内容' * 4000 + sys.argv[2], flush=True)
    time.sleep(.08)
"""
            args = (sys.executable, "-c", program, str(root), SECRET)
            return turn(hidden, reply(f"第三轮公开正文 {SECRET} " + "中文字" * 800),
                        _call("run_shell", "long", command=shlex.join(args)))
        return turn(reply("命令已退出"))

    main(int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5],
         lambda: SimpleNamespace(responses=SimpleNamespace(create=create)))


def test_five_progress_queries_do_not_take_execution_locks(tmp_path, monkeypatch):
    with closing(TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        first = WorkerSupervisor(tasks)
        dispatch = TaskDispatch(
            tasks, first, model="fake", api_key=SECRET, base_url="https://fixture.invalid",
            environment=os.environ, **child_options(tmp_path),
        )
        labels = [f"progress{i}" for i in range(5)]
        workers = [delegate(tasks, tmp_path, label) for label in labels]
        try:
            assert all(dispatch.schedule_one() for _ in workers)
            wait_for(lambda: all((tmp_path / f"entered-{label}").exists()
                                 for label in labels), timeout=10)
            with monkeypatch.context() as guard:
                def forbidden(*_args, **_kwargs):
                    raise AssertionError("只读查询不可扫描会话或核验固定文件字节")

                guard.setattr(tasks, "get_task", forbidden)
                guard.setattr(tasks.artifacts, "latest_checkpoint", forbidden)
                guard.setattr("palbot.worker_main.load_history", forbidden)
                with ThreadPoolExecutor(max_workers=5) as pool:
                    with first.lock:
                        futures = [pool.submit(
                            tasks.run_live_tool, "get_worker_progress",
                            {"sub_id": worker["sub_id"], "run_id": worker["run_id"]},
                            intent_id="readonly", attachments=(),
                        ) for worker in workers]
                        results = [future.result(timeout=2) for future in futures]
            for registered, result in zip(workers, results, strict=True):
                progress = result["progress"]
                assert progress["live"] and progress["rounds"] == 1
                assert progress["task_id"] == registered["task_id"]
                assert progress["sub_id"] == registered["sub_id"]
                assert progress["run_id"] == registered["run_id"]
                assert "recent_exchange" not in progress and "job_output" not in progress
            with pytest.raises(TaskStoreError):
                tasks.get_worker_progress(sub_id=workers[0]["sub_id"], run_id=workers[1]["run_id"])
            with pytest.raises(TaskStoreError):
                tasks.get_worker_progress(sub_id=workers[0]["sub_id"],
                                          task_id=workers[1]["task_id"])
            with pytest.raises(TaskStoreError):
                tasks.get_worker_progress(task_id=workers[0]["task_id"], include_output="yes")
            task_id = workers[0]["task_id"]
            tasks.control_task(task_id, "message", intent_id="new", message=SECRET)
            expanded = tasks.get_worker_progress(task_id=task_id, include_recent=True)["progress"]
            assert expanded["pending_messages"] == 1
            assert expanded["latest_instruction"]["delivery"] == "queued"
            assert SECRET not in json.dumps(expanded)
        finally:
            for label in labels:
                (tmp_path / f"release-{label}").touch()
            dispatch.close()


def test_real_shell_and_recent_exchange_are_bounded_and_redacted(tmp_path):
    db_path, root = tmp_path / "tasks.sqlite", tmp_path / "tasks"
    with closing(TaskStore(db_path, root)) as store:
        tasks = TaskCoordinator(store)
        supervisor = WorkerSupervisor(tasks)
        dispatch = TaskDispatch(
            tasks, supervisor, model="fake", api_key=SECRET, base_url="https://fixture.invalid",
            environment=os.environ,
            entrypoint=("-c", "from tests.test_worker_progress import progress_child;"
                        "progress_child()", str(tmp_path)),
            import_path=os.pathsep.join((os.getcwd(), os.environ["PYTHONPATH"])),
        )
        record = delegate(tasks, tmp_path, "preview")
        sub_id = record["sub_id"]
        try:
            assert dispatch.schedule_one()
            wait_for((tmp_path / "shell.pid").exists, timeout=10)
            output = supervisor.root / record["run_id"] / "1.log"
            wait_for(lambda: output.stat().st_size >= 20000)
            supervisor.sample_jobs()
            snapshot = tasks.get_worker_progress(
                sub_id=sub_id, include_recent=True, include_output=True,
            )["progress"]
            exchange = json.dumps(snapshot["recent_exchange"], ensure_ascii=False)
            assert {entry["round"] for entry in snapshot["recent_exchange"]} == {2, 3}
            assert "第三轮公开正文" in exchange and "第1轮" not in exchange
            assert HIDDEN not in exchange and SECRET not in exchange
            assert len(exchange.encode()) <= PREVIEW_BYTES
            assert snapshot["activity"] == "shell_output"
            tail = snapshot["job_output"]["text"]
            assert "长行内容" in tail and "已隐藏" in tail and SECRET not in tail
            assert len(tail.encode()) <= PREVIEW_BYTES and len(tail.splitlines()) <= 10
            assert snapshot["job_output"]["job_id"] == "1"
            current_size = snapshot["running_jobs"][0]["output_bytes"]
            wait_for(lambda: output.stat().st_size > current_size)
            supervisor.sample_jobs()
            assert supervisor.snapshot()["running_jobs"][0]["output_bytes"] > current_size
            assert not tasks.messages.pending("secretary")
        finally:
            (tmp_path / "release").touch()
            try:
                assert supervisor.finished.wait(10)
            finally:
                dispatch.close()
            for name in ("worker.pid", "shell.pid"):
                witness = tmp_path / name
                if witness.exists():
                    pid = int(witness.read_text())
                    wait_for(lambda pid=pid: not group_alive(pid), timeout=5)
    with closing(TaskStore(db_path, root)) as reopened:
        tasks = TaskCoordinator(reopened)
        before = time.monotonic()
        found = tasks.get_worker_progress(sub_id=sub_id, include_recent=True, include_output=True)
        assert time.monotonic() - before < 2
        assert not found["progress"]["live"]
        assert found["progress"]["freshness"] == "last_recorded"
        assert found["progress"]["rounds"] >= 3 and found["progress"]["running_jobs"] == []
        assert "job_output" not in found["progress"]
        assert not tasks.messages.pending("secretary")


def test_tail_counts_lines_and_rejects_linked_outputs(tmp_path):
    log = tmp_path / "owned.log"
    log.write_text("\n".join(f"公开第 {i} 行" for i in range(30)) + f" {SECRET}\n")
    tail = job_tail(log, {SECRET: "PALBOT_API_KEY"})
    assert len(tail.splitlines()) == 10 and "公开第 29 行" in tail and SECRET not in tail
    link = tmp_path / "link"
    link.symlink_to(log)
    assert job_tail(link, {}) is None
    link.unlink()
    os.link(log, link)
    assert job_tail(log, {}) is None
