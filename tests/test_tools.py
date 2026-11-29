import os
import shlex
import signal
import subprocess
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path

import pytest

from palbot.core.agent import run_tool
from palbot.core.turn_control import TurnControl, TurnInterrupted
from palbot.tasks.coordinator import V1TaskCoordinator
from palbot.tasks.task_store import V1TaskStore
from palbot.tooling.skills import default_skills_dir
from palbot.tooling.tools import (
    ApprovalRequest,
    ToolPermissionError,
    check_command_safety,
    edit_file,
    get_approval_handler,
    get_approval_memory,
    get_permission_mode,
    get_workspace,
    is_sandbox_terminal_enabled,
    read_file,
    run_shell,
    safe_path,
    set_approval_handler,
    set_permission_mode,
    set_sandbox_terminal,
    set_workspace,
    truncate,
    write_file,
)
from tests.test_worker_tools import call


def test_write_then_read(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write_file("sub/hello.txt", "hi")
    assert read_file("sub/hello.txt") == "hi"


def test_skills_are_readonly_in_sandbox_and_keep_manual_approval(tmp_path, monkeypatch):
    skill = default_skills_dir() / "x" / "SKILL.md"
    reference = skill.parent / "references" / "a.md"
    reference.parent.mkdir(parents=True)
    skill.write_text("技能正文")
    reference.write_text("参考资料")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr("palbot.tooling.tools._WORKSPACE", workspace)
    monkeypatch.setattr("palbot.tooling.tools._SANDBOX_TERMINAL", True)
    monkeypatch.setattr("palbot.tooling.tools._PERMISSION_MODE", "default")
    monkeypatch.setattr("palbot.tooling.tools._APPROVAL_HANDLER", lambda _: "once")
    assert read_file(str(skill)) == "技能正文"
    assert read_file(str(reference)) == "参考资料"
    for path in (workspace, Path.home()):
        monkeypatch.setattr("palbot.tooling.tools._WORKSPACE", path)
        with pytest.raises(ToolPermissionError, match="技能目录只读"):
            write_file(str(skill), "改写")
        with pytest.raises(ToolPermissionError, match="技能目录只读"):
            edit_file(str(skill), "技能", "改写")
    monkeypatch.setattr("palbot.tooling.tools._WORKSPACE", workspace)
    with pytest.raises(ToolPermissionError, match="工作区外部"):
        read_file(str(default_skills_dir().parent / "main.jsonl"))

    monkeypatch.setattr("palbot.tooling.tools._PERMISSION_MODE", "manual")
    seen = []
    monkeypatch.setattr(
        "palbot.tooling.tools._APPROVAL_HANDLER", lambda req: seen.append(req) or "once",
    )
    assert read_file(str(skill)) == "技能正文"
    assert len(seen) == 1 and seen[0].resource == str(skill.resolve())


def test_path_escape_rejected_under_sandbox(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    set_sandbox_terminal(True)
    try:
        # 物理沙箱开启下，越界相对路径必须被拦截
        with pytest.raises(ValueError):
            safe_path("../outside.txt")
        with pytest.raises(PermissionError):
            safe_path("../outside.txt")
    finally:
        set_sandbox_terminal(False)


def test_workspace_isolation_with_set_workspace(tmp_path):
    ws = tmp_path / "sandbox"
    ws.mkdir()
    set_workspace(ws)
    set_sandbox_terminal(True)

    outside = tmp_path / "outside.txt"
    outside.write_text("secret")

    try:
        # 物理沙箱开启下，试图读取沙箱外的绝对路径或越界相对路径
        with pytest.raises(ToolPermissionError, match="沙箱拦截"):
            safe_path(str(outside))
        with pytest.raises(ToolPermissionError, match="沙箱拦截"):
            read_file("../outside.txt")

        # 沙箱内部读写完全正常
        write_file("inside.txt", "ok")
        assert read_file("inside.txt") == "ok"
    finally:
        set_sandbox_terminal(False)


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


def test_jsonl_business_files_allowed(tmp_path):
    set_workspace(tmp_path)
    # 常规业务 jsonl 数据集不应被误杀
    res = write_file("dataset.jsonl", '{"name": "test"}')
    assert "已写入" in res
    assert read_file("dataset.jsonl") == '{"name": "test"}'


def test_symlink_escape_rejected(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    set_workspace(ws)
    set_sandbox_terminal(True)

    secret_outside = tmp_path / "secret.txt"
    secret_outside.write_text("confidential")

    try:
        # 构造指向沙箱外的软链接，在物理沙箱开启下被拦截
        link_outside = ws / "leak_link"
        os.symlink(secret_outside, link_outside)

        with pytest.raises(ToolPermissionError, match="沙箱拦截"):
            read_file("leak_link")
    finally:
        set_sandbox_terminal(False)

    # 构造指向沙箱内 .env 的软链接，即使沙箱关闭也因敏感凭证被底线拦截
    real_env = ws / ".env"
    real_env.write_text("PALBOT_API_KEY=123")
    link_env = ws / "env_link"
    os.symlink(real_env, link_env)

    with pytest.raises(ToolPermissionError, match="权限拒绝"):
        read_file("env_link")


def test_run_shell_and_truncate(tmp_path, monkeypatch, shell_jobs):
    monkeypatch.chdir(tmp_path)
    set_workspace(tmp_path)
    assert "hi" in run_shell("echo hi", jobs=shell_jobs)
    assert "已截断" in truncate("x" * 50, limit=10)


def test_interrupted_shell_elapsed_excludes_approval_wait(tmp_path, shell_jobs):
    previous = (
        get_permission_mode(), get_workspace(), is_sandbox_terminal_enabled(),
        get_approval_handler(),
    )
    set_permission_mode("manual")
    set_workspace(tmp_path)
    set_sandbox_terminal(False)
    control = TurnControl()
    errors = []

    def approve(_command):
        time.sleep(0.4)
        return "once"

    def run():
        try:
            run_shell("echo $$ > pid.txt; exec sleep 5", control=control, jobs=shell_jobs)
        except TurnInterrupted as exc:
            errors.append(exc)

    set_approval_handler(approve)
    started_at = time.monotonic()
    thread = threading.Thread(target=run)
    thread.start()
    try:
        deadline = time.monotonic() + 3
        while not (tmp_path / "pid.txt").exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert (tmp_path / "pid.txt").exists()
        control.cancel()
        thread.join(2)
        assert not thread.is_alive()
        assert len(errors) == 1 and errors[0].started
        assert errors[0].elapsed is not None
        assert errors[0].elapsed < time.monotonic() - started_at - 0.3
    finally:
        control.cancel()
        thread.join(6)
        set_permission_mode(previous[0])
        set_workspace(previous[1])
        set_sandbox_terminal(previous[2])
        set_approval_handler(previous[3])


def test_interrupted_shell_with_detached_child_holding_output(tmp_path, shell_jobs):
    previous = (get_permission_mode(), get_workspace(), is_sandbox_terminal_enabled())
    set_permission_mode("turbo")
    set_workspace(tmp_path)
    set_sandbox_terminal(False)
    control = TurnControl()
    outcomes = []
    escaped_pid = tmp_path / "escaped.pid"
    shell_pid = tmp_path / "shell.pid"
    child_code = (
        "import os, pathlib, time; os.setsid(); "
        f"pathlib.Path({str(escaped_pid)!r}).write_text(str(os.getpid())); "
        "time.sleep(8)"
    )
    command = (
        f"echo $$ > {shlex.quote(str(shell_pid))}; "
        f"{shlex.quote(sys.executable)} -c {shlex.quote(child_code)} & sleep 20"
    )

    def run():
        try:
            outcomes.append(run_shell(command, control=control, jobs=shell_jobs))
        except BaseException as exc:
            outcomes.append(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 4
        while not escaped_pid.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert escaped_pid.exists()
        assert shell_pid.exists()
        control.cancel()
        thread.join(4)
        assert not thread.is_alive()
        assert len(outcomes) == 1
        assert isinstance(outcomes[0], TurnInterrupted)
        assert outcomes[0].started
        with pytest.raises(ProcessLookupError):
            os.kill(int(shell_pid.read_text()), 0)
    finally:
        control.cancel()
        if escaped_pid.exists():
            # 只清理本测试创建的进程，产品逻辑不追杀脱离会话的进程。
            with suppress(ProcessLookupError):
                os.kill(int(escaped_pid.read_text()), signal.SIGTERM)
        thread.join(4)
        set_permission_mode(previous[0])
        set_workspace(previous[1])
        set_sandbox_terminal(previous[2])


def test_shell_dangerous_commands_intercepted(tmp_path, shell_jobs):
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
        out = run_shell(cmd, jobs=shell_jobs)
        assert "权限拒绝" in out, f"命令未被拦截: {cmd}, 输出: {out}"


def test_shell_keeps_environment_but_hides_known_credentials(tmp_path, monkeypatch, shell_jobs):
    set_workspace(tmp_path)
    monkeypatch.setattr("palbot.tooling.tools._PERMISSION_MODE", "turbo")
    monkeypatch.setenv("PALBOT_API_KEY", "super_secret_palbot_key")
    monkeypatch.setenv("OPENAI_API_KEY", "super_secret_openai_key")
    monkeypatch.setenv("CUSTOM_API_KEY", "super_secret_custom_key")
    monkeypatch.setenv("NORMAL_VAR", "visible_var")

    # 命令可使用真实值；只有返回的输出被隐藏。
    output = run_shell(
        'test "$PALBOT_API_KEY" = "super_secret_palbot_key" && '
        'echo KEY:$PALBOT_API_KEY:OPENAI:$OPENAI_API_KEY:'
        'CUSTOM:$CUSTOM_API_KEY:NORMAL:$NORMAL_VAR',
        jobs=shell_jobs,
    )
    assert "exit_code: 0" in output
    assert "super_secret_palbot_key" not in output
    assert "super_secret_openai_key" not in output
    assert "super_secret_custom_key" not in output
    assert "[已隐藏:PALBOT_API_KEY]" in output
    assert "[已隐藏:OPENAI_API_KEY]" in output
    assert "[已隐藏:CUSTOM_API_KEY]" in output
    assert "NORMAL:visible_var" in output


def test_shell_redacts_dotenv_values_in_stdout_and_stderr(tmp_path, monkeypatch, shell_jobs):
    set_workspace(tmp_path)
    monkeypatch.setattr("palbot.tooling.tools._PERMISSION_MODE", "turbo")
    monkeypatch.setenv("PALBOT_DEMO", "outer-secret-123")
    monkeypatch.setenv("PALBOT_TINY", "1")
    monkeypatch.setenv("PALBOT_EMPTY", "")
    metadata = {
        "PALBOT_DEMO": "file-secret-456",
        "PALBOT_TINY": "1",
        "PALBOT_EMPTY": "",
    }
    output = run_shell(
        "printf '%s\\n' \"$PALBOT_DEMO\"; "
        "printf '%s\\n' file-secret-456 >&2; printf 'count=1\\n'",
        dotenv_data=metadata,
        jobs=shell_jobs,
    )
    assert "outer-secret-123" not in output
    assert "file-secret-456" not in output
    assert output.count("[已隐藏:PALBOT_DEMO]") == 2
    assert "count=[已隐藏:PALBOT_TINY]" in output
    assert "PALBOT_EMPTY" not in output


def test_shell_redacts_overlapping_values_longest_first(tmp_path, monkeypatch, shell_jobs):
    set_workspace(tmp_path)
    monkeypatch.setattr("palbot.tooling.tools._PERMISSION_MODE", "turbo")
    monkeypatch.setenv("DEMO_SHORT", "prefix-secret")
    monkeypatch.setenv("DEMO_LONG", "prefix-secret-remaining")
    output = run_shell(
        'printf "%s" "$DEMO_LONG"',
        dotenv_data={"DEMO_SHORT": "prefix-secret", "DEMO_LONG": "prefix-secret-remaining"},
        jobs=shell_jobs,
    )
    assert "[已隐藏:DEMO_LONG]" in output
    assert "prefix-secret" not in output
    assert "remaining" not in output


def test_shell_redaction_does_not_change_external_terminal(tmp_path, monkeypatch, shell_jobs):
    set_workspace(tmp_path)
    monkeypatch.setattr("palbot.tooling.tools._PERMISSION_MODE", "turbo")
    monkeypatch.setenv("PALBOT_DEMO", "fake-token-123456")
    output = run_shell(
        'echo "$PALBOT_DEMO"', dotenv_data={"PALBOT_DEMO": "fake-token-123456"}, jobs=shell_jobs,
    )
    direct = subprocess.run(
        ["sh", "-c", 'printf "%s" "$PALBOT_DEMO"'],
        text=True, capture_output=True, check=True,
    ).stdout
    assert "[已隐藏:PALBOT_DEMO]" in output
    assert "fake-token-123456" not in output
    assert direct == "fake-token-123456"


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


def test_turbo_mode_external_file_access(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    set_workspace(ws)
    set_sandbox_terminal(False)
    set_permission_mode("turbo")

    outside_file = tmp_path / "outside.txt"
    try:
        # Turbo 模式下外部写与读畅通无阻
        write_file(str(outside_file), "hello outside world")
        assert read_file(str(outside_file)) == "hello outside world"

        # 但敏感文件（.env）依然硬性拦截（Safety Floor 绝对底线）
        bad_env = tmp_path / ".env"
        with pytest.raises(ToolPermissionError, match="权限拒绝"):
            read_file(str(bad_env))
    finally:
        set_permission_mode("default")


def test_default_mode_external_write_allowed_when_sandbox_off(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    set_workspace(ws)
    set_sandbox_terminal(False)
    set_permission_mode("default")

    outside_file = tmp_path / "outside.txt"

    # 沙箱关闭时，Default 模式不限制工作区，允许正常读写外部普通文件
    write_file(str(outside_file), "freely written outside")
    assert outside_file.read_text() == "freely written outside"


def test_manual_mode_file_write_requires_approval(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    set_workspace(ws)
    set_sandbox_terminal(False)
    set_permission_mode("manual")
    get_approval_memory().clear()

    target_file = ws / "test.txt"

    # 无 handler 时写文件报错需审批
    set_approval_handler(None)
    with pytest.raises(ToolPermissionError, match="需要用户审批"):
        write_file(str(target_file), "test")

    # 接入 handler 拒绝
    set_approval_handler(lambda p: "reject")
    with pytest.raises(ToolPermissionError, match="用户拒绝"):
        write_file(str(target_file), "test")

    # 接入 handler 允许
    set_approval_handler(lambda p: "once")
    write_file(str(target_file), "approved once")
    assert target_file.read_text() == "approved once"

    set_permission_mode("default")
    set_approval_handler(None)
    get_approval_memory().clear()


def test_approval_choices_remember_only_when_session_selected(tmp_path):
    set_workspace(tmp_path)
    set_permission_mode("manual")
    memory = get_approval_memory()
    requests: list[ApprovalRequest] = []

    def remember(request):
        requests.append(request)
        return "session"

    try:
        set_approval_handler(remember)
        check_command_safety("printf first")
        check_command_safety("printf first")
        assert [request.display for request in requests] == ["printf first"]
        assert memory.is_command_allowed("printf first")
        set_approval_handler(lambda request: "once")
        check_command_safety("printf second")
        assert not memory.is_command_allowed("printf second")
        set_approval_handler(lambda request: "reject")
        with pytest.raises(ToolPermissionError, match="用户拒绝"):
            check_command_safety("printf second")
    finally:
        set_approval_handler(None)
        set_permission_mode("default")
        memory.clear()


def test_manual_file_approval_remembers_only_action_and_resolved_path(tmp_path):
    set_workspace(tmp_path)
    set_permission_mode("manual")
    set_sandbox_terminal(False)
    try:
        set_approval_handler(lambda request: "session")
        write_file("note.txt", "old")
        set_approval_handler(lambda request: "reject")
        edit_file(str(tmp_path / "note.txt"), "old", "new")
        with pytest.raises(ToolPermissionError, match="用户拒绝"):
            write_file("other.txt", "unapproved")
        with pytest.raises(ToolPermissionError, match="用户拒绝"):
            read_file("note.txt")
        assert (tmp_path / "note.txt").read_text() == "new"
    finally:
        set_approval_handler(None)
        set_permission_mode("default")
        get_approval_memory().clear()


def test_remembered_file_permission_does_not_override_sandbox(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    set_workspace(workspace)
    set_permission_mode("manual")
    set_sandbox_terminal(True)
    get_approval_memory().allow_path("edit", str(tmp_path.resolve() / "outside.txt"))
    try:
        with pytest.raises(ToolPermissionError, match="沙箱拦截"):
            write_file(str(tmp_path / "outside.txt"), "blocked")
        assert not (tmp_path / "outside.txt").exists()
    finally:
        set_sandbox_terminal(False)
        set_permission_mode("default")
        get_approval_memory().clear()


def test_changing_workspace_does_not_reuse_previous_memory(tmp_path):
    workspace_a = tmp_path / "a"
    workspace_b = tmp_path / "b"
    workspace_a.mkdir()
    workspace_b.mkdir()
    set_workspace(workspace_a)
    get_approval_memory().allow_command("printf first")
    set_workspace(workspace_a)
    assert get_approval_memory().is_command_allowed("printf first")
    set_workspace(workspace_b)
    assert not get_approval_memory().is_command_allowed("printf first")
    set_workspace(workspace_a)
    assert not get_approval_memory().is_command_allowed("printf first")


def test_sandbox_on_strictly_blocks_external_file_access(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    set_workspace(ws)
    set_sandbox_terminal(True)  # 物理沙箱开启
    set_permission_mode("default")

    outside_file = tmp_path / "outside.txt"
    try:
        # 沙箱开启时，物理层绝对禁止访问工作区外
        with pytest.raises(ToolPermissionError, match="沙箱拦截"):
            write_file(str(outside_file), "should fail")
        with pytest.raises(ToolPermissionError, match="沙箱拦截"):
            read_file(str(outside_file))
    finally:
        set_sandbox_terminal(False)


def test_default_mode_external_read_allowed(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    set_workspace(ws)
    set_sandbox_terminal(False)
    set_permission_mode("default")

    # 读取外部非敏感文件自然放行
    outside = tmp_path / "screenshot.png"
    outside.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    result = read_file(str(outside))
    assert isinstance(result, list)
    assert any("screenshot.png" in str(item) for item in result)


def test_user_approves_in_manual_mode_but_sandbox_denies(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    set_workspace(ws)
    set_sandbox_terminal(True)  # 开启物理沙箱（第二层）
    set_permission_mode("manual")  # manual 模式（第一层）

    outside_file = tmp_path / "outside.txt"
    # 用户在第一层（Mode）点了批准
    set_approval_handler(lambda p: "once")

    try:
        # 第一层虽然被用户批准通过，但第二层物理沙箱依然坚决 DENY 拦截！
        with pytest.raises(ToolPermissionError, match="沙箱拦截"):
            write_file(str(outside_file), "content")
    finally:
        set_sandbox_terminal(False)
        set_permission_mode("default")
        set_approval_handler(None)


def test_secretary_task_material_scope_preserves_approval_and_private_boundaries(
    tmp_path, monkeypatch, shell_jobs,
):
    work = tmp_path / "secretary"
    work.mkdir()
    monkeypatch.setattr("palbot.tooling.tools._WORKSPACE", work)
    monkeypatch.setattr("palbot.tooling.tools._SANDBOX_TERMINAL", False)
    monkeypatch.setattr("palbot.tooling.tools._PERMISSION_MODE", "default")
    private = Path.home() / ".palbot"
    history = tmp_path / "private-state" / "custom-history.jsonl"
    history.parent.mkdir()
    history.write_text("独立会话")
    requests = []

    def reject(request):
        requests.append(request)
        return "reject"

    monkeypatch.setattr("palbot.tooling.tools._APPROVAL_HANDLER", reject)
    store = V1TaskStore(tmp_path / "custom.sqlite", private / "tasks")
    try:
        tasks = V1TaskCoordinator(store, protected_paths=(history,))
        task = tasks.delegate_task(
            "整理", "业务文件", "首轮", operation_id="first", workspace=work,
            agents_md="独立保管业务文件", progress_md="首轮尚未开工", task_md="整理业务材料",
        )
        root = Path(task["task_dir"])
        note = root / "notes.txt"

        def invoke(name, **args):
            return run_tool(call(name, **args), jobs=shell_jobs, tasks=tasks, session_path=history)

        assert "首轮" in invoke("read_file", path=str(root / "PROGRESS.md"))
        assert "已写入" in invoke("write_file", path=str(note), content="原材料")
        assert "已修改" in invoke("edit_file", path=str(note), old_text="原", new_text="新")
        assert invoke("run_shell", command=f"cat {shlex.quote(str(note))}") == (
            "exit_code: 0\n新材料"
        )
        assert not requests

        work_other = private / "unregistered"
        (work_other / "draft").mkdir(parents=True)
        tasks.delegate_task("已有项目", "权限保持", "检查", repo_path=str(work_other),
                            operation_id="existing", workspace=work)
        orphan = private / "tasks" / "orphan"
        orphan.mkdir()
        for path in ((work_other / "draft" / "one.txt"), orphan / "one.txt", root / ".zshrc"):
            assert "用户拒绝" in invoke("write_file", path=str(path), content="不应写入")
            assert not path.exists()
        assert len(requests) == 3

        internal = root / ".palbot" / "state.txt"
        worker_history = store.db_path.parent / "workers" / "other.jsonl"
        for path in (internal, worker_history, private / "config.toml", private / "palbot.lock",
                     root / ".env.local", root / "token.pem", root / ".git" / ".env.example"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("受保护")
        symlink = root / "history-alias.txt"
        symlink.symlink_to(history)
        hardlink = root / "history-hardlink.txt"
        os.link(history, hardlink)
        for path in (internal, worker_history, private / "config.toml", private / "palbot.lock",
                     root / ".env.local", root / "token.pem", root / ".git" / ".env.example",
                     history, store.db_path, symlink, hardlink):
            assert "权限拒绝" in invoke("read_file", path=str(path))
            assert "权限拒绝" in invoke("write_file", path=str(path), content="不应写入")
            assert "权限拒绝" in invoke("run_shell", command=f"cat {shlex.quote(str(path))}")
        assert "权限拒绝" in invoke("run_shell", command='cat "$HOME/.palbot/config.toml"')
        assert "权限拒绝" in invoke(
            "run_shell", command=f"cd {shlex.quote(str(root))}; cat .palbot/state.txt",
        )
        assert "权限拒绝" in invoke(
            "run_shell", command=f"echo blocked>{shlex.quote(str(internal))}",
        )
        assert len(requests) == 3 and history.read_text() == "独立会话"

        monkeypatch.setattr("palbot.tooling.tools._PERMISSION_MODE", "manual")
        assert "用户拒绝" in invoke("edit_file", path=str(note), old_text="新", new_text="绕过")
        assert "用户拒绝" in invoke("run_shell", command=f"cat {shlex.quote(str(note))}")
        assert len(requests) == 5

        monkeypatch.setattr("palbot.tooling.tools._PERMISSION_MODE", "default")
        monkeypatch.setattr("palbot.tooling.tools._SANDBOX_TERMINAL", True)
        assert "沙箱拦截" in invoke("read_file", path=str(note))
        assert "沙箱拦截" in invoke("write_file", path=str(note), content="绕过")
        assert "新材料" not in invoke("run_shell", command=f"cat {shlex.quote(str(note))}")
        monkeypatch.setattr("palbot.tooling.tools.is_seatbelt_available", lambda: False)
        assert "Seatbelt 不可用" in invoke("run_shell", command="pwd")
        assert note.read_text() == "新材料"
    finally:
        store.close()


def test_secretary_worker_history_path_grants_only_the_public_read_view(
    tmp_path, monkeypatch, shell_jobs,
):
    history_root = tmp_path / "sessions"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr("palbot.tooling.tools._WORKSPACE", workspace)
    monkeypatch.setattr("palbot.tooling.tools._PERMISSION_MODE", "default")
    monkeypatch.setattr("palbot.tooling.tools._SANDBOX_TERMINAL", False)
    monkeypatch.setattr("palbot.tooling.tools._APPROVAL_HANDLER", lambda _: "reject")
    store = V1TaskStore(tmp_path / "v1.sqlite", tmp_path / "task-files")
    try:
        tasks = V1TaskCoordinator(store, history_root=history_root)
        receipt = tasks.delegate_task("整理", "工作范围", "开工", operation_id="first",
                                      workspace=workspace, repo_path=str(workspace))
        task_id = receipt["task_id"]
        info = tasks.get_task(task_id)
        path = Path(info["history_path"])
        assert path == history_root / f"{receipt['sub_id']}.jsonl"
        assert not info["history_available"] and info["queued_run"]["run_id"] == receipt["run_id"]

        deliveries = []

        def invoke(name, **args):
            return run_tool(
                call(name, **args), jobs=shell_jobs, tasks=tasks,
                deliver_file=lambda file, _: deliveries.append(file),
                dotenv_data={"FIXTURE_API_KEY": "fixture-secret-from-dotenv"},
            )

        assert "尚未创建" in invoke("read_file", path=str(path))
        assert not history_root.exists()
        assert not list(Path(receipt["task_dir"]).iterdir()) and not list(workspace.iterdir())
        history_root.mkdir()
        body = b'{"role":"user","content":"public fixture-secret-from-dotenv"}\n'
        path.write_bytes(body)
        assert tasks.get_task(task_id)["history_available"]
        visible = invoke("read_file", path=str(path))
        assert "输入 public" in visible and "fixture-secret-from-dotenv" not in visible
        assert "[已隐藏:FIXTURE_API_KEY]" in visible

        other = history_root / "unregistered.jsonl"
        other.write_bytes(body)
        old_root = store.db_path.parent / "workers"
        old_root.mkdir()
        old_path = old_root / path.name
        old_path.write_bytes(body)
        alias = workspace / "shortcut.jsonl"
        alias.symlink_to(path)
        for blocked in (other, old_path, alias, history_root):
            assert "权限拒绝" in invoke("read_file", path=str(blocked))
        assert "权限拒绝" in invoke("write_file", path=str(path), content="overwrite")
        assert "权限拒绝" in invoke("edit_file", path=str(path), old_text="public", new_text="")
        assert "权限拒绝" in invoke("run_shell", command=f"cat {shlex.quote(str(path))}")
        assert "权限拒绝" in invoke("run_shell", command=f"rm {shlex.quote(str(path))}")
        assert "权限拒绝" in invoke("send_user_file", path=str(path))
        assert not deliveries and path.read_bytes() == body

        monkeypatch.setattr("palbot.tooling.tools._PERMISSION_MODE", "manual")
        assert "用户拒绝" in invoke("read_file", path=str(path))
        monkeypatch.setattr("palbot.tooling.tools._PERMISSION_MODE", "default")
        monkeypatch.setattr("palbot.tooling.tools._SANDBOX_TERMINAL", True)
        assert "沙箱拦截" in invoke("read_file", path=str(path))
        monkeypatch.setattr("palbot.tooling.tools._SANDBOX_TERMINAL", False)

        path.unlink()
        path.symlink_to(other)
        assert not tasks.get_task(task_id)["history_available"]
        assert "权限拒绝" in invoke("read_file", path=str(path))
        path.unlink()
        os.link(other, path)
        assert not tasks.get_task(task_id)["history_available"]
        assert "不可读取" in invoke("read_file", path=str(path))
        assert other.read_bytes() == body
    finally:
        store.close()

