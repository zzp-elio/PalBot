"""秘书任务工具的输入校验与任务账本协调。"""

import logging
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from palbot.logs import event
from palbot.tasks.task_store import StopTarget, TaskStoreError, V1TaskStore
from palbot.tasks.worker_documents import INITIAL_DOCUMENTS
from palbot.tasks.worker_progress import preview
from palbot.tooling.output import read_regular
from palbot.tooling.tool_context import TaskFileScope
from palbot.tooling.tools import _shell_secret_values

if TYPE_CHECKING:
    from palbot.tasks.task_notifications import V1TaskDispatch

logger = logging.getLogger(__name__)
NOT_SCHEDULED = "已登记，本阶段尚未接通后台执行。"


def _repo_argument(repo_path: str | None, workspace: Path) -> Path | None:
    if repo_path is not None and (not isinstance(repo_path, str) or "\0" in repo_path):
        raise TaskStoreError("repo_path 必须是合法的目录路径")
    if repo_path is None or not (repo_path := repo_path.strip()):
        return None
    try:
        return workspace / Path(repo_path).expanduser()
    except RuntimeError as exc:
        raise TaskStoreError("无法解析 repo_path") from exc


class V1TaskCoordinator:
    """R2 五工具协调器。可信调用身份由秘书循环注入。"""

    def __init__(
        self, store: V1TaskStore, *, protected_paths: tuple[Path, ...] = (),
        history_root: Path | None = None,
    ) -> None:
        self.store = store
        self.generation = uuid4().hex
        self.dispatch: V1TaskDispatch | None = None
        db_path = store.db_path.resolve()
        # 保留根的最后一段，读取和监督器均可拒绝被重定向的历史目录。
        default_root = db_path.parent / "workers"
        root = history_root or default_root
        root = root.parent.resolve() / root.name
        if root != default_root:
            protected_paths += (default_root,)
        self.task_files = TaskFileScope(
            store.task_root, store.is_task_directory, (
                *(db_path.with_name(db_path.name + suffix)
                  for suffix in ("", "-wal", "-shm", "-journal", ".backups")),
                *protected_paths,
            ),
            history_root=root,
            is_registered_worker=store.is_registered_worker,
        )

    def delegate_task(
        self, title: str, description: str, message: str | None = None,
        repo_path: str | None = None, *, agents_md: str | None = None,
        progress_md: str | None = None, task_md: str | None = None,
        operation_id: str, workspace: Path,
    ) -> dict:
        result = self.store.delegate(
            operation_id=operation_id, title=title, description=description, message=message,
            repo_path=_repo_argument(repo_path, workspace),
            agents_md=agents_md, progress_md=progress_md, task_md=task_md,
        )
        event(logger, "worker.delegate_receipt", operation_id=operation_id,
              task_id=result["task_id"], sub_id=result["sub_id"], run_id=result["run_id"],
              message_id=result["message_id"], status=result["status"])
        if self.dispatch is None:
            result.update(scheduler_ready=False, acknowledgement=NOT_SCHEDULED)
        else:
            self.dispatch.wake.set()
            result["scheduler_ready"] = True
        return self._refresh_receipt(result)

    def send_worker_message(self, task_id: str, message: str, *, operation_id: str) -> dict:
        result = self.store.send_worker_message(task_id, message, operation_id=operation_id)
        event(logger, "worker.input_receipt", operation_id=operation_id,
              task_id=result["task_id"], sub_id=result["sub_id"], run_id=result["run_id"],
              message_id=result["message_id"], status=result["status"])
        if self.dispatch is not None:
            self.dispatch.notify_input(result["run_id"])
        return self._refresh_receipt(result)

    def _refresh_receipt(self, result: dict) -> dict:
        run_id = result["run_id"]
        if self.dispatch is not None and result["status"] == "queued":
            # queue_reason 自行核对队列状态；计算期间调度器仍可能推进班次。
            result["queue_reason"] = self._queue_reason(run_id)
        result["status"] = self.store.get_run(run_id)["status"]
        if result["status"] != "queued":
            result.pop("queue_reason", None)
            result.update(blocked_by_run_id=None, blocked_by_status=None)
        return result

    def _queue_reason(self, run_id: str) -> str | None:
        try:
            return self.dispatch.queue_reason(run_id)
        except (sqlite3.Error, TaskStoreError):
            # 登记已提交，附加信息失败不应让调用方认为可再次派工。
            return None

    def list_tasks(self, query: str = "", offset: int = 0) -> dict:
        if not isinstance(query, str):
            raise TaskStoreError("query 必须是文字")
        if type(offset) is not int or not 0 <= offset <= 2**63 - 1:
            raise TaskStoreError("offset 必须是有效的非负整数")
        return self.store.list_tasks(query.strip(), offset=offset)

    def get_task(
        self, task_id: str, include_recent: bool = False, include_output: bool = False,
    ) -> dict:
        if not isinstance(task_id, str) or not task_id.strip():
            raise TaskStoreError("task_id 必须是非空文字")
        if any(type(flag) is not bool for flag in (include_recent, include_output)):
            raise TaskStoreError("include_recent 和 include_output 必须是布尔值")
        task = self.store.get_task(task_id)
        history = self.task_files.history_root / f"{task['sub_id']}.jsonl"
        task["history_path"], task["history_available"] = None, False
        if history.parent == self.task_files.history_root and "\0" not in history.name:
            task["history_path"] = str(history)
            try:
                with read_regular(history):
                    task["history_available"] = True
            except OSError:
                # 查询保留班次事实，也不创建尚未落盘的 Worker 会话。
                pass
        if self.dispatch is None:
            if include_recent or include_output:
                task["progress_available"] = False
            return task
        from palbot.tasks.worker_runtime import read_worker_progress

        live = None
        if (active := task["active_run"]) is not None:
            live = self.dispatch.live_progress(
                active["run_id"], include_recent=include_recent, include_output=include_output,
            )
        if (queued := task["queued_run"]) is not None:
            queued["queue_reason"] = self.dispatch.queue_reason(queued["run_id"])
        secrets = _shell_secret_values(None, self.dispatch.environment)
        for key in ("active_run", "latest_run", "last_finished_run"):
            if (run := task[key]) is not None and run["final_response"] is not None:
                response = run["final_response"]
                run["final_response"] = preview(response, secrets, 4096)
                if len(response.encode()) > 4096:
                    run["final_response_truncated"] = True
                    run["history_path"] = task["history_path"]
        return {**task, "live_progress": live, "progress_document": read_worker_progress(
            Path(task["task_dir"]), secrets,
        )}

    def stop_task_run(
        self, task_id: str, cancel_queued: bool = True, *, target: StopTarget | None = None,
    ) -> dict:
        if self.dispatch is not None:
            return self.dispatch.request_stop(task_id, cancel_queued=cancel_queued, target=target)
        return self.store.request_stop(task_id, cancel_queued=cancel_queued, target=target)

    def stop_from_channel(
        self, db: sqlite3.Connection, task_id: str | None, run_id: str,
    ) -> dict:
        """在入口的接收事务中绑定具体班次，提交后才通知监督器。"""
        run = db.execute("SELECT task_id FROM task_runs WHERE run_id=?", (run_id,)).fetchone()
        if run is None or (task_id is not None and task_id != run["task_id"]):
            return {"status": "not_running"}
        task_id = run["task_id"]
        return self.store._request_stop(
            db, task_id, cancel_queued=False, target=StopTarget(task_id, run_id, None),
        )

    def run_tool(
        self, name: str, args: dict, *, operation_id: str | None, workspace: Path,
        stop_targets: dict[str, StopTarget] | None,
    ) -> dict:
        """工具参数与可信标识分开，停止的重复交付保留原班次绑定。"""
        if name == "list_tasks":
            return self.list_tasks(**args)
        if name == "get_task":
            return self.get_task(**args)
        if not operation_id:
            raise TaskStoreError("缺少可信工具调用标识")
        if name == "delegate_task":
            for field in ("repo_path", *(field for field, *_ in INITIAL_DOCUMENTS)):
                if field in args and not isinstance(args[field], str):
                    raise TaskStoreError(f"{field} 必须是字符串，也可省略")
            if "message" in args and not isinstance(args["message"], str):
                raise TaskStoreError("message 必须是非空文字")
            return self.delegate_task(**args, operation_id=operation_id, workspace=workspace)
        if name == "send_worker_message":
            return self.send_worker_message(**args, operation_id=operation_id)
        if name == "update_task":
            for field in ("title", "description"):
                if field in args and not isinstance(args[field], str):
                    raise TaskStoreError(f"{field} 必须是字符串，也可省略")
            return self.store.update_task(**args, operation_id=operation_id)
        if name != "stop_task_run":
            raise TaskStoreError("未知任务工具")
        target = stop_targets.get(operation_id) if stop_targets is not None else None
        result = self.stop_task_run(**args, target=target)
        binding = result.pop("target")
        if stop_targets is not None:
            stop_targets[operation_id] = binding
        return result
