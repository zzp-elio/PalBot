"""恢复只对账，真实临时进程丢失父端后停止写入。"""

import json
import os
import signal
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from palbot import runtime as runtime_module
from palbot import tools, worker_runtime
from palbot.config import Config
from palbot.runtime import TurnView, open_runtime
from palbot.session import load_history
from palbot.task_notifications import TaskDispatch, TaskNotifications
from palbot.task_outbox import SendResult
from palbot.task_store import TaskStore, TaskStoreError
from palbot.tasks import TaskCoordinator
from palbot.worker_runtime import WorkerSupervisor
from palbot.worker_shell import group_alive
from tests.test_runtime import reply, turn
from tests.test_worker_concurrency import child_options
from tests.test_worker_loop import launch, wait_for


def register(store, label, *, repo=None):
    return store.register_task(
        scope="fixture", intent_id=label, generation="old",
        title=label, goal=f"tag-{label}", repo_path=repo,
    )


def frozen_report(tasks, record, report_id, text, *, kind="delivery", settle=False):
    task_id, run_id = record["task_id"], record["run_id"]
    task_dir = Path(tasks.store.get_task(task_id)["task_dir"])
    task_dir.mkdir(parents=True, exist_ok=True)
    source = task_dir / "result.txt"
    source.write_text(text)
    with tasks.store._write() as db:
        db.execute("UPDATE runs SET status='running' WHERE run_id=?", (run_id,))
        db.execute(
            "INSERT OR IGNORE INTO worker_executions(run_id,nonce,revision,stopped)"
            " VALUES(?, 'fixture', 1, 1)", (run_id,),
        )
    artifact = tasks.artifacts.snapshot(task_id, run_id, source, revision=1, creator="fixture")
    tasks.artifacts.commit_run_report(
        task_id, run_id, report_id, kind=kind, text=text, revision=1,
        artifact_ids=(artifact["artifact_id"],),
    )
    if settle:
        tasks.artifacts.reconcile_pending_report(task_id, report_id, confirm_exit=lambda *_: True)
    return tasks.artifacts.root / artifact["artifact_id"] / artifact["name"]


@pytest.mark.parametrize("closed", [False, True])
def test_ack_recovery_falls_back_from_bad_checkpoints_and_keeps_intent(tmp_path, closed):
    db_path, task_root = tmp_path / "tasks.sqlite", tmp_path / "tasks"
    with closing(TaskStore(db_path, task_root)) as store:
        tasks = TaskCoordinator(store)
        original = register(store, "original")
        task_id = original["task_id"]
        run_id = original["run_id"]
        first = frozen_report(tasks, original, "delivery-1", "第一版", settle=True)
        record = tasks.control_task(task_id, "continue", intent_id="fresh")
        checkpoint = frozen_report(tasks, record, "checkpoint", "内容一", kind="note")
        checkpoint.write_text("内容二")
        last = frozen_report(tasks, record, "delivery-2", "第二版")
        last.unlink()
        action = "close" if closed else "pause"
        tasks.control_task(task_id, action, intent_id="stop")
        orphan = tasks.artifacts.root / "orphan" / "file"
        orphan.parent.mkdir()
        orphan.write_text("无登记字节")
    with closing(TaskStore(db_path, task_root)) as store:
        tasks = TaskCoordinator(store)
        workers = WorkerSupervisor(tasks)
        assert workers.recover() == workers.recover() == []
        tasks.artifacts.recover()
        detail = tasks.get_task(task_id)
        assert detail["sub_id"] == original["sub_id"] and detail["run_id"] != run_id
        assert detail["status"] == ("closed" if closed else "paused")
        assert detail["outcome"] == "interrupted"
        assert detail["last_checkpoint"]["checkpoint_id"] == "delivery-1"
        assert detail["last_checkpoint"]["source"] == "delivery"
        staged = tasks.artifacts.stage_checkpoint(task_id, "delivery-1", Path(detail["task_dir"]))
        assert staged[0].read_bytes() == first.read_bytes()
        assert [item["delivery_id"] for item in detail["deliveries"]] == ["delivery-1"]
        assert tasks.artifacts.report_receipt(task_id, "delivery-2")["settled"] is False
        assert [issue["kind"] for issue in detail["recovery_issues"]].count("report") == 1
        assert {issue["kind"] for issue in store.recovery_issues()} == {"orphan_artifact"}
        assert orphan.exists()
        notices = TaskNotifications(tasks, tmp_path / "main.jsonl")
        assert len(notices.stage()) == 1 and not notices.stage()
        outbox_id, = tasks.outbox.ready(now=0)
        claimed = tasks.outbox.claim_outbox(outbox_id, now=0)
        assert claimed["payload"]["text"].endswith("本版依据到第 1 条要求。")
        tasks.outbox.complete_outbox(outbox_id, 0, claimed["claim_id"],
                                     SendResult("sent", "tg:7:1"))


