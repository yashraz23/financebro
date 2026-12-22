"""Golden values for the money core, derived by hand from docs/money-core.md and SPEC section 10.

Every expected number below was worked out on paper from the contract; the arithmetic is in the
comments. Nothing here was taken from the implementation.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

import pytest

from money.forecast import Bill, Income, Status, amount_to_keep_buffer, forecast, what_if
from money.fx import convert
from money.ledger import (
    Account,
    Snapshot,
    Txn,
    balance,
    card_bill_amount,
    is_everyday_spend,
    spend_amount,
    spending_total,
)
from money.proposals import LedgerState, Proposal, apply
from money.schedule import ScheduleError, occurrences, parse_rule
from money.simplify import (
    Expense,
    Payment,
    Settlement,
    group_net_balances,
    net_balances,
    simplify,
)
from money.spend_rate import cautious_daily_spend, daily_spend
from money.splits import SplitError, split_equal, split_exact, split_percent, split_shares

# --------------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------------


def make_txn(
    txn_id: str,
    account_id: str,
    amount_minor: int,
    kind: str,
    occurred_at: datetime,
    currency: str = "USD",
    **extra: Any,
) -> Txn:
    """Build a Txn by keyword so the test doesn't depend on how `kind`/`status` are typed."""
    fields: dict[str, Any] = {
        "id": txn_id,
        "account_id": account_id,
        "amount_minor": amount_minor,
        "currency": currency,
        "kind": kind,
        "occurred_at": occurred_at,
        **extra,
    }
    return Txn(**fields)


def make_account(
    account_id: str, account_type: str, currency: str = "USD", **extra: Any
) -> Account:
    fields: dict[str, Any] = {
        "id": account_id,
        "type": account_type,
        "currency": currency,
        **extra,
    }
    return Account(**fields)


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2027, 1, 10, hour, minute, tzinfo=UTC)


def without_zeros(nets: dict[str, dict[str, int]]) -> dict[str, dict[str, int]]:
    """Drop zero balances (and currencies left empty): whether they are listed is unspecified."""
    cleaned = {cur: {m: v for m, v in per.items() if v != 0} for cur, per in nets.items()}
    return {cur: per for cur, per in cleaned.items() if per}


# --------------------------------------------------------------------------------------------
# money.fx
# --------------------------------------------------------------------------------------------


def test_fx_eur_to_usd() -> None:
    # 100000 * 1.0873 * 10^(2-2) = 108730 exactly.
    assert convert(100000, "EUR", "USD", Decimal("1.0873")) == 108730


def test_fx_jpy_to_usd() -> None:
    # 12345 * 0.006712 * 10^(2-0) = 12345 * 0.6712 = 8285.964 -> 8286.
    assert convert(12345, "JPY", "USD", Decimal("0.006712")) == 8286


def test_fx_kwd_to_usd() -> None:
    # 1234 * 3.2541 * 10^(2-3) = 1234 * 0.32541 = 401.55594 -> 402.
    assert convert(1234, "KWD", "USD", Decimal("3.2541")) == 402


def test_fx_usd_to_jpy_scales_up_exponent() -> None:
    # 1000 cents (USD 10.00) at 150 JPY/USD: 1000 * 150 * 10^(0-2) = 1500 yen.
    assert convert(1000, "USD", "JPY", Decimal("150")) == 1500


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        (1, 0),  # 0.5 -> 0 (half-even: 0 is even)
        (3, 2),  # 1.5 -> 2
        (5, 2),  # 2.5 -> 2
        (7, 4),  # 3.5 -> 4
        (-1, 0),  # -0.5 -> 0
        (-3, -2),  # -1.5 -> -2
        (-5, -2),  # -2.5 -> -2
        (0, 0),
    ],
)
def test_fx_half_even_ties(amount: int, expected: int) -> None:
    assert convert(amount, "USD", "EUR", Decimal("0.5")) == expected


def test_fx_non_tie_rounds_to_nearest() -> None:
    # 7 * 0.3 = 2.1 -> 2; 9 * 0.3 = 2.7 -> 3.
    assert convert(7, "USD", "EUR", Decimal("0.3")) == 2
    assert convert(9, "USD", "EUR", Decimal("0.3")) == 3


def test_fx_same_currency_is_identity() -> None:
    assert convert(123456, "USD", "USD", Decimal(1)) == 123456
    assert convert(-77, "JPY", "JPY", Decimal("1.000")) == -77


def test_fx_same_currency_rate_must_be_one() -> None:
    with pytest.raises(ValueError):
        convert(100, "USD", "USD", Decimal("1.1"))


@pytest.mark.parametrize("rate", [Decimal(0), Decimal("-1.2")])
def test_fx_rate_must_be_positive(rate: Decimal) -> None:
    with pytest.raises(ValueError):
        convert(100, "EUR", "USD", rate)


@pytest.mark.parametrize("rate", [1.0873, 1, "1.0873"])
def test_fx_rate_must_be_decimal(rate: object) -> None:
    with pytest.raises(TypeError):
        convert(100, "EUR", "USD", cast(Any, rate))


def test_fx_unknown_currency_is_refused() -> None:
    with pytest.raises(ValueError):
        convert(100, "XYZ", "USD", Decimal("1.5"))


# --------------------------------------------------------------------------------------------
# money.splits (SPEC 7.2, SPEC 10)
# --------------------------------------------------------------------------------------------


def test_split_100_dollars_equally_by_3() -> None:
    # 10000/3 = 3333.33 each; floors 3333*3 = 9999, 1 leftover; remainders tie -> member 0.
    assert split_equal(10000, 3) == [3334, 3333, 3333]


