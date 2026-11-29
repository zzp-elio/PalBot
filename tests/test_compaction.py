import json
from types import SimpleNamespace

import pytest

from palbot.context.compaction import (
    CompactionError,
    generate_summary,
    prepare_compaction,
    projected_input,
)
from palbot.context.session import (
    SessionMetadata,
    append_compaction,
    append_items,
    append_response_boundary,
    load_session,
)
from palbot.core.turn_control import TurnControl, TurnInterrupted


def assistant(text):
    return {"role": "assistant", "content": text}


def terminal(text="简短摘要", *, output=None, event="response.completed"):
    if output is None:
        output = [{"type": "message", "content": [{"type": "output_text", "text": text}]}]
    return SimpleNamespace(type=event, response=SimpleNamespace(output=output))


class SummaryClient:
    def __init__(self, *events):
        self.events = events
        self.responses = self
        self.options = []
        self.calls = []

    def with_options(self, **options):
        self.options.append(options)
        return self

    def create(self, **request):
        self.calls.append(request)
        return iter(self.events)


def test_tail_retains_about_21k_and_protects_old_input():
    history = [assistant("x" * 200), assistant("x" * 36_000),
               assistant("x" * 28_000), assistant("x" * 20_000)]
    metadata = SessionMetadata(boundaries={"b1": 1, "b2": 2, "b3": 3, "b4": 4})
    plan = prepare_compaction(history, metadata)
    assert plan.boundary_id == "b1"
    assert sum(len(item["content"]) for item in history[1:]) // 4 == 21_000
    history[0]["message_id"] = "inbox-v1:current"
    assert prepare_compaction(history, metadata, {"inbox-v1:current"}) is None
    assert prepare_compaction(history, SessionMetadata(boundaries={"b4": 4})) is None


def test_protection_moves_the_cut_and_preserves_open_tail():
    history = [assistant("a" * 100), assistant("b" * 100), assistant("c" * 100),
               {"role": "user", "content": "下一问", "message_id": "inbox-v1:next"}]
    history[1]["message_id"] = "inbox-v1:old"
    metadata = SessionMetadata(boundaries={"b1": 1, "b2": 2, "b3": 3})
    assert prepare_compaction(history, metadata, keep_tokens=10).boundary_id == "b2"
    plan = prepare_compaction(history, metadata, {"inbox-v1:old", "inbox-v1:next"}, keep_tokens=10)
    assert plan.boundary_id == "b1" and plan.recent[-1]["content"] == "下一问"


@pytest.mark.parametrize("problem", ["duplicate", "reverse", "missing", "cross"])
def test_inconsistent_tool_pairing_rejects_cut(problem):
    call = {"type": "function_call", "name": "example", "call_id": "call1"}
    result = {"type": "function_call_output", "call_id": "call1", "output": "结果"}
    history = [call, result, assistant("近期原文")]
    cut = 2
    if problem == "duplicate":
        history.insert(0, call)
        cut += 1
    elif problem == "reverse":
        history[:2] = [result, call]
    elif problem == "missing":
        history[1] = assistant("工具漏项")
    else:
        cut = 1
    metadata = SessionMetadata(boundaries={"older": cut, "latest": len(history)})
    assert prepare_compaction(history, metadata, keep_tokens=1) is None


