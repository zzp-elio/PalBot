import json
import queue
import socket
import sqlite3
from contextlib import closing

import pytest
from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage

from palbot.context import session
from palbot.context.session import (
    SessionFormatError,
    SessionWriteError,
    append_compaction,
    append_durable_item,
    append_items,
    append_response_boundary,
    load_session,
    read_history_readonly,
    read_worker_history,
)
from palbot.core import agent
from palbot.core.agent import StreamIncompleteError, agent_loop
from palbot.core.turn_control import TurnControl, TurnInterrupted
from palbot.runtime import Runtime, TurnView
from palbot.tasks.task_messages import AgentInbox
from palbot.tasks.task_store import V1TaskStore
from palbot.tasks.worker_main import Worker
from palbot.tasks.worker_protocol import VERSION
from palbot.tooling.tool_context import ToolContext
from tests.test_agent import FakeClient, completed_event, item_done_event


def terminal(output, input_tokens=595_000, output_tokens=10_000):
    event = completed_event(cached=250_000, input_tokens=input_tokens)
    event.response.output = output
    event.response.usage.output_tokens = output_tokens
    return event


def reply(text, identity="answer"):
    return ResponseOutputMessage(
        id=identity, type="message", role="assistant", status="completed",
        content=[{"type": "output_text", "text": text, "annotations": []}],
    )


def call(identity):
    return ResponseFunctionToolCall(
        id=f"fc_{identity}", type="function_call", name="list_dir",
        arguments="{}", call_id=identity,
    )


