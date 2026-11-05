"""命令行聊天窗口：读一行 → 跑一个回合 → 打印回复。"""

import os
from pathlib import Path

import openai
from dotenv import load_dotenv
from openai import OpenAI

from palbot.agent import agent_loop
from palbot.config import load_config
from palbot.session import append_items, load_history, repair_unpaired_calls


def main() -> None:
    load_dotenv()  # 把 .env 里的变量读进环境变量
    config = load_config()
    client = OpenAI(api_key=config.api_key, base_url=config.base_url)

    session_path = Path(os.environ.get("PALBOT_SESSION_PATH", "~/.palbot/main.jsonl")).expanduser()
    history = load_history(session_path)
    print(f"已读取 {len(history)} 条历史（{session_path}）")
    print("PalBot 已启动，输入 /exit 退出。")

    def save(item: dict) -> None:
        """把单条历史项即时追加写入会话文件，实现来一条写一条。"""
        append_items(session_path, [item])

    while True:
        try:
            query = input("你> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if query in ("/exit", "/quit"):
            break
        if not query:
            continue

        user_item = {"role": "user", "content": query}
        history.append(user_item)
        # 用户输入是唯一无法重新生成的内容，在发起 API 请求前必须立即写盘；
        # 发请求与等回复阶段最易发生崩溃或超时。
        save(user_item)

        try:
            reply = agent_loop(client, config.model, history, save)
            print(f"PalBot> {reply}")
        except openai.APIError as e:
            print(f"请求失败：{type(e).__name__}: {e}")
        except KeyboardInterrupt:
            print("\n（已中断本回合）")
            # 中断时为未配对的工具调用生成中断 output，并立即写盘持久化
            for item in repair_unpaired_calls(history):
                save(item)
