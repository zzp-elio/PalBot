"""命令行聊天窗口：读一行 → 跑一个回合 → 打印回复。"""

from dotenv import load_dotenv
from openai import OpenAI

from palbot.agent import agent_loop
from palbot.config import load_config


def main() -> None:
    load_dotenv()  # 把 .env 里的变量读进环境变量
    config = load_config()
    client = OpenAI(api_key=config.api_key, base_url=config.base_url)

    # 整个会话共用一个 history 列表，所以模型记得之前聊过什么
    # （系统提示词不放这里，每次调用时通过 instructions 参数单独传）
    history: list[dict] = []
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
        history.append({"role": "user", "content": query})
        print(f"PalBot> {agent_loop(client, config.model, history)}")
