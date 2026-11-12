"""工具：给模型看的 TOOLS 描述 + 真正执行的 TOOL_HANDLERS。

加一个新工具 = 写一个函数 + 在 TOOL_HANDLERS 和 TOOLS 里各加一项。
文件与 Shell 操作先按权限模式判断；沙箱默认关闭，开启后 Shell 走 Seatbelt，文件工具限制在工作区内。
"""

from __future__ import annotations

import logging
import os
import re
import signal
import subprocess
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from palbot.logs import event
from palbot.media import DEFAULT_MEDIA_DIR
from palbot.sandbox import is_seatbelt_available, wrap_seatbelt
from palbot.security import (
    PermissionEffect,
    SessionApprovals,
    ToolPolicyEvaluator,
)
from palbot.turn_control import TurnControl, TurnInterrupted

logger = logging.getLogger(__name__)

MAX_OUTPUT_CHARS = 10_000  # 工具输出太长会撑爆上下文，超过就截断
SHELL_TIMEOUT = 30  # 秒


class ToolPermissionError(PermissionError, ValueError):
    """工具权限拒绝错误。同时继承 PermissionError 和 ValueError 保持兼容。"""


@dataclass(frozen=True)
class ApprovalRequest:
    """工具生成授权范围，界面仅展示并收集用户选择。"""

    tool: Literal["run_shell", "read_file", "write_file", "edit_file"]
    resource: str

    @property
    def display(self) -> str:
        if self.tool == "run_shell":
            return self.resource
        return f"{self.tool} {self.resource}"


ApprovalDecision = Literal["once", "session", "reject"]


def approval_session_description(request: ApprovalRequest) -> str:
    """说明此次授权在会话内的匹配范围。"""
    if request.tool == "run_shell":
        return "本次会话内不再询问这条完整命令（参数有变化时按当前模式重新判断，重启后失效）。"
    action = "读取" if request.tool == "read_file" else "编辑"
    return f"本次会话内不再询问对此文件的{action}操作（重启后失效）。"


# ---------------------------------------------------------------------------
# 工作区沙箱与权限状态管理
# ---------------------------------------------------------------------------

_WORKSPACE: Path | None = None
_PERMISSION_MODE: str = "default"
_SANDBOX_TERMINAL: bool = False
_APPROVAL_MEMORY = SessionApprovals()
_APPROVAL_HANDLER: Callable[[ApprovalRequest], ApprovalDecision] | None = None


def set_workspace(path: Path | str) -> None:
    """显式设置工具沙箱工作区根目录。"""
    global _WORKSPACE, _APPROVAL_MEMORY
    workspace = Path(path).expanduser().resolve()
    if _WORKSPACE != workspace:
        _APPROVAL_MEMORY = SessionApprovals()
    _WORKSPACE = workspace


def get_workspace() -> Path:
    """获取当前工具沙箱工作区根目录；未设置时回退至当前进程工作目录。"""
    return _WORKSPACE if _WORKSPACE is not None else Path.cwd().resolve()


def set_permission_mode(mode: str) -> None:
    """设置权限模式：manual | default | turbo。"""
    global _PERMISSION_MODE
    new_mode = mode.lower()
    if _PERMISSION_MODE != new_mode:
        event(logger, "mode.change", before=_PERMISSION_MODE, after=new_mode)
    _PERMISSION_MODE = new_mode


def get_permission_mode() -> str:
    return _PERMISSION_MODE


def set_sandbox_terminal(enabled: bool) -> None:
    """设置是否开启终端 macOS Seatbelt 物理沙箱。"""
    global _SANDBOX_TERMINAL
    if _SANDBOX_TERMINAL != enabled:
        event(logger, "sandbox.change", before=_SANDBOX_TERMINAL, after=enabled)
    _SANDBOX_TERMINAL = enabled


def is_sandbox_terminal_enabled() -> bool:
    return _SANDBOX_TERMINAL


def get_approval_memory() -> SessionApprovals:
    return _APPROVAL_MEMORY


def set_approval_handler(handler: Callable[[ApprovalRequest], ApprovalDecision] | None) -> None:
    """设置接收审批请求并返回用户选择的交互回调。"""
    global _APPROVAL_HANDLER
    _APPROVAL_HANDLER = handler


