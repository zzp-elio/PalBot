from types import SimpleNamespace

from openai.types.chat import ChatCompletionMessage

from palbot.agent import agent_loop


class FakeClient:
    """假的 OpenAI 客户端：按顺序返回预设的 assistant 消息，不联网。"""

    def __init__(self, replies: list[dict]):
        self.replies = [ChatCompletionMessage.model_validate(r) for r in replies]
        self.chat = SimpleNamespace(completions=self)

    def create(self, **kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=self.replies.pop(0))])


def test_one_tool_round_then_text(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    client = FakeClient(
        [
            {
                "role": "assistant",
                "content": None,
                "reasoning_content": "先写文件",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "write_file",
                            "arguments": '{"path": "a.txt", "content": "hi"}',
                        },
                    }
                ],
            },
            {"role": "assistant", "content": "写好了"},
        ]
    )
    messages = [{"role": "user", "content": "写个文件"}]

    reply = agent_loop(client, "fake-model", messages)

    assert reply == "写好了"
    assert (tmp_path / "a.txt").read_text() == "hi"
    assert [m["role"] for m in messages] == ["user", "assistant", "tool", "assistant"]
    assert messages[1]["reasoning_content"] == "先写文件"  # 思考内容被保留，下一轮会回传
    assert messages[2]["tool_call_id"] == "call_1"