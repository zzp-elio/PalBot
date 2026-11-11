"""最小 agent loop（OpenAI Responses API）：调模型 → 有工具调用就执行 → 结果追加回去 → 再调模型。"""

import json
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

import openai

from palbot.media import create_multimodal_message
from palbot.stream import TurnAssembler
from palbot.tools import TOOL_HANDLERS, TOOLS, truncate
from palbot.wire import build_input, make_stale_marker

SYSTEM_PROMPT = "你是 PalBot，一个在本地运行的个人秘书。回答简洁，必要时使用工具。"
MAX_ROUNDS = 20  # 防止模型无限调工具


class StreamIncompleteError(Exception):
    """流未收到 response.completed 就结束（包括收到 failed 或 incomplete）。"""


class StreamFailedError(StreamIncompleteError):
    """流收到明确的失败或截断事件。"""

    def __init__(self, kind: str, code: str | None, message: str) -> None:
        self.kind = kind
        self.code = code
        self.message = message
        if kind == "incomplete" and code == "max_output_tokens":
            title = "回复被截断（达到最大输出长度）"
        elif kind == "incomplete":
            title = "回复不完整"
        else:
            title = "上游模型响应流失败"
        details = " / ".join(part for part in (kind, code, message) if part)
        super().__init__(f"{title}：{details}")


def interrupted_output(started: bool, elapsed: float | None) -> str:
    """Ctrl+C 打断工具时，给没有结果的调用补的文字。"""
    if started:
        secs = f"{elapsed:.1f}" if elapsed is not None else "0.0"
        return f"用户中断了工具执行，已运行 {secs} 秒，可能只执行了一部分"
    return "用户中断，该工具未执行"


def run_tool(item) -> Any:
    """执行一个 function_call；任何错误都变成文本交还给模型，让它自己调整。"""
    handler = TOOL_HANDLERS.get(item.name)
    if handler is None:
        return f"错误：未知工具 {item.name}"
    try:
        args = json.loads(item.arguments or "{}")
        res = handler(**args)
        if isinstance(res, str):
            return truncate(res)
        return res
    except Exception as e:
        return f"错误：{type(e).__name__}: {e}"


