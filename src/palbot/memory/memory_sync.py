"""从已确认耐久的秘书会话向 MIRIX 提交派生记忆。"""

import base64
import json
import logging
import os
import re
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from uuid import uuid4

from palbot.context.session import (
    SessionFormatError,
    parse_recorded_at,
    read_session_range,
    session_extent,
    sync_directory,
)
from palbot.logs import ToolResult, actor_context, current_call, current_turn, event
from palbot.media.store import MediaStore
from palbot.memory.client import MemoryClient, MemoryServiceError
from palbot.tasks.jobs import TaskNotification
from palbot.tooling.tools import REMEMBER, SEARCH_MEMORY

logger = logging.getLogger(__name__)

_RETRY_START_S = 5
_RETRY_MAX_S = 300
_BATCH_TOKENS = 32_768
_REMEMBER_QUEUE_SIZE = 8
_REMEMBER_RETRY_S = 1
_TOOL_BYTES = 8_192
_IMAGE_INPUT_BYTES = 24 * 1024 * 1024
_MEDIA_ID = re.compile(r"(?:sha256:)?[0-9a-f]{64}")
_AUDIO = ("input_audio", "audio")
_METADATA = ("response_boundary", "compaction")
_REASONING = ("reasoning", "reasoning_stale")
_MEMORY_TOOLS = (REMEMBER, SEARCH_MEMORY)


@dataclass(frozen=True)
class _Progress:
    identity: tuple[int, int] | None
    cursor: int
    target: int


@dataclass(frozen=True)
class _RememberRequest:
    message: dict[str, str]
    fields: dict[str, str]
    content_chars: int


def _item(entry: dict[str, Any]) -> dict[str, Any]:
    if entry.get("type") == "item" and isinstance(item := entry.get("item"), dict):
        return item
    return entry


def _short(text: Any) -> str:
    normalized = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)
    raw = normalized.encode()
    marker = "…[已截断]"
    return normalized if len(raw) <= _TOOL_BYTES else (
        raw[:_TOOL_BYTES - len(marker.encode())].decode(errors="ignore") + marker
    )


def _audio_text(
    part: dict[str, Any], transcript: Callable[[str], str | None] | None,
) -> str:
    name = part.get("file_name") or "附件"
    ident = part.get("media_id")
    if transcript is not None and isinstance(ident, str) and _MEDIA_ID.fullmatch(ident):
        cached = transcript(ident)
        if cached and cached.strip():
            return f"[语音转写 {name}] {cached}"
    return f"[音频 {name} 无转写]"


def _estimated_tool_list_tokens(
    output: list[Any], transcript: Callable[[str], str | None] | None,
) -> int:
    audio_tokens = 0
    other_parts = []
    for part in output:
        if isinstance(part, dict) and part.get("type") in _AUDIO:
            # 导出按块截断音频转写，其余内容沿用原有粗估。
            audio_tokens += len(_short(_audio_text(part, transcript)).encode()) // 4
        else:
            other_parts.append(part)
    return audio_tokens + min(_TOOL_BYTES, len(str(other_parts).encode())) // 4 + 8


def _estimated_tokens(
    item: dict[str, Any], transcript: Callable[[str], str | None] | None,
) -> int:
    kind = item.get("type")
    if not item or kind in (*_METADATA, *_REASONING):
        return 0
    if kind in ("function_call", "function_call_output"):
        content = item.get("arguments", item.get("output", ""))
        if kind == "function_call_output" and isinstance(content, list):
            return _estimated_tool_list_tokens(content, transcript)
        return min(_TOOL_BYTES, len(str(content).encode())) // 4 + 8
    content = [item] if kind in _AUDIO else item.get("content")
    if not isinstance(content, list):
        return len(str(content or "").encode()) // 4 + 8
    tokens = 0
    for part in content:
        if not isinstance(part, dict):
            continue
        part_kind = part.get("type")
        if part_kind in ("input_image", "image"):
            tokens += 1024
        elif part_kind in _AUDIO:
            tokens += len(_audio_text(part, transcript).encode()) // 4 + 8
        else:
            tokens += len(str(part.get("text", "")).encode()) // 4 + 8
    return tokens


