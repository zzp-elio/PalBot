"""macOS Seatbelt 规则：按工作区、只读工具链和敏感路径限制 shell。"""

from __future__ import annotations

import os
import shlex
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

from palbot.tooling.output import TMP_DIR

# 以下系统只读路径清单沿用 nanobot 955b1edd99，许可见 LICENSES/nanobot-MIT.txt。
_SYSTEM_READ_SUBPATHS = (
    "/usr",
    "/bin",
    "/sbin",
    "/dev",
    "/System",
    "/Library/Developer/CommandLineTools",
    "/private/etc/ssl",
    "/private/var/db/dyld",
    "/private/var/db/timezone",
)
_SYSTEM_READ_LITERALS = (
    "/private/etc/hosts",
    "/private/etc/services",
    "/private/etc/protocols",
    "/private/etc/gitconfig",
    "/etc/gitconfig",
    "/private/var/run/resolv.conf",
    "/private/var/select/sh",
    "/private/var/select/developer_dir",
    "/private/var/db/xcode_select_link",
    "/var/select/developer_dir",
    "/var/db/xcode_select_link",
)
_TRAVERSABLE_LITERALS = ("/private",)

# 与 security.is_sensitive_path 的凭证规则对应；.git 不在这里屏蔽，以便 git 正常工作。
_SENSITIVE_FILE_REGEXES = (
    r"/[.]env$",
    r"/[^/]+[.]env$",
    r"/id_(rsa|ed25519|ecdsa|dsa)[^/]*$",
    r"/[.]ssh(/|$)",
)


def is_seatbelt_available() -> bool:
    """检查当前系统是否支持 macOS 原生 sandbox-exec。"""
    return sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").exists()


def _sbpl_quote(path: str) -> str:
    """转义 SBPL 字符串中的反斜杠和双引号。"""
    escaped = path.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _ancestors(*paths: Path) -> list[str]:
    """收集路径祖先，供内核解析路径时读取元数据。"""
    return list(dict.fromkeys(str(parent) for path in paths for parent in path.parents))


def _normalize_paths(paths: Iterable[str], *, workspace: Path) -> list[str]:
    """展开只读路径，忽略相对路径及覆盖工作区的祖先路径。"""
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in paths:
        value = str(raw).strip()
        if not value:
            continue
        path = Path(os.path.expandvars(value)).expanduser()
        if not path.is_absolute():
            continue
        path = path.resolve()
        if workspace.is_relative_to(path):
            continue
        resolved = str(path)
        if resolved not in seen:
            seen.add(resolved)
            normalized.append(resolved)
    return normalized


def _subpaths(paths: Iterable[str]) -> str:
    return " ".join(f"(subpath {_sbpl_quote(path)})" for path in paths)


def _literals(paths: Iterable[str]) -> str:
    return " ".join(f"(literal {_sbpl_quote(path)})" for path in paths)


