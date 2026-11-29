"""Telegram 入站媒体按发送顺序进入同一个主会话。"""

import asyncio
import io
import threading
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import av
import httpx
import pytest
from openai.types.responses import ResponseFunctionToolCall
from PIL import Image
from telegram import Update

from palbot.channels import telegram_media
from palbot.channels.telegram import TelegramConfig, TelegramEntrance
from palbot.channels.tui import PalBotApp, UserMessageCard
from palbot.context.session import load_history
from palbot.media import store as media
from palbot.runtime import Runtime
from palbot.tooling import tools
from tests.test_runtime import reply, turn, until
from tests.test_telegram import (
    _FAKE_TOKEN,
    _OWNER,
    FakeApplication,
    attach_fake_bot,
    install_fake_application,
    owner_update,
)


def png(color):
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), color).save(buf, format="PNG")
    return buf.getvalue()


def wav():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as audio:
        audio.setparams((1, 2, 16000, 1600, "NONE", "not compressed"))
        audio.writeframes(b"\x00\x00" * 1600)
    return buf.getvalue()


def opus():
    buf = io.BytesIO()
    with av.open(buf, mode="w", format="ogg") as container:
        stream = container.add_stream("libopus", rate=16000)
        frame = av.AudioFrame(format="s16", layout="mono", samples=1600)
        frame.sample_rate = 16000
        frame.planes[0].update(b"\0" * frame.planes[0].buffer_size)
        for packet in stream.encode(frame) + stream.encode():
            container.mux(packet)
    return buf.getvalue()


def file_data(name, size=None, **fields):
    return {"file_id": name, "file_unique_id": f"unique-{name}", "file_size": size, **fields}


def photo(name, size=None):
    return [
        file_data(f"{name}-small", width=4, height=4),
        file_data(name, size, width=8, height=8),
    ]


def media_update(number=1, *, user_id=_OWNER, chat_id=_OWNER, chat_type="private", **fields):
    return Update.de_json({
        "update_id": number,
        "message": {
            "date": 0, "message_id": number,
            "chat": {"id": chat_id, "type": chat_type},
            "from": {"id": user_id, "is_bot": False, "first_name": "Fixture"},
            **fields,
        },
    }, None)


