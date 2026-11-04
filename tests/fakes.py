from palbot.llm.base import LLMResponse, ToolSpec
from palbot.messages import Message, TextBlock, ToolUseBlock


class FakeLLMClient:
    """按顺序返回预设回复的假 LLM，并记录每次调用的参数。"""

    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, list[Message], list[ToolSpec]]] = []

    def complete(
        self,
        system: str,
        messages: list[Message],
        tools: list[ToolSpec],
    ) -> LLMResponse:
        self.calls.append((system, list(messages), list(tools)))
        if not self._responses:
            raise AssertionError("FakeLLMClient: 预设回复已用完")
        return self._responses.pop(0)


def text_reply(text: str) -> LLMResponse:
    """便捷构造：纯文本回复，stop_reason='stop'。"""
    return LLMResponse(
        message=Message(role="assistant", content=(TextBlock(text=text),)),
        stop_reason="stop",
    )


def tool_reply(*calls: tuple[str, str, dict]) -> LLMResponse:
    """便捷构造：工具调用回复，stop_reason='tool_calls'。"""
    blocks = tuple(ToolUseBlock(id=c[0], name=c[1], input=c[2]) for c in calls)
    return LLMResponse(
        message=Message(role="assistant", content=blocks),
        stop_reason="tool_calls",
    )