def test_split_5_cents_equally_by_3() -> None:
    # 5/3 = 1.67 each; floors 1*3 = 3, 2 leftover -> members 0 and 1.
    assert split_equal(5, 3) == [2, 2, 1]


def test_split_80_dollars_by_shares_2_1_1() -> None:
    # 8000 * 2/4 = 4000, 8000 * 1/4 = 2000 twice; no leftover.
    assert split_shares(8000, [2, 1, 1]) == [4000, 2000, 2000]


def test_split_jpy_100_equally_by_3() -> None:
    # Yen have no decimals: 100/3 = 33.33, 1 leftover -> member 0.
    assert split_equal(100, 3) == [34, 33, 33]


def test_split_kwd_1000_equally_by_3() -> None:
    # KWD 1.000 in fils: 1000/3 = 333.33, 1 leftover -> member 0.
    assert split_equal(1000, 3) == [334, 333, 333]


def test_split_negative_total_negates_every_share() -> None:
    # Split |-10000| = [3334, 3333, 3333], then negate.
    assert split_equal(-10000, 3) == [-3334, -3333, -3333]
    assert split_equal(-5, 3) == [-2, -2, -1]


def test_split_zero_total() -> None:
    assert split_equal(0, 4) == [0, 0, 0, 0]


def test_split_one_member_gets_everything() -> None:
    assert split_equal(12345, 1) == [12345]


def test_split_leftover_goes_to_largest_remainder_not_first_member() -> None:
    # 100 by shares [1, 2]: exact 33.33 and 66.67; floors 33 + 66 = 99; 1 leftover goes to the
    # larger remainder (0.67, member 1), not to member 0.
    assert split_shares(100, [1, 2]) == [33, 67]


def test_split_shares_ties_by_member_order() -> None:
    # 10 by [1, 1, 1]: 3.33 each, 1 leftover -> member 0.
    assert split_shares(10, [1, 1, 1]) == [4, 3, 3]
    # 11 by [3, 1, 3]: exact 4.714, 1.571, 4.714; floors 4 + 1 + 4 = 9; 2 leftover.
    # Remainders 5/7, 4/7, 5/7 -> members 0 and 2 (tie broken by order, both get one).
    assert split_shares(11, [3, 1, 3]) == [5, 1, 5]


def test_split_percent() -> None:
    # 7 at 25% / 25% / 50%: exact 1.75, 1.75, 3.5; floors 1 + 1 + 3 = 5; 2 leftover.
    # Remainders 0.75, 0.75, 0.5 -> members 0 and 1.
    assert split_percent(7, [2500, 2500, 5000]) == [2, 2, 3]
    # 1 at 50/50: 0.5 each, tie -> member 0.
    assert split_percent(1, [5000, 5000]) == [1, 0]
    # 0 basis points is allowed.
    assert split_percent(100, [0, 10000]) == [0, 100]
    # 10000 at 33.33/33.33/33.34 -> exactly 3333, 3333, 3334.
    assert split_percent(10000, [3333, 3333, 3334]) == [3333, 3333, 3334]
    # Negative: |-7| split as above, negated.
    assert split_percent(-7, [2500, 2500, 5000]) == [-2, -2, -3]


def test_split_exact() -> None:
    assert split_exact(10000, [6000, 2500, 1500]) == [6000, 2500, 1500]


@pytest.mark.parametrize("members", [0, -1])
def test_split_equal_needs_a_member(members: int) -> None:
    with pytest.raises(SplitError):
        split_equal(100, members)


@pytest.mark.parametrize("shares", [[0, 1], [2, -1], [1, 0, 1]])
def test_split_shares_must_be_at_least_one(shares: list[int]) -> None:
    with pytest.raises(SplitError):
        split_shares(100, shares)


@pytest.mark.parametrize("bps", [[5000, 4999], [5000, 5001], [10000, 1], [-1, 10001]])
def test_split_percent_must_be_non_negative_and_sum_to_10000(bps: list[int]) -> None:
    with pytest.raises(SplitError):
        split_percent(100, bps)


def test_split_exact_must_sum_to_total() -> None:
    with pytest.raises(SplitError):
        split_exact(10000, [6000, 3999])


def test_split_error_is_a_value_error() -> None:
    assert issubclass(SplitError, ValueError)


# --------------------------------------------------------------------------------------------
# money.simplify (SPEC 7.2, SPEC 10)
# --------------------------------------------------------------------------------------------


def test_net_balances_a_owes_b_b_owes_c() -> None:
    nets = net_balances([("A", "B", 2000), ("B", "C", 2000)])
    # A -2000; B +2000 -2000 = 0 (still listed); C +2000. Order of first appearance.
    assert nets == {"A": -2000, "B": 0, "C": 2000}
    assert list(nets) == ["A", "B", "C"]


def test_simplify_a_owes_b_b_owes_c() -> None:
    # SPEC 10: A owes B $20, B owes C $20 -> A pays C $20.
    nets = net_balances([("A", "B", 2000), ("B", "C", 2000)])
    assert simplify(nets) == [Payment("A", "C", 2000)]


def test_simplify_greedy_biggest_first() -> None:
    # Biggest debtor A(-500) pays biggest creditor C(600) 500 -> A 0, C 100.
    # Biggest debtor B(-300) pays biggest creditor D(200) 200 -> B -100, D 0.
    # B(-100) pays C(100) 100 -> all zero.
    net = {"A": -500, "B": -300, "C": 600, "D": 200}
    assert simplify(net) == [
        Payment("A", "C", 500),
        Payment("B", "D", 200),
        Payment("B", "C", 100),
    ]


