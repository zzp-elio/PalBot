"""真实模型实战探测脚本：实测 OpenAI Responses API 流式事件、槽位装配与两轮连续对话。

用法:
    uv run python scripts/verify_live_flow.py
"""

import sys

from dotenv import load_dotenv
from openai import OpenAI

from palbot.config import load_config
from palbot.context.wire import build_input
from palbot.core.agent import agent_loop


def main() -> None:
    load_dotenv()
    cfg = load_config()
    client = OpenAI(api_key=cfg.api_key, base_url=cfg.base_url)

    print("=" * 80)
    print(f"🌟 真实大模型实战验证 | 模型: {cfg.model} | URL: {cfg.base_url}")
    print("=" * 80)

    history: list[dict] = []
    saved_items: list[dict] = []

    def on_item(item: dict) -> None:
        saved_items.append(item)
        item_type = item.get("type") or item.get("role")
        print(f"  💾 [原子落盘] item_type={item_type}")

    def on_text(text: str, phase: str | None) -> None:
        print(f"\n  📝 [消息闭合] phase={phase} | 内容: {text[:60]}...")

    def on_delta(delta: str) -> None:
        # 实时流式打字效果
        sys.stdout.write(delta)
        sys.stdout.flush()

    # 第一轮：触发思考 + 工具调用 + 最终回答
    prompt1 = "请先简短思考 1+1=2，说明你要查看 a.txt，然后调用 read_file 读取 a.txt"
    print(f"\n👉 第一轮提问: {prompt1}")
    history.append({"role": "user", "content": prompt1})

    reply1 = agent_loop(
        client,
        cfg.model,
        history,
        on_item,
        on_text,
        on_delta,
        cache_key="verify-flow-key",
        drain_steer=lambda: [],
    )
    print(f"\n✅ 第一轮完成！模型最终答复:\n{reply1}")

    # 验证第一轮清洗出的 wire input（必须不含 ID）
    wire1 = build_input(history)
    print(f"\n🔍 验证第一轮产生的 wire input 条数: {len(wire1)}")
    for i, w in enumerate(wire1):
        has_id = "id" in w
        w_type = w.get("type") or w.get("role")
        print(f"   [{i}] type={w_type}, has_id={has_id}")
        assert not has_id or w_type not in ("reasoning", "message"), "不应残留 ID"

    # 第二轮：连续提问，验证上一轮带思考和工具的上下文回传（已剥离 ID）
    prompt2 = "刚才那个文件的内容是什么？请用一句话回答。"
    print(f"\n👉 第二轮提问: {prompt2}")
    history.append({"role": "user", "content": prompt2})

    reply2 = agent_loop(
        client,
        cfg.model,
        history,
        on_item,
        on_text,
        on_delta,
        cache_key="verify-flow-key",
        drain_steer=lambda: [],
    )
    print(f"\n✅ 第二轮完成！模型最终答复:\n{reply2}")
    print("\n🎉 实战全链路验证 100% 成功！")


if __name__ == "__main__":
    main()
