"""SPEC §10 golden tests and the DECISIONS D-009 goldens. These must pass exactly."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from money.forecast import (
    Bill,
    Forecast,
    Income,
    Status,
    amount_to_keep_buffer,
    forecast,
    what_if,
)
from money.fx import convert
from money.ledger import Account, Snapshot, Txn, balance, card_bill_amount, spending_total
from money.proposals import LedgerState, Proposal, apply
from money.schedule import occurrences, parse_rule
from money.simplify import (
    Expense,
    Payment,
    Settlement,
    member_effect,
    net_balances,
    pairwise_debts,
    simplify,
    totals_by_currency,
)
from money.spend_rate import cautious_daily_spend, daily_spend
from money.splits import split_equal, split_shares

# ---- Splits (SPEC §10) -----------------------------------------------------------------------


def test_100_dollars_split_equally_by_3() -> None:
    assert split_equal(10000, 3) == [3334, 3333, 3333]


def test_5_cents_split_equally_by_3() -> None:
    assert split_equal(5, 3) == [2, 2, 1]


def test_80_dollars_split_by_shares_2_1_1() -> None:
    assert split_shares(8000, [2, 1, 1]) == [4000, 2000, 2000]


def test_zero_and_three_decimal_currencies_split_the_same_way() -> None:
    assert split_equal(100, 3) == [34, 33, 33]  # JPY 100
    assert split_equal(1000, 3) == [334, 333, 333]  # KWD 1.000


# ---- Simplify (SPEC §10) ---------------------------------------------------------------------


def test_a_owes_b_and_b_owes_c_simplifies_to_a_pays_c() -> None:
    net = net_balances([("A", "B", 2000), ("B", "C", 2000)])
    assert simplify(net) == [Payment("A", "C", 2000)]


# ---- Pairwise debts (docs/money-core.md, M4) -------------------------------------------------

DINNER = Expense("A", "USD", 9000, {"A": 3000, "B": 3000, "C": 3000})
TAXI = Expense("B", "USD", 3000, {"A": 1500, "B": 1500})


def test_pairwise_one_payer_three_ways() -> None:
    assert pairwise_debts([DINNER]) == {"USD": [Payment("B", "A", 3000), Payment("C", "A", 3000)]}


def test_pairwise_debts_net_within_a_pair() -> None:
    assert pairwise_debts([DINNER, TAXI]) == {
        "USD": [Payment("B", "A", 1500), Payment("C", "A", 3000)]
    }


def test_pairwise_settlement_pays_down_a_debt() -> None:
    paid = Settlement("C", "A", 3000, "USD")
    assert pairwise_debts([DINNER, TAXI], [paid]) == {"USD": [Payment("B", "A", 1500)]}


def test_pairwise_overpaying_flips_the_debt() -> None:
    paid = Settlement("B", "A", 2000, "USD")
    assert pairwise_debts([DINNER, TAXI], [paid]) == {
        "USD": [Payment("A", "B", 500), Payment("C", "A", 3000)]
    }


def test_pairwise_refund_reverses_the_debt() -> None:
    refund = Expense("A", "USD", -3000, {"A": -1500, "B": -1500})
    assert pairwise_debts([refund]) == {"USD": [Payment("A", "B", 1500)]}


def test_pairwise_never_nets_two_currencies() -> None:
    eur = Expense("B", "EUR", 2000, {"A": 1000, "B": 1000})
    assert pairwise_debts([DINNER, eur]) == {
        "USD": [Payment("B", "A", 3000), Payment("C", "A", 3000)],
        "EUR": [Payment("A", "B", 1000)],
    }


def test_member_effect_says_who_lent_and_who_owes() -> None:
    assert [member_effect(DINNER, m) for m in ("A", "B", "D")] == [6000, -3000, 0]
    refund = Expense("A", "USD", -3000, {"A": -1500, "B": -1500})
    assert [member_effect(refund, m) for m in ("A", "B")] == [-1500, 1500]


def test_totals_by_currency_never_mixes_currencies() -> None:
    totals = totals_by_currency([("USD", 500), ("eur", -200), ("USD", -700)])
    assert totals == {"USD": -200, "EUR": -200}
    assert list(totals) == ["USD", "EUR"]


# ---- Forecast (SPEC §10) ---------------------------------------------------------------------

BAL, SPEND, CAUTIOUS, BUFFER = 114000, 2200, 3000, 10000
RENT = Bill(day=9, amount_minor=90000, ref="rent")


def _base(pay_day: int = 11, reliable: bool = True, buffer: int = BUFFER) -> Forecast:
    pay = Income(day=pay_day, amount_minor=62000, ref="pay", reliable=reliable)
    return forecast(BAL, [RENT], [pay], SPEND, CAUTIOUS, buffer)


def test_forecast_expected_line() -> None:
    f = _base()
    assert f.expected[0] == 114000
    assert f.expected[9] == 4200  # 114000 - 9 * 2200 - 90000
    assert f.expected[10] == 2000  # the low point
    assert f.expected[11] == 61800
    assert (f.low_day, f.low_amount) == (10, 2000)
    assert f.expected[35] == 9000  # 61800 - 24 * 2200


def test_forecast_cautious_line() -> None:
    f = _base()
    assert f.cautious[9] == -3000  # 114000 - 9 * 3000 - 90000
    assert f.cautious[35] == -19000


def test_forecast_status_is_tight_with_100_buffer() -> None:
    f = _base()
    assert f.status is Status.TIGHT
    assert f.bill_status["rent"] is Status.TIGHT
    assert amount_to_keep_buffer(f, BUFFER) == 8000  # "moving $80 from savings"


def test_pay_on_day_12_is_trouble() -> None:
    f = _base(pay_day=12)
    assert f.expected[11] == -200
    assert f.status is Status.TROUBLE


def test_unconfirmed_irregular_income_is_not_counted() -> None:
    f = _base(reliable=False)
    assert f.expected[11] == -200
    assert f.status is Status.TROUBLE
    assert [i.ref for i in f.possible_income] == ["pay"]


def test_status_uses_end_of_day_balances() -> None:
    # Day 11: 2000 - 2200 = -200 before pay lands; end of day it's 61800. Still Tight, not Trouble.
    assert _base().status is Status.TIGHT


BOARD_BILLS = [
    Bill(day=2, amount_minor=699, ref="spotify"),
    Bill(day=9, amount_minor=90000, ref="rent"),
    Bill(day=24, amount_minor=3500, ref="phone"),
]
BOARD_PAY = [
    Income(day=11, amount_minor=62000, ref="p1"),
    Income(day=25, amount_minor=62000, ref="p2"),
]


def test_section_8_board() -> None:
    f = forecast(BAL, BOARD_BILLS, BOARD_PAY, SPEND, CAUTIOUS, BUFFER)
    assert f.bill_status == {"spotify": Status.CLEAR, "rent": Status.TIGHT, "phone": Status.CLEAR}
    assert f.expected[9] == 3501 and f.expected[10] == 1301
    assert f.cautious[9] == -3699 and f.cautious[10] == -6699
    assert f.expected[24] == 29001 and f.cautious[24] == 9801


def test_section_8_board_with_a_300_buffer_makes_phone_tight() -> None:
    f = forecast(BAL, BOARD_BILLS, BOARD_PAY, SPEND, CAUTIOUS, 30000)
    assert f.bill_status["phone"] is Status.TIGHT


def test_what_if_a_400_flight_bends_the_line() -> None:
    before, after = what_if(BAL, BOARD_BILLS, BOARD_PAY, SPEND, CAUTIOUS, BUFFER, 40000, 20)
    assert before.expected[:20] == after.expected[:20]
    assert all(
        a == b - 40000 for a, b in zip(after.expected[20:], before.expected[20:], strict=True)
    )
    assert set(after.bill_status) == set(before.bill_status)  # the purchase is not a bill


def test_a_what_if_purchase_never_improves_a_bill() -> None:
    # Review finding: as a "bill" the purchase used to cut rent's window short and flip it to Clear.
    before, after = what_if(
        120000, [Bill(9, 90000, "rent")], [Income(30, 62000, "pay")], 2000, 2000, 0, 1, 10
    )
    assert before.bill_status == {"rent": Status.TROUBLE}
    assert after.bill_status == {"rent": Status.TROUBLE}


# ---- Credit card (SPEC §10) ------------------------------------------------------------------

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def test_card_dinner_then_card_payment_counts_once() -> None:
    accounts = {
        "chk": Account("chk", "checking", "USD"),
        "card": Account("card", "credit_card", "USD"),
    }
    txns = [
        Txn("t1", "card", -5000, "USD", "purchase", T0 + timedelta(hours=10)),
        Txn(
            "t2",
            "chk",
            -5000,
            "USD",
            "transfer_out",
            T0 + timedelta(days=20),
            transfer_group_id="g",
        ),
        Txn(
            "t3", "card", 5000, "USD", "transfer_in", T0 + timedelta(days=20), transfer_group_id="g"
        ),
    ]
    assert spending_total(txns, accounts) == 5000
    chk_before = Snapshot("chk", 100000, "USD", T0)
    assert balance(chk_before, txns) - chk_before.amount_minor == -5000


def test_card_bill_uses_statement_then_plan_then_estimate() -> None:
    card = Account("card", "credit_card", "USD", statement_balance_minor=12000)
    assert card_bill_amount(card, -20000) == (12000, False)
    planned = Account("card", "credit_card", "USD", planned_payment_minor=8000)
    assert card_bill_amount(planned, -20000) == (8000, False)
    unknown = Account("card", "credit_card", "USD")
    assert card_bill_amount(unknown, -20000) == (20000, True)


# ---- Balance (DECISIONS D-009) ---------------------------------------------------------------


def test_balance_counts_posted_and_pending_after_the_snapshot() -> None:
    at10 = datetime(2026, 12, 21, 10, 0, tzinfo=UTC)
    snap = Snapshot("chk", 100000, "USD", at10)
    txns = [
        Txn("before", "chk", -2000, "USD", "purchase", at10 - timedelta(hours=1)),
        Txn("after", "chk", -3000, "USD", "purchase", at10 + timedelta(hours=2)),
        Txn(
            "pending", "chk", -1500, "USD", "purchase", at10 + timedelta(hours=3), status="pending"
        ),
        Txn("refund", "chk", 1000, "USD", "refund", at10 + timedelta(hours=4)),
    ]
    assert balance(snap, txns) == 96500


# ---- FX (DECISIONS D-009) --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("amount", "src", "dst", "rate", "result"),
    [
        (100000, "EUR", "USD", "1.0873", 108730),
        (12345, "JPY", "USD", "0.006712", 8286),  # 8285.964
        (1234, "KWD", "USD", "3.2541", 402),  # 401.556
        (1, "USD", "EUR", "0.5", 0),  # 0.5 rounds half-even to 0
        (3, "USD", "EUR", "0.5", 2),  # 1.5 rounds half-even to 2
    ],
)
def test_fx_goldens(amount: int, src: str, dst: str, rate: str, result: int) -> None:
    assert convert(amount, src, dst, Decimal(rate)) == result


# ---- Spend rates (DECISIONS D-009) -----------------------------------------------------------

TODAY = date(2026, 12, 22)


def test_daily_spend_rounds_up() -> None:
    spend = {TODAY - timedelta(days=5): 123457}
    assert daily_spend(spend, TODAY, TODAY - timedelta(days=200)) == 2205


def test_daily_spend_with_20_days_of_history_divides_by_20() -> None:
    spend = {TODAY - timedelta(days=3): 50000}
    assert daily_spend(spend, TODAY, TODAY - timedelta(days=20)) == 2500


def test_daily_spend_needs_14_days() -> None:
    assert daily_spend({}, TODAY, TODAY - timedelta(days=13)) is None


def _weeks(totals: list[int]) -> dict[date, int]:
    # one spend per 7-day block, block 0 = the 7 days ending yesterday
    return {TODAY - timedelta(days=7 * k + 1): t for k, t in enumerate(totals)}


def test_cautious_spend_is_nearest_rank_p80() -> None:
    weeks = _weeks([30000, 20000, 16000, 15000, 14000, 13000, 12000, 10000])
    start = TODAY - timedelta(days=100)
    expected = daily_spend(weeks, TODAY, start)
    assert expected == 2322  # ceil(130000 / 56)
    assert cautious_daily_spend(weeks, TODAY, start, expected) == 2858  # ceil(20000 / 7)


def test_cautious_spend_never_below_expected() -> None:
    weeks = _weeks([70000, 0, 0, 0, 0, 0, 0, 0])
    assert cautious_daily_spend(weeks, TODAY, TODAY - timedelta(days=100), 1250) == 1250


# ---- Schedules (DECISIONS D-009) -------------------------------------------------------------


def test_monthly_clamps_without_drifting() -> None:
    rule = parse_rule({"freq": "monthly", "anchor_date": "2027-01-31"})
    assert rule is not None
    assert occurrences(rule, date(2027, 2, 1), date(2027, 4, 30)) == [
        date(2027, 2, 28),
        date(2027, 3, 31),
        date(2027, 4, 30),
    ]


def test_yearly_feb_29_lands_on_feb_28_in_other_years() -> None:
    rule = parse_rule({"freq": "yearly", "dates": ["02-29"]})
    assert rule is not None
    assert occurrences(rule, date(2028, 1, 1), date(2029, 12, 31)) == [
        date(2028, 2, 29),
        date(2029, 2, 28),
    ]


# ---- Proposals (SPEC §2 rule 3) --------------------------------------------------------------


def test_applying_a_proposal_twice_changes_nothing() -> None:
    p = Proposal("p1", "add_transaction", Txn("t", "chk", -100, "USD", "purchase", T0))
    once = apply(LedgerState(), p)
    assert apply(once, p) == once
    assert len(once.transactions) == 1
