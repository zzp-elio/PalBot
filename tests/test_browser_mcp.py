"""浏览器接线的离线合同。真实浏览器另做隔离验收。"""

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp import types

from palbot.config import BrowserConfig
from palbot.core.turn_control import TurnControl, TurnInterrupted
from palbot.logs import ToolResult
from palbot.media.store import MediaStore
from palbot.tooling import browser_mcp, tools
from palbot.tooling.browser_mcp import BrowserSession, BrowserSettings, BrowserTargetChanged
from palbot.tooling.tool_context import ToolContext, WorkerToolHooks


def sdk_text(text, *, error=False):
    return types.CallToolResult(
        is_error=error, content=[types.TextContent(type="text", text=text)],
    )


def tabs(*urls, current=0):
    rows = (
        f"- {i}:{' (current)' if i == current else ''} [Tab {i}]({url})"
        for i, url in enumerate(urls)
    )
    return sdk_text("### Result\n" + "\n".join(rows))


def session(tmp_path):
    install = browser_mcp.BrowserInstallation(tmp_path, "node", [])
    return BrowserSession(BrowserSettings(install, BrowserConfig("Default")), "Fixture")


class FakeSDK:
    def __init__(self, *results):
        self.results = iter(results)
        self.calls = []

    async def call_tool(self, name, args):
        self.calls.append((name, args))
        return next(self.results)


def test_browser_preflight_refuses_new_popup_without_dispatch(tmp_path):
    browser = session(tmp_path)
    normal = tabs("https://example.test/one")
    popup = tabs("https://example.test/one", "https://example.test/new")
    sdk = FakeSDK(normal, sdk_text("### Snapshot\nbutton"), normal, popup)

    async def exercise():
        await browser._execute(sdk, "browser_snapshot", {})
        with pytest.raises(BrowserTargetChanged):
            await browser._execute(sdk, "browser_click", {"target": "e1"})

    asyncio.run(exercise())
    assert [name for name, _ in sdk.calls] == [
        "browser_tabs", "browser_snapshot", "browser_tabs", "browser_tabs",
    ]


def test_browser_popup_detected_after_real_action_receipt(tmp_path):
    browser = session(tmp_path)
    sdk = FakeSDK(
        tabs("https://example.test/one"), sdk_text("clicked"),
        tabs("https://example.test/one", "https://example.test/new"),
    )
    with pytest.raises(BrowserTargetChanged):
        asyncio.run(browser._execute(sdk, "browser_click", {"target": "e1"}))
    assert browser._sent


def test_browser_requires_approval_in_turbo_and_none_for_default_observation(
    tmp_path, monkeypatch,
):
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "turbo")
    seen = []
    approvals = []
    monkeypatch.setattr(
        tools, "_APPROVAL_HANDLER", lambda request: approvals.append(request) or "session",
    )
    browser = SimpleNamespace(
        label="Fixture", target="https://example.test", settings=SimpleNamespace(token=None),
        call=lambda name, *_args, **_kw: seen.append(name) or ToolResult("ok"),
    )
    call = tools.execute_browser_tool
    call(browser, "browser_snapshot", {}, "1", TurnControl())
    for count in (2, 3):
        call(browser, "browser_press_key", {"key": "Enter"}, str(count), TurnControl())
    assert seen == ["browser_snapshot", "browser_press_key", "browser_press_key"]
    assert len(approvals) == 2
    assert all(request.tool == "browser_action" for request in approvals)


def test_worker_browser_input_without_authorizer_is_denied(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_APPROVAL_HANDLER", lambda _request: pytest.fail("秘书审批被挪用"))
    worker = ToolContext("task", "agent", "run", tmp_path, permission_mode="turbo")
    with pytest.raises(tools.ToolPermissionError, match="无可用审批入口"):
        tools.execute_browser_tool(
            session(tmp_path), "browser_click", {"target": "e1"}, "1", TurnControl(), worker=worker,
        )


def test_subagent_cannot_use_browser_hook(tmp_path):
    worker = ToolContext("task", "agent", "run", tmp_path, role="subagent")
    hooks = WorkerToolHooks(browser_rpc=lambda *_: pytest.fail("子助手进入浏览器 RPC"))
    with pytest.raises(tools.ToolPermissionError):
        tools.execute_worker_tool(
            "browser_snapshot", {}, worker=worker, call_id="1", hooks=hooks,
            jobs=None, control=None, session_path=None, sandbox_read_paths=(),
        )


@pytest.mark.parametrize("tool,args", [
    ("browser_evaluate", {"function": "() => 1"}),
    ("browser_snapshot", {"filename": "outside.txt"}),
    ("browser_tabs", {"action": "new", "isolatedContext": "unexpected"}),
    ("browser_navigate", {"url": "file:///etc/hosts"}),
    ("browser_navigate", {"url": "https://user:password@example.test"}),
])
def test_browser_denies_unapproved_capabilities(tool, args):
    with pytest.raises(browser_mcp.BrowserUnavailable):
        browser_mcp.validate_browser_arguments(tool, args)


def test_unknown_action_closes_transport_and_requires_fresh_attachment(tmp_path, monkeypatch):
    browser = session(tmp_path)
    browser._observed = True

    async def disconnect(*_):
        browser._sent = True
        raise EOFError

    monkeypatch.setattr(browser, "_exchange", disconnect)
    closed = []
    real_close = browser.close

    def close(*, abort=False):
        closed.append(abort)
        assert browser._runner is not None
        browser._runner.close()
        browser._runner = None

    monkeypatch.setattr(browser, "close", close)
    kwargs = dict(call_id="1", workspace=tmp_path, working_directory=tmp_path,
                  media=MediaStore(tmp_path / "media"), redact=lambda text: text)
    result = browser.call("browser_click", {"target": "e1"}, TurnControl(), **kwargs)
    assert result.error_code == "browser_result_unknown" and result.executed
    blocked = browser.call("browser_navigate", {"url": "https://example.test"}, None, **kwargs)
    assert blocked.error_code == "browser_target_changed" and not blocked.executed
    assert closed == [True]
    real_close()


def test_already_cancelled_does_not_start_mcp(tmp_path):
    browser = session(tmp_path)
    control = TurnControl()
    control.cancel()
    with pytest.raises(TurnInterrupted) as exc:
        browser.call(
            "browser_snapshot", {}, control, call_id="1", workspace=tmp_path,
            working_directory=tmp_path, media=MediaStore(tmp_path), redact=lambda text: text,
        )
    assert not exc.value.started and browser._runner is None


def test_browser_install_rejects_wrong_package(tmp_path):
    (tmp_path / "palbot-install.json").write_text('{"patch": "unapproved-version"}')
    with pytest.raises(browser_mcp.BrowserUnavailable):
        browser_mcp.BrowserInstallation.load(Path(tmp_path))
