"""用假传输和模型串联生产 Telegram、Runtime、Worker 与受管 Shell。"""

import asyncio
import base64
import json
import os
import re
import shutil
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image
from telegram import Update

from palbot import media, session, tools
from palbot import runtime as runtime_module
from palbot.config import Config
from palbot.session import read_history_readonly
from palbot.task_notifications import TaskDispatch
from palbot.task_store import TaskStore
from palbot.worker_shell import group_alive
from tests.test_runtime import reply, turn, until
from tests.test_task_tools import call
from tests.test_telegram import _OWNER, attach_fake_bot, owner_update
from tests.test_worker_concurrency import wait_release
from tests.test_worker_e2e import quoted_question

DELEGATE = "帮我调研这个方案"
CHAT = "你还可以陪我聊吗？"
ANSWER = "我回复的就是这条提问"
NOTE = "先记一下，配图用第二张"
PAUSE = "先停，图用第二张"
CONTINUE = "昨天那份再补一节"
QUESTION = "调研应包含哪一部分？"
DAY_ONE = datetime(2026, 11, 19, 9, tzinfo=timezone(timedelta(hours=8)))


def workflow_worker():
    from palbot.worker_main import main

    root = Path(sys.argv[1])
    rounds = 0

    def create(**request):
        nonlocal rounds
        rounds += 1
        context = str(request["input"])
        label = re.search(r"workflow-tag:(\w+)", context).group(1)
        if rounds == 1:
            (root / f"entered-{label}").write_text(str(os.getpid()))
        if label == "research":
            if ANSWER not in context:
                wait_release(root, "research")
                return turn(call("report_to_secretary", "ask", kind="question", text=QUESTION))
            version = "第二版" if "再补一节" in context else "第一版"
            if rounds == 1:
                if version == "第二版":
                    images = [
                        entry["image_url"].partition(",")[2]
                        for item in request["input"]
                        if isinstance(item.get("content"), list)
                        for entry in item["content"]
                        if entry.get("type") == "input_image"
                    ]
                    assert images == [
                        base64.b64encode((root / f"{color}.jpg").read_bytes()).decode()
                        for color in ("red", "blue")
                    ]
                return turn(call("write_file", "write-draft", path="research.txt", content=version))
            return turn(
                call(
                    "report_to_secretary",
                    "deliver",
                    kind="delivery",
                    text=f"调研{version}",
                    artifact_refs=["research.txt"],
                )
            )
        if label == "cleanup":
            if "请停下新工作" in context:
                assert "图用第二张" in context
                return turn(
                    call("job_kill", "cleanup-job", job_id="1"),
                    call("write_file", "cleanup-save", path="progress.txt", content="已保存收尾"),
                    call(
                        "report_to_secretary",
                        "cleanup-checkpoint",
                        kind="note",
                        text="已停止并保存",
                        artifact_refs=["progress.txt"],
                    ),
                    call("report_to_secretary", "cleanup-report", kind="stopped", text="已停止"),
                )
            if rounds > 1:
                return turn(reply("已启动受管作业，等待收尾指示。"))
            return turn(
                call(
                    "run_shell",
                    "start-counter",
                    command=(
                        'n=0; while [ "$n" -lt 400 ]; do printf x >> counter; '
                        "sleep 0.05; n=$((n+1)); done"
                    ),
                    background=True,
                )
            )
        if rounds == 1:
            wait_release(root, label)
        return turn(call("report_to_secretary", "deliver", kind="delivery", text=f"完成 {label}"))

    main(
        int(sys.argv[2]),
        int(sys.argv[3]),
        sys.argv[4],
        sys.argv[5],
        lambda: SimpleNamespace(responses=SimpleNamespace(create=create)),
    )


