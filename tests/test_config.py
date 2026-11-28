import os
import tomllib
from pathlib import Path

import pytest
from dotenv import dotenv_values

from palbot.config import (
    DEFAULT_STT_HOTWORDS,
    available_dotenv_names,
    isolate_memory_secrets,
    load_config,
    load_environment,
)


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    for name in (
        "PALBOT_API_KEY", "PALBOT_BASE_URL", "PALBOT_MODEL", "PALBOT_WORKSPACE",
        "PALBOT_PERMISSION_MODE", "PALBOT_SANDBOX_TERMINAL", "PALBOT_SANDBOX_READ_PATHS",
        "PALBOT_SESSION_PATH", "PALBOT_LOG_LEVEL", "PALBOT_FAKE_REF",
        "MIRIX_API_KEY", "MIRIX_CORE_PG_DSN",
    ):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    monkeypatch.delenv("PYTHON_DOTENV_DISABLED", raising=False)


def _write_toml(home, content):
    path = home / ".palbot" / "config.toml"
    path.parent.mkdir()
    path.write_text(content, encoding="utf-8")
    return path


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
    assert cfg.session_path == tmp_path / ".palbot" / "main.jsonl"
    assert cfg.permission_mode == "default"
    assert cfg.sandbox_terminal is False
    assert cfg.sandbox_read_paths == ()
    assert cfg.log_level == "INFO"
    assert cfg.builtin_skills is True
    assert cfg.stt_provider == "local"
    assert cfg.stt_hotwords == DEFAULT_STT_HOTWORDS
    assert cfg.stt_timeout_s == 30.0
    assert cfg.memory is None
    assert not (tmp_path / ".palbot").exists()


def test_memory_configuration_uses_private_dotenv_values(tmp_path, monkeypatch):
    _write_toml(tmp_path, """
model = "test-model"
base_url = "http://127.0.0.1:8080/v1"
memory_enabled = true
memory_base_url = "http://127.0.0.1:8531/"
memory_user_id = "test-owner"
memory_organization_id = "test-org"
memory_read_scopes = ["private-scope", "another-scope"]
memory_namespace = "test-memory"
memory_meta_agent_id = "test-agent"
memory_search_limit = 7
memory_bm25_enabled = false
""")
    dotenv = tmp_path / ".env"
    dsn = "postgresql://reader:fake-dsn-password@127.0.0.1/mirix"
    dotenv.write_text(
        f"PALBOT_API_KEY=synthetic-palbot-key\nMIRIX_API_KEY=file-key\nMIRIX_CORE_PG_DSN={dsn}\n",
    )
    monkeypatch.setenv("MIRIX_API_KEY", "synthetic-preferred-mirix-key")
    values = load_environment(dotenv)
    memory = load_config().memory
    isolate_memory_secrets(values)
    assert memory is not None
    assert memory.base_url == "http://127.0.0.1:8531"
    assert memory.read_scopes == ("private-scope", "another-scope")
    assert memory.search_limit == 7 and not memory.bm25_enabled
    assert memory.api_key == "synthetic-preferred-mirix-key"
    assert memory.core_pg_dsn == dsn
    assert memory.api_key not in repr(memory) and dsn not in repr(memory)
    assert available_dotenv_names(values) == ("PALBOT_API_KEY",)
    assert "MIRIX_API_KEY" not in os.environ and "MIRIX_CORE_PG_DSN" not in os.environ


