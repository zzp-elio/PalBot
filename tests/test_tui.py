"""测试 PalBot Textual 现代双视口 TUI。

验证：
1. 三段式布局挂载与历史记录平铺自举；
2. 思考槽位与正文槽位物理隔离与多槽并发渲染；
3. 忙碌期间插话安全入队与界面 [已排队插话] 即时反馈；
4. Ctrl+C 中断与状态栏动态流转；
5. __main__.py 的双模入口调度。
"""

import asyncio
import json
import shlex
import sys
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage
from PIL import Image
from textual.containers import VerticalScroll
from textual.widgets import Button, Input, Label

import palbot.__main__
from palbot.channels.tui import (
    AssistantMessageCard,
    CacheStatsCard,
    HistoryInput,
    InterjectionCard,
    PalBotApp,
    ReasoningCard,
    SystemNoticeCard,
    ToolCallCard,
    UserMessageCard,
)
from palbot.context.session import load_history
from palbot.core.turn_control import TurnControl
from palbot.input import QueuedInput
from palbot.tooling.tools import TOOL_HANDLERS


@pytest.mark.parametrize("prefix", ["", "/image "])
def test_tui_attachment_names_are_literal_in_tray_and_status(tmp_path, prefix):
    filenames = ("shot['a=1&b'].png", "x[red].png", "a[b].png")
    for filename in filenames:
        (tmp_path / filename).write_bytes(b"test attachment")

    async def _run():
        app = PalBotApp(session_path=tmp_path / "session.jsonl")
        async with app.run_test() as pilot:
            for filename in filenames:
                app.query_one("#prompt-input", Input).value = f"{prefix}{tmp_path / filename}"
                await pilot.press("enter")
                assert filename in str(app.query_one("#status-bar", Label).render())
                buttons = app.query(".attachment-pill").results(Button)
                assert any(filename in str(button.render()) for button in buttons)
            assert app.pending_attachments == [tmp_path / name for name in filenames]

    asyncio.run(_run())


def test_tui_header_renders_model_and_session_path_literally(tmp_path):
    session_path = tmp_path / "a[b=c&d]" / "main.jsonl"

    async def _run():
        app = PalBotApp(model="gpt[beta]", session_path=session_path)
        async with app.run_test():
            header = str(app.query_one("#header-title", Label).render())
            assert "gpt[beta]" in header
            assert str(session_path) in header

    asyncio.run(_run())


def test_tui_renders_external_card_text_literally(tmp_path, monkeypatch):
    monkeypatch.setattr("palbot.tooling.tools._SANDBOX_TERMINAL", False)
    payload = (
        "['https://example.invalid?query=MemoryQA&rows=10',"
        "'https://example.invalid?search=MemoryQA&per-page=10']"
        r" [bold]普通文本[/bold] [/] [link=x] [ ] \["
    )

    async def _run():
        app = PalBotApp(session_path=tmp_path / "session.jsonl")
        async with app.run_test() as pilot:
            cards = (
                ToolCallCard("[red]run_shell[/red]", payload),
                ToolCallCard("执行结果", "", payload),
                InterjectionCard(payload),
                SystemNoticeCard(payload),
            )
            scroll = app.query_one(VerticalScroll)
            await scroll.mount(*cards, CacheStatsCard(5, 10))
            await pilot.pause()
            for card in cards:
                assert payload in str(card.render())
            assert "[red]run_shell[/red]" in str(cards[0].render())
            assert "[已排队插话]" in str(cards[2].render())
            assert "[提示词缓存]" in str(app.query_one(CacheStatsCard).render())

            for command, expected in (("/sandbox on", "开启 (ON)"), ("/sandbox off", "关闭 (OFF)")):
                app.query_one("#prompt-input", Input).value = command
                await pilot.press("enter")
                assert expected in str(app.query(SystemNoticeCard).last().render())

    asyncio.run(_run())


def test_tui_shows_dotenv_names_but_not_values(tmp_path, monkeypatch):
    monkeypatch.setenv("PALBOT_TUI_VALUE", "fake-tui-token-123")

    async def _run():
        app = PalBotApp(
            session_path=tmp_path / "session.jsonl",
            dotenv_data={"PALBOT_TUI_VALUE": "fake-tui-token-123"},
        )
        async with app.run_test():
            notice = str(app.query_one(SystemNoticeCard).render())
            assert "PALBOT_TUI_VALUE" in notice
            assert "fake-tui-token-123" not in notice

    asyncio.run(_run())


