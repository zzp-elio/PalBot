"""同一任务的连续留言、旧代际接手和已交付版本。"""

import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from types import SimpleNamespace

import pytest

from palbot import worker_runtime
from palbot.task_notifications import TaskNotifications
from palbot.task_store import TaskStoreError
from palbot.tasks import TaskCoordinator
from palbot.worker_runtime import WorkerSupervisor
from tests.test_runtime import reply, turn
from tests.test_task_tools import call
from tests.test_worker_e2e import components
from tests.test_worker_loop import wait_for

__all__ = ["components"]


def resume_from_checkpoint_child():
    from palbot.worker_main import main

    def create(**request):
        last = request["input"][-1]
        if last.get("type") == "function_call_output":
            assert "第一版" in last["output"] and "覆盖后的" not in last["output"]
            return turn(call("report_to_secretary", "resumed", kind="delivery",
                             text="已用固定检查点继续"))
        goal = next(
            item["content"] for item in reversed(request["input"])
            if isinstance(item.get("content"), str)
            and "检查点固定成果的只读副本" in item["content"]
        )
        path = goal.split("检查点固定成果的只读副本：\n", maxsplit=1)[1].splitlines()[0]
        assert path.startswith(sys.argv[1]) and Path(path).name == "result.txt"
        return turn(call("read_file", "checkpoint-copy", path=path))

    main(int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5],
         lambda: SimpleNamespace(responses=SimpleNamespace(create=create)))


def test_idle_messages_and_concurrent_continue_keep_same_owner(components):
    tasks, worker, dispatch = components
    old = tasks.store.register_task(
        scope="fixture", intent_id="old", generation="old", title="原任务", goal="原目标",
    )
    tid = old["task_id"]

    def submit_pair(action):
        barrier = Barrier(3)

        def send(n):
            barrier.wait(timeout=3)
            return tasks.control_task(tid, action, intent_id=f"{action}:{n}", message=str(n))

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(send, n) for n in (1, 2)]
            barrier.wait(timeout=3)
            return [future.result(timeout=4) for future in futures]

    submit_pair("message")
    dispatch.schedule_one()
    assert worker.snapshot() == {}
    continued = submit_pair("continue")
    assert len({item["run_id"] for item in continued}) == 1
    assert all(item["sub_id"] == old["sub_id"] and item["status"] == "open"
               for item in continued)
    assert continued[0]["run_id"] != old["run_id"]
    assert tasks.control_task(tid, "continue", intent_id="continue:1", message="1") == continued[0]
    pending = tasks.messages.pending("worker", task_id=tid)
    assert [m["sequence"] for m in pending] == [1, 2, 3, 4]
    assert [m["requirement_revision"] for m in pending] == [2, 3, 4, 5]
    with tasks.store._database() as db:
        assert [tuple(row) for row in db.execute(
            "SELECT status,outcome FROM runs ORDER BY rowid",
        )] == [("ended", "superseded_before_start"), ("queued", None)]


def test_append_after_report_signature_stays_pending(components, tmp_path, monkeypatch):
    tasks, worker, dispatch = components
    signed, release = Event(), Event()
    original = tasks.artifacts.commit_run_report

    def delayed(*args, **kwargs):
        receipt = original(*args, **kwargs)
        if kwargs["kind"] == "delivery":
            signed.set()
            assert release.wait(5)
        return receipt

    monkeypatch.setattr(tasks.artifacts, "commit_run_report", delayed)
    (tmp_path / "release").touch()
    session = tmp_path / "main.jsonl"
    original_task = tasks.delegate_task(
        session_path=session, call_id="initial", workspace=tmp_path, title="原稿", goal="草稿",
    )
    tid = original_task["task_id"]
    try:
        dispatch.schedule_one()
        assert signed.wait(5), worker.snapshot()
        assert tasks.get_task(tid)["deliveries"] == []
        tasks.control_task(tid, "message", intent_id="missed", message="请再补一个段落")
    finally:
        release.set()
    assert worker.finished.wait(8)
    detail = tasks.get_task(tid)
    (first,) = detail["deliveries"]
    assert first["requirement_revision"] == 1
    assert detail["status"] == "open" and detail["sub_id"] == original_task["sub_id"]
    assert detail["requirements_after_delivery"] == [{"revision": 2, "text": "请再补一个段落"}]
    (pending,) = tasks.messages.pending("worker", task_id=tid)
    assert pending["requirement_revision"] == 2 and pending["history_written_at"] is None
    (notice,) = TaskNotifications(tasks, session).stage()
    assert "第 1 条" in notice["content"]
    assert "第 2 条" not in notice["content"]

    (Path(detail["task_dir"]) / "result.txt").write_text("覆盖后的工作文件")
    dispatch.entrypoint = (
        "-c", "from tests.test_task_followups import resume_from_checkpoint_child; "
        "resume_from_checkpoint_child()", detail["task_dir"],
    )
    resumed = tasks.control_task(tid, "continue", intent_id="resume")
    assert resumed["sub_id"] == original_task["sub_id"]
    dispatch.schedule_one()
    wait_for(lambda: len(tasks.get_task(tid)["deliveries"]) == 2)
    assert worker.finished.wait(8)
    detail = tasks.get_task(tid)
    assert detail["deliveries"][1]["text"] == "已用固定检查点继续"
    assert detail["deliveries"][1]["requirement_revision"] == 2
    assert not detail["requirements_after_delivery"]
    assert tasks.artifacts.resolve_delivery_artifact(
        tid, first["delivery_id"], first["artifacts"][0]["artifact_id"],
    ).read_text() == "第一版"


