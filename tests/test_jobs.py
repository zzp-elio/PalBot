"""后台任务的进程生命周期和通知交接。"""

import asyncio
import json
import os
import queue
import re
import stat
import threading
import time
from contextlib import closing
from inspect import Parameter, signature
from types import SimpleNamespace

import pytest
from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage
from textual.widgets import Input

from palbot import runtime as runtime_module
from palbot.channels import cli
from palbot.channels.tui import AssistantMessageCard, PalBotApp, SystemNoticeCard, UserMessageCard
from palbot.config import Config
from palbot.context.session import load_history, read_history_readonly
from palbot.core.agent import agent_loop, run_tool
from palbot.core.turn_control import TurnControl
from palbot.tasks.jobs import ShellJobs, TaskNotification
from palbot.tasks.task_messages import AgentInbox
from palbot.tasks.task_store import V1TaskStore
from palbot.tooling import tools
from palbot.tooling.sandbox import is_seatbelt_available


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "turbo")
    monkeypatch.setattr(tools, "_SANDBOX_TERMINAL", False)
    monkeypatch.setattr(tools, "_APPROVAL_HANDLER", None)
    return tmp_path


def call(name, **args):
    return SimpleNamespace(name=name, arguments=json.dumps(args))


@pytest.mark.parametrize("entry", [tools.run_shell, run_tool, agent_loop])
def test_shell_jobs_are_required(entry):
    jobs = signature(entry).parameters["jobs"]
    assert jobs.kind == Parameter.KEYWORD_ONLY and jobs.default is Parameter.empty


def pid_from_output(output):
    return int(re.search(r"PID=(\d+)", output)[1])


def wait_until(check):
    deadline = time.monotonic() + 5
    while not check():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_auto_background_notifies_once_then_expires(workspace, monkeypatch):
    monkeypatch.setattr(tools, "SHELL_FOREGROUND_SECONDS", 0.03)
    monkeypatch.setenv("DEMO_TOKEN", "fake-test-secret")
    notifications = queue.SimpleQueue()
    with ShellJobs(notifications.put, ttl=0.15) as jobs:
        result = run_tool(call("run_shell", command=(
            "echo PID=$$; echo \"$DEMO_TOKEN\"; "
            "while [ ! -e release ]; do sleep 0.02; done; echo finished; exit 7"
        )), jobs=jobs)
        assert "#1" in result and "完成后会通知" in result and "轮询" in result

        def read():
            return run_tool(call("job_output", job_id="1"), jobs=jobs)

        wait_until(lambda: "[已隐藏:DEMO_TOKEN]" in read())
        pid = pid_from_output(read())
        os.kill(pid, 0)
        assert "运行中" in run_tool(call("job_list"), jobs=jobs)
        [output_file] = (workspace / "home" / ".palbot").glob("shell-*/*.log")
        assert stat.S_IMODE(output_file.stat().st_mode) == 0o600
        assert "fake-test-secret" in output_file.read_text()
        assert "fake-test-secret" not in read()
        (workspace / "release").touch()
        notice = notifications.get(timeout=5)
        assert "#1" in notice.text and "退出码 7" in notice.text and "finished" in notice.text
        assert "fake-test-secret" not in notice.text
        wait_until(lambda: "没有后台" in jobs.list_jobs())
        assert not output_file.exists()
        assert notifications.empty()
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


def test_foreground_and_explicit_background_and_stop(workspace, monkeypatch):
    monkeypatch.setattr(tools, "SHELL_FOREGROUND_SECONDS", 100)
    notifications = queue.SimpleQueue()
    with ShellJobs(notifications.put) as jobs:
        assert tools.run_shell("printf quick", jobs=jobs) == "exit_code: 0\nquick"
        assert "没有后台" in jobs.list_jobs() and notifications.empty()
        result = run_tool(call("run_shell", command=(
            "echo PID=$$; if read line; then echo unexpected; else echo EOF; fi; exec sleep 20"
        ), background=True), jobs=jobs)
        assert "#2" in result and "已转后台" in result
        wait_until(lambda: "EOF" in jobs.output("2"))
        assert "unexpected" not in jobs.output("2")
        pid = pid_from_output(jobs.output("2"))
        assert "已停止" in run_tool(call("job_kill", job_id="2"), jobs=jobs)
        assert "失败（killed" in jobs.list_jobs()
        assert notifications.empty()
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


def test_capacity_rejects_before_launch_and_exit_stops_every_job(workspace):
    with ShellJobs(lambda _: None) as jobs:
        for number in range(1, 33):
            assert f"#{number} " in tools.run_shell(
                "echo PID=$$; exec sleep 30", background=True, jobs=jobs,
            )
        assert "32 个" in tools.run_shell("touch should-not-exist", jobs=jobs)
        assert not (workspace / "should-not-exist").exists()
        assert jobs.list_jobs().count("运行中") == 32
        wait_until(lambda: all("PID=" in jobs.output(str(n)) for n in range(1, 33)))
        pids = [pid_from_output(jobs.output(str(n))) for n in range(1, 33)]
    for pid in pids:
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
    assert not list((workspace / "home" / ".palbot").glob("shell-*"))


