from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path

import pytest

from palbot.media import stt
from palbot.tasks.jobs import ShellJobs
from palbot.tasks.task_messages import AgentInbox
from palbot.tasks.task_store import V1TaskStore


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
def telegram_tasks(tmp_path: Path) -> Iterator[AgentInbox]:
    """为渠道测试提供真实持久收件箱，账本由夹具关闭。"""
    with closing(V1TaskStore(tmp_path / "ledger" / "tasks.sqlite", tmp_path / "tasks")) as store:
        yield AgentInbox(store)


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
