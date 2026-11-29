"""秘书定时规则的本地存储和进程内 tick。"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import tempfile
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from itertools import product
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from palbot.logs import event

SHANGHAI = ZoneInfo("Asia/Shanghai")
TICK_SECONDS = 1
_MONTH_NAMES = {
    name: i for i, name in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)
}
_WEEKDAY_NAMES = {name: i for i, name in enumerate("sun mon tue wed thu fri sat".split())}
logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(SHANGHAI)


def _parse_field(
    field: str, low: int, high: int, names: dict[str, int] | None = None,
) -> set[int]:
    def number(value: str) -> int:
        if names and value in names:
            return names[value]
        if not value.isascii() or not value.isdecimal():
            raise ValueError("cron 字段需为有效数字、月份或星期")
        return int(value)

    values = set()
    for part in field.split(","):
        base, slash, step_text = part.partition("/")
        if slash and (not step_text.isascii() or not step_text.isdecimal()):
            raise ValueError("cron 步长须为正整数")
        step = int(step_text) if slash else 1
        first, dash, last = base.partition("-")
        if base == "*":
            start, end = low, high
        else:
            start = number(first)
            end = number(last) if dash else (high if slash else start)
            if high == 7 and last == "sun" and start > 0:
                end = 7
        if step < 1 or not low <= start <= end <= high:
            raise ValueError("cron 字段范围或步长无效")
        values.update(range(start, end + 1, step))
    return values


@dataclass(frozen=True)
class CronSchedule:
    times: tuple[tuple[int, int], ...]
    month_days: set[int]
    months: set[int]
    weekdays: set[int]
    either_day: bool

    @classmethod
    def parse(cls, expression: str) -> CronSchedule:
        fields = expression.lower().split()
        if len(fields) != 5:
            raise ValueError("cron 必须有 5 个字段：分钟 小时 日 月 星期")
        minute, hour, day, month, weekday = fields
        times = tuple(product(sorted(_parse_field(hour, 0, 23)),
                              sorted(_parse_field(minute, 0, 59))))
        return cls(
            times, _parse_field(day, 1, 31), _parse_field(month, 1, 12, _MONTH_NAMES),
            {value % 7 for value in _parse_field(weekday, 0, 7, _WEEKDAY_NAMES)},
            not (day.startswith("*") or weekday.startswith("*")),
        )

    def next_after(self, now: datetime) -> datetime:
        day = now.date()
        # 标准五字段最多跨过世纪的 8 年闰日间隔。
        for _ in range(8 * 366 + 1):
            month_day = day.day in self.month_days
            weekday = (day.weekday() + 1) % 7 in self.weekdays
            match = month_day or weekday if self.either_day else month_day and weekday
            if day.month in self.months and match:
                for hour, minute in self.times:
                    candidate = datetime(
                        day.year, day.month, day.day, hour, minute, tzinfo=SHANGHAI,
                    )
                    if candidate > now:
                        return candidate
            day += timedelta(days=1)
        raise ValueError("cron 在日历上没有可触发的时间")


def _once_at(value: str) -> datetime:
    when = datetime.fromisoformat(value)
    if len(value) < 16:
        raise ValueError("at 需要完整日期和时分")
    if when.tzinfo is None:
        return when.replace(tzinfo=SHANGHAI)
    if when.utcoffset() != when.astimezone(SHANGHAI).utcoffset():
        raise ValueError("at 请使用 Asia/Shanghai 本地时间或 +08:00")
    return when.astimezone(SHANGHAI)


@dataclass(frozen=True)
class CronRule:
    cron_id: str
    instruction: str
    at: str | None
    cron: str | None
    enabled: bool
    next_at: str | None

    @classmethod
    def from_saved(cls, row: object) -> CronRule:
        if not isinstance(row, dict):
            raise ValueError("定时规则须为对象")
        try:
            rule = cls(**row)
        except TypeError:
            raise ValueError("定时规则字段不匹配") from None
        if (not isinstance(rule.cron_id, str) or not rule.cron_id.strip()
                or not isinstance(rule.instruction, str) or not rule.instruction.strip()
                or type(rule.enabled) is not bool):
            raise ValueError("定时规则的标识、指令或启用状态无效")
        if ((rule.at is None) == (rule.cron is None)
                or not isinstance(rule.at if rule.at is not None else rule.cron, str)):
            raise ValueError("定时规则须有且只有一种有效调度")
        if rule.at is not None:
            _once_at(rule.at)
        if rule.enabled != (rule.next_at is not None):
            raise ValueError("定时规则的启用和下次触发状态不一致")
        if rule.next_at is not None:
            if not isinstance(rule.next_at, str):
                raise ValueError("定时规则的下次触发时间无效")
            _once_at(rule.next_at)
        return rule

    def receipt(self) -> dict:
        summary = " ".join(self.instruction.split())
        if len(summary) > 80:
            summary = summary[:80] + "…"
        return {"cron_id": self.cron_id, "at": self.at, "cron": self.cron,
                "enabled": self.enabled, "next_at": self.next_at,
                "timezone": SHANGHAI.key, "instruction_preview": summary}

    def advance(self, now: datetime) -> CronRule:
        if self.cron is not None:
            return replace(self, next_at=CronSchedule.parse(self.cron).next_after(now).isoformat())
        return replace(self, next_at=None, enabled=False)


class CronScheduler:
    def __init__(
        self, path: Path, due: Callable[[CronRule], None], *, clock: Callable[[], datetime] = _now,
    ) -> None:
        self.path = path
        self._due = due
        self._clock = clock
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="palbot-cron", daemon=True)
        self._rules: dict[str, CronRule] = {}

    def _save(self, rules: dict[str, CronRule]) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            dir=self.path.parent, mode="w", encoding="utf-8", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            try:
                json.dump([asdict(rule) for rule in rules.values()], stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
                os.replace(temporary, self.path)
            finally:
                temporary.unlink(missing_ok=True)
        self._rules = rules

    def start(self) -> None:
        """启动时重新计算未来周期，跳过停机期间的触发点。"""
        with self._lock:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                data = []
            if not isinstance(data, list):
                raise ValueError("定时规则文件须为数组")
            now = self._clock()
            saved = {rule.cron_id: rule for rule in map(CronRule.from_saved, data)}
            if len(saved) != len(data):
                raise ValueError("定时规则标识重复")
            rules = {key: rule.advance(now) if rule.enabled and (
                rule.cron is not None or _once_at(rule.at) < now
            ) else rule for key, rule in saved.items()}
            if saved != rules:
                self._save(rules)
                event(logger, "cron.startup_updated", rule_count=len(rules),
                      changed_count=sum(rule != saved[key] for key, rule in rules.items()))
            else:
                self._rules = rules
        self._thread.start()

    def create(self, instruction: str, *, at: str | None = None, cron: str | None = None) -> dict:
        if not isinstance(instruction, str) or not instruction.strip():
            raise ValueError("需要非空 instruction")
        if (at is None) == (cron is None) or not isinstance(at or cron, str):
            raise ValueError("请在 at 和 cron 中提供且只提供一种调度")
        with self._lock:
            now = self._clock()
            if at is not None:
                next_at = _once_at(at)
                if next_at <= now:
                    raise ValueError("一次性定时需要将来的时间")
                at = next_at.isoformat()
            else:
                next_at = CronSchedule.parse(cron).next_after(now)
            rule = CronRule(uuid4().hex[:12], instruction, at, cron, True, next_at.isoformat())
            self._save(self._rules | {rule.cron_id: rule})
            event(logger, "cron.created", cron_id=rule.cron_id, next_at=rule.next_at,
                  recurring=rule.cron is not None)
            return rule.receipt()

    def list(self) -> list[dict]:
        with self._lock:
            return [rule.receipt() for rule in self._rules.values()]

    def cancel(self, cron_id: str) -> dict:
        with self._lock:
            if not isinstance(cron_id, str) or cron_id not in self._rules:
                raise ValueError("未找到定时规则，请使用实际返回的 cron_id")
            previous = self._rules[cron_id]
            rule = replace(previous, enabled=False, next_at=None)
            self._save(self._rules | {cron_id: rule})
            if previous != rule:
                event(logger, "cron.cancelled", cron_id=cron_id)
            return rule.receipt()

    def tick(self) -> None:
        """每条到期规则发一次；循环从本次 tick 向未来重算。"""
        with self._lock:
            now = self._clock()
            for rule in list(self._rules.values()):
                if self._stop.is_set():
                    return
                if rule.next_at is not None and _once_at(rule.next_at) <= now:
                    self._due(rule)
                    advanced = rule.advance(now)
                    self._save(self._rules | {rule.cron_id: advanced})
                    event(logger, "cron.advanced", cron_id=rule.cron_id,
                          due_at=rule.next_at, next_at=advanced.next_at, enabled=advanced.enabled)

    def _run(self) -> None:
        last_error = None
        while not self._stop.is_set():
            try:
                self.tick()
            except (OSError, ValueError, sqlite3.Error) as exc:
                if type(exc) is not last_error:
                    event(logger, "cron.tick_failed", level=logging.WARNING,
                          error_type=type(exc).__name__, exc_info=True, stack_only=True)
                last_error = type(exc)
            else:
                if last_error is not None:
                    event(logger, "cron.tick_recovered")
                    last_error = None
            self._stop.wait(TICK_SECONDS)

    def close(self) -> None:
        self._stop.set()
        if self._thread.ident is not None:
            self._thread.join()
