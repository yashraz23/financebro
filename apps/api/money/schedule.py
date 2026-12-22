"""Repeat rules for bills and income (SPEC §6; DECISIONS D-009; docs/money-core.md).

Stored as JSON on bills/incomes.repeat_rule (null = one-time). Monthly rules keep the anchor's day
of month, clamped to the last day of shorter months, and never drift: Jan 31 -> Feb 28 -> Mar 31.
Dates are not moved for weekends in v1.
"""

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


def parse_rule(obj: Mapping[str, Any] | None) -> RepeatRule | None:
    """Read a stored repeat_rule. None means a one-time item."""
    if obj is None:
        return None
    freq = obj.get("freq")
    try:
        if freq in ("weekly", "biweekly", "monthly"):
            interval = int(obj.get("interval", 1))
            if interval < 1:
                raise ScheduleError("interval must be at least 1")
            return RepeatRule(
                freq=freq, interval=interval, anchor=date.fromisoformat(obj["anchor_date"])
            )
        if freq == "semimonthly":
            days = tuple(int(d) for d in obj["days"])
            if not days or any(d < 1 or d > LAST_DAY for d in days):
                raise ScheduleError("semimonthly days must be between 1 and 31")
            return RepeatRule(freq="semimonthly", days=tuple(sorted(set(days))))
        if freq == "yearly":
            pairs = []
            for md in obj["dates"]:
                month, day = (int(p) for p in str(md).split("-"))
                _clamped(2000, month, day)  # validates month 1-12 and day within a leap year
                if day < 1:
                    raise ScheduleError(f"bad day in {md!r}")
                pairs.append((month, day))
            if not pairs:
                raise ScheduleError("yearly needs at least one date")
            return RepeatRule(freq="yearly", month_days=tuple(sorted(set(pairs))))
    except (KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, ScheduleError):
            raise
        raise ScheduleError(f"can't read repeat rule {dict(obj)!r}: {exc}") from None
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
