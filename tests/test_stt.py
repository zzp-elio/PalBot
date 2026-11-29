import hashlib
import io
import logging
import sys
import tarfile
import tempfile
import wave
from array import array
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import av
import pytest

from palbot import runtime as runtime_module
from palbot.channels import cli, tui
from palbot.config import Config
from palbot.context.wire import build_input
from palbot.media import stt
from palbot.media.store import MediaStore


class FakeRecognizer:
    def __init__(self, *texts):
        self.texts = iter(texts)
        self.segments = []

    def create_stream(self):
        def accept_waveform(rate, samples):
            assert rate == stt.SAMPLE_RATE
            assert samples.typecode == "f"
            self.segments.append(len(samples))

        return SimpleNamespace(accept_waveform=accept_waveform)

    def decode_stream(self, stream):
        stream.result = SimpleNamespace(text=next(self.texts))


@pytest.fixture
def models_dir(tmp_path):
    return tmp_path / "models"


@pytest.fixture
def fake_model(models_dir):
    model = models_dir / stt.MODEL_NAME
    (model / "tokenizer").mkdir(parents=True)
    for name in ("conv_frontend.onnx", "encoder.int8.onnx", "decoder.int8.onnx"):
        (model / name).touch()
    return models_dir


@pytest.fixture
def media(tmp_path):
    store = MediaStore(tmp_path / "media")
    ref = store.save_file(b"fake audio", filename="a.wav")
    block = {
        "type": "input_audio", "envelope": True,
        "file_name": "a.wav", "media_id": ref["media_id"],
    }
    return store, ref, block


@pytest.fixture
def make_transcriber(models_dir, media):
    instances = []

    def create(provider="local", timeout=2):
        transcriber = stt.Transcriber(
            provider, ("read_file", "STATE.md"), timeout, models_dir,
            media[0].base_dir / "transcripts",
        )
        instances.append(transcriber)
        return transcriber

    yield create

    for transcriber in instances:
        transcriber._executor.shutdown()


def _audio_types(value):
    if isinstance(value, dict):
        assert value.get("type") not in ("input_audio", "audio")
        assert "input_audio" not in value
        for child in value.values():
            _audio_types(child)
    elif isinstance(value, list):
        for child in value:
            _audio_types(child)


def test_audio_transcription_preserves_request_shape_and_hits_cache(
    fake_model, media, make_transcriber, monkeypatch,
):
    store, ref, audio = media
    recognition = FakeRecognizer("帮我用 read_file 读一下")
    monkeypatch.setattr(stt, "_decode_audio", lambda _: array("f", [0.1]))
    monkeypatch.setattr(stt, "_make_recognizer", lambda *_: recognition)
    transcriber = make_transcriber()
    prompt = {"type": "input_text", "text": "刚才说了什么？"}
    image = {"type": "input_image", "image_url": "data:image/png;base64,AA=="}
    tool_audio = dict(audio, type="audio")
    history = [
        {"role": "user", "content": [prompt, audio]},
        {
            "type": "function_call_output", "call_id": "example",
            "output": [prompt, tool_audio, image],
        },
        audio,
    ]
    expected = {"type": "input_text", "text": "[语音转写 a.wav]：帮我用 read_file 读一下"}
    for _ in range(2):
        request = build_input(history, store, transcriber)
        _audio_types(request)
        assert request[0]["content"] == [expected, prompt]
        assert request[1]["output"] == [prompt, expected, dict(image, detail="auto")]
        assert request[2] == {"role": "user", "content": [expected]}
    assert recognition.segments == [1]
    cache = transcriber.transcripts_dir / (ref["media_id"].removeprefix("sha256:") + ".txt")
    assert cache.read_text() == "帮我用 read_file 读一下"
    assert list(cache.parent.iterdir()) == [cache]
    assert history[0]["content"] == [prompt, audio]


