from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def isolate_palbot_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """让测试使用独立的 PalBot 配置和默认会话路径。"""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("PALBOT_SESSION_PATH", raising=False)
