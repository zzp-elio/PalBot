"""后端内部单班监督器。"""

import json
import logging
import re
import select
import socket
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import nullcontext, suppress
from dataclasses import asdict
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any

from palbot.context.session import SessionWriteError
from palbot.core.turn_control import TurnControl
from palbot.logs import ToolResult, actor_context, event, turn_context, worker_log_path
from palbot.tasks.coordinator import V1TaskCoordinator
from palbot.tasks.jobs import JobUnavailable, SharedShellJobs
from palbot.tasks.subagents import Subagents
from palbot.tasks.task_messages import AgentInbox
from palbot.tasks.task_store import TaskStoreError, V1TaskStore, repository_key, resolve_workspace
from palbot.tasks.worker_progress import WorkerProgress, clip_utf8, job_tail, preview
from palbot.tasks.worker_protocol import VERSION, receive, send
from palbot.tasks.worker_shell import group_alive
from palbot.tooling.browser_mcp import BrowserSession, BrowserSettings
from palbot.tooling.output import deliver_tool_output, read_regular
from palbot.tooling.tool_context import (
    ToolContext,
    WorkerToolHooks,
    worker_environment,
)
from palbot.tooling.tools import (
    JOB_TOOLS,
    WEB_FETCH,
    WEB_SEARCH,
    ApprovalDecision,
    ApprovalRequest,
    ToolPermissionError,
    WebFetch,
    WebSearch,
    _shell_secret_values,
    execute_browser_tool,
    execute_worker_tool,
    redact_shell_output,
    spawn_subagent,
)

logger = logging.getLogger(__name__)


_PROGRESS_BYTES = 12 * 1024
_WORKER_LOG_FILE = re.compile(r"([0-9a-f]{32})\.log(?:\.[12])?")


def prune_worker_logs(store: V1TaskStore) -> None:
    """仅轮到淘汰且已从账本确认停写的诊断文件可删除。"""
    directory = worker_log_path("0" * 32).parent
    try:
        if not directory.is_dir() or directory.resolve() != directory:
            return
        old_runs = store.old_confirmed_run_ids(30)
        for path in directory.iterdir():
            match = _WORKER_LOG_FILE.fullmatch(path.name)
            if match and match[1] in old_runs and not path.is_symlink() and path.is_file():
                path.unlink(missing_ok=True)
    except (OSError, sqlite3.Error, TaskStoreError) as exc:
        event(logger, "worker.log_prune_failed", level=logging.WARNING,
              error_type=type(exc).__name__)


def read_worker_progress(task_dir: Path, secrets: dict[str, str]) -> dict:
    """独立、有界地读进度，缺文档不影响返回班次事实。"""
    path = task_dir / "PROGRESS.md"
    try:
        with read_regular(path) as stream:
            raw = stream.read(_PROGRESS_BYTES + 1)
    except (OSError, TaskStoreError):
        return {"path": str(path), "error": "进度文件缺失或不是任务下的普通文件"}
    return {"path": str(path),
            "content": preview(raw.decode("utf-8", errors="ignore"), secrets, _PROGRESS_BYTES),
            "truncated": len(raw) > _PROGRESS_BYTES}