@pytest.mark.skipif(not is_seatbelt_available(), reason="需要 macOS Seatbelt")
def test_background_shell_keeps_approval_and_sandbox(workspace, monkeypatch):
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "manual")
    monkeypatch.setattr(tools, "_SANDBOX_TERMINAL", True)
    home = workspace / "home"
    workdir = workspace / "workdir"
    workdir.mkdir()
    monkeypatch.setattr(tools, "_WORKSPACE", workdir)
    approvals = []
    notifications = queue.SimpleQueue()

    def approve(request):
        approvals.append(request)
        return "once"

    monkeypatch.setattr(tools, "_APPROVAL_HANDLER", approve)
    with ShellJobs(notifications.put) as jobs:
        result = tools.run_shell(
            "echo inside > x; cat x; touch ../outside", jobs=jobs, background=True,
            session_path=home / ".palbot" / "main.jsonl",
        )
        assert "已转后台" in result
        notice = notifications.get(timeout=5)
        assert "inside" in notice.text and "Operation not permitted" in notice.text
        assert len(approvals) == 1
        assert not (workspace / "outside").exists()


def test_cli_exit_stops_background_process(workspace, monkeypatch):
    ready = threading.Event()
    pids = []
    config = Config("fake-key", "https://example.invalid", "fake-model", workspace,
                    workspace / "session.jsonl", permission_mode="turbo")
    monkeypatch.setattr(runtime_module, "load_environment", dict)
    monkeypatch.setattr(runtime_module, "load_config", lambda: config)
    monkeypatch.setattr(runtime_module, "OpenAI", lambda **_: object())
    monkeypatch.setattr(runtime_module, "setup_logging", lambda *_, **_kw: None)

    def read(q):
        q.put("开始")
        if ready.wait(5):
            q.put("/exit")
        else:
            q.put(None)

    def agent(*_args, jobs, **_kwargs):
        if pids:
            return
        result = tools.run_shell("echo PID=$$; exec sleep 30", background=True, jobs=jobs)
        match = re.search(r"#([a-f0-9]+) 已转后台", result.text)
        assert match and result.outcome == "background", result
        job_id = match.group(1)
        wait_until(lambda: "PID=" in jobs.output(job_id))
        pids.append(pid_from_output(jobs.output(job_id)))
        ready.set()

    monkeypatch.setattr(cli, "input_reader", read)
    monkeypatch.setattr(runtime_module, "agent_loop", agent)
    cli.main()
    assert len(pids) == 1
    with pytest.raises(ProcessLookupError):
        os.kill(pids[0], 0)


def test_long_shell_output_is_delivered_once_and_outlives_job(workspace, monkeypatch, shell_jobs):
    monkeypatch.setenv("PALBOT_SAMPLE", "fake-credential-for-persisted-output")
    dotenv_data = {"PALBOT_SAMPLE": "fake-credential-for-persisted-output"}
    (workspace / ".gitignore").write_text("project-only\n")
    command = (
        "echo HEAD_MARK; echo \"$PALBOT_SAMPLE\"; "
        "awk 'BEGIN { for (i=1; i<=1000; i++) printf \"%04d-abcdefghijklmnopqrstuvwx\\n\", i }'; "
        "echo TAIL_MARK"
    )
    notifications = queue.SimpleQueue()
    paths = []

    def check(result):
        assert "HEAD_MARK" in result and "TAIL_MARK" in result
        assert len(result) <= 10_000
        assert "fake-credential-for-persisted-output" not in result
        relative = re.search(r"`([.]palbot/tool-results/[^\x60]+)`", result)[1]
        file = workspace / relative
        saved = file.read_text()
        assert "fake-credential-for-persisted-output" not in saved
        assert "[已隐藏:PALBOT_SAMPLE]" in saved
        assert f"共 {len(saved)} 字符" in result and len(saved) > 30_000
        assert stat.S_IMODE(file.stat().st_mode) == 0o600
        paths.append(relative)

    with ShellJobs(notifications.put, ttl=0.5) as jobs:
        assert run_tool(call("run_shell", command="printf ok"), jobs=jobs) == "exit_code: 0\nok"
        assert not (workspace / ".palbot").exists()
        check(run_tool(call("run_shell", command=command), jobs=jobs, dotenv_data=dotenv_data))
        started = run_tool(call("run_shell", command=command, background=True),
                           jobs=jobs, dotenv_data=dotenv_data)
        assert "#3" in started
        notice = notifications.get(timeout=5)
        check(run_tool(call("job_output", job_id="#3"), jobs=jobs))
        check(notice.text)
        wait_until(lambda: "没有后台" in jobs.list_jobs())
    assert (workspace / ".gitignore").read_text() == "project-only\n"
    assert (workspace / ".palbot" / ".gitignore").read_text().strip() == "*"
    assert stat.S_IMODE((workspace / ".palbot" / "tool-results").stat().st_mode) == 0o700
    for path in paths:
        page = run_tool(call("read_file", path=path, offset=500, limit=3), jobs=shell_jobs)
        assert re.search(r"049[78]-abcdefghijklmnopqrstuvwx", page)
        assert "offset=503" in page
    assert len(list((workspace / ".palbot" / "tool-results").glob("*.txt"))) == 3


