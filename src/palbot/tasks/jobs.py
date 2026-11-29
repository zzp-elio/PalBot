"""管理当前 PalBot 进程拥有的 Shell 子进程和后台任务。"""

from __future__ import annotations

import logging
import os
import queue
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import ExitStack, suppress
from dataclasses import dataclass
from html import escape, unescape
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, Literal, Protocol
from uuid import uuid4

from palbot.logs import current_call, current_turn, event, redact_log_text
from palbot.tasks.task_schema import ACTIVE_JOB_STATES
from palbot.tasks.worker_protocol import receive, send
from palbot.tasks.worker_shell import group_alive
from palbot.tooling.output import deliver_tool_output
from palbot.tooling.tool_context import JobOwner, worker_environment

if TYPE_CHECKING:
    from palbot.tasks.task_store import V1TaskStore

logger = logging.getLogger(__name__)
MAX_RUNNING_JOBS = 32
COMPLETED_JOB_TTL = 300.0
MAX_NOTIFICATION_WAKES = 5
_NOTICE_OPEN = "<task-notification>\n"
_NOTICE_CLOSE = "\n</task-notification>"


@dataclass(frozen=True)
class TaskNotification:
    text: str

    def history_item(self) -> dict[str, str]:
        """使用 Responses API 的用户消息格式，并标记本地展示来源。"""
        content = f"{_NOTICE_OPEN}{escape(self.text, quote=False)}{_NOTICE_CLOSE}"
        return {
            "role": "user", "content": content, "input_source": "task_notification",
        }

    @classmethod
    def from_history(cls, item: dict) -> TaskNotification:
        """恢复本地展示文本。"""
        text = item["content"].removeprefix(_NOTICE_OPEN).removesuffix(_NOTICE_CLOSE)
        return cls(unescape(text))


class TaskInbox:
    """任务通知独立排队，并计算空闲时连续自动开回合的额度。"""

    def __init__(self) -> None:
        self._pending: queue.SimpleQueue[TaskNotification] = queue.SimpleQueue()
        self._wakes = 0

    def put(self, notice: TaskNotification) -> None:
        self._pending.put(notice)

    def drain(self) -> list[TaskNotification]:
        notices = []
        while True:
            try:
                notices.append(self._pending.get_nowait())
            except queue.Empty:
                return notices

    def user_spoke(self) -> None:
        self._wakes = 0

    def allow_wake(self) -> bool:
        if self._wakes >= MAX_NOTIFICATION_WAKES:
            return False
        self._wakes += 1
        return True


def _signal_group(process: subprocess.Popen, sig: int) -> None:
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, sig)


def stop_shell(process: subprocess.Popen) -> None:
    """先让进程组退出，再强制停止并回收直接子进程。"""
    _signal_group(process, signal.SIGTERM)
    try:
        process.wait(timeout=0.5)
    except subprocess.TimeoutExpired:
        pass
    # Shell 可能先退出，同组子进程仍需清理。
    _signal_group(process, signal.SIGKILL)
    process.wait()


class JobUnavailable(Exception):
    """当前会话已关闭或达到运行上限。"""


class JobLease(Protocol):
    def close(self) -> None: ...


