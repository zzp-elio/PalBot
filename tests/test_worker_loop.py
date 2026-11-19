"""内部 Worker 的假模型夹具和真实解释器回归。"""

import json
import os
import sys
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from openai.types.responses import ResponseFunctionToolCall

from palbot.session import load_history
from palbot.task_store import TaskStore
from palbot.tasks import TaskCoordinator
from palbot.tool_context import ToolContext
from palbot.worker_runtime import WorkerSupervisor
from tests.test_runtime import reply, turn


def _call(name, round_no, **args):
    return ResponseFunctionToolCall(
        type="function_call", call_id=f"call-{round_no}", name=name, arguments=json.dumps(args),
    )


def fake_child():
    from palbot.worker_main import main

    mode, witness = sys.argv[1:3]
    rounds = 0

    def create(**request):
        nonlocal rounds
        rounds += 1
        Path(witness).write_text(f"{os.getpid()}:{rounds}")
        if mode == "blocked" or mode == "cancel" and rounds == 52:
            time.sleep(30)
        if mode == "error":
            raise RuntimeError("fake client failure")
        if mode == "tool_error" and rounds == 1:
            return turn(_call("read_file", rounds, path="missing.txt"))
        if mode in ("long", "cancel") and rounds <= 56:
            return turn(_call("write_file", rounds, path="progress", content=str(rounds)))
        if mode in ("long", "checkpoint"):
            if mode == "checkpoint" and rounds == 1:
                return turn(_call("write_file", rounds, path="progress", content="checkpoint"))
            if mode == "checkpoint" and rounds == 2:
                return turn(_call("report_to_secretary", rounds, kind="note",
                                  text="阶段性", artifact_refs=["progress"]))
            return turn(_call("report_to_secretary", rounds, kind="delivery", text="完成"),
                        _call("write_file", "skipped", path="should-not-exist", content="no"))
        if mode == "question":
            return turn(_call("report_to_secretary", rounds, kind="question", text="用哪张图？"))
        if mode == "shell":
            if rounds == 1:
                return turn(_call("run_shell", rounds, command="sleep 0.3; printf job-output",
                                  background=True))
            if any("job-output" in str(item.get("content")) for item in request["input"]):
                return turn(_call("report_to_secretary", rounds, kind="delivery", text="已读结果"))
        if mode in ("write", "pause", "pause_after_delivery", "approval") and rounds == 1:
            command = (
                "sleep 0.4; printf approved-output" if mode == "approval" else
                "trap '' TERM; while :; do printf x >> counter; sleep 0.05; done &"
            )
            return turn(_call("run_shell", rounds, command=command, background=True))
        if mode == "pause_after_delivery":
            if rounds == 2:
                return turn(_call("report_to_secretary", rounds, kind="delivery", text="存好了"))
            if rounds == 3 and any(
                "正式报告已签收" in str(item.get("content")) for item in request["input"]
            ):
                return turn(
                    _call("job_kill", "stop-job", job_id="1"),
                    _call("write_file", "save-after-stop", path="progress", content="已收尾"),
                    _call("report_to_secretary", "note-after-stop", kind="note",
                          text="已收尾", artifact_refs=["progress"]),
                )
        if mode == "approval" and rounds == 2:
            return turn(_call("write_file", rounds, path="approved", content="approved value"))
        if mode == "approval_setup" and rounds == 1:
            return turn(_call("run_shell", rounds, command="sleep 1.4; printf setup",
                              background=True))
        if mode == "approval_setup" and rounds == 2:
            while not (Path(witness).parent / "approval-ready").exists():
                time.sleep(0.025)
            return turn(_call("write_file", "ask", path="approved", content="approved value"))
        if mode == "pause" and any(
            "请停止新工作" in str(item.get("content")) for item in request["input"]
        ):
            return turn(_call("job_kill", "stop-job", job_id="1"),
                        _call("report_to_secretary", "stop-report", kind="stopped", text="停了"))
        return turn(reply("本轮结束"))

    main(int(sys.argv[3]), int(sys.argv[4]), sys.argv[5], sys.argv[6],
         lambda: SimpleNamespace(responses=SimpleNamespace(create=create)))


