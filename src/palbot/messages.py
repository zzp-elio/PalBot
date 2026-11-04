from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class TextBlock:
    text: str


@dataclass(frozen=True)
class ReasoningBlock:
    text: str  # 模型的思考过程（部分模型会返回 reasoning_content；没有就不出现这个块）


@dataclass(frozen=True)
class ToolUseBlock:
    id: str  # LLM 给的调用 id，tool_result 要回填它
    name: str
    input: dict  # 已解析成字典的参数


@dataclass(frozen=True)
class ToolResultBlock:
    tool_use_id: str
    content: str  # 已经截断过的文本
    is_error: bool = False


Block = TextBlock | ReasoningBlock | ToolUseBlock | ToolResultBlock


@dataclass(frozen=True)
class Message:
    role: Literal["user", "assistant"]
    content: tuple[Block, ...]  # 用 tuple，保证不可变


def user_text(text: str) -> Message:
    """便捷构造：一条纯文本 user 消息。"""
    return Message(role="user", content=(TextBlock(text=text),))


def text_of(message: Message) -> str:
    """拼接消息里所有 TextBlock 的文本（用 '\\n' 连接），不含 ReasoningBlock。"""
    return "\n".join(b.text for b in message.content if isinstance(b, TextBlock))


def tool_uses_of(message: Message) -> list[ToolUseBlock]:
    """取出所有 ToolUseBlock，保持顺序。"""
    return [b for b in message.content if isinstance(b, ToolUseBlock)]
