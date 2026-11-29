"""Telegram owner 私聊。后端工作由同一进程内的 Runtime 执行。"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import queue
import sqlite3
import threading
import time
from collections import deque
from collections.abc import Callable, Coroutine, Iterator
from concurrent.futures import CancelledError, TimeoutError
from contextlib import contextmanager, nullcontext, suppress
from contextvars import Context
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4

import httpx
from telegram import (
    Bot,
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputFile,
    LinkPreviewOptions,
    Message,
    Update,
)
from telegram.error import (
    BadRequest,
    Forbidden,
    InvalidToken,
    NetworkError,
    RetryAfter,
    TelegramError,
)
from telegram.ext import Application, ContextTypes

from palbot.logs import actor_context, actor_value, current_turn, event, turn_context
from palbot.media import create_multimodal_message
from palbot.output import read_regular
from palbot.runtime import APPROVAL_TIMEOUT, Runtime, TurnView
from palbot.task_messages import user_payload
from palbot.task_store import TaskStoreError
from palbot.telegram_format import MESSAGE_LIMIT, format_short_message
from palbot.telegram_inbox import Receipt, TelegramInbox
from palbot.telegram_media import (
    MediaRejected,
    download_attachments,
    media_descriptor,
    receive_attachments,
)
from palbot.tools import (
    ApprovalDecision,
    ApprovalRequest,
    FileDeliveryError,
    UserFile,
    approval_session_description,
    redact_shell_output,
    wait_for_message_delivery,
)
from palbot.turn_control import TurnControl, TurnInterrupted

logger = logging.getLogger(__name__)

_TYPING_INTERVAL = 4
_ALBUM_WINDOW = 0.8
_FILE_TIMEOUT = 300.0
_PHOTO_LIMIT = 10 * 1024 * 1024
_DOCUMENT_LIMIT = 50 * 1024 * 1024
_CAPTION_LIMIT = 1024
_PHOTO_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")
_PHOTO_REJECTIONS = ("photo invalid dimensions", "photo too big", "file is too big")
_NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
_COMMANDS = (
    ("mode", "查看或切换审批模式"),
    ("turbo", "切换到 Turbo 模式"),
    ("default", "切换到 Default 模式"),
    ("manual", "切换到 Manual 模式"),
    ("sandbox", "开关终端沙箱"),
    ("cancel", "取消当前回合"),
    ("start", "了解这个入口"),
    ("help", "查看可用命令"),
)
_TASK_COMMANDS = (
    ("tasks", "列出后台任务"),
    ("task", "查看任务，参数为任务 ID"),
    ("task_stop", "请求停止，参数为任务 ID 和班次 ID"),
)
_RETIRED_COMMANDS = frozenset(("/inbox", "/outbox", "/task_approve", "/task_reject",
                               "/task_continue", "/task_pause", "/task_close"))
_LOCAL_COMMANDS = frozenset(f"/{name}" for name, _ in (*_COMMANDS, *_TASK_COMMANDS)) | (
    _RETIRED_COMMANDS | {"/exit", "/quit"}
)
_SEND_ATTEMPTS = 3
_MEDIA_ATTEMPTS = 2
_MAX_RETRY_WAIT = 8.0
_MAX_QUEUED_REPLIES = 64
_HELP = "这里连接的是和终端里同一个 PalBot。可以发送文字、图片、语音或音频。\n\n" + "\n".join(
    f"/{name} · {description}" for name, description in _COMMANDS
)
_CHOICES: tuple[tuple[str, ApprovalDecision], ...] = (
    ("允许一次", "once"), ("本会话允许", "session"), ("拒绝", "reject"),
)
_APPROVAL_RESULT = {"once": "已允许一次", "session": "本会话已允许", "reject": "已拒绝"}
_APPROVAL_EXPIRED = "审批已过期"
_APPROVAL_CANCELLED = "审批已取消"
_APPROVAL_RESULT_SPACE = max(
    map(len, (*_APPROVAL_RESULT.values(), _APPROVAL_EXPIRED, _APPROVAL_CANCELLED)),
) + len("\n\n")


@dataclass(frozen=True)
class TelegramConfig:
    token: str = field(repr=False)
    owner_id: int = field(repr=False)


def load_telegram_config() -> tuple[TelegramConfig | None, str | None]:
    """从环境读取可选身份，错误信息不带配置值。"""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    owner = os.environ.get("OWNER_ID", "").strip()
    if not token or not owner:
        return None, "Telegram 未启用。请同时设置 TELEGRAM_BOT_TOKEN 和 OWNER_ID。"
    try:
        return TelegramConfig(token, int(owner)), None
    except ValueError:
        return None, "Telegram 未启用。OWNER_ID 必须是整数。"


def _elapsed_ms(started: float) -> int:
    return round((time.monotonic() - started) * 1000)


def _chunks(text: str, limit: int) -> Iterator[str]:
    for start in range(0, len(text), limit):
        yield text[start:start + limit]


def _failure_reason(exc: BaseException) -> str:
    # PTB 和 HTTPX 的异常可能含 Bot API 地址或代理凭证。
    if isinstance(exc, FileDeliveryError):
        return str(exc)
    if isinstance(exc, InvalidToken):
        return "机器人凭证无效"
    if isinstance(exc, (Forbidden, BadRequest)):
        return "Telegram 拒绝了请求"
    if isinstance(exc, NetworkError):
        return "网络连接失败"
    return "通信异常"


@dataclass
class _PendingApproval:
    key: str
    result: asyncio.Future[ApprovalDecision]
    control: TurnControl
    deadline: float
    message_id: int | None = None


@dataclass
class _Incoming:
    messages: list[Message]
    ready_at: float


@dataclass(frozen=True)
class _Outgoing:
    delivery_id: str
    turn_id: str | None
    text: str
    formatted: bool
    keyboard: InlineKeyboardMarkup | None


class TelegramEntrance:
    def __init__(
        self, config: TelegramConfig, runtime: Runtime, report: Callable[[str], None],
    ) -> None:
        self.config = config
        self.runtime = runtime
        self._report = report
        self._thread = threading.Thread(target=self._thread_main, name="palbot-telegram")
        self._on_unexpected_exit: Callable[[], None] | None = None
        self._closing = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._shutdown: asyncio.Event | None = None
        self._app: Application | None = None
        self._inbox = (TelegramInbox(runtime.agent_inbox.store, runtime.v1_tasks)
                       if runtime.agent_inbox is not None else None)
        self._scope = f"{config.token.partition(':')[0]}:{config.owner_id}"
        self._sending = asyncio.Lock()
        self._outbound: set[asyncio.Task] = set()
        self._outgoing: queue.Queue[_Outgoing] = queue.Queue(maxsize=_MAX_QUEUED_REPLIES)
        self._sender: asyncio.Task[None] | None = None
        self._incoming: deque[_Incoming] = deque()
        self._receiver: asyncio.Task[None] | None = None
        self._pending: _PendingApproval | None = None
        self._turn_active = False
        self._typing: asyncio.Task[None] | None = None
        self.view = TurnView(
            started=lambda: self._schedule(self._start_turn),
            finished=lambda: self._schedule(self._end_turn),
            text=self._post_commentary,
            reply=self._post_reply,
            notice=self._post_turn_notice,
            # 共享 Shell 的结束提示在私聊中只显示摘要。
            notification=lambda notice: self.post(notice.text.split("\n", 1)[0]),
            approval=self.approve,
            deliver_message=self._deliver_user_message,
            deliver_file=self._deliver_user_file,
            deliver_voice=self._deliver_voice,
        )
        self.runtime.register_view("telegram", self.view)

    def start(self, *, on_unexpected_exit: Callable[[], None] | None = None) -> None:
        """启动独立线程和事件循环。"""
        self._on_unexpected_exit = on_unexpected_exit
        self._thread.start()

    def close(self) -> None:
        """停止长轮询并回收线程。"""
        self._closing.set()
        if self._loop is not None and self._shutdown is not None:
            with suppress(RuntimeError):
                self._loop.call_soon_threadsafe(self._shutdown.set)
        if self._thread.ident is not None:
            self._thread.join()

    def _thread_main(self) -> None:
        # 只写本模块的安全诊断。PTB 调试日志可能打印带 token 的请求参数。
        logging.getLogger("telegram").setLevel(logging.CRITICAL + 1)
        try:
            asyncio.run(self._run())
        except Exception as exc:
            self._error("服务异常退出", exc)
        else:
            if not self._closing.is_set():
                message = "Telegram 服务意外结束。"
                logger.warning("%s", message)
                self._report(message)
        finally:
            self._loop = None
            if not self._closing.is_set() and self._on_unexpected_exit is not None:
                self._on_unexpected_exit()

    def _error(self, action: str, exc: BaseException) -> None:
        message = f"Telegram {action}（{_failure_reason(exc)}）。"
        logger.warning("%s", message)
        self._report(message)

    async def _run(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._shutdown = asyncio.Event()
        if self._closing.is_set():
            return
        serve = asyncio.create_task(self._serve())
        stop = asyncio.create_task(self._shutdown.wait())
        try:
            await asyncio.wait((serve, stop), return_when=asyncio.FIRST_COMPLETED)
            if serve.done():
                serve.result()
        finally:
            stop.cancel()
            serve.cancel()
            with suppress(asyncio.CancelledError):
                await serve

    async def _serve(self) -> None:
        while not self._closing.is_set():
            try:
                await self._poll()
                return
            except BadRequest:
                raise
            except NetworkError as exc:
                self._error("连接失败，将重试", exc)
                await asyncio.sleep(3)

    async def _poll(self) -> None:
        app = (
            Application.builder().token(self.config.token)
            .connect_timeout(5).read_timeout(5).write_timeout(5)
            .get_updates_connect_timeout(5).get_updates_read_timeout(5)
            .updater(None)
            .build()
        )
        try:
            async with app:
                await self._poll_updates(app)
        finally:
            # initialize 可能在 getMe 失败时留下已打开的请求连接。
            await app.bot.shutdown()

    async def _poll_updates(self, app: Application) -> None:
        if self._inbox is None:
            raise TaskStoreError("Telegram 拉取需要任务账本")
        await app.start()
        self._app = app
        self._flush_outgoing()
        try:
            self._track(self._register_commands(app))
            await self._poll_durable(app)
        finally:
            self._end_turn()
            receiver = self._cancel_incoming()
            if receiver is not None:
                await asyncio.gather(receiver, return_exceptions=True)
            self._app = None
            outbound = tuple(self._outbound)
            for task in outbound:
                task.cancel()
            try:
                await app.stop()
            finally:
                await asyncio.gather(*outbound, return_exceptions=True)

    async def _poll_durable(self, app: Application) -> None:
        """远端确认只依据已提交的游标，不经过 PTB 内存确认层。"""
        assert self._inbox is not None
        self._scope = f"{app.bot.id}:{self.config.owner_id}"
        await app.bot.delete_webhook(drop_pending_updates=False)
        self._queue_preparing()
        last_error = None
        while not self._closing.is_set():
            try:
                await self._poll_once(app)
            except RetryAfter as exc:
                wait = exc.retry_after
                seconds = wait.total_seconds() if hasattr(wait, "total_seconds") else wait
                if type(exc) is not last_error:
                    event(logger, "telegram.poll_retry", level=logging.WARNING,
                          reason="rate_limited", delay_s=seconds)
                last_error = type(exc)
                await asyncio.sleep(seconds)
            except (NetworkError, OSError, sqlite3.Error) as exc:
                if type(exc) is not last_error:
                    event(logger, "telegram.poll_retry", level=logging.WARNING,
                          error_type=type(exc).__name__, delay_s=1)
                    self._on_poll_error(exc)
                last_error = type(exc)
                await asyncio.sleep(1)
            else:
                if last_error is not None:
                    event(logger, "telegram.poll_recovered")
                    last_error = None

    async def _poll_once(self, app: Application) -> None:
        assert self._inbox is not None
        updates = await app.bot.get_updates(
            offset=self._inbox.offset(self._scope), timeout=15,
            allowed_updates=["message", "callback_query"],
        )
        self._queue_preparing()
        for update in sorted(updates, key=lambda item: item.update_id):
            if self._closing.is_set():
                return
            await self._receive_update(update)

    def _envelope(self, update: Update) -> dict | None:
        if (query := update.callback_query) is not None:
            data = query.data if isinstance(query.data, str) else ""
            result = {"kind": "control", "source_id": f"callback:{query.id}", "text": "",
                      "meta": {}, "media": None}
            if data.startswith("task-stop:"):
                result["stop"] = (None, data.removeprefix("task-stop:"))
            return result
        message = update.message
        if message is None:
            return None
        text = (message.text or "").strip()
        command, *arguments = text.split() or [""]
        source = f"message:{message.message_id}"
        meta = {"remote_id": message.message_id}
        if text and command.partition("@")[0] in _LOCAL_COMMANDS:
            control = {"kind": "control", "source_id": source, "text": text,
                       "meta": meta, "media": None}
            if command.partition("@")[0] == "/task_stop" and len(arguments) == 2:
                control["stop"] = tuple(arguments)
            return control
        if (origin := message.reply_to_message) is not None and (
            origin.chat_id == self.config.owner_id
        ):
            quote = self._redact(origin.text or origin.caption or "")[:512]
            meta["reply"] = {"message_id": origin.message_id, "text": quote}
        media = None
        if not text:
            if not any((message.photo, message.voice, message.audio, message.document,
                        message.video, message.video_note, message.animation)):
                return None
            try:
                media = media_descriptor(message)
            except MediaRejected as exc:
                media = {"error": str(exc)}
            meta.update(album=message.media_group_id, media=media)
            text = (message.caption or "").strip()
        return {"kind": "input", "source_id": source, "text": text, "meta": meta, "media": media}

    async def _receive_update(self, update: Update) -> None:
        authorized = self._authorized(update)
        envelope = self._envelope(update) if authorized and self._inbox is not None else None
        receipt = Receipt(accepted=authorized)
        if self._inbox is not None:
            dispatch = self.runtime.v1_dispatch
            lock = (dispatch.jobs.permit_lock
                    if dispatch and envelope and envelope.get("stop") else nullcontext())
            with lock:
                receipt = self._inbox.receive(self._scope, update.update_id, envelope)
            event(logger, "telegram.receipt",
                  level=logging.INFO if receipt.accepted else logging.DEBUG,
                  outcome=receipt.outcome, message_id=receipt.message_id, state=receipt.state,
                  kind=envelope["kind"] if envelope else None)
            if dispatch is not None and receipt.stop and (target := receipt.stop.get("target")):
                dispatch.notify_stop(target.task_id, receipt.stop)
        if not receipt.accepted:
            return
        if update.callback_query is not None:
            if receipt.stop is not None:
                await update.callback_query.answer(self.runtime.stop_notice(receipt.stop["status"]))
            else:
                await self._apply_callback(update)
        elif self._inbox is not None and envelope is not None:
            self.runtime.mark_spoke(self.view, channel="telegram")
            if receipt.stop is not None:
                self.post(self.runtime.stop_notice(receipt.stop["status"]))
            elif envelope["kind"] == "control":
                self._handle_command(envelope["text"])
            elif envelope["media"]:
                self._queue_preparing()
            else:
                self.runtime.wake_inbox()
        elif update.message is not None:
            self._receive_local(update.message)

    async def _register_commands(self, app: Application) -> None:
        try:
            commands = _COMMANDS + (_TASK_COMMANDS if self.runtime.v1_tasks else ())
            await app.bot.set_my_commands([BotCommand(*entry) for entry in commands])
        except Exception as exc:
            logger.warning("Telegram 命令菜单登记失败（%s）。", _failure_reason(exc))

    def _on_poll_error(self, exc: BaseException) -> None:
        self._error("轮询失败，正在重试", exc)

    def _authorized(self, update: Update) -> bool:
        chat, user = update.effective_chat, update.effective_user
        return (
            not self._closing.is_set()
            and chat is not None and chat.type == "private"
            and chat.id == self.config.owner_id
            and user is not None and user.id == self.config.owner_id
        )

    async def on_message(self, update: Update, _context: ContextTypes.DEFAULT_TYPE | None) -> None:
        """先确认 owner 身份，再处理命令或按顺序接收输入。"""
        await self._receive_update(update)

    def _receive_local(self, message: Message) -> None:
        text = (message.text or "").strip()
        if text and self._handle_command(text):
            return
        if text and self._receiver is None:
            self.runtime.submit(text, self.view)
        elif text or message.media_group_id or any((
            message.photo, message.voice, message.audio, message.document,
            message.video, message.video_note, message.animation,
        )):
            self._queue_incoming(message)

    def _handle_command(self, text: str) -> bool:
        command, *arguments = text.split()
        command = command.partition("@")[0]
        if command in _RETIRED_COMMANDS:
            self.post("该旧命令已退役。请用 /tasks、/task 或直接告诉秘书需要什么。")
            return True
        if command in ("/start", "/help"):
            self.runtime.mark_spoke(self.view, channel="telegram")
            commands = _TASK_COMMANDS if self.runtime.v1_tasks else ()
            extra = "\n".join(f"/{name} · {description}" for name, description in commands)
            self.post(_HELP + ("\n" + extra if extra else ""))
        elif command in ("/exit", "/quit"):
            self.runtime.mark_spoke(self.view, channel="telegram")
            self.post("请在运行 PalBot 的终端里退出。")
        elif (notice := self.runtime.command(
            " ".join((command, *arguments)), self.view,
        )) is not None:
            if command == "/cancel":
                self._end_turn()
                deferred = [batch.messages[0].text for batch in self._incoming
                            if batch.messages[0].text]
                if self._inbox is not None:
                    ids = [item["id"] for item in self._inbox.preparing(self._scope)]
                    self._inbox.fail(ids, "用户取消附件")
                    self.runtime.wake_inbox()
                receiver = self._cancel_incoming()
                for pending_text in deferred:
                    self.runtime.submit(pending_text.strip(), self.view)
                if receiver is not None and notice == "当前没有进行中的回合。":
                    notice = "已取消待接收的附件。"
            self.post(notice)
        else:
            return False
        return True

    def _queue_preparing(self) -> None:
        if self._receiver is None and self._app is not None and self._inbox:
            self._receiver = self._track(self._receive_in_order())

    async def _prepare_saved(self) -> None:
        while items := self._inbox.preparing(self._scope):
            if album := items[0].get("album"):
                await asyncio.sleep(_ALBUM_WINDOW)
                rows = self._inbox.preparing(self._scope)
                items = sorted((row for row in rows if row.get("album") == album),
                               key=lambda row: row["remote_id"])
                if not items:
                    continue
            else:
                items = items[:1]
            ids = [item["id"] for item in items]
            descriptors = [item["media"] for item in items]
            started = time.monotonic()
            with actor_context(media_inbox_id=str(ids[0])):
                try:
                    for descriptor in descriptors:
                        if problem := descriptor.get("error"):
                            raise MediaRejected(problem)
                    paths = await self._download_saved(descriptors, album=bool(album))
                    await self._transcribe_attachments(descriptors, paths)
                    payloads = [
                        (item["id"], user_payload(create_multimodal_message(
                            item["text"], attachments=[path],
                        )))
                        for item, path in zip(items, paths, strict=True)
                    ]
                except (MediaRejected, OSError, TelegramError, httpx.HTTPError, ValueError) as exc:
                    rejected = isinstance(exc, MediaRejected)
                    count = self._inbox.fail(ids, str(exc) if rejected else "附件准备失败")
                    event(logger, "telegram.attachment_failed", level=logging.WARNING,
                          message_ids=ids[:20], count=count, album=bool(album),
                          error_type=type(exc).__name__, elapsed_ms=_elapsed_ms(started))
                    self.post(str(exc) if rejected else "附件接收失败，请重新发送。")
                else:
                    # 相册成员一并占用首条的位置，后到的成员仍保留独立来源键。
                    count = self._inbox.prepare(payloads, album_first=min(ids) if album else None)
                    event(logger, "telegram.attachment_prepared", message_ids=ids[:20], count=count,
                          requested_count=len(ids), album=bool(album),
                          kinds=sorted({descriptor["kind"] for descriptor in descriptors}),
                          elapsed_ms=_elapsed_ms(started))
            self.runtime.wake_inbox()

    async def _download_saved(self, descriptors: list[dict], *, album: bool) -> list[Path]:
        for attempt in range(_MEDIA_ATTEMPTS):
            try:
                return await download_attachments(self._app.bot, descriptors, album=album)
            except BadRequest:
                raise
            except (NetworkError, httpx.RequestError, TimeoutError) as exc:
                if attempt + 1 == _MEDIA_ATTEMPTS:
                    raise
                event(logger, "telegram.attachment_retry", level=logging.WARNING,
                      attempt=attempt + 1, error_type=type(exc).__name__, delay_s=0.25)
                await asyncio.sleep(0.25)
        raise RuntimeError("附件下载尝试次数配置无效")

    def _queue_incoming(self, message: Message) -> None:
        now = asyncio.get_running_loop().time()
        group = message.media_group_id
        if group:
            for batch in reversed(self._incoming):
                if batch.messages[0].media_group_id == group and now < batch.ready_at:
                    batch.messages.append(message)
                    return
        self._incoming.append(_Incoming([message], now + _ALBUM_WINDOW if group else now))
        if self._receiver is None:
            self._receiver = self._track(self._receive_in_order())

    def _cancel_incoming(self) -> asyncio.Task[None] | None:
        self._incoming.clear()
        receiver, self._receiver = self._receiver, None
        if receiver is not None:
            receiver.cancel()
        return receiver

    async def _receive_in_order(self) -> None:
        try:
            if self._inbox is not None:
                await self._prepare_saved()
                return
            while self._incoming:
                batch = self._incoming[0]
                delay = batch.ready_at - asyncio.get_running_loop().time()
                if delay > 0:
                    await asyncio.sleep(delay)
                self._incoming.popleft()
                messages = sorted(batch.messages, key=lambda message: message.message_id)
                try:
                    if messages[0].text:
                        self.runtime.submit(messages[0].text.strip(), self.view)
                    else:
                        await self._receive_media(messages)
                except (OSError, sqlite3.Error, TaskStoreError) as exc:
                    self._error("收件交接暂缓", exc)
        except sqlite3.Error as exc:
            self._error("收件交接暂缓", exc)
        finally:
            if self._receiver is asyncio.current_task():
                self._receiver = None

    async def _receive_media(self, messages: list[Message]) -> None:
        if self._app is None:
            return
        try:
            attachments = await receive_attachments(self._app.bot, messages)
        except MediaRejected as exc:
            self.post(str(exc))
        except Exception as exc:
            event(logger, "telegram.attachment_failed", level=logging.WARNING,
                  error_type=type(exc).__name__)
            self.post("附件接收失败，请重新发送。")
        else:
            caption = "\n".join(message.caption.strip() for message in messages
                                if message.caption and message.caption.strip())
            self.runtime.submit(caption, self.view, attachments)

    async def _transcribe_attachments(self, descriptors: list[dict], paths: list[Path]) -> None:
        """在媒体队列填充既有转写缓存，避免让秘书回合等待下载或识别。"""
        transcriber = self.runtime.transcriber
        if transcriber is None or transcriber.unavailable_reason() is not None:
            return
        for descriptor, path in zip(descriptors, paths, strict=True):
            if descriptor["kind"] != "audio":
                continue
            digest = await asyncio.to_thread(
                lambda audio_path=path: hashlib.sha256(audio_path.read_bytes()).hexdigest(),
            )
            transcript, _reason = await asyncio.to_thread(
                transcriber.transcribe, f"sha256:{digest}", path,
            )
            if transcript is None:
                raise MediaRejected("音频转写未完成，附件已保存，暂未交给秘书。")

    def post(
        self, text: str, *, keyboard: InlineKeyboardMarkup | None = None,
        formatted: bool = False,
    ) -> None:
        """有限内存队列支持连接建立前已落盘的秘书回复。"""
        item = _Outgoing(uuid4().hex[:12], current_turn(), text, formatted, keyboard)
        if self._closing.is_set():
            event(logger, "telegram.delivery_dropped", level=logging.WARNING,
                  delivery_id=item.delivery_id, reason="closing", text_chars=len(text))
            return
        try:
            self._outgoing.put_nowait(item)
        except queue.Full:
            event(logger, "telegram.delivery_dropped", level=logging.WARNING,
                  delivery_id=item.delivery_id, reason="queue_full", text_chars=len(text))
            return
        event(logger, "telegram.delivery_queued", delivery_id=item.delivery_id,
              text_chars=len(text))
        self._schedule(self._flush_outgoing)

    def _flush_outgoing(self) -> None:
        if self._app is not None and (self._sender is None or self._sender.done()):
            self._sender = Context().run(self._track, self._send_queued())

    async def _send_queued(self) -> None:
        while not self._closing.is_set() and self._app is not None:
            try:
                item = self._outgoing.get_nowait()
            except queue.Empty:
                return
            with (turn_context(item.turn_id) if item.turn_id else nullcontext(),
                  actor_context(delivery_id=item.delivery_id)):
                await self._send(item.text, item.keyboard, formatted=item.formatted)

    def _schedule(self, callback: Callable, *args: object) -> None:
        loop = self._loop
        if loop is None or self._closing.is_set():
            return
        with suppress(RuntimeError):
            loop.call_soon_threadsafe(callback, *args)

    def _post_turn_notice(self, text: str) -> None:
        self._schedule(self._end_turn)
        self.post(text)

    def _post_commentary(self, text: str, phase: str | None) -> None:
        if phase == "commentary" and text.strip():
            self.post(text, formatted=True)

    def _post_reply(self, text: str) -> None:
        self._schedule(self._end_turn)
        self.post(text, formatted=True)

    def _start_turn(self) -> None:
        self._turn_active = True
        self._start_typing()

    def _end_turn(self) -> None:
        self._turn_active = False
        self._stop_typing()

    def _start_typing(self) -> None:
        if (
            self._turn_active and self._pending is None and self._typing is None
            and not self._closing.is_set()
        ):
            self._typing = self._track(self._typing_loop())

    def _stop_typing(self) -> None:
        if self._typing is not None:
            self._typing.cancel()
            self._typing = None

    async def _typing_loop(self) -> None:
        last_error = None
        while self._app is not None and not self._closing.is_set():
            try:
                await self._app.bot.send_chat_action(chat_id=self.config.owner_id, action="typing")
            except Exception as exc:
                if type(exc) is not last_error:
                    logger.warning("Telegram 输入状态发送失败（%s）。", _failure_reason(exc))
                last_error = type(exc)
            else:
                last_error = None
            await asyncio.sleep(_TYPING_INTERVAL)

    def _track(self, coro: Coroutine[Any, Any, Any]) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._outbound.add(task)
        task.add_done_callback(self._outbound.discard)
        return task

    async def _retry_send(
        self, send: Callable[[], Coroutine[Any, Any, Message]], control: TurnControl | None,
    ) -> Message:
        uncertain = False
        for attempt in range(_SEND_ATTEMPTS):
            if control is not None:
                control.raise_if_cancelled()
            if self._closing.is_set():
                raise asyncio.CancelledError
            try:
                return await send()
            except (BadRequest, Forbidden, InvalidToken) as exc:
                if uncertain:
                    raise self._delivery_unknown() from exc
                raise
            except RetryAfter as exc:
                retry_reason = "rate_limited"
                delay = exc.retry_after
                delay = delay.total_seconds() if hasattr(delay, "total_seconds") else delay
                if attempt + 1 == _SEND_ATTEMPTS or delay > _MAX_RETRY_WAIT:
                    if uncertain:
                        raise self._delivery_unknown() from exc
                    raise FileDeliveryError(
                        "Telegram 限流，剩余片段未发送。", "rate_limited",
                    ) from exc
            except NetworkError as exc:
                retry_reason = "network"
                uncertain = True
                if attempt + 1 == _SEND_ATTEMPTS:
                    raise self._delivery_unknown() from exc
                delay = 0.15 * (2 ** attempt)
            event(logger, "telegram.delivery_retry", level=logging.WARNING,
                  attempt=attempt + 1, delay_s=delay, reason=retry_reason,
                  prior_confirmation_unknown=uncertain)
            await asyncio.sleep(delay)
        raise RuntimeError("发送尝试次数配置无效")

    @staticmethod
    def _delivery_unknown() -> FileDeliveryError:
        return FileDeliveryError("Telegram 送达结果未知，请核对已发送的片段。", "delivery_unknown")

    async def _send(
        self, text: str, keyboard: InlineKeyboardMarkup | None = None, *,
        formatted: bool = False, control: TurnControl | None = None, confirm: bool = False,
    ) -> Message | None:
        delivery_id = actor_value("delivery_id") or uuid4().hex[:12]
        started = time.monotonic()
        outcome = "cancelled"
        confirmed, planned = 0, 0
        with actor_context(delivery_id=delivery_id):
            try:
                async with self._sending:
                    if self._app is None or self._closing.is_set():
                        outcome = "channel_unavailable"
                        return None
                    bot = self._app.bot
                    clean = self._redact(text)
                    if formatted and keyboard is None and (rendered := format_short_message(clean)):
                        planned = 1
                        body, entities = rendered

                        async def send_formatted() -> Message:
                            return await bot.send_message(
                                chat_id=self.config.owner_id, text=body, entities=entities or None,
                                link_preview_options=_NO_PREVIEW,
                            )

                        try:
                            message = await self._retry_send(send_formatted, control)
                        except BadRequest as exc:
                            if not entities or not any(marker in str(exc).lower() for marker in (
                                "can't parse entities", "unsupported start tag",
                            )):
                                raise
                            event(logger, "telegram.format_fallback", level=logging.DEBUG)
                        else:
                            confirmed = int(message is not None)
                            outcome = "confirmed" if confirmed else "unconfirmed"
                            return message
                    message = None
                    limit = MESSAGE_LIMIT - _APPROVAL_RESULT_SPACE if keyboard else MESSAGE_LIMIT
                    planned = (len(clean) + limit - 1) // limit
                    for index, chunk in enumerate(_chunks(clean, limit)):
                        markup = keyboard if (index + 1) * limit >= len(clean) else None

                        async def send_part(part=chunk, reply_markup=markup) -> Message:
                            return await bot.send_message(
                                chat_id=self.config.owner_id, text=part, reply_markup=reply_markup,
                                link_preview_options=_NO_PREVIEW,
                            )

                        message = await self._retry_send(send_part, control)
                        confirmed += int(message is not None)
                    outcome = ("empty" if not planned else
                               "confirmed" if confirmed == planned else "unconfirmed")
                    return message
            except TurnInterrupted:
                raise
            except Exception as exc:
                outcome = exc.error_code if isinstance(exc, FileDeliveryError) else "failed"
                self._error("发送失败", exc)
                if confirm and isinstance(exc, FileDeliveryError):
                    raise
                return None
            finally:
                level = logging.INFO if outcome in ("confirmed", "empty") else logging.WARNING
                event(logger, "telegram.delivery_finished", level=level, kind="text",
                      outcome=outcome, text_chars=len(text), fragments_confirmed=confirmed,
                      fragments_planned=planned, elapsed_ms=_elapsed_ms(started))

    def _redact(self, text: str) -> str:
        text = text.replace(self.config.token, "[已隐藏:TELEGRAM_BOT_TOKEN]")
        return redact_shell_output(text, self.runtime.dotenv_data)

    def _deliver_user_message(self, text: str, control: TurnControl | None) -> bool:
        loop = self._loop
        if loop is None or self._closing.is_set():
            return False
        send = self._send_user_message(text, control)
        try:
            confirmation = asyncio.run_coroutine_threadsafe(send, loop)
        except RuntimeError:
            send.close()
            return False
        try:
            return wait_for_message_delivery(confirmation, control)
        except TimeoutError:
            raise self._delivery_unknown() from None

    async def _send_user_message(self, text: str, control: TurnControl | None) -> bool:
        task = asyncio.current_task()
        assert task is not None
        self._outbound.add(task)
        self._stop_typing()
        try:
            if control is not None:
                control.raise_if_cancelled()
            return await self._send(text, formatted=True, control=control, confirm=True) is not None
        finally:
            self._outbound.discard(task)
            if control is None or not control.cancelled:
                self._start_typing()

    def _deliver_voice(self, path: Path, control: TurnControl | None) -> bool:
        return self._deliver_user_file(UserFile(path, "", False), control, voice=True)

    def _deliver_user_file(
        self, file: UserFile, control: TurnControl | None, *, voice: bool = False,
    ) -> bool:
        loop = self._loop
        if loop is None or self._closing.is_set():
            return False
        send = (self._send_user_file(file, control, voice=True) if voice
                else self._send_user_file(file, control))
        try:
            confirmation = asyncio.run_coroutine_threadsafe(send, loop)
        except RuntimeError:
            send.close()
            return False
        try:
            return wait_for_message_delivery(confirmation, control, timeout=_FILE_TIMEOUT)
        except TimeoutError:
            raise self._delivery_unknown() from None

    async def _send_user_file(
        self, file: UserFile, control: TurnControl | None, *, voice: bool = False,
    ) -> bool:
        task = asyncio.current_task()
        assert task is not None
        self._outbound.add(task)
        self._stop_typing()
        started = time.monotonic()
        outcome, size = "cancelled", None
        with actor_context(delivery_id=uuid4().hex[:12]):
            try:
                async with self._sending:
                    if self._app is None or self._closing.is_set():
                        outcome = "channel_unavailable"
                        return False
                    # 副本只覆盖本次上传与重试生命周期。
                    with TemporaryDirectory(prefix="palbot-send-") as temp:
                        snapshot = await asyncio.to_thread(self._snapshot_file, file, Path(temp))
                        size = snapshot.path.stat().st_size
                        receipt = await self._upload_user_file(
                            self._app.bot, snapshot, control, voice=voice,
                        )
                        outcome = "confirmed" if receipt is not None else "unconfirmed"
                        return receipt is not None
            except FileDeliveryError as exc:
                outcome = exc.error_code
                raise
            except TelegramError as exc:
                outcome = "telegram_error"
                raise FileDeliveryError(
                    f"文件上传失败（{_failure_reason(exc)}）。", outcome,
                ) from exc
            except TurnInterrupted:
                raise
            except Exception:
                outcome = "snapshot_or_upload_failed"
                raise
            finally:
                event(logger, "telegram.delivery_finished",
                      level=logging.INFO if outcome == "confirmed" else logging.WARNING,
                      kind="voice" if voice else "file", outcome=outcome, file_bytes=size,
                      elapsed_ms=_elapsed_ms(started))
                self._outbound.discard(task)
                if control is None or not control.cancelled:
                    self._start_typing()

    @staticmethod
    def _snapshot_file(file: UserFile, directory: Path) -> UserFile:
        path = directory / file.path.name
        with read_regular(file.path) as source:
            info = os.fstat(source.fileno())
            if info.st_size > _DOCUMENT_LIMIT:
                raise FileDeliveryError("文件超过 Telegram 的 50 MB 上传上限。", "too_large")
            with path.open("xb") as output:
                budget = _DOCUMENT_LIMIT
                while chunk := source.read(64 * 1024):
                    budget -= len(chunk)
                    if budget < 0:
                        raise FileDeliveryError("文件超过 Telegram 上传上限。", "too_large")
                    output.write(chunk)
            end = os.fstat(source.fileno())
            if (info.st_size, info.st_mtime_ns) != (end.st_size, end.st_mtime_ns):
                raise FileDeliveryError("文件在读取期间发生变化。", "invalid_args")
        return UserFile(path, file.caption, file.as_document)

    async def _upload_user_file(
        self, bot: Bot, file: UserFile, control: TurnControl | None, *, voice: bool = False,
    ) -> Message:
        caption = self._redact(file.caption)
        if max(len(file.caption), len(caption)) > _CAPTION_LIMIT:
            raise FileDeliveryError(
                f"Telegram 文件说明最多 {_CAPTION_LIMIT} 字符。", "invalid_args",
            )
        options = {
            "chat_id": self.config.owner_id, "caption": caption or None, "parse_mode": None,
            "write_timeout": _FILE_TIMEOUT, "read_timeout": _FILE_TIMEOUT,
        }

        async def upload(*, photo: bool) -> Message:
            with file.path.open("rb") as stream:
                data = InputFile(
                    stream, filename=self._redact(file.path.name), read_file_handle=False,
                )
                if voice:
                    return await bot.send_voice(voice=data, **options)
                if photo:
                    return await bot.send_photo(photo=data, **options)
                return await bot.send_document(document=data, **options)

        if (not voice and not file.as_document and file.path.suffix.lower() in _PHOTO_EXTENSIONS
                and file.path.stat().st_size <= _PHOTO_LIMIT):
            try:
                return await self._retry_send(lambda: upload(photo=True), control)
            except BadRequest as exc:
                # 服务端明确拒绝图片预览后才改为文件模式，后续只重试文件上传。
                reason = str(exc).lower().replace("_", " ").removeprefix("bad request: ")
                if reason not in _PHOTO_REJECTIONS:
                    raise
                event(logger, "telegram.photo_fallback", level=logging.DEBUG)
        return await self._retry_send(lambda: upload(photo=False), control)

    def approve(self, request: ApprovalRequest, control: TurnControl) -> ApprovalDecision:
        """回合线程只等待有时限的按钮结果，停止优先于授权。"""
        loop = self._loop
        if loop is None or self._closing.is_set():
            return "reject"
        deadline = time.monotonic() + APPROVAL_TIMEOUT
        coro = self._ask(request, control, deadline)
        try:
            answer = asyncio.run_coroutine_threadsafe(coro, loop)
        except RuntimeError:
            coro.close()
            return "reject"
        try:
            while (remaining := deadline - time.monotonic()) > 0:
                control.raise_if_cancelled()
                if self._closing.is_set():
                    return "reject"
                try:
                    decision = answer.result(timeout=min(0.1, remaining))
                    control.raise_if_cancelled()
                    return "reject" if self._closing.is_set() else decision
                except TimeoutError:
                    continue
                except CancelledError:
                    return "reject"
            return "reject"
        finally:
            answer.cancel()

    async def _ask(
        self, request: ApprovalRequest, control: TurnControl, deadline: float,
    ) -> ApprovalDecision:
        # 让用户审批实际的参数，不能展示经过遮挡的另一条命令。
        if self._redact(request.display) != request.display:
            self.post("审批内容包含密钥，无法安全展示。本次操作未获授权。")
            return "reject"
        pending = _PendingApproval(
            uuid4().hex, asyncio.get_running_loop().create_future(), control, deadline,
        )
        self._pending = pending
        self._stop_typing()
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton(label, callback_data=f"{pending.key}:{choice}")
            for label, choice in _CHOICES
        ]])
        message = None
        try:
            message = await self._send(
                f"请求审批\n{request.display}\n\n{approval_session_description(request)}", keyboard,
            )
            if message is None:
                return "reject"
            pending.message_id = message.message_id
            return await pending.result
        finally:
            if self._pending is pending:
                self._pending = None
            if message is not None:
                status = _APPROVAL_CANCELLED
                if not control.cancelled and not self._closing.is_set():
                    if not pending.result.cancelled() and pending.result.done():
                        status = _APPROVAL_RESULT[pending.result.result()]
                    elif time.monotonic() >= deadline:
                        status = _APPROVAL_EXPIRED
                self._track(self._finish_approval(message, status))
            if not control.cancelled:
                self._start_typing()

    async def _finish_approval(self, message: Message, status: str) -> None:
        if self._app is None:
            return
        bot = self._app.bot
        try:
            await bot.edit_message_text(
                chat_id=self.config.owner_id, message_id=message.message_id,
                text=f"{status}\n\n{message.text}",
                reply_markup=None, link_preview_options=_NO_PREVIEW,
            )
        except Exception as exc:
            logger.warning("Telegram 审批结果更新失败（%s）。", _failure_reason(exc))
            try:
                await bot.edit_message_reply_markup(
                    chat_id=self.config.owner_id, message_id=message.message_id, reply_markup=None,
                )
            except Exception as exc:
                logger.warning("Telegram 审批按钮清理失败（%s）。", _failure_reason(exc))

    async def on_callback(self, update: Update, _context: ContextTypes.DEFAULT_TYPE | None) -> None:
        await self._receive_update(update)

    async def _apply_callback(self, update: Update) -> None:
        """仅当前私聊审批消息的按钮可决定结果。"""
        query = update.callback_query
        if not self._authorized(update) or query is None:
            return
        if isinstance(query.data, str) and query.data.startswith(("task-stop:", "task-")):
            await query.answer("该按钮已失效，请用 /task_stop 核对当前班次。")
            return
        pending = self._pending
        key, _, choice = (query.data if isinstance(query.data, str) else "").partition(":")
        if (
            pending is None or pending.result.done() or key != pending.key
            or query.message is None or pending.message_id != query.message.message_id
            or pending.control.cancelled or time.monotonic() >= pending.deadline
        ):
            await query.answer("审批已失效。")
            return
        for label, action in _CHOICES:
            if choice == action:
                pending.result.set_result(action)
                await query.answer(label)
                return
        await query.answer("无效的审批选项。")


@contextmanager
def open_telegram(
    runtime: Runtime, report: Callable[[str], None] | None = None,
) -> Iterator[tuple[TelegramEntrance | None, str | None]]:
    """读取可选设置，并统一收尾同进程长轮询。"""
    config, notice = load_telegram_config()
    telegram = TelegramEntrance(config, runtime, report or print) if config else None
    try:
        yield telegram, notice
    finally:
        if telegram is not None:
            telegram.close()
