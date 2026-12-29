"""What the Coach can look at and do (SPEC §3: read ledger, bills, forecast, splits; what_if;
create_proposal; §7.5 memory). Every tool runs in the person's own session (row-level security).

Tools return facts for the model and, where it helps, a card: a type from a fixed list and record
ids (SPEC §8 "Cards from the Coach"). The card loads its own numbers from the API, so the model can
never show a made-up figure. Nothing here moves money: a suggested bill is a proposal the person
confirms on the Bills page (rule 3).
"""

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from money.parse import parse_amount_text
from pipelines.coach import memory
from services.runway import build_runway, load_inputs

CARD_TYPES = ("ForecastCard", "SpendingCard", "BillCard", "SplitCard", "ProposalCard")


@dataclass
class Turn:
    """What one answer has seen so far."""

    db: Session
    now: datetime
    currency: str | None
    user_text: str
    cards: list[dict[str, Any]] = field(default_factory=list)


def _fn(name: str, description: str, props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": props,
                "required": required,
                "additionalProperties": False,
            },
        },
    }


SPECS: list[dict[str, Any]] = [
    _fn(
        "get_runway", "Their balance, status (Clear, Tight, Trouble) and the next 35 days.", {}, []
    ),
    _fn(
        "what_if",
        "The Runway with one extra purchase, before and after. Use this for 'can I afford ...'.",
        {
            "amount": {"type": "string", "description": "in their currency, e.g. '400' or '23.50'"},
            "date": {"type": "string", "description": "YYYY-MM-DD, tomorrow to 35 days ahead"},
        },
        ["amount", "date"],
    ),
    _fn(
        "get_spending",
        "What they spent in the last N days (1-90), by category.",
        {"days": {"type": "integer", "minimum": 1, "maximum": 90}},
        ["days"],
    ),
    _fn("list_bills", "Their bills: name, amount, next due date, how often.", {}, []),
    _fn("get_splits", "Their shared groups and who owes whom.", {}, []),
    _fn(
        "propose_bill",
        "Suggest a bill for them to confirm on the Bills page. Nothing is added until they do.",
        {
            "name": {"type": "string"},
            "amount": {"type": ["string", "null"], "description": "only if they said it"},
            "due_on": {"type": "string", "description": "YYYY-MM-DD"},
            "repeat": {
                "type": "string",
                "enum": ["once", "weekly", "biweekly", "monthly", "yearly"],
            },
        },
        ["name", "amount", "due_on", "repeat"],
    ),
    _fn(
        "remember",
        "Remember something lasting they told you (a goal, how they like to be coached). Saving "
        "to an existing key replaces it.",
        {
            "key": {"type": "string", "description": "short snake_case, e.g. savings_goal"},
            "value": {"type": "string", "description": "one sentence"},
        },
        ["key", "value"],
    ),
    _fn("forget", "Forget something you remembered.", {"key": {"type": "string"}}, ["key"]),
]


class ToolError(Exception):
    """A fixed message for the model; never contains input or data."""


def _amount(turn: Turn, raw: Any) -> int:
    if not isinstance(raw, str) or not re.fullmatch(r"\s*\$?\s?\d[\d,]*(\.\d{1,2})?\s*", raw):
        raise ToolError("amount must be a plain number like 400 or 23.50")
    parsed = parse_amount_text(raw.replace("$", "").strip(), turn.currency)
    if parsed is None or not turn.currency:
        raise ToolError("amount could not be read")
    return parsed.minor


def _date(raw: Any) -> date:
    try:
        return date.fromisoformat(str(raw))
    except ValueError:
        raise ToolError("date must be YYYY-MM-DD") from None


def _runway_summary(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "currency": r["currency"],
        "status": r["status"],
        "balance_minor": r["balance_minor"],
        "has_balance": bool(r.get("balance_updated_at")),
        "rough": r["rough"],
        "buffer_minor": r["buffer_minor"],
        "low": r["low"],
        "amount_to_keep_buffer_minor": r["amount_to_keep_buffer_minor"],
        "daily_spend_minor": r["daily_spend_minor"],
        "next_bills": [
            {k: d[k] for k in ("name", "amount_minor", "date", "status") if k in d}
            for d in r["departures"][:6]
        ],
        "next_income": [
            {k: a[k] for k in ("name", "amount_minor", "date", "reliable")}
            for a in r["arrivals"][:3]
        ],
    }


def get_runway(turn: Turn, _: dict[str, Any]) -> dict[str, Any]:
    r = build_runway(load_inputs(turn.db, turn.now))
    turn.cards.append({"type": "ForecastCard"})
    return _runway_summary(r)


def what_if(turn: Turn, args: dict[str, Any]) -> dict[str, Any]:
    amount, on = _amount(turn, args.get("amount")), _date(args.get("date"))
    inputs = load_inputs(turn.db, turn.now)
    before = build_runway(inputs)
    try:
        after = build_runway(inputs, extra=(amount, on))
    except ValueError:
        raise ToolError("the date must be between tomorrow and 35 days from now") from None
    turn.cards.append(
        {"type": "ForecastCard", "what_if": {"amount_minor": amount, "date": on.isoformat()}}
    )
    return {
        "purchase_minor": amount,
        "currency": before["currency"],
        "before": {"status": before["status"], "low": before["low"]},
        "after": {"status": after["status"], "low": after["low"]},
        "amount_to_keep_buffer_after_minor": after["amount_to_keep_buffer_minor"],
    }


