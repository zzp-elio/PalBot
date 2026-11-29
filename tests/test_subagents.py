"""真实 Inbox、Shell 和 Worker 接线，假 Responses 客户端。"""

import json
import logging
import os
import queue
import threading
from types import SimpleNamespace

import pytest

from palbot.runtime import Runtime
from palbot.tasks.task_messages import AgentInbox, record_subagent_result
from palbot.tasks.task_store import WORKER_LIMIT, V1TaskStore
from palbot.tooling import tools
from palbot.tooling.tool_context import JobOwner
from tests.test_runtime import reply, turn
from tests.test_v1_worker import call, delegate, run_status, runtime_for, wait_for


class Model:
    def __init__(self, create):
        self.responses = SimpleNamespace(create=create)


def test_secretary_spawns_and_receives_only_final_reply(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path.resolve())
    entered = threading.Event()
    release = threading.Event()
    child_rounds = []

    def create(**request):
        history = request["input"]
        if "你是一次性子助手" in request["instructions"]:
            child_rounds.append(request)
            assert {tool["name"] for tool in request["tools"]} == {
                "read_file", "write_file", "edit_file", "run_shell",
                "job_list", "job_output", "job_kill", "web_search", "web_fetch",
            }
            if len(child_rounds) == 1:
                entered.set()
                assert release.wait(8)
                return turn(
                    call("spawn_subagent", instruction="非法套娃"),
                    call("send_user_message", text="不能发送"),
                    call("write_file", path=".env", content="不可写"),
                    call("write_file", path="work.txt", content="短跑办事"),
                    call("run_shell", command="sleep 0.6; pwd; cat work.txt", background=True),
                )
            if len(child_rounds) == 2:
                outputs = [x["output"] for x in history if "output" in x]
                assert len(outputs) == 5 and all("权限拒绝" in x for x in outputs[:3])
                assert "转后台" in outputs[-1]
                return turn(reply("内部暂答"))
            notice = [x["content"] for x in history if isinstance(x.get("content"), str)
                      and x["content"].startswith("<task-notification>")]
            assert len(notice) == 1 and str(tmp_path.resolve()) in notice[0]
            assert notice[0].endswith("短跑办事\n</task-notification>")
            return turn(reply("短跑最后一句"))
        if "subagent_result" in str(history[-1]):
            assert history[-1]["content"].endswith("短跑最后一句\n</task-notification>")
            assert "内部暂答" not in str(history)
            return turn(reply("秘书已接手"))
        if history[-1].get("type") == "function_call_output":
            receipt = json.loads(history[-1]["output"])
            assert receipt["status"] == "started" and len(receipt["subagent_id"]) == 12
            return turn(reply("秘书先答"))
        return turn(call("spawn_subagent", instruction="核对一个文件"))

    with runtime_for(tmp_path, "empty", Model(create)) as (store, _, runtime, results, view):
        runtime.submit("分头核对", view)
        try:
            assert results.get(timeout=7) == "秘书先答"
            assert entered.wait(2) and len(child_rounds) == 1
        finally:
            release.set()
        assert results.get(timeout=7) == "秘书已接手"
        assert (tmp_path / "work.txt").read_text() == "短跑办事"
        assert not (tmp_path / ".env").exists()
        with store._database() as db:
            for table in ("tasks", "task_runs", "shell_jobs"):
                assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
            assert [tuple(row) for row in db.execute(
                "SELECT kind,state,recipient_id FROM agent_messages ORDER BY message_id",
            )] == [("user_input", "handled", "secretary"), (
                "subagent_result", "handled", "secretary",
            )]
    assert [p.name for p in tmp_path.rglob("*.jsonl")] == ["main.jsonl"]
    assert "短跑办事" not in str([getattr(r, "palbot_fields", {}) for r in caplog.records])


def test_real_worker_waits_and_receives_its_own_subagent(tmp_path):
    entered = threading.Event()
    release = threading.Event()

    def create(**request):
        if "你是一次性子助手" in request["instructions"]:
            entered.set()
            assert release.wait(8)
            if any(item.get("type") == "function_call_output" for item in request["input"]):
                return turn(reply("短跑最终复核"))
            return turn(call("write_file", path="worker-child.txt", content="继承工人目录"))
        return turn()

    with runtime_for(tmp_path, "subagent", Model(create)) as (store, tasks, runtime, _, _):
        started = delegate(tasks, tmp_path)
        run_id = started["run_id"]
        try:
            assert entered.wait(8)
            wait_for(lambda: (tmp_path / "worker-saw-receipt").exists())
            assert store.get_run(run_id)["status"] == "running"
            assert runtime.subagents.waiting(run_id)
        finally:
            release.set()
        result = wait_for(lambda: run_status(store, run_id, "completed"))
        assert result["final_response"] == "Worker 已接手短跑结论"
        assert (tmp_path / "worker-saw-receipt").exists()
        output = store.task_root / started["task_id"] / "worker-child.txt"
        assert output.read_text() == "继承工人目录"
        with store._database() as db:
            [record] = db.execute("SELECT * FROM agent_messages WHERE kind='subagent_result'")
            assert (record["recipient_id"], record["run_id"], record["state"]) == (
                f"worker:{started['sub_id']}", run_id, "handled",
            )


