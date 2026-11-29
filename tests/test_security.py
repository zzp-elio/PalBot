"""权限与安全体系单元测试。

验证：
1. 通配符模式匹配与管道拆解；
2. 三档权限模式（manual / default / turbo）；
3. Safety Floor（自杀性命令绝对底线拦截）；
4. 敏感凭证屏蔽与 .env.example 放行；
5. 会话白名单记忆（消除审批疲劳）；
6. macOS 原生 Seatbelt 沙箱命令包装。
"""

import os
import subprocess

import pytest

from palbot.tooling.sandbox import generate_seatbelt_profile, is_seatbelt_available, wrap_seatbelt
from palbot.tooling.security import (
    PermissionEffect,
    SessionApprovals,
    ToolPolicyEvaluator,
    is_sensitive_path,
    pattern_to_regex,
    split_shell_segments,
)
from palbot.tooling.tools import (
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


class _ShellPolicy:
    def __init__(self, mode, memory=None):
        self.evaluator = ToolPolicyEvaluator(mode=mode, memory=memory)

    def evaluate(self, command):
        return self.evaluator.evaluate("run_shell", command).value


def test_split_shell_segments():
    # 测试复合命令拆解
    assert split_shell_segments("echo a && echo b") == ["echo a", "echo b"]
    assert split_shell_segments("ls -la ; rm -rf / ; pwd") == ["ls -la", "rm -rf /", "pwd"]
    assert split_shell_segments("cat file || echo failed") == ["cat file", "echo failed"]
    assert split_shell_segments("ls src | wc -l") == ["ls src", "wc -l"]
    assert split_shell_segments("") == []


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


def test_shell_env_example_exemption_is_case_insensitive():
    evaluator = ToolPolicyEvaluator(mode="default")
    for command in (
        "cat .env.example",
        "cat .ENV.EXAMPLE",
        "cat ./.env.example",
        "cat docs/.Env.Example",
        'cat "my docs/.ENV.EXAMPLE"',
    ):
        assert evaluator.evaluate("run_shell", command) == PermissionEffect.ALLOW, command

    for mode in ("default", "turbo"):
        evaluator = ToolPolicyEvaluator(mode=mode)
        for command in (
            "cat .env.example .ENV",
            "cat .env.example; cat .env.local",
            "cat .ENV.LOCAL",
            "cat .env",
            "cat ./.Env.Example docs/.ENV.PROD",
            "cat .ENV.EXAMPLE/docs/.env",
        ):
            result = evaluator.evaluate("run_shell", command)
            assert result == PermissionEffect.DENY, (mode, command)


def test_permission_modes_classification():
    # 1. manual 模式：任何命令均需审批 (ask)，但自杀命令直接拒绝 (deny)
    clf_manual = _ShellPolicy(mode="manual")
    assert clf_manual.evaluate("git status") == PermissionEffect.ASK.value
    assert clf_manual.evaluate("ls") == PermissionEffect.ASK.value
    assert clf_manual.evaluate("rm -rf /") == PermissionEffect.DENY.value

    # 2. default 模式：只读放行，未知命令询问，高危命令拒绝
    clf_default = _ShellPolicy(mode="default")
    assert clf_default.evaluate("git status") == PermissionEffect.ALLOW.value
    assert clf_default.evaluate("git diff") == PermissionEffect.ALLOW.value
    assert clf_default.evaluate("ls -la") == PermissionEffect.ALLOW.value
    assert clf_default.evaluate("pytest tests/") == PermissionEffect.ASK.value
    assert clf_default.evaluate("uv add requests") == PermissionEffect.ASK.value
    assert clf_default.evaluate("rm -rf /") == PermissionEffect.DENY.value

    # 3. turbo 模式：所有命令放行，但自杀命令绝对不可逾越 (Safety Floor)
    clf_turbo = _ShellPolicy(mode="turbo")
    assert clf_turbo.evaluate("pytest tests/") == PermissionEffect.ALLOW.value
    assert clf_turbo.evaluate("uv add requests") == PermissionEffect.ALLOW.value
    assert clf_turbo.evaluate("npm install") == PermissionEffect.ALLOW.value
    assert clf_turbo.evaluate("rm -rf /") == PermissionEffect.DENY.value
    assert clf_turbo.evaluate("rm -rf ~") == PermissionEffect.DENY.value
    assert clf_turbo.evaluate("diskutil eraseDisk") == PermissionEffect.DENY.value


def test_chained_command_safety_downgrade():
    clf = _ShellPolicy(mode="default")
    # 单独的 echo 安全
    assert clf.evaluate("echo safe") == PermissionEffect.ALLOW.value
    # 复合命令中混入未知命令 -> 降级为 ask
    assert clf.evaluate("echo safe ; npm install") == PermissionEffect.ASK.value
    # 复合命令中混入毁灭命令 -> 降级为 deny
    assert clf.evaluate("echo safe && rm -rf /") == PermissionEffect.DENY.value


@pytest.mark.parametrize(
    "command",
    [
        "git diff --output=~/.zshrc",
        "git -c core.pager=x log", "find . -delete", r"find . -exec rm {} \;",
        r"find . -execdir sh -c x \;", "rg --pre x foo", "echo hi > a.txt",
        "find . '-delete'", "find . $'-delete'", 'find . $"-delete"',
        r"find . -\delete",
        "git diff '--out''put=/tmp/example'", "rg '--pre=cat' foo",
        "cat $(ls)", 'echo "$(ls)"', "git status && rm a.txt", "sleep 1 & ls",
        "git status && " + "\\", "echo 'unclosed", "lsof", "lsblk",
    ],
)
def test_default_asks_for_unsafe_or_unrecognized_commands(command):
    assert _ShellPolicy(mode="default").evaluate(command) == PermissionEffect.ASK.value
    assert _ShellPolicy(mode="turbo").evaluate(command) == PermissionEffect.ALLOW.value


@pytest.mark.parametrize(
    "command",
    [
        "git status", "git diff HEAD~1", "git status && git diff", "git status; git log",
        "ls src | wc -l", "find . -name '*.py'", "grep -rn foo src",
        "grep 'a | b' file.txt", "echo safe && echo ok",
    ],
)
def test_default_allows_safe_compound_commands(command):
    assert _ShellPolicy(mode="default").evaluate(command) == PermissionEffect.ALLOW.value


_READ_ONLY_BRANCH_COMMANDS = (
    "git branch",
    "git branch -a",
    "git branch --all",
    "git branch -r",
    "git branch --remotes",
    "git branch -v",
    "git branch -vv",
    "git branch --verbose",
    "git branch --list",
    "git branch -l",
    "git branch --list 'feat*'",
    "git branch --show-current",
    "git branch --contains HEAD",
    "git branch --no-contains HEAD",
    "git branch --merged main",
    "git branch --no-merged",
    "git branch --points-at HEAD",
    "git branch --format='%(refname)'",
    "git branch --format '%(refname)'",
    "git status && git branch -a",
)


@pytest.mark.parametrize("command", _READ_ONLY_BRANCH_COMMANDS)
def test_default_allows_known_read_only_git_branch_commands(command):
    assert ToolPolicyEvaluator().evaluate("run_shell", command) == PermissionEffect.ALLOW


@pytest.mark.parametrize(
    "command",
    [
        "git branch --d x", "git branch --d --forc t1",
        "git branch --mov a b", "git branch --cop a b",
        "git branch -D main", "git branch '-D' main", "git branch --delete x",
        "git branch -d x", "git branch -m a b", "git branch -vD x",
        "git branch -c a b", "git branch --copy a b", "git branch newname",
        "git branch -f feat HEAD~3", "git branch -u origin/x",
        "git branch --unset-upstream", "git branch --edit-description",
        "git branch --set-upstream-to=origin/x", "git branch -a && git branch --d x",
        "git branch --format", "git branch --format --output=/tmp/x",
        "git -C . branch", "git --no-pager branch",
    ],
)
def test_default_asks_for_git_branch_outside_read_only_allowlist(command):
    assert ToolPolicyEvaluator().evaluate("run_shell", command) == PermissionEffect.ASK


@pytest.mark.parametrize(
    ("mode", "command", "effect"),
    [
        ("default", "git status", PermissionEffect.ALLOW),
        ("default", "git log", PermissionEffect.ALLOW),
        ("default", "git diff", PermissionEffect.ALLOW),
        ("default", "git diff --output=/tmp/x", PermissionEffect.ASK),
        ("default", "git -c x=y status", PermissionEffect.ASK),
        ("manual", "git branch", PermissionEffect.ASK),
        ("turbo", "git branch --d x", PermissionEffect.ALLOW),
        ("turbo", "git branch x; rm -rf /", PermissionEffect.DENY),
    ],
)
def test_git_branch_allowlist_preserves_other_permission_rules(mode, command, effect):
    assert ToolPolicyEvaluator(mode=mode).evaluate("run_shell", command) == effect


def test_allowed_git_branch_commands_preserve_repository_state(tmp_path):
    env = {
        "PATH": os.defpath,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "LC_ALL": "C",
    }

    def run(*args: str) -> bytes:
        result = subprocess.run(args, cwd=tmp_path, env=env, capture_output=True, timeout=10)
        assert result.returncode == 0, (args, result.stderr)
        return result.stdout

    run("git", "init", "-q", "-b", "main")
    run("git", "-c", "user.name=PalBot Test", "-c", "user.email=palbot@example.invalid",
        "commit", "-qm", "fixture", "--allow-empty")
    run("git", "branch", "feat-demo")
    config = tmp_path / ".git" / "config"
    def snapshot() -> tuple[bytes, bytes, bytes]:
        return run("git", "branch", "--list"), config.read_bytes(), run("git", "show-ref")

    before = snapshot()
    evaluator = ToolPolicyEvaluator(mode="default", workspace=tmp_path)
    for command in _READ_ONLY_BRANCH_COMMANDS:
        assert evaluator.evaluate("run_shell", command) == PermissionEffect.ALLOW
        run("sh", "-c", command)
        assert snapshot() == before, command


def test_wildcard_case_sensitivity_and_safety_floor():
    assert not pattern_to_regex("git -c*").match("git -C /tmp status")
    assert pattern_to_regex("echo [red]*").match("echo [red]x")
    assert not pattern_to_regex("echo [red]*").match("echo rx")
    for mode in ("default", "manual", "turbo"):
        classifier = _ShellPolicy(mode=mode)
        for command in (
            "rm -rf /", "RM -RF /", "git status && rm -rf /", "echo safe && rm -rf /",
            "echo safe && diskutil eraseDisk", "echo safe && 'diskutil' eraseDisk",
            "echo safe || mkfs disk",
        ):
            assert classifier.evaluate(command) == PermissionEffect.DENY.value


def test_other_modes_keep_existing_behavior():
    turbo = _ShellPolicy(mode="turbo")
    for command in ("git branch -D main", "find . -delete", "cat $(ls)", "echo x > file"):
        assert turbo.evaluate(command) == PermissionEffect.ALLOW.value
    assert _ShellPolicy(mode="manual").evaluate("git status") == PermissionEffect.ASK.value


def test_static_rules_are_not_recompiled_per_evaluation(monkeypatch):
    def unexpected_compile(*args, **kwargs):
        raise AssertionError("静态规则不应重复编译")

    monkeypatch.setattr("palbot.tooling.security.pattern_to_regex", unexpected_compile)
    evaluator = ToolPolicyEvaluator(mode="default")
    for _ in range(100):
        assert evaluator.evaluate("run_shell", "git status && git diff") == PermissionEffect.ALLOW


def test_run_shell_checks_compound_commands_before_execution(tmp_path, monkeypatch, shell_jobs):
    monkeypatch.setattr("palbot.tooling.tools._WORKSPACE", tmp_path)
    monkeypatch.setattr("palbot.tooling.tools._PERMISSION_MODE", "default")
    monkeypatch.setattr("palbot.tooling.tools._SANDBOX_TERMINAL", False)
    monkeypatch.setattr("palbot.tooling.tools._APPROVAL_MEMORY", SessionApprovals())
    prompted = []
    monkeypatch.setattr(
        "palbot.tooling.tools._APPROVAL_HANDLER", lambda request: prompted.append(request.display),
    )

    safe = run_shell("echo one && echo two", jobs=shell_jobs)
    assert "one" in safe and "two" in safe and not prompted
    sample = tmp_path / "keep.txt"
    sample.write_text("假数据")
    blocked = run_shell("find . -delete", jobs=shell_jobs)
    assert "用户拒绝" in blocked and sample.exists()
    quoted = run_shell("find . '-delete'", jobs=shell_jobs)
    assert "用户拒绝" in quoted and sample.exists()
    assert prompted == ["find . -delete", "find . '-delete'"]


def test_approval_handler_in_run_shell(tmp_path, monkeypatch, shell_jobs):
    monkeypatch.chdir(tmp_path)
    set_workspace(tmp_path)
    set_permission_mode("default")

    # 未知命令（如 python -c ...）在无审批回调时被拦截
    output_blocked = run_shell("python -c \"print('blocked')\"", jobs=shell_jobs)
    assert "权限拦截" in output_blocked

    # 注入用户同意回调
    set_approval_handler(lambda request: "once")
    output_allowed = run_shell("python -c \"print('approved_ok')\"", jobs=shell_jobs)
    assert "approved_ok" in output_allowed

    # 注入用户拒绝回调
    set_approval_handler(lambda request: "reject")
    output_denied = run_shell("python -c \"print('denied')\"", jobs=shell_jobs)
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
        assert f"TMPDIR={ws.resolve() / '.palbot/tmp'}" in cmd_args
    else:
        assert cmd_args == ["sh", "-c", "echo test"]


@pytest.mark.skipif(
    not is_seatbelt_available(),
    reason="只在具备 sandbox-exec 的 macOS 环境运行物理沙箱验证",
)
def test_seatbelt_physical_confinement_on_macos(tmp_path, shell_jobs):
    ws = tmp_path / "ws"
    ws.mkdir()
    set_workspace(ws)
    set_permission_mode("turbo")  # turbo 模式下允许运行命令
    set_sandbox_terminal(True)    # 开启物理沙箱

    # 1. 在工作区内写文件正常工作
    out_inside = run_shell("echo 'hello inside' > inside.txt && cat inside.txt", jobs=shell_jobs)
    assert "hello inside" in out_inside

    # 2. 试图在工作区外写文件，操作系统内核直接抛出 Operation not permitted
    outside_file = tmp_path / "outside_victim.txt"
    out_outside = run_shell(f"touch {outside_file}", jobs=shell_jobs)
    assert "Operation not permitted" in out_outside or "exit_code: 1" in out_outside

    set_sandbox_terminal(False)
    set_permission_mode("default")


def test_split_shell_segments_quote_aware():
    # 引号内部的分号与 && 不会被误拆
    cmd = "python -c \"import sys; print('hello; world'); sys.exit(0)\""
    parts = split_shell_segments(cmd)
    assert len(parts) == 1
    assert parts[0] == cmd

    # 引号外部的分号正常切分
    cmd2 = "python -c \"print('a')\" ; python -c \"print('b')\""
    parts2 = split_shell_segments(cmd2)
    assert len(parts2) == 2
    assert parts2[0] == "python -c \"print('a')\""
    assert parts2[1] == "python -c \"print('b')\""


def test_split_shell_segments_rejects_unsupported_syntax():
    # 引号内部的管道符和分号不应触发操作符判定
    assert split_shell_segments("grep 'foo | bar' file.txt") == ["grep 'foo | bar' file.txt"]
    assert split_shell_segments("python -c \"x = 1; y = 2\"") == ["python -c \"x = 1; y = 2\""]

    assert split_shell_segments("cat file | grep text") == ["cat file", "grep text"]
    assert split_shell_segments(r"find . -exec rm {} \;") == [r"find . -exec rm {} \;"]
    for command in (
        "echo x > file", "cat < file", "cat $(ls)", 'echo "$(ls)"',
        "sleep 1 & ls", "ls |& cat", "echo x\nls", "echo x\\\nls",
        "find . $'-delete'", 'find . $"-delete"',
        "echo x\\", "echo 'unclosed", 'echo "unclosed',
    ):
        assert split_shell_segments(command) is None, command


@pytest.mark.parametrize("command", [
    "echo $(diskutil eraseDisk JHFS+ x disk2)",
    "printf ok\nmkfs /dev/x",
    "echo $(date); mkfs /dev/x",
    "echo ok & mkfs /dev/x",
    "echo $(date) | mkfs /dev/x",
    "echo ok\n(mkfs /dev/x)",
    'echo "$(mkfs /dev/x)"',
    'echo "`mkfs /dev/x`"',
])
def test_fallback_boundaries_apply_existing_safety_floor(command):
    assert split_shell_segments(command) is None
    memory = SessionApprovals()
    memory.allow_command(command)
    for mode in ("manual", "default", "turbo"):
        evaluator = ToolPolicyEvaluator(mode=mode, memory=memory)
        assert evaluator.evaluate("run_shell", command) == PermissionEffect.DENY


@pytest.mark.parametrize("command", [
    "echo $(date)",
    """echo 'text; mkfs /dev/x' "$(date)" """,
    """echo "text; mkfs /dev/x" "$(date)" """,
    r"echo $(date) \; mkfs /dev/x",
    "echo $(date)mkfs-note",
])
def test_fallback_without_safety_floor_keeps_mode_and_session_behavior(command):
    assert split_shell_segments(command) is None
    memory = SessionApprovals()
    for mode in ("manual", "default", "turbo"):
        expected = PermissionEffect.ALLOW if mode == "turbo" else PermissionEffect.ASK
        assert ToolPolicyEvaluator(mode=mode).evaluate("run_shell", command) == expected
    memory.allow_command(command)
    for mode in ("manual", "default"):
        evaluator = ToolPolicyEvaluator(mode=mode, memory=memory)
        assert evaluator.evaluate("run_shell", command) == PermissionEffect.ALLOW


def test_supported_segments_keep_existing_safety_floor_and_mode_behavior():
    for mode in ("manual", "default", "turbo"):
        evaluator = ToolPolicyEvaluator(mode=mode)
        assert evaluator.evaluate("run_shell", "ls; mkfs /dev/x") == PermissionEffect.DENY
        expected = PermissionEffect.ASK if mode == "manual" else PermissionEffect.ALLOW
        assert evaluator.evaluate("run_shell", "ls; git status") == expected


@pytest.mark.parametrize("command", [
    "(mkfs /dev/x)",
    "ls; (mkfs /dev/x)",
    "ls && (diskutil eraseDisk x)",
])
@pytest.mark.parametrize("mode", ["turbo", "default"])
def test_supported_segments_check_safety_floor_inside_parentheses(command, mode):
    evaluator = ToolPolicyEvaluator(mode=mode)
    assert evaluator.evaluate("run_shell", command) == PermissionEffect.DENY


def test_session_shell_approval_matches_only_complete_command():
    memory = SessionApprovals()
    evaluator = ToolPolicyEvaluator(mode="manual", memory=memory)
    for command in ("git status", "git status && rm a.txt", "bash -c 'echo hi'", "echo x > file"):
        assert evaluator.evaluate("run_shell", command) == PermissionEffect.ASK
        memory.allow_command(command)
        assert evaluator.evaluate("run_shell", command) == PermissionEffect.ALLOW
        assert evaluator.evaluate("run_shell", f"  {command}  ") == PermissionEffect.ALLOW

    for variant in (
        "git status -s", "git  status", "git status && rm b.txt",
        "bash -c 'echo bye'", "timeout 5 bash -c 'echo hi'", "echo x > another-file",
    ):
        assert evaluator.evaluate("run_shell", variant) == PermissionEffect.ASK
    fresh = ToolPolicyEvaluator(mode="manual")
    assert fresh.evaluate("run_shell", "git status") == PermissionEffect.ASK
    assert ToolPolicyEvaluator().evaluate("run_shell", "git status -s") == PermissionEffect.ALLOW


@pytest.mark.parametrize("mode", ["manual", "default", "turbo"])
def test_session_approval_cannot_override_safety_floor(mode):
    memory = SessionApprovals()
    evaluator = ToolPolicyEvaluator(mode=mode, memory=memory)
    for command in ("rm -rf /", "echo safe && rm -rf /", "cat .env"):
        memory.allow_command(command)
        assert evaluator.evaluate("run_shell", command) == PermissionEffect.DENY


@pytest.mark.parametrize("mode", ["default", "turbo"])
def test_file_tools_deny_sensitive_paths_regardless_of_case(tmp_path, monkeypatch, mode):
    monkeypatch.setattr("palbot.tooling.tools._WORKSPACE", tmp_path)
    monkeypatch.setattr("palbot.tooling.tools._PERMISSION_MODE", mode)
    monkeypatch.setattr("palbot.tooling.tools._SANDBOX_TERMINAL", False)
    for name in (".ENV", ".Env", "ID_RSA", "k.PEM", ".SsH/notes"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fake secret")
        with pytest.raises(ToolPermissionError, match="禁止访问"):
            read_file(name)
    with pytest.raises(ToolPermissionError, match="禁止访问"):
        write_file(".GIT/hooks/pre-commit", "fake hook")
    assert not (tmp_path / ".GIT").exists()
    for name in (".env.example", ".ENV.EXAMPLE"):
        (tmp_path / name).write_text("fake template")
        assert "fake template" in read_file(name)


def test_jsonl_dataset_not_flagged_sensitive(tmp_path):
    # .jsonl 不应被误判为敏感凭证，正常业务数据集应被放行
    dataset_file = tmp_path / "dataset.jsonl"
    dataset_file.write_text('{"question": "hello"}\n')
    assert not is_sensitive_path(dataset_file)


def test_file_action_approval_memory(tmp_path):
    memory = SessionApprovals()
    memory.allow_path("read", str(tmp_path.resolve() / "notes.txt"))
    evaluator = ToolPolicyEvaluator(mode="manual", workspace=tmp_path, memory=memory)
    assert evaluator.evaluate("read_file", "notes.txt") == PermissionEffect.ALLOW
    assert evaluator.evaluate("write_file", "notes.txt") == PermissionEffect.ASK
    memory.clear()
    assert evaluator.evaluate("read_file", "notes.txt") == PermissionEffect.ASK


@pytest.mark.parametrize("path", [
    "~/.zshrc", "~/.zprofile", "~/.zshenv", "~/.zlogin", "~/.ZSHRC",
    "~/.bashrc", "~/.bash_profile", "~/.bash_login", "~/.profile",
    "~/.palbot/main.jsonl", "~/.palbot/config.toml", "~/.palbot/logs/palbot.log",
    "scripts/.bashrc",
])
def test_default_asks_to_change_private_paths(tmp_path, path):
    default = ToolPolicyEvaluator(mode="default", workspace=tmp_path)
    turbo = ToolPolicyEvaluator(mode="turbo", workspace=tmp_path)

    assert default.evaluate("read_file", path) == PermissionEffect.ALLOW
    for tool in ("write_file", "edit_file"):
        assert default.evaluate(tool, path) == PermissionEffect.ASK
        assert turbo.evaluate(tool, path) == PermissionEffect.ALLOW


def test_default_private_write_approval_applies_only_to_exact_path(tmp_path):
    memory = SessionApprovals()
    evaluator = ToolPolicyEvaluator(workspace=tmp_path, memory=memory)
    path = tmp_path.resolve() / ".zshrc"
    memory.allow_path("read", str(path))
    assert evaluator.evaluate("edit_file", ".zshrc") == PermissionEffect.ASK

    memory.allow_path("edit", str(path))
    for tool in ("write_file", "edit_file"):
        assert evaluator.evaluate(tool, ".zshrc") == PermissionEffect.ALLOW
        assert evaluator.evaluate(tool, "other/.zshrc") == PermissionEffect.ASK
        for ordinary in ("README.md", "~/notes.txt", "~/.palbot-backup/main.jsonl", "~/.gitconfig"):
            assert evaluator.evaluate(tool, ordinary) == PermissionEffect.ALLOW


@pytest.mark.parametrize("mode", ["default", "turbo"])
def test_sensitive_file_denial_precedes_private_write_approval(tmp_path, mode):
    memory = SessionApprovals()
    evaluator = ToolPolicyEvaluator(mode=mode, workspace=tmp_path, memory=memory)
    for path in (tmp_path / ".env", tmp_path / ".palbot" / "server.pem", tmp_path / "id_ed25519"):
        resolved = str(path.resolve())
        memory.allow_path("edit", resolved)
        for tool in ("write_file", "edit_file"):
            assert evaluator.evaluate(tool, resolved) == PermissionEffect.DENY


def test_tool_policy_evaluator_file_tools(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    outside_file = outside_dir / "notes.txt"
    outside_file.write_text("outside content")

    evaluator = ToolPolicyEvaluator(mode="default", workspace=ws)

    # default 模式：纯看操作类型与安全底线，不越界判断工作区（空间由沙箱负责）
    # 无论工作区内还是外部，普通文件读写均 ALLOW
    assert evaluator.evaluate("read_file", str(ws / "demo.txt")) == PermissionEffect.ALLOW
    assert evaluator.evaluate("write_file", str(ws / "demo.txt")) == PermissionEffect.ALLOW
    assert evaluator.evaluate("read_file", str(outside_file)) == PermissionEffect.ALLOW
    assert evaluator.evaluate("write_file", str(outside_file)) == PermissionEffect.ALLOW

    # manual 模式：变动与读写均需审批 (ASK)
    manual_evaluator = ToolPolicyEvaluator(mode="manual", workspace=ws)
    assert manual_evaluator.evaluate("read_file", str(outside_file)) == PermissionEffect.ASK
    assert manual_evaluator.evaluate("write_file", str(outside_file)) == PermissionEffect.ASK

    # turbo 模式：写操作全速放行 (ALLOW)
    turbo_evaluator = ToolPolicyEvaluator(mode="turbo", workspace=ws)
    assert turbo_evaluator.evaluate("write_file", str(outside_file)) == PermissionEffect.ALLOW

    # 底线防御 (Safety Floor)：无论 turbo 还是 default，敏感凭证一律 DENY
    sensitive_file = outside_dir / ".env"
    assert turbo_evaluator.evaluate("read_file", str(sensitive_file)) == PermissionEffect.DENY
    assert turbo_evaluator.evaluate("write_file", str(sensitive_file)) == PermissionEffect.DENY
    assert evaluator.evaluate("write_file", str(sensitive_file)) == PermissionEffect.DENY

