"""首次受理时准备任务目录和秘书给出的正文。"""

import os
from pathlib import Path
from shutil import rmtree

from palbot.session import sync_directory


def create_task_directory(
    task_dir: Path, title: str, description: str, message: str, *,
    initialize: bool, agents_md: str | None, progress_md: str | None,
) -> None:
    """独占创建材料目录，只有新分配的环境才写初始文档。"""
    root = task_dir.parent
    if root.resolve() != root:
        raise OSError("任务根目录已重定向")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    task_dir.mkdir(mode=0o700)
    try:
        if initialize:
            cards = task_dir / "docs" / "tasks"
            cards.mkdir(mode=0o700, parents=True)
            first_goal = message.strip().split("\n", 1)[0][:160]
            documents = {
                task_dir / "AGENTS.md": (
                    f"# 工作约定\n\n{title}\n\n{description}\n" if agents_md is None else agents_md
                ),
                task_dir / "PROGRESS.md": (
                    f"# 初始进度\n\n首轮目标\n{first_goal}\n"
                    if progress_md is None else progress_md
                ),
                cards / "task-001.md": message,
            }
            for path, text in documents.items():
                with path.open("x", encoding="utf-8", newline="") as stream:
                    stream.write(text)
                    stream.flush()
                    os.fsync(stream.fileno())
            for directory in (cards, cards.parent, task_dir):
                sync_directory(directory)
        sync_directory(root)
        sync_directory(root.parent)
    except (OSError, UnicodeError):
        # 这里只清理本次独占创建且从未入队的目录。
        rmtree(task_dir, ignore_errors=True)
        raise
