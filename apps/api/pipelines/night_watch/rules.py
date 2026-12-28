"""Which notices to create, by rule (SPEC §7.3; DECISIONS D-020). Pure: no database, no clock.

Inputs are the user's local date, the Runway exactly as the app shows it (build_runway, run with no
what-if, so a what-if never changes anything here), the user's bills, and the low-balance state
from the last run. Every number comes from the money core; this module only chooses and words.

- Bill reminders at 7, 3, 1 and 0 days, by threshold crossing: on any day up to 7 days before a
  due date the smallest threshold at or above the days left applies, keyed
  "bill:<id>:<due_on>:<threshold>". Daily runs make each key once; a day the job missed still gets
  the next reminder. Autopay bills get the 7- and 3-day ones only when the Runway is Tight or
  Trouble around them, and instead of "looks unpaid" a "did it go through?" check-in.
- Unpaid due dates in the last 7 days: one notice per date. Older ones stay on the Runway.
- Low balance: when the Runway turns Tight or Trouble, and again only if it gets worse: Tight on
  the cautious line only, then Tight at the usual pace, then Trouble. The state resets after 3
  Clear runs in a row, so a status that flickers around the buffer doesn't warn every other day.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any

from money.schedule import ScheduleError, occurrences, parse_rule
from pipelines.night_watch import text as T

THRESHOLDS = (0, 1, 3, 7)
OVERDUE_DAYS = 7
CLEAR_RUNS_TO_RESET = 3
STALE_BALANCE_DAYS = 7
RANK = {"clear": 0, "tight": 1, "trouble": 2}  # Runway status
VARIANT_RANK = {"cautious": 1, "tight": 2, "trouble": 3}  # how bad a low-balance notice is
SEVERITY = {"clear": "info", "tight": "warning", "trouble": "urgent"}


@dataclass(frozen=True)
class BillFacts:
    id: str
    name: str
    amount_minor: int | None
    currency: str
    next_due_on: date
    rule: Mapping[str, Any] | None
    paid_dates: frozenset[date] = frozenset()
    autopay: bool = False
    paid_from: str | None = None  # the name of a non-cash account it's paid from


@dataclass(frozen=True)
class AlertState:
    low_rank: int = 0
    low_since: date | None = None
    clear_runs: int = 0


@dataclass(frozen=True)
class NewAlert:
    type: str
    key: str
    severity: str
    title: str
    body: str
    short_text: str
    short_text_full: str
    status: str | None = None
    bill_id: str | None = None
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Decision:
    alerts: list[NewAlert]
    state: AlertState


def decide(
    today: date,
    runway: Mapping[str, Any],
    bills: Sequence[BillFacts],
    state: AlertState,
    savings_minor: int | None = None,
) -> Decision:
    """`savings_minor`: savings in the Runway's currency, for "moving $80 from savings"."""
    alerts = bill_alerts(today, runway, bills)
    low, new_state = low_balance(today, runway, state, savings_minor)
    if low is not None:
        alerts.insert(0, low)
    return Decision(alerts, new_state)


# ---- Bills ---------------------------------------------------------------------------------------


def due_dates(bill: BillFacts, today: date) -> list[date]:
    """Unpaid, unskipped due dates from a week ago to a week ahead. Dates before the stored next
    due date were already handled (paying a bill moves it on)."""
    lo, hi = today - timedelta(days=OVERDUE_DAYS), today + timedelta(days=7)
    found: set[date] = set()
    if lo <= bill.next_due_on <= hi:
        found.add(bill.next_due_on)
    try:
        rule = parse_rule(bill.rule) if bill.rule else None
    except ScheduleError:
        rule = None  # an unreadable rule still gets its stored due date, like the Runway
    if rule is not None:
        found.update(occurrences(rule, max(bill.next_due_on, lo), hi))
    return sorted(d for d in found if d >= bill.next_due_on and d not in bill.paid_dates)


def bill_alerts(
    today: date, runway: Mapping[str, Any], bills: Sequence[BillFacts]
) -> list[NewAlert]:
    status_of = {(d["bill_id"], d.get("due_on")): d["status"] for d in runway.get("departures", [])}
    out: list[NewAlert] = []
    for bill in bills:
        for due in due_dates(bill, today):
            days = (due - today).days
            status = status_of.get((bill.id, due.isoformat()))
            if days < 0:
                out.append(_unpaid(bill, due, today))
                continue
            threshold = min(t for t in THRESHOLDS if t >= days)
            if bill.autopay and threshold >= 3 and status not in ("tight", "trouble"):
                continue  # autopay: early reminders only when money is tight around it
            out.append(_due(bill, due, days, threshold, status))
    return out


def _amount(bill: BillFacts) -> str | None:
    return T.money(bill.amount_minor, bill.currency) if bill.amount_minor is not None else None


