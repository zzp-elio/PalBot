import os

import pytest

from palbot.tools import (
    ToolPermissionError,
    edit_file,
    read_file,
    run_shell,
    safe_path,
    set_workspace,
    truncate,
    write_file,
)


def test_write_then_read(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write_file("sub/hello.txt", "hi")
    assert read_file("sub/hello.txt") == "hi"


def test_path_escape_rejected(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    # ToolPermissionError 继承 ValueError 与 PermissionError，两者均可捕获
    with pytest.raises(ValueError):
        safe_path("../outside.txt")
    with pytest.raises(PermissionError):
        safe_path("../outside.txt")


def test_workspace_isolation_with_set_workspace(tmp_path):
    ws = tmp_path / "sandbox"
    ws.mkdir()
    set_workspace(ws)

    outside = tmp_path / "outside.txt"
    outside.write_text("secret")

    # 试图读取沙箱外的绝对路径或越界相对路径
    with pytest.raises(ToolPermissionError, match="路径越界"):
        safe_path(str(outside))
    with pytest.raises(ToolPermissionError, match="路径越界"):
        read_file("../outside.txt")

    # 沙箱内部读写完全正常
    write_file("inside.txt", "ok")
    assert read_file("inside.txt") == "ok"


def test_sensitive_files_rejected(tmp_path):
    set_workspace(tmp_path)

    # 尝试访问各种敏感文件与模式
    sensitive_paths = [
        ".env",
        ".env.local",
        "sub/.env",
        "prod.env",
        ".git/config",
        ".git/HEAD",
        "sub/.git/index",
        "session.jsonl",
        "chat.jsonl",
        "id_rsa",
        "id_rsa.pub",
        "id_ed25519",
        "server.pem",
        "privkey.key",
        "sub/.ssh/authorized_keys",
    ]

    for p in sensitive_paths:
        with pytest.raises(ToolPermissionError, match="权限拒绝"):
            safe_path(p)
        with pytest.raises(ToolPermissionError, match="权限拒绝"):
            write_file(p, "bad")


def test_symlink_escape_rejected(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    set_workspace(ws)

    secret_outside = tmp_path / "secret.txt"
    secret_outside.write_text("confidential")

    # 构造指向沙箱外的软链接
    link_outside = ws / "leak_link"
    os.symlink(secret_outside, link_outside)

    with pytest.raises(ToolPermissionError, match="路径越界"):
        read_file("leak_link")

    # 构造指向沙箱内 .env 的软链接
    real_env = ws / ".env"
    real_env.write_text("PALBOT_API_KEY=123")
    link_env = ws / "env_link"
    os.symlink(real_env, link_env)

    with pytest.raises(ToolPermissionError, match="权限拒绝"):
        read_file("env_link")


def test_run_shell_and_truncate(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    set_workspace(tmp_path)
    assert "hi" in run_shell("echo hi")
    assert "已截断" in truncate("x" * 50, limit=10)


def test_shell_dangerous_commands_intercepted(tmp_path):
    set_workspace(tmp_path)

    dangerous_commands = [
        "rm -rf /",
        "rm -fr ~",
        "rm -rf *",
        "rm -r -f /",
        "rm -f -r /",
        "rm -rf /tmp/foo",
        "cat .env",
        "cat .env.local",
        "source .env",
        "echo 123 > .env",
        "cat ~/.ssh/id_rsa",
        "cat /etc/passwd",
        "chmod 777 run.sh",
        "chmod -R 777 .",
        "sudo apt-get update",
        "chown root file.txt",
    ]

    for cmd in dangerous_commands:
        out = run_shell(cmd)
        assert "权限拒绝" in out, f"命令未被拦截: {cmd}, 输出: {out}"


def test_shell_env_sanitization(tmp_path, monkeypatch):
    set_workspace(tmp_path)
    monkeypatch.setenv("PALBOT_API_KEY", "super_secret_palbot_key")
    monkeypatch.setenv("OPENAI_API_KEY", "super_secret_openai_key")
    monkeypatch.setenv("CUSTOM_API_KEY", "super_secret_custom_key")
    monkeypatch.setenv("NORMAL_VAR", "visible_var")

    # 验证子进程无法获取敏感环境变量
    output = run_shell("echo KEY:$PALBOT_API_KEY:OPENAI:$OPENAI_API_KEY:NORMAL:$NORMAL_VAR")
    assert "exit_code: 0" in output
    assert "super_secret_palbot_key" not in output
    assert "super_secret_openai_key" not in output
    assert "super_secret_custom_key" not in output
    assert "NORMAL:visible_var" in output


def test_edit_file_unique_success(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    set_workspace(tmp_path)
    write_file("hello.txt", "line1\nline2\nline3")
    msg = edit_file("hello.txt", "line2", "new_line2")
    assert msg == "已修改 hello.txt"
    assert read_file("hello.txt") == "line1\nnew_line2\nline3"


def test_edit_file_not_found_raises(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    set_workspace(tmp_path)
    write_file("hello.txt", "line1\nline2")
    with pytest.raises(ValueError, match="未找到"):
        edit_file("hello.txt", "nonexistent", "foo")


def test_edit_file_multiple_occurrences_raises(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    set_workspace(tmp_path)
    write_file("hello.txt", "dup\nline2\ndup")
    with pytest.raises(ValueError, match="出现了 2 次"):
        edit_file("hello.txt", "dup", "replaced")
    assert read_file("hello.txt") == "dup\nline2\ndup"
