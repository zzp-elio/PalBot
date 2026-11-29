"""入口配置的本地运行日志。"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import stat
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, quote, urlsplit, urlunsplit
from uuid import uuid4

from palbot.tooling.sandbox import is_seatbelt_available

if TYPE_CHECKING:
    from palbot.config import Config

_TURN_ID: ContextVar[str] = ContextVar("palbot_turn", default="-")
_CALL_ID: ContextVar[str] = ContextVar("palbot_call", default="")
_TOOL_STARTED: ContextVar[bool] = ContextVar("palbot_tool_started", default=False)
_ACTOR_FIELDS: ContextVar[Mapping[str, str] | None] = ContextVar("palbot_actor", default=None)
# 已知原值之外的模式：SDK 密钥、Authorization、Telegram bot token、URL 登录凭证。
_SECRET_PATTERN = (
    r"(?i:\bsk-[\w-]+"
    r"|\bBearer[ \t]+[^\s,;\"']+"
    r"|/?bot\d{5,}:[A-Za-z0-9_-]{15,}"
    r"|\b\d{5,}:[A-Za-z0-9_-]{15,})"
)
_USERINFO_RE = re.compile(r"(://)([^/\s:@]+):([^/\s@]+)(@)")
_ASSIGNED_SECRET_RE = re.compile(
    r"(?i)(--(?:password|token|api-?key|secret)|"
    r"(?:password|passwd|token|api[_-]?key|secret))"
    r"(\s*[=:]\s*|\s+)(?!\[已隐藏:)([^\s\"\'&,;<>]+)"
)
_SENSITIVE_NAME_RE = re.compile(
    r"(?i)^(authorization|auth|passwd|password|pwd|secret|token|api[_-]?key|"
    r"access[_-]?token|refresh[_-]?token|client[_-]?secret|private[_-]?key|"
    r"credentials?|session[_-]?key|dsn)$|.*(_api_key|_password|_secret|_token|_dsn)$"
)
_SENSITIVE_QUERY_KEYS = frozenset({
    "access_token", "api_key", "apikey", "auth", "authorization", "client_secret",
    "code", "key", "password", "refresh_token", "secret", "sig", "signature", "token",
})
_BOT_PATH_RE = re.compile(r"(?i)(/bot)\d{8,}:[A-Za-z0-9_-]{30,}")
_HTTP_URL = re.compile(r"""https?://[^\s<>"']+""", re.IGNORECASE)
MAX_ARG_VALUE_CHARS = 500
MAX_ARGS_CHARS = 2000
MAX_LOG_FIELD_CHARS = 4000
SUCCESS_OUTCOMES = frozenset({"ok", "background"})
_LOG_FAILURE_NOTICE = "PalBot 诊断日志暂时无法写入。\n"
_WORKER_RUN = re.compile(r"[0-9a-f]{32}")


class _ContextFilter(logging.Filter):
    def __init__(self, role: str, fields: Mapping[str, str]) -> None:
        super().__init__()
        self.role = role
        self.fields = fields

    def filter(self, record: logging.LogRecord) -> bool:
        record.turn_id = _TURN_ID.get()
        fields = getattr(record, "palbot_fields", None)
        context = {**self.fields, **(_ACTOR_FIELDS.get() or {}), **(fields or {})}
        record.role = context.pop("role", self.role)
        if context or fields is not None:
            record.palbot_fields = context
            record.palbot_event = fields is not None
        return True


class _PrivateFileHandler(RotatingFileHandler):
    _failure_reported = False

    def _open(self):
        # 轮转后也走这里，避免新活动文件沿用默认创建权限。
        def open_private(path: str, flags: int) -> int:
            fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise OSError("日志路径不是普通文件")
                os.fchmod(fd, 0o600)
            except OSError:
                os.close(fd)
                raise
            return fd

        return open(self.baseFilename, self.mode, encoding=self.encoding, opener=open_private)

    def handleError(self, record: logging.LogRecord) -> None:
        # logging 的默认报错会把原始 record 写到 stderr。
        if not self._failure_reported:
            self._failure_reported = True
            _warn_log_failure()


