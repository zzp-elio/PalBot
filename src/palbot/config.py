"""从环境变量读取模型配置。key、地址、模型名都不写死，换服务只改 .env。"""

import os
from dataclasses import dataclass
from pathlib import Path

REQUIRED_VARS = ("PALBOT_API_KEY", "PALBOT_BASE_URL", "PALBOT_MODEL")


@dataclass
class Config:
    api_key: str
    base_url: str
    model: str
    workspace_dir: Path


def load_config() -> Config:
    """读取 os.environ（.env 由 cli 先加载进来）；缺变量就直接退出并提示。"""
    missing = [name for name in REQUIRED_VARS if not os.environ.get(name)]
    if missing:
        raise SystemExit(f"缺少环境变量：{', '.join(missing)}，请复制 .env.example 为 .env 并填写")

    workspace_env = os.environ.get("PALBOT_WORKSPACE")
    workspace_dir = (
        Path(workspace_env).expanduser().resolve()
        if workspace_env
        else Path.cwd().resolve()
    )

    return Config(
        api_key=os.environ["PALBOT_API_KEY"],
        base_url=os.environ["PALBOT_BASE_URL"],
        model=os.environ["PALBOT_MODEL"],
        workspace_dir=workspace_dir,
    )

