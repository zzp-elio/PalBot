"""TUI 交互式审批与斜杠命令单元测试。

验证：
1. ApprovalModal 弹窗结构与按键动作；
2. 跨线程审批桥接器（allow_once, remember_session, deny）；
3. /mode、/turbo、/default、/manual 权限模式动态热切换；
4. /sandbox 终端内核沙箱动态开关控制。
"""

import asyncio
import json
from types import SimpleNamespace

from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage
from textual.widgets import Button, Input, Static

from palbot.channels.tui import ApprovalModal, PalBotApp
from palbot.core.turn_control import TurnControl
from palbot.tooling.security import SessionApprovals
from palbot.tooling.tools import (
    ApprovalRequest,
    get_approval_memory,
    get_permission_mode,
    get_workspace,
    is_sandbox_terminal_enabled,
    set_permission_mode,
    set_sandbox_terminal,
    set_workspace,
)


class _ShellClient:
    def __init__(self, command):
        self.responses = self
        self.calls = 0
        self.call = ResponseFunctionToolCall(
            type="function_call", call_id="shell-1", name="run_shell",
            arguments=json.dumps({"command": command}),
        )
        self.answer = ResponseOutputMessage(
            id="done", type="message", role="assistant", status="completed",
            content=[{"type": "output_text", "text": "完成", "annotations": []}],
        )

    def create(self, **kwargs):
        self.calls += 1
        item = self.call if self.calls == 1 else self.answer
        return iter([
            SimpleNamespace(type="response.output_item.done", item=item),
            SimpleNamespace(type="response.completed"),
        ])


def test_approval_modal_actions():
    request = ApprovalRequest("run_shell", "npm install lodash")
    modal = ApprovalModal(request)
    assert modal.command == "npm install lodash"

    # 验证动作回调
    dismiss_result = []
    modal.dismiss = lambda result=None: dismiss_result.append(result)

    modal.action_allow_once()
    assert dismiss_result == ["once"]

    modal.action_remember_session()
    assert dismiss_result == ["once", "session"]

    modal.action_deny()
    assert dismiss_result == ["once", "session", "reject"]


def test_approval_modal_shows_command_as_literal_text():
    async def _run():
        app = PalBotApp()
        async with app.run_test() as pilot:
            for command in ("echo [red]x", "cat [/tmp/x]", "read_file /tmp/[example]"):
                is_file = command.startswith("read_file ")
                request = ApprovalRequest(
                    "read_file" if is_file else "run_shell",
                    command.removeprefix("read_file ") if is_file else command,
                )
                app.push_screen(ApprovalModal(request))
                await pilot.pause()
                box = app.screen.query_one("#approval-cmd-box", Static)
                assert str(box.render()) == command
                app.pop_screen()
                await pilot.pause()

    asyncio.run(_run())


def test_quoted_dangerous_command_prompts_in_tui_and_can_be_denied(tmp_path):
    previous_mode = get_permission_mode()
    previous_workspace = get_workspace()
    previous_sandbox = is_sandbox_terminal_enabled()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    sample = workspace / "keep.txt"
    sample.write_text("假数据")
    set_workspace(workspace)
    set_permission_mode("default")
    set_sandbox_terminal(False)
    get_approval_memory().clear()
    command = "find . '-delete'"
    call = ResponseFunctionToolCall(
        type="function_call", call_id="shell-1", name="run_shell",
        arguments=json.dumps({"command": command}),
    )
    answer = ResponseOutputMessage(
        id="done", type="message", role="assistant", status="completed",
        content=[{"type": "output_text", "text": "已取消", "annotations": []}],
    )

    class Client:
        def __init__(self):
            self.responses = self
            self.calls = 0

        def create(self, **kwargs):
            self.calls += 1
            item = call if self.calls == 1 else answer
            return iter([
                SimpleNamespace(type="response.output_item.done", item=item),
                SimpleNamespace(type="response.completed"),
            ])

    async def _run():
        client = Client()
        app = PalBotApp(client=client, session_path=tmp_path / "session.jsonl")
        async with app.run_test() as pilot:
            app.query_one("#prompt-input", Input).value = "请整理测试文件"
            await pilot.press("enter")
            for _ in range(200):
                if isinstance(app.screen, ApprovalModal):
                    break
                await asyncio.sleep(0.01)
            assert isinstance(app.screen, ApprovalModal)
            assert str(app.screen.query_one("#approval-cmd-box", Static).render()) == command
            await pilot.press("n")
            for _ in range(200):
                if client.calls == 2 and not app.is_busy:
                    break
                await asyncio.sleep(0.01)
            assert client.calls == 2 and not app.is_busy and sample.exists()
            output = next(
                item["output"] for item in app.runtime.history
                if item.get("type") == "function_call_output"
            )
            assert "用户拒绝" in output

    try:
        asyncio.run(_run())
    finally:
        set_permission_mode(previous_mode)
        set_workspace(previous_workspace)
        set_sandbox_terminal(previous_sandbox)
        get_approval_memory().clear()


