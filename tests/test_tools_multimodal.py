"""多模态工具读取与 Tool Result 视觉回传测试 (task-027)。"""

from pathlib import Path

from PIL import Image

from palbot.context.session import append_items, load_history
from palbot.context.wire import to_wire
from palbot.media.store import MediaStore
from palbot.tooling.tools import (
    ToolPermissionError,
    read_file,
    set_workspace,
)


def test_read_file_text(tmp_path: Path):
    """测试读取普通文本文件：保持纯文本读取与返回。"""
    set_workspace(tmp_path)
    txt_file = tmp_path / "hello.py"
    txt_file.write_text("print('hello world')", encoding="utf-8")

    res = read_file("hello.py")
    assert isinstance(res, str)
    assert res == "print('hello world')"


def test_read_file_image_and_cas_blob_copy(tmp_path: Path):
    """测试读取图像文件：自适应探测并生成 CAS 副本，返回结构化多模态块。"""
    set_workspace(tmp_path)
    img_path = tmp_path / "diagram.png"
    img = Image.new("RGB", (120, 80), color=(10, 20, 30))
    img.save(img_path, format="PNG")

    media_dir = tmp_path / "custom_media"
    store = MediaStore(base_dir=media_dir)

    # 猴子补丁让 tools 内使用隔离的 store
    import palbot.tooling.tools

    orig_read_file = palbot.tooling.tools.read_file

    def wrapped_read(path: str):
        # 临时在 tools.py 内部注入该 media store
        from unittest.mock import patch

        with patch("palbot.media.store.MediaStore", return_value=store):
            return orig_read_file(path)

    res = wrapped_read("diagram.png")
    assert isinstance(res, list)
    assert len(res) == 2
    assert res[0]["type"] == "input_text"
    assert "已成功读取图片文件 diagram.png" in res[0]["text"]
    assert "120x80" in res[0]["text"]

    img_block = res[1]
    assert img_block["type"] == "input_image"
    assert img_block["file_name"] == "diagram.png"
    assert img_block["mime_type"] == "image/png"
    assert img_block["width"] == 120
    assert img_block["height"] == 80
    assert img_block["detail"] == "auto"
    media_id = img_block["media_id"]
    assert media_id.startswith("sha256:")

    # 验证 CAS 不可变副本已存入 blobs
    digest = media_id.removeprefix("sha256:")
    blob_file = media_dir / "blobs" / f"{digest}.png"
    assert blob_file.exists()
    assert blob_file.stat().st_size == img_path.stat().st_size

    # 测试原图被删除后，仍能通过 CAS 副本注水回传
    img_path.unlink()
    assert not img_path.exists()

    fc_output = {
        "type": "function_call_output",
        "call_id": "call_123",
        "output": res,
    }
    wire_item = to_wire(fc_output, media_store=store)
    assert wire_item["type"] == "function_call_output"
    assert isinstance(wire_item["output"], list)
    assert wire_item["output"][0]["type"] == "input_text"
    assert wire_item["output"][1]["type"] == "input_image"
    assert wire_item["output"][1]["image_url"].startswith("data:image/png;base64,")


def test_session_jsonl_no_base64_bloat(tmp_path: Path):
    """测试会话持久化：session.jsonl 只记录轻量 media_id 字典，绝无长 base64 字符串。"""
    session_file = tmp_path / "session.jsonl"
    store = MediaStore(base_dir=tmp_path / "media")

    dummy_img = Image.new("RGB", (50, 50), color=(100, 150, 200))
    img_file = tmp_path / "avatar.jpg"
    dummy_img.save(img_file, format="JPEG")
    ref = store.save_file(img_file)

    item = {
        "type": "function_call_output",
        "call_id": "call_abc",
        "output": [
            {"type": "input_text", "text": "读取头像完成"},
            {
                "type": "input_image",
                "media_id": ref["media_id"],
                "file_name": ref["file_name"],
                "mime_type": ref["mime_type"],
                "size_bytes": ref["size_bytes"],
            },
        ],
    }

    append_items(session_file, [item])
    raw_lines = session_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(raw_lines) == 1

    # 验证单行体积轻量（小于 1KB）且不含 base64 图像前缀
    assert len(raw_lines[0]) < 1000
    assert "data:image" not in raw_lines[0]

    # 验证重新加载完整无损
    history = load_history(session_file)
    assert len(history) == 1
    assert history[0]["type"] == "function_call_output"
    assert history[0]["output"][1]["media_id"] == ref["media_id"]


def test_read_file_audio_and_cas_blob_copy(tmp_path: Path):
    """测试读取音频文件：自适应探测并生成 CAS 副本，在 build_input 中平滑拆解。"""
    set_workspace(tmp_path)
    wav_path = tmp_path / "sound.wav"
    wav_path.write_bytes(
        b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x44\xac\x00\x00"
    )

    media_dir = tmp_path / "custom_media"
    store = MediaStore(base_dir=media_dir)

    from unittest.mock import patch

    import palbot.tooling.tools

    with patch("palbot.media.store.MediaStore", return_value=store):
        res = palbot.tooling.tools.read_file("sound.wav")

    assert isinstance(res, list)
    assert len(res) == 2
    assert res[0]["type"] == "input_text"
    assert "已成功读取音频文件 sound.wav" in res[0]["text"]
    assert res[1]["type"] == "input_audio"
    assert res[1]["file_name"] == "sound.wav"
    assert res[1]["mime_type"] == "audio/wav"

    # 验证 CAS 不可变副本在 blobs 目录已生成
    media_id = res[1]["media_id"]
    digest = media_id.removeprefix("sha256:")
    assert (media_dir / "blobs" / f"{digest}.wav").exists()

    # 请求保留工具结果列表，音频在原位置转为文字。
    from palbot.context.wire import build_input

    history = [
        {
            "type": "function_call_output",
            "call_id": "call_audio_1",
            "output": res,
        }
    ]
    blob_path = media_dir / 'blobs' / f'{digest}.wav'
    wire_input = build_input(history, media_store=store)
    assert wire_input == [{
        "type": "function_call_output",
        "call_id": "call_audio_1",
        "output": [
            res[0],
            {
                "type": "input_text",
                "text": f"[音频 sound.wav 未能自动转写，文件在 {blob_path}]",
            },
        ],
    }]


def test_read_file_security_remains_enforced(tmp_path: Path):
    """测试安全沙箱与敏感凭证防护不受影响。"""
    set_workspace(tmp_path)
    env_file = tmp_path / ".env"
    env_file.write_text("SECRET=123", encoding="utf-8")

    import pytest

    with pytest.raises(ToolPermissionError, match="禁止访问敏感凭证"):
        read_file(".env")
