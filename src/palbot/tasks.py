"""秘书任务工具的输入校验与任务账本协调。"""

from pathlib import Path
from typing import Any
from uuid import uuid4

from palbot.task_artifacts import TaskArtifacts
from palbot.task_messages import TaskMessages
from palbot.task_outbox import TaskOutbox
from palbot.task_store import TaskStore, TaskStoreError
from palbot.worker_approvals import WorkerApprovals

NOT_SCHEDULED = "已登记，本阶段尚未接通后台执行。"


class TaskCoordinator:
    def __init__(self, store: TaskStore, *, artifact_root: Path | None = None) -> None:
        self.store = store
        self.generation = uuid4().hex
        self.messages = TaskMessages(store)
        self.artifacts = TaskArtifacts(store, artifact_root)
        self.outbox = TaskOutbox(store)
        self.approvals = WorkerApprovals(store, self.generation)

    def delegate_task(
        self, *, session_path: Path | None, call_id: str, workspace: Path,
        title: str, goal: str, repo_path: str | None = None,
    ) -> dict[str, Any]:
        """为秘书登记一件新任务，保留固定负责人。"""
        if session_path is None or not call_id:
            raise TaskStoreError("缺少秘书会话或工具调用标识")
        if not isinstance(title, str) or not title.strip():
            raise TaskStoreError("title 必须是非空文字")
        if not isinstance(goal, str) or not goal.strip():
            raise TaskStoreError("goal 必须是非空文字")
        repo = None
        if repo_path is not None:
            if not isinstance(repo_path, str) or not repo_path.strip() or "\0" in repo_path:
                raise TaskStoreError("repo_path 必须是合法的目录路径")
            try:
                repo = workspace / Path(repo_path.strip()).expanduser()
            except RuntimeError as exc:
                raise TaskStoreError("无法解析 repo_path") from exc
        receipt = self.store.register_task(
            scope=str(session_path.resolve()), intent_id=call_id, generation=self.generation,
            title=title.strip(), goal=goal.strip(), repo_path=repo,
        )
        return {**receipt, "scheduler_ready": False, "message": NOT_SCHEDULED}

    def list_tasks(self, query: str = "", offset: int = 0) -> dict[str, Any]:
        """搜索已有任务，空查询列出最近登记的任务。"""
        if not isinstance(query, str):
            raise TaskStoreError("query 必须是文字")
        if type(offset) is not int or not 0 <= offset <= 2**63 - 1:
            raise TaskStoreError("offset 必须是有效的非负整数")
        return {**self.store.list_tasks(query.strip(), offset=offset), "scheduler_ready": False}

    def get_task(self, task_id: str) -> dict[str, Any]:
        """按任务 ID 查原目标、负责人和执行记录。"""
        if not isinstance(task_id, str) or not task_id.strip():
            raise TaskStoreError("task_id 必须是非空文字")
        record = self.store.get_task(task_id.strip())
        if record is None:
            raise TaskStoreError("找不到该任务")
        detail = {
            **record, "scheduler_ready": False,
            "deliveries": self.artifacts.deliveries(record["task_id"]),
            "last_checkpoint": self.artifacts.latest_checkpoint(record["task_id"]),
        }
        unconfirmed = self.artifacts.unconfirmed_artifacts(record["task_id"])
        if unconfirmed:
            detail["unconfirmed_artifacts"] = unconfirmed
            detail["unconfirmed_artifacts_message"] = "找到已登记产物，交付尚未确认。"
        return detail