def test_tui_passes_sandbox_paths_and_session_to_real_shell(tmp_path, monkeypatch):
    from palbot.tooling.sandbox import is_seatbelt_available

    if not is_seatbelt_available():
        pytest.skip("需要 macOS 的 sandbox-exec")

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    readonly = tmp_path / "toolchain"
    readonly.mkdir()
    (readonly / "data.txt").write_text("FAKE_TOOL_DATA")
    session = workspace / "private-session" / "main.jsonl"
    session.parent.mkdir()
    monkeypatch.setattr("palbot.tooling.tools._WORKSPACE", workspace)
    monkeypatch.setattr("palbot.tooling.tools._PERMISSION_MODE", "turbo")
    monkeypatch.setattr("palbot.tooling.tools._SANDBOX_TERMINAL", True)

    command = f"cat {shlex.quote(str(readonly / 'data.txt'))}; cat {shlex.quote(str(session))}"
    call = ResponseFunctionToolCall(
        type="function_call", call_id="sandbox-tui", name="run_shell",
        arguments=json.dumps({"command": command}),
    )
    answer = ResponseOutputMessage(
        id="sandbox-tui-answer", type="message", role="assistant", status="completed",
        content=[{"type": "output_text", "text": "完成", "annotations": []}],
    )

    class Client:
        def __init__(self):
            self.responses = self
            self.count = 0

        def create(self, **kwargs):
            self.count += 1
            item = call if self.count == 1 else answer
            return iter([
                SimpleNamespace(type="response.output_item.done", item=item),
                SimpleNamespace(type="response.completed"),
            ])

    async def _run():
        app = PalBotApp(
            client=Client(), session_path=session, sandbox_read_paths=(str(readonly),),
        )
        async with app.run_test() as pilot:
            app.query_one("#prompt-input", Input).value = "请执行验证"
            await pilot.press("enter")
            for _ in range(500):
                if app.runtime.client.count == 2 and not app.is_busy:
                    break
                await asyncio.sleep(0.01)
            assert app.runtime.client.count == 2 and not app.is_busy
            output = next(
                item["output"] for item in app.runtime.history
                if item.get("type") == "function_call_output"
            )
            assert "FAKE_TOOL_DATA" in output
            assert "Operation not permitted" in output
            assert len(app.query(ToolCallCard)) == 2
            assert session.exists()

    asyncio.run(_run())


def test_tui_app_mounts_components_and_history(tmp_path):
    async def _run():
        session_file = tmp_path / "test_session.jsonl"
        fake_history = [
            {"role": "user", "content": "你好 PalBot"},
            {"role": "assistant", "content": "你好！我是你的常驻秘书。"},
            {"type": "function_call", "name": "read_file", "arguments": '{"path": "a.txt"}'},
            {"type": "function_call_output", "output": "file content here"},
        ]

        app = PalBotApp(
            client=None,
            model="gpt-4o",
            history=fake_history,
            session_path=session_file,
        )

        async with app.run_test():
            # 1. 验证顶部 Header 与元数据
            title_text = str(app.query_one("#header-title", Label).render())
            assert "PalBot" in title_text
            assert "gpt-4o" in title_text
            assert "◢███" in title_text

            # 2. 验证中间滚动区加载了历史卡片
            scroll = app.query_one("#chat-scroll", VerticalScroll)
            cards = list(scroll.children)
            assert len(cards) == 4
            assert isinstance(cards[0], UserMessageCard)
            assert "你好 PalBot" in str(cards[0].render())
            assert isinstance(cards[1], AssistantMessageCard)
            assert "常驻秘书" in cards[1].text_buffer
            assert isinstance(cards[2], ToolCallCard)
            assert "read_file" in str(cards[2].render())
            assert isinstance(cards[3], ToolCallCard)
            assert "file content here" in str(cards[3].render())

            # 3. 验证底部常驻 Composer 聚焦
            inp = app.query_one("#prompt-input", Input)
            assert inp.has_focus

            # 4. 验证底部状态栏
            status = app.query_one("#status-bar", Label)
            assert "就绪" in str(status.render())

    asyncio.run(_run())


