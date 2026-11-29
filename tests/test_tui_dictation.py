import asyncio
import sys
import threading
from concurrent.futures import Future
from types import SimpleNamespace

import pytest
from openai.types.responses import ResponseOutputMessage
from textual import events
from textual.widgets import Button, Input, Label

from palbot.channels.tui import PalBotApp


class FakeTranscriber:
    timeout_s = 2

    def __init__(self, reason=None):
        self.reason = reason
        self.calls = []
        self.result = Future()

    def unavailable_reason(self):
        return self.reason

    def submit_dictation(self, pcm, rate):
        self.calls.append((pcm, rate))
        assert self.result.set_running_or_notify_cancel()
        return self.result


@pytest.fixture
def microphone(monkeypatch):
    opened = []
    closed = threading.Event()
    stream_release = threading.Event()
    stream_release.set()
    close_release = threading.Event()
    close_release.set()

    class Stream:
        def __init__(self, *, samplerate, channels, dtype, callback):
            assert (samplerate, channels, dtype) == (48_000, 1, "int16")
            opened.append(self)
            self.callback = callback

        def start(self):
            assert stream_release.wait(5)
            self.callback(b"\x01\x00" * 960, 960, None, None)

        def close(self, *, ignore_errors):
            assert not ignore_errors
            assert close_release.wait(5)
            closed.set()

    backend = SimpleNamespace(
        query_devices=lambda **_: {"default_samplerate": 48_000},
        RawInputStream=Stream,
        PortAudioError=type("PortAudioError", (Exception,), {}),
    )
    monkeypatch.setitem(sys.modules, "sounddevice", backend)
    return SimpleNamespace(
        opened=opened, closed=closed, start_release=stream_release, close_release=close_release,
        backend=backend,
    )


async def wait_until(pilot, predicate):
    for _ in range(100):
        if predicate():
            return
        await pilot.pause(0.02)
    pytest.fail("听写状态未按预期更新")


def controls(app):
    return (
        app.query_one("#prompt-input", Input),
        app.query_one("#dictation-button", Button),
        app.query_one("#status-bar", Label),
    )


async def start_recording(pilot, inp, button):
    assert await pilot.click(button)
    await wait_until(pilot, lambda: str(button.label) == "停止" and not button.disabled)
    assert inp.disabled


async def stop_recording(pilot, button):
    assert await pilot.click(button)
    await wait_until(pilot, lambda: str(button.label) == "转写中")
    assert button.disabled


def test_dictation_inserts_at_saved_cursor_without_sending(tmp_path, microphone):
    async def run():
        transcriber = FakeTranscriber()
        app = PalBotApp(transcriber=transcriber, session_path=tmp_path / "session.jsonl")
        async with app.run_test() as pilot:
            inp, button, _ = controls(app)
            assert str(button.label) == "录音"
            inp.value = "前后"
            inp.cursor_position = 1
            microphone.start_release.clear()
            try:
                assert await pilot.click(button)
                assert inp.disabled and button.disabled
                await pilot.click(button)
                assert len(microphone.opened) == 1
            finally:
                microphone.start_release.set()
            await wait_until(pilot, lambda: not button.disabled)
            assert str(button.label) == "停止"

            await pilot.press("a", "enter")
            pilot.app.post_message(events.Paste("粘贴"))
            await pilot.pause()
            assert inp.value == "前后"
            await stop_recording(pilot, button)
            await pilot.click(button)
            await pilot.press("b", "enter")
            assert inp.value == "前后" and inp.disabled

            transcriber.result.set_result(("hello 世界", ""))
            await wait_until(pilot, lambda: not inp.disabled)
            await pilot.pause()
            assert inp.value == "前hello 世界后"
            assert inp.cursor_position == len("前hello 世界")
            assert app.focused is inp
            assert microphone.closed.is_set() and len(microphone.opened) == 1
            assert transcriber.calls == [(b"\x01\x00" * 960, 48_000)]
            assert app.runtime.history == [] and app.pending_attachments == []
            assert not app.runtime.session_path.exists()

    asyncio.run(run())


