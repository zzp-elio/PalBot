import pytest

from palbot.tools import edit_file, read_file, run_shell, safe_path, truncate, write_file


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


def test_edit_file_unique_success(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write_file("hello.txt", "line1\nline2\nline3")
    msg = edit_file("hello.txt", "line2", "new_line2")
    assert msg == "已修改 hello.txt"
    assert read_file("hello.txt") == "line1\nnew_line2\nline3"


def test_edit_file_not_found_raises(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write_file("hello.txt", "line1\nline2")
    with pytest.raises(ValueError, match="未找到"):
        edit_file("hello.txt", "nonexistent", "foo")


def test_edit_file_multiple_occurrences_raises(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write_file("hello.txt", "dup\nline2\ndup")
    with pytest.raises(ValueError, match="出现了 2 次"):
        edit_file("hello.txt", "dup", "replaced")
    assert read_file("hello.txt") == "dup\nline2\ndup"
