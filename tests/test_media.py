import io
from pathlib import Path

from PIL import Image

from palbot.media import MediaStore, detect_mime_type


def test_detect_mime_type():
    # PNG magic bytes
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20
    assert detect_mime_type(png_bytes) == "image/png"

    # JPEG magic bytes
    jpg_bytes = b"\xff\xd8\xff" + b"\x00" * 20
    assert detect_mime_type(jpg_bytes) == "image/jpeg"

    # WAV magic bytes
    wav_bytes = b"RIFF" + b"\x00" * 4 + b"WAVE" + b"\x00" * 10
    assert detect_mime_type(wav_bytes) == "audio/wav"

    # Filename fallback
    assert detect_mime_type(b"xyz", filename="photo.jpg") == "image/jpeg"
    assert detect_mime_type(b"xyz", filename="voice.mp3") == "audio/mpeg"


def test_media_store_save_image_and_deduplication(tmp_path: Path):
    store = MediaStore(base_dir=tmp_path)

    # 1. 创建一张测试 PNG
    img = Image.new("RGB", (100, 200), color=(10, 20, 30))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    png_data = buf.getvalue()

    ref1 = store.save_file(png_data, filename="test.png")
    assert ref1["kind"] == "image"
    assert ref1["mime_type"] == "image/png"
    assert ref1["width"] == 100
    assert ref1["height"] == 200
    assert ref1["size_bytes"] == len(png_data)
    assert ref1["media_id"].startswith("sha256:")

    blob_path = Path(ref1["file_path"])
    assert blob_path.exists()
    assert blob_path.read_bytes() == png_data

    # 2. 再次保存相同内容，验证去重
    ref2 = store.save_file(png_data, filename="duplicate.png")
    assert ref2["media_id"] == ref1["media_id"]
    assert ref2["file_path"] == ref1["file_path"]

    # 3. 通过 get_file 读取
    found_file = store.get_file(ref1["media_id"])
    assert found_file == blob_path
    assert store.read_bytes(ref1["media_id"]) == png_data


def test_media_store_save_audio(tmp_path: Path):
    store = MediaStore(base_dir=tmp_path)

    # 模拟一段标准 WAV 头数据
    wav_data = b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x44\xac\x00\x00"
    ref = store.save_file(wav_data, filename="sample.wav")
    assert ref["kind"] == "audio"
    assert ref["mime_type"] == "audio/wav"
    assert ref["width"] is None
    assert ref["height"] is None
    assert ref["size_bytes"] == len(wav_data)


def test_compress_image_if_needed():
    # 1. 小图片不缩放
    small_img = Image.new("RGB", (200, 200), (50, 50, 50))
    buf = io.BytesIO()
    small_img.save(buf, format="PNG")
    small_data = buf.getvalue()

    compressed, mime = MediaStore.compress_image_if_needed(small_data, max_dim=1500)
    assert compressed == small_data
    assert mime == "image/png"

    # 2. 超大图片（2000x3000）自动等比下采样至 1500
    large_img = Image.new("RGB", (2000, 3000), (100, 150, 200))
    buf_large = io.BytesIO()
    large_img.save(buf_large, format="JPEG", quality=95)
    large_data = buf_large.getvalue()

    compressed_large, mime_large = MediaStore.compress_image_if_needed(large_data, max_dim=1500)
    assert mime_large == "image/jpeg"
    with Image.open(io.BytesIO(compressed_large)) as res_img:
        assert max(res_img.size) <= 1500
        assert res_img.size[0] == 1000
        assert res_img.size[1] == 1500


