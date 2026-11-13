"""多模态纯粹双篮子架构与 Codex 风格标签包络测试 (task-029)。

验证：
1. 强类型双篮子接口（attachments + text 物理隔离，零正则与零切词）；
2. 直发模型零工具调用（第 0 轮 wire input 直含 Base64 input_image）；
3. 多图标签机械锚定（Codex 规范 XML 标签包络顺序排在提问文本前）；
4. TUI 附件托盘交互与输入分流（拖入路径/快捷命令暂存、点击 ✕ 移除、提交后清空）。
"""

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PIL import Image

from palbot.agent import step
from palbot.media import (
    MediaStore,
    create_multimodal_message,
)
from palbot.tui import PalBotApp
from palbot.wire import to_wire


@pytest.fixture
def sample_png(tmp_path: Path) -> Path:
    img_path = tmp_path / "孟屯.png"
    img = Image.new("RGB", (64, 64), color=(255, 100, 50))
    img.save(img_path, format="PNG")
    return img_path


@pytest.fixture
def sample_png2(tmp_path: Path) -> Path:
    img_path = tmp_path / "风景 2026.png"
    img = Image.new("RGB", (32, 32), color=(50, 150, 250))
    img.save(img_path, format="PNG")
    return img_path


@pytest.fixture
def sample_wav(tmp_path: Path) -> Path:
    wav_path = tmp_path / "voice_sample.wav"
    wav_path.write_bytes(
        b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x44\xac\x00\x00"
    )
    return wav_path


def test_create_multimodal_message_dual_basket(
    sample_png: Path, sample_png2: Path, sample_wav: Path, tmp_path: Path
):
    """验证强类型双篮子接口（attachments + text）组装与 Codex 元数据标记。"""
    store = MediaStore(base_dir=tmp_path / "media")

    # 1. 显式多图双篮子
    msg = create_multimodal_message(
        "对比这两张图",
        attachments=[sample_png, sample_png2],
        media_store=store,
    )
    assert msg["role"] == "user"
    content = msg["content"]
    assert len(content) == 3

    # 图 1
    assert content[0]["type"] == "input_image"
    assert content[0]["label"] == "[Image #1]"
    assert content[0]["envelope"] is True
    assert content[0]["file_name"] == "孟屯.png"
    assert content[0]["file_path"] == str(sample_png.resolve())

    # 图 2
    assert content[1]["type"] == "input_image"
    assert content[1]["label"] == "[Image #2]"
    assert content[1]["envelope"] is True
    assert content[1]["file_name"] == "风景 2026.png"

    # 提问文本
    assert content[2] == {"type": "input_text", "text": "对比这两张图"}

    # 2. 显式音频双篮子
    msg_aud = create_multimodal_message(
        "听下这段录音",
        attachments=[sample_wav],
        media_store=store,
    )
    assert msg_aud["content"][0]["type"] == "input_audio"
    assert msg_aud["content"][0]["label"] == "[Audio #1]"
    assert msg_aud["content"][0]["envelope"] is True
    assert msg_aud["content"][1] == {"type": "input_text", "text": "听下这段录音"}

    # 3. 纯文本输入（无附件时原样返回）
    msg_text = create_multimodal_message("你好世界", media_store=store)
    assert msg_text == {"role": "user", "content": "你好世界"}


def test_wire_codex_envelope_and_recency_bias(
    sample_png: Path, sample_png2: Path, tmp_path: Path
):
    """验证发往 Responses API 时生成 Codex XML 标签包络且遵从注意力末尾偏置。"""
    store = MediaStore(base_dir=tmp_path / "media")

    user_item = create_multimodal_message(
        "详细对比两张图的差异",
        attachments=[sample_png, sample_png2],
        media_store=store,
    )

    wire_item = to_wire(user_item, media_store=store)
    content = wire_item["content"]

    # 2 张图，每张图生成 open_tag + input_image + close_tag = 3 项
    # 加上最后的 1 个提问文本项，共 7 项
    assert len(content) == 7

    # 第 1 张图的 Codex 三段式
    assert content[0]["type"] == "input_text"
    assert content[0]["text"] == f'<image name="[Image #1]" path="{sample_png.resolve()}">'
    assert content[1]["type"] == "input_image"
    assert content[1]["image_url"].startswith("data:image/png;base64,")
    assert content[2]["type"] == "input_text"
    assert content[2]["text"] == "</image>"

    # 第 2 张图的 Codex 三段式
    assert content[3]["type"] == "input_text"
    assert content[3]["text"] == f'<image name="[Image #2]" path="{sample_png2.resolve()}">'
    assert content[4]["type"] == "input_image"
    assert content[4]["image_url"].startswith("data:image/png;base64,")
    assert content[5]["type"] == "input_text"
    assert content[5]["text"] == "</image>"

    # 注意力末尾偏置：用户提问文本严格排在所有图像包络之后
    assert content[6] == {"type": "input_text", "text": "详细对比两张图的差异"}


