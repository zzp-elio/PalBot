"""权限与安全体系单元测试。

验证：
1. 通配符模式匹配与管道拆解；
2. 三档权限模式（manual / default / turbo）；
3. Safety Floor（自杀性命令绝对底线拦截）；
4. 敏感凭证屏蔽与 .env.example 放行；
5. 会话白名单记忆（消除审批疲劳）；
6. macOS 原生 Seatbelt 沙箱命令包装。
"""

import json
import multiprocessing

import pytest

from palbot.sandbox import generate_seatbelt_profile, is_seatbelt_available, wrap_seatbelt
from palbot.security import (
    ApprovalMemory,
    PermissionEffect,
    ToolPolicyEvaluator,
    command_save_pattern,
    is_sensitive_path,
    pattern_to_regex,
    save_patterns,
    split_shell_segments,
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


class _ShellPolicy:
    def __init__(self, mode, memory=None):
        self.evaluator = ToolPolicyEvaluator(mode=mode, memory=memory)

    def evaluate(self, command):
        return self.evaluator.evaluate("run_shell", command).value


def _save_in_process(workspace, store_dir, barrier, index):
    memory = ApprovalMemory.load(workspace, store_dir=store_dir)
    barrier.wait(timeout=15)
    memory.add("run_shell", [f"tool{index} *"])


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
        "git branch -D main", "git branch --delete x", "git branch -m a b",
        "git branch -c a b", "git branch --copy a b", "git diff --output=~/.zshrc",
        "git -c core.pager=x log", "find . -delete", r"find . -exec rm {} \;",
        r"find . -execdir sh -c x \;", "rg --pre x foo", "echo hi > a.txt",
        "find . '-delete'", "find . $'-delete'", 'find . $"-delete"',
        r"find . -\delete", "git branch '-D' main",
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
        "ls src | wc -l", "git branch", "git branch -a", "git branch --show-current",
        "git branch --contains HEAD", "find . -name '*.py'", "grep -rn foo src",
        "grep 'a | b' file.txt", "echo safe && echo ok",
    ],
)
def test_default_allows_safe_compound_commands(command):
    assert _ShellPolicy(mode="default").evaluate(command) == PermissionEffect.ALLOW.value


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


def test_other_modes_and_remembered_commands_keep_existing_behavior():
    turbo = _ShellPolicy(mode="turbo")
    for command in ("git branch -D main", "find . -delete", "cat $(ls)", "echo x > file"):
        assert turbo.evaluate(command) == PermissionEffect.ALLOW.value
    assert _ShellPolicy(mode="manual").evaluate("git status") == PermissionEffect.ASK.value
    memory = ApprovalMemory()
    memory.add("run_shell", ["git status *"])
    classifier = _ShellPolicy(mode="default", memory=memory)
    assert classifier.evaluate("git status && touch file") == PermissionEffect.ASK.value
    memory.add("run_shell", ["echo *"])
    assert classifier.evaluate("echo safe && diskutil eraseDisk") == PermissionEffect.DENY.value


def test_static_rules_are_not_recompiled_per_evaluation(monkeypatch):
    def unexpected_compile(*args, **kwargs):
        raise AssertionError("静态规则不应重复编译")

    monkeypatch.setattr("palbot.security.pattern_to_regex", unexpected_compile)
    evaluator = ToolPolicyEvaluator(mode="default")
    for _ in range(100):
        assert evaluator.evaluate("run_shell", "git status && git diff") == PermissionEffect.ALLOW


def test_run_shell_checks_compound_commands_before_execution(tmp_path, monkeypatch):
    monkeypatch.setattr("palbot.tools._WORKSPACE", tmp_path)
    monkeypatch.setattr("palbot.tools._PERMISSION_MODE", "default")
    monkeypatch.setattr("palbot.tools._SANDBOX_TERMINAL", False)
    monkeypatch.setattr("palbot.tools._APPROVAL_MEMORY", ApprovalMemory())
    prompted = []
    monkeypatch.setattr(
        "palbot.tools._APPROVAL_HANDLER", lambda request: prompted.append(request.display),
    )

    safe = run_shell("echo one && echo two")
    assert "one" in safe and "two" in safe and not prompted
    sample = tmp_path / "keep.txt"
    sample.write_text("假数据")
    blocked = run_shell("find . -delete")
    assert "用户拒绝" in blocked and sample.exists()
    quoted = run_shell("find . '-delete'")
    assert "用户拒绝" in quoted and sample.exists()
    assert prompted == ["find . -delete", "find . '-delete'"]


