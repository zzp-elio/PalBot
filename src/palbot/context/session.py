"""会话历史持久化：追加写 JSONL、启动时加载并修复未配对工具调用。"""

import fcntl
import json
import logging
import os
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from palbot.logs import event, format_tool_args, redact_log_text
from palbot.tooling.output import read_regular

logger = logging.getLogger(__name__)

_WORKER_HISTORY_BYTES = 64 * 1024
_WORKER_HISTORY_SCAN_BYTES = 256 * 1024
_WORKER_HISTORY_PAGE = 20
_WORKER_HISTORY_ITEM_CHARS = 400
_MAINTENANCE_TYPES = ("response_boundary", "compaction")


def session_extent(path: Path) -> tuple[tuple[int, int] | None, int]:
    """返回正常日志文件的身份和长度，供已完成耐久写入的调用方定位 EOF。"""
    try:
        info = path.stat()
    except FileNotFoundError:
        return None, 0
    if not stat.S_ISREG(info.st_mode):
        raise SessionFormatError("会话源必须是普通文件")
    return (info.st_dev, info.st_ino), info.st_size


def read_session_range(
    path: Path, start: int, end: int, identity: tuple[int, int],
) -> Iterator[tuple[int, dict]]:
    """读取已确认耐久的字节区间，返回行末位置与原信封。"""
    with read_regular(path) as stream:
        info = os.fstat(stream.fileno())
        if (info.st_dev, info.st_ino) != identity or not 0 <= start <= end <= info.st_size:
            raise SessionFormatError("会话源或同步范围已变化")
        for offset in (start, end):
            if offset:
                stream.seek(offset - 1)
                if stream.read(1) != b"\n":
                    raise SessionFormatError("同步位置未对齐完整行")
        stream.seek(start)
        remaining = end - start
        while remaining:
            raw = stream.readline(remaining)
            if not raw or not raw.endswith(b"\n"):
                raise SessionFormatError("同步区间包含不完整的日志记录")
            remaining -= len(raw)
            if not raw.strip():
                yield end - remaining, {}
                continue
            try:
                entry = json.loads(raw)
            except (ValueError, RecursionError):
                raise SessionFormatError("同步区间包含损坏的日志记录") from None
            if not isinstance(entry, dict) or not entry:
                raise SessionFormatError("同步区间包含未知的日志记录")
            yield end - remaining, entry


class SessionWriteError(OSError):
    """追加结果不确定，会话需要重新打开。"""


class SessionFormatError(ValueError):
    """完整的会话记录无效，保留原文件。"""


@dataclass(frozen=True)
class CompactionCheckpoint:
    """最新摘要及其引用的原始历史边界。"""

    boundary_id: str
    summary: str


@dataclass
class SessionMetadata:
    """原始历史之外的闭合边界、检查点和本代最近真实用量。"""

    boundaries: dict[str, int] = field(default_factory=dict)
    checkpoint: CompactionCheckpoint | None = None
    context_tokens: int | None = None

    def _check_boundary(self, identity: str, item_count: int) -> None:
        if (not isinstance(identity, str) or not identity or identity in self.boundaries
                or item_count <= next(reversed(self.boundaries.values()), 0)):
            raise SessionFormatError("会话响应边界无效或重复")

    def _record_boundary(
        self, identity: str, item_count: int, input_tokens: int | None, output_tokens: int | None,
    ) -> None:
        self.boundaries[identity] = item_count
        if input_tokens is not None and output_tokens is not None:
            self.context_tokens = input_tokens + output_tokens

    def _check_checkpoint(self, boundary_id: str, summary: str) -> None:
        if (not isinstance(boundary_id, str) or boundary_id not in self.boundaries
                or not isinstance(summary, str) or not summary.strip()):
            raise SessionFormatError("会话压缩记录缺少有效边界或摘要")
        if (self.checkpoint is not None
                and self.boundaries[boundary_id] <= self.boundaries[self.checkpoint.boundary_id]):
            raise SessionFormatError("会话压缩边界未向前推进")

    def _record_checkpoint(self, boundary_id: str, summary: str) -> None:
        self.checkpoint = CompactionCheckpoint(boundary_id, summary)
        self.context_tokens = None


@dataclass
class LoadedSession:
    """完整原始历史与分开的维护数据。"""

    history: list[dict] = field(default_factory=list)
    metadata: SessionMetadata = field(default_factory=SessionMetadata)


