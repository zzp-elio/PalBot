"""权限与安全体系单元测试。

验证：
1. 通配符模式匹配与管道拆解；
2. 三档权限模式（manual / default / turbo）；
3. Safety Floor（自杀性命令绝对底线拦截）；
4. 敏感凭证屏蔽与 .env.example 放行；
5. 会话白名单记忆（消除审批疲劳）；
6. macOS 原生 Seatbelt 沙箱命令包装。
"""

import pytest

from palbot.sandbox import generate_seatbelt_profile, is_seatbelt_available, wrap_seatbelt
from palbot.security import (
    ApprovalMemory,
    CommandClassifier,
    PermissionEffect,
    is_sensitive_path,
    pattern_to_regex,
    split_commands,
)
from palbot.tools import (
    ToolPermissionError,
    read_file,
    run_shell,
    safe_path,
    set_approval_handler,
    set_permission_mode,
    set_sandbox_terminal,
    set_workspace,
    write_file,
)


def test_split_commands():
    # 测试复合命令拆解
    assert split_commands("echo a && echo b") == ["echo a", "echo b"]
    assert split_commands("ls -la ; rm -rf / ; pwd") == ["ls -la", "rm -rf /", "pwd"]
    assert split_commands("cat file || echo failed") == ["cat file", "echo failed"]
    assert split_commands("") == []


def test_pattern_to_regex_wildcard():
    # 模拟 OpenCode 风格通配符匹配
    p_git = pattern_to_regex("git *")
    assert p_git.match("git status")
    assert p_git.match("git")
    assert p_git.match("git diff --stat")
    assert not p_git.match("got status")

    p_rm = pattern_to_regex("rm -rf /*")
    assert p_rm.match("rm -rf /")
    assert p_rm.match("rm -rf /etc")
    assert not p_rm.match("rm file.txt")


def test_env_example_allowed_and_env_denied(tmp_path):
    set_workspace(tmp_path)

    # 1. .env.example 必须被明确放行
    example_file = tmp_path / ".env.example"
    example_file.write_text("PALBOT_API_KEY=your_key_here\n")
    assert not is_sensitive_path(example_file)
    assert read_file(".env.example") == "PALBOT_API_KEY=your_key_here\n"

    # 写 .env.example 也是允许的
    write_file(".env.example", "UPDATED=1\n")
    assert read_file(".env.example") == "UPDATED=1\n"

    # 2. 真实的 .env 与各类变种必须被严格拦截
    real_env = tmp_path / ".env"
    real_env.write_text("SECRET=123\n")
    assert is_sensitive_path(real_env)

    with pytest.raises(ToolPermissionError, match="禁止访问敏感凭证"):
        safe_path(".env")
    with pytest.raises(ToolPermissionError, match="禁止访问敏感凭证"):
        read_file(".env")
    with pytest.raises(ToolPermissionError, match="禁止访问敏感凭证"):
        write_file(".env.local", "ATTACK")


def test_permission_modes_classification():
    # 1. manual 模式：任何命令均需审批 (ask)，但自杀命令直接拒绝 (deny)
    clf_manual = CommandClassifier(mode="manual")
    assert clf_manual.evaluate("git status") == PermissionEffect.ASK.value
    assert clf_manual.evaluate("ls") == PermissionEffect.ASK.value
    assert clf_manual.evaluate("rm -rf /") == PermissionEffect.DENY.value

    # 2. default 模式：只读放行，未知命令询问，高危命令拒绝
    clf_default = CommandClassifier(mode="default")
    assert clf_default.evaluate("git status") == PermissionEffect.ALLOW.value
    assert clf_default.evaluate("git diff") == PermissionEffect.ALLOW.value
    assert clf_default.evaluate("ls -la") == PermissionEffect.ALLOW.value
    assert clf_default.evaluate("pytest tests/") == PermissionEffect.ASK.value
    assert clf_default.evaluate("uv add requests") == PermissionEffect.ASK.value
    assert clf_default.evaluate("rm -rf /") == PermissionEffect.DENY.value

    # 3. turbo 模式：所有命令放行，但自杀命令绝对不可逾越 (Safety Floor)
    clf_turbo = CommandClassifier(mode="turbo")
    assert clf_turbo.evaluate("pytest tests/") == PermissionEffect.ALLOW.value
    assert clf_turbo.evaluate("uv add requests") == PermissionEffect.ALLOW.value
    assert clf_turbo.evaluate("npm install") == PermissionEffect.ALLOW.value
    assert clf_turbo.evaluate("rm -rf /") == PermissionEffect.DENY.value
    assert clf_turbo.evaluate("rm -rf ~") == PermissionEffect.DENY.value
    assert clf_turbo.evaluate("diskutil eraseDisk") == PermissionEffect.DENY.value


