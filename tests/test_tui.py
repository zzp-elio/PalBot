"""测试 PalBot Textual 现代双视口 TUI。

验证：
1. 三段式布局挂载与历史记录平铺自举；
2. 思考槽位与正文槽位物理隔离与多槽并发渲染；
3. 忙碌期间插话安全入队与界面 [已排队插话] 即时反馈；
4. Ctrl+C 中断与状态栏动态流转；
5. __main__.py 的双模入口调度。
"""

import asyncio
import sys
from unittest.mock import MagicMock

from textual.containers import VerticalScroll
from textual.widgets import Input, Label

import palbot.__main__
from palbot.tui import (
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

            # 5. 各自收口
            app._handle_reasoning_done()
            app._handle_text_done("最终方案文本", phase="final_answer")
            assert "思考完成" in str(app._current_reasoning_card.render())

    asyncio.run(_run())


def test_tui_app_busy_interjection_handling(tmp_path):
    """验证核心交互：忙碌期间打字提交，界面即时显示 [已排队插话]，并安全存入后台队列。"""

    async def _run():
        app = PalBotApp(client=None, model="gpt-4o", session_path=tmp_path / "session.jsonl")

        async with app.run_test() as pilot:
            scroll = app.query_one("#chat-scroll", VerticalScroll)
            inp = app.query_one("#prompt-input", Input)

            # 模拟 Agent 正忙碌在上一回合
            app.is_busy = True

            inp.value = "插话：不要写循环"
            await pilot.press("enter")

            # 验证输入框被清空
            assert inp.value == ""

            # 验证队列中安全捕获插话
            assert app.input_queue.get_nowait() == "插话：不要写循环"

            # 验证视口中立即呈现插话反馈卡片
            assert len(scroll.children) == 1
            interjection = scroll.children[0]
            assert isinstance(interjection, InterjectionCard)
            assert "不要写循环" in str(interjection.render())

    asyncio.run(_run())


def test_tui_app_ctrl_c_interrupt_handling(tmp_path):
    """验证 Ctrl+C 中断：忙碌时打断当前回合，并给出醒目系统提示卡片。"""

    async def _run():
        app = PalBotApp(client=None, model="gpt-4o", session_path=tmp_path / "session.jsonl")

        async with app.run_test():
            scroll = app.query_one("#chat-scroll", VerticalScroll)

            app.is_busy = True
            app.action_interrupt_or_quit()

            assert app.is_busy is False
            assert len(scroll.children) == 1
            notice = scroll.children[0]
            assert isinstance(notice, SystemNoticeCard)
            assert "用户强制中断" in str(notice.render())
            status = app.query_one("#status-bar", Label)
            assert "回合已中断" in str(status.render())

    asyncio.run(_run())


def test_main_routing_behavior(monkeypatch):
    """验证 __main__.py 的双模入口调度逻辑。"""
    # 1. 传入 --cli 参数时调用 cli_main
    mock_cli = MagicMock()
    mock_tui = MagicMock()
    monkeypatch.setattr(palbot.__main__, "cli_main", mock_cli)
    monkeypatch.setattr(palbot.__main__, "tui_main", mock_tui)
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

            # 2. 验证思考卡片还原
            assert isinstance(cards[1], ReasoningCard)
            assert "模型先进行了详细推演" in str(cards[1].render())
            assert "思考完成" in str(cards[1].render())

            # 3. 验证助手卡片还原，绝非省略号
            assert isinstance(cards[2], AssistantMessageCard)
            assert cards[2].text_buffer == "这是结构化完整的助手回复"
            assert "..." not in cards[2].text_buffer

    asyncio.run(_run())
