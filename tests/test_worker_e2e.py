"""用假 Telegram 和独立 Worker 解释器验证首个用户闭环。"""

import asyncio
import base64
import json
import os
import sys
import threading
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from palbot import runtime as runtime_module
from palbot import tools
from palbot.config import Config
from palbot.input import QuestionReply
from palbot.runtime import Runtime, TurnView
from palbot.task_messages import TurnReceipts
from palbot.task_notifications import TaskDispatch
from palbot.task_store import TaskStore, TaskStoreError
from palbot.tasks import TaskCoordinator
from palbot.worker_runtime import WorkerSupervisor
from tests.test_runtime import reply, turn, until
from tests.test_task_tools import call
from tests.test_telegram import attach_fake_bot, owner_update

_OWNER = 54321


def fake_worker():
    from palbot.worker_main import main

    root = Path(sys.argv[1])
    rounds = 0

    def create(**request):
        nonlocal rounds
        rounds += 1
        assert os.environ["PALBOT_BASE_URL"] == "https://fixture.invalid"
        assert os.environ["PALBOT_API_KEY"] == "fake-key"
        assert "TELEGRAM_BOT_TOKEN" not in os.environ
        context = str(request["input"])
        if "问我颜色" in context and "绿色" not in context:
            return turn(call("report_to_secretary", "question",
                             kind="question", text="用哪个颜色？"))
        if rounds == 1:
            images = [
                entry["image_url"] for item in request["input"]
                if isinstance(item.get("content"), list) for entry in item["content"]
                if entry.get("type") == "input_image"
            ]
            if (root / "left.png").exists():
                assert images == [
                    "data:image/png;base64," + base64.b64encode((root / name).read_bytes()).decode()
                    for name in ("left.png", "right.png")
                ]
            (root / "worker-entered").touch()
            deadline = time.monotonic() + 9
            while not (root / "release").exists():
                if time.monotonic() >= deadline:
                    raise TimeoutError("假模型尚未放行")
                time.sleep(0.025)
            return turn(call("write_file", "file", path="result.txt", content="第一版"))
        if rounds == 2:
            return turn(call("report_to_secretary", "note", kind="note", text="已有草稿",
                             artifact_refs=["result.txt"]))
        if (root / "left.png").exists():
            (root / "checkpoint-ready").touch()
            deadline = time.monotonic() + 8
            while not (root / "finish-report").exists():
                if time.monotonic() >= deadline:
                    raise TimeoutError("检查点夹具尚未放行")
                time.sleep(0.025)
        return turn(call("report_to_secretary", "finished", kind="delivery", text="已经交稿",
                         artifact_refs=["result.txt"]))

    main(int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5],
         lambda: SimpleNamespace(responses=SimpleNamespace(create=create)))


