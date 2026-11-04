import json
from typing import Any

import openai

from palbot.llm.base import LLMResponse, ToolSpec
from palbot.messages import (
    Message,
    ReasoningBlock,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
)


def to_api_messages(system: str, messages: list[Message]) -> list[dict[str, Any]]:
    """将内部 Message 列表转换为 OpenAI chat completions 消息格式。"""
    result: list[dict[str, Any]] = [{"role": "system", "content": system}]

    for msg in messages:
        if msg.role == "user":
            text_blocks = [b.text for b in msg.content if isinstance(b, TextBlock)]
            if text_blocks:
                result.append({"role": "user", "content": "\n".join(text_blocks)})

            for b in msg.content:
                if isinstance(b, ToolResultBlock):
                    content = f"[错误] {b.content}" if b.is_error else b.content
                    result.append(
                        {
                            "role": "tool",
                            "tool_call_id": b.tool_use_id,
                            "content": content,
                        }
                    )
        elif msg.role == "assistant":
            text_blocks = [b.text for b in msg.content if isinstance(b, TextBlock)]
            content = "\n".join(text_blocks) if text_blocks else None

            entry: dict[str, Any] = {
                "role": "assistant",
                "content": content,
            }

            reasoning_blocks = [b.text for b in msg.content if isinstance(b, ReasoningBlock)]
            if reasoning_blocks:
                entry["reasoning_content"] = "\n".join(reasoning_blocks)

            tool_use_blocks = [b for b in msg.content if isinstance(b, ToolUseBlock)]
            if tool_use_blocks:
                entry["tool_calls"] = [
                    {
                        "id": b.id,
                        "type": "function",
                        "function": {
                            "name": b.name,
                            "arguments": json.dumps(b.input, ensure_ascii=False),
                        },
                    }
                    for b in tool_use_blocks
                ]

            result.append(entry)

    return result


def to_api_tools(tools: list[ToolSpec]) -> list[dict[str, Any]]:
    """将内部 ToolSpec 转换为 OpenAI tools 格式。"""
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.input_schema,
            },
        }
        for tool in tools
    ]


def from_api_message(api_message: Any) -> Message:
    """将 API 返回的消息对象解析为内部 Message。"""
    blocks: list[TextBlock | ReasoningBlock | ToolUseBlock | ToolResultBlock] = []

    reasoning_content = getattr(api_message, "reasoning_content", None)
    if reasoning_content:
        blocks.append(ReasoningBlock(text=reasoning_content))

    content = getattr(api_message, "content", None)
    if content:
        blocks.append(TextBlock(text=content))

    tool_calls = getattr(api_message, "tool_calls", None) or []
    for tc in tool_calls:
        raw_args = getattr(tc.function, "arguments", "") or "{}"
        try:
            parsed_input = json.loads(raw_args)
            if not isinstance(parsed_input, dict):
                parsed_input = {"_raw_arguments": raw_args}
        except Exception:
            parsed_input = {"_raw_arguments": raw_args}

        blocks.append(
            ToolUseBlock(
                id=tc.id,
                name=tc.function.name,
                input=parsed_input,
            )
        )

    return Message(role="assistant", content=tuple(blocks))


class OpenAICompatClient:
    """通过 openai SDK 的 chat completions 接口调用任何 OpenAI 兼容服务。"""

    def __init__(self, sdk_client: openai.OpenAI, model: str, max_tokens: int = 4096) -> None:
        self._sdk = sdk_client
        self._model = model
        self._max_tokens = max_tokens

    def complete(
        self,
        system: str,
        messages: list[Message],
        tools: list[ToolSpec],
    ) -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": self._model,
            "max_tokens": self._max_tokens,
            "messages": to_api_messages(system, messages),
        }
        if tools:
            kwargs["tools"] = to_api_tools(tools)

        try:
            response = self._sdk.chat.completions.create(**kwargs)
        except Exception as exc:
            if "reasoning_effort to 'none'" in str(exc).lower():
                kwargs["reasoning_effort"] = "none"
                response = self._sdk.chat.completions.create(**kwargs)
            else:
                raise
        choice = response.choices[0]
        message = from_api_message(choice.message)
        stop_reason = choice.finish_reason or ""

        usage = getattr(response, "usage", None)
        input_tokens = getattr(usage, "prompt_tokens", 0) if usage else 0
        output_tokens = getattr(usage, "completion_tokens", 0) if usage else 0

        return LLMResponse(
            message=message,
            stop_reason=stop_reason,
            input_tokens=input_tokens or 0,
            output_tokens=output_tokens or 0,
        )
