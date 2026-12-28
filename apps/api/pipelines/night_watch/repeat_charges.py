"""Spotting repeat charges in the user's own spending (SPEC §7.3; DECISIONS D-022). Code only.

A merchant charged at least 3 times, about a month apart (25-35 days) or a week apart (6-8 days),
for amounts within 10% of the latest one, with the latest charge recent enough that it's still
going, becomes a suggested bill: "You pay Lark Streaming $16.99 every month". Only plain posted
purchases count: shared expenses (the Runway counts only the user's share), bill payments already
linked to a bill, transfers, holds and one-offs the user excluded are left out, so confirming one
never counts money twice (SPEC §6). A merchant that looks like an existing bill is skipped.
"""

import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import pairwise

from sqlalchemy import text
from sqlalchemy.orm import Session

from money.schedule import occurrences, parse_rule
from pipelines.inbox.dedupe import normalize_merchant, similar_merchant
from pipelines.inbox.interpret import clean_text
from services.bills import repeat_rule

LOOKBACK_DAYS = 120
MIN_CHARGES = 3
GAPS = {"monthly": (25, 35), "weekly": (6, 8)}
STALE_AFTER = {"monthly": 40, "weekly": 10}  # no charge for this long: probably cancelled


@dataclass(frozen=True)
class Charge:
    merchant: str
    amount_minor: int  # positive: what was paid
    currency: str
    on: date


@dataclass(frozen=True)
class Found:
    key: str  # normalized merchant
    name: str
    amount_minor: int
    currency: str
    repeat: str  # monthly | weekly
    next_on: date
    count: int
    anchor_on: date


def find(charges: Sequence[Charge], bill_names: Sequence[str], today: date) -> list[Found]:
    groups: dict[str, list[Charge]] = defaultdict(list)
    for c in charges:
        key = normalize_merchant(c.merchant)
        if key:
            groups[key].append(c)
    found: list[Found] = []
    for key, items in sorted(groups.items()):
        items.sort(key=lambda c: c.on)
        latest = items[-1]
        if len(items) < MIN_CHARGES or len({c.currency for c in items}) != 1:
            continue
        if any(similar_merchant(latest.merchant, b) for b in bill_names):
            continue
        recent = items[-6:]
        gaps = [(b.on - a.on).days for a, b in pairwise(recent)]
        for repeat, (lo, hi) in GAPS.items():
            if not all(lo <= g <= hi for g in gaps):
                continue
            if any(
                abs(c.amount_minor - latest.amount_minor) * 10 > latest.amount_minor for c in recent
            ):
                break
            if (today - latest.on).days > STALE_AFTER[repeat]:
                break
            rule = parse_rule(repeat_rule(repeat, latest.on))
            assert rule is not None
            after = max(today, latest.on + timedelta(days=1))  # never the day of a charge made
            ahead = occurrences(rule, after, after + timedelta(days=40))
            if not ahead:
                break
            found.append(
                Found(
                    key,
                    clean_text(latest.merchant, 60) or key,
                    latest.amount_minor,
                    latest.currency,
                    repeat,
                    ahead[0],
                    len(recent),
                    latest.on,
                )
            )
            break
    return found


def propose(db: Session, today: date) -> int:
    """In the user's own session. Returns how many new suggestions were made."""
    rows = db.execute(
        text(
            "select t.merchant, -t.amount_minor as paid, t.currency, t.occurred_at::date as on"
            " from public.transactions t"
            " where t.kind = 'purchase' and t.status = 'posted' and t.amount_minor < 0"
            " and t.expense_id is null and t.transfer_group_id is null"
            " and not t.excluded_from_spend and t.merchant is not null"
            " and t.occurred_at >= now() - make_interval(days => :d)"
            " and not exists (select 1 from public.bill_occurrences o"
            "   where o.paid_transaction_id = t.id)"
        ),
        {"d": LOOKBACK_DAYS},
    ).all()
    bills = [
        r[0] for r in db.execute(text("select name from public.bills where archived_at is null"))
    ]
    charges = [Charge(r.merchant, int(r.paid), r.currency, r.on) for r in rows]
    made = 0
    for f in find(charges, bills, today):
        payload = {
            "name": f.name,
            "amount_minor": f.amount_minor,
            "currency": f.currency,
            "due_on": f.next_on.isoformat(),
            "anchor_on": f.anchor_on.isoformat(),
            "repeat": f.repeat,
            "type": "subscription",
            "source": "repeat",
            "times_seen": f.count,
        }
        made += bool(
            db.execute(
                text(
                    "insert into public.proposals (kind, payload, reason, source_lane, dedupe_key)"
                    " values ('add_bill', cast(:p as jsonb), 'repeat', 'night_watch', :k)"
                    " on conflict (user_id, source_lane, dedupe_key) do nothing returning id"
                ),
                {"p": json.dumps(payload), "k": f"repeat:{f.key[:150]}:{f.repeat}"},
            ).first()
        )
    return made
