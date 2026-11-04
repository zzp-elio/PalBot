"""命令行聊天窗口：读一行 → 跑一个回合 → 打印回复。"""

from dotenv import load_dotenv
from openai import OpenAI

from palbot.agent import SYSTEM_PROMPT, agent_loop
from palbot.config import load_config


def main() -> None:
    load_dotenv()  # 把 .env 里的变量读进环境变量
    config = load_config()
    client = OpenAI(api_key=config.api_key, base_url=config.base_url)

    # 整个会话共用一个 messages 列表，所以模型记得之前聊过什么
    messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
    print("PalBot 已启动，输入 /exit 退出。")
    while True:
        try:
            query = input("你> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if query in ("/exit", "/quit"):
            break
        if not query:
            continue
        messages.append({"role": "user", "content": query})
        print(f"PalBot> {agent_loop(client, config.model, messages)}")