"""测试 wire 模块：协议清洗、墓碑自解释与输入报文构建。"""

from copy import deepcopy
from datetime import datetime
from unittest.mock import Mock

import pytest

from palbot.context import session
from palbot.context.compaction import projected_input
from palbot.context.wire import build_input, format_recorded_time, make_stale_marker, to_wire
from palbot.core.agent import build_system_prompt
from palbot.media import store as media

RECORDED_AT = "2026-11-15T10:31:59.123456+08:00"
PREFIX = "[2026-11-15 10:31 UTC+08:00]"


def test_text_history_tool_result_and_compaction_ignore_unavailable_media(tmp_path, monkeypatch):
    occupied = tmp_path / "occupied"
    occupied.write_bytes(b"untouched")
    monkeypatch.setattr(media, "DEFAULT_MEDIA_DIR", occupied)
    previous = {"role": "assistant", "content": "已压缩的旧历史"}
    user = {"role": "user", "content": "保留的文字"}
    tool = {"type": "function_call_output", "call_id": "call_1",
            "output": [{"type": "text", "text": "工具文字"}]}
    expected_tool = {**tool, "output": [{"type": "input_text", "text": "工具文字"}]}
    assert to_wire(user) == user
    assert to_wire(tool) == expected_tool
    assert build_input([previous, user, tool]) == [previous, user, expected_tool]
    metadata = session.SessionMetadata(
        boundaries={"closed": 1}, checkpoint=session.CompactionCheckpoint("closed", "概要"),
    )
    assert projected_input([previous, user, tool], metadata) == [
        {"role": "user", "content": "[历史摘要，仅供回顾]\n概要"}, user, expected_tool,
    ]
    assert occupied.read_bytes() == b"untouched"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (RECORDED_AT, PREFIX),
        ("2026-11-15T10:00:00-04:00", "[2026-11-15 10:00 UTC-04:00]"),
        ("2026-11-15T09:00:00Z", "[2026-11-15 09:00 UTC+00:00]"),
        ("2026-11-15T10:31:59", ""),
        ("无效时间", ""),
        (None, ""),
    ],
)
def test_format_recorded_time(value, expected):
    assert format_recorded_time(value) == expected


def test_continuation_and_cross_day_history_use_original_recorded_time(tmp_path, monkeypatch):
    clock = Mock(fromisoformat=datetime.fromisoformat)
    monkeypatch.setattr(session, "datetime", clock)
    clock.now.return_value.astimezone.return_value = datetime.fromisoformat(RECORDED_AT)
    path = tmp_path / "main.jsonl"
    user = {"role": "user", "content": "昨天的原文"}
    history = [user]
    session.append_items(path, [user])

    first_request = build_input(history)
    assert first_request == [{"role": "user", "content": f"{PREFIX} 昨天的原文"}]
    assert user == {"role": "user", "content": "昨天的原文", "recorded_at": RECORDED_AT}

    clock.now.return_value.astimezone.return_value = datetime.fromisoformat(
        "2026-11-16T11:00:00+08:00",
    )
    result = {"type": "function_call_output", "call_id": "call_1", "output": "完成"}
    history.append(result)
    session.append_items(path, [result])
    assert build_input(history) == [*first_request, {
        "type": "function_call_output", "call_id": "call_1", "output": "完成",
    }]

    follow_up = {"role": "user", "content": "今天的追问"}
    history.append(follow_up)
    session.append_items(path, [follow_up])
    assert build_input(history)[-1] == {
        "role": "user", "content": "[2026-11-16 11:00 UTC+08:00] 今天的追问",
    }
    assert build_input(history)[0] == first_request[0]


def test_multimodal_time_prefix_precedes_hydrated_blocks():
    content = [
        {"type": "input_image", "image_url": "data:image/png;base64,AAAA",
         "envelope": True, "file_name": "photo.png"},
        {"type": "input_audio", "file_name": "voice.ogg", "envelope": True},
        {"type": "input_text", "text": "这是什么？"},
    ]
    item = {"role": "user", "content": content, "recorded_at": RECORDED_AT}
    original = deepcopy(item)
    blocks = tuple(content)
    baseline = to_wire({"role": "user", "content": content})

    wire = to_wire(item)

    assert item == original
    assert item["content"] is content
    assert all(block is old for block, old in zip(content, blocks, strict=True))
    assert wire == {"role": "user", "content": [
        {"type": "input_text", "text": PREFIX}, *baseline["content"],
    ]}
    assert wire["content"] is not content
    assert to_wire(dict(wire, recorded_at=RECORDED_AT)) == wire


@pytest.mark.parametrize("kind", ["input_audio", "audio"])
def test_legacy_audio_becomes_user_message_with_recorded_time(kind):
    item = {"type": kind, "file_name": "voice.ogg", "recorded_at": RECORDED_AT}
    assert to_wire(item) == {"role": "user", "content": [
        {"type": "input_text", "text": PREFIX},
        {"type": "input_text", "text": "[音频 voice.ogg 未能自动转写]"},
    ]}