@pytest.mark.parametrize("role", ["secretary", "worker"])
def test_material_keeps_source_and_drops_payload_and_secrets(role):
    history = [
        {"role": "user", "interrupted": True, "input_source": "telegram",
         "telegram_reply": {"message_id": 17, "text": "引用"},
         "content": [
             {"type": "input_image", "media_id": "img", "image_url": "data:image/png;base64,IMG"},
             {"type": "input_audio", "media_id": "voice", "data": "PRIVATE_AUDIO"},
             {"type": "input_text", "text": "fixture-secret " + "旧内容。" * 400},
         ]},
        {"type": "reasoning", "encrypted_content": "PRIVATE_REASONING",
         "summary": [{"type": "summary_text", "text": "公开推理"}]},
        assistant("近期正文"),
    ]
    metadata = SessionMetadata(boundaries={"older": 2, "latest": 3})
    plan = prepare_compaction(history, metadata, keep_tokens=1)
    client = SummaryClient(terminal("已整理 fixture-secret"))
    def redact(text):
        return text.replace("fixture-secret", "[已隐藏]")

    assert generate_summary(client, "same-model", plan, role, redact=redact) == "已整理 [已隐藏]"
    [request] = client.calls
    expected = "长期持续与用户交流" if role == "secretary" else "下一班继续工作"
    assert expected in request["instructions"]
    assert request["model"] == "same-model" and request["store"] is False
    assert request["max_output_tokens"] == 32_000 and "tools" not in request
    assert client.options == [{"max_retries": 0, "timeout": 180}]
    data = request["input"][0]["content"]
    assert all(text not in data for text in ("PRIVATE_", "base64", "fixture-secret"))
    first, second = json.loads(data)["evicted_history"]
    assert first["telegram_reply"] == {"message_id": 17, "text": "引用"}
    assert first["interrupted"] is True and first["input_source"] == "telegram"
    assert [part["media_id"] for part in first["content"][:2]] == ["img", "voice"]
    assert second["summary"][0]["text"] == "公开推理"


@pytest.mark.parametrize("event", [
    terminal(""),
    terminal("x" * 20_000),
    terminal(output=[{"type": "function_call"}]),
    terminal(output=[{"type": "message", "content": [{"type": "refusal"}]}]),
    terminal(event="response.incomplete"),
    terminal(output=[]),
])
def test_rejects_unusable_summary(event):
    history = [assistant("较早 " * 100), assistant("较近")]
    metadata = SessionMetadata(boundaries={"b1": 1, "b2": 2})
    plan = prepare_compaction(history, metadata, keep_tokens=1)
    with pytest.raises(CompactionError):
        generate_summary(SummaryClient(event), "fake", plan, "worker")


def test_cancel_before_summary_request():
    client = SummaryClient(terminal())
    history = [assistant("较早 " * 100), assistant("较近")]
    metadata = SessionMetadata(boundaries={"b1": 1, "b2": 2})
    plan = prepare_compaction(history, metadata, keep_tokens=1)
    control = TurnControl()
    control.cancel()
    with pytest.raises(TurnInterrupted):
        generate_summary(client, "fake", plan, "secretary", control=control)
    assert client.calls == []


def test_two_checkpoints_only_replay_latest_summary_and_untouched_suffix(tmp_path):
    path = tmp_path / "history"
    loaded = load_session(path)
    for n, item in enumerate([assistant("早期话题" * 100), assistant("后续进展" * 100),
                              assistant("第三阶段" * 100)], 1):
        loaded.history.append(item)
        append_items(path, [item], durable=True)
        append_response_boundary(path, loaded.metadata, n, 500, 1)
        if n > 1:
            plan = prepare_compaction(loaded.history, loaded.metadata, keep_tokens=1)
            append_compaction(path, loaded.metadata, plan.boundary_id, f"摘要{n}")
    assert plan.previous_summary == "摘要2"
    assert plan.evicted == [loaded.history[1]]
    current = {"role": "user", "content": "下一问", "message_id": "inbox-v1:stable"}
    append_items(path, [current], durable=True)
    loaded.history.append(current)
    reopened = load_session(path)
    rendered = projected_input(reopened.history, reopened.metadata)
    assert rendered == projected_input(loaded.history, loaded.metadata)
    assert rendered[0] == {"role": "user", "content": "[历史摘要，仅供回顾]\n摘要3"}
    assert rendered[1]["content"] == "第三阶段" * 100 and "下一问" in rendered[2]["content"]
    assert reopened.history == loaded.history and len(reopened.history) == 4