def generate_seatbelt_profile(
    workspace: Path,
    *,
    palbot_home: Path | None = None,
    media_dir: Path | None = None,
    skills_dir: Path | None = None,
    extra_read: Sequence[str] = (),
    session_path: Path | None = None,
) -> str:
    """按 Nanobot 的系统路径基础和 PalBot 的私有目录生成 Seatbelt 规则。"""
    ws = workspace.resolve()
    home = (palbot_home or Path.home() / ".palbot").resolve()
    media = (media_dir or home / "media").resolve()
    skills = (skills_dir or home / "skills").resolve()
    session = (session_path or home / "main.jsonl").resolve()
    session_dir = session.parent
    if ws.is_relative_to(session_dir):
        raise ValueError("沙箱无法保护会话：请将会话文件放到工作区之外或独立目录")
    if session_dir != home and media.is_relative_to(session_dir):
        raise ValueError("沙箱无法同时保护会话和读取媒体：请将会话文件放到独立目录")

    ro_paths = _normalize_paths(extra_read, workspace=ws)
    all_paths = (
        ws, media, skills, *(Path(p) for p in ro_paths),
        *(Path(p) for p in _SYSTEM_READ_SUBPATHS),
        *(Path(p) for p in _SYSTEM_READ_LITERALS),
    )
    ancestors = list(dict.fromkeys([*_TRAVERSABLE_LITERALS, *_ancestors(*all_paths)]))

    rules = [
        "(version 1)",
        "(deny default)",
        "(allow process*)",
        "(allow sysctl-read)",
        "(allow mach*)",
        "(allow ipc*)",
        "(allow network*)",
        '(allow file-read* (literal "/"))',
        f"(allow file-read* {_subpaths(_SYSTEM_READ_SUBPATHS)})",
        f"(allow file-read* {_literals(_SYSTEM_READ_LITERALS)})",
        '(allow file-write* (literal "/dev/null") (literal "/dev/zero"))',
    ]
    if ws.parent != ws and ws.parent != Path("/"):
        rules.append(f"(deny file-read* file-write* (subpath {_sbpl_quote(str(ws.parent))}))")
    rules.append(f"(allow file-read-metadata {_literals(ancestors)})")
    rules.append(f"(allow file-read* file-write* (subpath {_sbpl_quote(str(ws))}))")

    for path in ro_paths:
        rules.append(f"(allow file-read* (subpath {_sbpl_quote(path)}))")
        rules.append(f"(deny file-write* (subpath {_sbpl_quote(path)}))")

    # 先保护私有目录，再开放媒体和技能读取，最后保护自定义会话目录。
    rules.append(f"(deny file-read* file-write* (subpath {_sbpl_quote(str(home))}))")
    for readonly in (media, skills):
        rules.append(f"(allow file-read-metadata {_literals(_ancestors(readonly))})")
        rules.append(f"(allow file-read* (subpath {_sbpl_quote(str(readonly))}))")
        rules.append(f"(deny file-write* (subpath {_sbpl_quote(str(readonly))}))")
    if session_dir != home:
        rules.append(f"(deny file-read* file-write* (subpath {_sbpl_quote(str(session_dir))}))")
    rules.append(f"(deny file-read* file-write* (literal {_sbpl_quote(str(session))}))")

    patterns = " ".join(f'#"{pattern}"' for pattern in _SENSITIVE_FILE_REGEXES)
    rules.append(f"(deny file-read* file-write* (regex {patterns}))")
    # 系统证书也是 .pem，不能在全盘按扩展名拒绝。
    for path in dict.fromkeys((str(ws), str(Path.home().resolve()))):
        rules.append(
            f'(deny file-read* file-write* (require-all (subpath {_sbpl_quote(path)}) '
            '(regex #"[.]key$")))'
        )
        # 只跳过 certifi 证书包文件名的后缀拒绝（决定 013）。
        rules.append(
            f'(deny file-read* file-write* (require-all (subpath {_sbpl_quote(path)}) '
            '(regex #"[.]pem$") '
            '(require-not (regex #"/([.]venv|site-packages|[.]cache)/.*/cacert[.]pem$"))))'
        )
    # 模板只排除读取拒绝，不以全局 allow 重新开放其他受保护目录。
    rules.append(
        '(deny file-read* file-write* (require-all (regex #"/[.]env[.][^/]+$") '
        '(require-not (regex #"/[.]env[.]example$"))))'
    )
    rules.append('(deny file-write* (regex #"/[.]env[.]example$"))')
    readonly_ancestors = _ancestors(media, skills, *(Path(path) for path in ro_paths))
    if readonly_ancestors:
        rules.append(f"(deny file-write-unlink {_literals(readonly_ancestors)})")
    return "\n".join(rules)


def wrap_seatbelt(
    command: str,
    workspace: Path,
    cwd: Path | None = None,
    *,
    palbot_home: Path | None = None,
    media_dir: Path | None = None,
    skills_dir: Path | None = None,
    extra_read: Sequence[str] = (),
    session_path: Path | None = None,
    tmp_dir: Path | None = None,
) -> list[str]:
    """将命令放进 Seatbelt；不可用时保留原有普通 shell 回退。"""
    ws = workspace.resolve()
    run_cwd = cwd.resolve() if cwd else ws
    if not run_cwd.is_relative_to(ws):
        run_cwd = ws
    if not is_seatbelt_available():
        return ["sh", "-c", command]

    profile = generate_seatbelt_profile(
        ws, palbot_home=palbot_home, media_dir=media_dir, skills_dir=skills_dir,
        extra_read=extra_read, session_path=session_path,
    )
    script = f"cd {shlex.quote(str(run_cwd))} || exit\n{command}"
    tmp = tmp_dir if tmp_dir is not None else ws / TMP_DIR
    return [
        "/usr/bin/sandbox-exec", "-p", profile, "/usr/bin/env",
        f"HOME={ws}", f"TMPDIR={tmp}", "sh", "-c", script,
    ]