def test_matching_text_prefix_is_not_added_twice():
    user = {"role": "user", "content": f"{PREFIX} 正文"}
    assert to_wire(dict(user, recorded_at=RECORDED_AT)) == user


@pytest.mark.parametrize(
    ("item", "wire"),
    [
        ({"role": "user", "content": "任务完成", "input_source": "task_notification"},
         {"role": "user", "content": "任务完成"}),
        ({"role": "assistant", "content": "回复"}, {"role": "assistant", "content": "回复"}),
        ({"type": "function_call", "name": "tool"}, {"type": "function_call", "name": "tool"}),
        ({"type": "reasoning", "encrypted_content": "opaque"},
         {"type": "reasoning", "encrypted_content": "opaque"}),
    ],
)
def test_internal_items_keep_original_content_and_strip_metadata(item, wire):
    assert to_wire(dict(item, recorded_at=RECORDED_AT)) == wire
    assert build_input([dict(make_stale_marker(), recorded_at=RECORDED_AT)]) == []


def test_system_prompt_has_fixed_recorded_time_explanation(tmp_path):
    explanation = (
        "用户消息前的时间戳仅用于理解先后、间隔和相对日期；与问题无关时不要主动提及，"
        "不要仅凭消息间隔推测用户状态。它表示该条消息的记录时间，并非持续更新的当前时钟；"
        "需要精确当前时间用现有终端工具查询。"
    )
    prompt = build_system_prompt(skills_dir=tmp_path)
    assert prompt.startswith("你是 PalBot，一个在本地运行的个人秘书。回答简洁，必要时使用工具。\n")
    assert prompt.splitlines().count(explanation) == 1
    assert datetime.now().date().isoformat() not in prompt


def test_interrupted_refusal_is_replayed_as_plain_assistant_text():
    item = {
        "role": "assistant",
        "interrupted": True,
        "content": [
            {"type": "output_text", "text": "前文"},
            {"type": "refusal", "refusal": "抱歉"},
            {"type": "output_text", "text": "后文"},
        ],
    }
    assert to_wire(item) == {"role": "assistant", "content": "前文抱歉后文"}
    assert item["interrupted"] is True
    assert item["content"][1]["type"] == "refusal"


def test_make_stale_marker():
    marker = make_stale_marker()
    assert marker["type"] == "reasoning_stale"
    assert marker["reason"] == "invalid_encrypted_content"

    custom_marker = make_stale_marker(reason="custom_reason")
    assert custom_marker["reason"] == "custom_reason"


def test_to_wire_strips_local_keys_and_ids():
    # 验证普通用户消息
    user_item = {"role": "user", "content": "hi", "interrupted": True}
    wire_user = to_wire(user_item)
    assert wire_user == {"role": "user", "content": "hi"}
    assert "interrupted" in user_item  # 原对象不被修改

    # 验证 reasoning 项剥离 id
    reasoning_item = {
        "id": "rs_123",
        "type": "reasoning",
        "encrypted_content": "enc_blob",
        "interrupted": False,
    }
    wire_reasoning = to_wire(reasoning_item)
    assert "id" not in wire_reasoning
    assert "interrupted" not in wire_reasoning
    assert wire_reasoning["type"] == "reasoning"
    assert wire_reasoning["encrypted_content"] == "enc_blob"
    assert reasoning_item["id"] == "rs_123"

    # 验证 message 项剥离 id
    msg_item = {
        "id": "msg_456",
        "type": "message",
        "role": "assistant",
        "content": [{"type": "output_text", "text": "hello"}],
        "status": "completed",
        "phase": "final_answer",
    }
    wire_msg = to_wire(msg_item)
    assert "id" not in wire_msg
    assert wire_msg["role"] == "assistant"
    assert wire_msg["status"] == "completed"
    assert wire_msg["phase"] == "final_answer"
    assert msg_item["id"] == "msg_456"


def test_build_input_filters_stale_reasoning_and_markers():
    history = [
        {"role": "user", "content": "问1"},
        {"id": "rs_old", "type": "reasoning", "encrypted_content": "old_enc"},
        {"role": "assistant", "content": "答1"},
        make_stale_marker(),  # 墓碑
        {"role": "user", "content": "问2"},
        {"id": "rs_new", "type": "reasoning", "encrypted_content": "new_enc"},
        {"role": "assistant", "content": "答2"},
    ]

    wire = build_input(history)

    # 墓碑本身不应出现在 wire 列表中
    assert not any(item.get("type") == "reasoning_stale" for item in wire)

    # 墓碑前的旧推理被过滤掉，墓碑后的新推理被保留
    reasoning_items = [item for item in wire if item.get("type") == "reasoning"]
    assert len(reasoning_items) == 1
    assert reasoning_items[0]["encrypted_content"] == "new_enc"
    assert "id" not in reasoning_items[0]