def test_approval_memory_session_whitelist():
    memory = ApprovalMemory()
    clf = _ShellPolicy(mode="default", memory=memory)

    # 初始状态：pytest 需要审批
    assert clf.evaluate("pytest tests/test_security.py") == PermissionEffect.ASK.value

    # 用户在卡片上选择 [a] 本会话记住 pytest
    memory.add("run_shell", ["pytest *"])

    # 现在同类命令在当前会话免打扰放行
    assert clf.evaluate("pytest tests/test_security.py") == PermissionEffect.ALLOW.value
    assert clf.evaluate("pytest -v") == PermissionEffect.ALLOW.value
    assert not pattern_to_regex(memory.rules_for("run_shell")[0]).match("PYTEST -v")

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
    set_approval_handler(lambda request: "once")
    output_allowed = run_shell("python -c \"print('approved_ok')\"")
    assert "approved_ok" in output_allowed

    # 注入用户拒绝回调
    set_approval_handler(lambda request: "reject")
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


def test_command_save_patterns():
    assert command_save_pattern("git status") == "git status *"
    assert command_save_pattern("git checkout -b feature") == "git checkout *"
    assert command_save_pattern("npm run build") == "npm run build *"
    assert command_save_pattern("uv run pytest") == "uv run pytest *"
    assert command_save_pattern("ls -la /tmp") == "ls *"
    assert command_save_pattern("") is None
    assert save_patterns("pytest && git push origin main") == ["pytest *", "git push *"]
    assert save_patterns("pytest && rm a") is None
    assert save_patterns("echo a > b") is None


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("git checkout -b x", "git checkout *"), ("git stash pop", "git stash pop *"),
        ("npm run build", "npm run build *"), ("npm run", None), ("ls -la", "ls *"),
        ("pytest -x", "pytest *"), ("uv run pytest", "uv run pytest *"),
        ("uv pip install x", "uv pip *"), ("uv run", None),
        ("uv run python -c x", None), ("uv run python3 a.py", None),
        ("uv run --with rich python -c x", None), ("python a.py", "python a.py *"),
        ("python -c x", None), ("python3 a.py", None), ("python3 -c x", None),
        ("bash -lc make", None), ("rm a", None), ("sudo ls", None),
        ("env FOO=1 ls", None), ("FOO=1 pytest", None), ("git", None),
        ("python -m pytest", None), ("python -I -c x", None),
        ("/usr/bin/python3 a.py", None), ("/usr/bin/bash -c x", None),
        ("python3.11 a.py", None), ("git -c key=value status", None),
        ("uvx --from pkg tool", None), ("uv run /usr/bin/python3 a.py", None),
        ("uv run env pytest", None), ("uv run perl script.pl", None),
        ("uvx /usr/bin/python3 a.py", None),
        ("npm run --workspace=app test", None), ("python a*.py", None),
        ("python 'a b.py'", "python 'a b.py' *"),
    ],
)
def test_generated_persistent_prefixes(command, expected):
    assert command_save_pattern(command) == expected


def test_memory_applies_per_segment_and_respects_mode_and_floor(tmp_path):
    memory = ApprovalMemory()
    memory.add("run_shell", ["git status *", "pytest *", "cat *"])
    manual = ToolPolicyEvaluator(mode="manual", workspace=tmp_path, memory=memory)
    default = ToolPolicyEvaluator(mode="default", workspace=tmp_path, memory=memory)
    assert manual.evaluate("run_shell", "git status -s") == PermissionEffect.ALLOW
    assert manual.evaluate("run_shell", "git push") == PermissionEffect.ASK
    assert manual.evaluate("run_shell", "git status && git log") == PermissionEffect.ASK
    assert default.evaluate("run_shell", "git status && git log") == PermissionEffect.ALLOW
    assert default.evaluate("run_shell", "git status && rm a.txt") == PermissionEffect.ASK
    for evaluator in (manual, default):
        assert evaluator.evaluate("run_shell", "pytest && rm -rf /") == PermissionEffect.DENY
        assert evaluator.evaluate("run_shell", "cat .env") == PermissionEffect.DENY
    memory.add("edit", ["*"])
    assert manual.evaluate("write_file", "data.txt") == PermissionEffect.ALLOW
    assert manual.evaluate("read_file", "data.txt") == PermissionEffect.ASK
    assert manual.evaluate("write_file", ".env") == PermissionEffect.DENY