class Chunks(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks
        self.read = 0
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            self.read += 1
            yield chunk

    async def aclose(self):
        self.closed = True


@pytest.fixture
def downloads(monkeypatch, tmp_path):
    monkeypatch.setattr(media, "DEFAULT_MEDIA_DIR", tmp_path / "media")
    monkeypatch.setattr("palbot.channels.telegram._ALBUM_WINDOW", 0.08)
    real_client = httpx.AsyncClient
    source = SimpleNamespace(
        files={}, fetched=[], directory=tmp_path / "staging",
    )
    source.directory.mkdir()
    from tempfile import TemporaryDirectory

    monkeypatch.setattr(
        telegram_media, "TemporaryDirectory",
        lambda **kwargs: TemporaryDirectory(dir=source.directory, **kwargs),
    )

    def request(request):
        name = request.url.path.rsplit("/", 1)[-1]
        source.fetched.append(name)
        fixture = source.files[name]
        if isinstance(fixture, Exception):
            raise fixture
        if isinstance(fixture, bytes):
            fixture = Chunks([fixture])
        return httpx.Response(200, stream=fixture)

    monkeypatch.setattr(
        telegram_media.httpx, "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(request), **kwargs),
    )
    return source


def setup(bot):
    bot.base_file_url = f"https://example.invalid/file/bot{_FAKE_TOKEN}"
    bot.get_file = AsyncMock(side_effect=lambda file_id: SimpleNamespace(
        file_path=f"{bot.base_file_url}/{file_id}", file_size=None,
    ))


def recording_runtime(tmp_path, transcriber=None, *, tasks):
    seen = []

    def create(**request):
        seen.append(request)
        return turn(reply("收到"))

    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    runtime = Runtime(
        client, "fake", tmp_path / "main.jsonl", [], transcriber=transcriber, agent_inbox=tasks,
    )
    return runtime, seen


def test_album_and_late_member_keep_caption_order_and_refresh(tmp_path, downloads, telegram_tasks):
    downloads.files.update(first=png("red"), second=png("green"), late=png("blue"))
    runtime, seen = recording_runtime(tmp_path, tasks=telegram_tasks)

    async def drive():
        bot, adapter = attach_fake_bot(runtime)
        setup(bot)
        app = PalBotApp(runtime=runtime)
        async with app.run_test() as pilot:
            # 用轮询入口排序同一批更新，接收后逐条持久化，投影时再合并相册。
            bot.get_updates = AsyncMock(return_value=[
                media_update(2, media_group_id="a", photo=photo("second"), caption="第二张"),
                owner_update("单发文字", number=3),
                media_update(1, media_group_id="a", photo=photo("first"), caption="第一张"),
            ])
            await adapter._poll_once(adapter._app)
            assert adapter._inbox.offset(adapter._scope) == 4
            assert not seen
            await until(lambda: bot.texts.count("收到") == 1)
            await adapter.on_message(media_update(5, media_group_id="a", photo=photo("late")), None)
            await until(lambda: bot.texts.count("收到") == 2 and not runtime.busy)
            before = runtime.session_path.read_bytes()
            app.query_one("#prompt-input").value = "/refresh"
            await pilot.press("enter")
            cards = [str(card.render()) for card in app.query(UserMessageCard)]
            assert "第一张" in cards[0] and "第二张" in cards[1] and "单发文字" in cards[2]
            assert runtime.session_path.read_bytes() == before

    try:
        asyncio.run(drive())
    finally:
        runtime.close()
    users = [item for item in load_history(runtime.session_path) if item["role"] == "user"]
    first, second, text, late = users
    assert first["content"][-1]["text"] == "第一张"
    assert second["content"][-1]["text"] == "第二张"
    assert text["content"] == "单发文字"
    wire = seen[0]["input"][-1]["content"]
    assert sum(block["type"] == "input_image" for block in wire) == 2
    assert wire[-1]["text"] == "第一张\n第二张\n单发文字"
    assert runtime.history == load_history(runtime.session_path)
    assert [block["type"] for block in late["content"]] == ["input_image"]
    assert downloads.fetched == ["first", "second", "late"]
    for item, color in zip((first, second, late), ("first", "second", "late"), strict=True):
        block = item["content"][0]
        assert media.MediaStore().read_bytes(block["media_id"]) == downloads.files[color]
        assert Path(block["file_path"]).is_file()
    assert not list(downloads.directory.iterdir())


@pytest.mark.parametrize("kind", ["photo", "image_document", "voice", "audio", "audio_document"])
def test_shared_wire_handles_supported_media(kind, tmp_path, downloads, telegram_tasks):
    fixture = png("red") if kind in ("photo", "image_document") else (
        opus() if kind in ("voice", "audio_document") else wav()
    )
    downloads.files["one"] = fixture
    fake_stt = SimpleNamespace(
        unavailable_reason=lambda: None,
        transcribe=lambda _media_id, path: (
            "离线转写样本" if path.read_bytes() == fixture else "", "",
        ),
    )
    runtime, seen = recording_runtime(tmp_path, fake_stt, tasks=telegram_tasks)
    fields = {
        "photo": {"photo": photo("one")},
        "image_document": {"document": file_data(
            "one", file_name="../../照片.png", mime_type="image/png",
        )},
        "voice": {"voice": file_data("one", duration=1, mime_type="audio/ogg")},
        "audio": {"audio": file_data(
            "one", duration=1, file_name="录音.wav", mime_type="audio/x-wav",
        )},
        "audio_document": {"document": file_data(
            "one", file_name="声音.opus", mime_type="audio/opus",
        )},
    }[kind]

    async def drive():
        bot, adapter = attach_fake_bot(runtime)
        setup(bot)
        runtime.start(adapter.view)
        try:
            await adapter.on_message(media_update(caption="我的说明", **fields), None)
            await until(lambda: bool(seen) and not runtime.busy)
            assert downloads.fetched == ["one"]
            assert len(runtime.snapshot()) == 2 and bot.get_file.await_count == 1
        finally:
            runtime.close()

    asyncio.run(drive())
    user, _answer = load_history(runtime.session_path)
    block, caption = user["content"]
    assert caption == {"type": "input_text", "text": "我的说明"}
    assert media.MediaStore().read_bytes(block["media_id"]) == fixture
    wire = seen[0]["input"][-1]["content"]
    if kind in ("photo", "image_document"):
        assert block["type"] == "input_image"
        assert any(part.get("image_url", "").startswith("data:image/png;") for part in wire)
    else:
        assert block["type"] == "input_audio"
        assert any("离线转写样本" in part.get("text", "") for part in wire)
        assert all(part["type"] != "input_audio" for part in wire)
    assert not list(downloads.directory.iterdir())


@pytest.mark.parametrize("case", ["unauthorized", "large", "overflow", "network", "pdf",
                                "video", "video_document", "disguised", "partial_album"])
def test_media_rejections_leave_no_history_or_assets(
    case, tmp_path, downloads, monkeypatch, caplog, telegram_tasks,
):
    runtime, seen = recording_runtime(tmp_path, tasks=telegram_tasks)
    fixture = png("red")
    stream = Chunks([b"x" * 65536, b"x" * 65536, b"x" * 65536])
    downloads.files.update(first=fixture, second=b"%PDF-data", overflow=stream)
    downloads.files["network"] = httpx.ReadError(_FAKE_TOKEN)
    if case == "overflow":
        monkeypatch.setattr(telegram_media, "MAX_DOWNLOAD_BYTES", 65536)
    fields = {
        "unauthorized": {"user_id": 1, "media_group_id": "a", "photo": photo("first")},
        "large": {"photo": photo("first", 20 * 1024 * 1024 + 1)},
        "overflow": {"photo": photo("overflow")},
        "network": {"photo": photo("network")},
        "pdf": {"document": file_data("second", file_name="doc.pdf", mime_type="application/pdf")},
        "video": {"video": file_data("second", width=10, height=10, duration=1)},
        "video_document": {"document": file_data(
            "second", file_name="video.mp4", mime_type="video/mp4",
        )},
        "disguised": {"document": file_data("second", file_name="fake.png", mime_type="image/png")},
        "partial_album": {"photo": photo("first"), "media_group_id": "a"},
    }[case]

    async def drive():
        bot, adapter = attach_fake_bot(runtime)
        setup(bot)
        runtime.start(adapter.view)
        try:
            await adapter.on_message(media_update(caption="说明不能单独发", **fields), None)
            if case == "partial_album":
                await adapter.on_message(
                    media_update(2, photo=photo("second"), media_group_id="a"), None,
                )
            if case == "unauthorized":
                assert adapter._receiver is None and not bot.sent
            else:
                await until(lambda: bool(bot.sent))
                assert len(bot.sent) == 1 and "说明不能单独发" not in bot.texts[0]
                assert _FAKE_TOKEN not in bot.texts[0]
            if case in ("unauthorized", "large", "pdf", "video", "video_document"):
                bot.get_file.assert_not_awaited()
            assert not seen and not runtime.snapshot()
            with telegram_tasks.store._database() as db:
                states = [row[0] for row in db.execute("SELECT state FROM agent_messages")]
            assert states == ([] if case == "unauthorized" else
                              ["failed"] * (2 if case == "partial_album" else 1))
        finally:
            runtime.close()

    asyncio.run(drive())
    assert not (tmp_path / "media").exists()
    assert not list(downloads.directory.iterdir())
    assert _FAKE_TOKEN not in caplog.text
    if case == "overflow":
        assert stream.read == 2 and stream.closed


@pytest.mark.parametrize("phase", ["album_window", "download"])
def test_cancel_input_clears_album_and_partial_download(phase, tmp_path, downloads, telegram_tasks):
    runtime, seen = recording_runtime(tmp_path, tasks=telegram_tasks)

    async def drive():
        bot, adapter = attach_fake_bot(runtime)
        setup(bot)
        started = asyncio.Event()

        class BlockedDownload(Chunks):
            async def __aiter__(self):
                yield b"x" * 65536
                started.set()
                await asyncio.Future()

        stream = BlockedDownload([])
        downloads.files["first"] = stream
        runtime.start(adapter.view)
        try:
            group = "a" if phase == "album_window" else None
            await adapter.on_message(media_update(photo=photo("first"), media_group_id=group), None)
            task = adapter._receiver
            if phase == "download":
                await asyncio.wait_for(started.wait(), 2)
                assert list(downloads.directory.iterdir())
            await adapter.on_message(owner_update("保留排队的文字", number=2), None)
            assert not seen and not telegram_tasks.pending()
            await adapter.on_message(owner_update("/cancel", number=3), None)
            await asyncio.gather(task, return_exceptions=True)
            assert adapter._receiver is None and task.cancelled()
            assert not adapter._inbox.preparing(adapter._scope)
            await until(lambda: "已取消待接收的附件。" in bot.texts)
            await until(lambda: "收到" in bot.texts)
            [request] = seen
            assert request["input"][-1]["content"].endswith("保留排队的文字")
            assert "input_image" not in str(request["input"])
            if phase == "download":
                assert stream.closed
        finally:
            runtime.close()

    asyncio.run(drive())
    assert not list(downloads.directory.iterdir())


def test_album_and_following_text_keep_order_in_busy_interjection(
    tmp_path, downloads, monkeypatch, telegram_tasks,
):
    downloads.files.update(first=png("red"), second=png("green"))
    release = threading.Event()
    entered = threading.Event()
    requests = []
    monkeypatch.setitem(tools.TOOL_HANDLERS, "read_file", lambda **_: "假工具结果")

    def create(**request):
        requests.append(request)
        if len(requests) == 1:
            entered.set()
            assert release.wait(4)
            return turn(ResponseFunctionToolCall(
                type="function_call", name="read_file", call_id="file",
                arguments='{"path":"sample.txt"}',
            ))
        return turn(reply("已看完"))

    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    runtime = Runtime(client, "fake", tmp_path / "main.jsonl", [], agent_inbox=telegram_tasks)

    async def drive():
        bot, adapter = attach_fake_bot(runtime)
        setup(bot)
        runtime.start(adapter.view)
        try:
            await adapter.on_message(media_update(10, text="开始"), None)
            await until(entered.is_set)
            await adapter.on_message(
                media_update(11, photo=photo("first"), media_group_id="a", caption="第一张"), None,
            )
            await adapter.on_message(media_update(12, text="再看测试"), None)
            assert not telegram_tasks.pending()
            await adapter.on_message(
                media_update(13, photo=photo("second"), media_group_id="a", caption="第二张"), None,
            )
            await until(lambda: len(telegram_tasks.pending()) == 3)
            release.set()
            await until(lambda: len(requests) == 2 and not runtime.busy)
        finally:
            release.set()
            runtime.close()

    asyncio.run(drive())
    user = requests[1]["input"][-1]
    assert user["role"] == "user"
    assert sum(part["type"] == "input_image" for part in user["content"]) == 2
    assert any(part.get("text") == "第一张\n第二张\n再看测试" for part in user["content"])


def test_exit_cancels_download_and_closes_staging(tmp_path, downloads, monkeypatch, telegram_tasks):
    runtime, seen = recording_runtime(tmp_path, tasks=telegram_tasks)
    app = FakeApplication()
    setup(app.bot)
    install_fake_application(monkeypatch, app)
    staged = threading.Event()

    class BlockedDownload(Chunks):
        async def __aiter__(self):
            yield b"x" * 65536
            staged.set()
            await asyncio.Future()

    stream = BlockedDownload([])
    downloads.files["first"] = stream
    adapter = TelegramEntrance(TelegramConfig(_FAKE_TOKEN, _OWNER), runtime, lambda _: None)
    adapter.start()
    try:
        assert app.polled.wait(3)
        assert adapter._loop is not None
        asyncio.run_coroutine_threadsafe(
            adapter.on_message(media_update(photo=photo("first")), None), adapter._loop,
        ).result(3)
        assert staged.wait(3)
        assert list(downloads.directory.iterdir())
    finally:
        adapter.close()
        runtime.close()
    assert adapter._receiver is None and stream.closed
    assert len(adapter._inbox.preparing(adapter._scope)) == 1
    assert not list(downloads.directory.iterdir()) and not seen