@pytest.fixture
def setup(tmp_path):
    with closing(TaskStore(tmp_path / "private" / "tasks.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        supervisor = WorkerSupervisor(tasks)
        try:
            yield tasks, supervisor
        finally:
            supervisor.close()


def launch(setup, tmp_path, mode, *, max_rounds=None, permission_mode="turbo",
           entry=None):
    tasks, supervisor = setup
    rec = tasks.store.register_task(
        scope="fixture", intent_id=mode, generation=tasks.generation, title="任务", goal="测试",
    )
    task = tasks.get_task(rec["task_id"])
    context = ToolContext(rec["task_id"], rec["sub_id"], rec["run_id"],
                          Path(task["task_dir"]), "test", permission_mode=permission_mode)
    witness = tmp_path / f"{mode}.txt"
    supervisor.start(
        context, model="fake", environment=os.environ, max_rounds=max_rounds,
        entrypoint=entry or ("-c", "from tests.test_worker_loop import fake_child; fake_child()",
                             mode, str(witness)),
        import_path=os.pathsep.join([os.getcwd(), os.environ["PYTHONPATH"]]),
    )
    return context, witness


def wait_for(predicate, timeout=7):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.025)
    pytest.fail("Worker 未在时限内到达预期状态")


@pytest.mark.parametrize(("mode", "limit", "outcome", "rounds"), [
    ("long", None, "reported_delivery", 57),
    ("checkpoint", None, "reported_delivery", 3),
    ("question", None, "awaiting_input", 1),
    ("normal", None, "completed_no_report", 1),
    ("normal", 1, "completed_no_report", 1),
    ("long", 3, "limit_reached", 3),
    ("error", None, "failed", 1),
    ("tool_error", None, "failed", 2),
])
def test_worker_loop_outcomes(setup, tmp_path, mode, limit, outcome, rounds):
    tasks, supervisor = setup
    context, witness = launch(setup, tmp_path, mode, max_rounds=limit)
    assert supervisor.finished.wait(12), supervisor.snapshot()
    task = tasks.get_task(context.task_id)
    assert task["outcome"] == outcome
    pid, count = map(int, witness.read_text().split(":"))
    assert pid != os.getpid() and count == rounds
    assert not (context.task_dir / "should-not-exist").exists()
    assert not (Path.home() / ".palbot" / "palbot.lock").exists()
    assert not (Path.home() / ".palbot" / "main.jsonl").exists()
    if mode == "checkpoint":
        assert supervisor.snapshot()["last_checkpoint_id"]
    if mode == "question":
        assert supervisor.snapshot()["task_status"] == "needs_input"
    if mode == "long" and limit is None:
        history = load_history(supervisor.root / f"{context.sub_id}.jsonl")
        assert [item["call_id"] for item in history if item.get("type") == "function_call"] == [
            item["call_id"] for item in history if item.get("type") == "function_call_output"
        ]


def test_explicit_cancellation_still_works_after_fifty_rounds(setup, tmp_path):
    tasks, supervisor = setup
    context, witness = launch(setup, tmp_path, "cancel")
    wait_for(lambda: witness.exists() and witness.read_text().endswith(":52"))
    assert supervisor.snapshot()["stage"] == "request"
    supervisor.force_stop(context.run_id)
    assert supervisor.finished.wait(10)
    assert tasks.get_task(context.task_id)["outcome"] == "interrupted"
    assert (context.task_dir / "progress").read_text() == "51"


def test_next_run_reads_prior_checkpoint_while_model_is_waiting(setup, tmp_path):
    from dataclasses import replace

    tasks, supervisor = setup
    context, _ = launch(setup, tmp_path, "checkpoint")
    assert supervisor.finished.wait(12)
    checkpoint = tasks.get_task(context.task_id)["last_checkpoint"]["checkpoint_id"]
    continuation = tasks.store.queue_continue(
        context.task_id, scope="fixture", intent_id="another-run", generation=tasks.generation,
    )
    witness = tmp_path / "another-run"
    new_run = continuation["run_id"]
    supervisor.start(
        replace(context, run_id=new_run), model="fake", environment=os.environ,
        entrypoint=("-c", "from tests.test_worker_loop import fake_child; fake_child()",
                    "blocked", str(witness)),
        import_path=os.pathsep.join([os.getcwd(), os.environ["PYTHONPATH"]]),
    )
    wait_for(witness.exists)
    supervisor.pause(replace(context, run_id=new_run))
    snapshot = supervisor.snapshot()
    assert snapshot["stage"] == "request" and snapshot["last_checkpoint_id"] == checkpoint
    assert snapshot["stop_requested"] and not supervisor.finished.is_set()
    supervisor.force_stop(new_run)
    assert supervisor.finished.wait(10)
