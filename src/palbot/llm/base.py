from dataclasses import dataclass
from typing import Protocol

from palbot.messages import Message


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict  # JSON Schema，{"type": "object", "properties": {...}, "required": [...]}


@dataclass(frozen=True)
class LLMResponse:
    message: Message  # role 固定为 "assistant"
    stop_reason: str  # 供应商返回的结束原因原样透传，如 "stop" | "tool_calls" | "length"
    input_tokens: int = 0
    output_tokens: int = 0


class LLMClient(Protocol):
    def complete(
        self,
        system: str,
        messages: list[Message],
        tools: list[ToolSpec],
    ) -> LLMResponse: ...
