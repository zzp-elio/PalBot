import pytest

from palbot.llm.base import ToolSpec
from palbot.messages import ToolUseBlock
from palbot.tools.registry import Tool, ToolRegistry


def test_registry_order_and_specs() -> None:
    s1 = ToolSpec(name="tool1", description="desc1", input_schema={})
    s2 = ToolSpec(name="tool2", description="desc2", input_schema={})
    t1 = Tool(spec=s1, handler=lambda _: "res1")
    t2 = Tool(spec=s2, handler=lambda _: "res2")

    registry = ToolRegistry([t1, t2])
    specs = registry.specs()
    assert len(specs) == 2
    assert specs[0].name == "tool1"
    assert specs[1].name == "tool2"


def test_registry_duplicate_name_raises() -> None:
    s1 = ToolSpec(name="duplicate", description="desc1", input_schema={})
    t1 = Tool(spec=s1, handler=lambda _: "res1")
    t2 = Tool(spec=s1, handler=lambda _: "res2")

    registry = ToolRegistry([t1])
    with pytest.raises(ValueError) as exc_info:
        registry.register(t2)
    assert "已存在" in str(exc_info.value)


def test_registry_unknown_tool() -> None:
    registry = ToolRegistry()
    call = ToolUseBlock(id="call_1", name="nonexistent", input={})
    output, is_error = registry.execute(call)
    assert is_error is True
    assert "未知工具：nonexistent" in output


def test_registry_handler_exception() -> None:
    def failing_handler(_: dict) -> str:
        raise ValueError("参数无效")

    tool = Tool(
        spec=ToolSpec(name="failing", description="", input_schema={}),
        handler=failing_handler,
    )
    registry = ToolRegistry([tool])

    call = ToolUseBlock(id="call_2", name="failing", input={})
    output, is_error = registry.execute(call)
    assert is_error is True
    assert output == "ValueError: 参数无效"