def _content_parts(
    content: Any, store: MediaStore, transcript: Callable[[str], str | None] | None,
) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    parts = []
    for part in content if isinstance(content, list) else ():
        if not isinstance(part, dict):
            continue
        kind = part.get("type")
        if kind in ("input_text", "output_text", "text", "refusal"):
            text = part.get("refusal") if kind == "refusal" else part.get("text")
            if isinstance(text, str):
                parts.append({"type": "text", "text": text})
        elif kind in _AUDIO:
            parts.append({"type": "text", "text": _audio_text(part, transcript)})
        elif kind in ("input_image", "image"):
            ident = part.get("media_id")
            safe_id = ident if isinstance(ident, str) and _MEDIA_ID.fullmatch(ident) else None
            name = part.get("file_name") or "附件"
            path = store.get_file(safe_id) if safe_id else None
            raw = None
            if path is not None and path.is_file() and not path.is_symlink():
                try:
                    with path.open("rb") as stream:
                        raw = stream.read(_IMAGE_INPUT_BYTES + 1)
                except OSError:
                    pass
            if raw and len(raw) <= _IMAGE_INPUT_BYTES:
                data, mime = store.compress_image_if_needed(raw)
                if mime in ("image/png", "image/jpeg", "image/webp", "image/gif"):
                    url = f"data:{mime};base64," + base64.b64encode(data).decode("ascii")
                    parts.append({"type": "text", "text": f"[图片 {name}]"})
                    parts.append({"type": "image_url", "image_url": {"url": url}})
                    continue
            parts.append({"type": "text", "text": f"[图片 {name} 缺失或超出限制]"})
    return parts


def _export(
    entries: list[dict[str, Any]], store: MediaStore,
    transcript: Callable[[str], str | None] | None,
) -> list[dict[str, Any]]:
    messages = []
    tools: dict[str, str] = {}
    for entry in entries:
        item = _item(entry)
        kind = item.get("type")
        if not entry or kind in (*_METADATA, *_REASONING):
            continue
        stamp = entry.get("ts") if entry.get("type") == "item" else item.get("recorded_at")
        location = f"[日志记录时间 {stamp}] " if isinstance(stamp, str) else ""
        if item.get("interrupted"):
            location += "[已中断] "
        if kind == "function_call":
            call_id, name = item.get("call_id"), item.get("name")
            if not isinstance(call_id, str) or not isinstance(name, str):
                raise SessionFormatError("工具调用缺少来源")
            tools[call_id] = name
            if name not in _MEMORY_TOOLS:
                messages.append({
                    "role": "assistant", "content": location + "[秘书工具调用]",
                    "tool_calls": [{
                        "id": call_id, "type": "function",
                        "function": {"name": name, "arguments": _short(item.get("arguments", ""))},
                    }],
                })
        elif kind == "function_call_output":
            call_id = item.get("call_id")
            name = tools.get(call_id) if isinstance(call_id, str) else None
            if name and name not in _MEMORY_TOOLS:
                output = item.get("output", "")
                parts = (_content_parts(output, store, transcript) if isinstance(output, list)
                         else [{"type": "text", "text": _short(output)}])
                for part in parts:
                    if part["type"] == "text":
                        part["text"] = _short(part["text"])
                messages.append({
                    "role": "tool", "tool_call_id": call_id, "name": name,
                    "content": [{"type": "text", "text": location + "[秘书工具结果]"}, *parts],
                })
        elif item.get("input_source") == "task_notification":
            if not isinstance(item.get("content"), str):
                raise SessionFormatError("后台通知缺少正文")
            messages.append({
                "role": "tool", "name": "palbot_notification",
                "content": location + "[后台通知] " + TaskNotification.from_history(item).text,
            })
        elif item.get("role") in ("user", "assistant") or kind in _AUDIO:
            role = item.get("role", "user")
            content = [item] if kind in _AUDIO else item.get("content")
            parts = _content_parts(content, store, transcript)
            if parts:
                header = "[用户正文]" if role == "user" else "[秘书公开答复]"
                messages.append({
                    "role": role,
                    "content": [{"type": "text", "text": location + header}, *parts],
                })
        else:
            raise SessionFormatError("同步范围遇到未知会话项")
    return messages


