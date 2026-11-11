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

from openai.types.responses import ResponseFunctionToolCall
from textual.widgets import Input

from palbot.tools import (
    get_approval_memory,
    get_permission_mode,
    get_workspace,
    is_sandbox_terminal_enabled,
    set_permission_mode,
    set_sandbox_terminal,
    set_workspace,
)
from palbot.tui import ApprovalModal, PalBotApp


def test_approval_modal_actions():
    modal = ApprovalModal("npm install lodash")
    assert modal.command == "npm install lodash"

    # 验证动作回调
    dismiss_result = []
    modal.dismiss = lambda result=None: dismiss_result.append(result)

    modal.action_allow_once()
    assert dismiss_result == ["allow_once"]

    modal.action_remember_session()
    assert dismiss_result == ["allow_once", "remember_session"]

    modal.action_deny()
    assert dismiss_result == ["allow_once", "remember_session", "deny"]


def test_app_request_tool_approval_thread_sync(monkeypatch):
    app = PalBotApp()
    memory = get_approval_memory()
    memory.clear()

    # 模拟 push_screen：用户选择 allow_once
    def mock_push_screen_allow(screen, callback=None):
        if callback:
            callback("allow_once")

    monkeypatch.setattr(app, "push_screen", mock_push_screen_allow)
    monkeypatch.setattr(app, "call_from_thread", lambda fn: fn())

    res = app._request_tool_approval("bash -lc 'sips image.png'")
    assert res is True
    assert not memory.is_remembered("bash -lc 'sips image.png'")

    # 模拟 push_screen：用户选择 remember_session
    def mock_push_screen_remember(screen, callback=None):
        if callback:
            callback("remember_session")

    monkeypatch.setattr(app, "push_screen", mock_push_screen_remember)
    res = app._request_tool_approval("sips -g pixelWidth test.png")
    assert res is True
    # 验证已将 sips * 存入会话白名单
    assert memory.is_remembered("sips -g pixelWidth test.png")

    # 模拟 push_screen：用户选择 deny
    def mock_push_screen_deny(screen, callback=None):
        if callback:
            callback("deny")

    monkeypatch.setattr(app, "push_screen", mock_push_screen_deny)
    res = app._request_tool_approval("npm run build")
    assert res is False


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
            outputs = [item for item in app.history if item.get("type") == "function_call_output"]
            assert outputs == [{
                "type": "function_call_output",
                "call_id": "write-1",
                "output": "用户中断，该工具未执行",
            }]
            assert client.calls == 1

    try:
        asyncio.run(_run())
    finally:
        set_permission_mode(previous_mode)
        set_workspace(previous_workspace)
        set_sandbox_terminal(previous_sandbox)
        get_approval_memory().clear()
