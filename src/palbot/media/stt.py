"""本地模型安装、音频解码、转写与缓存。"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import tarfile
import tempfile
import time
import urllib.request
import wave
from array import array
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO
from uuid import uuid4

from palbot.logs import actor_context, event

if TYPE_CHECKING:
    from sherpa_onnx import OfflineRecognizer

    from palbot.config import Config

MODEL_NAME = "sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25"
MODEL_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/" + MODEL_NAME + ".tar.bz2"
)
MODEL_SHA256 = "393f8a14e2f5fb96746aaab342997a40641001fbd5bf9592a080a8329178ee96"
MODEL_BYTES = 878_702_423
MIN_FREE_BYTES = 2_500_000_000
SEGMENT_SECONDS = 10
SAMPLE_RATE = 16_000
_MODEL_FILES = ("conv_frontend.onnx", "encoder.int8.onnx", "decoder.int8.onnx")
logger = logging.getLogger(__name__)


def default_models_dir() -> Path:
    return Path.home() / ".palbot" / "models"


def _files_ready(model: Path) -> bool:
    return all((model / name).is_file() for name in _MODEL_FILES) and (
        model / "tokenizer"
    ).is_dir()


def model_ready(models_dir: Path) -> bool:
    return _files_ready(models_dir / MODEL_NAME)


def _download_model(part: Path, on_progress: Callable[[int, int], None]) -> None:
    digest = hashlib.sha256()
    received = 0
    with urllib.request.urlopen(MODEL_URL, timeout=30) as response, part.open("wb") as dest:
        while chunk := response.read(1024 * 1024):
            received += len(chunk)
            if received > MODEL_BYTES:
                raise ValueError("模型下载大小不符")
            dest.write(chunk)
            digest.update(chunk)
            on_progress(received, MODEL_BYTES)
    if received != MODEL_BYTES:
        raise ValueError("模型下载大小不符")
    if digest.hexdigest() != MODEL_SHA256:
        raise ValueError("模型 SHA-256 校验失败")


def ensure_model(models_dir: Path, on_progress: Callable[[int, int], None]) -> str | None:
    """安装固定版本，失败时返回可在终端显示的原因。"""
    part = models_dir / f".{MODEL_NAME}.tar.bz2.part"
    staging = models_dir / f".{MODEL_NAME}.tmp"
    try:
        if model_ready(models_dir):
            return None
        models_dir.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(models_dir).free < MIN_FREE_BYTES:
            return "磁盘可用空间不足 2.5 GB"
        try:
            _download_model(part, on_progress)
            staging.mkdir()
            with tarfile.open(part, "r:bz2") as archive:
                archive.extractall(staging, filter="data")
            extracted = staging / MODEL_NAME
            if not _files_ready(extracted):
                return "语音模型文件不齐全"
            extracted.rename(models_dir / MODEL_NAME)
        finally:
            part.unlink(missing_ok=True)
            shutil.rmtree(staging, ignore_errors=True)
    except KeyboardInterrupt:
        return "已跳过本次下载"
    except Exception as exc:
        return f"无法安装语音模型：{exc}"
    return None


def _decode_audio(source: Path | BinaryIO) -> array:
    import av

    samples = array("f")
    resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)

    def append(frames: list[av.AudioFrame]) -> None:
        for frame in frames:
            # PyAV 的缓冲区可能有对齐填充，只取有效样本。
            samples.frombytes(bytes(frame.planes[0])[: frame.samples * 4])

    with av.open(str(source) if isinstance(source, Path) else source) as audio:
        for frame in audio.decode(audio=0):
            append(resampler.resample(frame))
        append(resampler.resample(None))
    return samples


@contextmanager
def _quiet_sherpa() -> Iterator[None]:
    # Textual 只能拦 Python 的 stderr，sherpa 的 C++ 告警直接写到 fd 2。
    with open(os.devnull, "wb") as sink:
        original = os.dup(2)
        try:
            os.dup2(sink.fileno(), 2)
            yield
        finally:
            try:
                os.dup2(original, 2)
            finally:
                os.close(original)


def _make_recognizer(model: Path, hotwords: tuple[str, ...]) -> OfflineRecognizer:
    import sherpa_onnx

    conv, encoder, decoder = (str(model / name) for name in _MODEL_FILES)
    with _quiet_sherpa():
        return sherpa_onnx.OfflineRecognizer.from_qwen3_asr(
            conv_frontend=conv,
            encoder=encoder,
            decoder=decoder,
            tokenizer=str(model / "tokenizer"),
            hotwords=",".join(hotwords),
            num_threads=2,
        )


def _recognize(recognizer: OfflineRecognizer, samples: array) -> str:
    step = SEGMENT_SECONDS * SAMPLE_RATE
    parts = []
    for start in range(0, len(samples), step):
        stream = recognizer.create_stream()
        stream.accept_waveform(SAMPLE_RATE, samples[start:start + step])
        with _quiet_sherpa():
            recognizer.decode_stream(stream)
        if text := stream.result.text.strip():
            parts.append(text)
    return " ".join(parts)


def _read_cache(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None


def _write_cache(path: Path, text: str) -> bool:
    temp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False,
        ) as dest:
            temp = Path(dest.name)
            dest.write(text)
        os.replace(temp, path)
        return True
    except (OSError, UnicodeError):
        return False
    finally:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass


class Transcriber:
    def __init__(
        self, provider: str, hotwords: tuple[str, ...], timeout_s: float,
        models_dir: Path, transcripts_dir: Path,
    ) -> None:
        self.provider = provider
        self.hotwords = hotwords
        self.timeout_s = timeout_s
        self.models_dir = models_dir
        self.transcripts_dir = transcripts_dir
        self._recognizer: OfflineRecognizer | None = None
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="palbot-stt")

    def unavailable_reason(self) -> str | None:
        """说明当前不能启动本地识别的原因。"""
        if self.provider == "none":
            return "provider_none"
        if not model_ready(self.models_dir):
            return "model_missing"
        return None

    def submit_dictation(self, pcm: bytes, sample_rate: int) -> Future[tuple[str | None, str]]:
        """把单声道 16 位 PCM 交给现有识别线程，无需媒体缓存。"""
        with actor_context(stt_id=uuid4().hex[:12], stt_source="dictation"):
            return self._executor.submit(copy_context().run, self._dictate, pcm, sample_rate)

    def _dictate(self, pcm: bytes, sample_rate: int) -> tuple[str | None, str]:
        if reason := self.unavailable_reason():
            return None, reason
        # Future 持有文件。界面超时或退出时，正在读的 WAV 仍由本线程清理。
        with tempfile.TemporaryFile(suffix=".wav") as temp:
            with wave.open(temp, "wb") as audio:
                audio.setnchannels(1)
                audio.setsampwidth(2)
                audio.setframerate(sample_rate)
                audio.writeframes(pcm)
            temp.seek(0)
            return self._transcribe(None, temp)

    def _cache_path(self, media_id: str) -> Path | None:
        digest = media_id.removeprefix("sha256:")
        return (
            self.transcripts_dir / f"{digest}.txt"
            if re.fullmatch(r"[a-f0-9]{64}", digest)
            else None
        )

    def read_cached_transcript(self, media_id: str) -> str | None:
        """仅读取已有转写，供无需启动识别的历史投影使用。"""
        cache = self._cache_path(media_id)
        return _read_cache(cache) if cache is not None else None

    def transcribe(self, media_id: str, audio_path: Path) -> tuple[str | None, str]:
        """返回文字和失败原因。超时后，后台任务仍会写入缓存。"""
        cache = self._cache_path(media_id)
        with actor_context(stt_id=uuid4().hex[:12], stt_source="attachment"):
            if cache is not None and (text := _read_cache(cache)) is not None:
                event(logger, "stt.cache_hit", level=logging.DEBUG, result_chars=len(text))
                return text, ""
            if reason := self.unavailable_reason():
                event(logger, "stt.unavailable", level=logging.DEBUG, reason=reason)
                return None, reason
            started = time.monotonic()
            future = self._executor.submit(copy_context().run, self._transcribe, cache, audio_path)
            try:
                return future.result(timeout=self.timeout_s)
            except TimeoutError:
                event(logger, "stt.wait_timeout", level=logging.WARNING,
                      elapsed_ms=round((time.monotonic() - started) * 1000))
                return None, "timeout"
            except Exception:
                return None, "error"

    def _transcribe(
        self, cache: Path | None, audio_path: Path | BinaryIO,
    ) -> tuple[str | None, str]:
        # 排队时前一个任务可能已完成同一文件的转写。
        if cache is not None and (text := _read_cache(cache)) is not None:
            event(logger, "stt.cache_hit", level=logging.DEBUG, queued=True, result_chars=len(text))
            return text, ""
        started = time.monotonic()
        try:
            samples = _decode_audio(audio_path)
        except Exception as exc:
            event(logger, "stt.recognition_failed", level=logging.WARNING, stage="decode",
                  error_type=type(exc).__name__)
            return None, "decode_failed"
        decoded = time.monotonic()
        try:
            if self._recognizer is None:
                self._recognizer = _make_recognizer(self.models_dir / MODEL_NAME, self.hotwords)
            text = _recognize(self._recognizer, samples)
        except Exception as exc:
            event(logger, "stt.recognition_failed", level=logging.WARNING, stage="recognize",
                  error_type=type(exc).__name__)
            raise
        cache_saved = _write_cache(cache, text) if cache is not None else None
        if cache_saved is False:
            event(logger, "stt.cache_write_failed", level=logging.WARNING)
        event(logger, "stt.recognized", result_chars=len(text), cache_saved=cache_saved,
              audio_seconds=round(len(samples) / SAMPLE_RATE, 2),
              decode_ms=round((decoded - started) * 1000),
              elapsed_ms=round((time.monotonic() - started) * 1000))
        return text, ""


def prepare_transcriber(config: Config, media_dir: Path) -> Transcriber:
    """两个入口共用启动进度和下载失败提示，实际识别器仍按需加载。"""
    models_dir = default_models_dir()
    percent = -1

    def show_progress(received: int, total: int) -> None:
        nonlocal percent
        current = received * 100 // total
        if current != percent:
            percent = current
            mb = 1024 * 1024
            print(f"\r下载语音模型 {received // mb}/{total // mb}MB", end="", flush=True)

    if config.stt_provider == "local" and not model_ready(models_dir):
        reason = ensure_model(models_dir, show_progress)
        if percent >= 0:
            print()
        if reason is not None:
            print(f"语音模型下载失败：{reason}")
            event(logger, "stt.download_failed", level=logging.WARNING, reason=reason)

    return Transcriber(
        config.stt_provider, config.stt_hotwords, config.stt_timeout_s,
        models_dir, media_dir / "transcripts",
    )
