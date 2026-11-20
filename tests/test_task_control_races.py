"""用短屏障核对旧班退出、原问题和批准的事务次序。"""

import asyncio
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

from palbot.runtime import Runtime
from palbot.task_store import TaskStoreError
from palbot.tasks import TaskCoordinator
from palbot.tool_context import ToolContext, WorkerOperation
from tests.test_runtime import turn, until
from tests.test_task_tools import call
from tests.test_telegram import attach_fake_bot
from tests.test_worker_e2e import components, telegram_input
from tests.test_worker_loop import wait_for

__all__ = ["components"]


@pytest.mark.parametrize("pause_first", [False, True])
def test_answer_at_report_settlement_creates_at_most_one_successor(
    components, tmp_path, monkeypatch, pause_first,
):
    tasks, worker, dispatch = components
    entered, release = Event(), Event()
    reconcile = tasks.artifacts.reconcile_pending_report

    def delayed(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return reconcile(*args, **kwargs)

    monkeypatch.setattr(tasks.artifacts, "reconcile_pending_report", delayed)
    original = tasks.delegate_task(
        session_path=tmp_path / "main.jsonl", call_id="ask", workspace=tmp_path,
        title="原问题", goal="先问我颜色",
    )
    tid = original["task_id"]
    try:
        dispatch.schedule_one()
        assert entered.wait(5)
        (question,) = tasks.artifacts.pending_reports()
        assert question["run_id"] == original["run_id"]
        with pytest.raises(TaskStoreError, match="原问题"):
            tasks.control_task(tid, "answer", intent_id="wrong", message="绿色",
                               question_id="other")
        if pause_first:
            for n in range(2):
                tasks.control_task(tid, "pause", intent_id=f"pause:{n}")
        for _ in range(2):
            found = tasks.control_task(tid, "answer", intent_id="same-answer", message="绿色",
                                       question_id=question["report_id"])
            assert found["run_id"] == original["run_id"]
        assert not worker.finished.is_set()
    finally:
        release.set()
    assert worker.finished.wait(8)
    detail = tasks.get_task(tid)
    assert detail["sub_id"] == original["sub_id"]
    answers = [m for m in tasks.messages.pending("worker", task_id=tid) if m["kind"] == "answer"]
    assert len(answers) == 1 and answers[0]["question_id"] == question["report_id"]
    if pause_first:
        assert detail["status"] == "paused" and detail["run_id"] == original["run_id"]
    else:
        assert detail["status"] == "open" and detail["execution"] == "queued"
        assert detail["run_id"] != original["run_id"]


@pytest.mark.parametrize("expired", [False, True])
def test_closed_approval_is_saved_by_telegram_and_rechecked_on_continue(
    components, tmp_path, expired,
):
    tasks, worker, dispatch = components
    time_now = [100.0]
    tasks.approvals.clock = lambda: time_now[0]
    original = tasks.store.register_task(
        scope="test", intent_id="old", generation=tasks.generation, title="旧班", goal="目标",
    )
    tid, rid = original["task_id"], original["run_id"]
    detail = tasks.get_task(tid)
    context = ToolContext(tid, original["sub_id"], rid, Path(detail["task_dir"]),
                          "manual-policy", permission_mode="manual")
    with tasks.store._write() as db:
        db.execute("UPDATE runs SET status='running' WHERE run_id=?", (rid,))
    operation = WorkerOperation.from_arguments("write_file", {"path": "fixture", "content": "x"})
    request = tasks.approvals.request(context, "write", operation, expires_at=120)
    tasks.control_task(tid, "close", intent_id="close")
    assert tasks.approvals.complete_old_run(tid, request, confirm_exit=lambda *_: True) is None

    runtime = Runtime(None, "fake", tmp_path / "main.jsonl", [],
                      tasks=tasks, workers=worker, task_dispatch=dispatch)

    async def approve():
        bot, telegram = attach_fake_bot(runtime)
        try:
            await telegram.on_message(telegram_input(f"/task_approve {tid} {request}", 11), None)
            await until(lambda: any("已记录" in text for text in bot.texts))
        finally:
            telegram.close()

    asyncio.run(approve())
    saved = tasks.approvals.get(tid, request)
    assert saved["decision"] == "once" and saved["successor_run_id"] is None
    assert tasks.get_task(tid)["status"] == "closed"
    if expired:
        time_now[0] = 130.0
    resumed = tasks.control_task(tid, "continue", intent_id="fresh")
    successor = tasks.approvals.get(tid, request)["successor_run_id"]
    if expired:
        assert successor is None and tasks.get_task(tid)["approval"]["expired"]
    else:
        assert successor == resumed["run_id"]
        with tasks.store._write() as db:
            db.execute("UPDATE runs SET status='running' WHERE run_id=?", (successor,))
        current = replace(context, run_id=successor)
        altered = WorkerOperation.from_arguments("write_file", {"path": "fixture", "content": "y"})
        assert not tasks.approvals.consume(current, request, altered)
        changed = replace(current, policy_revision="new")
        assert not tasks.approvals.consume(changed, request, operation)
        assert tasks.approvals.consume(current, request, operation)
        assert not tasks.approvals.consume(current, request, operation)


def test_revoke_unused_approval_preserves_old_run_and_prevents_execution(components):
    tasks, worker, dispatch = components
    tasks.approvals.clock = lambda: 100.0
    saved = tasks.store.register_task(
        scope="test", intent_id="ask", generation=tasks.generation, title="旧班", goal="目标",
    )
    tid, rid = saved["task_id"], saved["run_id"]
    context = ToolContext(tid, saved["sub_id"], rid, Path(tasks.get_task(tid)["task_dir"]),
                          "manual-policy", permission_mode="manual")
    with tasks.store._write() as db:
        db.execute("UPDATE runs SET status='running' WHERE run_id=?", (rid,))
    operation = WorkerOperation.from_arguments("run_shell", {"command": "printf harmless"})
    request = tasks.approvals.request(context, "shell", operation, expires_at=120)
    assert tasks.approvals.decide(tid, request, "once") is None
    successor = tasks.approvals.complete_old_run(tid, request, confirm_exit=lambda *_: True)
    assert successor is not None
    assert tasks.approvals.decide(tid, request, "reject") is None
    assert tasks.approvals.decide(tid, request, "reject") is None
    dispatch.schedule_one()
    assert worker.snapshot() == {}
    assert tasks.get_task(tid)["outcome"] == "approval_revoked_before_start"
    assert tasks.approvals.get(tid, request)["consumed_at"] is None


def approval_followup_child():
    from palbot.worker_main import main

    mode = sys.argv[1]

    def create(**request):
        if mode == "ask":
            return turn(call("edit_file", "original-operation", path="proof.txt",
                             old_text="before", new_text="approved"))
        if mode == "expect-original":
            assert "原审批操作的执行结果：已修改" in str(request["input"])
        return turn(call("report_to_secretary", "finish", kind="delivery", text="交付"))

    main(int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5],
         lambda: SimpleNamespace(responses=SimpleNamespace(create=create)))


