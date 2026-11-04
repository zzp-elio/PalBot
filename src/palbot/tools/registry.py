from collections.abc import Callable, Iterable
from dataclasses import dataclass

from palbot.llm.base import ToolSpec
from palbot.messages import ToolUseBlock

ToolHandler = Callable[[dict], str]  # 输入 LLM 给的参数字典，返回文本结果；出错就抛异常


@dataclass(frozen=True)
class Tool:
    spec: ToolSpec
    handler: ToolHandler


class ToolRegistry:
    def __init__(self, tools: Iterable[Tool] = ()) -> None:
        self._tools: dict[str, Tool] = {}
        for tool in tools:
            self.register(tool)

    def register(self, tool: Tool) -> None:
        """注册工具。重名抛 ValueError。"""
        name = tool.spec.name
        if name in self._tools:
            raise ValueError(f"工具已存在：{name}")
        self._tools[name] = tool

    def specs(self) -> list[ToolSpec]:
        """按注册顺序返回所有工具规格。"""
        return [tool.spec for tool in self._tools.values()]

    def execute(self, call: ToolUseBlock) -> tuple[str, bool]:
        """执行工具调用，返回 (原始输出文本, 是否出错)。注意此处不截断。"""
        tool = self._tools.get(call.name)
        if tool is None:
            return f"未知工具：{call.name}", True

        try:
            output = tool.handler(call.input)
            return output, False
        except Exception as exc:
            return f"{type(exc).__name__}: {exc}", True