class MemorySync:
    """同一进程内一个后台写入者，进度只依赖原始日志与原子状态文件。"""

    def __init__(
        self, session: Path, client: MemoryClient, *,
        read_transcript: Callable[[str], str | None] | None = None,
    ) -> None:
        self.session = session.resolve()
        self.path = self.session.with_name(self.session.name + ".memory-sync.json")
        self.client = client
        self.transcript = read_transcript
        self.media = MediaStore()
        settings = client.settings
        self.threshold = settings.extract_soft_tokens
        self.binding = {
            "session": str(self.session), "base_url": settings.base_url,
            "namespace": settings.namespace, "user_id": settings.user_id,
            "organization_id": settings.organization_id, "meta_agent_id": settings.meta_agent_id,
        }
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._progress: _Progress | None = None
        self._remember_pending: deque[_RememberRequest] = deque()
        self._thread = threading.Thread(target=self._run, name="palbot-memory-sync", daemon=True)

    def start(self) -> None:
        """在会话恢复后、首次收件前初始绑定或恢复已登记区间。"""
        try:
            with self._lock:
                if self._stopping.is_set():
                    return
                identity, eof = session_extent(self.session)
                try:
                    saved = json.loads(self.path.read_text(encoding="utf-8"))
                except FileNotFoundError:
                    self._persist(_Progress(identity, eof, eof))
                    origin = "initial_eof"
                else:
                    self._progress = self._restore(saved, identity, eof)
                    origin = "restored"
                event(logger, "memory.sync_start", session=str(self.session), origin=origin,
                      cursor=self._progress.cursor, target=self._progress.target, eof=eof,
                      threshold=self.threshold)
                self._thread.start()
                self._wake.set()
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self._pause(exc, phase="restore")

    def _restore(self, saved: dict, identity: tuple[int, int] | None, eof: int) -> _Progress:
        if saved["version"] != 1 or saved["binding"] != self.binding:
            raise SessionFormatError("记忆同步绑定不匹配")
        origin = saved["identity"]
        cursor, target = saved["cursor"], saved["target"]
        if type(cursor) is not int or type(target) is not int or not 0 <= cursor <= target <= eof:
            raise SessionFormatError("记忆同步位置无效")
        if origin != (list(identity) if identity is not None else None):
            if origin is not None or target:
                raise SessionFormatError("记忆同步日志已被替换")
        if identity is not None:
            for offset in (cursor, target):
                # 空区间仍会核对 offset 前的实际分隔符。
                list(read_session_range(self.session, offset, offset, identity))
        return _Progress(identity, cursor, target)

    def _persist(self, progress: _Progress) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            dir=self.path.parent, prefix=self.path.name + ".", delete=False, mode="w",
            encoding="utf-8",
        ) as stream:
            temp = Path(stream.name)
            try:
                json.dump({
                    "version": 1, "binding": self.binding, "identity": progress.identity,
                    "cursor": progress.cursor, "target": progress.target,
                }, stream)
                stream.flush()
                os.fsync(stream.fileno())
                os.replace(temp, self.path)
                sync_directory(self.path.parent)
            finally:
                temp.unlink(missing_ok=True)
        self._progress = progress

    def accepting_remember(self) -> bool:
        """回合开始时核对记忆消费者是否可受理。"""
        with self._lock:
            return (self._progress is not None and self._thread.is_alive()
                    and not self._stopping.is_set()
                    and len(self._remember_pending) < _REMEMBER_QUEUE_SIZE)

    def queue_remember(self, content: str, source: dict[str, Any]) -> ToolResult:
        """只接收秘书提供的耐久用户来源，返回本地受理结果。"""
        fields = {"remember_id": uuid4().hex[:12], "source_message_id": source["message_id"]}
        if turn_id := current_turn():
            fields["origin_turn"] = turn_id
        if call_id := current_call():
            fields["call_id"] = call_id
        stamp = source.get("recorded_at")
        time_label = f"[日志记录时间 {stamp}] " if parse_recorded_at(stamp) else ""
        message = {
            "role": "user",
            "content": (f"{time_label}[用户明确要求记忆，来源消息 {source['message_id']}]"
                        f"\n{content}"),
        }
        request = _RememberRequest(message, fields, len(content))
        with self._lock:
            if self._stopping.is_set():
                reason, detail = "stopping", "后台记忆正在退出。"
            elif self._progress is None or not self._thread.is_alive():
                reason, detail = "unavailable", "后台记忆未就绪或已暂停。"
            elif len(self._remember_pending) >= _REMEMBER_QUEUE_SIZE:
                reason, detail = "queue_full", "待处理的显式记忆已满。"
            else:
                self._remember_pending.append(request)
                event(logger, "memory.remember_queued", **fields, content_chars=len(content),
                      pending=len(self._remember_pending))
                self._wake.set()
                return ToolResult("已安排后台记忆，尚无提取回执。", executed=True)
        event(logger, "memory.remember_rejected", **fields, reason=reason,
              content_chars=len(content))
        return ToolResult(f"未安排记忆：{detail}", outcome="unavailable", error_code=reason)

    def _submit_remember(self, request: _RememberRequest) -> None:
        with actor_context(**request.fields):
            for attempt in (1, 2):
                if self._stopping.is_set():
                    event(logger, "memory.remember_dropped", reason="stopping")
                    return
                started = time.monotonic()
                event(logger, "memory.remember_start", attempt=attempt,
                      content_chars=request.content_chars)
                try:
                    self.client.add([request.message])
                except MemoryServiceError as exc:
                    # HTTP 限流明确拒绝时才重试，避免对回执未知的写入立即重放。
                    retry = attempt == 1 and exc.http_status == 429
                    event(logger, "memory.remember_failed", level=logging.WARNING,
                          attempt=attempt, http_status=exc.http_status, retry=retry,
                          outcome="request_failed" if exc.response_known else "receipt_unknown",
                          elapsed_ms=round((time.monotonic() - started) * 1000))
                    if not retry:
                        return
                    self._stopping.wait(_REMEMBER_RETRY_S)
                except (OSError, ValueError, TypeError) as exc:
                    event(logger, "memory.remember_failed", level=logging.WARNING,
                          attempt=attempt, error_type=type(exc).__name__, outcome="local_error")
                    return
                else:
                    event(logger, "memory.remember_acknowledged", attempt=attempt,
                          elapsed_ms=round((time.monotonic() - started) * 1000))
                    return

    def _drop_remember_pending(self, reason: str) -> None:
        while self._remember_pending:
            request = self._remember_pending.popleft()
            event(logger, "memory.remember_dropped", **request.fields, reason=reason)

    def consider(self, *, force: bool = False, compaction_id: str | None = None) -> None:
        """在正常回合结束或压缩开始时检查并登记当前 EOF。"""
        try:
            with self._lock:
                progress = self._progress
                if progress is None or self._stopping.is_set():
                    return
                identity, eof = session_extent(self.session)
                if ((progress.identity is not None and progress.identity != identity)
                        or progress.target > eof):
                    raise SessionFormatError("同步期间会话源或长度已变化")
                if identity is None or progress.target == eof:
                    event(logger, "memory.sync_check", level=logging.DEBUG, outcome="no_new_data",
                          target=progress.target, eof=eof, compaction_id=compaction_id)
                    return
                if not force:
                    tokens = self._scan_threshold(progress.target, eof, identity)
                    reached = tokens >= self.threshold
                    event(logger, "memory.sync_check", level=logging.DEBUG, scanned_tokens=tokens,
                          target=progress.target, eof=eof, threshold=self.threshold,
                          outcome="threshold_reached" if reached else "below_threshold")
                    if not reached:
                        return
                self._persist(replace(progress, identity=identity, target=eof))
                event(logger, "memory.sync_target", session=str(self.session), target=eof,
                      previous_target=progress.target, cursor=progress.cursor, force=force,
                      trigger="compaction" if force else "turn_end", compaction_id=compaction_id)
                self._wake.set()
        except (OSError, ValueError) as exc:
            self._pause(exc, phase="register")

    def _scan_threshold(self, start: int, end: int, identity: tuple[int, int]) -> int:
        tokens = 0
        memory_calls = set()
        with closing(read_session_range(self.session, start, end, identity)) as entries:
            for _, row in entries:
                item = _item(row)
                kind = item.get("type")
                if kind == "function_call" and item.get("name") in _MEMORY_TOOLS:
                    if isinstance(call_id := item.get("call_id"), str):
                        memory_calls.add(call_id)
                    continue
                call_id = item.get("call_id")
                if (kind == "function_call_output" and isinstance(call_id, str)
                        and call_id in memory_calls):
                    continue
                tokens += _estimated_tokens(item, self.transcript)
                if tokens >= self.threshold:
                    break
        return tokens

    def _batch(self, progress: _Progress) -> tuple[int, list[dict[str, Any]], int, int]:
        assert progress.identity is not None
        rows = []
        tokens = 0
        open_calls: dict[str, bool] = {}
        end = progress.cursor
        source: Iterator[tuple[int, dict]] = read_session_range(
            self.session, end, progress.target, progress.identity,
        )
        with closing(source):
            for line_end, row in source:
                end = line_end
                rows.append(row)
                item = _item(row)
                kind = item.get("type")
                exported = True
                if isinstance(call_id := item.get("call_id"), str):
                    if kind == "function_call":
                        exported = item.get("name") not in _MEMORY_TOOLS
                        open_calls[call_id] = exported
                    elif kind == "function_call_output":
                        exported = open_calls.pop(call_id, True)
                if exported:
                    tokens += _estimated_tokens(item, self.transcript)
                if tokens >= _BATCH_TOKENS and not open_calls:
                    break
        return end, _export(rows, self.media, self.transcript), len(rows), tokens

    def _pause(self, exc: Exception, *, phase: str, **fields: Any) -> None:
        with self._lock:
            self._progress = None
            self._drop_remember_pending("paused")
        event(logger, "memory.sync_paused", level=logging.WARNING, phase=phase,
              session=str(self.session), **fields,
              reason=str(exc) if isinstance(exc, SessionFormatError) else type(exc).__name__)

    def _run(self) -> None:
        delay = _RETRY_START_S
        retry_at = 0.0
        attempt = 0
        served_remember = False
        while not self._stopping.is_set():
            self._wake.clear()
            now = time.monotonic()
            with self._lock:
                progress = self._progress
                if self._stopping.is_set() or progress is None:
                    return
                ordinary_pending = progress.cursor < progress.target
                ordinary_ready = ordinary_pending and now >= retry_at
                # 普通批次可运行时交替，显式待办优先且无法持续占用消费者。
                remember = (
                    self._remember_pending.popleft() if self._remember_pending
                    and not (served_remember and ordinary_ready) else None
                )
            if remember is not None:
                self._submit_remember(remember)
                served_remember = True
                continue
            if not ordinary_ready:
                self._wake.wait(max(0, retry_at - now) if ordinary_pending else None)
                continue
            served_remember = False
            attempt += 1
            started = time.monotonic()
            fields = {"start_byte": progress.cursor, "target": progress.target,
                      "attempt": attempt}
            phase = "export"
            try:
                end, messages, lines, tokens = self._batch(progress)
                fields["end_byte"] = end
                if self._stopping.is_set():
                    return
                with actor_context(sync_session=str(self.session),
                                   sync_batch=f"{progress.cursor}-{end}"):
                    event(logger, "memory.sync_batch_start", **fields, lines=lines,
                          messages=len(messages), estimated_tokens=tokens,
                          images=sum(part.get("type") == "image_url"
                                     for message in messages
                                     for part in (message["content"]
                                                  if isinstance(message["content"], list)
                                                  else [])),
                          export_ms=round((time.monotonic() - started) * 1000))
                    if messages:
                        phase = "submit"
                        self.client.add(messages)
                phase = "persist_cursor"
                with self._lock:
                    if self._stopping.is_set() or self._progress is None:
                        return
                    target = self._progress.target
                    self._persist(replace(self._progress, cursor=end))
                delay = _RETRY_START_S
                retry_at = 0.0
                event(logger, "memory.sync_advanced", **fields, cursor=end,
                      session=str(self.session), current_target=target,
                      remaining_bytes=target - end,
                      outcome="processed" if messages else "empty_batch",
                      elapsed_ms=round((time.monotonic() - started) * 1000),
                      submitted=bool(messages))
                attempt = 0
            except MemoryServiceError as exc:
                event(logger, "memory.sync_retry", level=logging.WARNING, **fields,
                      session=str(self.session), retry_s=delay, reason=str(exc),
                      outcome="request_failed" if exc.response_known else "receipt_unknown",
                      elapsed_ms=round((time.monotonic() - started) * 1000))
                retry_at = time.monotonic() + delay
                delay = min(2 * delay, _RETRY_MAX_S)
            except (OSError, ValueError, TypeError) as exc:
                self._pause(exc, phase=phase, **fields)
                break

    def stop(self) -> None:
        """拒绝新批次和迟到提交，唤醒空闲或退避中的线程。"""
        with self._lock:
            self._stopping.set()
            self._drop_remember_pending("stopping")
            self._wake.set()

    def close(self) -> None:
        self.stop()
        if self._thread.ident is not None:
            self._thread.join(timeout=1)