class TelegramWorkflow:
    def __init__(self, runtime):
        self.bot, self.adapter = attach_fake_bot(runtime)
        self.adapter._scope = f"12345:{_OWNER}"
        self.adapter._app.process_update = self.process_update
        self.bot.get_updates = self.get_updates
        self.bot.send_document = self.send_document
        self.updates = []
        self.offsets = []
        self.files = []
        self.day = DAY_ONE
        self.errors = []
        self.adapter._report = self.errors.append

    async def process_update(self, update):
        await self.adapter.on_message(update, None)

    async def get_updates(self, *, offset, **_options):
        self.offsets.append(offset)
        return [row for row in self.updates if offset is None or row.update_id >= offset]

    async def send_document(self, *, document, **_options):
        self.files.append(document.input_file_content.read())
        return SimpleNamespace(message_id=10_000 + len(self.files))

    async def submit(self, text, *, quoted=None, album=()):
        for index, file_id in enumerate(album or (None,)):
            update_id = len(self.updates) + 1
            obj = owner_update(text).to_dict()
            obj["update_id"] = update_id
            message = obj["message"]
            message.update(message_id=100 + update_id, date=int(self.day.timestamp()))
            if quoted is not None:
                message["reply_to_message"] = {
                    "message_id": quoted,
                    "chat": message["chat"],
                    "date": message["date"],
                    "from": {"id": 12345, "is_bot": True, "first_name": "PalBot fixture"},
                    "text": QUESTION,
                }
            if file_id is not None:
                message.pop("text")
                message.update(
                    media_group_id=f"album-{update_id - index}",
                    photo=[dict(file_id=file_id, file_unique_id=file_id, width=8, height=8)],
                )
                if index == 0:
                    message["caption"] = text
            self.updates.append(Update.de_json(obj, None))
        await self.poll()

    async def poll(self):
        await self.adapter._poll_once(self.adapter._app)

    async def close(self):
        self.adapter.close()
        self.adapter._end_turn()
        if receiver := self.adapter._cancel_incoming():
            await asyncio.gather(receiver, return_exceptions=True)
        pending = tuple(self.adapter._outbound)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)


