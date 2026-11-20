"""Telegram 首个后台闭环的单班调度和重要事件交接。"""

import logging
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from palbot.task_outbox import OutboxPart
from palbot.tasks import TaskCoordinator
from palbot.tool_context import ToolContext, worker_environment
from palbot.worker_runtime import WorkerSupervisor

logger = logging.getLogger(__name__)
_COOLDOWN = 60.0
_IMMEDIATE = 5


class TaskDispatch:
    def __init__(
        self, tasks: TaskCoordinator, supervisor: WorkerSupervisor, *, model: str,
        api_key: str, base_url: str, environment: Mapping[str, str],
        entrypoint: Sequence[str] = ("-m", "palbot.worker_main"),
        import_path: str | None = None, protected_paths: tuple[Path, ...] = (),
    ) -> None:
        self.tasks = tasks
        self.supervisor = supervisor
        self.model = model
        self.environment = {
            **worker_environment(environment),
            "PALBOT_API_KEY": api_key, "PALBOT_BASE_URL": base_url, "PALBOT_MODEL": model,
        }
        self.entrypoint = entrypoint
        self.import_path = import_path
        self.protected_paths = protected_paths
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self._thread = threading.Thread(target=self._run, name="palbot-task-dispatch", daemon=True)
        tasks.dispatch = self

    def start(self) -> None:
        """在 Runtime 启动后才扫描本代际的新意图。"""
        self._thread.start()

    def stop(self) -> None:
        self.stopping.set()
        self.wake.set()

    def close(self) -> None:
        self.stop()
        if self._thread.ident is not None:
            self._thread.join(4)
            if self._thread.is_alive():
                raise TimeoutError("任务调度尚未退出")

    @property
    def finished(self) -> bool:
        return not self._thread.is_alive()

    def reconcile_task(self, task_id: str) -> None:
        """明确继续时，先尝试核对已知执行的停写状态。"""
        row = self.tasks.store.get_task(task_id)
        if row is not None and row["execution"] in ("starting", "running"):
            self.supervisor.reconcile(row["run_id"])

    def _run(self) -> None:
        while not self.stopping.is_set():
            self.wake.clear()
            try:
                if self.supervisor.finished.is_set():
                    self.schedule_one()
            except Exception:
                logger.warning("任务调度暂未完成", exc_info=True)
            self.wake.wait(0.2)

    def schedule_one(self) -> None:
        """只挑当前代际、开着且没有未核实同仓写入者的班。"""
        if self.stopping.is_set() or self.supervisor.stopping.is_set():
            return
        with self.tasks.store._database() as db:
            row = db.execute(
                "SELECT r.run_id,t.*,a.request_id,a.permission_mode,a.policy_revision,"
                " a.sandbox_terminal FROM runs r JOIN tasks t USING(task_id)"
                " LEFT JOIN worker_approvals a ON a.successor_run_id=r.run_id"
                " WHERE r.generation=? AND r.status='queued' AND t.status='open'"
                " AND NOT EXISTS (SELECT 1 FROM worker_executions e JOIN runs other USING(run_id)"
                " WHERE e.repo_key=t.repo_path AND other.status!='ended') ORDER BY r.rowid LIMIT 1",
                (self.tasks.generation,),
            ).fetchone()
        if row is None:
            return
        worker = ToolContext(
            row["task_id"], row["sub_id"], row["run_id"], Path(row["task_dir"]),
            row["policy_revision"] or "074", repo_path=Path(row["repo_path"])
            if row["repo_path"] else None,
            permission_mode=row["permission_mode"] or "turbo",
            sandbox_terminal=bool(row["sandbox_terminal"]),
            protected_paths=self.protected_paths,
        )
        self.supervisor.start(
            worker, model=self.model, environment=self.environment, approval_id=row["request_id"],
            entrypoint=self.entrypoint, import_path=self.import_path,
        )

    def progress(self, task: dict[str, Any]) -> dict[str, Any]:
        snapshot = self.supervisor.snapshot()
        if snapshot.get("run_id") == task["run_id"] and task["execution"] != "ended":
            return snapshot
        stage = task["execution"]
        if stage in ("running", "starting"):
            stage = "unconfirmed"
        return {"stage": stage, "awaiting_answer": task["status"] == "needs_input",
                "outcome": task["outcome"]}

    def force_stop(self, task_id: str, run_id: str) -> bool:
        snapshot = self.supervisor.snapshot()
        if (snapshot.get("task_id"), snapshot.get("run_id")) != (task_id, run_id):
            return False
        if self.supervisor.finished.is_set():
            return False
        self.supervisor.force_stop(run_id)
        return True


class TaskNotifications:
    def __init__(self, tasks: TaskCoordinator, session: Path,
                 *, clock: Callable[[], float] = time.monotonic) -> None:
        self.tasks = tasks
        self.session = session
        self.clock = clock
        self.remaining = _IMMEDIATE
        self.next_at = 0.0
        self.user_spoke = threading.Event()

    def stage(self) -> list[dict]:
        """只在秘书空闲的机会中整理由任务事件产生的正式回复。"""
        now = self.clock()
        if self.user_spoke.is_set():
            self.user_spoke.clear()
            self.remaining = _IMMEDIATE
            self.next_at = 0.0
        if self.remaining == 0 and now < self.next_at:
            return []
        with self.tasks.store._database() as db:
            ids = db.execute(
                "SELECT m.message_id FROM task_messages m"
                " WHERE m.target='secretary' AND m.kind IN ('question','delivery','stopped',"
                "'permission','failure') AND NOT EXISTS"
                " (SELECT 1 FROM task_outbox o WHERE o.source_message_id=m.message_id)"
                " ORDER BY m.rowid",
            ).fetchall()
        if not ids:
            return []
        # 额度用尽后，一次机会处理当前整批，而非为每条事件启动模型。
        items = []
        for (event_id,) in ids:
            msg = self.tasks.messages.receipt(event_id)
            task = self.tasks.get_task(msg["task_id"])
            metadata = {}
            if msg["kind"] == "permission":
                request_id = event_id.removeprefix("permission:")
                approval = self.tasks.approvals.approval_for_display(task["task_id"], request_id)
                if approval is None:
                    continue
                summary = self._approval_text(task, approval, request_id)
                metadata = {"approval_task": task["task_id"], "request_id": request_id}
            else:
                summary = f"{task['title']} · {msg['text']}"
            # 文本分段分别记回执；文件按照正式交付的固定引用发送。
            parts = tuple(OutboxPart("text", {"text": summary[i:i + 3000], **metadata})
                          for i in range(0, len(summary), 3000))
            if msg["kind"] == "delivery":
                parts += tuple(OutboxPart("file", {"task_id": task["task_id"],
                                                    "delivery_id": msg["report_id"],
                                                    "artifact_id": artifact})
                               for artifact in msg["attachment_refs"])
            item = self.tasks.messages.write_history(
                self.session, f"task-event:{event_id}", (event_id,),
                {"role": "assistant", "content": summary},
            )
            self.tasks.outbox.enqueue(f"task-event:{event_id}", parts, source_message_id=event_id)
            items.append(item)
            if self.remaining:
                break
        if items:
            self.remaining = max(0, self.remaining - 1)
            if self.remaining == 0:
                self.next_at = now + _COOLDOWN
        return items

    def _approval_text(self, task: dict, approval: dict, request_id: str) -> str:
        return (
            f"{task['title']}需要一次性批准工具 {approval['tool']}。\n"
            f"原参数 {approval['params']}\n"
            f"/task_approve {task['task_id']} {request_id}\n"
            f"/task_reject {task['task_id']} {request_id}"
        )
