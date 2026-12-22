"""The Runway built from each demo person's data, without a database (SPEC §12 M2: "All four demo
people's Runways make sense")."""

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from demo.generate import PERSONA_TIME_ZONES, DemoData, generate
from money.ledger import Snapshot, Txn
from services.runway import AccountRow, BillRow, IncomeRow, RunwayInputs, build_runway

USER = uuid.UUID("00000000-0000-4000-8000-0000000000aa")
ANCHOR = date(2026, 12, 22)


def demo_inputs(persona: str, anchor: date = ANCHOR) -> RunwayInputs:
    """Turn a persona's generated rows into Runway inputs, the way load_inputs would."""
    data: DemoData = generate(persona, USER, anchor)
    tz = ZoneInfo(PERSONA_TIME_ZONES[persona])
    member_ids = {m["id"] for m in data.group_members if m["user_id"] == str(USER)}
    paid: dict[str, set[date]] = {}
    for o in data.bill_occurrences:
        if o["status"] == "paid":
            paid.setdefault(o["bill_id"], set()).add(o["due_on"])
    first = min(
        [t["occurred_at"] for t in data.transactions] + [s["as_of"] for s in data.balance_snapshots]
    )
    return RunwayInputs(
        now=datetime.combine(anchor, time(9, 0), tz),
        time_zone=data.profile["time_zone"],
        home_currency=data.profile["home_currency"],
        buffer_minor=data.profile["buffer_minor"],
        daily_spend_estimate_minor=None,
        accounts=[
            AccountRow(
                a["id"], a["name"], a["type"], a["currency"], a.get("statement_balance_minor")
            )
            for a in data.accounts
        ],
        snapshots=[
            Snapshot(s["account_id"], s["amount_minor"], s["currency"], s["as_of"])
            for s in data.balance_snapshots
        ],
        transactions=[
            Txn(
                t["id"],
                t["account_id"],
                t["amount_minor"],
                t["currency"],
                t["kind"],
                t["occurred_at"],
                t["status"],
                t.get("transfer_group_id"),
                t.get("expense_id"),
            )
            for t in data.transactions
        ],
        my_shares={
            s["expense_id"]: s["amount_minor"]
            for s in data.expense_shares
            if s["member_id"] in member_ids
        },
        bills=[
            BillRow(
                b["id"],
                b["name"],
                b["type"],
                b["amount_minor"],
                b["amount_is_estimate"],
                b["currency"],
                b["next_due_on"],
                b["repeat_rule"],
                frozenset(paid.get(b["id"], set())),
                b["account_id"],
            )
            for b in data.bills
        ],
        incomes=[
            IncomeRow(
                i["id"],
                i["name"],
                i["amount_minor"],
                i["currency"],
                i["pattern"],
                i["next_on"],
                i["repeat_rule"],
                i["confirmed"],
            )
            for i in data.incomes
        ],
        history_start=first.astimezone(tz).date(),
        bill_payment_ids=frozenset(
            o["paid_transaction_id"] for o in data.bill_occurrences if o["paid_transaction_id"]
        ),
    )


def _status_by_name(runway: dict[str, Any]) -> dict[str, str]:
    return {d["name"]: d["status"] for d in runway["departures"]}


def test_maya_has_the_spec_board() -> None:
    r = build_runway(demo_inputs("maya"))
    assert r["balance_minor"] == 114000 and r["currency"] == "USD"
    assert not r["rough"]
    status = _status_by_name(r)
    # Tuition (day 26) and a second Tunebox charge (day 32) are extra rows beyond the board.
    assert status["Rent (my share)"] == "tight"
    assert status["Phone"] == "clear"
    tunebox = [d for d in r["departures"] if d["name"] == "Tunebox Music"]
    assert tunebox[0]["day"] == 2 and tunebox[0]["status"] == "clear"
    pays = [(a["day"], a["amount_minor"], a["reliable"]) for a in r["arrivals"]]
    assert pays == [(11, 62000, True), (25, 62000, True)]
    assert len(r["expected"]) == 36 and r["expected"][0] == 114000


