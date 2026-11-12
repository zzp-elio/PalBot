"""入口配置的本地运行日志。"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import sys
import threading
import traceback
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
from uuid import uuid4

from palbot.sandbox import is_seatbelt_available

if TYPE_CHECKING:
    from palbot.config import Config

_TURN_ID: ContextVar[str] = ContextVar("palbot_turn", default="-")
_CALL_ID: ContextVar[str] = ContextVar("palbot_call", default="")
_SECRET_PATTERN = r"(?P<credential>(?i:\bsk-[\w-]+|\bBearer[ \t]+[^\s,;\"']+))"
_CONFIG_FIELDS = {
    "model": "PALBOT_MODEL",
    "mode": "PALBOT_PERMISSION_MODE",
    "workspace": "PALBOT_WORKSPACE",
    "session": "PALBOT_SESSION_PATH",
}


class _ContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.turn_id = _TURN_ID.get()
        return True


class _PrivateFileHandler(RotatingFileHandler):
    def _open(self):
        # 轮转后也走这里，避免新活动文件沿用默认创建权限。
        def open_private(path: str, flags: int) -> int:
            fd = os.open(path, flags, 0o600)
            try:
                os.fchmod(fd, 0o600)
            except OSError:
                os.close(fd)
                raise
            return fd

        return open(self.baseFilename, self.mode, encoding=self.encoding, opener=open_private)

    def handleError(self, record: logging.LogRecord) -> None:
        # logging 的默认报错会把原始 record 写到 stderr。
        pass


class _RedactingFormatter(logging.Formatter):
    def __init__(self, secrets: Mapping[str, str]) -> None:
        super().__init__("%(asctime)s %(levelname)s turn=%(turn_id)s %(name)s: %(message)s")
        self._secrets = secrets
        self._values = re.compile(
            "|".join([_SECRET_PATTERN, *map(re.escape, sorted(secrets, key=len, reverse=True))]),
        )

    def redact(self, text: str, config_name: str | None = None) -> str:
        def mask(match: re.Match[str]) -> str:
            value = match.group()
            name = self._secrets.get(value, "凭证")
            if config_name == name and value == text and not match.lastgroup:
                return value
            return f"[已隐藏:{name}]"

        return self._values.sub(mask, text)

    def format(self, record: logging.LogRecord) -> str:
        record = copy.copy(record)
        fields = getattr(record, "palbot_fields", None)
        if fields is None:
            record.msg = self.redact(record.getMessage())
        else:
            parts = [f"event={record.msg}"]
            for key, value in fields.items():
                config_name = _CONFIG_FIELDS.get(key)
                if record.msg == "mode.change" and key in ("before", "after"):
                    config_name = _CONFIG_FIELDS["mode"]
                text = self.redact(value, config_name) if isinstance(value, str) else str(value)
                if key == "preview":
                    text = text[:200]
                if not text or any(ch.isspace() or ch in '\"\\' for ch in text):
                    text = json.dumps(text, ensure_ascii=False)
                parts.append(f"{key}={text}")
            record.msg = " ".join(parts)
        record.args = ()
        if record.exc_info:
            if getattr(record, "palbot_stack_only", False):
                kind, _, tb = record.exc_info
                stack = "Traceback (most recent call last):\n" if tb else ""
                stack += "".join(traceback.format_tb(tb))
                stack += kind.__name__ if kind else "Exception"
            else:
                stack = self.formatException(record.exc_info)
            record.exc_text = self.redact(stack)
            record.exc_info = None
        if record.stack_info:
            record.stack_info = self.redact(record.stack_info)
        return super().format(record)


def _secret_values(dotenv_data: Mapping[str, str | None]) -> dict[str, str]:
    from palbot.tools import SENSITIVE_ENV_KEYS

    values: dict[str, str] = {}
    for name, value in sorted(os.environ.items()):
        if value and (name in SENSITIVE_ENV_KEYS or name.upper().endswith(
            ("_API_KEY", "_SECRET", "_TOKEN", "_PASSWORD")
        )):
            values.setdefault(value, name)
    # 只有指定元数据字段可显示自己的配置值，值与其他秘密重合时仍隐藏。
    for name in sorted(dotenv_data, key=lambda name: name in _CONFIG_FIELDS.values()):
        for value in (dotenv_data[name], os.environ.get(name)):
            if value:
                values.setdefault(value, name)
    return values


def _log_uncaught(
    kind: type[BaseException], error: BaseException, tb: TracebackType | None,
) -> None:
    try:
        event(
            logging.getLogger(__name__), "app.crash", level=logging.CRITICAL,
            exc_info=(kind, error, tb), stack_only=True, error_type=kind.__name__,
        )
    finally:
        # 终端仍显示 Python 原有的崩溃提示，即使日志未能写入。
        sys.__excepthook__(kind, error, tb)


def _log_thread_uncaught(args: threading.ExceptHookArgs) -> None:
    try:
        event(
            logging.getLogger(__name__), "thread.crash", level=logging.ERROR,
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
            stack_only=True, error_type=args.exc_type.__name__,
        )
    finally:
        threading.__excepthook__(args)


def setup_logging(
    dotenv_data: Mapping[str, str | None],
    *,
    home: Path | None = None,
    max_bytes: int = 5 * 1024 * 1024,
) -> None:
    """每个进程只注册一个 PalBot 文件 handler。"""
    root = logging.getLogger()
    if any(isinstance(handler, _PrivateFileHandler) for handler in root.handlers):
        return

    log_dir = (home if home is not None else Path.home()) / ".palbot" / "logs"
    log_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    handler = _PrivateFileHandler(
        log_dir / "palbot.log", maxBytes=max_bytes, backupCount=3, encoding="utf-8",
    )
    handler.setFormatter(_RedactingFormatter(_secret_values(dotenv_data)))
    handler.addFilter(_ContextFilter())
    level = logging.getLevelNamesMapping().get(
        os.environ.get("PALBOT_LOG_LEVEL", "INFO").strip().upper(), logging.INFO,
    )
    handler.setLevel(level)
    root.setLevel(level)
    # OPENAI_LOG 可能在 SDK 导入时已经通过 basicConfig 注册 stderr。
    for existing in root.handlers[:]:
        if isinstance(existing, logging.StreamHandler) and existing.stream is sys.stderr:
            root.removeHandler(existing)
    root.addHandler(handler)
    logging.getLogger("openai").setLevel(logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    sys.excepthook = _log_uncaught
    threading.excepthook = _log_thread_uncaught


def event(
    logger: logging.Logger,
    name: str,
    *,
    level: int = logging.INFO,
    exc_info: bool | tuple[type[BaseException], BaseException | None, TracebackType | None] = False,
    stack_only: bool = False,
    **fields: Any,
) -> None:
    """记录诊断字段，预览由文件 formatter 先脱敏再截断。"""
    if call_id := _CALL_ID.get():
        fields.setdefault("call_id", call_id)
    logger.log(level, name, exc_info=exc_info, extra={
        "palbot_fields": fields, "palbot_stack_only": stack_only,
    })


@contextmanager
def turn_context() -> Iterator[None]:
    """在实际执行回合的线程内绑定日志 ID。"""
    token = _TURN_ID.set(uuid4().hex[:12])
    try:
        yield
    finally:
        _TURN_ID.reset(token)


@contextmanager
def tool_context(call_id: str) -> Iterator[None]:
    """让工具和审批记录共享已有的调用 ID。"""
    token = _CALL_ID.set(call_id)
    try:
        yield
    finally:
        _CALL_ID.reset(token)


def base_url_host(value: object) -> str:
    """只保留 host，省去 URL 中的认证信息、路径及查询参数。"""
    try:
        return urlsplit(str(value)).hostname or ""
    except ValueError:
        return ""


@contextmanager
def app_logging(
    logger: logging.Logger, ui: str, config: Config, session: Path, history_count: int,
) -> Iterator[None]:
    """记录入口初始化完成和 UI 循环退出。"""
    event(
        logger, "app.start", ui=ui, model=config.model, host=base_url_host(config.base_url),
        workspace=str(config.workspace_dir), mode=config.permission_mode,
        sandbox=config.sandbox_terminal, seatbelt=is_seatbelt_available(),
        session=str(session), history_count=history_count,
    )
    try:
        yield
    finally:
        event(logger, "app.exit", ui=ui)
