"""执行端提供的 Worker 身份、路径范围和权限选择。"""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from palbot.security import ToolPolicyEvaluator

WORKER_FILE_TOOLS = frozenset(("read_file", "write_file", "edit_file"))
_SYSTEM_ENV = frozenset((
    "HOME", "PATH", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TERM",
))
_MODEL_ENV = frozenset(("PALBOT_API_KEY", "PALBOT_BASE_URL", "PALBOT_MODEL"))


def worker_environment(parent: Mapping[str, str], *, include_model: bool = False) -> dict[str, str]:
    """按白名单构造环境，Shell 默认不继承模型密钥。"""
    allowed = _SYSTEM_ENV | _MODEL_ENV if include_model else _SYSTEM_ENV
    return {name: parent[name] for name in allowed if name in parent}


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
    policy_revision: str
    repo_path: Path | None = None
    permission_mode: Literal["manual", "default", "turbo"] = "turbo"
    sandbox_terminal: bool = False
    attachment_paths: tuple[Path, ...] = ()
    protected_paths: tuple[Path, ...] = ()
    skills_dir: Path | None = None
    role: Literal["worker"] = "worker"
    inbox_v1: bool = False

    def __post_init__(self) -> None:
        if (
            self.role != "worker" or not all((self.task_id, self.sub_id, self.run_id,
                                              self.policy_revision))
            or self.permission_mode not in ("manual", "default", "turbo")
        ):
            raise ValueError("Worker 上下文缺少可信身份或权限策略")
        paths = (self.task_dir, *self.attachment_paths, *self.protected_paths)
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
class WorkerOperation:
    """审批与实际执行共用的规范化参数。"""

    tool: str
    params: str

    @classmethod
    def from_arguments(cls, tool: str, arguments: dict[str, Any]) -> "WorkerOperation":
        return cls(tool, json.dumps(arguments, sort_keys=True, ensure_ascii=False))

    @property
    def arguments(self) -> dict[str, Any]:
        return json.loads(self.params)


class WorkerApprovalPending(Exception):
    """本班须停止发起新操作，交给执行器收尾审批。"""

    def __init__(self, request_id: str) -> None:
        self.request_id = request_id
        super().__init__(f"操作需要单次审批，已保存请求 {request_id}。")


@dataclass(frozen=True)
class WorkerToolHooks:
    # 这些回调只由可信执行器提供，分别连接协调器和当前策略。
    report: Callable[[ToolContext, str, dict[str, Any]], dict[str, Any]] | None = None
    authorize: Callable[[ToolContext, str, WorkerOperation, bool], str | None] | None = None
    before_effect: Callable[[ToolContext, WorkerOperation], bool] | None = None
    current_context: Callable[[ToolContext], ToolContext] | None = None
    shell_rpc: Callable[[str, dict[str, Any], str], Any] | None = None
    check_work: Callable[[WorkerOperation], None] | None = None
