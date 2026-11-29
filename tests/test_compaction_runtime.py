import json
import queue
from contextlib import closing
from types import SimpleNamespace

import httpx2
import openai
import pytest

from palbot.context.compaction import CompactionError, Compactor
from palbot.context.session import (
    SessionFormatError,
    append_compaction,
    append_items,
    append_response_boundary,
    load_session,
)
from palbot.core import agent
from palbot.core.agent import StreamFailedError, agent_loop
from palbot.media.stt import Transcriber
from palbot.memory.client import MemoryServiceError
from palbot.runtime import Runtime, TurnView
from palbot.tasks.task_messages import AgentInbox, record_cron_due
from palbot.tasks.task_store import V1TaskStore
from tests.test_agent import FakeClient, item_done_event
from tests.test_compaction import terminal
from tests.test_session_compaction import call, reply
from tests.test_session_compaction import terminal as completed


class Client(FakeClient):
    def __init__(self, normal=(), summary=()):
        super().__init__(list(normal))
        self.summary = FakeClient(list(summary))

    def with_options(self, **_options):
        return self.summary


def seed(path, tokens):
    for text in ("早期交谈内容 " * 100, "近期交流内容 " * 100):
        append_items(path, [{"role": "assistant", "content": text}], durable=True)
        loaded = load_session(path)
        append_response_boundary(path, loaded.metadata, len(loaded.history), tokens, 0)
    return load_session(path)


def session_compactor(path, metadata, clock=lambda: 1000):
    return Compactor(
        metadata, "secretary",
        lambda boundary, text, _control: append_compaction(path, metadata, boundary, text),
        clock=clock, keep_tokens=1,
    )


def test_core_refreshes_only_after_durable_checkpoint_and_preserves_old_on_error(tmp_path, inbox):
    path = tmp_path / "main.jsonl"
    loaded = seed(path, 20)
    calls = []

    def core():
        assert not runtime._snapshot_lock.locked()
        calls.append(runtime.session_metadata.checkpoint)
        if len(calls) == 3:
            raise MemoryServiceError("隔离读超时")
        return f"快照 {len(calls)}"

    with closing(Runtime(
        FakeClient(), "fixture", path, loaded.history, session_metadata=loaded.metadata,
        agent_inbox=inbox, memory=SimpleNamespace(read_core=core),
    )) as runtime:
        runtime._refresh_memory_core()
        first, second = loaded.metadata.boundaries
        runtime._save_compaction(first, "较早摘要", None)
        assert runtime._memory_core() == "快照 2"
        runtime._save_compaction(second, "最近摘要", None)
        assert runtime._memory_core() == "快照 2"
        with pytest.raises(SessionFormatError):
            runtime._save_compaction(second, "重复摘要", None)
        assert len(calls) == 3
        assert calls[1].boundary_id == first and calls[2].boundary_id == second


def run_model(client, history, compactor, **kwargs):
    return agent_loop(
        client, "fixture", history, lambda *_: None, lambda *_: None, lambda *_: None,
        jobs=None, cache_key="fixture", drain_steer=lambda: [], compactor=compactor, **kwargs,
    )


def bad_request(code):
    request = httpx2.Request("POST", "https://example.invalid/v1/responses")
    return openai.BadRequestError("fixture", response=httpx2.Response(400, request=request),
                                  body={"code": code})


@pytest.mark.parametrize(("tokens", "attempts"), [(None, 0), (599999, 0), (600000, 2), (899999, 2)])
def test_normal_failure_cools_down_without_changing_projection(tmp_path, tokens, attempts):
    path = tmp_path / "session"
    loaded = seed(path, tokens)
    final = reply("正常回复")
    created = [item_done_event(final), completed([final])]
    client = Client([created, created], [[terminal("")], [terminal("")]])
    compactor = session_compactor(path, loaded.metadata)
    assert run_model(client, loaded.history, compactor) == "正常回复"
    assert run_model(client, loaded.history, compactor) == "正常回复"
    assert len(client.summary.calls) == attempts and len(client.calls) == 2
    assert loaded.metadata.checkpoint is None
    assert compactor.retry_at == (1300 if attempts else 0)