def test_simplify_debtor_ties_go_to_earlier_member() -> None:
    # A and B both -100: A goes first.
    assert simplify({"A": -100, "B": -100, "C": 200}) == [
        Payment("A", "C", 100),
        Payment("B", "C", 100),
    ]
    # Same with B listed first: B goes first.
    assert simplify({"B": -100, "A": -100, "C": 200}) == [
        Payment("B", "C", 100),
        Payment("A", "C", 100),
    ]


def test_simplify_creditor_ties_go_to_earlier_member() -> None:
    assert simplify({"A": -200, "B": 100, "C": 100}) == [
        Payment("A", "B", 100),
        Payment("A", "C", 100),
    ]


def test_simplify_all_zero_needs_no_payments() -> None:
    assert simplify({"A": 0, "B": 0}) == []
    assert simplify({}) == []


def test_simplify_rejects_nets_not_summing_to_zero() -> None:
    with pytest.raises(ValueError):
        simplify({"A": -100, "B": 99})


def test_group_net_balances_keeps_currencies_apart() -> None:
    expenses = [
        # USD: A paid 9000 split 3000 each -> A +9000-3000 = +6000, B -3000, C -3000.
        Expense("A", "USD", 9000, {"A": 3000, "B": 3000, "C": 3000}),
        # EUR: B paid 4000 split 2000 each -> B +4000-2000 = +2000, A -2000.
        Expense("B", "EUR", 4000, {"A": 2000, "B": 2000}),
    ]
    # B pays A 1000 USD: B -3000+1000 = -2000; A +6000-1000 = +5000.
    settlements = [Settlement("B", "A", 1000, "USD")]
    nets = group_net_balances(expenses, settlements)
    assert without_zeros(nets) == {
        "USD": {"A": 5000, "B": -2000, "C": -3000},
        "EUR": {"A": -2000, "B": 2000},
    }


def test_group_net_balances_rejects_shares_not_summing_to_total() -> None:
    with pytest.raises(ValueError):
        group_net_balances([Expense("A", "USD", 9000, {"A": 3000, "B": 3000})], [])


# --------------------------------------------------------------------------------------------
# money.schedule
# --------------------------------------------------------------------------------------------


def test_parse_rule_none_is_one_time() -> None:
    assert parse_rule(None) is None


def test_monthly_clamps_to_month_end_without_drifting() -> None:
    rule = parse_rule({"freq": "monthly", "anchor_date": "2027-01-31"})
    assert rule is not None
    # Golden: Jan 31 -> Feb 28 -> Mar 31 (not Mar 28).
    assert occurrences(rule, date(2027, 2, 1), date(2027, 3, 31)) == [
        date(2027, 2, 28),
        date(2027, 3, 31),
    ]
    assert occurrences(rule, date(2027, 1, 1), date(2027, 5, 31)) == [
        date(2027, 1, 31),
        date(2027, 2, 28),
        date(2027, 3, 31),
        date(2027, 4, 30),
        date(2027, 5, 31),
    ]


def test_monthly_leap_february() -> None:
    # Anchor day 30; Feb 2028 has 29 days -> Feb 29; March back to 30.
    rule = parse_rule({"freq": "monthly", "interval": 1, "anchor_date": "2028-01-30"})
    assert rule is not None
    assert occurrences(rule, date(2028, 2, 1), date(2028, 3, 31)) == [
        date(2028, 2, 29),
        date(2028, 3, 30),
    ]


def test_monthly_interval_counts_months_from_anchor() -> None:
    # Every 3 months from Jan 31: Jan 31, Apr 30 (clamped), Jul 31, Oct 31.
    rule = parse_rule({"freq": "monthly", "interval": 3, "anchor_date": "2027-01-31"})
    assert rule is not None
    assert occurrences(rule, date(2027, 1, 1), date(2027, 12, 31)) == [
        date(2027, 1, 31),
        date(2027, 4, 30),
        date(2027, 7, 31),
        date(2027, 10, 31),
    ]


def test_yearly_feb_29_falls_back_to_feb_28() -> None:
    rule = parse_rule({"freq": "yearly", "dates": ["02-29"]})
    assert rule is not None
    # Golden: 2028 is a leap year (Feb 29); 2029 is not (Feb 28). Sorted.
    assert occurrences(rule, date(2028, 1, 1), date(2029, 12, 31)) == [
        date(2028, 2, 29),
        date(2029, 2, 28),
    ]


def test_yearly_multiple_dates() -> None:
    rule = parse_rule({"freq": "yearly", "dates": ["04-15", "01-15"]})
    assert rule is not None
    assert occurrences(rule, date(2027, 1, 1), date(2027, 12, 31)) == [
        date(2027, 1, 15),
        date(2027, 4, 15),
    ]


def test_semimonthly_31_means_last_day() -> None:
    rule = parse_rule({"freq": "semimonthly", "days": [15, 31]})
    assert rule is not None
    assert occurrences(rule, date(2027, 2, 1), date(2027, 4, 30)) == [
        date(2027, 2, 15),
        date(2027, 2, 28),
        date(2027, 3, 15),
        date(2027, 3, 31),
        date(2027, 4, 15),
        date(2027, 4, 30),
    ]


