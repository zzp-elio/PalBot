"""证据型提醒去重，交给既有的秘书和 Telegram 出站。"""

import asyncio
import logging
import os
import sys
from contextlib import closing
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

from palbot.runtime import Runtime
from palbot.task_messages import insert_message
from palbot.task_notifications import TaskDispatch
from palbot.task_outbox import SendResult
from palbot.task_store import TaskStore
from palbot.tasks import TaskCoordinator
from palbot.worker_runtime import WorkerSupervisor
from palbot.worker_shell import group_alive
from tests.test_runtime import reply, turn, until
from tests.test_telegram import attach_fake_bot
from tests.test_worker_concurrency import delegate, wait_release
from tests.test_worker_e2e import telegram_input
from tests.test_worker_loop import _call, launch, wait_for


def monitored_child():
    from palbot.worker_main import main

    root, mode = Path(sys.argv[1]), sys.argv[2]
    rounds = 0

    def create(**_):
        nonlocal rounds
        rounds += 1
        (root / "worker.pid").write_text(str(os.getpid()))
        if mode == "stream":
            return iter([SimpleNamespace(type="response.output_text.delta", output_index=0,
                                         delta="尚未完成")])
        if mode == "reads":
            if rounds == 1:
                return turn(_call("write_file", rounds, path="stable.txt", content="同内容"))
            if rounds < 7:
                return turn(_call("read_file", rounds, path="stable.txt"))
        else:
            if rounds == 7:
                return turn(_call("write_file", rounds, path="recovered", content="进展"))
            if rounds < 12:
                return turn(_call("read_file", rounds, path="absent.txt"))
        (root / "ready").touch()
        wait_release(root, "observe")
        return turn(reply("结束"))

    main(int(sys.argv[3]), int(sys.argv[4]), sys.argv[5], sys.argv[6],
         lambda: SimpleNamespace(responses=SimpleNamespace(create=create)))


def options(tmp_path, mode):
    return {
        "entrypoint": ("-c", "from tests.test_worker_monitor import monitored_child;"
                       "monitored_child()", str(tmp_path), mode),
        "import_path": os.pathsep.join((os.getcwd(), os.environ["PYTHONPATH"])),
    }


@pytest.mark.parametrize(("mode", "count"), [("errors", 2), ("reads", 1)])
def test_repeat_evidence_is_durable_and_rearms_on_real_progress(tmp_path, mode, count):
    db_path, root = tmp_path / "tasks.sqlite", tmp_path / "tasks"
    with closing(TaskStore(db_path, root)) as store:
        tasks = TaskCoordinator(store)
        supervisor = WorkerSupervisor(tasks)
        dispatch = TaskDispatch(
            tasks, supervisor, model="fake", api_key="fake", base_url="https://fixture.invalid",
            environment=os.environ, **options(tmp_path, mode),
        )
        record = delegate(tasks, tmp_path, mode)
        try:
            assert dispatch.schedule_one()
            wait_for((tmp_path / "ready").exists, timeout=10)
            rows = tasks.messages.pending("secretary")
            assert len(rows) == count and {row["kind"] for row in rows} == {"attention"}
            assert all(row["run_id"] == record["run_id"] for row in rows)
            assert len({row["event_id"] for row in rows}) == count
            assert all(("同类失败" if mode == "errors" else "结果未变化") in row["text"]
                       for row in rows)
            snapshot = tasks.get_worker_progress(sub_id=record["sub_id"])["progress"]
            assert snapshot["live"] and snapshot["stage"] == "request"
            assert snapshot["last_result"]["outcome"] == ("error" if mode == "errors" else "ok")
        finally:
            (tmp_path / "release-observe").touch()
            try:
                assert supervisor.finished.wait(10)
            finally:
                dispatch.close()
            pid = int((tmp_path / "worker.pid").read_text())
            wait_for(lambda: not group_alive(pid))
    with closing(TaskStore(db_path, root)) as store:
        reopened = TaskCoordinator(store)
        worker = WorkerSupervisor(reopened)
        assert worker.recover() == []
        alerts = [m for m in reopened.messages.pending("secretary") if m["kind"] == "attention"]
        assert [item["event_id"] for item in alerts] == [item["event_id"] for item in rows]


