"""真实 Chrome 联机验收。用假模型驱动实际秘书、Worker 和 MCP 进程。"""

from __future__ import annotations

import argparse
import asyncio
import html
import json
import os
import queue
import re
import signal
import subprocess
import sys
import tempfile
import threading
from contextlib import asynccontextmanager, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen
from uuid import uuid4

from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage

EXTENSION_ID = "mmlmfjhmonkocbjadbfplnigmagldckm"


def emit(case: str, **details: object) -> None:
    print(json.dumps({"case": case, **details}, ensure_ascii=False), flush=True)


def response(item):
    yield SimpleNamespace(type="response.output_item.done", item=item, output_index=0)
    yield SimpleNamespace(type="response.completed")


def reply(text: str):
    return response(ResponseOutputMessage(
        id=f"m_{uuid4().hex}", type="message", role="assistant", status="completed",
        content=[{"type": "output_text", "text": text, "annotations": []}],
    ))


def tool(name: str, args: dict):
    return response(ResponseFunctionToolCall(
        id=f"fc_{uuid4().hex}", type="function_call", call_id=uuid4().hex,
        name=name, arguments=json.dumps(args),
    ))


def form_steps(base: str, tag: str) -> list[tuple[str, dict]]:
    steps = [("browser_navigate", {"url": f"{base}/page?id={tag}-a"}),
             ("browser_tabs", {"action": "new", "url": f"{base}/page?id={tag}-b"})]
    for index in range(2):
        steps += [
            ("browser_tabs", {"action": "select", "index": index}),
            ("browser_snapshot", {}),
            ("browser_click", {"target": "@Count"}),
            ("browser_type", {"target": "@Text", "text": tag, "slowly": True}),
            ("browser_press_key", {"key": "Enter"}),
            ("browser_find", {"text": f"Form {tag}"}),
        ]
    return [*steps, ("browser_take_screenshot", {}), ("browser_tabs", {"action": "list"})]


class ScriptedModel:
    """只有工具计划与 SDK 形态响应，模型网络完全不用。"""

    def __init__(self, base: str, tag: str, result: Path):
        self.responses = self
        self.tag = tag
        self.result = result
        self.steps = form_steps(base, tag)
        self.index = 0
        self.refs: dict[str, str] = {}
        self.image = False

    def create(self, **request):
        assert "browser_evaluate" not in {item["name"] for item in request["tools"]}
        outputs = [i["output"] for i in request["input"] if i.get("type") == "function_call_output"]
        if outputs and self.index:
            last = outputs[-1]
            if isinstance(last, list):
                self.image = any(
                    i.get("type") == "input_image"
                    and i.get("image_url", "").startswith("data:image/png;base64,")
                    for i in last
                )
            else:
                assert "### Error" not in last and "权限拒绝" not in last, last[:300]
                assert "已暂停浏览器" not in last, last[:300]
                for label in ("Count", "Text"):
                    match = re.search(rf'"{label}(?: \d+)?" \[ref=((?:f\d+)?e\d+)\]', last)
                    if match:
                        self.refs[label] = match[1]
                if self.steps[self.index - 1][0] == "browser_find":
                    assert f"Form {self.tag}" in last, last[:300]
        if self.index == len(self.steps):
            assert self.image, "Missing image in the actual Responses wire"
            text = outputs[-1]
            assert text.count(self.tag + "-") >= 2
            assert "Unrelated" not in text
            self.result.write_text(json.dumps({"image": self.image, "tabs": 2}))
            return reply(f"browser-ok-{self.tag}")
        name, args = self.steps[self.index]
        self.index += 1
        args = dict(args)
        if str(args.get("target", "")).startswith("@"):
            args["target"] = self.refs[args["target"][1:]]
        return tool(name, args)