@dataclass
class ShellJob:
    id: str
    command: str
    process: subprocess.Popen
    output_path: Path
    workspace: Path
    read_output: Callable[[Path], str]
    started_at: float
    spool: subprocess.Popen | None = None
    background: bool = False
    state: Literal["running", "completed", "failed"] = "running"
    ended_at: float | None = None
    exit_code: int | None = None
    reason: str | None = None
    stopping: bool = False
    notifying: bool = False
    expiry: threading.Timer | None = None
    owner: JobOwner | None = None
    call_id: str | None = None
    origin_turn: str | None = None
    lease: JobLease | None = None
    output_identity: tuple[int, int] | None = None
    output_secrets: dict[str, str] | None = None

    def log_fields(self) -> dict[str, str | None]:
        owner = self.owner
        return {
            "job_id": self.id, "call_id": self.call_id, "origin_turn": self.origin_turn,
            "task_id": owner.task_id if owner else None, "sub_id": owner.sub_id if owner else None,
            "run_id": owner.run_id if owner else None,
        }

    def stop_process(self) -> None:
        if self.lease is None:
            stop_shell(self.process)
        else:
            self.lease.close()
            self.process.wait(timeout=3)

    def summary(self) -> str:
        status = f"退出码 {self.exit_code}" if self.exit_code is not None else ""
        if self.reason:
            status = f"{self.reason}，{status}"
        label = {"running": "运行中", "completed": "完成", "failed": "失败"}[self.state]
        return f"任务 #{self.id} {label}" + (f"（{status}）" if status else "")

    def finish_output(self) -> None:
        """收齐沙箱输出。脱离会话的后代持有管道时只关闭转存进程。"""
        if self.spool is not None:
            try:
                self.spool.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError):
                    self.spool.terminate()
                self.spool.wait()


