"""首次受理时准备任务目录和秘书给出的正文。"""

import os
from pathlib import Path
from shutil import rmtree

from palbot.context.session import sync_directory

INITIAL_DOCUMENTS = (
    ("agents_md", "agents_path", "AGENTS.md", "工作约定"),
    ("progress_md", "progress_path", "PROGRESS.md", "初始进度"),
    ("task_md", "first_task_path", "docs/tasks/task-001.md", "首卡"),
)


def create_task_directory(task_dir: Path, *, documents: dict[str, str]) -> None:
    """独占创建材料目录，只有新分配的环境才写初始文档。"""
    root = task_dir.parent
    if root.resolve() != root:
        raise OSError("任务根目录已重定向")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    task_dir.mkdir(mode=0o700)
    try:
        if documents:
            cards = task_dir / "docs" / "tasks"
            cards.mkdir(mode=0o700, parents=True)
            for field, _, relative, _ in INITIAL_DOCUMENTS:
                with (task_dir / relative).open("x", encoding="utf-8", newline="") as stream:
                    stream.write(documents[field])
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
