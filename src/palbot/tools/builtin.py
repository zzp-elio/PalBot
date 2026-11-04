import subprocess
from pathlib import Path

from palbot.llm.base import ToolSpec
from palbot.tools.registry import Tool


def resolve_in_workdir(workdir: Path, path: str) -> Path:
    """把相对路径解析到 workdir 下；解析后不在 workdir 内就抛 PermissionError。"""
    base = workdir.resolve()
    target = (base / path).resolve()
    if target != base and base not in target.parents:
        raise PermissionError(f"路径越界：{path}")
    return target


def make_read_file(workdir: Path) -> Tool:
    spec = ToolSpec(
        name="read_file",
        description="读取工作目录下的指定文件内容（UTF-8 编码）。",
        input_schema={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "文件相对路径",
                }
            },
            "required": ["path"],
        },
    )

    def handler(args: dict) -> str:
        path_str = args["path"]
        target = resolve_in_workdir(workdir, path_str)
        if not target.is_file():
            raise FileNotFoundError(f"文件不存在：{path_str}")
        return target.read_text(encoding="utf-8")

    return Tool(spec=spec, handler=handler)


def make_write_file(workdir: Path) -> Tool:
    spec = ToolSpec(
        name="write_file",
        description="写入内容到指定路径的文件，自动创建父目录并覆盖已有内容。",
        input_schema={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "文件相对路径",
                },
                "content": {
                    "type": "string",
                    "description": "要写入的文本内容",
                },
            },
            "required": ["path", "content"],
        },
    )

    def handler(args: dict) -> str:
        path_str = args["path"]
        content = args["content"]
        target = resolve_in_workdir(workdir, path_str)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"已写入 {path_str}（{len(content)} 字符）"

    return Tool(spec=spec, handler=handler)


def make_run_shell(workdir: Path, timeout_s: float) -> Tool:
    spec = ToolSpec(
        name="run_shell",
        description="在工作目录下执行 Shell 命令并返回退出码与输出。",
        input_schema={
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "要执行的 Shell 命令",
                }
            },
            "required": ["command"],
        },
    )

    def handler(args: dict) -> str:
        command = args["command"]
        cwd = workdir.resolve()
        try:
            res = subprocess.run(
                command,
                shell=True,
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
            return (
                f"exit_code: {res.returncode}\n"
                f"--- stdout ---\n{res.stdout}\n"
                f"--- stderr ---\n{res.stderr}"
            )
        except subprocess.TimeoutExpired:
            return f"命令超时（{timeout_s} 秒）：{command}"

    return Tool(spec=spec, handler=handler)


def default_tools(workdir: Path, timeout_s: float) -> list[Tool]:
    """返回默认的三个内置工具：read_file、write_file、run_shell。"""
    return [
        make_read_file(workdir),
        make_write_file(workdir),
        make_run_shell(workdir, timeout_s),
    ]
