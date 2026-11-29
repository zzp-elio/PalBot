"""假 OpenLux/Telegram，真实 PyAV 解码、30 秒边界和 Opus 编码。"""

import asyncio
import io
import json
import logging
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import av
import httpx
import pytest
from openai import OpenAI
from telegram.error import BadRequest

from palbot.config import load_config
from palbot.core.agent import agent_loop, run_tool
from palbot.core.turn_control import TurnControl
from palbot.media import tts
from palbot.runtime import Runtime, TurnView
from palbot.tooling import tools
from palbot.tooling.tool_context import ToolContext
from tests.test_runtime import reply, turn
from tests.test_telegram import attach_fake_bot
from tests.test_v1_worker import call


def mp3(seconds: int) -> bytes:
    data = io.BytesIO()
    rate = 24_000
    with av.open(data, "w", format="mp3") as container:
        stream = container.add_stream("libmp3lame", rate=rate, layout="mono")
        for offset in range(0, rate * seconds, 960):
            frame = av.AudioFrame(
                format="s16", layout="mono", samples=min(960, seconds * rate - offset),
            )
            frame.sample_rate = rate
            frame.pts = offset
            frame.planes[0].update(bytes(frame.planes[0].buffer_size))
            container.mux(stream.encode(frame))
        container.mux(stream.encode(None))
    return data.getvalue()


@pytest.fixture
def fake_openlux(monkeypatch, tmp_path):
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path.resolve())
    credential = uuid4().hex
    monkeypatch.setenv("PALBOT_API_KEY", credential)
    monkeypatch.setenv("PALBOT_BASE_URL", "https://api.openlux.ai/v1")
    monkeypatch.setenv("PALBOT_MODEL", "fake")
    calls = []
    body = SimpleNamespace(data=mp3(1), fail=False)

    def request(req):
        assert req.method == "POST" and str(req.url) == "https://api.openlux.ai/v1/audio/speech"
        assert req.headers["Authorization"] == f"Bearer {credential}"
        calls.append(json.loads(req.read()))
        if body.fail:
            return httpx.Response(400, json={"error": {"message": credential}})
        return httpx.Response(200, content=body.data, headers={"Content-Type": "audio/mpeg"})

    config = load_config()
    with OpenAI(api_key=config.api_key, base_url=config.base_url, max_retries=0,
                http_client=httpx.Client(transport=httpx.MockTransport(request))) as client:
        yield client, body, calls, credential


def test_local_tts_actual_request_and_path(fake_openlux, tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="palbot.media.tts")
    client, body, calls, credential = fake_openlux
    outcome = []
    result = run_tool(call("text_to_speech", text="恭喜完成！"), jobs=None, speech_client=client,
                      on_result=outcome.append)
    assert calls == [{
        "model": "eleven_v4", "voice": "hkfHEbBvdQFNX4uWHqRF",
        "input": "恭喜完成！", "response_format": "mp3",
    }]
    assert outcome[0].outcome == "ok" and outcome[0].executed
    audio = Path(result.split("本机路径 ")[1])
    assert audio.parent == tmp_path.resolve() / ".palbot" / "tmp"
    assert audio.read_bytes() == body.data
    assert "1.00 秒" in result and "发送" not in result and "播放" not in result
    body.fail = True
    error = run_tool(call("text_to_speech", text="测试错误"), jobs=None, speech_client=client)
    assert "合成" in error and "失败" in error and credential not in error + result + caplog.text
    synthesized = next(record.palbot_fields for record in caplog.records
                       if record.msg == "tts.synthesized")
    failure = next(record.palbot_fields for record in caplog.records if record.msg == "tts.failed")
    assert synthesized["audio_seconds"] == 1 and synthesized["audio_bytes"] == len(body.data)
    assert failure["stage"] == "synthesize" and "恭喜完成！" not in caplog.text


@pytest.mark.parametrize("seconds", [30, 31])
def test_telegram_real_opus_with_duration_limit_and_regular_file_unchanged(
    fake_openlux, tmp_path, seconds,
    telegram_tasks,
):
    client, body, _, _ = fake_openlux
    body.data = mp3(seconds)
    runtime = Runtime(None, "fake", tmp_path / "main.jsonl", [], agent_inbox=telegram_tasks)

    async def drive():
        bot, adapter = attach_fake_bot(runtime)
        uploads = []

        async def voice(*, voice, chat_id, **opts):
            assert chat_id == adapter.config.owner_id and voice.filename.endswith(".ogg")
            with av.open(io.BytesIO(voice.input_file_content.read())) as media:
                assert media.format.name == "ogg"
                assert media.streams.audio[0].codec_context.name == "opus"
                assert sum(frame.samples for frame in media.decode(audio=0)) == 30 * 48_000
            uploads.append("voice")
            return SimpleNamespace(message_id=9)

        async def document(*, document, **opts):
            assert document.filename == "ordinary.ogg"
            uploads.append("document")
            return SimpleNamespace(message_id=10)

        bot.send_voice, bot.send_document = voice, document
        ordinary = tmp_path / "ordinary.ogg"
        ordinary.write_bytes(b"ordinary file")
        result = await asyncio.to_thread(
            run_tool, call("text_to_speech", text="这是一段受控短语音"), jobs=None,
            speech_client=client, deliver_voice=adapter.view.deliver_voice,
        )
        if seconds == 30:
            assert uploads == ["voice"] and "已发送 30.00 秒" in result
        else:
            assert uploads == [] and "实际时长超过 30 秒，请改短" in result
            assert list((tmp_path / ".palbot" / "tmp").glob("speech-*")) == []
        delivery = await asyncio.to_thread(
            run_tool, call("send_user_file", path="ordinary.ogg"), jobs=None,
            deliver_file=adapter.view.deliver_file,
        )
        assert uploads[-1] == "document"
        assert "已送达" in delivery

    try:
        asyncio.run(drive())
    finally:
        runtime.close()


