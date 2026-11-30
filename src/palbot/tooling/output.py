"""管理工作区临时文件和可分段读取的长工具输出。"""

from __future__ import annotations

import logging
import os
import re
import stat
import tempfile
import time
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import BinaryIO

logger = logging.getLogger(__name__)
MAX_OUTPUT_CHARS = 10_000
MAX_OUTPUT_PREVIEW_CHARS = 1_000
_SECONDS_PER_DAY = 24 * 60 * 60
RESULT_RETENTION_SECONDS = 30 * _SECONDS_PER_DAY
RESULT_DIR = Path(".palbot/tool-results")
TMP_DIR = Path(".palbot/tmp")


def result_retention_days() -> str:
    """按清理使用的保留期生成提示里的天数。"""
    return f"{RESULT_RETENTION_SECONDS / _SECONDS_PER_DAY:.6g}"


def _protected(path: Path, retained: Collection[Path]) -> bool:
    return any(path.is_relative_to(root) for root in retained)


def clean_tool_results(workspace: Path, *, retained: Collection[Path] = ()) -> None:
    """尽力清理过期结果，失败时仍允许启动和交付工具结果。"""
    directory = workspace / RESULT_DIR
    cutoff = time.time() - RESULT_RETENTION_SECONDS
    with suppress(OSError, RuntimeError):
        if directory.resolve() != directory or not directory.is_dir():
            return
        for path in directory.glob("*.txt"):
            with suppress(OSError):
                if (not _protected(path, retained) and not path.is_symlink() and path.is_file()
                        and path.stat().st_mtime < cutoff):
                    path.unlink()


def ensure_palbot_dir(workspace: Path) -> Path:
    """创建工作区 .palbot，保留已有的 Git 忽略文件。"""
    directory = workspace / ".palbot"
    directory.mkdir(mode=0o700, exist_ok=True)
    try:
        with (directory / ".gitignore").open("x", encoding="utf-8") as ignore:
            ignore.write("*\n")
    except FileExistsError:
        pass
    return directory


def ensure_tmp_dir(workspace: Path) -> Path:
    """创建工作区临时目录，避免通过链接写入其它位置。"""
    workspace = workspace.resolve()
    directory = workspace / TMP_DIR
    if directory.is_symlink() or directory.parent.is_symlink():
        raise OSError("临时目录不能经过符号链接")
    if not directory.resolve().is_relative_to(workspace):
        raise OSError("临时目录必须位于工作区内")
    ensure_palbot_dir(workspace)
    directory.mkdir(mode=0o700, exist_ok=True)
    return directory


def prepare_tmp_dir(workspace: Path, *, retained: Collection[Path] = ()) -> None:
    """启动时准备临时目录并递归清理过期普通文件。"""
    try:
        directory = ensure_tmp_dir(workspace)
    except (OSError, RuntimeError):
        from palbot.logs import event

        event(logger, "tmp.prepare_failed", level=logging.WARNING, workspace=str(workspace),
              exc_info=True)
        return
    cutoff = time.time() - RESULT_RETENTION_SECONDS
    with suppress(OSError):
        for root, dirs, files in os.walk(directory, followlinks=False):
            dirs[:] = [name for name in dirs if not _protected(Path(root) / name, retained)]
            for name in files:
                path = Path(root) / name
                with suppress(OSError):
                    info = path.lstat()
                    if (not _protected(path, retained) and stat.S_ISREG(info.st_mode)
                            and info.st_mtime < cutoff):
                        path.unlink()


def _save(workspace: Path, text: str, call_id: str, retained: Collection[Path]) -> Path:
    directory = workspace / RESULT_DIR
    if directory.resolve() != directory:
        raise OSError("输出目录不能是符号链接")
    ensure_palbot_dir(workspace)
    directory.mkdir(mode=0o700, exist_ok=True)
    clean_tool_results(workspace, retained=retained)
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


def deliver_tool_output(
    text: str, call_id: str, workspace: Path, *,
    retained_paths: Callable[[], Collection[Path]] | None = None,
    working_directory: Path | None = None,
) -> str:
    """用已经脱敏的文本生成一次预览，需要时同时保存全文。"""
    total = len(text)
    if total <= MAX_OUTPUT_CHARS:
        return text
    marker = f"\n...[中间省略 {{}} 字符，共 {total} 字符]...\n"
    marker_budget = len(marker.format(total))
    try:
        path = _save(workspace, text, call_id, retained_paths() if retained_paths else ())
        footer_template = (
            "\n完整输出（已隐藏密钥）保存在 {}，"
            "可用 read_file 的 offset/limit 分段读，或用 grep/rg 搜索。"
            f"保留 {result_retention_days()} 天。"
        )
        location = f"`{path}`"
        if working_directory is not None and working_directory != workspace:
            absolute = f"`{workspace / path}`"
            if len(footer_template.format(absolute)) + marker_budget < MAX_OUTPUT_PREVIEW_CHARS:
                location = absolute
            else:
                location += "（相对于任务材料目录 task_dir）"
        footer = footer_template.format(location)
    except (OSError, RuntimeError):
        footer = "\n全文未能保存。"
    budget = MAX_OUTPUT_PREVIEW_CHARS - len(footer)
    # 先按总长度预留省略数字的位数，再用实际省略量核算正文空间。
    available = budget - len(marker.format(total - (budget - marker_budget)))
    head = available // 5
    tail = available - head
    return text[:head] + marker.format(total - available) + text[total - tail:] + footer


@contextmanager
def read_regular(path: Path) -> Iterator[BinaryIO]:
    """逐层打开规范路径，避免目录在校验后被替换为符号链接。"""
    if not path.is_absolute() or ".." in path.parts:
        raise OSError("需要规范的绝对文件路径")
    folder_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor, folder_flags)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, folder_flags, dir_fd=fd)
            os.close(fd)
            fd = child
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(path.name, flags, dir_fd=fd), "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise OSError("需要普通文件，且不能是硬链接")
            yield file
    finally:
        os.close(fd)
