import json
import types

from palbot.llm.base import ToolSpec
from palbot.llm.openai_client import (
    OpenAICompatClient,
    from_api_message,
    to_api_messages,
    to_api_tools,
)
from palbot.messages import (
    Message,
    ReasoningBlock,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    user_text,
)


def test_to_api_messages_system_and_user() -> None:
    msgs = [user_text("你好")]
    converted = to_api_messages("系统提示词", msgs)
    assert converted[0] == {"role": "system", "content": "系统提示词"}
    assert converted[1] == {"role": "user", "content": "你好"}


def test_to_api_messages_assistant_tool_calls_and_reasoning() -> None:
    # 包含 reasoning, 无 text_block, 包含 tool_calls
    call_block = ToolUseBlock(id="call_123", name="test_tool", input={"k": "v"})
    reasoning_block = ReasoningBlock(text="思考过程")
    msg = Message(role="assistant", content=(reasoning_block, call_block))

    converted = to_api_messages("sys", [msg])
    assert len(converted) == 2
    ast = converted[1]
    assert ast["role"] == "assistant"
    assert ast["content"] is None
    assert ast["reasoning_content"] == "思考过程"
    assert len(ast["tool_calls"]) == 1
    assert ast["tool_calls"][0]["id"] == "call_123"
    assert ast["tool_calls"][0]["type"] == "function"
    assert ast["tool_calls"][0]["function"]["name"] == "test_tool"
    assert json.loads(ast["tool_calls"][0]["function"]["arguments"]) == {"k": "v"}


def test_to_api_messages_without_reasoning_has_no_key() -> None:
    msg = Message(role="assistant", content=(TextBlock(text="回复"),))
    converted = to_api_messages("sys", [msg])
    assert "reasoning_content" not in converted[1]
    assert "tool_calls" not in converted[1]
    assert converted[1]["content"] == "回复"


def test_to_api_messages_tool_results_and_error() -> None:
    r1 = ToolResultBlock(tool_use_id="call_1", content="ok")
    r2 = ToolResultBlock(tool_use_id="call_2", content="fail", is_error=True)
    msg = Message(role="user", content=(r1, r2))

    converted = to_api_messages("sys", [msg])
    assert len(converted) == 3
    assert converted[1] == {"role": "tool", "tool_call_id": "call_1", "content": "ok"}
    assert converted[2] == {"role": "tool", "tool_call_id": "call_2", "content": "[错误] fail"}


def test_to_api_tools() -> None:
    spec = ToolSpec(
        name="read_file",
        description="读取文件",
        input_schema={"type": "object", "properties": {"path": {"type": "string"}}},
    )
    tools = to_api_tools([spec])
    assert tools == [
        {
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "读取文件",
                "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
            },
        }
    ]


def test_from_api_message() -> None:
    # 模拟纯文本
    api_m1 = types.SimpleNamespace(content="纯文本", reasoning_content=None, tool_calls=None)
    m1 = from_api_message(api_m1)
    assert len(m1.content) == 1
    assert isinstance(m1.content[0], TextBlock)
    assert m1.content[0].text == "纯文本"

    # 模拟带 reasoning_content 与两个 tool_calls
    tc1 = types.SimpleNamespace(
        id="c1",
        function=types.SimpleNamespace(name="t1", arguments='{"a": 1}'),
    )
    tc2 = types.SimpleNamespace(
        id="c2",
        function=types.SimpleNamespace(name="t2", arguments="not a json"),
    )
    api_m2 = types.SimpleNamespace(
        content="文本",
        reasoning_content="深思熟虑",
        tool_calls=[tc1, tc2],
    )
    m2 = from_api_message(api_m2)
    assert len(m2.content) == 4
    assert isinstance(m2.content[0], ReasoningBlock)
    assert m2.content[0].text == "深思熟虑"
    assert isinstance(m2.content[1], TextBlock)
    assert m2.content[1].text == "文本"
    assert isinstance(m2.content[2], ToolUseBlock)
    assert m2.content[2].id == "c1"
    assert m2.content[2].input == {"a": 1}
    assert isinstance(m2.content[3], ToolUseBlock)
    assert m2.content[3].id == "c2"
    assert m2.content[3].input == {"_raw_arguments": "not a json"}


def test_openai_compat_client_complete() -> None:
    recorded_kwargs: dict = {}

    def fake_create(**kwargs):
        recorded_kwargs.update(kwargs)
        choice = types.SimpleNamespace(
            message=types.SimpleNamespace(
                content="ok", reasoning_content=None, tool_calls=None
            ),
            finish_reason="stop",
        )
        usage = types.SimpleNamespace(prompt_tokens=15, completion_tokens=8)
        return types.SimpleNamespace(choices=[choice], usage=usage)

    fake_sdk = types.SimpleNamespace(
        chat=types.SimpleNamespace(
            completions=types.SimpleNamespace(create=fake_create)
        )
    )

    client = OpenAICompatClient(fake_sdk, model="mock-model", max_tokens=1000)

    # 1. tools 为空时不传 tools 参数
    resp = client.complete(system="sys", messages=[user_text("hi")], tools=[])
    assert "tools" not in recorded_kwargs
    assert recorded_kwargs["model"] == "mock-model"
    assert recorded_kwargs["max_tokens"] == 1000
    assert resp.stop_reason == "stop"
    assert resp.input_tokens == 15
    assert resp.output_tokens == 8
    assert resp.message.role == "assistant"
    assert resp.message.content[0] == TextBlock(text="ok")

    # 2. tools 非空时传 tools 参数
    spec = ToolSpec(name="t", description="d", input_schema={})
    client.complete(system="sys", messages=[user_text("hi")], tools=[spec])
    assert "tools" in recorded_kwargs
    assert len(recorded_kwargs["tools"]) == 1
