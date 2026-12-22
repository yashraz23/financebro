"""Regressions from the end-of-M1 review (DECISIONS D-014). Each test reproduces a confirmed
finding that the earlier suites missed; keep them so the gaps can't come back."""

from datetime import UTC, date, datetime
from decimal import Decimal, localcontext
from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from money.currency import UnknownCurrencyError
from money.fx import convert
from money.ledger import Account, Txn, spending_total
from money.plan import BillItem, IncomeItem, build_plan
from money.schedule import ScheduleError, parse_rule

TODAY = date(2026, 12, 22)
T = datetime(2026, 12, 1, tzinfo=UTC)

# ---- Every unpaid past-due occurrence goes on day 1 (plan) ------------------------------------

MONTHLY_12TH = parse_rule({"freq": "monthly", "anchor_date": "2026-11-12"})


def test_two_missed_rents_both_land_on_day_1() -> None:
    plan = build_plan(TODAY, [BillItem("rent", 90000, date(2026, 11, 12), MONTHLY_12TH)], [])
    assert sorted((b.day, b.ref) for b in plan.bills) == [
        (1, "rent@2026-12-12@overdue"),
        (1, "rent@overdue"),
        (21, "rent@2027-01-12"),
    ]
    assert sum(b.amount_minor for b in plan.bills if b.day == 1) == 180000
    assert plan.overdue == {"rent"}


def test_paying_one_missed_rent_leaves_the_other_overdue() -> None:
    paid = frozenset({date(2026, 11, 12)})
    plan = build_plan(TODAY, [BillItem("rent", 90000, date(2026, 11, 12), MONTHLY_12TH, paid)], [])
    assert sorted((b.day, b.ref) for b in plan.bills) == [
        (1, "rent@2026-12-12@overdue"),
        (21, "rent@2027-01-12"),
    ]
    assert plan.overdue == {"rent"}


def test_a_bill_due_today_and_unpaid_is_overdue() -> None:
    rule = parse_rule({"freq": "monthly", "anchor_date": "2026-10-22"})
    paid = frozenset({date(2026, 11, 22)})
    plan = build_plan(TODAY, [BillItem("rent", 90000, date(2026, 11, 22), rule, paid)], [])
    assert (1, "rent@2026-12-22@overdue") in {(b.day, b.ref) for b in plan.bills}


# ---- Income with a rule but no stored next date (plan) ----------------------------------------


def test_regular_pay_with_only_a_rule_is_placed() -> None:
    rule = parse_rule({"freq": "semimonthly", "days": [15, 31]})
    plan = build_plan(TODAY, [], [IncomeItem("pay", 62000, "regular", None, rule)])
    assert [(i.day, i.ref, i.reliable) for i in plan.incomes] == [
        (9, "pay@2026-12-31", True),
        (24, "pay@2027-01-15", True),
    ]


def test_income_with_a_rule_but_no_amount_is_reported() -> None:
    rule = parse_rule({"freq": "semimonthly", "days": [15, 31]})
    plan = build_plan(TODAY, [], [IncomeItem("pay", None, "regular", None, rule)])
    assert plan.incomes == () and plan.unknown_amounts == {"pay"}


# ---- Spending never adds two currencies; shared refunds count the share (ledger) --------------


def test_spending_refuses_two_currencies() -> None:
    accounts = {"c": Account("c", "checking", "USD"), "j": Account("j", "checking", "JPY")}
    with pytest.raises(ValueError, match="convert to one currency"):
        spending_total(
            [
                Txn("1", "c", -10000, "USD", "purchase", T),
                Txn("2", "j", -10000, "JPY", "purchase", T),
            ],
            accounts,
        )


def test_spending_refuses_a_transaction_in_another_currency_than_its_account() -> None:
    accounts = {"c": Account("c", "checking", "USD")}
    with pytest.raises(ValueError, match="its account is in USD"):
        spending_total([Txn("1", "c", -10000, "EUR", "purchase", T)], accounts)


def test_a_fully_refunded_shared_purchase_nets_to_zero() -> None:
    accounts = {"cc": Account("cc", "credit_card", "USD")}
    txns = [
        Txn("p", "cc", -9000, "USD", "purchase", T, expense_id="e1"),
        Txn("r", "cc", 9000, "USD", "refund", T, expense_id="e1"),
    ]
    assert spending_total(txns, accounts, {"e1": 3000}) == 0