def agent_loop(
    client,
    model: str,
    history: list[dict],
    on_item: Callable[[dict], None],
    on_text: Callable[[str, str | None], None],
    on_delta: Callable[[str], None],
    *,
    cache_key: str,
    drain_steer: Callable[[], list[str]],
    on_reasoning_delta: Callable[[str], None] | None = None,
    on_reasoning_done: Callable[[], None] | None = None,
    on_usage: Callable[[int, int], None] | None = None,
) -> str:
    """跑完一个回合，直接往 history 里追加；返回模型最后的文字回复。

    为什么注入 on_item 而不是直接写文件：
    同一个循环以后要复用给子 agent、后台任务，存到不同路径；测试时传列表收集器，不碰真实磁盘。
    on_item 不设默认值，防止调用方漏传导致静默不落盘。

    为什么把显示和写盘分成两个回调（on_text 与 on_item）：
    写盘和显示是两件事，各管各的，职责单一。
    以后子 agent 可以传一个什么都不做的 on_text（不显示，存盘照常）。
    on_text 与 on_delta 同样不设默认值，防止调用方漏传导致漏显示。

    为什么固定 cache_key：
    中转站将请求路由到不同机器时可能导致缓存击穿，固定 cache_key 能让共用前缀的请求
    更容易落到同一份缓存；用会话路径派生保证重启后能接上，子 agent 使用不同路径
    也不会互相冲突；不设默认值防止漏传。

    为什么注入 drain_steer 且不设默认值：
    agent.py 不必知道插话输入来自终端还是外部通道；不设默认值防止调用方漏传导致插话被忽略。
    """
    last_text = ""
    for _ in range(MAX_ROUNDS):
        create_kwargs = {
            "model": model,
            "instructions": SYSTEM_PROMPT,
            "input": build_input(history),
            "tools": TOOLS,
            "store": False,
            "stream": True,
            "prompt_cache_key": cache_key,
            "include": ["reasoning.encrypted_content"],
            "reasoning": {"summary": "auto"},
        }
        try:
            stream = client.responses.create(**create_kwargs)
        except openai.BadRequestError as e:
            if getattr(e, "code", None) == "invalid_encrypted_content":
                # 为什么用标记项而不是改旧行：会话文件只追加不修改，
                # 追加标记能持久化"旧推理作废"状态，重启后依然生效。
                # 为什么只重试一次：作废旧推理后重试一次，若仍失败说明不是旧推理的问题，应报错抛出。
                stale_marker = make_stale_marker()
                history.append(stale_marker)
                on_item(stale_marker)
                create_kwargs["input"] = build_input(history)
                stream = client.responses.create(**create_kwargs)
            else:
                raise

        assembler = TurnAssembler(
            on_delta=on_delta,
            on_text=on_text,
            on_reasoning_delta=on_reasoning_delta,
            on_reasoning_done=on_reasoning_done,
            on_reasoning_summary=(
                None
                if on_reasoning_delta is not None
                else lambda s: print(f"  [思考] {s}")
            ),
        )
        try:
            for event in stream:
                assembler.feed(event)
                if assembler.completed or assembler.failure is not None:
                    break
        except (KeyboardInterrupt, openai.APIError):
            for msg in assembler.settle_interrupt():
                history.append(msg)
                on_item(msg)
            raise
        finally:
            # 提前遇到终止事件时不再读取后续数据，需及时释放 SDK 的网络连接。
            close_stream = getattr(stream, "close", None)
            if callable(close_stream):
                # 清理失败不应覆盖流本身的成功结果、中断或错误。
                with suppress(Exception):
                    close_stream()

        if not assembler.completed:
            for msg in assembler.settle_interrupt():
                history.append(msg)
                on_item(msg)
            if assembler.failure is not None:
                failure = assembler.failure
                raise StreamFailedError(failure.kind, failure.code, failure.message)
            raise StreamIncompleteError("流未收到 response.completed 就结束")

        if on_usage is not None:
            on_usage(assembler.usage_cached_tokens, assembler.usage_input_tokens)
        else:
            hit = f"{assembler.usage_cached_tokens}/{assembler.usage_input_tokens}"
            print(f"  [缓存] 命中 {hit} tokens")

        # 回合级原子落盘：流成功完成，整轮 items 一次性写入
        for item in assembler.done_items:
            history.append(item)
            on_item(item)

        if assembler.last_text:
            last_text = assembler.last_text

        calls = assembler.calls

        # 为什么不边收边执行：边收边执行若流异常中断会导致不可撤销的文件改动或命令副作用；
        # 先完整收完整条回复确保成功，再按序执行工具，逻辑简单鲁棒。
        # 为什么最终回答之后不取插话：
        # 没有工具调用说明本回合已结束，插话留在队列中作为下一回合用户输入。
        if not calls:
            return last_text

        # 顺序执行工具，并处理执行中 Ctrl+C
        current_idx = 0
        call_start_time = None
        try:
            for i, call in enumerate(calls):
                current_idx = i
                print(f"  [工具] {call.name} {call.arguments}")
                call_start_time = time.time()
                tool_output = run_tool(call)
                call_start_time = None
                output_item = {
                    "type": "function_call_output",
                    "call_id": call.call_id,
                    "output": tool_output,
                }
                history.append(output_item)
                on_item(output_item)
        except KeyboardInterrupt:
            # 正在跑的那个：started=True
            elapsed = (time.time() - call_start_time) if call_start_time is not None else 0.0
            running_output = {
                "type": "function_call_output",
                "call_id": calls[current_idx].call_id,
                "output": interrupted_output(started=True, elapsed=elapsed),
            }
            history.append(running_output)
            on_item(running_output)

            # 排在后面、还没开始的：started=False
            for remaining_call in calls[current_idx + 1 :]:
                unstarted_output = {
                    "type": "function_call_output",
                    "call_id": remaining_call.call_id,
                    "output": interrupted_output(started=False, elapsed=None),
                }
                history.append(unstarted_output)
                on_item(unstarted_output)
            raise

        # 为什么在这一轮工具结果都追加完之后插，并将多条排队插话原子合并：
        # 1. 工具调用与结果之间不能插别的消息，避免破坏调用配对；等这批工具结果全部落盘后插入；
        # 2. 借鉴 Pi 与 Nanobot：若排队中有多条插话（如用户连续敲回车发了多条短消息），
        #    用换行 '\n' 原子合并为单条规范 user 消息，保证对话轮次严格交替，
        #    并让模型在统一的注意力上下文中理解完整诉求，避免连续多个 role: user 导致碎片化。
        steer_texts = [text for text in drain_steer() if text]
        if steer_texts:
            user_msg = {"role": "user", "content": "\n".join(steer_texts)}
            history.append(user_msg)
            on_item(user_msg)

    limit_notice = "（已达到工具调用轮数上限，本回合停止）"
    on_text(limit_notice, None)
    return limit_notice


def step(
    client,
    model: str,
    text: str,
    history: list[dict[str, Any]],
    on_item: Callable[[dict[str, Any]], None],
    on_text: Callable[[str, str | None], None],
    on_delta: Callable[[str], None],
    *,
    cache_key: str,
    attachments: list[Path | str] | None = None,
    drain_steer: Callable[[], list[str]] | None = None,
    on_reasoning_delta: Callable[[str], None] | None = None,
    on_reasoning_done: Callable[[], None] | None = None,
    on_usage: Callable[[int, int], None] | None = None,
) -> str:
    """执行单个交互回合：组装多模态用户消息，追加至 history 并驱动 agent_loop。"""
    user_item = create_multimodal_message(text, attachments=attachments)
    history.append(user_item)
    on_item(user_item)
    return agent_loop(
        client,
        model,
        history,
        on_item,
        on_text,
        on_delta,
        cache_key=cache_key,
        drain_steer=drain_steer or (lambda: []),
        on_reasoning_delta=on_reasoning_delta,
        on_reasoning_done=on_reasoning_done,
        on_usage=on_usage,
    )
