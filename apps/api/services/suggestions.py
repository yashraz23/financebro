"""Suggested bills: from a calendar or from repeat charges (SPEC §7.3, §2 rule 3; D-022).

Each is a pending proposal. Confirming adds the bill through the same code as typing one in, once
(the proposal is locked and must still be pending). "Not a bill" discards it and clears the event's
text from it, keeping only what stops it being suggested again (SPEC §7.3: store only events
confirmed as bills).
"""

from datetime import date, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from money.schedule import ScheduleError, occurrences, parse_rule
from pipelines.calendar.suggest import today_for
from services.bills import insert_bill, repeat_rule

KINDS = ("add_bill",)


class SuggestionError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def pending(db: Session) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "select id, payload, created_at from public.proposals"
            " where source_lane in ('night_watch', 'coach') and kind = 'add_bill'"
            " and status = 'pending'"
            " order by created_at desc, id limit 50"
        )
    ).mappings()
    out = []
    for r in rows:
        p = r["payload"]
        out.append(
            {
                "id": str(r["id"]),
                "source": p.get("source"),
                "name": p.get("name"),
                "amount_minor": p.get("amount_minor"),
                "currency": p.get("currency"),
                "due_on": p.get("due_on"),
                "repeat": p.get("repeat"),
                "type": p.get("type"),
                "times_seen": p.get("times_seen"),
            }
        )
    return out


def _lock(db: Session, proposal_id: UUID) -> dict[str, Any]:
    row = (
        db.execute(
            text(
                "select id, status, payload from public.proposals where id = :id"
                " and source_lane in ('night_watch', 'coach') and kind = 'add_bill' for update"
            ),
            {"id": proposal_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise SuggestionError(404, "Suggestion not found.")
    if row["status"] != "pending":
        raise SuggestionError(409, "That suggestion was already handled.")
    return dict(row)


def _next_due(due_on: date, repeat: str, today: date, anchor: date | None) -> date:
    """An older suggestion's date moves to its next one, so a new bill never starts overdue."""
    if due_on >= today or repeat == "once":
        return due_on
    rule = parse_rule(repeat_rule(repeat, anchor or due_on))
    ahead = occurrences(rule, today, today + timedelta(days=400)) if rule else []
    return ahead[0] if ahead else due_on


def confirm(db: Session, proposal_id: UUID, edits: dict[str, Any]) -> dict[str, Any]:
    row = _lock(db, proposal_id)
    p = row["payload"]
    home = db.execute(text("select home_currency from public.profiles")).scalar_one_or_none()
    currency = p.get("currency") or home
    if currency is None:
        raise SuggestionError(409, "Choose your currency first.")
    today = today_for(db)
    anchor = date.fromisoformat(p["anchor_on"]) if p.get("anchor_on") else None
    bill = {
        "name": edits.get("name") or p["name"],
        "amount_minor": edits["amount_minor"] if "amount_minor" in edits else p.get("amount_minor"),
        "type": edits.get("type") or p.get("type") or "other",
        "repeat": edits.get("repeat") or p.get("repeat") or "monthly",
        "due_on": edits.get("due_on") or date.fromisoformat(p["due_on"]),
    }
    if "due_on" in edits or "repeat" in edits:
        anchor = None  # the person chose the schedule: it counts from their date
    bill["due_on"] = _next_due(bill["due_on"], bill["repeat"], today, anchor)
    bill["anchor_on"] = anchor
    try:
        bill_id = insert_bill(db, currency, bill, None)
    except ScheduleError:
        raise SuggestionError(422, "That repeat can't be used.") from None
    db.execute(
        text(
            "update public.proposals set status = 'applied', applied_at = now()"
            " where id = :id and status = 'pending'"
        ),
        {"id": proposal_id},
    )
    return {"bill_id": str(bill_id)}


def discard(db: Session, proposal_id: UUID) -> dict[str, Any]:
    _lock(db, proposal_id)
    db.execute(
        text(
            "update public.proposals set status = 'discarded',"
            " payload = jsonb_build_object('source', payload->'source')"
            " where id = :id and status = 'pending'"
        ),
        {"id": proposal_id},
    )
    return {"status": "discarded"}