def test_weekly_steps_both_directions_from_anchor() -> None:
    rule = parse_rule({"freq": "weekly", "anchor_date": "2027-01-06"})
    assert rule is not None
    # Forwards: Jan 6, 13, 20, 27.
    assert occurrences(rule, date(2027, 1, 1), date(2027, 1, 31)) == [
        date(2027, 1, 6),
        date(2027, 1, 13),
        date(2027, 1, 20),
        date(2027, 1, 27),
    ]
    # Backwards: Jan 6 - 7 = Dec 30, - 14 = Dec 23 (Dec 16 is before the start).
    assert occurrences(rule, date(2026, 12, 20), date(2027, 1, 6)) == [
        date(2026, 12, 23),
        date(2026, 12, 30),
        date(2027, 1, 6),
    ]


def test_biweekly_and_interval() -> None:
    biweekly = parse_rule({"freq": "biweekly", "anchor_date": "2027-01-06"})
    assert biweekly is not None
    # Step 14: Jan 6, Jan 20, Feb 3, Feb 17 (Mar 3 is past the end).
    assert occurrences(biweekly, date(2027, 1, 1), date(2027, 2, 28)) == [
        date(2027, 1, 6),
        date(2027, 1, 20),
        date(2027, 2, 3),
        date(2027, 2, 17),
    ]
    # weekly x2 is also a 14-day step.
    weekly2 = parse_rule({"freq": "weekly", "interval": 2, "anchor_date": "2027-01-06"})
    assert weekly2 is not None
    assert occurrences(weekly2, date(2027, 1, 1), date(2027, 2, 28)) == occurrences(
        biweekly, date(2027, 1, 1), date(2027, 2, 28)
    )
    # biweekly x2 is a 28-day step: Jan 6, Feb 3.
    biweekly2 = parse_rule({"freq": "biweekly", "interval": 2, "anchor_date": "2027-01-06"})
    assert biweekly2 is not None
    assert occurrences(biweekly2, date(2027, 1, 1), date(2027, 2, 28)) == [
        date(2027, 1, 6),
        date(2027, 2, 3),
    ]


def test_occurrences_range_is_inclusive() -> None:
    rule = parse_rule({"freq": "weekly", "anchor_date": "2027-01-06"})
    assert rule is not None
    assert occurrences(rule, date(2027, 1, 6), date(2027, 1, 13)) == [
        date(2027, 1, 6),
        date(2027, 1, 13),
    ]
    assert occurrences(rule, date(2027, 1, 7), date(2027, 1, 12)) == []


@pytest.mark.parametrize(
    "obj",
    [
        {},
        {"freq": "daily", "anchor_date": "2027-01-06"},
        {"freq": "monthly"},
        {"freq": "weekly", "anchor_date": "not-a-date"},
        {"freq": "yearly"},
        {"freq": "semimonthly"},
    ],
)
def test_parse_rule_rejects_bad_shapes(obj: dict[str, Any]) -> None:
    with pytest.raises(ScheduleError):
        parse_rule(obj)


# --------------------------------------------------------------------------------------------
# money.ledger (SPEC 6, SPEC 10)
# --------------------------------------------------------------------------------------------


def test_balance_counts_posted_and_pending_after_the_snapshot() -> None:
    snap = Snapshot("chk", 100000, "USD", at(10))
    txns = [
        make_txn("t1", "chk", -2000, "purchase", at(9)),  # before the snapshot: excluded
        make_txn("t2", "chk", -3000, "purchase", at(12)),
        make_txn("t3", "chk", -1500, "purchase", at(13), status="pending"),
        make_txn("t4", "chk", 1000, "refund", at(14)),
    ]
    # 100000 - 3000 - 1500 + 1000 = 96500.
    assert balance(snap, txns) == 96500


def test_balance_ignores_other_accounts_and_the_snapshot_instant() -> None:
    snap = Snapshot("chk", 100000, "USD", at(10))
    txns = [
        make_txn("t1", "chk", -700, "purchase", at(10)),  # exactly at as_of: not strictly after
        make_txn("t2", "sav", -9000, "transfer_out", at(11)),  # another account
        make_txn("t3", "chk", 250, "income", at(11)),
    ]
    # 100000 + 250 = 100250.
    assert balance(snap, txns) == 100250


def test_balance_refuses_currency_mismatch() -> None:
    snap = Snapshot("chk", 100000, "USD", at(10))
    with pytest.raises(ValueError):
        balance(snap, [make_txn("t1", "chk", -500, "purchase", at(11), currency="EUR")])


def test_credit_card_dinner_then_card_payment_counts_once() -> None:
    # SPEC 10: $50 dinner on a card, then the $50 card payment -> spending $50, checking -$50.
    accounts = {
        "chk": make_account("chk", "checking"),
        "card": make_account("card", "credit_card"),
    }
    txns = [
        make_txn("dinner", "card", -5000, "purchase", at(11)),
        make_txn("pay-out", "chk", -5000, "transfer_out", at(12), transfer_group_id="g1"),
        make_txn("pay-in", "card", 5000, "transfer_in", at(12), transfer_group_id="g1"),
    ]
    # Only the dinner is everyday spend: 5000 (not 10000).
    assert spending_total(txns, accounts) == 5000
    # Checking: 100000 - 5000 = 95000.
    assert balance(Snapshot("chk", 100000, "USD", at(10)), txns) == 95000
    # Card: 0 - 5000 + 5000 = 0 (paid off).
    assert balance(Snapshot("card", 0, "USD", at(10)), txns) == 0


