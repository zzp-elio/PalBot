import subprocess

import pytest

from palbot.tasks.task_store import repository_key


def git(path, *args):
    return subprocess.run(
        ["git", "-C", str(path), *args], check=True, timeout=4, capture_output=True,
    )


@pytest.fixture
def worktrees(tmp_path):
    repo = tmp_path / "project"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=test@invalid",
        "commit", "--allow-empty", "-qm", "fixture")
    alias = tmp_path / "alias"
    alias.symlink_to(repo, target_is_directory=True)
    worktree = tmp_path / "worktree"
    git(repo, "worktree", "add", "--detach", str(worktree))
    return repo, alias, worktree


def test_repository_key_matches_git_common_dir(worktrees, tmp_path, monkeypatch):
    repo, alias, worktree = worktrees
    subdir = worktree / "docs"
    subdir.mkdir()
    non_git = tmp_path / "plain"
    non_git.mkdir()
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "unrelated"))
    assert {repository_key(path) for path in (repo, alias, worktree, subdir)} == {
        str((repo / ".git").resolve()),
    }
    assert repository_key(non_git) == str(non_git.resolve())