def test_maya_spend_counts_only_her_share_of_shared_costs() -> None:
    r = build_runway(demo_inputs("maya"))
    # Around the persona's intended ~$22/day; shared internet counts $15 of $60.
    assert 1500 <= r["daily_spend_minor"] <= 3200
    assert r["cautious_daily_spend_minor"] >= r["daily_spend_minor"]


def test_devon_card_bills_use_the_statement_and_purchases_are_counted_once() -> None:
    r = build_runway(demo_inputs("devon"))
    cards = [d for d in r["departures"] if d["type"] == "card_payment"]
    assert {d["name"] for d in cards} == {"Everyday card payment", "Travel card payment"}
    assert all(d["amount_minor"] >= 0 for d in cards)
    # Card purchases make up most of Devon's spending, so daily spend is well above zero.
    assert r["daily_spend_minor"] > 3000
    assert r["status"] in {"clear", "tight", "trouble"}


def test_rosa_unconfirmed_invoice_is_possible_not_counted() -> None:
    r = build_runway(demo_inputs("rosa"))
    arrivals = {a["name"]: a["reliable"] for a in r["arrivals"]}
    assert arrivals["Invoice 1042: Brightline Studio"] is True  # confirmed
    assert arrivals["Invoice 1043: Northwind Co-op"] is False  # possible
    # The estimated tax is paid from the Tax set-aside savings account, so it stays off the line.
    assert all(d["type"] != "tax" for d in r["departures"])
    assert [b["name"] for b in r["paid_from_other_accounts"]] == ["Federal estimated tax"]


def test_walt_runs_in_euros() -> None:
    r = build_runway(demo_inputs("walt"))
    assert r["currency"] == "EUR"
    assert r["balance_minor"] == 213000
    assert {a["name"] for a in r["arrivals"]} == {"State pension", "Workplace pension"}
    assert r["other_currency"] == [] and r["excluded_accounts"] == []


@pytest.mark.parametrize("persona", ["maya", "devon", "rosa", "walt"])
def test_a_400_flight_bends_the_line(persona: str) -> None:
    inputs = demo_inputs(persona)
    on = ANCHOR + timedelta(days=12)
    r = build_runway(inputs, extra=(40000, on))
    before, after = r["expected"], r["what_if"]["expected"]
    assert before[:12] == after[:12]
    assert all(a == b - 40000 for a, b in zip(after[12:], before[12:], strict=True))


def test_a_new_user_with_only_an_estimate_gets_a_rough_runway() -> None:
    now = datetime(2026, 12, 22, 15, 0, tzinfo=UTC)
    inputs = RunwayInputs(
        now=now,
        time_zone="UTC",
        home_currency="USD",
        buffer_minor=0,
        daily_spend_estimate_minor=2500,
        accounts=[AccountRow("a1", "Checking", "checking", "USD")],
        snapshots=[Snapshot("a1", 80000, "USD", now - timedelta(minutes=5))],
        transactions=[],
        my_shares={},
        bills=[
            BillRow("b1", "Rent", "housing", 70000, False, "USD", date(2027, 1, 1), None),
            BillRow("b2", "Gym", "subscription", None, False, "USD", date(2027, 1, 5), None),
        ],
        incomes=[
            IncomeRow(
                "i1",
                "Paycheck",
                150000,
                "USD",
                "regular",
                date(2026, 12, 31),
                {"freq": "biweekly", "anchor_date": "2026-12-31"},
                False,
            )
        ],
        history_start=date(2026, 12, 22),
    )
    r = build_runway(inputs)
    assert r["rough"] is True and r["daily_spend_minor"] == 2500
    assert [d["name"] for d in r["departures"]] == ["Rent"]
    assert r["unknown_amounts"] == [{"kind": "bill", "id": "b2", "name": "Gym"}]
    assert [a["day"] for a in r["arrivals"]] == [9, 23]


def test_a_what_if_outside_the_35_days_is_refused() -> None:
    with pytest.raises(ValueError):
        build_runway(demo_inputs("maya"), extra=(40000, ANCHOR + timedelta(days=40)))


def test_balance_freshness_is_the_newest_data_not_the_old_snapshot() -> None:
    r = build_runway(demo_inputs("maya"))
    # The opening snapshot is 90 days old, but transactions run up to yesterday.
    updated = datetime.fromisoformat(r["balance_updated_at"]).date()
    assert (ANCHOR - updated).days <= 2
