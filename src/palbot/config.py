"""从用户 TOML 读取普通设置，从环境读取密钥。"""

import logging
import math
import os
import re
import stat
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from io import StringIO
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from dotenv import dotenv_values, find_dotenv, load_dotenv

logger = logging.getLogger(__name__)

_DEFAULT_SESSION_PATH = "~/.palbot/main.jsonl"
_PERMISSION_MODES = ("manual", "default", "turbo")
_LOG_LEVELS = frozenset(logging.getLevelNamesMapping())
_MEMORY_SECRETS = ("MIRIX_API_KEY", "MIRIX_CORE_PG_DSN")
_SETTING_TYPES = (
    ("model", str), ("base_url", str), ("workspace", str),
    ("permission_mode", str), ("sandbox_terminal", bool), ("sandbox_read_paths", list),
    ("session_path", str), ("log_level", str), ("builtin_skills", bool),
    ("stt_provider", str), ("stt_hotwords", list), ("stt_timeout_s", (int, float)),
    ("memory_enabled", bool), ("memory_base_url", str), ("memory_user_id", str),
    ("memory_organization_id", str), ("memory_read_scopes", list),
    ("memory_namespace", str), ("memory_meta_agent_id", str), ("memory_search_limit", int),
    ("memory_bm25_enabled", bool), ("memory_passive_enabled", bool),
    ("memory_extract_soft_tokens", int),
    ("browser_enabled", bool), ("browser_profile_dir", str),
    ("browser_user_data_dir", str), ("browser_executable", str),
)


DEFAULT_STT_HOTWORDS = (
    "read_file", "write_file", "edit_file", "run_shell", "job_list", "job_output", "job_kill",
    "STATE.md", "AGENTS.md", "README.md", "SKILL.md", "config.toml", "pyproject.toml",
    "uv.lock", ".env", ".gitignore",
    "PalBot", "Python", "uv", "pytest", "ruff", "git", "commit", "diff", "PR", "push",
    "merge", "branch", "grep", "JSON", "TOML", "YAML", "API", "SDK", "MCP", "CLI", "TUI",
    "Textual", "Seatbelt", "sandbox", "base_url", "PALBOT_API_KEY", "Responses API",
    "Chat Completions", "OpenAI", "Codex", "Claude", "Cursor", "GitHub", "Telegram",
    "skill", "subagent",
    "LLM", "GPT", "Qwen", "DeepSeek", "Gemini", "Transformer", "token", "embedding", "RAG",
    "agent", "prompt", "reasoning", "KV cache", "MoE", "PyTorch", "CUDA", "PPO", "DPO",
    "GRPO", "RLHF", "LoRA", "SFT", "benchmark", "LoCoMo",
)

def load_environment(dotenv_path: Path | str | None = None) -> dict[str, str | None]:
    """加载环境，保留文件中的原值以便脱敏。显式选定的文件不可缺失。"""
    if dotenv_path is None:
        path = find_dotenv()
        load_dotenv(path)
        return dict(dotenv_values(path, interpolate=False))

    path = Path(dotenv_path)
    try:
        # 不等待管道，也不在两次解析之间重新打开密钥文件。
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise SystemExit(f"环境文件不是普通文件：{path}")
            with os.fdopen(fd, encoding="utf-8", closefd=False) as stream:
                contents = stream.read()
        finally:
            os.close(fd)
    except FileNotFoundError:
        raise SystemExit(f"环境文件不存在：{path}") from None
    except PermissionError:
        raise SystemExit(f"没有权限读取环境文件：{path}") from None
    except (OSError, ValueError):
        raise SystemExit(f"无法读取环境文件：{path}") from None

    values = dict(dotenv_values(stream=StringIO(contents), interpolate=False))
    if "HOME" in values:
        raise SystemExit(f"请在启动环境中设置 HOME，不要写入显式环境文件：{path}")
    load_dotenv(stream=StringIO(contents))
    return values


