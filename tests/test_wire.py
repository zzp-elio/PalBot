"""测试 wire 模块：协议清洗、墓碑自解释与输入报文构建。"""

from palbot.wire import build_input, make_stale_marker, to_wire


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
