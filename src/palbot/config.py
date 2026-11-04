from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


class ConfigError(Exception):
    """配置加载错误。"""


@dataclass(frozen=True)
class Settings:
    api_key: str
    base_url: str
    model: str
    workdir: Path = Path(".")
    shell_timeout_s: float = 30.0
    max_result_chars: int = 4000
    max_tool_rounds: int = 20

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "Settings":
        missing: list[str] = []

        api_key = env.get("PALBOT_API_KEY", "").strip()
        if not api_key:
            missing.append("PALBOT_API_KEY")

        base_url = env.get("PALBOT_BASE_URL", "").strip()
        if not base_url:
            missing.append("PALBOT_BASE_URL")

        model = (env.get("PALBOT_MODEL") or env.get("PALBOT_MODEL_NAME") or "").strip()
        if not model:
            missing.append("PALBOT_MODEL")

        if missing:
            names = ", ".join(missing)
            raise ConfigError(f"缺少环境变量：{names}，请复制 .env.example 为 .env 并填写")

        raw_workdir = env.get("PALBOT_WORKDIR", "").strip()
        workdir = Path(raw_workdir) if raw_workdir else Path(".")

        return cls(
            api_key=api_key,
            base_url=base_url,
            model=model,
            workdir=workdir,
        )