def get_spending(turn: Turn, args: dict[str, Any]) -> dict[str, Any]:
    days = args.get("days")
    if not isinstance(days, int) or not 1 <= days <= 90:
        raise ToolError("days must be 1 to 90")
    rows = turn.db.execute(
        text(
            "select coalesce(category, 'other') as category, currency, sum(-amount_minor) as spent,"
            " count(*) as n from public.transactions where kind = 'purchase' and status = 'posted'"
            " and amount_minor < 0 and occurred_at >= now() - make_interval(days => :d)"
            " group by 1, 2 order by 3 desc"
        ),
        {"d": days},
    ).all()
    turn.cards.append({"type": "SpendingCard", "days": days})
    by_currency: dict[str, int] = {}
    for r in rows:
        by_currency[r.currency] = by_currency.get(r.currency, 0) + int(r.spent)
    return {
        "days": days,
        "totals": [{"currency": c, "spent_minor": v} for c, v in by_currency.items()],
        "by_category": [
            {
                "category": r.category,
                "currency": r.currency,
                "spent_minor": int(r.spent),
                "count": r.n,
            }
            for r in rows[:10]
        ],
    }


def list_bills(turn: Turn, _: dict[str, Any]) -> dict[str, Any]:
    rows = (
        turn.db.execute(
            text(
                "select id, name, amount_minor, currency, next_due_on, repeat_rule"
                " from public.bills where archived_at is null order by next_due_on limit 30"
            )
        )
        .mappings()
        .all()
    )
    if rows:
        turn.cards.append({"type": "BillCard", "ids": [str(r["id"]) for r in rows[:6]]})
    return {
        "bills": [
            {
                "name": r["name"],
                "amount_minor": r["amount_minor"],
                "currency": r["currency"],
                "next_due_on": r["next_due_on"].isoformat(),
                "repeat": (r["repeat_rule"] or {}).get("freq", "once"),
            }
            for r in rows
        ]
    }


def get_splits(turn: Turn, _: dict[str, Any]) -> dict[str, Any]:
    from services import splits

    groups = splits.list_groups(turn.db).get("groups", [])
    if groups:
        turn.cards.append({"type": "SplitCard", "ids": [str(g["id"]) for g in groups[:4]]})
    return {
        "groups": [
            {"name": g.get("name"), "my_balances": g.get("my_balances", g.get("balances", []))}
            for g in groups
        ]
    }


def propose_bill(turn: Turn, args: dict[str, Any]) -> dict[str, Any]:
    name = memory.clean(str(args.get("name") or ""), 60)
    if not name:
        raise ToolError("name is required")
    amount = None if args.get("amount") in (None, "") else _amount(turn, args.get("amount"))
    due = _date(args.get("due_on"))
    today = turn.now.date()
    if not today - timedelta(days=31) <= due <= today + timedelta(days=400):
        raise ToolError("due_on must be within the next year")
    repeat = args.get("repeat")
    if repeat not in ("once", "weekly", "biweekly", "monthly", "yearly"):
        raise ToolError("repeat must be once, weekly, biweekly, monthly or yearly")
    payload = {
        "name": name,
        "amount_minor": amount,
        "currency": turn.currency,
        "due_on": due.isoformat(),
        "repeat": repeat,
        "type": "other",
        "source": "coach",
    }
    row = turn.db.execute(
        text(
            "insert into public.proposals (kind, payload, reason, source_lane, dedupe_key)"
            " values ('add_bill', cast(:p as jsonb), 'coach', 'coach', :k)"
            " on conflict (user_id, source_lane, dedupe_key) do nothing returning id"
        ),
        {"p": json.dumps(payload), "k": f"coach-bill:{name.lower()[:80]}:{due.isoformat()}"},
    ).first()
    if row is None:
        return {"suggested": False, "why": "already suggested"}
    turn.cards.append({"type": "ProposalCard", "ids": [str(row[0])]})
    return {"suggested": True, "note": "they confirm it on the Bills page"}


def remember(turn: Turn, args: dict[str, Any]) -> dict[str, Any]:
    try:
        key, value = memory.check(args.get("key"), args.get("value"), turn.user_text, turn.currency)
        memory.save(turn.db, key, value)
    except memory.MemoryRefused as refused:
        raise ToolError(str(refused)) from None
    return {"remembered": key}


def forget(turn: Turn, args: dict[str, Any]) -> dict[str, Any]:
    key = str(args.get("key") or "")
    removed = turn.db.execute(
        text("delete from public.memories where key = :k returning id"), {"k": key}
    ).first()
    return {"forgot": bool(removed)}


RUN = {
    "get_runway": get_runway,
    "what_if": what_if,
    "get_spending": get_spending,
    "list_bills": list_bills,
    "get_splits": get_splits,
    "propose_bill": propose_bill,
    "remember": remember,
    "forget": forget,
}


def call(turn: Turn, name: str, arguments: str) -> dict[str, Any]:
    """Runs one tool; any problem becomes a fixed message the model can act on."""
    fn = RUN.get(name)
    if fn is None:
        return {"error": "unknown tool"}
    try:
        args = json.loads(arguments or "{}")
        if not isinstance(args, dict):
            raise ToolError("arguments must be an object")
        return fn(turn, args)
    except ToolError as error:
        return {"error": str(error)}
    except (ValueError, TypeError):
        return {"error": "arguments could not be read"}


def now_utc() -> datetime:
    return datetime.now(UTC)