def staged_content_child():
    from palbot.worker_main import Worker, main

    receipt = Path(sys.argv[1])
    run = Worker.run

    def capture(worker, start, client_factory):
        context = start["context"]
        receipt.write_text(json.dumps({
            "pid": os.getpid(),
            "run_id": context["run_id"],
            "goal": start["goal"],
            "files": [[path, Path(path).read_text()] for path in context["attachment_paths"]],
        }))
        run(worker, start, client_factory)

    Worker.run = capture
    main(int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5],
         lambda: SimpleNamespace(responses=SimpleNamespace(create=lambda **_: turn(reply("已读")))))


@pytest.mark.parametrize(("case", "expected_id"), [
    ("missing", "delivery-2"),
    ("bad-hash", "delivery-2"),
    ("valid", "note-3"),
    ("all-notes-bad", "delivery-2"),
    ("no-notes", "delivery-2"),
    ("latest-delivery-bad", "delivery-1"),
])
def test_resume_uses_latest_verified_fixed_content(tmp_path, case, expected_id):
    db_path, task_root = tmp_path / "tasks.sqlite", tmp_path / "tasks"
    with closing(TaskStore(db_path, task_root)) as store:
        tasks = TaskCoordinator(store)
        first = register(store, "initial")
        task_id = first["task_id"]
        if case != "no-notes":
            early_note = frozen_report(tasks, first, "note-1", "旧检查点", kind="note")
            if case == "all-notes-bad":
                early_note.unlink()
        older = frozen_report(tasks, first, "delivery-1", "固定一版", settle=True)
        second = tasks.control_task(task_id, "continue", intent_id="second")
        newer = frozen_report(tasks, second, "delivery-2", "固定二版", settle=True)
        if case == "latest-delivery-bad":
            newer.write_text("损坏二版")
        if case != "no-notes":
            third = tasks.control_task(task_id, "continue", intent_id="third")
            last_note = frozen_report(tasks, third, "note-3", "最新检查点", kind="note")
            if case in ("missing", "all-notes-bad", "latest-delivery-bad"):
                last_note.unlink()
            elif case == "bad-hash":
                last_note.write_text("损坏检查点")

    with closing(TaskStore(db_path, task_root)) as store:
        tasks = TaskCoordinator(store)
        supervisor = WorkerSupervisor(tasks)
        assert supervisor.recover() == []
        tasks.artifacts.recover()
        detail = tasks.get_task(task_id)
        checkpoint = detail["last_checkpoint"]
        assert checkpoint["checkpoint_id"] == expected_id
        assert tasks.artifacts.assess_delivery(task_id, "delivery-2") is (
            case != "latest-delivery-bad"
        )
        assert tasks.artifacts.resolve_delivery_artifact(
            task_id, "delivery-1", older.parent.name,
        ).read_text() == "固定一版"
        with pytest.raises(TaskStoreError):
            tasks.artifacts.resolve_delivery_artifact(task_id, "delivery-1", newer.parent.name)

    # 再重开一次，再次核验时原班和版本不变化。
    with closing(TaskStore(db_path, task_root)) as store:
        tasks = TaskCoordinator(store)
        supervisor = WorkerSupervisor(tasks)
        assert supervisor.recover() == []
        tasks.artifacts.recover()
        reopened = tasks.get_task(task_id)
        for field in ("run_id", "sub_id", "last_checkpoint", "deliveries"):
            assert reopened[field] == detail[field]
        for issue in detail.get("recovery_issues", ()):
            assert issue in reopened["recovery_issues"]
        assert len(reopened.get("recovery_issues", ())) == len(detail.get("recovery_issues", ()))
        capture = tmp_path / "staged-content.json"
        dispatch = TaskDispatch(
            tasks, supervisor, model="fake", api_key="fake", base_url="https://fixture.invalid",
            environment=os.environ,
            entrypoint=("-c", "from tests.test_task_recovery import staged_content_child; "
                        "staged_content_child()", str(capture)),
            import_path=os.pathsep.join((os.getcwd(), os.environ["PYTHONPATH"])),
        )
        try:
            assert not dispatch.schedule_one() and not capture.exists()
            resumed = tasks.control_task(task_id, "continue", intent_id="fresh-explicit")
            repeated = tasks.control_task(task_id, "continue", intent_id="fresh-repeat")
            assert resumed["run_id"] == repeated["run_id"] != detail["run_id"]
            assert resumed["sub_id"] == detail["sub_id"] == first["sub_id"]
            assert dispatch.schedule_one()
            assert supervisor.finished.wait(10), supervisor.snapshot()
            assert not dispatch.schedule_one()
            payload = json.loads(capture.read_text())
            assert payload["run_id"] == resumed["run_id"]
            assert expected_id in payload["goal"]
            (path, content), = payload["files"]
            assert Path(path).is_relative_to(task_root / task_id)
            assert content == checkpoint["text"] and Path(path).read_text() == content
            with store._database() as db:
                (record,) = db.execute(
                    "SELECT pid,checkpoint_id,stopped FROM worker_executions"
                    " WHERE run_id=? AND nonce!='fixture'", (resumed["run_id"],),
                ).fetchall()
            assert tuple(record) == (payload["pid"], expected_id, 1)
        finally:
            dispatch.close()
            if capture.exists():
                pid = json.loads(capture.read_text())["pid"]
                wait_for(lambda: not group_alive(pid), timeout=5)


