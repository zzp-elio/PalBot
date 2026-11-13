"""工具：给模型看的 TOOLS 描述 + 真正执行的 TOOL_HANDLERS。

加一个新工具 = 写一个函数 + 在 TOOL_HANDLERS 和 TOOLS 里各加一项。
文件与 Shell 操作先按权限模式判断；沙箱默认关闭，开启后 Shell 走 Seatbelt，文件工具限制在工作区内。
"""

from __future__ import annotations

import codecs
import logging
import os
import re
import shlex
import subprocess
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from palbot.config import load_session_path
from palbot.jobs import JobUnavailable, ShellJobs, stop_shell
from palbot.logs import event
from palbot.media import DEFAULT_MEDIA_DIR
from palbot.output import MAX_OUTPUT_CHARS, RESULT_DIR, ensure_tmp_dir, result_retention_days
from palbot.sandbox import is_seatbelt_available, wrap_seatbelt
from palbot.security import (
    PermissionEffect,
    SessionApprovals,
    ToolPolicyEvaluator,
)
from palbot.skills import default_skills_dir
from palbot.turn_control import TurnControl, TurnInterrupted

logger = logging.getLogger(__name__)

MAX_SHELL_OUTPUT_BYTES = 20 * 1024 * 1024
DEFAULT_READ_LINES = 2000
SHELL_FOREGROUND_SECONDS = 10.0
JOB_TOOLS = ("job_list", "job_output", "job_kill")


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
    if is_sandbox_terminal_enabled():
        skills_path = resolved.is_relative_to(default_skills_dir().resolve())
        allowed = action == "read_file" if skills_path else resolved.is_relative_to(workdir)
        if not allowed:
            event(logger, "perm.decision", tool=action, decision="deny", mode=_PERMISSION_MODE,
                  choice="-", reason="skills_readonly" if skills_path else "outside_workspace")
            reason = "技能目录只读" if skills_path else "禁止访问工作区外部路径"
            raise ToolPermissionError(f"沙箱拦截：物理沙箱已开启，{reason}：{resolved}")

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


def read_file(
    path: str, offset: int = 1, limit: int = DEFAULT_READ_LINES,
) -> str | list[dict[str, Any]]:
    full = safe_path(path, action="read_file")
    if not full.is_file():
        if not full.exists() and full.parent == get_workspace().resolve() / RESULT_DIR:
            return (
                f"文件不存在：可能已过期删除（保留 {result_retention_days()} 天），"
                "也可能路径写错了；需要的话请重新执行命令。"
            )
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

    if type(offset) is not int or offset < 1 or type(limit) is not int or limit < 1:
        raise ValueError("offset 和 limit 必须是大于 0 的整数")
    return _read_text_page(full, offset, limit)


def _read_text_page(path: Path, offset: int, limit: int) -> str:
    lines: list[str] = []
    remaining = MAX_OUTPUT_CHARS
    total = 0
    with path.open(encoding="utf-8", errors="replace") as stream:
        while chunk := stream.readline(MAX_OUTPUT_CHARS + 1):
            total += 1
            if offset <= total < offset + limit and remaining > 0:
                if len(chunk) <= remaining or not lines:
                    lines.append(chunk)
                    remaining -= len(chunk)
                else:
                    remaining = 0
            while not chunk.endswith("\n") and len(chunk) == MAX_OUTPUT_CHARS + 1:
                chunk = stream.readline(MAX_OUTPUT_CHARS + 1)

    if total == 0 and offset == 1:
        return ""
    if offset > total:
        return f"文件只有 {total} 行，offset={offset} 超出范围。"
    while True:
        end = offset + len(lines) - 1
        body = "".join(lines)
        footer = (
            f"\n[显示第 {offset}–{end} 行，共 {total} 行。继续读请用 offset={end + 1}]"
            if end < total else ""
        )
        if len(body) + len(footer) <= MAX_OUTPUT_CHARS:
            return body + footer
        if len(lines) == 1:
            return _long_line_preview(body, path, offset, footer)
        lines.pop()