def test_create_multimodal_message(tmp_path: Path):
    from palbot.media import create_multimodal_message

    store = MediaStore(base_dir=tmp_path)

    # 1. 纯文本
    msg_text = create_multimodal_message("你好世界", media_store=store)
    assert msg_text == {"role": "user", "content": "你好世界"}

    # 2. 准备一张本地图片文件
    img = Image.new("RGB", (80, 80), (1, 2, 3))
    img_path = tmp_path / "avatar.jpg"
    img.save(img_path, format="JPEG")

    # 3. /image 显式命令
    msg_img = create_multimodal_message(f"/image {img_path} 请识别这张头像", media_store=store)
    assert msg_img["role"] == "user"
    assert isinstance(msg_img["content"], list)
    assert len(msg_img["content"]) == 2
    assert msg_img["content"][0] == {"type": "input_text", "text": "请识别这张头像"}
    assert msg_img["content"][1]["type"] == "input_image"
    assert msg_img["content"][1]["file_name"] == "avatar.jpg"
    assert msg_img["content"][1]["detail"] == "auto"

    # 4. 准备一段本地音频
    wav_path = tmp_path / "voice.wav"
    wav_path.write_bytes(
        b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x44\xac\x00\x00"
    )

    # 5. /audio 显式命令
    msg_audio = create_multimodal_message(f"/audio {wav_path} 这是我录的声音", media_store=store)
    assert msg_audio["role"] == "user"
    assert len(msg_audio["content"]) == 2
    assert msg_audio["content"][0] == {"type": "input_text", "text": "这是我录的声音"}
    assert msg_audio["content"][1]["type"] == "input_audio"
    assert msg_audio["content"][1]["file_name"] == "voice.wav"

    # 6. 隐式路径输入
    msg_implicit = create_multimodal_message(f"{img_path} 看看这个", media_store=store)
    assert msg_implicit["role"] == "user"
    assert len(msg_implicit["content"]) == 2
    assert msg_implicit["content"][0] == {"type": "input_text", "text": "看看这个"}
    assert msg_implicit["content"][1]["type"] == "input_image"

    # 7. macOS 终端拖拽截图（单引号包裹且文件名含空格）
    screenshot_path = tmp_path / "截屏2026-11-09 21.00.06.png"
    screenshot_path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 30)
    dragged_str = f"'{screenshot_path}'"
    msg_dragged = create_multimodal_message(dragged_str, media_store=store)
    assert msg_dragged["role"] == "user"
    assert len(msg_dragged["content"]) == 1
    assert msg_dragged["content"][0]["type"] == "input_image"
    assert msg_dragged["content"][0]["file_name"] == "截屏2026-11-09 21.00.06.png"

    # 8. 拖拽文件同时伴随提示词
    dragged_with_prompt = f"'{screenshot_path}' 帮我看下这个截图"
    msg_dragged_prompt = create_multimodal_message(dragged_with_prompt, media_store=store)
    assert msg_dragged_prompt["role"] == "user"
    assert len(msg_dragged_prompt["content"]) == 2
    assert msg_dragged_prompt["content"][0] == {"type": "input_text", "text": "帮我看下这个截图"}
    assert msg_dragged_prompt["content"][1]["type"] == "input_image"

    # 9. /paste 剪贴板获取图片成功
    from unittest.mock import patch
    dummy_clip = Image.new("RGB", (60, 60), (255, 0, 0))
    with patch("PIL.ImageGrab.grabclipboard", return_value=dummy_clip):
        msg_paste = create_multimodal_message("/paste 分析下剪贴板", media_store=store)
        assert msg_paste["role"] == "user"
        assert len(msg_paste["content"]) == 2
        assert msg_paste["content"][0] == {"type": "input_text", "text": "分析下剪贴板"}
        assert msg_paste["content"][1]["type"] == "input_image"
        assert msg_paste["content"][1]["file_name"] == "clipboard.png"

    # 10. /paste 剪贴板为空时抛出友好提示
    with patch("PIL.ImageGrab.grabclipboard", return_value=None):
        import pytest
        with pytest.raises(ValueError, match="当前剪贴板中没有图片"):
            create_multimodal_message("/paste", media_store=store)

    # 11. macOS 悬浮截屏临时受限路径拦截提示
    nsird_path = (
        "/var/folders/6c/p2f4/T/TemporaryItems/NSIRD_screencaptureui_123/"
        "截屏2026-11-09 21.00.06.png"
    )
    with pytest.raises(ValueError, match="macOS 正在悬浮预览的临时截屏"):
        create_multimodal_message(f"'{nsird_path}'", media_store=store)

