"""测试 TurnAssembler 流装配器：UI 事件驱动、权威快照收集与中断安全结算。"""

from types import SimpleNamespace

from openai.types.responses import (
    ResponseFunctionToolCall,
    ResponseOutputMessage,
    ResponseReasoningItem,
)

from palbot.core.stream import TurnAssembler


def delta_event(delta: str):
    return SimpleNamespace(type="response.output_text.delta", delta=delta)


def item_done_event(item, output_index: int | None = None):
    return SimpleNamespace(type="response.output_item.done", item=item, output_index=output_index)


def completed_event(cached: int = 10, input_tokens: int = 100):
    u = SimpleNamespace(
        input_tokens=input_tokens,
        input_tokens_details=SimpleNamespace(cached_tokens=cached),
    )
    return SimpleNamespace(type="response.completed", response=SimpleNamespace(usage=u))


def test_turn_assembler_normal_completion():
    deltas = []
    texts = []
    summaries = []

    assembler = TurnAssembler(
        on_delta=deltas.append,
        on_text=lambda t, p: texts.append((t, p)),
        on_reasoning_summary=summaries.append,
    )

    reasoning = ResponseReasoningItem(
        id="rs_1",
        type="reasoning",
        summary=[{"type": "summary_text", "text": "思考中"}],
        encrypted_content="enc_blob",
    )
    msg = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        phase="final_answer",
        content=[{"type": "output_text", "text": "你好世界", "annotations": []}],
    )

    events = [
        item_done_event(reasoning),
        delta_event("你好"),
        delta_event("世界"),
        item_done_event(msg),
        completed_event(cached=30, input_tokens=150),
    ]

    for ev in events:
        assembler.feed(ev)

    assert assembler.completed is True
    assert assembler.usage_cached_tokens == 30
    assert assembler.usage_input_tokens == 150
    assert deltas == ["你好", "世界"]
    assert summaries == ["思考中"]
    assert texts == [("你好世界", "final_answer")]
    assert assembler.last_text == "你好世界"

    # 验证收集到的 done_items 保留了完整的权威快照
    assert len(assembler.done_items) == 2
    assert assembler.done_items[0]["type"] == "reasoning"
    assert assembler.done_items[0]["encrypted_content"] == "enc_blob"
    assert assembler.done_items[1]["type"] == "message"
    assert assembler.done_items[1]["id"] == "msg_1"


def test_turn_assembler_settle_interrupt_drops_reasoning_and_calls():
    deltas = []
    assembler = TurnAssembler(
        on_delta=deltas.append,
        on_text=lambda t, p: None,
    )

    reasoning = ResponseReasoningItem(
        id="rs_1",
        type="reasoning",
        summary=[],
        encrypted_content="enc_blob",
    )
    commentary = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        phase="commentary",
        content=[{"type": "output_text", "text": "我先查一下", "annotations": []}],
    )
    call = ResponseFunctionToolCall(
        type="function_call",
        call_id="call_1",
        name="read_file",
        arguments='{"path": "a.txt"}',
    )

    events = [
        item_done_event(reasoning),
        item_done_event(commentary),
        item_done_event(call),
        delta_event("正在"),
        delta_event("读取"),
    ]

    for ev in events:
        assembler.feed(ev)

    # 此时尚未 completed，模拟流被中断
    assert assembler.completed is False
    settled = assembler.settle_interrupt()

    # 验证：丢弃 reasoning 和 function_call；保留已完成的 message 和正在打字的 partial_text
    assert len(settled) == 2
    assert settled[0]["type"] == "message"
    assert settled[0]["content"][0]["text"] == "我先查一下"
    assert settled[1] == {
        "role": "assistant",
        "content": "正在读取",
        "interrupted": True,
    }
    assert not any(item.get("type") == "reasoning" for item in settled)
    assert not any(item.get("type") == "function_call" for item in settled)


def test_turn_assembler_out_of_order_output_indices_are_sorted_on_completed():
    """task-014: 验证网络乱序时（例如 index 1 早于 index 0 到达），最终交付依然严格保序。"""
    assembler = TurnAssembler(
        on_delta=lambda d: None,
        on_text=lambda t, p: None,
    )

    reasoning = ResponseReasoningItem(
        id="rs_1",
        type="reasoning",
        summary=[],
        encrypted_content="enc_blob",
    )
    msg = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        content=[{"type": "output_text", "text": "回答", "annotations": []}],
    )

    # 模拟网络倒序到达：index 1 先到，index 0 后到
    events = [
        item_done_event(msg, output_index=1),
        item_done_event(reasoning, output_index=0),
        completed_event(),
    ]

    for ev in events:
        assembler.feed(ev)

    assert assembler.completed is True
    # 验证最终交付按照 0 (reasoning), 1 (message) 升序保序
    assert len(assembler.done_items) == 2
    assert assembler.done_items[0]["type"] == "reasoning"
    assert assembler.done_items[1]["type"] == "message"


