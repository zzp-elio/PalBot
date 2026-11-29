import base64
import io
from pathlib import Path

from PIL import Image

from palbot.context.wire import build_input
from palbot.media.store import MediaStore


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


def test_wire_legacy_audio_becomes_text(tmp_path: Path):
    store = MediaStore(base_dir=tmp_path)
    ref = store.save_file(b"old audio", filename="voice.wav")
    audio = {"type": "input_audio", "media_id": ref["media_id"], "file_name": "voice.wav"}
    placeholder = {
        "type": "input_text",
        "text": f"[音频 voice.wav 未能自动转写，文件在 {ref['file_path']}]",
    }
    question = {"type": "input_text", "text": "听一下这段语音"}
    history = [audio, {"role": "user", "content": [question, audio]}]
    assert build_input(history, media_store=store) == [
        {"role": "user", "content": [placeholder]},
        {"role": "user", "content": [placeholder, question]},
    ]
    assert history[0]["type"] == "input_audio"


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
