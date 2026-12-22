"""Property tests for the money core, written from docs/money-core.md alone.

Where the contract states a rule exactly, the property compares against a small reference model
written here from that rule (not from the implementation).
"""

import calendar
import itertools
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from typing import Any, NamedTuple, cast

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from money.currency import minor_unit_exponent
from money.forecast import Bill, Forecast, Income, Status, forecast, what_if
from money.fx import convert
from money.ledger import Txn
from money.proposals import LedgerState, Proposal, apply
from money.schedule import occurrences, parse_rule
from money.simplify import Expense, Payment, Settlement, group_net_balances, simplify
from money.spend_rate import cautious_daily_spend, daily_spend
from money.splits import SplitError, split_equal, split_exact, split_percent, split_shares

SETTINGS = settings(max_examples=200, deadline=None)

totals = st.integers(min_value=-(10**12), max_value=10**12)

# --------------------------------------------------------------------------------------------
# Reference models (from the contract text)
# --------------------------------------------------------------------------------------------


def ref_split(total: int, weights: Sequence[int]) -> list[int]:
    """Floor of each exact share; leftovers to the largest remainders, ties by member order."""
    weight_sum = sum(weights)
    magnitude = abs(total)
    floors = [magnitude * w // weight_sum for w in weights]
    remainders = [magnitude * w % weight_sum for w in weights]
    leftover = magnitude - sum(floors)
    order = sorted(range(len(weights)), key=lambda i: (-remainders[i], i))
    for i in order[:leftover]:
        floors[i] += 1
    return [-x for x in floors] if total < 0 else floors


def ref_simplify(net: Mapping[str, int]) -> list[Payment]:
    order = list(net)
    bal = dict(net)
    payments: list[Payment] = []
    while True:
        debtors = [m for m in order if bal[m] < 0]
        if not debtors:
            return payments
        debtor = min(debtors, key=lambda m: bal[m])  # min() keeps the earliest on ties
        creditors = [m for m in order if bal[m] > 0]
        creditor = max(creditors, key=lambda m: bal[m])  # max() keeps the earliest on ties
        amount = min(-bal[debtor], bal[creditor])
        payments.append(Payment(debtor, creditor, amount))
        bal[debtor] += amount
        bal[creditor] -= amount


def ref_status(expected: Sequence[int], cautious: Sequence[int], buffer: int) -> Status:
    if any(x < 0 for x in expected):
        return Status.TROUBLE
    if any(x < buffer for x in expected) or any(x < 0 for x in cautious):
        return Status.TIGHT
    return Status.CLEAR


RANK = {Status.CLEAR: 0, Status.TIGHT: 1, Status.TROUBLE: 2}


class Scenario(NamedTuple):
    balance: int
    bills: tuple[Bill, ...]
    incomes: tuple[Income, ...]
    daily: int
    cautious: int
    buffer: int
    days: int

    def run(self, **changes: Any) -> Forecast:
        s = self._replace(**changes)
        return forecast(s.balance, s.bills, s.incomes, s.daily, s.cautious, s.buffer, days=s.days)


@st.composite
def scenarios(draw: st.DrawFn) -> Scenario:
    days = draw(st.one_of(st.just(35), st.integers(min_value=1, max_value=45)))
    day = st.integers(min_value=1, max_value=days)
    bill_specs = draw(
        st.lists(st.tuples(day, st.integers(min_value=0, max_value=200_000)), max_size=6)
    )
    income_specs = draw(
        st.lists(
            st.tuples(day, st.integers(min_value=0, max_value=200_000), st.booleans()),
            max_size=4,
        )
    )
    bills = tuple(Bill(d, a, f"bill-{i}") for i, (d, a) in enumerate(bill_specs))
    incomes = tuple(
        Income(d, a, f"income-{i}", reliable=r) for i, (d, a, r) in enumerate(income_specs)
    )
    return Scenario(
        balance=draw(st.integers(min_value=-50_000, max_value=500_000)),
        bills=bills,
        incomes=incomes,
        daily=draw(st.integers(min_value=0, max_value=10_000)),
        cautious=draw(st.integers(min_value=0, max_value=15_000)),
        buffer=draw(st.integers(min_value=0, max_value=100_000)),
        days=days,
    )


# --------------------------------------------------------------------------------------------
# splits
# --------------------------------------------------------------------------------------------

members_st = st.integers(min_value=1, max_value=12)
shares_st = st.lists(st.integers(min_value=1, max_value=1000), min_size=1, max_size=12)


@st.composite
def basis_points(draw: st.DrawFn) -> list[int]:
    cuts = sorted(draw(st.lists(st.integers(min_value=0, max_value=10000), max_size=8)))
    bounds = [0, *cuts, 10000]
    return [b - a for a, b in itertools.pairwise(bounds)]


def assert_valid_split(result: list[int], total: int, weights: Sequence[int]) -> None:
    assert len(result) == len(weights)
    assert sum(result) == total
    weight_sum = sum(weights)
    for share, w in zip(result, weights, strict=True):
        assert abs(Fraction(share) - Fraction(total * w, weight_sum)) < 1
    assert result == ref_split(total, weights)


@SETTINGS
@given(total=totals, members=members_st)
def test_split_equal_properties(total: int, members: int) -> None:
    result = split_equal(total, members)
    assert_valid_split(result, total, [1] * members)
    assert split_equal(-total, members) == [-x for x in result]


@SETTINGS
@given(total=totals, shares=shares_st)
def test_split_shares_properties(total: int, shares: list[int]) -> None:
    result = split_shares(total, shares)
    assert_valid_split(result, total, shares)
    assert split_shares(-total, shares) == [-x for x in result]


@SETTINGS
@given(total=totals, bps=basis_points())
def test_split_percent_properties(total: int, bps: list[int]) -> None:
    result = split_percent(total, bps)
    assert_valid_split(result, total, bps)
    assert split_percent(-total, bps) == [-x for x in result]


@SETTINGS
@given(amounts=st.lists(st.integers(min_value=-(10**9), max_value=10**9), min_size=1))
def test_split_exact_returns_the_amounts(amounts: list[int]) -> None:
    assert split_exact(sum(amounts), amounts) == amounts


@SETTINGS
@given(total=totals, members=st.integers(max_value=0))
def test_split_equal_rejects_no_members(total: int, members: int) -> None:
    with pytest.raises(SplitError):
        split_equal(total, members)


@SETTINGS
@given(
    total=totals,
    shares=shares_st,
    bad=st.integers(max_value=0),
    position=st.integers(min_value=0, max_value=12),
)
def test_split_shares_rejects_share_below_one(
    total: int, shares: list[int], bad: int, position: int
) -> None:
    shares = [*shares]
    shares.insert(position % (len(shares) + 1), bad)
    with pytest.raises(SplitError):
        split_shares(total, shares)


@SETTINGS
@given(
    total=totals,
    bps=st.lists(st.integers(min_value=0, max_value=10000), min_size=1, max_size=8),
)
def test_split_percent_rejects_wrong_sum(total: int, bps: list[int]) -> None:
    assume(sum(bps) != 10000)
    with pytest.raises(SplitError):
        split_percent(total, bps)


@SETTINGS
@given(
    amounts=st.lists(st.integers(min_value=-(10**9), max_value=10**9), min_size=1),
    off=st.integers(min_value=-1000, max_value=1000).filter(lambda x: x != 0),
)
def test_split_exact_rejects_wrong_sum(amounts: list[int], off: int) -> None:
    with pytest.raises(SplitError):
        split_exact(sum(amounts) + off, amounts)


# --------------------------------------------------------------------------------------------
# simplify
# --------------------------------------------------------------------------------------------


@st.composite
def zero_sum_nets(draw: st.DrawFn) -> dict[str, int]:
    values = draw(st.lists(st.integers(min_value=-(10**9), max_value=10**9), max_size=11))
    values.append(-sum(values))
    order = draw(st.permutations(range(len(values))))
    return {f"m{i}": values[j] for i, j in enumerate(order)}


@SETTINGS
@given(net=zero_sum_nets())
def test_simplify_properties(net: dict[str, int]) -> None:
    payments = simplify(net)
    after = dict(net)
    for p in payments:
        assert p.amount_minor > 0
        assert p.from_member in net
        assert p.to_member in net
        after[p.from_member] += p.amount_minor
        after[p.to_member] -= p.amount_minor
    assert all(v == 0 for v in after.values())
    assert len(payments) <= len(net) - 1
    assert simplify(dict(net)) == payments  # deterministic
    assert payments == ref_simplify(net)


@SETTINGS
@given(
    net=st.dictionaries(
        st.sampled_from([f"m{i}" for i in range(8)]),
        st.integers(min_value=-(10**9), max_value=10**9),
        min_size=1,
    )
)
def test_simplify_rejects_nets_not_summing_to_zero(net: dict[str, int]) -> None:
    assume(sum(net.values()) != 0)
    with pytest.raises(ValueError):
        simplify(net)


MEMBERS = ["A", "B", "C", "D"]
CURRENCIES = ["USD", "EUR", "JPY"]


@st.composite
def expenses_st(draw: st.DrawFn) -> Expense:
    payer = draw(st.sampled_from(MEMBERS))
    shares = draw(
        st.dictionaries(
            st.sampled_from(MEMBERS), st.integers(min_value=0, max_value=100_000), min_size=1
        )
    )
    return Expense(payer, draw(st.sampled_from(CURRENCIES)), sum(shares.values()), shares)


@st.composite
def settlements_st(draw: st.DrawFn) -> Settlement:
    frm = draw(st.sampled_from(MEMBERS))
    to = draw(st.sampled_from([m for m in MEMBERS if m != frm]))
    amount = draw(st.integers(min_value=1, max_value=100_000))
    return Settlement(frm, to, amount, draw(st.sampled_from(CURRENCIES)))


def normalise(nets: Mapping[str, Mapping[str, int]]) -> dict[str, dict[str, int]]:
    cleaned = {cur: {m: v for m, v in per.items() if v != 0} for cur, per in nets.items()}
    return {cur: per for cur, per in cleaned.items() if per}


@SETTINGS
@given(
    expenses=st.lists(expenses_st(), max_size=8),
    settlements=st.lists(settlements_st(), max_size=6),
)
def test_group_net_balances_per_currency(
    expenses: list[Expense], settlements: list[Settlement]
) -> None:
    nets = group_net_balances(expenses, settlements)
    used = {e.currency for e in expenses} | {s.currency for s in settlements}
    assert set(nets) <= used
    for per in nets.values():
        assert sum(per.values()) == 0
    reference: dict[str, dict[str, int]] = {}
    for e in expenses:
        per = reference.setdefault(e.currency, {})
        per[e.payer] = per.get(e.payer, 0) + e.total_minor
        for member, share in e.shares.items():
            per[member] = per.get(member, 0) - share
    for s in settlements:
        per = reference.setdefault(s.currency, {})
        per[s.from_member] = per.get(s.from_member, 0) + s.amount_minor
        per[s.to_member] = per.get(s.to_member, 0) - s.amount_minor
    assert normalise(nets) == normalise(reference)
    # Never mixes currencies: each currency alone gives the same nets.
    for cur in used:
        alone = group_net_balances(
            [e for e in expenses if e.currency == cur],
            [s for s in settlements if s.currency == cur],
        )
        assert normalise(alone).get(cur, {}) == normalise(nets).get(cur, {})


# --------------------------------------------------------------------------------------------
# forecast
# --------------------------------------------------------------------------------------------


@SETTINGS
@given(s=scenarios())
def test_forecast_lines_follow_the_daily_rule(s: Scenario) -> None:
    f = s.run()
    assert len(f.expected) == s.days + 1
    assert len(f.cautious) == s.days + 1
    assert f.expected[0] == s.balance
    assert f.cautious[0] == s.balance
    for d in range(1, s.days + 1):
        bills = sum(b.amount_minor for b in s.bills if b.day == d)
        income = sum(i.amount_minor for i in s.incomes if i.day == d and i.reliable)
        assert f.expected[d] - f.expected[d - 1] == -s.daily - bills + income
        assert f.cautious[d] - f.cautious[d - 1] == -s.cautious - bills + income


@SETTINGS
@given(s=scenarios())
def test_forecast_status_low_point_and_bill_windows(s: Scenario) -> None:
    f = s.run()
    assert f.status == ref_status(f.expected, f.cautious, s.buffer)
    low = min(f.expected)
    assert f.low_amount == low
    assert f.low_day == list(f.expected).index(low)
    assert f.possible_income == tuple(i for i in s.incomes if not i.reliable)
    event_days = {b.day for b in s.bills} | {i.day for i in s.incomes if i.reliable}
    want: dict[str, Status] = {}
    for b in s.bills:
        later = [d for d in event_days if d > b.day]
        end = min(later) - 1 if later else s.days
        window = slice(b.day, end + 1)
        want[b.ref] = ref_status(f.expected[window], f.cautious[window], s.buffer)
    assert f.bill_status == want


@SETTINGS
@given(s=scenarios(), data=st.data())
def test_adding_a_bill_never_raises_a_balance(s: Scenario, data: st.DataObject) -> None:
    extra = Bill(
        data.draw(st.integers(min_value=1, max_value=s.days)),
        data.draw(st.integers(min_value=0, max_value=200_000)),
        "extra-bill",
    )
    f = s.run()
    g = s.run(bills=(*s.bills, extra))
    assert all(b <= a for a, b in zip(f.expected, g.expected, strict=True))
    assert all(b <= a for a, b in zip(f.cautious, g.cautious, strict=True))
    assert RANK[g.status] >= RANK[f.status]


@SETTINGS
@given(s=scenarios(), data=st.data())
def test_unreliable_income_never_changes_the_line(s: Scenario, data: st.DataObject) -> None:
    extra = Income(
        data.draw(st.integers(min_value=1, max_value=s.days)),
        data.draw(st.integers(min_value=0, max_value=200_000)),
        "maybe",
        reliable=False,
    )
    f = s.run()
    g = s.run(incomes=(*s.incomes, extra))
    assert g.expected == f.expected
    assert g.cautious == f.cautious
    assert g.status == f.status
    assert g.bill_status == f.bill_status
    assert extra in g.possible_income


@SETTINGS
@given(s=scenarios(), more=st.integers(min_value=0, max_value=200_000))
def test_raising_the_buffer_never_improves_status(s: Scenario, more: int) -> None:
    f = s.run()
    g = s.run(buffer=s.buffer + more)
    assert RANK[g.status] >= RANK[f.status]
    for ref, status in f.bill_status.items():
        assert RANK[g.bill_status[ref]] >= RANK[status]


@SETTINGS
@given(s=scenarios(), more=st.integers(min_value=0, max_value=10_000))
def test_cautious_never_above_expected_when_cautious_spend_is_higher(
    s: Scenario, more: int
) -> None:
    f = s.run(cautious=s.daily + more)
    assert all(c <= e for c, e in zip(f.cautious, f.expected, strict=True))


@SETTINGS
@given(s=scenarios(), data=st.data())
def test_what_if_only_lowers_the_line_from_the_extra_day(s: Scenario, data: st.DataObject) -> None:
    extra_day = data.draw(st.integers(min_value=1, max_value=s.days))
    extra = data.draw(st.integers(min_value=0, max_value=200_000))
    before, after = what_if(
        s.balance,
        s.bills,
        s.incomes,
        s.daily,
        s.cautious,
        s.buffer,
        extra,
        extra_day,
        days=s.days,
    )
    plain = s.run()
    assert before.expected == plain.expected
    assert before.cautious == plain.cautious
    assert before.status == plain.status
    for d in range(s.days + 1):
        if d < extra_day:
            assert after.expected[d] == before.expected[d]
            assert after.cautious[d] == before.cautious[d]
        else:
            assert after.expected[d] <= before.expected[d]
            assert after.expected[d] == before.expected[d] - extra
            assert after.cautious[d] == before.cautious[d] - extra
    assert RANK[after.status] >= RANK[before.status]


# --------------------------------------------------------------------------------------------
# fx
# --------------------------------------------------------------------------------------------

# 0-, 2- and 3-decimal currencies.
codes = st.sampled_from(["USD", "EUR", "GBP", "INR", "JPY", "KRW", "KWD", "BHD"])
amounts = st.integers(min_value=-(10**12), max_value=10**12)
rates = st.decimals(
    min_value=Decimal("0.000001"),
    max_value=Decimal(1000),
    places=6,
    allow_nan=False,
    allow_infinity=False,
)


@SETTINGS
@given(amount=amounts, code=codes)
def test_fx_same_currency_is_identity(amount: int, code: str) -> None:
    assert convert(amount, code, code, Decimal(1)) == amount


@SETTINGS
@given(a=amounts, b=amounts, src=codes, dst=codes, rate=rates)
def test_fx_monotonic_and_half_even(a: int, b: int, src: str, dst: str, rate: Decimal) -> None:
    assume(src != dst)
    low, high = min(a, b), max(a, b)
    assert convert(low, src, dst, rate) <= convert(high, src, dst, rate)
    shift = minor_unit_exponent(dst) - minor_unit_exponent(src)
    exact = Fraction(a) * Fraction(rate) * Fraction(10) ** shift
    assert convert(a, src, dst, rate) == round(exact)  # round() on Fraction is half-even


@SETTINGS
@given(amount=amounts, rate=st.floats(min_value=0.001, max_value=1000))
def test_fx_float_rate_is_refused(amount: int, rate: float) -> None:
    with pytest.raises(TypeError):
        convert(amount, "EUR", "USD", cast(Any, rate))


# --------------------------------------------------------------------------------------------
# schedule
# --------------------------------------------------------------------------------------------

anchors = st.dates(min_value=date(2020, 1, 1), max_value=date(2032, 12, 31))


def last_day(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def months_between(start: date, end: date) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def assert_sorted_unique_inside(result: list[date], start: date, end: date) -> None:
    assert result == sorted(set(result))
    assert all(start <= d <= end for d in result)


@SETTINGS
@given(
    anchor=anchors,
    offset=st.integers(min_value=0, max_value=400),
    span=st.integers(min_value=0, max_value=800),
)
def test_monthly_occurrences(anchor: date, offset: int, span: int) -> None:
    rule = parse_rule({"freq": "monthly", "anchor_date": anchor.isoformat()})
    assert rule is not None
    start = anchor + timedelta(days=offset)
    end = start + timedelta(days=span)
    result = occurrences(rule, start, end)
    assert_sorted_unique_inside(result, start, end)
    for d in result:
        assert d.day == min(anchor.day, last_day(d.year, d.month))
    want = [
        date(y, m, min(anchor.day, last_day(y, m)))
        for y, m in months_between(start, end)
        if start <= date(y, m, min(anchor.day, last_day(y, m))) <= end
    ]
    assert result == want


@SETTINGS
@given(
    anchor=anchors,
    freq=st.sampled_from(["weekly", "biweekly"]),
    interval=st.integers(min_value=1, max_value=4),
    offset=st.integers(min_value=-400, max_value=400),
    span=st.integers(min_value=0, max_value=400),
)
def test_weekly_occurrences(anchor: date, freq: str, interval: int, offset: int, span: int) -> None:
    rule = parse_rule({"freq": freq, "interval": interval, "anchor_date": anchor.isoformat()})
    assert rule is not None
    start = anchor + timedelta(days=offset)
    end = start + timedelta(days=span)
    step = (7 if freq == "weekly" else 14) * interval
    result = occurrences(rule, start, end)
    assert_sorted_unique_inside(result, start, end)
    want = [
        start + timedelta(days=k)
        for k in range(span + 1)
        if (start + timedelta(days=k) - anchor).days % step == 0
    ]
    assert result == want


@SETTINGS
@given(
    days=st.lists(
        st.one_of(st.integers(min_value=1, max_value=28), st.just(31)),
        min_size=2,
        max_size=2,
        unique=True,
    ),
    start=anchors,
    span=st.integers(min_value=0, max_value=500),
)
def test_semimonthly_occurrences(days: list[int], start: date, span: int) -> None:
    rule = parse_rule({"freq": "semimonthly", "days": sorted(days)})
    assert rule is not None
    end = start + timedelta(days=span)
    result = occurrences(rule, start, end)
    assert_sorted_unique_inside(result, start, end)
    want = sorted(
        {
            date(y, m, last_day(y, m) if d == 31 else d)
            for y, m in months_between(start, end)
            for d in days
        }
    )
    assert result == [x for x in want if start <= x <= end]


@SETTINGS
@given(
    picks=st.lists(
        st.dates(min_value=date(2028, 1, 1), max_value=date(2028, 12, 31)),
        min_size=1,
        max_size=4,
        unique=True,
    ),
    start=anchors,
    span=st.integers(min_value=0, max_value=1200),
)
def test_yearly_occurrences(picks: list[date], start: date, span: int) -> None:
    rule = parse_rule({"freq": "yearly", "dates": [p.strftime("%m-%d") for p in picks]})
    assert rule is not None
    end = start + timedelta(days=span)
    result = occurrences(rule, start, end)
    assert_sorted_unique_inside(result, start, end)
    want: set[date] = set()
    for year in range(start.year, end.year + 1):
        for p in picks:
            day = 28 if (p.month, p.day) == (2, 29) and not calendar.isleap(year) else p.day
            want.add(date(year, p.month, day))
    assert result == sorted(x for x in want if start <= x <= end)


# --------------------------------------------------------------------------------------------
# spend_rate
# --------------------------------------------------------------------------------------------

TODAY = date(2027, 3, 1)


@SETTINGS
@given(
    spend=st.dictionaries(
        st.integers(min_value=0, max_value=120).map(lambda n: TODAY - timedelta(days=n)),
        st.integers(min_value=-5_000, max_value=50_000),
        max_size=60,
    ),
    history=st.integers(min_value=0, max_value=120),
)
def test_spend_rate_properties(spend: dict[date, int], history: int) -> None:
    history_start = TODAY - timedelta(days=history)
    days = min(56, history)
    expected = daily_spend(spend, TODAY, history_start)
    if days < 14:
        assert expected is None
        assert cautious_daily_spend(spend, TODAY, history_start, 0) is None
        return
    window = sum(v for d, v in spend.items() if TODAY - timedelta(days=days) <= d < TODAY)
    assert expected == -(-max(0, window) // days)
    cautious = cautious_daily_spend(spend, TODAY, history_start, expected)
    assert cautious is not None
    assert cautious >= expected
    blocks = min(8, days // 7)
    totals_ = sorted(
        max(
            0,
            sum(
                v
                for d, v in spend.items()
                if TODAY - timedelta(days=7 * k + 7) <= d <= TODAY - timedelta(days=7 * k + 1)
            ),
        )
        for k in range(blocks)
    )
    rank = -(-8 * blocks // 10)  # ceil(0.8 * N), 1-based
    p80 = totals_[rank - 1]
    assert cautious == max(expected, -(-p80 // 7))


# --------------------------------------------------------------------------------------------
# proposals
# --------------------------------------------------------------------------------------------


def txn_for(proposal_id: str) -> Txn:
    fields: dict[str, Any] = {
        "id": f"txn-{proposal_id}",
        "account_id": "chk",
        "amount_minor": -1000,
        "currency": "USD",
        "kind": "purchase",
        "occurred_at": datetime(2027, 1, 10, 12, 0, tzinfo=UTC),
    }
    return Txn(**fields)


def proposal_for(proposal_id: str) -> Proposal:
    return Proposal(id=proposal_id, kind="add_transaction", txn=txn_for(proposal_id))


proposal_ids = st.sampled_from([f"p{i}" for i in range(10)])


@SETTINGS
@given(seen=st.lists(proposal_ids, max_size=10, unique=True), pid=proposal_ids)
def test_apply_is_idempotent(seen: list[str], pid: str) -> None:
    state = LedgerState()
    for s in seen:
        state = apply(state, proposal_for(s))
    once = apply(state, proposal_for(pid))
    assert apply(once, proposal_for(pid)) == once
    assert pid in once.applied


@SETTINGS
@given(sequence=st.lists(proposal_ids, max_size=25))
def test_distinct_proposals_add_one_transaction_each(sequence: list[str]) -> None:
    state = LedgerState()
    for pid in sequence:
        before = len(state.transactions)
        already = pid in state.applied
        state = apply(state, proposal_for(pid))
        assert len(state.transactions) == before + (0 if already else 1)
    assert len(state.transactions) == len(set(sequence))
    assert state.applied == frozenset(sequence)
    assert sorted(t.id for t in state.transactions) == sorted(f"txn-{p}" for p in set(sequence))
