"""复用当前模型客户端合成短语音，仅由秘书显式调用。"""

import logging
import time
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path
from uuid import uuid4

import av
from openai import OpenAI

from palbot.core.turn_control import TurnControl, TurnInterrupted
from palbot.logs import ToolResult, begin_tool_execution, event
from palbot.tooling.output import ensure_tmp_dir

TEXT_TO_SPEECH = "text_to_speech"
VoiceDelivery = Callable[[Path, TurnControl | None], bool]
_MODEL = "eleven_v4"
_VOICE = "hkfHEbBvdQFNX4uWHqRF"
_MAX_SECONDS = 30
logger = logging.getLogger(__name__)


class _TooLong(ValueError):
    pass


def _duration(path: Path) -> Fraction:
    seconds = Fraction()
    with av.open(str(path)) as source:
        for frame in source.decode(audio=0):
            seconds += Fraction(frame.samples, frame.sample_rate)
            if seconds > _MAX_SECONDS:
                raise _TooLong("语音实际时长超过 30 秒，请改短再试。")
    if not seconds:
        raise ValueError("合成音频没有可播放的样本")
    return seconds


def _voice_file(source: Path, destination: Path) -> None:
    resampler = av.AudioResampler(format="s16", layout="mono", rate=48_000)
    with av.open(str(source)) as original, av.open(str(destination), "w", format="ogg") as ogg:
        opus = ogg.add_stream("libopus", rate=48_000, layout="mono")
        for frame in original.decode(audio=0):
            for converted in resampler.resample(frame):
                ogg.mux(opus.encode(converted))
        for converted in resampler.resample(None):
            ogg.mux(opus.encode(converted))
        ogg.mux(opus.encode(None))


def text_to_speech(
    text: str, *, client: OpenAI | None, workspace: Path, deliver: VoiceDelivery | None = None,
    control: TurnControl | None = None,
) -> ToolResult:
    """合成后测实际样本时长；入口具有语音投递时才转码并发送。"""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("语音工具需要非空 text")
    if client is None:
        return ToolResult("语音合成不可用。", outcome="unavailable", executed=False)

    source = ensure_tmp_dir(workspace) / f"speech-{uuid4().hex}.mp3"
    started = time.monotonic()
    stage = "synthesize"
    try:
        begin_tool_execution(logger, tool=TEXT_TO_SPEECH)
        response = client.audio.speech.create(
            model=_MODEL, voice=_VOICE, input=text, response_format="mp3",
        )
        stage = "measure"
        if control is not None:
            control.raise_if_cancelled()
        with source.open("xb") as out:
            out.write(response.content)
        seconds = _duration(source)
        event(logger, "tts.synthesized", audio_seconds=round(float(seconds), 2),
              text_chars=len(text), audio_bytes=len(response.content),
              elapsed_ms=round((time.monotonic() - started) * 1000))
    except TurnInterrupted:
        raise
    except _TooLong as exc:
        event(logger, "tts.failed", level=logging.WARNING, stage=stage, reason="duration_exceeded")
        source.unlink(missing_ok=True)
        return ToolResult(str(exc), outcome="error", error_code="duration_exceeded", executed=True)
    except Exception as exc:
        event(logger, "tts.failed", level=logging.WARNING, stage=stage,
              error_type=type(exc).__name__)
        source.unlink(missing_ok=True)
        return ToolResult(
            f"语音合成或音频读取失败（{type(exc).__name__}）。", outcome="error",
            error_code="synthesis_failed", executed=True,
        )

    if deliver is None:
        return ToolResult(f"已生成 {float(seconds):.2f} 秒语音。本机路径 {source}", executed=True)

    voice = source.with_suffix(".ogg")
    started = time.monotonic()
    try:
        _voice_file(source, voice)
        seconds = _duration(voice)
        event(logger, "tts.encoded", audio_seconds=round(float(seconds), 2),
              elapsed_ms=round((time.monotonic() - started) * 1000))
    except _TooLong as exc:
        event(logger, "tts.failed", level=logging.WARNING, stage="encode",
              reason="duration_exceeded")
        voice.unlink(missing_ok=True)
        return ToolResult(f"{exc} 本机原文件 {source}", outcome="error",
                          error_code="duration_exceeded", executed=True)
    except Exception as exc:
        event(logger, "tts.failed", level=logging.WARNING, stage="encode",
              error_type=type(exc).__name__)
        voice.unlink(missing_ok=True)
        return ToolResult(f"语音转码失败（{type(exc).__name__}）。本机原文件 {source}",
                          outcome="error", error_code="encoding_failed", executed=True)

    started = time.monotonic()
    try:
        if control is not None:
            control.raise_if_cancelled()
        if deliver(voice, control):
            event(logger, "tts.delivery", outcome="confirmed",
                  elapsed_ms=round((time.monotonic() - started) * 1000))
            return ToolResult(f"已发送 {float(seconds):.2f} 秒 Telegram 语音。", executed=True)
        outcome, reason = "unconfirmed", "当前入口未确认送达"
    except TurnInterrupted:
        raise
    except Exception as exc:
        outcome = getattr(exc, "error_code", "failed")
        reason = str(exc) or type(exc).__name__
    event(logger, "tts.delivery", level=logging.WARNING, outcome=outcome,
          elapsed_ms=round((time.monotonic() - started) * 1000))
    return ToolResult(f"Telegram 语音发送失败（{reason}）。本机路径 {voice}",
                      outcome="error", error_code="delivery_failed", executed=True)