@pytest.mark.parametrize("edge", [
    "unpaused", "pause", "close", "expired", "revoked", "policy", "parameters", "starting",
    "restart",
])
def test_queued_approval_followup(components, monkeypatch, edge):
    tasks, worker, dispatch = components
    now = [100.0]
    tasks.approvals.clock = lambda: now[0]
    old = tasks.store.register_task(
        scope="fixture", intent_id="request-operation", generation=tasks.generation,
        title="原任务", goal="原操作",
    )
    tid = old["task_id"]
    work = Path(tasks.get_task(tid)["task_dir"])
    work.mkdir(parents=True)
    proof = work / "proof.txt"
    proof.write_text("before")
    context = ToolContext(tid, old["sub_id"], old["run_id"], work, "manual-fixture",
                          permission_mode="manual")
    entry = (
        "-c", "from tests.test_task_control_races import approval_followup_child; "
        "approval_followup_child()",
    )
    worker.start(
        context, model=dispatch.model, environment=dispatch.environment,
        entrypoint=(*entry, "ask"), import_path=dispatch.import_path,
    )
    assert worker.finished.wait(8), worker.snapshot()
    request = tasks.get_task(tid)["approval"]["request_id"]
    approved = tasks.approvals.decide(tid, request, "once")
    assert approved is not None and tasks.get_task(tid)["execution"] == "queued"
    assert proof.read_text() == "before"
    if edge != "unpaused":
        action = "close" if edge == "close" else "pause"
        stopped = tasks.control_task(tid, action, intent_id="stop-before-start")
        assert stopped["execution"] == "ended" and stopped["run_id"] == approved
        dispatch.schedule_one()
        assert worker.snapshot()["run_id"] == old["run_id"]
        if edge == "expired":
            now[0] = 600.0
        elif edge == "revoked":
            tasks.approvals.decide(tid, request, "reject")
        elif edge == "restart":
            restarted = TaskCoordinator(tasks.store)
            restarted.approvals.clock = tasks.approvals.clock
            new_run = restarted.control_task(tid, "continue", intent_id="after-restart")
            assert new_run["sub_id"] == old["sub_id"] and new_run["execution"] == "queued"
            assert restarted.approvals.get(tid, request)["successor_run_id"] == approved
            notice = next(m for m in tasks.messages.pending("secretary")
                          if m["message_id"] == f"unused-approval:{request}")
            assert "来自上次运行" in notice["text"]
            return
        resumed = tasks.control_task(tid, "continue", intent_id="resume")
        assert resumed["execution"] == "queued" and resumed["sub_id"] == old["sub_id"]
        assert resumed["run_id"] != approved
        assert tasks.control_task(tid, "continue", intent_id="resume-again")["run_id"] == (
            resumed["run_id"]
        )
    else:
        resumed = {"run_id": approved}
    run_id = resumed["run_id"]
    valid = edge in ("unpaused", "pause", "close")
    dispatch.entrypoint = (*entry, "expect-original" if valid else "resume")
    original_dispatch = worker._dispatch
    ready, release = Event(), Event()

    def at_approved_operation(worker_context, rpc, *args):
        result = original_dispatch(worker_context, rpc, *args)
        if rpc["kind"] == "approved_operation" and result and worker_context.run_id == run_id:
            if edge == "policy":
                worker.update_policy(run_id, revision="new-policy", mode="manual")
            elif edge == "parameters":
                result["arguments"]["new_text"] = "changed"
            elif edge == "starting":
                ready.set()
                assert release.wait(5)
        return result

    monkeypatch.setattr(worker, "_dispatch", at_approved_operation)
    try:
        dispatch.schedule_one()
        if edge == "starting":
            assert ready.wait(5)
            tasks.control_task(tid, "pause", intent_id="stop-active-successor")
            still_active = tasks.control_task(tid, "continue", intent_id="while-unconfirmed")
            assert still_active["run_id"] == run_id and still_active["status"] == "paused"
            assert not worker.finished.is_set()
    finally:
        release.set()
    assert worker.finished.wait(8), worker.snapshot()
    saved = tasks.approvals.get(tid, request)
    detail = tasks.get_task(tid)
    if valid:
        assert saved["successor_run_id"] == run_id and saved["consumed_at"] is not None
        assert proof.read_text() == "approved" and len(detail["deliveries"]) == 1
    else:
        assert saved["consumed_at"] is None and proof.read_text() == "before"
        if edge != "revoked":
            assert "请重新审批" in detail["approval"]["unused_reason"]
        if edge in ("policy", "parameters", "starting"):
            assert detail["deliveries"] == []
            next_run = tasks.control_task(tid, "continue", intent_id="after-stopped")
            assert next_run["run_id"] != run_id and next_run["execution"] == "queued"
            assert tasks.approvals.get(tid, request)["successor_run_id"] == run_id


