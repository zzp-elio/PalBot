"""用假时钟驱动持久规则、真实秘书 Inbox 及假模型回合。"""

import json
import queue
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from openai import OpenAI

from palbot.core.agent import agent_loop, run_tool
from palbot.crons import SHANGHAI, TICK_SECONDS, CronSchedule, CronScheduler
from palbot.memory.memory_sync import MemorySync
from palbot.runtime import Runtime, TurnView
from palbot.tasks.coordinator import V1TaskCoordinator
from palbot.tasks.task_messages import AgentInbox, record_cron_due, record_subagent_result
from palbot.tasks.task_schema import V1_SCHEMA_V12
from palbot.tasks.task_store import V1TaskStore
from palbot.tooling.tool_context import ToolContext
from palbot.tooling.tools import CRON_TOOL_NAMES, SUBAGENT_TOOL_NAMES, WORKER_TOOL_NAMES
from tests.test_memory_sync import client_for
from tests.test_runtime import reply, turn
from tests.test_v1_worker import call

START = datetime(2026, 11, 26, 8, 0, 30, tzinfo=SHANGHAI)


def test_cron_rules_and_no_offline_catch_up(tmp_path):
    path = tmp_path / "crons.json"
    now = START
    due = []
    scheduler = CronScheduler(path, due.append, clock=lambda: now)
    scheduler.start()
    try:
        def execute(name, **args):
            return json.loads(run_tool(call(name, **args), jobs=None, crons=scheduler))

        once = execute("create_cron", instruction="一次提醒", at="2026-11-26T08:01")
        daily = execute("create_cron", instruction="定期检查", cron="1 8 * * *")
        cancel = execute("create_cron", instruction="取消这项", cron="* * * * *")
        assert execute("list_crons") == [once, daily, cancel]
        assert daily["timezone"] == "Asia/Shanghai"
        assert daily["next_at"] == once["next_at"] == "2026-11-26T08:01:00+08:00"
        assert execute("cancel_cron", cron_id=cancel["cron_id"])["enabled"] is False
        original = path.read_bytes()
        for args in ({}, {"at": "2026-11-26T08:00Z"}, {"at": "2026-11-26"},
                     {"at": "2026-11-27T08:00", "cron": "* * * * *"},
                     {"at": "2026-11-27T08:00", "cron": ""},
                     {"at": "", "cron": "0 9 * * *"},
                     {"cron": "0 0 30 feb *"}, {"cron": "0 0 * * 9"}):
            with pytest.raises(ValueError):
                scheduler.create("坏规则", **args)
        assert original == path.read_bytes()
        assert not due
    finally:
        scheduler.close()

    now += timedelta(hours=2)
    restarted = CronScheduler(path, due.append, clock=lambda: now)
    restarted.start()
    try:
        restarted.tick()
        first, second, third = restarted.list()
        assert not due and not first["enabled"] and not third["enabled"]
        assert second["cron_id"] == daily["cron_id"]
        assert second["next_at"] == "2026-11-27T08:01:00+08:00"
        assert second["instruction_preview"] == "定期检查"
        now += timedelta(days=1, hours=-2, minutes=1)
        restarted.tick()
        restarted.tick()
        assert [item.cron_id for item in due] == [daily["cron_id"]]
        assert restarted.list()[1]["next_at"] == "2026-11-28T08:01:00+08:00"
    finally:
        restarted.close()