def test_tui_remembers_only_exact_command_in_current_session(tmp_path, monkeypatch):
    monkeypatch.setattr("palbot.tooling.tools._WORKSPACE", tmp_path)
    monkeypatch.setattr("palbot.tooling.tools._PERMISSION_MODE", "manual")
    monkeypatch.setattr("palbot.tooling.tools._SANDBOX_TERMINAL", False)
    monkeypatch.setattr("palbot.tooling.tools._APPROVAL_MEMORY", SessionApprovals())

    async def _run():
        payload = "['a=1&b=2']"
        command = f'printf "%s" "{payload}"'
        client = _ShellClient(command)
        app = PalBotApp(client=client, session_path=tmp_path / "session.jsonl")
        async with app.run_test() as pilot:
            async def send():
                app.query_one("#prompt-input", Input).value = "执行测试"
                await pilot.press("enter")

            async def wait_until(condition):
                for _ in range(200):
                    if condition():
                        return
                    await asyncio.sleep(0.01)
                assert condition()

            try:
                await send()
                await wait_until(lambda: isinstance(app.screen, ApprovalModal))
                preview = str(app.screen.query_one("#approval-save-info", Static).render())
                assert "完整命令" in preview and "重启后失效" in preview
                button = app.screen.query_one("#btn-remember", Button)
                assert str(button.label) == "本会话允许 [a]"
                await pilot.press("a")
                await wait_until(lambda: client.calls == 2 and not app.is_busy)

                repeated = _ShellClient(command)
                app.runtime.client = repeated
                await send()
                await wait_until(lambda: repeated.calls == 2 and not app.is_busy)
                assert sum(
                    payload in str(item.get("output", "")) for item in app.runtime.history
                ) == 2

                app.runtime.client = _ShellClient("printf second")
                await send()
                await wait_until(lambda: isinstance(app.screen, ApprovalModal))
                assert app.screen.command == "printf second"
                await pilot.press("n")
                await wait_until(lambda: not app.is_busy)
            finally:
                if app.is_busy:
                    await pilot.press("ctrl+c")
                    await wait_until(lambda: not app.is_busy)

    asyncio.run(_run())


def test_app_request_tool_approval_thread_sync(monkeypatch):
    app = PalBotApp()
    memory = get_approval_memory()
    memory.clear()

    request = ApprovalRequest("run_shell", "npm run build")

    # 模拟 push_screen：用户选择 once
    def mock_push_screen_allow(screen, callback=None):
        if callback:
            callback("once")

    monkeypatch.setattr(app, "push_screen", mock_push_screen_allow)
    monkeypatch.setattr(app, "post_message", lambda msg: msg.callback(*msg.args) or True)
    monkeypatch.setattr(app, "pop_screen", lambda: None)

    res = app._request_tool_approval(request, TurnControl())
    assert res == "once" and not memory.is_command_allowed(request.resource)

    # 界面只返回选择，不自行修改记忆。
    def mock_push_screen_remember(screen, callback=None):
        if callback:
            callback("session")

    monkeypatch.setattr(app, "push_screen", mock_push_screen_remember)
    res = app._request_tool_approval(request, TurnControl())
    assert res == "session" and not memory.is_command_allowed(request.resource)

    # 模拟 push_screen：用户选择 deny
    def mock_push_screen_deny(screen, callback=None):
        if callback:
            callback("reject")

    monkeypatch.setattr(app, "push_screen", mock_push_screen_deny)
    res = app._request_tool_approval(request, TurnControl())
    assert res == "reject"


