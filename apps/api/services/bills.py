"""Marking a bill paid (SPEC §7.3, §7.4; DECISIONS D-016, D-017).

One due date at a time. The payment is either recorded here (a transaction linked to the bill, so
it lowers the balance but never counts as everyday spending), or it already exists, such as a
confirmed screenshot of the payment, and is linked instead, so it is never counted twice. Paying
the current due date moves the bill to its next unpaid date.
"""

import json
from datetime import date, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from money.schedule import ScheduleError, occurrences, parse_rule


class BillError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def pay_bill(
    db: Session,
    bill_id: UUID,
    due_on: date | None,
    *,
    record_payment: bool,
    paid_transaction_id: UUID | None = None,
) -> dict[str, Any]:
    """Mark `due_on` (default: the bill's current due date) paid. With `paid_transaction_id`, that
    existing transaction is the payment; otherwise one is recorded if `record_payment`."""
    bill = (
        db.execute(
            text(
                "select name, type, amount_minor, currency, next_due_on, repeat_rule, account_id"
                " from public.bills where id = :id and archived_at is null"
                # Lock the bill: concurrent calls for it run one after another, so the "already
                # paid" check below can't be raced into recording two payments.
                " for update"
            ),
            {"id": bill_id},
        )
        .mappings()
        .one_or_none()
    )
    if bill is None:
        raise BillError(404, "Bill not found.")
    due_on = due_on or bill["next_due_on"]
    try:
        rule = parse_rule(bill["repeat_rule"])
    except ScheduleError:
        rule = None
    on_schedule = due_on == bill["next_due_on"] or (
        rule is not None and due_on in occurrences(rule, due_on, due_on)
    )
    if not on_schedule:
        raise BillError(422, "That isn't one of this bill's due dates.")
    already_paid = db.execute(
        text("select status from public.bill_occurrences where bill_id = :b and due_on = :due"),
        {"b": bill_id, "due": due_on},
    ).scalar_one_or_none()
    if paid_transaction_id is not None and already_paid == "paid":
        raise BillError(409, f"{bill['name']} is already marked paid for that date.")

    txn_id = paid_transaction_id
    if txn_id is None and record_payment and bill["amount_minor"] and already_paid != "paid":
        txn_id = _record_payment(db, bill, due_on)

    db.execute(
        text(
            "insert into public.bill_occurrences"
            " (bill_id, due_on, amount_minor, currency, status, paid_transaction_id)"
            " values (:b, :due, :amt, :cur, 'paid', :txn)"
            " on conflict (bill_id, due_on) do update set status = 'paid',"
            " paid_transaction_id = coalesce(excluded.paid_transaction_id,"
            " public.bill_occurrences.paid_transaction_id)"
        ),
        {
            "b": bill_id,
            "due": due_on,
            "amt": bill["amount_minor"],
            "cur": bill["currency"],
            "txn": txn_id,
        },
    )

    # Paying the current due date moves the bill to its next unpaid date, so later repeats don't
    # pile up as overdue. A one-time bill stays on its date (now paid, so it leaves the line).
    next_due = bill["next_due_on"]
    if rule is not None and due_on == bill["next_due_on"]:
        settled = {
            r[0]
            for r in db.execute(
                text(
                    "select due_on from public.bill_occurrences"
                    " where bill_id = :b and status in ('paid', 'skipped')"
                ),
                {"b": bill_id},
            )
        }
        candidates = occurrences(rule, due_on + timedelta(days=1), due_on + timedelta(days=400))
        upcoming = [d for d in candidates if d not in settled]
        if upcoming:
            next_due = upcoming[0]
            db.execute(
                text("update public.bills set next_due_on = :next where id = :id"),
                {"next": next_due, "id": bill_id},
            )
    return {
        "status": "paid",
        "next_due_on": next_due.isoformat(),
        "transaction_id": str(txn_id) if txn_id else None,
    }


def _record_payment(db: Session, bill: Any, due_on: date) -> UUID | None:
    account_id = (
        bill["account_id"]
        or db.execute(
            text(
                "select id from public.accounts where type in ('checking', 'cash')"
                " and currency = :cur and archived_at is null order by created_at limit 1"
            ),
            {"cur": bill["currency"]},
        ).scalar_one_or_none()
    )
    if account_id is None:
        return None
    # A due date before the account's latest balance snapshot is already reflected in that balance
    # (the user typed it after paying), so recording it again would count it twice.
    snapshot_at = db.execute(
        text("select max(as_of) from public.balance_snapshots where account_id = :a"),
        {"a": account_id},
    ).scalar_one_or_none()
    if snapshot_at is not None and due_on < snapshot_at.date():
        return None
    txn_id: UUID = db.execute(
        text(
            "insert into public.transactions (account_id, amount_minor, currency, kind,"
            " merchant, category, occurred_at, source, excluded_from_spend)"
            " values (:a, :amt, :cur, 'purchase', :m, :c, now(), 'manual', true)"
            " returning id"
        ),
        {
            "a": account_id,
            "amt": -bill["amount_minor"],
            "cur": bill["currency"],
            "m": bill["name"],
            "c": bill["type"],
        },
    ).scalar_one()
    return txn_id


# ---- Adding a bill (typed in, onboarding, or a confirmed suggestion: one path) ---------------


def repeat_rule(repeat: str, anchor: date) -> dict[str, Any] | None:
    if repeat == "once":
        return None
    if repeat == "yearly":
        rule: dict[str, Any] = {"freq": "yearly", "dates": [anchor.strftime("%m-%d")]}
    else:
        rule = {"freq": repeat, "interval": 1, "anchor_date": anchor.isoformat()}
    parse_rule(rule)  # the money core must be able to read whatever we store
    return rule


def insert_bill(db: Session, currency: str, bill: dict[str, Any], account_id: str | None) -> UUID:
    """`bill`: name, amount_minor, type, repeat, due_on (already validated), and optionally
    anchor_on, the day the schedule counts from when it isn't the first due date (a bill on the
    31st whose next date is Feb 28 stays on the 31st)."""
    rule = repeat_rule(bill["repeat"], bill.get("anchor_on") or bill["due_on"])
    bill_id: UUID = db.execute(
        text(
            "insert into public.bills (name, amount_minor, currency, type, repeat_rule,"
            " next_due_on, account_id)"
            " values (:n, :amt, :cur, :type, cast(:rule as jsonb), :due, :acct) returning id"
        ),
        {
            "n": bill["name"],
            "amt": bill["amount_minor"],
            "cur": currency,
            "type": bill["type"],
            "rule": None if rule is None else json.dumps(rule),
            "due": bill["due_on"],
            "acct": account_id,
        },
    ).scalar_one()
    db.execute(
        text(
            "insert into public.bill_occurrences (bill_id, due_on, amount_minor, currency, status)"
            " values (:b, :due, :amt, :cur, 'due')"
        ),
        {"b": bill_id, "due": bill["due_on"], "amt": bill["amount_minor"], "cur": currency},
    )
    return bill_id