def _name(bill: BillFacts) -> str:
    return bill.name if len(bill.name) <= 60 else bill.name[:59] + "…"


def _due(bill: BillFacts, due: date, days: int, threshold: int, status: str | None) -> NewAlert:
    name, amount, when = _name(bill), _amount(bill), T.when_text(days)
    if amount is None:
        body = (
            f"{name} is due {when}, on {T.day_text(due)}. Add the amount so your Runway counts it."
        )
        full = f"{name} is due {when}."
    else:
        body = f"{name} ({amount}) leaves {when}, on {T.day_text(due)}."
        full = f"{name} ({amount}) leaves {when}."
    if bill.paid_from:
        body += f" It's paid from {bill.paid_from}."
    if status in ("tight", "trouble"):
        body += f" Your Runway is {T.STATUS_WORD[status]} around then."
    return NewAlert(
        type="bill_due",
        key=f"bill:{bill.id}:{due.isoformat()}:{threshold}",
        severity=SEVERITY.get(status or "clear", "info"),
        status=status,
        title=f"{name} leaves {when}" if amount else f"{name} is due {when}",
        body=body,
        short_text=T.SHORT_BILL_DUE.format(when=when),
        short_text_full=full,
        bill_id=bill.id,
        data={
            "bill_id": bill.id,
            "due_on": due.isoformat(),
            "days_until": days,
            "threshold": threshold,
            "amount_minor": bill.amount_minor,
            "currency": bill.currency,
        },
    )


def _unpaid(bill: BillFacts, due: date, today: date) -> NewAlert:
    name, amount = _name(bill), _amount(bill)
    shown = f"{name} ({amount})" if amount else name
    data = {"bill_id": bill.id, "due_on": due.isoformat(), "days_late": (today - due).days}
    if bill.autopay:
        return NewAlert(
            type="bill_checkin",
            key=f"bill:{bill.id}:{due.isoformat()}:checkin",
            severity="info",
            title=f"Did {name} go through?",
            body=f"{shown} was due on {T.day_text(due)}. Mark it paid so your Runway stays right.",
            short_text=T.SHORT_CHECKIN,
            short_text_full=f"Did {name} go through?",
            bill_id=bill.id,
            data=data,
        )
    return NewAlert(
        type="bill_overdue",
        key=f"bill:{bill.id}:{due.isoformat()}:overdue",
        severity="warning",
        title=f"{name} looks unpaid",
        body=(
            f"{shown} was due on {T.day_text(due)}. If you've paid it, mark it paid so your Runway"
            " stays right."
        ),
        short_text=T.SHORT_BILL_UNPAID,
        short_text_full=f"{name} looks unpaid.",
        bill_id=bill.id,
        data=data,
    )


# ---- Low balance ---------------------------------------------------------------------------------


def low_balance(
    today: date, runway: Mapping[str, Any], state: AlertState, savings_minor: int | None
) -> tuple[NewAlert | None, AlertState]:
    status = runway.get("status", "clear")
    rank = RANK.get(status, 0)
    if rank == 0:
        runs = state.clear_runs + 1
        if runs >= CLEAR_RUNS_TO_RESET:
            return None, AlertState()
        return None, replace(state, clear_runs=runs)
    # Nothing to say without a real balance (no cash account, or never entered).
    if (
        not runway.get("has_accounts")
        or not runway.get("balance_updated_at")
        or not runway.get("currency")
    ):
        return None, state
    rank = VARIANT_RANK[_variant(runway, status)]
    if rank <= state.low_rank:
        return None, replace(state, clear_runs=0)
    since = state.low_since or today
    new_state = AlertState(low_rank=rank, low_since=since, clear_runs=0)
    return _low_alert(today, runway, status, since, savings_minor), new_state


def _variant(runway: Mapping[str, Any], status: str) -> str:
    if status == "trouble" and runway.get("first_below", {}).get("zero"):
        return "trouble"
    return "tight" if runway["amount_to_keep_buffer_minor"] > 0 else "cautious"


def _bill_timing(today: date, bill: Mapping[str, Any]) -> tuple[str, bool]:
    """'leaves in 9 days' / 'leaves today' from the bill's own due date (unpaid bills from
    earlier sit on the Runway's first day), or 'was due on Sat, Dec 26' when it's overdue."""
    due = bill.get("due_on")
    if not due:
        return f"leaves {T.when_text(bill['day'])}", False
    due_on = date.fromisoformat(due)
    days = (due_on - today).days
    if days < 0:
        return f"was due on {T.day_text(due_on)}", True
    return f"leaves {T.when_text(days)}", False