class ShellJobs:
    """会话级内存表。启动、转后台和完成发布共享一把锁。"""

    def __init__(
        self, notify: Callable[[TaskNotification], None], *,
        max_running: int = MAX_RUNNING_JOBS, ttl: float = COMPLETED_JOB_TTL,
        managed_spawner: Callable[..., tuple[subprocess.Popen, JobLease]] | None = None,
        managed_output: Path | None = None,
        managed_result: Callable[[ShellJob], None] | None = None,
        retained_paths: Callable[[], frozenset[Path]] = frozenset,
        notification_wake: Callable[[], None] | None = None,
    ) -> None:
        self._notify = notify
        self._notification_wake = notification_wake
        self._max_running = max_running
        self._ttl = ttl
        self._lock = threading.Lock()
        self._entries: dict[str, ShellJob] = {}
        self._directory: tempfile.TemporaryDirectory | None = None
        self._next_id = 0
        self._closed = False
        self._managed_spawner = managed_spawner
        self._managed_output = managed_output
        self._managed_result = managed_result
        self._retained_paths = retained_paths

    def _job_id(self) -> str:
        self._next_id += 1
        return str(self._next_id)

    def _spool_output(self, sandboxed: bool) -> bool:
        return sandboxed and self._managed_spawner is None

    def __enter__(self) -> ShellJobs:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def start(
        self, args: str | list[str], *, shell: bool, cwd: Path, env: dict[str, str],
        command: str, read_output: Callable[[Path], str], sandboxed: bool,
        owner: JobOwner | None = None, call_id: str | None = None,
        read_owned_output: Callable[[Path, tuple[int, int]], str] | None = None,
        output_secrets: dict[str, str] | None = None,
    ) -> ShellJob:
        """启动前占用名额，保证所有前台进程都能安全转后台。"""
        with self._lock:
            if self._closed:
                raise JobUnavailable("PalBot 正在退出，无法启动命令")
            running = sum(job.state == "running" for job in self._entries.values())
            if running >= self._max_running:
                raise JobUnavailable(f"已达 {self._max_running} 个任务的运行上限，请先停止或等待")
            if self._directory is None and self._managed_output is None:
                home = Path.home() / ".palbot"
                home.mkdir(mode=0o700, exist_ok=True)
                self._directory = tempfile.TemporaryDirectory(prefix="shell-", dir=home)
            job_id = self._job_id()
            folder = self._managed_output or Path(self._directory.name)
            output = folder / f"{job_id}.log"
            spool = None
            lease = None
            try:
                fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as stream, ExitStack() as output_stack:
                    info = os.fstat(stream.fileno())
                    identity = (info.st_dev, info.st_ino)
                    sink = stream
                    if self._spool_output(sandboxed):
                        # 沙箱外的转存进程只搬运管道输出。
                        read_fd, write_fd = os.pipe()
                        source = output_stack.enter_context(os.fdopen(read_fd, "rb"))
                        sink = output_stack.enter_context(os.fdopen(write_fd, "wb"))
                        spool = subprocess.Popen(
                            ["/bin/cat"], stdin=source, stdout=stream,
                            stderr=subprocess.DEVNULL, start_new_session=True,
                        )
                    if self._managed_spawner is not None:
                        process, lease = self._managed_spawner(
                            args, shell=shell, cwd=cwd, env=env, stdout=sink,
                            output=output, job_id=job_id, owner=owner, call_id=call_id,
                            command=command,
                        )
                    else:
                        process = self._spawn(args, shell, cwd, env, sink)
            except BaseException:
                if spool is not None:
                    spool.wait()
                if self._managed_spawner is None:
                    output.unlink(missing_ok=True)
                raise
            def checked_output(path: Path) -> str:
                if read_owned_output is not None:
                    return read_owned_output(path, identity)
                return read_output(path)

            job = ShellJob(
                job_id, command, process, output, cwd, checked_output, time.monotonic(), spool,
                owner=owner, call_id=call_id or current_call(), origin_turn=current_turn(),
                lease=lease, output_identity=identity,
                output_secrets=output_secrets,
            )
            self._entries[job.id] = job
        event(logger, "job.start", **job.log_fields(), job_pid=process.pid)
        return job

    @staticmethod
    def _spawn(
        args: str | list[str], shell: bool, cwd: Path, env: dict[str, str], stdout: BinaryIO,
    ) -> subprocess.Popen:
        return subprocess.Popen(
            args, shell=shell, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
            stdout=stdout, stderr=subprocess.STDOUT, start_new_session=True,
        )

    def handoff(self, job: ShellJob) -> None:
        """交给看守等待，前台回合随后可继续。"""
        with self._lock:
            if self._closed:
                raise JobUnavailable("PalBot 正在退出，无法转后台")
            job.background = True
            threading.Thread(target=self._watch, args=(job,), daemon=True).start()
            event(logger, "job.background", **job.log_fields())

    def release_foreground(self, job: ShellJob) -> None:
        """前台命令结束或取消后释放文件与名额。"""
        if job.lease is not None and not job.background:
            job.lease.close()
            if job.process.poll() is not None:
                job.exit_code = job.process.returncode
                self._managed_result(job)
        with self._lock:
            if not job.background:
                self._entries.pop(job.id, None)
                if job.lease is None:
                    job.output_path.unlink(missing_ok=True)

    def has_pending_jobs(self) -> bool:
        with self._lock:
            return any(job.state == "running" or job.notifying for job in self._entries.values())

    def _watch(self, job: ShellJob) -> None:
        code = job.process.wait()
        job.finish_output()
        with self._lock:
            if self._closed or job.stopping:
                return
            if job.lease is not None:
                job.lease.close()
                job.exit_code = code
                self._managed_result(job)
            self._finish(job, code)
            output = job.read_output(job.output_path) if job.lease is None else ""
            # 内存消费者看到所有作业已结束时，完成通知也必须已经可取。
            job.notifying = True
        try:
            if job.lease is not None:
                self._notify(TaskNotification(job.summary()))
                return
            notice = TaskNotification(deliver_tool_output(
                f"{job.summary()}\n{output}", f"job-{job.id}-complete", job.workspace,
                retained_paths=self._retained_paths,
            ))
            self._notify(notice)
        finally:
            with self._lock:
                job.notifying = False
            if self._notification_wake is not None:
                self._notification_wake()

    def _finish(self, job: ShellJob, code: int, reason: str | None = None) -> None:
        job.state = "completed" if code == 0 and reason is None else "failed"
        job.ended_at = time.monotonic()
        job.exit_code = code
        job.reason = reason
        if job.lease is None:
            job.expiry = threading.Timer(self._ttl, self._expire, args=(job,))
            job.expiry.daemon = True
            job.expiry.start()
        # elapsed_ms 是单调时钟差值，不随系统墙钟调整。
        elapsed_ms = round((job.ended_at - job.started_at) * 1000)
        event(
            logger, "job.stop" if reason else "job.complete", **job.log_fields(),
            state=job.state, exit_code=code, reason=reason, elapsed_ms=elapsed_ms,
        )

    def _expire(self, job: ShellJob) -> None:
        with self._lock:
            self._entries.pop(job.id, None)
            job.output_path.unlink(missing_ok=True)

    def list_jobs(self, *, owner: JobOwner | None = None) -> str:
        """列出尚未过期的后台任务。"""
        with self._lock:
            rows = [
                f"{job.summary()} {job.command}" for job in self._entries.values()
                if job.background and job.owner == owner
            ]
        return "\n".join(rows) or "没有后台 Shell 任务"

    def output(self, job_id: str, *, owner: JobOwner | None = None) -> str:
        """读取指定任务当前的输出。"""
        job_id = job_id.strip().removeprefix("#")
        with self._lock:
            job = self._entries.get(job_id)
            if job is None or not job.background or job.owner != owner:
                if owner is not None:
                    raise JobUnavailable(f"未找到后台任务 #{job_id}")
                return f"未找到后台任务 #{job_id}"
            output = job.read_output(job.output_path)
            return f"{job.summary()}\n{output}"

    def stop(self, job_id: str, *, owner: JobOwner | None = None) -> str:
        """停止指定任务，并把结果交给主动发起停止的调用。"""
        job_id = job_id.strip().removeprefix("#")
        with self._lock:
            job = self._entries.get(job_id)
            if job is None or not job.background or job.owner != owner:
                if owner is not None:
                    raise JobUnavailable(f"未找到后台任务 #{job_id}")
                return f"未找到后台任务 #{job_id}"
            if job.state != "running" or job.process.poll() is not None or job.stopping:
                return f"{job.summary()}（进程已结束或正在停止）"
            job.stopping = True
        job.stop_process()
        job.finish_output()
        with self._lock:
            if not self._closed:
                if job.lease is not None:
                    job.exit_code = job.process.returncode
                    self._managed_result(job)
                self._finish(job, job.process.returncode, reason="killed")
            return f"已停止任务 #{job_id}"

    def close(self) -> None:
        """正式退出时阻止新任务，停止现有进程并删除输出。"""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            jobs = list(self._entries.values())
            self._entries.clear()
            running = [job for job in jobs if job.state == "running"]
            for job in running:
                if job.lease is not None:
                    job.lease.close()
            running = [job for job in running if job.lease is None]
            for job in running:
                _signal_group(job.process, signal.SIGTERM)
            deadline = time.monotonic() + 0.5
            for job in running:
                with suppress(subprocess.TimeoutExpired):
                    job.process.wait(timeout=max(0, deadline - time.monotonic()))
                _signal_group(job.process, signal.SIGKILL)
            for job in running:
                job.process.wait()
                job.finish_output()
            for job in jobs:
                if job.expiry is not None:
                    job.expiry.cancel()
            if self._directory is not None:
                self._directory.cleanup()
            event(logger, "job.shutdown", stopped_count=len(running))


