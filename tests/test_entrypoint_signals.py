"""用独立进程验证 Telegram 入口的停止信号和渠道退出。"""

import select
import signal
import subprocess
import sys
import threading
from contextlib import closing, contextmanager
from os import read, write
from pathlib import Path
from types import SimpleNamespace

import pytest
from telegram.error import BadRequest, InvalidToken, NetworkError

from palbot import __main__, runtime
from palbot.channels import telegram as telegram_module
from palbot.tasks.task_messages import AgentInbox
from palbot.tasks.task_store import V1TaskStore


def _fake_entrypoint(patch, record, *, busy=False, real_channel=False):
    def stop():
        record("runtime.stop")
        if busy:
            record("turn.cancel")

    fake_runtime = SimpleNamespace(
        skill_warnings=[],
        agent_inbox=None,
        v1_tasks=None,
        register_view=lambda *_: None,
        start=lambda _view: record("runtime.start"),
        stop=stop,
    )
    fake_telegram = SimpleNamespace(view=object(), start=lambda **_: record("telegram.start"))
    open_real_channel = telegram_module.open_telegram

    @contextmanager
    def open_runtime(ui):
        assert ui == "telegram"
        with runtime.instance_lock():
            record("runtime.open")
            try:
                yield fake_runtime
            finally:
                record("runtime.close")

    @contextmanager
    def open_telegram(current_runtime):
        assert current_runtime is fake_runtime
        record("telegram.open")
        try:
            if real_channel:
                root = Path.home() / ".palbot"
                with closing(V1TaskStore(root / "tasks.sqlite", root / "tasks")) as store:
                    current_runtime.agent_inbox = AgentInbox(store)
                    with open_real_channel(current_runtime) as channel:
                        yield channel
            else:
                yield fake_telegram, None
        finally:
            record("telegram.close")

    patch.setattr(runtime, "open_runtime", open_runtime)
    patch.setattr(telegram_module, "open_telegram", open_telegram)


def _run_fake_child():
    def record(event):
        print(event, flush=True)

    with pytest.MonkeyPatch.context() as patch:
        _fake_entrypoint(patch, record, busy=sys.argv[1] == "busy")
        def wait_for_stop(fd, size):
            record("waiting")
            return read(fd, size)

        patch.setattr(__main__, "read", wait_for_stop)
        patch.setattr(sys, "argv", ["palbot", "--telegram"])
        __main__.main()
        record("entrypoint.returned")


_RUN_CHILD = "from tests.test_entrypoint_signals import _run_fake_child; _run_fake_child()"
_TAKE_LOCK = (
    "from palbot.runtime import instance_lock\n"
    "with instance_lock():\n"
    "    print('lock acquired')\n"
)


def _run_channel_child():
    mode = sys.argv[1]
    token = "99999:synthetic-headless-test-token"
    waiting = threading.Event()
    attempts = 0

    async def poll(channel):
        nonlocal attempts
        attempts += 1
        if mode == "startup":
            raise InvalidToken(token)
        assert waiting.wait(3)
        if mode == "running":
            raise BadRequest(token)
        if mode == "retry":
            if attempts == 1:
                raise NetworkError(token)
            print("network.recovered", flush=True)
            await channel._shutdown.wait()

    def wait_for_stop(fd, size):
        waiting.set()
        return read(fd, size)

    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("TELEGRAM_BOT_TOKEN", token)
        patch.setenv("OWNER_ID", "12345")
        patch.setattr(telegram_module.TelegramEntrance, "_poll", poll)
        _fake_entrypoint(patch, lambda event: print(event, flush=True), real_channel=True)
        patch.setattr(__main__, "read", wait_for_stop)
        __main__._run_telegram()


_RUN_CHANNEL = "from tests.test_entrypoint_signals import _run_channel_child; _run_channel_child()"


@pytest.mark.parametrize("mode", ["startup", "running", "returned"])
def test_channel_exit_wakes_headless_and_releases_lock(mode):
    child = subprocess.run(
        [sys.executable, "-u", "-c", _RUN_CHANNEL, mode],
        capture_output=True, text=True, timeout=8, check=False,
    )
    assert child.returncode == 1, (child.stdout, child.stderr)
    assert child.stdout.splitlines()[-3:] == ["runtime.stop", "telegram.close", "runtime.close"]
    diagnostic = "服务意外结束" if mode == "returned" else "服务异常退出"
    assert diagnostic in child.stdout
    assert "synthetic-headless-test-token" not in child.stdout + child.stderr
    acquired = subprocess.run(
        [sys.executable, "-c", _TAKE_LOCK],
        capture_output=True, text=True, timeout=5, check=True,
    )
    assert acquired.stdout.strip() == "lock acquired"


