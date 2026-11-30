import asyncio
import json
import logging
import os
import re
import shlex
import stat
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from palbot import runtime as runtime_module
from palbot.channels import cli, tui
from palbot.config import Config
from palbot.core.agent import run_tool
from palbot.logs import ToolResult
from palbot.tasks.worker_runtime import V1WorkerSupervisor
from palbot.tooling import output, tools
from palbot.tooling.tool_context import ToolContext, WorkerToolHooks


def test_ensure_tmp_dir_creates_private_directory_and_preserves_ignore(tmp_path):
    directory = output.ensure_tmp_dir(tmp_path)
    assert directory == tmp_path.resolve() / ".palbot/tmp"
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE(directory.parent.stat().st_mode) == 0o700
    ignore = directory.parent / ".gitignore"
    assert ignore.read_text() == "*\n"
    ignore.write_text("# user's rules\n*\n")
    assert output.ensure_tmp_dir(tmp_path) == directory
    assert ignore.read_text() == "# user's rules\n*\n"
    directory.rmdir()
    directory.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(OSError, match="符号链接"):
        output.ensure_tmp_dir(tmp_path)


def test_prepare_tmp_dir_cleans_only_old_regular_files(tmp_path):
    directory = output.ensure_tmp_dir(tmp_path)
    old = directory / "sub" / "old.png"
    old.parent.mkdir()
    fresh = directory / "fresh.png"
    outside = tmp_path / "outside.png"
    for path in (old, fresh, outside):
        path.write_text("fixture")
    link = directory / "old-link.png"
    link.symlink_to(outside)
    directory_link = directory / "linked-dir"
    external = tmp_path / "external"
    external.mkdir()
    external_file = external / "external.txt"
    external_file.touch()
    directory_link.symlink_to(external, target_is_directory=True)
    earlier = time.time() - 31 * 86400
    for path in (old, link, outside, external_file):
        os.utime(path, (earlier, earlier), follow_symlinks=False)
    recent = time.time() - 86400
    os.utime(fresh, (recent, recent))

    output.prepare_tmp_dir(tmp_path)
    assert not old.exists() and old.parent.is_dir()
    assert fresh.is_file() and link.is_symlink() and outside.is_file()
    assert directory_link.is_symlink() and external_file.is_file()


@pytest.mark.parametrize("entry", [cli, tui], ids=["cli", "tui"])
@pytest.mark.parametrize("blocked", [False, True])
def test_startup_prepares_tmp_directory_or_warns(entry, blocked, tmp_path, monkeypatch, caplog):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    session = tmp_path / "session.jsonl"
    if blocked:
        (workspace / ".palbot").write_text("not a directory")
    config = Config("fake-key", "https://example.invalid", "fake-model", workspace, session,
                    builtin_skills=False)
    monkeypatch.setattr(runtime_module, "load_environment", dict)
    monkeypatch.setattr(runtime_module, "load_config", lambda: config)
    monkeypatch.setattr(runtime_module, "setup_logging", lambda *_, **__: None)
    monkeypatch.setattr(runtime_module, "OpenAI", lambda **_: None)
    for name in ("_WORKSPACE", "_PERMISSION_MODE", "_SANDBOX_TERMINAL", "_APPROVAL_HANDLER",
                 "_APPROVAL_MEMORY"):
        monkeypatch.setattr(tools, name, getattr(tools, name))
    if entry is cli:
        monkeypatch.setattr(cli, "input_reader", lambda queue: queue.put(None))
    else:
        def run(app):
            async def check():
                async with app.run_test():
                    assert app.runtime.session_path == session
            asyncio.run(check())

        monkeypatch.setattr(tui.PalBotApp, "run", run)

    with caplog.at_level(logging.WARNING):
        entry.main()
    assert (workspace / output.TMP_DIR).is_dir() == (not blocked)
    assert sum(record.msg == "tmp.prepare_failed" for record in caplog.records) == int(blocked)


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
    assert "共 30008 字符" in result and len(result) == 1000
    assert "read_file" not in result


