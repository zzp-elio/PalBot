import json
import logging
import queue
import threading
import time
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace

import pytest
from openai.types.responses import ResponseFunctionToolCall
from PIL import Image

from palbot.context import compaction
from palbot.context.session import (
    append_compaction,
    append_items,
    append_response_boundary,
    load_session,
)
from palbot.core.agent import agent_loop, run_tool
from palbot.media.store import MediaStore
from palbot.media.stt import Transcriber
from palbot.memory import memory_sync
from palbot.memory.client import MemoryServiceError
from palbot.memory.memory_sync import MemorySync
from palbot.runtime import Runtime, TurnView
from palbot.tasks.task_messages import AgentInbox
from palbot.tasks.task_store import V1TaskStore
from palbot.tooling.tool_context import ToolContext
from palbot.tooling.tools import REMEMBER
from tests.test_agent import FakeClient, completed_event, item_done_event
from tests.test_compaction_runtime import seed
from tests.test_v1_runtime import answer


def client_for(add, threshold=8192):
    return SimpleNamespace(
        settings=SimpleNamespace(
            base_url="http://127.0.0.1:8531", namespace="isolate", user_id="owner",
            organization_id="synthetic", meta_agent_id="meta", extract_soft_tokens=threshold,
        ),
        read_core=lambda: "", add=add,
    )


def state(sync):
    return json.loads(sync.path.read_text())


def wait_for(condition):
    deadline = time.monotonic() + 4
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_initial_eof_short_tail_and_processed_restart(tmp_path):
    log = tmp_path / "secretary.jsonl"
    append_items(log, [{"role": "user", "content": "启用前私有内容"}], durable=True)
    old_eof = log.stat().st_size
    writes = queue.Queue()
    sync = MemorySync(log, client_for(writes.put))
    sync.start()
    try:
        assert state(sync)["cursor"] == state(sync)["target"] == old_eof
        append_items(log, [{"role": "user", "content": "启用后才进入的偏好"}], durable=True)
        sync.consider()
        assert state(sync)["target"] == old_eof
        sync.consider(force=True)
        payload = writes.get(timeout=3)
        text = json.dumps(payload, ensure_ascii=False)
        assert "启用后才进入的偏好" in text and "启用前私有内容" not in text
        wait_for(lambda: state(sync)["cursor"] == log.stat().st_size)
    finally:
        sync.close()
    restarted = MemorySync(log, client_for(writes.put))
    restarted.start()
    try:
        assert state(restarted)["cursor"] == log.stat().st_size
        assert writes.empty()
    finally:
        restarted.close()


def test_sync_log_distinguishes_acknowledgement_from_cursor_failure(tmp_path, monkeypatch, caplog):
    log = tmp_path / "secretary.jsonl"
    writes = queue.Queue()
    sync = MemorySync(log, client_for(writes.put))
    sync.start()
    original_persist = sync._persist

    def fail_cursor(progress):
        if progress.cursor:
            raise OSError("私有故障细节")
        original_persist(progress)

    monkeypatch.setattr(sync, "_persist", fail_cursor)
    try:
        append_items(log, [{"role": "user", "content": "不进入运行日志的对话"}], durable=True)
        sync.consider(force=True)
        assert writes.get(timeout=3)
        wait_for(lambda: any(record.msg == "memory.sync_paused" for record in caplog.records))
        [failure] = [record.palbot_fields for record in caplog.records
                     if record.msg == "memory.sync_paused"]
        assert failure["phase"] == "persist_cursor"
        assert state(sync)["cursor"] == failure["start_byte"] == 0
        assert state(sync)["target"] == failure["end_byte"] == log.stat().st_size
        assert "私有故障细节" not in caplog.text and "不进入运行日志的对话" not in caplog.text
    finally:
        sync.close()