def test_dictation_stops_at_three_minutes(tmp_path, microphone, monkeypatch):
    async def run():
        timers = []
        transcriber = FakeTranscriber()
        app = PalBotApp(transcriber=transcriber, session_path=tmp_path / "session.jsonl")

        def set_timer(seconds, callback):
            timers.append((seconds, callback))
            return SimpleNamespace(stop=lambda: None)

        monkeypatch.setattr(app, "set_timer", set_timer)
        async with app.run_test() as pilot:
            inp, button, _ = controls(app)
            await start_recording(pilot, inp, button)
            [(seconds, stop)] = timers
            assert seconds == 180
            stop()
            await wait_until(pilot, lambda: str(button.label) == "转写中")
            assert microphone.closed.is_set() and len(transcriber.calls) == 1
            transcriber.result.set_result(("到时了", ""))
            await wait_until(pilot, lambda: inp.value == "到时了")
            assert app.runtime.history == []

    asyncio.run(run())


@pytest.mark.parametrize("case", ["cancel_capture", "cancel_stt", "timeout", "failure", "context"])
def test_dictation_restores_draft_and_ignores_stale_results(tmp_path, microphone, case):
    async def run():
        transcriber = FakeTranscriber()
        if case == "timeout":
            transcriber.timeout_s = 0.5
        app = PalBotApp(transcriber=transcriber, session_path=tmp_path / "session.jsonl")
        async with app.run_test() as pilot:
            inp, button, status = controls(app)
            inp.value = "原草稿"
            inp.cursor_position = 1
            await start_recording(pilot, inp, button)
            if case == "cancel_capture":
                await pilot.press("escape")
                assert not transcriber.calls
            else:
                await stop_recording(pilot, button)
                if case == "cancel_stt":
                    await pilot.press("escape")
                elif case == "failure":
                    transcriber.result.set_exception(RuntimeError("STT failed"))
                elif case == "context":
                    app.runtime.session_path = tmp_path / "new.jsonl"
                    inp.value = "新草稿"
                    transcriber.result.set_result(("旧结果", ""))
            await wait_until(pilot, lambda: not inp.disabled)
            if case in {"timeout", "cancel_stt"}:
                transcriber.result.set_result(("迟到的文字", ""))
            await pilot.pause(0.1)
            assert inp.value == ("新草稿" if case == "context" else "原草稿")
            assert app.focused is inp
            if case != "context":
                assert inp.cursor_position == 1
                expected = {
                    "cancel_capture": "取消", "cancel_stt": "取消",
                    "timeout": "超时", "failure": "失败",
                }
                assert expected[case] in str(status.render())
            assert app.runtime.history == [] and not app.runtime.session_path.exists()

    asyncio.run(run())


@pytest.mark.parametrize("reason", ["provider_none", "model_missing"])
def test_dictation_disabled_without_stt(tmp_path, reason):
    async def run():
        app = PalBotApp(
            transcriber=FakeTranscriber(reason), session_path=tmp_path / "session.jsonl",
        )
        async with app.run_test():
            inp, button, _ = controls(app)
            assert button.disabled and not inp.disabled
            expected = "已关闭" if reason == "provider_none" else "未安装"
            assert expected in str(button.tooltip)

    asyncio.run(run())


@pytest.mark.parametrize("failure", ["permission", "device", "portaudio"])
def test_dictation_microphone_failure_only_disables_voice(
    tmp_path, microphone, monkeypatch, failure,
):
    sounddevice = microphone.backend
    def unavailable(**_):
        if failure == "device":
            raise sounddevice.PortAudioError("No default input device")
        raise sounddevice.PortAudioError("Permission denied")

    if failure == "portaudio":
        monkeypatch.setitem(sys.modules, "sounddevice", None)
    elif failure == "device":
        monkeypatch.setattr(sounddevice, "query_devices", unavailable)
    else:
        monkeypatch.setattr(sounddevice, "RawInputStream", unavailable)

    async def run():
        app = PalBotApp(transcriber=FakeTranscriber(), session_path=tmp_path / "session.jsonl")
        async with app.run_test() as pilot:
            inp, button, status = controls(app)
            inp.value = "前后"
            inp.cursor_position = 1
            assert await pilot.click(button)
            expected = {"device": "找不到麦克风", "permission": "麦克风", "portaudio": "PortAudio"}
            await wait_until(pilot, lambda: expected[failure] in str(status.render()))
            await pilot.pause()
            assert button.disabled and expected[failure] in str(button.tooltip)
            assert inp.value == "前后" and inp.cursor_position == 1 and not inp.disabled
            await pilot.press("a")
            assert inp.value == "前a后"

    asyncio.run(run())


