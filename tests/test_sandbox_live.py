import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

from palbot.tooling import tools
from palbot.tooling.output import ensure_tmp_dir
from palbot.tooling.sandbox import is_seatbelt_available, wrap_seatbelt

pytestmark = pytest.mark.skipif(
    not is_seatbelt_available(), reason="需要 macOS 的 sandbox-exec"
)


@pytest.fixture
def sandbox_case(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    home = workspace / ".palbot"
    media = home / "media"
    media.mkdir(parents=True)
    session = home / "main.jsonl"
    session.write_text("FAKE_SESSION")
    (home / ".env.example").write_text("FAKE_PRIVATE_TEMPLATE")
    (media / "asset.txt").write_text("FAKE_MEDIA")
    (workspace / ".env").write_text("FAKE_SECRET")
    (workspace / ".env.example").write_text("FAKE_TEMPLATE")
    (tmp_path / ".env.example").write_text("FAKE_OUTSIDE_TEMPLATE")
    readonly = workspace / "thirdparty" / "readonly"
    readonly.mkdir(parents=True)
    (readonly / "data.txt").write_text("FAKE_READONLY")
    extra = [
        str(readonly),
        "/opt/homebrew/bin", "/opt/homebrew/Cellar", "/opt/homebrew/opt",
        "/opt/homebrew/lib", "/opt/homebrew/Frameworks", "/opt/homebrew/etc",
        "~/.local/share/uv/python",
    ]
    return workspace, home, media, session, readonly, extra


def _run(case, command: str, *, cwd: Path | None = None, session: Path | None = None):
    workspace, home, media, original_session, _readonly, extra = case
    args = wrap_seatbelt(
        command, workspace, cwd=cwd or workspace, palbot_home=home, media_dir=media,
        extra_read=extra, session_path=session or original_session,
    )
    env = {"PATH": "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "C"}
    return subprocess.run(args, cwd=workspace, env=env, capture_output=True, text=True, timeout=15)


def test_workspace_home_and_external_write_boundaries(sandbox_case, tmp_path):
    workspace, *_ = sandbox_case
    inside = _run(sandbox_case, 'echo hi > ok.txt && cat ok.txt && echo home > ~/home.txt')
    assert inside.returncode == 0 and inside.stdout.strip() == "hi"
    assert (workspace / "home.txt").read_text().strip() == "home"
    outside = tmp_path / "outside_probe"
    denied = _run(sandbox_case, f"echo x > {shlex.quote(str(outside))}")
    assert denied.returncode != 0 and not outside.exists()
    assert "Operation not permitted" in denied.stderr


def test_sensitive_files_and_template_are_restricted(sandbox_case, tmp_path):
    workspace, home, *_ = sandbox_case
    (workspace / "env-link").symlink_to(workspace / ".env")
    commands = [
        "cat .env",
        "cat .e*",
        'python3 -c "print(open(chr(46)+\'env\').read())"',
        "cat env-link",
        "mv .env moved",
        "cp .env copied",
        "ln .env linked && cat linked",
    ]
    for command in commands:
        result = _run(sandbox_case, command)
        assert result.returncode != 0, command
        assert "FAKE_SECRET" not in result.stdout
    assert not (workspace / "linked").exists()
    assert _run(sandbox_case, "cat .env.example").stdout == "FAKE_TEMPLATE"
    assert _run(sandbox_case, "echo x >> .env.example").returncode != 0
    assert _run(sandbox_case, f"cat {shlex.quote(str(home / '.env.example'))}").returncode != 0
    assert _run(sandbox_case, f"cat {shlex.quote(str(tmp_path / '.env.example'))}").returncode != 0


@pytest.mark.parametrize(
    "name",
    [
        ".env.local", "service.env", "id_rsa", "id_ed25519.pub",
        "secret.pem", "secret.key", ".ssh/config",
    ],
)
def test_sensitive_name_patterns_are_denied(sandbox_case, name):
    workspace, *_ = sandbox_case
    path = workspace / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("FAKE_CREDENTIAL")
    result = _run(sandbox_case, f"cat {shlex.quote(str(path))}")
    assert result.returncode != 0
    assert "FAKE_CREDENTIAL" not in result.stdout


def test_system_cert_readable_but_workspace_pem_and_key_stay_private(sandbox_case):
    system_cert = Path("/private/etc/ssl/cert.pem")
    if not system_cert.is_file():
        pytest.skip("本机没有 macOS 系统证书文件")
    result = _run(sandbox_case, f"head -c 1 {shlex.quote(str(system_cert))} > /dev/null")
    assert result.returncode == 0, result.stderr

    workspace, *_ = sandbox_case
    for name in ("fake.pem", "fake.key"):
        path = workspace / name
        path.write_text("FAKE_PRIVATE_DATA")
        assert _run(sandbox_case, f"cat {name}").returncode != 0
        assert _run(sandbox_case, f"echo modified > {name}").returncode != 0
        assert path.read_text() == "FAKE_PRIVATE_DATA"


@pytest.mark.parametrize(
    "name",
    [
        ".venv/lib/python3.11/site-packages/certifi/cacert.pem",
        ".venv/certifi/cacert.pem",
        "lib/site-packages/certifi/cacert.pem",
        ".cache/uv/archive-v0/x/certifi/cacert.pem",
    ],
)
def test_dependency_certificate_bundles_are_readable_and_writable(sandbox_case, name):
    workspace, *_ = sandbox_case
    path = workspace / name
    path.parent.mkdir(parents=True)
    quoted = shlex.quote(name)
    result = _run(sandbox_case, f"printf FAKE_CA > {quoted} && cat {quoted}")
    assert result.returncode == 0, result.stderr
    assert result.stdout == path.read_text() == "FAKE_CA"


@pytest.mark.parametrize(
    "name",
    [
        "x.pem", "certs/server.pem", "other.cache/certifi/cacert.pem",
        ".cache/uv/grpc/roots.pem", ".venv/cacert.pem",
        ".venv/x.key", ".cache/id_rsa", ".venv/.env",
    ],
)
def test_sensitive_files_still_denied_with_dependency_pem_exception(sandbox_case, name):
    workspace, *_ = sandbox_case
    path = workspace / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("FAKE_PRIVATE_DATA")
    quoted = shlex.quote(name)
    for command in (f"cat {quoted}", f"printf changed > {quoted}"):
        result = _run(sandbox_case, command)
        assert result.returncode != 0 and "Operation not permitted" in result.stderr
    assert path.read_text() == "FAKE_PRIVATE_DATA"


def test_relocated_pem_stays_private_in_cache(sandbox_case):
    workspace, *_ = sandbox_case
    source = workspace / "certs"
    source.mkdir()
    (source / "server.pem").write_text("FAKE_PRIVATE_DATA")
    cache = workspace / ".cache"
    cache.mkdir()
    relocated = source.rename(cache / "certs")

    result = _run(sandbox_case, f"cat {shlex.quote(str(relocated / 'server.pem'))}")
    assert result.returncode != 0 and "Operation not permitted" in result.stderr
    assert not result.stdout


def test_pem_stays_private_in_nested_virtualenv(sandbox_case):
    workspace, *_ = sandbox_case
    path = workspace / "a/.venv/k/server.pem"
    path.parent.mkdir(parents=True)
    path.write_text("FAKE_PRIVATE_DATA")

    result = _run(sandbox_case, f"cat {shlex.quote(str(path))}")
    assert result.returncode != 0 and "Operation not permitted" in result.stderr
    assert not result.stdout


def test_home_pem_and_key_stay_private_even_when_home_is_readable(
    sandbox_case, tmp_path, monkeypatch,
):
    home = tmp_path / "fake-user-home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    sandbox_case[-1].append(str(home))
    for name in ("fake.pem", "fake.key"):
        path = home / name
        path.write_text("FAKE_PRIVATE_DATA")
        result = _run(sandbox_case, f"cat {shlex.quote(str(path))}")
        assert result.returncode != 0
        assert "FAKE_PRIVATE_DATA" not in result.stdout

    bundle = home / ".cache" / "certifi" / "cacert.pem"
    bundle.parent.mkdir(parents=True)
    bundle.write_text("FAKE_HOME_CA")
    quoted = shlex.quote(str(bundle))
    result = _run(sandbox_case, f"cat {quoted}")
    assert result.returncode == 0 and result.stdout == "FAKE_HOME_CA", result.stderr
    assert _run(sandbox_case, f"printf changed > {quoted}").returncode != 0


def test_python_can_load_system_certificates_without_network(sandbox_case):
    command = "python3 -c 'import ssl; print(len(ssl.create_default_context().get_ca_certs()))'"
    env = {"PATH": "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "C"}
    baseline = subprocess.run(
        ["python3", "-c", "import ssl; print(len(ssl.create_default_context().get_ca_certs()))"],
        env=env, capture_output=True, text=True, timeout=15,
    )
    if baseline.returncode != 0 or not baseline.stdout.strip().isdigit():
        pytest.skip("本机 Python 不可用")
    if int(baseline.stdout.strip()) == 0:
        pytest.skip("本机 Python 未加载系统证书")
    result = _run(sandbox_case, command)
    assert result.returncode == 0, result.stderr
    assert int(result.stdout.strip()) == int(baseline.stdout.strip())


def test_palbot_session_and_media_remain_protected_inside_workspace(sandbox_case):
    workspace, home, media, session, *_ = sandbox_case
    assert _run(sandbox_case, f"cat {shlex.quote(str(session))}").returncode != 0
    assert _run(sandbox_case, f"echo x > {shlex.quote(str(home / 'new'))}").returncode != 0
    assert _run(sandbox_case, f"ls {shlex.quote(str(media))}").returncode == 0
    assert _run(sandbox_case, f"cat {shlex.quote(str(media / 'asset.txt'))}").stdout == "FAKE_MEDIA"
    assert _run(sandbox_case, f"touch {shlex.quote(str(media / 'new'))}").returncode != 0
    assert _run(sandbox_case, "echo ok > regular.txt").returncode == 0
    assert (workspace / "regular.txt").exists()


def test_seatbelt_mktemp_stays_inside_workspace_tmp(sandbox_case):
    workspace, _, _, _, readonly, extra = sandbox_case
    home = Path.home() / ".palbot"
    home.mkdir()
    session = home / "main.jsonl"
    session.write_text("FAKE_SESSION")
    case = workspace, home, home / "media", session, readonly, extra
    temp = ensure_tmp_dir(workspace)
    # macOS 无参数的 mktemp 优先使用 Darwin 用户临时目录。
    result = _run(case, 'mktemp "$TMPDIR/palbot.XXXXXX"')
    assert result.returncode == 0, result.stderr
    created = Path(result.stdout.strip())
    assert created.parent == temp and created.is_file()
    outside = f"/tmp/{created.name}-palbot-check"
    assert _run(case, f"touch {outside}").returncode != 0
    assert _run(case, f"cat {shlex.quote(str(session))}").returncode != 0


def test_run_shell_restores_workspace_tmp_and_falls_back_on_error(
    tmp_path, monkeypatch, shell_jobs,
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr(tools, "_WORKSPACE", workspace)
    monkeypatch.setattr(tools, "_SANDBOX_TERMINAL", True)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "turbo")
    temp = ensure_tmp_dir(workspace)
    temp.rmdir()
    command = 'printf "%s" "$TMPDIR"'
    assert tools.run_shell(command, jobs=shell_jobs) == f"exit_code: 0\n{temp}"
    assert temp.is_dir()
    temp.rmdir()
    temp.symlink_to(tmp_path, target_is_directory=True)
    assert tools.run_shell(command, jobs=shell_jobs) == f"exit_code: 0\n{workspace.resolve()}"

    monkeypatch.setattr(tools, "_SANDBOX_TERMINAL", False)
    monkeypatch.setenv("TMPDIR", "/example/unchanged")
    assert tools.run_shell(command, jobs=shell_jobs) == "exit_code: 0\n/example/unchanged"


def test_seatbelt_can_read_skills_but_cannot_write_them(sandbox_case):
    _, home, _, session, *_ = sandbox_case
    skill = home / "skills" / "x" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("FAKE_SKILL")
    result = _run(sandbox_case, f"cat {shlex.quote(str(skill))}")
    assert result.returncode == 0 and result.stdout == "FAKE_SKILL"
    assert _run(sandbox_case, f"touch {shlex.quote(str(skill.parent / 'new'))}").returncode != 0
    assert _run(sandbox_case, f"cat {shlex.quote(str(session))}").returncode != 0


def test_custom_session_directory_inside_workspace_stays_private(sandbox_case):
    workspace, _home, media, *_ = sandbox_case
    session_dir = workspace / "private-session"
    session_dir.mkdir()
    session = session_dir / "main.jsonl"
    session.write_text("FAKE_CUSTOM_SESSION")
    assert _run(sandbox_case, f"cat {shlex.quote(str(session))}", session=session).returncode != 0
    media_result = _run(
        sandbox_case, f"cat {shlex.quote(str(media / 'asset.txt'))}", session=session,
    )
    assert media_result.stdout == "FAKE_MEDIA"
    assert _run(sandbox_case, "echo ok > project-file", session=session).returncode == 0


def test_custom_session_directory_inside_media_stays_private(sandbox_case):
    _, _, media, *_ = sandbox_case
    session_dir = media / "private-session"
    session_dir.mkdir()
    session = session_dir / "main.jsonl"
    session.write_text("FAKE_CUSTOM_SESSION")
    (session_dir / "other.jsonl").write_text("FAKE_OTHER_SESSION")
    assert _run(sandbox_case, f"cat {shlex.quote(str(session_dir / 'other.jsonl'))}",
                session=session).returncode != 0
    assert _run(sandbox_case, f"cat {shlex.quote(str(media / 'asset.txt'))}",
                session=session).stdout == "FAKE_MEDIA"


def test_extra_readonly_directory_and_ancestor_cannot_be_changed(sandbox_case):
    workspace, _, _, _, readonly, _ = sandbox_case
    result = _run(sandbox_case, f"cat {shlex.quote(str(readonly / 'data.txt'))}")
    assert result.stdout == "FAKE_READONLY"
    assert _run(sandbox_case, f"echo x > {shlex.quote(str(readonly / 'new'))}").returncode != 0
    assert _run(sandbox_case, "mv thirdparty moved-thirdparty").returncode != 0
    assert (workspace / "thirdparty" / "readonly" / "data.txt").exists()


def test_bad_cwd_stops_entire_command(sandbox_case):
    workspace, *_ = sandbox_case
    result = _run(sandbox_case, "echo should-not-run > ran", cwd=workspace / "missing")
    assert result.returncode != 0
    assert not (workspace / "ran").exists()


def test_workspace_with_quotes_and_backslashes_runs(tmp_path):
    workspace = tmp_path / 'work"\\space'
    workspace.mkdir()
    home = tmp_path / "fake-palbot"
    media = home / "media"
    media.mkdir(parents=True)
    args = wrap_seatbelt(
        'echo ok > "file with space" && cat "file with space"', workspace,
        palbot_home=home, media_dir=media, session_path=home / "main.jsonl",
    )
    result = subprocess.run(args, cwd=workspace, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0 and result.stdout.strip() == "ok", result.stderr


def test_local_development_tools_work_with_configured_read_paths(sandbox_case):
    if not shutil.which("git") or not shutil.which("python3"):
        pytest.skip("本机缺少 git 或 python3")
    git = _run(sandbox_case, "git init -q && git status --short")
    assert git.returncode == 0, git.stderr
    python = _run(sandbox_case, "python3 -c 'import ssl, json; print(12345)'")
    assert python.returncode == 0 and python.stdout.strip() == "12345", python.stderr
    if Path("/opt/homebrew/bin/uv").exists():
        uv = _run(sandbox_case, "/opt/homebrew/bin/uv --version")
        assert uv.returncode == 0 and uv.stdout.startswith("uv "), uv.stderr
        if Path("/opt/homebrew/bin/python3").exists():
            command = (
                "/opt/homebrew/bin/uv run --offline --no-project "
                "--python /opt/homebrew/bin/python3 python -c 'print(54321)'"
            )
            uv_run = _run(sandbox_case, command)
            assert uv_run.returncode == 0 and uv_run.stdout.strip() == "54321", uv_run.stderr
            assert (sandbox_case[0] / ".cache" / "uv").exists()
