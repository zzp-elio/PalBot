"""执行端提供的可信身份、路径范围和权限选择。"""

import os
import stat
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from palbot.tooling.security import ToolPolicyEvaluator, is_sensitive_path

WORKER_FILE_TOOLS = frozenset(("read_file", "write_file", "edit_file"))
_SYSTEM_ENV = frozenset((
    "HOME", "PATH", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TERM",
))
_MODEL_ENV = frozenset(("PALBOT_API_KEY", "PALBOT_BASE_URL", "PALBOT_MODEL"))
_PRIVATE_BACKEND_PATHS = (
    "config.toml", "main.jsonl", "logs", "palbot.lock",
    "tasks-v1.sqlite", "tasks-v1.sqlite-wal", "tasks-v1.sqlite-shm",
    "tasks-v1.sqlite-journal", "tasks-v1.sqlite.backups",
)


def worker_environment(parent: Mapping[str, str], *, include_model: bool = False) -> dict[str, str]:
    """按白名单构造环境，Shell 默认不继承模型密钥。"""
    allowed = _SYSTEM_ENV | _MODEL_ENV if include_model else _SYSTEM_ENV
    return {name: parent[name] for name in allowed if name in parent}


@dataclass(frozen=True)
class TaskFileScope:
    """秘书材料和会话访问的可信范围，由后台协调器提供。"""

    task_root: Path
    is_registered: Callable[[Path], bool]
    protected_paths: tuple[Path, ...]
    history_root: Path
    is_registered_worker: Callable[[str], bool]

    def is_task_history(self, path: Path) -> bool:
        """仅识别 get_task 返回的同形绝对路径，不跟随别名。"""
        return (
            path.parent == self.history_root and path.suffix == ".jsonl"
            and self.is_registered_worker(path.stem)
        )

    def inspect(
        self, target: Path, resolved: Path, *, public_history: bool = False,
    ) -> tuple[bool, bool]:
        """返回是否明确拒绝和是否为已登记普通材料，原始路径和解析结果都须合规。"""
        private = Path.home() / ".palbot"
        protected = (*self.protected_paths, *(private / name for name in _PRIVATE_BACKEND_PATHS))
        if not public_history or target != resolved:
            protected += (self.history_root, private / "workers")
        original = Path(os.path.abspath(target))
        # 只在拒绝判定中忽略大小写，保护常见的大小写不敏感卷。
        boundaries = tuple(Path(str(p).casefold()) for path in protected
                           for p in (path.absolute(), path.resolve()))
        task_root = Path(str(self.task_root).casefold())
        for path in (original, resolved):
            folded = Path(str(path).casefold())
            if (is_sensitive_path(path) or any(part in (".git", ".ssh") for part in folded.parts)
                    or any(folded.is_relative_to(boundary) for boundary in boundaries)):
                return True, False
            if (folded.is_relative_to(task_root)
                    and ".palbot" in folded.relative_to(task_root).parts[1:]):
                return True, False
        if original.is_relative_to(self.task_root) and original != self.task_root:
            original_root = self.task_root / original.relative_to(self.task_root).parts[0]
            if not resolved.is_relative_to(original_root):
                return True, False
        if resolved == self.task_root or not resolved.is_relative_to(self.task_root):
            return False, False
        resolved_root = self.task_root / resolved.relative_to(self.task_root).parts[0]
        if not self.is_registered(resolved_root):
            return False, False
        try:
            entry = resolved.stat()
        except FileNotFoundError:
            return False, True
        if stat.S_ISDIR(entry.st_mode):
            return False, False
        ordinary = stat.S_ISREG(entry.st_mode) and entry.st_nlink == 1
        return not ordinary, ordinary


@dataclass(frozen=True)
class JobOwner:
    task_id: str
    sub_id: str
    run_id: str


@dataclass(frozen=True)
class ToolContext:
    """可信调用方设置；模型参数没有构造或替换上下文的入口。"""

    task_id: str
    sub_id: str
    run_id: str
    task_dir: Path
    repo_path: Path | None = None
    permission_mode: Literal["manual", "default", "turbo"] = "turbo"
    sandbox_terminal: bool = False
    protected_paths: tuple[Path, ...] = ()
    skills_dir: Path | None = None
    role: Literal["worker", "subagent"] = "worker"

    def __post_init__(self) -> None:
        if (
            self.role not in ("worker", "subagent")
            or not all((self.task_id, self.sub_id, self.run_id))
            or self.permission_mode not in ("manual", "default", "turbo")
        ):
            raise ValueError("Worker 上下文缺少可信身份或权限策略")
        paths = (self.task_dir, *self.protected_paths)
        paths += tuple(path for path in (self.repo_path, self.skills_dir) if path is not None)
        if not all(path.is_absolute() for path in paths):
            raise ValueError("Worker 路径须由后端提供绝对路径")

    @property
    def owner(self) -> JobOwner:
        return JobOwner(self.task_id, self.sub_id, self.run_id)

    @property
    def workspace(self) -> Path:
        return self.repo_path or self.task_dir

    @property
    def media_dir(self) -> Path:
        path = self.task_dir / ".palbot" / "media"
        if path.resolve() != path:
            raise PermissionError("权限拒绝：工人媒体目录已重定向")
        return path

    def evaluator(self) -> ToolPolicyEvaluator:
        """使用现有规则，Worker 不继承秘书的会话许可。"""
        return ToolPolicyEvaluator(mode=self.permission_mode, workspace=self.workspace)


@dataclass(frozen=True)
class WorkerToolHooks:
    shell_rpc: Callable[[str, dict[str, Any], str], Any] | None = None
    write_permit: Callable[[], None] | None = None
    spawn_subagent: Callable[[str], str] | None = None
    web_rpc: Callable[[str, dict[str, Any], str], Any] | None = None
    browser_rpc: Callable[[str, dict[str, Any], str], Any] | None = None