def test_tui_app_multi_slot_concurrent_rendering(tmp_path):
    """验证核心特性：思考槽位与正文槽位物理隔离，支持并发独立增量刷新。"""

    async def _run():
        app = PalBotApp(client=None, model="gpt-4o", session_path=tmp_path / "session.jsonl")

        async with app.run_test():
            scroll = app.query_one("#chat-scroll", VerticalScroll)

            # 1. 模拟思考流到达（槽位 0）
            app._handle_reasoning_delta("分析用户需求中...")
            assert app._current_reasoning_card is not None
            assert isinstance(app._current_reasoning_card, ReasoningCard)
            assert "分析用户需求中..." in str(app._current_reasoning_card.render())

            # 2. 模拟正文流同时交叉到达（槽位 1）
            app._handle_text_delta("第一部分：方案设计")
            assert app._current_assistant_card is not None
            assert "PalBot" in str(app._current_assistant_card.render())
            assert "☁️" in str(app._current_assistant_card.render())
            assert "第一部分：方案设计" in str(app._current_assistant_card.render())

            # 3. 验证两者作为独立组件同时挂载在视口中（各占其位，互不冲突）
            assert app._current_reasoning_card in scroll.children
            assert app._current_assistant_card in scroll.children
            assert len(scroll.children) == 2

            # 4. 继续并发追加各自增量
            app._handle_reasoning_delta("考虑边界条件。")
            app._handle_text_delta("\n第二部分：实施步骤")
            assert "考虑边界条件" in str(app._current_reasoning_card.render())
            assert "第二部分：实施步骤" in str(app._current_assistant_card.render())

            # 5. 各自收口（卡片密封封板，句柄指针解绑置空）
            rcard = app._current_reasoning_card
            acard = app._current_assistant_card
            app._handle_reasoning_done()
            app._handle_text_done("最终方案文本", phase="final_answer")
            assert app._current_reasoning_card is None
            assert app._current_assistant_card is None
            assert "思考完成" in str(rcard.render())
            assert acard._completed is True

    asyncio.run(_run())


def test_tui_app_busy_interjection_handling(tmp_path, monkeypatch):
    """验证核心交互：忙碌期间打字提交，界面即时显示 [已排队插话]，并安全存入后台队列。"""

    async def _run():
        app = PalBotApp(client=None, model="gpt-4o", session_path=tmp_path / "session.jsonl")

        monkeypatch.setattr(app.runtime, "start", lambda view: None)
        async with app.run_test() as pilot:
            scroll = app.query_one("#chat-scroll", VerticalScroll)
            inp = app.query_one("#prompt-input", Input)

            # 模拟 Agent 正忙碌在上一回合
            app.runtime._control = TurnControl()

            inp.value = "插话：不要写循环"
            await pilot.press("enter")

            # 验证输入框被清空
            assert inp.value == ""

            # 验证队列中安全捕获插话
            assert app.runtime._input.get_nowait()[0] == QueuedInput("插话：不要写循环")

            # 验证视口中立即呈现插话反馈卡片
            assert len(scroll.children) == 1
            interjection = scroll.children[0]
            assert isinstance(interjection, InterjectionCard)
            assert "不要写循环" in str(interjection.render())

    asyncio.run(_run())


@pytest.mark.parametrize("command", ["/mode", "/permission", "/permissions"])
def test_tui_only_mode_shows_permission_status(tmp_path, monkeypatch, command):
    monkeypatch.setattr("palbot.media.store.DEFAULT_MEDIA_DIR", tmp_path / "media")
    monkeypatch.setattr("palbot.runtime.Runtime._turn", lambda *_: None)

    async def drive():
        app = PalBotApp(client=None, session_path=tmp_path / "session.jsonl")
        async with app.run_test() as pilot:
            app.query_one("#prompt-input", Input).value = command
            await pilot.press("enter")
            if command == "/mode":
                assert "当前审批模式" in str(app.query_one(SystemNoticeCard).render())
                assert not app.runtime.history
            else:
                assert not app.query(SystemNoticeCard)
                (item,) = app.runtime.history
                assert item["role"] == "user" and item["content"] == command

    asyncio.run(drive())