def get_approval_handler() -> Callable[[ApprovalRequest], ApprovalDecision] | None:
    return _APPROVAL_HANDLER


def _log_permission(tool: str, decision: PermissionEffect, choice: str = "-") -> None:
    event(
        logger, "perm.decision", tool=tool, decision=decision, choice=choice, mode=_PERMISSION_MODE,
    )


def _ask_approval(request: ApprovalRequest) -> None:
    handler = get_approval_handler()
    if handler is None:
        _log_permission(request.tool, PermissionEffect.ASK, "unavailable")
        raise ToolPermissionError("权限拦截：操作需要用户审批，当前处于未授权状态")
    memory = get_approval_memory()
    try:
        decision = handler(request)
    except (TurnInterrupted, KeyboardInterrupt):
        _log_permission(request.tool, PermissionEffect.ASK, "interrupted")
        raise
    _log_permission(request.tool, PermissionEffect.ASK, decision)
    if decision == "once":
        return
    if decision == "session":
        if request.tool == "run_shell":
            memory.allow_command(request.resource)
        else:
            action = "read" if request.tool == "read_file" else "edit"
            memory.allow_path(action, request.resource)
        return
    raise ToolPermissionError("权限拒绝：用户拒绝了该操作")


# ---------------------------------------------------------------------------
# 路径安全检查与文件工具
# ---------------------------------------------------------------------------

def safe_path(
    path: str,
    action: Literal["read_file", "write_file", "edit_file"] = "read_file",
    workspace_dir: Path | None = None,
) -> Path:
    """校验路径合法性，严格遵循双层正交架构：
    第一层：应用层 Mode（manual / default / turbo 模式匹配与人机审批，与工作区无关）；
    第二层：内核层 Sandbox（若开启沙箱，物理拦截一切跨出工作区的操作）。
    """
    workdir = (workspace_dir or get_workspace()).resolve()
    target = Path(path).expanduser()
    if not target.is_absolute():
        target = workdir / target
    resolved = target.resolve()

    # 第一层：应用层权限策略判定 (Mode + Policy)
    evaluator = ToolPolicyEvaluator(
        mode=_PERMISSION_MODE,
        workspace=workdir,
        memory=_APPROVAL_MEMORY,
    )
    verdict = evaluator.evaluate(action, str(resolved))
    if verdict != PermissionEffect.ASK:
        _log_permission(action, verdict)

    if verdict == PermissionEffect.DENY:
        raise ToolPermissionError(f"权限拒绝：禁止访问敏感凭证或受保护文件：{resolved.name}")
    elif verdict == PermissionEffect.ASK:
        _ask_approval(ApprovalRequest(action, str(resolved)))

    # 第二层：物理/内核沙箱屏障（第一层通过后，若沙箱开启则严格限制在工作区内）
    if is_sandbox_terminal_enabled() and not resolved.is_relative_to(workdir):
        event(logger, "perm.decision", tool=action, decision="deny", mode=_PERMISSION_MODE,
              choice="-", reason="outside_workspace")
        raise ToolPermissionError(f"沙箱拦截：物理沙箱已开启，禁止访问工作区外部路径：{resolved}")

    return resolved


SUPPORTED_IMAGE_EXTS = (
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".bmp",
    ".tiff",
    ".heic",
    ".heif",
)
SUPPORTED_AUDIO_EXTS = (
    ".wav",
    ".mp3",
    ".m4a",
    ".aac",
    ".caf",
    ".ogg",
    ".flac",
)


def truncate(text: Any, limit: int = MAX_OUTPUT_CHARS) -> Any:
    if not isinstance(text, str):
        return text
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n...[已截断，共 {len(text)} 字符]"