def test_tui_slash_commands_mode_and_sandbox():
    async def _run():
        app = PalBotApp()
        async with app.run_test() as pilot:
            inp = app.query_one("#prompt-input")

            # 1. 测试 /mode 查看
            inp.value = "/mode"
            await pilot.press("enter")
            await pilot.pause()

            # 2. 测试 /turbo 快捷切换
            inp.value = "/turbo"
            await pilot.press("enter")
            await pilot.pause()
            assert get_permission_mode() == "turbo"

            # 3. 测试 /default 快捷切换
            inp.value = "/default"
            await pilot.press("enter")
            await pilot.pause()
            assert get_permission_mode() == "default"

            # 4. 测试 /manual 快捷切换
            inp.value = "/manual"
            await pilot.press("enter")
            await pilot.pause()
            assert get_permission_mode() == "manual"

            # 5. 测试 /mode 切换指定模式
            inp.value = "/mode turbo"
            await pilot.press("enter")
            await pilot.pause()
            assert get_permission_mode() == "turbo"

            # 6. 测试 /sandbox 开关
            set_sandbox_terminal(False)
            inp.value = "/sandbox on"
            await pilot.press("enter")
            await pilot.pause()
            assert is_sandbox_terminal_enabled() is True

            inp.value = "/sandbox off"
            await pilot.press("enter")
            await pilot.pause()
            assert is_sandbox_terminal_enabled() is False

            # 测试 /sandbox 无参反转切换
            inp.value = "/sandbox"
            await pilot.press("enter")
            await pilot.pause()
            assert is_sandbox_terminal_enabled() is True

    asyncio.run(_run())


def test_ctrl_c_during_approval_closes_dialog_without_running_tool(tmp_path):
    previous_mode = get_permission_mode()
    previous_workspace = get_workspace()
    previous_sandbox = is_sandbox_terminal_enabled()
    set_permission_mode("manual")
    set_sandbox_terminal(False)
    set_workspace(tmp_path)
    get_approval_memory().clear()
    call = ResponseFunctionToolCall(
        type="function_call", call_id="write-1", name="write_file",
        arguments=json.dumps({"path": "never-written.txt", "content": "内容"}),
    )

    class Client:
        responses = None

        def __init__(self):
            self.responses = self
            self.calls = 0

        def create(self, **kwargs):
            self.calls += 1
            return iter([
                SimpleNamespace(type="response.output_item.done", item=call),
                SimpleNamespace(type="response.completed"),
            ])

    async def _run():
        client = Client()
        app = PalBotApp(client=client, session_path=tmp_path / "session.jsonl")
        async with app.run_test() as pilot:
            inp = app.query_one("#prompt-input", Input)
            inp.value = "请写文件"
            await pilot.press("enter")
            for _ in range(200):
                if isinstance(app.screen, ApprovalModal):
                    break
                await asyncio.sleep(0.01)
            assert isinstance(app.screen, ApprovalModal)
            await pilot.press("ctrl+c")
            for _ in range(200):
                if not app.is_busy:
                    break
                await asyncio.sleep(0.01)
            assert not app.is_busy
            assert not isinstance(app.screen, ApprovalModal)
            assert not (tmp_path / "never-written.txt").exists()
            outputs = [
                item for item in app.runtime.history if item.get("type") == "function_call_output"
            ]
            (output,) = outputs
            assert output == {
                "type": "function_call_output",
                "call_id": "write-1",
                "output": "用户中断，该工具未执行",
                "recorded_at": output["recorded_at"],
            }
            assert client.calls == 1

    try:
        asyncio.run(_run())
    finally:
        set_permission_mode(previous_mode)
        set_workspace(previous_workspace)
        set_sandbox_terminal(previous_sandbox)
        get_approval_memory().clear()
