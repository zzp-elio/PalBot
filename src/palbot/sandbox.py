"""macOS 原生 Seatbelt 沙箱封装（基于 /usr/bin/sandbox-exec）。

借鉴 nanobot 与 Codex 在 macOS 上的实践：
通过内核级 Seatbelt 规则将 Shell 命令的文件写权限严格限制在当前工作区，
重定向 HOME 与 TMPDIR，防止污染宿主机家目录或系统临时文件。
"""

from __future__ import annotations

import shlex
import sys
from pathlib import Path


def is_seatbelt_available() -> bool:
    """检查当前系统是否支持 macOS 原生 sandbox-exec。"""
    return sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").exists()


def _sbpl_quote(path: str) -> str:
    """转义 SBPL Scheme 字符串中的反斜杠和双引号。"""
    escaped = path.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def generate_seatbelt_profile(workspace: Path) -> str:
    """生成精简且满足开发工具链正常运行的 SBPL 规则。"""
    ws = workspace.resolve()
    ws_quoted = _sbpl_quote(str(ws))

    # 系统运行必备只读目录
    system_read_subpaths = (
        "/usr",
        "/bin",
        "/sbin",
        "/dev",
        "/System",
        "/Library",
        "/private",
    )
    subpaths_str = " ".join(f"(subpath {_sbpl_quote(p)})" for p in system_read_subpaths)

    rules = [
        "(version 1)",
        "(deny default)",
        "(allow process*)",
        "(allow sysctl-read)",
        "(allow mach*)",
        "(allow ipc*)",
        "(allow network*)",
        '(allow file-read* (literal "/"))',
        f"(allow file-read* {subpaths_str})",
        '(allow file-write* (literal "/dev/null") (literal "/dev/zero"))',
        f"(allow file-read* file-write* (subpath {ws_quoted}))",
    ]
    return "\n".join(rules)


def wrap_seatbelt(command: str, workspace: Path, cwd: Path | None = None) -> list[str]:
    """将 Shell 命令行包裹进 /usr/bin/sandbox-exec 调用列表中。

    若非 macOS 或 sandbox-exec 不可用，则回退为普通的 sh -c 形式。
    """
    ws = workspace.resolve()
    run_cwd = (cwd.resolve() if cwd else ws)

    if not is_seatbelt_available():
        return ["sh", "-c", command]

    profile = generate_seatbelt_profile(ws)
    script = f"cd {shlex.quote(str(run_cwd))} && {command}"

    return [
        "/usr/bin/sandbox-exec",
        "-p",
        profile,
        "/usr/bin/env",
        f"HOME={str(ws)}",
        f"TMPDIR={str(ws)}",
        "sh",
        "-c",
        script,
    ]