class V1WorkerSupervisor:
    """继承既有监督席位和 RPC 帧校验，接入五表与共享作业执行。"""

    def __init__(
        self, tasks: V1TaskCoordinator, jobs: SharedShellJobs, wake: Callable[[], None], *,
        root: Path | None = None,
        search: WebSearch | None = None, fetch: WebFetch | None = None,
        subagents: Subagents | None = None,
        browser: BrowserSettings | None = None,
        browser_approve: Callable[[ApprovalRequest, TurnControl], ApprovalDecision] | None = None,
    ) -> None:
        self.store = tasks.store
        self.lock = Lock()
        self.stopping = Event()
        self.finished = Event()
        self.finished.set()
        self._control: socket.socket | None = None
        self._stop = Event()
        self._context: ToolContext | None = None
        self.root = tasks.task_files.history_root if root is None else (
            root.parent.resolve() / root.name
        )
        self.jobs = jobs
        self.wake = wake
        self.search = search
        self.fetch = fetch
        self.subagents = subagents
        self.browser = browser
        self.browser_approve = browser_approve
        self._scene = WorkerProgress()
        self._permit_lock = jobs.permit_lock
        self._tool_control = TurnControl()
        self._started_tick = None

    def snapshot(self) -> dict[str, Any]:
        return self._scene.snapshot()

    @property
    def assigned_run_id(self) -> str | None:
        """给调度器路由用。实际控制仍在监督器锁内核验。"""
        context = self._context
        return context.run_id if context is not None else None

    def _progress(self, stage: str, label: str | None = None, **extra: Any) -> None:
        self._scene.stage(stage, label, **extra)

    def _disconnect(self) -> None:
        if self._control is not None:
            self._control.close()
            self._control = None

    def _stop_requested(self) -> bool:
        return self.stopping.is_set() or self._stop.is_set()

    @staticmethod
    def _spawn_worker(
        child: socket.socket, control: socket.socket, run_id: str, nonce: str,
        entrypoint: Sequence[str], environment: Mapping[str, str],
    ) -> subprocess.Popen:
        return subprocess.Popen(
            [sys.executable, *entrypoint, str(child.fileno()), str(control.fileno()),
             run_id, nonce],
            pass_fds=(child.fileno(), control.fileno()), start_new_session=True,
            env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    @staticmethod
    def _reap_worker(process: subprocess.Popen) -> None:
        try:
            process.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)

    def _serve_rpc(
        self, channel: socket.socket, identity: dict, dispatch: Callable[[dict], Any],
    ) -> None:
        seq = 0
        while not self._stop_requested():
            if not select.select([channel], [], [], 0.1)[0]:
                continue
            channel.settimeout(3)
            request = receive(channel)
            if any(request.get(k) != v for k, v in identity.items()) or request.get("seq") != seq+1:
                raise ValueError("Worker 帧身份或顺序无效")
            seq += 1
            try:
                log_turn = request.get("log_turn")
                diagnostic = (turn_context(log_turn) if isinstance(log_turn, str)
                              and re.fullmatch(r"[a-f0-9]{12}", log_turn) else nullcontext())
                with diagnostic:
                    result = dispatch(request)
            except SessionWriteError:
                # Inbox 历史写入结果不确定时，当前班次需要退出，由后续班次重读文件。
                raise
            except (TaskStoreError, OSError) as exc:
                send(channel, {"seq": seq, "error": str(exc)})
                continue
            send(channel, {"seq": seq, "result": result})
            if request["kind"] == "exit" or (
                request["kind"] == "final" and result == {"action": "finish"}
            ):
                return

    def start_claimed(
        self, claimed: dict, *, model: str, environment: Mapping[str, str],
        entrypoint: Sequence[str], import_path: str | None, protected_paths: tuple[Path, ...],
        log_level: str = "INFO",
    ) -> None:
        task, run = claimed["task"], claimed["run"]
        worker = ToolContext(
            task["task_id"], task["sub_id"], run["run_id"], Path(task["task_dir"]),
            repo_path=Path(task["repo_path"]) if task["repo_path"] else None,
            protected_paths=(
                *protected_paths, self.root, self.jobs.root,
                self.store.db_path.parent.resolve() / "workers",
            ),
        )
        with self.lock:
            if not self.finished.is_set():
                raise TaskStoreError("监督席位仍有活跃班次")
            self._context = worker
            self._tool_control = TurnControl()
            self._stop.clear()
            self._started_tick = None
            self._scene.start(worker.task_id, worker.sub_id, worker.run_id, None,
                              _shell_secret_values(None, dict(environment)))
            self.finished.clear()
            Thread(
                target=self._supervise_v1,
                args=(worker, task, run["worker_nonce"], model, environment,
                      entrypoint, import_path, log_level),
                name=f"palbot-worker-{worker.run_id[:8]}", daemon=True,
            ).start()

    def force_stop(self, run_id: str, *, task_id: str | None = None) -> bool:
        with self.lock:
            if (self.finished.is_set() or self._context is None or self._context.run_id != run_id
                    or (task_id is not None and self._context.task_id != task_id)):
                return False
            self._scene.update(stop_requested=True)
            self._stop.set()
            self._tool_control.cancel()
            self._disconnect()
            return True

    def request_shutdown(self, *, wait: bool = True) -> None:
        self._tool_control.cancel()
        with self._permit_lock:
            self.stopping.set()
            self._stop.set()
        if self.lock.acquire(blocking=wait):
            try:
                self._disconnect()
            finally:
                self.lock.release()

    def notify_input(self, run_id: str) -> None:
        with self.lock:
            if self._context is not None and self._context.run_id == run_id and self._control:
                with suppress(OSError):
                    self._control.send(b"1", socket.MSG_DONTWAIT)

    def _supervise_v1(
        self, worker: ToolContext, task: dict, nonce: str, model: str,
        environment: Mapping[str, str], entrypoint: Sequence[str], import_path: str | None,
        log_level: str,
    ) -> None:
        run_id = worker.run_id
        process = None
        reason = "Worker 连接已关闭"
        stage = "prepare"
        identity_fields = {"run_id": run_id, "task_id": worker.task_id, "sub_id": worker.sub_id}
        browser = (
            BrowserSession(
                self.browser, f"PalBot Worker {worker.task_id[:8]} {run_id[:6]}",
                stopped=lambda: process is not None and process.poll() is not None,
            )
            if self.browser is not None else None
        )
        try:
            if self._stop_requested() or self.store.get_run(run_id)["status"] != "starting":
                return
            if resolve_workspace(worker.task_dir) != worker.task_dir:
                raise TaskStoreError("任务目录已重定向")
            expected_key = task["repo_key"]
            if resolve_workspace(worker.workspace) != worker.workspace:
                raise TaskStoreError("工作目录已重定向")
            if expected_key is not None and repository_key(worker.workspace) != expected_key:
                raise TaskStoreError("工作目录身份已变化")
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            session = self.root / f"{worker.sub_id}.jsonl"
            if self.root.resolve() != self.root or session.is_symlink():
                raise TaskStoreError("Worker 历史路径不可用")
            if session.exists():
                with read_regular(session):
                    pass
            inbox = AgentInbox(self.store, f"worker:{worker.sub_id}", run_id=run_id)
            parent, child = socket.socketpair()
            control, child_control = socket.socketpair()
            with parent, child, control, child_control:
                env = worker_environment(environment, include_model=True)
                if import_path is not None:
                    env["PYTHONPATH"] = import_path
                stage = "spawn"
                process = self._spawn_worker(
                    child, child_control, run_id, nonce, entrypoint, env,
                )
                child.close()
                child_control.close()
                self.store.record_worker_process(run_id, nonce=nonce, pid=process.pid)
                event(logger, "worker.process_registered", **identity_fields,
                      worker_pid=process.pid, log_path=str(worker_log_path(run_id)))
                with self.lock:
                    self._control = control
                stage = "hello"
                parent.settimeout(5)
                identity = {"version": VERSION, "run_id": run_id, "nonce": nonce}
                if receive(parent) != {**identity, "kind": "hello", "pid": process.pid}:
                    raise TaskStoreError("Worker 身份确认失败")
                with self._permit_lock:
                    stage = "permit"
                    if self._stop_requested() or not self.store.mark_run_started(
                        run_id, nonce=nonce, pid=process.pid,
                    ):
                        return
                    event(logger, "worker.started", **identity_fields, worker_pid=process.pid)
                    self.wake()
                    send(parent, {
                        **identity, "kind": "permit", "model": model,
                        "context": json.loads(json.dumps(asdict(worker), default=str)),
                        "browser_tools": self.browser.install.tools if self.browser else [],
                        "session": str(session), "log_level": log_level,
                    })
                event(logger, "worker.permitted", **identity_fields, worker_pid=process.pid)
                self._started_tick = time.monotonic()
                self._progress("request")
                stage = "rpc"
                with actor_context(**identity_fields):
                    self._serve_rpc(parent, identity, lambda request: self._dispatch_v1(
                        worker, inbox, session, request, browser=browser,
                    ))
        except (ValueError, OSError, EOFError) as exc:
            reason = preview(str(exc), self._scene.secrets) or type(exc).__name__
            if not self._stop_requested():
                event(logger, "worker.supervision_error", level=logging.WARNING,
                      **identity_fields, stage=stage, error_type=type(exc).__name__)
        except Exception as exc:
            reason = type(exc).__name__
            event(logger, "worker.supervision_error", level=logging.WARNING,
                  **identity_fields, stage=stage, error_type=reason)
        finally:
            with self.lock:
                self._disconnect()
            self._tool_control.cancel()
            try:
                try:
                    if browser is not None:
                        browser.close(abort=True)
                finally:
                    try:
                        self.jobs.stop_owner(worker.owner)
                    finally:
                        if process is not None:
                            self._reap_worker(process)
                            event(logger, "worker.process_exited", **identity_fields,
                                  worker_pid=process.pid, exit_code=process.returncode)
                failure = self.snapshot().get("failure") or reason
                self.reconcile(run_id, process=process, reason=failure)
            except Exception:
                event(logger, "worker.settlement_pending", level=logging.WARNING, run_id=run_id)
            finally:
                self.finished.set()
                self.wake()

    def reconcile(
        self, run_id: str, *, process: subprocess.Popen | None = None,
        reason: str = "上次执行中断，已核实停写",
    ) -> bool:
        self.jobs.reconcile(run_id=run_id)
        run = self.store.get_run(run_id)
        if run["status"] in ("completed", "failed", "stopped"):
            return True
        pid = process.pid if process is not None else run["worker_pid"]
        if pid is not None and group_alive(pid):
            if self.store.note_unconfirmed(run_id, "Worker 进程组停写待核实"):
                event(logger, "worker.stop_unconfirmed", level=logging.WARNING,
                      run_id=run_id, task_id=run["task_id"], stage="worker_group", worker_pid=pid)
            return False
        with self.store._database() as db:
            if self.store._has_live_jobs(db, run_id):
                if self.store.note_unconfirmed(run_id, "所属作业停写待核实"):
                    event(logger, "worker.stop_unconfirmed", level=logging.WARNING,
                          run_id=run_id, task_id=run["task_id"], stage="owned_jobs")
                return False
        with self._permit_lock:
            run = self.store.get_run(run_id)
            if run["status"] in ("completed", "failed", "stopped"):
                return True
            if run["status"] == "stopping":
                status, error = "stopped", "已确认 Worker 与所属作业停写"
            elif run["status"] == "finishing":
                status, error = "completed", None
            else:
                status, error = "failed", reason
            message_id = self.store.settle_run(
                run_id, status, stop_confirmed=True, error_summary=error,
            )
        event(logger, "worker.settled", run_id=run_id, task_id=run["task_id"], status=status,
              stop_confirmed=True, message_id=message_id)
        prune_worker_logs(self.store)
        self.wake()
        return True

    def progress_view(
        self, run_id: str, *, include_recent: bool = False, include_output: bool = False,
    ) -> dict:
        scene = self._scene.snapshot(include_recent=include_recent)
        owner = self._context.owner if self._context is not None else None
        if self.finished.is_set() or owner is None or owner.run_id != run_id or (
            scene.get("run_id") != run_id
        ):
            return {}
        jobs = self.jobs.owned_jobs(owner, wait=False)
        if jobs is None:
            return {**scene, "jobs_available": False}
        scene["running_jobs"] = [{"job_id": job.id, "command": job.command,
                                  "status": "running"} for job in jobs]
        if include_output and jobs:
            job = jobs[-1]
            scene["output"] = {"job_id": job.id, "tail": job_tail(
                job.output_path, job.output_secrets or {}, expected=job.output_identity,
            )}
        if self._started_tick is not None:
            scene["elapsed_seconds"] = round(time.monotonic() - self._started_tick, 3)
        return scene

    def _dispatch_v1(
        self, worker: ToolContext, inbox: AgentInbox,
        session: Path, request: dict, *, browser: BrowserSession | None = None,
    ) -> Any:
        kind = request["kind"]
        if kind == "exit":
            self._scene.update(failure=preview(request.get("reason", ""), self._scene.secrets))
            return None
        run = self.store.get_run(worker.run_id)
        if run["status"] != "running" or self._stop_requested():
            raise TaskStoreError("班次已关闭工作入口")
        if kind == "inbox":
            messages = inbox.pending(limit=1)
            items = [inbox.write_history(session, message) for message in messages]
            ids = [message.message_id for message in messages]
            inbox.claim(ids)
            if ids:
                event(logger, "inbox.claimed", recipient_id=inbox.recipient_id, message_ids=ids,
                      count=len(ids), kinds=sorted({message.kind for message in messages}))
            for message in messages:
                self._scene.add_exchange(message.kind, preview(
                    message.content["text"], self._scene.secrets,
                ))
            return items
        if kind == "write_permit":
            # 文件写入在 Worker 本地执行，发出许可前再次核对班次。
            return None
        if kind == "shell_tool":
            return self._remote_tool(worker, request, ("run_shell", *JOB_TOOLS))
        if kind == "web_tool":
            return self._remote_tool(worker, request, (WEB_SEARCH, WEB_FETCH))
        if kind == "browser_tool":
            if browser is None or worker.role != "worker":
                raise TaskStoreError("当前班次未启用浏览器")
            try:
                result = execute_browser_tool(
                    browser, request["tool"], request["arguments"], request["call_id"],
                    self._tool_control, worker=worker, approve=self.browser_approve,
                )
            except ToolPermissionError as exc:
                result = ToolResult(str(exc), outcome="denied", error_code="denied")
            return {"text": result.text, "outcome": result.outcome,
                    "error_code": result.error_code, "executed": result.executed}
        if kind == "spawn_subagent":
            if self.subagents is None:
                raise TaskStoreError("当前 Runtime 无法启动子助手")
            try:
                return spawn_subagent(
                    {"instruction": request.get("instruction")},
                    lambda text: self.subagents.spawn(text, worker.workspace, worker=worker),
                ).text
            except (ValueError, RuntimeError) as exc:
                raise TaskStoreError(str(exc)) from exc
        if kind == "final":
            if inbox.pending(limit=1):
                return {"action": "input"}
            if self.jobs.owned_jobs(worker.owner):
                self._progress("waiting_jobs")
                return {"action": "wait"}
            if self.subagents is not None and self.subagents.waiting(worker.run_id):
                return {"action": "wait"}
            if self.store.begin_finishing(worker.run_id, request["text"]):
                event(logger, "worker.finishing", run_id=worker.run_id,
                      result_chars=len(request["text"]))
                if not request["text"]:
                    event(logger, "worker.final_empty", level=logging.WARNING, run_id=worker.run_id)
                self._progress("finishing")
                return {"action": "finish"}
            return {"action": "wait"}
        if kind == "progress":
            if request["stage"] == "request":
                self._scene.next_round(request["rounds"])
            else:
                label = preview(request["label"], self._scene.secrets, 96)
                call_id = preview(request["call_id"], self._scene.secrets, 96)
                self._progress("tool", label, call_id=call_id)
                self._scene.add_exchange("tool_start", label)
        elif kind == "visible_activity":
            self._scene.activity("visible_output")
        elif kind == "visible_text":
            self._scene.add_exchange("assistant", preview(request["text"], self._scene.secrets))
        elif kind == "reasoning_summary":
            text = preview(request["text"], self._scene.secrets)
            if text.strip():
                self._scene.add_exchange("reasoning_summary", text)
        elif kind == "tool_observed":
            text = preview(request["text"], self._scene.secrets)
            self._scene.update(last_result={"outcome": request["outcome"], "text": text})
            self._scene.add_exchange("tool_result", text)
        else:
            raise TaskStoreError("不支持的 Worker 请求")
        return None

    def _remote_tool(self, worker: ToolContext, request: dict, allowed: tuple[str, ...]) -> dict:
        tool, arguments = request["tool"], request["arguments"]
        if tool not in allowed:
            raise TaskStoreError("Worker 请求工具无效")
        try:
            value = execute_worker_tool(
                tool, arguments, worker=worker, call_id=request["call_id"], jobs=self.jobs,
                hooks=WorkerToolHooks(), control=self._tool_control,
                session_path=None, sandbox_read_paths=(),
                search=self.search, fetch=self.fetch,
            )
        except (JobUnavailable, PermissionError, ValueError) as exc:
            value = ToolResult(preview(str(exc), self._scene.secrets), outcome="denied")
        result = value if isinstance(value, ToolResult) else ToolResult(value)
        text = result.text
        if tool in (WEB_SEARCH, WEB_FETCH):
            text = redact_shell_output(text)
        text = deliver_tool_output(
            text, request["call_id"], worker.task_dir, working_directory=worker.workspace,
        )
        return {"text": clip_utf8(text, 48 * 1024), "outcome": result.outcome,
                "error_code": result.error_code, "error_type": result.error_type,
                "exit_code": result.exit_code, "sandboxed": result.sandboxed,
                "executed": result.executed}
