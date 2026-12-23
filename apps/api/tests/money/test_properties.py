"""Property and edge-case tests for the money core (SPEC §10: shares always add up, simplifying
never changes a net balance, applying a proposal twice changes nothing)."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from money.forecast import Bill, Income, Status, forecast
from money.fx import convert
from money.ledger import Txn
from money.plan import BillItem, IncomeItem, build_plan
from money.proposals import LedgerState, Proposal, apply
from money.schedule import ScheduleError, occurrences, parse_rule
from money.simplify import (
    Expense,
    Settlement,
    group_net_balances,
    net_balances,
    pairwise_debts,
    simplify,
)
from money.splits import SplitError, split_equal, split_exact, split_percent, split_shares

PROPS = settings(max_examples=300, deadline=None)
totals = st.integers(min_value=-(10**12), max_value=10**12)

# ---- Splits ----------------------------------------------------------------------------------


@PROPS
@given(
    total=totals,
    weights=st.lists(st.integers(min_value=1, max_value=10**6), min_size=1, max_size=30),
)
def test_shares_always_add_up_and_stay_within_one_unit(total: int, weights: list[int]) -> None:
    shares = split_shares(total, weights)
    assert sum(shares) == total
    w = sum(weights)
    for share, weight in zip(shares, weights, strict=True):
        assert abs(share * w - total * weight) < w  # within 1 unit of the exact share


@PROPS
@given(total=totals, members=st.integers(min_value=1, max_value=50))
def test_equal_split_adds_up_and_is_symmetric(total: int, members: int) -> None:
    shares = split_equal(total, members)
    assert sum(shares) == total and len(shares) == members
    assert max(shares) - min(shares) <= 1
    assert split_equal(-total, members) == [-s for s in shares]


@PROPS
@given(
    total=totals, cuts=st.lists(st.integers(min_value=0, max_value=10000), min_size=0, max_size=8)
)
def test_percent_split_adds_up(total: int, cuts: list[int]) -> None:
    points = sorted(cuts)
    bps = [b - a for a, b in zip([0, *points], [*points, 10000], strict=True)]
    assert sum(split_percent(total, bps)) == total


def test_invalid_splits_are_refused() -> None:
    with pytest.raises(SplitError):
        split_equal(100, 0)
    with pytest.raises(SplitError):
        split_shares(100, [1, 0])
    with pytest.raises(SplitError):
        split_percent(100, [5000, 4999])
    with pytest.raises(SplitError):
        split_exact(100, [50, 49])
    assert split_exact(100, [50, 50]) == [50, 50]


# ---- Simplify ---------------------------------------------------------------------------------


@st.composite
def nets(draw: st.DrawFn) -> dict[str, int]:
    names = draw(st.lists(st.sampled_from("ABCDEFGHIJ"), min_size=1, max_size=10, unique=True))
    values = draw(st.lists(st.integers(-(10**7), 10**7), min_size=len(names), max_size=len(names)))
    values[-1] -= sum(values)  # make them add up to zero
    return dict(zip(names, values, strict=True))


@PROPS
@given(net=nets())
def test_simplify_keeps_every_net_balance(net: dict[str, int]) -> None:
    payments = simplify(net)
    after = dict(net)
    for p in payments:
        assert p.amount_minor > 0 and p.from_member != p.to_member
        after[p.from_member] += p.amount_minor
        after[p.to_member] -= p.amount_minor
    assert all(v == 0 for v in after.values())
    assert len(payments) <= max(0, len(net) - 1)
    assert simplify(net) == payments  # deterministic


def test_simplify_refuses_nets_that_dont_balance() -> None:
    with pytest.raises(ValueError, match="add up to 0"):
        simplify({"A": -100, "B": 50})


def test_balances_never_net_two_currencies() -> None:
    books = group_net_balances(
        [
            Expense("A", "USD", 3000, {"A": 1000, "B": 1000, "C": 1000}),
            Expense("B", "EUR", 2000, {"A": 1000, "B": 1000}),
        ],
        [Settlement("B", "A", 500, "USD")],
    )
    assert books == {"USD": {"A": 1500, "B": -500, "C": -1000}, "EUR": {"B": 1000, "A": -1000}}
    for book in books.values():
        assert sum(book.values()) == 0


MEMBERS = ["A", "B", "C", "D", "E"]


@st.composite
def _group_books(draw: st.DrawFn) -> tuple[list[Expense], list[Settlement]]:
    expenses: list[Expense] = []
    for _ in range(draw(st.integers(min_value=0, max_value=8))):
        payer = draw(st.sampled_from(MEMBERS))
        people = draw(st.lists(st.sampled_from(MEMBERS), min_size=1, max_size=5, unique=True))
        total = draw(st.integers(min_value=-(10**9), max_value=10**9).filter(lambda t: t != 0))
        shares = split_equal(total, len(people))
        expenses.append(
            Expense(
                payer,
                draw(st.sampled_from(["USD", "EUR"])),
                total,
                dict(zip(people, shares, strict=True)),
            )
        )
    settlements = [
        Settlement(
            f,
            t,
            draw(st.integers(min_value=1, max_value=10**9)),
            draw(st.sampled_from(["USD", "EUR"])),
        )
        for f, t in draw(
            st.lists(
                st.tuples(st.sampled_from(MEMBERS), st.sampled_from(MEMBERS)).filter(
                    lambda p: p[0] != p[1]
                ),
                max_size=5,
            )
        )
    ]
    return expenses, settlements


@PROPS
@given(books=_group_books())
def test_pairwise_debts_keep_every_net_balance(
    books: tuple[list[Expense], list[Settlement]],
) -> None:
    expenses, settlements = books
    pairwise = pairwise_debts(expenses, settlements)
    nets = group_net_balances(expenses, settlements)
    assert pairwise.keys() == nets.keys()
    for currency, payments in pairwise.items():
        applied = net_balances((p.from_member, p.to_member, p.amount_minor) for p in payments)
        for member, value in nets[currency].items():
            assert applied.get(member, 0) == value
        pairs = [frozenset((p.from_member, p.to_member)) for p in payments]
        assert len(pairs) == len(set(pairs))  # at most one payment per pair
        assert all(p.amount_minor > 0 and p.from_member != p.to_member for p in payments)
    assert pairwise_debts(expenses, settlements) == pairwise  # deterministic


# ---- Forecast ---------------------------------------------------------------------------------


def test_bills_on_the_same_day_share_a_window_and_the_last_runs_to_day_35() -> None:
    f = forecast(
        50000, [Bill(5, 1000, "a"), Bill(5, 2000, "b"), Bill(30, 100, "c")], [], 1000, 1000, 0
    )
    assert f.bill_status["a"] == f.bill_status["b"]
    # c is the last event: its window is days 30..35, where the line goes 16900 -> 11900
    assert f.expected[35] == 50000 - 35 * 1000 - 3100
    assert f.bill_status["c"] is Status.CLEAR


def test_day_zero_counts_toward_status() -> None:
    assert forecast(-1, [], [], 0, 0, 0, days=3).status is Status.TROUBLE


def test_exactly_at_the_buffer_is_not_below_it() -> None:
    f = forecast(10000, [], [], 0, 0, 10000, days=5)
    assert f.status is Status.CLEAR


@pytest.mark.parametrize(
    "bad",
    [
        {"bills": [Bill(0, 100, "x")]},
        {"bills": [Bill(36, 100, "x")]},
        {"bills": [Bill(3, -100, "x")]},
        {"daily": -1},
        {"buffer": -1},
    ],
)
def test_forecast_refuses_bad_input(bad: dict[str, object]) -> None:
    bills = bad.get("bills", [])
    daily = bad.get("daily", 0)
    buffer = bad.get("buffer", 0)
    assert isinstance(bills, list) and isinstance(daily, int) and isinstance(buffer, int)
    with pytest.raises(ValueError):
        forecast(1000, bills, [], daily, 0, buffer)


@PROPS
@given(
    balance=st.integers(-(10**6), 10**7),
    spend=st.integers(0, 10**5),
    extra=st.integers(0, 10**5),
    bills=st.lists(st.tuples(st.integers(1, 35), st.integers(0, 10**6)), max_size=10),
    pays=st.lists(st.tuples(st.integers(1, 35), st.integers(0, 10**6), st.booleans()), max_size=5),
    buffer=st.integers(0, 10**6),
)
def test_forecast_line_follows_the_daily_rule(
    balance: int,
    spend: int,
    extra: int,
    bills: list[tuple[int, int]],
    pays: list[tuple[int, int, bool]],
    buffer: int,
) -> None:
    b = [Bill(d, a, f"b{i}") for i, (d, a) in enumerate(bills)]
    inc = [Income(d, a, f"i{i}", r) for i, (d, a, r) in enumerate(pays)]
    f = forecast(balance, b, inc, spend, spend + extra, buffer)
    for d in range(1, 36):
        moved = -sum(x.amount_minor for x in b if x.day == d) + sum(
            x.amount_minor for x in inc if x.day == d and x.reliable
        )
        assert f.expected[d] - f.expected[d - 1] == -spend + moved
        assert f.cautious[d] <= f.expected[d]
    # raising the buffer never makes things look better
    order = {Status.CLEAR: 0, Status.TIGHT: 1, Status.TROUBLE: 2}
    assert (
        order[forecast(balance, b, inc, spend, spend + extra, buffer + 1).status] >= order[f.status]
    )


# ---- FX ---------------------------------------------------------------------------------------


def test_fx_refuses_floats_and_bad_rates() -> None:
    with pytest.raises(TypeError):
        convert(100, "USD", "EUR", 0.9)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        convert(100, "USD", "EUR", Decimal(0))
    with pytest.raises(ValueError):
        convert(100, "USD", "USD", Decimal("1.1"))
    assert convert(100, "USD", "USD", Decimal(1)) == 100


# ---- Schedules --------------------------------------------------------------------------------


@PROPS
@given(
    anchor=st.dates(date(2020, 1, 1), date(2035, 12, 31)),
    start=st.dates(date(2020, 1, 1), date(2035, 12, 31)),
    span=st.integers(0, 800),
    freq=st.sampled_from(["weekly", "biweekly", "monthly"]),
    interval=st.integers(1, 4),
)
def test_occurrences_are_sorted_unique_and_in_range(
    anchor: date, start: date, span: int, freq: str, interval: int
) -> None:
    rule = parse_rule({"freq": freq, "interval": interval, "anchor_date": anchor.isoformat()})
    assert rule is not None
    end = start + timedelta(days=span)
    dates = occurrences(rule, start, end)
    assert dates == sorted(set(dates))
    assert all(start <= d <= end for d in dates)
    if freq == "monthly":
        for d in dates:
            last_day = (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
            assert d.day == anchor.day or (d == last_day and anchor.day > d.day)


def test_weekly_goes_backward_from_the_anchor_too() -> None:
    rule = parse_rule({"freq": "biweekly", "anchor_date": "2027-01-15"})
    assert rule is not None
    assert occurrences(rule, date(2026, 12, 25), date(2027, 1, 31)) == [
        date(2027, 1, 1),
        date(2027, 1, 15),
        date(2027, 1, 29),
    ]


def test_semimonthly_15th_and_last_day() -> None:
    rule = parse_rule({"freq": "semimonthly", "days": [15, 31]})
    assert rule is not None
    assert occurrences(rule, date(2027, 2, 1), date(2027, 3, 31)) == [
        date(2027, 2, 15),
        date(2027, 2, 28),
        date(2027, 3, 15),
        date(2027, 3, 31),
    ]


@pytest.mark.parametrize(
    "bad",
    [
        {"freq": "daily"},
        {"freq": "monthly"},
        {"freq": "monthly", "anchor_date": "2027-13-01"},
        {"freq": "weekly", "anchor_date": "2027-01-01", "interval": 0},
        {"freq": "semimonthly", "days": [0]},
        {"freq": "yearly", "dates": ["13-01"]},
        {"freq": "yearly", "dates": []},
    ],
)
def test_unreadable_rules_are_refused(bad: dict[str, object]) -> None:
    with pytest.raises(ScheduleError):
        parse_rule(bad)


# ---- Plan -------------------------------------------------------------------------------------

TODAY = date(2026, 12, 22)


def test_plan_places_repeats_overdue_and_unknown_amounts() -> None:
    monthly = parse_rule({"freq": "monthly", "anchor_date": "2026-12-31"})
    plan = build_plan(
        TODAY,
        bills=[
            BillItem("rent", 90000, date(2026, 12, 31), monthly),
            BillItem("late", 5000, date(2026, 12, 20)),  # unpaid and past due
            BillItem(
                "paid-early", 700, date(2026, 12, 24), paid_dates=frozenset({date(2026, 12, 24)})
            ),
            BillItem("unknown", None, date(2026, 12, 25)),
        ],
        incomes=[
            IncomeItem("pay", 62000, "regular", date(2027, 1, 2)),
            IncomeItem("invoice", 180000, "one_time", date(2027, 1, 3), confirmed=False),
            IncomeItem("varies", None, "irregular", None),
        ],
    )
    # Jan 31 rent is day 40, past the 35-day horizon; the early-paid bill is skipped.
    assert sorted((b.day, b.ref) for b in plan.bills) == [
        (1, "late@overdue"),
        (9, "rent@2026-12-31"),
    ]
    assert plan.overdue == {"late"}
    assert plan.unknown_amounts == {"unknown"}
    assert {(i.ref, i.reliable) for i in plan.incomes} == {
        ("pay@2027-01-02", True),
        ("invoice@2027-01-03", False),
    }
    f = forecast(114000, plan.bills, plan.incomes, 2200, 3000, 10000)
    assert [i.ref for i in f.possible_income] == ["invoice@2027-01-03"]


# ---- Proposals --------------------------------------------------------------------------------

T0 = datetime(2026, 12, 1, tzinfo=UTC)


@PROPS
@given(ids=st.lists(st.text(min_size=1, max_size=5), max_size=20), repeat=st.integers(0, 19))
def test_applying_proposals_is_idempotent(ids: list[str], repeat: int) -> None:
    state = LedgerState()
    proposals = [
        Proposal(pid, "add_transaction", Txn(pid, "chk", -1, "USD", "purchase", T0)) for pid in ids
    ]
    for p in proposals:
        state = apply(state, p)
    assert len(state.transactions) == len(set(ids))
    if proposals:
        again = apply(state, proposals[repeat % len(proposals)])
        assert again == state


def test_first_day_below_is_the_first_dip_not_the_low_point() -> None:
    from money.forecast import first_day_below

    line = [500, 100, -50, 200, -400, -900]
    assert first_day_below(line, 0) == 2  # the low point is day 5
    assert first_day_below(line, 150) == 1
    assert first_day_below([10, 0, 5], 0) is None  # exactly 0 is not below
    assert first_day_below([-1], 0) == 0
