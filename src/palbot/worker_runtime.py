"""后端内部单班监督器。"""

import json
import logging
import os
import re
import select
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any

from palbot.jobs import JobUnavailable, SharedShellJobs
from palbot.logs import ToolResult, event
from palbot.output import deliver_tool_output, read_regular
from palbot.task_messages import AgentInbox
from palbot.task_store import TaskStoreError, repository_key
from palbot.tasks import V1TaskCoordinator
from palbot.tool_context import (
    ToolContext,
    WorkerOperation,
    WorkerToolHooks,
    worker_environment,
)
from palbot.tools import JOB_TOOLS, _shell_secret_values, execute_worker_tool
from palbot.turn_control import TurnControl
from palbot.worker_progress import WorkerProgress, clip_utf8, job_tail, preview
from palbot.worker_protocol import VERSION, receive, send
from palbot.worker_shell import group_alive

logger = logging.getLogger(__name__)


_PROGRESS_BYTES = 12 * 1024
_CARD_PATH = re.compile(r"docs/tasks/task-[A-Za-z0-9_-]+\.md")
_CARD_LINK = re.compile(r"\]\((docs/tasks/task-[A-Za-z0-9_-]+\.md)\)")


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


def _write_initial(path: Path, text: str) -> None:
    try:
        with path.open("x", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
    except FileExistsError:
        with read_regular(path):
            pass


class WorkerDocuments:
    """长期目录的最小结构检查。文件仍由 Worker 自己维护。"""

    def __init__(self, worker: ToolContext) -> None:
        self.worker = worker
        self.planned = False

    def prepare(self, task: dict) -> None:
        folder = self.worker.task_dir
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if folder.resolve() != folder:
            raise TaskStoreError("任务目录已重定向")
        cards = folder / "docs" / "tasks"
        if cards.resolve() != cards:
            raise TaskStoreError("任务卡目录已重定向")
        cards.mkdir(mode=0o700, parents=True, exist_ok=True)
        _write_initial(folder / "AGENTS.md", (
            f"# Worker 工作规范\n\n## 任务定位\n"
            f"- Task: {self.worker.task_id}\n- Worker: {self.worker.sub_id}\n"
            f"- 标题: {task['title']}\n- 长期范围: {task['description']}\n"
            f"- 工作目录: {self.worker.workspace}\n\n"
            "## 工作方式\n"
            "先读 AGENTS.md、PROGRESS.md、当前任务卡。绑定项目时也遵循原仓库规范。\n"
            "写代码、修改成果或启动 Shell 前，更新 PROGRESS.md 的当前 Run 和任务卡链接。"
            "任务卡记录目标、方法、验收和边界。\n"
            "材料和非代码成果留在任务目录。离开前记下结果、验证、阻碍和下一步。\n"
            "需要秘书帮助时自然说明并结束。\n"
        ))
        _write_initial(folder / "PROGRESS.md", (
            f"# 当前工作进度\n\n- Task: {self.worker.task_id}\n- 当前 Run: 待更新\n\n"
            "## 当前目标与整体情况\n\n## 正在进行\n\n## 已完成\n\n"
            "## 下一步\n\n## 阻碍与需要确认\n\n## 成果与验证\n"
        ))

    def check(self, *, final: bool = False) -> None:
        if self.planned and not final:
            return
        folder = self.worker.task_dir
        try:
            with read_regular(folder / "AGENTS.md") as stream:
                if not stream.read(1):
                    raise TaskStoreError("AGENTS.md 为空")
            with read_regular(folder / "PROGRESS.md") as stream:
                raw = stream.read(_PROGRESS_BYTES + 1)
            progress = raw.decode("utf-8")
        except (OSError, UnicodeError, TaskStoreError) as exc:
            raise TaskStoreError("请修复任务目录中的 AGENTS.md 与 PROGRESS.md") from exc
        if len(raw) > _PROGRESS_BYTES or not re.search(
            rf"(?m)^\s*(?:- )?当前 Run\s*[：:]\s*`?{self.worker.run_id}`?\s*$", progress,
        ):
            raise TaskStoreError(f"请在 PROGRESS.md 记录当前 Run: {self.worker.run_id}")
        card_link = _CARD_LINK.search(progress)
        if card_link is None:
            raise TaskStoreError("请在 PROGRESS.md 链接一张 docs/tasks/ 下的任务卡")
        try:
            with read_regular(folder / card_link[1]) as stream:
                if not stream.read(1):
                    raise TaskStoreError("任务卡为空")
        except (OSError, TaskStoreError) as exc:
            raise TaskStoreError("请补齐 PROGRESS.md 链接的普通任务卡") from exc
        self.planned = True

    def check_operation(self, operation: WorkerOperation) -> None:
        path = operation.arguments.get("path")
        if path is not None:
            candidate = Path(path).resolve()
            if candidate.is_relative_to(self.worker.task_dir):
                relative = candidate.relative_to(self.worker.task_dir).as_posix()
                if relative in ("AGENTS.md", "PROGRESS.md") or _CARD_PATH.fullmatch(relative):
                    return
        self.check()


class V1WorkerSupervisor:
    """继承既有监督席位和 RPC 帧校验，接入五表与共享作业执行。"""

    def __init__(
        self, tasks: V1TaskCoordinator, jobs: SharedShellJobs, wake: Callable[[], None], *,
        root: Path | None = None,
    ) -> None:
        self.store = tasks.store
        self.lock = Lock()
        self.stopping = Event()
        self.finished = Event()
        self.finished.set()
        self._control: socket.socket | None = None
        self._stop = Event()
        self._context: ToolContext | None = None
        directory = root or self.store.db_path.parent / "workers"
        self.root = directory.parent.resolve() / directory.name
        self.jobs = jobs
        self.wake = wake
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
                result = dispatch(request)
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
    ) -> None:
        task, run = claimed["task"], claimed["run"]
        worker = ToolContext(
            task["task_id"], task["sub_id"], run["run_id"], Path(task["task_dir"]),
            repo_path=Path(task["repo_path"]) if task["repo_path"] else None,
            protected_paths=(*protected_paths, self.root, self.jobs.root),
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
                      entrypoint, import_path),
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
    ) -> None:
        run_id = worker.run_id
        process = None
        reason = "Worker 连接已关闭"
        try:
            if self._stop_requested() or self.store.get_run(run_id)["status"] != "starting":
                return
            docs = WorkerDocuments(worker)
            if (worker.repo_path is not None
                    and repository_key(worker.repo_path) != task["repo_key"]):
                raise TaskStoreError("项目仓库身份已变化")
            docs.prepare(task)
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
                process = self._spawn_worker(
                    child, child_control, run_id, nonce, entrypoint, env,
                )
                child.close()
                child_control.close()
                self.store.record_worker_process(run_id, nonce=nonce, pid=process.pid)
                with self.lock:
                    self._control = control
                parent.settimeout(5)
                identity = {"version": VERSION, "run_id": run_id, "nonce": nonce}
                if receive(parent) != {**identity, "kind": "hello", "pid": process.pid}:
                    raise TaskStoreError("Worker 身份确认失败")
                with self._permit_lock:
                    if self._stop_requested() or not self.store.mark_run_started(
                        run_id, nonce=nonce, pid=process.pid,
                    ):
                        return
                    send(parent, {**identity, "kind": "permit", "model": model,
                                  "context": json.loads(json.dumps(asdict(worker), default=str)),
                                  "session": str(session)})
                self._started_tick = time.monotonic()
                self._progress("request")
                self._serve_rpc(parent, identity, lambda request: self._dispatch_v1(
                    worker, docs, inbox, session, request,
                ))
        except (ValueError, OSError, EOFError) as exc:
            reason = preview(str(exc), self._scene.secrets) or type(exc).__name__
        except Exception as exc:
            reason = type(exc).__name__
            event(logger, "worker.supervision_error", level=logging.WARNING, run_id=run_id,
                  error_type=reason)
        finally:
            with self.lock:
                self._disconnect()
            self._tool_control.cancel()
            try:
                try:
                    self.jobs.stop_owner(worker.owner)
                finally:
                    if process is not None:
                        self._reap_worker(process)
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
            self.store.note_unconfirmed(run_id, "Worker 进程组停写待核实")
            return False
        with self.store._database() as db:
            if self.store._has_live_jobs(db, run_id):
                self.store.note_unconfirmed(run_id, "所属作业停写待核实")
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
            self.store.settle_run(run_id, status, stop_confirmed=True, error_summary=error)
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
        self, worker: ToolContext, docs: WorkerDocuments, inbox: AgentInbox,
        session: Path, request: dict,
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
            inbox.claim([message.message_id for message in messages])
            for message in messages:
                self._scene.add_exchange(message.kind, preview(
                    message.content["text"], self._scene.secrets,
                ))
            return items
        if kind == "document_gate":
            docs.check_operation(WorkerOperation.from_arguments(
                request["tool"], request["arguments"],
            ))
            return None
        if kind == "shell_tool":
            return self._shell_tool(worker, docs, request)
        if kind == "final":
            if inbox.pending(limit=1):
                return {"action": "input"}
            if self.jobs.owned_jobs(worker.owner):
                self._progress("waiting_jobs")
                return {"action": "wait"}
            try:
                docs.check(final=True)
            except TaskStoreError as exc:
                return {"action": "repair", "message": str(exc)}
            if self.store.begin_finishing(worker.run_id, request["text"]):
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
        elif kind == "tool_observed":
            text = preview(request["text"], self._scene.secrets)
            self._scene.update(last_result={"outcome": request["outcome"], "text": text})
            self._scene.add_exchange("tool_result", text)
        else:
            raise TaskStoreError("不支持的 Worker 请求")
        return None

    def _shell_tool(self, worker: ToolContext, docs: WorkerDocuments, request: dict) -> dict:
        tool, arguments = request["tool"], request["arguments"]
        if tool not in ("run_shell", *JOB_TOOLS):
            raise TaskStoreError("作业请求工具无效")
        try:
            value = execute_worker_tool(
                tool, arguments, worker=worker, call_id=request["call_id"], jobs=self.jobs,
                hooks=WorkerToolHooks(check_work=docs.check_operation), control=self._tool_control,
                session_path=None, sandbox_read_paths=(),
            )
        except (JobUnavailable, PermissionError, ValueError) as exc:
            value = ToolResult(preview(str(exc), self._scene.secrets), outcome="denied")
        result = value if isinstance(value, ToolResult) else ToolResult(value)
        text = deliver_tool_output(
            result.text, request["call_id"], worker.task_dir,
        )
        if len(result.text) > len(text):
            text += f"\n工具输出路径以 {worker.task_dir} 为基准。"
        return {"text": clip_utf8(text, 48 * 1024), "outcome": result.outcome,
                "error_code": result.error_code, "error_type": result.error_type,
                "exit_code": result.exit_code, "sandboxed": result.sandboxed,
                "executed": result.executed}
