"""The Runway: the user's money for the next 35 days (SPEC §7.4, §8; docs/money-core.md).

`build_runway` is pure glue: it turns plain rows into money-core inputs and back into a response.
Every number comes from `money/` (SPEC §2 rule 1). `load_inputs` reads the rows through the
caller's RLS session, so it can only ever see the caller's own data.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import text
from sqlalchemy.orm import Session

from money.forecast import (
    DEFAULT_DAYS,
    Forecast,
    amount_to_keep_buffer,
    first_day_below,
    forecast,
    what_if,
)
from money.ledger import (
    CASH_TYPES,
    Account,
    AccountType,
    Snapshot,
    Txn,
    balance,
    is_everyday_spend,
    spend_amount,
)
from money.plan import BillItem, IncomeItem, IncomePattern, build_plan
from money.schedule import ScheduleError, parse_rule
from money.spend_rate import cautious_daily_spend, daily_spend

HISTORY_LOOKBACK = timedelta(days=60)


@dataclass(frozen=True)
class AccountRow:
    id: str
    name: str
    type: AccountType
    currency: str
    statement_balance_minor: int | None = None
    planned_payment_minor: int | None = None


@dataclass(frozen=True)
class BillRow:
    id: str
    name: str
    type: str
    amount_minor: int | None
    amount_is_estimate: bool
    currency: str
    next_due_on: date
    repeat_rule: Mapping[str, Any] | None
    paid_dates: frozenset[date] = field(default_factory=frozenset)
    account_id: str | None = None  # the account it is paid from; null = the main cash line
    autopay: bool = False


@dataclass(frozen=True)
class IncomeRow:
    id: str
    name: str
    amount_minor: int | None
    currency: str
    pattern: IncomePattern
    next_on: date | None
    repeat_rule: Mapping[str, Any] | None
    confirmed: bool


@dataclass(frozen=True)
class RunwayInputs:
    now: datetime  # aware
    time_zone: str | None
    home_currency: str | None
    buffer_minor: int
    daily_spend_estimate_minor: int | None
    accounts: Sequence[AccountRow]
    snapshots: Sequence[Snapshot]  # latest per account
    transactions: Sequence[Txn]
    my_shares: Mapping[str, int]
    bills: Sequence[BillRow]
    incomes: Sequence[IncomeRow]
    history_start: date | None
    # Transactions that paid a bill (bill_occurrences.paid_transaction_id). Bills are on the line
    # already, so their payments are left out of everyday spending (SPEC §7.4).
    bill_payment_ids: frozenset[str] = frozenset()


def _zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _home_currency(inputs: RunwayInputs) -> str | None:
    if inputs.home_currency:
        return inputs.home_currency
    for a in inputs.accounts:
        if a.type in CASH_TYPES:
            return a.currency
    return inputs.accounts[0].currency if inputs.accounts else None


def build_runway(inputs: RunwayInputs, extra: tuple[int, date] | None = None) -> dict[str, Any]:
    """The Runway response. `extra` = (amount_minor, date) of a what-if purchase."""
    tz = _zone(inputs.time_zone)
    today = inputs.now.astimezone(tz).date()
    currency = _home_currency(inputs)
    days = DEFAULT_DAYS

    snapshots = {s.account_id: s for s in inputs.snapshots}
    cash = [a for a in inputs.accounts if a.type in CASH_TYPES and a.currency == currency]
    excluded = [
        {"id": a.id, "name": a.name, "currency": a.currency, "reason": "other currency"}
        for a in inputs.accounts
        if a.type in CASH_TYPES and a.currency != currency
    ]
    with_balance = [a for a in cash if a.id in snapshots]
    cash_balance = sum(balance(snapshots[a.id], inputs.transactions) for a in with_balance)

    # Freshness: the newest thing we know (a snapshot or a later transaction) across the cash
    # accounts. A quiet account (no recent spending) is not stale: newest wins, not oldest.
    def _fresh(account_id: str) -> datetime:
        latest = snapshots[account_id].as_of
        for t in inputs.transactions:
            if t.account_id == account_id and t.occurred_at > latest:
                latest = t.occurred_at
        return latest

    updated_at = max((_fresh(a.id) for a in with_balance), default=None)

    # Everyday spending per local day, in the home currency only (cash and card accounts).
    money_accounts = {a.id: Account(a.id, a.type, a.currency) for a in inputs.accounts}
    spend_by_day: dict[date, int] = {}
    for t in inputs.transactions:
        account = money_accounts.get(t.account_id)
        if account is None or account.currency != currency or not is_everyday_spend(t, account):
            continue
        if t.id in inputs.bill_payment_ids:
            continue
        day = t.occurred_at.astimezone(tz).date()
        spend_by_day[day] = spend_by_day.get(day, 0) + spend_amount(t, inputs.my_shares)

    history_start = inputs.history_start or today
    measured = daily_spend(spend_by_day, today, history_start)
    rough = measured is None
    if measured is None:
        per_day = inputs.daily_spend_estimate_minor or 0
        cautious = per_day
    else:
        per_day = measured
        cautious = cautious_daily_spend(spend_by_day, today, history_start, measured) or measured

    unknown: list[dict[str, str]] = []
    other_currency: list[dict[str, str]] = []
    # Bills paid from savings or another non-cash account never touch the cash line (SPEC §7.4).
    off_line: list[dict[str, str]] = []
    line_accounts = {a.id for a in cash}
    known_accounts = {a.id for a in inputs.accounts}
    bill_items, income_items = [], []
    names: dict[str, BillRow | IncomeRow] = {}
    for b in inputs.bills:
        names[b.id] = b
        if b.currency != currency:
            other_currency.append({"kind": "bill", "id": b.id, "name": b.name})
            continue
        if b.account_id in known_accounts and b.account_id not in line_accounts:
            off_line.append(
                {"kind": "bill", "id": b.id, "name": b.name, "account_id": b.account_id}
            )
            continue
        try:
            rule = parse_rule(b.repeat_rule)
        except ScheduleError:
            rule = None  # an unreadable rule still counts its next due date
        bill_items.append(BillItem(b.id, b.amount_minor, b.next_due_on, rule, b.paid_dates))
    for i in inputs.incomes:
        names[i.id] = i
        if i.currency != currency:
            other_currency.append({"kind": "income", "id": i.id, "name": i.name})
            continue
        try:
            rule = parse_rule(i.repeat_rule)
        except ScheduleError:
            rule = None
        income_items.append(
            IncomeItem(i.id, i.amount_minor, i.pattern, i.next_on, rule, i.confirmed)
        )

    plan = build_plan(today, bill_items, income_items, days)
    for ref in sorted(plan.unknown_amounts):
        row = names[ref]
        unknown.append(
            {"kind": "bill" if isinstance(row, BillRow) else "income", "id": ref, "name": row.name}
        )

    buffer = inputs.buffer_minor
    if extra is None:
        f = forecast(cash_balance, plan.bills, plan.incomes, per_day, cautious, buffer, days)
        after = None
    else:
        amount, on = extra
        f, after = what_if(
            cash_balance,
            plan.bills,
            plan.incomes,
            per_day,
            cautious,
            buffer,
            amount,
            (on - today).days,
            days,
        )

    def departures(fc: Forecast) -> list[dict[str, Any]]:
        out = []
        for bill in sorted(plan.bills, key=lambda x: (x.day, x.ref)):
            bill_id = bill.ref.split("@")[0]
            row = names[bill_id]
            if not isinstance(row, BillRow):
                continue
            # The real due date (an overdue bill sits on day 1, but was due earlier).
            parts = bill.ref.split("@")
            due_on = row.next_due_on if parts[1] == "overdue" else date.fromisoformat(parts[1])
            out.append(
                {
                    "day": bill.day,
                    "date": (today + timedelta(days=bill.day)).isoformat(),
                    "due_on": due_on.isoformat(),
                    "bill_id": bill_id,
                    "name": row.name,
                    "type": row.type,
                    "amount_minor": bill.amount_minor,
                    "estimate": row.amount_is_estimate,
                    "overdue": bill.ref.endswith("@overdue"),
                    "status": fc.bill_status[bill.ref].value,
                }
            )
        return out

    def summary(fc: Forecast) -> dict[str, Any]:
        return {
            "status": fc.status.value,
            "expected": list(fc.expected),
            "cautious": list(fc.cautious),
            "low": {
                "day": fc.low_day,
                "date": (today + timedelta(days=fc.low_day)).isoformat(),
                "amount_minor": fc.low_amount,
            },
            "amount_to_keep_buffer_minor": amount_to_keep_buffer(fc, buffer),
            # The first day each line dips, for messages like "below $0 around ..." (not the low).
            "first_below": {
                "zero": _when(first_day_below(fc.expected, 0)),
                "buffer": _when(first_day_below(fc.expected, buffer)),
                "cautious_zero": _when(first_day_below(fc.cautious, 0)),
            },
            "departures": departures(fc),
        }

    def _when(day: int | None) -> dict[str, Any] | None:
        if day is None:
            return None
        return {"day": day, "date": (today + timedelta(days=day)).isoformat()}

    result: dict[str, Any] = {
        "today": today.isoformat(),
        "days": days,
        "currency": currency,
        "balance_minor": cash_balance,
        "balance_updated_at": updated_at.isoformat() if updated_at else None,
        # The user's own calendar date for "updated N days ago" (never the UTC date).
        "balance_updated_on": updated_at.astimezone(tz).date().isoformat() if updated_at else None,
        "has_accounts": bool(cash),
        "daily_spend_minor": per_day,
        "cautious_daily_spend_minor": cautious,
        "rough": rough,
        "buffer_minor": buffer,
        **summary(f),
        "arrivals": [
            {
                "day": inc.day,
                "date": (today + timedelta(days=inc.day)).isoformat(),
                "income_id": inc.ref.split("@")[0],
                "name": names[inc.ref.split("@")[0]].name,
                "amount_minor": inc.amount_minor,
                "reliable": inc.reliable,
            }
            for inc in sorted(plan.incomes, key=lambda x: (x.day, x.ref))
        ],
        "unknown_amounts": unknown,
        "other_currency": other_currency,
        "paid_from_other_accounts": off_line,
        "excluded_accounts": excluded,
    }
    if after is not None:
        result["what_if"] = {"amount_minor": extra[0] if extra else 0, **summary(after)}
    return result


# ---- Loading (runs as the user: row-level security filters everything) ------------------------


def load_inputs(db: Session, now: datetime, since: datetime | None = None) -> RunwayInputs:
    """`since`: load transactions from at least this far back (the Coach's 90-day spending and
    the risk checks need more than the Runway's own lookback)."""
    row = (
        db.execute(
            text(
                "select time_zone, home_currency, buffer_minor, daily_spend_estimate_minor"
                " from public.profiles"
            )
        )
        .mappings()
        .one_or_none()
    )
    profile: dict[str, Any] = (
        dict(row)
        if row is not None
        else {
            "time_zone": None,
            "home_currency": None,
            "buffer_minor": 0,
            "daily_spend_estimate_minor": None,
        }
    )

    accounts = [
        AccountRow(
            str(r["id"]),
            r["name"],
            r["type"],
            r["currency"],
            r["statement_balance_minor"],
            r["planned_payment_minor"],
        )
        for r in db.execute(
            text(
                "select id, name, type, currency, statement_balance_minor, planned_payment_minor"
                " from public.accounts where archived_at is null order by created_at"
            )
        ).mappings()
    ]
    snapshots = [
        Snapshot(str(r["account_id"]), r["amount_minor"], r["currency"], r["as_of"])
        for r in db.execute(
            text(
                "select distinct on (account_id) account_id, amount_minor, currency, as_of"
                " from public.balance_snapshots order by account_id, as_of desc"
            )
        ).mappings()
    ]
    oldest_snapshot = min((s.as_of for s in snapshots), default=now)
    since = min(oldest_snapshot, now - HISTORY_LOOKBACK, since or now)
    transactions = [
        Txn(
            str(r["id"]),
            str(r["account_id"]),
            r["amount_minor"],
            r["currency"],
            r["kind"],
            r["occurred_at"],
            r["status"],
            str(r["transfer_group_id"]) if r["transfer_group_id"] else None,
            str(r["expense_id"]) if r["expense_id"] else None,
            r["excluded_from_spend"],
        )
        for r in db.execute(
            text(
                "select id, account_id, amount_minor, currency, kind, occurred_at, status,"
                " transfer_group_id, expense_id, excluded_from_spend from public.transactions"
                " where occurred_at >= :since"
            ),
            {"since": since},
        ).mappings()
    ]
    first = db.execute(
        text(
            # Spending history starts with the first purchase or refund. A balance snapshot (from
            # onboarding or a correction) is not spending history (DECISIONS D-016).
            "select min(t.occurred_at) from public.transactions t"
            " where t.kind in ('purchase', 'refund') and not t.excluded_from_spend"
            # A recorded bill payment is not everyday spending, so it can't start history either.
            " and not exists (select 1 from public.bill_occurrences o"
            " where o.paid_transaction_id = t.id)"
        )
    ).scalar_one_or_none()
    tz = _zone(profile["time_zone"])
    history_start = first.astimezone(tz).date() if first else None

    # For each of the user's purchases linked to a shared expense they paid, their share of it (0
    # if they paid for others only). Only a live expense in the purchase's own currency, with the
    # matching sign and the user still the payer, counts this way; anything else counts in full
    # (D-018).
    my_shares = {
        str(r["expense_id"]): r["share"]
        for r in db.execute(
            text(
                "select t.expense_id, coalesce(s.amount_minor, 0) as share"
                " from public.transactions t"
                " join public.expenses e on e.id = t.expense_id and e.deleted_at is null"
                " and e.currency = t.currency"
                " and ((t.kind = 'purchase' and e.total_minor > 0)"
                " or (t.kind = 'refund' and e.total_minor < 0))"
                " left join public.group_members m"
                " on m.group_id = e.group_id and m.user_id = (select auth.uid())"
                " left join public.expense_shares s on s.expense_id = e.id and s.member_id = m.id"
                # Only while the user is still the one who paid; otherwise it counts in full.
                " where t.expense_id is not null and e.payer_member_id = m.id"
            )
        ).mappings()
    }
    paid: dict[str, set[date]] = {}
    bill_payment_ids: set[str] = set()
    for r in db.execute(
        text(
            "select bill_id, due_on, paid_transaction_id from public.bill_occurrences"
            " where status in ('paid', 'skipped')"
        )
    ).mappings():
        paid.setdefault(str(r["bill_id"]), set()).add(r["due_on"])
        if r["paid_transaction_id"]:
            bill_payment_ids.add(str(r["paid_transaction_id"]))
    bills = [
        BillRow(
            str(r["id"]),
            r["name"],
            r["type"],
            r["amount_minor"],
            r["amount_is_estimate"],
            r["currency"],
            r["next_due_on"],
            r["repeat_rule"],
            frozenset(paid.get(str(r["id"]), set())),
            str(r["account_id"]) if r["account_id"] else None,
            bool(r["autopay"]),
        )
        for r in db.execute(
            text(
                "select id, name, type, amount_minor, amount_is_estimate, currency, next_due_on,"
                " repeat_rule, account_id, autopay from public.bills where archived_at is null"
            )
        ).mappings()
    ]
    incomes = [
        IncomeRow(
            str(r["id"]),
            r["name"],
            r["amount_minor"],
            r["currency"],
            r["pattern"],
            r["next_on"],
            r["repeat_rule"],
            r["confirmed"],
        )
        for r in db.execute(
            text(
                "select id, name, amount_minor, currency, pattern, next_on, repeat_rule, confirmed"
                " from public.incomes where archived_at is null"
            )
        ).mappings()
    ]
    return RunwayInputs(
        now=now,
        time_zone=profile["time_zone"],
        home_currency=profile["home_currency"],
        buffer_minor=profile["buffer_minor"],
        daily_spend_estimate_minor=profile["daily_spend_estimate_minor"],
        accounts=accounts,
        snapshots=snapshots,
        transactions=transactions,
        my_shares=my_shares,
        bills=bills,
        incomes=incomes,
        history_start=history_start,
        bill_payment_ids=frozenset(bill_payment_ids),
    )
