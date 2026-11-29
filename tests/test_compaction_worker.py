import json
import queue
import socket
from contextlib import closing

import pytest

from palbot.context.session import (
    SessionWriteError,
    append_durable_item,
    append_items,
    append_response_boundary,
    load_session,
    read_worker_history,
)
from palbot.runtime import Runtime, TurnView
from palbot.tasks import worker_main
from palbot.tasks.task_messages import AgentInbox
from palbot.tasks.task_store import V1TaskStore
from palbot.tasks.worker_main import Worker
from palbot.tasks.worker_protocol import VERSION
from palbot.tooling.tool_context import ToolContext
from tests.test_agent import item_done_event
from tests.test_compaction import terminal
from tests.test_compaction_runtime import Client, seed
from tests.test_session_compaction import call, reply
from tests.test_session_compaction import terminal as completed
from tests.test_v1_runtime import worker_result


def worker_history(path, usage):
    old = {"role": "user", "content": "这个整班处理中。", "message_id": "inbox-v1:old"}
    append_durable_item(path, old)
    for text in ("早期工作范围 " * 100, "最近工作证据 " + "x" * 90_000):
        append_items(path, [{"role": "assistant", "content": text}], durable=True)
        loaded = load_session(path)
        append_response_boundary(path, loaded.metadata, len(loaded.history), usage, 0)
    return old


def run_worker(path, client, run_id, monkeypatch, *, messages=(), final_actions=("finish",)):
    parent, child = socket.socketpair()
    calls = []
    incoming = iter(messages)
    actions = iter(final_actions)

    def rpc(kind, **payload):
        calls.append((kind, payload))
        if kind == "inbox":
            return next(incoming, [])
        if kind == "final":
            return {"action": next(actions)}
        return None

    with parent, child:
        worker = Worker(parent, child, {"version": VERSION, "run_id": run_id, "nonce": "test"})
        monkeypatch.setattr(worker, "rpc", rpc)
        context = ToolContext("task", path.stem, run_id, path.parent)
        worker.run_inbox("fixture", path, context, lambda: client)
    return calls


def test_worker_compacts_after_real_tool_and_next_run_replays_checkpoint(tmp_path, monkeypatch):
    path = tmp_path.resolve() / "stable-sub.jsonl"
    worker_history(path, 599_999)
    file = path.parent / "sample.txt"
    file.write_text("本地夹具读取证据")
    tool = call("read-real-file").model_copy(update={
        "name": "read_file", "arguments": json.dumps({"path": str(file)}),
    })
    answer = reply("第一班已经读取", "first")
    client = Client(
        [[item_done_event(tool), completed([tool], 599_000, 1000)],
         [item_done_event(answer), completed([answer], 300, 20)]],
        [[terminal("第一班早期工作交接")]],
    )
    calls = run_worker(path, client, "run-first", monkeypatch)
    observed = [data["call_id"] for name, data in calls if name == "tool_observed"]
    assert observed == ["read-real-file"]
    assert [data["text"] for name, data in calls if name == "final"] == ["第一班已经读取"]
    assert len(client.calls) == 2 and len(client.summary.calls) == 1
    assert "下一班继续工作" in client.summary.calls[0]["instructions"]
    assert "这个整班处理中" in client.summary.calls[0]["input"][0]["content"]
    assert client.calls[1]["input"][0]["content"].endswith("第一班早期工作交接")
    assert "本地夹具读取证据" in client.calls[1]["input"][-1]["output"]
    state = load_session(path)
    assert state.history[0]["message_id"] == "inbox-v1:old"
    assert state.metadata.context_tokens == 320 and state.metadata.checkpoint is not None

    sequel = reply("下一班继续", "next")
    other_client = Client([[item_done_event(sequel), completed([sequel], 400, 20)]])
    second = run_worker(path, other_client, "run-second", monkeypatch)
    assert [data["text"] for name, data in second if name == "final"] == ["下一班继续"]
    assert other_client.calls[0]["input"][0] == client.calls[1]["input"][0]
    config = json.loads(other_client.calls[0]["instructions"].split("本班运行信息\n", 1)[1])
    assert config["run_id"] == "run-second" and config["sub_id"] == path.stem
    assert not other_client.summary.calls and not any(name == "tool_observed" for name, _ in second)
    assert load_session(path).metadata.context_tokens == 420
    preview = read_worker_history(path, 1, 20, redact=str)
    assert "下一班继续" in preview and "第一班早期工作交接" not in preview


