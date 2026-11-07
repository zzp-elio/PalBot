"""Responses API 流事件解复用与装配器（Stream Demuxer & Turn Assembler）。

为什么需要基于 output_index 的槽位隔离（参考 Pi 和 Hermes）：
1. 在 Responses API 协议规范中，服务端以 output_index（0, 1...）区分推送归属；
2. 在并行工具调用、或者网络分片缓冲抖动时，不同 output_index 的事件可能交错到达；
3. 通过在内存中维护 output_index 槽位映射，并于结算时按 output_index 升序排序，
   能 100% 防御网络乱序与数据交错，保证最终落盘和回传给 API 的顺序与官方协议严格一致。
4. 支持对 reasoning summary 流式增量（response.reasoning_summary_text.delta）的解复用，
   实现思考过程的逐字呼吸感流式渲染与平滑过渡。
纯内存操作，不碰磁盘 I/O。
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass
class OutputSlot:
    """单个 output_index 的在途状态插槽。"""

    index: int
    item_type: str | None = None
    item: dict[str, Any] | None = None
    raw_call: Any = None
    text_buffer: str = ""
    pending_buffer: str = ""
    rendered: bool = False


class TurnAssembler:
    """单回合流装配器：按 output_index 隔离流事件，并在 completed 时严格保序交付。"""

    def __init__(
        self,
        on_delta: Callable[[str], None],
        on_text: Callable[[str, str | None], None],
        on_reasoning_delta: Callable[[str], None] | None = None,
        on_reasoning_done: Callable[[], None] | None = None,
        on_reasoning_summary: Callable[[str], None] | None = None,
    ) -> None:
        self.on_delta = on_delta
        self.on_text = on_text
        self.on_reasoning_delta = on_reasoning_delta
        self.on_reasoning_done = on_reasoning_done
        self.on_reasoning_summary = on_reasoning_summary

        self.slots: dict[int, OutputSlot] = {}
        self.done_items: list[dict[str, Any]] = []
        self.calls: list[Any] = []
        self.partial_text: str = ""
        self.last_text: str = ""
        self.completed: bool = False
        self.usage_cached_tokens: int = 0
        self.usage_input_tokens: int = 0
        self._active_index: int = 0
        self.active_render_slot: int | None = None

    def _get_or_create_slot(
        self, output_index: int | None, *, is_new_item: bool = False
    ) -> OutputSlot:
        """获取或创建指定 output_index 的插槽。

        为什么这样设计：
        1. 协议合规：官方 API 的事件均带 output_index，直接精准入槽；
        2. 鲁棒兼容：若测试桩未传 output_index，新 item 则自增槽位，增量 delta 则追加到当前槽位。
        """
        if output_index is not None:
            idx = output_index
        else:
            if is_new_item and self.slots and self.slots[self._active_index].item is not None:
                self._active_index = len(self.slots)
            idx = self._active_index

        self._active_index = idx
        if idx not in self.slots:
            self.slots[idx] = OutputSlot(index=idx)
        return self.slots[idx]

    def feed(self, event: Any) -> None:
        """处理单个流事件，驱动相应 UI 回调并维护槽位状态。"""
        ev_type = getattr(event, "type", None)
        output_index = getattr(event, "output_index", None)

        if ev_type in (
            "response.reasoning_summary_text.delta",
            "response.reasoning_text.delta",
        ):
            delta = getattr(event, "delta", "")
            if delta:
                slot = self._get_or_create_slot(output_index)
                slot.text_buffer += delta
                if self.on_reasoning_delta is not None:
                    self.on_reasoning_delta(delta)

        elif ev_type == "response.reasoning_summary_part.done":
            if self.on_reasoning_delta is not None:
                self.on_reasoning_delta("\n")

        elif ev_type == "response.output_text.delta":
            delta = getattr(event, "delta", "")
            if delta:
                slot = self._get_or_create_slot(output_index)
                slot.text_buffer += delta
                if self.active_render_slot is None:
                    self.active_render_slot = slot.index

                if slot.index == self.active_render_slot:
                    self.partial_text += delta
                    self.on_delta(delta)
                else:
                    # 异槽交错到达：暂存入 pending_buffer 避让屏幕
                    slot.pending_buffer += delta

        elif ev_type == "response.output_item.done":
            item = getattr(event, "item", None)
            if item is None:
                return

            item_dict = (
                item.model_dump(exclude_none=True)
                if hasattr(item, "model_dump")
                else dict(item)
            )
            item_type = getattr(item, "type", None) or item_dict.get("type")

            slot = self._get_or_create_slot(output_index, is_new_item=True)
            slot.item_type = item_type
            slot.item = item_dict

            if item_type == "reasoning":
                summary_texts = [
                    part.get("text")
                    for part in (item_dict.get("summary") or [])
                    if isinstance(part, dict) and part.get("text")
                ]
                summary_str = "\n".join(summary_texts)
                if summary_str and self.on_reasoning_summary is not None:
                    self.on_reasoning_summary(summary_str)
                if self.on_reasoning_done is not None:
                    self.on_reasoning_done()
                if self.active_render_slot == slot.index:
                    self.active_render_slot = None
                self._flush_pending_slots()

            elif item_type == "function_call":
                slot.raw_call = item
                if self.active_render_slot == slot.index:
                    self.active_render_slot = None
                self._flush_pending_slots()

            elif item_type == "message":
                text = "".join(
                    part.get("text") or ""
                    for part in item_dict.get("content", [])
                    if isinstance(part, dict) and part.get("type") == "output_text"
                )
                if text:
                    self.last_text = text

                if (
                    self.active_render_slot is None
                    or self.active_render_slot == slot.index
                ):
                    if slot.pending_buffer:
                        self.on_delta(slot.pending_buffer)
                        slot.pending_buffer = ""
                    if text and not slot.rendered:
                        slot.rendered = True
                        self.on_text(text, item_dict.get("phase"))
                    slot.text_buffer = ""
                    self.partial_text = ""
                    self.active_render_slot = None
                    self._flush_pending_slots()
                else:
                    # 异槽先于活跃槽到达 done，推迟到排空时再渲染 on_text
                    pass

        elif ev_type == "response.completed":
            self.completed = True
            # 排空残留的 pending_buffer
            self._flush_pending_slots()
            resp = getattr(event, "response", event)
            u = getattr(resp, "usage", None)
            self.usage_cached_tokens = (
                getattr(getattr(u, "input_tokens_details", None), "cached_tokens", 0)
                or 0
            )
            self.usage_input_tokens = getattr(u, "input_tokens", 0) or 0

            # 收到 completed：按 output_index 升序保序提取全部闭合项
            sorted_indexes = sorted(self.slots.keys())
            self.done_items = [
                self.slots[i].item
                for i in sorted_indexes
                if self.slots[i].item is not None
            ]
            self.calls = [
                self.slots[i].raw_call
                for i in sorted_indexes
                if self.slots[i].raw_call is not None
            ]

    def _flush_pending_slots(self) -> None:
        """按 output_index 升序排空处于就绪状态的异槽缓冲。"""
        sorted_indexes = sorted(self.slots.keys())
        for idx in sorted_indexes:
            if self.active_render_slot is not None and self.active_render_slot != idx:
                break

            slot = self.slots[idx]
            if slot.pending_buffer:
                self.active_render_slot = slot.index
                self.on_delta(slot.pending_buffer)
                self.partial_text += slot.pending_buffer
                slot.pending_buffer = ""

            if slot.item is not None:
                if slot.item_type == "message" and not slot.rendered:
                    text = "".join(
                        part.get("text") or ""
                        for part in slot.item.get("content", [])
                        if isinstance(part, dict) and part.get("type") == "output_text"
                    )
                    if text:
                        slot.rendered = True
                        self.on_text(text, slot.item.get("phase"))
                    slot.text_buffer = ""
                    self.partial_text = ""
                self.active_render_slot = None
            elif slot.text_buffer:
                self.active_render_slot = slot.index
                break

    def settle_interrupt(self) -> list[dict[str, Any]]:
        """收流异常中断时的安全结算。

        规则：
        1. 按 output_index 升序扫描已接收到的项；
        2. 彻底丢弃 reasoning（避免未闭合或脱钩的密文导致 400）；
        3. 彻底丢弃未执行的 function_call（避免悬空未配对调用）；
        4. 保留已完成的 message，以及打断时的未完成消息文本
           （按槽位升序包装为带 interrupted 标记的消息）。
        """
        sorted_indexes = sorted(self.slots.keys())
        settled_messages: list[dict[str, Any]] = [
            self.slots[i].item
            for i in sorted_indexes
            if self.slots[i].item is not None and self.slots[i].item_type == "message"
        ]
        has_partial = False
        for i in sorted_indexes:
            slot = self.slots[i]
            if slot.item_type == "reasoning":
                continue
            if slot.text_buffer and (slot.item is None or slot.item_type != "message"):
                settled_messages.append(
                    {
                        "role": "assistant",
                        "content": slot.text_buffer,
                        "interrupted": True,
                    }
                )
                has_partial = True
        if not has_partial and self.partial_text:
            settled_messages.append(
                {
                    "role": "assistant",
                    "content": self.partial_text,
                    "interrupted": True,
                }
            )
        return settled_messages