@pytest.mark.parametrize(
    ("account_type", "kind", "amount", "excluded", "expected"),
    [
        ("checking", "purchase", -5000, False, True),
        ("cash", "purchase", -500, False, True),
        ("credit_card", "purchase", -5000, False, True),
        ("checking", "refund", 1000, False, True),
        ("credit_card", "refund", 1000, False, True),
        ("checking", "purchase", -5000, True, False),  # user marked it a one-off
        ("savings", "purchase", -5000, False, False),
        ("loan", "purchase", -5000, False, False),
        ("checking", "transfer_out", -5000, False, False),
        ("credit_card", "transfer_in", 5000, False, False),
        ("checking", "income", 62000, False, False),
        ("checking", "settlement_out", -2000, False, False),
        ("checking", "settlement_in", 2000, False, False),
        ("checking", "adjustment", -300, False, False),
    ],
)
def test_is_everyday_spend(
    account_type: str, kind: str, amount: int, excluded: bool, expected: bool
) -> None:
    account = make_account("a1", account_type)
    txn = make_txn("t1", "a1", amount, kind, at(11), excluded_from_spend=excluded)
    assert is_everyday_spend(txn, account) is expected


def test_spend_amount_signs_and_my_share() -> None:
    assert spend_amount(make_txn("t1", "chk", -5000, "purchase", at(11))) == 5000
    assert spend_amount(make_txn("t2", "chk", 1000, "refund", at(11))) == -1000
    # A shared 9000 dinner where my share is 3000 counts 3000 (SPEC 7.4).
    shared = make_txn("t3", "chk", -9000, "purchase", at(11), expense_id="e1")
    assert spend_amount(shared, {"e1": 3000}) == 3000
    # The share map only applies to its own expense.
    assert spend_amount(shared, {"other": 100}) == 9000
    assert spend_amount(shared) == 9000


def test_spending_total_with_shares_refunds_and_exclusions() -> None:
    accounts = {
        "chk": make_account("chk", "checking"),
        "sav": make_account("sav", "savings"),
        "card": make_account("card", "credit_card"),
    }
    txns = [
        make_txn("t1", "chk", -4000, "purchase", at(11)),  # 4000
        make_txn("t2", "card", -9000, "purchase", at(11), expense_id="e1"),  # my share 3000
        make_txn("t3", "card", 1500, "refund", at(12)),  # -1500
        make_txn("t4", "sav", -7000, "purchase", at(12)),  # savings: no
        make_txn("t5", "chk", -800, "purchase", at(12), excluded_from_spend=True),  # no
        make_txn("t6", "chk", 62000, "income", at(13)),  # no
    ]
    # 4000 + 3000 - 1500 = 5500.
    assert spending_total(txns, accounts, {"e1": 3000}) == 5500


def test_card_bill_amount() -> None:
    statement = make_account(
        "c1", "credit_card", statement_balance_minor=12000, planned_payment_minor=8000
    )
    assert card_bill_amount(statement, -20000) == (12000, False)
    planned = make_account("c2", "credit_card", planned_payment_minor=8000)
    assert card_bill_amount(planned, -20000) == (8000, False)
    unknown = make_account("c3", "credit_card")
    # Owed = max(0, -(-4500)) = 4500, an estimate.
    assert card_bill_amount(unknown, -4500) == (4500, True)
    # A card in credit owes nothing: max(0, -200) = 0.
    assert card_bill_amount(unknown, 200) == (0, True)


# --------------------------------------------------------------------------------------------
# money.spend_rate (SPEC 7.4, D-009)
# --------------------------------------------------------------------------------------------

TODAY = date(2027, 3, 1)


def ago(n: int) -> date:
    return TODAY - timedelta(days=n)


def test_daily_spend_56_days() -> None:
    # Window is [today-56, today-1]: 55 days of 2204 plus 2237 yesterday.
    # 55 * 2204 = 121220; + 2237 = 123457; 123457 / 56 = 2204.59 -> ceil 2205.
    spend = {ago(k): 2204 for k in range(2, 57)}
    spend[ago(1)] = 2237
    assert sum(spend.values()) == 123457
    assert daily_spend(spend, TODAY, ago(200)) == 2205


def test_daily_spend_window_excludes_today_and_older_days() -> None:
    spend = {ago(k): 2204 for k in range(2, 57)}
    spend[ago(1)] = 2237
    spend[TODAY] = 99999  # today is not in [today-56, today-1]
    spend[ago(57)] = 99999  # older than 56 days
    assert daily_spend(spend, TODAY, ago(200)) == 2205


def test_daily_spend_20_days() -> None:
    # days = min(56, 20) = 20; 50000 / 20 = 2500.
    spend = {ago(1): 30000, ago(20): 20000}
    assert daily_spend(spend, TODAY, ago(20)) == 2500
    # A day older than the 20-day window is outside [today-20, today-1].
    spend[ago(21)] = 99999
    assert daily_spend(spend, TODAY, ago(20)) == 2500


def test_daily_spend_needs_14_days() -> None:
    assert daily_spend({ago(1): 1000}, TODAY, ago(13)) is None
    # 14 days: ceil(1000 / 14) = ceil(71.43) = 72.
    assert daily_spend({ago(1): 1000}, TODAY, ago(14)) == 72


def test_daily_spend_floors_net_refunds_at_zero() -> None:
    assert daily_spend({ago(1): -500, ago(3): 200}, TODAY, ago(20)) == 0


