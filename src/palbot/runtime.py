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
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any
from uuid import uuid4

from openai import OpenAI

from palbot.agent import RequestHistory, StreamIncompleteError, agent_loop
from palbot.config import load_config, load_environment
from palbot.input import QuestionReply, QueuedInput, merge_queued_inputs
from palbot.jobs import (
    MAX_NOTIFICATION_WAKES,
    SharedShellJobs,
    ShellJobs,
    TaskInbox,
    TaskNotification,
)
from palbot.logs import app_logging, event, setup_logging
from palbot.media import DEFAULT_MEDIA_DIR, create_multimodal_message
from palbot.output import RESULT_RETENTION_SECONDS, clean_tool_results, prepare_tmp_dir
from palbot.session import append_durable_item, append_items, load_history
from palbot.skills import prepare_skills
from palbot.stt import Transcriber, prepare_transcriber
from palbot.task_messages import AgentInbox, AgentMessage, TurnReceipts
from palbot.task_notifications import TaskDispatch, TaskNotifications, V1TaskDispatch
from palbot.task_store import TaskStore, TaskStoreError
from palbot.tasks import TaskCoordinator, V1TaskCoordinator
from palbot.tavily_search import make_tavily_search
from palbot.telegram_inbox import TelegramInbox
from palbot.tools import (
    ApprovalDecision,
    ApprovalRequest,
    FileDelivery,
    MessageDelivery,
    WebFetch,
    WebSearch,
    get_approval_handler,
    get_permission_mode,
    is_sandbox_terminal_enabled,
    redact_shell_output,
    set_approval_handler,
    set_permission_mode,
    set_sandbox_terminal,
    set_workspace,
)
from palbot.turn_control import TurnControl, TurnInterrupted
from palbot.worker_runtime import WorkerSupervisor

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
    enqueue_reply: Callable[[str, str], None] | None = None
    approval: Callable[[ApprovalRequest, TurnControl], ApprovalDecision] | None = None
    tool_call: Callable[[str, str], None] | None = None
    deliver_message: MessageDelivery | None = None
    deliver_file: FileDelivery | None = None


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
        tasks: TaskCoordinator | None = None,
        workers: WorkerSupervisor | None = None,
        task_dispatch: TaskDispatch | None = None,
        agent_inbox: AgentInbox | None = None,
    ) -> None:
        if agent_inbox is not None and (
            agent_inbox.recipient_id != "secretary"
            or any(part is not None for part in (tasks, workers, task_dispatch))
        ):
            raise ValueError("五表秘书循环需要独立的 Secretary Inbox")
        self.client = client
        self.model = model
        self.session_path = session_path
        self.history = history
        self.dotenv_data = dict(dotenv_data or {})
        self.sandbox_read_paths = sandbox_read_paths
        self.transcriber = transcriber
        self.skill_warnings = skill_warnings or []
        self.search = search
        self.fetch = fetch
        self.tasks = tasks
        self.telegram_inbox = TelegramInbox(tasks.store) if tasks is not None else None
        self.workers = workers
        self.task_dispatch = task_dispatch
        self.v1_dispatch: V1TaskDispatch | None = None
        self.v1_tasks: V1TaskCoordinator | None = None
        self.task_notifications = (
            TaskNotifications(task_dispatch.tasks, session_path) if task_dispatch else None
        )
        self._turn_receipts: TurnReceipts | None = None
        self._turn_item_index = 0
        self._task_attachments: list[str] = []
        digest = hashlib.sha256(str(session_path).encode("utf-8")).hexdigest()
        self.cache_key = cache_key or f"palbot-{digest[:12]}"
        self.request_history = RequestHistory()
        self._saved_count = len(history)
        self._snapshot_lock = threading.Lock()
        self._history_closed = False
        self._input: queue.SimpleQueue[tuple[QueuedInput, TurnView]] = queue.SimpleQueue()
        self._inbox = TaskInbox()
        self.agent_inbox = agent_inbox
        self._processing: list[int] = []
        self._inbox_history_ids = {item["message_id"] for item in history if "message_id" in item}
        self._inbox_wakes = MAX_NOTIFICATION_WAKES
        self._inbox_cooldown_until = 0.0
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self.jobs = (
            SharedShellJobs(agent_inbox.store, self.wake_inbox) if agent_inbox else
            ShellJobs(self.post_notification,
                      retained_paths=tasks.store.retained_paths if tasks else frozenset)
        )
        self._thread = threading.Thread(target=self._run, name="palbot-runtime", daemon=True)
        self._closed = False
        self._control: TurnControl | None = None
        self._active_view: TurnView | None = None
        self._latest_view = TurnView()
        self._after_turn: Callable[[], None] | None = None

    def connect_workers(
        self, *, api_key: str, base_url: str, environment: Mapping[str, str],
        entrypoint: Sequence[str] = ("-m", "palbot.worker_main"),
        import_path: str | None = None, protected_paths: tuple[Path, ...] = (),
    ) -> V1TaskCoordinator:
        """在启动前把五表运行时接到真实 Worker 与唯一共享作业管理器。"""
        if self.agent_inbox is None or self._thread.ident is not None or self.v1_dispatch:
            raise ValueError("需在五表 Runtime 启动前装配 Worker")
        store = self.agent_inbox.store
        coordinator = V1TaskCoordinator(store)
        assert isinstance(self.jobs, SharedShellJobs)
        jobs = self.jobs
        db_path = store.db_path.resolve()
        protected = (self.session_path.resolve(), *(
            db_path.with_name(db_path.name + suffix) for suffix in ("", "-wal", "-shm", "-journal")
        ), *protected_paths)
        self.v1_dispatch = V1TaskDispatch(
            coordinator, jobs, self.wake_inbox, model=self.model, api_key=api_key,
            base_url=base_url, environment=environment, entrypoint=entrypoint,
            import_path=import_path, protected_paths=protected,
        )
        self.v1_tasks = coordinator
        return coordinator

    def start(self, view: TurnView) -> None:
        """在入口就绪后启动唯一回合线程。"""
        if self.agent_inbox is not None:
            interrupted = self.agent_inbox.recover_interrupted()
            self._mark_interrupted_history()
            if interrupted:
                event(logger, "inbox.recover_interrupted", level=logging.WARNING,
                      count=interrupted)
            self._wake.set()
        self._latest_view = view
        if self.v1_dispatch is not None:
            self.v1_dispatch.start()
        set_approval_handler(self._approve)
        self._thread.start()
        if self.task_dispatch is not None:
            self.task_dispatch.start()
            self._wake.set()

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
        dispatch = self.v1_dispatch or self.task_dispatch
        if dispatch is not None:
            dispatch.stop()
        elif self.workers is not None:
            self.workers.request_shutdown()
        with self._lock:
            self._closed = True
            self._wake.set()
        self.cancel()
        if isinstance(self.jobs, SharedShellJobs):
            self.jobs.request_shutdown()

    def close(self) -> None:
        """停止运行时、回收 ShellJobs，并等待回合结束。"""
        self.stop()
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
        dispatch = self.v1_dispatch or self.task_dispatch
        if dispatch is not None:
            dispatch.close()
        elif self.workers is not None:
            self.workers.close()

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
        *, source_ids: tuple[str, ...] = (), question_reply: QuestionReply | None = None,
        telegram_prepared: bool = False,
    ) -> bool:
        """提交用户输入，返回它是否在忙碌时作为插话排队。"""
        if self.agent_inbox is not None:
            if source_ids or question_reply is not None or telegram_prepared:
                raise TaskStoreError("Telegram 入口尚未接入 V1 Inbox")
            return self._submit_v1(text, view, attachments)
        with self._lock:
            if self._closed or self._after_turn is not None:
                return False
            if self.tasks is not None and source_ids:
                if telegram_prepared:
                    accepted = self.telegram_inbox.handoff(source_ids)
                else:
                    accepted = self.tasks.messages.accept_telegram(source_ids)
                if not accepted:
                    return False
            queued = self._control is not None or not self._input.empty()
            self._latest_view = view
            self._inbox.user_spoke()
            if self.task_notifications is not None:
                self.task_notifications.user_spoke.set()
            item = QueuedInput(text.strip(), attachments or [], list(source_ids),
                               [question_reply] if question_reply else [])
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
            view.notice(redact_shell_output(str(exc), self.dotenv_data))
            return False
        content = item["content"]
        media = None
        if isinstance(content, list):
            media = [block for block in content if block["type"] != "input_text"]
            content = "\n".join(block["text"] for block in content
                                if block["type"] == "input_text")
        try:
            with self._lock:
                if self._closed or self._after_turn is not None:
                    return False
                queued = self._control is not None or self.agent_inbox.has_pending_user()
                self.agent_inbox.enqueue_user(f"tui:{uuid4().hex}", content, media=media)
                self._latest_view = view
                self.wake_inbox()
                return queued
        except (OSError, sqlite3.Error, TaskStoreError) as exc:
            detail = redact_shell_output(str(exc), self.dotenv_data)
            view.notice(f"输入未能登记。{detail}")
            return False

    def wake_inbox(self) -> None:
        """生产者在事务提交后提示秘书检查持久输入。"""
        self._wake.set()

    def wake_task_notifications(self) -> None:
        if self.task_notifications is not None and not self._closed:
            self._wake.set()

    @property
    def task_handlers_stopped(self) -> bool:
        dispatch = self.v1_dispatch or self.task_dispatch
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

    def mark_spoke(self, view: TurnView) -> None:
        """更新后台通知的目标入口。"""
        with self._lock:
            self._latest_view = view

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
        view, control = self._active_view, self._control
        if view is None or view.approval is None or control is None:
            return "reject"
        control.raise_if_cancelled()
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
            self._task_attachments.extend(
                str(path.resolve()) for msg in inputs for path in msg.attachments
            )
            return inputs

    def _save(self, item: dict) -> None:
        with self._snapshot_lock:
            if self._history_closed:
                raise TurnInterrupted()
            # Agent 先往内存追加，再要求写盘。失败时移除尚未写成的尾项。
            try:
                receipts = self._turn_receipts
                if receipts is not None:
                    self._turn_item_index += 1
                    identity = f"{receipts.identity}:item:{self._turn_item_index}"
                    if mids := item.get("source_message_ids"):
                        item.update(receipts.messages.write_telegram_history(
                            self.session_path, identity, tuple(mids), item,
                        ))
                        receipts.sources.extend(mid for mid in mids if mid not in receipts.sources)
                    elif receipts.sources:
                        item["message_id"] = identity
                        append_durable_item(self.session_path, item)
                        receipts.result_ref = identity
                    else:
                        append_items(self.session_path, [item])
                else:
                    append_items(self.session_path, [item], durable=self.agent_inbox is not None)
            except (OSError, sqlite3.Error, TaskStoreError):
                del self.history[self._saved_count:]
                raise
            else:
                self._saved_count = len(self.history)

    def _append(self, item: dict) -> None:
        self.history.append(item)
        self._save(item)

    def _pending_v1(self) -> list[AgentMessage]:
        now = time.monotonic()
        cooling = self._inbox_wakes == 0 and now < self._inbox_cooldown_until
        return self.agent_inbox.pending(user_only=cooling)

    def _accept_v1(self, messages: list[AgentMessage], view: TurnView, *, idle: bool) -> None:
        if not messages:
            return
        items = []
        for message in messages:
            with self._snapshot_lock:
                if self._history_closed:
                    raise TurnInterrupted()
                item = self.agent_inbox.write_history(self.session_path, message)
                identity = item["message_id"]
                if identity not in self._inbox_history_ids:
                    self.history.append(item)
                    self._inbox_history_ids.add(identity)
                    self._saved_count = len(self.history)
            items.append(item)
        ids = [message.message_id for message in messages]
        self.agent_inbox.claim(ids)
        self._processing.extend(ids)
        if any(message.kind == "user_input" for message in messages):
            self._inbox_wakes = MAX_NOTIFICATION_WAKES
        elif idle:
            self._inbox_wakes = max(0, self._inbox_wakes - 1)
            if self._inbox_wakes == 0:
                self._inbox_cooldown_until = time.monotonic() + INBOX_COOLDOWN
        for item in items:
            view.user_item(item)

    def _inject_v1(self, view: TurnView) -> None:
        # before_request 在一整批工具结果闭合后执行。正常最终回复后留给下一回合。
        self._accept_v1(self._pending_v1(), view, idle=False)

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
                self.agent_inbox.finish(self._processing, error_summary=reason)
                self._mark_interrupted_history()
            except (sqlite3.Error, TaskStoreError):
                event(logger, "inbox.interrupt_failed", level=logging.ERROR, exc_info=True,
                      stack_only=True)

    def _run(self) -> None:
        last_error = None
        while True:
            inbox = self.agent_inbox
            self._wake.wait(INBOX_POLL_INTERVAL if inbox is not None else None)
            with self._lock:
                if self._closed:
                    return
                self._wake.clear()
                batch = self._drain_inputs(by_view=True)
                notices = self._inbox.drain()
                wake = (
                    not batch and bool(notices) and self.client is not None
                    and self._inbox.allow_wake()
                )
                view = batch[0][1] if batch else self._latest_view
                control = TurnControl() if batch or wake else None
                self._control, self._active_view = control, view

            try:
                if inbox is not None:
                    if self.client is None or not (messages := self._pending_v1()):
                        continue
                    with self._lock:
                        if self._closed:
                            return
                        view = self._latest_view
                        control = TurnControl()
                        self._control, self._active_view = control, view
                    self._accept_v1(messages, view, idle=True)
                    self._turn(view, control)
                    last_error = None
                    continue
                self._turn_receipts = (
                    TurnReceipts(self.tasks.messages, telegram=True)
                    if self.tasks is not None and batch and (
                        self.task_dispatch is not None
                        or any(msg.source_message_ids for msg, _ in batch)
                    ) else None
                )
                self._turn_item_index = 0
                self._task_attachments.clear()
                if not batch and self.task_notifications is not None:
                    for item in self.task_notifications.stage():
                        if not any(i.get("message_id") == item["message_id"] for i in self.history):
                            with self._snapshot_lock:
                                self.history.append(item)
                                self._saved_count = len(self.history)
                for notice in notices:
                    self._append(notice.history_item())
                if control is not None:
                    if batch and not self._accept(batch, view):
                        continue
                    self._turn(view, control)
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
                if inbox is None or error != last_error or self._processing:
                    view.notice(error)
                last_error = error
            finally:
                self._processing.clear()
                self._turn_receipts = None
                with self._lock:
                    self._control = self._active_view = None
                    after_turn, self._after_turn = self._after_turn, None
                    if after_turn is not None:
                        self._closed = True
                        self._wake.set()
                if control is not None:
                    view.finished()
                if after_turn is not None:
                    after_turn()

    def _accept(self, batch: list[tuple[QueuedInput, TurnView]], view: TurnView) -> bool:
        combined = merge_queued_inputs(msg for msg, _view in batch)
        self._task_attachments.extend(str(p.resolve()) for p in combined.attachments)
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
        combined.add_metadata(item)
        self._append(item)
        view.user_item(item)
        return True

    def _turn(self, view: TurnView, control: TurnControl) -> None:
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

        receipts = self._turn_receipts
        before_request = receipts.before_request if receipts else None
        if self.agent_inbox is not None:
            before_request = partial(self._inject_v1, view)
        try:
            agent_loop(
                self.client, self.model, self.history, save, on_text, view.delta,
                jobs=self.jobs, cache_key=self.cache_key, drain_steer=self._steer,
                on_reasoning_delta=view.reasoning_delta, on_reasoning_done=view.reasoning_done,
                on_usage=view.usage, on_tool_call=view.tool_call, control=control,
                dotenv_data=self.dotenv_data, sandbox_read_paths=self.sandbox_read_paths,
                session_path=self.session_path, request_history=self.request_history,
                transcriber=self.transcriber, drain_notifications=self._inbox.drain,
                deliver_message=view.deliver_message,
                deliver_file=view.deliver_file,
                search=self.search,
                fetch=self.fetch,
                tasks=self.v1_tasks or self.tasks,
                before_request=before_request,
                on_request_ready=receipts.request_ready if receipts else None,
                before_effect=receipts.before_effect if receipts else None,
                on_effect_saved=receipts.effect_saved if receipts else None,
                input_attachments=lambda: tuple(self._task_attachments),
                include_latest_question_replies=receipts is not None,
                inbox_inputs=self.agent_inbox is not None,
            )
            if final_text and receipts is not None and view.enqueue_reply is not None:
                view.enqueue_reply(receipts.identity, "\n\n".join(final_text))
                final_text.clear()
        except TurnInterrupted:
            if receipts:
                receipts.finish(status="cancelled")
            raise
        except Exception:
            if receipts:
                receipts.finish(status="failed")
            raise
        else:
            if receipts:
                receipts.finish(status="finished")
            if self.agent_inbox is not None:
                self.agent_inbox.finish(self._processing)
        if final_text:
            view.reply("\n\n".join(final_text))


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
        config = load_config()
        setup_logging(dotenv_data, level=config.log_level)
        skill_warnings = prepare_skills(config.builtin_skills)
        transcriber = prepare_transcriber(config, DEFAULT_MEDIA_DIR)
        set_workspace(config.workspace_dir)
        set_permission_mode(config.permission_mode)
        set_sandbox_terminal(config.sandbox_terminal)
        client = OpenAI(api_key=config.api_key, base_url=config.base_url)
        data_dir = Path.home() / ".palbot"
        store = TaskStore(
            task_db_path or data_dir / "tasks.sqlite", task_root or data_dir / "tasks",
        )
        workers = None
        runtime = None
        try:
            service = make_tavily_search()
            tasks = TaskCoordinator(store)
            workers = WorkerSupervisor(tasks)
            workers.recover()
            task_dispatch = None
            if ui == "telegram":
                task_dispatch = TaskDispatch(
                    tasks, workers, model=config.model, api_key=config.api_key,
                    base_url=config.base_url, environment=os.environ,
                    protected_paths=(config.session_path.resolve(),),
                )
            tasks.messages.recover_interrupted()
            tasks.messages.recover_history_handoffs()
            tasks.outbox.recover_sending()
            tasks.artifacts.recover()
            tasks.outbox.reject_unavailable_deliveries()
            retained = store.retained_paths() | {
                config.session_path.resolve(), DEFAULT_MEDIA_DIR.resolve(), workers.root,
                store.task_root, tasks.artifacts.root, store.backup_root, store.db_path.resolve(),
            }
            clean_tool_results(config.workspace_dir, retained=retained)
            prepare_tmp_dir(config.workspace_dir, retained=retained)
            TelegramInbox(store).clear_consumed_payloads()
            tasks.outbox.retain_payloads(
                tasks.artifacts.root / "telegram-outgoing",
                cutoff=time.time() - RESULT_RETENTION_SECONDS,
            )
            history = load_history(config.session_path)
            unhandled = tasks.messages.unhandled_telegram_ids()
            for item in history:
                if unhandled.intersection(item.get("source_message_ids", ())):
                    item["input_source"] = "recovered_unhandled_telegram"
            runtime = Runtime(
                client, config.model, config.session_path, history,
                dotenv_data=dotenv_data, sandbox_read_paths=config.sandbox_read_paths,
                transcriber=transcriber, skill_warnings=skill_warnings,
                search=service,
                fetch=None if service is None else service.fetch,
                tasks=tasks,
                workers=workers,
                task_dispatch=task_dispatch,
            )
            with app_logging(logger, ui, config, config.session_path, len(history)):
                try:
                    yield runtime
                finally:
                    runtime.close()
        finally:
            # 超时后监督线程可能仍在交接。账本无常驻连接，不能提前封住它的写入。
            if (
                (workers is None or workers.finished.is_set())
                and (runtime is None or runtime.task_handlers_stopped)
                and not store.active_worker_ids()
            ):
                store.close()