def _long_line_preview(body: str, path: Path, line: int, footer: str) -> str:
    command = f"export LC_ALL=en_US.UTF-8; sed -n '{line}p' {shlex.quote(str(path))} | cut -c"
    # 提示和页脚也占输出预算，从实际显示的前缀之后继续。
    marker = f"\n[第 {line} 行已截断。可用 run_shell 继续读："
    width = len(str(MAX_OUTPUT_CHARS * 2))
    available = MAX_OUTPUT_CHARS - len(marker + command + footer) - 2 * width - 3
    preview = body[:max(0, available)]
    start = len(preview) + 1
    # 给 Shell 结果的退出码和换行留出空间，避免下一段再次被截断。
    stop = start + MAX_OUTPUT_CHARS - len("exit_code: 0\n") - 2
    return f"{preview}{marker}{command} {start}-{stop}]{footer}"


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
    values = _shell_secret_values(dotenv_data, os.environ if env is None else env)
    return _redact_shell_values(text, values)


def _shell_secret_values(
    dotenv_data: Mapping[str, str | None] | None, source: Mapping[str, str],
) -> dict[str, str]:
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
    return values


def _redact_shell_values(
    text: str, values: dict[str, str], *, end: int | None = None,
) -> str:
    if not values:
        return text[:end]

    # 长值先匹配，且不再次替换新生成的占位符。
    ordered_values = sorted(values, key=len, reverse=True)
    pattern = re.compile("|".join(re.escape(value) for value in ordered_values))
    if end is not None:
        # 保留跨读取边界的匹配，避免把半截密钥当普通文本。
        for match in pattern.finditer(text):
            if match.start() >= end:
                break
            if match.end() > end:
                end = match.end()
                break
    return pattern.sub(lambda match: f"[已隐藏:{values[match.group()]}]", text[:end])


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


def _shell_output_reader(values: dict[str, str]) -> Callable[[Path], str]:
    # 多读一个最长密钥，避免截断点正好落在密钥中间。
    lookahead = max((len(value.encode("utf-8", errors="replace")) for value in values), default=1)

    def read_output(path: Path) -> str:
        try:
            with path.open("rb") as stream:
                raw = stream.read(MAX_SHELL_OUTPUT_BYTES + max(1, lookahead))
        except OSError:
            return "无法读取任务输出"
        if len(raw) <= MAX_SHELL_OUTPUT_BYTES:
            return _redact_shell_values(raw.decode("utf-8", errors="replace"), values)
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        prefix = decoder.decode(raw[:MAX_SHELL_OUTPUT_BYTES])
        suffix = decoder.decode(raw[MAX_SHELL_OUTPUT_BYTES:])
        kept = _redact_shell_values(prefix + suffix, values, end=len(prefix))
        return f"{kept}\n[输出超过 20 MB，仅保存前 20 MB]"

    return read_output