def test_cursor_keeps_new_target_while_old_add_is_inflight(tmp_path):
    log = tmp_path / "secretary.jsonl"
    entered, release = threading.Event(), threading.Event()
    calls = []

    def add(rows):
        calls.append(rows)
        if len(calls) == 1:
            entered.set()
            assert release.wait(4)

    sync = MemorySync(log, client_for(add))
    sync.start()
    try:
        append_items(log, [{"role": "user", "content": "first"}], durable=True)
        sync.consider(force=True)
        assert entered.wait(3)
        first = state(sync)["target"]
        loaded = load_session(log)
        append_response_boundary(log, loaded.metadata, len(loaded.history), 50, 0)
        append_compaction(log, loaded.metadata, next(iter(loaded.metadata.boundaries)), "压缩摘要")
        append_items(log, [{"role": "assistant", "content": "second"}], durable=True)
        expected = log.read_bytes()
        sync.consider(force=True)
        assert state(sync)["target"] > first and state(sync)["cursor"] == 0
        release.set()
        wait_for(lambda: state(sync)["cursor"] == len(expected))
        text = json.dumps(calls, ensure_ascii=False)
        assert len(calls) == 2 and "压缩摘要" not in text and "second" in text
        assert log.read_bytes() == expected
    finally:
        release.set()
        sync.close()


def test_retry_ambiguous_ack_and_stopping_fence(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_sync, "_RETRY_START_S", 0.02)
    log = tmp_path / "secretary.jsonl"
    entries = []
    entered, release = threading.Event(), threading.Event()

    def add(rows):
        entries.append(rows)
        if len(entries) == 1:
            raise MemoryServiceError("测试写入回执未知")
        entered.set()
        assert release.wait(4)

    sync = MemorySync(log, client_for(add))
    sync.start()
    append_items(log, [{"role": "user", "content": "retry me"}], durable=True)
    sync.consider(force=True)
    try:
        assert entered.wait(3)
        assert entries[0] == entries[1]
        assert state(sync)["cursor"] == 0
        sync.stop()
        release.set()
    finally:
        release.set()
        sync.close()
    assert state(sync)["cursor"] == 0
    resumed = MemorySync(log, client_for(entries.append))
    resumed.start()
    try:
        wait_for(lambda: state(resumed)["cursor"] == log.stat().st_size)
        assert entries[2] == entries[0]
    finally:
        resumed.close()


def test_material_preserves_origin_and_filters_memory_and_reasoning(tmp_path):
    store = MediaStore(tmp_path / "media")
    stream = BytesIO()
    Image.new("RGB", (8, 8), color="red").save(stream, "PNG")
    image = store.save_file(stream.getvalue(), filename="tiny.png")
    audio_id = "sha256:" + "f" * 64
    stamp = "2026-11-28T11:00:00+08:00"
    log = tmp_path / "secretary.jsonl"
    writes = queue.Queue()
    sync = MemorySync(log, client_for(writes.put),
                      read_transcript=lambda ident: "缓存语音" if ident == audio_id else None)
    sync.media = store
    sync.start()
    try:
        append_items(log, [
            {"role": "user", "content": [
                {"type": "input_image", "media_id": image["media_id"], "file_name": "tiny.png"},
                {"type": "input_audio", "media_id": audio_id, "file_name": "sample.ogg"},
                {"type": "input_text", "text": "这条含来源"},
            ]},
            {"type": "function_call", "name": "search_memory",
             "arguments": "不能回灌", "call_id": "a"},
            {"type": "function_call", "name": "read_file",
             "arguments": '{"path":"x"}', "call_id": "b"},
            {"type": "function_call_output", "call_id": "a", "output": "不能回灌的记忆"},
            {"type": "function_call_output", "call_id": "b", "output": "允许的公开工具结果"},
            {"type": "reasoning", "encrypted_content": "内部内容"},
            {"role": "user", "input_source": "task_notification", "content": "worker 汇报"},
        ], durable=True)
        # 模拟历史原始 ts，确认转换没有使用同步机器当前时钟。
        rows = [json.loads(line) for line in log.read_text().splitlines()]
        for row in rows:
            row["ts"] = stamp
        log.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
        sync.consider(force=True)
        messages = writes.get(timeout=3)
        text = json.dumps(messages, ensure_ascii=False)
        assert "不能回灌" not in text and "内部内容" not in text
        assert "缓存语音" in text and stamp in text and "data:image/png;base64" in text
        assert [row["role"] for row in messages] == ["user", "assistant", "tool", "tool"]
        assert messages[2]["tool_call_id"] == "b"
        assert "[后台通知]" in messages[3]["content"]
    finally:
        sync.close()