def response(text):
    return ResponseOutputMessage(
        id="reply", type="message", role="assistant", status="completed",
        content=[{"type": "output_text", "text": text, "annotations": []}],
    )


def done(item):
    return SimpleNamespace(type="response.output_item.done", item=item)


def completed():
    return SimpleNamespace(type="response.completed")


async def until(check):
    async with asyncio.timeout(5):
        while not check():
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("tool_batch", [True, False])
def test_tui_displays_notice_while_streaming_and_delivers_at_boundary(workspace, tool_batch):
    entered = threading.Event()
    release = threading.Event()
    calls = []
    shell_call = ResponseFunctionToolCall(
        type="function_call", call_id="cmd", name="run_shell",
        arguments=json.dumps({"command": "printf foreground"}),
    )

    class Client:
        def create(self, **request):
            calls.append(request)
            if len(calls) != 1:
                return iter([done(response("收到通知")), completed()])

            def stream():
                entered.set()
                assert release.wait(5)
                yield done(shell_call if tool_batch else response("本轮结束"))
                yield completed()

            return stream()

    async def drive():
        app = PalBotApp(
            client=SimpleNamespace(responses=Client()), session_path=workspace / "session.jsonl",
        )
        async with app.run_test() as pilot:
            try:
                app.query_one("#prompt-input", Input).value = "开始"
                await pilot.press("enter")
                await until(entered.is_set)
                app.runtime.post_notification(TaskNotification("任务 #9 完成（退出码 0）\nmarker"))
                await until(lambda: any("#9" in str(card.render()) for card in app.query(
                    SystemNoticeCard
                )))
                assert app.is_busy and len(calls) == 1
                assert "marker" not in str(app.runtime.history)
                app.query_one("#prompt-input", Input).value = "真正的用户插话"
                await pilot.press("enter")
                release.set()
                await until(lambda: len(calls) == 2 and not app.is_busy)
                wire = calls[1]["input"]
                notices = [
                    item for item in wire
                    if str(item.get("content")).startswith("<task-notification>")
                ]
                assert len(notices) == 1 and "marker" in notices[0]["content"]
                assert "input_source" not in notices[0]
                assert "真正的用户插话" not in notices[0]["content"]
                assert wire[-1]["role"] == "user"
                assert wire[-1]["content"].partition("] ")[2] == "真正的用户插话"
                if tool_batch:
                    assert wire[wire.index(notices[0]) - 1]["type"] == "function_call_output"
                assert sum(
                    item.get("input_source") == "task_notification"
                    for item in load_history(app.runtime.session_path)
                ) == 1
            finally:
                release.set()

    asyncio.run(drive())


def test_tui_real_idle_completion_and_wake_limit(workspace):
    calls = []
    path = workspace / "session.jsonl"

    class Client:
        def create(self, **request):
            calls.append(request)
            return iter([done(response("收到")), completed()])

    async def drive(runtime, inbox):
        app = PalBotApp(runtime=runtime)

        def background(number):
            assert tools.run_shell(
                f"echo fixture-completed-{number}", background=True, jobs=runtime.jobs,
            ).outcome == "background"

        def displayed(number):
            marker = f"fixture-completed-{number}"
            return any(marker in str(card.render()) for card in app.query(UserMessageCard))

        def durable_notices():
            return [item for item in read_history_readonly(path).items
                    if item.get("input_source") == "task_notification"]

        def done_turn(number):
            return not app.is_busy and len(app.query(AssistantMessageCard)) == number

        async with app.run_test() as pilot:
            for n in range(1, 6):
                background(n)
                await until(
                    lambda n=n: done_turn(n) and displayed(n) and len(durable_notices()) == n,
                )
            background(6)
            await until(lambda: bool(inbox.pending()))
            [waiting] = inbox.pending()
            assert waiting.kind == "job_result" and "fixture-completed-6" in waiting.content["text"]
            assert len(calls) == 5 and len(durable_notices()) == 5 and not displayed(6)
            app.query_one("#prompt-input", Input).value = "继续"
            await pilot.press("enter")
            await until(lambda: done_turn(6) and displayed(6) and len(durable_notices()) == 6)
            assert "fixture-completed-6" in str(calls[-1]["input"])
            background(7)
            await until(lambda: done_turn(7) and displayed(7) and len(durable_notices()) == 7)
            assert not inbox.pending()

    with closing(V1TaskStore(workspace / "tasks.sqlite", workspace / "tasks")) as store:
        inbox = AgentInbox(store)
        client = SimpleNamespace(responses=Client())
        secretary = runtime_module.Runtime(client, "fake", path, [], agent_inbox=inbox)
        with closing(secretary) as runtime:
            asyncio.run(drive(runtime, inbox))


