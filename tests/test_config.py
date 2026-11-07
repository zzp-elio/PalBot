
import pytest

from palbot.config import load_config


def test_missing_vars(monkeypatch):
    monkeypatch.setenv("PALBOT_API_KEY", "sk-test")
    monkeypatch.delenv("PALBOT_BASE_URL", raising=False)
    monkeypatch.delenv("PALBOT_MODEL", raising=False)
    with pytest.raises(SystemExit, match="PALBOT_BASE_URL, PALBOT_MODEL"):
        load_config()


def test_load_config_default_workspace(monkeypatch, tmp_path):
    monkeypatch.setenv("PALBOT_API_KEY", "sk-test")
    monkeypatch.setenv("PALBOT_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("PALBOT_MODEL", "gpt-4o")
    monkeypatch.delenv("PALBOT_WORKSPACE", raising=False)
    monkeypatch.chdir(tmp_path)

    cfg = load_config()
    assert cfg.api_key == "sk-test"
    assert cfg.base_url == "https://api.openai.com/v1"
    assert cfg.model == "gpt-4o"
    assert cfg.workspace_dir == tmp_path.resolve()


def test_load_config_custom_workspace(monkeypatch, tmp_path):
    custom_dir = tmp_path / "custom_ws"
    custom_dir.mkdir()
    monkeypatch.setenv("PALBOT_API_KEY", "sk-test")
    monkeypatch.setenv("PALBOT_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("PALBOT_MODEL", "gpt-4o")
    monkeypatch.setenv("PALBOT_WORKSPACE", str(custom_dir))

    cfg = load_config()
    assert cfg.workspace_dir == custom_dir.resolve()
