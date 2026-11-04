from pathlib import Path

from palbot.agent.loop import LoopConfig, run_turn
from palbot.llm.base import LLMResponse, ToolSpec
from palbot.messages import (
    Message,
    ReasoningBlock,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    user_text,
)
from palbot.tools.builtin import default_tools
from palbot.tools.registry import Tool, ToolRegistry
from tests.fakes import FakeLLMClient, text_reply, tool_reply


def test_loop_no_tools() -> None:
    llm = FakeLLMClient([text_reply("你好，世界！")])
    registry = ToolRegistry()
    config = LoopConfig(system="sys")

    res = run_turn(llm, registry, config, history=[], user_input="打招呼")

    assert res.stop == "end"
    assert res.tool_rounds == 0
    assert res.final_text == "你好，世界！"
    assert len(res.messages) == 2


def test_loop_single_round_tool(tmp_path: Path) -> None:
    registry = ToolRegistry(default_tools(tmp_path, timeout_s=10.0))
    llm = FakeLLMClient(
        [
            tool_reply(("call_1", "write_file", {"path": "test.txt", "content": "hello"})),
            text_reply("文件已写入！"),
        ]
    )
    config = LoopConfig(system="sys")

    res = run_turn(llm, registry, config, history=[], user_input="请帮我写个文件")

    # 文件确实被写入
    assert (tmp_path / "test.txt").read_text(encoding="utf-8") == "hello"

    # 消息顺序验证
    assert len(res.messages) == 4
    assert res.messages[0].role == "user"
    assert res.messages[1].role == "assistant"
    assert isinstance(res.messages[1].content[0], ToolUseBlock)
    assert res.messages[1].content[0].id == "call_1"

    assert res.messages[2].role == "user"
    assert isinstance(res.messages[2].content[0], ToolResultBlock)
    assert res.messages[2].content[0].tool_use_id == "call_1"
    assert not res.messages[2].content[0].is_error

    assert res.messages[3].role == "assistant"
    assert isinstance(res.messages[3].content[0], TextBlock)

    assert res.final_text == "文件已写入！"
    assert res.tool_rounds == 1
    assert res.stop == "end"


def test_loop_multiple_tool_calls_merged_in_single_user_message(tmp_path: Path) -> None:
    registry = ToolRegistry(default_tools(tmp_path, timeout_s=10.0))
    llm = FakeLLMClient(
        [
            tool_reply(
                ("c1", "write_file", {"path": "a.txt", "content": "1"}),
                ("c2", "write_file", {"path": "b.txt", "content": "2"}),
            ),
            text_reply("两个文件都好了"),
        ]
    )
    config = LoopConfig(system="sys")

    res = run_turn(llm, registry, config, history=[], user_input="创建两个文件")
    assert len(res.messages) == 4

    user_result_msg = res.messages[2]
    assert user_result_msg.role == "user"
    assert len(user_result_msg.content) == 2
    assert isinstance(user_result_msg.content[0], ToolResultBlock)
    assert user_result_msg.content[0].tool_use_id == "c1"
    assert isinstance(user_result_msg.content[1], ToolResultBlock)
    assert user_result_msg.content[1].tool_use_id == "c2"


def test_loop_truncate_long_tool_output() -> None:
    tool = Tool(
        spec=ToolSpec(name="long_output_tool", description="", input_schema={}),
        handler=lambda _: "X" * 200,
    )
    registry = ToolRegistry([tool])
    llm = FakeLLMClient(
        [
            tool_reply(("c1", "long_output_tool", {})),
            text_reply("收到"),
        ]
    )
    config = LoopConfig(system="sys", max_result_chars=40)

    res = run_turn(llm, registry, config, history=[], user_input="输出长文本")
    assert res.stop == "end"

    # 检查第二轮传给 complete 的消息里 tool_result 是否被截断
    second_call_messages = llm.calls[1][1]
    tool_res_msg = second_call_messages[2]
    result_block = tool_res_msg.content[0]
    assert isinstance(result_block, ToolResultBlock)
    assert "[已截断：共 200 字符，省略中间部分]" in result_block.content


def test_loop_max_tool_rounds() -> None:
    tool = Tool(
        spec=ToolSpec(name="dummy", description="", input_schema={}),
        handler=lambda _: "ok",
    )
    registry = ToolRegistry([tool])
    llm = FakeLLMClient(
        [
            tool_reply(("c1", "dummy", {})),
            tool_reply(("c2", "dummy", {})),
            tool_reply(("c3", "dummy", {})),
        ]
    )
    config = LoopConfig(system="sys", max_tool_rounds=2)

    res = run_turn(llm, registry, config, history=[], user_input="循环执行")
    assert res.stop == "max_rounds"
    assert res.tool_rounds == 2
    assert res.final_text == "（已达到工具调用轮数上限，本回合停止）"

    # 验证末尾补了未执行的 tool_result
    last_msg = res.messages[-1]
    assert last_msg.role == "user"
    assert len(last_msg.content) == 1
    assert isinstance(last_msg.content[0], ToolResultBlock)
    assert last_msg.content[0].tool_use_id == "c3"
    assert last_msg.content[0].is_error is True
    assert last_msg.content[0].content == "（未执行：已达到轮数上限）"


def test_loop_history_not_modified() -> None:
    original_msg = user_text("历史输入")
    history = [original_msg]
    llm = FakeLLMClient([text_reply("回答")])
    registry = ToolRegistry()
    config = LoopConfig(system="sys")

    res = run_turn(llm, registry, config, history=history, user_input="新输入")
    assert len(history) == 1
    assert history[0] == original_msg
    assert len(res.messages) == 3


def test_loop_reasoning_block_preserved_in_history_but_excluded_from_final_text() -> None:
    tool = Tool(
        spec=ToolSpec(name="t", description="", input_schema={}),
        handler=lambda _: "done",
    )
    registry = ToolRegistry([tool])

    reply1 = LLMResponse(
        message=Message(
            role="assistant",
            content=(
                ReasoningBlock(text="这是内部深层思考过程"),
                ToolUseBlock(id="call_t", name="t", input={}),
            ),
        ),
        stop_reason="tool_calls",
    )
    reply2 = text_reply("最终简明答复")

    llm = FakeLLMClient([reply1, reply2])
    config = LoopConfig(system="sys")

    res = run_turn(llm, registry, config, history=[], user_input="请思考并解决")

    # 第二次 complete 调用收到的历史中，assistant 消息必须完整保留 ReasoningBlock
    second_call_messages = llm.calls[1][1]
    assistant_msg = second_call_messages[1]
    assert isinstance(assistant_msg.content[0], ReasoningBlock)
    assert assistant_msg.content[0].text == "这是内部深层思考过程"

    # final_text 只包含 TextBlock，不包含思考内容
    assert res.final_text == "最终简明答复"
    assert "思考过程" not in res.final_text