def test_empty_transcription_is_cached(fake_model, media, make_transcriber, monkeypatch):
    store, _, audio = media
    recognition = FakeRecognizer(" ")
    monkeypatch.setattr(stt, "_decode_audio", lambda _: array("f", [0.1]))
    monkeypatch.setattr(stt, "_make_recognizer", lambda *_: recognition)
    transcriber = make_transcriber()
    for _ in range(2):
        wire = build_input([audio], store, transcriber)
        assert wire[0]["content"][0]["text"] == "[语音转写 a.wav]：（未识别到语音）"
    assert recognition.segments == [1]


@pytest.mark.parametrize("reason", ["provider_none", "model_missing", "decode_failed", "error"])
def test_transcription_failure_uses_neutral_placeholder(
    reason, media, models_dir, make_transcriber, monkeypatch, caplog,
):
    store, ref, audio = media
    monkeypatch.setattr(stt, "model_ready", lambda _: reason != "model_missing")
    transcriber = make_transcriber(provider="none" if reason == "provider_none" else "local")
    if reason == "error":
        def fail(*_):
            raise RuntimeError("recognizer error")

        monkeypatch.setattr(stt, "_decode_audio", lambda _: array("f", [0.1]))
        monkeypatch.setattr(stt, "_make_recognizer", fail)
    elif reason == "decode_failed":
        (store.blobs_dir / Path(ref["file_path"]).name).rename(store.blobs_dir / "unused.wav")
        invalid = models_dir.parent / "bad.mp3"
        invalid.write_bytes(b"\x9b\x27\x0a\x35\x82\x96\x18\x20" * 64)
        audio["file_path"] = str(invalid)

    wire = build_input([audio], store, transcriber)
    display_path = audio.get("file_path", ref["file_path"])
    assert wire[0]["content"][0]["text"] == f"[音频 a.wav 未能自动转写，文件在 {display_path}]"
    assert any(
        record.msg == "stt.failed" and record.palbot_fields == {
            "reason": reason, "media_id": ref["media_id"],
        }
        for record in caplog.records
    )


def test_timeout_still_populates_cache(fake_model, media, make_transcriber, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger=stt.__name__)
    store, ref, audio = media
    recognition = FakeRecognizer("后台完成")
    release = Event()
    decode = recognition.decode_stream

    def blocked(stream):
        assert release.wait(2)
        decode(stream)

    monkeypatch.setattr(recognition, "decode_stream", blocked)
    monkeypatch.setattr(stt, "_decode_audio", lambda _: array("f", [0.1]))
    monkeypatch.setattr(stt, "_make_recognizer", lambda *_: recognition)
    transcriber = make_transcriber(timeout=0.02)
    try:
        wire = build_input([audio], store, transcriber)
        assert wire[0]["content"][0]["text"] == (
            f"[音频 a.wav 未能自动转写，文件在 {ref['file_path']}]"
        )
        assert any(
            record.msg == "stt.failed" and record.palbot_fields["reason"] == "timeout"
            for record in caplog.records
        )
    finally:
        release.set()
    transcriber._executor.submit(lambda: None).result(timeout=2)
    wire = build_input([audio], store, transcriber)
    assert wire[0]["content"][0]["text"] == "[语音转写 a.wav]：后台完成"
    assert recognition.segments == [1]
    stages = {record.msg: record.palbot_fields for record in caplog.records
              if record.msg in {"stt.wait_timeout", "stt.recognized", "stt.cache_hit"}}
    assert stages["stt.wait_timeout"]["stt_id"] == stages["stt.recognized"]["stt_id"]
    assert stages["stt.recognized"]["cache_saved"] is True
    assert stages["stt.cache_hit"]["result_chars"] == 4 and "后台完成" not in caplog.text