def test_cooldown_and_failed_turn_or_send_do_not_lose_attention(tmp_path):
    with closing(TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        supervisor = WorkerSupervisor(tasks)
        dispatch = TaskDispatch(tasks, supervisor, model="fake", api_key="fake",
                                base_url="https://fixture.invalid", environment={})
        saved = store.register_task(scope="fixture", intent_id="old", generation="old",
                                    title="任务", goal="目标")
        model_inputs = []
        model_entered, release_model = Event(), Event()

        def model(**request):
            model_inputs.append(request)
            model_entered.set()
            assert release_model.wait(6)
            raise RuntimeError("fake model outage")

        client = SimpleNamespace(responses=SimpleNamespace(create=model))
        runtime = Runtime(client, "fake", tmp_path / "main.jsonl", [], tasks=tasks,
                          workers=supervisor, task_dispatch=dispatch)
        now = [10.0]
        runtime.task_notifications.clock = lambda: now[0]
        with store._write() as db:
            for i in range(8):
                insert_message(db, saved["task_id"], f"attention-{i}", target="secretary",
                               source="worker", kind="attention", text=f"候选 {i}",
                               run_id=saved["run_id"])
            insert_message(db, saved["task_id"], "quiet", target="secretary",
                           source="worker", kind="note", text="安静", run_id=saved["run_id"])

        async def scenario():
            bot, telegram = attach_fake_bot(runtime)
            # 用户输入应先走；故障不能消费原有待办。
            await telegram.on_message(telegram_input("用户先说", 98), None)
            runtime.start(telegram.view)
            try:
                await until(model_entered.is_set)
                assert not tasks.outbox.ready(now=now[0])
                release_model.set()
                await until(lambda: len(model_inputs) == 1 and not runtime.busy)
                # 启动发出的空闲唤醒可能留到用户回合之后，此时允许先处理一个提醒。
                for count in range(1, 6):
                    if len(tasks.outbox.ready(now=now[0])) < count:
                        runtime.wake_task_notifications()
                        await until(
                            lambda count=count: len(tasks.outbox.ready(now=now[0])) >= count,
                        )
                runtime.wake_task_notifications()
                await asyncio.sleep(0.05)
                assert len(tasks.outbox.ready(now=now[0])) == 5

                first, second, *_ = tasks.outbox.ready(now=now[0])
                assert tasks.outbox.claim_outbox(first, now=now[0])
                tasks.outbox.recover_sending()
                tasks.outbox.send_next(second, now=now[0], transport=lambda _:
                                       SendResult("definite_failure", "限流", now[0]+2))
                now[0] = 70
                runtime.wake_task_notifications()
                await until(lambda: len(tasks.outbox.ready(now=now[0])) == 7)
                await telegram._deliver_task_outbox_once()
                assert tasks.outbox.parts(first)[0]["status"] == "unknown"
                assert all("候选 0" not in text and "安静" not in text for text in bot.texts)
                assert sum("候选 " in text for text in bot.texts) == 7
                assert len(model_inputs) == 1
            finally:
                release_model.set()
                runtime.close()

        asyncio.run(scenario())


@pytest.mark.parametrize("mode", ["stream", "tool_error", "long", "cancel"])
def test_worker_structured_log_records_real_outcome_and_unlimited_rounds(
    tmp_path, mode, caplog,
):
    caplog.set_level(logging.INFO, logger="palbot.worker_runtime")
    with closing(TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        supervisor = WorkerSupervisor(tasks)
        try:
            if mode == "stream":
                dispatch = TaskDispatch(
                    tasks, supervisor, model="fake", api_key="fake",
                    base_url="https://fixture.invalid", environment=os.environ,
                    **options(tmp_path, mode),
                )
                record = delegate(tasks, tmp_path, "stream")
                assert dispatch.schedule_one()
            else:
                context, witness = launch((tasks, supervisor), tmp_path, mode)
                record = {"run_id": context.run_id, "task_id": context.task_id}
                if mode == "cancel":
                    wait_for(lambda: witness.exists() and witness.read_text().endswith(":52"))
                    assert supervisor.force_stop(context.run_id)
            assert supervisor.finished.wait(14), supervisor.snapshot()
        finally:
            supervisor.close()
        run_end, = [rec.palbot_fields for rec in caplog.records
                    if rec.getMessage() == "worker.run.end"]
        assert run_end["run_id"] == record["run_id"] and run_end["elapsed_ms"] >= 0
        assert run_end["outcome"] == {"stream": "failed", "tool_error": "failed",
                                      "long": "reported_delivery", "cancel": "interrupted"}[mode]
        assert run_end["rounds"] == {"stream": 1, "tool_error": 2, "long": 57, "cancel": 52}[mode]
        events = [rec.palbot_fields for rec in caplog.records
                  if rec.getMessage() == "worker.request.end"]
        if mode == "stream":
            assert events[-1]["outcome"] == "stream_failed"
        if mode == "cancel":
            assert events[-1]["outcome"] == "interrupted"
        if mode == "tool_error":
            last_error = [rec.palbot_fields for rec in caplog.records
                          if rec.getMessage() == "worker.tool.done"][-1]
            assert last_error["outcome"] == "error" and last_error["tool"] == "read_file"
        receipt = tasks.get_worker_progress(task_id=record["task_id"])["progress"]
        assert receipt["rounds"] == run_end["rounds"] and not receipt["live"]