def test_continue_cannot_overtake_cooperative_pause_with_live_shell(components, tmp_path):
    tasks, worker, dispatch = components
    dispatch.entrypoint = (
        "-c", "from tests.test_worker_loop import fake_child; fake_child()",
        "write", str(tmp_path / "witness"),
    )
    original = tasks.delegate_task(
        session_path=tmp_path / "main.jsonl", call_id="job", workspace=tmp_path,
        title="测试", goal="运行临时测试",
    )
    tid, rid = original["task_id"], original["run_id"]
    counter = Path(tasks.get_task(tid)["task_dir"]) / "counter"
    try:
        dispatch.schedule_one()
        wait_for(counter.exists)
        for n in range(2):
            tasks.control_task(tid, "pause", intent_id=f"pause:{n}")
        blocked = tasks.control_task(tid, "continue", intent_id="while-live")
        assert blocked["run_id"] == rid and blocked["status"] == "paused"
        assert tasks.get_task(tid)["progress"]["stop_requested"]
        assert not worker.finished.is_set() and not worker._stop.is_set()
        before = counter.stat().st_size
        wait_for(lambda: counter.stat().st_size > before)
        with tasks.store._database() as db:
            (stops,) = db.execute(
                "SELECT count(*) FROM task_messages WHERE kind='stop'",
            ).fetchone()
            assert stops == 1
            assert db.execute("SELECT count(*) FROM runs").fetchone()[0] == 1
        assert not dispatch.force_stop(tid, "stale-run")
        assert dispatch.force_stop(tid, rid)
        worker.force_stop(rid)
        assert worker.finished.wait(8)
        resumed = tasks.control_task(tid, "continue", intent_id="after-stop")
        assert resumed["execution"] == "queued" and resumed["run_id"] != rid
        assert resumed["sub_id"] == original["sub_id"]
        assert not dispatch.force_stop(tid, rid)
    finally:
        worker.force_stop(rid)