def test_memory_missing_options_only_disable_memory(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("PALBOT_API_KEY", "synthetic-palbot-key")
    _write_toml(tmp_path, """
model = "test-model"
base_url = "http://127.0.0.1:8080/v1"
memory_enabled = true
""")
    assert load_config().memory is None
    assert "memory_meta_agent_id" in caplog.text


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


def test_load_environment_without_a_discovered_file_is_empty(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("palbot.config.find_dotenv", lambda: "")
    assert load_environment() == {}


def test_all_settings_from_toml_with_only_key_in_dotenv(tmp_path):
    path = _write_toml(tmp_path, """
model = "toml-model"
base_url = "https://example.invalid/v1"
workspace = "~/project"
permission_mode = "manual"
sandbox_terminal = true
sandbox_read_paths = ["/tool/a", "~/tool/b"]
session_path = "~/sessions/main.jsonl"
log_level = "DEBUG"
""")
    dotenv = tmp_path / ".env"
    dotenv.write_text("PALBOT_API_KEY=fake-key\n")
    before = path.read_bytes(), dotenv.read_bytes()

    assert load_environment(dotenv) == {"PALBOT_API_KEY": "fake-key"}
    config = load_config()

    assert config.api_key == "fake-key"
    assert config.model == "toml-model"
    assert config.base_url == "https://example.invalid/v1"
    assert config.workspace_dir == (tmp_path / "project").resolve()
    assert config.permission_mode == "manual"
    assert config.sandbox_terminal is True
    assert config.sandbox_read_paths == ("/tool/a", "~/tool/b")
    assert config.session_path == tmp_path / "sessions" / "main.jsonl"
    assert config.log_level == "DEBUG"
    assert (path.read_bytes(), dotenv.read_bytes()) == before


def test_toml_overrides_environment_per_key(monkeypatch, tmp_path):
    _write_toml(tmp_path, 'model = "toml-model"\nsandbox_terminal = false\nsandbox_read_paths = []')
    for name, value in {
        "PALBOT_API_KEY": "fake-key",
        "PALBOT_BASE_URL": "https://legacy.invalid/v1",
        "PALBOT_MODEL": "legacy-model",
        "PALBOT_SANDBOX_TERMINAL": "ON",
        "PALBOT_SANDBOX_READ_PATHS": "/tool/a",
        "PALBOT_SESSION_PATH": "~/legacy.jsonl",
        "PALBOT_PERMISSION_MODE": "invalid",
        "PALBOT_LOG_LEVEL": " warning ",
    }.items():
        monkeypatch.setenv(name, value)

    config = load_config()

    assert config.model == "toml-model"
    assert config.base_url == "https://legacy.invalid/v1"
    assert config.sandbox_terminal is False
    assert config.sandbox_read_paths == ()
    assert config.session_path == tmp_path / "legacy.jsonl"
    assert config.permission_mode == "default"
    assert config.log_level == "WARNING"


@pytest.mark.parametrize("missing", ["PALBOT_API_KEY", "PALBOT_BASE_URL", "PALBOT_MODEL"])
def test_only_missing_required_setting_is_reported(monkeypatch, tmp_path, missing):
    if missing != "PALBOT_API_KEY":
        monkeypatch.setenv("PALBOT_API_KEY", "fake-key")
    lines = {
        "PALBOT_BASE_URL": 'base_url = "https://example.invalid/v1"',
        "PALBOT_MODEL": 'model = "toml-model"',
    }
    _write_toml(tmp_path, "\n".join(line for name, line in lines.items() if name != missing))

    with pytest.raises(SystemExit) as err:
        load_config()

    assert f"缺少配置：{missing}。" in str(err.value)
    assert "~/.palbot/config.toml" in str(err.value)
    assert "config.example.toml" in str(err.value)
    assert ".env.example" in str(err.value)


@pytest.mark.parametrize(("content", "reason"), [
    ('stt_provider = "cloud"', "stt_provider 应为 local 或 none"),
    ('stt_hotwords = ["a,b"]', "stt_hotwords 应为不含逗号的非空字符串数组"),
    ('stt_hotwords = [""]', "stt_hotwords 应为不含逗号的非空字符串数组"),
    ('stt_hotwords = [1]', "stt_hotwords 应为不含逗号的非空字符串数组"),
    ('stt_timeout_s = "30"', "stt_timeout_s 应为数字"),
    ("stt_timeout_s = 0", "stt_timeout_s 应为大于 0 的有限数字"),
    ("stt_timeout_s = true", "stt_timeout_s 应为大于 0 的有限数字"),
    ("stt_timeout_s = nan", "stt_timeout_s 应为大于 0 的有限数字"),
    ('builtin_skills = "no"', "builtin_skills 应为布尔值"),
    ("model =", "无法读取 TOML"),
    ('sandbox_terminal = "true"', "sandbox_terminal 应为布尔值"),
    ('sandbox_read_paths = ["/tool/a", 42]', "sandbox_read_paths 应为字符串数组"),
    ('sandbox_read_paths = ["$HOME/bin"]', "sandbox_read_paths 请使用字面路径或 ~"),
    ('unexpected = "value"', "不认识的配置键 unexpected"),
    ('permission_mode = "fast"', "permission_mode 应为"),
    ('log_level = "TRACE"', "log_level 不是合法"),
    ("workspace = false", "workspace 应为字符串"),
    ("session_path = 1", "session_path 应为字符串"),
    ('model = ""', "model 不能为空"),
    *[(f'{key} = "secret-test-value"', f"{key} 是敏感配置，请放到 .env") for key in (
        "api_key", "PALBOT_API_KEY", "TELEGRAM_BOT_TOKEN", "OWNER_ID", "TAVILY_API_KEY",
    )],
])
def test_invalid_toml_reports_path_and_reason(tmp_path, content, reason):
    path = _write_toml(tmp_path, content)

    with pytest.raises(SystemExit) as err:
        load_config()

    message = str(err.value)
    assert str(path) in message
    assert reason in message
    assert "secret-test-value" not in message


def test_templates_keep_settings_and_credentials_separate():
    root = Path(__file__).resolve().parents[1]
    with (root / "config.example.toml").open("rb") as stream:
        config = tomllib.load(stream)
    assert set(config) == {"model", "base_url"}
    dotenv = dotenv_values(root / ".env.example")
    assert set(dotenv) == {
        "PALBOT_API_KEY", "TELEGRAM_BOT_TOKEN", "OWNER_ID", "TAVILY_API_KEY",
        "MIRIX_API_KEY", "MIRIX_CORE_PG_DSN",
    }
    assert not dotenv["MIRIX_API_KEY"] and not dotenv["MIRIX_CORE_PG_DSN"]
    assert dotenv["TELEGRAM_BOT_TOKEN"] == dotenv["OWNER_ID"] == dotenv["TAVILY_API_KEY"] == ""


def test_stt_settings_override_defaults(tmp_path, monkeypatch):
    _write_toml(tmp_path, """
model = "fake-model"
base_url = "https://example.invalid/v1"
stt_provider = "none"
stt_hotwords = ["read_file", "STATE.md"]
stt_timeout_s = 12.5
""")
    monkeypatch.setenv("PALBOT_API_KEY", "fake-key")
    config = load_config()
    assert config.stt_provider == "none"
    assert config.stt_hotwords == ("read_file", "STATE.md")
    assert config.stt_timeout_s == 12.5
