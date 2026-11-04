#!/usr/bin/env python3
"""任务卡与 STATE.md 一致性检查（只用标准库，Python 3.11+）。

检查内容：
1. docs/tasks/task-*.md 的 YAML frontmatter：字段齐全、取值合法、id 与文件名一致；
2. depends_on 引用的卡必须存在；卡片为 doing/done 时，依赖必须全部 done；
3. 同一时间最多一张卡处于 doing；
4. STATE.md 必须列出每一张卡，且状态与卡片一致；STATE.md 里的链接必须指向存在的卡。

用法：python3 scripts/check_tasks.py [项目根目录]
有错误时以非零状态码退出，并逐条打印中文错误信息。
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

REQUIRED_FIELDS = ("id", "title", "status", "depends_on", "created")
VALID_STATUSES = ("todo", "doing", "done", "blocked")
ID_PATTERN = re.compile(r"^task-\d{3}$")
# STATE.md 中的任务行：- [task-001](docs/tasks/task-001.md) | todo | 标题
STATE_LINE = re.compile(
    r"^\s*-\s*\[(?P<id>task-\d{3})\]\((?P<path>[^)]+)\)\s*\|\s*(?P<status>[^|\s]+)\s*\|\s*(?P<title>.+?)\s*$"
)


@dataclass(frozen=True)
class Card:
    """一张任务卡解析后的结果。"""

    path: Path
    fields: dict[str, object]


def parse_frontmatter(text: str) -> dict[str, object] | None:
    """解析最简 YAML frontmatter（只支持 key: value 和 [a, b] 行内列表）。

    不引入 PyYAML，是为了让脚本在项目环境建好前也能直接用 python3 运行。
    返回 None 表示没有 frontmatter。
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    fields: dict[str, object] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return fields
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if not sep:
            continue
        fields[key.strip()] = parse_value(strip_comment(value).strip())
    return None  # 没有闭合的 ---


def strip_comment(value: str) -> str:
    """去掉行尾的 # 注释（frontmatter 值里不会出现 #）。"""
    return value.split(" #", 1)[0]


def parse_value(raw: str) -> object:
    """把 frontmatter 的值转成 str 或 list[str]。"""
    if raw.startswith("[") and raw.endswith("]"):
        inner = raw[1:-1].strip()
        return [item.strip().strip("'\"") for item in inner.split(",") if item.strip()]
    return raw.strip("'\"")


def load_cards(tasks_dir: Path, errors: list[str]) -> dict[str, Card]:
    """读取全部任务卡，返回 id -> Card；解析失败的记入 errors。"""
    cards: dict[str, Card] = {}
    for path in sorted(tasks_dir.glob("task-*.md")):
        fields = parse_frontmatter(path.read_text(encoding="utf-8"))
        if fields is None:
            errors.append(f"{path.name}：缺少 frontmatter（文件开头应为 --- 包裹的元数据块）")
            continue
        card_id = str(fields.get("id", ""))
        if card_id in cards:
            errors.append(f"{path.name}：id {card_id} 与 {cards[card_id].path.name} 重复")
            continue
        cards[card_id or path.stem] = Card(path=path, fields=fields)
    return cards


def check_fields(card: Card, errors: list[str]) -> None:
    """检查单张卡的字段是否齐全、取值是否合法。"""
    name = card.path.name
    f = card.fields
    for key in REQUIRED_FIELDS:
        if key not in f or f[key] in ("", None):
            if key == "depends_on" and f.get(key) == []:
                continue
            errors.append(f"{name}：缺少字段 {key}")
    card_id = str(f.get("id", ""))
    if card_id and not ID_PATTERN.match(card_id):
        errors.append(f"{name}：id「{card_id}」格式不对，应为 task-三位数字，如 task-001")
    if card_id and card_id != card.path.stem:
        errors.append(f"{name}：id「{card_id}」与文件名不一致")
    status = f.get("status")
    if status is not None and status not in VALID_STATUSES:
        errors.append(f"{name}：status「{status}」不合法，只能是 {' / '.join(VALID_STATUSES)}")
    if "depends_on" in f and not isinstance(f["depends_on"], list):
        errors.append(f"{name}：depends_on 必须是列表，如 [] 或 [task-001]")
    created = f.get("created")
    if isinstance(created, str) and created:
        try:
            date.fromisoformat(created)
        except ValueError:
            errors.append(f"{name}：created「{created}」不是 YYYY-MM-DD 格式的日期")