def test_dictation_close_timeout_unlocks_prompt(tmp_path, microphone, monkeypatch):
    monkeypatch.setattr("palbot.channels.tui._RECORDING_CLOSE_TIMEOUT", 0.01)

    async def run():
        transcriber = FakeTranscriber()
        app = PalBotApp(transcriber=transcriber, session_path=tmp_path / "session.jsonl")
        async with app.run_test() as pilot:
            inp, button, status = controls(app)
            await start_recording(pilot, inp, button)
            microphone.close_release.clear()
            try:
                assert await pilot.click(button)
                await wait_until(pilot, lambda: not inp.disabled)
                assert button.disabled and "关闭麦克风超时" in str(status.render())
                assert not transcriber.calls and not microphone.closed.is_set()
            finally:
                microphone.close_release.set()
            await wait_until(pilot, microphone.closed.is_set)

    asyncio.run(run())


@pytest.mark.parametrize("during", ["recording", "transcribing"])
def test_dictation_exit_discards_capture_or_result(tmp_path, microphone, during):
    async def run():
        transcriber = FakeTranscriber()
        app = PalBotApp(transcriber=transcriber, session_path=tmp_path / "session.jsonl")
        async with app.run_test() as pilot:
            inp, button, _ = controls(app)
            inp.value = "保留草稿"
            await start_recording(pilot, inp, button)
            if during == "transcribing":
                await stop_recording(pilot, button)
            await pilot.press("ctrl+q")
        if during == "transcribing":
            transcriber.result.set_result(("退出后结果", ""))
        else:
            assert not transcriber.calls
        assert microphone.closed.wait(2)
        assert inp.value == "保留草稿"
        assert app.runtime.history == [] and not app.runtime.session_path.exists()

    asyncio.run(run())


def test_dictation_while_agent_streams(tmp_path, microphone, monkeypatch):
    monkeypatch.setattr("palbot.media.store.DEFAULT_MEDIA_DIR", tmp_path / "media")
    streaming = threading.Event()
    release = threading.Event()
    message = ResponseOutputMessage(
        id="response", type="message", role="assistant", status="completed",
        content=[{"type": "output_text", "text": "回答完成", "annotations": []}],
    )

    def create(**_):
        yield SimpleNamespace(type="response.output_text.delta", delta="回答")
        streaming.set()
        assert release.wait(5)
        yield SimpleNamespace(type="response.output_text.delta", delta="完成")
        yield SimpleNamespace(type="response.output_item.done", item=message)
        yield SimpleNamespace(type="response.completed")

    async def run():
        client = SimpleNamespace(responses=SimpleNamespace(create=create))
        transcriber = FakeTranscriber()
        app = PalBotApp(
            client=client, transcriber=transcriber, session_path=tmp_path / "session.jsonl",
        )
        async with app.run_test() as pilot:
            inp, button, _ = controls(app)
            inp.value = "上一条"
            await pilot.press("enter")
            try:
                await wait_until(pilot, streaming.is_set)
                assert app.is_busy
                await start_recording(pilot, inp, button)
                await stop_recording(pilot, button)
                transcriber.result.set_result(("只进草稿", ""))
                await wait_until(pilot, lambda: inp.value == "只进草稿")
                assert app.is_busy and len(app.runtime.history) == 1
            finally:
                release.set()
            await wait_until(pilot, lambda: not app.is_busy)
            assert inp.value == "只进草稿"
            assert app.runtime.history[-1]["role"] == "assistant"

    asyncio.run(run())
