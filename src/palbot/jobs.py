"""管理当前 PalBot 进程拥有的 Shell 子进程和后台任务。"""

from __future__ import annotations

import logging
import os
import queue
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from html import escape, unescape
from pathlib import Path
from typing import BinaryIO, Literal, Protocol

from palbot.logs import event
from palbot.output import deliver_tool_output
from palbot.tool_context import JobOwner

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
    expiry: threading.Timer | None = None
    owner: JobOwner | None = None
    call_id: str | None = None
    lease: JobLease | None = None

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
    ) -> None:
        self._notify = notify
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

    def __enter__(self) -> ShellJobs:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def start(
        self, args: str | list[str], *, shell: bool, cwd: Path, env: dict[str, str],
        command: str, read_output: Callable[[Path], str], sandboxed: bool,
        owner: JobOwner | None = None, call_id: str | None = None,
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
            self._next_id += 1
            job_id = str(self._next_id)
            folder = self._managed_output or Path(self._directory.name)
            output = folder / f"{job_id}.log"
            spool = None
            lease = None
            try:
                fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as stream:
                    if self._managed_spawner is not None:
                        process, lease = self._managed_spawner(
                            args, shell=shell, cwd=cwd, env=env, stdout=stream,
                            output=output, job_id=job_id, owner=owner, call_id=call_id,
                        )
                    elif sandboxed:
                        # Seatbelt 保持拒写私有目录，沙箱外的进程只把管道转存到文件。
                        read_fd, write_fd = os.pipe()
                        with os.fdopen(read_fd, "rb") as source, os.fdopen(write_fd, "wb") as sink:
                            spool = subprocess.Popen(
                                ["/bin/cat"], stdin=source, stdout=stream,
                                stderr=subprocess.DEVNULL, start_new_session=True,
                            )
                            process = self._spawn(args, shell, cwd, env, sink)
                    else:
                        process = self._spawn(args, shell, cwd, env, stream)
            except BaseException:
                if spool is not None:
                    spool.wait()
                if self._managed_spawner is None:
                    output.unlink(missing_ok=True)
                raise
            job = ShellJob(
                job_id, command, process, output, cwd, read_output, time.monotonic(), spool,
                owner=owner, call_id=call_id, lease=lease,
            )
            self._entries[job.id] = job
        event(logger, "job.start", job_id=job.id, pid=process.pid)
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
            event(logger, "job.background", job_id=job.id)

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
            return any(job.state == "running" for job in self._entries.values())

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
        if job.lease is not None:
            self._notify(TaskNotification(job.summary()))
            return
        notice = TaskNotification(deliver_tool_output(
            f"{job.summary()}\n{output}", f"job-{job.id}-complete", job.workspace,
            retained_paths=self._retained_paths,
        ))
        self._notify(notice)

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
            logger, "job.stop" if reason else "job.complete", job_id=job.id,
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