def isolate_memory_secrets(values: dict[str, str | None]) -> None:
    """配置已读取后保留脱敏原值，从子进程继承环境中移走连接凭据。"""
    for name in _MEMORY_SECRETS:
        if (value := os.environ.pop(name, None)) is not None:
            values[name] = value


def available_dotenv_names(dotenv_data: Mapping[str, str | None]) -> tuple[str, ...]:
    """只返回当前环境中可供命令使用的 .env 变量名。"""
    return tuple(sorted(
        name for name in dotenv_data if name in os.environ and name not in _MEMORY_SECRETS
    ))


@dataclass(frozen=True)
class MemoryConfig:
    base_url: str
    user_id: str
    organization_id: str
    read_scopes: tuple[str, ...]
    namespace: str
    meta_agent_id: str
    api_key: str = field(repr=False)
    core_pg_dsn: str = field(repr=False)
    search_limit: int = 10
    bm25_enabled: bool = True
    passive_enabled: bool = True
    extract_soft_tokens: int = 8192


@dataclass(frozen=True)
class BrowserConfig:
    profile_dir: str
    user_data_dir: Path | None = None
    executable: Path | None = None


@dataclass
class Config:
    api_key: str = field(repr=False)
    base_url: str
    model: str
    workspace_dir: Path
    session_path: Path
    permission_mode: str = "default"  # manual | default | turbo
    sandbox_terminal: bool = False     # 是否对终端命令开启 macOS Seatbelt 物理沙箱
    sandbox_read_paths: tuple[str, ...] = ()
    log_level: str = "INFO"
    builtin_skills: bool = True
    stt_provider: str = "local"
    stt_hotwords: tuple[str, ...] = DEFAULT_STT_HOTWORDS
    stt_timeout_s: float = 30.0
    memory: MemoryConfig | None = None
    memory_requested: bool = False
    browser: BrowserConfig | None = None


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as stream:
            return tomllib.load(stream)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise SystemExit(f"{path}：无法读取 TOML：{exc}") from None

def _read_settings() -> dict[str, Any]:
    path = Path.home() / ".palbot" / "config.toml"
    settings = _read_toml(path)
    types = dict(_SETTING_TYPES)
    for key, value in settings.items():
        name = key.upper()
        if name in _MEMORY_SECRETS or name in {
            "APIKEY", "API_KEY", "TOKEN", "SECRET", "PASSWORD", "OWNER_ID", "MEMORY_CORE_PG_DSN",
        } or (
            name.endswith(("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD", "_OWNER_ID"))
        ):
            raise SystemExit(f"{path}：{key} 是敏感配置，请放到 .env")
        if key not in types:
            raise SystemExit(f"{path}：不认识的配置键 {key}")
        expected = types[key]
        if not isinstance(value, expected):
            type_name = {
                str: "字符串", bool: "布尔值 true 或 false", list: "字符串数组", int: "整数",
                (int, float): "数字",
            }
            raise SystemExit(f"{path}：{key} 应为{type_name[expected]}")

    for key in ("model", "base_url", "workspace", "session_path"):
        if key in settings and not settings[key].strip():
            raise SystemExit(f"{path}：{key} 不能为空")
    if "permission_mode" in settings and settings["permission_mode"] not in _PERMISSION_MODES:
        raise SystemExit(f"{path}：permission_mode 应为 manual、default 或 turbo")
    if "log_level" in settings:
        level = settings["log_level"].strip().upper()
        if level not in _LOG_LEVELS:
            raise SystemExit(f"{path}：log_level 不是合法的日志级别名")
        settings["log_level"] = level
    for read_path in settings.get("sandbox_read_paths", ()):
        if not isinstance(read_path, str):
            raise SystemExit(f"{path}：sandbox_read_paths 应为字符串数组")
        # Seatbelt 会展开环境变量引用；TOML 只接受字面路径和 ~。
        if re.search(r"\$(?:\w+|\{[^}]*\})", read_path):
            raise SystemExit(f"{path}：sandbox_read_paths 请使用字面路径或 ~")
    if settings.get("stt_provider", "local") not in ("local", "none"):
        raise SystemExit(f"{path}：stt_provider 应为 local 或 none")
    for word in settings.get("stt_hotwords", ()):
        if not isinstance(word, str) or not word.strip() or "," in word:
            raise SystemExit(f"{path}：stt_hotwords 应为不含逗号的非空字符串数组")
    timeout = settings.get("stt_timeout_s", 30.0)
    if isinstance(timeout, bool) or not math.isfinite(timeout) or timeout <= 0:
        raise SystemExit(f"{path}：stt_timeout_s 应为大于 0 的有限数字")
    if any(not isinstance(scope, str) or not scope.strip()
           for scope in settings.get("memory_read_scopes", ())):
        raise SystemExit(f"{path}：memory_read_scopes 应为非空字符串的数组")
    profile = settings.get("browser_profile_dir", "Default")
    if (
        not profile.strip() or profile in (".", "..")
        or any(c in profile for c in ("/", "\\", "\0"))
    ):
        raise SystemExit(f"{path}：browser_profile_dir 应是 Chrome Profile 的单层目录名")
    for key, lower, upper in (
        ("memory_search_limit", 1, 100), ("memory_extract_soft_tokens", 1, None),
    ):
        if key in settings:
            value = settings[key]
            if isinstance(value, bool) or value < lower or (upper is not None and value > upper):
                constraint = f"{lower} 到 {upper}" if upper is not None else f"不小于 {lower}"
                raise SystemExit(f"{path}：{key} 应为{constraint}的整数")
    return settings