class FixtureSite(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        url = urlsplit(self.path)
        name = html.escape(parse_qs(url.query).get("id", ["Unrelated"])[0], quote=True)
        if not re.fullmatch(r"[A-Za-z0-9-]+", name):
            self.send_error(400)
            return
        page = """<!doctype html><meta charset=utf-8><title>NAME</title>
        <h1>NAME</h1><output id=login>AUTH</output><button id=counter>Count 0</button>
        <form id=form><label>Text <input id=field name=text></label></form>
        <output id=submission>Status 0</output>
        <a href="/next?id=NAME-next">Next</a><button id=popup>Popup</button>
        <button id=ask>Dialog</button>
        <button id=slow>Slow action</button>
        <script>
        window.evidence={count:0, trusted:0, submits:0, pressed:0};
        counter.onclick=e=>{evidence.trusted+=Number(e.isTrusted);
          counter.textContent='Count '+(++evidence.count);};
        field.onkeydown=e=>{if(e.key==='Enter') evidence.pressed+=Number(e.isTrusted);};
        form.onsubmit=e=>{e.preventDefault();evidence.submits++;
          submission.textContent='Form '+field.value;};
        popup.onclick=()=>window.open('/next?id=NAME-popup','_blank');
        ask.onclick=()=>{alert('Fixture dialog'); evidence.dialog=true;};
        slow.onclick=()=>location.href='/hold?id=NAME-hold';
        </script>"""
        if url.path == "/hold":
            self.server.hold_started.set()
            self.server.hold_release.wait(timeout=12)
        body = page.replace("NAME", name).replace(
            "AUTH", "Fixture logged in" if "palbot_fixture=yes" in self.headers.get("Cookie", "")
            else "Fixture unauthed",
        )
        if url.path == "/long":
            body += "<ul>" + "".join(
                f"<li>Fixture paragraph {index:04} with independent browser output</li>"
                for index in range(440)
            ) + "</ul>"
        content = body.encode()
        self.send_response(200)
        if url.path == "/login":
            self.send_header("Set-Cookie", "palbot_fixture=yes; Path=/; HttpOnly; SameSite=Strict")
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        try:
            self.wfile.write(content)
        except (BrokenPipeError, ConnectionResetError):
            pass


@asynccontextmanager
async def chrome_lab(chrome: Path, extension: Path, root: Path):
    from playwright.async_api import async_playwright

    profile = root / "profile"
    process = subprocess.Popen([
        str(chrome), f"--user-data-dir={profile}", "--profile-directory=Default",
        "--remote-debugging-port=0", "--no-first-run", "--no-default-browser-check",
        "--no-proxy-server", "--password-store=basic", "--use-mock-keychain",
        f"--disable-extensions-except={extension}", f"--load-extension={extension}", "about:blank",
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        active_port = profile / "DevToolsActivePort"
        for _ in range(140):
            if active_port.is_file():
                break
            await asyncio.sleep(0.1)
        port = int(active_port.read_text().splitlines()[0])
        async with async_playwright() as playwright:
            owner = await playwright.chromium.connect_over_cdp(
                f"http://127.0.0.1:{port}", no_defaults=True,
            )
            context = owner.contexts[0]
            # 旁路观察端保持被动，由 MCP 工具处理弹框。
            context.on("dialog", lambda _dialog: None)
            manage = await context.new_page()
            await manage.goto(f"chrome-extension://{EXTENSION_ID}/manage.html")
            token_line = await manage.locator(".auth-token-code").inner_text()
            token = token_line.partition("=")[2].strip()
            assert token
            try:
                yield process, owner, context, manage, token, profile
            finally:
                if process.poll() is None:
                    await (await owner.new_browser_cdp_session()).send("Browser.close")
    finally:
        if process.poll() is None:
            process.terminate()
        await asyncio.to_thread(process.wait, 12)


def worker_entry(fixtures: Path, fd: str, control: str, run_id: str, nonce: str) -> None:
    from palbot.tasks.worker_main import main

    base = (fixtures / "endpoint").read_text()
    task = json.loads((fixtures / f"{run_id}.plan").read_text())
    main(
        int(fd), int(control), run_id, nonce,
        lambda: ScriptedModel(base, task["tag"], fixtures / f"{task['tag']}.done"),
    )


async def round_trip(settings, root: Path, base: str, current_round: int):
    from palbot.runtime import Runtime, TurnView
    from palbot.tasks.task_messages import AgentInbox
    from palbot.tasks.task_store import V1TaskStore
    from palbot.tooling.tools import set_permission_mode, set_workspace

    session_dir = root / f"round-{current_round}"
    session_dir.mkdir()
    fixtures = session_dir / "plans"
    fixtures.mkdir()
    (fixtures / "endpoint").write_text(base)
    set_workspace(session_dir)
    set_permission_mode("default")
    store = V1TaskStore(session_dir / "tasks.sqlite", session_dir / "tasks")
    tag = f"s{current_round}"
    model = ScriptedModel(base, tag, fixtures / f"{tag}.done")
    runtime = Runtime(
        model, "fixture", session_dir / "secretary.jsonl", [], agent_inbox=AgentInbox(store),
        browser=settings,
    )
    tasks = runtime.connect_workers(
        api_key="fixture", base_url="http://unused.invalid", environment=os.environ,
        entrypoint=(str(Path(__file__).resolve()), "--worker", str(fixtures)),
        history_root=session_dir / "history",
    )
    notifications: queue.Queue = queue.Queue()
    approvals: list[str] = []
    def approve(request, _control):
        approvals.append(request.display.splitlines()[0])
        return "once"
    view = TurnView(reply=notifications.put, notice=notifications.put, approval=approve)
    planned = []
    try:
        for number in range(2):
            worker_tag = f"w{current_round}{number}"
            receipt = tasks.delegate_task(
                worker_tag, "fixture", "Run the synthetic test", agents_md="Fixture",
                progress_md="Fixture", task_md="Fixture", operation_id=worker_tag,
                workspace=session_dir,
            )
            (fixtures / f"{receipt['run_id']}.plan").write_text(json.dumps({"tag": worker_tag}))
            planned.append(worker_tag)
        runtime.start(view)
        runtime.submit("Run browser fixture", view)
        for _ in range(720):
            if all((fixtures / f"{actor}.done").exists() for actor in (tag, *planned)):
                break
            if not notifications.empty():
                message = notifications.get_nowait()
                if "请求异常" in message:
                    raise AssertionError(message)
            await asyncio.sleep(0.1)
        assert all((fixtures / f"{actor}.done").exists() for actor in (tag, *planned)), (
            "浏览器 round 未完整通过", current_round,
            [n for n in (tag, *planned) if (fixtures / f"{n}.done").exists()],
        )
        return [tag, *planned], len(approvals)
    finally:
        await asyncio.to_thread(runtime.close)
        assert runtime.task_handlers_stopped
        store.close()


_FOCUS_OBSERVER = """import AppKit
import Foundation
let app = NSApplication.shared
let ws = NSWorkspace.shared
let previous = ws.frontmostApplication
app.setActivationPolicy(.regular)
let panel = NSWindow(contentRect: NSRect(x: 25, y: 40, width: 270, height: 100),
                     styleMask: [.titled, .closable], backing: .buffered, defer: false)
panel.title = "PalBot Browser Fixture"
var activations: [pid_t] = []
let observer = ws.notificationCenter.addObserver(
    forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main
) { event in
    if let target = event.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication {
        activations.append(target.processIdentifier)
    }
}
DispatchQueue.global().async {
    while let command = readLine() {
        DispatchQueue.main.async {
            if command == "take" {
                panel.makeKeyAndOrderFront(nil)
                app.activate(ignoringOtherApps: true)
                activations.removeAll()
                print("ok")
            } else if command == "events" {
                print(activations.map(String.init).joined(separator: ","))
            } else {
                print(ws.frontmostApplication?.processIdentifier ?? -1)
            }
            fflush(stdout)
        }
    }
    DispatchQueue.main.async {
        previous?.activate()
        exit(0)
    }
}
app.run()
"""


@contextmanager
def focus_probe(root: Path, enabled: bool):
    if not enabled:
        yield None
        return
    source = root / "Focus.swift"
    program = root / "focus-fixture"
    source.write_text(_FOCUS_OBSERVER, encoding="utf-8")
    subprocess.run(["swiftc", "-swift-version", "5", str(source), "-o", str(program)],
                   check=True, capture_output=True)
    process = subprocess.Popen([str(program)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               text=True)
    try:
        def command(text: str) -> str:
            process.stdin.write(text + "\n")
            process.stdin.flush()
            return process.stdout.readline().strip()
        yield process.pid, command
    finally:
        process.stdin.close()
        process.wait(timeout=5)


def owned_nodes(path: Path, label: str | None = None) -> list[int]:
    marker = (str(path) + "/node_modules/@playwright/mcp/cli.js ").encode()
    return [
        int(row.split(None, 1)[0])
        for row in subprocess.check_output(["ps", "ax", "-o", "pid=,command="]).splitlines()
        if marker in row and (label is None or f"--session-name {label} --".encode() in row)
    ]


async def checks(settings, root: Path, base: str, chrome, server) -> None:
    from palbot.core.agent import run_tool
    from palbot.core.turn_control import TurnControl, TurnInterrupted
    from palbot.tooling import tools
    from palbot.tooling.browser_mcp import BrowserSession, BrowserSettings

    process, _, context, _, _, _ = chrome
    tools.set_workspace(root / "round-1")
    tools.set_approval_handler(lambda _: "once")
    audit = BrowserSession(settings, "PalBot Fixture Audit")
    sibling = BrowserSession(settings, "PalBot Fixture Neighbor")
    cancellation = BrowserSession(settings, "PalBot Fixture Cancel")
    manual = BrowserSession(
        BrowserSettings(settings.install, settings.config), "PalBot Fixture Manual",
    )

    async def call(session, name: str, control=None, **arguments):
        item = SimpleNamespace(
            name=name, arguments=json.dumps(arguments), call_id=uuid4().hex,
        )
        return await asyncio.to_thread(run_tool, item, control, jobs=None, browser=session)

    async def allow_connection(title: str) -> None:
        for _ in range(100):
            selected = next(
                (p for p in context.pages if p.url.startswith(f"chrome-extension://{EXTENSION_ID}/connect.html")),
                None,
            )
            if selected is not None:
                break
            await asyncio.sleep(0.1)
        else:
            raise AssertionError("No official extension approval page")
        await selected.get_by_text(title, exact=True).first.click(timeout=7000)
        await selected.get_by_role("button", name="Allow", exact=True).click(timeout=7000)

    try:
        await call(audit, "browser_navigate", url=f"{base}/long?id=LongReceipt")
        result = await call(audit, "browser_snapshot")
        assert len(result) <= 1000 and "offset" in result, result[:240]
        output = root / "round-1" / ".palbot" / "tool-results"
        full = list(output.glob("*"))
        assert any(p.stat().st_size > 10000 for p in full if p.is_file()), full
        await call(sibling, "browser_navigate", url=f"{base}/page?id=Neighbor")
        denied = await call(audit, "browser_tabs", action="select", index=99)
        assert "索引无效" in denied
        assert "Neighbor" not in await call(audit, "browser_tabs", action="list")
        emit("long_result", preview_chars=len(result), retained=True, foreign_index_denied=True)

        target = await context.new_page()
        # 再次发起真实登录，人工用 Chrome 选出要共享的页面。
        await target.goto(f"{base}/login?id=HandedOff", wait_until="domcontentloaded")
        await target.goto(f"{base}/page?id=HandedOff", wait_until="domcontentloaded")
        attaching = asyncio.create_task(call(manual, "browser_snapshot"))
        await allow_connection("HandedOff")
        assert "Fixture logged in" in await attaching
        await target.goto(f"{base}/next?id=ManualResult", wait_until="domcontentloaded")
        paused = await call(manual, "browser_snapshot")
        assert "已暂停浏览器" in paused
        blocked = await call(manual, "browser_press_key", key="Enter")
        assert "已暂停浏览器" in blocked
        resuming = asyncio.create_task(call(manual, "browser_snapshot"))
        await allow_connection("PalBot Fixture Manual")
        assert "ManualResult" in await resuming
        assert await target.locator("#login").inner_text() == "Fixture logged in"
        emit("manual_handoff", authorization=True, stopped_on_target_change=True, resumed=True)

        await target.bring_to_front()
        snapshot = await call(manual, "browser_snapshot")
        dialog_ref = re.search(r'"Dialog" \[ref=(e\d+)\]', snapshot)
        assert dialog_ref
        dialog = await call(manual, "browser_click", target=dialog_ref[1])
        assert "Fixture dialog" in dialog
        await call(manual, "browser_handle_dialog", accept=True)
        assert await target.evaluate("() => evidence.dialog")
        emit("dialog", accepted_through_palbot=True)
        snapshot = await call(manual, "browser_snapshot")
        popup_ref = re.search(r'"Popup" \[ref=(e\d+)\]', snapshot)
        assert popup_ref
        popup_result = await call(manual, "browser_click", target=popup_ref[1])
        popup = next((p for p in context.pages if p.url.endswith("ManualResult-popup")), None)
        assert popup is not None
        assert "已暂停浏览器" in popup_result, popup_result[:240]
        denied = await call(manual, "browser_tabs", action="select", index=1)
        assert "已暂停浏览器" in denied
        assert (await popup.evaluate("() => evidence"))["count"] == 0
        emit("popup", browser_opened=True, palbot_paused=True, popup_untouched=True)

        crash = asyncio.create_task(call(audit, "browser_navigate", url=f"{base}/hold?id=Crash"))
        assert await asyncio.to_thread(server.hold_started.wait, 8)
        pids = owned_nodes(settings.install.path, audit.label)
        assert len(pids) == 1
        os.kill(pids[0], signal.SIGKILL)
        assert "结果未知" in await crash
        assert "Neighbor" in await call(sibling, "browser_snapshot")
        assert process.poll() is None
        server.hold_release.set()
        emit("disconnect", outcome_unknown=True, neighbor_retained=True, chrome_retained=True)

        await call(cancellation, "browser_navigate", url=f"{base}/page?id=Cancel")
        server.hold_started.clear()
        server.hold_release.clear()
        control = TurnControl()
        pending = asyncio.create_task(
            call(cancellation, "browser_navigate", control, url=f"{base}/hold?id=Cancel"),
        )
        assert await asyncio.to_thread(server.hold_started.wait, 8)
        control.cancel()
        try:
            await pending
        except TurnInterrupted as error:
            assert error.started
        else:
            raise AssertionError("In-flight browser cancellation did not interrupt")
        assert not owned_nodes(settings.install.path, cancellation.label)
        emit("cancel", already_dispatched=True, node_reaped=True)
    finally:
        server.hold_release.set()
        for session in (audit, sibling, cancellation, manual):
            await asyncio.to_thread(session.close, abort=True)
        tools.set_approval_handler(None)



async def verify(args, root: Path) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureSite)
    server.hold_started = threading.Event()
    server.hold_release = threading.Event()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with urlopen(f"{base}/page?id=Health", timeout=3) as response:
            assert b"Fixture unauthed" in response.read()
        await verify_chrome(args, root, server, base)
    finally:
        server.hold_release.set()
        server.shutdown()
        server.server_close()


async def verify_chrome(args, root: Path, server, base: str) -> None:
    from palbot.config import BrowserConfig
    from palbot.tooling.browser_mcp import BrowserInstallation, BrowserSettings

    with focus_probe(root, args.verify_focus) as focus:
        async with chrome_lab(args.chrome, args.extension, root) as chrome:
            process, owner, context, manage, token, profile = chrome
            user = await context.new_page()
            await user.goto(f"{base}/login?id=Unrelated", wait_until="domcontentloaded")
            await user.goto(f"{base}/page?id=Unrelated", wait_until="domcontentloaded")
            assert await user.locator("#login").inner_text() == "Fixture logged in"
            await user.bring_to_front()
            settings = BrowserSettings(
                BrowserInstallation.load(args.install_dir),
                BrowserConfig("Default", profile, args.chrome), token,
            )
            for current_round in range(1, 4):
                if focus is not None:
                    pid, command = focus
                    command("take")
                    await asyncio.sleep(0.5)
                    assert command("front") == str(pid)
                actors, approvals = await round_trip(settings, root, base, current_round)
                if focus is not None:
                    assert command("front") == str(pid)
                    assert str(process.pid) not in command("events").split(",")
                for actor in actors:
                    for tab_key in ("a", "b"):
                        suffix = f"id={actor}-{tab_key}"
                        page = next(p for p in context.pages if p.url.endswith(suffix))
                        counts = await page.evaluate("() => evidence")
                        assert counts == {"count": 1, "trusted": 1, "submits": 1, "pressed": 1}
                        assert await page.locator("#login").inner_text() == "Fixture logged in"
                        assert await page.locator("#submission").inner_text() == f"Form {actor}"
                        await page.close()
                active = await manage.evaluate(
                    "async () => (await chrome.tabs.query({active:true})).map(t=>t.title)",
                )
                assert "Unrelated" in active
                assert await user.evaluate("() => evidence.count === 0 && evidence.submits === 0")
                emit("palbot_round", round=current_round, agents=len(actors), tabs=6,
                     approval_count=approvals, user_tab_active=True, images=3,
                     other_app_retains_focus=bool(focus))
            await checks(settings, root, base, chrome, server)
            assert process.poll() is None
            assert not owned_nodes(settings.install.path)
            emit("shutdown", chrome_retained=True, managed_node_count=0)


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "--worker":
        worker_entry(Path(sys.argv[2]), *sys.argv[3:])
        return
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("chrome", "extension", "install-dir"):
        parser.add_argument("--" + option, type=lambda p: Path(p).resolve(), required=True)
    parser.add_argument("--verify-focus", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="pb-e2e-", dir="/tmp") as name:
        root = Path(name).resolve()
        home = root / "home"
        home.mkdir()
        os.environ["HOME"] = str(home)
        os.environ["TMPDIR"] = str(root)
        asyncio.run(verify(args, root))


if __name__ == "__main__":
    main()
