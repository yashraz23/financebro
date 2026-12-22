"""Demo data is deterministic, invented, integer-only, and consistent (no database needed)."""

import json
import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from demo.generate import (
    HISTORY_DAYS,
    PERSONAS,
    DemoData,
    generate,
    generate_test_pair,
    local_today,
)
from money.forecast import Status, forecast
from money.plan import BillItem, IncomeItem, build_plan
from money.schedule import occurrences, parse_rule

ANCHOR = date(2026, 12, 22)
USER = uuid.UUID("00000000-0000-4000-8000-000000000001")
OTHER = uuid.UUID("00000000-0000-4000-8000-000000000002")

OUTFLOW = {"purchase", "transfer_out", "settlement_out"}
INFLOW = {"refund", "income", "transfer_in", "settlement_in"}


def _dump(data: DemoData) -> str:
    return json.dumps({"profile": data.profile, **dict(data.tables())}, default=str, sort_keys=True)


def _balance(data: DemoData, account_id: str) -> int:
    snapshot = sum(
        s["amount_minor"] for s in data.balance_snapshots if s["account_id"] == account_id
    )
    return snapshot + sum(
        t["amount_minor"] for t in data.transactions if t["account_id"] == account_id
    )


def _account(data: DemoData, name: str) -> dict[str, Any]:
    return next(a for a in data.accounts if a["name"] == name)


def _check_invariants(data: DemoData, anchor: date) -> None:
    accounts = {a["id"]: a for a in data.accounts}
    for table, rows in data.tables():
        for row in rows:
            for key, value in row.items():
                assert not isinstance(value, float), f"{table}.{key} is a float"
                if key.endswith("_minor") and value is not None:
                    assert isinstance(value, int), f"{table}.{key} is not an int"
    transfer_groups: dict[str, list[int]] = defaultdict(list)
    for t in data.transactions:
        day = t["occurred_at"].date()
        assert anchor - timedelta(days=HISTORY_DAYS) <= day < anchor, f"{day} outside history"
        assert t["currency"] == accounts[t["account_id"]]["currency"]
        if t["kind"] in OUTFLOW:
            assert t["amount_minor"] <= 0, t
        if t["kind"] in INFLOW:
            assert t["amount_minor"] >= 0, t
        if t.get("transfer_group_id"):
            transfer_groups[t["transfer_group_id"]].append(t["amount_minor"])
    for amounts in transfer_groups.values():
        assert len(amounts) == 2 and sum(amounts) == 0, "a transfer must be a matched pair"
    for e in data.expenses:
        shares = [s["amount_minor"] for s in data.expense_shares if s["expense_id"] == e["id"]]
        assert sum(shares) == e["total_minor"], "shares must add up to the expense total"
    bills = {b["id"]: b for b in data.bills}
    for bill in data.bills:
        assert bill["next_due_on"] >= anchor, "upcoming bills are today or later"
        dues = [o for o in data.bill_occurrences if o["bill_id"] == bill["id"]]
        open_dues = [o for o in dues if o["status"] == "due"]
        assert len(open_dues) == 1 and open_dues[0]["due_on"] == bill["next_due_on"]
        assert len({o["due_on"] for o in dues}) == len(dues), "each due date appears once"
        assert all(o["due_on"] < anchor for o in dues if o["status"] == "paid")
    for o in data.bill_occurrences:
        assert o["currency"] == bills[o["bill_id"]]["currency"]
    for s in data.balance_snapshots:
        assert s["currency"] == accounts[s["account_id"]]["currency"]
    ids = [r["id"] for _, rows in data.tables() for r in rows if "id" in r]
    assert len(ids) == len(set(ids)), "ids must be unique"


@pytest.mark.parametrize("persona", PERSONAS)
def test_same_inputs_give_identical_rows(persona: str) -> None:
    assert _dump(generate(persona, USER, ANCHOR)) == _dump(generate(persona, USER, ANCHOR))


@pytest.mark.parametrize("persona", PERSONAS)
def test_cloning_to_another_user_keeps_the_story_with_new_ids(persona: str) -> None:
    mine, theirs = generate(persona, USER, ANCHOR), generate(persona, OTHER, ANCHOR)
    assert [t["amount_minor"] for t in mine.transactions] == [
        t["amount_minor"] for t in theirs.transactions
    ]
    assert not {a["id"] for a in mine.accounts} & {a["id"] for a in theirs.accounts}
    assert all(a["user_id"] == str(OTHER) for a in theirs.accounts)


@pytest.mark.parametrize("persona", PERSONAS)
def test_invariants_on_the_default_anchor(persona: str) -> None:
    _check_invariants(generate(persona, USER, ANCHOR), ANCHOR)


@settings(max_examples=40, deadline=None)
@given(
    persona=st.sampled_from(PERSONAS),
    anchor=st.dates(min_value=date(2026, 1, 1), max_value=date(2029, 12, 31)),
)
def test_invariants_hold_for_any_anchor_date(persona: str, anchor: date) -> None:
    data = generate(persona, USER, anchor)
    _check_invariants(data, anchor)
    if persona == "maya":
        assert _balance(data, _account(data, "Everyday checking")["id"]) == 114000
    if persona == "devon":  # card cycles reconcile whatever day "today" is
        for name, opening in (("Everyday card", -182000), ("Travel card", 0)):
            card = _account(data, name)
            snap = next(s for s in data.balance_snapshots if s["account_id"] == card["id"])
            # Owed at the start: the pre-history statement if its due date is inside the window,
            # otherwise nothing (it was paid before history began).
            assert snap["amount_minor"] in {opening, 0}, f"{name} on {anchor}"
            assert _balance(data, card["id"]) <= 0
            assert card["statement_balance_minor"] >= 0


