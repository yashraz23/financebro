"""Calendar events to bill suggestions, in the user's own session (SPEC §7.3; DECISIONS D-022).

Only events not looked at before go to the Spotter: calendar_seen keeps a keyed hash of each one
(never its text). Model calls are limited per person per month and stop near the app-wide cap; past
either, the word list decides, so suggestions keep coming without spending. A suggestion is a
proposal (Lane 3, 'night_watch'), keyed by the event so re-uploading the same file, or linking the
calendar again, never suggests it twice; confirming it adds the bill once (rule 3).
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session

from core.config import get_settings
from core.crypto import keyed_hash, keyed_hashes
from core.llm import Usage
from pipelines.calendar.ics import Event
from pipelines.calendar.spotter import BATCH, Candidate, KeywordSpotter, Spotter, candidates
from pipelines.inbox.dedupe import similar_merchant

MAX_PER_RUN = 200
SPOTTER_CALLS_PER_MONTH = 20  # batches of 25 events: 500 new events a month per person


@dataclass
class Outcome:
    events: int = 0  # upcoming events read
    checked: int = 0  # new events looked at now
    suggested: int = 0  # new suggestions


def _event_text(event: Event) -> str:
    return f"{event.uid}|{event.summary}|{event.start}|{event.rule_text}"


def fingerprint(event: Event) -> bytes:
    return keyed_hash(_event_text(event), "event-fp")


def dedupe_key(event: Event) -> str:
    return "cal:" + keyed_hash(event.uid or event.summary, "event-uid").hex()[:40]


def _all_keys(event: Event) -> list[str]:
    """The suggestion's key under every key in SECRETS_KEYS: a rotation never brings back a
    suggestion already handled."""
    return ["cal:" + h.hex()[:40] for h in keyed_hashes(event.uid or event.summary, "event-uid")]


def _calls_this_month(db: Session) -> int:
    return int(
        db.execute(
            text(
                "select count(*) from public.llm_usage where role = 'spotter'"
                " and created_at >= date_trunc('month', now() at time zone 'utc')"
                " at time zone 'utc'"
            )
        ).scalar_one()
    )


def _near_cap(db: Session) -> bool:
    spent = db.execute(text("select public.llm_spend_this_month()")).scalar_one()
    return bool(spent >= get_settings().llm_monthly_cap_micro_usd * 9 // 10)


def _record(db: Session, usage: Usage, ok: bool) -> None:
    db.execute(
        text(
            "insert into public.llm_usage (role, model, provider, input_tokens, output_tokens,"
            " cost_micro_usd, ok) values ('spotter', :m, :p, :i, :o, :c, :ok)"
        ),
        {
            "m": usage.model,
            "p": usage.provider,
            "i": min(usage.input_tokens, 10_000_000),
            "o": min(usage.output_tokens, 10_000_000),
            "c": min(usage.cost_micro_usd, 1_000_000),
            "ok": ok,
        },
    )


def suggest(
    db: Session,
    events: Sequence[Event],
    owner: str | None,
    spotter: Spotter | None,
    home_currency: str | None,
) -> Outcome:
    """Runs as the signed-in user (row-level security). Writes calendar_seen and proposals."""
    outcome = Outcome(events=len(events))
    bills = [
        r[0] for r in db.execute(text("select name from public.bills where archived_at is null"))
    ]
    found = [
        c
        for c in candidates(events, owner, home_currency)
        if not any(similar_merchant(c.name, b) for b in bills)  # already a bill: no duplicate
    ]
    prints = {c.ref: keyed_hashes(_event_text(c.event), "event-fp") for c in found}
    seen = {
        bytes(r[0])
        for r in db.execute(
            text("select fingerprint from public.calendar_seen where fingerprint = any(:f)"),
            {"f": [h for hs in prints.values() for h in hs]},
        )
    }
    fresh = [c for c in found if not seen.intersection(prints[c.ref])][:MAX_PER_RUN]
    calls = _calls_this_month(db)
    for start in range(0, len(fresh), BATCH):
        batch = [replace(c, ref=i) for i, c in enumerate(fresh[start : start + BATCH])]
        use: Spotter = KeywordSpotter()
        if spotter is not None and calls < SPOTTER_CALLS_PER_MONTH and not _near_cap(db):
            use = spotter
        verdicts, usage = use.classify(batch)
        if usage is not None:
            calls += 1
            _record(db, usage, verdicts is not None)
        if verdicts is None:  # the model failed: the word list decides this batch
            verdicts, _ = KeywordSpotter().classify(batch)
            assert verdicts is not None
        for c in batch:
            db.execute(
                text(
                    "insert into public.calendar_seen (fingerprint) values (:f)"
                    " on conflict do nothing"
                ),
                {"f": fingerprint(c.event)},
            )
            outcome.checked += 1
            verdict = verdicts.get(c.ref)
            if verdict is not None and verdict.is_bill:
                outcome.suggested += _propose(db, c, verdict.type)
    return outcome


def _propose(db: Session, c: Candidate, bill_type: str) -> int:
    payload = {
        "name": c.name,
        "amount_minor": c.amount_minor,
        "currency": c.currency,
        "due_on": c.event.next_on.isoformat(),
        "anchor_on": c.event.start.isoformat(),  # the schedule's own day (a 31st stays a 31st)
        "repeat": c.event.repeat,
        "type": bill_type,
        "source": "calendar",
    }
    handled = db.execute(
        text(
            "select 1 from public.proposals where source_lane = 'night_watch'"
            " and dedupe_key = any(:k) limit 1"
        ),
        {"k": _all_keys(c.event)},
    ).first()
    if handled:
        return 0
    inserted = db.execute(
        text(
            "insert into public.proposals (kind, payload, reason, source_lane, dedupe_key)"
            " values ('add_bill', cast(:p as jsonb), 'calendar', 'night_watch', :k)"
            " on conflict (user_id, source_lane, dedupe_key) do nothing returning id"
        ),
        {"p": json.dumps(payload), "k": dedupe_key(c.event)},
    ).first()
    return 1 if inserted else 0


def today_for(db: Session) -> date:
    from datetime import UTC, datetime

    from services.runway import _zone

    tz = db.execute(text("select time_zone from public.profiles")).scalar_one_or_none()
    return datetime.now(UTC).astimezone(_zone(tz)).date()