def delivery_with_job_child():
    from palbot.worker_main import main

    rounds = 0

    def create(**_request):
        nonlocal rounds
        rounds += 1
        if rounds == 1:
            return turn(call("run_shell", "job", background=True, command=(
                "n=0; while [ ! -f stop-test-job ] && [ \"$n\" -lt 160 ]; do "
                "printf x >> counter; sleep 0.05; n=$((n + 1)); done"
            )))
        return turn(call("report_to_secretary", "finished", kind="delivery", text="第一版"))

    main(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4],
         lambda: SimpleNamespace(responses=SimpleNamespace(create=create)))


@pytest.mark.parametrize("edge", ["signed", "exited", "pause", "close", "restart"])
def test_explicit_continue_at_delivery_boundary(components, tmp_path, monkeypatch, edge):
    tasks, worker, dispatch = components
    signed, release = Event(), Event()
    commit = tasks.artifacts.commit_run_report
    settle = tasks.artifacts.reconcile_pending_report

    def after_signing(*args, **kwargs):
        receipt = commit(*args, **kwargs)
        if kwargs["kind"] == "delivery" and not signed.is_set():
            signed.set()
            assert release.wait(5)
        return receipt

    def leave_for_restart(*_args, **_kwargs):
        raise OSError("夹具模拟退出后尚未结算")

    monkeypatch.setattr(tasks.artifacts, "commit_run_report", after_signing)
    if edge == "restart":
        monkeypatch.setattr(tasks.artifacts, "reconcile_pending_report", leave_for_restart)
    next_entry = dispatch.entrypoint
    if edge == "signed":
        dispatch.entrypoint = (
            "-c", "from tests.test_task_followups import delivery_with_job_child; "
            "delivery_with_job_child()",
        )
    (tmp_path / "release").touch()
    original = tasks.delegate_task(
        session_path=tmp_path / "main.jsonl", call_id="draft", workspace=tmp_path,
        title="原稿", goal="第一节",
    )
    tid, rid = original["task_id"], original["run_id"]
    work = Path(tasks.get_task(tid)["task_dir"])

    def send(intent: str, content: str):
        return tasks.run_live_tool(
            "control_task", {"task_id": tid, "action": "continue", "message": content},
            intent_id=intent, attachments=(),
        )

    try:
        dispatch.schedule_one()
        assert signed.wait(5), worker.snapshot()
        if edge == "exited":
            release.set()
            assert worker.finished.wait(8)
        first = send("second", "补第二节")
        assert send("second", "补第二节") == first
        second = send("appendix", "附录用原图")
        assert first["run_id"] == second["run_id"]
        if edge != "exited":
            assert second["run_id"] == rid
        if edge in ("pause", "close"):
            tasks.control_task(tid, edge, intent_id="stop", message="把附录留着")
        elif edge == "signed":
            release.set()
            wait_for(lambda: worker.snapshot()["stage"] == "waiting_jobs")
            counter = work / "counter"
            wait_for(counter.exists)
            size = counter.stat().st_size
            wait_for(lambda: counter.stat().st_size > size)
            dispatch.schedule_one()
            assert not worker.finished.is_set() and tasks.get_task(tid)["run_id"] == rid
    finally:
        release.set()
        if edge == "signed" and work.exists():
            (work / "stop-test-job").touch()
    assert worker.finished.wait(8), worker.snapshot()
    if edge == "restart":
        monkeypatch.setattr(tasks.artifacts, "reconcile_pending_report", settle)
        restarted = TaskCoordinator(tasks.store)
        recovery = WorkerSupervisor(restarted)
        try:
            assert recovery.recover() == []
            assert restarted.get_task(tid)["execution"] == "ended"
            assert restarted.control_task(tid, "continue", intent_id="second",
                                          message="补第二节")["run_id"] == rid
            assert restarted.get_task(tid)["execution"] == "ended"
            fresh = restarted.control_task(tid, "continue", intent_id="new-after-restart")
            assert fresh["execution"] == "queued" and fresh["sub_id"] == original["sub_id"]
        finally:
            recovery.close()
        return
    detail = tasks.get_task(tid)
    assert detail["sub_id"] == original["sub_id"]
    (delivery,) = detail["deliveries"]
    assert delivery["run_id"] == rid and delivery["requirement_revision"] == 1
    pending = tasks.messages.pending("worker", task_id=tid)
    assert [m["text"] for m in pending if m["kind"] in ("continue", "requirement")][:2] == [
        "补第二节", "附录用原图",
    ]
    if edge in ("pause", "close"):
        assert detail["status"] == {"pause": "paused", "close": "closed"}[edge]
        assert detail["run_id"] == rid and detail["execution"] == "ended"
        dispatch.schedule_one()
        assert worker.snapshot()["run_id"] == rid
        return
    assert detail["run_id"] != rid and detail["execution"] == "queued"
    assert send("second", "补第二节")["run_id"] == first["run_id"]
    with tasks.store._database() as db:
        assert db.execute("SELECT count(*) FROM runs WHERE task_id=?", (tid,)).fetchone()[0] == 2
    if edge == "signed":
        (job,) = worker.job_results(rid)
        assert job["stopped"] and job["exit_code"] == 0
        size = (work / "counter").stat().st_size
    dispatch.entrypoint = next_entry
    dispatch.schedule_one()
    assert worker.finished.wait(8), worker.snapshot()
    assert [d["requirement_revision"] for d in tasks.get_task(tid)["deliveries"]] == [1, 3]
    if edge == "signed":
        assert (work / "counter").stat().st_size == size


