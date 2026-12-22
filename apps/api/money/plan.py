"""Turn stored bills and income into dated forecast events (SPEC §7.4 v2.2; docs/money-core.md).

`forecast()` takes events already placed on days 1..N; this module does the placing:
- repeat rules are expanded with `money.schedule`;
- an unpaid bill whose due date is today or earlier goes on day 1, marked overdue;
- dates the user already marked paid are skipped;
- a missing amount is never guessed: the item is left off and reported (SPEC §2 rule 8);
- income counts as reliable only if it is regular, fixed, or confirmed (SPEC §7.4).
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Literal

from money.forecast import DEFAULT_DAYS, Bill, Income
from money.schedule import RepeatRule, occurrences

IncomePattern = Literal["regular", "fixed", "irregular", "one_time"]
RELIABLE_PATTERNS: frozenset[str] = frozenset({"regular", "fixed"})


@dataclass(frozen=True)
class BillItem:
    ref: str
    amount_minor: int | None
    next_due_on: date
    rule: RepeatRule | None = None
    paid_dates: frozenset[date] = field(default_factory=frozenset)


@dataclass(frozen=True)
class IncomeItem:
    ref: str
    amount_minor: int | None
    pattern: IncomePattern
    next_on: date | None
    rule: RepeatRule | None = None
    confirmed: bool = False


@dataclass(frozen=True)
class Plan:
    bills: tuple[Bill, ...]
    incomes: tuple[Income, ...]
    overdue: frozenset[str]  # bill refs placed on day 1 because they're past due
    unknown_amounts: frozenset[str]  # refs left off the line until the user gives an amount


def is_reliable(item: IncomeItem) -> bool:
    return item.pattern in RELIABLE_PATTERNS or item.confirmed


def build_plan(
    today: date,
    bills: Iterable[BillItem],
    incomes: Iterable[IncomeItem],
    days: int = DEFAULT_DAYS,
) -> Plan:
    tomorrow, last = today + timedelta(days=1), today + timedelta(days=days)
    placed_bills: list[Bill] = []
    placed_incomes: list[Income] = []
    overdue: set[str] = set()
    unknown: set[str] = set()

    for b in bills:
        if b.amount_minor is None:
            unknown.add(b.ref)
            continue
        if b.next_due_on <= today:
            # Every unpaid due date from next_due_on through today is overdue and goes on day 1.
            past = {b.next_due_on} | (
                set(occurrences(b.rule, b.next_due_on, today)) if b.rule else set()
            )
            for d in sorted(past - b.paid_dates):
                ref = f"{b.ref}@overdue" if d == b.next_due_on else f"{b.ref}@{d}@overdue"
                placed_bills.append(Bill(day=1, amount_minor=b.amount_minor, ref=ref))
                overdue.add(b.ref)
        start = max(b.next_due_on, tomorrow)
        future: set[date] = set(occurrences(b.rule, start, last)) if b.rule else set()
        if b.next_due_on >= tomorrow:
            future.add(b.next_due_on)  # the stored next due date always counts
        for d in sorted(future):
            if start <= d <= last and d not in b.paid_dates:
                placed_bills.append(
                    Bill(day=(d - today).days, amount_minor=b.amount_minor, ref=f"{b.ref}@{d}")
                )

    for i in incomes:
        if i.next_on is None and i.rule is None:
            continue  # e.g. irregular income with no expected date: nothing to place
        if i.amount_minor is None:
            unknown.add(i.ref)
            continue
        # Never assume a missed payment arrives: start tomorrow at the earliest. A rule with no
        # stored next date (e.g. "15th and last day") is placed from the rule alone.
        start = tomorrow if i.next_on is None else max(i.next_on, tomorrow)
        expected: set[date] = set(occurrences(i.rule, start, last)) if i.rule else set()
        if i.next_on is not None and i.next_on >= tomorrow:
            expected.add(i.next_on)
        for d in sorted(expected):
            if tomorrow <= d <= last:
                placed_incomes.append(
                    Income(
                        day=(d - today).days,
                        amount_minor=i.amount_minor,
                        ref=f"{i.ref}@{d}",
                        reliable=is_reliable(i),
                    )
                )

    return Plan(
        bills=tuple(placed_bills),
        incomes=tuple(placed_incomes),
        overdue=frozenset(overdue),
        unknown_amounts=frozenset(unknown),
    )
