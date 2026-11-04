from types import SimpleNamespace

from openai.types.responses import (
    ResponseFunctionToolCall,
    ResponseOutputMessage,
    ResponseReasoningItem,
)

from palbot.agent import agent_loop


class FakeClient:
    """假的 OpenAI 客户端：按顺序返回预设的 output，不联网。"""

    def __init__(self, outputs: list[list], texts: list[str]):
        self.outputs = outputs
        self.texts = texts
        self.responses = self  # 让 client.responses.create(...) 调到下面的 create

    def create(self, **kwargs):
        return SimpleNamespace(output=self.outputs.pop(0), output_text=self.texts.pop(0))


def test_one_tool_round_then_text(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    reasoning = ResponseReasoningItem(
        id="rs_1", type="reasoning", summary=[], encrypted_content="加密的推理"
    )
    call = ResponseFunctionToolCall(
        type="function_call",
        call_id="call_1",
        name="write_file",
        arguments='{"path": "a.txt", "content": "hi"}',
    )
    answer = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        content=[{"type": "output_text", "text": "写好了", "annotations": []}],
    )
    client = FakeClient(outputs=[[reasoning, call], [answer]], texts=["", "写好了"])
    history = [{"role": "user", "content": "写个文件"}]

    reply = agent_loop(client, "fake-model", history)

    assert reply == "写好了"
    assert (tmp_path / "a.txt").read_text() == "hi"
    kinds = [item.get("type", item.get("role")) for item in history]
    assert kinds == ["user", "reasoning", "function_call", "function_call_output", "message"]
    assert history[1]["encrypted_content"] == "加密的推理"  # 推理内容被保留，下一轮会回传
    assert history[3]["call_id"] == "call_1"