def test_late_delivery_settlement_does_not_reorder_frozen_content(tmp_path):
    with closing(TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        task = register(store, "closing")
        task_id = task["task_id"]
        frozen_report(tasks, task, "delivery", "待结算")
        assert tasks.artifacts.latest_checkpoint(task_id) is None
        after = frozen_report(tasks, task, "closing-note", "收尾文件", kind="note")
        tasks.artifacts.reconcile_pending_report(task_id, "delivery", confirm_exit=lambda *_: True)
        assert tasks.artifacts.latest_checkpoint(task_id)["checkpoint_id"] == "closing-note"
        after.unlink()
        assert tasks.artifacts.latest_checkpoint(task_id)["checkpoint_id"] == "delivery"


def test_settled_delivery_with_missing_bytes_preserves_versions_and_stops_unsent(tmp_path):
    with closing(TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        task = register(store, "first")
        task_id = task["task_id"]
        first = frozen_report(tasks, task, "v1", "第一版", settle=True)
        later = tasks.control_task(task_id, "continue", intent_id="next")
        second = frozen_report(tasks, later, "v2", "第二版", settle=True)
        notices = TaskNotifications(tasks, tmp_path / "main.jsonl")
        assert notices.stage() and notices.stage()
        first_outbox, second_outbox = tasks.outbox.ready(now=0)
        claim = tasks.outbox.claim_outbox(second_outbox, now=0)
        tasks.outbox.complete_outbox(second_outbox, 0, claim["claim_id"],
                                     SendResult("sent", "tg:7:2"))
        second.unlink()
        tasks.artifacts.recover()
        tasks.outbox.reject_unavailable_deliveries()
        detail = tasks.get_task(task_id)
        validity = [(row["version"], row["verified"]) for row in detail["deliveries"]]
        assert validity == [(1, True), (2, False)]
        assert detail["last_valid_delivery"]["delivery_id"] == "v1"
        assert tasks.outbox.parts(second_outbox)[0]["receipt"] == "tg:7:2"
        assert tasks.outbox.ready(now=1) == [first_outbox]
        with pytest.raises(TaskStoreError, match="缺失"):
            tasks.artifacts.resolve_delivery_artifact(task_id, "v2", second.parent.name)
        assert tasks.artifacts.resolve_delivery_artifact(task_id, "v1", first.parent.name) == first


@pytest.mark.parametrize("point", ["history", "request", "effect"])
def test_open_runtime_recovers_without_model_or_tool_replay(tmp_path, monkeypatch, point):
    db_path, task_root = tmp_path / "tasks.sqlite", tmp_path / "tasks"
    session = tmp_path / "main.jsonl"
    config = Config(
        "fake", "https://fixture.invalid", "fake", tmp_path, session, stt_provider="none",
    )
    secretary_requests = []
    monkeypatch.setattr(runtime_module, "load_environment", dict)
    monkeypatch.setattr(runtime_module, "load_config", lambda: config)
    monkeypatch.setattr(runtime_module, "setup_logging", lambda *_a, **_kw: None)
    monkeypatch.setattr(runtime_module, "make_tavily_search", lambda: None)
    monkeypatch.setattr(runtime_module, "OpenAI", lambda **_kw: object())
    monkeypatch.setattr(runtime_module, "agent_loop",
                        lambda *_a, **_kw: secretary_requests.append(1))
    monkeypatch.setattr(runtime_module, "TaskDispatch", lambda *a, **kw: TaskDispatch(
        *a, **kw, **child_options(tmp_path),
    ))
    for name in ("_WORKSPACE", "_PERMISSION_MODE", "_SANDBOX_TERMINAL", "_APPROVAL_MEMORY"):
        monkeypatch.setattr(tools, name, getattr(tools, name))
    with closing(TaskStore(db_path, task_root)) as store:
        pending = register(store, "fresh")
        orig = TaskCoordinator(store)
        ids = ("tg:7:1", "tg:7:2")
        assert orig.messages.accept_telegram(ids)
        orig.messages.write_telegram_history(
            session, "old-turn", ids, {"role": "user", "content": "原文"},
        )
        if point != "history":
            orig.messages.start_request("attempt", ids, telegram=True)
        effect_file = tmp_path / "effect"
        if point == "effect":
            orig.messages.finish_request("attempt")
            orig.messages.begin_effect("attempt", "call", "digest")
            effect_file.write_text("已产生一次效果")
    with open_runtime("telegram", task_db_path=db_path, task_root=task_root) as runtime:
        runtime.start(TurnView())
        original = runtime.tasks.get_task(pending["task_id"])
        assert original["execution"] == "queued"
        assert not runtime.task_dispatch.schedule_one()
        assert not (tmp_path / "entered-fresh").exists() and not secretary_requests
        assert runtime.history[-1]["input_source"] == "recovered_unhandled_telegram"
        assert load_history(session)[-1]["source_message_ids"] == list(ids)
        with runtime.tasks.store._database() as db:
            assert [tuple(row) for row in db.execute(
                "SELECT status,handled_at FROM request_attempts",
            )] == ([] if point == "history" else [
                ("finished" if point == "effect" else "unknown", None),
            ])
            assert [row[0] for row in db.execute("SELECT status FROM task_effects")] == (
                ["unknown"] if point == "effect" else []
            )
        if point == "effect":
            assert effect_file.read_text() == "已产生一次效果"
        (tmp_path / "release-fresh").touch()
        task_id = original["task_id"]
        receipts = [runtime.tasks.control_task(task_id, "continue", intent_id=key)
                    for key in ("new", "new")]
        assert receipts[0]["run_id"] == receipts[1]["run_id"] != pending["run_id"]
        assert receipts[0]["sub_id"] == pending["sub_id"]
        wait_for(lambda: runtime.tasks.get_task(task_id)["outcome"] == "reported_delivery")
        with runtime.tasks.store._database() as db:
            assert db.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 2
        assert not secretary_requests


def crash_parent(base, phase):
    """只在自建临时子进程中执行，由测试从外部在指定窗口杀父进程。"""
    store = TaskStore(base / "tasks.sqlite", base / "tasks")
    tasks = TaskCoordinator(store)
    supervisor = WorkerSupervisor(tasks)
    receive, send = worker_runtime.receive, worker_runtime.send
    popen = subprocess.Popen

    def observe(*args, **kwargs):
        process = popen(*args, **kwargs)
        if args[0][0] == sys.executable:
            (base / "worker.pid").write_text(str(process.pid))
        return process

    def block():
        (base / "barrier").touch()
        time.sleep(25)
        raise RuntimeError("未杀到父端")

    def incoming(channel):
        message = receive(channel)
        if phase == "before_identity" and message.get("kind") == "hello":
            block()
        return message

    def outgoing(channel, message):
        if phase == "before_permit" and message.get("kind") == "permit":
            block()
        return send(channel, message)

    # spooled 时整个命令已经写完，正式 Shell 结果还没进入账本。
    if phase == "spooled":
        supervisor._job_done = lambda *_: block()
    worker_runtime.receive, worker_runtime.send = incoming, outgoing
    subprocess.Popen = observe
    mode = "shell" if phase == "spooled" else "write"
    if phase != "writing":
        launch((tasks, supervisor), base, mode)
    else:
        context, _ = launch((tasks, supervisor), base, mode)
        wait_for((context.task_dir / "counter").exists)
        (base / "counter-path").write_text(str(context.task_dir / "counter"))
        block()
    time.sleep(30)


@pytest.mark.parametrize("phase", ["before_identity", "before_permit", "writing", "spooled"])
def test_real_parent_death_is_reconciled_without_a_new_worker(tmp_path, phase):
    cmd = [sys.executable, "-c", (
        "from pathlib import Path; import sys; "
        "from tests.test_task_recovery import crash_parent; "
        "crash_parent(Path(sys.argv[1]), sys.argv[2])"
    ), str(tmp_path), phase]
    with subprocess.Popen(cmd, stderr=subprocess.PIPE) as parent:
        (tmp_path / "parent.pid").write_text(str(parent.pid))
        try:
            wait_for((tmp_path / "barrier").exists, timeout=9)
            parent.kill()
            assert parent.wait(timeout=5) == -signal.SIGKILL
        finally:
            if parent.poll() is None:
                parent.kill()
                parent.wait(timeout=5)
    with closing(TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        supervisor = WorkerSupervisor(tasks)
        with store._database() as db:
            old = db.execute("SELECT * FROM worker_executions").fetchone()
            job = db.execute("SELECT * FROM worker_jobs").fetchone()
        tracked = {int((tmp_path / "worker.pid").read_text())}
        if job:
            tracked.add(job["pid"])
        try:
            wait_for(lambda: all(not group_alive(pid) for pid in tracked), timeout=10)
            if phase == "before_identity":
                assert supervisor.recover() == [old["run_id"]]
                assert store.active_worker_ids() == {old["run_id"]}
            else:
                assert supervisor.recover() == [] and not store.active_worker_ids()
                task_id = store.task_for_run(old["run_id"])
                assert tasks.get_task(task_id)["outcome"] == "interrupted"
            if phase.startswith("before"):
                assert not (tmp_path / "write.txt").exists()
                assert job is None
            if phase == "spooled":
                result, = supervisor.job_results(old["run_id"])
                assert result["exit_code"] is None and "未确认" in result["summary"]
                assert Path(result["output_path"]).read_bytes() == b"job-output"
            if phase == "writing":
                counter = Path((tmp_path / "counter-path").read_text())
                before = counter.read_bytes()
                time.sleep(0.15)
                assert counter.read_bytes() == before
            assert not supervisor.assigned_run_id
        finally:
            for pid in tracked:
                # 退出已证实便不发信号。仍在的组只来自本测试的启动见证。
                if group_alive(pid):
                    os.killpg(pid, signal.SIGKILL)
            wait_for(lambda: all(not group_alive(pid) for pid in tracked), timeout=5)


def test_missing_execution_identity_keeps_seat(tmp_path):
    with closing(TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
        original = register(store, "old", repo=tmp_path)
        with store._write() as db:
            db.execute("UPDATE runs SET status='running' WHERE run_id=?", (original["run_id"],))
        tasks = TaskCoordinator(store)
        assert WorkerSupervisor(tasks).recover() == [original["run_id"]]
        assert store.active_worker_ids() == {original["run_id"]}
        assert tasks.get_task(original["task_id"])["recovery_issues"][0]["kind"] == "stop_check"


def test_pid_in_other_group_is_unknown_and_receives_no_signal(tmp_path, monkeypatch):
    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"]) as foreign:
        try:
            assert os.getpgid(foreign.pid) != foreign.pid
            signals = []
            monkeypatch.setattr("palbot.worker_shell.os.killpg",
                                lambda *args: signals.append(args))
            with closing(TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
                old = register(store, "reused")
                with store._write() as db:
                    db.execute("UPDATE runs SET status='running' WHERE run_id=?", (old["run_id"],))
                    db.execute(
                        "INSERT INTO worker_executions(run_id,nonce,revision,pid)"
                        " VALUES(?, 'old-process-identity', 1, ?)", (old["run_id"], foreign.pid),
                    )
                assert WorkerSupervisor(TaskCoordinator(store)).recover() == [old["run_id"]]
                assert foreign.poll() is None and not signals
        finally:
            foreign.terminate()
            foreign.wait(timeout=4)


def test_group_leader_gone_keeps_seat_while_member_writes(tmp_path):
    # Shell 看守提前退出的异常边界。自身子进程在同组继续写，直到测试放行。
    program = """
import os, sys, time
from pathlib import Path
p = Path(sys.argv[1])
if os.fork():
    os._exit(0)
(p / 'member.pid').write_text(str(os.getpid()))
until = time.monotonic() + 12
while not (p / 'release').exists() and time.monotonic() < until:
    with (p / 'witness').open('a') as stream:
        stream.write('x')
    time.sleep(0.04)
"""
    with subprocess.Popen([sys.executable, "-c", program, str(tmp_path)],
                          start_new_session=True) as leader:
        try:
            assert leader.wait(timeout=5) == 0
            wait_for((tmp_path / "witness").exists)
            with closing(TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
                old = register(store, "orphan-job")
                with store._write() as db:
                    db.execute("UPDATE runs SET status='running' WHERE run_id=?", (old["run_id"],))
                    db.execute(
                        "INSERT INTO worker_executions(run_id,nonce,revision,stopped)"
                        " VALUES(?, 'old', 1, 1)", (old["run_id"],),
                    )
                    tasks = TaskCoordinator(store)
                    supervisor = WorkerSupervisor(tasks)
                    output = supervisor.root / old["run_id"] / "1.log"
                    output.parent.mkdir(parents=True)
                    output.write_text("已转存的日志")
                    db.execute(
                        "INSERT INTO worker_jobs(run_id,job_id,call_id,pid,output_path)"
                        " VALUES(?, '1', 'shell', ?, ?)", (old["run_id"], leader.pid, str(output)),
                    )
                assert supervisor.recover() == [old["run_id"]]
                assert store.active_worker_ids() == {old["run_id"]}
                assert output.exists()
                (tmp_path / "release").touch()
                wait_for(lambda: not group_alive(leader.pid), timeout=8)
                assert supervisor.recover() == []
                assert supervisor.job_results(old["run_id"])[0]["stopped"]
        finally:
            (tmp_path / "release").touch()
            if group_alive(leader.pid):
                os.killpg(leader.pid, signal.SIGKILL)
                wait_for(lambda: not group_alive(leader.pid), timeout=6)
