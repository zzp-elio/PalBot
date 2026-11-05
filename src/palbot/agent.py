"""最小 agent loop（OpenAI Responses API）：调模型 → 有工具调用就执行 → 结果追加回去 → 再调模型。"""

import json

from palbot.tools import TOOL_HANDLERS, TOOLS, truncate

SYSTEM_PROMPT = "你是 PalBot，一个在本地运行的个人秘书。回答简洁，必要时使用工具。"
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
            store=False,
        )

        u = getattr(response, "usage", None)
        cached = getattr(getattr(u, "input_tokens_details", None), "cached_tokens", 0) or 0
        input_tokens = getattr(u, "input_tokens", 0) or 0
        print(f"  [缓存] 命中 {cached}/{input_tokens} tokens")

        # 不把 reasoning 项存回 history，避免中转站跨账号校验加密推理失败报 400。
        history.extend(
            item.model_dump(exclude_none=True)
            for item in response.output
            if item.type != "reasoning"
        )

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
