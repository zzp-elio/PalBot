"""用于实测探查 OpenAI Responses API 流式事件序列的测试脚本。

用法：
    # 1. 基础探测（默认包含思考、工具、正文）：
    uv run python scripts/probe_responses_stream.py

    # 2. 详细打印每个 output_item.done 的完整数据结构：
    uv run python scripts/probe_responses_stream.py --dump-items

    # 3. 制造并测试 response.incomplete（截断）：
    uv run python scripts/probe_responses_stream.py --max-tokens 150 "详细介绍操作系统历史"

    # 4. 自定义测试 Prompt：
    uv run python scripts/probe_responses_stream.py "分析 1+1 为何等于 2"
"""

import argparse
import json

from dotenv import load_dotenv
from openai import OpenAI

from palbot.config import load_config
from palbot.tooling.tools import TOOLS


def main():
    load_dotenv()
    cfg = load_config()
    client = OpenAI(api_key=cfg.api_key, base_url=cfg.base_url)

    default_prompt = (
        "请先深入分析为什么 1+1=2，写出思考过程，"
        "然后向我打招呼说明你要查 a.txt，最后调用工具查看 a.txt。"
    )
    parser = argparse.ArgumentParser(description="探查 OpenAI Responses API 流式事件")
    parser.add_argument("prompt", nargs="?", default=default_prompt)
    parser.add_argument("--dump-items", action="store_true", help="打印完整的字典数据")
    parser.add_argument("--max-tokens", type=int, default=None, help="限制 max_output_tokens")
    parser.add_argument(
        "--effort", type=str, default="high", choices=["low", "medium", "high"], help="推理 effort"
    )
    parser.add_argument(
        "--summary",
        type=str,
        default="detailed",
        choices=["auto", "concise", "detailed"],
        help="推理 summary 级别",
    )
    parser.add_argument("--no-tools", action="store_true", help="不挂载工具")
    args = parser.parse_args()

    print("=" * 80)
    print(f"🚀 探查开始 | 模型: {cfg.model} | Base URL: {cfg.base_url}")
    print(f"📝 测试 Prompt: {args.prompt}")
    print(
        f"⚙️ 参数: max_output_tokens={args.max_tokens}, effort={args.effort}, "
        f"summary={args.summary}, tools={not args.no_tools}"
    )
    print("=" * 80)

    create_kwargs = {
        "model": cfg.model,
        "instructions": (
            "你是 PalBot。无论用户提什么要求，必须严格遵守以下执行顺序：\n"
            "1. 深入思考并写出思考摘要（reasoning summary）；\n"
            "2. 生成一段向用户的说明/问候正文（message，phase=commentary）；\n"
            "3. 如需调用工具，在正文之后发起工具调用。"
        ),
        "input": [{"role": "user", "content": args.prompt}],
        "stream": True,
        "include": ["reasoning.encrypted_content"],
        "reasoning": {"effort": args.effort, "summary": args.summary},
    }
    if not args.no_tools:
        create_kwargs["tools"] = TOOLS
    if args.max_tokens:
        create_kwargs["max_output_tokens"] = args.max_tokens

    try:
        stream = client.responses.create(**create_kwargs)
    except Exception as e:
        print(f"❌ 请求创建失败: {type(e).__name__}: {e}")
        return

    events_summary = []
    seen_indices_order = []
    completed_items = []
    terminal_event = None

    print(f"{'序号':<5} | {'output_index':<12} | {'事件类型 (event.type)':<38} | {'关键数据预览'}")
    print("-" * 80)

    for i, event in enumerate(stream):
        ev_type = getattr(event, "type", "unknown")
        out_idx = getattr(event, "output_index", None)

        if out_idx is not None:
            if not seen_indices_order or seen_indices_order[-1] != out_idx:
                seen_indices_order.append(out_idx)

        detail = ""
        if ev_type == "response.output_item.added":
            item = getattr(event, "item", None)
            item_type = getattr(item, "type", None)
            phase = getattr(item, "phase", None)
            name = getattr(item, "name", "")
            detail = f"👉 新增 Item: type={item_type}"
            if phase:
                detail += f", phase={phase}"
            if name:
                detail += f", name={name}"
        elif ev_type == "response.output_text.delta":
            detail = f"📝 文字 delta: {repr(getattr(event, 'delta', ''))}"
        elif ev_type == "response.refusal.delta":
            detail = f"🚫 拒答 delta: {repr(getattr(event, 'delta', ''))}"
        elif ev_type == "response.reasoning_summary_text.delta":
            detail = f"🧠 推理摘要 delta: {repr(getattr(event, 'delta', ''))}"
        elif ev_type == "response.function_call_arguments.delta":
            detail = f"🔧 工具参数 delta: {repr(getattr(event, 'delta', ''))}"
        elif ev_type == "response.output_item.done":
            item = getattr(event, "item", None)
            item_type = getattr(item, "type", None)
            item_id = getattr(item, "id", "")
            item_dict = (
                item.model_dump(exclude_none=True)
                if hasattr(item, "model_dump")
                else dict(item)
            )
            completed_items.append((out_idx, item_dict))

            detail = f"✅ Item 完成: type={item_type}, id={item_id}"
            if item_type == "reasoning":
                has_enc = bool(getattr(item, "encrypted_content", None))
                summary_count = len(getattr(item, "summary", []))
                detail += f", enc={has_enc}, summary_parts={summary_count}"
            elif item_type == "function_call":
                call_args = getattr(item, "arguments", "")
                if len(call_args) > 25:
                    detail += f", args={call_args[:25]}..."
                else:
                    detail += f", args={call_args}"
            elif item_type == "message":
                status = getattr(item, "status", None)
                detail += f", status={status}"
        elif "done" in ev_type:
            detail = f"🏁 字段完成: {ev_type.split('.')[-2]}"
        elif "added" in ev_type:
            detail = f"➕ 子级添加: {ev_type.split('.')[-2]}"
        elif ev_type == "response.completed":
            terminal_event = ev_type
            detail = "🎉 整个 Response 流正常完成"
        elif ev_type == "response.incomplete":
            terminal_event = ev_type
            resp = getattr(event, "response", None)
            reason = getattr(getattr(resp, "incomplete_details", None), "reason", "unknown")
            detail = f"⚠️ 流截断 incomplete: reason={reason}"
        elif ev_type == "response.failed":
            terminal_event = ev_type
            resp = getattr(event, "response", None)
            err = getattr(resp, "error", "unknown")
            detail = f"❌ 流失败 failed: error={err}"

        if len(detail) > 60:
            detail = detail[:57] + "..."

        idx_str = str(out_idx) if out_idx is not None else "-"
        print(f"[{i:03d}] | idx={idx_str:<8} | {ev_type:<38} | {detail}")

        events_summary.append((i, out_idx, ev_type))

    print("=" * 80)
    print("📊 实测统计与分析：")
    print(f"1. 接收到的总事件数: {len(events_summary)}")
    print(f"2. 最终结束事件: {terminal_event}")
    print(f"3. output_index 推进顺序: {seen_indices_order}")

    is_interleaved = len(seen_indices_order) != len(set(seen_indices_order))
    if is_interleaved:
        print(f"⚠️ 发现多 Item 穿插/交织输出！output_index 顺序为: {seen_indices_order}")
    else:
        print("✅ 本次实测中各 Item 严格按序串行抵达（无穿插）。")

    if args.dump_items:
        print("\n📦 【response.output_item.done 完整提取结果展示】")
        for out_idx, item_data in completed_items:
            print(f"\n--- output_index = {out_idx} (type = {item_data.get('type')}) ---")
            display_dict = dict(item_data)
            if "encrypted_content" in display_dict:
                enc = display_dict["encrypted_content"]
                display_dict["encrypted_content"] = enc[:30] + f"... [共 {len(enc)} 字符]"
            print(json.dumps(display_dict, ensure_ascii=False, indent=2))

    print("=" * 80)


if __name__ == "__main__":
    main()