def test_dictation_future_owns_wav_after_timeout(
    fake_model, media, make_transcriber, monkeypatch, tmp_path,
):
    store, ref, _ = media
    entered = Event()
    release = Event()
    files = []
    decode = stt._decode_audio
    recognition = FakeRecognizer("附件", "听写")

    def inspect_wav(source):
        if isinstance(source, Path):
            return array("f", [0.1])
        files.append(source)
        entered.set()
        assert release.wait(3)
        with wave.open(source, "rb") as audio:
            assert (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) == (
                1, 2, 48_000,
            )
        source.seek(0)
        return decode(source)

    real_tempfile = tempfile.TemporaryFile
    monkeypatch.setattr(
        stt.tempfile, "TemporaryFile", lambda **kw: real_tempfile(dir=tmp_path, **kw),
    )
    monkeypatch.setattr(stt, "_decode_audio", inspect_wav)
    monkeypatch.setattr(stt, "_make_recognizer", lambda *_: recognition)
    transcriber = make_transcriber()
    assert transcriber.transcribe(ref["media_id"], Path(ref["file_path"])) == ("附件", "")
    future = transcriber.submit_dictation(b"\x01\x00" * 4800, 48_000)
    try:
        assert entered.wait(2)
        with pytest.raises(TimeoutError):
            future.result(timeout=0.01)
        assert not future.cancel()
        assert not files[0].closed
    finally:
        release.set()

    assert future.result(timeout=2) == ("听写", "")
    assert files[0].closed
    assert recognition.segments == [1, 1600]
    assert len(list((store.base_dir / "transcripts").glob("*.txt"))) == 1
    assert not list(tmp_path.glob("*.wav"))


def test_long_samples_are_decoded_in_order(fake_model, media, make_transcriber, monkeypatch):
    recognition = FakeRecognizer("first", "second", "third")
    samples = array("f", [0.1]) * (25 * stt.SAMPLE_RATE)
    monkeypatch.setattr(stt, "_decode_audio", lambda _: samples)
    monkeypatch.setattr(stt, "_make_recognizer", lambda *_: recognition)
    _, ref, _ = media
    text, reason = make_transcriber().transcribe(ref["media_id"], Path(ref["file_path"]))
    assert (text, reason) == ("first second third", "")
    assert recognition.segments == [160_000, 160_000, 80_000]


def _generate_audio(path, codec, rate):
    with av.open(str(path), "w") as output:
        stream = output.add_stream(codec, rate=rate)
        stream.layout = "stereo"
        frame = av.AudioFrame(format="s16", layout="stereo", samples=rate)
        frame.sample_rate = rate
        frame.planes[0].update(array("h", [500, 1000]) * rate)
        for packet in stream.encode(frame):
            output.mux(packet)
        for packet in stream.encode():
            output.mux(packet)


@pytest.mark.parametrize(("suffix", "codec", "rate"), [
    ("wav", "pcm_s16le", 44_100),
    ("ogg", "libopus", 48_000),
    ("m4a", "aac", 44_100),
])
def test_decode_compressed_audio_without_numpy(tmp_path, monkeypatch, suffix, codec, rate):
    monkeypatch.setitem(sys.modules, "numpy", None)
    path = tmp_path / f"sample.{suffix}"
    _generate_audio(path, codec, rate)
    samples = stt._decode_audio(path)
    assert samples.typecode == "f"
    assert len(samples) == pytest.approx(16_000, abs=800)
    assert max(samples) > 0
    if suffix == "m4a":
        ref = MediaStore(tmp_path / "media").save_file(path)
        assert Path(ref["file_path"]).suffix == ".m4a"
        assert Path(ref["file_path"]).read_bytes() == path.read_bytes()
        assert ref["mime_type"] == "audio/mp4"


@pytest.fixture
def fake_download(monkeypatch):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:bz2") as archive:
        tokenizer = tarfile.TarInfo(f"{stt.MODEL_NAME}/tokenizer")
        tokenizer.type = tarfile.DIRTYPE
        archive.addfile(tokenizer)
        for name in ("conv_frontend.onnx", "encoder.int8.onnx", "decoder.int8.onnx"):
            archive.addfile(tarfile.TarInfo(f"{stt.MODEL_NAME}/{name}"))
    content = data.getvalue()
    monkeypatch.setattr(stt, "MODEL_BYTES", len(content))
    monkeypatch.setattr(stt, "MODEL_SHA256", hashlib.sha256(content).hexdigest())
    monkeypatch.setattr(stt, "MIN_FREE_BYTES", 1)
    return content


