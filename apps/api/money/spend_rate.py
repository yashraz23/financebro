"""Daily and cautious daily spend (SPEC §7.4 v2.2; DECISIONS D-009; docs/money-core.md).

`spend_by_day` maps a local date to that day's net everyday spending (positive; refunds lower it).
Both rates round up to whole minor units, the cautious choice, and are computed once so the
forecast line stays in whole units.
"""

from collections.abc import Mapping
from datetime import date, timedelta

LOOKBACK_DAYS = 56
MIN_HISTORY_DAYS = 14
MAX_WEEKS = 8
MIN_WEEKS = 2
PERCENTILE = 80


def _ceil_div(a: int, b: int) -> int:
    return -(-a // b)


def _history_days(today: date, history_start: date) -> int:
    return min(LOOKBACK_DAYS, (today - history_start).days)


def _spent(spend_by_day: Mapping[date, int], first: date, last: date) -> int:
    return sum(amount for day, amount in spend_by_day.items() if first <= day <= last)


def daily_spend(spend_by_day: Mapping[date, int], today: date, history_start: date) -> int | None:
    """ceil(net spend over the last min(56, history) days / those days); None under 14 days."""
    days = _history_days(today, history_start)
    if days < MIN_HISTORY_DAYS:
        return None  # ask the user for an estimate; the forecast is labelled rough
    net = max(0, _spent(spend_by_day, today - timedelta(days=days), today - timedelta(days=1)))
    return _ceil_div(net, days)


def cautious_daily_spend(
    spend_by_day: Mapping[date, int], today: date, history_start: date, expected: int
) -> int | None:
    """Nearest-rank 80th percentile of 7-day totals / 7, never below `expected`."""
    weeks = min(MAX_WEEKS, _history_days(today, history_start) // 7)
    if weeks < MIN_WEEKS:
        return None
    totals = []
    for k in range(weeks):  # block 0 = the 7 days ending yesterday
        last = today - timedelta(days=7 * k + 1)
        totals.append(max(0, _spent(spend_by_day, last - timedelta(days=6), last)))
    totals.sort()
    rank = _ceil_div(PERCENTILE * weeks, 100)  # 1-based nearest rank
    p80 = totals[rank - 1]
    return max(expected, _ceil_div(p80, 7))
