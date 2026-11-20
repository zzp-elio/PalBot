import asyncio
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Barrier

import pytest

from palbot.agent import run_tool
from palbot.runtime import Runtime
from palbot.task_schema import HANDOFF_SCHEMA
from palbot.task_store import _SCHEMA, TaskStore, TaskStoreError
from palbot.tasks import TaskCoordinator
from palbot.tool_context import (
    ToolContext,
    WorkerApprovalPending,
    WorkerOperation,
    WorkerToolHooks,
)
from palbot.tools import ApprovalRequest
from palbot.tui import ApprovalModal, PalBotApp
from palbot.turn_control import TurnControl
from palbot.worker_approvals import WorkerApprovals
from tests.test_runtime import until
from tests.test_task_store import register
from tests.test_telegram import attach_fake_bot, callback
from tests.test_worker_tools import call


@pytest.fixture
def setup(tmp_path):
    with closing(TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
        clock = [10.0]
        yield store, WorkerApprovals(store, "boot-1", clock=lambda: clock[0]), clock


def worker_for(store, intent="one", *, mode="manual"):
    task = register(store, intent)
    with store._write() as db:
        db.execute("UPDATE runs SET status='running' WHERE run_id=?", (task["run_id"],))
    task_dir = Path(store.get_task(task["task_id"])["task_dir"])
    task_dir.mkdir(parents=True)
    return ToolContext(task["task_id"], task["sub_id"], task["run_id"], task_dir, "v1",
                       permission_mode=mode)


def request(approvals, worker, *, content="原文"):
    operation = WorkerOperation.from_arguments(
        "write_file", {"path": str(worker.task_dir / "report.txt"), "content": content},
    )
    return approvals.request(worker, "call", operation, expires_at=60), operation


def start_successor(store, worker, run_id):
    with store._write() as db:
        db.execute("UPDATE runs SET status='running' WHERE run_id=?", (run_id,))
    return replace(worker, run_id=run_id)


def test_parallel_approvals_are_durable_task_scoped_and_not_ordinary_answers(setup):
    store, approvals, _ = setup
    a = worker_for(store)
    b = worker_for(store, "two")
    ready = Barrier(2, timeout=3)

    def ask(worker):
        ready.wait()
        return request(approvals, worker)

    with ThreadPoolExecutor(max_workers=2) as pool:
        left, right = pool.submit(ask, a), pool.submit(ask, b)
        aid, operation = left.result(timeout=5)
        bid, _ = right.result(timeout=5)
    assert aid != bid
    assert request(approvals, a)[0] == aid
    assert approvals.get(b.task_id, bid)["decision"] is None
    for target in (a, b):
        key = aid if target == a else bid
        approvals.complete_old_run(target.task_id, key, confirm_exit=lambda *_: True)
    events = TaskCoordinator(store).messages.pending("secretary")
    assert {e["task_id"] for e in events} == {a.task_id, b.task_id}
    assert all(e["kind"] == "permission" for e in events)
    with pytest.raises(TaskStoreError, match="原问题"):
        TaskCoordinator(store).messages.enqueue_task_message(
            a.task_id, "reply", target="worker", source="user", kind="answer",
            text="批准", question_id=aid,
        )
    with pytest.raises(TaskStoreError, match="不属于"):
        approvals.decide(b.task_id, aid, "once")
    run = approvals.decide(a.task_id, aid, "once")
    assert run and approvals.get(b.task_id, bid)["decision"] is None
    other_run = approvals.decide(b.task_id, bid, "once")
    other = start_successor(store, b, other_run)
    with pytest.raises(TaskStoreError, match="不属于"):
        approvals.consume(other, aid, operation)


def test_early_approval_waits_for_owned_background_work_and_races_with_exit(setup):
    store, approvals, _ = setup
    worker = worker_for(store)
    request_id, operation = request(approvals, worker)
    tasks = TaskCoordinator(store)
    effects = []

    def confirm(task_id, run_id):
        assert (task_id, run_id) == (worker.task_id, worker.run_id)
        return bool(effects)

    assert approvals.complete_old_run(worker.task_id, request_id, confirm_exit=confirm) is None
    assert approvals.approval_for_display(worker.task_id, request_id) is None
    assert tasks.messages.pending("secretary") == []
    assert tasks.get_task(worker.task_id)["execution"] == "running"
    effects.append("原测试结果已交接、进程退出")
    ready = Barrier(2, timeout=3)

    def decide():
        ready.wait()
        return approvals.decide(worker.task_id, request_id, "once")

    def finish():
        ready.wait()
        return approvals.complete_old_run(worker.task_id, request_id, confirm_exit=confirm)

    with ThreadPoolExecutor(max_workers=2) as pool:
        choice = pool.submit(decide)
        stopped = pool.submit(finish)
        results = (choice.result(timeout=5), stopped.result(timeout=5))
    run_id = approvals.get(worker.task_id, request_id)["successor_run_id"]
    assert run_id and set(results) <= {None, run_id}
    assert approvals.decide(worker.task_id, request_id, "once") == run_id
    with store._database() as db:
        assert db.execute("SELECT COUNT(*) FROM runs WHERE task_id=?",
                          (worker.task_id,)).fetchone()[0] == 2
    successor = start_successor(store, worker, run_id)
    assert not approvals.consume(successor, request_id,
                                 WorkerOperation.from_arguments("write_file", {}))
    assert not approvals.consume(replace(successor, policy_revision="v2"), request_id, operation)
    race = Barrier(2, timeout=3)

    def consume():
        race.wait()
        return approvals.consume(successor, request_id, operation)

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.submit(consume), pool.submit(consume)
        assert sorted((a.result(timeout=5), b.result(timeout=5))) == [False, True]


@pytest.mark.parametrize("status", ["paused", "closed"])
def test_paused_or_closed_task_does_not_queue_or_show_approval(setup, status):
    store, approvals, _ = setup
    worker = worker_for(store)
    request_id, _ = request(approvals, worker)
    assert approvals.decide(worker.task_id, request_id, "once") is None
    with store._write() as db:
        db.execute("UPDATE tasks SET status=? WHERE task_id=?", (status, worker.task_id))
    assert approvals.complete_old_run(
        worker.task_id, request_id, confirm_exit=lambda *_: True,
    ) is None
    assert approvals.approval_for_display(worker.task_id, request_id) is None
    assert TaskCoordinator(store).messages.pending("secretary") == []
    assert store.get_task(worker.task_id)["status"] == status
    assert approvals.get(worker.task_id, request_id)["successor_run_id"] is None


@pytest.mark.parametrize("choice", ["reject", "expired", "new_generation"])
def test_denial_expiry_and_restart_never_start_successor(setup, choice):
    store, approvals, clock = setup
    worker = worker_for(store)
    request_id, _ = request(approvals, worker)
    if choice == "new_generation":
        assert approvals.decide(worker.task_id, request_id, "once") is None
        approvals = WorkerApprovals(store, "boot-2", clock=lambda: clock[0])
    if choice == "expired":
        clock[0] = 60
        with pytest.raises(TaskStoreError, match="过期"):
            approvals.decide(worker.task_id, request_id, "once")
    if choice == "reject":
        with pytest.raises(TaskStoreError, match="批准本次"):
            approvals.decide(worker.task_id, request_id, "session")
        assert approvals.decide(worker.task_id, request_id, "reject") is None
    assert approvals.complete_old_run(
        worker.task_id, request_id, confirm_exit=lambda *_: True,
    ) is None
    assert approvals.get(worker.task_id, request_id)["successor_run_id"] is None


def test_real_tool_execution_consumes_exact_persisted_operation(setup, shell_jobs):
    store, approvals, _ = setup
    worker = worker_for(store)
    tool = call("write_file", path="./report.txt", content="批准后的内容")
    hooks = WorkerToolHooks(authorize=approvals.authorize)
    with pytest.raises(WorkerApprovalPending) as raised:
        run_tool(tool, jobs=shell_jobs, worker=worker, worker_hooks=hooks)
    request_id = raised.value.request_id
    approvals.complete_old_run(worker.task_id, request_id, confirm_exit=lambda *_: True)
    assert approvals.approval_for_display(worker.task_id, request_id)["tool"] == "write_file"
    run_id = approvals.decide(worker.task_id, request_id, "once")
    successor = start_successor(store, worker, run_id)

    def authorize(*args):
        return approvals.authorize(*args, approval_id=request_id)

    hooks = WorkerToolHooks(authorize=authorize)
    wrong = call("write_file", path="report.txt", content="改动")
    assert "不匹配" in run_tool(wrong, jobs=shell_jobs, worker=successor, worker_hooks=hooks)
    right = call("write_file", path="report.txt", content="批准后的内容")
    assert "已写入" in run_tool(right, jobs=shell_jobs, worker=successor, worker_hooks=hooks)
    assert "已使用" in run_tool(right, jobs=shell_jobs, worker=successor, worker_hooks=hooks)
    assert (worker.task_dir / "report.txt").read_text() == "批准后的内容"


def test_expired_visible_approval_releases_waiting_without_running(setup):
    store, approvals, clock = setup
    worker = worker_for(store)
    request_id, _ = request(approvals, worker)
    approvals.complete_old_run(worker.task_id, request_id, confirm_exit=lambda *_: True)
    assert store.get_task(worker.task_id)["status"] == "needs_input"
    assert not approvals.expire(worker.task_id, request_id)
    clock[0] = 61
    assert approvals.expire(worker.task_id, request_id)
    assert store.get_task(worker.task_id)["status"] == "open"
    assert approvals.approval_for_display(worker.task_id, request_id) is None
    assert approvals.get(worker.task_id, request_id)["successor_run_id"] is None


def test_schema_two_migration_keeps_existing_handoff(tmp_path):
    path = tmp_path / "tasks.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(_SCHEMA + HANDOFF_SCHEMA + "PRAGMA user_version=2;")
        db.execute("INSERT INTO history_handoffs VALUES ('id','/fake','{}')")
    with closing(TaskStore(path, tmp_path / "tasks")) as store, store._database() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 9
        assert db.execute("SELECT history_id FROM history_handoffs").fetchone()[0] == "id"
        assert db.execute("SELECT COUNT(*) FROM worker_approvals").fetchone()[0] == 0


def test_worker_tui_approval_only_offers_once_and_reject():
    async def drive():
        app = PalBotApp()
        async with app.run_test() as pilot:
            modal = ApprovalModal(ApprovalRequest("run_shell", "printf hi", worker_label="sub-1"))
            app.push_screen(modal)
            await pilot.pause()
            assert "Worker sub-1" in modal.command
            assert not modal.query("#btn-remember")
            assert modal.query("#btn-allow-once") and modal.query("#btn-deny")
            await pilot.press("a")
            assert app.screen is modal
            app.pop_screen()
            await pilot.pause()

    asyncio.run(drive())


def test_worker_telegram_approval_rejects_forged_session_choice(tmp_path):
    async def drive():
        runtime = Runtime(None, "fake", tmp_path / "history.jsonl", [])
        bot, adapter = attach_fake_bot(runtime)
        request = ApprovalRequest("run_shell", "printf hi", worker_label="sub-1")
        pending = asyncio.create_task(
            adapter._ask(request, TurnControl(), time.monotonic() + 3),
        )
        try:
            await until(lambda: adapter._pending is not None and adapter._pending.message_id)
            pending_approval = adapter._pending
            buttons = bot.sent[0]["reply_markup"].inline_keyboard[0]
            assert "Worker sub-1" in bot.sent[0]["text"]
            assert [button.text for button in buttons] == ["允许一次", "拒绝"]
            forged = callback(f"{pending_approval.key}:session", pending_approval.message_id)
            await adapter.on_callback(forged, None)
            assert not pending.done()
            approved = callback(buttons[0].callback_data, pending_approval.message_id)
            await adapter.on_callback(approved, None)
            assert await asyncio.wait_for(pending, timeout=3) == "once"
        finally:
            if not pending.done():
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            runtime.close()

    asyncio.run(drive())
