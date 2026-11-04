from dataclasses import dataclass
from typing import Literal

from palbot.llm.base import LLMClient
from palbot.messages import Message, ToolResultBlock, text_of, tool_uses_of, user_text
from palbot.tools.registry import ToolRegistry
from palbot.tools.truncate import truncate_output


@dataclass(frozen=True)
class LoopConfig:
    system: str
    max_tool_rounds: int = 20
    max_result_chars: int = 4000


@dataclass(frozen=True)
class TurnResult:
    messages: list[Message]  # 本回合结束后的完整消息列表（新列表，不修改传入的列表）
    final_text: str  # 最后一条 assistant 消息的文本
    tool_rounds: int  # 本回合执行了几轮工具
    stop: Literal["end", "max_rounds"]


def run_turn(
    llm: LLMClient,
    registry: ToolRegistry,
    config: LoopConfig,
    history: list[Message],
    user_input: str,
) -> TurnResult:
    """运行单回合 agent loop。无状态：输入通过参数传入，结果通过返回值传出。"""
    messages = [*history, user_text(user_input)]
    tool_rounds = 0

    while True:
        resp = llm.complete(config.system, messages, registry.specs())
        messages.append(resp.message)

        calls = tool_uses_of(resp.message)
        if not calls:
            return TurnResult(
                messages=messages,
                final_text=text_of(resp.message),
                tool_rounds=tool_rounds,
                stop="end",
            )

        if tool_rounds >= config.max_tool_rounds:
            unexecuted_results = tuple(
                ToolResultBlock(
                    tool_use_id=c.id,
                    content="（未执行：已达到轮数上限）",
                    is_error=True,
                )
                for c in calls
            )
            messages.append(Message(role="user", content=unexecuted_results))
            return TurnResult(
                messages=messages,
                final_text="（已达到工具调用轮数上限，本回合停止）",
                tool_rounds=tool_rounds,
                stop="max_rounds",
            )

        results: list[ToolResultBlock] = []
        for call in calls:
            raw, is_error = registry.execute(call)
            content = truncate_output(raw, config.max_result_chars)
            results.append(
                ToolResultBlock(
                    tool_use_id=call.id,
                    content=content,
                    is_error=is_error,
                )
            )

        messages.append(Message(role="user", content=tuple(results)))
        tool_rounds += 1
