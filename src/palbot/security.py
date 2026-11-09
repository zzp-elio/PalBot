"""安全与权限控制模块。

借鉴 OpenCode 的通配符模式匹配（Wildcard Pattern Matching）与 open-duet 的 Safety Floor，
实现轻量、直白、无需重型 AST 依赖的三档分级权限拦截机制：
1. manual：所有操作均需审批；
2. default：常见只读命令免打扰放行，变动操作与未知命令需人工审批，敏感凭证拦截；
3. turbo：全速放行，但硬编码的 Safety Floor（自杀性命令）绝对阻断。
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path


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
    """将复合命令行按分号、&&、|| 拆分为独立的子命令，确保每个子命令独立受检。"""
    flat = command.replace("&&", ";").replace("||", ";")
    return [part.strip() for part in flat.split(";") if part.strip()]


# ---------------------------------------------------------------------------
# 2. 默认规则表与 Safety Floor（自杀性命令绝对底线）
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

# 高危/越权/敏感凭证访问模式（在 default 与 turbo 下均拦截）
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
# 3. 会话审批白名单缓存（消除审批疲劳）
# ---------------------------------------------------------------------------

@dataclass
class ApprovalMemory:
    """记录用户在当前会话中选择 [a] 记住的命令模式。"""
    remembered_patterns: set[str] = field(default_factory=set)

    def remember(self, pattern: str) -> None:
        self.remembered_patterns.add(pattern.strip())

    def is_remembered(self, command: str) -> bool:
        cmd = command.strip()
        for pat in self.remembered_patterns:
            if pattern_to_regex(pat).match(cmd):
                return True
        return False

    def clear(self) -> None:
        self.remembered_patterns.clear()


# ---------------------------------------------------------------------------
# 4. 命令分类器
# ---------------------------------------------------------------------------

class CommandClassifier:
    """负责判定 Shell 命令的权限效果（allow / ask / deny）。"""

    def __init__(
        self,
        mode: str = "default",
        custom_rules: list[tuple[str, str]] | None = None,
        memory: ApprovalMemory | None = None,
    ) -> None:
        self.mode = mode.lower()
        self.memory = memory if memory is not None else ApprovalMemory()
        self._safety_regexes = [pattern_to_regex(p) for p in SAFETY_FLOOR_PATTERNS]

        # 构建规则表：后配置优先
        self.rules: list[tuple[re.Pattern, str]] = []
        # 默认未知命令
        self.rules.append((pattern_to_regex("*"), "ask"))
        # 只读白名单
        for pat in DEFAULT_READONLY_PATTERNS:
            self.rules.append((pattern_to_regex(pat), "allow"))
        # 自定义规则
        if custom_rules:
            for pat, eff in custom_rules:
                self.rules.append((pattern_to_regex(pat), eff))

    def is_safety_floor_violation(self, command: str) -> bool:
        """检查单条命令是否命中自杀性绝对底线。"""
        cmd = command.strip()
        for regex in self._safety_regexes:
            if regex.match(cmd):
                return True
        return False

    def is_sensitive_command(self, command: str) -> bool:
        """检查是否访问 .env、私钥、系统关键目录或提权。"""
        cmd = command.strip()
        # 特别放行包含 .env.example 的命令（若不含其它敏感特征）
        env_variations = (".env.local", ".env.prod", "/.env")
        if ".env.example" in cmd and not any(k in cmd for k in env_variations):
            test_cmd = cmd.replace(".env.example", "env_example_placeholder")
            return any(rgx.search(test_cmd) for rgx in SENSITIVE_COMMAND_REGEXES)

        return any(rgx.search(cmd) for rgx in SENSITIVE_COMMAND_REGEXES)

    def evaluate_subcommand(self, sub_command: str) -> str:
        """评估单个子命令的权限。"""
        cmd = sub_command.strip()

        # 1. 任何模式下，首先检查 Safety Floor 与高危敏感指令
        if self.is_safety_floor_violation(cmd) or self.is_sensitive_command(cmd):
            return PermissionEffect.DENY.value

        # 2. 检查会话记忆
        if self.memory.is_remembered(cmd):
            return PermissionEffect.ALLOW.value

        # 3. 根据权限模式分流
        if self.mode == "manual":
            return PermissionEffect.ASK.value
        elif self.mode == "turbo":
            return PermissionEffect.ALLOW.value
        else:
            # default 模式：反向匹配规则列表（后匹配者优先）
            for regex, effect in reversed(self.rules):
                if regex.match(cmd):
                    return effect
            return PermissionEffect.ASK.value

    def evaluate(self, command: str) -> str:
        """评估复合命令（按管道/分号拆解，任一子命令不为 allow 即降级）。"""
        sub_cmds = split_commands(command)
        if not sub_cmds:
            return PermissionEffect.ALLOW.value

        has_ask = False
        for sub in sub_cmds:
            verdict = self.evaluate_subcommand(sub)
            if verdict == PermissionEffect.DENY.value:
                return PermissionEffect.DENY.value
            elif verdict == PermissionEffect.ASK.value:
                has_ask = True

        return PermissionEffect.ASK.value if has_ask else PermissionEffect.ALLOW.value


# ---------------------------------------------------------------------------
# 5. 路径守门器（PathGuard）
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
    ".crt",
    ".jsonl",  # 保护会话持久化历史
)


def is_sensitive_path(path: Path) -> bool:
    """检查是否属于受保护的敏感凭证路径。特别放行 .env.example 模板。"""
    name = path.name

    # 1. 明确放行 .env.example
    if name == ".env.example":
        return False

    # 2. 拦截目录
    for part in path.parts:
        if part in (".git", ".ssh"):
            return True

    # 3. 拦截精确敏感名
    if name in SENSITIVE_EXACT_NAMES:
        return True

    # 4. 拦截各类 .env 变种（如 .env.local, prod.env 等）
    if name == ".env" or name.startswith(".env.") or name.endswith(".env"):
        return True

    # 5. 拦截私钥/证书/审计后缀
    if name.endswith(SENSITIVE_SUFFIXES):
        return True

    # 6. 拦截 SSH 密钥变种
    if any(name.startswith(k) for k in ("id_rsa", "id_ed25519", "id_ecdsa", "id_dsa")):
        return True

    return False


def validate_workspace_path(path: Path | str, workspace: Path | str) -> Path:
    """严格解析路径，确保其位于工作区内且不属于敏感凭证。"""
    ws = Path(workspace).expanduser().resolve()
    target = Path(path).expanduser()
    if not target.is_absolute():
        target = ws / target
    resolved = target.resolve()

    # 检查工作区越界
    if not resolved.is_relative_to(ws):
        raise PermissionError(f"权限拒绝：路径越界访问沙箱外部：{resolved}")

    # 检查敏感凭证
    if is_sensitive_path(resolved) or is_sensitive_path(Path(path)):
        raise PermissionError(f"权限拒绝：禁止访问敏感凭证或受保护文件：{resolved.name}")

    return resolved