def test_model_download_checks_archive_and_skips_installed(
    fake_download, models_dir, monkeypatch, real_ensure_model,
):
    calls = []
    progress = []

    def urlopen(url, timeout):
        calls.append(url)
        return io.BytesIO(fake_download)

    monkeypatch.setattr(stt.urllib.request, "urlopen", urlopen)
    assert real_ensure_model(models_dir, lambda n, total: progress.append((n, total))) is None
    assert stt.model_ready(models_dir)
    assert list(models_dir.iterdir()) == [models_dir / stt.MODEL_NAME]
    assert progress == [(len(fake_download), len(fake_download))]
    assert real_ensure_model(models_dir, lambda *_: pytest.fail("不应重复下载")) is None
    assert calls == [stt.MODEL_URL]


@pytest.mark.parametrize(("failure", "message"), [
    ("hash", "SHA-256"), ("space", "磁盘可用空间不足"), ("interrupt", "已跳过本次下载"),
    ("network", "网络错误"),
])
def test_model_download_cleans_failed_attempt_and_can_retry(
    fake_download, models_dir, monkeypatch, real_ensure_model, failure, message,
):
    def progress(*_):
        pass

    class Interrupted(io.BytesIO):
        def read(self, size=-1):
            if self.tell():
                raise KeyboardInterrupt
            return super().read(4)

    def offline(*_args, **_kwargs):
        raise OSError("网络错误")

    with monkeypatch.context() as patch:
        if failure == "hash":
            patch.setattr(stt, "MODEL_SHA256", "0" * 64)
        if failure == "space":
            patch.setattr(stt.shutil, "disk_usage", lambda _: SimpleNamespace(free=0))
        if failure == "interrupt":
            patch.setattr(
                stt.urllib.request, "urlopen", lambda *_, **__: Interrupted(fake_download),
            )
        elif failure == "network":
            patch.setattr(stt.urllib.request, "urlopen", offline)
        elif failure == "hash":
            patch.setattr(stt.urllib.request, "urlopen", lambda *_, **__: io.BytesIO(fake_download))

        assert message in real_ensure_model(models_dir, progress)
        assert not list(models_dir.iterdir())
    monkeypatch.setattr(stt.urllib.request, "urlopen", lambda *_, **__: io.BytesIO(fake_download))
    assert real_ensure_model(models_dir, progress) is None
    assert stt.model_ready(models_dir)


@pytest.mark.parametrize("entry", [cli, tui])
@pytest.mark.parametrize("provider", ["local", "none"])
def test_startup_download_failure_does_not_prevent_startup(
    entry, provider, tmp_path, monkeypatch, capsys, caplog,
):
    config = Config(
        "fake-key", "https://example.invalid", "fake-model", tmp_path, tmp_path / "session.jsonl",
        stt_provider=provider,
    )
    calls = []
    started = []
    monkeypatch.setattr(runtime_module, "load_environment", dict)
    monkeypatch.setattr(runtime_module, "load_config", lambda: config)
    monkeypatch.setattr(runtime_module, "setup_logging", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(runtime_module, "OpenAI", lambda **_: started.append(True))

    def ensure(path, on_progress):
        calls.append(path)
        on_progress(0, 10)
        on_progress(0, 10)
        return "测试失败"

    monkeypatch.setattr(stt, "ensure_model", ensure)
    if entry is cli:
        monkeypatch.setattr(cli, "input_reader", lambda q: q.put(None))
    else:
        monkeypatch.setattr(tui.PalBotApp, "run", lambda self: None)
    entry.main()
    assert started == [True]
    output = capsys.readouterr().out
    if provider == "local":
        assert calls == [Path.home() / ".palbot" / "models"]
        assert output.count("下载语音模型") == 1
        assert output.count("语音模型下载失败：测试失败") == 1
        assert any(record.msg == "stt.download_failed" for record in caplog.records)
    else:
        assert calls == []
        assert "语音模型下载失败" not in output
