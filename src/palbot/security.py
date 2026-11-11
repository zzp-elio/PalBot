"""安全与权限控制模块。

Mode 判断动作是放行、询问还是拒绝；工作区范围由可选沙箱处理。
1. manual：工具操作需审批，安全底线仍拒绝；
2. default：常见只读命令放行，复合命令逐段判断，重定向、命令替换和危险参数需审批；
   文件工具放行非敏感路径，审批记忆沿用既有优先级；
3. turbo：全速放行，但安全底线仍拒绝。
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shlex
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path

# OpenCode shell/parse.ts 的前缀长度；uv 系列由 PalBot 补充。
ARITY: dict[str, int] = {
    "cat": 1, "cd": 1, "chmod": 1, "chown": 1, "cp": 1, "echo": 1, "env": 1,
    "export": 1, "grep": 1, "kill": 1, "killall": 1, "ln": 1, "ls": 1, "mkdir": 1,
    "mv": 1, "ps": 1, "pwd": 1, "rm": 1, "rmdir": 1, "sleep": 1, "source": 1,
    "tail": 1, "touch": 1, "unset": 1, "which": 1,
    "aws": 3, "az": 3, "bazel": 2, "brew": 2, "bun": 2, "bun run": 3, "bun x": 3,
    "cargo": 2, "cargo add": 3, "cargo run": 3, "cdk": 2, "cf": 2, "cmake": 2,
    "composer": 2, "consul": 2, "consul kv": 3, "crictl": 2, "deno": 2,
    "deno task": 3, "doctl": 3, "docker": 2, "docker builder": 3, "docker compose": 3,
    "docker container": 3, "docker image": 3, "docker network": 3, "docker volume": 3,
    "eksctl": 2, "eksctl create": 3, "firebase": 2, "flyctl": 2, "gcloud": 3, "gh": 3,
    "git": 2, "git config": 3, "git remote": 3, "git stash": 3, "go": 2, "gradle": 2,
    "helm": 2, "heroku": 2, "hugo": 2, "ip": 2, "ip addr": 3, "ip link": 3,
    "ip netns": 3, "ip route": 3, "kind": 2, "kind create": 3, "kubectl": 2,
    "kubectl kustomize": 3, "kubectl rollout": 3, "kustomize": 2, "make": 2, "mc": 2,
    "mc admin": 3, "minikube": 2, "mongosh": 2, "mysql": 2, "mvn": 2, "ng": 2,
    "npm": 2, "npm exec": 3, "npm init": 3, "npm run": 3, "npm view": 3, "npx": 2,
    "nvm": 2, "nx": 2, "openssl": 2, "openssl req": 3, "openssl x509": 3, "pip": 2,
    "pipenv": 2, "pnpm": 2, "pnpm dlx": 3, "pnpm exec": 3, "pnpm run": 3, "poetry": 2,
    "podman": 2, "podman container": 3, "podman image": 3, "psql": 2, "pulumi": 2,
    "pulumi stack": 3, "python": 2, "pyenv": 2, "rake": 2, "rbenv": 2, "redis-cli": 2,
    "rustup": 2, "serverless": 2, "sfdx": 3, "skaffold": 2, "sls": 2, "sst": 2,
    "swift": 2, "systemctl": 2, "terraform": 2, "terraform workspace": 3, "tmux": 2,
    "turbo": 2, "ufw": 2, "vault": 2, "vault auth": 3, "vault kv": 3, "vercel": 2,
    "volta": 2, "wp": 2, "yarn": 2, "yarn dlx": 3, "yarn run": 3,
    "uv": 2, "uv run": 3, "uvx": 2,  # PalBot 补充
}
PREFIX_LENGTH = max(ARITY.values())

# Codex 的 Unix 禁用建议，另补充 uv run 相关前缀。
BANNED_PREFIXES: frozenset[tuple[str, ...]] = frozenset({
    ("bash",), ("bash", "-c"), ("bash", "-lc"),
    ("sh",), ("sh", "-c"), ("sh", "-lc"),
    ("zsh",), ("zsh", "-c"), ("zsh", "-lc"),
    ("Rscript",), ("bun",), ("bun", "-e"), ("bun", "run"),
    ("dash",), ("dash", "-c"), ("deno",), ("deno", "eval"), ("env",),
    ("fish",), ("fish", "-c"), ("git",), ("julia",), ("julia", "-e"),
    ("ksh",), ("ksh", "-c"), ("lua",), ("lua", "-e"), ("node",),
    ("node", "-e"), ("nodejs",), ("nodejs", "-e"), ("npm", "run"),
    ("osascript",), ("perl",), ("perl", "-e"), ("php",), ("php", "-r"),
    ("pnpm", "run"), ("pypy",), ("pypy3",), ("python",), ("python", "-"),
    ("python", "-c"), ("python3",), ("python3", "-"), ("python3", "-c"),
    ("rm",), ("ruby",), ("ruby", "-e"), ("sudo",), ("yarn", "run"),
    ("uv", "run"), ("uv", "run", "python"), ("uv", "run", "python3"),
    ("uv", "run", "bash"), ("uv", "run", "sh"), ("uv", "run", "node"),
})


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
    """拆分受支持的简单复合命令；不能可靠判断的语法交给用户审批。"""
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


def command_prefix(tokens: list[str]) -> list[str]:
    """按 OpenCode 的 arity 表选择命令前缀。"""
    for length in range(len(tokens), 0, -1):
        arity = ARITY.get(" ".join(tokens[:length]))
        if arity is not None:
            return tokens[:arity]
    return tokens[:1]


def _executable_name(value: str) -> str:
    name = Path(value).name.lower()
    if re.fullmatch(r"python\d+(?:\.\d+)*", name):
        return "python3"
    return "Rscript" if name == "rscript" else name


def command_save_pattern(segment: str) -> str | None:
    """生成用户可见的持久授权；不能明确界定前缀时不提供总是允许。"""
    try:
        tokens = shlex.split(segment)
    except ValueError:
        return None
    if not tokens or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[0]):
        return None
    prefix = command_prefix(tokens[:PREFIX_LENGTH])
    required = max(ARITY.get(" ".join(prefix[:i]), 0) for i in range(1, len(prefix) + 1))
    if len(prefix) < required:
        return None
    if any(any(char in token for char in "*?$~") for token in prefix):
        return None
    name = _executable_name(prefix[0])
    normalized = (name, *prefix[1:])
    if normalized in BANNED_PREFIXES:
        return None
    if len(prefix) > 1 and name in {"python", "git", "uv", "uvx", "npm", "pnpm", "yarn", "bun"}:
        if prefix[1].startswith("-"):
            return None
    if name == "uvx" and len(prefix) > 1 and (_executable_name(prefix[1]),) in BANNED_PREFIXES:
        return None
    if len(prefix) > 2 and prefix[1] == "run":
        if name in {"uv", "npm", "pnpm", "yarn", "bun"} and prefix[2].startswith("-"):
            return None
        if name == "uv" and (_executable_name(prefix[2]),) in BANNED_PREFIXES:
            return None
    return f"{shlex.join(prefix)} *"


def save_patterns(command: str) -> list[str] | None:
    """对每个可识别的命令段给出拟记住的前缀。"""
    segments = split_shell_segments(command)
    if not segments:
        return None
    patterns: list[str] = []
    for segment in segments:
        pattern = command_save_pattern(segment)
        if pattern is None:
            return None
        if pattern not in patterns:
            patterns.append(pattern)
    return patterns


# ---------------------------------------------------------------------------
# 2. 默认规则表与 Safety Floor（自杀性命令与凭证绝对底线）
# ---------------------------------------------------------------------------

# 规则从宽到严，后面的危险参数例外覆盖前面的只读放行。
DEFAULT_SHELL_RULES: tuple[tuple[str, PermissionEffect], ...] = (
    ("*", PermissionEffect.ASK),
    ("git status *", PermissionEffect.ALLOW),
    ("git diff *", PermissionEffect.ALLOW),
    ("git log *", PermissionEffect.ALLOW),
    ("git show *", PermissionEffect.ALLOW),
    ("git branch *", PermissionEffect.ALLOW),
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
    ("git branch* -d*", PermissionEffect.ASK),
    ("git branch* -D*", PermissionEffect.ASK),
    ("git branch* --delete*", PermissionEffect.ASK),
    ("git branch* -m*", PermissionEffect.ASK),
    ("git branch* -M*", PermissionEffect.ASK),
    ("git branch* --move*", PermissionEffect.ASK),
    ("git branch* -c*", PermissionEffect.ASK),
    ("git branch* -C*", PermissionEffect.ASK),
    ("git branch* --copy*", PermissionEffect.ASK),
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
    command: str, rules: tuple[tuple[re.Pattern, PermissionEffect], ...]
) -> PermissionEffect:
    """按最后命中优先匹配规则，无匹配时交给用户审批。"""
    for regex, effect in reversed(rules):
        if regex.match(command.strip()):
            return effect
    return PermissionEffect.ASK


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
# 4. 按工作区保存审批记忆
# ---------------------------------------------------------------------------

class _CorruptApprovalStore(ValueError):
    """文件格式损坏，可以保留备份后重新开始。"""


class _UnsupportedApprovalStore(ValueError):
    """版本或工作区不匹配，不应覆盖原文件。"""


@contextmanager
def _lock_approval_store(path: Path) -> Iterator[None]:
    """让多个 PalBot 进程串行执行读取、合并和替换。"""
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    lock_path = path.with_suffix(".lock")
    with lock_path.open("a+b") as lock:
        os.fchmod(lock.fileno(), 0o600)
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


@dataclass
class ApprovalMemory:
    """工作区的已授权规则；path 为空时仅用于内存测试。"""

    rules: list[tuple[str, str]] = field(default_factory=list)
    path: Path | None = None
    workspace: Path | None = None
    store_dir: Path | None = None
    warning: str | None = None
    _available: bool = True
    _compiled: dict[str, list[tuple[re.Pattern, PermissionEffect]]] = field(
        default_factory=dict, init=False, repr=False,
    )
    _created: dict[tuple[str, str], str] = field(default_factory=dict, init=False, repr=False)

    def __post_init__(self) -> None:
        initial = list(self.rules)
        self.rules.clear()
        for action, pattern in initial:
            self._remember_rule(action, pattern, datetime.now().astimezone().isoformat())

    @property
    def can_persist(self) -> bool:
        """是否可以向用户提供跨重启的授权。"""
        return self.path is not None and self._available

    @classmethod
    def load(cls, workspace: Path | str, store_dir: Path | str | None = None) -> ApprovalMemory:
        """从工作区对应的文件加载记忆，不读取其他工作区的规则。"""
        ws = Path(workspace).expanduser().resolve()
        directory = Path(store_dir or Path.home() / ".palbot" / "permissions")
        directory = directory.expanduser().resolve()
        name = re.sub(r"[^\w.-]", "_", ws.name or "root")[:80] or "workspace"
        digest = hashlib.sha256(str(ws).encode("utf-8")).hexdigest()[:12]
        path = directory / f"{name}-{digest}.json"
        if path.is_relative_to(ws):
            return cls(
                workspace=ws, store_dir=directory, _available=False,
                warning="审批记忆目录位于工作区内，已禁用长期记住；仍可允许本次。",
            )
        memory = cls(path=path, workspace=ws, store_dir=directory)
        if not path.exists():
            return memory
        try:
            with _lock_approval_store(path):
                memory._merge_disk()
        except (OSError, _UnsupportedApprovalStore) as exc:
            memory._available = False
            memory.warning = f"无法加载审批记忆，已禁用长期记住：{exc}"
        return memory

    def _remember_rule(self, action: str, pattern: str, created: str) -> None:
        key = (action, pattern)
        if key not in self._created:
            self.rules.append(key)
            self._created[key] = created
            self._compiled.setdefault(action, []).append(
                (pattern_to_regex(pattern), PermissionEffect.ALLOW)
            )

    def _read_disk(self) -> tuple[list[tuple[str, str, str]], int]:
        assert self.path is not None and self.workspace is not None
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return [], 0
        except UnicodeDecodeError as exc:
            raise _CorruptApprovalStore("不是有效 UTF-8") from exc
        try:
            payload = json.loads(raw)
        except (json.JSONDecodeError, UnicodeError) as exc:
            raise _CorruptApprovalStore("不是有效 JSON") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("rules"), list):
            raise _CorruptApprovalStore("数据结构无效")
        if payload.get("version") != 1 or payload.get("workspace") != str(self.workspace):
            raise _UnsupportedApprovalStore("版本或工作区不匹配")
        records: list[tuple[str, str, str]] = []
        skipped = 0
        for item in payload["rules"]:
            if not isinstance(item, dict):
                skipped += 1
                continue
            action, pattern, created = item.get("action"), item.get("pattern"), item.get("created")
            if not all(isinstance(value, str) and value for value in (action, pattern, created)):
                skipped += 1
                continue
            if action not in {"run_shell", "read", "edit"}:
                skipped += 1
                continue
            records.append((action, pattern, created))
        return records, skipped

    def _backup_corrupt(self) -> None:
        assert self.path is not None
        base = self.path.with_name(self.path.name + ".corrupt")
        backup = base
        index = 1
        while backup.exists():
            backup = base.with_name(f"{base.name}.{index}")
            index += 1
        os.replace(self.path, backup)
        self.warning = f"审批记忆文件已损坏，已备份至 {backup}，本次从空开始。"

    def _merge_disk(self) -> None:
        try:
            records, skipped = self._read_disk()
        except _CorruptApprovalStore:
            self._backup_corrupt()
            return
        for action, pattern, created in records:
            self._remember_rule(action, pattern, created)
        if skipped:
            self.warning = f"审批记忆有 {skipped} 条无效规则，已跳过。"

    def _write_disk(self) -> None:
        assert self.path is not None and self.workspace is not None
        payload = {
            "version": 1,
            "workspace": str(self.workspace),
            "rules": [
                {"action": action, "pattern": pattern, "created": self._created[(action, pattern)]}
                for action, pattern in self.rules
            ],
        }
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.path.parent,
                prefix=f".{self.path.name}.", delete=False,
            ) as temp:
                temp_path = Path(temp.name)
                os.fchmod(temp.fileno(), 0o600)
                json.dump(payload, temp, ensure_ascii=False, indent=2)
                temp.write("\n")
            os.replace(temp_path, self.path)
        finally:
            if temp_path is not None:
                with suppress(OSError):
                    temp_path.unlink(missing_ok=True)

    def add(self, action: str, patterns: Sequence[str]) -> None:
        """立即记住规则；写盘失败时仅在当前运行期间有效。"""
        if action not in {"run_shell", "read", "edit"}:
            raise ValueError(f"未知审批动作：{action}")
        created = datetime.now().astimezone().isoformat(timespec="seconds")
        for pattern in patterns:
            if pattern:
                self._remember_rule(action, pattern, created)
        if self.path is None or not self._available:
            return
        try:
            with _lock_approval_store(self.path):
                self._merge_disk()
                self._write_disk()
        except _UnsupportedApprovalStore as exc:
            self._available = False
            self.warning = f"审批记忆未能保存，仅本次运行有效：{exc}"
        except OSError as exc:
            self.warning = f"审批记忆未能保存，仅本次运行有效：{exc}"

    def rules_for(self, action: str) -> list[str]:
        """返回指定动作的持久授权模式。"""
        return [pattern for rule_action, pattern in self.rules if rule_action == action]

    def compiled_for(self, action: str) -> tuple[tuple[re.Pattern, PermissionEffect], ...]:
        """返回预编译的已授权规则。"""
        return tuple(self._compiled.get(action, ()))

    def clear(self) -> None:
        """清空内存规则，不删除磁盘文件。"""
        self.rules.clear()
        self._compiled.clear()
        self._created.clear()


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

    def is_safety_floor_command(self, command: str) -> bool:
        cmd = command.strip()
        for regex in _COMPILED_SAFETY_FLOOR:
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
        segments: list[str] | None = None
        unquoted: list[str] | None = None
        canonical: list[str] | None = None
        # 1. Safety Floor 底线检查（任何模式绝对拒绝）
        if tool_name == "run_shell":
            if self.is_safety_floor_command(resource) or self.is_sensitive_command(resource):
                return PermissionEffect.DENY
            segments = split_shell_segments(resource.strip())
            if segments:
                try:
                    words = [shlex.split(segment) for segment in segments]
                    unquoted = [" ".join(items) for items in words]
                    canonical = [shlex.join(items) for items in words]
                except ValueError:
                    pass
                candidates = (*segments, *(unquoted or ()))
                if any(
                    self.is_safety_floor_command(segment) or self.is_sensitive_command(segment)
                    for segment in candidates
                ):
                    return PermissionEffect.DENY
        elif tool_name in ("read_file", "write_file", "edit_file"):
            resolved = Path(resource).expanduser()
            if not resolved.is_absolute():
                resolved = self.workspace / resolved
            resolved = resolved.resolve()
            stores = [Path.home() / ".palbot" / "permissions"]
            if self.memory.store_dir is not None:
                stores.append(self.memory.store_dir)
            if tool_name in ("write_file", "edit_file") and any(
                resolved.is_relative_to(store.resolve()) for store in stores
            ):
                return PermissionEffect.DENY
            if is_sensitive_path(resolved):
                return PermissionEffect.DENY

        # 2. Turbo 模式全速放行
        if self.mode == "turbo":
            return PermissionEffect.ALLOW

        # 3. 安全底线之后按每个命令段判断已有授权。
        if tool_name == "run_shell":
            if not segments or unquoted is None or canonical is None:
                return PermissionEffect.ASK
            base = _COMPILED_MANUAL_RULES if self.mode == "manual" else _COMPILED_SHELL_RULES
            saved = self.memory.compiled_for("run_shell")
            for raw, normalized, original_words in zip(segments, unquoted, canonical, strict=True):
                effects = (evaluate_rules(raw, base), evaluate_rules(normalized, base))
                if PermissionEffect.DENY in effects:
                    return PermissionEffect.DENY
                if evaluate_rules(original_words, saved) == PermissionEffect.ALLOW:
                    continue
                if any(effect != PermissionEffect.ALLOW for effect in effects):
                    return PermissionEffect.ASK
            return PermissionEffect.ALLOW

        if tool_name in ("read_file", "write_file", "edit_file"):
            if self.mode != "manual":
                return PermissionEffect.ALLOW
            action = "read" if tool_name == "read_file" else "edit"
            return evaluate_rules(str(resolved), self.memory.compiled_for(action))

        return PermissionEffect.ASK