def test_emergency_bypasses_cooldown_and_does_not_send_normal_on_failure(tmp_path):
    path = tmp_path / "session"
    loaded = seed(path, 900000)
    client = Client(summary=[[terminal("")], [terminal("")]])
    compactor = session_compactor(path, loaded.metadata)
    compactor.retry_at = 1500
    with pytest.raises(CompactionError, match="紧急压缩失败"):
        run_model(client, loaded.history, compactor)
    assert len(client.summary.calls) == 2 and client.calls == []


@pytest.mark.parametrize("stale_first", [True, False])
def test_overflow_and_stale_each_retry_current_step_once(tmp_path, monkeypatch, stale_first):
    path = tmp_path / "session"
    loaded = seed(path, None)
    final, work = reply("恢复后的回答"), call("real-tool")
    reasons = ["invalid_encrypted_content", "context_length_exceeded"]
    if not stale_first:
        reasons.reverse()
    client = Client(
        [[item_done_event(work), completed([work])], *map(bad_request, reasons),
         [item_done_event(final), completed([final])]],
        [[terminal("上下文已整理")]],
    )
    actions, claims = [], []

    def run_tool(item, *_args, **_kwargs):
        actions.append(item.call_id)
        return "工具已执行"

    monkeypatch.setattr(agent, "run_tool", run_tool)
    assert run_model(
        client, loaded.history, session_compactor(path, loaded.metadata),
        before_request=lambda: claims.append("注入"),
    ) == "恢复后的回答"
    assert len(client.calls) == 4 and len(client.summary.calls) == 1
    assert actions == ["real-tool"] and claims == ["注入", "注入"]
    assert client.calls[-1]["input"][0]["content"].endswith("上下文已整理")
    assert client.calls[-1]["input"][-1]["output"] == "工具已执行"
    assert sum(item.get("type") == "reasoning_stale" for item in loaded.history) == 1


@pytest.mark.parametrize(("events", "count"), [
    ("double", 1), ("visible", 0), ("empty_stream", 1),
])
def test_overflow_replay_stays_bounded_and_preserves_existing_output(tmp_path, events, count):
    path = tmp_path / "session"
    loaded = seed(path, None)
    failure = SimpleNamespace(type="error", code="context_length_exceeded", message="fixture")
    final = reply("续接成功")
    visible = reply("已经展示")
    slices = {
        "double": [[failure], [failure]],
        "visible": [[item_done_event(visible), failure]],
        "empty_stream": [[failure], [item_done_event(final), completed([final])]],
    }
    client = Client(slices[events], [[terminal("历史")]])
    compactor = session_compactor(path, loaded.metadata)
    if events == "empty_stream":
        assert run_model(client, loaded.history, compactor) == "续接成功"
    else:
        with pytest.raises(StreamFailedError, match="context_length_exceeded"):
            run_model(client, loaded.history, compactor)
    assert len(client.summary.calls) == count
    if events == "visible":
        assert loaded.history[-1]["content"][0]["text"] == "已经展示"


