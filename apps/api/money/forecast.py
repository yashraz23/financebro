"""The 35-day forecast: the most important function in the app (SPEC §7.4; docs/money-core.md).

Day 0 is today (the current cash balance); day 1 is tomorrow. Each day: subtract daily spend,
subtract bills due, add reliable income due. Status is judged on end-of-day balances, so the order
of events within a day never matters, and "below" means strictly less than (DECISIONS D-009).

| Status  | Rule                                                                   |
| Trouble | the expected line drops below 0                                        |
| Tight   | the expected line drops below the buffer, or the cautious line below 0 |
| Clear   | neither                                                                |
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

DEFAULT_DAYS = 35


class Status(StrEnum):
    CLEAR = "clear"
    TIGHT = "tight"
    TROUBLE = "trouble"


_SEVERITY = {Status.CLEAR: 0, Status.TIGHT: 1, Status.TROUBLE: 2}


@dataclass(frozen=True)
class Bill:
    day: int
    amount_minor: int
    ref: str


@dataclass(frozen=True)
class Income:
    day: int
    amount_minor: int
    ref: str
    reliable: bool = True


@dataclass(frozen=True)
class Forecast:
    expected: tuple[int, ...]
    cautious: tuple[int, ...]
    status: Status
    low_day: int
    low_amount: int
    bill_status: dict[str, Status]
    possible_income: tuple[Income, ...]


def worse(a: Status, b: Status) -> Status:
    return a if _SEVERITY[a] >= _SEVERITY[b] else b


def _status(expected: Sequence[int], cautious: Sequence[int], buffer: int) -> Status:
    if min(expected) < 0:
        return Status.TROUBLE
    if min(expected) < buffer or min(cautious) < 0:
        return Status.TIGHT
    return Status.CLEAR


def _validate(
    bills: Sequence[Bill],
    incomes: Sequence[Income],
    daily_spend: int,
    cautious_daily_spend: int,
    buffer: int,
    days: int,
) -> None:
    if days < 1:
        raise ValueError("a forecast needs at least one day")
    if daily_spend < 0 or cautious_daily_spend < 0 or buffer < 0:
        raise ValueError("daily spend, cautious daily spend and buffer can't be negative")
    events: list[Bill | Income] = [*bills, *incomes]
    for event in events:
        if not 1 <= event.day <= days:
            raise ValueError(f"{event.ref} is on day {event.day}, outside 1..{days}")
        if event.amount_minor < 0:
            raise ValueError(f"{event.ref} has a negative amount; bills and income are positive")


def _line(balance: int, per_day: int, moves: Sequence[int]) -> tuple[int, ...]:
    line = [balance]
    for d in range(1, len(moves)):
        line.append(line[-1] - per_day + moves[d])
    return tuple(line)


def forecast(
    balance: int,
    bills: Sequence[Bill],
    incomes: Sequence[Income],
    daily_spend: int,
    cautious_daily_spend: int,
    buffer: int,
    days: int = DEFAULT_DAYS,
) -> Forecast:
    """Expected and cautious balance lines, the overall status and each bill's status."""
    return _forecast(balance, bills, incomes, daily_spend, cautious_daily_spend, buffer, days)


def _forecast(
    balance: int,
    bills: Sequence[Bill],
    incomes: Sequence[Income],
    daily_spend: int,
    cautious_daily_spend: int,
    buffer: int,
    days: int,
    extra: tuple[int, int] | None = None,
) -> Forecast:
    """`extra` = (day, amount) of a what-if purchase: it lowers both lines from that day but is
    not a bill, so it never shortens another bill's window and gets no bill_status entry."""
    _validate(bills, incomes, daily_spend, cautious_daily_spend, buffer, days)

    reliable = [i for i in incomes if i.reliable]
    moves = [0] * (days + 1)  # net money moved by bills and reliable income on each day
    for b in bills:
        moves[b.day] -= b.amount_minor
    for i in reliable:
        moves[i.day] += i.amount_minor
    if extra is not None:
        extra_day, extra_amount = extra
        if not 1 <= extra_day <= days:
            raise ValueError(f"the what-if purchase is on day {extra_day}, outside 1..{days}")
        moves[extra_day] -= extra_amount

    expected = _line(balance, daily_spend, moves)
    cautious = _line(balance, cautious_daily_spend, moves)
    low_amount = min(expected)
    low_day = expected.index(low_amount)

    # A bill's window runs from its day to the day before the next bill or reliable income on a
    # strictly later day, or to the end of the forecast.
    event_days = sorted({b.day for b in bills} | {i.day for i in reliable})
    bill_status: dict[str, Status] = {}
    for b in bills:
        later = [d for d in event_days if d > b.day]
        end = later[0] - 1 if later else days
        window = slice(b.day, end + 1)
        bill_status[b.ref] = _status(expected[window], cautious[window], buffer)

    return Forecast(
        expected=expected,
        cautious=cautious,
        status=_status(expected, cautious, buffer),
        low_day=low_day,
        low_amount=low_amount,
        bill_status=bill_status,
        possible_income=tuple(i for i in incomes if not i.reliable),
    )


def what_if(
    balance: int,
    bills: Sequence[Bill],
    incomes: Sequence[Income],
    daily_spend: int,
    cautious_daily_spend: int,
    buffer: int,
    extra_minor: int,
    extra_day: int,
    days: int = DEFAULT_DAYS,
) -> tuple[Forecast, Forecast]:
    """(before, after) adding one extra purchase, e.g. "$400 flight on March 3" (SPEC §7.5).

    The purchase lowers both lines by `extra_minor` from `extra_day` on. It is not a bill, so a
    bill's status can only stay the same or get worse, never better."""
    if extra_minor < 0:
        raise ValueError("the extra purchase must be a positive amount")
    before = forecast(balance, bills, incomes, daily_spend, cautious_daily_spend, buffer, days)
    after = _forecast(
        balance,
        bills,
        incomes,
        daily_spend,
        cautious_daily_spend,
        buffer,
        days,
        extra=(extra_day, extra_minor),
    )
    return before, after


def first_day_below(line: Sequence[int], threshold: int) -> int | None:
    """The first day (0..len-1) the line is strictly below `threshold`, or None if it never is."""
    for day, value in enumerate(line):
        if value < threshold:
            return day
    return None


def amount_to_keep_buffer(f: Forecast, buffer: int) -> int:
    """How much to move in so the expected line never drops below the buffer (SPEC §7.3 example)."""
    return max(0, buffer - f.low_amount)
