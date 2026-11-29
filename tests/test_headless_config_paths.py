"""用真实 CLI、Runtime、锁及 SIGTERM 验证可选部署入口。"""

import json
import os
import plistlib
import signal
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from palbot import __main__
from palbot import runtime as runtime_module
from palbot.channels import telegram, tui
from palbot.runtime import TurnView
from palbot.tasks.task_store import V1TaskStore
from palbot.tooling.tools import get_workspace
from tests.test_v1_worker import wait_for

ROOT = Path(__file__).resolve().parents[1]
KEY = "fake-key-082"
TOKEN = "99999:fake-config-path-token"


def fake_entrypoint(events: Path) -> None:
    """子进程仅读专门生成的 TOML 和 dotenv，不开放模型或 Telegram 传输。"""
    connections = {}

    def fake_client(**settings):
        connections.update(settings)
        return object()

    close_store = V1TaskStore.close

    def record_store_close(store):
        assert events.with_suffix(".stopped").exists()
        close_store(store)
        events.with_suffix(".store-closed").touch()

    @contextmanager
    def fake_telegram(runtime):
        settings, notice = telegram.load_telegram_config()
        assert settings is not None, notice
        data = {
            "pid": os.getpid(), "home": str(Path.home()), "cwd": str(Path.cwd()),
            "api_key": connections["api_key"], "url": connections["base_url"],
            "model": runtime.model, "session": str(runtime.session_path),
            "workspace": str(get_workspace()),
            "bot": settings.token, "owner": settings.owner_id,
            "key_names": sorted(runtime.dotenv_data),
        }

        def start(**_kwargs):
            pending = events.with_suffix(".tmp")
            pending.write_text(json.dumps(data))
            pending.replace(events)

        try:
            yield SimpleNamespace(view=TurnView(), start=start), None
        finally:
            dispatch = runtime.v1_dispatch
            assert dispatch.stopping.is_set() and not runtime.v1_tasks.store._closed
            events.with_suffix(".stopped").touch()

    runtime_module.OpenAI = fake_client
    runtime_module.setup_logging = lambda *_a, **_kw: None
    runtime_module.make_tavily_search = lambda: None
    V1TaskStore.close = record_store_close
    telegram.open_telegram = fake_telegram
    sys.argv = ["palbot", *sys.argv[2:]]
    __main__.main()


@contextmanager
def launch(cwd: Path, home: Path, witness: Path, *args: str, overrides=None):
    env = {
        "HOME": str(home), "PATH": os.environ["PATH"], "TMPDIR": str(witness.parent),
        "PYTHONPATH": os.pathsep.join(filter(None, (os.environ.get("PYTHONPATH"), str(ROOT)))),
        **(overrides or {}),
    }
    with subprocess.Popen(
        [
            sys.executable, "-u", "-c",
            "import sys; from pathlib import Path; "
            "from tests.test_headless_config_paths import fake_entrypoint; "
            "fake_entrypoint(Path(sys.argv[1]))",
            str(witness),
            *args,
        ],
        cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, start_new_session=True,
    ) as child:
        witness.with_suffix(".pid").write_text(str(child.pid))
        try:
            yield child
        finally:
            if child.poll() is None:
                child.kill()
            child.communicate(timeout=6)


def run_fake(cwd: Path, home: Path, witness: Path, *args: str, overrides=None):
    with launch(cwd, home, witness, *args, overrides=overrides) as child:
        wait_for(lambda: witness.exists() or child.poll() is not None)
        assert witness.is_file(), child.communicate(timeout=6)
        result = json.loads(witness.read_text())
        assert result["pid"] == child.pid
        child.send_signal(signal.SIGTERM)
        stdout, stderr = child.communicate(timeout=6)
        assert child.returncode == 0, (stdout, stderr)
        assert "PalBot Telegram 启动中" in stdout
        assert witness.with_suffix(".store-closed").exists()
        return result


def write_toml(home: Path, name: str) -> Path:
    path = home / ".palbot" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text(
        f'model = "toml-{name}"\nbase_url = "https://{name}.invalid"\n'
        'session_path = "~/.palbot/custom.jsonl"\nworkspace = "~/.palbot"\n'
        'builtin_skills = false\nstt_provider = "none"\n',
    )
    return path


def write_env(path: Path, *, key: str = KEY) -> Path:
    path.write_text(
        f"PALBOT_API_KEY={key}\nTELEGRAM_BOT_TOKEN={TOKEN}\nOWNER_ID=1111\n"
        "PALBOT_MODEL=legacy-model\nPALBOT_BASE_URL=https://legacy.invalid\n",
    )
    return path


