import os
import sys
from collections.abc import Callable

import openai
from dotenv import load_dotenv

from palbot.agent.loop import LoopConfig, TurnResult, run_turn
from palbot.config import ConfigError, Settings
from palbot.llm.base import LLMClient
from palbot.llm.openai_client import OpenAICompatClient
from palbot.messages import Message
from palbot.tools.builtin import default_tools
from palbot.tools.registry import ToolRegistry

SYSTEM_PROMPT = "你是 PalBot，一个在本地运行的个人助手。回答简洁，必要时使用工具。"


def repl(
    turn: Callable[[list[Message], str], TurnResult],
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[[str], None] = print,
) -> list[Message]:
    """CLI 交互循环。"""
    history: list[Message] = []
    while True:
        try:
            line = input_fn("你> ")
        except (EOFError, KeyboardInterrupt):
            break

        stripped = line.strip()
        if not stripped:
            continue
        if stripped in ("/exit", "/quit"):
            break

        result = turn(history, stripped)
        history = result.messages
        print_fn(f"PalBot> {result.final_text}")

    return history


def build_turn(
    settings: Settings, llm: LLMClient
) -> Callable[[list[Message], str], TurnResult]:
    """组装 ToolRegistry 和 LoopConfig，返回单回合闭包。"""
    tools = default_tools(settings.workdir, settings.shell_timeout_s)
    registry = ToolRegistry(tools)
    config = LoopConfig(
        system=SYSTEM_PROMPT,
        max_tool_rounds=settings.max_tool_rounds,
        max_result_chars=settings.max_result_chars,
    )
    return lambda history, text: run_turn(llm, registry, config, history, text)


def main() -> None:
    """CLI 主入口。"""
    load_dotenv()
    try:
        settings = Settings.from_env(os.environ)
    except ConfigError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        sys.exit(1)

    sdk = openai.OpenAI(api_key=settings.api_key, base_url=settings.base_url)
    llm = OpenAICompatClient(sdk_client=sdk, model=settings.model)
    turn = build_turn(settings, llm)
    repl(turn)
