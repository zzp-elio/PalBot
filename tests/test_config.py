import os

import pytest

from palbot.config import load_config, load_environment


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


def test_load_config_reads_colon_separated_sandbox_paths(monkeypatch):
    monkeypatch.setenv("PALBOT_API_KEY", "fake-key")
    monkeypatch.setenv("PALBOT_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("PALBOT_MODEL", "fake-model")
    monkeypatch.setenv("PALBOT_SANDBOX_READ_PATHS", "/tool/a:: ~/tool/b :")
    assert load_config().sandbox_read_paths == ("/tool/a", "~/tool/b")


def test_load_environment_preserves_existing_values_and_dotenv_metadata(monkeypatch, tmp_path):
    from openai import OpenAI

    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "PALBOT_API_KEY=file-fake-key-123\n"
        "PALBOT_BASE_URL=https://example.invalid/v1\n"
        "PALBOT_MODEL=fake-model\n"
        "PALBOT_FAKE_REF=${PALBOT_API_KEY}-suffix\n"
    )
    monkeypatch.delenv("PYTHON_DOTENV_DISABLED", raising=False)
    monkeypatch.setenv("PALBOT_API_KEY", "shell-fake-key-456")
    monkeypatch.delenv("PALBOT_BASE_URL", raising=False)
    monkeypatch.delenv("PALBOT_MODEL", raising=False)
    monkeypatch.delenv("PALBOT_FAKE_REF", raising=False)

    metadata = load_environment(dotenv)
    config = load_config()
    client = OpenAI(api_key=config.api_key, base_url=config.base_url)
    try:
        assert metadata["PALBOT_API_KEY"] == "file-fake-key-123"
        assert metadata["PALBOT_FAKE_REF"] == "${PALBOT_API_KEY}-suffix"
        assert os.environ["PALBOT_FAKE_REF"] == "shell-fake-key-456-suffix"
        assert config.api_key == "shell-fake-key-456"
        assert config.model == "fake-model"
        assert client.api_key == "shell-fake-key-456"
    finally:
        client.close()


def test_load_environment_missing_file_is_empty(tmp_path):
    assert load_environment(tmp_path / "missing.env") == {}