def test_explicit_path_reaches_real_headless_entry_across_working_dirs_and_homes(tmp_path):
    cwd_a, cwd_b, secrets = [tmp_path / p for p in ("cwd A", "cwd B", "keys")]
    for path in cwd_a, cwd_b, secrets:
        path.mkdir()
    home_a, home_b = tmp_path / "home A", tmp_path / "home B"
    files = [write_toml(home_a, "first"), write_toml(home_b, "second"),
             write_env(secrets / "private.env")]
    for cwd in (cwd_a, cwd_b):
        files += [write_env(cwd / ".env", key="wrong-cwd-key")]
        (cwd / "config.toml").write_text('model = "wrong-cwd-toml"')
    before = {path: path.read_bytes() for path in files}
    runs = [
        (cwd_a, home_a, "first", None),
        (cwd_b, home_a, "first", None),
        (cwd_b, home_b, "second", {"PALBOT_API_KEY": "existing-env-key"}),
    ]
    for i, (cwd, home, expected, overrides) in enumerate(runs):
        got = run_fake(cwd, home, tmp_path / f"ready-{i}.json",
                       "--telegram", "--env-file", str(files[2]), overrides=overrides)
        assert got["cwd"] == str(cwd.resolve()) and got["home"] == str(home)
        assert got["model"] == f"toml-{expected}" and got["url"] == f"https://{expected}.invalid"
        assert got["session"] == str(home / ".palbot" / "custom.jsonl")
        assert got["workspace"] == str((home / ".palbot").resolve())
        assert got["api_key"] == (KEY if overrides is None else overrides["PALBOT_API_KEY"])
        assert (got["bot"], got["owner"]) == (TOKEN, 1111)
        assert "PALBOT_API_KEY" in got["key_names"]
    assert {path: path.read_bytes() for path in files} == before


def test_default_headless_entry_still_searches_dotenv(tmp_path):
    home = tmp_path / "default-home"
    cwd = tmp_path / "old-cwd"
    cwd.mkdir()
    write_toml(home, "default")
    write_env(cwd / ".env")
    got = run_fake(cwd, home, tmp_path / "default-ready.json", "--telegram")
    assert (got["api_key"], got["model"], got["bot"]) == (KEY, "toml-default", TOKEN)


def test_explicit_env_keeps_existing_legacy_fallbacks_and_default_values(tmp_path):
    home = tmp_path / "legacy-home"
    home.mkdir()
    dotenv = write_env(tmp_path / "legacy.env")
    got = run_fake(tmp_path, home, tmp_path / "legacy-ready.json",
                   "--telegram", "--env-file", str(dotenv))
    assert got["model"] == "legacy-model" and got["url"] == "https://legacy.invalid"
    assert got["session"] == str(home / ".palbot" / "main.jsonl")
    assert got["workspace"] == str(tmp_path.resolve())
    assert got["api_key"] == KEY
    assert not (home / ".palbot" / "config.toml").exists()


@pytest.mark.parametrize(
    ("scenario", "message"),
    [
        ("missing", "环境文件不存在"),
        ("unreadable", "没有权限读取环境文件"),
        ("directory", "环境文件不是普通文件"),
        ("fifo", "环境文件不是普通文件"),
        ("decode", "无法读取环境文件"),
        ("home", "请在启动环境中设置 HOME"),
    ],
)
def test_headless_explicit_env_error_never_falls_back(tmp_path, scenario, message):
    home = tmp_path / "error-home"
    write_toml(home, "error")
    write_env(tmp_path / ".env", key="fallback-must-not-be-used")
    selected = tmp_path / "explicit.env"
    target = tmp_path / "redirect-home"
    if scenario == "unreadable":
        if os.geteuid() == 0:
            pytest.skip("root 仍能读取权限为 000 的夹具文件")
        write_env(selected).chmod(0)
    elif scenario == "directory":
        selected.mkdir()
    elif scenario == "fifo":
        os.mkfifo(selected)
    elif scenario == "decode":
        selected.write_bytes(b"PALBOT_API_KEY=\xff\n")
    elif scenario == "home":
        selected.write_text(f"HOME={target}\nPALBOT_API_KEY=must-not-load\n")

    witness = tmp_path / "error-ready.json"
    try:
        with launch(tmp_path, home, witness, "--telegram", "--env-file", str(selected)) as child:
            stdout, stderr = child.communicate(timeout=6)
            assert child.returncode == 1 and not stdout
            assert message in stderr and str(selected) in stderr
            assert "fallback-must-not-be-used" not in stderr and "must-not-load" not in stderr
        assert not witness.exists() and not target.exists()
        assert not (home / ".palbot" / "tasks.sqlite").exists()
    finally:
        if scenario == "unreadable":
            selected.chmod(0o600)