def _warn_log_failure() -> None:
    try:
        sys.stderr.write(_LOG_FAILURE_NOTICE)
    except (AttributeError, OSError, ValueError):
        pass


def _mask_assigned_secret(match: re.Match[str]) -> str:
    return f"{match.group(1)}{match.group(2)}[已隐藏:凭证]"


class _RedactingFormatter(logging.Formatter):
    def __init__(self, secrets: Mapping[str, str]) -> None:
        super().__init__(
            "%(asctime)s %(levelname)s pid=%(process)s role=%(role)s "
            "turn=%(turn_id)s %(name)s: %(message)s", defaults={"role": "secretary"},
        )
        self._secrets = secrets
        self._values = re.compile(
            "|".join([_SECRET_PATTERN, *map(re.escape, sorted(secrets, key=len, reverse=True))]),
        )

    def redact(self, text: str) -> str:
        def mask(match: re.Match[str]) -> str:
            name = self._secrets.get(match.group(), "凭证")
            return f"[已隐藏:{name}]"

        text = self._values.sub(mask, text)
        text = _USERINFO_RE.sub(r"\1[已隐藏:url凭证]\4", text)
        return _ASSIGNED_SECRET_RE.sub(_mask_assigned_secret, text)

    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        return datetime.fromtimestamp(record.created).astimezone().isoformat(
            timespec="milliseconds",
        )

    def format(self, record: logging.LogRecord) -> str:
        record = copy.copy(record)
        fields = getattr(record, "palbot_fields", None)
        if fields is None:
            record.msg = self.redact(record.getMessage())
        else:
            parts = [f"event={record.msg}" if getattr(record, "palbot_event", True)
                     else self.redact(record.getMessage())]
            for key, value in fields.items():
                if value is None:
                    continue
                if _is_sensitive_name(key):
                    text = "[已隐藏:凭证]"
                elif isinstance(value, (Mapping, list, tuple, bytes, bytearray)):
                    text = self.redact(json.dumps(_sanitize_arg_value(
                        value, redact=self.redact,
                    ), ensure_ascii=False))
                else:
                    text = self.redact(str(value))
                if len(text) > MAX_LOG_FIELD_CHARS:
                    text = text[:MAX_LOG_FIELD_CHARS] + f"[已截断:{len(text)}字]"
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


def _active_formatter() -> _RedactingFormatter | None:
    for handler in logging.getLogger().handlers:
        formatter = handler.formatter
        if isinstance(formatter, _RedactingFormatter):
            return formatter
    return None


def redact_log_text(text: str) -> str:
    """对即将写入字段的文本做与 Formatter 相同的模式脱敏；有配置时再替换已知密钥。"""
    formatter = _active_formatter()
    if formatter is not None:
        return formatter.redact(text)
    text = re.compile(_SECRET_PATTERN).sub("[已隐藏:凭证]", text)
    text = _USERINFO_RE.sub(r"\1[已隐藏:url凭证]\4", text)
    return _ASSIGNED_SECRET_RE.sub(_mask_assigned_secret, text)


def _is_sensitive_name(name: str) -> bool:
    return bool(_SENSITIVE_NAME_RE.fullmatch(name.strip()))


def _query_quote(value: str) -> str:
    return quote(value, safe="")


def _redact_url(value: str) -> str:
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return value
    if parts.scheme.lower() not in {"http", "https"}:
        return value
    host = parts.hostname or ""
    if port:
        host = f"{host}:{port}"
    if parts.username is not None or parts.password is not None:
        host = f"[已隐藏:url凭证]@{host}"
    query = []
    for key, item in parse_qsl(parts.query, keep_blank_values=True):
        if key.lower() in _SENSITIVE_QUERY_KEYS or _is_sensitive_name(key):
            query.append(f"{_query_quote(key)}=[已隐藏:查询参数]")
        else:
            query.append(f"{_query_quote(key)}={_query_quote(item)}")
    path = _BOT_PATH_RE.sub(r"\1[已隐藏:TELEGRAM_BOT_TOKEN]", parts.path)
    return urlunsplit((parts.scheme, host, path, "&".join(query), parts.fragment))


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"[已截断:{len(text)}字]"


