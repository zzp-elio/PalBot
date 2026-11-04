"""最小 agent loop（OpenAI Responses API）：调模型 → 有工具调用就执行 → 结果追加回去 → 再调模型。"""

import json

from palbot.tools import TOOL_HANDLERS, TOOLS, truncate

SYSTEM_PROMPT = "你是 PalBot，一个在本地运行的个人助手。回答简洁，必要时使用工具。"
MAX_ROUNDS = 20  # 防止模型无限调工具


def run_tool(item) -> str:
    """执行一个 function_call；任何错误都变成文本交还给模型，让它自己调整。"""
    handler = TOOL_HANDLERS.get(item.name)
    if handler is None:
        return f"错误：未知工具 {item.name}"
    try:
        args = json.loads(item.arguments or "{}")
        return truncate(handler(**args))
    except Exception as e:
        return f"错误：{type(e).__name__}: {e}"


def agent_loop(client, model: str, history: list[dict]) -> str:
    """跑完一个回合，直接往 history 里追加；返回模型最后的文字回复。"""
    for _ in range(MAX_ROUNDS):
        response = client.responses.create(
            model=model,
            instructions=SYSTEM_PROMPT,
            input=history,
            tools=TOOLS,
            # 不让服务器保存对话，每次都把完整 history 发过去（自己管上下文，方便以后做压缩）。
            # 因此要让服务器把加密的推理内容返回给我们，下一轮原样带回，模型才能接着上次的思路想。
            store=False,
            include=["reasoning.encrypted_content"],
        )

        # output 是一串 item：reasoning（推理）、message（文字回复）、function_call（工具调用）
        # 全部原样存回 history，下一轮一起发回去。
        history.extend(item.model_dump(exclude_none=True) for item in response.output)

        calls = [item for item in response.output if item.type == "function_call"]
        if not calls:
            return response.output_text

        for call in calls:
            print(f"  [工具] {call.name} {call.arguments}")
            history.append(
                {
                    "type": "function_call_output",
                    "call_id": call.call_id,
                    "output": run_tool(call),
                }
            )

    return "（已达到工具调用轮数上限，本回合停止）"