@pytest.mark.parametrize("failure", ["json", "shape", "schedule", "next_at", "read", "replace"])
def test_bad_cron_rules_do_not_stop_secretary_or_accept_rule_operations(
    tmp_path, monkeypatch, caplog, failure,
):
    cron_path = tmp_path / "crons.json"
    rule = {
        "cron_id": "original", "instruction": "synthetic-cron-private-text", "at": None,
        "cron": "* * * * *", "enabled": True, "next_at": START.isoformat(),
    }
    if failure == "schedule":
        rule["cron"] = "bad schedule"
    if failure == "next_at":
        rule.update(cron=None, at="2099-01-01T10:00:00+08:00", next_at="invalid")
    saved = {"json": b"[\"unfinished", "shape": b"{}"}.get(failure, json.dumps([rule]).encode())
    cron_path.write_bytes(saved)

    if failure == "read":
        read_text = Path.read_text

        def deny_read(path, *args, **kwargs):
            if path == cron_path:
                raise PermissionError("synthetic-cron-private-text")
            return read_text(path, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", deny_read)
    if failure == "replace":
        from palbot import crons

        replace = crons.os.replace

        def deny_replace(source, target):
            if target == cron_path:
                raise PermissionError("synthetic-cron-private-text")
            return replace(source, target)

        monkeypatch.setattr(crons.os, "replace", deny_replace)

    notices = []
    replies = queue.Queue()
    requests = []

    def create(**request):
        requests.append(request)
        assert CRON_TOOL_NAMES.isdisjoint(tool["name"] for tool in request["tools"])
        assert "当前定时规则管理不可用" in request["instructions"]
        assert "用 create_cron" not in request["instructions"]
        if len(requests) == 1:
            return turn(
                call("create_cron", instruction="new", cron="* * * * *"),
                call("list_crons"), call("cancel_cron", cron_id="original"),
            )
        outputs = [
            row["output"] for row in request["input"] if row.get("type") == "function_call_output"
        ]
        assert len(outputs) == 3 and all("当前入口无法管理定时规则" in out for out in outputs)
        return turn(reply("秘书正常回复"))

    path = tmp_path / "main.jsonl"
    memory = client_for(pytest.fail)
    sync = MemorySync(path, memory)
    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    with closing(V1TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
        inbox = AgentInbox(store)
        with closing(Runtime(client, "fake", path, [], agent_inbox=inbox,
                             memory=memory, memory_sync=sync)) as runtime:
            scheduler = runtime.crons
            scheduler._clock = lambda: START
            runtime.connect_workers(
                api_key="fake", base_url="https://example.invalid", environment={},
            )
            view = TurnView(notice=notices.append, reply=replies.put)
            runtime.start(view)
            assert runtime.crons is None and scheduler._thread.ident is None
            assert runtime.v1_dispatch._thread.is_alive() and sync._thread.is_alive()
            runtime.submit("检查定时并回复", view)
            assert replies.get(timeout=5) == "秘书正常回复", notices
            if failure == "json":
                with store._write() as db:
                    record_cron_due(db, "previous", START.isoformat(), "已登记提醒")
                runtime.wake_inbox()
                assert replies.get(timeout=5) == "秘书正常回复", notices
                assert "已登记提醒" in requests[-1]["input"][-1]["content"]
        scheduler.close()

    assert cron_path.read_bytes() == saved
    assert "定时任务不可用" in notices[0] and "cron.startup_failed" in caplog.text
    assert "synthetic-cron-private-text" not in caplog.text + " ".join(notices)
    if failure == "json":
        cron_path.write_text(json.dumps([rule]), encoding="utf-8")
        with closing(CronScheduler(cron_path, pytest.fail, clock=lambda: START)) as restarted:
            restarted.start()
            assert [row["cron_id"] for row in restarted.list()] == ["original"]


@pytest.mark.parametrize(("expression", "expected"), [
    ("*/15 8 * * thu", "2026-11-26T08:15:00+08:00"),
    ("5,10 9 1 * thu", "2026-11-26T09:05:00+08:00"),
    ("0 0 29 feb *", "2028-02-29T00:00:00+08:00"),
    ("0 0 * * 7", "2026-11-29T00:00:00+08:00"),
])
def test_five_field_cron_calendar(expression, expected):
    assert CronSchedule.parse(expression).next_after(START).isoformat() == expected


@pytest.mark.parametrize("role", ["secretary", "worker", "subagent"])
def test_optional_tool_fields_disable_strict_in_responses_requests(tmp_path, role):
    shared_names = {
        "read_file", "write_file", "edit_file", "run_shell", "job_list", "job_output",
        "job_kill", "web_search", "web_fetch",
    }
    optional_names = {"read_file", "run_shell", "web_search"}
    if role == "secretary":
        optional_names.update({
            "create_cron", "delegate_task", "update_task", "list_tasks", "get_task",
            "stop_task_run", "send_user_file",
        })

    def respond(request):
        assert request.url.path == "/v1/responses"
        schemas = {tool["name"]: tool for tool in json.loads(request.content)["tools"]}
        assert {name for name, tool in schemas.items() if "strict" in tool} == optional_names
        assert all(schemas[name]["strict"] is False for name in optional_names)
        if role == "secretary":
            assert schemas["create_cron"]["parameters"]["required"] == ["instruction"]
        elif role == "worker":
            assert schemas.keys() == shared_names | {"spawn_subagent"}
        else:
            assert schemas.keys() == shared_names
        return httpx.Response(
            200, headers={"Content-Type": "text/event-stream"},
            text='event: response.completed\ndata: {"type":"response.completed"}\n\n',
        )

    crons = CronScheduler(tmp_path / "crons.json", lambda _: None, clock=lambda: START)
    store = V1TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")
    with closing(store), OpenAI(
        api_key="fixture", base_url="https://offline.invalid/v1",
        http_client=httpx.Client(transport=httpx.MockTransport(respond)),
    ) as client:
        tasks = V1TaskCoordinator(store) if role == "secretary" else None
        worker = None if role == "secretary" else ToolContext(
            "task", "worker", "run", tmp_path.resolve(), role=role,
        )
        agent_loop(
            client, "fixture", [], lambda _: None, lambda *_: None, lambda _: None,
            jobs=None, cache_key="cron-fixture", drain_steer=list, crons=crons,
            tasks=tasks, worker=worker,
        )


@pytest.mark.parametrize("channel", ["local", "telegram"])
def test_cron_run_waits_for_normal_turn_and_replies_to_current_view(tmp_path, channel):
    now = START
    entered = threading.Event()
    release = threading.Event()
    requests = []
    replies = queue.Queue()

    def create(**request):
        requests.append(request)
        assert CRON_TOOL_NAMES <= {tool["name"] for tool in request["tools"]}
        assert "这一短回合回复用户" in request["instructions"]
        if len(requests) == 1:
            tool = next(tool for tool in request["tools"] if tool["name"] == "create_cron")
            params = tool["parameters"]
            assert params["required"] == ["instruction"]
            assert "空串或 null" in tool["description"]
            assert "省略 cron" in params["properties"]["at"]["description"]
            assert "先查询当前时间" in params["properties"]["at"]["description"]
            assert "省略 at" in params["properties"]["cron"]["description"]
            return turn(call("create_cron", instruction="空闲时整理一次",
                             at="2026-11-26T08:01"))
        if len(requests) == 2:
            assert "cron_id" in request["input"][-1]["output"]
            entered.set()
            assert release.wait(8)
            return turn(call("list_crons"))
        if len(requests) == 3:
            assert not any("cron_due" in str(row.get("content")) for row in request["input"])
            return turn(reply("普通回合结束"))
        assert len(requests) == 4
        assert request["input"][-1]["content"].startswith("<task-notification>\ncron_due")
        assert "空闲时整理一次" in request["input"][-1]["content"]
        return turn(reply("定时回合的秘书答复"))

    store = V1TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")
    inbox = AgentInbox(store)
    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    runtime = Runtime(client, "fake", tmp_path / "main.jsonl", [], agent_inbox=inbox)
    runtime.crons._clock = lambda: now
    active = TurnView(reply=replies.put)
    inactive = TurnView(reply=lambda msg: replies.put(("错误入口", msg)))
    runtime.register_view(channel, active)
    try:
        runtime.start(inactive)
        runtime.mark_spoke(active, channel=channel)
        runtime.submit("定一个提醒", active)
        assert entered.wait(6)
        now += timedelta(minutes=1)
        runtime.crons.tick()
        runtime.crons.tick()
        [message] = inbox.pending()
        assert message.kind == "cron_due" and message.task_id is message.run_id is None
        assert runtime._wake.is_set()
        assert replies.empty() and len(requests) == 2
        release.set()
        assert replies.get(timeout=6) == "普通回合结束"
        assert replies.get(timeout=6) == "定时回合的秘书答复"
        assert not runtime.subagents._running and not store.active_worker_ids()
        assert CRON_TOOL_NAMES.isdisjoint(WORKER_TOOL_NAMES | SUBAGENT_TOOL_NAMES)
        with store._database() as db:
            assert db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 0
            [row] = db.execute("SELECT state FROM agent_messages WHERE kind='cron_due'")
            assert row["state"] == "handled"
    finally:
        release.set()
        runtime.close()
        store.close()
    assert not runtime.crons._thread.is_alive()


def test_v13_migrates_v12_and_preserves_old_messages(tmp_path):
    path = tmp_path / "v12.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript(V1_SCHEMA_V12)
        db.execute("PRAGMA user_version=12")
        db.row_factory = sqlite3.Row
        record_subagent_result(db, "short", "failed", "上一版内容")
        old = tuple(db.execute("SELECT * FROM agent_messages").fetchone())
        db.execute("UPDATE sqlite_sequence SET seq=10 WHERE name='agent_messages'")
    store = V1TaskStore(path, tmp_path / "tasks")
    try:
        with store._write() as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == 13
            assert tuple(db.execute("SELECT * FROM agent_messages").fetchone()) == old
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []
            new = record_cron_due(db, "rule", START.isoformat(), "新规则")
            assert new == record_cron_due(db, "rule", START.isoformat(), "新规则") == 11
            assert record_cron_due(db, "rule", (START + timedelta(days=1)).isoformat(),
                                   "新规则") == 12
            with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
                db.execute("UPDATE agent_messages SET recipient_id='worker:a' WHERE message_id=?",
                           (new,))
        old, new, _ = AgentInbox(store).pending()
        assert old.kind == "subagent_result" and new.kind == "cron_due"
    finally:
        store.close()


def test_idle_runtime_tick_wakes_secretary_without_a_user_turn(tmp_path):
    assert TICK_SECONDS == 1
    now = START
    replies = queue.Queue()
    calls = []

    def create(**request):
        calls.append(request)
        assert "这是一条空闲提醒" in request["input"][-1]["content"]
        return turn(reply("到点了"))

    store = V1TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")
    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    runtime = Runtime(client, "fake", tmp_path / "main.jsonl", [], agent_inbox=AgentInbox(store))
    runtime.crons._clock = lambda: now
    try:
        runtime.start(TurnView(reply=replies.put))
        runtime.crons.create("这是一条空闲提醒", at="2026-11-26T08:00:40+08:00")
        assert calls == [] and replies.empty()
        now += timedelta(seconds=10)
        assert replies.get(timeout=6) == "到点了"
        assert len(calls) == 1
    finally:
        runtime.close()
        store.close()
