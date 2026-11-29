import shlex

import pytest

from palbot.tooling.sandbox import (
    _normalize_paths,
    _sbpl_quote,
    generate_seatbelt_profile,
    wrap_seatbelt,
)


def test_profile_orders_workspace_private_media_and_sensitive_rules(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    home = workspace / ".palbot"
    media = home / "media"
    session = home / "main.jsonl"
    readonly = tmp_path / "toolchain"
    profile = generate_seatbelt_profile(
        workspace, palbot_home=home, media_dir=media,
        extra_read=[str(readonly)], session_path=session,
    )
    ws = _sbpl_quote(str(workspace.resolve()))
    parent = _sbpl_quote(str(workspace.resolve().parent))
    home_path = _sbpl_quote(str(home.resolve()))
    media_path = _sbpl_quote(str(media.resolve()))
    skills_path = _sbpl_quote(str((home / "skills").resolve()))
    session_file = _sbpl_quote(str(session.resolve()))
    readonly_path = _sbpl_quote(str(readonly.resolve()))
    assert profile.index(f"(deny file-read* file-write* (subpath {parent}))") < profile.index(
        f"(allow file-read* file-write* (subpath {ws}))"
    )
    assert profile.index(f"(allow file-read* file-write* (subpath {ws}))") < profile.index(
        f"(deny file-read* file-write* (subpath {home_path}))"
    )
    assert profile.index(f"(allow file-read* (subpath {readonly_path}))") < profile.index(
        f"(deny file-read* file-write* (subpath {home_path}))"
    )
    assert profile.index(f"(deny file-read* file-write* (subpath {home_path}))") < profile.index(
        f"(allow file-read* (subpath {media_path}))"
    )
    assert profile.index(f"(allow file-read* (subpath {media_path}))") < profile.index(
        f"(deny file-read* file-write* (literal {session_file}))"
    )
    assert profile.index(f"(deny file-read* file-write* (subpath {home_path}))") < profile.index(
        f"(allow file-read* (subpath {skills_path}))"
    ) < profile.index(f"(deny file-write* (subpath {skills_path}))")
    assert any(
        home_path in line for line in profile.splitlines()
        if line.startswith("(deny file-write-unlink")
    )
    assert profile.index(f"(allow file-read* (subpath {media_path}))") < profile.index(
        '(regex #"/[.]env$"'
    )
    assert '(require-not (regex #"/[.]env[.]example$"))' in profile
    assert '(allow file-read* (regex #"/[.]env[.]example$"))' not in profile
    assert '(subpath "/Library")' not in profile
    assert '(subpath "/private")' not in profile
    assert '(subpath "/opt/homebrew")' not in profile


def test_read_paths_expand_deduplicate_and_reject_workspace_ancestors(tmp_path, monkeypatch):
    workspace = (tmp_path / "workspace").resolve()
    readonly = (tmp_path / "toolchain").resolve()
    monkeypatch.setenv("PALBOT_TEST_SANDBOX_ROOT", str(readonly))
    paths = _normalize_paths(
        [
            str(workspace.parent), str(workspace), "relative", "",
            "$PALBOT_TEST_SANDBOX_ROOT", str(readonly),
        ],
        workspace=workspace,
    )
    assert paths == [str(readonly)]


def test_paths_with_quotes_and_backslashes_are_escaped(tmp_path):
    workspace = tmp_path / 'work"\\space'
    workspace.mkdir()
    profile = generate_seatbelt_profile(workspace)
    assert _sbpl_quote(str(workspace.resolve())) in profile
    assert '\\"' in profile
    assert "\\\\" in profile


def test_outside_cwd_falls_back_to_workspace(tmp_path, monkeypatch):
    workspace = tmp_path / "work space"
    workspace.mkdir()
    monkeypatch.setattr("palbot.tooling.sandbox.is_seatbelt_available", lambda: True)
    args = wrap_seatbelt("echo ok", workspace, cwd=tmp_path / "outside")
    assert args[-1] == f"cd {shlex.quote(str(workspace.resolve()))} || exit\necho ok"


@pytest.mark.parametrize("location", ["workspace", "ancestor"])
def test_conflicting_session_directory_is_rejected(tmp_path, location):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    session = (workspace if location == "workspace" else tmp_path) / "main.jsonl"
    with pytest.raises(ValueError, match="会话文件"):
        generate_seatbelt_profile(workspace, session_path=session)


def test_session_directory_cannot_cover_media(tmp_path):
    workspace = tmp_path / "workspace"
    home = tmp_path / "palbot"
    media = home / "media"
    with pytest.raises(ValueError, match="媒体"):
        generate_seatbelt_profile(
            workspace, palbot_home=home, media_dir=media, session_path=media / "main.jsonl",
        )
