"""发现用户级技能，只把元数据放进模型清单。"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from html import escape
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path

import yaml

from palbot.logs import event

logger = logging.getLogger(__name__)
MAX_CATALOG_CHARS = 8000
_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_INTRO = (
    "下面的 skill 是针对特定任务的操作说明。任务和某个 skill 的描述匹配时，"
    "先用 read_file 读它的 SKILL.md 全文，再按说明做。"
    "相对路径按 SKILL.md 所在目录解析，工具调用一律用绝对路径。"
    "skill 里的脚本用 run_shell 运行。\n<available_skills>\n"
)
_END = "</available_skills>"


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    path: Path


def default_skills_dir() -> Path:
    """返回当前用户的技能目录。"""
    return Path.home() / ".palbot" / "skills"


def _frontmatter(path: Path) -> Mapping:
    with path.open(encoding="utf-8-sig") as stream:
        if stream.readline().rstrip() != "---":
            raise ValueError("缺少 YAML frontmatter")
        lines = []
        for line in stream:
            if line.rstrip() == "---":
                break
            lines.append(line)
        else:
            raise ValueError("YAML frontmatter 没有结束分隔线")
    metadata = yaml.safe_load("".join(lines))
    if not isinstance(metadata, Mapping):
        raise ValueError("YAML frontmatter 必须是映射")
    return metadata


def load_skills(root: Path) -> tuple[list[Skill], list[str]]:
    """只扫描一层，按目录名决定重名顺序，按技能名输出。"""
    skills: dict[str, Skill] = {}
    warnings: list[str] = []
    try:
        root = root.resolve()
        directories = sorted(root.iterdir())
    except FileNotFoundError:
        return [], []
    except (OSError, RuntimeError) as exc:
        return [], [f"{root}：无法扫描技能目录（{type(exc).__name__}）"]

    for directory in directories:
        if directory.name.startswith("."):
            continue
        path = directory / "SKILL.md"
        try:
            if not directory.is_dir():
                continue
            resolved = path.resolve()
            if not directory.resolve().is_relative_to(root) or not resolved.is_relative_to(root):
                raise ValueError("符号链接指向技能目录之外")
            if not resolved.is_file():
                continue
            metadata = _frontmatter(resolved)
            description = metadata.get("description")
            if not isinstance(description, str) or not description.strip():
                raise ValueError("缺少有效的 description")
        except yaml.YAMLError:
            warnings.append(f"{path}：YAML frontmatter 解析失败")
            continue
        except (OSError, RuntimeError, UnicodeError) as exc:
            warnings.append(f"{path}：无法读取（{type(exc).__name__}）")
            continue
        except ValueError as exc:
            warnings.append(f"{path}：{exc}")
            continue

        raw_name = metadata.get("name", directory.name)
        name = str(raw_name)
        problems = []
        if not isinstance(raw_name, str) or len(name) > 64 or not _NAME.fullmatch(name):
            problems.append("name 不符合命名规则")
        if name != directory.name:
            problems.append("name 与目录名不同")
        if len(description) > 1024:
            problems.append("description 超过 1024 字符")
        if name in skills:
            problems.append(f"同名技能已从 {skills[name].path} 加载，跳过")
        else:
            skills[name] = Skill(name, " ".join(description.split()), resolved)
        if problems:
            warnings.append(f"{path}：{'；'.join(problems)}")

    return sorted(skills.values(), key=lambda skill: skill.name), warnings


def _format_catalog(skills: list[Skill], max_chars: int) -> tuple[str, int]:
    if not skills:
        return "", 0
    entries = [
        f"<skill><name>{escape(skill.name)}</name>"
        f"<description>{escape(skill.description)}</description>"
        f"<location>{escape(str(skill.path))}</location></skill>\n"
        for skill in skills
    ]
    size = len(_INTRO) + len(_END)
    for index, entry in enumerate(entries):
        remaining = len(entries) - index - 1
        footer = f"\n另有 {remaining} 个 skill 因清单长度上限未列出" if remaining else ""
        if size + len(entry) + len(footer) > max_chars:
            omitted = remaining + 1
            note = f"另有 {omitted} 个 skill 因清单长度上限未列出"
            prefix = _INTRO + "".join(entries[:index]) + _END + "\n"
            return (prefix + note if len(prefix + note) <= max_chars else note[:max_chars]), omitted
        size += len(entry)
    return _INTRO + "".join(entries) + _END, 0


def format_skills_catalog(skills: list[Skill], max_chars: int = MAX_CATALOG_CHARS) -> str:
    """生成提示词清单，在完整条目边界截断。"""
    return _format_catalog(skills, max_chars)[0]


def _copy_resource_directory(source: Traversable, target: Path) -> None:
    for entry in source.iterdir():
        destination = target / entry.name
        if entry.is_dir():
            destination.mkdir()
            _copy_resource_directory(entry, destination)
        else:
            destination.write_bytes(entry.read_bytes())


def install_builtin_skills(root: Path) -> None:
    """首次启动安装随包的 skill-creator，保留任何已有目标。"""
    target = root / "skill-creator"
    try:
        root.mkdir(parents=True, exist_ok=True)
        target.mkdir()
        source = resources.files("palbot").joinpath("builtin_skills", "skill-creator")
        _copy_resource_directory(source, target)
    except FileExistsError:
        return
    except OSError:
        event(logger, "skills.install_failed", level=logging.WARNING, path=str(target),
              exc_info=True)


def prepare_skills(builtin_skills: bool) -> list[str]:
    """启动时安装并汇总告警。每轮重扫由系统提示负责。"""
    root = default_skills_dir()
    if builtin_skills:
        install_builtin_skills(root)
    skills, warnings = load_skills(root)
    _, omitted = _format_catalog(skills, MAX_CATALOG_CHARS)
    if omitted:
        warnings.append(f"{root}：另有 {omitted} 个 skill 因清单长度上限未列出")
    for warning in warnings:
        event(logger, "skills.invalid", level=logging.WARNING, warning=warning)
    return warnings
