"""从环境变量读取模型配置。key、地址、模型名都不写死，换服务只改 .env。"""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values, find_dotenv, load_dotenv

REQUIRED_VARS = ("PALBOT_API_KEY", "PALBOT_BASE_URL", "PALBOT_MODEL")


def load_environment(dotenv_path: Path | str | None = None) -> dict[str, str | None]:
    """按原有规则加载环境，并读取同一文件的原值用于输出隐藏。"""
    path = find_dotenv() if dotenv_path is None else dotenv_path
    load_dotenv(path)
    return dict(dotenv_values(path, interpolate=False))


def available_dotenv_names(dotenv_data: Mapping[str, str | None]) -> tuple[str, ...]:
    """只返回当前环境中可供命令使用的 .env 变量名。"""
    return tuple(sorted(name for name in dotenv_data if name in os.environ))


@dataclass
class Config:
    api_key: str
    base_url: str
    model: str
    workspace_dir: Path
    permission_mode: str = "default"  # manual | default | turbo
    sandbox_terminal: bool = False     # 是否对终端命令开启 macOS Seatbelt 物理沙箱
    sandbox_read_paths: tuple[str, ...] = ()


def load_config() -> Config:
    """读取入口已加载的环境变量；缺变量就直接退出并提示。"""
    missing = [name for name in REQUIRED_VARS if not os.environ.get(name)]
    if missing:
        raise SystemExit(f"缺少环境变量：{', '.join(missing)}，请复制 .env.example 为 .env 并填写")

    workspace_env = os.environ.get("PALBOT_WORKSPACE")
    workspace_dir = (
        Path(workspace_env).expanduser().resolve()
        if workspace_env
        else Path.cwd().resolve()
    )

    permission_mode = os.environ.get("PALBOT_PERMISSION_MODE", "default").lower()
    if permission_mode not in ("manual", "default", "turbo"):
        permission_mode = "default"

    sandbox_terminal_env = os.environ.get("PALBOT_SANDBOX_TERMINAL", "").lower()
    sandbox_terminal = sandbox_terminal_env in ("1", "true", "yes", "on")
    sandbox_read_paths = tuple(
        path.strip() for path in os.environ.get("PALBOT_SANDBOX_READ_PATHS", "").split(os.pathsep)
        if path.strip()
    )

    return Config(
        api_key=os.environ["PALBOT_API_KEY"],
        base_url=os.environ["PALBOT_BASE_URL"],
        model=os.environ["PALBOT_MODEL"],
        workspace_dir=workspace_dir,
        permission_mode=permission_mode,
        sandbox_terminal=sandbox_terminal,
        sandbox_read_paths=sandbox_read_paths,
    )