def test_cautious_spend_golden_weeks() -> None:
    # Blocks counted back from yesterday: block k = [today-7k-7, today-7k-1]. Each block's total
    # is split between its first and last day so a block shifted by one day would be caught.
    weeks = [10000, 12000, 13000, 14000, 15000, 16000, 20000, 30000]
    spend: dict[date, int] = {}
    for k, total in enumerate(weeks):
        spend[ago(7 * k + 1)] = total // 2
        spend[ago(7 * k + 7)] = total // 2
    # daily: 130000 / 56 = 2321.43 -> 2322.
    assert daily_spend(spend, TODAY, ago(56)) == 2322
    # N = 8; position ceil(0.8 * 8) = 7 of sorted totals = 20000; ceil(20000 / 7) = 2858.
    # max(2322, 2858) = 2858.
    assert cautious_daily_spend(spend, TODAY, ago(56), 2322) == 2858


def test_cautious_spend_one_big_week_stays_at_expected() -> None:
    spend = {ago(50): 35000, ago(56): 35000}  # block 7 = 70000, others 0
    # daily: 70000 / 56 = 1250.
    assert daily_spend(spend, TODAY, ago(56)) == 1250
    # sorted [0 x 7, 70000]; position 7 = 0; max(1250, 0) = 1250.
    assert cautious_daily_spend(spend, TODAY, ago(56), 1250) == 1250


def test_cautious_spend_needs_two_blocks() -> None:
    spend = {ago(1): 7000, ago(14): 14000}
    # days 13 -> N = 1 -> None.
    assert cautious_daily_spend(spend, TODAY, ago(13), 1500) is None
    # days 14 -> N = 2; daily = 21000 / 14 = 1500; position ceil(1.6) = 2 -> 14000; 14000/7 = 2000.
    assert daily_spend(spend, TODAY, ago(14)) == 1500
    assert cautious_daily_spend(spend, TODAY, ago(14), 1500) == 2000


def test_cautious_spend_partial_history_uses_whole_blocks_only() -> None:
    # days = 30 -> N = min(8, 4) = 4 blocks covering [today-28, today-1].
    # Blocks [7000, 700, 700, 700] -> position ceil(3.2) = 4 -> 7000 -> 1000.
    # The 70000 on today-29 is outside every block. Expected passed in as 100.
    spend = {ago(1): 7000, ago(8): 700, ago(15): 700, ago(22): 700, ago(29): 70000}
    assert cautious_daily_spend(spend, TODAY, ago(30), 100) == 1000


# --------------------------------------------------------------------------------------------
# money.forecast (SPEC 7.4, SPEC 10)
# --------------------------------------------------------------------------------------------

BALANCE = 114000
BUFFER = 10000
RENT = Bill(9, 90000, "rent")
PAY = Income(11, 62000, "pay")


def test_forecast_base_case_expected_line() -> None:
    f = forecast(BALANCE, (RENT,), (PAY,), 2200, 3000, BUFFER)
    assert len(f.expected) == 36
    assert len(f.cautious) == 36
    assert f.expected[0] == 114000
    # Day 9: 114000 - 9 * 2200 - 90000 = 114000 - 19800 - 90000 = 4200.
    assert f.expected[9] == 4200
    # Day 10: 4200 - 2200 = 2000.
    assert f.expected[10] == 2000
    # Day 11: 2000 - 2200 + 62000 = 61800.
    assert f.expected[11] == 61800
    # Day 35: 61800 - 24 * 2200 = 61800 - 52800 = 9000.
    assert f.expected[35] == 9000
    line = [114000 - 2200 * d for d in range(9)]
    line += [114000 - 2200 * d - 90000 for d in (9, 10)]
    line += [114000 - 2200 * d - 90000 + 62000 for d in range(11, 36)]
    assert list(f.expected) == line
    # Low point: day 10 at 2000.
    assert f.low_day == 10
    assert f.low_amount == 2000


def test_forecast_base_case_cautious_line() -> None:
    f = forecast(BALANCE, (RENT,), (PAY,), 2200, 3000, BUFFER)
    # Day 9: 114000 - 27000 - 90000 = -3000.
    assert f.cautious[9] == -3000
    # Day 35: 114000 - 35 * 3000 - 90000 + 62000 = -19000.
    assert f.cautious[35] == -19000
    assert f.cautious[0] == 114000


def test_forecast_base_case_status_tight() -> None:
    f = forecast(BALANCE, (RENT,), (PAY,), 2200, 3000, BUFFER)
    # Lowest expected 2000: not below 0, below 10000 -> Tight.
    assert f.status == Status.TIGHT
    # max(0, 10000 - 2000) = 8000.
    assert amount_to_keep_buffer(f, BUFFER) == 8000
    # Rent window = days 9..10 (pay on day 11): 4200, 2000 -> Tight.
    assert f.bill_status == {"rent": Status.TIGHT}
    assert f.possible_income == ()


def test_status_enum_values() -> None:
    assert Status.CLEAR.value == "clear"
    assert Status.TIGHT.value == "tight"
    assert Status.TROUBLE.value == "trouble"
    assert isinstance(Status.CLEAR, str)  # StrEnum: serializes as its value


def test_forecast_pay_on_day_12_is_trouble() -> None:
    f = forecast(BALANCE, (RENT,), (Income(12, 62000, "pay"),), 2200, 3000, BUFFER)
    # Day 11: 2000 - 2200 = -200 -> Trouble.
    assert f.expected[11] == -200
    # Day 12: -200 - 2200 + 62000 = 59600. Day 35: 59600 - 23 * 2200 = 9000.
    assert f.expected[12] == 59600
    assert f.expected[35] == 9000
    assert f.status == Status.TROUBLE
    assert f.low_day == 11
    assert f.low_amount == -200
    # Rent window now days 9..11: includes -200.
    assert f.bill_status == {"rent": Status.TROUBLE}


