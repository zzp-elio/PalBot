"""同一进程内调度回合、插话和后台通知，并维护主会话。"""

from __future__ import annotations

import fcntl
import hashlib
import logging
import os
import queue
import sqlite3
import threading
import time
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any
from uuid import uuid4

from openai import OpenAI

from palbot.config import isolate_memory_secrets, load_config, load_environment
from palbot.context.compaction import DREAM_IDLE_SECONDS, DREAM_TOKENS, Compactor
from palbot.context.session import (
    SessionFormatError,
    SessionMetadata,
    SessionWriteError,
    append_compaction,
    append_items,
    append_response_boundary,
    load_session,
)
from palbot.core.agent import RequestHistory, StreamIncompleteError, agent_loop
from palbot.core.turn_control import TurnControl, TurnInterrupted
from palbot.crons import CronRule, CronScheduler
from palbot.input import QueuedInput, merge_queued_inputs
from palbot.logs import (
    ToolResult,
    actor_value,
    app_logging,
    base_url_host,
    event,
    setup_logging,
    turn_context,
)
from palbot.media.store import DEFAULT_MEDIA_DIR, create_multimodal_message
from palbot.media.stt import Transcriber, prepare_transcriber
from palbot.media.tts import VoiceDelivery
from palbot.memory.client import MemoryClient, MemoryServiceError, PassiveRecall
from palbot.memory.memory_sync import MemorySync
from palbot.tasks.coordinator import V1TaskCoordinator
from palbot.tasks.jobs import (
    MAX_NOTIFICATION_WAKES,
    SharedShellJobs,
    ShellJobs,
    TaskInbox,
    TaskNotification,
)
from palbot.tasks.subagents import Subagents
from palbot.tasks.task_messages import AgentInbox, AgentMessage, record_cron_due, user_payload
from palbot.tasks.task_notifications import QUEUE_REASONS, V1TaskDispatch
from palbot.tasks.task_store import StopTarget, TaskStoreError, V1TaskStore
from palbot.tooling.browser_mcp import (
    BrowserInstallation,
    BrowserSession,
    BrowserSettings,
    BrowserUnavailable,
)
from palbot.tooling.output import clean_tool_results, prepare_tmp_dir
from palbot.tooling.skills import prepare_skills
from palbot.tooling.tavily_search import make_tavily_search
from palbot.tooling.tools import (
    ApprovalDecision,
    ApprovalRequest,
    FileDelivery,
    MessageDelivery,
    WebFetch,
    WebSearch,
    get_approval_handler,
    get_permission_mode,
    get_workspace,
    is_sandbox_terminal_enabled,
    redact_shell_output,
    set_approval_handler,
    set_permission_mode,
    set_sandbox_terminal,
    set_workspace,
)

logger = logging.getLogger(__name__)

APPROVAL_TIMEOUT = 300.0
INBOX_POLL_INTERVAL = 0.5
INBOX_COOLDOWN = 60.0


def _ignore(*_args: object) -> None:
    pass


@dataclass(eq=False)
class TurnView:
    """已有回合的展示回调。入口回调须自行切到各自的 UI 线程。"""

    user_item: Callable[[dict], None] = _ignore
    item: Callable[[dict], None] = _ignore
    started: Callable[[], None] = _ignore
    finished: Callable[[], None] = _ignore
    notice: Callable[[str], None] = _ignore
    notification: Callable[[TaskNotification], None] = _ignore
    text: Callable[[str, str | None], None] = _ignore
    delta: Callable[[str], None] = _ignore
    reasoning_delta: Callable[[str], None] = _ignore
    reasoning_done: Callable[[], None] = _ignore
    usage: Callable[[int, int], None] = _ignore
    reply: Callable[[str], None] = _ignore
    approval: Callable[[ApprovalRequest, TurnControl], ApprovalDecision] | None = None
    tool_call: Callable[[str, str], None] | None = None
    deliver_message: MessageDelivery | None = None
    deliver_file: FileDelivery | None = None
    deliver_voice: VoiceDelivery | None = None