def test_worker_preserves_current_rpc_input_already_in_history(tmp_path, monkeypatch):
    path = tmp_path.resolve() / "worker.jsonl"
    old = worker_history(path, 600_000)
    answer = reply("收到原文")
    client = Client([[item_done_event(answer), completed([answer], 100, 1)]])
    calls = run_worker(path, client, "run", monkeypatch, messages=[[old]])
    assert [data["text"] for name, data in calls if name == "final"] == ["收到原文"]
    assert not client.summary.calls
    assert "这个整班处理中" in client.calls[0]["input"][0]["content"]
    assert sum(item.get("message_id") == old["message_id"]
               for item in load_session(path).history) == 1


@pytest.mark.parametrize("failure", ["summary", "disk"])
def test_worker_compaction_failure_exits_only_current_run(tmp_path, monkeypatch, failure):
    first = tmp_path.resolve() / "first.jsonl"
    second = first.with_name("second.jsonl")
    worker_history(first, 900_000)
    worker_history(second, 300)
    if failure == "disk":
        def fail_commit(*_args):
            raise SessionWriteError("模拟检查点同步问题")

        monkeypatch.setattr(worker_main, "append_compaction", fail_commit)
        outputs = [[terminal("本次交接")]]
    else:
        outputs = [[terminal("")], [terminal("")]]
    client = Client(summary=outputs)
    calls = run_worker(first, client, "run-failed", monkeypatch)
    [reason] = [data["reason"] for name, data in calls if name == "exit"]
    assert ("无法安全读写" if failure == "disk" else "紧急压缩失败") in reason
    assert not client.calls and load_session(first).metadata.checkpoint is None
    assert load_session(second).metadata.context_tokens == 300
    answer = reply("另一 Worker 仍可工作")
    other = Client([[item_done_event(answer), completed([answer], 400, 20)]])
    resumed = run_worker(second, other, "run-other", monkeypatch)
    assert [data["text"] for name, data in resumed if name == "final"] == ["另一 Worker 仍可工作"]


def test_running_worker_can_report_during_secretary_dream(tmp_path, monkeypatch):
    path = tmp_path / "secretary.jsonl"
    state = seed(path, 450_000)
    clock = [0]
    reports = queue.Queue()
    done = reply("后台汇报已收到")
    client = Client([[item_done_event(done), completed([done], 450, 20)]])
    with closing(V1TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
        inbox = AgentInbox(store)
        with closing(Runtime(
            client, "fixture", path, state.history, agent_inbox=inbox,
            session_metadata=state.metadata,
        )) as secretary:
            secretary.compactor.clock = lambda: clock[0]
            secretary.compactor.keep_tokens = 1

            def worker_reports(**kwargs):
                client.summary.calls.append(kwargs)
                worker_result(inbox, tmp_path)
                assert reports.empty()
                assert any(item.kind == "run_result" for item in inbox.pending())
                yield terminal("秘书空闲摘要")

            monkeypatch.setattr(client.summary, "create", worker_reports)
            secretary.start(TurnView(reply=reports.put))
            clock[0] = 1800
            secretary.wake_inbox()
            assert reports.get(timeout=4) == "后台汇报已收到"
            assert secretary.session_metadata.checkpoint is not None
            assert client.calls[0]["input"][0]["content"].endswith("秘书空闲摘要")
            assert "Worker 的实际正文" in client.calls[0]["input"][-1]["content"]
            assert not inbox.has_unfinished()