@pytest.fixture
def components(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "turbo")
    monkeypatch.setattr(tools, "_SANDBOX_TERMINAL", False)
    with closing(TaskStore(tmp_path / "db" / "tasks.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        supervisor = WorkerSupervisor(tasks)
        dispatch = TaskDispatch(
            tasks, supervisor, model="worker-fixture", api_key="fake-key",
            base_url="https://fixture.invalid", environment={
                **os.environ, "TELEGRAM_BOT_TOKEN": "fake-telegram",
            },
            entrypoint=("-c", "from tests.test_worker_e2e import fake_worker; fake_worker()",
                        str(tmp_path)),
            import_path=os.pathsep.join((os.getcwd(), os.environ["PYTHONPATH"])),
        )
        yield tasks, supervisor, dispatch
        dispatch.close()
        supervisor.close()


def telegram_input(text, mid, *, reply_to=None, owner=_OWNER):
    update = owner_update(text, chat_id=owner, user_id=owner).to_dict()
    update["message"]["message_id"] = mid
    if reply_to is not None:
        original = dict(update["message"])
        original["message_id"] = reply_to
        update["message"]["reply_to_message"] = original
    from telegram import Update

    return Update.de_json(update, None)


async def pump_until(runtime, telegram, predicate):
    async def drain():
        while True:
            runtime.wake_task_notifications()
            await telegram._deliver_task_outbox_once()
            await asyncio.sleep(0.025)

    pump = asyncio.create_task(drain())
    try:
        await until(predicate, timeout=8)
    finally:
        pump.cancel()
        await asyncio.gather(pump, return_exceptions=True)


def quoted_question(request):
    prefix = "下一条输入中的 Telegram 引用定位："
    (metadata,) = [
        item["content"].removeprefix(prefix) for item in request["input"]
        if isinstance(item.get("content"), str) and item["content"].startswith(prefix)
    ]
    (question,) = json.loads(metadata)
    return question


def test_secretary_keeps_chatting_during_worker_and_sends_fixed_delivery(components, tmp_path):
    tasks, supervisor, dispatch = components
    rounds = []
    fixed_ids = {}

    def create(**request):
        rounds.append(request)
        if len(rounds) == 1:
            return turn(call("delegate_task", "delegate", title="调研", goal="写一份调研"))
        if len(rounds) == 2:
            assert '"execution": "queued"' in request["input"][-1]["output"]
            return turn(reply("已登记并排队"))
        if len(rounds) == 3:
            return turn(reply("第二个问题已回答"))
        if len(rounds) == 4:
            return turn(call("send_task_delivery", "resend", **fixed_ids))
        return turn(reply("已安排重新发送旧版"))

    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    runtime = Runtime(client, "fake", tmp_path / "main.jsonl", [],
                      tasks=tasks, workers=supervisor, task_dispatch=dispatch)
    images = [tmp_path / "left.png", tmp_path / "right.png"]
    for path, color in zip(images, ("red", "blue"), strict=True):
        Image.new("RGB", (8, 8), color).save(path)

    async def scenario():
        bot, telegram = attach_fake_bot(runtime)
        sent_files = []

        async def send_document(*, document, **_options):
            sent_files.append(document.input_file_content.read())
            return SimpleNamespace(message_id=501)

        bot.send_document = send_document
        runtime.start(telegram.view)
        try:
            messages = [telegram_input("请写调研", mid).message for mid in (10, 14)]
            telegram._submit("请写调研", images, messages=messages)
            await until(lambda: "已登记并排队" in bot.texts)
            await until((tmp_path / "worker-entered").exists)
            task_id = tasks.list_tasks()["tasks"][0]["task_id"]
            detail = tasks.get_task(task_id)
            assert detail["execution"] == "running" and detail["progress"]["stage"] == "request"
            await telegram.on_message(telegram_input("今天怎样", 11), None)
            await until(lambda: "第二个问题已回答" in bot.texts)
            assert not supervisor.finished.is_set()
            await telegram.on_message(telegram_input("今天怎样", 11), None)
            (tmp_path / "release").touch()
            await until((tmp_path / "checkpoint-ready").exists)
            current = tasks.get_task(task_id)
            assert current["last_checkpoint"]["text"] == "已有草稿"
            assert current["run_id"] == detail["run_id"] and current["execution"] == "running"
            assert current["deliveries"] == []
            (tmp_path / "finish-report").touch()
            await until(supervisor.finished.is_set)
            detail = tasks.get_task(task_id)
            assert detail["last_checkpoint"]["text"] == "已经交稿"
            assert detail["outcome"] == "reported_delivery"
            (Path(detail["task_dir"]) / "result.txt").write_text("覆盖后的工作文件")
            await pump_until(runtime, telegram, lambda: bool(sent_files))
            assert sent_files == ["第一版".encode()]
            assert [text for text in bot.texts if "已经交稿" in text] == [
                "调研 · 已经交稿\n本版依据到第 1 条要求。",
            ]
            assert len(rounds) == 3
            (delivery,) = detail["deliveries"]
            assert detail["last_checkpoint"]["checkpoint_id"] == delivery["delivery_id"]
            fixed_ids.update(task_id=task_id, delivery_id=delivery["delivery_id"],
                             artifact_id=delivery["artifacts"][0]["artifact_id"])
            await telegram.on_message(telegram_input("再发第一版", 15), None)
            await pump_until(runtime, telegram, lambda: len(sent_files) == 2)
            assert sent_files == ["第一版".encode()] * 2
            with tasks.store._database() as db:
                assert db.execute(
                    "SELECT count(*) FROM all_request_inputs i JOIN request_attempts a"
                    " USING(attempt_id) WHERE i.message_id=? AND handled_at IS NOT NULL",
                    (f"tg:{_OWNER}:10",),
                ).fetchone()[0] == 2
        finally:
            (tmp_path / "release").touch()
            (tmp_path / "finish-report").touch()
            runtime.close()

    asyncio.run(scenario())


def test_native_reply_stays_with_original_worker_and_old_force_is_refused(components, tmp_path):
    tasks, supervisor, dispatch = components
    answers = []

    def create(**request):
        if request["input"][-1].get("type") == "function_call_output":
            result = json.loads(request["input"][-1]["output"])
            assert result["task_id"] == answers[-1]["task_id"]
            return turn(reply("已把答复存到原任务。"))
        if "无关问题" in request["input"][-1]["content"]:
            assert "Telegram 引用定位" not in str(request["input"])
            return turn(reply("已答无关问题。"))
        question = quoted_question(request)
        assert question["text"] == "绿色"
        answers.append(question)
        # 秘书选择回答。后端补入已核验的原问题 ID。
        return turn(call("control_task", "answer", task_id=question["task_id"],
                         action="answer", message=question["text"]))

    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    runtime = Runtime(client, "fake", tmp_path / "main.jsonl", [],
                      tasks=tasks, workers=supervisor, task_dispatch=dispatch)

    async def scenario():
        bot, telegram = attach_fake_bot(runtime)
        runtime.start(telegram.view)
        try:
            task = tasks.delegate_task(
                session_path=runtime.session_path, call_id="question", workspace=tmp_path,
                title="选颜色", goal="先问我颜色",
            )
            await pump_until(runtime, telegram, lambda: bool(bot.sent))
            assert tasks.get_task(task["task_id"])["progress"]["awaiting_answer"]
            original_question = tasks.get_task(task["task_id"])["question"]["question_id"]
            with pytest.raises(TaskStoreError, match="原问题 ID"):
                tasks.run_live_tool(
                    "control_task", {"task_id": task["task_id"], "action": "answer",
                                     "message": "绿色", "question_id": "other"},
                    intent_id="bad-binding", attachments=(), question_replies=(
                        QuestionReply(task["task_id"], original_question, "绿色"),
                    ),
                )
            await telegram.on_message(telegram_input("绿色", 12, reply_to=1, owner=123), None)
            assert tasks.get_task(task["task_id"])["run_id"] == task["run_id"]
            await telegram.on_message(telegram_input("绿色", 12, reply_to=1), None)
            await telegram.on_message(telegram_input("绿色", 12, reply_to=1), None)
            await until((tmp_path / "worker-entered").exists)
            await until(lambda: "已把答复存到原任务。" in bot.texts)
            new = tasks.get_task(task["task_id"])
            assert (new["task_id"], new["sub_id"]) == (task["task_id"], task["sub_id"])
            assert new["run_id"] != task["run_id"]
            await telegram.on_message(
                telegram_input(f"/task_stop {task['task_id']} {task['run_id']}", 13), None,
            )
            await until(lambda: any("与当前班不符" in text for text in bot.texts))
            assert not supervisor.finished.is_set()
            with tasks.store._database() as db:
                assert db.execute("SELECT count(*) FROM runs").fetchone()[0] == 2
                assert tuple(db.execute(
                    "SELECT count(*),question_id FROM task_messages WHERE kind='answer'",
                ).fetchone()) == (1, original_question)
                assert db.execute("SELECT count(*) FROM worker_approvals").fetchone()[0] == 0
            assert len(answers) == 1 and answers[0]["question_id"] == original_question
            await telegram.on_message(telegram_input("还有一个无关问题", 19), None)
            await until(lambda: "已答无关问题。" in bot.texts)
        finally:
            (tmp_path / "release").touch()
            runtime.close()

    asyncio.run(scenario())


def test_telegram_continue_reopens_paused_task_and_runs_same_worker(components, tmp_path):
    tasks, supervisor, dispatch = components
    controls = []
    task_id = ""

    def create(**request):
        item = request["input"][-1]
        if item.get("type") == "function_call_output":
            controls.append(json.loads(item["output"]))
            return turn(reply(controls[-1]["status"]))
        action = "pause" if "停一下" in item["content"] else "continue"
        return turn(call("control_task", action, task_id=task_id, action=action,
                         message="再补一节" if action == "continue" else ""))

    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    runtime = Runtime(client, "fake", tmp_path / "main.jsonl", [],
                      tasks=tasks, workers=supervisor, task_dispatch=dispatch)

    async def scenario():
        nonlocal task_id
        bot, telegram = attach_fake_bot(runtime)
        (tmp_path / "release").touch()
        runtime.start(telegram.view)
        try:
            original = tasks.delegate_task(
                session_path=runtime.session_path, call_id="first", workspace=tmp_path,
                title="调研", goal="写一份调研",
            )
            task_id = original["task_id"]
            await until(lambda: bool(tasks.get_task(task_id)["deliveries"]))
            await until(supervisor.finished.is_set)
            await telegram.on_message(telegram_input("停一下", 21), None)
            await until(lambda: "paused" in bot.texts)
            fresh = telegram_input("继续，再补一节", 22)
            await telegram.on_message(fresh, None)
            await telegram.on_message(fresh, None)
            await until(lambda: "open" in bot.texts)
            await until(lambda: len(tasks.get_task(task_id)["deliveries"]) == 2)
            await until(supervisor.finished.is_set)
            await telegram.on_message(fresh, None)
            detail = tasks.get_task(task_id)
            assert [row["status"] for row in controls] == ["paused", "open"]
            assert detail["sub_id"] == original["sub_id"]
            assert detail["run_id"] != original["run_id"]
            with tasks.store._database() as db:
                assert db.execute("SELECT count(*) FROM worker_executions").fetchone()[0] == 2
                assert db.execute(
                    "SELECT count(*) FROM task_requirements WHERE text='再补一节'",
                ).fetchone()[0] == 1
        finally:
            runtime.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(("action", "status"), [("pause", "paused"), ("close", "closed")])
def test_quoted_stop_saves_material_and_later_answers_do_not_dispatch(
    components, tmp_path, action, status,
):
    tasks, supervisor, dispatch = components
    controls = []
    responses = []

    def create(**request):
        item = request["input"][-1]
        if item.get("type") == "function_call_output":
            controls.append(json.loads(item["output"]))
            return turn(reply(f"已记录{len(controls)}"))
        ref = quoted_question(request)
        responses.append(ref)
        if ref["text"] == "绿色":
            return turn(call("control_task", "save-answer", task_id=ref["task_id"],
                             action="answer", message=ref["text"]))
        return turn(call("control_task", "stop", task_id=ref["task_id"],
                         action=action, message="图用第二张", question_id=ref["question_id"]))

    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    runtime = Runtime(client, "fake", tmp_path / "main.jsonl", [],
                      tasks=tasks, workers=supervisor, task_dispatch=dispatch)

    async def scenario():
        bot, telegram = attach_fake_bot(runtime)
        inputs = [tmp_path / "pause-first.png", tmp_path / "pause-second.png"]
        for path in inputs:
            Image.new("RGB", (8, 8), "red").save(path)
        runtime.start(telegram.view)
        try:
            old = tasks.delegate_task(
                session_path=runtime.session_path, call_id="question", workspace=tmp_path,
                title="选颜色", goal="先问我颜色",
            )
            await pump_until(runtime, telegram, lambda: bool(bot.sent))
            await until(supervisor.finished.is_set)
            tid = old["task_id"]
            assert tasks.get_task(tid)["status"] == "needs_input"
            verb = "先停" if action == "pause" else "收起来"
            text = f"{verb}，图用第二张"
            msg = telegram_input(text, 41, reply_to=1).message
            telegram._submit(text, inputs, messages=[msg])
            telegram._submit(text, inputs, messages=[msg])
            await until(lambda: "已记录1" in bot.texts)
            assert tasks.get_task(tid)["status"] == status
            (requirement,) = tasks.messages.pending("worker", task_id=tid)
            assert requirement["kind"] == "requirement" and requirement["text"] == "图用第二张"
            assert requirement["attachment_refs"] == [str(p.resolve()) for p in inputs]
            answer = telegram_input("绿色", 42, reply_to=1)
            await telegram.on_message(answer, None)
            await telegram.on_message(answer, None)
            await until(lambda: "已记录2" in bot.texts)
            assert tasks.get_task(tid)["run_id"] == old["run_id"]
            assert [result["status"] for result in controls] == [status, status]
            (saved_answer,) = [
                msg for msg in tasks.messages.pending("worker", task_id=tid)
                if msg["kind"] == "answer"
            ]
            assert saved_answer["question_id"] == responses[-1]["question_id"]
            assert saved_answer["text"] == "绿色" and len(responses) == 2
            with tasks.store._database() as db:
                assert db.execute("SELECT count(*) FROM runs").fetchone()[0] == 1
                assert db.execute("SELECT count(*) FROM worker_executions").fetchone()[0] == 1
        finally:
            runtime.close()

    asyncio.run(scenario())


def test_idle_material_and_atomic_pause_do_not_dispatch_old_generations(tmp_path):
    with closing(TaskStore(tmp_path / "db.sqlite", tmp_path / "tasks")) as store:
        before = TaskCoordinator(store)
        original = store.register_task(
            scope="fixture", intent_id="old", generation=before.generation,
            title="老任务", goal="目标",
        )
        tasks = TaskCoordinator(store)
        worker = WorkerSupervisor(tasks)
        dispatch = TaskDispatch(tasks, worker, model="fake", api_key="fake", base_url="fake",
                                environment={})
        tid = original["task_id"]
        try:
            dispatch.schedule_one()
            assert worker.snapshot() == {}
            tasks.control_task(tid, "message", intent_id="keep", message="图用第二张")
            dispatch.schedule_one()
            assert worker.snapshot() == {}
            first = tasks.control_task(tid, "continue", intent_id="resume", message="再补一节")
            assert tasks.control_task(
                tid, "continue", intent_id="resume", message="再补一节",
            ) == first
            assert tasks.control_task(tid, "continue", intent_id="continue-more")["run_id"] == (
                first["run_id"]
            )
            paused = tasks.control_task(tid, "pause", intent_id="pause", message="图用第二张",
                                        attachments=("first", "second"))
            dispatch.schedule_one()
            assert paused["status"] == "paused" and paused["execution"] == "ended"
            assert worker.snapshot() == {}
            parts = tasks.messages.pending("worker", task_id=tid)
            assert [(item["text"], item["attachment_refs"]) for item in parts][-1] == (
                "图用第二张", ["first", "second"],
            )
        finally:
            dispatch.close()
            worker.close()


def test_continue_tool_keeps_paused_run_until_stop_is_verified(components, monkeypatch):
    tasks, supervisor, dispatch = components
    old = tasks.store.register_task(
        scope="fixture", intent_id="paused-old", generation="old", title="老任务", goal="目标",
    )
    with tasks.store._write() as db:
        db.execute("UPDATE tasks SET status='paused' WHERE task_id=?", (old["task_id"],))
        db.execute("UPDATE runs SET status='running' WHERE run_id=?", (old["run_id"],))
        db.execute(
            "INSERT INTO worker_executions (run_id,nonce,revision,pid)"
            " VALUES (?, 'fixture', 1, 123)",
            (old["run_id"],),
        )
    monkeypatch.setattr("palbot.worker_runtime.group_alive", lambda _pid: True)
    args = {"task_id": old["task_id"], "action": "continue", "message": "再补一节"}
    blocked = tasks.run_live_tool("control_task", args, intent_id="first", attachments=())
    dispatch.schedule_one()
    assert blocked["status"] == "paused" and blocked["run_id"] == old["run_id"]
    assert supervisor.snapshot() == {}
    monkeypatch.setattr("palbot.worker_runtime.group_alive", lambda _pid: False)
    reopened = tasks.run_live_tool("control_task", args, intent_id="fresh", attachments=())
    assert reopened["status"] == "open" and reopened["execution"] == "queued"
    assert reopened["sub_id"] == old["sub_id"] and reopened["run_id"] != old["run_id"]


@pytest.mark.parametrize("point", ["history", "request", "effect"])
def test_interrupt_receipt_preserves_evidence_without_replay(tmp_path, point):
    with closing(TaskStore(tmp_path / "db.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        messages = tasks.messages
        ids = ("tg:1:1", "tg:1:2")
        assert messages.accept_telegram(ids)
        messages.write_telegram_history(tmp_path / "main.jsonl", "input", ids,
                                        {"role": "user", "content": "新工作"})
        turn_receipts = TurnReceipts(messages, telegram=True)
        turn_receipts.sources.extend(ids)
        if point != "history":
            turn_receipts.before_request()
        if point == "effect":
            turn_receipts.request_ready()
            assert turn_receipts.before_effect("tool", "write_file", "{}")
            (tmp_path / "effect").write_text("仅一次")
        recovered = TaskCoordinator(store)
        recovered.messages.recover_history_handoffs()
        recovered.messages.recover_interrupted()
        assert not recovered.messages.accept_telegram(ids)
        with store._database() as db:
            assert db.execute(
                "SELECT count(*) FROM telegram_inputs WHERE history_written_at IS NOT NULL",
            ).fetchone()[0] == 2
            assert not db.execute(
                "SELECT 1 FROM request_attempts WHERE handled_at IS NOT NULL",
            ).fetchone()
            if point == "request":
                assert db.execute("SELECT status FROM request_attempts").fetchone()[0] == "unknown"
            if point == "effect":
                assert db.execute("SELECT status FROM task_effects").fetchone()[0] == "unknown"
                assert (tmp_path / "effect").read_text() == "仅一次"


def test_reopen_keeps_unhandled_input_in_history_but_out_of_model(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    db_path, root = tmp_path / "ledger.sqlite", tmp_path / "tasks"
    session = tmp_path / "main.jsonl"
    body = "历史上的旧派工要求"
    with closing(TaskStore(db_path, root)) as store:
        tasks = TaskCoordinator(store)
        old = store.register_task(
            scope="fixture", intent_id="old", generation=tasks.generation, title="旧班", goal=body,
        )
        ids = ("tg:1:5",)
        assert tasks.messages.accept_telegram(ids)
        tasks.messages.write_telegram_history(
            session, "old-input", ids, {"role": "user", "content": body},
        )

    config = Config("fake-key", "https://fixture.invalid", "fake", workspace, session,
                    stt_provider="none")
    seen = []
    finished = threading.Event()

    def create(**request):
        seen.append(request["input"])
        return turn(reply("新问题已答"))

    monkeypatch.setattr(runtime_module, "load_environment", dict)
    monkeypatch.setattr(runtime_module, "load_config", lambda: config)
    monkeypatch.setattr(runtime_module, "setup_logging", lambda *_a, **_kw: None)
    monkeypatch.setattr(runtime_module, "OpenAI", lambda **_kw: SimpleNamespace(
        responses=SimpleNamespace(create=create),
    ))
    for name in ("_WORKSPACE", "_PERMISSION_MODE", "_SANDBOX_TERMINAL", "_APPROVAL_MEMORY"):
        monkeypatch.setattr(tools, name, getattr(tools, name))
    view = TurnView(finished=finished.set)
    with runtime_module.open_runtime("telegram", task_db_path=db_path, task_root=root) as runtime:
        runtime.start(view)
        assert seen == [] and body in session.read_text()
        runtime.submit("当前无关问题", view, source_ids=("tg:1:6",))
        assert finished.wait(5)
        assert runtime.workers.snapshot() == {}
        assert runtime.tasks.get_task(old["task_id"])["execution"] == "queued"
    assert len(seen) == 1 and body not in str(seen[0])
    assert "旧输入待核对" in str(seen[0])