def test_turn_assembler_reasoning_summary_text_delta_streaming():
    """task-016: 验证 response.reasoning_summary_text.delta 逐字流式分发与闭合。"""
    reasoning_deltas = []
    reasoning_done_count = 0

    assembler = TurnAssembler(
        on_delta=lambda d: None,
        on_text=lambda t, p: None,
        on_reasoning_delta=reasoning_deltas.append,
        on_reasoning_done=lambda: non_local_inc(),
    )

    def non_local_inc():
        nonlocal reasoning_done_count
        reasoning_done_count += 1

    reasoning = ResponseReasoningItem(
        id="rs_1",
        type="reasoning",
        summary=[{"type": "summary_text", "text": "分析完"}],
        encrypted_content="enc_blob",
    )

    events = [
        SimpleNamespace(
            type="response.reasoning_summary_text.delta",
            output_index=0,
            delta="正在",
        ),
        SimpleNamespace(
            type="response.reasoning_summary_text.delta",
            output_index=0,
            delta="分析",
        ),
        SimpleNamespace(
            type="response.reasoning_summary_part.done",
            output_index=0,
        ),
        item_done_event(reasoning, output_index=0),
        completed_event(),
    ]

    for ev in events:
        assembler.feed(ev)

    assert reasoning_deltas == ["正在", "分析", "\n"]
    assert reasoning_done_count == 1
    assert assembler.completed is True


def test_turn_assembler_reasoning_text_delta_streaming_compatibility():
    """task-016: 验证 response.reasoning_text.delta 兼容事件的分发。"""
    reasoning_deltas = []

    assembler = TurnAssembler(
        on_delta=lambda d: None,
        on_text=lambda t, p: None,
        on_reasoning_delta=reasoning_deltas.append,
    )

    events = [
        SimpleNamespace(
            type="response.reasoning_text.delta",
            output_index=0,
            delta="思考中...",
        ),
        completed_event(),
    ]

    for ev in events:
        assembler.feed(ev)

    assert reasoning_deltas == ["思考中..."]


def test_turn_assembler_interleaved_deltas_are_buffered_and_flushed_in_order():
    """task-017: 验证异槽交错 delta 到达时，非活跃槽自动缓冲，活跃槽闭合后按升序整块排空。"""
    deltas = []
    texts = []

    assembler = TurnAssembler(
        on_delta=deltas.append,
        on_text=lambda t, p: texts.append((t, p)),
    )

    msg0 = ResponseOutputMessage(
        id="msg_0",
        type="message",
        role="assistant",
        status="completed",
        content=[{"type": "output_text", "text": "AC", "annotations": []}],
    )
    msg1 = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        content=[{"type": "output_text", "text": "BD", "annotations": []}],
    )

    # 模拟网络交错到达：slot 0 和 slot 1 交叉推 delta
    events = [
        SimpleNamespace(type="response.output_text.delta", output_index=0, delta="A"),
        SimpleNamespace(type="response.output_text.delta", output_index=1, delta="B"),
        SimpleNamespace(type="response.output_text.delta", output_index=0, delta="C"),
        SimpleNamespace(type="response.output_text.delta", output_index=1, delta="D"),
        item_done_event(msg0, output_index=0),
        item_done_event(msg1, output_index=1),
        completed_event(),
    ]

    for ev in events:
        assembler.feed(ev)

    assert assembler.completed is True
    # 验证 on_delta 收到的字符序列：A -> C (完整属于 slot 0)，随后排空 BD (属于 slot 1)
    # 绝对没有出现交替穿插的 A -> B -> C -> D
    assert deltas == ["A", "C", "BD"]
    # 验证最终完成文本
    assert texts == [("AC", None), ("BD", None)]
    assert len(assembler.done_items) == 2


def test_turn_assembler_interleaved_interrupt_isolates_partial_messages():
    """task-017: 验证在两槽交织吐字中途被打断时，未闭合消息按槽位清晰切分，不发生跨 slot 粘连。"""
    deltas = []
    assembler = TurnAssembler(
        on_delta=deltas.append,
        on_text=lambda t, p: None,
    )

    events = [
        SimpleNamespace(type="response.output_text.delta", output_index=0, delta="段落一开始"),
        SimpleNamespace(type="response.output_text.delta", output_index=1, delta="段落二偷跑"),
        SimpleNamespace(type="response.output_text.delta", output_index=0, delta="，继续段落一"),
        SimpleNamespace(type="response.output_text.delta", output_index=1, delta="，继续段落二"),
    ]

    for ev in events:
        assembler.feed(ev)

    # 中途打断
    settled = assembler.settle_interrupt()

    assert len(settled) == 2
    # 验证按槽位升序保序提取，且各自的半截文本完全独立无交叉污染
    assert settled[0] == {
        "role": "assistant",
        "content": "段落一 puzzle...".replace(" puzzle...", "开始，继续段落一"),
        "interrupted": True,
    }
    assert settled[1] == {
        "role": "assistant",
        "content": "段落二偷跑，继续段落二",
        "interrupted": True,
    }



