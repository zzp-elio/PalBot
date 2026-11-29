"""秘书可读的有界现场和独立的受管 Shell 输出预览。"""

from __future__ import annotations

import json
import os
import time
from collections import deque
from copy import deepcopy
from pathlib import Path
from threading import Lock
from typing import Any

from palbot.logs import redact_log_text
from palbot.tasks.task_store import TaskStoreError
from palbot.tooling.output import read_regular
from palbot.tooling.tools import _redact_shell_values

PREVIEW_BYTES = 4096
TAIL_LINES = 10


def clip_utf8(text: str, limit: int, *, tail: bool = False) -> str:
    """缩短时计入省略符，边界处舍掉不完整的 UTF-8 字符。"""
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= limit:
        return raw.decode("utf-8")
    size = limit - len("…".encode())
    if size <= 0:
        return ""
    if tail:
        return "…" + raw[-size:].decode("utf-8", errors="ignore")
    return raw[:size].decode("utf-8", errors="ignore") + "…"


def preview(text: str, secrets: dict[str, str], limit: int = 512) -> str:
    """沿用日志的模式和 Shell 的已知值脱敏，再限制预览字节。"""
    return clip_utf8(redact_log_text(_redact_shell_values(text, secrets)), limit)


def job_tail(
    path: Path, secrets: dict[str, str], *, expected: tuple[int, int] | None = None,
) -> str | None:
    """仅从已经核过归属的普通文件读尾部，最多 12 KiB 原始字节。"""
    if any(len(value.encode(errors="replace")) > PREVIEW_BYTES for value in secrets):
        return None
    window = 3 * PREVIEW_BYTES
    try:
        with read_regular(path) as file:
            info = os.fstat(file.fileno())
            if expected is not None and (info.st_dev, info.st_ino) != expected:
                return None
            start = max(0, info.st_size - window)
            file.seek(start)
            raw = file.read(window)
    except (OSError, TaskStoreError):
        return None
    text = raw.decode("utf-8", errors="ignore")
    if start:
        # 左边界可能切进已知密钥。去掉可识别的尾段，再做常规脱敏。
        drop = max(
            (len(value) - i for value in secrets for i in range(1, len(value))
             if text.startswith(value[i:])), default=0,
        )
        text = text[drop:]
    partial = max(
        (i for value in secrets for i in range(4, len(value)) if text.endswith(value[:i])),
        default=0,
    )
    if partial:
        text = text[:-partial] + "[已隐藏:凭证]"
    clean = redact_log_text(_redact_shell_values(text, secrets))
    lines = clean.splitlines()
    shown = "\n".join(lines[-TAIL_LINES:])
    if (start or len(lines) > TAIL_LINES) and len(shown.encode("utf-8")) <= PREVIEW_BYTES - 3:
        shown = "…" + shown
    return clip_utf8(shown, PREVIEW_BYTES, tail=True)


class WorkerProgress:
    """每个监督席位一份；锁内只更新字段、拷贝有界数据。"""

    def __init__(self) -> None:
        self._lock = Lock()
        self._values: dict[str, Any] = {}
        self._recent: deque[dict[str, Any]] = deque(maxlen=20)
        self.secrets: dict[str, str] = {}

    def start(
        self, task_id: str, sub_id: str, run_id: str,
        checkpoint_id: str | None, secrets: dict[str, str],
    ) -> None:
        now = time.time()
        with self._lock:
            self.secrets = secrets
            self._values = {
                "task_id": task_id, "sub_id": sub_id, "run_id": run_id,
                "stage": "starting", "last_activity": now, "activity": "starting",
                "step_started_at": now, "rounds": 0, "last_checkpoint_id": checkpoint_id,
                "stop_requested": False,
            }
            self._recent.clear()

    def snapshot(self, *, include_recent: bool = False) -> dict[str, Any]:
        with self._lock:
            snapshot = deepcopy(self._values)
            if not snapshot:
                return snapshot
            recent = [dict(entry) for entry in list(self._recent)[-20 if include_recent else -8:]]
        while len(json.dumps(recent, ensure_ascii=False).encode("utf-8")) > PREVIEW_BYTES:
            recent.pop(0)
        snapshot.update(running_jobs=[], recent_exchange=recent)
        return snapshot

    def update(self, **fields: Any) -> None:
        with self._lock:
            self._values.update(fields)

    def stage(self, stage: str, label: str | None = None, **fields: Any) -> None:
        now = time.time()
        with self._lock:
            self._values.update(stage=stage, label=label, step_started_at=now,
                                last_activity=now, activity=stage, **fields)

    def activity(self, reason: str) -> None:
        with self._lock:
            self._values.update(last_activity=time.time(), activity=reason)

    def add_exchange(self, source: str, text: str) -> None:
        with self._lock:
            self._recent.append({"round": self._values["rounds"], "source": source,
                                 "text": text, "time": time.time()})

    def next_round(self, rounds: int) -> None:
        now = time.time()
        with self._lock:
            self._values.update(stage="request", label=None, rounds=rounds, call_id=None,
                                step_started_at=now, last_activity=now, activity="request")
