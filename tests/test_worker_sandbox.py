from dataclasses import replace

import pytest

from palbot.core.agent import run_tool
from palbot.tooling import tools
from palbot.tooling.tool_context import worker_environment
from tests.test_worker_tools import call, worker_for


def test_worker_default_turbo_shell_ignores_secretary_sandbox_and_filters_env(
    tmp_path, monkeypatch, shell_jobs,
):
    worker = worker_for(tmp_path)
    monkeypatch.setattr(tools, "_SANDBOX_TERMINAL", True)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "manual")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fixture-token")
    monkeypatch.setenv("PALBOT_API_KEY", "fixture-key")
    monkeypatch.setenv("UNRELATED_VALUE", "fixture-unrelated")
    monkeypatch.setattr(tools, "is_seatbelt_available", lambda: False)
    monkeypatch.setattr(tools, "wrap_seatbelt", lambda *_a, **_kw: pytest.fail("默认不包装 Shell"))

    output = run_tool(
        call("run_shell", command='printf "%s|%s|%s|%s" "$PWD" "$TELEGRAM_BOT_TOKEN" '
             '"$PALBOT_API_KEY" "$UNRELATED_VALUE"'),
        worker=worker, jobs=shell_jobs,
    )
    assert output == f"exit_code: 0\n{worker.task_dir}|||"
    assert worker.permission_mode == "turbo" and worker.sandbox_terminal is False
    assert tools.get_permission_mode() == "manual" and tools.is_sandbox_terminal_enabled()
    env = worker_environment({
        "PATH": "/usr/bin:/bin", "PALBOT_API_KEY": "fixture-key",
        "TELEGRAM_BOT_TOKEN": "fixture-token", "OWNER_ID": "42",
    }, include_model=True)
    assert env == {"PATH": "/usr/bin:/bin", "PALBOT_API_KEY": "fixture-key"}


def test_turbo_keeps_shell_safety_floor_and_explicit_sandbox_choice(
    tmp_path, monkeypatch, shell_jobs,
):
    worker = worker_for(tmp_path)
    denied = run_tool(call("run_shell", command="rm -rf fixture"), worker=worker, jobs=shell_jobs)
    assert "安全底线" in denied
    monkeypatch.setattr(tools, "is_seatbelt_available", lambda: False)
    unavailable = run_tool(call("run_shell", command="printf harmless"), jobs=shell_jobs,
                           worker=replace(worker, sandbox_terminal=True))
    assert "Seatbelt 不可用" in unavailable


def test_worker_job_queries_and_controls_require_task_sub_and_run(tmp_path, shell_jobs):
    worker = worker_for(tmp_path)
    opened = run_tool(
        call("run_shell", command="printf worker-output; sleep 3", background=True),
        worker=worker, jobs=shell_jobs,
    )
    assert "#1" in opened
    retained = shell_jobs._entries["1"]
    assert retained.owner == worker.owner and retained.call_id == "one"
    assert shell_jobs.list_jobs() == "没有后台 Shell 任务"
    for other in (replace(worker, task_id="other"), replace(worker, sub_id="other"),
                  replace(worker, run_id="other")):
        assert "没有后台" in run_tool(call("job_list"), worker=other, jobs=shell_jobs)
        assert "未找到" in run_tool(call("job_output", job_id="1"), worker=other, jobs=shell_jobs)
        assert "未找到" in run_tool(call("job_kill", job_id="1"), worker=other, jobs=shell_jobs)
    assert retained.process.poll() is None
    assert "已停止" in run_tool(call("job_kill", job_id="1"), worker=worker, jobs=shell_jobs)
    assert retained.process.poll() is not None