def test_wire_audio_codex_envelope(sample_wav: Path, tmp_path: Path):
    """验证音频包络在 Responses API content 中的正确格式。"""
    store = MediaStore(base_dir=tmp_path / "media")

    user_item = create_multimodal_message(
        "分析声音",
        attachments=[sample_wav],
        media_store=store,
    )

    wire_item = to_wire(user_item, media_store=store)
    content = wire_item["content"]
    assert len(content) == 4

    assert content[0]["type"] == "input_text"
    assert content[0]["text"] == f'<audio name="[Audio #1]" path="{sample_wav.resolve()}">'
    assert content[1]["type"] == "input_audio"
    assert content[1]["format"] == "wav"
    assert isinstance(content[1]["data"], str)
    assert content[2]["type"] == "input_text"
    assert content[2]["text"] == "</audio>"
    assert content[3] == {"type": "input_text", "text": "分析声音"}


def test_step_direct_multimodal_zero_tool_call(sample_png: Path, shell_jobs):
    """验证携带附件调用 step 时，模型第 0 轮直读图片张量，不调用 read_file 工具。"""

    # 构造假 Stream 与假 Event
    class FakeEvent:
        def __init__(self, type_: str, **kwargs):
            self.type = type_
            for k, v in kwargs.items():
                setattr(self, k, v)

    done_msg = MagicMock()
    done_msg.type = "message"
    done_msg.role = "assistant"
    done_msg.model_dump.return_value = {
        "id": "msg_done",
        "type": "message",
        "role": "assistant",
        "content": [{"type": "output_text", "text": "这张图片是一张红色背景测试图。"}],
    }

    class FakeStream:
        def __iter__(self):
            # 直接返回模型解答，零 function_call
            yield FakeEvent(
                "response.output_item.added",
                output_index=0,
                item=done_msg,
            )
            yield FakeEvent(
                "response.content_part.added",
                output_index=0,
                content_index=0,
                part=MagicMock(type="output_text"),
            )
            yield FakeEvent(
                "response.output_text.delta",
                output_index=0,
                content_index=0,
                delta="这张图片是一张红色背景测试图。",
            )
            yield FakeEvent(
                "response.output_item.done",
                output_index=0,
                item=done_msg,
            )
            yield FakeEvent(
                "response.completed",
                response=MagicMock(
                    usage=MagicMock(
                        input_tokens=10,
                        input_tokens_details=MagicMock(cached_tokens=0),
                    )
                ),
            )

    sent_input_holder = []

    class FakeResponses:
        def create(self, **kwargs):
            sent_input_holder.append(kwargs.get("input", []))
            return FakeStream()

    fake_client = MagicMock()
    fake_client.responses = FakeResponses()

    history: list[dict] = []
    items_saved: list[dict] = []

    ans = step(
        client=fake_client,
        model="gpt-test",
        text="阅读一下这张图",
        history=history,
        on_item=items_saved.append,
        on_text=lambda t, p: None,
        on_delta=lambda d: None,
        cache_key="test-key",
        attachments=[sample_png],
        jobs=shell_jobs,
    )

    assert "红色背景测试图" in ans
    assert len(sent_input_holder) == 1
    api_input = sent_input_holder[0]

    # 验证发给 API 的 input 直含 input_image
    user_wire_msg = api_input[0]
    content = user_wire_msg["content"]
    assert any(b.get("type") == "input_image" for b in content)
    # 验证模型未调用 read_file 工具
    assert not any(item.get("type") == "function_call" for item in history)