def read_file(path: str) -> str | list[dict[str, Any]]:
    full = safe_path(path, action="read_file")
    if not full.is_file():
        raise FileNotFoundError(f"文件不存在: {path}")

    ext = full.suffix.lower()
    if ext in SUPPORTED_IMAGE_EXTS:
        from palbot.media import MediaStore

        store = MediaStore()
        ref = store.save_file(full)
        dim = f"{ref['width']}x{ref['height']}" if ref.get("width") else "未知尺寸"
        size_kb = ref["size_bytes"] // 1024
        return [
            {
                "type": "input_text",
                "text": f"已成功读取图片文件 {full.name}（尺寸: {dim}, 大小: {size_kb}KB）",
            },
            {
                "type": "input_image",
                "media_id": ref["media_id"],
                "file_name": ref["file_name"],
                "mime_type": ref["mime_type"],
                "size_bytes": ref["size_bytes"],
                "width": ref.get("width"),
                "height": ref.get("height"),
                "detail": "auto",
            },
        ]

    if ext in SUPPORTED_AUDIO_EXTS:
        from palbot.media import MediaStore

        store = MediaStore()
        ref = store.save_file(full)
        size_kb = ref["size_bytes"] // 1024
        return [
            {
                "type": "input_text",
                "text": (
                    f"已成功读取音频文件 {full.name}（大小: {size_kb}KB, "
                    f"格式: {ref['mime_type']}）"
                ),
            },
            {
                "type": "input_audio",
                "media_id": ref["media_id"],
                "file_name": ref["file_name"],
                "mime_type": ref["mime_type"],
                "size_bytes": ref["size_bytes"],
            },
        ]

    try:
        return full.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return full.read_text(encoding="utf-8", errors="replace")


def write_file(path: str, content: str) -> str:
    full = safe_path(path, action="write_file")
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(content, encoding="utf-8")
    return f"已写入 {path}（{len(content)} 字符）"


def edit_file(path: str, old_text: str, new_text: str) -> str:
    if not old_text:
        raise ValueError("old_text 不能为空")
    full = safe_path(path, action="edit_file")
    content = full.read_text(encoding="utf-8")
    count = content.count(old_text)
    if count == 0:
        raise ValueError(f"在 {path} 中未找到指定的 old_text")
    if count > 1:
        raise ValueError(f"old_text 在 {path} 中出现了 {count} 次，请带上更多上下文让它唯一")
    new_content = content.replace(old_text, new_text, 1)
    full.write_text(new_content, encoding="utf-8")
    return f"已修改 {path}"


# ---------------------------------------------------------------------------
# Shell 命令安全拦截与环境脱敏
# ---------------------------------------------------------------------------

SENSITIVE_ENV_KEYS = {
    "PALBOT_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "AWS_SECRET_ACCESS_KEY",
    "GITHUB_TOKEN",
}


def redact_shell_output(
    text: str,
    dotenv_data: Mapping[str, str | None] | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> str:
    """隐藏已知的非空原值；命令本身仍可使用实际环境。"""
    source = os.environ if env is None else env
    dotenv_data = dotenv_data or {}
    values: dict[str, str] = {}
    for name, raw_value in sorted(dotenv_data.items()):
        for value in (raw_value, source.get(name)):
            if value:
                values.setdefault(value, name)
    for name, value in sorted(source.items()):
        if value and (name in SENSITIVE_ENV_KEYS or name.upper().endswith(
            ("_API_KEY", "_SECRET", "_TOKEN", "_PASSWORD")
        )):
            values.setdefault(value, name)
    if not values:
        return text

    # 长值先匹配，且不再次替换新生成的占位符。
    ordered_values = sorted(values, key=len, reverse=True)
    pattern = re.compile("|".join(re.escape(value) for value in ordered_values))
    return pattern.sub(lambda match: f"[已隐藏:{values[match.group()]}]", text)


def check_command_safety(command: str) -> None:
    """检查 shell 命令是否满足当前权限模式的要求。"""
    evaluator = ToolPolicyEvaluator(
        mode=_PERMISSION_MODE, workspace=get_workspace(), memory=_APPROVAL_MEMORY,
    )
    verdict = evaluator.evaluate("run_shell", command)
    if verdict != PermissionEffect.ASK:
        _log_permission("run_shell", verdict)

    if verdict == PermissionEffect.DENY:
        raise ToolPermissionError("权限拒绝：检测到危险命令或敏感文件访问，已被安全拦截")
    elif verdict == PermissionEffect.ASK:
        _ask_approval(ApprovalRequest("run_shell", command))


def _stop_shell(process: subprocess.Popen[str]) -> None:
    """结束当前命令的进程组，并回收子进程。"""
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGTERM)
    try:
        process.communicate(timeout=0.5)
    except subprocess.TimeoutExpired:
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
        try:
            process.communicate(timeout=0.5)
        except subprocess.TimeoutExpired:
            # 脱离进程组的后代可能仍占用管道；只回收当前 shell。
            if process.stdout is not None:
                process.stdout.close()
            if process.stderr is not None:
                process.stderr.close()
            process.wait()


