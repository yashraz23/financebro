"""Night Watch, the hourly job (SPEC §3 Lane 3, §7.3; DECISIONS D-020).

For each user whose local time is 8:00 or later and whose day hasn't been done:
1. Take the day's lease (one process per user per day; a crashed run is retried after it ends).
2. As the user (row-level security, exactly like a request): post due repeating shared bills for
   their groups, then read what the Runway needs.
3. Decide the notices (rules.py, all code), phrase the low-balance one with the writer when it's
   set up, with no database transaction open during the call.
4. Save new notices (a unique key per notice: running twice adds nothing) and the low-balance
   state, as the night_watch role.
5. Deliver: in-app always; push to the user's devices (outside quiet hours, at most 2 a day,
   claimed before sending so nothing is pushed twice) and one email digest when turned on.
6. Mark the day done.
A user who is done for the day is still checked for pushes that waited for quiet hours to end.

Nothing about a user is logged: a failing step logs its name and the error's class only.
"""

import hashlib
import json
import logging
import time as clock
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from datetime import time as dtime
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from core.auth import Claims
from core.brand import brand
from core.config import get_settings
from core.crypto import CryptoUnavailable, DecryptFailed, decrypt
from core.db import get_engine, user_session
from core.llm import OpenRouter
from money.ledger import balance
from pipelines.calendar import google
from pipelines.calendar.ics import Event, IcsError, read_events
from pipelines.calendar.spotter import OpenRouterSpotter, Spotter
from pipelines.calendar.suggest import suggest
from pipelines.night_watch import repeat_charges, rules
from pipelines.night_watch import text as T
from pipelines.night_watch.email import Notice, Sender, compose, sender_for
from pipelines.night_watch.push import Pusher, Subscription, pusher_for
from pipelines.night_watch.writer import OpenRouterWriter, Phrased, Writer
from services import splits
from services.runway import _zone, build_runway, load_inputs

log = logging.getLogger("night_watch")

START_HOUR = 8
DEADLINE_SECONDS = 600  # stop between users after 10 minutes; the next call carries on
LEASE_MINUTES = 15
CASH_TYPES = ("checking", "cash")
PUSH_TAG = "night-watch"


@dataclass
class Deps:
    pusher: Pusher | None = None
    sender: Sender | None = None
    writer: Writer | None = None
    spotter: Spotter | None = None  # None: the word list decides (no model call)
    fetch: Callable[[google.Address], google.Fetched] = google.fetch


@dataclass
class Report:
    users_seen: int = 0
    users_run: int = 0
    alerts_created: int = 0
    pushes_sent: int = 0
    emails_sent: int = 0
    errors: dict[str, int] = field(default_factory=dict)

    def failed(self, step: str, exc: BaseException) -> None:
        name = f"{step}:{type(exc).__name__}"
        self.errors[name] = self.errors.get(name, 0) + 1
        log.warning("night watch step failed: %s", name)  # never the message: it can hold data


@dataclass(frozen=True)
class Candidate:
    user_id: UUID
    time_zone: str | None
    quiet_start: dtime | None
    quiet_end: dtime | None
    is_demo: bool


def default_deps() -> Deps:

    s = get_settings()
    writer = (
        OpenRouterWriter(OpenRouter(s.openrouter_api_key_strict))
        if s.night_watch_writer == "auto" and s.openrouter_api_key_strict
        else None
    )
    spotter = (
        OpenRouterSpotter(OpenRouter(s.openrouter_api_key_strict))
        if s.openrouter_api_key_strict and not (s.reader_mode == "fake" and s.database_is_local)
        else None
    )
    return Deps(pusher=pusher_for(), sender=sender_for(), writer=writer, spotter=spotter)


def job_claims(user_id: UUID) -> Claims:
    """The claims a request by this user would carry, for row-level security. Only `sub` and
    `role` are read by any policy (checked by a test)."""
    return Claims(user_id=user_id, email=None, raw={"sub": str(user_id), "role": "authenticated"})


def in_quiet_hours(now_local: datetime, start: dtime | None, end: dtime | None) -> bool:
    if start is None or end is None or start == end:
        return False
    t = now_local.time()
    return start <= t < end if start < end else (t >= start or t < end)


def candidates(engine: Engine) -> list[Candidate]:
    with engine.connect() as conn:
        rows = conn.execute(text("select * from public.night_watch_candidates()")).mappings().all()
    return [
        Candidate(r["user_id"], r["time_zone"], r["quiet_start"], r["quiet_end"], r["is_demo"])
        for r in rows
    ]


