from pathlib import Path

from palbot.messages import ToolUseBlock
from palbot.tools.builtin import default_tools, make_run_shell
from palbot.tools.registry import ToolRegistry


def test_write_and_read_file(tmp_path: Path) -> None:
    registry = ToolRegistry(default_tools(tmp_path, timeout_s=10.0))

    # 写文件并自动建父目录
    write_call = ToolUseBlock(
        id="c1",
        name="write_file",
        input={"path": "sub/dir/test.txt", "content": "hello world"},
    )
    res_w, is_err_w = registry.execute(write_call)
    assert not is_err_w
    assert "已写入 sub/dir/test.txt（11 字符）" in res_w
    assert (tmp_path / "sub/dir/test.txt").read_text(encoding="utf-8") == "hello world"

    # 读文件
    read_call = ToolUseBlock(
        id="c2",
        name="read_file",
        input={"path": "sub/dir/test.txt"},
    )
    res_r, is_err_r = registry.execute(read_call)
    assert not is_err_r
    assert res_r == "hello world"


def test_read_nonexistent_file(tmp_path: Path) -> None:
    registry = ToolRegistry(default_tools(tmp_path, timeout_s=10.0))
    read_call = ToolUseBlock(
        id="c3",
        name="read_file",
        input={"path": "not_found.txt"},
    )
    res, is_err = registry.execute(read_call)
    assert is_err
    assert "FileNotFoundError" in res


def test_path_traversal_forbidden(tmp_path: Path) -> None:
    registry = ToolRegistry(default_tools(tmp_path, timeout_s=10.0))
    call = ToolUseBlock(
        id="c4",
        name="write_file",
        input={"path": "../forbidden.txt", "content": "bad"},
    )
    res, is_err = registry.execute(call)
    assert is_err
    assert "PermissionError" in res
    assert "路径越界" in res


def test_run_shell_success(tmp_path: Path) -> None:
    registry = ToolRegistry(default_tools(tmp_path, timeout_s=10.0))
    call = ToolUseBlock(
        id="c5",
        name="run_shell",
        input={"command": "echo hi"},
    )
    res, is_err = registry.execute(call)
    assert not is_err
    assert "exit_code: 0" in res
    assert "hi" in res


def test_run_shell_timeout(tmp_path: Path) -> None:
    tool = make_run_shell(tmp_path, timeout_s=0.5)
    registry = ToolRegistry([tool])
    call = ToolUseBlock(
        id="c6",
        name="run_shell",
        input={"command": "sleep 2"},
    )
    res, is_err = registry.execute(call)
    assert not is_err
    assert "命令超时（0.5 秒）：sleep 2" in res