def _memory_config(
    settings: Mapping[str, Any], dotenv_data: Mapping[str, str | None],
) -> MemoryConfig | None:
    if not settings.get("memory_enabled", False):
        return None
    secrets = {name: os.environ.get(name, dotenv_data.get(name)) for name in _MEMORY_SECRETS}
    required = ("memory_user_id", "memory_organization_id", "memory_namespace",
                "memory_meta_agent_id")
    missing = [key for key in required if not settings.get(key, "").strip()]
    missing.extend(name for name, value in secrets.items() if not value or not value.strip())
    if not settings.get("memory_read_scopes"):
        missing.append("memory_read_scopes")
    if missing:
        logger.warning("记忆未启用，缺少配置 %s", ", ".join(missing))
        return None
    base_url = settings.get("memory_base_url", "http://127.0.0.1:8531").strip().rstrip("/")
    try:
        parsed = urlsplit(base_url)
        port = parsed.port
        valid_url = (
            parsed.scheme in ("http", "https") and bool(parsed.hostname)
            and parsed.username is None and not parsed.query and not parsed.fragment
            and port != 0
        )
    except ValueError:
        valid_url = False
    if not valid_url:
        logger.warning("记忆未启用，memory_base_url 应为不含凭据的 HTTP(S) 地址")
        return None
    return MemoryConfig(
        base_url=base_url,
        user_id=settings["memory_user_id"].strip(),
        organization_id=settings["memory_organization_id"].strip(),
        read_scopes=tuple(scope.strip() for scope in settings["memory_read_scopes"]),
        namespace=settings["memory_namespace"].strip(),
        meta_agent_id=settings["memory_meta_agent_id"].strip(),
        api_key=secrets["MIRIX_API_KEY"] or "",
        core_pg_dsn=secrets["MIRIX_CORE_PG_DSN"] or "",
        search_limit=settings.get("memory_search_limit", 10),
        bm25_enabled=settings.get("memory_bm25_enabled", True),
        passive_enabled=settings.get("memory_passive_enabled", True),
        extract_soft_tokens=settings.get("memory_extract_soft_tokens", 8192),
    )