@pytest.mark.parametrize("after_tool", [True, False])
@pytest.mark.parametrize("prompt", ["请看图片", ""])
def test_tui_busy_interjection_sends_attachment(tmp_path, monkeypatch, caplog, after_tool, prompt):
    photo = tmp_path / "photo.png"
    Image.new("RGB", (8, 8), "blue").save(photo)
    monkeypatch.setattr("palbot.media.store.DEFAULT_MEDIA_DIR", tmp_path / "media")
    monkeypatch.setitem(TOOL_HANDLERS, "read_file", lambda path: "测试工具结果")
    ready = threading.Event()
    released = threading.Event()
    tool = ResponseFunctionToolCall(
        type="function_call", call_id="interjection-read", name="read_file",
        arguments='{"path":"note.txt"}',
    )
    answer = ResponseOutputMessage(
        id="interjection-answer", type="message", role="assistant", status="completed",
        content=[{"type": "output_text", "text": "收到", "annotations": []}],
    )

    class Client:
        def __init__(self):
            self.responses = self
            self.calls = []

        def create(self, **kwargs):
            self.calls.append(kwargs)
            first = len(self.calls) == 1

            def stream():
                if first:
                    ready.set()
                    if not released.wait(5):
                        raise TimeoutError("插话未发送")
                item = tool if first and after_tool else answer
                yield SimpleNamespace(type="response.output_item.done", item=item)
                yield SimpleNamespace(type="response.completed")

            return stream()

    async def drive():
        client = Client()
        session = tmp_path / "session.jsonl"
        app = PalBotApp(client=client, session_path=session)
        async with app.run_test() as pilot:
            try:
                inp = app.query_one("#prompt-input", Input)
                inp.value = "开始"
                await pilot.press("enter")
                for _ in range(200):
                    if ready.is_set():
                        break
                    await asyncio.sleep(0.01)
                assert ready.is_set()

                inp.value = str(photo)
                await pilot.press("enter")
                assert app.pending_attachments == [photo]
                inp.value = prompt
                await pilot.press("enter")
                assert app.pending_attachments == []
                assert "photo.png" in str(app.query_one(InterjectionCard).render())

                released.set()
                for _ in range(200):
                    if len(client.calls) == 2 and not app.is_busy:
                        break
                    await asyncio.sleep(0.01)
                assert len(client.calls) == 2 and not app.is_busy
                wire = client.calls[1]["input"]
                tool_output_sent = any(item.get("type") == "function_call_output" for item in wire)
                assert tool_output_sent == after_tool
                content = [item for item in wire if item.get("role") == "user"][-1]["content"]
                image = next(block for block in content if block["type"] == "input_image")
                assert image["image_url"].startswith("data:image/png;base64,")
                assert any(block.get("text") == prompt for block in content) == bool(prompt)
                saved = [item for item in load_history(session) if item.get("role") == "user"][-1]
                assert saved["content"][0]["file_name"] == "photo.png"
                assert "input.attachment_dropped" not in caplog.text
            finally:
                released.set()

    asyncio.run(drive())


def test_tui_app_ctrl_c_interrupt_handling(tmp_path):
    """停止请求发出后仍保持忙碌，直到 worker 退出。"""

    async def _run():
        app = PalBotApp(client=None, model="gpt-4o", session_path=tmp_path / "session.jsonl")

        async with app.run_test():
            app.runtime._control = TurnControl()
            app.action_interrupt_or_quit()

            assert app.is_busy is True
            assert app.runtime.stopping
            assert app.runtime._control.cancelled
            status = app.query_one("#status-bar", Label)
            assert "正在停止" in str(status.render())

    asyncio.run(_run())


