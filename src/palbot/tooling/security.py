"""安全与权限控制模块。

Mode 判断动作是放行、询问还是拒绝；工作区范围由可选沙箱处理。
1. manual：工具操作需审批，安全底线仍拒绝；
2. default：常见只读命令放行，复合命令逐段判断，重定向、命令替换和危险参数需审批；
   文件工具放行非敏感路径，写启动脚本或 PalBot 私有目录需审批；
   本会话精确授权（决定 011）只覆盖需要询问的操作，安全底线和明确拒绝优先；
3. turbo：全速放行，但安全底线仍拒绝。
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Iterator
from enum import StrEnum
from pathlib import Path


class PermissionEffect(StrEnum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


# ---------------------------------------------------------------------------
# 1. 通配符匹配和可保守拆分的 Shell 语法
# ---------------------------------------------------------------------------

def pattern_to_regex(pattern: str, *, ignore_case: bool = False) -> re.Pattern:
    """把通配符模式（如 'git *'）转换为严格首尾锚定的正则表达式。

    - 若以 ' *' 结尾（如 'git *'），自动支持匹配无参数的根命令（如 'git' 与 'git status'）。
    """
    normalized = pattern.strip()
    optional_args = normalized.endswith(" *")
    if optional_args:
        normalized = normalized[:-2]
    translated = re.escape(normalized).replace(r"\*", ".*").replace(r"\?", ".")
    if optional_args:
        translated += r"(?: .*)?"
    flags = re.DOTALL | (re.IGNORECASE if ignore_case else 0)
    return re.compile(rf"\A{translated}\Z", flags)


def split_shell_segments(command: str) -> list[str] | None:
    """拆分受支持的简单复合命令；遇到其他语法时返回 None。"""
    parts: list[str] = []
    current: list[str] = []
    i = 0
    quote: str | None = None
    while i < len(command):
        char = command[i]
        if quote == "'":
            current.append(char)
            if char == "'":
                quote = None
            i += 1
            continue
        if char == "\\":
            if i + 1 >= len(command) or command[i + 1] in "\n\r":
                return None
            current.extend(command[i:i + 2])
            i += 2
            continue
        if quote == '"':
            if char == '`' or command.startswith("$(", i):
                return None
            current.append(char)
            if char == '"':
                quote = None
            i += 1
            continue
        if char in "'\"":
            quote = char
            current.append(char)
            i += 1
            continue
        if char in "<>\n\r`" or command.startswith(("$(", "$'", '$"', "|&"), i):
            return None
        if char == "&" and not command.startswith("&&", i):
            return None
        if char in ";|&":
            segment = "".join(current).strip()
            if segment:
                parts.append(segment)
            current = []
            i += 2 if command.startswith(("&&", "||"), i) else 1
            continue
        current.append(char)
        i += 1
    if quote:
        return None
    segment = "".join(current).strip()
    if segment:
        parts.append(segment)
    return parts


def _fallback_shell_candidates(command: str) -> Iterator[str]:
    """提取明显的命令边界供底线规则检查。"""
    start = skip_until = 0
    quote: str | None = None
    substitutions: list[tuple[str, str | None]] = []
    for match in re.finditer(r"""\$\(|[\\'"();&|`\r\n]""", command):
        marker = match.group()
        if match.start() < skip_until:
            continue
        if quote == "'":
            if marker == "'":
                quote = None
            continue
        if marker == "\\":
            skip_until = match.end() + 1
            continue
        if marker == '"' or (marker == "'" and quote is None):
            quote = None if quote else marker
            continue

        closing = quote is None and bool(substitutions) and marker == substitutions[-1][0]
        if closing:
            _, quote = substitutions.pop()
        elif marker in ("$(", "`") or (marker == "(" and quote is None):
            substitutions.append(("`" if marker == "`" else ")", quote))
            quote = None
        elif quote is not None:
            continue

        yield command[start:match.start()]
        # 展开结束后的文字可能仍是同一个词，不视为新命令。
        start = match.start() if closing else match.end()
    yield command[start:]


# ---------------------------------------------------------------------------
# 2. 默认规则表与 Safety Floor（自杀性命令与凭证绝对底线）
# ---------------------------------------------------------------------------

# 规则从宽到严，后面的危险参数例外覆盖前面的只读放行。
DEFAULT_SHELL_RULES: tuple[tuple[str, PermissionEffect], ...] = (
    ("git status *", PermissionEffect.ALLOW),
    ("git diff *", PermissionEffect.ALLOW),
    ("git log *", PermissionEffect.ALLOW),
    ("git show *", PermissionEffect.ALLOW),
    ("ls *", PermissionEffect.ALLOW),
    ("dir *", PermissionEffect.ALLOW),
    ("pwd *", PermissionEffect.ALLOW),
    ("cat *", PermissionEffect.ALLOW),
    ("head *", PermissionEffect.ALLOW),
    ("tail *", PermissionEffect.ALLOW),
    ("grep *", PermissionEffect.ALLOW),
    ("rg *", PermissionEffect.ALLOW),
    ("find *", PermissionEffect.ALLOW),
    ("echo *", PermissionEffect.ALLOW),
    ("wc *", PermissionEffect.ALLOW),
    ("which *", PermissionEffect.ALLOW),
    ("whoami *", PermissionEffect.ALLOW),
    ("date *", PermissionEffect.ALLOW),
    ("python --version", PermissionEffect.ALLOW),
    ("python3 --version", PermissionEffect.ALLOW),
    ("uv --version", PermissionEffect.ALLOW),
    ("node --version", PermissionEffect.ALLOW),
    ("git* --output*", PermissionEffect.ASK),
    ("git* --ext-diff*", PermissionEffect.ASK),
    ("git* --textconv*", PermissionEffect.ASK),
    ("git* --exec*", PermissionEffect.ASK),
    ("git* --paginate*", PermissionEffect.ASK),
    ("git -c*", PermissionEffect.ASK),
    ("git* --config-env*", PermissionEffect.ASK),
    ("find* -exec*", PermissionEffect.ASK),
    ("find* -execdir*", PermissionEffect.ASK),
    ("find* -ok*", PermissionEffect.ASK),
    ("find* -okdir*", PermissionEffect.ASK),
    ("find* -delete*", PermissionEffect.ASK),
    ("find* -fls*", PermissionEffect.ASK),
    ("find* -fprint*", PermissionEffect.ASK),
    ("rg* --pre*", PermissionEffect.ASK),
)

# 毁灭性自杀命令底线（无论在什么模式下，均硬编码绝对拒绝）
SAFETY_FLOOR_PATTERNS = [
    "rm -rf *",
    "rm -fr *",
    "rm -r -f *",
    "rm -f -r *",
    "rm -rf /*",
    "rm -fr /*",
    "rm -r -f /*",
    "rm -f -r /*",
    "rm -rf ~*",
    "rm -fr ~*",
    "rm -r -f ~*",
    "rm -f -r ~*",
    "rm -r /*",
    "rm -r ~*",
    "rm -rf $HOME*",
    "diskutil erase*",
    "diskutil partitiondisk*",
    "mkfs*",
    "dd of=/dev/*",
    "> /dev/*",
    ":(){ :|:& };:",
]

# 高危/越权/敏感凭证访问模式（在所有模式下均由底线拦截）
SENSITIVE_COMMAND_REGEXES = [
    re.compile(r"\brm\s+.*(?:-[a-zA-Z]*[rR]|--recursive)", re.IGNORECASE),
    re.compile(r"(?:^|[\s/\"\'])\.env(?:\.[a-zA-Z0-9_\-]+)?(?:$|[\s/\"\'])", re.IGNORECASE),
    re.compile(
        r"(?:~/\.ssh|/etc/passwd|/etc/shadow|/etc/sudoers|\bid_rsa|\bid_ed25519|\bid_ecdsa|\bid_dsa)",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:sudo|visudo|chown)\b|\bchmod\s+.*777\b", re.IGNORECASE),
]

_COMPILED_SHELL_RULES = tuple(
    (pattern_to_regex(pattern), effect) for pattern, effect in DEFAULT_SHELL_RULES
)
_COMPILED_SAFETY_FLOOR = tuple(
    pattern_to_regex(pattern, ignore_case=True) for pattern in SAFETY_FLOOR_PATTERNS
)
_COMPILED_MANUAL_RULES = ((pattern_to_regex("*"), PermissionEffect.ASK),)


def evaluate_rules(
    command: str,
    rules: tuple[tuple[re.Pattern, PermissionEffect], ...],
    *,
    fallback: PermissionEffect = PermissionEffect.ASK,
) -> PermissionEffect:
    """按最后命中优先匹配规则，未命中时采用传入的基础判定。"""
    for regex, effect in reversed(rules):
        if regex.match(command.strip()):
            return effect
    return fallback


_GIT_BRANCH_READ_ONLY_FLAGS = frozenset({
    "--list", "-l", "--show-current", "-a", "--all", "-r", "--remotes", "-v", "-vv", "--verbose",
})
_GIT_BRANCH_FILTER_FLAGS = frozenset({
    "--contains", "--no-contains", "--merged", "--no-merged", "--points-at",
})


def is_read_only_git_branch_args(args: list[str]) -> bool:
    """移植 Letta Code 233c003 的 isReadOnlyGitBranchArgs。"""
    if not args:
        return True

    saw_read_only = saw_list = False
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if not arg:
            continue
        if arg in _GIT_BRANCH_READ_ONLY_FLAGS:
            saw_list = saw_list or arg in ("--list", "-l")
        elif arg == "--format":
            if i == len(args):
                return False
            i += 1
        elif arg.startswith("--format="):
            pass
        elif arg in _GIT_BRANCH_FILTER_FLAGS:
            if i < len(args) and not args[i].startswith("-"):
                i += 1
        elif not (saw_list and not arg.startswith("-")):
            return False
        saw_read_only = True
    return saw_read_only


# ---------------------------------------------------------------------------
# 3. 敏感凭证路径校验
# ---------------------------------------------------------------------------

SENSITIVE_EXACT_NAMES = {
    ".env",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
}

SENSITIVE_SUFFIXES = (
    ".pem",
    ".key",
)

_SHELL_STARTUP_FILES = (
    ".zshrc", ".zprofile", ".zshenv", ".zlogin",
    ".bashrc", ".bash_profile", ".bash_login", ".profile",
)


def _is_private_write_path(resolved: Path, *, task_material: bool) -> bool:
    return (
        resolved.name.casefold() in _SHELL_STARTUP_FILES
        or (not task_material and resolved.is_relative_to((Path.home() / ".palbot").resolve()))
    )


def is_sensitive_path(path: Path | str) -> bool:
    """检查是否属于受保护的敏感凭证路径。放行 .env.example 模板与业务 .jsonl 文件。"""
    p = Path(path)
    name = p.name.casefold()

    # 1. 明确放行 .env.example
    if name == ".env.example":
        return False

    # 2. 拦截敏感系统目录
    for part in p.parts:
        if part.casefold() in (".git", ".ssh"):
            return True

    # 3. 拦截精确敏感名
    if name in SENSITIVE_EXACT_NAMES:
        return True

    # 4. 拦截各类 .env 变种（如 .env.local, prod.env 等）
    if name == ".env" or name.startswith(".env.") or name.endswith(".env"):
        return True

    # 5. 拦截私钥后缀
    if name.endswith(SENSITIVE_SUFFIXES):
        return True

    # 6. 拦截 SSH 密钥变种
    if any(name.startswith(k) for k in ("id_rsa", "id_ed25519", "id_ecdsa", "id_dsa")):
        return True

    return False


# ---------------------------------------------------------------------------
# 4. 本会话精确审批记忆
# ---------------------------------------------------------------------------

class SessionApprovals:
    """记住当前工作区已批准的完整命令与文件操作。"""

    def __init__(self) -> None:
        self._commands: set[str] = set()
        self._paths: set[tuple[str, str]] = set()
        self._searches: set[str] = set()
        self._fetches: set[str] = set()

    def allow_command(self, command: str) -> None:
        self._commands.add(command.strip())

    def is_command_allowed(self, command: str) -> bool:
        return command.strip() in self._commands

    def allow_path(self, action: str, resolved_path: str) -> None:
        self._paths.add((action, resolved_path))

    def is_path_allowed(self, action: str, resolved_path: str) -> bool:
        return (action, resolved_path) in self._paths

    def allow_search(self, query: str) -> None:
        self._searches.add(query.strip())

    def is_search_allowed(self, query: str) -> bool:
        return query.strip() in self._searches

    def allow_fetch(self, url: str) -> None:
        self._fetches.add(url.strip())

    def is_fetch_allowed(self, url: str) -> bool:
        return url.strip() in self._fetches

    def clear(self) -> None:
        self._commands.clear()
        self._paths.clear()
        self._searches.clear()
        self._fetches.clear()


# ---------------------------------------------------------------------------
# 5. 全工具统一权限决策引擎（Unified Tool Evaluator）
# ---------------------------------------------------------------------------

class ToolPolicyEvaluator:
    """统一评估工具调用权限（run_shell、文件工具、web_search 与 web_fetch）。"""

    def __init__(
        self,
        mode: str = "default",
        workspace: Path | str | None = None,
        memory: SessionApprovals | None = None,
    ) -> None:
        self.mode = mode.lower()
        path = Path(workspace).expanduser() if workspace is not None else Path.cwd()
        self.workspace = path.resolve()
        self.memory = memory if memory is not None else SessionApprovals()

    def is_safety_floor_command(self, command: str) -> bool:
        cmd = command.strip()
        for regex in _COMPILED_SAFETY_FLOOR:
            if regex.match(cmd):
                return True
        return False

    def is_sensitive_command(self, command: str) -> bool:
        # 只豁免模板文件名，同一命令中的其他敏感路径继续检查。
        cmd = re.sub(
            r"""(^|[\s/"'])\.env\.example(?=$|[\s/"'])""",
            r"\1env_example_placeholder",
            command.strip(),
            flags=re.IGNORECASE,
        )
        return any(rgx.search(cmd) for rgx in SENSITIVE_COMMAND_REGEXES)

    def evaluate(
        self, tool_name: str, resource: str, *, task_material: bool = False,
    ) -> PermissionEffect:
        """核心统一评估函数。"""
        if tool_name == "browser_action":
            # Chrome ref 无法证明点击或输入没有业务副作用，所有模式都需单次确认。
            return PermissionEffect.ASK
        if tool_name == "browser_read":
            return PermissionEffect.ASK if self.mode == "manual" else PermissionEffect.ALLOW
        segments: list[str] | None = None
        words: list[list[str]] | None = None
        unquoted: list[str] | None = None
        # 1. Safety Floor 底线检查（任何模式绝对拒绝）
        if tool_name == "run_shell":
            if self.is_safety_floor_command(resource) or self.is_sensitive_command(resource):
                return PermissionEffect.DENY
            segments = split_shell_segments(resource.strip())
            if segments:
                try:
                    words = [shlex.split(segment) for segment in segments]
                    unquoted = [" ".join(items) for items in words]
                except ValueError:
                    pass
                candidates = (*segments, *(unquoted or ()))
                if any(
                    self.is_safety_floor_command(segment) or self.is_sensitive_command(segment)
                    for segment in candidates
                ):
                    return PermissionEffect.DENY
            boundary_inputs = (resource,) if segments is None else segments
            if any(
                self.is_safety_floor_command(candidate)
                for segment in boundary_inputs
                for candidate in _fallback_shell_candidates(segment)
            ):
                return PermissionEffect.DENY
        elif tool_name in ("read_file", "write_file", "edit_file"):
            resolved = Path(resource).expanduser()
            if not resolved.is_absolute():
                resolved = self.workspace / resolved
            resolved = resolved.resolve()
            if is_sensitive_path(resolved):
                return PermissionEffect.DENY

        # 2. Turbo 模式全速放行
        if self.mode == "turbo":
            return PermissionEffect.ALLOW

        # 3. 基础拒绝仍优先，精确授权只覆盖需要询问的操作。
        if tool_name == "run_shell":
            all_allowed = False
            if segments and words is not None and unquoted is not None:
                base = _COMPILED_MANUAL_RULES if self.mode == "manual" else _COMPILED_SHELL_RULES
                all_allowed = True
                for raw, tokens, normalized in zip(segments, words, unquoted, strict=True):
                    fallback = PermissionEffect.ASK
                    if (
                        self.mode == "default"
                        and tokens[:2] == ["git", "branch"]
                        and is_read_only_git_branch_args(tokens[2:])
                    ):
                        fallback = PermissionEffect.ALLOW
                    effects = (
                        evaluate_rules(raw, base, fallback=fallback),
                        evaluate_rules(normalized, base, fallback=fallback),
                    )
                    if PermissionEffect.DENY in effects:
                        return PermissionEffect.DENY
                    if PermissionEffect.ASK in effects:
                        all_allowed = False
            if all_allowed or self.memory.is_command_allowed(resource):
                return PermissionEffect.ALLOW

        if tool_name in ("read_file", "write_file", "edit_file"):
            action = "read" if tool_name == "read_file" else "edit"
            needs_approval = self.mode == "manual" or (
                self.mode == "default" and action == "edit"
                and _is_private_write_path(resolved, task_material=task_material)
            )
            if not needs_approval or self.memory.is_path_allowed(action, str(resolved)):
                return PermissionEffect.ALLOW

        if tool_name == "web_search" and self.memory.is_search_allowed(resource):
            return PermissionEffect.ALLOW
        if tool_name == "web_fetch" and self.memory.is_fetch_allowed(resource):
            return PermissionEffect.ALLOW

        return PermissionEffect.ASK
