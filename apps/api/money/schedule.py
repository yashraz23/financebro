"""Repeat rules for bills and income (SPEC §6; DECISIONS D-009; docs/money-core.md).

Stored as JSON on bills/incomes.repeat_rule (null = one-time). Monthly rules keep the anchor's day
of month, clamped to the last day of shorter months, and never drift: Jan 31 -> Feb 28 -> Mar 31.
Dates are not moved for weekends in v1.
"""

import re
from calendar import monthrange
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal

Freq = Literal["weekly", "biweekly", "monthly", "semimonthly", "yearly"]
LAST_DAY = 31


class ScheduleError(ValueError):
    """A repeat rule we can't read."""


@dataclass(frozen=True)
class RepeatRule:
    freq: Freq
    interval: int = 1
    anchor: date | None = None
    days: tuple[int, ...] = ()  # semimonthly: days of month (31 = last day)
    month_days: tuple[tuple[int, int], ...] = ()  # yearly: (month, day) pairs


def _clamped(year: int, month: int, day: int) -> date:
    return date(year, month, min(day, monthrange(year, month)[1]))


def _month_index(d: date) -> int:
    return d.year * 12 + d.month - 1


# ASCII digits only, whole string (no trailing newline): exactly the stored JSON shapes.
_MONTH_DAY = re.compile(r"([0-9]{2})-([0-9]{2})")
_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _whole(value: object, what: str) -> int:
    """A real int (not bool, float or str); stored JSON is untyped, so check at runtime."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ScheduleError(f"{what} must be a whole number, got {value!r}")
    return value


def _items(value: object, what: str) -> list[object]:
    if not isinstance(value, (list, tuple)) or not value:
        raise ScheduleError(f"{what} must be a non-empty list, got {value!r}")
    return list(value)


def parse_rule(obj: Mapping[str, Any] | None) -> RepeatRule | None:
    """Read a stored repeat_rule. None means a one-time item. Anything malformed is refused."""
    if obj is None:
        return None
    if not isinstance(obj, Mapping):
        raise ScheduleError(f"a repeat rule must be an object, got {obj!r}")
    freq = obj.get("freq")

    if freq in ("weekly", "biweekly", "monthly"):
        interval = _whole(obj.get("interval", 1), "interval")
        if interval < 1:
            raise ScheduleError("interval must be at least 1")
        anchor_text = obj.get("anchor_date")
        if not isinstance(anchor_text, str) or not _ISO_DATE.fullmatch(anchor_text):
            raise ScheduleError(f"anchor_date must be a YYYY-MM-DD string, got {anchor_text!r}")
        try:
            anchor = date.fromisoformat(anchor_text)
        except ValueError:
            raise ScheduleError(f"anchor_date {anchor_text!r} is not a date") from None
        return RepeatRule(freq=freq, interval=interval, anchor=anchor)

    if freq == "semimonthly":
        days = [_whole(d, "semimonthly day") for d in _items(obj.get("days"), "days")]
        if any(d < 1 or d > LAST_DAY for d in days):
            raise ScheduleError("semimonthly days must be between 1 and 31")
        return RepeatRule(freq="semimonthly", days=tuple(sorted(set(days))))

    if freq == "yearly":
        pairs = []
        for md in _items(obj.get("dates"), "dates"):
            match = _MONTH_DAY.fullmatch(md) if isinstance(md, str) else None
            if match is None:
                raise ScheduleError(f"yearly dates must be 'MM-DD' strings, got {md!r}")
            month, day = int(match[1]), int(match[2])
            # 2000 is a leap year, so 02-29 is allowed; 04-31 and 02-30 are not.
            if not (1 <= month <= 12 and 1 <= day <= monthrange(2000, month)[1]):
                raise ScheduleError(f"{md!r} is not a day of the year")
            pairs.append((month, day))
        return RepeatRule(freq="yearly", month_days=tuple(sorted(set(pairs))))

    raise ScheduleError(f"unknown repeat frequency {freq!r}")


def occurrences(rule: RepeatRule, start: date, end: date) -> list[date]:
    """Sorted, unique dates of the rule within [start, end], both ends included."""
    if end < start:
        return []
    found: set[date] = set()
    if rule.freq in ("weekly", "biweekly"):
        if rule.anchor is None:
            raise ScheduleError(f"{rule.freq} rule needs an anchor date")
        step = (7 if rule.freq == "weekly" else 14) * rule.interval
        k = -(-((start - rule.anchor).days) // step)  # ceil division: first step at or after start
        d = rule.anchor + timedelta(days=k * step)
        while d <= end:
            found.add(d)
            d += timedelta(days=step)
    elif rule.freq == "monthly":
        if rule.anchor is None:
            raise ScheduleError("monthly rule needs an anchor date")
        first, last = _month_index(start), _month_index(end)
        base = _month_index(rule.anchor)
        k = -(-(first - base) // rule.interval)
        while (m := base + k * rule.interval) <= last:
            d = _clamped(m // 12, m % 12 + 1, rule.anchor.day)
            if start <= d <= end:
                found.add(d)
            k += 1
    elif rule.freq == "semimonthly":
        for m in range(_month_index(start), _month_index(end) + 1):
            for day in rule.days:
                d = _clamped(m // 12, m % 12 + 1, day)
                if start <= d <= end:
                    found.add(d)
    else:  # yearly
        for year in range(start.year, end.year + 1):
            for month, day in rule.month_days:
                d = _clamped(year, month, day)
                if start <= d <= end:
                    found.add(d)
    return sorted(found)