def test_filter_only_range_advances_but_corruption_pauses(tmp_path):
    log = tmp_path / "secretary.jsonl"
    writes = queue.Queue()
    sync = MemorySync(log, client_for(writes.put))
    sync.start()
    try:
        append_items(log, [{"type": "reasoning_stale"}], durable=True)
        sync.consider(force=True)
        safe_eof = log.stat().st_size
        wait_for(lambda: state(sync)["cursor"] == safe_eof)
        assert writes.empty()
        with log.open("ab") as stream:
            stream.write(b"broken json\n")
        expected = log.read_bytes()
        sync.consider(force=True)
        wait_for(lambda: sync._progress is None)
        assert state(sync)["cursor"] == safe_eof
        assert log.read_bytes() == expected and writes.empty()
    finally:
        sync.close()


def _remember_call(arguments, call_id="remember-call"):
    return ResponseFunctionToolCall(
        type="function_call", id="fc_remember", call_id=call_id, name=REMEMBER,
        arguments=json.dumps(arguments, ensure_ascii=False),
    )


def test_remember_returns_before_add_and_leaves_ordinary_cursor_alone(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    log = tmp_path / "secretary.jsonl"
    hidden_intent = "合成显式记忆正文"
    writes, replies, finished = queue.Queue(), queue.Queue(), queue.Queue()
    release = threading.Event()

    def add(messages):
        writes.put(messages)
        assert release.wait(4)

    memory = client_for(add)
    sync = MemorySync(log, memory)
    call = _remember_call({"content": hidden_intent})
    model = FakeClient([[item_done_event(call), completed_event()], answer("已经安排")])
    store = V1TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")
    view = TurnView(reply=replies.put, finished=lambda: finished.put(True))
    runtime = Runtime(model, "fake", log, [], agent_inbox=AgentInbox(store),
                      memory=memory, memory_sync=sync)
    try:
        runtime.start(view)
        previous = state(sync)
        runtime.submit("请记住合成用户原话", view)
        assert replies.get(timeout=3) == "已经安排"
        assert finished.get(timeout=3)
        explicit = writes.get(timeout=3)
        assert state(sync) == previous and not release.is_set()
        history = load_session(log).history
        user, saved_call, saved_output, _reply = history
        assert explicit == [{
            "role": "user",
            "content": (f"[日志记录时间 {user['recorded_at']}] "
                        f"[用户明确要求记忆，来源消息 {user['message_id']}]"
                        f"\n{hidden_intent}"),
        }]
        assert saved_call["call_id"] == saved_output["call_id"] == call.call_id
        assert saved_output["output"] == "已安排后台记忆，尚无提取回执。"
        assert REMEMBER in {tool["name"] for tool in model.calls[0]["tools"]}
        assert "当前用户明确说要记住信息" in model.calls[0]["instructions"]
        release.set()
        wait_for(lambda: any(record.msg == "memory.remember_acknowledged"
                             for record in caplog.records))
        assert state(sync) == previous
        sync.consider(force=True)
        regular = writes.get(timeout=3)
        assert [message["role"] for message in regular] == ["user", "assistant"]
        assert "请记住合成用户原话" in str(regular) and hidden_intent not in str(regular)
        wait_for(lambda: state(sync)["cursor"] == log.stat().st_size)
    finally:
        release.set()
        runtime.close()
        store.close()

    records = [record.palbot_fields for record in caplog.records
               if record.msg in ("memory.remember_queued", "memory.remember_acknowledged")]
    assert len(records) == 2 and records[0]["remember_id"] == records[1]["remember_id"]
    assert all(record["call_id"] == call.call_id for record in records)
    assert all(hidden_intent not in str(getattr(record, "palbot_fields", {}))
               for record in caplog.records)


def test_remember_has_priority_without_starving_ready_ordinary_work(tmp_path):
    path = tmp_path / "secretary.jsonl"
    writes = queue.Queue()
    release = threading.Event()

    def add(messages):
        writes.put((threading.get_ident(), str(messages)))
        assert release.wait(4)

    sync = MemorySync(path, client_for(add))
    sync.start()
    try:
        assert sync.accepting_remember()
        append_items(path, [{"role": "user", "content": "普通批次一"}], durable=True)
        sync.consider(force=True)
        thread_id, first = writes.get(timeout=3)
        assert "普通批次一" in first
        source = {"message_id": "inbox-v1:fixture"}
        for body in ("显式请求一", "显式请求二"):
            assert sync.queue_remember(body, source).executed
        append_items(path, [{"role": "user", "content": "普通批次二"}], durable=True)
        sync.consider(force=True)
        assert writes.empty()
        release.set()
        for expected in ("显式请求一", "普通批次二", "显式请求二"):
            actual_thread, actual = writes.get(timeout=3)
            assert actual_thread == thread_id and expected in actual
            if "显式" in expected:
                assert "日志记录时间" not in actual
        wait_for(lambda: state(sync)["cursor"] == path.stat().st_size)
    finally:
        release.set()
        sync.close()


def test_remember_can_run_during_ordinary_backoff_and_retry_is_bounded(
    tmp_path, monkeypatch, caplog,
):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(memory_sync, "_RETRY_START_S", 30)
    monkeypatch.setattr(memory_sync, "_REMEMBER_RETRY_S", 0)
    writes = queue.Queue()

    def add(messages):
        body = str(messages)
        writes.put(body)
        if "限流夹具" in body:
            raise MemoryServiceError("429", response_known=True, http_status=429)
        raise MemoryServiceError("无确认")

    path = tmp_path / "secretary.jsonl"
    sync = MemorySync(path, client_for(add))
    sync.start()
    try:
        append_items(path, [{"role": "user", "content": "普通回执未知"}], durable=True)
        sync.consider(force=True)
        assert "普通回执未知" in writes.get(timeout=3)
        before = state(sync)
        source = {"message_id": "inbox-v1:fixture"}
        assert sync.queue_remember("限流夹具", source).executed
        assert sync.queue_remember("显式回执未知", source).executed
        assert "限流夹具" in writes.get(timeout=3)
        assert "限流夹具" in writes.get(timeout=3)
        assert "显式回执未知" in writes.get(timeout=3)
        assert state(sync) == before
        wait_for(lambda: sum(record.msg == "memory.remember_failed"
                             for record in caplog.records) == 3)
        assert writes.empty()
    finally:
        sync.close()
    failures = [record.palbot_fields for record in caplog.records
                if record.msg == "memory.remember_failed"]
    assert [entry["retry"] for entry in failures] == [True, False, False]
    assert failures[-1]["outcome"] == "receipt_unknown"


@pytest.mark.parametrize("shutdown_reason", ["paused", "stopping"])
def test_remember_queue_full_pause_and_stopping_are_explicit(
    tmp_path, caplog, monkeypatch, shutdown_reason,
):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(memory_sync, "_REMEMBER_QUEUE_SIZE", 1)
    entered, release = threading.Event(), threading.Event()

    def add(_messages):
        entered.set()
        assert release.wait(4)

    sync = MemorySync(tmp_path / "secretary.jsonl", client_for(add))
    source = {"message_id": "inbox-v1:fixture"}
    assert not sync.accepting_remember()
    assert sync.queue_remember("未就绪夹具", source).error_code == "unavailable"
    sync.start()
    try:
        assert sync.queue_remember("当前夹具", source).executed
        assert entered.wait(3)
        assert sync.queue_remember("待放弃夹具", source).executed
        assert not sync.accepting_remember()
        assert sync.queue_remember("满位夹具", source).error_code == "queue_full"
        if shutdown_reason == "paused":
            sync._pause(ValueError("合成状态损坏"), phase="register")
            assert sync.queue_remember("暂停夹具", source).error_code == "unavailable"
        else:
            sync.stop()
            assert sync.queue_remember("退出夹具", source).error_code == "stopping"
    finally:
        release.set()
        sync.close()
    dropped = [record.palbot_fields for record in caplog.records
               if record.msg == "memory.remember_dropped"]
    assert len(dropped) == 1 and dropped[0]["reason"] == shutdown_reason
    assert all("夹具" not in str(getattr(record, "palbot_fields", {})) for record in caplog.records)


@pytest.mark.parametrize("params", [
    {}, {"content": " "}, {"content": 7}, {"content": "x" * 4001},
    {"content": "合成材料", "user_id": "别的身份"},
])
def test_remember_tool_rejects_invalid_arguments_without_scheduling(params):
    calls, outcomes = [], []
    run_tool(_remember_call(params), jobs=None, memory=object(), remember=calls.append,
             on_result=outcomes.append)
    assert not calls and outcomes[0].error_code == "invalid_args"


@pytest.mark.parametrize("role", ["disabled", "paused", "worker", "subagent"])
def test_remember_is_not_exposed_without_an_available_secretary_writer(tmp_path, role):
    memory = None if role == "disabled" else object()
    schedule = None if role == "paused" else pytest.fail
    worker = (
        ToolContext("task", "sub", "run", tmp_path.resolve(), role=role)
        if role in ("worker", "subagent") else None
    )
    model = FakeClient([answer("收到")])
    agent_loop(
        model, "fake", [{"role": "user", "content": "合成输入"}],
        lambda _: None, lambda *_: None, lambda _: None,
        jobs=None, cache_key="fixture", drain_steer=list, memory=memory, remember=schedule,
        worker=worker, inbox_inputs=True,
    )
    assert REMEMBER not in {tool["name"] for tool in model.calls[0]["tools"]}
    results = []
    run_tool(_remember_call({"content": "合成记忆"}), jobs=None, memory=memory,
             on_result=results.append)
    assert results[0].error_code == "memory_unavailable" and "未安排" in results[0].text


def test_idle_sync_cannot_clear_a_concurrent_stop_notification(tmp_path, monkeypatch):
    sync = MemorySync(tmp_path / "secretary.jsonl", client_for(pytest.fail))
    entering_clear, release = threading.Event(), threading.Event()
    clear = sync._wake.clear

    def clear_after_stop():
        entering_clear.set()
        assert release.wait(3)
        clear()

    monkeypatch.setattr(sync._wake, "clear", clear_after_stop)
    sync.start()
    try:
        assert entering_clear.wait(3)
        sync.stop()
        release.set()
        sync._thread.join(timeout=1)
        assert not sync._thread.is_alive()
    finally:
        release.set()
        sync.close()


def test_remember_pair_does_not_count_towards_the_ordinary_threshold(tmp_path):
    path = tmp_path / "secretary.jsonl"
    writes = queue.Queue()
    sync = MemorySync(path, client_for(writes.put, threshold=64))
    sync.start()
    try:
        before = state(sync)
        append_items(path, [
            {"role": "user", "content": "短原话"},
            {"type": "function_call", "name": REMEMBER, "call_id": "memo", "arguments": "x" * 4000},
            {"type": "function_call_output", "call_id": "memo", "output": "y" * 4000},
        ], durable=True)
        sync.consider()
        assert state(sync) == before and writes.empty()
        sync.consider(force=True)
        assert "短原话" in str(writes.get(timeout=3))
    finally:
        sync.close()


def test_runtime_records_normal_end_without_response_boundary(tmp_path):
    log = tmp_path / "secretary.jsonl"
    writes = queue.Queue()
    memory = client_for(writes.put, threshold=1)
    sync = MemorySync(log, memory)
    client = FakeClient([answer("这一回合正常结束")])
    store = V1TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")
    inbox = AgentInbox(store)
    finished = queue.Queue()
    view = TurnView(finished=lambda: finished.put(True))
    runtime = Runtime(
        client, "fake", log, [], agent_inbox=inbox, memory=memory, memory_sync=sync,
    )
    try:
        runtime.start(view)
        runtime.submit("普通用户正文", view)
        assert finished.get(timeout=3)
        messages = writes.get(timeout=3)
        assert len(messages) == 2
        assert "response_boundary" not in log.read_text()
        assert state(sync)["target"] == log.stat().st_size
    finally:
        runtime.close()
        store.close()


def test_normal_turn_counts_cached_audio_toward_threshold(tmp_path, monkeypatch):
    log = tmp_path / "secretary.jsonl"
    audio = tmp_path / "voice.ogg"
    raw = b"synthetic audio"
    audio.write_bytes(raw)
    cache = tmp_path / "transcripts"
    cache.mkdir()
    transcript = "缓存语音" * 1700  # 约 5100 Token，两条才超过默认阈值。
    cached = cache / f"{sha256(raw).hexdigest()}.txt"
    cached.write_text(transcript, encoding="utf-8")
    transcriber = Transcriber("local", (), 1, tmp_path / "models", cache)

    def no_asr():
        pytest.fail("已有转写应直接读取缓存")

    monkeypatch.setattr(transcriber, "unavailable_reason", no_asr)
    writes = queue.Queue()
    memory = client_for(writes.put)
    sync = MemorySync(log, memory, read_transcript=transcriber.read_cached_transcript)
    client = FakeClient([answer("第一条已收到"), answer("第二条已收到")])
    store = V1TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")
    finished = queue.Queue()
    view = TurnView(finished=lambda: finished.put(True))
    runtime = Runtime(
        client, "fake", log, [], agent_inbox=AgentInbox(store), memory=memory,
        memory_sync=sync, transcriber=transcriber,
    )
    try:
        runtime.start(view)
        runtime.submit("第一条语音", view, attachments=[audio])
        assert finished.get(timeout=3)
        assert state(sync)["target"] == 0
        assert writes.empty()
        runtime.submit("第二条语音", view, attachments=[audio])
        assert finished.get(timeout=3)
        assert state(sync)["target"] == log.stat().st_size
        messages = writes.get(timeout=3)
        assert [row["role"] for row in messages] == ["user", "assistant", "user", "assistant"]
        assert json.dumps(messages, ensure_ascii=False).count(transcript) == 2
        assert transcript not in log.read_text()
        assert cached.read_text(encoding="utf-8") == transcript
    finally:
        runtime.close()
        store.close()


def test_batch_counts_standalone_and_truncated_tool_audio_without_splitting_pairs(tmp_path):
    log = tmp_path / "secretary.jsonl"
    writes = queue.Queue()
    ident = "a" * 64
    voice = {"type": "audio", "media_id": ident, "file_name": "voice.ogg"}
    transcript = "记" * 37_000  # 约 27.75K Token。
    sync = MemorySync(log, client_for(writes.put), read_transcript={ident: transcript}.get)
    sync.start()
    try:
        append_items(log, [
            voice,
            {"type": "function_call", "call_id": "recall", "name": "search_memory",
             "arguments": "r" * 8192},
            {"type": "function_call_output", "call_id": "recall", "output": [voice]},
            {"type": "function_call", "call_id": "a", "name": "read_file"},
            {"type": "function_call_output", "call_id": "a", "output": [voice]},
            {"type": "function_call", "call_id": "b", "name": "read_file"},
            {"type": "function_call", "call_id": "c", "name": "read_file"},
            {"type": "function_call_output", "call_id": "b", "output": [voice, voice]},
            {"type": "function_call_output", "call_id": "c", "output": "闭合并行调用"},
            {"role": "user", "content": "下一批"},
        ], durable=True)
        expected_log = log.read_bytes()
        sync.consider(force=True)
        wait_for(lambda: state(sync)["cursor"] == len(expected_log))

        assert writes.qsize() == 2
        first, second = writes.get_nowait(), writes.get_nowait()
        assert first[0]["content"][1]["text"].endswith(transcript)
        calls = [call["id"] for row in first for call in row.get("tool_calls", [])]
        assert calls == ["a", "b", "c"]
        results = [row for row in first if row["role"] == "tool"]
        assert [row["tool_call_id"] for row in results] == ["a", "b", "c"]
        tool_audio = [
            part["text"] for row in results for part in row["content"]
            if part["text"].startswith("[语音转写")
        ]
        assert len(tool_audio) == 3
        assert all(text.endswith("…[已截断]") and 8190 <= len(text.encode()) <= 8192
                   for text in tool_audio)
        assert len(second) == 1 and second[0]["content"][1]["text"] == "下一批"
        assert log.read_bytes() == expected_log
    finally:
        sync.close()


def test_unusable_audio_cache_uses_placeholders_without_running_asr(tmp_path, monkeypatch):
    log = tmp_path / "secretary.jsonl"
    cache = tmp_path / "transcripts"
    cache.mkdir()
    (cache / f"{'b' * 64}.txt").write_bytes(b"\xff")
    (cache / f"{'c' * 64}.txt").write_text(" \n", encoding="utf-8")
    original_cache = {file.name: file.read_bytes() for file in cache.iterdir()}
    transcriber = Transcriber("local", (), 1, tmp_path / "models", cache)
    audio_files = {
        "missing.ogg": "a" * 64,
        "invalid-utf8.ogg": "b" * 64,
        "blank.ogg": "c" * 64,
        "bad-id.ogg": "sha256:../outside",
    }

    def read_cache(ident):
        assert ident != audio_files["bad-id.ogg"]
        return transcriber.read_cached_transcript(ident)

    def no_asr(*_args, **_kwargs):
        pytest.fail("记忆同步只应读取已有转写缓存")

    monkeypatch.setattr(transcriber, "transcribe", no_asr)
    writes = queue.Queue()
    sync = MemorySync(log, client_for(writes.put), read_transcript=read_cache)
    sync.start()
    try:
        append_items(log, [{"role": "user", "content": [
            {"type": "input_audio", "file_name": name, "media_id": ident}
            for name, ident in audio_files.items()
        ]}], durable=True)
        expected_log = log.read_bytes()
        sync.consider()
        assert state(sync)["target"] == 0 and writes.empty()
        sync.consider(force=True)
        wait_for(lambda: state(sync)["cursor"] == len(expected_log))
        [message] = writes.get_nowait()
        assert [part["text"] for part in message["content"][1:]] == [
            f"[音频 {name} 无转写]" for name in audio_files
        ]
        assert log.read_bytes() == expected_log
        assert {file.name: file.read_bytes() for file in cache.iterdir()} == original_cache
    finally:
        sync.close()


def test_compactor_registers_pre_summary_eof_and_never_awaits_service(tmp_path, monkeypatch):
    log = tmp_path / "secretary.jsonl"
    loaded = seed(log, 900_000)
    entered, release = threading.Event(), threading.Event()
    memory = client_for(lambda rows: entered.set() or release.wait(4))
    sync = MemorySync(log, memory)
    store = V1TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")
    runtime = Runtime(
        FakeClient(), "fake", log, loaded.history, agent_inbox=AgentInbox(store),
        session_metadata=loaded.metadata, memory=memory, memory_sync=sync,
    )
    try:
        sync.start()
        append_items(log, [{"role": "user", "content": "压缩触发前的原始尾段"}], durable=True)
        planned_eof = log.stat().st_size

        def summarize(*args, **kwargs):
            assert state(sync)["target"] == planned_eof
            assert entered.wait(3)
            assert not release.is_set()
            return "合成摘要"

        monkeypatch.setattr(compaction, "generate_summary", summarize)
        runtime.compactor.keep_tokens = 1
        runtime.compactor.maintain(FakeClient(), "fake", loaded.history, (), None, trigger="dream")
        assert runtime.session_metadata.checkpoint is not None
        assert log.stat().st_size > planned_eof
        assert state(sync)["cursor"] < planned_eof
        release.set()
        wait_for(lambda: state(sync)["cursor"] == planned_eof)
    finally:
        release.set()
        runtime.close()
        store.close()