@pytest.fixture
def inbox(tmp_path):
    with closing(V1TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
        yield AgentInbox(store)


def secretary(path, loaded, client, inbox, clock):
    runtime = Runtime(
        client, "fixture", path, loaded.history, agent_inbox=inbox,
        session_metadata=loaded.metadata,
    )
    runtime.compactor.clock = clock
    runtime.compactor.keep_tokens = 1
    runtime._last_activity = 0
    return runtime


@pytest.mark.parametrize(("tokens", "elapsed", "expected"), [
    (399999, 1800, 0), (400000, 1799, 0), (400000, 1800, 1),
])
def test_dream_uses_actual_usage_and_continuous_idle(tmp_path, inbox, tokens, elapsed, expected):
    path = tmp_path / "session"
    loaded = seed(path, tokens)
    client = Client(summary=[[terminal("空闲整理")]])
    with closing(secretary(path, loaded, client, inbox, lambda: elapsed)) as runtime:
        runtime._idle_dream()
        assert len(client.summary.calls) == expected
        assert bool(runtime.session_metadata.checkpoint) == bool(expected)


@pytest.mark.parametrize("state", ["preparing", "pending", "processing"])
def test_dream_waits_for_unfinished_even_if_pull_filters_it(tmp_path, inbox, state):
    path = tmp_path / "session"
    loaded = seed(path, 400000)
    if state == "pending":
        with inbox.store._write() as db:
            record_cron_due(db, "rule", "2026-11-27T15:00:00+08:00", "到期指令")
    elif state == "processing":
        identity = inbox.enqueue_user("queued", "新来信")
        [message] = inbox.pending()
        inbox.write_history(path, message)
        inbox.claim([identity])
    else:
        identity = inbox.enqueue_user("queued", "新来信")
        with inbox.store._write() as db:
            db.execute("UPDATE agent_messages SET state=? WHERE message_id=?", (state, identity))
    client = Client(summary=[[terminal("空闲整理")]])
    with closing(secretary(path, loaded, client, inbox, lambda: 1800)) as runtime:
        runtime._inbox_wakes = 0
        runtime._inbox_cooldown_until = float("inf")
        assert not runtime._pending_v1()
        runtime._idle_dream()
        assert client.summary.calls == [] and runtime._last_activity == 1800


def test_dream_yields_after_first_failure_then_routes_cron_and_user(tmp_path, inbox, monkeypatch):
    path = tmp_path / "session"
    loaded = seed(path, 600_000)
    answer = reply("提醒和来信已处理")
    client = Client([[item_done_event(answer), completed([answer])]])
    clock, ready = [0], queue.Queue()
    updates, replies = queue.Queue(), queue.Queue()
    view = TurnView(reply=replies.put, started=lambda: updates.put("start"),
                    finished=lambda: updates.put("end"), notice=ready.put)
    with closing(secretary(path, loaded, client, inbox, lambda: clock[0])) as runtime:
        def fail_after_queuing(**kwargs):
            client.summary.calls.append(kwargs)
            with inbox.store._write() as db:
                record_cron_due(db, "rule", "2026-11-27T15:00:00+08:00", "到期指令")
            assert runtime.submit("等待中的问题", view)
            assert updates.empty() and len(inbox.pending()) == 2
            return iter([terminal("")])

        monkeypatch.setattr(client.summary, "create", fail_after_queuing)
        runtime.start(view)
        clock[0] = 1800
        runtime.wake_inbox()
        try:
            received = replies.get(timeout=4)
        except queue.Empty:
            pytest.fail(
                f"回复未完成，提示 {list(ready.queue)}，普通请求 {len(client.calls)}，"
                f"摘要请求 {len(client.summary.calls)}，"
                f"用量 {runtime.session_metadata.context_tokens}，"
                f"最近活动 {runtime._last_activity}，冷却 {runtime.compactor.retry_at}"
            )
        assert received == "提醒和来信已处理"
        assert [updates.get(timeout=4) for _ in range(2)] == ["start", "end"]
        assert len(client.summary.calls) == 1 and ready.empty()
        assert "到期指令" in client.calls[0]["input"][-2]["content"]
        assert "等待中的问题" in client.calls[0]["input"][-1]["content"]
        assert not inbox.has_unfinished()
        assert runtime.compactor.retry_at == 2100


@pytest.mark.parametrize("operation", ["cancel", "stop"])
def test_dream_cancel_or_stop_before_commit(tmp_path, inbox, monkeypatch, operation):
    path = tmp_path / "session"
    loaded = seed(path, 400000)
    client = Client()
    with closing(secretary(path, loaded, client, inbox, lambda: 1800)) as runtime:
        def cancel_during_summary(**_kwargs):
            if operation == "cancel":
                assert runtime.cancel()
            else:
                runtime.stop()
            yield terminal("不该提交")

        monkeypatch.setattr(client.summary, "create", cancel_during_summary)
        runtime._idle_dream()
        assert load_session(path).metadata.checkpoint is None


def test_known_old_input_is_protected_on_reclaim_without_raw_append(tmp_path, inbox):
    path = tmp_path / "session"
    inbox.enqueue_user("tui:known", "先前写入但尚未认领的指令")
    [message] = inbox.pending()
    item = inbox.write_history(path, message)
    loaded = seed(path, 600000)
    answer = reply("收到原文")
    client = Client([[item_done_event(answer), completed([answer])]])
    cleaned = queue.Queue()
    with closing(secretary(path, loaded, client, inbox, lambda: 0)) as runtime:
        runtime.start(TurnView(reply=cleaned.put))
        assert cleaned.get(timeout=4) == "收到原文"
        assert not client.summary.calls
        assert "先前写入但尚未认领的指令" in client.calls[0]["input"][0]["content"]
        matching = [
            record for record in runtime.history if record.get("message_id") == item["message_id"]
        ]
        assert len(matching) == 1


def test_compaction_reuses_cached_audio_without_running_asr(tmp_path, inbox, monkeypatch):
    cache = tmp_path / "transcripts"
    cache.mkdir()
    cached = "语音里确认了上线日期"
    (cache / ("a" * 64 + ".txt")).write_text(cached, encoding="utf-8")
    (cache / ("c" * 64 + ".txt")).write_bytes(b"\xff")
    (cache / ("d" * 64 + ".txt")).write_text(" ", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("目录外的内容", encoding="utf-8")
    cache_before = {file.name: file.read_bytes() for file in cache.iterdir()}
    transcriber = Transcriber("none", (), 1, tmp_path / "models", cache)

    def no_asr(*_args, **_kwargs):
        pytest.fail("压缩只应读取已有缓存")

    monkeypatch.setattr(transcriber, "transcribe", no_asr)
    audio = {"type": "input_audio", "media_id": "sha256:" + "a" * 64, "file_name": "确认.ogg"}
    blocks = [
        audio,
        *({"type": "input_audio", "media_id": "sha256:" + digit * 64}
          for digit in ("b", "c", "d")),
        {"type": "input_audio", "media_id": "sha256:../outside"},
    ]
    path = tmp_path / "session.jsonl"
    history = [
        {"role": "user", "content": blocks},
        {**audio, "type": "audio", "role": "user"},
        {"type": "function_call", "name": "read_file", "call_id": "voice-tool"},
        {"type": "function_call_output", "call_id": "voice-tool", "output": [audio]},
    ]
    append_items(path, history, durable=True)
    metadata = load_session(path).metadata
    append_response_boundary(path, metadata, len(history), 590_000, 0)
    append_items(path, [{"role": "assistant", "content": "留在上下文中的近况"}], durable=True)
    append_response_boundary(path, metadata, len(history) + 1, 600_000, 0)
    original = path.read_bytes()
    loaded = load_session(path)
    answer = reply("已继续")
    client = Client([[item_done_event(answer), completed([answer])]], [[terminal("历史摘要")]])
    replies = queue.Queue()
    inbox.enqueue_user("tui:next", "接着说")
    with closing(Runtime(
        client, "fixture", path, loaded.history, agent_inbox=inbox,
        session_metadata=loaded.metadata, transcriber=transcriber,
    )) as runtime:
        runtime.compactor.keep_tokens = 1
        runtime.start(TurnView(reply=replies.put))
        assert replies.get(timeout=4) == "已继续"

    [request] = client.summary.calls
    rows = json.loads(request["input"][0]["content"])["evicted_history"]
    assert rows[0]["content"][0] == {**audio, "transcript": cached}
    assert rows[0]["content"][1:] == blocks[1:]
    assert rows[1]["transcript"] == cached
    assert rows[3]["output"] == [{**audio, "transcript": cached}]
    assert path.read_bytes().startswith(original)
    assert {file.name: file.read_bytes() for file in cache.iterdir()} == cache_before