def records(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def test_load_maintenance_recovers_latest_checkpoint_and_real_usage(tmp_path):
    path = tmp_path / "session.jsonl"
    loaded = load_session(path)
    first = {"role": "user", "content": "第一条", "message_id": "inbox-one"}
    append_durable_item(path, first)
    loaded.history.append(first)
    append_response_boundary(path, loaded.metadata, 1, 595_000, 10_000)
    assert loaded.metadata.context_tokens == 605_000
    boundary = next(iter(loaded.metadata.boundaries))
    append_compaction(path, loaded.metadata, boundary, "第一份摘要")
    assert load_session(path).metadata.context_tokens is None
    second = {"role": "assistant", "content": "第二条"}
    append_items(path, [second], durable=True)
    loaded.history.append(second)
    append_response_boundary(path, loaded.metadata, 2, 700, 15)
    third = {"role": "assistant", "content": "第三条"}
    append_items(path, [third], durable=True)
    loaded.history.append(third)
    append_response_boundary(path, loaded.metadata, 3, 710, None)
    assert load_session(path).metadata.context_tokens == 715
    second_boundary = list(loaded.metadata.boundaries)[1]
    append_compaction(path, loaded.metadata, second_boundary, "更新的摘要")
    append_durable_item(path, first)

    restored = load_session(path)
    assert restored == loaded
    assert restored.metadata.context_tokens is None
    assert restored.metadata.checkpoint.summary == "更新的摘要"
    assert restored.metadata.boundaries[second_boundary] == 2
    readonly = read_history_readonly(path)
    assert readonly.items == tuple(loaded.history)
    assert readonly.bad_lines == 0


@pytest.mark.parametrize("kind", ["boundary", "checkpoint"])
def test_uncertain_metadata_write_is_published_only_after_reopen(tmp_path, monkeypatch, kind):
    path = tmp_path / "session.jsonl"
    append_items(path, [{"role": "assistant", "content": "第一组"}], durable=True)
    metadata = load_session(path).metadata
    append_response_boundary(path, metadata, 1, 100, 10)
    original = dict(metadata.boundaries)
    append_items(path, [{"role": "assistant", "content": "第二组"}], durable=True)
    with monkeypatch.context() as patch:
        def fail_sync(_fd):
            raise OSError("注入 fsync 失败")

        patch.setattr(session.os, "fsync", fail_sync)
        with pytest.raises(SessionWriteError, match="fsync"):
            if kind == "checkpoint":
                append_compaction(path, metadata, next(iter(original)), "摘要")
            else:
                append_response_boundary(path, metadata, 2, 200, 20)

    assert metadata.boundaries == original and metadata.checkpoint is None
    assert metadata.context_tokens == 110
    recovered = load_session(path)
    if kind == "checkpoint":
        assert recovered.metadata.checkpoint.summary == "摘要"
        assert recovered.metadata.context_tokens is None
    else:
        assert list(recovered.metadata.boundaries.values()) == [1, 2]
        assert recovered.metadata.context_tokens == 220


@pytest.mark.parametrize(
    "tail", [b'{"role":"assistant"', b'{"role":"assistant","content":"legacy"}'],
)
def test_durable_append_repairs_only_unterminated_tail(tmp_path, monkeypatch, tail):
    path = tmp_path / "session.jsonl"
    append_items(path, [{"role": "user", "content": "原文"}])
    original = path.read_bytes()
    path.write_bytes(original + tail)
    append_items(path, [{"role": "assistant", "content": "继续"}], durable=True)
    assert path.read_bytes().startswith(original)
    assert [item["content"] for item in load_session(path).history] == (
        ["原文", "legacy", "继续"] if tail.endswith(b"}") else ["原文", "继续"]
    )

    def scan_all(_file):
        pytest.fail("完整尾行之后的普通追加无需遍历历史")

    monkeypatch.setattr(session, "_durable_entries", scan_all)
    append_items(path, [{"role": "assistant", "content": "末尾已完整"}], durable=True)


def test_short_write_does_not_publish_checkpoint_and_restart_repairs_tail(tmp_path, monkeypatch):
    path = tmp_path / "session.jsonl"
    append_items(path, [{"role": "assistant", "content": "已确认的原文"}], durable=True)
    metadata = load_session(path).metadata
    append_response_boundary(path, metadata, 1, 100, 20)
    before = path.read_bytes()
    write_entry = session._write_entry

    def short_write(file, entry):
        class ShortWriter:
            def write(self, raw):
                return file.write(raw[:len(raw) // 2])

        write_entry(ShortWriter(), entry)

    with monkeypatch.context() as patch:
        patch.setattr(session, "_write_entry", short_write)
        with pytest.raises(SessionWriteError, match="记录写入不完整"):
            append_compaction(path, metadata, next(iter(metadata.boundaries)), "不会启用的摘要")
    assert path.read_bytes().startswith(before) and path.read_bytes() != before
    assert read_history_readonly(path).partial_tail
    assert metadata.checkpoint is None and load_session(path).metadata == metadata
    assert path.read_bytes() == before


@pytest.mark.parametrize("corruption", ["forward-reference", "invalid-usage", "duplicate-boundary"])
def test_invalid_complete_metadata_keeps_file_for_diagnosis(tmp_path, corruption):
    path = tmp_path / "session.jsonl"
    append_items(path, [{"role": "assistant", "content": "原文"}])
    metadata = load_session(path).metadata
    append_response_boundary(path, metadata, 1, 100, 10)
    boundary = records(path)[-1]
    if corruption == "forward-reference":
        record = {"type": "compaction", "version": 1, "ts": boundary["ts"],
                  "first_kept_after_boundary": "missing", "summary": "摘要"}
    elif corruption == "invalid-usage":
        record = {**boundary, "boundary_id": "new", "input_tokens": True}
        append_items(path, [{"role": "assistant", "content": "更多原文"}])
    else:
        record = boundary
    with path.open("a") as file:
        file.write(json.dumps(record) + "\n")
    before = path.read_bytes()
    with pytest.raises(SessionFormatError):
        load_session(path)
    assert path.read_bytes() == before


def test_worker_preview_skips_maintenance_within_bounded_scan(tmp_path):
    path = tmp_path.resolve() / "worker.jsonl"
    append_items(path, [{"role": "assistant", "content": "前一条公开现场"}])
    metadata = load_session(path).metadata
    append_response_boundary(path, metadata, 1, None, None)
    append_compaction(path, metadata, next(iter(metadata.boundaries)), "private" * (10 * 1024))
    preview = read_worker_history(path, 1, 20, redact=str)
    assert "前一条公开现场" in preview and "private" not in preview
    append_items(path, [{"role": "assistant", "content": "下一组公开现场"}])
    append_response_boundary(path, metadata, 2, None, None)
    append_compaction(path, metadata, list(metadata.boundaries)[-1], "x" * (257 * 1024))
    assert "没有可显示的公开记录" in read_worker_history(path, 1, 20, redact=str)
    assert len(read_history_readonly(path).items) == 2


def test_boundaries_follow_complete_tool_batch_and_precede_steer(tmp_path, monkeypatch):
    path = tmp_path / "session.jsonl"
    loaded = load_session(path)
    tools = [call("one"), call("two")]
    answer = reply("整理完成")
    client = FakeClient([
        [*(item_done_event(item) for item in tools), terminal(tools, 500_000, 5_000)],
        [item_done_event(answer), terminal([answer])],
    ])
    executed = []

    def run_tool(item, *_args, **_kwargs):
        executed.append(item.call_id)
        return "结果"

    monkeypatch.setattr(agent, "run_tool", run_tool)
    usage = []
    agent_loop(
        client, "fake", loaded.history, lambda item: append_items(path, [item], durable=True),
        lambda *_: None, lambda *_: None, jobs=None, cache_key="test",
        drain_steer=lambda: ["中途插话"], on_usage=lambda *counts: usage.append(counts),
        on_response_boundary=lambda *counts: append_response_boundary(
            path, loaded.metadata, len(loaded.history), *counts,
        ),
    )
    actual = records(path)
    assert executed == ["one", "two"]
    assert [entry["type"] for entry in actual] == [
        "item", "item", "item", "item", "response_boundary", "item", "item", "response_boundary",
    ]
    assert [entry["item"]["call_id"] for entry in actual[:4]] == ["one", "two", "one", "two"]
    assert actual[5]["item"]["content"] == "中途插话"
    assert usage == [(250_000, 500_000), (250_000, 595_000)]
    assert load_session(path).metadata == loaded.metadata
    assert loaded.metadata.context_tokens == 605_000


@pytest.mark.parametrize("failure", ["missing", "wrong-id", "wrong-order", "cancel", "disconnect"])
def test_unverified_response_does_not_execute_tools_or_emit_boundary(monkeypatch, failure):
    one, two = call("one"), call("two")
    output = [item_done_event(one), item_done_event(two)]
    control = TurnControl()
    if failure == "missing":
        output = [item_done_event(one), terminal([one, two])]
    elif failure == "wrong-id":
        output.append(terminal([one, two.model_copy(update={"call_id": "different"})]))
    elif failure == "wrong-order":
        output.append(terminal([two, one]))
    elif failure == "cancel":
        control.cancel()
    monkeypatch.setattr(agent, "run_tool", lambda *_args, **_kw: pytest.fail("未核对的工具被执行"))
    history = []
    with pytest.raises(TurnInterrupted if failure == "cancel" else StreamIncompleteError):
        agent_loop(
            FakeClient([output]), "fake", history,
            lambda *_: None, lambda *_: None, lambda *_: None,
            jobs=None, cache_key="test", drain_steer=lambda: [], control=control,
            on_response_boundary=lambda *_: pytest.fail("写下了未闭合边界"),
        )
    assert history == []


def test_missing_snapshot_is_compatible_and_invalid_usage_does_not_anchor():
    answer = reply("可正常显示")
    observed = []
    client = FakeClient([
        [item_done_event(answer), completed_event()],
        [item_done_event(answer), terminal([answer], True, -1)],
        [terminal([])],
    ])
    history = []
    replies = [
        agent_loop(
            client, "fake", history, lambda *_: None, lambda *_: None, lambda *_: None,
            jobs=None, cache_key="test", drain_steer=lambda: [],
            on_response_boundary=lambda *counts: observed.append(counts),
        )
        for _ in range(3)
    ]
    assert replies == ["可正常显示", "可正常显示", ""]
    assert observed == [(None, None)]


@pytest.mark.parametrize("failure", ["save", "stop"])
def test_tool_batch_without_all_normal_results_has_no_boundary(tmp_path, monkeypatch, failure):
    path = tmp_path / "session.jsonl"
    calls = [call("one"), call("two")]
    client = FakeClient([[*(item_done_event(item) for item in calls), terminal(calls)]])
    control = TurnControl()

    def run_tool(item, *_args, **_kwargs):
        if item.call_id == "two" and failure == "stop":
            control.cancel()
            control.raise_if_cancelled()
        return "正常结果"

    def save(item):
        if (item.get("type") == "function_call_output" and item["call_id"] == "two"
                and failure == "save"):
            raise OSError("第二条工具结果写入失败")
        append_items(path, [item], durable=True)

    monkeypatch.setattr(agent, "run_tool", run_tool)
    with pytest.raises(TurnInterrupted if failure == "stop" else OSError):
        agent_loop(
            client, "fake", [], save, lambda *_: None, lambda *_: None,
            jobs=None, cache_key="test", drain_steer=lambda: [], control=control,
            on_response_boundary=lambda *_: pytest.fail("未正常完成工具批次"),
        )
    assert all(record["type"] == "item" for record in records(path))
    results = [record["item"]["output"] for record in records(path)
               if record["item"]["type"] == "function_call_output"]
    assert results[0] == "正常结果"
    assert len(results) == (2 if failure == "stop" else 1)


def test_inbox_sqlite_failure_after_append_keeps_disk_position(tmp_path, monkeypatch):
    path = tmp_path / "main.jsonl"
    with closing(V1TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
        inbox = AgentInbox(store)
        inbox.enqueue_user("tui:confirmation", "已经耐久保存的输入")
        [message] = inbox.pending()
        with closing(Runtime(None, "fake", path, [], agent_inbox=inbox)) as runtime:
            with monkeypatch.context() as patch:
                def fail_write():
                    raise sqlite3.OperationalError("注入文件落盘后的 SQLite 确认错误")

                patch.setattr(store, "_write", fail_write)
                with pytest.raises(sqlite3.OperationalError, match="SQLite"):
                    runtime._accept_v1([message], TurnView(), idle=True)
            assert inbox.pending() == [message]
            assert runtime.snapshot() == load_session(path).history
            runtime._accept_v1([message], TurnView(), idle=True)
            assert len(runtime.snapshot()) == len(records(path)) == 1
            assert inbox.pending() == []


def test_runtime_seals_writes_until_reload_after_failed_fsync(tmp_path, monkeypatch):
    path = tmp_path / "main.jsonl"
    fail_fd = None
    original_write, original_sync = session._write_entry, session.os.fsync

    def mark_assistant(file, entry):
        nonlocal fail_fd
        original_write(file, entry)
        if entry.get("item", {}).get("role") == "assistant":
            fail_fd = file.fileno()

    def fail_once(fd):
        nonlocal fail_fd
        if fd == fail_fd:
            fail_fd = None
            raise OSError("注入普通 item 的 fsync 错误")
        original_sync(fd)

    with closing(V1TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
        inbox = AgentInbox(store)
        inbox.enqueue_user("tui:fresh", "当前来信")
        first = reply("已写入但尚未确认")
        client = FakeClient([[item_done_event(first), terminal([first])]])
        notices = queue.Queue()
        with monkeypatch.context() as patch, closing(
            Runtime(client, "fake", path, [], agent_inbox=inbox)
        ) as runtime:
            patch.setattr(session, "_write_entry", mark_assistant)
            patch.setattr(session.os, "fsync", fail_once)
            runtime.start(TurnView(notice=notices.put))
            assert "请重启 PalBot" in notices.get(timeout=3)
            assert [item["role"] for item in runtime.snapshot()] == ["user"]
            assert runtime.session_metadata.boundaries == {}
            inbox.enqueue_user("tui:next", "重启后答复")
            runtime.wake_inbox()
            assert all(entry["type"] == "item" for entry in records(path))

        loaded = load_session(path)
        assert [item["role"] for item in loaded.history] == ["user", "assistant"]
        assert len(client.calls) == 1 and len(inbox.pending()) == 1
        second = reply("重启后的正常答复", "second")
        second_client = FakeClient([[item_done_event(second), terminal([second])]])
        replies = queue.Queue()
        with closing(Runtime(
            second_client, "fake", path, loaded.history,
            agent_inbox=inbox, session_metadata=loaded.metadata,
        )) as restarted:
            restarted.start(TurnView(reply=replies.put))
            assert replies.get(timeout=3) == "重启后的正常答复"
            latest = restarted.snapshot()
            assert latest[0]["interrupted"] is True
            assert [{key: value for key, value in item.items() if key != "interrupted"}
                    for item in latest] == load_session(path).history
            assert list(restarted.session_metadata.boundaries.values()) == [4]


def test_worker_has_current_run_instructions_and_shared_raw_positions(tmp_path, monkeypatch):
    path = tmp_path / "worker.jsonl"
    rpc_results = {"progress": None, "inbox": [], "visible_text": None,
                   "final": {"action": "finish"}}
    for index in range(1, 3):
        run_id = f"run-{index}"
        worker_context = ToolContext("task", "same-worker", run_id, tmp_path.resolve())
        answer = reply(f"{run_id} 完成", run_id)
        client = FakeClient([[item_done_event(answer), terminal([answer], 100, index)]])
        transport, peer = socket.socketpair()
        with transport, peer:
            worker = Worker(transport, peer, {"version": VERSION, "run_id": run_id, "nonce": "x"})
            monkeypatch.setattr(
                worker, "rpc", lambda kind, **_payload: rpc_results[kind],
            )
            worker.run_inbox("fake", path, worker_context, lambda model=client: model)
        [request] = client.calls
        instructions = request["instructions"].split("\n\n本班运行信息\n", 1)[1]
        assert json.loads(instructions) == {
            "task_id": "task", "sub_id": "same-worker", "run_id": run_id,
            "workspace_path": str(worker_context.workspace),
            "task_dir": str(worker_context.task_dir),
            "agents_path": str(worker_context.workspace / "AGENTS.md"),
            "progress_path": str(worker_context.task_dir / "PROGRESS.md"),
            "first_card_path": str(worker_context.task_dir / "docs/tasks/task-001.md"),
        }
        assert len(request["input"]) == index - 1
        restored = load_session(path)
        assert len(restored.history) == index
        assert list(restored.metadata.boundaries.values()) == list(range(1, index + 1))
        assert restored.metadata.context_tokens == 100 + index