def test_a_shared_refund_takes_off_only_my_share() -> None:
    accounts = {"cc": Account("cc", "credit_card", "USD")}
    refund = Txn("r", "cc", 10000, "USD", "refund", T, expense_id="e1")
    assert spending_total([refund], accounts, {"e1": 2500}) == -2500
    assert spending_total([refund], accounts, {"e1": -2500}) == -2500  # refund split as negative


# ---- FX is exact and independent of the decimal context ---------------------------------------


def test_fx_rounds_exactly_past_28_digits() -> None:
    assert convert(1, "USD", "EUR", Decimal("0.50000000000000000000000000001")) == 1
    assert convert(3, "USD", "EUR", Decimal("0.1666666666666666666666666666667")) == 1


def test_fx_ignores_the_callers_decimal_context() -> None:
    with localcontext() as ctx:
        ctx.prec = 4
        assert convert(100000, "EUR", "USD", Decimal("1.0873")) == 108730


def test_fx_refuses_an_unknown_currency_even_converting_to_itself() -> None:
    with pytest.raises(UnknownCurrencyError):
        convert(100, "XYZ", "XYZ", Decimal(1))
    assert convert(100, "USD", "usd", Decimal(1)) == 100


EXPONENTS = {"USD": 2, "JPY": 0, "KWD": 3}


def _reference(amount: int, src: str, dst: str, rate: Decimal) -> int:
    exact = Fraction(amount) * Fraction(rate) * Fraction(10) ** (EXPONENTS[dst] - EXPONENTS[src])
    return round(exact)  # Python's round() on Fraction is half-even


@settings(max_examples=500, deadline=None)
@given(
    amount=st.integers(-(10**15), 10**15),
    src=st.sampled_from(list(EXPONENTS)),
    dst=st.sampled_from(list(EXPONENTS)),
    digits=st.integers(1, 10**40),
    scale=st.integers(0, 40),
)
def test_fx_matches_exact_half_even_arithmetic(
    amount: int, src: str, dst: str, digits: int, scale: int
) -> None:
    rate = Decimal(digits).scaleb(-scale)
    if src == dst:
        rate = Decimal(1)
    assert convert(amount, src, dst, rate) == _reference(amount, src, dst, rate)


# ---- Malformed repeat rules are refused, not misread (schedule) -------------------------------

ARABIC_INDIC_04_15 = "".join(chr(0x0660 + int(c)) if c.isdigit() else c for c in "04-15")


@pytest.mark.parametrize(
    "bad",
    [
        {"freq": "semimonthly", "days": "15"},  # was read as days 1 and 5
        {"freq": "semimonthly", "days": [15.7]},
        {"freq": "semimonthly", "days": [True]},
        {"freq": "weekly", "interval": 1.5, "anchor_date": "2027-01-01"},
        {"freq": "monthly", "interval": True, "anchor_date": "2027-01-01"},
        {"freq": "monthly", "anchor_date": 20270101},
        {"freq": "yearly", "dates": ["12-45"]},
        {"freq": "yearly", "dates": ["04-31"]},
        {"freq": "yearly", "dates": ["02-30"]},
        {"freq": "yearly", "dates": [115]},
        {"freq": "yearly", "dates": "01-15"},
        {"freq": "yearly", "dates": ["04-15\n"]},  # trailing newline (fix check)
        {"freq": "yearly", "dates": [ARABIC_INDIC_04_15]},  # non-ASCII digits
        {"freq": "monthly", "anchor_date": "20270101"},  # compact ISO form
        {"freq": "monthly", "anchor_date": "2027-W01-1"},  # ISO week form
    ],
)
def test_malformed_rules_are_refused(bad: dict[str, object]) -> None:
    with pytest.raises(ScheduleError):
        parse_rule(bad)


@pytest.mark.parametrize("bad", ["monthly", [1], 42])
def test_a_rule_that_is_not_an_object_is_refused(bad: object) -> None:
    with pytest.raises(ScheduleError):
        parse_rule(bad)  # type: ignore[arg-type]


def test_feb_29_is_still_a_valid_yearly_date() -> None:
    assert parse_rule({"freq": "yearly", "dates": ["02-29"]}) is not None
