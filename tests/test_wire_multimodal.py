import base64
import io
from pathlib import Path

from PIL import Image

from palbot.media import MediaStore
from palbot.wire import build_input


def test_wire_pure_text():
    history = [
        {"role": "user", "content": "你好"},
        {"role": "assistant", "content": "你好！有什么我可以帮你的？"},
    ]
    wire = build_input(history)
    assert len(wire) == 2
    assert wire[0]["content"] == "你好"
    assert wire[1]["content"] == "你好！有什么我可以帮你的？"


def test_wire_image_hydration(tmp_path: Path):
    store = MediaStore(base_dir=tmp_path)

    # 创建测试图
    img = Image.new("RGB", (300, 400), (10, 20, 30))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    ref = store.save_file(buf.getvalue(), filename="cat.png")

    history = [
        {
            "type": "message",
            "role": "user",
            "content": [
                {"type": "input_text", "text": "看看这只猫"},
                {
                    "type": "input_image",
                    "media_id": ref["media_id"],
                    "file_name": ref["file_name"],
                    "mime_type": ref["mime_type"],
                    "detail": "high",
                },
            ],
        }
    ]

    wire = build_input(history, media_store=store)
    assert len(wire) == 1
    content = wire[0]["content"]
    assert len(content) == 2

    # 1. 文本块
    assert content[0] == {"type": "input_text", "text": "看看这只猫"}

    # 2. 图片注水块
    img_block = content[1]
    assert img_block["type"] == "input_image"
    assert img_block["detail"] == "high"
    assert img_block["image_url"].startswith("data:image/png;base64,")

    # 验证 Base64 解码后能读出原始图像
    b64_data = img_block["image_url"].split(",", 1)[1]
    raw_decoded = base64.b64decode(b64_data)
    with Image.open(io.BytesIO(raw_decoded)) as res_img:
        assert res_img.size == (300, 400)


def test_wire_audio_hydration(tmp_path: Path):
    store = MediaStore(base_dir=tmp_path)

    wav_bytes = b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x44\xac\x00\x00"
    ref = store.save_file(wav_bytes, filename="voice.wav")

    # 1. 测试直接作为顶级 item
    history_top = [
        {
            "type": "input_audio",
            "media_id": ref["media_id"],
            "mime_type": "audio/wav",
            "file_name": "voice.wav",
        }
    ]
    wire_top = build_input(history_top, media_store=store)
    assert len(wire_top) == 1
    assert wire_top[0]["type"] == "input_audio"
    assert wire_top[0]["input_audio"]["format"] == "wav"
    assert base64.b64decode(wire_top[0]["input_audio"]["data"]) == wav_bytes

    # 2. 测试作为 message content 内部部件，自动拆解为规范顶级 item
    history_nested = [
        {
            "role": "user",
            "content": [
                {"type": "input_text", "text": "听一下这段语音"},
                {
                    "type": "input_audio",
                    "media_id": ref["media_id"],
                    "file_name": "voice.wav",
                    "mime_type": "audio/wav",
                },
            ],
        }
    ]
    wire_nested = build_input(history_nested, media_store=store)
    assert len(wire_nested) == 2
    assert wire_nested[0]["role"] == "user"
    assert wire_nested[0]["content"] == [{"type": "input_text", "text": "听一下这段语音"}]
    assert wire_nested[1]["type"] == "input_audio"
    assert wire_nested[1]["input_audio"]["format"] == "wav"
    assert base64.b64decode(wire_nested[1]["input_audio"]["data"]) == wav_bytes


def test_wire_missing_image_graceful_degradation(tmp_path: Path):
    store = MediaStore(base_dir=tmp_path)

    history = [
        {
            "type": "message",
            "role": "user",
            "content": [
                {
                    "type": "input_image",
                    "media_id": "sha256:nonexistenthash",
                    "file_name": "deleted.png",
                }
            ],
        }
    ]

    wire = build_input(history, media_store=store)
    assert len(wire) == 1
    content = wire[0]["content"]
    assert len(content) == 1
    assert content[0]["type"] == "input_text"
    assert "图片缺失或无法读取: deleted.png" in content[0]["text"]