def _low_alert(
    today: date, runway: Mapping[str, Any], status: str, since: date, savings_minor: int | None
) -> NewAlert:
    cur = runway["currency"]
    buffer = runway["buffer_minor"]
    keep = runway["amount_to_keep_buffer_minor"]
    low = runway["low"]
    first_below = runway.get("first_below", {})
    departures = runway.get("departures", [])
    bill = next((d for d in departures if d["status"] == status), None) or next(
        (d for d in departures if d["status"] in ("tight", "trouble")), None
    )
    income = next((a for a in runway.get("arrivals", []) if a.get("reliable")), None)
    zero = T.money(0, cur)
    bill_name = bill["name"] if bill else None
    bill_amount = T.money(bill["amount_minor"], cur) if bill else None
    bill_phrase, overdue = _bill_timing(today, bill) if bill else ("", False)
    keep_text = T.money(keep, cur, "up")
    buffer_text = T.money(buffer, cur)
    use_savings = savings_minor is not None and keep > 0 and savings_minor >= keep
    fix = (
        f"Moving {keep_text} from savings would keep your {buffer_text} buffer."
        if use_savings
        else f"Adding {keep_text} before then would keep your {buffer_text} buffer."
    )
    low_date = date.fromisoformat(low["date"])
    if income is not None and low["day"] + 1 == income["day"]:
        low_when = f"on {T.day_text(low_date)}, the day before {income['name']} arrives"
    else:
        low_when = f"on {T.day_text(low_date)}"

    variant = _variant(runway, status)
    if variant == "trouble":
        z_date = T.day_text(date.fromisoformat(first_below["zero"]["date"]))
        title = f"Trouble: you could go below {zero} around {z_date}"
        body = f"At your usual pace you'd go below {zero} around {z_date}"
        if bill and bill.get("due_on") == first_below["zero"]["date"]:
            body += f", when {bill_name} ({bill_amount}) leaves."
        elif bill:
            body += f". {bill_name} ({bill_amount}) {bill_phrase}."
        else:
            body += "."
        if keep > 0:
            body += f" {fix}"
        full = f"You could go below {zero} around {z_date}."
    elif variant == "tight":
        title = f"Tight: {bill_name} {bill_phrase}" if bill else "Tight: your money runs low soon"
        body = f"{bill_name} ({bill_amount}) {bill_phrase}. " if bill else ""
        body += (
            f"At your usual pace you'd be down to about {T.money(low['amount_minor'], cur, 'down')}"
        )
        body += f" {low_when}. {fix}"
        full = (
            f"{bill_name} ({bill_amount}) {bill_phrase}. Your money looks Tight."
            if bill
            else "Your money looks Tight soon."
        )
    else:
        # Tight only on the cautious line: the usual pace is fine, a pricier stretch isn't.
        cz = first_below.get("cautious_zero")
        cz_text = T.day_text(date.fromisoformat(cz["date"])) if cz else T.day_text(low_date)
        per_day = T.money(runway.get("cautious_daily_spend_minor", 0), cur, "up")
        title = f"Tight: a pricier stretch could take you below {zero}"
        body = f"If spending runs high (about {per_day} a day), you could go below {zero}"
        body += f" around {cz_text}"
        if bill and cz and bill.get("due_on") == cz["date"]:
            body += f", when {bill_name} leaves."
        elif bill:
            body += f". {bill_name} ({bill_amount}) {bill_phrase}."
        else:
            body += "."
        full = "A pricier stretch could take your money below zero soon."

    caveats = ""
    if runway.get("rough"):
        caveats += " This is a rough guess until there's more history."
    updated = runway.get("balance_updated_on")
    if updated and (today - date.fromisoformat(updated)).days > STALE_BALANCE_DAYS:
        shown = T.day_text(date.fromisoformat(updated))
        caveats += f" Based on your balance from {shown}: correct it if that's changed."
    body += caveats

    return NewAlert(
        type="low_balance",
        key=f"low:{since.isoformat()}:{VARIANT_RANK[variant]}",
        severity=SEVERITY[status],
        status=status,
        title=title,
        body=body,
        short_text=T.SHORT_TROUBLE if status == "trouble" else T.SHORT_TIGHT,
        short_text_full=full,
        bill_id=bill["bill_id"] if bill else None,
        data={
            "variant": variant,
            "status": status,
            "currency": cur,
            "low_minor": low["amount_minor"],
            "low_date": low["date"],
            "keep_minor": keep,
            "buffer_minor": buffer,
            "used_savings": use_savings,
            "bill_id": bill["bill_id"] if bill else None,
            "caveats": caveats.strip(),  # kept word for word when the writer rewords the rest
            # What the writer may phrase, as placeholders it never sees the values of (D-020).
            "slots": {
                # An overdue bill isn't offered: "{bill} leaves {when}" would be wrong.
                "bill": None if overdue else bill_name,
                "amount": None if overdue else bill_amount,
                "when": None if overdue or not bill else bill_phrase.removeprefix("leaves "),
                "low_amount": T.money(low["amount_minor"], cur, "down"),
                "low_when": low_when,
                "keep": keep_text,
                "buffer": buffer_text,
            },
        },
    )