def test_continue_during_start_registration_cannot_reconcile_a_live_run(
    components, tmp_path, monkeypatch,
):
    tasks, worker, dispatch = components
    recorded, release, reconciling = Event(), Event(), Event()
    original_write = tasks.store._write
    original_reconcile = worker.reconcile
    original = tasks.delegate_task(
        session_path=tmp_path / "main.jsonl", call_id="start", workspace=tmp_path,
        title="测试", goal="草稿",
    )
    tid, run_id = original["task_id"], original["run_id"]

    @contextmanager
    def hold_after_recorded():
        with original_write() as db:
            yield db
        if threading.current_thread().name.startswith("start-registry"):
            recorded.set()
            assert release.wait(5)

    def mark_reconciling(*args, **kwargs):
        if not kwargs.get("_finishing"):
            reconciling.set()
        return original_reconcile(*args, **kwargs)

    monkeypatch.setattr(tasks.store, "_write", hold_after_recorded)
    monkeypatch.setattr(worker, "reconcile", mark_reconciling)
    with (
        ThreadPoolExecutor(max_workers=1, thread_name_prefix="start-registry") as starter,
        ThreadPoolExecutor(max_workers=1) as follower,
    ):
        beginning = starter.submit(dispatch.schedule_one)
        try:
            assert recorded.wait(5)
            subsequent = follower.submit(
                tasks.control_task, tid, "continue", intent_id="continue-during-start",
            )
            assert reconciling.wait(5)
            release.set()
            beginning.result(timeout=5)
            result = subsequent.result(timeout=5)
            assert result["run_id"] == run_id
            assert result["execution"] in ("starting", "running")
            assert tasks.get_task(tid)["outcome"] is None
        finally:
            release.set()
            (tmp_path / "release").touch()
    assert worker.finished.wait(8)
