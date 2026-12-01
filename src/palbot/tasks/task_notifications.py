"""后台调度和重要事件交接。"""

import logging
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from uuid import uuid4

from palbot.core.turn_control import TurnControl
from palbot.logs import event
from palbot.tasks.coordinator import V1TaskCoordinator
from palbot.tasks.jobs import SharedShellJobs
from palbot.tasks.subagents import Subagents
from palbot.tasks.task_store import WORKER_LIMIT, StopTarget, TaskStoreError
from palbot.tasks.worker_runtime import V1WorkerSupervisor, prune_worker_logs
from palbot.tooling.browser_mcp import BrowserSettings
from palbot.tooling.tool_context import worker_environment
from palbot.tooling.tools import ApprovalDecision, ApprovalRequest, WebFetch, WebSearch

logger = logging.getLogger(__name__)
QUEUE_REASONS = {
    "capacity": "后台执行席位已满",
    "repository_busy": "等待同仓上一班确认停写",
    "repository_unavailable": "项目仓库待核实",
    "previous_run": "等待同任务上一班确认停写",
}


class V1TaskDispatch:
    """重用五席调度循环，队列资格与停写事实由五表提供。"""

    def __init__(
        self, tasks: V1TaskCoordinator, jobs: SharedShellJobs, wake: Callable[[], None], *,
        model: str, api_key: str, base_url: str, environment: Mapping[str, str],
        entrypoint: Sequence[str] = ("-m", "palbot.tasks.worker_main"),
        import_path: str | None = None, protected_paths: tuple[Path, ...] = (),
        search: WebSearch | None = None, fetch: WebFetch | None = None,
        subagents: Subagents | None = None,
        log_level: str = "INFO",
        browser: BrowserSettings | None = None,
        browser_approve: Callable[[ApprovalRequest, TurnControl], ApprovalDecision] | None = None,
    ) -> None:
        self.jobs = jobs
        self.wake_inbox = wake
        self.tasks = tasks
        self._supervisors = tuple(
            V1WorkerSupervisor(
                tasks, jobs, wake, search=search, fetch=fetch, subagents=subagents,
                browser=browser, browser_approve=browser_approve,
            )
            for _ in range(WORKER_LIMIT)
        )
        self._claim: tuple[str, V1WorkerSupervisor] | None = None
        self._schedule_lock = threading.Lock()
        self._clock = time.monotonic
        self._next_job_sample = 0.0
        self.model = model
        self.log_level = log_level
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
        jobs.wake_worker = self.notify_input

    def start(self) -> None:
        self.jobs.reconcile(recovery=True)
        self._reconcile_inactive()
        prune_worker_logs(self.tasks.store)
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

    def _owner(self, run_id: str) -> V1WorkerSupervisor | None:
        claim = self._claim
        if claim is not None and claim[0] == run_id:
            return claim[1]
        return next((supervisor for supervisor in self._supervisors
                     if supervisor.assigned_run_id == run_id), None)

    def _reconcile_inactive(self) -> None:
        for run_id in self.tasks.store.active_worker_ids():
            owner = self._owner(run_id)
            if owner is None or owner.finished.is_set():
                try:
                    (owner or self._supervisors[0]).reconcile(run_id)
                except (TaskStoreError, OSError) as exc:
                    logger.debug("班次 %s 仍待核对（%s）", run_id, type(exc).__name__)

    def _run(self) -> None:
        last_error = None
        while not self.stopping.is_set():
            self.wake.clear()
            try:
                self._maintain()
                for _ in self._supervisors:
                    if not self.schedule_one():
                        break
            except Exception as exc:
                if type(exc) is not last_error:
                    event(logger, "worker.scheduler_failed", level=logging.WARNING,
                          error_type=type(exc).__name__, exc_info=True, stack_only=True)
                last_error = type(exc)
            else:
                if last_error is not None:
                    event(logger, "worker.scheduler_recovered")
                    last_error = None
            self.wake.wait(0.2)

    def force_stop(self, task_id: str, run_id: str) -> bool:
        supervisor = self._owner(run_id)
        return supervisor is not None and supervisor.force_stop(run_id, task_id=task_id)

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
            event(logger, "worker.claimed", run_id=run_id, task_id=claimed["task"]["task_id"],
                  sub_id=claimed["task"]["sub_id"])
            self._claim = (run_id, slot)
            try:
                slot.start_claimed(
                    claimed, model=self.model, environment=self.environment,
                    entrypoint=self.entrypoint, import_path=self.import_path,
                    protected_paths=self.protected_paths, log_level=self.log_level,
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
        self.notify_stop(task_id, result)
        return result

    def notify_stop(self, task_id: str, result: dict) -> None:
        """停止事务提交后唤醒对应监督器及秘书。"""
        event(logger, "worker.stop_receipt", task_id=task_id, run_id=result["run_id"],
              status=result["status"], cancelled_run_ids=result["cancelled_run_ids"])
        if result["status"] == "stopping":
            self.force_stop(task_id, result["run_id"])
        self.wake.set()
        self.wake_inbox()

    def live_progress(
        self, run_id: str, *, include_recent: bool, include_output: bool,
    ) -> dict | None:
        owner = self._owner(run_id)
        if owner is None:
            return None
        scene = owner.progress_view(run_id, include_recent=include_recent,
                                    include_output=include_output)
        return {**scene, "freshness": "live"} if scene else None
