"""工具：给模型看的 TOOLS 描述 + 真正执行的 TOOL_HANDLERS。

加一个新工具 = 写一个函数 + 在 TOOL_HANDLERS 和 TOOLS 里各加一项。
"""

import subprocess
from pathlib import Path

MAX_OUTPUT_CHARS = 10_000  # 工具输出太长会撑爆上下文，超过就截断
SHELL_TIMEOUT = 30  # 秒


def safe_path(path: str) -> Path:
    """把路径限制在当前工作目录内，防止模型读写项目外的文件。"""
    workdir = Path.cwd().resolve()
    full = (workdir / path).resolve()
    if not full.is_relative_to(workdir):
        raise ValueError(f"工具操作路径越界：{path}，请在当前工作目录内操作")
    return full


def truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n...[已截断，共 {len(text)} 字符]"


def read_file(path: str) -> str:
    return safe_path(path).read_text(encoding="utf-8")


def write_file(path: str, content: str) -> str:
    full = safe_path(path)
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(content, encoding="utf-8")
    return f"已写入 {path}（{len(content)} 字符）"


def edit_file(path: str, old_text: str, new_text: str) -> str:
    if not old_text:
        raise ValueError("old_text 不能为空")
    full = safe_path(path)
    content = full.read_text(encoding="utf-8")
    count = content.count(old_text)
    if count == 0:
        raise ValueError(f"在 {path} 中未找到指定的 old_text")
    if count > 1:
        raise ValueError(f"old_text 在 {path} 中出现了 {count} 次，请带上更多上下文让它唯一")
    new_content = content.replace(old_text, new_text, 1)
    full.write_text(new_content, encoding="utf-8")
    return f"已修改 {path}"


def run_shell(command: str) -> str:
    try:
        result = subprocess.run(
            command,
            shell=True,
            cwd=Path.cwd(),
            capture_output=True,
            text=True,
            timeout=SHELL_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return f"命令超时（{SHELL_TIMEOUT} 秒）：{command}"
    return f"exit_code: {result.returncode}\n{result.stdout}{result.stderr}"


TOOL_HANDLERS = {
    "read_file": read_file,
    "write_file": write_file,
    "edit_file": edit_file,
    "run_shell": run_shell,
}


def _tool(name: str, description: str, params: dict[str, str]) -> dict:
    """生成 Responses API 格式的工具描述（参数都是必填字符串）。"""
    return {
        "type": "function",
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": {k: {"type": "string", "description": v} for k, v in params.items()},
            "required": list(params),
        },
    }


TOOLS = [
    _tool("read_file", "读取工作目录下的文本文件", {"path": "相对路径"}),
    _tool(
        "write_file",
        "写入（覆盖）工作目录下的文本文件",
        {"path": "相对路径", "content": "文件内容"},
    ),
    _tool(
        "edit_file",
        "替换文件中的指定文本（old_text 必须在文件中唯一出现，修改前建议先 read_file）",
        {"path": "相对路径", "old_text": "要被替换的原文", "new_text": "替换后的新内容"},
    ),
    _tool("run_shell", "在工作目录执行 shell 命令，返回退出码和输出", {"command": "要执行的命令"}),
]
