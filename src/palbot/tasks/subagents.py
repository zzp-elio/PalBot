"""由主进程拥有的一次性子助手。仅最终通知进入父级 Inbox。"""

import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from openai import OpenAI

from palbot.core.agent import agent_loop
from palbot.core.turn_control import TurnControl, TurnInterrupted
from palbot.logs import actor_context, current_turn, event
from palbot.tasks.jobs import SharedShellJobs, ShellJobs, TaskInbox
from palbot.tasks.task_messages import record_subagent_result
from palbot.tasks.task_store import V1TaskStore
from palbot.tooling.tool_context import JobOwner, ToolContext
from palbot.tooling.tools import WebFetch, WebSearch, redact_shell_output

logger = logging.getLogger(__name__)
SUBAGENT_LIMIT = 3


@dataclass
class _ShortRun:
    parent: JobOwner | None
    control: TurnControl
    jobs: ShellJobs
    wake: threading.Event
    thread: threading.Thread


class Subagents:
    def __init__(
        self, client: OpenAI, model: str, store: V1TaskStore, jobs: SharedShellJobs,
        *, search: WebSearch | None = None, fetch: WebFetch | None = None,
        dotenv_data: dict[str, str | None] | None = None,
    ) -> None:
        self.client = client.with_options(max_retries=0) if isinstance(client, OpenAI) else client
        self.model = model
        self.store = store
        self.jobs = jobs
        self.search = search
        self.fetch = fetch
        self.dotenv_data = dotenv_data
        self._lock = threading.Lock()
        self._closed = False
        self._running: dict[str, _ShortRun] = {}

    def spawn(
        self, instruction: str, workspace: Path, *, worker: ToolContext | None = None,
        protected_paths: tuple[Path, ...] = (),
    ) -> str:
        with self._lock:
            if self._closed:
                raise ValueError("PalBot 正在退出，未启动子助手")
            if len(self._running) >= SUBAGENT_LIMIT:
                raise ValueError("已有 3 个子助手正在运行，请稍后再派")
            short_id = uuid4().hex[:12]
            inbox, wake, control = TaskInbox(), threading.Event(), TurnControl()

            jobs = ShellJobs(inbox.put, notification_wake=wake.set)
            context = ToolContext(
                short_id, short_id, short_id,
                workspace.resolve() if worker is None else worker.task_dir,
                repo_path=None if worker is None else worker.repo_path,
                protected_paths=protected_paths if worker is None else worker.protected_paths,
                skills_dir=None if worker is None else worker.skills_dir, role="subagent",
            )
            parent_turn = current_turn()
            thread = threading.Thread(
                target=self._run, args=(short_id, instruction, context, inbox, parent_turn),
                name=f"palbot-subagent-{short_id}", daemon=True,
            )
            self._running[short_id] = _ShortRun(
                None if worker is None else worker.owner, control, jobs, wake, thread,
            )
            try:
                thread.start()
                event(logger, "subagent.started", subagent_id=short_id,
                      parent_run_id=worker.run_id if worker else None)
            except RuntimeError:
                del self._running[short_id]
                raise
        return json.dumps({"status": "started", "subagent_id": short_id, "text": "已开始"},
                          ensure_ascii=False)

    def waiting(self, run_id: str) -> bool:
        """原班次在已派出的助手完成并登记通知前保持开工。"""
        with self._lock:
            return any(run.parent is not None and run.parent.run_id == run_id
                       for run in self._running.values())

    def _run(
        self, short_id: str, instruction: str, context: ToolContext, inbox: TaskInbox,
        parent_turn: str | None,
    ) -> None:
        with self._lock:
            run = self._running[short_id]
        fields = {"role": "subagent", "subagent_id": short_id}
        if parent_turn is not None:
            fields["parent_turn"] = parent_turn
        if run.parent is not None:
            fields["parent_run_id"] = run.parent.run_id
            fields["parent_task_id"] = run.parent.task_id
        with actor_context(**fields):
            self._execute(short_id, instruction, context, inbox, run)

    def _execute(
        self, short_id: str, instruction: str, context: ToolContext, inbox: TaskInbox,
        run: _ShortRun,
    ) -> None:
        history = [{"role": "user", "content": instruction}]
        status, text = "completed", ""
        try:
            while True:
                text = agent_loop(
                    self.client, self.model, history, lambda _: None, lambda *_: None,
                    lambda _: None, jobs=run.jobs, cache_key=f"subagent-{short_id}",
                    drain_steer=list, control=run.control, worker=context,
                    search=self.search, fetch=self.fetch, dotenv_data=self.dotenv_data,
                    drain_notifications=inbox.drain, on_usage=lambda *_: None,
                )
                # 到最终答复边界仍有后台作业时，留在本地等待它的完成通知。
                while True:
                    run.wake.clear()
                    run.control.raise_if_cancelled()
                    waiting = run.jobs.has_pending_jobs()
                    if notices := inbox.drain():
                        history.extend(notice.history_item() for notice in notices)
                        break
                    if not waiting:
                        return
                    run.wake.wait()
        except TurnInterrupted:
            return
        except Exception as exc:
            status = "failed"
            text = f"{type(exc).__name__}: {exc}"
            event(logger, "subagent.failed", level=logging.WARNING,
                  error_type=type(exc).__name__, exc_info=True, stack_only=True)
        finally:
            run.jobs.close()
            self._finish(short_id, run, status, text)

    def _finish(self, short_id: str, run: _ShortRun, status: str, text: str) -> None:
        with self._lock:
            try:
                if self._closed:
                    event(logger, "subagent.result_dropped", subagent_id=short_id,
                          reason="shutdown")
                    return
                result = redact_shell_output(text, self.dotenv_data)
                result = result if result.strip() else "子助手未返回最后正文。"
                with self.store._write() as db:
                    message_id = record_subagent_result(
                        db, short_id, status, result,
                        parent=run.parent,
                    )
                event(logger, "subagent.result_registered", subagent_id=short_id, status=status,
                      message_id=message_id, result_chars=len(result))
                if run.parent is None:
                    self.jobs.wake()
                elif self.jobs.wake_worker is not None:
                    self.jobs.wake_worker(run.parent.run_id)
            except Exception as exc:
                event(logger, "subagent.notification_failed", level=logging.WARNING,
                      subagent_id=short_id, error_type=type(exc).__name__)
            finally:
                del self._running[short_id]

    def close(self) -> None:
        """仅正式退出时丢弃短跑及通知，回收自己的 Shell 进程组。"""
        with self._lock:
            self._closed = True
            running = list(self._running.values())
        for run in running:
            run.control.cancel()
            run.wake.set()
            run.jobs.close()
        for run in running:
            run.thread.join(timeout=1)