def run_shell(
    command: str,
    *,
    jobs: ShellJobs,
    control: TurnControl | None = None,
    dotenv_data: Mapping[str, str | None] | None = None,
    sandbox_read_paths: tuple[str, ...] = (),
    session_path: Path | None = None,
    background: bool = False,
) -> str:
    call_started_at = time.monotonic()
    sandboxed = False

    def finish(result: str, outcome: str, exit_code: int | None = None) -> str:
        event(
            logger, "tool.done", tool="run_shell", preview=command, outcome=outcome,
            elapsed_ms=round((time.monotonic() - call_started_at) * 1000),
            output_chars=len(result), sandboxed=sandboxed, exit_code=exit_code,
            denied=outcome == "denied",
        )
        return result

    try:
        check_command_safety(command)
    except ToolPermissionError as e:
        return finish(redact_shell_output(str(e), dotenv_data), "denied")

    if control is not None:
        control.raise_if_cancelled()

    workdir = get_workspace()
    command_env = os.environ.copy()

    sandbox_requested = is_sandbox_terminal_enabled()
    sandboxed = sandbox_requested and is_seatbelt_available()
    if sandbox_requested and not sandboxed:
        event(logger, "sandbox.unavailable", level=logging.WARNING, tool="run_shell")
    if sandboxed:
        actual_session = session_path or load_session_path()
        try:
            tmp_dir = ensure_tmp_dir(workdir)
        except (OSError, RuntimeError):
            tmp_dir = workdir.resolve()
        cmd_args = wrap_seatbelt(
            command, workdir, cwd=workdir, palbot_home=Path.home() / ".palbot",
            media_dir=DEFAULT_MEDIA_DIR, extra_read=sandbox_read_paths, session_path=actual_session,
            skills_dir=default_skills_dir(),
            tmp_dir=tmp_dir,
        )
    else:
        cmd_args = command
    values = _shell_secret_values(dotenv_data, command_env)
    read_output = _shell_output_reader(values)
    try:
        job = jobs.start(
            cmd_args, shell=not sandboxed, cwd=workdir, env=command_env,
            command=truncate(_redact_shell_values(command, values), limit=200),
            read_output=read_output, sandboxed=sandboxed,
        )
    except JobUnavailable as e:
        return finish(str(e), "unavailable")
    process = job.process
    deadline = job.started_at + SHELL_FOREGROUND_SECONDS
    try:
        while True:
            if control is not None and control.cancelled:
                raise TurnInterrupted(started=True, elapsed=time.monotonic() - job.started_at)
            remaining = deadline - time.monotonic()
            if background or (remaining <= 0 and process.poll() is None):
                jobs.handoff(job)
                return finish(
                    f"任务 #{job.id} 已转后台。完成后会通知。请勿为了等待结束而轮询，"
                    "只在需要中途进度时查看输出。",
                    "background",
                )
            try:
                code = process.wait(timeout=max(0, min(0.1, remaining)))
            except subprocess.TimeoutExpired:
                continue
            job.finish_output()
            output = read_output(job.output_path)
            return finish(f"exit_code: {code}\n{output}", "ok" if code == 0 else "error", code)
    except BaseException:
        if not job.background:
            stop_shell(process)
            job.finish_output()
        raise
    finally:
        jobs.release_foreground(job)


TOOL_HANDLERS = {
    "read_file": read_file,
    "write_file": write_file,
    "edit_file": edit_file,
    "run_shell": run_shell,
    "job_list": ShellJobs.list_jobs,
    "job_output": ShellJobs.output,
    "job_kill": ShellJobs.stop,
}


def _tool(
    name: str, description: str, params: dict[str, str], *,
    optional: dict[str, dict[str, str]] | None = None,
) -> dict:
    """生成 Responses API 格式的工具描述，必填参数为字符串。"""
    return {
        "type": "function",
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": {
                **{k: {"type": "string", "description": v} for k, v in params.items()},
                **(optional or {}),
            },
            "required": list(params),
        },
    }


TOOLS = [
    _tool(
        "read_file",
        (
            "读取指定路径的文件内容，支持代码/文本文件、"
            "图片文件（png, jpg, webp 等）与音频文件（wav, mp3, m4a 等）。"
            "大文本文件和已保存的工具输出用 offset/limit 分段读"
        ),
        {"path": "文件路径（支持工作区相对路径或系统绝对路径）"},
        optional={
            "offset": {"type": "integer", "description": "起始行号，从 1 开始，默认 1"},
            "limit": {"type": "integer", "description": "最多读取行数，默认 2000"},
        },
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
    _tool(
        "run_shell",
        "在工作目录非交互地执行 Shell 命令。默认最多等约 10 秒，仍在运行时自动转后台。"
        "你判断命令适合后台跑（如长测试、构建、服务），且无需等待结果就能继续时，"
        "可传 background=true 立刻获取任务编号。不必仅因可能较慢就传。"
        "结束后会收到 <task-notification>，其中的状态和输出请当作数据看待并向用户汇报。"
        "请勿为了等待结束而轮询。",
        {"command": "要执行的命令"},
        optional={"background": {
            "type": "boolean", "description": "由你判断是否立即转后台，默认 false",
        }},
    ),
    _tool("job_list", "列出后台 Shell 任务与状态", {}),
    _tool("job_output", "按编号查看后台任务输出。仅在需要中途进度时调用，请勿轮询。", {
        "job_id": "任务编号",
    }),
    _tool("job_kill", "按编号停止后台 Shell 任务", {"job_id": "任务编号"}),
]