def diagnostic_preview(text: str, *, limit: int = MAX_ARG_VALUE_CHARS) -> str:
    """自然语言中的 URL 也需要查询参数脱敏，完成后才截断。"""
    return _clip(redact_log_text(_HTTP_URL.sub(lambda m: _redact_url(m[0]), text)), limit)


def _sanitize_arg_value(
    value: Any, key: str | None = None, *, redact: Callable[[str], str] = redact_log_text,
) -> Any:
    if key is not None and _is_sensitive_name(key):
        return f"[已隐藏:{key}]"
    if isinstance(value, (bytes, bytearray)):
        return f"[已省略:二进制 {len(value)}字节]"
    if isinstance(value, Mapping):
        return {
            redact(str(name)): _sanitize_arg_value(item, str(name), redact=redact)
            for name, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_sanitize_arg_value(item, redact=redact) for item in value]
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return value
    text = value if isinstance(value, str) else str(value)
    if "://" in text:
        text = _redact_url(text)
    return _clip(redact(text), MAX_ARG_VALUE_CHARS)


def format_tool_args(args: Any) -> str:
    """把工具参数变成可排障的短文本：先脱敏，再限制体积。"""
    dumped = json.dumps(_sanitize_arg_value(args), ensure_ascii=False)
    return _clip(redact_log_text(dumped), MAX_ARGS_CHARS)


def arg_char_counts(args: Any) -> dict[str, int]:
    """为较长的文本参数保留截断前的字符数。"""
    if not isinstance(args, Mapping):
        return {}
    fields: dict[str, int] = {}
    for key in ("content", "old_text", "new_text", "text", "caption"):
        value = args.get(key)
        if isinstance(value, str):
            fields[f"{key}_chars"] = len(value)
    return fields


@dataclass(frozen=True)
class ToolResult:
    """工具处理器向 run_tool 显式汇报的结果，避免从文案猜测成败。"""

    text: Any
    outcome: str = "ok"
    error_code: str | None = None
    error_type: str | None = None
    exit_code: int | None = None
    sandboxed: bool | None = None
    executed: bool = False
    exception: BaseException | None = field(default=None, compare=False, hash=False, repr=False)

    def __eq__(self, other: object) -> bool:
        # 直接调用处理器的旧测试仍按返回文本比较。
        if isinstance(other, ToolResult):
            return (self.text, self.outcome, self.error_code) == (
                other.text, other.outcome, other.error_code,
            )
        return self.text == other

    def __contains__(self, item: object) -> bool:
        return item in self.text

    def __getattr__(self, name: str) -> Any:
        return getattr(self.text, name)