def _session_path(settings: Mapping[str, Any]) -> Path:
    fallback = os.environ.get("PALBOT_SESSION_PATH", _DEFAULT_SESSION_PATH)
    value = settings.get("session_path", fallback)
    return Path(value).expanduser()


def load_history_path() -> Path:
    """只用普通配置定位历史，无需读取环境中的后端会话覆盖或密钥。"""
    config_path = Path.home() / ".palbot" / "config.toml"
    value = _read_toml(config_path).get("session_path", _DEFAULT_SESSION_PATH)
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise SystemExit(f"{config_path}：session_path 应为非空路径")
    try:
        return Path(value).expanduser()
    except RuntimeError as exc:
        raise SystemExit(f"{config_path}：无法展开 session_path：{exc}") from None


def load_session_path() -> Path:
    """为没有入口配置的 Shell 调用解析会话路径。"""
    return _session_path(_read_settings())


def load_config(*, dotenv_data: Mapping[str, str | None] | None = None) -> Config:
    """读取入口已加载的环境变量和用户 TOML，并补齐默认值。"""
    settings = _read_settings()
    required = {
        "PALBOT_API_KEY": os.environ.get("PALBOT_API_KEY", ""),
        "PALBOT_BASE_URL": settings.get("base_url", os.environ.get("PALBOT_BASE_URL", "")),
        "PALBOT_MODEL": settings.get("model", os.environ.get("PALBOT_MODEL", "")),
    }
    if missing := [name for name, value in required.items() if not value]:
        raise SystemExit(
            f"缺少配置：{', '.join(missing)}。请检查 ~/.palbot/config.toml 和 .env，"
            "参照 config.example.toml 与 .env.example"
        )

    workspace = settings.get("workspace", os.environ.get("PALBOT_WORKSPACE"))
    workspace_dir = (
        Path(workspace).expanduser().resolve()
        if workspace
        else Path.cwd().resolve()
    )

    permission_mode = os.environ.get("PALBOT_PERMISSION_MODE", "default").lower()
    if permission_mode not in _PERMISSION_MODES:
        permission_mode = "default"

    sandbox_terminal_env = os.environ.get("PALBOT_SANDBOX_TERMINAL", "").lower()
    sandbox_terminal = sandbox_terminal_env in ("1", "true", "yes", "on")
    sandbox_read_paths = tuple(
        path.strip() for path in os.environ.get("PALBOT_SANDBOX_READ_PATHS", "").split(os.pathsep)
        if path.strip()
    )
    log_level = os.environ.get("PALBOT_LOG_LEVEL", "INFO").strip().upper()
    if log_level not in _LOG_LEVELS:
        log_level = "INFO"

    browser = None
    if settings.get("browser_enabled", False):
        paths = [
            Path(settings[key]).expanduser().resolve() if settings.get(key) else None
            for key in ("browser_user_data_dir", "browser_executable")
        ]
        browser = BrowserConfig(settings.get("browser_profile_dir", "Default"), *paths)

    return Config(
        api_key=required["PALBOT_API_KEY"],
        base_url=required["PALBOT_BASE_URL"],
        model=required["PALBOT_MODEL"],
        workspace_dir=workspace_dir,
        session_path=_session_path(settings),
        permission_mode=settings.get("permission_mode", permission_mode),
        sandbox_terminal=settings.get("sandbox_terminal", sandbox_terminal),
        sandbox_read_paths=tuple(settings.get("sandbox_read_paths", sandbox_read_paths)),
        log_level=settings.get("log_level", log_level),
        builtin_skills=settings.get("builtin_skills", True),
        stt_provider=settings.get("stt_provider", "local"),
        stt_hotwords=tuple(settings.get("stt_hotwords", DEFAULT_STT_HOTWORDS)),
        stt_timeout_s=float(settings.get("stt_timeout_s", 30.0)),
        memory=_memory_config(settings, dotenv_data or {}),
        memory_requested=settings.get("memory_enabled", False),
        browser=browser,
    )
