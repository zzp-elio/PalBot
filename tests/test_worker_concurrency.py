"""用独立 Worker 解释器和临时作业验证生产调度。"""

import asyncio
import os
import re
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace

import pytest

from palbot import runtime as runtime_module
from palbot import tools
from palbot.config import Config
from palbot.runtime import Runtime, TurnView
from palbot.task_notifications import TaskDispatch
from palbot.task_store import TaskStore
from palbot.tasks import TaskCoordinator
from palbot.worker_runtime import WorkerSupervisor
from tests.test_runtime import reply, turn, until
from tests.test_task_scheduler import worktrees
from tests.test_task_tools import call
from tests.test_telegram import attach_fake_bot
from tests.test_worker_e2e import pump_until, telegram_input
from tests.test_worker_loop import wait_for

__all__ = ["worktrees"]


def controlled_child():
    from palbot.worker_main import main

    base = Path(sys.argv[1])
    rounds = 0

    def create(**request):
        nonlocal rounds
        rounds += 1
        context = str(request["input"])
        label = re.search(r"tag-(\w+)", context).group(1)
        if label.startswith("approval"):
            if "原审批操作的执行结果：已写入" not in context:
                (base / f"entered-{label}").touch()
                wait_release(base, label)
                return turn(call("write_file", "approved-write", path="own.txt", content=label))
        elif rounds == 1:
            (base / f"entered-{label}").touch()
            wait_release(base, label)
            return turn(call("write_file", "write", path="own.txt", content=label))
        return turn(call("report_to_secretary", "done", kind="delivery",
                         text=f"结果 {label}", artifact_refs=["own.txt"]))

    main(int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5],
         lambda: SimpleNamespace(responses=SimpleNamespace(create=create)))


def wait_release(base, label):
    deadline = time.monotonic() + 15
    while not (base / f"release-{label}").exists():
        if time.monotonic() >= deadline:
            raise TimeoutError("夹具等不到放行")
        time.sleep(0.02)


def child_options(tmp_path):
    return {
        "entrypoint": ("-c", "from tests.test_worker_concurrency import controlled_child; "
                       "controlled_child()", str(tmp_path)),
        "import_path": os.pathsep.join((os.getcwd(), os.environ["PYTHONPATH"])),
    }


def delegate(tasks, tmp_path, label, repo=None):
    return tasks.delegate_task(
        session_path=tmp_path / "main.jsonl", call_id=label, workspace=tmp_path,
        title=f"任务 {label}", goal=f"tag-{label}", repo_path=str(repo) if repo else None,
    )