def test_forecast_unreliable_income_stays_off_the_line() -> None:
    maybe_pay = Income(11, 62000, "pay", reliable=False)
    f = forecast(BALANCE, (RENT,), (maybe_pay,), 2200, 3000, BUFFER)
    # Day 11: 114000 - 11 * 2200 - 90000 = -200.
    assert f.expected[11] == -200
    # Day 35: 114000 - 77000 - 90000 = -53000 (the pay never lands).
    assert f.expected[35] == -53000
    assert f.status == Status.TROUBLE
    assert f.possible_income == (maybe_pay,)
    assert f.low_day == 35
    assert f.low_amount == -53000
    # Unreliable income doesn't end the rent window: days 9..35 -> Trouble.
    assert f.bill_status == {"rent": Status.TROUBLE}


BOARD_BILLS = (Bill(2, 699, "spotify"), Bill(9, 90000, "rent"), Bill(24, 3500, "phone"))
BOARD_PAY = (Income(11, 62000, "pay-1"), Income(25, 62000, "pay-2"))


def test_section_8_board_lines() -> None:
    f = forecast(BALANCE, BOARD_BILLS, BOARD_PAY, 2200, 3000, 10000)
    # Expected: d2 = 114000 - 4400 - 699 = 108901; d8 = 108901 - 6 * 2200 = 95701;
    # d9 = 95701 - 2200 - 90000 = 3501; d10 = 1301; d11 = 1301 - 2200 + 62000 = 61101;
    # d24 = 61101 - 13 * 2200 - 3500 = 29001; d25 = 29001 - 2200 + 62000 = 88801;
    # d35 = 88801 - 10 * 2200 = 66801.
    assert f.expected[2] == 108901
    assert f.expected[8] == 95701
    assert f.expected[9] == 3501
    assert f.expected[10] == 1301
    assert f.expected[11] == 61101
    assert f.expected[24] == 29001
    assert f.expected[25] == 88801
    assert f.expected[35] == 66801
    # Cautious: d2 = 114000 - 6000 - 699 = 107301; d8 = 107301 - 18000 = 89301;
    # d9 = 89301 - 3000 - 90000 = -3699; d10 = -6699; d11 = -6699 - 3000 + 62000 = 52301;
    # d24 = 52301 - 13 * 3000 - 3500 = 9801; d25 = 9801 - 3000 + 62000 = 68801; d35 = 38801.
    assert f.cautious[2] == 107301
    assert f.cautious[8] == 89301
    assert f.cautious[9] == -3699
    assert f.cautious[10] == -6699
    assert f.cautious[11] == 52301
    assert f.cautious[24] == 9801
    assert f.cautious[25] == 68801
    assert f.cautious[35] == 38801
    assert f.low_day == 10
    assert f.low_amount == 1301
    assert f.status == Status.TIGHT
    # 10000 - 1301 = 8699.
    assert amount_to_keep_buffer(f, 10000) == 8699


def test_section_8_board_bill_status_buffer_10000() -> None:
    f = forecast(BALANCE, BOARD_BILLS, BOARD_PAY, 2200, 3000, 10000)
    # Spotify days 2..8: expected low 95701 >= 10000, cautious low 89301 >= 0 -> Clear.
    # Rent days 9..10: expected 3501, 1301 (< 10000) -> Tight.
    # Phone day 24 only (pay on 25): expected 29001 >= 10000, cautious 9801 >= 0 -> Clear.
    assert f.bill_status == {
        "spotify": Status.CLEAR,
        "rent": Status.TIGHT,
        "phone": Status.CLEAR,
    }


def test_section_8_board_bill_status_buffer_30000() -> None:
    f = forecast(BALANCE, BOARD_BILLS, BOARD_PAY, 2200, 3000, 30000)
    # Phone: 29001 < 30000 -> Tight. Spotify: 95701 >= 30000 -> Clear. Rent stays Tight.
    assert f.bill_status == {
        "spotify": Status.CLEAR,
        "rent": Status.TIGHT,
        "phone": Status.TIGHT,
    }
    assert f.status == Status.TIGHT


def test_same_day_bills_share_a_window() -> None:
    # End of day 5: 1500 - 100 - 900 = 500 < buffer 1000 and stays 500 to day 35.
    # Both bills' window is days 5..35 -> Tight (the other same-day bill is not "next").
    bills = (Bill(5, 100, "a"), Bill(5, 900, "b"))
    f = forecast(1500, bills, (), 0, 0, 1000)
    assert f.expected[5] == 500
    assert f.bill_status == {"a": Status.TIGHT, "b": Status.TIGHT}
    assert f.status == Status.TIGHT


def test_last_bill_window_runs_to_the_last_day() -> None:
    # Day 30: 50000 - 30 * 1100 - 5000 = 12000 (>= 10000); day 35: 12000 - 5500 = 6500 (< 10000).
    f = forecast(50000, (Bill(30, 5000, "late"),), (), 1100, 1100, 10000)
    assert f.expected[30] == 12000
    assert f.expected[35] == 6500
    assert f.bill_status == {"late": Status.TIGHT}