def run(
    deps: Deps,
    now: datetime | None = None,
    engine: Engine | None = None,
    only: Callable[[UUID], bool] | None = None,
) -> Report:
    engine = engine or get_engine()
    now = now or datetime.now(UTC)
    report = Report()
    started = clock.monotonic()
    for c in candidates(engine):
        if only is not None and not only(c.user_id):
            continue
        if clock.monotonic() - started > DEADLINE_SECONDS:
            break
        report.users_seen += 1
        local = now.astimezone(_zone(c.time_zone))
        if local.hour < START_HOUR:
            continue
        try:
            run_user(c, local, now, deps, engine, report)
        except Exception as exc:  # one user's failure never stops the others
            report.failed("user", exc)
    return report


def _session(engine: Engine, user_id: UUID) -> Any:
    return user_session(job_claims(user_id), engine)


def _as_user(db: Session, user_id: UUID) -> None:
    who = db.execute(text("select auth.uid(), current_user")).one()
    if (str(who[0]), who[1]) != (str(user_id), "authenticated"):
        raise RuntimeError("session is not the intended user")


def run_user(
    c: Candidate, local: datetime, now: datetime, deps: Deps, engine: Engine, report: Report
) -> None:
    today = local.date()
    with _session(engine, c.user_id) as db:
        _as_user(db, c.user_id)
        db.execute(text("set local role night_watch"))
        leased = db.execute(
            text(
                "insert into public.night_watch_runs (local_date, lease_until)"
                " values (:d, now() + make_interval(mins => :m))"
                " on conflict (user_id, local_date) do update"
                " set started_at = now(), lease_until = now() + make_interval(mins => :m)"
                " where night_watch_runs.finished_at is null"
                " and night_watch_runs.lease_until < now()"
                " returning id"
            ),
            {"d": today, "m": LEASE_MINUTES},
        ).first()
    if leased is not None:
        report.users_run += 1
        find_bills(c, today, deps, engine, report)
        report.alerts_created += make_alerts(c, now, today, deps, engine, report)
    deliver(c, local, today, deps, engine, report)
    if leased is not None:
        with _session(engine, c.user_id) as db:
            db.execute(text("set local role night_watch"))
            db.execute(
                text(
                    "update public.night_watch_runs set finished_at = now()"
                    " where local_date = :d and finished_at is null"
                ),
                {"d": today},
            )


def find_bills(c: Candidate, today: date, deps: Deps, engine: Engine, report: Report) -> None:
    """Step 1 (SPEC §7.3): repeat charges, then the Google calendar (at most once a day), both as
    suggested bills. Each part fails on its own; nothing from the calendar is logged."""
    due: Any = None
    try:
        with _session(engine, c.user_id) as db:
            _as_user(db, c.user_id)
            repeat_charges.propose(db, today)  # as the user: suggestions are their proposals
    except Exception as exc:
        report.failed("repeats", exc)
    try:
        with _session(engine, c.user_id) as db:
            _as_user(db, c.user_id)
            db.execute(text("set local role night_watch"))
            due = (
                db.execute(
                    text(
                        "select id, url_enc, last_attempt_on from public.calendar_sources"
                        " where kind = 'google'"
                    )
                )
                .mappings()
                .first()
            )
            if due is not None and due["last_attempt_on"] == today:
                due = None
            if due is not None:  # marked first: a calendar that breaks the job is tried tomorrow
                db.execute(
                    text("update public.calendar_sources set last_attempt_on = :d where id = :i"),
                    {"d": today, "i": due["id"]},
                )
    except Exception as exc:
        report.failed("calendar", exc)
    if due is None:
        return
    try:
        error: str | None = None
        events: list[Event] = []
        address: google.Address | None = None
        try:
            url = decrypt(due["url_enc"], f"calendar_sources.url_enc.{c.user_id}")
            address = google.parse_address(url)
        except (DecryptFailed, CryptoUnavailable):
            error = "reconnect"
        if address is None:
            error = error or "reconnect"
        else:
            fetched = deps.fetch(address)
            error = fetched.error
            if fetched.body is not None:
                try:
                    events = read_events(fetched.body, today, google.MAX_BYTES)
                except IcsError as bad:
                    error = bad.code
                except Exception:
                    error = "ics_unreadable"  # shown to the person; nothing from the file logged
        with _session(engine, c.user_id) as db:
            _as_user(db, c.user_id)
            if events and address is not None:  # as the user: suggestions are their proposals
                home = db.execute(text("select home_currency from public.profiles")).scalar_one()
                spotter = None if c.is_demo else deps.spotter
                suggest(db, events, address.calendar_id, spotter, home)
            db.execute(text("set local role night_watch"))
            db.execute(
                text(
                    "update public.calendar_sources set last_error_code = cast(:e as text),"
                    " last_fetched_at = case when cast(:e as text) is null then now()"
                    " else last_fetched_at end"
                    " where id = :i"
                ),
                {"e": error, "i": due["id"]},
            )
    except Exception as exc:
        report.failed("calendar", exc)


