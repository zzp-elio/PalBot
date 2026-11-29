"""Responses API 流事件解复用与装配器（Stream Demuxer & Turn Assembler）。

为什么需要基于 output_index 的槽位隔离（参考 Pi 和 Hermes）：
1. 在 Responses API 协议规范中，服务端以 output_index（0, 1...）区分推送归属；
2. 不同 output_index 的事件可能交错到达，需要分别保存各项增量；
3. 在内存中维护 output_index 槽位，结算时按编号排序，避免不同项的文本相互混淆。
4. 支持对 reasoning summary 流式增量（response.reasoning_summary_text.delta）的解复用，
   实现思考过程的逐字呼吸感流式渲染与平滑过渡。
纯内存操作，不碰磁盘 I/O。
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

REFUSAL_PREFIX = "（模型拒绝回答）"


@dataclass
class OutputSlot:
    """单个 output_index 的在途状态插槽。"""

    index: int
    item_type: str | None = None
    item: dict[str, Any] | None = None
    raw_call: Any = None
    content_parts: list[dict[str, str]] = field(default_factory=list)
    reasoning_buffer: str = ""
    pending_buffer: str = ""
    rendered: bool = False

    def add_text_delta(self, delta: str, *, refusal: bool) -> None:
        """按收到的顺序保留正文与拒答的类型。"""
        part_type = "refusal" if refusal else "output_text"
        field_name = "refusal" if refusal else "text"
        if self.content_parts and self.content_parts[-1]["type"] == part_type:
            self.content_parts[-1][field_name] += delta
        else:
            self.content_parts.append({"type": part_type, field_name: delta})

    def partial_content(self) -> str | list[dict[str, str]]:
        """普通正文沿用字符串；包含拒答时保留内容类型以供历史恢复。"""
        if any(part["type"] == "refusal" for part in self.content_parts):
            return [part.copy() for part in self.content_parts]
        return "".join(part["text"] for part in self.content_parts)


@dataclass(frozen=True)
class StreamFailure:
    """流终止事件中的失败原因。"""

    kind: str
    code: str | None
    message: str


def _message_text(item: dict[str, Any]) -> str:
    """从完成快照提取显示文本，保留正文与拒答的顺序。"""
    parts: list[str] = []
    for part in item.get("content", []) or []:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "output_text":
            parts.append(part.get("text") or "")
        elif part.get("type") == "refusal" and part.get("refusal"):
            parts.append(f"{REFUSAL_PREFIX}{part['refusal']}")
    return "".join(parts)


def _field(value: Any, name: str) -> Any:
    return value.get(name) if isinstance(value, dict) else getattr(value, name, None)


def _matching_output(snapshot: Any, items: list[dict]) -> bool:
    if not isinstance(snapshot, list) or len(snapshot) != len(items):
        return False
    for expected, item in zip(snapshot, items, strict=True):
        kind = _field(expected, "type")
        if not kind or kind != item.get("type"):
            return False
        item_id, expected_id = item.get("id"), _field(expected, "id")
        if item_id and expected_id and item_id != expected_id:
            return False
        if kind == "function_call" and any(
            not item.get(key) or item[key] != _field(expected, key) for key in ("call_id", "name")
        ):
            return False
    return True


def _token_count(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


class TurnAssembler:
    """单回合流装配器：按 output_index 隔离流事件，并在 completed 时严格保序交付。"""

    def __init__(
        self,
        on_delta: Callable[[str], None],
        on_text: Callable[[str, str | None], None],
        on_reasoning_delta: Callable[[str], None] | None = None,
        on_reasoning_done: Callable[[], None] | None = None,
        on_reasoning_summary: Callable[[str], None] | None = None,
        *,
        verify_output: bool = False,
    ) -> None:
        self.on_delta = on_delta
        self.on_text = on_text
        self.on_reasoning_delta = on_reasoning_delta
        self.on_reasoning_done = on_reasoning_done
        self.on_reasoning_summary = on_reasoning_summary
        self.verify_output = verify_output

        self.slots: dict[int, OutputSlot] = {}
        self.done_items: list[dict[str, Any]] = []
        self.calls: list[Any] = []
        self.last_text: str = ""
        self.completed: bool = False
        self.failure: StreamFailure | None = None
        self.usage_cached_tokens: int = 0
        self.cached_tokens: int | None = None
        self.usage_input_tokens: int = 0
        self.response_usage: tuple[int | None, int | None] = (None, None)
        self.verified_output = False
        self.response_id: str | None = None
        self.boundary = "unavailable" if verify_output else "not_requested"
        self._active_index: int = 0
        self.active_render_slot: int | None = None

    def _get_or_create_slot(
        self, output_index: int | None, *, is_new_item: bool = False,
        item_type: str | None = None,
    ) -> OutputSlot:
        """获取或创建指定 output_index 的插槽。

        为什么这样设计：
        1. 协议合规：官方 API 的事件均带 output_index，直接精准入槽；
        2. 鲁棒兼容：若测试桩未传 output_index，新 item 则自增槽位，增量 delta 则追加到当前槽位。
        """
        if output_index is not None:
            idx = output_index
        else:
            current = self.slots.get(self._active_index)
            if is_new_item and current is not None and (
                current.item is not None
                or (item_type is not None and current.item_type not in (None, item_type))
            ):
                self._active_index = max(self.slots) + 1
            idx = self._active_index

        self._active_index = idx
        if idx not in self.slots:
            self.slots[idx] = OutputSlot(index=idx)
        return self.slots[idx]

    def feed(self, event: Any) -> None:
        """处理单个流事件，驱动相应 UI 回调并维护槽位状态。"""
        ev_type = getattr(event, "type", None)
        output_index = getattr(event, "output_index", None)

        if ev_type == "response.output_item.added":
            item = getattr(event, "item", None)
            if item is not None:
                item_type = (
                    item.get("type") if isinstance(item, dict) else getattr(item, "type", None)
                )
                slot = self._get_or_create_slot(
                    output_index, is_new_item=True, item_type=item_type,
                )
                slot.item_type = item_type

        elif ev_type in (
            "response.reasoning_summary_text.delta",
            "response.reasoning_text.delta",
        ):
            delta = getattr(event, "delta", "")
            if delta:
                slot = self._get_or_create_slot(
                    output_index, is_new_item=True, item_type="reasoning",
                )
                if slot.item_type is None:
                    slot.item_type = "reasoning"
                slot.reasoning_buffer += delta
                if self.on_reasoning_delta is not None:
                    self.on_reasoning_delta(delta)

        elif ev_type == "response.reasoning_summary_part.done":
            if self.on_reasoning_delta is not None:
                self.on_reasoning_delta("\n")

        elif ev_type in ("response.output_text.delta", "response.refusal.delta"):
            delta = getattr(event, "delta", "")
            if delta:
                slot = self._get_or_create_slot(
                    output_index, is_new_item=True, item_type="message",
                )
                if slot.item_type is None:
                    slot.item_type = "message"
                slot.add_text_delta(delta, refusal=ev_type == "response.refusal.delta")
                if self.active_render_slot is None:
                    self.active_render_slot = slot.index

                if slot.index == self.active_render_slot:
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

            slot = self._get_or_create_slot(
                output_index, is_new_item=True, item_type=item_type,
            )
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
                text = _message_text(item_dict)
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
                    slot.content_parts.clear()
                    self.active_render_slot = None
                    self._flush_pending_slots()
                else:
                    # 异槽先于活跃槽到达 done，推迟到排空时再渲染 on_text
                    pass

        elif ev_type in ("error", "response.failed", "response.incomplete"):
            if ev_type == "error":
                self.failure = StreamFailure(
                    kind="error", code=getattr(event, "code", None),
                    message=getattr(event, "message", "") or "",
                )
            elif ev_type == "response.failed":
                response = getattr(event, "response", None)
                error = getattr(response, "error", None)
                details = getattr(response, "incomplete_details", None)
                self.failure = StreamFailure(
                    kind="failed",
                    code=getattr(error, "code", None) or getattr(details, "reason", None),
                    message=getattr(error, "message", "") or "",
                )
            else:
                response = getattr(event, "response", None)
                details = getattr(response, "incomplete_details", None)
                self.failure = StreamFailure(
                    kind="incomplete", code=getattr(details, "reason", None), message="",
                )

        elif ev_type == "response.completed":
            self._complete(getattr(event, "response", event))

    def _complete(self, response: Any) -> None:
        self.response_id = _field(response, "id")
        slots = [self.slots[index] for index in sorted(self.slots)]
        items = [slot.item for slot in slots if slot.item is not None]
        if self.verify_output and (output := _field(response, "output")) is not None:
            # 终止快照用于核对身份，缺项不从快照补出工具调用。
            if not _matching_output(output, items):
                self.boundary = "mismatch"
                self.failure = StreamFailure(
                    kind="incomplete", code=None, message="模型终止快照与已接收输出不一致",
                )
                return
            self.verified_output = bool(items)
            self.boundary = "verified" if items else "no_items"
        self.completed = True
        self._flush_pending_slots()
        usage = _field(response, "usage")
        self.cached_tokens = _token_count(
            _field(_field(usage, "input_tokens_details"), "cached_tokens"),
        )
        self.usage_cached_tokens = self.cached_tokens or 0
        self.response_usage = (
            _token_count(_field(usage, "input_tokens")),
            _token_count(_field(usage, "output_tokens")),
        )
        self.usage_input_tokens = self.response_usage[0] or 0
        self.done_items = items
        self.calls = [slot.raw_call for slot in slots if slot.raw_call is not None]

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
                slot.pending_buffer = ""

            if slot.item is not None:
                if slot.item_type == "message" and not slot.rendered:
                    text = _message_text(slot.item)
                    if text:
                        slot.rendered = True
                        self.on_text(text, slot.item.get("phase"))
                    slot.content_parts.clear()
                self.active_render_slot = None
            elif slot.content_parts:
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
        settled_messages: list[dict[str, Any]] = []
        for index in sorted(self.slots):
            slot = self.slots[index]
            if slot.item_type == "message" and slot.item is not None:
                settled_messages.append(slot.item)
            elif slot.item_type in (None, "message") and slot.content_parts:
                settled_messages.append(
                    {
                        "role": "assistant",
                        "content": slot.partial_content(),
                        "interrupted": True,
                    }
                )
        return settled_messages