def test_remembered_prefix_preserves_argument_boundaries(tmp_path):
    memory = ApprovalMemory()
    pattern = command_save_pattern("python 'a b.py'")
    assert pattern is not None
    memory.add("run_shell", [pattern])
    evaluator = ToolPolicyEvaluator(mode="manual", workspace=tmp_path, memory=memory)
    assert evaluator.evaluate("run_shell", "python 'a b.py' x") == PermissionEffect.ALLOW
    assert evaluator.evaluate("run_shell", "python a b.py x") == PermissionEffect.ASK


def test_memory_persists_per_workspace_and_deduplicates(tmp_path):
    workspace = tmp_path / "project-a"
    other = tmp_path / "project-b"
    workspace.mkdir()
    other.mkdir()
    store = tmp_path / "permissions"
    memory = ApprovalMemory.load(workspace, store)
    memory.add("run_shell", ["git status *", "git status *"])
    memory.add("edit", ["*"])
    restored = ApprovalMemory.load(workspace, store)
    assert restored.rules_for("run_shell") == ["git status *"]
    assert restored.rules_for("edit") == ["*"]
    assert restored.path is not None and not restored.path.is_relative_to(workspace)
    assert restored.path.stat().st_mode & 0o777 == 0o600
    assert restored.path.parent.stat().st_mode & 0o777 == 0o700
    assert restored.path.with_suffix(".lock").stat().st_mode & 0o777 == 0o600
    payload = json.loads(restored.path.read_text())
    assert len(payload["rules"]) == 2
    other_memory = ApprovalMemory.load(other, store)
    assert other_memory.path != restored.path and not other_memory.rules