@dataclass(frozen=True)
class _Read:
    runway: dict[str, Any]
    bills: list[rules.BillFacts]
    state: rules.AlertState
    savings: int | None


def _read(db: Session, now: datetime) -> _Read:
    inputs = load_inputs(db, now)
    runway = build_runway(inputs)  # never with a what-if
    names = {a.id: a for a in inputs.accounts}
    bills = [
        rules.BillFacts(
            id=b.id,
            name=b.name,
            amount_minor=b.amount_minor,
            currency=b.currency,
            next_due_on=b.next_due_on,
            rule=b.repeat_rule,
            paid_dates=b.paid_dates,
            autopay=b.autopay,
            paid_from=(
                names[b.account_id].name
                if b.account_id in names and names[b.account_id].type not in CASH_TYPES
                else None
            ),
        )
        for b in inputs.bills
    ]
    snapshots = {s.account_id: s for s in inputs.snapshots}
    savings_accounts = [
        a
        for a in inputs.accounts
        if a.type == "savings" and a.currency == runway["currency"] and a.id in snapshots
    ]
    savings = (
        sum(balance(snapshots[a.id], inputs.transactions) for a in savings_accounts)
        if savings_accounts
        else None
    )
    db.execute(text("set local role night_watch"))
    row = db.execute(
        text("select low_rank, low_since, clear_runs from public.alert_state")
    ).one_or_none()
    state = rules.AlertState(row[0], row[1], row[2]) if row else rules.AlertState()
    return _Read(runway, bills, state, savings)


def make_alerts(
    c: Candidate, now: datetime, today: date, deps: Deps, engine: Engine, report: Report
) -> int:
    with _session(engine, c.user_id) as db:
        try:
            _post_group_repeats(db, today)
        except Exception as exc:
            report.failed("repeats", exc)
        read = _read(db, now)
    decision = rules.decide(today, read.runway, read.bills, read.state, read.savings)
    alerts = [_phrase(a, c, deps, engine, report) for a in decision.alerts]
    created = 0
    with _session(engine, c.user_id) as db:
        db.execute(text("set local role night_watch"))
        for a in alerts:
            created += db.execute(
                text(
                    "insert into public.alerts (local_date, type, key, severity, status, title,"
                    " body, short_text, short_text_full, data, bill_id)"
                    " values (:d, :type, :key, :sev, :status, :title, :body, :short, :full,"
                    " cast(:data as jsonb), :bill) on conflict (user_id, key) do nothing"
                ),
                {
                    "d": today,
                    "type": a.type,
                    "key": a.key,
                    "sev": a.severity,
                    "status": a.status,
                    "title": a.title[:120],
                    "body": a.body[:600],
                    "short": a.short_text[:160],
                    "full": a.short_text_full[:160],
                    "data": _json(a.data),
                    "bill": a.bill_id,
                },
            ).rowcount
        s = decision.state
        db.execute(
            text(
                "insert into public.alert_state (low_rank, low_since, clear_runs)"
                " values (:r, :s, :c) on conflict (user_id) do update"
                " set low_rank = :r, low_since = :s, clear_runs = :c, updated_at = now()"
            ),
            {"r": s.low_rank, "s": s.low_since, "c": s.clear_runs},
        )
    return created


def _post_group_repeats(db: Session, today: date) -> None:
    for (gid,) in db.execute(
        text(
            "select g.id from public.groups g join public.group_members m"
            " on m.group_id = g.id and m.user_id = (select auth.uid())"
        )
    ).all():
        splits.post_due_repeats(db, gid, today)