@pytest.mark.parametrize("size", [9_999, 10_000, 10_001])
def test_shell_output_threshold_includes_exit_code_and_newline(
    tmp_path, monkeypatch, shell_jobs, size,
):
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "turbo")
    prefix = "exit_code: 0\n"
    text = "HEAD" + "中" * (size - len(prefix) - len("HEADTAIL\n")) + "TAIL\n"
    (tmp_path / "input.txt").write_text(text)
    call = SimpleNamespace(name="run_shell", arguments=json.dumps({"command": "cat input.txt"}))
    result = run_tool(call, jobs=shell_jobs)
    directory = tmp_path / output.RESULT_DIR
    if size <= 10_000:
        assert result == prefix + text
        assert not directory.exists()
        return

    head, omitted, total, tail, path = re.fullmatch(
        r"(.*)\n\.\.\.\[中间省略 (\d+) 字符，共 (\d+) 字符\]\.\.\.\n"
        r"(.*)\n完整输出（已隐藏密钥）保存在 `([^`]+)`，.*",
        result, re.DOTALL,
    ).groups()
    assert len(result) == 1000
    assert int(total) == size and int(omitted) == size - len(head) - len(tail)
    assert len(head) == (len(head) + len(tail)) // 5
    assert head == (prefix + text)[:len(head)] and text.endswith(tail)
    assert "offset/limit" in result and "grep/rg" in result
    [saved] = directory.glob("*.txt")
    assert saved == tmp_path / path
    assert saved.read_text() == prefix + text


def test_worker_rpc_output_uses_task_directory_and_redacts_before_saving(
    tmp_path, monkeypatch, shell_jobs,
):
    task_dir, repo = tmp_path / "task", tmp_path / "repo"
    task_dir.mkdir()
    repo.mkdir()
    worker = ToolContext("task", "sub", "run", task_dir, repo_path=repo)
    monkeypatch.setenv("EXAMPLE_API_KEY", "synthetic-web-credential")
    content = "HEAD\nsynthetic-web-credential\n" + "中" * 10_000 + "\nTAIL"
    supervisor = SimpleNamespace(
        jobs=shell_jobs, _tool_control=None,
        search=None, fetch=lambda url: {"url": url, "content": content},
    )

    def web_rpc(tool, arguments, call_id):
        request = {"tool": tool, "arguments": arguments, "call_id": call_id}
        return ToolResult(**V1WorkerSupervisor._remote_tool(
            supervisor, worker, request, (tools.WEB_FETCH,),
        ))

    call = SimpleNamespace(name=tools.WEB_FETCH, call_id="worker-1",
                           arguments=json.dumps({"url": "https://example.com"}))
    result = run_tool(call, jobs=shell_jobs, worker=worker,
                      worker_hooks=WorkerToolHooks(web_rpc=web_rpc))
    assert len(result) <= 1000 and "HEAD" in result and "TAIL" in result
    assert "synthetic-web-credential" not in result
    [saved] = (task_dir / output.RESULT_DIR).glob("*.txt")
    assert f"`{saved}`" in result
    assert "synthetic-web-credential" not in saved.read_text()
    call = SimpleNamespace(name="read_file", call_id="worker-2",
                           arguments=json.dumps({"path": str(saved), "offset": 5, "limit": 1}))
    page = run_tool(call, jobs=shell_jobs, worker=worker)
    assert "[已隐藏:EXAMPLE_API_KEY]" in page
    assert not (repo / output.RESULT_DIR).exists()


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
    assert "读完本行后再用 read_file(offset=2)" in page and "显示第 1–1 行" not in page
    assert len(page) <= output.MAX_OUTPUT_CHARS
    assert tools.read_file("lines", offset=2) == "after\n"
    lines.write_text(("b" * 6000 + "\n") * 3)
    page = tools.read_file("lines", offset=2)
    assert "显示第 2–2 行，共 3 行" in page and "offset=3" in page
    assert 6_000 < len(page) <= 10_000
    assert tools.read_file("lines", offset=3) == "b" * 6000 + "\n"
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
        r"`(export LC_ALL=en_US\.UTF-8; sed -n .* \| cut -c (\d+)-(\d+))`", hint,
    ).groups()
    expected = f"export LC_ALL=en_US.UTF-8; sed -n '2p' {shlex.quote(str(path))} | cut -c "
    assert command.startswith(expected)
    assert int(start) == len(preview) + 1
    assert int(stop) == int(start) + output.MAX_OUTPUT_CHARS - len("exit_code: 0\n") - 2
    assert len(page) <= output.MAX_OUTPUT_CHARS and "offset=3" in hint
    call = SimpleNamespace(name="run_shell", arguments=json.dumps({"command": command}))
    result = run_tool(call, jobs=shell_jobs)
    assert result == f"exit_code: 0\n{line[int(start) - 1:int(stop)]}\n"
    assert "10001_MARK" in result and len(result) == 10_000
    start, stop = int(start), int(stop)
    width = stop - start + 1
    collected = preview + result.removeprefix("exit_code: 0\n").removesuffix("\n")
    while stop < len(line):
        start, stop = stop + 1, stop + width
        call.arguments = json.dumps({"command": f"{expected}{start}-{stop}"})
        result = run_tool(call, jobs=shell_jobs)
        assert len(result) <= 10_000 and "完整输出" not in result
        collected += result.removeprefix("exit_code: 0\n").removesuffix("\n")
    assert collected == line
    assert not (tmp_path / output.RESULT_DIR).exists()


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