def plain_finish_child():
    from palbot.worker_main import main

    def create(**request):
        if sys.argv[1] == "successor":
            texts = [item["content"] for item in request["input"] if item.get("role") == "user"]
            assert texts[-2].endswith("请继续补第二节")
            assert texts[-1].endswith("附录用原图")
            return turn(call("report_to_secretary", "continued", kind="delivery", text="已续做"))
        return turn(reply("本班做到这里。"))

    main(int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5],
         lambda: SimpleNamespace(responses=SimpleNamespace(create=create)))


@pytest.mark.parametrize("edge", [
    "continue", "message", "pause", "close", "restart", "failed", "unconfirmed",
])
def test_explicit_continue_at_plain_finish(components, tmp_path, monkeypatch, edge):
    tasks, worker, dispatch = components
    model_returned, empty, release = Event(), Event(), Event()
    original_dispatch = worker._dispatch
    original_reconcile = worker.reconcile
    group_alive = worker_runtime.group_alive
    unconfirmed_pid = None

    def after_last_read(context, request, *args):
        result = original_dispatch(context, request, *args)
        if request["kind"] == "request_ready":
            model_returned.set()
        if request["kind"] == "inbox" and model_returned.is_set() and not result:
            if not empty.is_set():
                empty.set()
                assert release.wait(5)
                if edge == "failed":
                    raise TaskStoreError("夹具模拟最后一条 RPC 失败")
        return result

    def reconcile(run_id, *, _finishing=False):
        if edge == "restart" and _finishing:
            return False
        return original_reconcile(run_id, _finishing=_finishing)

    def check_group(pid):
        return pid == unconfirmed_pid or group_alive(pid)

    monkeypatch.setattr(worker, "_dispatch", after_last_read)
    monkeypatch.setattr(worker, "reconcile", reconcile)
    if edge == "unconfirmed":
        monkeypatch.setattr(worker_runtime, "group_alive", check_group)
    entrypoint = (
        "-c", "from tests.test_task_followups import plain_finish_child; plain_finish_child()",
    )
    dispatch.entrypoint = (*entrypoint, "initial")
    original = tasks.delegate_task(
        session_path=tmp_path / "main.jsonl", call_id="draft", workspace=tmp_path,
        title="原稿", goal="第一节",
    )
    tid, rid = original["task_id"], original["run_id"]

    def send(intent, content):
        action = "message" if edge == "message" else "continue"
        return tasks.run_live_tool(
            "control_task", {"task_id": tid, "action": action, "message": content},
            intent_id=intent, attachments=(),
        )

    try:
        dispatch.schedule_one()
        assert empty.wait(5), worker.snapshot()
        first = send("second", "请继续补第二节")
        assert first["run_id"] == rid and first["execution"] == "running"
        assert send("second", "请继续补第二节") == first
        assert send("appendix", "附录用原图")["run_id"] == rid
        if edge in ("pause", "close"):
            tasks.control_task(tid, edge, intent_id="stop", message="先保留这些要求")
        if edge == "unconfirmed":
            with tasks.store._database() as db:
                unconfirmed_pid = db.execute(
                    "SELECT pid FROM worker_executions WHERE run_id=?", (rid,),
                ).fetchone()[0]
            assert unconfirmed_pid is not None
    finally:
        release.set()
    assert worker.finished.wait(8), worker.snapshot()
    detail = tasks.get_task(tid)
    assert detail["sub_id"] == original["sub_id"] and detail["deliveries"] == []
    pending = tasks.messages.pending("worker", task_id=tid)
    assert [m["text"] for m in pending[:2]] == ["请继续补第二节", "附录用原图"]
    assert [m["requirement_revision"] for m in pending[:2]] == [2, 3]
    if edge == "restart":
        restarted = TaskCoordinator(tasks.store)
        recovery = WorkerSupervisor(restarted)
        try:
            assert detail["execution"] == "running"
            assert recovery.recover() == []
            assert restarted.control_task(tid, "continue", intent_id="second",
                                          message="请继续补第二节")["run_id"] == rid
            assert restarted.get_task(tid)["outcome"] == "completed_no_report"
            assert restarted.get_task(tid)["execution"] == "ended"
            fresh = restarted.control_task(tid, "continue", intent_id="fresh")
            assert fresh["execution"] == "queued"
        finally:
            recovery.close()
        return
    if edge in ("message", "pause", "close", "failed"):
        assert detail["status"] == {"pause": "paused", "close": "closed"}.get(edge, "open")
        assert detail["run_id"] == rid and detail["execution"] == "ended"
        assert detail["outcome"] == ("failed" if edge == "failed" else "completed_no_report")
        if edge == "failed":
            assert "未安排后继班" in detail["continuation_blocked"]
        else:
            assert "continuation_blocked" not in detail
        dispatch.schedule_one()
        assert worker.snapshot()["run_id"] == rid
        return
    if edge == "unconfirmed":
        assert detail["execution"] == "running" and "等待核实" in detail["continuation_blocked"]
        assert not worker.reconcile(rid)
        with tasks.store._database() as db:
            assert db.execute("SELECT count(*) FROM runs").fetchone()[0] == 1
        unconfirmed_pid = None
        assert worker.reconcile(rid)
        detail = tasks.get_task(tid)
    assert detail["run_id"] != rid and detail["execution"] == "queued"
    assert send("second", "请继续补第二节")["run_id"] == rid
    dispatch.entrypoint = (*entrypoint, "successor")
    dispatch.schedule_one()
    assert worker.finished.wait(8), worker.snapshot()
    (delivery,) = tasks.get_task(tid)["deliveries"]
    assert delivery["run_id"] == detail["run_id"] and delivery["requirement_revision"] == 3
    assert worker.reconcile(rid)
    with tasks.store._database() as db:
        assert [tuple(row) for row in db.execute(
            "SELECT status,outcome FROM runs ORDER BY rowid",
        )] == [("ended", "completed_no_report"), ("ended", "reported_delivery")]