def _phrase(
    alert: rules.NewAlert, c: Candidate, deps: Deps, engine: Engine, report: Report
) -> rules.NewAlert:
    """The writer rewords a low-balance notice when it's set up and the app cap allows; any
    doubt keeps the template (writer.py)."""
    if deps.writer is None or c.is_demo or alert.type != "low_balance":
        return alert
    slots = alert.data.get("slots", {})
    variant = alert.data.get("variant", "")
    try:
        with _session(engine, c.user_id) as db:
            spent = db.execute(text("select public.llm_spend_this_month()")).scalar_one()
        if spent >= get_settings().llm_monthly_cap_micro_usd * 9 // 10:
            return alert
        phrased, usage = deps.writer.phrase(variant, slots)
        if usage is not None:
            with _session(engine, c.user_id) as db:
                db.execute(
                    text(
                        "insert into public.llm_usage (role, model, provider, input_tokens,"
                        " output_tokens, cost_micro_usd, ok)"
                        " values ('writer', :m, :p, :i, :o, :c, :ok)"
                    ),
                    {
                        "m": usage.model,
                        "p": usage.provider,
                        "i": min(usage.input_tokens, 10_000_000),
                        "o": min(usage.output_tokens, 10_000_000),
                        "c": min(usage.cost_micro_usd, 1_000_000),
                        "ok": phrased is not None,
                    },
                )
    except Exception as exc:
        report.failed("writer", exc)
        return alert
    if phrased is None:
        return alert
    return merge_phrased(alert, phrased)


def merge_phrased(alert: rules.NewAlert, phrased: Phrased) -> rules.NewAlert:
    """The writer's words, then the template's caveats ("rough guess", "balance from ...")
    word for word: the writer is never asked to carry them."""
    caveats = alert.data.get("caveats") or ""
    body = f"{phrased.body} {caveats}".strip()
    return rules.NewAlert(**{**alert.__dict__, "title": phrased.title, "body": body})


def _json(value: Any) -> str:
    return json.dumps(value, default=str)


# ---- Delivery ------------------------------------------------------------------------------------


def deliver(
    c: Candidate, local: datetime, today: date, deps: Deps, engine: Engine, report: Report
) -> None:
    try:
        report.pushes_sent += push_pending(c, local, today, deps, engine)
    except Exception as exc:
        report.failed("push", exc)
    try:
        report.emails_sent += email_pending(c, today, deps, engine)
    except Exception as exc:
        report.failed("email", exc)


def _settings(db: Session) -> dict[str, Any]:
    row = (
        db.execute(
            text(
                "select notify_push, notify_email, notify_show_amounts, is_demo"
                " from public.profiles"
            )
        )
        .mappings()
        .one()
    )
    return dict(row)


