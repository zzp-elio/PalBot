import pytest

from palbot.tools import read_file, run_shell, safe_path, truncate, write_file


def test_write_then_read(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write_file("sub/hello.txt", "hi")
    assert read_file("sub/hello.txt") == "hi"


def test_path_escape_rejected(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError):
        safe_path("../outside.txt")


def test_run_shell_and_truncate(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert "hi" in run_shell("echo hi")
    assert "已截断" in truncate("x" * 50, limit=10)