def test_explicit_env_lock_rejects_second_before_load_and_term_allows_same_home(tmp_path):
    home = tmp_path / "lock-home"
    write_toml(home, "lock")
    dotenv = write_env(tmp_path / "selected.env")
    args = ("--telegram", "--env-file", str(dotenv))
    first = tmp_path / "first.json"
    with launch(tmp_path, home, first, *args) as child:
        wait_for(lambda: first.exists() or child.poll() is not None)
        assert first.is_file(), child.communicate(timeout=6)
        second = tmp_path / "second.json"
        absent = tmp_path / "deliberately-absent.env"
        with launch(tmp_path, home, second, "--telegram", "--env-file", str(absent)) as duplicate:
            stdout, stderr = duplicate.communicate(timeout=6)
            assert duplicate.returncode == 1 and not stdout
            assert "PalBot 已在运行" in stderr and str(absent) not in stderr
            assert not second.exists() and child.poll() is None
        child.send_signal(signal.SIGTERM)
        stdout, stderr = child.communicate(timeout=6)
        assert child.returncode == 0, (stdout, stderr)
        assert first.with_suffix(".stopped").exists()
    assert run_fake(tmp_path, home, tmp_path / "after-term.json", *args)["api_key"] == KEY


@pytest.mark.parametrize("mode", [[], ["--cli"], ["--history"], ["--telegram"]])
def test_invalid_env_file_options_stop_before_opening_any_backend(
    monkeypatch, tmp_path, capsys, mode,
):
    path = "relative.env" if mode == ["--telegram"] else str(tmp_path / "fake.env")
    monkeypatch.setattr(sys, "argv", ["palbot", *mode, "--env-file", path])

    def forbidden(*_a, **_kw):
        pytest.fail("参数校验不应启动入口或读取配置")

    for target in (
        "palbot.__main__._run_telegram", "palbot.config.load_environment",
        "palbot.runtime.open_runtime", "palbot.runtime.instance_lock", "palbot.runtime.OpenAI",
        "palbot.channels.telegram.open_telegram", "palbot.channels.tui.run_history_viewer",
        "palbot.channels.tui.main", "palbot.channels.cli.main",
    ):
        monkeypatch.setattr(target, forbidden)
    with pytest.raises(SystemExit) as exc:
        __main__.main()
    assert exc.value.code == 2 and "--env-file" in capsys.readouterr().err
    assert not (Path.home() / ".palbot").exists()


def test_history_stays_readonly_after_help_includes_env_file(monkeypatch, tmp_path, capsys):
    selected = tmp_path / "custom.jsonl"
    original = b'{"role":"user","content":"history fixture"}\n'
    selected.write_bytes(original)
    seen = []

    def forbidden(*_a, **_kw):
        pytest.fail("查看历史不应加载后端或密钥")

    def fake_viewer(path):
        seen.extend(tui.read_history_readonly(path).items)

    for target in (
        "palbot.config.load_environment", "palbot.runtime.load_environment",
        "palbot.runtime.open_runtime", "palbot.runtime.instance_lock", "palbot.runtime.OpenAI",
        "palbot.channels.telegram.open_telegram",
    ):
        monkeypatch.setattr(target, forbidden)
    monkeypatch.setattr(tui, "run_history_viewer", fake_viewer)
    monkeypatch.setattr(sys, "argv", ["palbot", "--help"])
    with pytest.raises(SystemExit) as exc:
        __main__.main()
    assert exc.value.code == 0 and "--env-file" in capsys.readouterr().out

    before = selected.stat().st_mtime_ns
    monkeypatch.setattr(sys, "argv", ["palbot", "--history", "--history-file", str(selected)])
    __main__.main()
    assert seen[0]["content"] == "history fixture"
    assert selected.read_bytes() == original and selected.stat().st_mtime_ns == before
    assert not (Path.home() / ".palbot").exists()


def test_launchagent_template_uses_absolute_placeholders_and_no_restart():
    path = ROOT / "docs" / "deployment" / "org.palbot.telegram.plist.example"
    with path.open("rb") as stream:
        template = plistlib.load(stream)
    assert set(template) == {
        "Label", "ProgramArguments", "WorkingDirectory", "EnvironmentVariables", "RunAtLoad",
    }
    python, entry, mode, flag, dotenv = template["ProgramArguments"]
    assert (mode, flag) == ("--telegram", "--env-file")
    assert python.endswith("/.venv/bin/python") and entry.endswith("/src/palbot/__main__.py")
    (home,) = template["EnvironmentVariables"]
    assert home == "HOME"
    for selected in (python, entry, dotenv, template["WorkingDirectory"],
                     template["EnvironmentVariables"]["HOME"]):
        assert Path(selected).is_absolute() and selected.startswith("/ABSOLUTE/PATH/TO/")
    assert template["Label"] == "org.palbot.telegram" and template["RunAtLoad"] is True
