import pytest

from palbot.config import load_config


def test_missing_vars(monkeypatch):
    monkeypatch.setenv("PALBOT_API_KEY", "sk-test")
    monkeypatch.delenv("PALBOT_BASE_URL", raising=False)
    monkeypatch.delenv("PALBOT_MODEL", raising=False)
    with pytest.raises(SystemExit, match="PALBOT_BASE_URL, PALBOT_MODEL"):
        load_config()