@pytest.fixture
def workflow(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = Config(
        "fixture",
        "https://fixture.invalid",
        "fake",
        workspace,
        tmp_path / "configured.session.jsonl",
        builtin_skills=False,
        stt_provider="none",
    )
    ledger = tmp_path / "ledger.sqlite"
    task_root = tmp_path / "tasks"

    def open_app(create):
        monkeypatch.setattr(
            runtime_module,
            "OpenAI",
            lambda **_kw: SimpleNamespace(
                responses=SimpleNamespace(create=create),
            ),
        )
        return runtime_module.open_runtime("telegram", task_db_path=ledger, task_root=task_root)

    def dispatch(*args, **kwargs):
        return TaskDispatch(
            *args,
            **kwargs,
            entrypoint=(
                "-c",
                "from tests.test_background_workflow import workflow_worker;workflow_worker()",
                str(tmp_path),
            ),
            import_path=os.pathsep.join((os.getcwd(), os.environ.get("PYTHONPATH", ""))),
        )

    async def download(_bot, _client, item, path):
        shutil.copyfile(tmp_path / f"{item.file_id}.jpg", path)

    monkeypatch.setattr(runtime_module, "load_environment", dict)
    monkeypatch.setattr(runtime_module, "load_config", lambda: config)
    monkeypatch.setattr(runtime_module, "setup_logging", lambda *_a, **_kw: None)
    monkeypatch.setattr(runtime_module, "make_tavily_search", lambda: None)
    monkeypatch.setattr(runtime_module, "TaskDispatch", dispatch)
    monkeypatch.setattr(media, "DEFAULT_MEDIA_DIR", tmp_path / "media")
    monkeypatch.setattr(runtime_module, "DEFAULT_MEDIA_DIR", tmp_path / "media")
    monkeypatch.setattr("palbot.telegram_media._download", download)
    for name in ("_WORKSPACE", "_PERMISSION_MODE", "_SANDBOX_TERMINAL", "_APPROVAL_MEMORY"):
        monkeypatch.setattr(tools, name, getattr(tools, name))
    return SimpleNamespace(open_app=open_app, ledger=ledger, task_root=task_root, config=config)


def latest_text(request):
    """只给假模型取本轮用户文本，业务路由仍在秘书工具和 Runtime。"""
    content = request["input"][-1]["content"]
    if isinstance(content, str):
        return content
    return "\n".join(item["text"] for item in content if item.get("type") == "input_text")


def id_pair(task):
    return task["task_id"], task["sub_id"]


def rows(tasks, query, *params):
    with tasks.store._database() as db:
        return [tuple(row) for row in db.execute(query, params)]


def test_telegram_background_workflow(workflow, tmp_path, monkeypatch):
    current_date = [DAY_ONE]
    routed = {}
    requested = []
    tool_results = {}
    notifications_clock = [100.0]
    for color in ("red", "blue"):
        Image.new("RGB", (8, 8), color).save(tmp_path / f"{color}.jpg")

    class FixtureDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return current_date[0].astimezone(tz) if tz else current_date[0]

    monkeypatch.setattr(session, "datetime", FixtureDatetime)

    def create(**request):
        item = request["input"][-1]
        if item.get("type") == "function_call_output":
            tool_results[item["call_id"]] = item["output"]
            return turn(reply(f"秘书确认 {item['call_id']}"))
        body = latest_text(request)
        requested.append(body)
        if DELEGATE in body:
            return turn(
                call(
                    "delegate_task", "delegate-research", title="调研", goal="workflow-tag:research"
                )
            )
        if CHAT in body:
            return turn(reply("可以，秘书仍在线。"))
        if ANSWER in body:
            ref = quoted_question(request)
            assert (ref["task_id"], ref["question_id"], ref["text"]) == (
                routed["research"],
                routed["question"],
                ANSWER,
            )
            return turn(
                call(
                    "control_task",
                    "answer",
                    task_id=ref["task_id"],
                    action="answer",
                    message=ref["text"],
                )
            )
        if NOTE in body:
            return turn(
                call(
                    "send_worker_message",
                    "save-material",
                    task_id=routed["research"],
                    message="配图用第二张",
                )
            )
        if CONTINUE in body:
            return turn(
                call(
                    "control_task",
                    "continue",
                    task_id=routed["research"],
                    action="continue",
                    message="再补一节",
                )
            )
        if "把第一版再发一次" in body:
            return turn(call("send_task_delivery", "send-first", **routed["delivery"]))
        if "派发夹具-" in body:
            label = re.search(r"派发夹具-(\w+)", body).group(1)
            return turn(
                call(
                    "delegate_task",
                    f"delegate-{label}",
                    title=label,
                    goal=f"workflow-tag:{label}",
                    **routed.get(label, {}),
                )
            )
        if PAUSE in body:
            return turn(
                call(
                    "control_task",
                    "pause",
                    task_id=routed["cleanup_id"],
                    action="pause",
                    message="图用第二张",
                )
            )
        raise AssertionError(f"未配置的假模型输入 {body!r}")

    async def exercise(runtime):
        tg = TelegramWorkflow(runtime)
        tasks = runtime.tasks
        runtime.task_notifications.clock = lambda: notifications_clock[0]
        runtime.start(tg.adapter.view)
        delivery_loop = asyncio.create_task(tg.adapter._task_delivery_loop())

        async def say(text, confirmation, **kwargs):
            await tg.submit(text, **kwargs)
            await until(lambda: confirmation in tg.bot.texts, timeout=8)

        try:
            await say(DELEGATE, "秘书确认 delegate-research")
            await until((tmp_path / "entered-research").exists, timeout=8)
            initial = json.loads(tool_results["delegate-research"])
            tid = routed["research"] = initial["task_id"]
            assert initial["execution"] == "queued"
            assert tasks.get_worker_progress(task_id=tid)["progress"]["live"]

            await say(CHAT, "可以，秘书仍在线。")
            assert not (tmp_path / "release-research").exists()
            assert tasks.get_task(tid)["execution"] == "running"
            (tmp_path / "release-research").touch()
            await until(lambda: any(QUESTION in text for text in tg.bot.texts), timeout=8)
            waiting = tasks.get_task(tid)
            assert waiting["status"] == "needs_input" and waiting["run_id"] == initial["run_id"]
            qid = routed["question"] = waiting["question"]["question_id"]
            question_mid = next(i for i, text in enumerate(tg.bot.texts, 1) if QUESTION in text)
            assert tasks.question_for_reply(_OWNER, question_mid) == (tid, qid)
            await say(ANSWER, "秘书确认 answer", quoted=question_mid)
            await until(lambda: len(tg.files) == 1, timeout=9)
            first = tasks.get_task(tid)
            (v1,) = first["deliveries"]
            assert first["status"] == "open" and id_pair(first) == id_pair(initial)
            assert v1["run_id"] == first["run_id"] != initial["run_id"]
            assert rows(
                tasks, "SELECT question_id,text FROM task_messages WHERE kind='answer'"
            ) == [
                (qid, ANSWER),
            ]
            assert rows(tasks, "SELECT COUNT(*) FROM worker_approvals") == [(0,)]
            assert tg.files == ["第一版".encode()]
            assert sum("调研第一版" in line for line in tg.bot.texts) == 1
            routed["delivery"] = dict(
                task_id=tid,
                delivery_id=v1["delivery_id"],
                artifact_id=v1["artifacts"][0]["artifact_id"],
            )

            await say(NOTE, "秘书确认 save-material", album=("red", "blue"))
            (message,) = tasks.messages.pending("worker", task_id=tid)
            assert message["text"] == "配图用第二张" and message["sub_id"] == initial["sub_id"]
            assert [Path(path).read_bytes() for path in message["attachment_refs"]] == [
                (tmp_path / f"{color}.jpg").read_bytes() for color in ("red", "blue")
            ]
            assert tasks.get_task(tid)["run_id"] == first["run_id"]
            assert not tasks.store.active_worker_ids()

            current_date[0] += timedelta(days=1)
            tg.day = current_date[0]
            await say(CONTINUE, "秘书确认 continue")
            await until(lambda: len(tg.files) == 2, timeout=9)
            newer = tasks.get_task(tid)
            _, v2 = newer["deliveries"]
            assert id_pair(newer) == id_pair(initial) and v2["run_id"] != v1["run_id"]
            assert (v1["version"], v2["version"]) == (1, 2)
            assert v2["requirement_revision"] > v1["requirement_revision"]
            assert tg.files == [version.encode() for version in ("第一版", "第二版")]
            assert sum("调研第二版" in line for line in tg.bot.texts) == 1
            assert (Path(newer["task_dir"]) / "research.txt").read_text() == "第二版"
            await say("把第一版再发一次", "秘书确认 send-first")
            await until(lambda: len(tg.files) == 3)
            assert tg.files[-1] == "第一版".encode()
            assert (
                tasks.artifacts.resolve_delivery_artifact(**routed["delivery"]).read_bytes()
                == tg.files[-1]
            )
            assert rows(tasks, "SELECT COUNT(*) FROM runs WHERE task_id=?", tid) == [(3,)]
            assert rows(
                tasks,
                "SELECT m.run_id,m.report_id,p.status FROM task_messages m"
                " JOIN task_outbox o ON o.source_message_id=m.message_id"
                " JOIN task_outbox_parts p USING(outbox_id)"
                " WHERE m.task_id=? AND m.report_id=? ORDER BY p.part",
                tid,
                qid,
            ) == [
                (initial["run_id"], qid, "sent"),
            ]

            repo = tmp_path / "repo"
            repo.mkdir()
            alias = tmp_path / "alias"
            alias.symlink_to(repo, target_is_directory=True)
            routed["cleanup"] = {"repo_path": str(repo)}
            routed["same"] = {"repo_path": str(alias)}
            for label in ("cleanup", "a", "b", "c", "d", "same", "other"):
                await say(f"派发夹具-{label}", f"秘书确认 delegate-{label}")
            jobs = {
                label: json.loads(tool_results[f"delegate-{label}"])
                for label in ("cleanup", "a", "b", "c", "d", "same", "other")
            }
            active = ("cleanup", "a", "b", "c", "d")
            await until(
                lambda: all((tmp_path / f"entered-{label}").exists() for label in active), timeout=8
            )
            assert tasks.store.active_worker_ids() == {jobs[label]["run_id"] for label in active}
            assert not (tmp_path / "entered-same").exists()
            assert not (tmp_path / "entered-other").exists()
            await tg.submit(CHAT)
            await until(lambda: tg.bot.texts.count("可以，秘书仍在线。") == 2)
            (tmp_path / "release-a").touch()
            await until((tmp_path / "entered-other").exists, timeout=8)
            assert not (tmp_path / "entered-same").exists()
            assert runtime.task_dispatch.queue_reason(jobs["same"]["run_id"]) == "repository_busy"

            cleanup = jobs["cleanup"]
            routed["cleanup_id"] = cleanup["task_id"]
            counter = repo / "counter"
            await until(counter.exists, timeout=8)
            # 在事务已更新意图并已插材料、但尚未提交停手消息时故障。
            with tasks.store._write() as db:
                db.execute(
                    "CREATE TRIGGER fail_stop BEFORE INSERT ON task_messages"
                    " WHEN NEW.kind='stop' BEGIN SELECT RAISE(ABORT,'fixture rollback'); END"
                )
            try:
                with pytest.raises(sqlite3.IntegrityError, match="fixture rollback"):
                    tasks.control_task(
                        cleanup["task_id"],
                        "pause",
                        intent_id="failed-pause",
                        message="未提交的新材料",
                        attachments=("fixture.jpg",),
                    )
                assert tasks.get_task(cleanup["task_id"])["status"] == "open"
                assert not rows(
                    tasks, "SELECT kind FROM task_messages WHERE text=?", "未提交的新材料"
                )
                assert not rows(
                    tasks, "SELECT revision FROM task_requirements WHERE text=?", "未提交的新材料"
                )
                assert not (repo / "progress.txt").exists()
            finally:
                with tasks.store._write() as db:
                    db.execute("DROP TRIGGER fail_stop")
            await say(PAUSE, "秘书确认 pause", album=("red", "blue"))
            await until((tmp_path / "entered-same").exists, timeout=8)
            stopped = tasks.get_task(cleanup["task_id"])
            assert (stopped["status"], stopped["outcome"], stopped["run_id"]) == (
                "paused",
                "stopped",
                cleanup["run_id"],
            )
            stored = stopped["last_checkpoint"]
            assert stored["text"] == "已停止并保存"
            assert (repo / "progress.txt").read_text() == "已保存收尾"
            status_rows = rows(
                tasks,
                "SELECT t.status,r.outcome,m.text,m.attachment_refs FROM tasks t"
                " JOIN runs r USING(task_id) JOIN task_messages m USING(task_id)"
                " WHERE t.task_id=? AND m.kind='requirement' AND m.text='图用第二张'",
                cleanup["task_id"],
            )
            assert len(status_rows) == 1 and status_rows[0][:3] == (
                "paused",
                "stopped",
                "图用第二张",
            )
            assert [Path(path).read_bytes() for path in json.loads(status_rows[0][3])] == [
                (tmp_path / f"{color}.jpg").read_bytes() for color in ("red", "blue")
            ]
            assert rows(tasks, "SELECT COUNT(*) FROM runs WHERE task_id=?", cleanup["task_id"]) == [
                (1,)
            ]
            (job,) = rows(
                tasks, "SELECT pid,stopped FROM worker_jobs WHERE run_id=?", cleanup["run_id"]
            )
            assert job[1] and not group_alive(job[0])
            frozen_counter = counter.read_bytes()

            for label in ("b", "c", "d", "other", "same"):
                (tmp_path / f"release-{label}").touch()
            await until(lambda: not tasks.store.active_worker_ids(), timeout=10)
            assert counter.read_bytes() == frozen_counter
            for label, registered in jobs.items():
                detail = tasks.get_task(registered["task_id"])
                assert (
                    id_pair(detail) == id_pair(registered)
                    and detail["run_id"] == registered["run_id"]
                )
                if label != "cleanup":
                    assert detail["deliveries"][0]["run_id"] == detail["run_id"]
            history = read_history_readonly(runtime.session_path)
            users = [
                row
                for row in history.items
                if row.get("role") == "user" and row.get("source_message_ids")
            ]
            assert DELEGATE in users[0]["content"] and users[0]["recorded_at"].startswith(
                "2026-11-19"
            )
            (continued,) = (row for row in users if row.get("content") == CONTINUE)
            assert continued["recorded_at"].startswith("2026-11-20")
            assert runtime.telegram_inbox.unhandled(tg.adapter._scope) == []
            assert sum(ANSWER in text for text in requested) == 1
            assert tg.offsets == [None, 2, 3, 4, *range(6, 17)]
            assert runtime.telegram_inbox.offset(tg.adapter._scope) == 18
            assert not tg.errors
        finally:
            for label in ("research", "a", "b", "c", "d", "other", "same"):
                (tmp_path / f"release-{label}").touch()
            runtime.stop()
            delivery_loop.cancel()
            await asyncio.gather(delivery_loop, return_exceptions=True)
            await tg.close()

    with workflow.open_app(create) as runtime:
        asyncio.run(exercise(runtime))


def test_next_day_explicit_continue_adopts_old_queue_once(workflow, tmp_path):
    with closing(TaskStore(workflow.ledger, workflow.task_root)) as store:
        old = store.register_task(
            scope="fixture",
            intent_id="old",
            generation="yesterday",
            title="昨日旧排队",
            goal="workflow-tag:oldqueue",
        )
    calls = []

    def create(**request):
        item = request["input"][-1]
        if item.get("type") == "function_call_output":
            calls.append(json.loads(item["output"]))
            return turn(reply("已交给原负责人。"))
        assert CONTINUE in latest_text(request)
        return turn(
            call(
                "control_task",
                "continue",
                task_id=old["task_id"],
                action="continue",
                message="再补一节",
            )
        )

    async def exercise(runtime):
        tg = TelegramWorkflow(runtime)
        tasks = runtime.tasks
        runtime.start(tg.adapter.view)
        try:
            assert tasks.get_task(old["task_id"])["run_id"] == old["run_id"]
            assert not runtime.task_dispatch.schedule_one()
            assert not tasks.store.active_worker_ids() and not calls
            assert not (tmp_path / "entered-oldqueue").exists()
            await tg.submit(CONTINUE)
            # 新 update ID 同一 message_id：测试去重经过真正的持久收件路径。
            duplicate = tg.updates[-1].to_dict()
            duplicate["update_id"] += 1
            tg.updates.append(Update.de_json(duplicate, None))
            await tg.poll()
            await until((tmp_path / "entered-oldqueue").exists, timeout=8)
            await until(lambda: "已交给原负责人。" in tg.bot.texts)
            assert tg.offsets == [None, 2]
            assert len(calls) == 1 and id_pair(calls[0]) == id_pair(old)
            assert calls[0]["run_id"] != old["run_id"]
            assert rows(tasks, "SELECT COUNT(*) FROM worker_executions") == [(1,)]
            assert rows(tasks, "SELECT COUNT(*) FROM task_requirements WHERE text='再补一节'") == [
                (1,)
            ]
            (tmp_path / "release-oldqueue").touch()
            await until(lambda: tasks.get_task(old["task_id"])["deliveries"], timeout=8)
            final = tasks.get_task(old["task_id"])
            assert final["deliveries"][0]["run_id"] == calls[0]["run_id"]
            assert id_pair(final) == id_pair(old)
        finally:
            (tmp_path / "release-oldqueue").touch()
            runtime.stop()
            await tg.close()

    with workflow.open_app(create) as runtime:
        asyncio.run(exercise(runtime))
