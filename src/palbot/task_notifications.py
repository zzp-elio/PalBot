"""后台调度和重要事件交接。"""

import logging
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

from palbot.jobs import SharedShellJobs
from palbot.task_outbox import OutboxPart
from palbot.task_store import WORKER_LIMIT, StopTarget, TaskStoreError
from palbot.tasks import TaskCoordinator, V1TaskCoordinator
from palbot.tool_context import ToolContext, worker_environment
from palbot.worker_runtime import V1WorkerSupervisor, WorkerSupervisor

logger = logging.getLogger(__name__)
_COOLDOWN = 60.0
_IMMEDIATE = 5
QUEUE_REASONS = {
    "capacity": "后台执行席位已满",
    "repository_busy": "等待同仓上一班确认停写",
    "repository_unavailable": "项目仓库待核实",
    "previous_generation": "等新的明确继续",
    "rate_limit": "等待模型服务限流恢复",
}


class TaskDispatch:
    def __init__(
        self, tasks: TaskCoordinator | V1TaskCoordinator, supervisor: WorkerSupervisor, *,
        model: str,
        api_key: str, base_url: str, environment: Mapping[str, str],
        entrypoint: Sequence[str] = ("-m", "palbot.worker_main"),
        import_path: str | None = None, protected_paths: tuple[Path, ...] = (),
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.tasks = tasks
        self._supervisors = (supervisor, *(
            self._new_slot(supervisor) for _ in range(WORKER_LIMIT - 1)
        ))
        self._claim: tuple[str, WorkerSupervisor] | None = None
        self._schedule_lock = threading.Lock()
        self._clock = clock
        self._defer_until = 0.0
        self._next_job_sample = 0.0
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

    def _new_slot(self, supervisor: WorkerSupervisor) -> WorkerSupervisor:
        return WorkerSupervisor(self.tasks, root=supervisor.root)

    def start(self) -> None:
        """在 Runtime 启动后才扫描本代际的新意图。"""
        self._thread.start()

    def stop(self) -> None:
        self.stopping.set()
        self.wake.set()
        # 一把登记锁卡住时，其余班也能先看到自己的停服标志。
        for supervisor in self._supervisors:
            supervisor.stopping.set()
        for supervisor in self._supervisors:
            supervisor.request_shutdown(wait=False)

    def close(self) -> None:
        self.stop()
        if self._thread.ident is not None:
            self._thread.join(4)
            if self._thread.is_alive():
                raise TimeoutError("任务调度尚未退出")
        deadline = time.monotonic() + 14
        for supervisor in self._supervisors:
            if not supervisor.finished.wait(max(0, deadline - time.monotonic())):
                raise TimeoutError("后台清理未结束，账本占用仍保留")
        self._reconcile_inactive()

    @property
    def finished(self) -> bool:
        return self._claim is None and not self._thread.is_alive() and all(
            supervisor.finished.is_set() for supervisor in self._supervisors
        )

    def _owner(self, run_id: str) -> WorkerSupervisor | None:
        claim = self._claim
        if claim is not None and claim[0] == run_id:
            return claim[1]
        return next((supervisor for supervisor in self._supervisors
                     if supervisor.assigned_run_id == run_id), None)

    def reconcile_task(self, task_id: str) -> None:
        """明确继续时，先尝试核对已知执行的停写状态。"""
        row = self.tasks.store.get_task(task_id)
        if row is not None and row["execution"] in ("starting", "running"):
            supervisor = self._owner(row["run_id"]) or self._supervisors[0]
            supervisor.reconcile(row["run_id"])

    def defer_starts_until(self, deadline: float) -> None:
        """可信后端可延后新班，deadline 使用本调度器的单调时钟。"""
        with self._schedule_lock:
            self._defer_until = max(self._defer_until, deadline)
        self.wake.set()

    def queue_reason(self, run_id: str) -> str | None:
        reason = self.tasks.store.queue_reason(run_id, self.tasks.generation)
        if reason is None and self._clock() < self._defer_until:
            return "rate_limit"
        return reason

    def _reconcile_inactive(self) -> None:
        for run_id in self.tasks.store.active_worker_ids():
            owner = self._owner(run_id)
            if owner is None or owner.finished.is_set():
                try:
                    (owner or self._supervisors[0]).reconcile(run_id)
                except (TaskStoreError, OSError) as exc:
                    logger.debug("班次 %s 仍待核对（%s）", run_id, type(exc).__name__)

    def _run(self) -> None:
        while not self.stopping.is_set():
            self.wake.clear()
            try:
                self._maintain()
                for _ in self._supervisors:
                    if not self.schedule_one():
                        break
            except Exception:
                logger.warning("任务调度暂未完成", exc_info=True)
            self.wake.wait(0.2)

    def _maintain(self) -> None:
        self.tasks.approvals.expire_waiting()
        self._reconcile_inactive()
        now = self._clock()
        if now >= self._next_job_sample:
            self._next_job_sample = now + 1
            for supervisor in self._supervisors:
                supervisor.sample_jobs()

    def schedule_one(self) -> bool:
        """依资格选最早的一班，经耐久认领后才启动单班监督器。"""
        with self._schedule_lock:
            if self.stopping.is_set() or self._clock() < self._defer_until:
                return False
            active = self.tasks.store.active_worker_ids()
            supervisor = next((slot for slot in self._supervisors
                               if slot.finished.is_set() and not slot.stopping.is_set()
                               and slot.assigned_run_id not in active), None)
            if supervisor is None:
                return False
            row = self.tasks.store.next_worker(self.tasks.generation)
            if row is None:
                return False
            worker = ToolContext(
                row["task_id"], row["sub_id"], row["run_id"], Path(row["task_dir"]),
                row["policy_revision"] or "074", repo_path=Path(row["repo_path"])
                if row["repo_path"] else None,
                permission_mode=row["permission_mode"] or "turbo",
                sandbox_terminal=bool(row["sandbox_terminal"]),
                protected_paths=self.protected_paths,
            )
            self._claim = (worker.run_id, supervisor)
            try:
                supervisor.start(
                    worker, model=self.model, environment=self.environment,
                    approval_id=row["request_id"], entrypoint=self.entrypoint,
                    import_path=self.import_path,
                )
            finally:
                self._claim = None
            return True

    def progress(
        self, task: dict[str, Any], *, recorded: dict[str, Any] | None = None,
        include_recent: bool = False, include_output: bool = False,
    ) -> dict[str, Any]:
        supervisor = self._owner(task["run_id"])
        if supervisor is not None and task["execution"] in ("starting", "running"):
            snapshot = supervisor.progress_view(task["run_id"], include_recent=include_recent,
                                                include_output=include_output)
            if (snapshot.get("task_id"), snapshot.get("sub_id")) == (
                task["task_id"], task["sub_id"],
            ):
                return {**snapshot, "live": True, "freshness": "live"}
        stage = task["execution"]
        if stage in ("running", "starting"):
            stage = "unconfirmed"
        return {**(recorded or {}), "stage": stage, "live": False, "freshness": "last_recorded",
                "awaiting_answer": task["status"] == "needs_input", "running_jobs": [],
                "queue_reason": self.queue_reason(task["run_id"]) if stage == "queued" else None,
                "outcome": task["outcome"]}

    def force_stop(self, task_id: str, run_id: str) -> bool:
        supervisor = self._owner(run_id)
        return supervisor is not None and supervisor.force_stop(run_id, task_id=task_id)

    def signal_pause(self, run_id: str) -> None:
        supervisor = self._owner(run_id)
        if supervisor is not None:
            supervisor.signal_pause(run_id)


class V1TaskDispatch(TaskDispatch):
    """重用五席调度循环，队列资格与停写事实由五表提供。"""

    def __init__(
        self, tasks: V1TaskCoordinator, jobs: SharedShellJobs, wake: Callable[[], None], *,
        model: str, api_key: str, base_url: str, environment: Mapping[str, str],
        entrypoint: Sequence[str] = ("-m", "palbot.worker_main"),
        import_path: str | None = None, protected_paths: tuple[Path, ...] = (),
    ) -> None:
        self.jobs = jobs
        self.wake_inbox = wake
        slot = V1WorkerSupervisor(tasks, jobs, wake)
        super().__init__(tasks, slot, model=model, api_key=api_key, base_url=base_url,
                         environment=environment, entrypoint=entrypoint,
                         import_path=import_path, protected_paths=protected_paths)
        jobs.wake_worker = self.notify_input

    def _new_slot(self, supervisor: WorkerSupervisor) -> V1WorkerSupervisor:
        return V1WorkerSupervisor(self.tasks, self.jobs, self.wake_inbox, root=supervisor.root)

    def start(self) -> None:
        self.jobs.reconcile(recovery=True)
        self._reconcile_inactive()
        super().start()

    def _maintain(self) -> None:
        self.jobs.retry_exited()
        self._reconcile_inactive()
        now = self._clock()
        if now >= self._next_job_sample:
            self._next_job_sample = now + 1
            self.jobs.reconcile()

    def queue_reason(self, run_id: str) -> str | None:
        return self.tasks.store.queue_reason(run_id)

    def schedule_one(self) -> bool:
        with self._schedule_lock:
            if self.stopping.is_set():
                return False
            active = self.tasks.store.active_worker_ids()
            slot = next((supervisor for supervisor in self._supervisors
                         if supervisor.finished.is_set() and not supervisor.stopping.is_set()
                         and supervisor.assigned_run_id not in active), None)
            if slot is None:
                return False
            claimed = self.tasks.store.claim_next_run(
                generation=self.tasks.generation, nonce=uuid4().hex,
            )
            if claimed is None:
                return False
            run_id = claimed["run"]["run_id"]
            self._claim = (run_id, slot)
            try:
                slot.start_claimed(
                    claimed, model=self.model, environment=self.environment,
                    entrypoint=self.entrypoint, import_path=self.import_path,
                    protected_paths=self.protected_paths,
                )
            finally:
                self._claim = None
            return True

    def notify_input(self, run_id: str) -> None:
        owner = self._owner(run_id)
        if owner is not None:
            owner.notify_input(run_id)
        self.wake.set()

    def request_stop(
        self, task_id: str, *, cancel_queued: bool, target: StopTarget | None,
    ) -> dict:
        with self.jobs.permit_lock:
            result = self.tasks.store.request_stop(
                task_id, cancel_queued=cancel_queued, target=target,
            )
        if result["status"] == "stopping":
            self.force_stop(task_id, result["run_id"])
        self.wake.set()
        self.wake_inbox()
        return result

    def live_progress(
        self, run_id: str, *, include_recent: bool, include_output: bool,
    ) -> dict | None:
        owner = self._owner(run_id)
        if owner is None:
            return None
        scene = owner.progress_view(run_id, include_recent=include_recent,
                                    include_output=include_output)
        return {**scene, "freshness": "live"} if scene else None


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
                "'permission','failure','attention') AND NOT EXISTS"
                " (SELECT 1 FROM task_outbox o WHERE o.source_message_id=m.message_id)"
                " ORDER BY m.rowid",
            ).fetchall()
        if not ids:
            return []
        # 额度用尽后，一次机会处理当前整批，而非为每条事件启动模型。
        items = []
        for (event_id,) in ids:
            msg = self.tasks.messages.receipt(event_id)
            task = self.tasks.store.get_task(msg["task_id"])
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
            valid_delivery = (msg["kind"] == "delivery"
                              and self.tasks.artifacts.assess_delivery(
                                  task["task_id"], msg["report_id"],
                              ))
            if msg["kind"] == "delivery" and not valid_delivery:
                summary = f"{task['title']} · 固定交付成果校验失败，请核对交付记录。"
            # 文本分段分别记回执；文件按照正式交付的固定引用发送。
            parts = tuple(OutboxPart("text", {"text": summary[i:i + 3000], **metadata})
                          for i in range(0, len(summary), 3000))
            if valid_delivery:
                parts += tuple(OutboxPart("file", {"task_id": task["task_id"],
                                                    "delivery_id": msg["report_id"],
                                                    "artifact_id": artifact})
                               for artifact in msg["attachment_refs"])
            historical = (
                f"{task['title']} · {msg['text']}"
                if msg["kind"] == "delivery" else summary
            )
            item = self.tasks.messages.write_history(
                self.session, f"task-event:{event_id}", (event_id,),
                {"role": "assistant", "content": historical},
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
