from pathlib import Path

import pytest

from palbot.config import ConfigError, Settings


def test_valid_config() -> None:
    env = {
        "PALBOT_API_KEY": "sk-test",
        "PALBOT_BASE_URL": "https://api.example.com/v1",
        "PALBOT_MODEL": "test-model",
        "PALBOT_WORKDIR": "/tmp/test",
    }
    settings = Settings.from_env(env)
    assert settings.api_key == "sk-test"
    assert settings.base_url == "https://api.example.com/v1"
    assert settings.model == "test-model"
    assert settings.workdir == Path("/tmp/test")
    assert settings.shell_timeout_s == 30.0
    assert settings.max_result_chars == 4000
    assert settings.max_tool_rounds == 20


def test_default_workdir() -> None:
    env = {
        "PALBOT_API_KEY": "sk-test",
        "PALBOT_BASE_URL": "https://api.example.com/v1",
        "PALBOT_MODEL": "test-model",
    }
    settings = Settings.from_env(env)
    assert settings.workdir == Path(".")


@pytest.mark.parametrize("missing_key", ["PALBOT_API_KEY", "PALBOT_BASE_URL", "PALBOT_MODEL"])
def test_missing_single_field(missing_key: str) -> None:
    base = {
        "PALBOT_API_KEY": "sk-test",
        "PALBOT_BASE_URL": "https://api.example.com/v1",
        "PALBOT_MODEL": "test-model",
    }
    del base[missing_key]
    with pytest.raises(ConfigError) as exc_info:
        Settings.from_env(base)
    assert missing_key in str(exc_info.value)


def test_missing_multiple_fields() -> None:
    env = {
        "PALBOT_API_KEY": "sk-test",
    }
    with pytest.raises(ConfigError) as exc_info:
        Settings.from_env(env)
    msg = str(exc_info.value)
    assert "PALBOT_BASE_URL" in msg
    assert "PALBOT_MODEL" in msg


def test_empty_string_treated_as_missing() -> None:
    env = {
        "PALBOT_API_KEY": "   ",
        "PALBOT_BASE_URL": "https://api.example.com/v1",
        "PALBOT_MODEL": "",
    }
    with pytest.raises(ConfigError) as exc_info:
        Settings.from_env(env)
    msg = str(exc_info.value)
    assert "PALBOT_API_KEY" in msg
    assert "PALBOT_MODEL" in msg