def parse_recorded_at(value: object) -> datetime | None:
    """解析会话信封里的 ISO 时间。"""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def repair_unpaired_calls(
    history: list[dict], output: str = "程序异常退出，工具结果缺失"
) -> list[dict]:
    """找出没有对应 output 的 function_call，生成中断 output 追加到 history 末尾并返回。"""
    output_call_ids = {
        item["call_id"]
        for item in history
        if item.get("type") == "function_call_output" and "call_id" in item
    }
    repaired: list[dict] = []
    for item in history:
        if item.get("type") == "function_call":
            call_id = item.get("call_id")
            if call_id and call_id not in output_call_ids:
                output_call_ids.add(call_id)
                new_item = {
                    "type": "function_call_output",
                    "call_id": call_id,
                    "output": output,
                }
                repaired.append(new_item)
    history.extend(repaired)
    return repaired


def append_items(path: Path, items: list[dict], *, durable: bool = False) -> None:
    """追加写入若干 history 项到 JSONL 文件，每项附带当前时间戳。"""
    if not items:
        return
    if durable:
        with _durable_append(path) as file:
            _write_items(file, items)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        _write_items(file, items)


def _timestamp() -> str:
    return datetime.now().astimezone().isoformat()


def _item_content(item: dict) -> dict:
    return {key: value for key, value in item.items() if key != "recorded_at"}


def _write_bytes(file: BinaryIO, raw: bytes) -> None:
    if file.write(raw) != len(raw):
        raise OSError("会话记录写入不完整")


def _write_entry(file: BinaryIO, entry: dict) -> None:
    _write_bytes(file, (json.dumps(entry, ensure_ascii=False) + "\n").encode())


def _write_items(file: BinaryIO, items: list[dict]) -> None:
    for item in items:
        ts = _timestamp()
        _write_entry(file, {"type": "item", "ts": ts, "item": _item_content(item)})
        item["recorded_at"] = ts


def sync_directory(path: Path) -> None:
    """同步目录项，保证新写入的文件名也能在恢复时找到。"""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _durable_entries(file: BinaryIO) -> Iterator[dict]:
    """在调用方的写锁内识别完整记录，修复仅可能在末尾的不完整行。"""
    while line := file.readline():
        terminated = line.endswith(b"\n")
        if not line.strip():
            if not terminated:
                file.truncate(file.tell() - len(line))
            continue
        try:
            entry = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
            if not terminated:
                file.truncate(file.tell() - len(line))
                return
            raise SessionFormatError("会话包含损坏的完整行，保留现场待核对") from exc
        if not isinstance(entry, dict) or (
            entry.get("type") == "item" and not isinstance(entry.get("item"), dict)
        ):
            raise SessionFormatError("会话包含无法识别的完整行，保留现场待核对")
        yield entry
        if not terminated:
            # 旧文件可能最后一条完整但没有换行，保留记录并补好分隔。
            _write_bytes(file, b"\n")
            return


def _repair_tail(file: BinaryIO) -> None:
    """正常追加仅读末字节；缺换行时才定位最后一行。"""
    end = file.seek(0, os.SEEK_END)
    if not end:
        return
    file.seek(end - 1)
    if file.read(1) == b"\n":
        return
    position = end
    while position:
        start = max(0, position - 4096)
        file.seek(start)
        newline = file.read(position - start).rfind(b"\n")
        if newline != -1:
            position = start + newline + 1
            break
        position = start
    file.seek(position)
    for _ in _durable_entries(file):
        pass
    file.seek(0, os.SEEK_END)


