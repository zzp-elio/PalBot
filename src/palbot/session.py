"""会话历史持久化：追加写 JSONL、启动时加载并修复未配对工具调用。"""

import fcntl
import json
import logging
import os
import stat
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

from palbot.logs import event, format_tool_args, redact_log_text
from palbot.output import read_regular

logger = logging.getLogger(__name__)

_WORKER_HISTORY_BYTES = 64 * 1024
_WORKER_HISTORY_PAGE = 20
_WORKER_HISTORY_ITEM_CHARS = 400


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
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = durable and not path.exists()
    with path.open("a", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        for item in items:
            ts = datetime.now().astimezone().isoformat()
            entry = {
                "type": "item",
                "ts": ts,
                "item": {key: value for key, value in item.items() if key != "recorded_at"},
            }
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            item["recorded_at"] = ts
        f.flush()
        if durable:
            os.fsync(f.fileno())
            if new_file:
                sync_directory(path.parent)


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
        if not line.strip():
            continue
        terminated = line.endswith(b"\n")
        try:
            entry = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            if not terminated:
                file.truncate(file.tell() - len(line))
                return
            raise ValueError("会话包含损坏的完整行，保留现场待核对") from exc
        if not isinstance(entry, dict) or (
            entry.get("type") == "item" and not isinstance(entry.get("item"), dict)
        ):
            raise ValueError("会话包含无法识别的完整行，保留现场待核对")
        yield entry
        if not terminated:
            # 旧文件可能最后一条完整但没有换行，保留记录并补好分隔。
            file.write(b"\n")
            return


def append_durable_item(path: Path, item: dict) -> None:
    """持有独占写锁修复未完成尾行、按本地 ID 去重并同步文件。"""
    identity = item["message_id"]
    if not isinstance(identity, str) or not identity:
        raise ValueError("耐久会话项需要稳定的 message_id")
    content = {key: value for key, value in item.items() if key != "recorded_at"}
    path.parent.mkdir(parents=True, exist_ok=True)
    found = False
    with path.open("a+b") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        for entry in _durable_entries(f):
            existing = entry.get("item") if entry.get("type") == "item" else entry
            if existing.get("message_id") == identity:
                existing = {key: value for key, value in existing.items() if key != "recorded_at"}
                if existing != content or found:
                    raise ValueError("会话中的 message_id 重复或内容冲突")
                found = True
                item["recorded_at"] = entry.get("ts")
        if not found:
            ts = datetime.now().astimezone().isoformat()
            entry = {"type": "item", "ts": ts, "item": content}
            f.write((json.dumps(entry, ensure_ascii=False) + "\n").encode())
            item["recorded_at"] = ts
        # 重试看到同一条记录时也要同步，它可能在上次 fsync 前被进程终止。
        f.flush()
        os.fsync(f.fileno())
        sync_directory(path.parent)


def _history_item(entry: object) -> dict | None:
    """识别带信封和旧版直接写入的会话项。"""
    if not isinstance(entry, dict):
        return None
    entry_type = entry.get("type")
    if entry_type == "item":
        item = entry.get("item")
        ts = entry.get("ts")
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
            start = max(0, size - _WORKER_HISTORY_BYTES)
            file.seek(max(0, start - 1))
            last = file.read(size - start + bool(start))
    except FileNotFoundError:
        return "Worker 会话尚未创建或已不可用。"
    except OSError:
        return "Worker 会话不可读取，需要由后台提供的普通会话文件。"

    lines = last.split(b"\n")[:-1]
    if start:
        # 前置一字节只用于识别左侧边界，第一段从不当作完整记录解析。
        lines = lines[1:]
    public = []
    for raw in lines:
        try:
            item = _history_item(json.loads(raw))
            line = _public_history_line(item, redact) if item is not None else None
        except (ValueError, RecursionError):
            continue
        if line is not None:
            public.append(line)

    count = min(limit, _WORKER_HISTORY_PAGE)
    page = public[::-1][offset - 1:offset - 1 + count]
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
                    item = _history_item(json.loads(raw.decode("utf-8")))
                except (ValueError, RecursionError):
                    item = None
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


def load_history(path: Path, *, durable: bool = False) -> list[dict]:
    """从 JSONL 读入新旧历史项，恢复记录时间并修复未配对工具调用。"""
    if not path.exists():
        event(logger, "session.repair", repaired_count=0)
        return []
    if durable:
        with path.open("r+b") as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            history = [item for entry in _durable_entries(file)
                       if (item := _history_item(entry)) is not None]
            file.flush()
            os.fsync(file.fileno())
    else:
        history = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = _history_item(json.loads(line))
            except json.JSONDecodeError:
                continue
            if item is not None:
                history.append(item)
    repaired = repair_unpaired_calls(history)
    if repaired:
        append_items(path, repaired, durable=durable)
    event(logger, "session.repair", repaired_count=len(repaired))
    return history