def test_maya_matches_the_spec_board() -> None:
    data = generate("maya", USER, ANCHOR)
    checking = _account(data, "Everyday checking")["id"]
    assert _balance(data, checking) == 114000  # "about $1,140"
    upcoming = {(b["next_due_on"] - ANCHOR).days: b["amount_minor"] for b in data.bills}
    assert upcoming[2] == 699 and upcoming[9] == 90000 and upcoming[24] == 3500
    paycheck = next(i for i in data.incomes if i["pattern"] == "regular")
    assert (paycheck["next_on"] - ANCHOR).days == 11 and paycheck["amount_minor"] == 62000
    assert data.profile["buffer_minor"] == 10000
    members = [m["display_name"] for m in data.group_members]
    assert members == ["Maya", "Priya", "Jordan", "Sam"]
    guests = [m for m in data.group_members if m["user_id"] is None]
    assert len(guests) == 3


def test_devon_card_statements_reconcile() -> None:
    data = generate("devon", USER, ANCHOR)
    for name, close_day, opening in (("Everyday card", 20, -182000), ("Travel card", 5, 0)):
        card = _account(data, name)
        snapshot = next(s for s in data.balance_snapshots if s["account_id"] == card["id"])
        assert snapshot["amount_minor"] == opening, f"{name} cycle bookkeeping drifted"
        bill = next(b for b in data.bills if b.get("card_account_id") == card["id"])
        assert bill["type"] == "card_payment"
        assert bill["amount_minor"] == card["statement_balance_minor"] >= 0
        assert _balance(data, card["id"]) <= 0, "a card balance is money owed"
        assert card["statement_close_day"] == close_day


def test_devon_spends_mostly_on_cards() -> None:
    data = generate("devon", USER, ANCHOR)
    cards = {a["id"] for a in data.accounts if a["type"] == "credit_card"}
    on_cards = sum(-t["amount_minor"] for t in data.transactions
                   if t["kind"] == "purchase" and t["account_id"] in cards)  # fmt: skip
    total = sum(-t["amount_minor"] for t in data.transactions if t["kind"] == "purchase")
    assert on_cards > total / 3


def test_rosa_has_confirmed_and_unconfirmed_income() -> None:
    data = generate("rosa", USER, ANCHOR)
    one_time = {i["name"]: i["confirmed"] for i in data.incomes if i["pattern"] == "one_time"}
    assert sorted(one_time.values()) == [False, True]
    tax = next(b for b in data.bills if b["type"] == "tax")
    assert (tax["next_due_on"].month, tax["next_due_on"].day) in {
        (1, 15),
        (4, 15),
        (6, 15),
        (9, 15),
    }


def test_walt_is_all_euros_with_fixed_income() -> None:
    data = generate("walt", USER, ANCHOR)
    assert {a["currency"] for a in data.accounts} == {"EUR"}
    assert {i["pattern"] for i in data.incomes} == {"fixed"}
    assert data.groups == []


def test_test_pair_shares_one_group() -> None:
    a, b = generate_test_pair(USER, OTHER, ANCHOR)
    member_users = {m["user_id"] for m in a.group_members}
    assert member_users == {str(USER), str(OTHER)}
    assert len(a.accounts) == 1 and len(b.accounts) == 1


def test_a_bill_due_on_the_anchor_day_is_upcoming_not_lost() -> None:
    anchor = date(2026, 12, 22)  # Devon's electricity is due on the 22nd
    data = generate("devon", USER, anchor)
    electricity = next(b for b in data.bills if b["name"] == "Electricity")
    assert electricity["next_due_on"] == anchor


def test_each_persona_gets_their_own_local_today() -> None:
    now = datetime(2026, 12, 22, 3, 0, tzinfo=UTC)  # 21:00 on Dec 21 in Chicago
    assert local_today("maya", now) == date(2026, 12, 21)
    assert local_today("walt", now) == date(2026, 12, 22)
    assert local_today("rosa", now) == date(2026, 12, 21)


@pytest.mark.parametrize("persona", PERSONAS)
def test_every_demo_repeat_rule_is_readable_by_the_money_core(persona: str) -> None:
    data = generate(persona, USER, ANCHOR)
    for row in [*data.bills, *data.incomes]:
        rule = parse_rule(row["repeat_rule"])
        due = row.get("next_due_on") or row.get("next_on")
        if rule is not None and due is not None:  # the stored next date is on its own rule
            assert due in occurrences(rule, due, due), (row["name"], row["repeat_rule"])


def test_maya_runway_matches_the_board_through_the_money_core() -> None:
    """Demo data -> money.plan -> money.forecast gives the SPEC §8 board's statuses."""
    data = generate("maya", USER, ANCHOR)
    plan = build_plan(
        ANCHOR,
        bills=[
            BillItem(b["name"], b["amount_minor"], b["next_due_on"], parse_rule(b["repeat_rule"]))
            for b in data.bills
        ],
        incomes=[
            IncomeItem(
                i["name"],
                i["amount_minor"],
                i["pattern"],
                i["next_on"],
                parse_rule(i["repeat_rule"]),
                i["confirmed"],
            )
            for i in data.incomes
        ],
    )
    checking = _account(data, "Everyday checking")["id"]
    f = forecast(_balance(data, checking), plan.bills, plan.incomes, 2200, 3000, 10000)
    status = {ref.split("@")[0]: s for ref, s in f.bill_status.items()}
    assert status["Tunebox Music"] is Status.CLEAR
    assert status["Rent (my share)"] is Status.TIGHT
    assert status["Phone"] is Status.CLEAR


def test_unknown_persona_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown persona"):
        generate("nobody", USER, ANCHOR)