def test_tui_attachment_tray_and_input_interception(
    sample_png: Path, sample_png2: Path, tmp_path: Path
):
    """测试 TUI 交互层：拖拽/快捷指令添加附件至 AttachmentTray，支持点击 ✕ 移除与提交重置。"""
    import asyncio

    async def _run():
        session_file = tmp_path / "session.jsonl"
        app = PalBotApp(
            client=None,
            model="test-model",
            history=[],
            session_path=session_file,
        )

        async with app.run_test() as pilot:
            inp = app.query_one("#prompt-input")

            # 1. 拖入单张图片路径直接按 Enter：进入附件篮子（托盘）
            inp.value = f"'{sample_png}'"
            await pilot.press("enter")
            await pilot.pause()

            # 验证附件已加入 pending_attachments，输入框重置
            assert inp.value == ""
            assert app.pending_attachments == [sample_png]

            # 验证托盘已显示，且胶囊卡片挂载成功
            tray = app.query_one("#attachment-tray")
            assert tray.styles.display == "block"
            pills = tray.query(".attachment-pill")
            assert len(pills) == 1
            assert "孟屯.png" in str(pills[0].label)

            # 2. 点击 ✕ 按钮移除该附件
            pills[0].press()
            await pilot.pause()

            assert app.pending_attachments == []
            assert tray.styles.display == "none"

            # 3. 通过 /image 命令添加附件
            inp.value = f"/image {sample_png}"
            await pilot.press("enter")
            await pilot.pause()
            assert app.pending_attachments == [sample_png]

            # 4. 再次拖入第二张图片
            inp.value = f"'{sample_png2}'"
            await pilot.press("enter")
            await pilot.pause()
            assert len(app.pending_attachments) == 2

            # 5. 用户输入提问文本并按 Enter 提交
            inp.value = "请分析这两张图"
            await pilot.press("enter")
            await pilot.pause()

            # 提交后待发附件已清空，托盘恢复隐藏
            assert app.pending_attachments == []
            assert tray.styles.display == "none"
            # 会话历史中已成功记录组装后的多模态消息
            assert len(app.history) == 1
            last_item = app.history[0]
            assert last_item["role"] == "user"
            assert len(last_item["content"]) == 3
            assert last_item["content"][0]["type"] == "input_image"
            assert last_item["content"][1]["type"] == "input_image"
            assert last_item["content"][2] == {"type": "input_text", "text": "请分析这两张图"}

    asyncio.run(_run())


def test_unsupported_attachment_format_raises_error(tmp_path: Path):
    """验证传入非图片/非音频媒体附件时，系统明确报错拒绝，绝不静默吞掉。"""
    store = MediaStore(base_dir=tmp_path / "media")
    bad_file = tmp_path / "document.pdf"
    bad_file.write_bytes(b"%PDF-1.4 dummy binary")

    with pytest.raises(ValueError, match="不支持的媒体附件格式"):
        create_multimodal_message("看下这个文件", attachments=[bad_file], media_store=store)


def test_tui_escaped_spaces_and_multi_file_drag(
    sample_png: Path, sample_png2: Path, tmp_path: Path
):
    """验证 macOS Terminal 拖拽转义空格路径与多文件同时拖入的处理能力。"""
    import asyncio

    async def _run():
        session_file = tmp_path / "session_drag.jsonl"
        app = PalBotApp(
            client=None,
            model="test-model",
            history=[],
            session_path=session_file,
        )

        async with app.run_test() as pilot:
            inp = app.query_one("#prompt-input")

            # 1. 模拟 macOS 拖拽含空格文件名（Terminal 自动转义为 \ ）
            escaped_path_str = str(sample_png2).replace(" ", r"\ ")
            inp.value = escaped_path_str
            await pilot.press("enter")
            await pilot.pause()

            assert app.pending_attachments == [sample_png2]
            app.pending_attachments.clear()
            app._refresh_attachment_tray()
            await pilot.pause()

            # 2. 模拟从 Finder 一次性选中多张图片拖入
            inp.value = f"'{sample_png}' '{sample_png2}'"
            await pilot.press("enter")
            await pilot.pause()

            assert len(app.pending_attachments) == 2
            assert app.pending_attachments[0] == sample_png
            assert app.pending_attachments[1] == sample_png2

    asyncio.run(_run())
