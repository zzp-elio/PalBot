"""最小 agent loop：调模型 → 有工具调用就执行 → 结果追加回去 → 再调模型，直到模型不再调工具。"""

import json

from palbot.tools import TOOL_HANDLERS, TOOLS, truncate

SYSTEM_PROMPT = "你是 PalBot，一个在本地运行的个人助手。回答简洁，必要时使用工具。"
MAX_ROUNDS = 20  # 防止模型无限调工具


def run_tool(tool_call) -> str:
    """执行一个工具调用；任何错误都变成文本交还给模型，让它自己调整。"""
    name = tool_call.function.name
    handler = TOOL_HANDLERS.get(name)
    if handler is None:
        return f"错误：未知工具 {name}"
    try:
        args = json.loads(tool_call.function.arguments or "{}")
        return truncate(handler(**args))
    except Exception as e:
        return f"错误：{type(e).__name__}: {e}"


def agent_loop(client, model: str, messages: list[dict]) -> str:
    """跑完一个回合，直接往 messages 里追加；返回模型最后的文字回复。"""
    for _ in range(MAX_ROUNDS):
        response = client.chat.completions.create(model=model, messages=messages, tools=TOOLS)
        message = response.choices[0].message

        # 原样存回 assistant 消息：包括 tool_calls，以及部分模型返回的 reasoning_content
        # （有的模型要求带工具时把 reasoning_content 回传）。exclude_none 去掉值为空的字段。
        messages.append(message.model_dump(exclude_none=True))

        if not message.tool_calls:
            return message.content or ""

        for tool_call in message.tool_calls:
            print(f"  [工具] {tool_call.function.name} {tool_call.function.arguments}")
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call.id,
                    "content": run_tool(tool_call),
                }
            )

    return "（已达到工具调用轮数上限，本回合停止）"