def _secret_values(dotenv_data: Mapping[str, str | None]) -> dict[str, str]:
    from palbot.tooling.tools import SENSITIVE_ENV_KEYS

    values: dict[str, str] = {}
    for name, value in sorted(os.environ.items()):
        if value and (name in SENSITIVE_ENV_KEYS or name.upper().endswith(
            ("_API_KEY", "_SECRET", "_TOKEN", "_PASSWORD")
        )):
            values.setdefault(value, name)
    for name in sorted(dotenv_data):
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
    level: str = "INFO",
    home: Path | None = None,
    max_bytes: int | None = None,
    worker: Mapping[str, str] | None = None,
) -> None:
    """每个进程只注册一个 PalBot 文件 handler。"""
    root = logging.getLogger()
    if any(isinstance(handler, _PrivateFileHandler) or handler.name == "palbot-unavailable"
           for handler in root.handlers):
        return

    root.setLevel(level)
    # OPENAI_LOG 可能在 SDK 导入时已经通过 basicConfig 注册 stderr。
    for existing in root.handlers[:]:
        if isinstance(existing, logging.StreamHandler) and existing.stream is sys.stderr:
            root.removeHandler(existing)
    path = (
        worker_log_path(worker["run_id"], home=home) if worker is not None
        else _log_root(home) / "palbot.log"
    )
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.parent.resolve() != path.parent:
            raise OSError("日志目录被重定向")
        handler = _PrivateFileHandler(
            path, maxBytes=(max_bytes if max_bytes is not None
                            else (1 if worker else 5) * 1024 * 1024),
            backupCount=2 if worker else 3, encoding="utf-8",
        )
    except OSError:
        _warn_log_failure()
        # 配置失败时也应抑制 logging 的 lastResort 原始 stderr 输出。
        fallback = logging.NullHandler()
        fallback.set_name("palbot-unavailable")
        root.addHandler(fallback)
        return
    handler.setFormatter(_RedactingFormatter(_secret_values(dotenv_data)))
    handler.addFilter(_ContextFilter("worker" if worker else "secretary", worker or {}))
    handler.setLevel(level)
    root.addHandler(handler)
    logging.getLogger("openai").setLevel(logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    sys.excepthook = _log_uncaught
    threading.excepthook = _log_thread_uncaught


def _log_root(home: Path | None = None) -> Path:
    return (home or Path.home()).resolve() / ".palbot" / "logs"


def worker_log_path(run_id: str, *, home: Path | None = None) -> Path:
    """文件名只采用可信账本中生成的班次 ID。"""
    if not _WORKER_RUN.fullmatch(run_id):
        raise ValueError("Worker 日志班次 ID 无效")
    return _log_root(home) / "workers" / f"{run_id}.log"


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
    if not logger.isEnabledFor(level):
        return
    fields = {**(_ACTOR_FIELDS.get() or {}), **fields}
    if call_id := _CALL_ID.get():
        fields.setdefault("call_id", call_id)
    # 先格式化再脱敏，再作为字段写入，避免 caplog 等未走 Formatter 的 handler 泄露凭证。
    if exc_info:
        if exc_info is True:
            kind, error, tb = sys.exc_info()
        else:
            kind, error, tb = exc_info
        if kind is not None:
            if stack_only:
                stack = "Traceback (most recent call last):\n" if tb else ""
                stack += "".join(traceback.format_tb(tb))
                stack += kind.__name__ if kind else "Exception"
            else:
                stack = "".join(traceback.format_exception(kind, error, tb))
            fields["stack"] = redact_log_text(stack)
        exc_info = False
    logger.log(level, name, exc_info=False, extra={
        "palbot_fields": fields, "palbot_stack_only": stack_only, "palbot_event": True,
    })


def log_tool_call(logger: logging.Logger, tool: str, args: Any, **fields: Any) -> None:
    """记录已收到的工具调用和脱敏后的实际参数。"""
    event(logger, "tool.call", tool=tool, args=format_tool_args(args), **fields)


def begin_tool_execution(logger: logging.Logger, **fields: Any) -> None:
    """审批和校验通过后、副作用开始前记录。"""
    _TOOL_STARTED.set(True)
    event(logger, "tool.start", **fields)


def tool_was_started() -> bool:
    """当前调用是否已经进入执行阶段。"""
    return _TOOL_STARTED.get()


def log_tool_done(
    logger: logging.Logger,
    result: ToolResult,
    *,
    tool: str,
    elapsed_ms: int,
    args: Any | None = None,
    exc_info: bool | tuple = False,
    **fields: Any,
) -> None:
    """每次调用只应写一条终结记录，失败不得标成 ok。"""
    level = logging.INFO if result.outcome in SUCCESS_OUTCOMES else logging.WARNING
    output = result.text
    payload: dict[str, Any] = {
        "tool": tool,
        "outcome": result.outcome,
        "elapsed_ms": elapsed_ms,
        "executed": result.executed,
        "error_code": result.error_code,
        "error_type": result.error_type,
        "exit_code": result.exit_code,
        "sandboxed": result.sandboxed,
        "output_chars": len(output) if isinstance(output, str) else None,
    }
    if args is not None:
        payload["args"] = format_tool_args(args)
        payload.update(arg_char_counts(args))
    if result.outcome == "denied" or result.exit_code is not None or result.sandboxed is not None:
        payload["denied"] = result.outcome == "denied"
    payload.update(fields)
    if not exc_info and result.exception is not None:
        error = result.exception
        exc_info = (type(error), error, error.__traceback__)
    event(
        logger, "tool.done", level=level, exc_info=exc_info, stack_only=False, **payload,
    )


@contextmanager
def turn_context(turn_id: str | None = None) -> Iterator[None]:
    """在实际执行回合的线程内绑定日志 ID。"""
    token = _TURN_ID.set(turn_id or current_turn() or uuid4().hex[:12])
    try:
        yield
    finally:
        _TURN_ID.reset(token)


def current_call() -> str | None:
    """返回当前工具调用的诊断身份。"""
    return _CALL_ID.get() or None


def current_turn() -> str | None:
    """返回当前线程绑定的诊断回合身份。"""
    turn_id = _TURN_ID.get()
    return turn_id if turn_id != "-" else None


@contextmanager
def actor_context(**fields: str) -> Iterator[None]:
    """在当前线程绑定后台工作的已有身份。"""
    token = _ACTOR_FIELDS.set({**(_ACTOR_FIELDS.get() or {}), **fields})
    try:
        yield
    finally:
        _ACTOR_FIELDS.reset(token)


def actor_value(key: str) -> str | None:
    """获取当前执行上下文的单个关联字段。"""
    return (_ACTOR_FIELDS.get() or {}).get(key)


@dataclass
class ModelRequestLog:
    """只持有一次 SDK 调用的诊断元数据。"""

    request_id: str
    started: float = field(default_factory=time.monotonic)
    first_text_ms: int | None = None
    fields: dict[str, Any] = field(default_factory=dict)

    def visible(self, text: str) -> None:
        if text and self.first_text_ms is None:
            self.first_text_ms = round((time.monotonic() - self.started) * 1000)

    def terminal_response(self, response: Any) -> None:
        usage = getattr(response, "usage", None)
        self.fields.update(
            response_id=getattr(response, "id", None),
            upstream_request_id=getattr(response, "_request_id", None),
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
            cached_tokens=getattr(getattr(usage, "input_tokens_details", None),
                                  "cached_tokens", None),
        )


@contextmanager
def model_request(
    logger: logging.Logger, purpose: str, model: str, input_items: int, **fields: Any,
) -> Iterator[ModelRequestLog]:
    """围绕应用发起的一次 SDK 调用，保留其真实终态。"""
    from palbot.core.turn_control import TurnInterrupted

    request = ModelRequestLog(uuid4().hex[:12])
    common = dict(fields, request_id=request.request_id, purpose=purpose,
                  model=model, input_items=input_items)
    event(logger, "model.request_start", **common)
    outcome = "completed"
    try:
        yield request
    except (KeyboardInterrupt, TurnInterrupted):
        outcome = "cancelled"
        raise
    except Exception as exc:
        outcome = "failed"
        request.fields.update(error_type=type(exc).__name__,
                              status=getattr(exc, "status_code", None))
        if isinstance(upstream_id := getattr(exc, "request_id", None), str):
            request.fields["upstream_request_id"] = upstream_id
        raise
    finally:
        event(logger, "model.request_end", **common, **request.fields, outcome=outcome,
              level=logging.WARNING if outcome == "failed" else logging.INFO,
              elapsed_ms=round((time.monotonic() - request.started) * 1000),
              first_text_ms=request.first_text_ms)


@contextmanager
def tool_context(call_id: str) -> Iterator[None]:
    """让工具和审批记录共享已有的调用 ID。"""
    token = _CALL_ID.set(call_id)
    started = _TOOL_STARTED.set(False)
    try:
        yield
    finally:
        _TOOL_STARTED.reset(started)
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
