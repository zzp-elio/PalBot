import io
from pathlib import Path

import pytest
from PIL import Image

from palbot.media import store as media
from palbot.media.store import MediaStore, detect_mime_type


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
    base = tmp_path / "store"
    store = MediaStore(base_dir=base)
    assert store.read_bytes("sha256:absent") is None and not base.exists()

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
    assert MediaStore(base).read_bytes(ref1["media_id"]) == png_data


@pytest.mark.parametrize("redirected", ["base", "blobs", "meta"])
def test_durable_media_refuses_directory_symlinks(tmp_path, redirected):
    base = tmp_path / "store"
    other = tmp_path / "other"
    other.mkdir()
    link = base
    if redirected != "base":
        base.mkdir()
        link = base / redirected
    link.symlink_to(other, target_is_directory=True)

    with pytest.raises(OSError, match="重定向"):
        MediaStore(base, durable=True)
    with pytest.raises(OSError, match="重定向"):
        MediaStore(base).save_file(b"synthetic payload", filename="payload.png", durable=True)
    assert list(other.iterdir()) == []


def test_durable_media_save_publishes_and_syncs_both_assets(tmp_path, monkeypatch):
    synced = []
    sync = media.sync_directory

    def record(path):
        sync(path)
        synced.append(path)

    monkeypatch.setattr(media, "sync_directory", record)
    base = tmp_path / "store"
    store = MediaStore(base, durable=True)
    ref = store.save_file(b"synthetic payload", filename="payload.bin", durable=True)
    assert store.read_bytes(ref["media_id"]) == b"synthetic payload"
    assert [path.suffix for path in store.blobs_dir.iterdir()] == [".bin"]
    assert [path.suffix for path in store.meta_dir.iterdir()] == [".json"]
    assert synced == [store.blobs_dir, store.meta_dir, base, tmp_path]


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
    from palbot.media.store import create_multimodal_message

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
    assert msg_img["content"][0]["type"] == "input_image"
    assert msg_img["content"][0]["file_name"] == "avatar.jpg"
    assert msg_img["content"][0]["detail"] == "auto"
    assert msg_img["content"][1] == {"type": "input_text", "text": "请识别这张头像"}

    # 4. 准备一段本地音频
    wav_path = tmp_path / "voice.wav"
    wav_path.write_bytes(
        b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x44\xac\x00\x00"
    )

    # 5. /audio 显式命令
    msg_audio = create_multimodal_message(f"/audio {wav_path} 这是我录的声音", media_store=store)
    assert msg_audio["role"] == "user"
    assert len(msg_audio["content"]) == 2
    assert msg_audio["content"][0]["type"] == "input_audio"
    assert msg_audio["content"][0]["file_name"] == "voice.wav"
    assert msg_audio["content"][1] == {"type": "input_text", "text": "这是我录的声音"}

    # 6. 双篮子附件输入
    msg_implicit = create_multimodal_message("看看这个", attachments=[img_path], media_store=store)
    assert msg_implicit["role"] == "user"
    assert len(msg_implicit["content"]) == 2
    assert msg_implicit["content"][0]["type"] == "input_image"
    assert msg_implicit["content"][1] == {"type": "input_text", "text": "看看这个"}

    # 7. 双篮子单附件无附加文字
    screenshot_path = tmp_path / "截屏2026-11-09 21.00.06.png"
    screenshot_path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 30)
    msg_dragged = create_multimodal_message("", attachments=[screenshot_path], media_store=store)
    assert msg_dragged["role"] == "user"
    assert len(msg_dragged["content"]) == 1
    assert msg_dragged["content"][0]["type"] == "input_image"
    assert msg_dragged["content"][0]["file_name"] == "截屏2026-11-09 21.00.06.png"

    # 8. 双篮子附件同时伴随提示词
    msg_dragged_prompt = create_multimodal_message(
        "帮我看下这个截图", attachments=[screenshot_path], media_store=store
    )
    assert msg_dragged_prompt["role"] == "user"
    assert len(msg_dragged_prompt["content"]) == 2
    assert msg_dragged_prompt["content"][0]["type"] == "input_image"
    assert msg_dragged_prompt["content"][1] == {"type": "input_text", "text": "帮我看下这个截图"}

    # 9. /paste 剪贴板获取图片成功
    from unittest.mock import patch
    dummy_clip = Image.new("RGB", (60, 60), (255, 0, 0))
    with patch("PIL.ImageGrab.grabclipboard", return_value=dummy_clip):
        msg_paste = create_multimodal_message("/paste 分析下剪贴板", media_store=store)
        assert msg_paste["role"] == "user"
        assert len(msg_paste["content"]) == 2
        assert msg_paste["content"][0]["type"] == "input_image"
        assert msg_paste["content"][0]["file_name"] == "clipboard.png"
        assert msg_paste["content"][1] == {"type": "input_text", "text": "分析下剪贴板"}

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
        create_multimodal_message("", attachments=[nsird_path], media_store=store)