class Runtime:
    def __init__(
        self,
        client: OpenAI | None,
        model: str,
        session_path: Path,
        history: list[dict],
        *,
        cache_key: str | None = None,
        dotenv_data: dict[str, str | None] | None = None,
        sandbox_read_paths: tuple[str, ...] = (),
        transcriber: Transcriber | None = None,
        skill_warnings: list[str] | None = None,
        search: WebSearch | None = None,
        fetch: WebFetch | None = None,
        agent_inbox: AgentInbox | None = None,
        cron_path: Path | None = None,
        session_metadata: SessionMetadata | None = None,
        memory: MemoryClient | None = None,
        memory_sync: MemorySync | None = None,
        passive_recall: PassiveRecall | None = None,
        browser: BrowserSettings | None = None,
    ) -> None:
        if agent_inbox is not None and agent_inbox.recipient_id != "secretary":
            raise ValueError("Runtime 需要秘书 Inbox")
        self.client = client
        self.model = model
        self.memory = memory if agent_inbox is not None else None
        self.memory_sync = memory_sync if self.memory is not None else None
        self.passive_recall = passive_recall if self.memory is not None else None
        self._core_snapshot = ""
        self.session_path = session_path
        self.history = history
        self.session_metadata = session_metadata or SessionMetadata()
        self.dotenv_data = dict(dotenv_data or {})
        self.compactor = Compactor(
            self.session_metadata, "secretary", self._save_compaction,
            partial(redact_shell_output, dotenv_data=self.dotenv_data),
            read_transcript=getattr(transcriber, "read_cached_transcript", None),
            before_summary=partial(self._consider_memory, force=True),
        ) if agent_inbox is not None else None
        self._last_activity = time.monotonic()
        self.sandbox_read_paths = sandbox_read_paths
        self.transcriber = transcriber
        self.skill_warnings = skill_warnings or []
        self.search = search
        self.fetch = fetch
        self.browser = BrowserSession(browser, "PalBot Secretary") if browser is not None else None
        self.v1_dispatch: V1TaskDispatch | None = None
        self.v1_tasks: V1TaskCoordinator | None = None
        digest = hashlib.sha256(str(session_path).encode("utf-8")).hexdigest()
        self.cache_key = cache_key or f"palbot-{digest[:12]}"
        self.request_history = RequestHistory()
        self._saved_count = len(history)
        self._snapshot_lock = threading.Lock()
        self._history_closed = False
        self._history_write_failed = False
        self._input: queue.SimpleQueue[tuple[QueuedInput, TurnView]] = queue.SimpleQueue()
        self._inbox = TaskInbox() if agent_inbox is None else None
        self.agent_inbox = agent_inbox
        self._processing: list[int] = []
        self._remember_source: dict[str, Any] | None = None
        self._inbox_history_ids = {item["message_id"] for item in history if "message_id" in item}
        self._inbox_wakes = MAX_NOTIFICATION_WAKES
        self._inbox_cooldown_until = 0.0
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self.jobs = (
            SharedShellJobs(agent_inbox.store, self.wake_inbox) if agent_inbox else
            ShellJobs(self.post_notification)
        )
        self.subagents = (
            Subagents(client, model, agent_inbox.store, self.jobs, search=search, fetch=fetch,
                      dotenv_data=self.dotenv_data)
            if client is not None and isinstance(self.jobs, SharedShellJobs) else None
        )
        self.crons = (
            CronScheduler(
                cron_path or agent_inbox.store.db_path.parent / "crons.json", self._cron_due,
            )
            if agent_inbox is not None else None
        )
        self._thread = threading.Thread(target=self._run, name="palbot-runtime", daemon=True)
        self._closed = False
        self._control: TurnControl | None = None
        self._active_view: TurnView | None = None
        self._approval_pending = False
        self._latest_view = TurnView()
        self._channel_views: dict[str, TurnView] = {}
        self._after_turn: Callable[[], None] | None = None

    def connect_workers(
        self, *, api_key: str, base_url: str, environment: Mapping[str, str],
        entrypoint: Sequence[str] = ("-m", "palbot.tasks.worker_main"),
        import_path: str | None = None, protected_paths: tuple[Path, ...] = (),
        history_root: Path | None = None,
        log_level: str = "INFO",
    ) -> V1TaskCoordinator:
        """在启动前把五表运行时接到真实 Worker 与唯一共享作业管理器。"""
        if self.agent_inbox is None or self._thread.ident is not None or self.v1_dispatch:
            raise ValueError("需在五表 Runtime 启动前装配 Worker")
        store = self.agent_inbox.store
        assert isinstance(self.jobs, SharedShellJobs)
        jobs = self.jobs
        if self.crons is not None:
            protected_paths += (self.crons.path.resolve(),)
        if self.memory_sync is not None:
            protected_paths += (self.memory_sync.path,)
        coordinator = V1TaskCoordinator(
            store, protected_paths=(self.session_path, jobs.root, *protected_paths),
            history_root=history_root,
        )
        db_path = store.db_path.resolve()
        protected = (self.session_path.resolve(), *(
            db_path.with_name(db_path.name + suffix) for suffix in ("", "-wal", "-shm", "-journal")
        ), *protected_paths)
        browser = self.browser.settings if self.browser is not None else None
        if browser is not None:
            protected += (browser.install.path,)
        self.v1_dispatch = V1TaskDispatch(
            coordinator, jobs, self.wake_inbox, model=self.model, api_key=api_key,
            base_url=base_url, environment=environment, entrypoint=entrypoint,
            import_path=import_path, protected_paths=protected,
            search=self.search, fetch=self.fetch, subagents=self.subagents, log_level=log_level,
            browser=browser, browser_approve=self._approve_worker_browser,
        )
        self.v1_tasks = coordinator
        return coordinator

    def start(self, view: TurnView) -> None:
        """在入口就绪后启动唯一回合线程。"""
        if self.agent_inbox is not None:
            self._last_activity = self.compactor.clock()
            interrupted = self.agent_inbox.recover_interrupted()
            self._mark_interrupted_history()
            if interrupted:
                event(logger, "inbox.recover_interrupted", level=logging.WARNING,
                      count=interrupted)
            self._wake.set()
        self._latest_view = view
        self._channel_views.setdefault("local", view)
        if self.crons is not None:
            try:
                self.crons.start()
            except (OSError, ValueError, OverflowError) as exc:
                self.crons = None
                error_type = type(exc).__name__
                event(logger, "cron.startup_failed", level=logging.WARNING, error_type=error_type)
                view.notice(f"定时任务不可用：加载 crons.json 失败（{error_type}）。"
                            "请检查规则文件后重启 PalBot。")
        if self.v1_dispatch is not None:
            self.v1_dispatch.start()
        set_approval_handler(self._approve)
        if self.memory_sync is not None:
            self.memory_sync.start()
        self._thread.start()

    def finish_then(self, callback: Callable[[], None]) -> None:
        """完成当前回合后通知本地入口退出，停止接受后续输入。"""
        with self._lock:
            active = self._control is not None
            if active:
                self._after_turn = callback
            else:
                self._closed = True
                self._wake.set()
        if not active:
            callback()

    def stop(self) -> None:
        """立即停收并请求中断，供界面退出时调用。"""
        dispatch = self.v1_dispatch
        if dispatch is not None:
            dispatch.stop()
        with self._lock:
            self._closed = True
            self._wake.set()
        self.cancel()
        if self.memory_sync is not None:
            self.memory_sync.stop()
        if isinstance(self.jobs, SharedShellJobs):
            self.jobs.request_shutdown()

    def close(self) -> None:
        """停止运行时、回收 ShellJobs，并等待回合结束。"""
        self.stop()
        if self.memory_sync is not None:
            self.memory_sync.close()
        if self.crons is not None:
            self.crons.close()
        if self.subagents is not None:
            self.subagents.close()
        self.jobs.close()
        close_search = getattr(self.search, "close", None)
        if callable(close_search):
            close_search()
        if self._thread.ident is not None:
            self._thread.join(timeout=3)
            # 即使 SDK 卡在读取，释放进程锁前也要停止后续历史写入。
            with self._snapshot_lock:
                self._history_closed = True
            if get_approval_handler() == self._approve:
                set_approval_handler(None)
        dispatch = self.v1_dispatch
        if dispatch is not None:
            dispatch.close()

    @property
    def busy(self) -> bool:
        with self._lock:
            if self.agent_inbox is not None:
                return self._control is not None or (
                    not self._closed and self.agent_inbox.has_pending_user()
                )
            return self._control is not None or (not self._closed and not self._input.empty())

    @property
    def stopping(self) -> bool:
        with self._lock:
            return self._control is not None and self._control.cancelled

    def snapshot(self) -> list[dict]:
        """只取已经写完的历史项，供 TUI 手动刷新。"""
        with self._snapshot_lock:
            return self.history[:self._saved_count]

    def submit(
        self, text: str, view: TurnView, attachments: list[Path] | None = None,
    ) -> bool:
        """提交用户输入，返回它是否在忙碌时作为插话排队。"""
        if self.agent_inbox is not None:
            return self._submit_v1(text, view, attachments)
        with self._lock:
            if self._closed or self._after_turn is not None:
                return False
            queued = self._control is not None or not self._input.empty()
            self._latest_view = view
            self._inbox.user_spoke()
            item = QueuedInput(text.strip(), attachments or [])
            self._input.put((item, view))
            self._wake.set()
            return queued

    def _submit_v1(self, text: str, view: TurnView, attachments: list[Path] | None) -> bool:
        if not text.strip() and not attachments:
            return False
        # 现有组装器把媒体放本地，消息表只保存原文与引用。
        try:
            item = create_multimodal_message(text.strip(), attachments=attachments)
        except (ValueError, OSError) as exc:
            event(logger, "input.attachment_rejected", level=logging.WARNING, source="local",
                  attachment_count=len(attachments or ()), error_type=type(exc).__name__)
            view.notice(redact_shell_output(str(exc), self.dotenv_data))
            return False
        content = user_payload(item)
        try:
            with self._lock:
                if self._closed or self._after_turn is not None:
                    return False
                queued = self._control is not None or self.agent_inbox.has_pending_user()
                message_id = self.agent_inbox.enqueue_user(
                    f"tui:{uuid4().hex}", content["text"], media=content.get("media"),
                )
                event(logger, "inbox.accepted", message_id=message_id, source="local",
                      text_chars=len(content["text"]),
                      attachment_count=len(content.get("media", ())),
                      attachment_types=sorted({part["type"] for part in content.get("media", ())}))
                self._latest_view = view
                self._channel_views["local"] = view
                self.wake_inbox()
                return queued
        except (OSError, sqlite3.Error, TaskStoreError) as exc:
            detail = redact_shell_output(str(exc), self.dotenv_data)
            view.notice(f"输入未能登记。{detail}")
            return False

    def _cron_due(self, rule: CronRule) -> None:
        assert self.agent_inbox is not None and rule.next_at is not None
        with self.agent_inbox.store._write() as db:
            message_id = record_cron_due(db, rule.cron_id, rule.next_at, rule.instruction)
            inserted = db.total_changes > 0
        event(logger, "cron.due_registered", level=logging.INFO if inserted else logging.DEBUG,
              cron_id=rule.cron_id, due_at=rule.next_at, message_id=message_id, inserted=inserted)
        self.wake_inbox()

    def wake_inbox(self) -> None:
        """生产者在事务提交后提示秘书检查持久输入。"""
        self._wake.set()

    @property
    def task_handlers_stopped(self) -> bool:
        dispatch = self.v1_dispatch
        return not self._thread.is_alive() and (dispatch is None or dispatch.finished)

    def cancel(self) -> bool:
        """请求中止当前回合，保留队列中的插话。"""
        with self._lock:
            control = self._control
        if control is None:
            return False
        control.cancel()
        return True

    def command(self, text: str, view: TurnView) -> str | None:
        """分派两个入口共用的状态命令。None 表示普通用户输入。"""
        cmd, _, argument = text.partition(" ")
        if cmd in ("/tasks", "/task", "/task_stop"):
            self.mark_spoke(view)
            return self.task_command(cmd, argument.split())
        arg = argument.strip().lower()
        if cmd not in ("/mode", "/sandbox") and text not in (
            "/manual", "/default", "/turbo", "/cancel",
        ):
            return None
        self.mark_spoke(view)
        if text == "/cancel":
            return "正在停止本回合。" if self.cancel() else "当前没有进行中的回合。"
        if text == "/mode":
            sb = "开启 (ON)" if is_sandbox_terminal_enabled() else "关闭 (OFF)"
            return f"当前审批模式: {get_permission_mode()} | 终端内核沙箱: {sb}"
        if cmd == "/mode" or text in ("/manual", "/default", "/turbo"):
            mode = arg if cmd == "/mode" else cmd[1:]
            descriptions = {
                "manual": "本会话未授权的工具操作需人工审批",
                "default": "只读命令放行，变更与未知命令需审批",
                "turbo": "自动放行，安全底线仍生效",
            }
            if mode not in descriptions:
                return f"未知模式: {mode}，可选: manual | default | turbo"
            set_permission_mode(mode)
            return f"已切换审批模式为 {mode}。{descriptions[mode]}。"
        if cmd == "/sandbox":
            enabled = not is_sandbox_terminal_enabled() if not arg else arg in (
                "1", "true", "on", "yes", "enable", "open",
            )
            set_sandbox_terminal(enabled)
            return f"终端内核沙箱已{'开启 (ON)' if enabled else '关闭 (OFF)'}。"
        return None

    @staticmethod
    def stop_notice(status: str) -> str:
        return {
            "stopping": "已请求停止，等待核实停写。",
            "stopped": "该班已停止。",
            "unconfirmed": "该班停写待核实。",
        }.get(status, "该班已结束或不是当前班。")

    def task_command(self, command: str, args: list[str]) -> str:
        tasks = self.v1_tasks
        if tasks is None:
            return "当前入口的任务服务不可用。"
        try:
            if command == "/tasks" and not args:
                rows = tasks.list_tasks()["tasks"]
                lines = [f"{row['task_id']} · {row['title']}" for row in rows]
                return "\n".join(lines) or "没有任务。"
            if command == "/task" and len(args) == 1:
                task = tasks.get_task(args[0])
                run = task["active_run"] or task["queued_run"] or task["latest_run"]
                if run is None:
                    return f"{task['title']} · 暂无班次"
                lines = [task["title"], f"{run['run_id']} · {run['status']}"]
                if run.get("queue_reason"):
                    lines.append(QUEUE_REASONS.get(run["queue_reason"], run["queue_reason"]))
                if run.get("error_summary"):
                    lines.append(run["error_summary"])
                if (live := task.get("live_progress")) and live.get("stage"):
                    lines.append(f"当前动作 {live['stage']} {live.get('label') or ''}".strip())
                return "\n".join(lines)
            if command == "/task_stop" and len(args) == 2:
                task_id, run_id = args
                result = tasks.stop_task_run(
                    task_id, False, target=StopTarget(task_id, run_id, None),
                )
                return self.stop_notice(result["status"])
        except TaskStoreError as exc:
            return str(exc)
        return "用法 /tasks、/task <任务ID>、/task_stop <任务ID> <班次ID>"

    def register_view(self, channel: str, view: TurnView) -> None:
        """装配阶段为重启后仍 pending 的渠道输入注册回复入口。"""
        with self._lock:
            self._channel_views[channel] = view

    def mark_spoke(self, view: TurnView, *, channel: str | None = None) -> None:
        """更新后台通知的目标入口。"""
        with self._lock:
            self._latest_view = view
            if self.compactor is not None:
                self._last_activity = self.compactor.clock()
            if channel is not None:
                self._channel_views[channel] = view

    def _message_view(self, message: AgentMessage) -> TurnView:
        channel = "telegram" if message.dedupe_key.startswith("tg:") else "local"
        return self._channel_views.get(channel, self._latest_view)

    def post_notification(self, notice: TaskNotification) -> None:
        """通知按最近的入口展示，并进入原有后台任务收件箱。"""
        with self._lock:
            if self._closed:
                return
            view = self._latest_view
            if self.agent_inbox is None:
                self._inbox.put(notice)
                self._wake.set()
        view.notification(notice)

    def _approve(self, request: ApprovalRequest) -> ApprovalDecision:
        return self._approve_in_view(self._active_view, request, self._control)

    def _approve_worker_browser(
        self, request: ApprovalRequest, control: TurnControl,
    ) -> ApprovalDecision:
        return self._approve_in_view(self._latest_view, request, control)

    def _approve_in_view(
        self, view: TurnView | None, request: ApprovalRequest, control: TurnControl | None,
    ) -> ApprovalDecision:
        if view is None or view.approval is None or control is None:
            return "reject"
        control.raise_if_cancelled()
        with self._lock:
            # Telegram 的现有审批只持有一个请求，并发时不能覆盖另一项审批。
            if self._closed or self._approval_pending:
                return "reject"
            self._approval_pending = True
        try:
            decision = view.approval(request, control)
        except TurnInterrupted:
            raise
        except Exception as exc:
            event(
                logger, "approval.unavailable", level=logging.WARNING, exc_info=True,
                stack_only=True, error_type=type(exc).__name__, error_code="callback_failed",
            )
            return "reject"
        finally:
            with self._lock:
                self._approval_pending = False
        control.raise_if_cancelled()
        return decision

    def _drain_inputs(self, *, by_view: bool = False) -> list[tuple[QueuedInput, TurnView]]:
        batch = []
        while not self._input.empty():
            batch.append(self._input.get_nowait())
        if by_view and batch:
            first_view = batch[0][1]
            for index, (_, view) in enumerate(batch):
                if view is not first_view:
                    for entry in batch[index:]:
                        self._input.put(entry)
                    self._wake.set()
                    return batch[:index]
        return batch

    def _steer(self) -> list[QueuedInput]:
        with self._lock:
            if self._closed:
                return []
            inputs = [msg for msg, _view in self._drain_inputs()]
            return inputs

    def _check_history_writable(self) -> None:
        if self._history_closed:
            raise TurnInterrupted()
        if self._history_write_failed:
            raise SessionWriteError("会话写入已暂停，请重启 PalBot")

    def _save(self, item: dict) -> None:
        with self._snapshot_lock:
            # Agent 先往内存追加，再要求写盘。失败时移除尚未写成的尾项。
            try:
                self._check_history_writable()
                append_items(self.session_path, [item], durable=self.agent_inbox is not None)
            except (OSError, SessionFormatError, sqlite3.Error, TaskStoreError) as exc:
                if self.agent_inbox is not None and isinstance(exc, (OSError, SessionFormatError)):
                    self._history_write_failed = True
                del self.history[self._saved_count:]
                raise
            else:
                self._saved_count = len(self.history)

    def _append(self, item: dict) -> None:
        self.history.append(item)
        self._save(item)

    def _save_response_boundary(
        self, input_tokens: int | None, output_tokens: int | None,
    ) -> None:
        with self._snapshot_lock:
            self._check_history_writable()
            try:
                append_response_boundary(
                    self.session_path, self.session_metadata, self._saved_count,
                    input_tokens, output_tokens,
                )
            except (OSError, SessionFormatError):
                self._history_write_failed = True
                raise

    def _save_compaction(
        self, boundary_id: str, summary: str, control: TurnControl | None,
    ) -> None:
        with self._snapshot_lock:
            self._check_history_writable()
            if self._closed:
                raise TurnInterrupted()
            if control is not None:
                control.raise_if_cancelled()
            try:
                append_compaction(self.session_path, self.session_metadata, boundary_id, summary)
            except (OSError, SessionFormatError):
                self._history_write_failed = True
                raise
        event(logger, "compaction.checkpoint_saved", boundary_id=boundary_id)
        self._refresh_memory_core(trigger="compaction", boundary_id=boundary_id)

    def _refresh_memory_core(self, *, trigger: str = "startup",
                             boundary_id: str | None = None) -> None:
        if self.memory is None:
            return
        started = time.monotonic()
        try:
            self._core_snapshot = self.memory.read_core()
        except MemoryServiceError as exc:
            event(logger, "memory.core_unavailable", level=logging.WARNING, reason=str(exc),
                  trigger=trigger, boundary_id=boundary_id,
                  snapshot="retained" if self._core_snapshot else "empty",
                  elapsed_ms=round((time.monotonic() - started) * 1000))
        else:
            event(logger, "memory.core_snapshot", trigger=trigger, boundary_id=boundary_id,
                  snapshot="updated" if self._core_snapshot else "empty")

    def _memory_core(self) -> str:
        return self._core_snapshot

    def _consider_memory(self, *, force: bool = False) -> None:
        if self.memory_sync is not None and not self._history_write_failed:
            self.memory_sync.consider(force=force, compaction_id=actor_value("compaction_id"))

    def _pending_v1(self) -> list[AgentMessage]:
        now = time.monotonic()
        cooling = self._inbox_wakes == 0 and now < self._inbox_cooldown_until
        return self.agent_inbox.pending(user_only=cooling)

    def _keep_durable_inbox_item(self, item: dict) -> None:
        # JSONL 已同步后就保留原文位置，即使 SQLite 的后续确认尚未成功。
        identity = item["message_id"]
        if identity not in self._inbox_history_ids:
            self.history.append(item)
            self._inbox_history_ids.add(identity)
            self._saved_count = len(self.history)

    def _accept_v1(self, messages: list[AgentMessage], view: TurnView, *, idle: bool) -> set[str]:
        if not messages:
            return set()
        items = []
        for message in messages:
            with self._snapshot_lock:
                self._check_history_writable()
                try:
                    item = self.agent_inbox.write_history(
                        self.session_path, message, on_durable=self._keep_durable_inbox_item,
                    )
                except (SessionWriteError, SessionFormatError) as exc:
                    self._history_write_failed = True
                    event(logger, "inbox.history_failed", level=logging.ERROR,
                          message_id=message.message_id, error_type=type(exc).__name__)
                    raise
            items.append(item)
        ids = [message.message_id for message in messages]
        try:
            self.agent_inbox.claim(ids)
        except (sqlite3.Error, TaskStoreError) as exc:
            event(logger, "inbox.claim_failed", level=logging.ERROR, message_ids=ids[:20],
                  count=len(ids), error_type=type(exc).__name__)
            raise
        self._processing.extend(ids)
        event(logger, "inbox.claimed", recipient_id=self.agent_inbox.recipient_id,
              message_ids=ids[:20], count=len(ids), mode="initial" if idle else "steer",
              kinds=sorted({message.kind for message in messages}))
        if self.passive_recall is not None:
            self.passive_recall.accepted(len(self.history))
        if any(message.kind == "user_input" for message in messages):
            self._inbox_wakes = MAX_NOTIFICATION_WAKES
        elif idle:
            self._inbox_wakes = max(0, self._inbox_wakes - 1)
            if self._inbox_wakes == 0:
                self._inbox_cooldown_until = time.monotonic() + INBOX_COOLDOWN
        for message, item in zip(messages, items, strict=True):
            if message.kind == "user_input":
                self._remember_source = item
            view.user_item(item)
        return {item["message_id"] for item in items}

    def _inject_v1(self, view: TurnView) -> set[str]:
        # 工具结果配对闭合后可接同一入口的插话，其他入口留给自己的回合。
        pending = self._pending_v1()
        with self._lock:
            messages = [msg for msg in pending if msg.kind != "cron_due"
                        and (msg.kind != "user_input" or self._message_view(msg) is view)]
        self._accept_v1(messages, view, idle=False)
        return {message.history_id for message in pending}

    def _mark_interrupted_history(self) -> None:
        interrupted = self.agent_inbox.interrupted_history_ids()
        if interrupted:
            with self._snapshot_lock:
                for index, item in enumerate(self.history):
                    if item.get("message_id") in interrupted:
                        self.history[index] = {**item, "interrupted": True}

    def _interrupt_v1(self, reason: str) -> None:
        if self.agent_inbox is not None and self._processing:
            try:
                self._settle_v1(reason)
                self._mark_interrupted_history()
            except (sqlite3.Error, TaskStoreError):
                event(logger, "inbox.interrupt_failed", level=logging.ERROR, exc_info=True,
                      stack_only=True)

    def _settle_v1(self, error_summary: str | None = None) -> None:
        if not self._processing:
            return
        count = self.agent_inbox.finish(self._processing, error_summary=error_summary)
        event(logger, "inbox.settled", recipient_id=self.agent_inbox.recipient_id,
              message_ids=self._processing[:20], count=count, claimed_count=len(self._processing),
              status="interrupted" if error_summary else "handled", reason=error_summary)

    def _idle_dream(self) -> None:
        compactor, inbox, client = self.compactor, self.agent_inbox, self.client
        if (compactor is None or inbox is None or client is None
                or (self.session_metadata.context_tokens or 0) < DREAM_TOKENS):
            return
        now = compactor.clock()
        if inbox.has_unfinished():
            self._last_activity = now
            return
        with self._lock:
            if (self._closed or now < compactor.retry_at
                    or now - self._last_activity < DREAM_IDLE_SECONDS):
                return
            control = TurnControl()
            self._control = control
        try:
            compactor.maintain(
                client, self.model, self.history, (), control, trigger="dream",
                should_yield=inbox.has_unfinished,
            )
        except TurnInterrupted:
            pass
        finally:
            self._last_activity = compactor.clock()

    def _run(self) -> None:
        try:
            self._run_turns()
        finally:
            if self.browser is not None:
                self.browser.close(abort=True)

    def _run_turns(self) -> None:
        self._refresh_memory_core()
        last_error = None
        while True:
            inbox = self.agent_inbox
            self._wake.wait(INBOX_POLL_INTERVAL if inbox is not None else None)
            with self._lock:
                if self._closed:
                    return
                self._wake.clear()
                batch = self._drain_inputs(by_view=True) if inbox is None else []
                notices = self._inbox.drain() if self._inbox is not None else []
                wake = (not batch and bool(notices) and self.client is not None
                        and self._inbox.allow_wake())
                view = batch[0][1] if batch else self._latest_view
                control = TurnControl() if batch or wake else None
                self._control, self._active_view = control, view

            with ExitStack() as diagnostic:
                try:
                    if inbox is not None:
                        if self._history_write_failed or self.client is None:
                            continue
                        if not (messages := self._pending_v1()):
                            self._idle_dream()
                            continue
                        with self._lock:
                            if self._closed:
                                return
                            if messages[0].kind == "cron_due":
                                view, messages = self._latest_view, messages[:1]
                            else:
                                user = next((m for m in messages if m.kind == "user_input"), None)
                                view = self._message_view(user) if user else self._latest_view
                                messages = [
                                    m for m in messages if m.kind != "cron_due"
                                    and (m.kind != "user_input" or self._message_view(m) is view)
                                ]
                            control = TurnControl()
                            self._control, self._active_view = control, view
                        diagnostic.enter_context(turn_context())
                        initial_ids = self._accept_v1(messages, view, idle=True)
                        self._turn(view, control, initial_ids)
                        last_error = None
                        continue
                    for notice in notices:
                        self._append(notice.history_item())
                    if control is not None:
                        diagnostic.enter_context(turn_context())
                        if batch and not self._accept(batch, view):
                            continue
                        self._turn(view, control)
                        last_error = None
                except TurnInterrupted:
                    self._interrupt_v1("秘书回合已取消")
                    view.notice("已中断本回合。")
                except StreamIncompleteError as exc:
                    self._interrupt_v1("模型响应未完整结束")
                    view.notice(redact_shell_output(str(exc), self.dotenv_data))
                except Exception as exc:
                    self._interrupt_v1(f"秘书回合异常：{type(exc).__name__}")
                    message = redact_shell_output(str(exc), self.dotenv_data)
                    error = f"请求异常：{type(exc).__name__}: {message}"
                    if self._history_write_failed:
                        error += "\n会话写入已暂停，请重启 PalBot。"
                    if inbox is None or error != last_error or self._processing:
                        event(logger, "app.turn_failed", level=logging.ERROR,
                              error_type=type(exc).__name__,
                              history_paused=self._history_write_failed,
                              exc_info=True, stack_only=True)
                        view.notice(error)
                    last_error = error
                finally:
                    self._processing.clear()
                    self._remember_source = None
                    with self._lock:
                        self._control = self._active_view = None
                        after_turn, self._after_turn = self._after_turn, None
                        if after_turn is not None:
                            self._closed = True
                            self._wake.set()
                    if control is not None:
                        if self.compactor is not None:
                            self._last_activity = self.compactor.clock()
                        view.finished()
                    if after_turn is not None:
                        after_turn()

    def _accept(self, batch: list[tuple[QueuedInput, TurnView]], view: TurnView) -> bool:
        combined = merge_queued_inputs(msg for msg, _view in batch)
        try:
            item = create_multimodal_message(combined.text, attachments=combined.attachments)
        except ValueError as exc:
            view.notice(redact_shell_output(str(exc), self.dotenv_data))
            return False
        except Exception:
            event(logger, "input.attachment_dropped", level=logging.WARNING,
                  exc_info=True, stack_only=True, reason="assembly_error",
                  count=len(combined.attachments))
            if not combined.text:
                view.notice("媒体读取失败。")
                return False
            item = {"role": "user", "content": combined.text}
        self._append(item)
        view.user_item(item)
        return True

    def _spawn_subagent(self, instruction: str) -> str:
        scope = self.v1_tasks.task_files if self.v1_tasks is not None else None
        db_path = self.agent_inbox.store.db_path.resolve()
        protected = (self.session_path.resolve(), self.jobs.root, *(
            db_path.with_name(db_path.name + suffix) for suffix in ("", "-wal", "-shm", "-journal")
        ))
        if scope is not None:
            protected += (*scope.protected_paths, scope.history_root)
        if self.memory_sync is not None:
            protected += (self.memory_sync.path,)
        return self.subagents.spawn(instruction, get_workspace(), protected_paths=protected)

    def _remember(self, content: str) -> ToolResult:
        if self._remember_source is None or self._history_write_failed:
            return ToolResult("未安排记忆：本回合没有可用的已落盘用户输入。",
                              outcome="unavailable", error_code="memory_source_unavailable")
        assert self.memory_sync is not None
        return self.memory_sync.queue_remember(content, self._remember_source)

    def _turn(
        self, view: TurnView, control: TurnControl, initial_inbox_ids: Collection[str] = (),
    ) -> None:
        if self.client is None:
            view.notice("API 客户端未初始化，无法发起网络请求。")
            return

        view.started()
        final_text: list[str] = []

        def save(item: dict[str, Any]) -> None:
            self._save(item)
            view.item(item)
            # 工具轮次可能也有未标 phase 的正文，等下一段最终答复。
            if item.get("type") == "function_call":
                final_text.clear()

        def on_text(text: str, phase: str | None) -> None:
            view.text(text, phase)
            if phase != "commentary":
                final_text.append(text)

        agent_loop(
            self.client, self.model, self.history, save, on_text, view.delta,
            jobs=self.jobs, cache_key=self.cache_key, drain_steer=self._steer,
            on_reasoning_delta=view.reasoning_delta, on_reasoning_done=view.reasoning_done,
            on_usage=view.usage, on_tool_call=view.tool_call, control=control,
            dotenv_data=self.dotenv_data, sandbox_read_paths=self.sandbox_read_paths,
            session_path=self.session_path, request_history=self.request_history,
            transcriber=self.transcriber,
            drain_notifications=self._inbox.drain if self._inbox is not None else None,
            deliver_message=view.deliver_message, deliver_file=view.deliver_file,
            deliver_voice=view.deliver_voice,
            search=self.search, fetch=self.fetch, tasks=self.v1_tasks,
            spawn=self._spawn_subagent if self.subagents is not None else None, crons=self.crons,
            before_request=partial(self._inject_v1, view) if self.agent_inbox is not None else None,
            initial_inbox_ids=initial_inbox_ids, compactor=self.compactor,
            on_response_boundary=(
                self._save_response_boundary if self.agent_inbox is not None else None
            ),
            inbox_inputs=self.agent_inbox is not None,
            memory=self.memory, core_snapshot=self._memory_core,
            remember=(self._remember if self.memory_sync is not None
                      and self.memory_sync.accepting_remember() else None),
            passive_recall=self.passive_recall,
            browser=self.browser,
        )
        if self.agent_inbox is not None:
            self._settle_v1()
        if final_text:
            view.reply("\n\n".join(final_text))
        self._consider_memory()


