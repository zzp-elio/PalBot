from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from palbot import stt
from palbot.jobs import ShellJobs


@pytest.fixture(autouse=True)
def isolate_palbot_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """让测试使用独立的 PalBot 配置和默认会话路径。"""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("PALBOT_SESSION_PATH", raising=False)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("OWNER_ID", "")


@pytest.fixture
def shell_jobs(isolate_palbot_home: None) -> Iterator[ShellJobs]:
    with ShellJobs(lambda _: None) as jobs:
        yield jobs


@pytest.fixture
def real_ensure_model() -> Callable[..., str | None]:
    """保留原函数，供显式模拟网络的下载测试调用。"""
    return stt.ensure_model


@pytest.fixture(autouse=True)
def block_model_download(
    monkeypatch: pytest.MonkeyPatch, real_ensure_model: Callable[..., str | None],
) -> None:
    """下载测试显式替换 urlopen，其余测试全程离线。"""
    def blocked(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("单元测试不能下载真实模型")

    monkeypatch.setattr(stt.urllib.request, "urlopen", blocked)
    monkeypatch.setattr(stt, "ensure_model", lambda *_args: None)