def test_default_memory_location_and_workspace_conflict(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    workspace = tmp_path / "project"
    workspace.mkdir()
    memory = ApprovalMemory.load(workspace)
    assert memory.store_dir == tmp_path / ".palbot" / "permissions"
    assert memory.can_persist
    conflicted = ApprovalMemory.load(tmp_path)
    assert not conflicted.can_persist and conflicted.path is None
    assert conflicted.warning and "工作区内" in conflicted.warning


def test_corrupt_store_is_backed_up_without_overwriting_previous_backup(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    store = tmp_path / "permissions"
    memory = ApprovalMemory.load(workspace, store)
    assert memory.path is not None
    store.mkdir()
    memory.path.write_text("not json")
    backup = memory.path.with_name(memory.path.name + ".corrupt")
    backup.write_text("older backup")
    restored = ApprovalMemory.load(workspace, store)
    assert not restored.rules and restored.warning and not memory.path.exists()
    assert backup.read_text() == "older backup"
    assert backup.with_name(backup.name + ".1").read_text() == "not json"
    restored.add("run_shell", ["pytest *"])
    assert ApprovalMemory.load(workspace, store).rules_for("run_shell") == ["pytest *"]


@pytest.mark.parametrize("contents", ["[]", '{"version": 1, "rules": "invalid"}', "\udcff"])
def test_corrupt_store_shapes_and_encoding_do_not_crash(tmp_path, contents):
    workspace = tmp_path / "project"
    workspace.mkdir()
    store = tmp_path / "permissions"
    memory = ApprovalMemory.load(workspace, store)
    assert memory.path is not None
    store.mkdir()
    memory.path.write_bytes(contents.encode("utf-8", errors="surrogateescape"))
    restored = ApprovalMemory.load(workspace, store)
    assert not restored.rules and restored.warning
    assert memory.path.with_name(memory.path.name + ".corrupt").exists()


def test_invalid_records_are_skipped_and_wrong_workspace_is_not_overwritten(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    store = tmp_path / "permissions"
    memory = ApprovalMemory.load(workspace, store)
    assert memory.path is not None
    store.mkdir()
    payload = {
        "version": 1, "workspace": str(workspace.resolve()),
        "rules": [{"action": [], "pattern": "*", "created": "now"},
                  {"action": "read", "pattern": "*", "created": "now"}],
    }
    memory.path.write_text(json.dumps(payload))
    restored = ApprovalMemory.load(workspace, store)
    assert restored.rules_for("read") == ["*"] and "1 条" in restored.warning
    payload["workspace"] = "/some-other-workspace"
    memory.path.write_text(json.dumps(payload))
    other = ApprovalMemory.load(workspace, store)
    assert not other.rules and not other.can_persist and other.warning
    assert json.loads(memory.path.read_text())["workspace"] == "/some-other-workspace"


def test_write_failure_keeps_in_memory_rule_and_warns(tmp_path, monkeypatch):
    workspace = tmp_path / "project"
    workspace.mkdir()
    memory = ApprovalMemory.load(workspace, tmp_path / "permissions")

    def fail():
        raise OSError("磁盘不可写")

    monkeypatch.setattr(memory, "_write_disk", fail)
    memory.add("run_shell", ["pytest *"])
    assert memory.rules_for("run_shell") == ["pytest *"]
    assert memory.warning and "仅本次运行有效" in memory.warning


def test_concurrent_memory_saves_merge_rules(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    store = tmp_path / "permissions"
    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(4)
    processes = [
        ctx.Process(target=_save_in_process, args=(workspace, store, barrier, index))
        for index in range(4)
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(20)
        assert not process.is_alive() and process.exitcode == 0
    restored = ApprovalMemory.load(workspace, store)
    assert set(restored.rules_for("run_shell")) == {f"tool{index} *" for index in range(4)}


def test_jsonl_dataset_not_flagged_sensitive(tmp_path):
    # .jsonl 不应被误判为敏感凭证，正常业务数据集应被放行
    dataset_file = tmp_path / "dataset.jsonl"
    dataset_file.write_text('{"question": "hello"}\n')
    assert not is_sensitive_path(dataset_file)


def test_file_action_approval_memory(tmp_path):
    memory = ApprovalMemory()
    memory.add("read", ["*"])
    evaluator = ToolPolicyEvaluator(mode="manual", workspace=tmp_path, memory=memory)
    assert evaluator.evaluate("read_file", "notes.txt") == PermissionEffect.ALLOW
    assert evaluator.evaluate("write_file", "notes.txt") == PermissionEffect.ASK
    memory.clear()
    assert evaluator.evaluate("read_file", "notes.txt") == PermissionEffect.ASK


def test_tool_policy_evaluator_file_tools(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    outside_file = outside_dir / "notes.txt"
    outside_file.write_text("outside content")

    evaluator = ToolPolicyEvaluator(mode="default", workspace_dir=ws)

    # default 模式：纯看操作类型与安全底线，不越界判断工作区（空间由沙箱负责）
    # 无论工作区内还是外部，普通文件读写均 ALLOW
    assert evaluator.evaluate("read_file", str(ws / "demo.txt")) == PermissionEffect.ALLOW
    assert evaluator.evaluate("write_file", str(ws / "demo.txt")) == PermissionEffect.ALLOW
    assert evaluator.evaluate("read_file", str(outside_file)) == PermissionEffect.ALLOW
    assert evaluator.evaluate("write_file", str(outside_file)) == PermissionEffect.ALLOW

    # manual 模式：变动与读写均需审批 (ASK)
    manual_evaluator = ToolPolicyEvaluator(mode="manual", workspace_dir=ws)
    assert manual_evaluator.evaluate("read_file", str(outside_file)) == PermissionEffect.ASK
    assert manual_evaluator.evaluate("write_file", str(outside_file)) == PermissionEffect.ASK

    # turbo 模式：写操作全速放行 (ALLOW)
    turbo_evaluator = ToolPolicyEvaluator(mode="turbo", workspace_dir=ws)
    assert turbo_evaluator.evaluate("write_file", str(outside_file)) == PermissionEffect.ALLOW

    # 底线防御 (Safety Floor)：无论 turbo 还是 default，敏感凭证一律 DENY
    sensitive_file = outside_dir / ".env"
    assert turbo_evaluator.evaluate("read_file", str(sensitive_file)) == PermissionEffect.DENY
    assert turbo_evaluator.evaluate("write_file", str(sensitive_file)) == PermissionEffect.DENY
    assert evaluator.evaluate("write_file", str(sensitive_file)) == PermissionEffect.DENY

