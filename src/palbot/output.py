"""把超限的工具输出保存为可分段读取的工作区文件。"""

from __future__ import annotations

import os
import re
import tempfile
import time
from contextlib import suppress
from pathlib import Path

MAX_OUTPUT_CHARS = 10_000
_SECONDS_PER_DAY = 24 * 60 * 60
RESULT_RETENTION_SECONDS = 30 * _SECONDS_PER_DAY
RESULT_DIR = Path(".palbot/tool-results")


def result_retention_days() -> str:
    """按清理使用的保留期生成提示里的天数。"""
    return f"{RESULT_RETENTION_SECONDS / _SECONDS_PER_DAY:.6g}"


def clean_tool_results(workspace: Path) -> None:
    """尽力清理过期结果，失败时仍允许启动和交付工具结果。"""
    directory = workspace / RESULT_DIR
    cutoff = time.time() - RESULT_RETENTION_SECONDS
    with suppress(OSError, RuntimeError):
        if directory.resolve() != directory or not directory.is_dir():
            return
        for path in directory.glob("*.txt"):
            with suppress(OSError):
                if not path.is_symlink() and path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink()


def _save(workspace: Path, text: str, call_id: str) -> Path:
    directory = workspace / RESULT_DIR
    if directory.resolve() != directory:
        raise OSError("输出目录不能是符号链接")
    directory.parent.mkdir(mode=0o700, exist_ok=True)
    try:
        with (directory.parent / ".gitignore").open("x", encoding="utf-8") as ignore:
            ignore.write("*\n")
    except FileExistsError:
        pass
    directory.mkdir(mode=0o700, exist_ok=True)
    clean_tool_results(workspace)
    name = re.sub(r"[^A-Za-z0-9_-]", "_", call_id)[:64] or "tool"
    fd, filename = tempfile.mkstemp(
        prefix=f"{time.time_ns()}-{name}-", suffix=".txt", dir=directory,
    )
    path = Path(filename)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
    except OSError:
        with suppress(OSError):
            path.unlink()
        raise
    return path.relative_to(workspace)


def deliver_tool_output(text: str, call_id: str, workspace: Path) -> str:
    """用已经脱敏的文本生成一次预览，需要时同时保存全文。"""
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    try:
        path = _save(workspace, text, call_id)
        footer = (
            f"\n完整输出（已隐藏密钥）保存在 `{path}`，"
            "可用 read_file 的 offset/limit 分段读，或用 grep/rg 搜索。"
            f"保留 {result_retention_days()} 天。"
        )
    except (OSError, RuntimeError):
        footer = "\n全文未能保存。"
    # 用总长度预留提示空间，实际省略量的位数不会更长。
    marker = "\n...[中间省略 {} 字符，共 " + str(len(text)) + " 字符]...\n"
    available = MAX_OUTPUT_CHARS - len(footer) - len(marker.format(len(text)))
    head = available * 4 // 10
    tail = available - head
    return text[:head] + marker.format(len(text) - available) + text[-tail:] + footer
