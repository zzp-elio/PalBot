from collections.abc import Iterator
from pathlib import Path

import pytest

from palbot.jobs import ShellJobs


@pytest.fixture(autouse=True)
def isolate_palbot_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """让测试使用独立的 PalBot 配置和默认会话路径。"""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("PALBOT_SESSION_PATH", raising=False)


@pytest.fixture
def shell_jobs(isolate_palbot_home: None) -> Iterator[ShellJobs]:
    with ShellJobs(lambda _: None) as jobs:
        yield jobs