@contextmanager
def instance_lock() -> Iterator[None]:
    """先锁定进程，再读取可能需要修复的会话文件。"""
    path = Path.home() / ".palbot" / "palbot.lock"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("PalBot 已在运行。请先退出当前实例。") from None
        yield


@contextmanager
def open_runtime(
    ui: str, *, task_db_path: Path | None = None, task_root: Path | None = None,
    dotenv_path: Path | str | None = None,
) -> Iterator[Runtime]:
    """所有启动方式共用配置、初始化与清理。"""
    with instance_lock():
        dotenv_data = load_environment() if dotenv_path is None else load_environment(dotenv_path)
        browser_token = os.environ.pop("PALBOT_BROWSER_EXTENSION_TOKEN", None)
        if browser_token:
            dotenv_data["PALBOT_BROWSER_EXTENSION_TOKEN"] = browser_token
        try:
            config = load_config()
        finally:
            isolate_memory_secrets(dotenv_data)
        setup_logging(dotenv_data, level=config.log_level)
        memory = None
        if config.memory is not None:
            try:
                memory = MemoryClient(
                    config.memory, redact=partial(redact_shell_output, dotenv_data=dotenv_data),
                )
            except MemoryServiceError as exc:
                event(logger, "memory.config_unavailable", level=logging.WARNING, reason=str(exc))
        settings = config.memory
        event(logger, "memory.config",
              outcome="enabled" if memory else ("unavailable" if config.memory_requested
                                                 else "disabled"),
              host=base_url_host(settings.base_url) if settings else None,
              bm25=settings.bm25_enabled if settings else None,
              passive=settings.passive_enabled if settings else None,
              threshold=settings.extract_soft_tokens if settings else None)
        skill_warnings = prepare_skills(config.builtin_skills)
        browser = None
        if config.browser is not None:
            try:
                installed = BrowserInstallation.load(Path.home() / ".palbot/browser-mcp")
                browser = BrowserSettings(installed, config.browser, browser_token)
            except BrowserUnavailable as exc:
                skill_warnings.append(str(exc))
        transcriber = prepare_transcriber(config, DEFAULT_MEDIA_DIR)
        set_workspace(config.workspace_dir)
        set_permission_mode(config.permission_mode)
        set_sandbox_terminal(config.sandbox_terminal)
        data_dir = Path.home() / ".palbot"
        store = V1TaskStore(
            task_db_path or data_dir / "tasks-v1.sqlite", task_root or data_dir / "tasks",
        )
        runtime = None
        service = None
        try:
            loaded = load_session(config.session_path)
            retained = {
                data_dir.resolve(), config.session_path.resolve(), DEFAULT_MEDIA_DIR.resolve(),
                store.task_root, store.db_path.resolve(),
            }
            clean_tool_results(config.workspace_dir, retained=retained)
            prepare_tmp_dir(config.workspace_dir, retained=retained)
            service = make_tavily_search()
            memory_sync = (
                MemorySync(
                    config.session_path, memory,
                    read_transcript=getattr(transcriber, "read_cached_transcript", None),
                ) if memory is not None else None
            )
            runtime = Runtime(
                OpenAI(api_key=config.api_key, base_url=config.base_url),
                config.model, config.session_path, loaded.history, agent_inbox=AgentInbox(store),
                session_metadata=loaded.metadata,
                cron_path=data_dir / "crons.json",
                dotenv_data=dotenv_data, sandbox_read_paths=config.sandbox_read_paths,
                transcriber=transcriber, skill_warnings=skill_warnings,
                search=service, fetch=None if service is None else service.fetch,
                memory=memory, memory_sync=memory_sync,
                browser=browser,
                passive_recall=(
                    PassiveRecall(memory) if memory is not None and memory.settings.passive_enabled
                    else None
                ),
            )
            runtime.connect_workers(
                api_key=config.api_key, base_url=config.base_url, environment=os.environ,
                log_level=config.log_level,
            )
            with app_logging(logger, ui, config, config.session_path, len(loaded.history)):
                yield runtime
        finally:
            try:
                if runtime is None:
                    if service is not None:
                        service.close()
                    store.close()
                else:
                    runtime.close()
                    stopped = runtime.task_handlers_stopped
                    if stopped:
                        store.close()
                    event(logger, "app.stopped", ui=ui, task_handlers_stopped=stopped)
            except Exception as exc:
                event(logger, "app.cleanup_failed", level=logging.ERROR, ui=ui,
                      error_type=type(exc).__name__)
                raise
