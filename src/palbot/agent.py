"""最小 agent loop（OpenAI Responses API）：调模型 → 有工具调用就执行 → 结果追加回去 → 再调模型。"""

import json
from collections.abc import Callable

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


def agent_loop(
    client, model: str, history: list[dict], on_item: Callable[[dict], None]
) -> str:
    """跑完一个回合，直接往 history 里追加；返回模型最后的文字回复。

    为什么注入 on_item 而不是直接写文件：
    同一个循环以后要复用给子 agent、后台任务，存到不同路径；测试时传列表收集器，不碰真实磁盘。
    on_item 不设默认值，防止调用方漏传导致静默不落盘。
    """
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

        # 每产生一项就立即落盘（通过 on_item）：工具调用的副作用（如 run_shell）可能杀死进程，
        # 成熟 agent（Codex、Hermes、Pi）均在工具执行前先将调用持久化，避免丢失已产生的项。
        # 另外不把 reasoning 项存回 history，避免中转站跨账号校验加密推理失败报 400。
        for item in response.output:
            if item.type != "reasoning":
                item_dict = item.model_dump(exclude_none=True)
                history.append(item_dict)
                on_item(item_dict)

        calls = [item for item in response.output if item.type == "function_call"]
        if not calls:
            return response.output_text

        for call in calls:
            print(f"  [工具] {call.name} {call.arguments}")
            output_item = {
                "type": "function_call_output",
                "call_id": call.call_id,
                "output": run_tool(call),
            }
            history.append(output_item)
            on_item(output_item)

    return "（已达到工具调用轮数上限，本回合停止）"