def test_status_thresholds_are_strict() -> None:
    # 35000 - 35 * 1000 = 0 on day 35: not below 0, buffer 0 -> Clear.
    assert forecast(35000, (), (), 1000, 1000, 0).status == Status.CLEAR
    # 34999 -> -1 on day 35 -> Trouble.
    assert forecast(34999, (), (), 1000, 1000, 0).status == Status.TROUBLE
    # 45000 -> 10000 on day 35 = buffer, not below -> Clear; buffer 10001 -> Tight.
    assert forecast(45000, (), (), 1000, 1000, 10000).status == Status.CLEAR
    assert forecast(45000, (), (), 1000, 1000, 10001).status == Status.TIGHT
    # Cautious 3000/day from 105000: day 35 = 0 -> Clear; 3001/day: 105000 - 105035 = -35 -> Tight.
    assert forecast(105000, (), (), 1000, 3000, 10000).status == Status.CLEAR
    assert forecast(105000, (), (), 1000, 3001, 10000).status == Status.TIGHT


def test_status_includes_day_zero() -> None:
    assert forecast(-500, (), (), 0, 0, 0).status == Status.TROUBLE
    f = forecast(5000, (), (), 0, 0, 10000)
    assert f.status == Status.TIGHT
    assert f.low_day == 0
    assert f.low_amount == 5000


def test_low_day_earliest_on_ties() -> None:
    # Flat line: every day is 5000 -> earliest is day 0.
    f = forecast(5000, (), (), 0, 0, 0)
    assert f.low_day == 0
    # Bill 1000 on day 3, income 1000 on day 4, bill 1000 on day 6:
    # line 5000,5000,5000,4000,5000,5000,4000,4000... -> min 4000 first on day 3.
    f = forecast(5000, (Bill(3, 1000, "x"), Bill(6, 1000, "y")), (Income(4, 1000, "i"),), 0, 0, 0)
    assert f.low_amount == 4000
    assert f.low_day == 3


def test_forecast_custom_horizon() -> None:
    f = forecast(1000, (Bill(10, 100, "x"),), (), 10, 20, 0, days=10)
    assert len(f.expected) == 11
    # Day 10: 1000 - 100 - 100 = 800; cautious 1000 - 200 - 100 = 700.
    assert f.expected[10] == 800
    assert f.cautious[10] == 700


@pytest.mark.parametrize("day", [0, 36, -1])
def test_bill_day_must_be_inside_the_horizon(day: int) -> None:
    # Built inside the raises block: rejecting day 0 at construction is also fine.
    with pytest.raises(ValueError):
        forecast(1000, (Bill(day, 100, "x"),), (), 0, 0, 0)


@pytest.mark.parametrize("day", [0, 36, -1])
def test_income_day_must_be_inside_the_horizon(day: int) -> None:
    with pytest.raises(ValueError):
        forecast(1000, (), (Income(day, 100, "i"),), 0, 0, 0)


def test_event_day_limit_follows_days_argument() -> None:
    with pytest.raises(ValueError):
        forecast(1000, (Bill(11, 100, "x"),), (), 0, 0, 0, days=10)


def test_bill_amount_cannot_be_negative() -> None:
    with pytest.raises(ValueError):
        forecast(1000, (Bill(3, -1, "x"),), (), 0, 0, 0)


def test_what_if_extra_purchase() -> None:
    before, after = what_if(BALANCE, (RENT,), (PAY,), 2200, 3000, BUFFER, 5000, 5)
    assert before.expected[10] == 2000
    assert before.status == Status.TIGHT
    # Day 4 unchanged: 114000 - 8800 = 105200.
    assert after.expected[4] == 105200
    # Day 5: 114000 - 11000 - 5000 = 98000.
    assert after.expected[5] == 98000
    # Day 10: 2000 - 5000 = -3000 -> Trouble.
    assert after.expected[10] == -3000
    assert after.expected[35] == 4000
    assert after.cautious[9] == -8000
    assert after.status == Status.TROUBLE
    assert after.low_day == 10
    assert after.low_amount == -3000


def test_amount_to_keep_buffer_never_negative() -> None:
    # Low point 200000 - 35 * 1000 = 165000 >= 10000 -> 0.
    f = forecast(200000, (), (), 1000, 1000, 10000)
    assert f.low_amount == 165000
    assert amount_to_keep_buffer(f, 10000) == 0


# --------------------------------------------------------------------------------------------
# money.proposals (SPEC 2 rule 3)
# --------------------------------------------------------------------------------------------


def test_proposal_applies_once() -> None:
    t1 = make_txn("t1", "chk", -5000, "purchase", at(11))
    p1 = Proposal(id="p1", kind="add_transaction", txn=t1)
    empty = LedgerState()
    once = apply(empty, p1)
    assert once.transactions == (t1,)
    assert once.applied == frozenset({"p1"})
    # Second apply: unchanged.
    assert apply(once, p1) == once
    # The original state is not mutated.
    assert empty.transactions == ()
    assert empty.applied == frozenset()


def test_two_proposals_add_two_transactions() -> None:
    t1 = make_txn("t1", "chk", -5000, "purchase", at(11))
    t2 = make_txn("t2", "chk", 1000, "refund", at(12))
    state = apply(
        apply(LedgerState(), Proposal(id="p1", kind="add_transaction", txn=t1)),
        Proposal(id="p2", kind="add_transaction", txn=t2),
    )
    assert sorted(t.id for t in state.transactions) == ["t1", "t2"]
    assert state.applied == frozenset({"p1", "p2"})


def test_unknown_proposal_kind_is_refused() -> None:
    t1 = make_txn("t1", "chk", -5000, "purchase", at(11))
    with pytest.raises(ValueError):
        apply(LedgerState(), Proposal(id="p1", kind=cast(Any, "move_money"), txn=t1))