def test_chained_command_safety_downgrade():
    clf = CommandClassifier(mode="default")
    # 单独的 echo 安全
    assert clf.evaluate("echo safe") == PermissionEffect.ALLOW.value
    # 复合命令中混入未知命令 -> 降级为 ask
    assert clf.evaluate("echo safe ; npm install") == PermissionEffect.ASK.value
    # 复合命令中混入毁灭命令 -> 降级为 deny
    assert clf.evaluate("echo safe && rm -rf /") == PermissionEffect.DENY.value


def test_approval_memory_session_whitelist():
    memory = ApprovalMemory()
    clf = CommandClassifier(mode="default", memory=memory)

    # 初始状态：pytest 需要审批
    assert clf.evaluate("pytest tests/test_security.py") == PermissionEffect.ASK.value

    # 用户在卡片上选择 [a] 本会话记住 pytest
    memory.remember("pytest *")

    # 现在同类命令在当前会话免打扰放行
    assert clf.evaluate("pytest tests/test_security.py") == PermissionEffect.ALLOW.value
    assert clf.evaluate("pytest -v") == PermissionEffect.ALLOW.value

    # 其他未知命令仍然需要审批
    assert clf.evaluate("npm test") == PermissionEffect.ASK.value

    # 会话重置
    memory.clear()
    assert clf.evaluate("pytest -v") == PermissionEffect.ASK.value


def test_approval_handler_in_run_shell(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    set_workspace(tmp_path)
    set_permission_mode("default")

    # 未知命令（如 python -c ...）在无审批回调时被拦截
    output_blocked = run_shell("python -c \"print('blocked')\"")
    assert "权限拦截" in output_blocked

    # 注入用户同意回调
    set_approval_handler(lambda cmd: True)
    output_allowed = run_shell("python -c \"print('approved_ok')\"")
    assert "approved_ok" in output_allowed

    # 注入用户拒绝回调
    set_approval_handler(lambda cmd: False)
    output_denied = run_shell("python -c \"print('denied')\"")
    assert "用户拒绝" in output_denied

    # 恢复默认
    set_approval_handler(None)


def test_seatbelt_profile_and_wrapping(tmp_path):
    ws = tmp_path / "sandbox"
    ws.mkdir()

    profile = generate_seatbelt_profile(ws)
    assert "(version 1)" in profile
    assert "(deny default)" in profile
    assert f'(allow file-read* file-write* (subpath "{ws.resolve()}"))' in profile
    assert "(allow process*)" in profile
    assert "(allow mach*)" in profile
    assert "(allow network*)" in profile

    cmd_args = wrap_seatbelt("echo test", ws)
    if is_seatbelt_available():
        assert cmd_args[0] == "/usr/bin/sandbox-exec"
        assert "-p" in cmd_args
        assert f"HOME={ws.resolve()}" in cmd_args
        assert f"TMPDIR={ws.resolve()}" in cmd_args
    else:
        assert cmd_args == ["sh", "-c", "echo test"]


@pytest.mark.skipif(
    not is_seatbelt_available(),
    reason="只在具备 sandbox-exec 的 macOS 环境运行物理沙箱验证",
)
def test_seatbelt_physical_confinement_on_macos(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    set_workspace(ws)
    set_permission_mode("turbo")  # turbo 模式下允许运行命令
    set_sandbox_terminal(True)    # 开启物理沙箱

    # 1. 在工作区内写文件正常工作
    out_inside = run_shell("echo 'hello inside' > inside.txt && cat inside.txt")
    assert "hello inside" in out_inside

    # 2. 试图在工作区外写文件，操作系统内核直接抛出 Operation not permitted
    outside_file = tmp_path / "outside_victim.txt"
    out_outside = run_shell(f"touch {outside_file}")
    assert "Operation not permitted" in out_outside or "exit_code: 1" in out_outside

    set_sandbox_terminal(False)
    set_permission_mode("default")
