import json
import os
import re
import shlex
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from palbot import output, tools
from palbot.agent import run_tool


def test_expired_output_and_cleanup_when_saving(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "default")
    monkeypatch.setattr(output, "RESULT_RETENTION_SECONDS", 60)
    output.deliver_tool_output("x" * 11_000, "old", tmp_path)
    directory = tmp_path / output.RESULT_DIR
    [old] = directory.glob("*.txt")
    earlier = time.time() - 61
    os.utime(old, (earlier, earlier))
    output.deliver_tool_output("y" * 11_000, "new", tmp_path)
    assert not old.exists()
    assert "已过期删除" in tools.read_file(str(old.relative_to(tmp_path)))
    [new] = directory.glob("*.txt")
    os.utime(new, (earlier, earlier))
    output.clean_tool_results(tmp_path)
    assert not new.exists()


def test_failed_persistence_still_delivers_bounded_head_and_tail(tmp_path):
    (tmp_path / ".palbot").write_text("阻止创建目录")
    result = output.deliver_tool_output("HEAD" + "中" * 30_000 + "TAIL", "test", tmp_path)
    assert "HEAD" in result and "TAIL" in result and "全文未能保存" in result
    assert "共 30008 字符" in result and len(result) <= output.MAX_OUTPUT_CHARS


@pytest.mark.parametrize("days", [7, 45])
def test_saved_and_missing_output_hints_use_retention_constant(tmp_path, monkeypatch, days):
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "default")
    monkeypatch.setattr(output, "RESULT_RETENTION_SECONDS", days * 86400)
    preview = output.deliver_tool_output("x" * 11_000, "retention", tmp_path)
    assert f"保留 {days} 天" in preview
    [saved] = (tmp_path / output.RESULT_DIR).glob("*.txt")
    saved.unlink()
    missing = (
        f"文件不存在：可能已过期删除（保留 {days} 天），"
        "也可能路径写错了；需要的话请重新执行命令。"
    )
    assert tools.read_file(str(saved)) == missing
    assert tools.read_file(str(output.RESULT_DIR / "typo.txt")) == missing
    with pytest.raises(FileNotFoundError, match="文件不存在"):
        tools.read_file("ordinary-missing.txt")


def test_read_file_pages_and_truncates_single_long_line(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "default")
    lines = tmp_path / "lines"
    lines.write_text("z\n" * 2000 + "last\n")
    assert "offset=2001" in tools.read_file("lines")
    assert tools.read_file("lines", offset=2001, limit=2) == "last\n"
    assert "文件只有 2001 行" in tools.read_file("lines", offset=2002)
    lines.write_text("a" * 30_000 + "\nafter\n")
    page = tools.read_file("lines")
    assert "第 1 行已截断" in page and "offset=2" in page
    assert len(page) <= output.MAX_OUTPUT_CHARS
    assert tools.read_file("lines", offset=2) == "after\n"
    lines.write_text(("b" * 6000 + "\n") * 3)
    page = tools.read_file("lines", offset=2)
    assert "显示第 2–2 行，共 3 行" in page and "offset=3" in page
    assert not (tmp_path / ".palbot").exists()


@pytest.mark.parametrize("prefix", [
    "a",
    pytest.param("中", marks=pytest.mark.skipif(sys.platform != "darwin", reason="macOS cut -c")),
])
def test_long_line_hint_continues_at_first_omitted_character(
    tmp_path, monkeypatch, shell_jobs, prefix,
):
    monkeypatch.delenv("LANG", raising=False)
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "turbo")
    path = tmp_path / "long line's file.txt"
    line = prefix * 10_000 + "10001_MARK" + "b" * (40_000 - 10_010)
    path.write_text(f"前一行\n{line}\n后一行\n")
    page = tools.read_file(path.name, offset=2)
    preview, hint = page.split("\n", 1)
    command, start, stop = re.search(
        r"(export LC_ALL=en_US\.UTF-8; sed -n .* \| cut -c (\d+)-(\d+))\]", hint,
    ).groups()
    expected = f"export LC_ALL=en_US.UTF-8; sed -n '2p' {shlex.quote(str(path))} | cut -c "
    assert command.startswith(expected)
    assert int(start) == len(preview) + 1
    assert int(stop) == int(start) + output.MAX_OUTPUT_CHARS - len("exit_code: 0\n") - 2
    assert len(page) <= output.MAX_OUTPUT_CHARS and "offset=3" in hint
    call = SimpleNamespace(name="run_shell", arguments=json.dumps({"command": command}))
    result = run_tool(call, jobs=shell_jobs)
    assert result == f"exit_code: 0\n{line[int(start) - 1:int(stop)]}\n"
    assert "10001_MARK" in result


def test_shell_output_hard_cap_masks_secret_across_boundary(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "MAX_SHELL_OUTPUT_BYTES", 16)
    raw = tmp_path / "log"
    raw.write_bytes(b"\xffabcdefghijcredentialAFTER")
    read = tools._shell_output_reader({"credential": "SECRET"})
    result = read(raw)
    assert result.startswith("\ufffdabcdefghij[已隐藏:SECRET]")
    assert "仅保存前 20 MB" in result and "AFTER" not in result and "credential" not in result


def test_read_saved_output_when_workspace_is_home(monkeypatch):
    home = Path.home()
    monkeypatch.setattr(tools, "_WORKSPACE", home)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "default")
    monkeypatch.setattr(tools, "_SANDBOX_TERMINAL", True)
    output.deliver_tool_output("HEAD\n" + "data\n" * 3000 + "TAIL\n", "home", home)
    [path] = (home / output.RESULT_DIR).glob("*.txt")
    assert tools.read_file(str(path.relative_to(home)), offset=3002) == "TAIL\n"