def check_dependencies(cards: dict[str, Card], errors: list[str]) -> None:
    """依赖必须存在；doing/done 的卡，其依赖必须全部 done。"""
    for card_id, card in cards.items():
        deps = card.fields.get("depends_on")
        if not isinstance(deps, list):
            continue
        status = card.fields.get("status")
        for dep in deps:
            if dep == card_id:
                errors.append(f"{card.path.name}：不能依赖自己")
            elif dep not in cards:
                errors.append(f"{card.path.name}：依赖 {dep} 不存在（docs/tasks/{dep}.md 找不到）")
            elif status in ("doing", "done") and cards[dep].fields.get("status") != "done":
                errors.append(
                    f"{card.path.name}：状态为 {status}，但依赖 {dep} 还是 "
                    f"{cards[dep].fields.get('status')}，依赖必须先 done"
                )


def check_single_doing(cards: dict[str, Card], errors: list[str]) -> None:
    """一次只做一张卡。"""
    doing = sorted(cid for cid, c in cards.items() if c.fields.get("status") == "doing")
    if len(doing) > 1:
        errors.append(f"同时有多张卡处于 doing：{', '.join(doing)}；一次只能做一张")


def parse_state(state_text: str) -> dict[str, tuple[str, str]]:
    """解析 STATE.md 的任务行，返回 id -> (链接路径, 状态)。"""
    entries: dict[str, tuple[str, str]] = {}
    for line in state_text.splitlines():
        m = STATE_LINE.match(line)
        if m:
            entries[m["id"]] = (m["path"], m["status"])
    return entries


def check_state(root: Path, cards: dict[str, Card], errors: list[str]) -> None:
    """STATE.md 必须列出每张卡，且状态一致、链接有效。"""
    state_path = root / "STATE.md"
    if not state_path.exists():
        errors.append("STATE.md 不存在")
        return
    entries = parse_state(state_path.read_text(encoding="utf-8"))
    for card_id, card in cards.items():
        if card_id not in entries:
            errors.append(f"STATE.md 没有列出 {card_id}（每张卡都必须在 STATE.md 有一行链接）")
            continue
        link, status = entries[card_id]
        expected_link = f"docs/tasks/{card_id}.md"
        if link != expected_link:
            errors.append(f"STATE.md 中 {card_id} 的链接是「{link}」，应为「{expected_link}」")
        if status != card.fields.get("status"):
            errors.append(
                f"STATE.md 中 {card_id} 状态为 {status}，"
                f"但卡片里是 {card.fields.get('status')}，请同步"
            )
    for card_id, (link, _) in entries.items():
        if card_id not in cards:
            errors.append(f"STATE.md 列出了 {card_id}，但卡片文件 {link} 不存在")


def run_checks(root: Path) -> list[str]:
    """执行全部检查，返回错误列表（空列表表示通过）。"""
    errors: list[str] = []
    tasks_dir = root / "docs" / "tasks"
    if not tasks_dir.is_dir():
        return [f"任务目录不存在：{tasks_dir}"]
    cards = load_cards(tasks_dir, errors)
    for card in cards.values():
        check_fields(card, errors)
    check_dependencies(cards, errors)
    check_single_doing(cards, errors)
    check_state(root, cards, errors)
    return errors


def main(argv: list[str]) -> int:
    root = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parent.parent
    errors = run_checks(root)
    if errors:
        print(f"❌ 任务检查失败，共 {len(errors)} 个问题：")
        for err in errors:
            print(f"  - {err}")
        return 1
    count = len(list((root / "docs" / "tasks").glob("task-*.md")))
    print(f"✅ 任务检查通过：{count} 张卡，STATE.md 一致。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))