def test_tui_ctrl_c_keeps_background_and_exit_reaps_it(workspace):
    running = threading.Event()

    class Client:
        def create(self, **_request):
            running.set()
            tool = ResponseFunctionToolCall(
                type="function_call", call_id="wait", name="run_shell",
                arguments=json.dumps({"command": "sleep 30"}),
            )
            return iter([done(tool), completed()])

    async def drive():
        app = PalBotApp(
            client=SimpleNamespace(responses=Client()), session_path=workspace / "session.jsonl",
        )
        async with app.run_test() as pilot:
            tools.run_shell("echo PID=$$; exec sleep 30", background=True, jobs=app.runtime.jobs)
            await until(lambda: "PID=" in app.runtime.jobs.output("1"))
            pid = pid_from_output(app.runtime.jobs.output("1"))
            app.query_one("#prompt-input", Input).value = "开始"
            await pilot.press("enter")
            await until(running.is_set)
            await pilot.press("ctrl+c")
            await until(lambda: not app.is_busy)
            os.kill(pid, 0)
            await pilot.press("ctrl+c")
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)

    asyncio.run(drive())


def test_user_can_chat_after_model_auto_backgrounds_a_command(workspace, monkeypatch):
    monkeypatch.setattr(tools, "SHELL_FOREGROUND_SECONDS", 0.02)
    calls = []
    shell = ResponseFunctionToolCall(
        type="function_call", call_id="auto-background", name="run_shell",
        arguments=json.dumps({"command": "echo PID=$$; exec sleep 30"}),
    )

    class Client:
        def create(self, **request):
            calls.append(request)
            item = shell if len(calls) == 1 else response("已回复")
            return iter([done(item), completed()])

    async def drive():
        app = PalBotApp(
            client=SimpleNamespace(responses=Client()), session_path=workspace / "session.jsonl",
        )
        async with app.run_test() as pilot:
            inp = app.query_one("#prompt-input", Input)
            inp.value = "运行命令"
            await pilot.press("enter")
            await until(lambda: len(calls) == 2 and not app.is_busy)
            assert "已转后台" in str(calls[1]["input"])
            await until(lambda: "PID=" in app.runtime.jobs.output("#1"))
            pid = pid_from_output(app.runtime.jobs.output("#1"))
            inp.value = "另外，跟我打个招呼"
            await pilot.press("enter")
            await until(lambda: len(calls) == 3 and not app.is_busy)
            assert app.runtime.history[-1]["content"][0]["text"] == "已回复"
            os.kill(pid, 0)
            assert all(
                request["instructions"] == calls[0]["instructions"]
                and request["tools"] == calls[0]["tools"] for request in calls
            )
            tool = next(tool for tool in calls[0]["tools"] if tool["name"] == "run_shell")
            assert "你判断" in tool["description"] and "用户明确要求" not in tool["description"]
            assert {"job_list", "job_output", "job_kill"} <= {
                tool["name"] for tool in calls[0]["tools"]
            }
            assert "已停止" in run_tool(call("job_kill", job_id="#1"), jobs=app.runtime.jobs)

    asyncio.run(drive())


def test_force_quit_cleans_jobs_before_os_exit(workspace, monkeypatch):
    forced = threading.Event()
    running_at_exit = []
    pid = 0

    def exit_process(_code):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            running_at_exit.append(False)
        else:
            running_at_exit.append(True)
        forced.set()

    monkeypatch.setattr("palbot.channels.tui.os._exit", exit_process)

    async def drive():
        nonlocal pid
        app = PalBotApp(session_path=workspace / "session.jsonl")
        async with app.run_test():
            tools.run_shell("echo PID=$$; exec sleep 30", background=True, jobs=app.runtime.jobs)
            await until(lambda: "PID=" in app.runtime.jobs.output("#1"))
            pid = pid_from_output(app.runtime.jobs.output("#1"))
            app.runtime._control = TurnControl()
            app._force_quit()
            await until(forced.is_set)

    asyncio.run(drive())
    assert running_at_exit == [False]
