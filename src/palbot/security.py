"""安全与权限控制模块。

借鉴 OpenCode 的通配符模式匹配、open-duet 的 Shell 操作符阻断与 nanobot 的多根目录白名单，
实现直白、健壮、全工具统一的三档分级权限拦截机制：
1. manual：所有变动与执行操作均需人机审批；
2. default：常规只读与安全操作自动放行，拼接命令、外部写操作与未知指令需人机审批；
3. turbo：全速放行，但硬编码的 Safety Floor（自杀性命令与敏感凭证）绝对阻断。
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

# 带子命令的常见多级 CLI 工具（记录白名单时至少保留 2 个词，避免宽泛放行如 git *）
SUBCOMMAND_TOOLS = {
    "git",
    "npm",
    "pnpm",
    "yarn",
    "cargo",
    "brew",
    "docker",
    "pip",
    "uv",
}


class PermissionEffect(StrEnum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


# ---------------------------------------------------------------------------
# 1. 通配符模式匹配器（参考 OpenCode Wildcard.ts，利用 Python fnmatch 实现）
# ---------------------------------------------------------------------------

def pattern_to_regex(pattern: str) -> re.Pattern:
    """把通配符模式（如 'git *'）转换为严格首尾锚定的正则表达式。

    - 若以 ' *' 结尾（如 'git *'），自动支持匹配无参数的根命令（如 'git' 与 'git status'）。
    """
    normalized = pattern.strip()
    if normalized.endswith(" *"):
        prefix = normalized[:-2]
        regex_prefix = fnmatch.translate(prefix)
        regex_full = fnmatch.translate(normalized)
        combined = f"(?:{regex_prefix}|{regex_full})"
        return re.compile(combined, re.IGNORECASE)
    return re.compile(fnmatch.translate(normalized), re.IGNORECASE)


def split_commands(command: str) -> list[str]:
    """将复合命令行按分号、&&、|| 拆分为子命令，但严格保护单双引号内的操作符不被腰斩。"""
    if not command.strip():
        return []
    parts: list[str] = []
    current: list[str] = []
    i = 0
    quote: str | None = None
    n = len(command)
    while i < n:
        char = command[i]
        if quote:
            if char == quote:
                quote = None
            current.append(char)
            i += 1
            continue
        if char in "'\"":
            quote = char
            current.append(char)
            i += 1
            continue
        if char == ";":
            sub = "".join(current).strip()
            if sub:
                parts.append(sub)
            current = []
            i += 1
            continue
        if command.startswith("&&", i) or command.startswith("||", i):
            sub = "".join(current).strip()
            if sub:
                parts.append(sub)
            current = []
            i += 2
            continue
        current.append(char)
        i += 1

    sub = "".join(current).strip()
    if sub:
        parts.append(sub)
    return parts


def has_unquoted_shell_operators(command: str) -> bool:
    """检查命令是否包含未被引号包裹的 Shell 拼接/管道/重定向操作符。

    借鉴 open-duet 的 _has_shell_operators 设计：
    引号内部的分号与管道符（如 'import sys; print(1)'）是安全的字面量；
    只有当操作符暴露在引号外部时（如 a && b 或 a; b），才属于复合命令。
    """
    i = 0
    quote: str | None = None
    n = len(command)
    while i < n:
        char = command[i]
        if quote == "'":
            if char == "'":
                quote = None
            i += 1
            continue
        if char == "\\":
            i += 2
            continue
        if quote == '"':
            if char == '"':
                quote = None
            elif char == "`" or command.startswith("$(", i):
                return True
            i += 1
            continue
        if char in "'\"":
            quote = char
            i += 1
            continue
        # 引号外的控制操作符
        if char in ";|&<>\n\r`" or command.startswith("$(", i):
            return True
        i += 1
    return quote is not None


def extract_command_prefix(command: str) -> str:
    """根据命令性质智能提取适度粒度的记忆前缀，防止过度宽泛放行（如 git *）。"""
    words = command.strip().split()
    if not words:
        return "*"
    first = words[0]
    if first in SUBCOMMAND_TOOLS and len(words) >= 2 and not words[1].startswith("-"):
        return f"{first} {words[1]} *"
    return f"{first} *"


# ---------------------------------------------------------------------------
# 2. 默认规则表与 Safety Floor（自杀性命令与凭证绝对底线）
# ---------------------------------------------------------------------------

# 常见安全只读命令通配符
DEFAULT_READONLY_PATTERNS = [
    "git status*",
    "git diff*",
    "git log*",
    "git branch*",
    "git show*",
    "ls*",
    "dir*",
    "cat *",
    "head *",
    "tail *",
    "pwd*",
    "grep *",
    "find *",
    "echo *",
    "which *",
    "whoami*",
    "date*",
    "python --version*",
    "python3 --version*",
    "uv --version*",
    "node --version*",
]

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


def is_sensitive_path(path: Path | str) -> bool:
    """检查是否属于受保护的敏感凭证路径。放行 .env.example 模板与业务 .jsonl 文件。"""
    p = Path(path)
    name = p.name

    # 1. 明确放行 .env.example
    if name == ".env.example":
        return False

    # 2. 拦截敏感系统目录
    for part in p.parts:
        if part in (".git", ".ssh"):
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
# 4. 会话审批记忆（ApprovalMemory）
# ---------------------------------------------------------------------------

@dataclass
class ApprovalMemory:
    """记录用户在当前会话中选择 [a] 记住的命令模式与已授权的外部目录。"""
    remembered_commands: set[str] = field(default_factory=set)
    extra_allowed_roots: set[Path] = field(default_factory=set)

    def remember(self, pattern: str) -> None:
        """兼容接口：记忆 Shell 命令模式。"""
        self.remember_command(pattern)

    def remember_command(self, pattern: str) -> None:
        self.remembered_commands.add(pattern.strip())

    def is_remembered(self, command: str) -> bool:
        """兼容接口：检查 Shell 命令是否已被记住。"""
        return self.is_command_remembered(command)

    def is_command_remembered(self, command: str) -> bool:
        cmd = command.strip()
        for pat in self.remembered_commands:
            if pattern_to_regex(pat).match(cmd):
                return True
        return False

    def remember_directory(self, path: Path | str) -> None:
        p = Path(path).expanduser().resolve()
        if p.is_file():
            p = p.parent
        self.extra_allowed_roots.add(p)

    def is_directory_remembered(self, path: Path | str) -> bool:
        p = Path(path).expanduser().resolve()
        for root in self.extra_allowed_roots:
            if p == root or p.is_relative_to(root):
                return True
        return False

    def clear(self) -> None:
        self.remembered_commands.clear()
        self.extra_allowed_roots.clear()


# ---------------------------------------------------------------------------
# 5. 全工具统一权限决策引擎（Unified Tool Evaluator）
# ---------------------------------------------------------------------------

class ToolPolicyEvaluator:
    """统一评估所有工具调用的权限策略（run_shell / read_file / write_file / edit_file）。"""

    def __init__(
        self,
        mode: str = "default",
        workspace: Path | str | None = None,
        memory: ApprovalMemory | None = None,
        workspace_dir: Path | str | None = None,
    ) -> None:
        self.mode = mode.lower()
        ws = workspace if workspace is not None else workspace_dir
        self.workspace = (
            Path(ws).expanduser().resolve() if ws is not None else Path.cwd().resolve()
        )
        self.memory = memory if memory is not None else ApprovalMemory()
        self._safety_cmd_regexes = [pattern_to_regex(p) for p in SAFETY_FLOOR_PATTERNS]
        self._readonly_cmd_regexes = [pattern_to_regex(p) for p in DEFAULT_READONLY_PATTERNS]

    def is_safety_floor_command(self, command: str) -> bool:
        cmd = command.strip()
        for regex in self._safety_cmd_regexes:
            if regex.match(cmd):
                return True
        return False

    def is_sensitive_command(self, command: str) -> bool:
        cmd = command.strip()
        if ".env.example" in cmd and not any(
            k in cmd for k in (".env.local", ".env.prod", "/.env")
        ):
            test_cmd = cmd.replace(".env.example", "env_example_placeholder")
            return any(rgx.search(test_cmd) for rgx in SENSITIVE_COMMAND_REGEXES)
        return any(rgx.search(cmd) for rgx in SENSITIVE_COMMAND_REGEXES)

    def evaluate(self, tool_name: str, resource: str) -> PermissionEffect:
        """核心统一评估函数。"""
        # 1. Safety Floor 底线检查（任何模式绝对拒绝）
        if tool_name == "run_shell":
            if self.is_safety_floor_command(resource) or self.is_sensitive_command(resource):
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

        # 3. Manual 模式全量人工审批
        if self.mode == "manual":
            return PermissionEffect.ASK

        # 4. Default 模式分流判定
        if tool_name == "run_shell":
            cmd = resource.strip()
            # 检查会话记忆
            if self.memory.is_command_remembered(cmd):
                return PermissionEffect.ALLOW
            # 如果有未加引号的 Shell 拼接符，禁止模糊匹配放行，必须审批
            if has_unquoted_shell_operators(cmd):
                return PermissionEffect.ASK
            # 单命令只读白名单匹配
            for regex in self._readonly_cmd_regexes:
                if regex.match(cmd):
                    return PermissionEffect.ALLOW
            return PermissionEffect.ASK

        elif tool_name == "read_file":
            # 读操作：非敏感文件在 Default 模式下直接放行（对齐 OpenCode V2）
            return PermissionEffect.ALLOW

        elif tool_name in ("write_file", "edit_file"):
            resolved = Path(resource).expanduser()
            if not resolved.is_absolute():
                resolved = self.workspace / resolved
            resolved = resolved.resolve()
            # 工作区内写操作直接放行
            if resolved.is_relative_to(self.workspace):
                return PermissionEffect.ALLOW
            # 工作区外写操作：若在记忆的外部目录中放行，否则 ask
            if self.memory.is_directory_remembered(resolved):
                return PermissionEffect.ALLOW
            return PermissionEffect.ASK

        return PermissionEffect.ASK


# ---------------------------------------------------------------------------
# 6. 兼容性封装（供既有模块直接调用）
# ---------------------------------------------------------------------------

class CommandClassifier:
    """Shell 命令分类器兼容封装。"""

    def __init__(
        self,
        mode: str = "default",
        custom_rules: list[tuple[str, str]] | None = None,
        memory: ApprovalMemory | None = None,
    ) -> None:
        self.mode = mode.lower()
        self.memory = memory if memory is not None else ApprovalMemory()
        self.evaluator = ToolPolicyEvaluator(mode=self.mode, memory=self.memory)

    def evaluate(self, command: str) -> str:
        return self.evaluator.evaluate("run_shell", command).value

    def is_safety_floor_violation(self, command: str) -> bool:
        return self.evaluator.is_safety_floor_command(command)

    def is_sensitive_command(self, command: str) -> bool:
        return self.evaluator.is_sensitive_command(command)


def validate_workspace_path(path: Path | str, workspace: Path | str) -> Path:
    """严格解析路径，确保其位于工作区内且不属于敏感凭证。"""
    ws = Path(workspace).expanduser().resolve()
    target = Path(path).expanduser()
    if not target.is_absolute():
        target = ws / target
    resolved = target.resolve()

    if not resolved.is_relative_to(ws):
        raise PermissionError(f"权限拒绝：路径越界访问沙箱外部：{resolved}")

    if is_sensitive_path(resolved) or is_sensitive_path(Path(path)):
        raise PermissionError(f"权限拒绝：禁止访问敏感凭证或受保护文件：{resolved.name}")

    return resolved