@pytest.fixture
def workers(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "turbo")
    monkeypatch.setattr(tools, "_SANDBOX_TERMINAL", False)
    with closing(TaskStore(tmp_path / "db" / "tasks.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        first = WorkerSupervisor(tasks)
        dispatch = TaskDispatch(
            tasks, first, model="fake", api_key="fake", base_url="https://fixture.invalid",
            environment=os.environ, **child_options(tmp_path),
        )
        try:
            yield tasks, dispatch, first
        finally:
            dispatch.close()


def test_five_run_one_queues_secretary_replies_and_files_stay_local(workers, tmp_path):
    tasks, dispatch, first = workers
    responses = SimpleNamespace(create=lambda **_: turn(reply("我能继续聊")))
    client = SimpleNamespace(responses=responses)
    runtime = Runtime(client, "fake", tmp_path / "main.jsonl", [],
                      tasks=tasks, workers=first, task_dispatch=dispatch)

    async def scenario():
        bot, telegram = attach_fake_bot(runtime)
        now = [0.0]
        files = []
        runtime.task_notifications.clock = lambda: now[0]

        async def send_document(*, document, **_options):
            files.append(document.input_file_content.read().decode())
            return SimpleNamespace(message_id=100 + len(files))

        bot.send_document = send_document
        runtime.start(telegram.view)
        labels = tuple(f"work{i}" for i in range(6))
        try:
            saved = [delegate(tasks, tmp_path, label) for label in labels[:5]]
            await until(lambda: all((tmp_path / f"entered-{label}").exists()
                                    for label in labels[:5]), timeout=8)
            saved.append(delegate(tasks, tmp_path, labels[5]))
            sixth = saved[-1]
            assert sixth["execution"] == "queued" and sixth["queue_reason"] == "capacity"
            assert len(tasks.store.active_worker_ids()) == 5
            assert not (tmp_path / "entered-work5").exists()
            await telegram.on_message(telegram_input("/tasks", 9, owner=1), None)
            await telegram.on_message(telegram_input("/tasks", 10), None)
            await until(lambda: any("后台执行席位已满" in text for text in bot.texts))
            assert sum("后台执行席位已满" in text for text in bot.texts) == 1
            wrong_stop = f"/task_stop {saved[0]['task_id']} {saved[1]['run_id']}"
            await telegram.on_message(telegram_input(wrong_stop, 11), None)
            await until(lambda: any("与当前班不符" in text for text in bot.texts))
            await telegram.on_message(telegram_input("另一个问题", 12), None)
            await until(lambda: "我能继续聊" in bot.texts)
            (tmp_path / "release-work3").touch()
            await until((tmp_path / "entered-work5").exists, timeout=8)
            assert len(tasks.store.active_worker_ids()) == 5
            assert not dispatch.force_stop(sixth["task_id"], saved[3]["run_id"])
            # 用满载阶段发出的旧班命令，也不能影响复用其监督器的第六班。
            assert not dispatch.force_stop(saved[3]["task_id"], saved[3]["run_id"])
            for label in labels:
                (tmp_path / f"release-{label}").touch()
            await until(lambda: not tasks.store.active_worker_ids(), timeout=8)
            for record, label in zip(saved, labels, strict=True):
                tid = record["task_id"]
                detail = tasks.get_task(tid)
                (result,) = detail["deliveries"]
                assert detail["repo_path"] is None
                assert detail["outcome"] == "reported_delivery"
                assert result["run_id"] == record["run_id"]
                artifact = result["artifacts"][0]["artifact_id"]
                path = tasks.artifacts.resolve_delivery_artifact(
                    tid, result["delivery_id"], artifact,
                )
                assert path.read_text() == label
            # 第六条用既有冷却继续交付，用户无需再发话。
            await pump_until(runtime, telegram, lambda: len(files) == 5)
            now[0] = 61.0
            await pump_until(runtime, telegram, lambda: all(
                any(f"任务 {label} · 结果 {label}" in text for text in bot.texts)
                for label in labels
            ) and len(files) == 6)
            assert sorted(files) == sorted(labels)
        finally:
            for label in labels:
                (tmp_path / f"release-{label}").touch()
            telegram.close()
            runtime.close()

    asyncio.run(scenario())


def test_same_repo_fifo_waits_for_old_shell_and_skips_blocked_head(workers, tmp_path, worktrees):
    tasks, dispatch, first = workers
    repo, alias, worktree = worktrees
    another = tmp_path / "another"
    another.mkdir()
    old = delegate(tasks, tmp_path, "old", repo)
    second = delegate(tasks, tmp_path, "second", alias)
    third = delegate(tasks, tmp_path, "third", worktree)
    other = delegate(tasks, tmp_path, "other", another)
    dispatch.start()
    shell = None
    counter = repo / "counter"
    try:
        wait_for((tmp_path / "entered-old").exists)
        wait_for((tmp_path / "entered-other").exists)
        assert tasks.get_task(second["task_id"])["progress"]["queue_reason"] == "repository_busy"
        assert tasks.get_task(third["task_id"])["execution"] == "queued"
        # 已登记的旧 Shell 继续在仓里写，模拟 Worker 组长先退出、看守尚未停写。
        with (tmp_path / "shell-output").open("wb") as out:
            shell = subprocess.Popen(
                ["/bin/sh", "-c", 'n=0; while [ "$n" -lt 220 ] && [ ! -f stop-shell ]; do '
                 'printf x >> counter; sleep .04; n=$((n+1)); done'],
                cwd=repo, stdout=out, stderr=out, start_new_session=True,
            )
        with tasks.store._write() as db:
            db.execute(
                "INSERT INTO worker_jobs (run_id,job_id,call_id,pid,output_path)"
                " VALUES (?,?,?,?,?)",
                (old["run_id"], "fixture", "old-shell", shell.pid, str(tmp_path / "shell-output")),
            )
        wait_for(counter.exists)
        (tmp_path / "release-old").touch()
        wait_for(first.finished.is_set, timeout=9)
        assert first.snapshot()["stage"] == "unconfirmed"
        assert tasks.get_task(second["task_id"])["execution"] == "queued"
        assert tasks.get_task(third["task_id"])["execution"] == "queued"
        size = counter.stat().st_size
        wait_for(lambda: counter.stat().st_size > size)
        (repo / "stop-shell").touch()
        assert shell.wait(timeout=3) == 0
        wait_for((tmp_path / "entered-second").exists, timeout=8)
        assert first.reconcile(old["run_id"]) and first.reconcile(old["run_id"])
        assert not (tmp_path / "entered-third").exists()
        (tmp_path / "release-second").touch()
        wait_for((tmp_path / "entered-third").exists, timeout=8)
        assert tasks.get_task(other["task_id"])["execution"] == "running"
    finally:
        (repo / "stop-shell").touch()
        if shell is not None:
            try:
                shell.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(shell.pid, signal.SIGKILL)
                shell.wait(timeout=3)
        for label in ("old", "second", "third", "other"):
            (tmp_path / f"release-{label}").touch()


def test_concurrent_approvals_and_other_reports_keep_ownership(workers, tmp_path):
    tasks, dispatch, _ = workers
    labels = ("approval0", "approval1", "report0", "report1", "report2")
    records = [delegate(tasks, tmp_path, label) for label in labels]
    dispatch.start()
    try:
        wait_for(lambda: all((tmp_path / f"entered-{label}").exists() for label in labels))
        for record in records[:2]:
            owner = dispatch._owner(record["run_id"])
            owner.update_policy(record["run_id"], revision="request-v1", mode="manual")
        for label in labels:
            (tmp_path / f"release-{label}").touch()
        wait_for(lambda: all(tasks.get_task(record["task_id"])["status"] == "needs_input"
                             for record in records[:2]))
        requests = [tasks.get_task(record["task_id"])["approval"]["request_id"]
                    for record in records[:2]]
        with ThreadPoolExecutor(max_workers=2) as pool:
            approvals = [pool.submit(tasks.approvals.decide, record["task_id"], request_id, "once")
                         for record, request_id in zip(records[:2], requests, strict=True)]
            assert len({future.result(timeout=4) for future in approvals}) == 2
        wait_for(lambda: all(tasks.get_task(record["task_id"])["deliveries"]
                             for record in records), timeout=9)
        for record, request_id, label in zip(records[:2], requests, labels[:2], strict=True):
            approval = tasks.approvals.get(record["task_id"], request_id)
            detail = tasks.get_task(record["task_id"])
            assert approval["consumed_at"] is not None
            assert approval["successor_run_id"] == detail["run_id"]
            assert (Path(detail["task_dir"]) / "own.txt").read_text() == label
        for record in records[2:]:
            assert tasks.get_task(record["task_id"])["deliveries"][0]["run_id"] == record["run_id"]
    finally:
        for label in labels:
            (tmp_path / f"release-{label}").touch()


def test_rate_limit_defers_new_start_without_interrupting_workers(workers, tmp_path, monkeypatch):
    tasks, dispatch, first = workers
    now = [1.0]
    monkeypatch.setattr(dispatch, "_clock", lambda: now[0])
    active = delegate(tasks, tmp_path, "active")
    assert dispatch.schedule_one()
    try:
        wait_for((tmp_path / "entered-active").exists)
        dispatch.defer_starts_until(3.0)
        queued = delegate(tasks, tmp_path, "delayed")
        assert queued["execution"] == "queued" and queued["queue_reason"] == "rate_limit"
        assert not dispatch.schedule_one() and not first.finished.is_set()
        assert tasks.store.active_worker_ids() == {active["run_id"]}
        now[0] = 3.0
        assert dispatch.schedule_one()
        wait_for((tmp_path / "entered-delayed").exists)
        assert tasks.store.active_worker_ids() == {active["run_id"], queued["run_id"]}
    finally:
        (tmp_path / "release-active").touch()
        (tmp_path / "release-delayed").touch()
    wait_for(lambda: not tasks.store.active_worker_ids())
    assert all(tasks.get_task(item["task_id"])["outcome"] == "reported_delivery"
               for item in (active, queued))


def test_restart_multiple_queued_runs_needs_fresh_continue(workers, tmp_path):
    tasks, dispatch, first = workers
    original = [tasks.store.register_task(
        scope="test", intent_id=label, generation="older", title=label, goal=f"tag-{label}",
    ) for label in ("fresh", "keep")]
    old_running = [tasks.store.register_task(
        scope="test", intent_id=f"run{i}", generation="older", title=f"运行{i}", goal="旧工作",
    ) for i in range(2)]
    with tasks.store._write() as db:
        for item in old_running:
            db.execute("UPDATE runs SET status='running' WHERE run_id=?", (item["run_id"],))
            db.execute(
                "INSERT INTO worker_executions (run_id,nonce,revision,stopped,outcome)"
                " VALUES (?,'old',1,1,'completed_no_report')", (item["run_id"],),
            )
    first.recover()
    assert all(tasks.get_task(item["task_id"])["execution"] == "ended" for item in old_running)
    assert not dispatch.schedule_one()
    continued = tasks.control_task(original[0]["task_id"], "continue", intent_id="fresh")
    (tmp_path / "release-fresh").touch()
    dispatch.start()
    wait_for(lambda: tasks.get_task(continued["task_id"])["execution"] == "ended", timeout=8)
    assert continued["run_id"] != original[0]["run_id"]
    assert continued["sub_id"] == original[0]["sub_id"]
    assert tasks.get_task(original[1]["task_id"])["execution"] == "queued"
    assert not (tmp_path / "entered-keep").exists()


def test_stop_all_before_telegram_close_and_store_closes_last(tmp_path, monkeypatch):
    close_blocked, release_close = Event(), Event()
    db_path = tmp_path / "db" / "tasks.sqlite"
    observed = []
    config = Config("fake", "https://fixture.invalid", "fake", tmp_path, tmp_path / "main.jsonl",
                    stt_provider="none")
    monkeypatch.setattr(runtime_module, "load_environment", dict)
    monkeypatch.setattr(runtime_module, "load_config", lambda: config)
    monkeypatch.setattr(runtime_module, "setup_logging", lambda *_a, **_kw: None)
    monkeypatch.setattr(runtime_module, "make_tavily_search", lambda: None)
    monkeypatch.setattr(runtime_module, "OpenAI", lambda **_kw: object())
    monkeypatch.setattr(runtime_module, "TaskDispatch", lambda *a, **kw: TaskDispatch(
        *a, **kw, **child_options(tmp_path),
    ))
    for name in ("_WORKSPACE", "_PERMISSION_MODE", "_SANDBOX_TERMINAL", "_APPROVAL_MEMORY"):
        monkeypatch.setattr(tools, name, getattr(tools, name))
    original_close = TaskStore.close

    def report_close(store):
        observed.append(store.active_worker_ids())
        original_close(store)

    monkeypatch.setattr(TaskStore, "close", report_close)

    def close_telegram():
        close_blocked.set()
        assert release_close.wait(10)

    telegram = SimpleNamespace(close=close_telegram)

    def stop(runtime):
        runtime.stop()
        telegram.close()

    with runtime_module.open_runtime("telegram", task_db_path=db_path,
                                     task_root=tmp_path / "tasks") as runtime:
        runtime.start(TurnView())
        saved = [delegate(runtime.tasks, tmp_path, f"stop{i}") for i in range(6)]
        wait_for(lambda: all((tmp_path / f"entered-stop{i}").exists() for i in range(5)), timeout=8)
        thread = Thread(target=stop, args=(runtime,))
        thread.start()
        try:
            assert close_blocked.wait(5)
            wait_for(lambda: not runtime.tasks.store.active_worker_ids(), timeout=8)
            assert observed == []
            assert runtime.tasks.get_task(saved[-1]["task_id"])["execution"] == "queued"
            assert not (tmp_path / "entered-stop5").exists()
        finally:
            release_close.set()
            thread.join(10)
        assert not thread.is_alive()
    assert observed == [set()]