def test_limit_failure_no_retries_and_independent_seats(tmp_path):
    calls = queue.Queue()
    release = threading.Event()

    def create(**request):
        calls.put(request)
        assert release.wait(8)
        raise ValueError("合成模型失败")

    store = V1TaskStore(tmp_path / "v1.sqlite", tmp_path / "tasks")
    inbox = AgentInbox(store)
    runtime = Runtime(Model(create), "fake", tmp_path / "main.jsonl", [], agent_inbox=inbox)
    try:
        for i in range(WORKER_LIMIT):
            workspace = tmp_path / f"workspace-{i}"
            workspace.mkdir()
            store.delegate(
                title="独立任务", description="说明", message="开始",
                repo_path=workspace, operation_id=f"worker-{i}",
            )
            store.claim_next_run(generation="test", nonce=f"nonce-{i}")
        def start(prompt):
            return runtime.subagents.spawn(prompt, tmp_path.resolve())
        ids = [json.loads(start(f"要求{i}"))["subagent_id"] for i in range(3)]
        with pytest.raises(ValueError, match="3 个子助手"):
            start("第四个")
        with pytest.raises(ValueError, match="空 instruction"):
            tools.spawn_subagent({"instruction": "  "}, start)
        for _ in ids:
            calls.get(timeout=3)
        assert len(store.active_worker_ids()) == WORKER_LIMIT == 5
        release.set()
        notices = wait_for(lambda: out if len(out := inbox.pending()) == 3 else None)
        assert {n.content["subagent_id"] for n in notices} == set(ids)
        assert all(n.content["status"] == "failed" and "合成模型失败" in n.content["text"]
                   for n in notices)
        assert calls.empty() and runtime._wake.is_set()
    finally:
        release.set()
        runtime.close()
        store.close()


def test_close_reaps_local_shell_and_drops_unfinished_result(tmp_path):
    running_pid = tmp_path / "shell.pid"

    def create(**request):
        if not any(item.get("type") == "function_call_output" for item in request["input"]):
            return turn(call("run_shell", command="printf %s $$ > shell.pid; sleep 30",
                             background=True))
        return turn(reply("仍需等作业"))

    store = V1TaskStore(tmp_path / "v1.sqlite", tmp_path / "tasks")
    inbox = AgentInbox(store)
    runtime = Runtime(Model(create), "fake", tmp_path / "main.jsonl", [], agent_inbox=inbox)
    try:
        runtime.subagents.spawn("临时命令", tmp_path.resolve())
        assert wait_for(lambda: running_pid.is_file() and running_pid.read_text())
    finally:
        runtime.close()
        store.close()
    with pytest.raises(ProcessLookupError):
        os.kill(int(running_pid.read_text()), 0)
    assert not runtime.subagents._running
    reopened = V1TaskStore(store.db_path, store.task_root)
    try:
        assert AgentInbox(reopened).pending() == []
    finally:
        reopened.close()


def test_pending_subagent_result_blocks_finishing_and_cannot_move_to_successor(tmp_path):
    store = V1TaskStore(tmp_path / "v1.sqlite", tmp_path / "tasks")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    try:
        task = store.delegate(title="一件事", description="说明", message="开始",
                              repo_path=workspace, operation_id="start")
        run_id = task["run_id"]
        store.claim_next_run(generation="test", nonce="nonce")
        assert store.mark_run_started(run_id, nonce="nonce", pid=100)
        inbox = AgentInbox(store, f"worker:{task['sub_id']}", run_id=run_id)
        [instruction] = inbox.pending()
        inbox.write_history(tmp_path / "observed.jsonl", instruction)
        inbox.claim([instruction.message_id])
        with store._write() as db:
            parent = JobOwner(task["task_id"], task["sub_id"], run_id)
            message = record_subagent_result(db, "short", "completed", "回复", parent=parent)
            assert message == record_subagent_result(db, "short", "completed", "回复",
                                                      parent=parent)
        assert not store.begin_finishing(run_id, "应等结果")
        [notice] = inbox.pending()
        assert notice.message_id == message
        inbox.write_history(tmp_path / "observed.jsonl", notice)
        inbox.claim([message])
        assert store.begin_finishing(run_id, "收到结果后收尾")
        store.settle_run(run_id, "completed", stop_confirmed=True)
        with store._write() as db:
            late = record_subagent_result(db, "late", "failed", "晚到", parent=parent)
            row = db.execute("SELECT run_id,state FROM agent_messages WHERE message_id=?",
                             (late,)).fetchone()
            assert tuple(row) == (run_id, "interrupted")
    finally:
        store.close()