def test_voice_api_failure_preserves_local_path_without_document_fallback(
    fake_openlux, tmp_path, telegram_tasks,
):
    client, _, _, _ = fake_openlux
    runtime = Runtime(None, "fake", tmp_path / "main.jsonl", [], agent_inbox=telegram_tasks)

    async def drive():
        bot, adapter = attach_fake_bot(runtime)
        seen = []

        async def reject(**kwargs):
            seen.append("voice")
            raise BadRequest("chat not found")

        async def document(**kwargs):
            pytest.fail("语音失败不能发送普通文档")

        bot.send_voice, bot.send_document = reject, document
        result = await asyncio.to_thread(
            run_tool, call("text_to_speech", text="测试失败"), jobs=None, speech_client=client,
            deliver_voice=adapter.view.deliver_voice,
        )
        assert seen == ["voice"] and "发送失败" in result and "已发送" not in result
        assert Path(result.rsplit("本机路径 ", 1)[1]).is_file()

    try:
        asyncio.run(drive())
    finally:
        runtime.close()


def test_encode_failure_preserves_source_and_never_uploads(fake_openlux, monkeypatch):
    client, _, _, _ = fake_openlux

    def reject(*args):
        raise ValueError("测试编码故障")

    monkeypatch.setattr(tts, "_voice_file", reject)
    result = run_tool(
        call("text_to_speech", text="测试失败"), jobs=None, speech_client=client,
        deliver_voice=lambda *_: pytest.fail("转码失败不上传"),
    )
    assert "语音转码失败" in result
    assert Path(result.rsplit("本机原文件 ", 1)[1]).suffix == ".mp3"


def test_model_guidance_explicit_call_only_and_runtime_delivery(fake_openlux, tmp_path):
    speech, _, calls, _ = fake_openlux
    requests = []
    emitted = []
    delivered = []

    def create(**request):
        requests.append(request)
        if len(requests) == 1:
            return turn(reply("单纯的文字答复"))
        if len(requests) == 2:
            return turn(call("text_to_speech", text="恭喜完成！"))
        assert "已发送" in request["input"][-1]["output"]
        return turn(reply("也在这里向你道贺"))

    client = SimpleNamespace(audio=speech.audio, responses=SimpleNamespace(create=create))
    runtime = Runtime(client, "fake", tmp_path / "main.jsonl", [])
    def deliver(path, _):
        delivered.append(path)
        return True

    view = TurnView(reply=emitted.append, deliver_voice=deliver)
    try:
        runtime._turn(view, TurnControl())
        assert not calls and not delivered and emitted == ["单纯的文字答复"]
        runtime._turn(view, TurnControl())
        assert len(calls) == len(delivered) == 1 and delivered[0].suffix == ".ogg"
        assert emitted[-1] == "也在这里向你道贺"
    finally:
        runtime.close()
    schema = next(tool for tool in requests[0]["tools"] if tool["name"] == "text_to_speech")
    assert schema["parameters"]["required"] == ["text"]
    for content in (requests[0]["instructions"], schema["description"]):
        for phrase in ("很好听的女声", "Stacy", "eleven_v4 台湾腔", "文字回复为主", "不要每句",
                       "用户明确要求语音", "需要情感陪伴", "鼓舞", "恭喜", "30 秒"):
            assert phrase in content
        assert "也不要" in content and "稍有情绪" in content


@pytest.mark.parametrize("role", ["worker", "subagent"])
def test_tts_is_unavailable_to_worker_and_subagent(tmp_path, fake_openlux, role):
    speech, _, calls, _ = fake_openlux

    def create(**request):
        assert not any(tool["name"] == "text_to_speech" for tool in request["tools"])
        assert "Stacy" not in request["instructions"]
        if not request["input"]:
            return turn(call("text_to_speech", text="越权请求"))
        assert "权限拒绝" in request["input"][-1]["output"]
        return turn(reply("已知悉"))

    client = SimpleNamespace(audio=speech.audio, responses=SimpleNamespace(create=create))
    worker = ToolContext("task", "sub", "run", tmp_path.resolve(), role=role)
    result = agent_loop(
        client, "fake", [], lambda _: None, lambda *_: None, lambda _: None,
        jobs=None, cache_key="role", drain_steer=list, worker=worker,
    )
    assert result == "已知悉" and not calls