def run_shell(
    command: str,
    *,
    control: TurnControl | None = None,
    dotenv_data: Mapping[str, str | None] | None = None,
    sandbox_read_paths: tuple[str, ...] = (),
    session_path: Path | None = None,
) -> str:
    call_started_at = time.monotonic()
    sandboxed = False
    command_env: dict[str, str] | None = None

    def finish(result: str, outcome: str, exit_code: int | None = None) -> str:
        result = redact_shell_output(result, dotenv_data, env=command_env)
        event(
            logger, "tool.done", tool="run_shell", preview=command, outcome=outcome,
            elapsed_ms=round((time.monotonic() - call_started_at) * 1000),
            output_chars=len(result), sandboxed=sandboxed, exit_code=exit_code,
            timed_out=outcome == "timeout", denied=outcome == "denied",
        )
        return result

    try:
        check_command_safety(command)
    except ToolPermissionError as e:
        return finish(str(e), "denied")

    if control is not None:
        control.raise_if_cancelled()

    workdir = get_workspace()
    command_env = os.environ.copy()

    sandbox_requested = is_sandbox_terminal_enabled()
    sandboxed = sandbox_requested and is_seatbelt_available()
    if sandbox_requested and not sandboxed:
        event(logger, "sandbox.unavailable", level=logging.WARNING, tool="run_shell")
    if sandboxed:
        actual_session = session_path or Path(
            os.environ.get("PALBOT_SESSION_PATH", "~/.palbot/main.jsonl")
        ).expanduser()
        cmd_args = wrap_seatbelt(
            command, workdir, cwd=workdir, palbot_home=Path.home() / ".palbot",
            media_dir=DEFAULT_MEDIA_DIR, extra_read=sandbox_read_paths, session_path=actual_session,
        )
    else:
        cmd_args = command
    process = subprocess.Popen(
        cmd_args,
        shell=not sandboxed,
        cwd=workdir,
        env=command_env,
        # TUI 的命令不能继承交互终端，否则停止子进程可能影响同一窗口。
        stdin=subprocess.DEVNULL if control is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    started_at = time.monotonic()
    deadline = started_at + SHELL_TIMEOUT
    try:
        while True:
            if control is not None and control.cancelled:
                elapsed = time.monotonic() - started_at
                _stop_shell(process)
                raise TurnInterrupted(started=True, elapsed=elapsed)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _stop_shell(process)
                result = f"命令超时（{SHELL_TIMEOUT} 秒）：{command}"
                return finish(result, "timeout")
            try:
                stdout, stderr = process.communicate(timeout=min(0.1, remaining))
                result = f"exit_code: {process.returncode}\n{stdout}{stderr}"
                outcome = "ok" if process.returncode == 0 else "error"
                return finish(result, outcome, process.returncode)
            except subprocess.TimeoutExpired:
                continue
    except KeyboardInterrupt:
        _stop_shell(process)
        raise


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
    _tool(
        "read_file",
        (
            "读取指定路径的文件内容，支持代码/文本文件、"
            "图片文件（png, jpg, webp 等）与音频文件（wav, mp3, m4a 等）"
        ),
        {"path": "文件路径（支持工作区相对路径或系统绝对路径）"},
    ),
    _tool(
        "write_file",
        "写入（覆盖）指定路径的文本文件",
        {"path": "文件路径（支持工作区相对路径或系统绝对路径）", "content": "文件内容"},
    ),
    _tool(
        "edit_file",
        "替换文件中的指定文本（old_text 必须在文件中唯一出现，修改前建议先 read_file）",
        {
            "path": "文件路径（支持工作区相对路径或系统绝对路径）",
            "old_text": "要被替换的原文",
            "new_text": "替换后的新内容",
        },
    ),
    _tool("run_shell", "在工作目录执行 shell 命令，返回退出码和输出", {"command": "要执行的命令"}),
]