@contextmanager
def _durable_append(path: Path, *, scan: bool = False) -> Iterator[BinaryIO]:
    """同一锁保护尾部修复、追加和同步；去重入口保留原有顺序扫描。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        new_file = not path.exists()
        with path.open("a+b") as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            if scan:
                file.seek(0)
            else:
                _repair_tail(file)
            yield file
            file.flush()
            os.fsync(file.fileno())
            if new_file or scan:
                sync_directory(path.parent)
    except OSError as exc:
        raise SessionWriteError(f"会话日志追加或同步失败：{exc}") from exc


def append_durable_item(path: Path, item: dict) -> None:
    """持有独占写锁修复未完成尾行、按本地 ID 去重并同步文件。"""
    identity = item["message_id"]
    if not isinstance(identity, str) or not identity:
        raise ValueError("耐久会话项需要稳定的 message_id")
    content = _item_content(item)
    found = False
    with _durable_append(path, scan=True) as file:
        for entry in _durable_entries(file):
            if entry.get("type") in _MAINTENANCE_TYPES:
                continue
            existing = entry.get("item") if entry.get("type") == "item" else entry
            if existing.get("message_id") == identity:
                if _item_content(existing) != content or found:
                    raise SessionFormatError("会话中的 message_id 重复或内容冲突")
                found = True
                item["recorded_at"] = entry.get("ts")
        if not found:
            _write_items(file, [item])


def _validate_usage(value: int | None) -> None:
    if value is not None and (type(value) is not int or value < 0):
        raise SessionFormatError("会话响应记录的用量无效")


def append_response_boundary(
    path: Path, metadata: SessionMetadata, item_count: int,
    input_tokens: int | None, output_tokens: int | None,
) -> None:
    """在普通响应及全部工具结果耐久后，记录原始位置和实际用量。"""
    identity = f"b-{uuid4().hex}"
    metadata._check_boundary(identity, item_count)
    _validate_usage(input_tokens)
    _validate_usage(output_tokens)
    with _durable_append(path) as file:
        _write_entry(file, {
            "type": "response_boundary", "version": 1, "ts": _timestamp(),
            "boundary_id": identity, "input_tokens": input_tokens, "output_tokens": output_tokens,
        })
    metadata._record_boundary(identity, item_count, input_tokens, output_tokens)


def append_compaction(
    path: Path, metadata: SessionMetadata, boundary_id: str, summary: str,
) -> None:
    """仅在检查点耐久后更新当前摘要和用量。"""
    metadata._check_checkpoint(boundary_id, summary)
    with _durable_append(path) as file:
        _write_entry(file, {
            "type": "compaction", "version": 1, "ts": _timestamp(),
            "first_kept_after_boundary": boundary_id, "summary": summary,
        })
    metadata._record_checkpoint(boundary_id, summary)


def _load_maintenance(entry: dict, loaded: LoadedSession) -> None:
    timestamp = parse_recorded_at(entry.get("ts"))
    if type(entry.get("version")) is not int or entry["version"] != 1 or (
        timestamp is None or timestamp.tzinfo is None
    ):
        raise SessionFormatError("会话维护记录的版本或时间无效")
    metadata = loaded.metadata
    if entry["type"] == "response_boundary":
        identity = entry.get("boundary_id")
        item_count = len(loaded.history)
        input_tokens = entry.get("input_tokens")
        output_tokens = entry.get("output_tokens")
        metadata._check_boundary(identity, item_count)
        _validate_usage(input_tokens)
        _validate_usage(output_tokens)
        metadata._record_boundary(identity, item_count, input_tokens, output_tokens)
    else:
        boundary_id = entry.get("first_kept_after_boundary")
        summary = entry.get("summary")
        metadata._check_checkpoint(boundary_id, summary)
        metadata._record_checkpoint(boundary_id, summary)


def _history_item(entry: object) -> dict | None:
    """识别带信封和旧版直接写入的会话项。"""
    if not isinstance(entry, dict):
        return None
    entry_type = entry.get("type")
    if entry_type == "item":
        item = entry.get("item")
        ts = entry.get("ts")
    elif entry_type in _MAINTENANCE_TYPES:
        return None
    elif "role" in entry or entry_type in (
        "message", "input_audio", "audio", "reasoning", "reasoning_stale",
        "function_call", "function_call_output",
    ):
        item, ts = entry, None
    else:
        return None
    if not isinstance(item, dict):
        return None
    item.pop("recorded_at", None)
    if parse_recorded_at(ts) is not None:
        item["recorded_at"] = ts
    return item


def _public_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(
        part["text"] for part in content
        if isinstance(part, dict) and part.get("type") in ("input_text", "output_text", "text")
        and isinstance(part.get("text"), str)
    )


def _public_history_line(item: dict, redact: Callable[[str], str]) -> str | None:
    kind, role = item.get("type"), item.get("role")
    call_id = item.get("call_id")
    tag = f" [{call_id}]" if isinstance(call_id, str) else ""
    if kind == "function_call":
        name = item.get("name")
        if not isinstance(name, str):
            return None
        try:
            arguments = json.loads(item.get("arguments", "{}"))
        except (ValueError, TypeError, RecursionError):
            arguments = None
        # Worker 工具的公开参数都是标量，不转发未知的嵌套对象或模型扩展字段。
        args = {
            key: redact(value) if isinstance(value, str) else value
            for key, value in arguments.items()
            if key not in ("reasoning", "encrypted_content")
            and type(value) in (str, int, float, bool, type(None))
        } if isinstance(arguments, dict) else {}
        line = f"工具调用{tag} {name} {format_tool_args(args)}"
    elif kind == "function_call_output":
        if not (text := _public_text(item.get("output"))):
            return None
        line = f"工具结果{tag} {text}"
    elif kind in (None, "message") and role in ("user", "assistant"):
        if not (text := _public_text(item.get("content"))):
            return None
        label = "输入" if role == "user" else "Worker"
        line = f"{label} {text}"
    else:
        return None
    if timestamp := item.get("recorded_at"):
        line = f"{timestamp} {line}"
    clean = redact_log_text(redact(line)).encode("utf-8", errors="replace").decode("utf-8")
    limit = _WORKER_HISTORY_ITEM_CHARS
    return clean if len(clean) <= limit else clean[:limit - 1] + "…"


def read_worker_history(
    path: Path, offset: int, limit: int, *, redact: Callable[[str], str],
) -> str:
    """读取现有会话的有界公开尾段，页内按记录顺序展示。"""
    try:
        with read_regular(path) as file:
            size = os.fstat(file.fileno()).st_size
            start = max(0, size - _WORKER_HISTORY_SCAN_BYTES)
            if start:
                start += 1
            file.seek(max(0, start - 1))
            last = file.read(size - start + bool(start))
    except FileNotFoundError:
        return "Worker 会话尚未创建或已不可用。"
    except OSError:
        return "Worker 会话不可读取，需要由后台提供的普通会话文件。"

    lines = last.split(b"\n")
    remaining = _WORKER_HISTORY_BYTES - len(lines.pop())
    if start:
        # 前置一字节只用于识别左侧边界，第一段从不当作完整记录解析。
        lines = lines[1:]
    public = []
    for raw in reversed(lines):
        try:
            entry = json.loads(raw)
        except (ValueError, RecursionError):
            entry = None
        if isinstance(entry, dict) and entry.get("type") in _MAINTENANCE_TYPES:
            continue
        remaining -= len(raw) + 1
        if remaining < 0:
            break
        try:
            item = _history_item(entry)
            line = _public_history_line(item, redact) if item is not None else None
        except (ValueError, RecursionError):
            continue
        if line is not None:
            public.append(line)

    count = min(limit, _WORKER_HISTORY_PAGE)
    page = public[offset - 1:offset - 1 + count]
    if not page:
        return "此会话尾段没有可显示的公开记录。"
    heading = "Worker 公开会话尾段（此页按记录先后排列，可能跨班次）"
    if offset - 1 + len(page) < len(public):
        heading += f"\n可用 offset={offset + len(page)} 查看窗口内更早的公开记录。"
    return "\n".join([heading, *reversed(page)])


@dataclass(frozen=True)
class ReadonlyHistory:
    """只读视图的记录与可见诊断。"""

    items: tuple[dict, ...] = ()
    bad_lines: int = 0
    partial_tail: bool = False
    missing: bool = False
    error: str | None = None


def read_history_readonly(path: Path) -> ReadonlyHistory:
    """只看打开时已有且以换行结束的记录，不抢写锁或改动文件。"""
    history = []
    bad_lines = 0
    partial_tail = False
    try:
        # 路径误指向 FIFO 时也不等待写端。允许配置指向正常的会话文件链接。
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except FileNotFoundError:
        return ReadonlyHistory(missing=True)
    except (OSError, ValueError) as exc:
        return ReadonlyHistory(error=f"无法读取历史：{exc}")
    try:
        with os.fdopen(fd, "rb", closefd=False) as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                return ReadonlyHistory(error="无法读取历史：需要普通 JSONL 文件")
            remaining = info.st_size
            while remaining and (raw := stream.readline(remaining)):
                remaining -= len(raw)
                if not raw.endswith(b"\n"):
                    partial_tail = True
                    break
                if not raw.strip():
                    continue
                try:
                    entry = json.loads(raw)
                except (ValueError, RecursionError):
                    entry = None
                if isinstance(entry, dict) and entry.get("type") in _MAINTENANCE_TYPES:
                    continue
                item = _history_item(entry)
                if item is None or (item.get("input_source") == "task_notification"
                                    and not isinstance(item.get("content"), str)):
                    bad_lines += 1
                else:
                    history.append(item)
    except OSError as exc:
        return ReadonlyHistory(error=f"无法读取历史：{exc}")
    finally:
        os.close(fd)
    return ReadonlyHistory(tuple(history), bad_lines, partial_tail)


def load_session(path: Path) -> LoadedSession:
    """持锁恢复耐久日志，边界使用修复前的原文位置。"""
    loaded = LoadedSession()
    try:
        file = path.open("r+b")
    except FileNotFoundError:
        event(logger, "session.repair", repaired_count=0)
        return loaded
    with file:
        fcntl.flock(file, fcntl.LOCK_EX)
        for entry in _durable_entries(file):
            if entry.get("type") in _MAINTENANCE_TYPES:
                _load_maintenance(entry, loaded)
            elif (item := _history_item(entry)) is not None:
                loaded.history.append(item)
        repaired = repair_unpaired_calls(loaded.history)
        file.seek(0, os.SEEK_END)
        _write_items(file, repaired)
        file.flush()
        os.fsync(file.fileno())
        sync_directory(path.parent)
    event(logger, "session.repair", repaired_count=len(repaired))
    return loaded


def load_history(path: Path, *, durable: bool = False) -> list[dict]:
    """保留旧调用方原始历史列表接口。"""
    if durable:
        return load_session(path).history
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = []
    history = []
    for line in lines:
        try:
            item = _history_item(json.loads(line))
        except json.JSONDecodeError:
            continue
        if item is not None:
            history.append(item)
    repaired = repair_unpaired_calls(history)
    append_items(path, repaired)
    event(logger, "session.repair", repaired_count=len(repaired))
    return history
