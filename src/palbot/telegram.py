"""Telegram owner 私聊。后端工作由同一进程内的 Runtime 执行。"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from collections import deque
from collections.abc import Callable, Coroutine, Iterator
from concurrent.futures import CancelledError, TimeoutError
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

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
    TimedOut,
)
from telegram.ext import Application, CallbackQueryHandler, ContextTypes, MessageHandler, filters

from palbot.input import QuestionReply
from palbot.logs import event
from palbot.runtime import APPROVAL_TIMEOUT, Runtime, TurnView
from palbot.task_notifications import QUEUE_REASONS
from palbot.task_outbox import OutboxPart, SendResult
from palbot.task_store import TaskStoreError
from palbot.telegram_format import MESSAGE_LIMIT, format_short_message
from palbot.telegram_media import MediaRejected, receive_attachments
from palbot.tools import (
    ApprovalDecision,
    ApprovalRequest,
    FileDeliveryError,
    UserFile,
    approval_session_description,
    redact_shell_output,
    safe_path,
    wait_for_message_delivery,
)
from palbot.turn_control import TurnControl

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
    ("task_stop", "强停，参数为任务 ID 和当前班 ID"),
    ("task_approve", "批准一次，参数为任务 ID 和请求 ID"),
    ("task_reject", "拒绝审批，参数为任务 ID 和请求 ID"),
)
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


def _chunks(text: str, limit: int) -> Iterator[str]:
    for start in range(0, len(text), limit):
        yield text[start:start + limit]


def _failure_reason(exc: BaseException) -> str:
    # PTB 和 HTTPX 的异常可能含 Bot API 地址或代理凭证。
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
    allow_session: bool = True


@dataclass
class _Incoming:
    messages: list[Message]
    ready_at: float


class TelegramEntrance:
    def __init__(
        self, config: TelegramConfig, runtime: Runtime, report: Callable[[str], None],
    ) -> None:
        self.config = config
        self.runtime = runtime
        self._report = report
        self._thread = threading.Thread(target=self._thread_main, name="palbot-telegram")
        self._closing = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._shutdown: asyncio.Event | None = None
        self._app: Application | None = None
        self._sending = asyncio.Lock()
        self._outbound: set[asyncio.Task] = set()
        self._incoming: deque[_Incoming] = deque()
        self._receiver: asyncio.Task[None] | None = None
        self._pending: _PendingApproval | None = None
        self._turn_active = False
        self._typing: asyncio.Task[None] | None = None
        self.view = TurnView(
            started=lambda: self._schedule(self._start_turn),
            finished=lambda: self._schedule(self._end_turn),
            reply=self._post_reply,
            notice=self._post_turn_notice,
            # 完整输出由 TaskInbox 落盘，聊天里只提示任务已完成。
            notification=lambda notice: self.post(notice.text.split("\n", 1)[0]),
            approval=self.approve,
            deliver_message=self._deliver_user_message,
            deliver_file=self._deliver_user_file,
        )

    def start(self) -> None:
        """启动独立线程和事件循环。"""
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
            self._error("启动失败", exc)
        finally:
            self._loop = None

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
            .build()
        )
        app.add_handler(MessageHandler(filters.ALL, self.on_message))
        app.add_handler(CallbackQueryHandler(self.on_callback))
        app.add_error_handler(self._on_update_error)
        assert app.updater is not None
        try:
            async with app:
                await self._poll_updates(app)
        finally:
            # initialize 可能在 getMe 失败时留下已打开的请求连接。
            await app.bot.shutdown()

    async def _poll_updates(self, app: Application) -> None:
        updater = app.updater
        assert updater is not None
        await app.start()
        self._app = app
        try:
            await updater.start_polling(
                timeout=15, allowed_updates=["message", "callback_query"],
                bootstrap_retries=0, error_callback=self._on_poll_error,
            )
            self._track(self._register_commands(app))
            if self.runtime.task_dispatch is not None:
                self._track(self._task_delivery_loop())
            await asyncio.Future()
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
                if updater.running:
                    # RetryAfter 的休眠由 PTB 管理，退出无需等完限流间隔。
                    with suppress(TimeoutError):
                        await asyncio.wait_for(updater.stop(), timeout=6)
            finally:
                await app.stop()
                await asyncio.gather(*outbound, return_exceptions=True)

    async def _register_commands(self, app: Application) -> None:
        try:
            commands = _COMMANDS + (_TASK_COMMANDS if self.runtime.task_dispatch else ())
            await app.bot.set_my_commands([BotCommand(*entry) for entry in commands])
        except Exception as exc:
            logger.warning("Telegram 命令菜单登记失败（%s）。", _failure_reason(exc))

    def _on_poll_error(self, exc: BaseException) -> None:
        self._error("轮询失败，正在重试", exc)

    async def _on_update_error(self, _update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        if context.error is not None:
            self._error("处理更新失败", context.error)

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
        message = update.message
        if not self._authorized(update) or message is None:
            return
        text = (message.text or "").strip()
        if text and self._handle_command(text):
            return
        if text and self._receiver is None:
            self._submit(text, messages=[message])
        elif text or message.media_group_id or any((
            message.photo, message.voice, message.audio, message.document,
            message.video, message.video_note, message.animation,
        )):
            self._queue_incoming(message)

    def _handle_command(self, text: str) -> bool:
        command = text.split(maxsplit=1)[0].partition("@")[0]
        if self.runtime.task_dispatch is not None and self._task_command(command, text.split()[1:]):
            return True
        if command in ("/start", "/help"):
            self.runtime.mark_spoke(self.view)
            extra = "\n".join(f"/{name} · {text}" for name, text in _TASK_COMMANDS)
            self.post(_HELP + ("\n" + extra if self.runtime.task_dispatch else ""))
        elif text in ("/exit", "/quit"):
            self.runtime.mark_spoke(self.view)
            self.post("请在运行 PalBot 的终端里退出。")
        elif (notice := self.runtime.command(text, self.view)) is not None:
            if text == "/cancel":
                self._end_turn()
                deferred = [batch.messages[0].text for batch in self._incoming]
                receiver = self._receiver
                self._cancel_incoming()
                for line in deferred:
                    if line and line.strip():
                        self._submit(line.strip())
                if receiver is not None and notice == "当前没有进行中的回合。":
                    notice = "已取消待接收的附件。"
            self.post(notice)
        else:
            return False
        return True

    def _task_command(self, command: str, args: list[str]) -> bool:
        dispatch = self.runtime.task_dispatch
        if command[1:] not in dict(_TASK_COMMANDS):
            return False
        tasks = dispatch.tasks
        try:
            if command == "/tasks" and not args:
                rows = tasks.list_tasks()["tasks"]
                notice = "\n".join(
                    f"{r['title']} · {self._task_stage(r['progress'])} · {r['task_id']}"
                    for r in rows
                ) or "没有后台任务。"
            elif command == "/task" and len(args) == 1:
                task = tasks.get_task(args[0])
                progress = task["progress"]
                checkpoint = task["last_checkpoint"]
                notice = (
                    f"{task['title']} · {task['status']} · {self._task_stage(progress)}\n"
                    f"任务 {task['task_id']} · 班次 {task['run_id']}\n"
                    f"{progress.get('label') or task.get('continuation_blocked') or ''}\n"
                    f"上次检查点 {checkpoint['text'] if checkpoint else '尚无'}"
                )
            elif command == "/task_stop" and len(args) == 2:
                notice = (
                    "已请求强停，等待停写核对。" if dispatch.force_stop(*args)
                    else "该班已经结束或与当前班不符。"
                )
            elif command in ("/task_approve", "/task_reject") and len(args) == 2:
                approval = tasks.approvals.get(*args)
                choice = "once" if command == "/task_approve" else "reject"
                tasks.approvals.decide(*args, choice)
                dispatch.wake.set()
                notice = f"已记录对 {approval['tool']} 的决定。"
            else:
                notice = "参数不完整。请用 /tasks 查任务 ID，用 /task 查班次 ID。"
        except TaskStoreError as exc:
            notice = str(exc)
        self.post(notice)
        return True

    @staticmethod
    def _task_stage(progress: dict) -> str:
        if progress.get("awaiting_answer"):
            return "这班已结束，等你答复"
        stage = {
            "queued": "排队中", "starting": "等握手", "request": "等待模型",
            "tool": "正在执行工具", "waiting_jobs": "等待所属作业",
            "unconfirmed": "停写待核对", "ended": "这班已结束",
        }.get(progress["stage"], progress["stage"])
        if reason := QUEUE_REASONS.get(progress.get("queue_reason")):
            return f"{stage}（{reason}）"
        if progress.get("stop_requested"):
            return f"{stage}，正在协作收尾"
        return stage

    def _submit(
        self, text: str, attachments: list[Path] | None = None,
        *, messages: list[Message] | None = None,
    ) -> None:
        if self._closing.is_set():
            return
        dispatch = self.runtime.task_dispatch
        if dispatch is not None and messages:
            ids = tuple(f"tg:{self.config.owner_id}:{msg.message_id}" for msg in messages)
            origin = next((msg.reply_to_message for msg in messages if msg.reply_to_message), None)
            question = dispatch.tasks.question_for_reply(
                self.config.owner_id, origin.message_id,
            ) if origin else None
            reply = QuestionReply(*question, text) if question else None
            self.runtime.submit(
                text, self.view, attachments, source_ids=ids, question_reply=reply,
            )
            return
        if attachments:
            self.runtime.submit(text, self.view, attachments)
        else:
            self.runtime.submit(text, self.view)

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
            while self._incoming:
                batch = self._incoming[0]
                delay = batch.ready_at - asyncio.get_running_loop().time()
                if delay > 0:
                    await asyncio.sleep(delay)
                self._incoming.popleft()
                messages = sorted(batch.messages, key=lambda message: message.message_id)
                if messages[0].text:
                    self._submit(messages[0].text.strip(), messages=messages)
                else:
                    await self._receive_media(messages)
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
            # 下载链接可能含 bot token，只记分类和脱敏栈，不记正文或文件内容。
            event(
                logger, "telegram.attachment_failed", level=logging.WARNING, exc_info=True,
                stack_only=True, error_type=type(exc).__name__, error_code="receive_failed",
            )
            self.post("附件接收失败，请重新发送。")
        else:
            caption = "\n".join(message.caption.strip() for message in messages
                                if message.caption and message.caption.strip())
            self._submit(caption, attachments, messages=messages)

    async def _task_delivery_loop(self) -> None:
        while not self._closing.is_set():
            try:
                self.runtime.wake_task_notifications()
                await self._deliver_task_outbox_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._error("后台任务交接暂缓", exc)
            await asyncio.sleep(0.25)

    async def _deliver_task_outbox_once(self) -> None:
        dispatch = self.runtime.task_dispatch
        if dispatch is None or self._app is None or self._closing.is_set():
            return
        outbox = dispatch.tasks.outbox
        for outbox_id in outbox.ready(now=time.time()):
            part = outbox.claim_outbox(outbox_id, now=time.time())
            if part is None:
                continue
            try:
                item = OutboxPart(part["kind"], part["payload"])
                result = await self._send_task_part(item)
            except asyncio.CancelledError:
                outbox.complete_outbox(outbox_id, part["part"], part["claim_id"],
                                       SendResult("unknown", "关闭中，结果待核对"))
                raise
            outbox.complete_outbox(outbox_id, part["part"], part["claim_id"], result)

    async def _send_task_part(self, part: OutboxPart) -> SendResult:
        if self._app is None or self._closing.is_set():
            return SendResult("definite_failure", "入口未开始发送", time.time() + 3)
        try:
            file = None
            tasks = self.runtime.task_dispatch.tasks
            if request_id := part.payload.get("request_id"):
                active = tasks.approvals.approval_for_display(
                    part.payload["approval_task"], request_id,
                )
                if active is None:
                    return SendResult("definite_failure", "审批已失效")
            if part.kind == "file":
                resolved = tasks.artifacts.resolve_delivery_artifact(**part.payload)
                # 沿用 send_user_file 的路径权限，验证固定交付解析出的路径。
                file = UserFile(await asyncio.to_thread(safe_path, str(resolved)), "", True)
            async with self._sending:
                bot = self._app.bot
                if file:
                    response = await self._upload_user_file(bot, file, None)
                else:
                    response = await bot.send_message(
                        chat_id=self.config.owner_id, text=self._redact(part.payload["text"]),
                        link_preview_options=_NO_PREVIEW,
                    )
            return SendResult("sent", f"tg:{self.config.owner_id}:{response.message_id}")
        except RetryAfter as exc:
            wait = exc.retry_after
            seconds = wait.total_seconds() if hasattr(wait, "total_seconds") else float(wait)
            return SendResult("definite_failure", "Telegram 限流", time.time() + seconds)
        except (BadRequest, Forbidden, InvalidToken, TaskStoreError, PermissionError,
                FileDeliveryError) as exc:
            return SendResult("definite_failure", f"未发送：{type(exc).__name__}")
        except Exception:
            return SendResult("unknown", "Telegram 未返回可验证的送达回执")

    def post(self, text: str) -> None:
        """在 Telegram loop 排队发送一段明文，保留已落盘的记录。"""
        self._schedule(self._post, text)

    def _schedule(self, callback: Callable, *args: object) -> None:
        loop = self._loop
        if loop is None or self._closing.is_set():
            return
        with suppress(RuntimeError):
            loop.call_soon_threadsafe(callback, *args)

    def _post_turn_notice(self, text: str) -> None:
        self._schedule(self._end_turn)
        self.post(text)

    def _post_reply(self, text: str) -> None:
        self._schedule(self._end_turn)
        self._schedule(self._post, text, True)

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
        while self._app is not None and not self._closing.is_set():
            try:
                await self._app.bot.send_chat_action(chat_id=self.config.owner_id, action="typing")
            except Exception as exc:
                logger.warning("Telegram 输入状态发送失败（%s）。", _failure_reason(exc))
            await asyncio.sleep(_TYPING_INTERVAL)

    def _post(self, text: str, formatted: bool = False) -> None:
        self._track(self._send(text, formatted=formatted))

    def _track(self, coro: Coroutine[Any, Any, Any]) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._outbound.add(task)
        task.add_done_callback(self._outbound.discard)
        return task

    async def _send(
        self, text: str, keyboard: InlineKeyboardMarkup | None = None,
        *, formatted: bool = False,
    ) -> Message | None:
        async with self._sending:
            try:
                bot = self._app.bot if self._app is not None else None
                if bot is None or self._closing.is_set():
                    return None
                # 在拆分前遮挡完整密钥，避免跨消息边界只隐藏一部分。
                clean = self._redact(text)
                if formatted and keyboard is None and (rendered := format_short_message(clean)):
                    body, entities = rendered
                    try:
                        return await bot.send_message(
                            chat_id=self.config.owner_id, text=body,
                            entities=entities or None, link_preview_options=_NO_PREVIEW,
                        )
                    except BadRequest as exc:
                        # 只有明确拒绝实体解析时，才知道前一次没有发出去。
                        if not entities or not any(marker in str(exc).lower() for marker in (
                            "can't parse entities", "unsupported start tag",
                        )):
                            raise
                message = None
                # 给审批原消息的结果文案留出空间，长命令仍可完整展示。
                limit = MESSAGE_LIMIT - _APPROVAL_RESULT_SPACE if keyboard else MESSAGE_LIMIT
                for start, chunk in enumerate(_chunks(clean, limit)):
                    last = (start + 1) * limit >= len(clean)
                    message = await bot.send_message(
                        chat_id=self.config.owner_id, text=chunk,
                        reply_markup=keyboard if last else None,
                        link_preview_options=_NO_PREVIEW,
                    )
                return message
            except Exception as exc:
                self._error("发送失败", exc)
                return None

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
        return wait_for_message_delivery(confirmation, control)

    async def _send_user_message(self, text: str, control: TurnControl | None) -> bool:
        task = asyncio.current_task()
        assert task is not None
        self._outbound.add(task)
        self._stop_typing()
        try:
            if control is not None:
                control.raise_if_cancelled()
            return await self._send(text, formatted=True) is not None
        finally:
            self._outbound.discard(task)
            if control is None or not control.cancelled:
                self._start_typing()

    def _deliver_user_file(self, file: UserFile, control: TurnControl | None) -> bool:
        loop = self._loop
        if loop is None or self._closing.is_set():
            return False
        send = self._send_user_file(file, control)
        try:
            confirmation = asyncio.run_coroutine_threadsafe(send, loop)
        except RuntimeError:
            send.close()
            return False
        return wait_for_message_delivery(confirmation, control, timeout=_FILE_TIMEOUT)

    async def _send_user_file(self, file: UserFile, control: TurnControl | None) -> bool:
        task = asyncio.current_task()
        assert task is not None
        self._outbound.add(task)
        self._stop_typing()
        try:
            async with self._sending:
                if self._app is None or self._closing.is_set():
                    return False
                if control is not None:
                    control.raise_if_cancelled()
                return await self._upload_user_file(self._app.bot, file, control) is not None
        except TimedOut as exc:
            raise FileDeliveryError("Telegram 文件上传超时。", "timeout") from exc
        except TelegramError as exc:
            raise FileDeliveryError(
                f"文件上传失败（{_failure_reason(exc)}）。", "telegram_error",
            ) from exc
        finally:
            self._outbound.discard(task)
            if control is None or not control.cancelled:
                self._start_typing()

    async def _upload_user_file(
        self, bot: Bot, file: UserFile, control: TurnControl | None,
    ) -> Message:
        caption = self._redact(file.caption)
        if max(len(file.caption), len(caption)) > _CAPTION_LIMIT:
            raise FileDeliveryError(
                f"Telegram 文件说明最多 {_CAPTION_LIMIT} 字符。", "invalid_args",
            )
        with file.path.open("rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            if size > _DOCUMENT_LIMIT:
                raise FileDeliveryError("文件超过 Telegram 的 50 MB 上传上限。", "too_large")
            upload = InputFile(
                stream, filename=self._redact(file.path.name), read_file_handle=False,
            )
            options = {
                "chat_id": self.config.owner_id, "caption": caption or None, "parse_mode": None,
                "write_timeout": _FILE_TIMEOUT, "read_timeout": _FILE_TIMEOUT,
            }
            preview = (
                not file.as_document and size <= _PHOTO_LIMIT
                and file.path.suffix.lower() in _PHOTO_EXTENSIONS
            )
            if preview:
                try:
                    return await bot.send_photo(photo=upload, **options)
                except BadRequest as exc:
                    # 只有明确的照片限制拒绝才知道前一次没有发出。
                    reason = str(exc).lower().replace("_", " ").removeprefix("bad request: ")
                    if reason not in _PHOTO_REJECTIONS:
                        raise
                    stream.seek(0)
            if control is not None:
                control.raise_if_cancelled()
            return await bot.send_document(document=upload, **options)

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
            allow_session=not request.worker_label,
        )
        self._pending = pending
        self._stop_typing()
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton(label, callback_data=f"{pending.key}:{choice}")
            for label, choice in _CHOICES if choice != "session" or pending.allow_session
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
        """仅当前私聊审批消息的按钮可决定结果。"""
        query = update.callback_query
        if not self._authorized(update) or query is None:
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
            if choice == action and (action != "session" or pending.allow_session):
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