class SharedShellJobs(ShellJobs):
    """五表运行时唯一的作业执行者。Worker 通过可信 Socket 借用同一组工具。"""

    def __init__(self, store: V1TaskStore, wake: Callable[[], None]) -> None:
        self.store = store
        self.wake = wake
        self.wake_worker: Callable[[str], None] | None = None
        # 和 Worker permit、停止意图共用。持有期间不等待真实命令或回收。
        self.permit_lock = threading.Lock()
        self.root = store.db_path.parent.resolve() / "shell-jobs"
        self.root.mkdir(mode=0o700, exist_ok=True)
        if self.root.resolve() != self.root or not self.root.is_dir():
            raise JobUnavailable("作业输出目录不可用")
        super().__init__(lambda _: None, managed_spawner=self._start_guard,
                         managed_output=self.root, managed_result=self._record_result)
        self._lock = threading.RLock()
        self._shutdown_requested = threading.Event()
        self._retry_results: dict[str, ShellJob] = {}

    def _job_id(self) -> str:
        return uuid4().hex

    def _spool_output(self, sandboxed: bool) -> bool:
        return sandboxed

    def _start_guard(
        self, args: str | list[str], *, shell: bool, cwd: Path, env: dict[str, str],
        stdout: BinaryIO, output: Path, job_id: str, owner: JobOwner | None,
        call_id: str | None, command: str,
    ) -> tuple[subprocess.Popen, socket.socket]:
        run_id = owner.run_id if owner else None
        agent_id = f"worker:{owner.sub_id}" if owner else "secretary"
        nonce = uuid4().hex
        child, lease = socket.socketpair()
        process = None
        registered = False
        try:
            with self.store._write() as db:
                count = db.execute(
                    f"SELECT count(*) FROM shell_jobs WHERE status IN ({ACTIVE_JOB_STATES})",
                ).fetchone()[0]
                if count >= self._max_running:
                    raise JobUnavailable("仍有作业占用执行名额，等待确认停写")
                if owner is not None:
                    run = self.store._run(db, owner.run_id)
                    task = self.store._task(db, run["task_id"])
                    if run["status"] != "running" or (run["task_id"], task["sub_id"]) != (
                        owner.task_id, owner.sub_id,
                    ):
                        raise JobUnavailable("所属班次已关闭作业入口")
                db.execute(
                    "INSERT INTO shell_jobs"
                    " (job_id,owner_agent_id,run_id,command,cwd,status,"
                    " background,nonce,output_path)"
                    " VALUES (?,?,?,?,?,'starting',0,?,?)",
                    (job_id, agent_id, run_id, redact_log_text(command), str(cwd), nonce,
                     str(output)),
                )
            registered = True
            # FD 与 Popen 只归管理者，命令本身不会继承租约。
            guard_env = worker_environment(env)
            if "PYTHONPATH" in os.environ:
                guard_env["PYTHONPATH"] = os.environ["PYTHONPATH"]
            # 子进程启动在事务外。
            with child:
                process = subprocess.Popen(
                    [sys.executable, "-m", "palbot.tasks.worker_shell", str(child.fileno()), nonce],
                    pass_fds=(child.fileno(),), start_new_session=True, env=guard_env,
                    stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.STDOUT,
                )
            lease.settimeout(3)
            if receive(lease) != {"pid": process.pid, "nonce": nonce}:
                raise JobUnavailable("作业看守身份确认失败")
            with self.permit_lock:
                if self._shutdown_requested.is_set():
                    raise JobUnavailable("PalBot 正在退出，作业未获许可")
                with self.store._write() as db:
                    if run_id is not None and self.store._run(db, run_id)["status"] != "running":
                        raise JobUnavailable("所属班次已关闭作业入口")
                    db.execute(
                        "UPDATE shell_jobs SET status='running',pid=?,pgid=?,"
                        " started_at=CURRENT_TIMESTAMP WHERE job_id=?",
                        (process.pid, process.pid, job_id),
                    )
                send(lease, {"args": args, "shell": shell, "cwd": str(cwd), "env": env})
            return process, lease
        except BaseException:
            child.close()
            lease.close()
            if process is not None:
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    # 这里只回收手上的看守子进程；许可失败的命令没有执行权。
                    process.kill()
                    process.wait(timeout=2)
            if registered:
                self._settle_guard(job_id, process.returncode if process else None)
            else:
                output.unlink(missing_ok=True)
            raise

    def handoff(self, job: ShellJob) -> None:
        with self._lock:
            if self._closed or job.stopping:
                raise JobUnavailable("作业正在停止")
            with self.store._write() as db:
                db.execute("UPDATE shell_jobs SET background=1 WHERE job_id=?", (job.id,))
            super().handoff(job)

    def _settle_guard(self, job_id: str, code: int | None) -> bool:
        from palbot.tasks.task_messages import record_job_result
        from palbot.tasks.worker_progress import job_tail

        with self.store._database() as db:
            row = db.execute("SELECT * FROM shell_jobs WHERE job_id=?", (job_id,)).fetchone()
        if row is None or row["status"] in ("completed", "failed", "stopped"):
            return True
        if row["pgid"] is not None and group_alive(row["pgid"]):
            with self.store._write() as db:
                changed = db.execute(
                    "UPDATE shell_jobs SET error_summary='作业组停写待核实'"
                    " WHERE job_id=? AND error_summary IS NOT '作业组停写待核实'",
                    (job_id,),
                ).rowcount
            if changed:
                event(logger, "job.stop_unconfirmed", level=logging.WARNING, job_id=job_id,
                      run_id=row["run_id"], pgid=row["pgid"])
            return False
        with self._lock:
            job = self._entries.get(job_id)
        tail = None
        message_id = None
        if row["background"] and job is not None and job.output_identity is not None:
            tail = job_tail(job.output_path, job.output_secrets or {}, expected=job.output_identity)
        with self.store._write() as db:
            current = db.execute("SELECT * FROM shell_jobs WHERE job_id=?", (job_id,)).fetchone()
            if current is None or current["status"] in ("completed", "failed", "stopped"):
                return True
            status = (
                "stopped" if current["status"] == "stopping" else
                "completed" if code == 0 else "failed"
            )
            reason = "后端中断，退出码未知" if code is None else None
            if current["background"]:
                db.execute(
                    "UPDATE shell_jobs SET status=?,exit_code=?,error_summary=?,"
                    " finished_at=CURRENT_TIMESTAMP WHERE job_id=?", (status, code, reason, job_id),
                )
                run_id = current["run_id"]
                recipient_available = run_id is None or (
                    code is not None and self.store._run(db, run_id)["status"] in (
                        "starting", "running", "stopping",
                    )
                )
                if recipient_available:
                    text = f"作业 #{job_id} {status}，退出码 {code if code is not None else '未知'}"
                    message_id = record_job_result(db, job_id, text + (f"\n{tail}" if tail else ""))
            else:
                db.execute("DELETE FROM shell_jobs WHERE job_id=?", (job_id,))
        fields = job.log_fields() if job else {
            "job_id": job_id, "run_id": current["run_id"],
        }
        event(logger, "job.settled", **fields, recipient_id=current["owner_agent_id"],
              status=status, exit_code=code, background=bool(current["background"]),
              message_id=message_id)
        if not current["background"]:
            output = Path(current["output_path"])
            if output.parent == self.root and output.name == f"{job_id}.log":
                output.unlink(missing_ok=True)
        if current["background"] and current["run_id"] is not None:
            if self.wake_worker is not None:
                self.wake_worker(current["run_id"])
        else:
            self.wake()
        return True

    def _record_result(self, job: ShellJob) -> None:
        confirmed = False
        try:
            confirmed = self._settle_guard(job.id, job.exit_code)
        except (OSError, sqlite3.Error, ValueError) as exc:
            with self._lock:
                if job.id not in self._retry_results:
                    event(logger, "job.settlement_pending", level=logging.WARNING,
                          **job.log_fields(), error_type=type(exc).__name__)
        with self._lock:
            if confirmed:
                self._retry_results.pop(job.id, None)
            else:
                self._retry_results[job.id] = job

    def _stop_jobs(self, jobs: list[ShellJob]) -> None:
        with self._lock:
            live = [job for job in jobs if job.state == "running" and not job.stopping]
            for job in live:
                job.stopping = True
            try:
                with self.store._write() as db:
                    for job in live:
                        db.execute(
                            f"UPDATE shell_jobs SET status='stopping' WHERE job_id=?"
                            f" AND status IN ({ACTIVE_JOB_STATES})", (job.id,),
                        )
            except (OSError, sqlite3.Error, ValueError):
                event(logger, "job.stop_store_pending", level=logging.WARNING)
            finally:
                for job in live:
                    job.lease.close()
        deadline = time.monotonic() + 3
        for job in live:
            with suppress(subprocess.TimeoutExpired):
                job.exit_code = job.process.wait(timeout=max(0, deadline - time.monotonic()))
                job.finish_output()
                with self._lock:
                    self._record_result(job)
                    self._finish(job, job.exit_code, reason="killed")

    def stop(self, job_id: str, *, owner: JobOwner | None = None) -> str:
        with self._lock:
            job = self._entries.get(job_id.strip().removeprefix("#"))
            if job is None or not job.background or job.owner != owner:
                raise JobUnavailable(f"未找到后台任务 #{job_id}")
            if job.state != "running":
                return job.summary()
            if job.process.poll() is not None and not job.stopping:
                return f"作业 #{job.id} 已退出，等待结算"
        self._stop_jobs([job])
        with self.store._database() as db:
            status = db.execute(
                "SELECT status FROM shell_jobs WHERE job_id=?", (job.id,),
            ).fetchone()
        if status is not None and status[0] == "stopped":
            return f"已停止任务 #{job.id}"
        return f"作业 #{job.id} 正在停止，等待停写核实"

    def stop_owner(self, owner: JobOwner) -> None:
        with self._lock:
            jobs = [job for job in self._entries.values() if job.owner == owner]
        self._stop_jobs(jobs)

    def owned_jobs(
        self, owner: JobOwner, *, wait: bool = True,
    ) -> list[ShellJob] | None:
        if not self._lock.acquire(blocking=wait):
            return None
        try:
            return [job for job in self._entries.values()
                    if job.owner == owner and job.state == "running"]
        finally:
            self._lock.release()

    def retry_exited(self) -> None:
        # SQLite 失败后监控线程仍能结束，下一轮调度补交确定已退出的事实。
        with self._lock:
            ended = list(self._retry_results.values())
        for job in ended:
            self._record_result(job)

    def reconcile(self, *, run_id: str | None = None, recovery: bool = False) -> None:
        """用活 Popen 或登记进程组的消失证明停写，重启后不向旧 PID 发信号。"""
        with self.store._database() as db:
            if recovery:
                rows = db.execute(
                    f"SELECT job_id FROM shell_jobs WHERE status IN ({ACTIVE_JOB_STATES})",
                ).fetchall()
            else:
                rows = db.execute(
                    f"SELECT job_id FROM shell_jobs WHERE status IN ({ACTIVE_JOB_STATES})"
                    " AND run_id IS ?", (run_id,),
                ).fetchall()
        for (job_id,) in rows:
            with self._lock:
                job = self._entries.get(job_id)
                if job is not None and (job.process.poll() is None or job.state == "running"):
                    continue
            self._settle_guard(job_id, job.process.returncode if job is not None else None)

    def request_shutdown(self) -> None:
        with self.permit_lock:
            if self._shutdown_requested.is_set():
                return
            self._shutdown_requested.set()
        with self._lock:
            self._closed = True
            leases = [job.lease for job in self._entries.values() if job.state == "running"]
            try:
                with self.store._write() as db:
                    db.execute(
                        f"UPDATE shell_jobs SET status='stopping'"
                        f" WHERE status IN ({ACTIVE_JOB_STATES}) AND run_id IS NULL",
                    )
            except (OSError, sqlite3.Error, ValueError):
                event(logger, "job.shutdown_store_pending", level=logging.WARNING)
            finally:
                for lease in leases:
                    lease.close()

    def close(self) -> None:
        self.request_shutdown()
        with self._lock:
            jobs = list(self._entries.values())
        self._stop_jobs(jobs)
        with self._lock:
            for job in jobs:
                if job.process.poll() is not None:
                    job.exit_code = job.process.returncode
                    self._record_result(job)
            self._entries.clear()