def test_recoverable_network_failure_keeps_headless_running():
    with subprocess.Popen(
        [sys.executable, "-u", "-c", _RUN_CHANNEL, "retry"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
    ) as child:
        try:
            assert child.stdout is not None
            for expected in (
                b"runtime.open", b"telegram.open", b"runtime.start",
                "PalBot Telegram 启动中。按 Ctrl+C 退出。".encode(),
                "Telegram 连接失败，将重试（网络连接失败）。".encode(), b"network.recovered",
            ):
                assert select.select([child.stdout], [], [], 6)[0], expected
                assert child.stdout.readline().strip() == expected
            child.send_signal(signal.SIGTERM)
            stdout, stderr = child.communicate(timeout=5)
            assert child.returncode == 0, stderr
            assert stdout.splitlines() == [b"runtime.stop", b"telegram.close", b"runtime.close"]
            assert b"synthetic-headless-test-token" not in stderr
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)


@pytest.mark.parametrize(("mode", "signum"), [
    ("idle", signal.SIGTERM), ("busy", signal.SIGTERM), ("idle", signal.SIGINT),
])
def test_signal_stops_fake_child_and_releases_instance_lock(mode, signum):
    with subprocess.Popen(
        [sys.executable, "-u", "-c", _RUN_CHILD, mode],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
    ) as child:
        try:
            assert child.stdout is not None
            for expected in (
                b"runtime.open", b"telegram.open", b"runtime.start",
                "PalBot Telegram 启动中。按 Ctrl+C 退出。".encode(), b"telegram.start", b"waiting",
            ):
                assert select.select([child.stdout], [], [], 5)[0], expected
                assert child.stdout.readline().strip() == expected

            contender = subprocess.run(
                [sys.executable, "-c", _TAKE_LOCK],
                capture_output=True, text=True, timeout=5, check=False,
            )
            assert contender.returncode != 0 and "PalBot 已在运行" in contender.stderr

            child.send_signal(signum)
            stdout, stderr = child.communicate(timeout=5)
            expected = [b"runtime.stop"]
            if mode == "busy":
                expected.append(b"turn.cancel")
            expected.extend([b"telegram.close", b"runtime.close", b"entrypoint.returned"])
            assert child.returncode == 0 and not stderr, stderr
            assert stdout.splitlines() == expected
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)

    acquired = subprocess.run(
        [sys.executable, "-c", _TAKE_LOCK],
        capture_output=True, text=True, timeout=5, check=True,
    )
    assert acquired.stdout.strip() == "lock acquired"


@pytest.mark.parametrize(("phase", "expected"), [
    ("runtime.open", ["runtime.open", "runtime.stop", "runtime.close"]),
    ("telegram.open", ["runtime.open", "telegram.open", "runtime.stop",
                       "telegram.close", "runtime.close"]),
    ("runtime.start", ["runtime.open", "telegram.open", "runtime.start",
                       "runtime.stop", "telegram.close", "runtime.close"]),
    ("telegram.start", ["runtime.open", "telegram.open", "runtime.start", "telegram.start",
                        "runtime.stop", "telegram.close", "runtime.close"]),
])
def test_stop_during_startup_is_kept_and_handlers_are_restored(monkeypatch, phase, expected):
    events = []
    signals = (signal.SIGTERM, signal.SIGINT)
    previous = [signal.getsignal(signum) for signum in signals]

    def request_stop():
        for signum in signals:
            handler = signal.getsignal(signum)
            assert callable(handler)
            handler(signum, None)

    def record(event):
        events.append(event)
        if event in (phase, "telegram.close", "runtime.close"):
            request_stop()

    _fake_entrypoint(monkeypatch, record)

    # 一次停止只写一个唤醒字节。清理阶段重复发信号也不会打断收尾。
    writes = []
    def record_write(fd, data):
        writes.append(data)
        return write(fd, data)

    monkeypatch.setattr(__main__, "write", record_write)
    __main__._run_telegram()

    assert events == expected
    assert len(writes) == 1
    assert [signal.getsignal(signum) for signum in signals] == previous


def test_startup_error_propagates_and_restores_signal_handlers(monkeypatch):
    events = []
    signals = (signal.SIGTERM, signal.SIGINT)
    previous = [signal.getsignal(signum) for signum in signals]

    def record(event):
        events.append(event)
        if event == "telegram.start":
            raise RuntimeError("fake start error")

    _fake_entrypoint(monkeypatch, record)

    with pytest.raises(RuntimeError, match="fake start error"):
        __main__._run_telegram()

    assert events[-3:] == ["runtime.stop", "telegram.close", "runtime.close"]
    assert [signal.getsignal(signum) for signum in signals] == previous


@pytest.mark.parametrize(("args", "tty", "expected"), [
    (["--cli"], True, "cli"), ([], False, "cli"), ([], True, "tui"),
])
def test_other_modes_preserve_dispatch_and_signal_handlers(monkeypatch, args, tty, expected):
    from palbot.channels import cli, tui

    modes = []
    monkeypatch.setattr(cli, "main", lambda: modes.append("cli"))
    monkeypatch.setattr(tui, "main", lambda: modes.append("tui"))
    monkeypatch.setattr(sys, "argv", ["palbot", *args])
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: tty))

    def unexpected_registration(*_args):
        pytest.fail("非 Telegram 入口不应登记停止信号")

    monkeypatch.setattr(signal, "signal", unexpected_registration)
    __main__.main()
    assert modes == [expected]