def test_main_routing_behavior(monkeypatch):
    """验证 __main__.py 的双模入口调度逻辑。"""
    # 1. 传入 --cli 参数时调用 cli_main
    mock_cli = MagicMock()
    mock_tui = MagicMock()
    monkeypatch.setattr("palbot.channels.cli.main", mock_cli)
    monkeypatch.setattr("palbot.channels.tui.main", mock_tui)
    monkeypatch.setattr(sys, "argv", ["palbot", "--cli"])
    palbot.__main__.main()
    mock_cli.assert_called_once()
    mock_tui.assert_not_called()

    # 2. 非交互终端（管道输入）时降级调用 cli_main
    mock_cli.reset_mock()
    mock_tui.reset_mock()
    monkeypatch.setattr(sys, "argv", ["palbot"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    palbot.__main__.main()
    mock_cli.assert_called_once()
    mock_tui.assert_not_called()

    # 3. 正常交互终端且无 --cli 时调用 tui_main
    mock_cli.reset_mock()
    mock_tui.reset_mock()
    monkeypatch.setattr(sys, "argv", ["palbot"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    palbot.__main__.main()
    mock_cli.assert_not_called()
    mock_tui.assert_called_once()


def test_tui_app_displays_cache_usage_in_status_and_scroll(tmp_path):
    """验证 TUI 收到用量数据时，状态栏与视口均正确展示缓存命中与比例。"""

    async def _run():
        app = PalBotApp(client=None, model="gpt-4o", session_path=tmp_path / "session.jsonl")

        async with app.run_test():
            scroll = app.query_one("#chat-scroll", VerticalScroll)

            # 模拟收到用量：命中 80 / 总计 100
            app._handle_usage(80, 100)

            # 验证视口挂载了 CacheStatsCard
            cards = list(scroll.children)
            assert len(cards) == 1
            assert isinstance(cards[0], CacheStatsCard)
            assert "80/100 tokens (80.0%)" in str(cards[0].render())

            # 验证状态栏实时更新
            status = app.query_one("#status-bar", Label)
            assert "缓存: 80/100 tokens (80.0%)" in str(status.render())

    asyncio.run(_run())


def test_tui_app_input_history_navigation(tmp_path):
    """验证输入框历史回溯：Up/Down 键回放历史命令，并支持草稿保护。"""

    async def _run():
        fake_history = [
            {"role": "user", "content": "命令一：查看仓库"},
            {"role": "assistant", "content": "好的"},
            {"role": "user", "content": "命令二：运行测试"},
        ]
        app = PalBotApp(
            client=None,
            model="gpt-4o",
            history=fake_history,
            session_path=tmp_path / "session.jsonl",
        )

        async with app.run_test() as pilot:
            inp = app.query_one("#prompt-input", HistoryInput)
            assert inp.history == ["命令一：查看仓库", "命令二：运行测试"]

            # 1. 在空输入框下按 Up：回放最近一条命令
            await pilot.press("up")
            assert inp.value == "命令二：运行测试"

            # 2. 再次按 Up：回放上一条历史命令
            await pilot.press("up")
            assert inp.value == "命令一：查看仓库"

            # 3. 已经到顶，再次按 Up 保持第一条命令不变
            await pilot.press("up")
            assert inp.value == "命令一：查看仓库"

            # 4. 按 Down：前进到下一条
            await pilot.press("down")
            assert inp.value == "命令二：运行测试"

            # 5. 再次按 Down：返回原先的空草稿
            await pilot.press("down")
            assert inp.value == ""

            # 6. 用户输入临时草稿后按 Up，再按 Down，草稿完整恢复
            inp.value = "我正在写的一半草稿"
            await pilot.press("up")
            assert inp.value == "命令二：运行测试"
            await pilot.press("down")
            assert inp.value == "我正在写的一半草稿"

    asyncio.run(_run())


def test_tui_app_mounts_structured_content_and_reasoning_history(tmp_path):
    """验证对齐 OpenAI Responses API 结构化列表格式：历史助手回复与推理不退化为省略号。"""

    async def _run():
        structured_history = [
            {
                "role": "user",
                "content": [{"type": "input_text", "text": "结构化提问"}],
            },
            {
                "type": "reasoning",
                "summary": [{"type": "summary_text", "text": "模型先进行了详细推演"}],
            },
            {
                "role": "assistant",
                "content": [{"type": "output_text", "text": "这是结构化完整的助手回复"}],
            },
        ]
        app = PalBotApp(
            client=None,
            model="gpt-4o",
            history=structured_history,
            session_path=tmp_path / "session.jsonl",
        )

        async with app.run_test():
            scroll = app.query_one("#chat-scroll", VerticalScroll)
            cards = list(scroll.children)
            assert len(cards) == 3

            # 1. 验证用户卡片还原
            assert isinstance(cards[0], UserMessageCard)
            assert "结构化提问" in str(cards[0].render())

            # 2. 验证思考卡片还原：默认不折叠显示完整推演，点击后可收起为紧凑摘要
            assert isinstance(cards[1], ReasoningCard)
            assert cards[1].text_buffer == "模型先进行了详细推演"
            assert "思考完成" in str(cards[1].render())
            assert "▼ 点击收起思考" in str(cards[1].render())
            assert "模型先进行了详细推演" in str(cards[1].render())
            cards[1].on_click()
            assert "▶ 点击展开思考" in str(cards[1].render())
            assert "模型先进行了详细推演" not in str(cards[1].render())

            # 3. 验证助手卡片还原，绝非省略号
            assert isinstance(cards[2], AssistantMessageCard)
            assert cards[2].text_buffer == "这是结构化完整的助手回复"
            assert "..." not in cards[2].text_buffer

    asyncio.run(_run())


def test_tui_markup_safety_and_no_tag_stripping(tmp_path):
    """验证 task-030 核心修复：富文本防穿透，方括号代码类型与未配对斜杠绝对不崩溃且不被吞字。"""

    async def _run():
        app = PalBotApp(client=None, model="gpt-4o", session_path=tmp_path / "session.jsonl")

        async with app.run_test():
            # 1. 验证思考过程流式吐出代码与路径（包含 list[int] 与 [/tmp/test]）
            nasty_reasoning = (
                "推导函数签名: def process(arr: list[int]) -> int: return arr[0] "
                "位于 [/tmp/test] 路径下"
            )
            app._handle_reasoning_delta(nasty_reasoning)
            assert app._current_reasoning_card is not None
            # 验证不崩溃，且方括号内的内容完整可见
            rendered_reasoning = str(app._current_reasoning_card.render())
            assert "list[int]" in rendered_reasoning
            assert "arr[0]" in rendered_reasoning
            assert "[/tmp/test]" in rendered_reasoning

            # 思考完成并收口：默认不折叠，内容依然完整可见
            rcard = app._current_reasoning_card
            app._handle_reasoning_done()
            assert app._current_reasoning_card is None
            assert "list[int]" in str(rcard.render())
            assert "▼ 点击收起思考" in str(rcard.render())
            rcard.on_click()  # 点击收起
            assert "▶ 点击展开思考" in str(rcard.render())

            # 2. 验证正文流式输出代码与方括号链接（包含 [0, 1] 区间与 [Google](url)）
            nasty_text = (
                "区间是 [0, 1]，参考链接 [Google](https://google.com)，"
                "路径 [/usr/local/bin]"
            )
            app._handle_text_delta(nasty_text)
            assert app._current_assistant_card is not None
            rendered_text = str(app._current_assistant_card.render())
            assert "[0, 1]" in rendered_text
            assert "[Google]" in rendered_text
            assert "[/usr/local/bin]" in rendered_text

            # 正文完成并收口
            app._handle_text_done(nasty_text, phase="final_answer")
            assert app._current_assistant_card is None

    asyncio.run(_run())


def test_tui_multi_round_tool_call_timeline_and_card_sealing(tmp_path):
    """验证 task-030 核心修复：完流执行架构下的卡片生命周期密封与时序保序。

    时序流程：
    Round 1: 思考1 -> 过渡说明(commentary) -> 调工具(read_file) -> 工具执行结果
    Round 2: 思考2 -> 最终回答(final_answer)
    验收要求：
    1. commentary 与 final_answer 必须是两个物理独立的 AssistantMessageCard 实例；
    2. final_answer 必须严格挂载在工具结果下方，绝不能向上追加到 commentary 中；
    3. 思考1 与 思考2 必须是两个独立的卡片实例，思考2 位于工具下方。
    """

    async def _run():
        app = PalBotApp(client=None, model="gpt-4o", session_path=tmp_path / "session.jsonl")

        async with app.run_test():
            scroll = app.query_one("#chat-scroll", VerticalScroll)

            # --- Round 1 ---
            # 1. 思考 1
            app._handle_reasoning_delta("Round 1 思考：我需要先读取配置。")
            card_r1 = app._current_reasoning_card
            app._handle_reasoning_done()
            assert app._current_reasoning_card is None  # 验证密封解绑

            # 2. 过渡说明 (commentary)
            app._handle_text_delta("好的，我来帮你读取配置文件 config.json...")
            card_t1 = app._current_assistant_card
            app._handle_text_done("好的，我来帮你读取配置文件 config.json...", phase="commentary")
            assert app._current_assistant_card is None  # 验证密封解绑

            # 3. 工具调用与工具结果
            app._mount_tool_call("read_file", '{"path": "config.json"}')
            app._mount_tool_result('{"env": "production", "debug": false}')

            # --- Round 2 ---
            # 4. 思考 2
            app._handle_reasoning_delta("Round 2 思考：配置已读取完毕，现在组织最终答复。")
            card_r2 = app._current_reasoning_card
            assert card_r2 is not card_r1  # 验证是全新的思考卡片！
            app._handle_reasoning_done()
            assert app._current_reasoning_card is None

            # 5. 最终回答
            app._handle_text_delta("配置读取成功，当前环境为 production。")
            card_t2 = app._current_assistant_card
            assert card_t2 is not card_t1  # 验证是全新的助手正文卡片！
            app._handle_text_done("配置读取成功，当前环境为 production。", phase="final_answer")
            assert app._current_assistant_card is None

            # --- 验证视口中子组件的完整时序与物理顺序 ---
            children = list(scroll.children)
            assert len(children) == 6
            assert children[0] is card_r1  # 思考 1
            assert children[1] is card_t1  # 过渡说明 1
            assert isinstance(children[2], ToolCallCard)  # 工具调用
            assert "read_file" in str(children[2].render())
            assert isinstance(children[3], ToolCallCard)  # 工具结果
            assert "production" in str(children[3].render())
            assert children[4] is card_r2  # 思考 2（必须位于工具结果之后）
            assert children[5] is card_t2  # 最终答复（必须位于最后，严禁窜入 children[1]）

            # 验证 card_t1 的文本没有被篡改追加
            assert card_t1.text_buffer == "好的，我来帮你读取配置文件 config.json..."
            assert "配置读取成功" not in card_t1.text_buffer
            assert card_t2.text_buffer == "配置读取成功，当前环境为 production。"

    asyncio.run(_run())


def test_tui_stick_to_bottom_scroll_policy(tmp_path):
    """验证智能视口跟随：在底部时自动跟随，上滑时不粗暴抢占滚动条。"""

    async def _run():
        app = PalBotApp(client=None, model="gpt-4o", session_path=tmp_path / "session.jsonl")

        async with app.run_test():
            # 填充历史条目建立视口
            for i in range(15):
                app._mount_notice(f"历史流水记录 {i}")

            # 触发智能滚动跟随
            app._stick_to_bottom()
            # 验证在末尾调用时无异常发生
            app._handle_text_delta("新消息流式增量")
            assert app._current_assistant_card is not None

    asyncio.run(_run())


def test_tui_restores_refusal_from_saved_session(tmp_path):
    from palbot.context.session import append_items, load_history

    async def _run():
        session_file = tmp_path / "session.jsonl"
        refusal = {
            "type": "message", "role": "assistant", "status": "completed",
            "content": [{"type": "refusal", "refusal": "抱歉，不能帮你做这件事。"}],
        }
        append_items(session_file, [refusal])
        restored = load_history(session_file)
        app = PalBotApp(client=None, model="fake", history=restored, session_path=session_file)

        async with app.run_test():
            cards = list(app.query_one("#chat-scroll", VerticalScroll).children)
            assert len(cards) == 1
            assert isinstance(cards[0], AssistantMessageCard)
            assert cards[0].text_buffer == "（模型拒绝回答）抱歉，不能帮你做这件事。"
            assert restored == [refusal]

    asyncio.run(_run())


def test_tui_displays_escaped_stream_failure_details(tmp_path, monkeypatch):
    from palbot.core.agent import StreamFailedError

    def fail_turn(*args, **kwargs):
        raise StreamFailedError("failed", "rate_limit_exceeded", "[red]请求太频繁[/red]")

    monkeypatch.setattr("palbot.runtime.agent_loop", fail_turn)

    async def _run():
        app = PalBotApp(client=object(), model="fake", session_path=tmp_path / "session.jsonl")
        async with app.run_test():
            app.runtime.submit("开始", app.turn_view)
            for _ in range(100):
                if app.query(SystemNoticeCard):
                    break
                await asyncio.sleep(0.01)
            notices = list(app.query(SystemNoticeCard))
            assert len(notices) == 1
            notice = str(notices[0].render())
            assert "rate_limit_exceeded" in notice
            assert "[red]请求太频繁[/red]" in notice

    asyncio.run(_run())


def test_tui_restores_interrupted_refusal_after_restart(tmp_path):
    from types import SimpleNamespace

    from palbot.context.session import append_items, load_history
    from palbot.core.stream import TurnAssembler

    async def _run():
        assembler = TurnAssembler(on_delta=lambda delta: None, on_text=lambda text, phase: None)
        assembler.feed(SimpleNamespace(type="response.refusal.delta", output_index=0, delta="抱歉"))
        session_file = tmp_path / "session.jsonl"
        append_items(session_file, assembler.settle_interrupt())
        app = PalBotApp(
            client=None,
            model="fake",
            history=load_history(session_file),
            session_path=session_file,
        )
        async with app.run_test():
            cards = list(app.query(AssistantMessageCard))
            assert len(cards) == 1
            assert cards[0].text_buffer == "（模型拒绝回答）抱歉"

    asyncio.run(_run())


def test_tui_waits_for_worker_before_starting_queued_message(tmp_path, monkeypatch):
    import palbot.runtime

    ready = threading.Event()
    released = threading.Event()
    close_requested = threading.Event()
    running = 0
    max_running = 0
    run_lock = threading.Lock()
    real_agent_loop = palbot.runtime.agent_loop

    def observed_loop(*args, **kwargs):
        nonlocal running, max_running
        with run_lock:
            running += 1
            max_running = max(max_running, running)
        try:
            return real_agent_loop(*args, **kwargs)
        finally:
            with run_lock:
                running -= 1

    monkeypatch.setattr(palbot.runtime, "agent_loop", observed_loop)

    class SlowStream:
        def __iter__(self):
            yield SimpleNamespace(type="response.output_text.delta", delta="回答一半")
            ready.set()
            released.wait(5)
            yield SimpleNamespace(type="response.output_text.delta", delta="不应出现")

        def close(self):
            close_requested.set()

    class Client:
        def __init__(self):
            self.responses = self
            self.calls = []

        def create(self, **kwargs):
            self.calls.append(kwargs)
            if len(self.calls) == 1:
                return SlowStream()
            message = ResponseOutputMessage(
                id="msg_next", type="message", role="assistant", status="completed",
                content=[{"type": "output_text", "text": "下一条完成", "annotations": []}],
            )
            return iter([
                SimpleNamespace(type="response.output_item.done", item=message),
                SimpleNamespace(type="response.completed"),
            ])

    async def _run():
        client = Client()
        app = PalBotApp(client=client, session_path=tmp_path / "session.jsonl")
        try:
            async with app.run_test() as pilot:
                inp = app.query_one("#prompt-input", Input)
                inp.value = "第一条"
                await pilot.press("enter")
                for _ in range(100):
                    if ready.is_set():
                        break
                    await asyncio.sleep(0.01)
                assert ready.is_set()

                await pilot.press("ctrl+c")
                assert close_requested.is_set()
                assert app.runtime.stopping
                inp.value = "下一条"
                await pilot.press("enter")
                assert len(client.calls) == 1
                assert app.runtime.stopping
                assert "正在停止" in str(app.query_one("#status-bar", Label).render())

                released.set()
                for _ in range(200):
                    if len(client.calls) == 2 and not app.is_busy:
                        break
                    await asyncio.sleep(0.01)
                assert len(client.calls) == 2
                assert not app.is_busy
                assert max_running == 1
                assert [item.get("role") for item in app.runtime.history[:3]] == [
                    "user", "assistant", "user",
                ]
                assert app.runtime.history[1]["content"] == "回答一半"
                assert app.runtime.history[1]["interrupted"] is True
                assert app.runtime.history[2]["content"] == "下一条"
        finally:
            released.set()

    asyncio.run(_run())


def test_tui_exit_waits_for_current_turn(tmp_path, monkeypatch):
    started = threading.Event()
    release = threading.Event()
    exit_called = threading.Event()

    def wait_for_release(*args, **kwargs):
        started.set()
        release.wait(5)
        item = {"role": "assistant", "content": "正常完成"}
        args[2].append(item)
        args[3](item)

    monkeypatch.setattr("palbot.runtime.agent_loop", wait_for_release)

    async def _run():
        app = PalBotApp(client=object(), session_path=tmp_path / "session.jsonl")
        try:
            async with app.run_test() as pilot:
                monkeypatch.setattr(app, "exit", lambda *args, **kwargs: exit_called.set())
                inp = app.query_one("#prompt-input", Input)
                inp.value = "开始"
                await pilot.press("enter")
                for _ in range(100):
                    if started.is_set():
                        break
                    await asyncio.sleep(0.01)
                assert started.is_set()
                inp.value = "/exit"
                await pilot.press("enter")
                assert app.runtime._after_turn is not None
                assert app.is_busy
                assert not exit_called.is_set()
                release.set()
                for _ in range(100):
                    if exit_called.is_set():
                        break
                    await asyncio.sleep(0.01)
                assert exit_called.is_set()
                from palbot.context.session import load_history

                assert load_history(app.runtime.session_path)[-1]["content"] == "正常完成"
        finally:
            release.set()

    asyncio.run(_run())


def test_ctrl_q_waits_then_forces_stuck_worker_exit(tmp_path, monkeypatch):
    forced = threading.Event()

    async def _run():
        app = PalBotApp(session_path=tmp_path / "session.jsonl")
        async with app.run_test():
            app.runtime._control = TurnControl()
            scheduled = []
            monkeypatch.setattr(app, "exit", lambda: None)
            monkeypatch.setattr(
                app, "set_timer", lambda delay, callback: scheduled.append((delay, callback))
            )
            monkeypatch.setattr("palbot.channels.tui.os._exit", lambda code: forced.set())
            app.action_quit_app()
            assert app.runtime.stopping
            assert app.runtime._control.cancelled
            assert scheduled[0][0] == 3
            scheduled[0][1]()
            for _ in range(100):
                if forced.is_set():
                    break
                await asyncio.sleep(0.01)
            assert forced.is_set()

    asyncio.run(_run())


def test_system_notice_displays_literal_markup(tmp_path):
    async def _run():
        app = PalBotApp(session_path=tmp_path / "session.jsonl")
        async with app.run_test():
            app._mount_notice("错误 [/tmp/x]")
            notice = app.query_one(SystemNoticeCard)
            assert "错误 [/tmp/x]" in str(notice.render())

    asyncio.run(_run())