def push_pending(c: Candidate, local: datetime, today: date, deps: Deps, engine: Engine) -> int:
    """At most one push per call: the most urgent of today's unpushed notices, with a count of
    the rest. Claimed first, so a push is sent at most once."""

    with _session(engine, c.user_id) as db:
        db.execute(text("set local role night_watch"))
        # Older days' notices are never pushed late.
        db.execute(
            text(
                "update public.alerts set push_skipped_at = now() where push_claimed_at is null"
                " and push_skipped_at is null and local_date < :d"
            ),
            {"d": today},
        )
        prefs = _settings(db)
        if (
            deps.pusher is None
            or c.is_demo
            or not prefs["notify_push"]
            or in_quiet_hours(local, c.quiet_start, c.quiet_end)
        ):
            return 0
        pending = (
            db.execute(
                text(
                    "select id, severity, short_text, short_text_full from public.alerts"
                    " where push_claimed_at is null and push_skipped_at is null and local_date = :d"
                    " and type <> 'test' order by case severity when 'urgent' then 0"
                    " when 'warning' then 1 else 2 end, created_at for update skip locked"
                ),
                {"d": today},
            )
            .mappings()
            .all()
        )
        subs = (
            db.execute(
                text("select id, user_id, endpoint_enc, keys_enc from public.push_subscriptions")
            )
            .mappings()
            .all()
        )
        if not pending or not subs:
            return 0
        ids = [p["id"] for p in pending]
        allowed = db.execute(
            text(
                "insert into public.push_days (local_date, sent) values (:d, 1)"
                " on conflict (user_id, local_date) do update set sent = push_days.sent + 1"
                " where push_days.sent < 2 returning sent"
            ),
            {"d": today},
        ).first()
        column = "push_claimed_at" if allowed else "push_skipped_at"
        db.execute(
            text(f"update public.alerts set {column} = now() where id = any(:ids)"),  # noqa: S608
            {"ids": ids},
        )
        if not allowed:
            return 0  # 2 pushes already today: these stay in the app only
    first = pending[0]
    line = first["short_text_full"] if prefs["notify_show_amounts"] else first["short_text"]
    if len(pending) > 1:
        more = len(pending) - 1
        line = T.SHORT_SUMMARY.format(first=line, more=more, s="s" if more > 1 else "")
    payload = {"title": brand.name, "body": line[:300], "tag": PUSH_TAG}
    topic = f"nw{today:%Y%m%d}"
    results: dict[str, str] = {}
    for s in subs:
        place = f"push_subscriptions.%s.{s['user_id']}"
        try:
            endpoint = decrypt(s["endpoint_enc"], place % "endpoint_enc")
            p256dh, auth = decrypt(s["keys_enc"], place % "keys_enc").split(" ", 1)
        except (DecryptFailed, ValueError):
            results[str(s["id"])] = "gone"
            continue
        results[str(s["id"])] = deps.pusher.send(
            Subscription(str(s["id"]), endpoint, p256dh, auth), payload, topic
        )
    delivered = any(r == "ok" for r in results.values())
    all_retry = bool(results) and all(r == "retry" for r in results.values())
    with _session(engine, c.user_id) as db:
        db.execute(text("set local role night_watch"))
        for sub_id, result in results.items():
            if result == "ok":
                db.execute(
                    text(
                        "update public.push_subscriptions set last_ok_at = now(), failures = 0"
                        " where id = :i"
                    ),
                    {"i": sub_id},
                )
            elif result == "gone":
                db.execute(
                    text("delete from public.push_subscriptions where id = :i"), {"i": sub_id}
                )
            elif result == "failed":
                db.execute(
                    text(
                        "update public.push_subscriptions set failures = failures + 1 where id = :i"
                    ),
                    {"i": sub_id},
                )
                db.execute(
                    text("delete from public.push_subscriptions where id = :i and failures >= 5"),
                    {"i": sub_id},
                )
        if delivered:
            db.execute(
                text("update public.alerts set push_sent_at = now() where id = any(:ids)"),
                {"ids": ids},
            )
        elif all_retry:
            # The push service didn't take it: try again next hour (it was never accepted).
            db.execute(
                text("update public.alerts set push_claimed_at = null where id = any(:ids)"),
                {"ids": ids},
            )
            db.execute(
                text(
                    "update public.push_days set sent = greatest(sent - 1, 0) where local_date = :d"
                ),
                {"d": today},
            )
    return 1 if delivered else 0


def email_pending(c: Candidate, today: date, deps: Deps, engine: Engine) -> int:
    with _session(engine, c.user_id) as db:
        db.execute(text("set local role night_watch"))
        prefs = _settings(db)
        if deps.sender is None or c.is_demo or not prefs["notify_email"]:
            return 0
        to = db.execute(text("select public.notification_email()")).scalar_one_or_none()
        if not to:
            return 0
        claimed = (
            db.execute(
                text(
                    "update public.alerts set email_claimed_at = now()"
                    " where email_claimed_at is null and local_date = :d and type <> 'test'"
                    " returning id, title, body, created_at"
                ),
                {"d": today},
            )
            .mappings()
            .all()
        )
    if not claimed:
        return 0
    notices = [
        Notice(r["title"], r["body"]) for r in sorted(claimed, key=lambda r: r["created_at"])
    ]
    ids = [r["id"] for r in claimed]
    key = hashlib.sha256(
        f"{c.user_id}:{today.isoformat()}:{','.join(sorted(str(i) for i in ids))}".encode()
    ).hexdigest()
    result = deps.sender.send(compose(to, notices, f"nw-{key}"))
    if result == "failed":
        return 0  # may have gone out: stays claimed, never sent twice
    with _session(engine, c.user_id) as db:
        db.execute(text("set local role night_watch"))
        column = "email_sent_at" if result == "ok" else "email_claimed_at"
        value = "now()" if result == "ok" else "null"
        db.execute(
            text(f"update public.alerts set {column} = {value} where id = any(:ids)"),  # noqa: S608
            {"ids": ids},
        )
    return 1 if result == "ok" else 0
