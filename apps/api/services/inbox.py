"""The screenshot Inbox (SPEC §7.1, §3 Lane 2, §4 cost guard). DECISIONS D-017.

Upload flow, in three steps so no database transaction is open while the model reads:
1. Transaction 1, holding a per-user lock: "already added" and in-flight checks, the rate limit,
   the monthly allowance, the app-wide cap, then the upload row (status 'reading') and its image.
2. The reader, with nothing open in the database.
3. Transaction 2: the usage row, the proposals, the upload's final status. A failed read deletes
   the image at once.

Confirming or discarding locks the upload row, so two taps on one screenshot run one at a time
and the last one to finish always deletes the image.
"""

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import text
from sqlalchemy.orm import Session

from core.auth import Claims
from core.config import get_settings
from core.db import user_session
from core.llm import Usage
from money.parse import parse_amount_text
from pipelines.inbox.dedupe import (
    LOOKBACK_DAYS,
    DueBill,
    Seen,
    find_bill,
    flags_for,
    similar_merchant,
)
from pipelines.inbox.image import CleanImage
from pipelines.inbox.interpret import (
    MONEY_OUT,
    PAYLOAD_VERSION,
    AccountRef,
    Context,
    interpret,
    signed,
)
from pipelines.inbox.reader import Reader, ReadOutcome
from services import splits
from services.bills import BillError, pay_bill

ACTIVE = ("reading", "ready")
SPLIT_BUDDY_DAYS = 120  # how far back Split Buddy looks for the same merchant in a group
_LOCK_SALT = 7_301  # namespaces the per-user advisory lock


class InboxError(Exception):
    """A refusal with a plain-words message and an HTTP status. Never carries user data."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _profile(db: Session) -> dict[str, Any]:
    row = (
        db.execute(text("select home_currency, time_zone from public.profiles"))
        .mappings()
        .one_or_none()
    )
    return dict(row) if row else {"home_currency": None, "time_zone": None}


def _accounts(db: Session) -> list[AccountRef]:
    rows = db.execute(
        text("select id, type, currency from public.accounts where archived_at is null")
    ).all()
    return [AccountRef(str(r.id), r.type, r.currency) for r in rows]


def _reads_this_month(db: Session) -> int:
    """Reads that cost something this calendar month (UTC), plus reads in flight right now."""
    return int(
        db.execute(
            text(
                "select (select count(*) from public.llm_usage where role = 'reader'"
                "  and created_at >= date_trunc('month', now() at time zone 'utc')"
                "  at time zone 'utc')"
                " + (select count(*) from public.uploads where status = 'reading')"
            )
        ).scalar_one()
    )


# ---- Upload ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Started:
    upload_id: str
    today: date
    context: Context


def upload(claims: Claims, image: CleanImage, reader: Reader | None, force: bool) -> dict[str, Any]:
    started = _start(claims, image, force)
    if isinstance(started, dict):
        return started  # already added, or already in the inbox
    if reader is None:
        outcome = ReadOutcome(None, None, "reader_unavailable", "")
    else:
        outcome = reader.read(image.jpeg, image.width, image.height, started.today)
    _finish(claims, started, outcome)
    return {"status": "read", "upload_id": started.upload_id}


def _start(claims: Claims, image: CleanImage, force: bool) -> Started | dict[str, Any]:
    s = get_settings()
    with user_session(claims) as db:
        db.execute(
            text("select pg_advisory_xact_lock(:salt, hashtext(:uid))"),
            {"salt": _LOCK_SALT, "uid": str(claims.user_id)},
        )
        same = (
            db.execute(
                text(
                    "select u.id, u.status, exists (select 1 from public.proposals p"
                    "  where p.upload_id = u.id and p.status = 'applied') as added"
                    " from public.uploads u where u.image_sha256 = :h"
                    " order by u.created_at desc"
                ),
                {"h": image.sha256},
            )
            .mappings()
            .all()
        )
        for row in same:
            if row["status"] in ACTIVE:
                return {"status": "in_inbox", "upload_id": str(row["id"])}
        if not force and any(row["added"] for row in same):
            return {"status": "already_added", "upload_id": str(same[0]["id"])}

        recent = db.execute(
            text(
                "select count(*) from public.uploads where created_at > now() - interval '1 minute'"
            )
        ).scalar_one()
        if recent >= s.uploads_per_minute:
            raise InboxError(
                429, "That's a lot of screenshots at once. Wait a minute and try again."
            )
        if _reads_this_month(db) >= s.screenshot_monthly_allowance:
            raise InboxError(
                429,
                f"You've used this month's {s.screenshot_monthly_allowance} screenshot reads. "
                "You can still add it by hand.",
            )
        if db.execute(text("select public.llm_spend_this_month()")).scalar_one() >= (
            s.llm_monthly_cap_micro_usd
        ):
            raise InboxError(
                503, "Screenshot reading is paused for everyone until next month. Add it by hand."
            )
        if (
            db.execute(text("select public.stored_image_bytes()")).scalar_one() + len(image.jpeg)
            > s.stored_image_cap_bytes
        ):
            raise InboxError(503, "Screenshot reading is busy. Try again in a few hours.")

        profile = _profile(db)
        today = datetime.now(UTC).astimezone(zone(profile["time_zone"])).date()
        upload_id = db.execute(
            text(
                "insert into public.uploads (image_sha256, width, height, byte_size)"
                " values (:h, :w, :ht, :n) returning id"
            ),
            {"h": image.sha256, "w": image.width, "ht": image.height, "n": len(image.jpeg)},
        ).scalar_one()
        db.execute(
            text("insert into public.upload_images (upload_id, bytes) values (:u, :b)"),
            {"u": upload_id, "b": image.jpeg},
        )
        context = Context(
            today=today, home_currency=profile["home_currency"], accounts=_accounts(db)
        )
    return Started(upload_id=str(upload_id), today=today, context=context)


def _record_usage(db: Session, usage: Usage, upload_id: str, ok: bool) -> None:
    db.execute(
        text(
            "insert into public.llm_usage (role, model, provider, input_tokens, output_tokens,"
            " cost_micro_usd, ok, upload_id)"
            " values ('reader', :m, :p, :i, :o, :c, :ok, :u)"
        ),
        {
            "m": usage.model,
            "p": usage.provider,
            # Clamped to the table's ceilings, so an outsized figure is recorded at the ceiling
            # instead of failing the insert and making the read free.
            "i": min(usage.input_tokens, 10_000_000),
            "o": min(usage.output_tokens, 10_000_000),
            "c": min(usage.cost_micro_usd, 1_000_000),
            "ok": ok,
            "u": upload_id,
        },
    )


def _finish(claims: Claims, started: Started, outcome: ReadOutcome) -> None:
    with user_session(claims) as db:
        if outcome.usage is not None:
            _record_usage(db, outcome.usage, started.upload_id, outcome.error is None)
        status = db.execute(
            text("select status from public.uploads where id = :u for update"),
            {"u": started.upload_id},
        ).scalar_one()
        if status != "reading":
            return  # the user discarded it (or the sweep failed it) while it was being read
        if outcome.error is not None or outcome.result is None:
            _close(db, started.upload_id, "failed", error_code=outcome.error or "reader_failed")
            return
        result = interpret(outcome.result, started.context)
        if not outcome.result.is_financial:
            _close(db, started.upload_id, "not_financial", model=outcome.model)
            return
        for index, payload in enumerate(result.drafts):
            db.execute(
                text(
                    "insert into public.proposals (kind, payload, payload_version, reason,"
                    " source_lane, dedupe_key, upload_id)"
                    " values ('add_transaction', cast(:p as jsonb), :v, 'From a screenshot',"
                    " 'inbox', :k, :u) on conflict (user_id, source_lane, dedupe_key) do nothing"
                ),
                {
                    "p": _json(payload),
                    "v": PAYLOAD_VERSION,
                    "k": f"upload:{started.upload_id}:{index}",
                    "u": started.upload_id,
                },
            )
        status = "ready" if result.drafts else "done"
        db.execute(
            text(
                "update public.uploads set status = :s, reader_model = :m, dropped = :d,"
                " declined_count = :dc, request_count = :rc where id = :u"
            ),
            {
                "s": status,
                "m": outcome.model[:100],
                "d": result.dropped,
                "dc": result.declined,
                "rc": result.requests,
                "u": started.upload_id,
            },
        )
        if status == "done":
            _delete_image(db, started.upload_id)


def _close(
    db: Session, upload_id: str, status: str, error_code: str | None = None, model: str = ""
) -> None:
    db.execute(
        text(
            "update public.uploads set status = :s, error_code = :e,"
            " reader_model = nullif(:m, '') where id = :u"
        ),
        {"s": status, "e": error_code, "m": model[:100], "u": upload_id},
    )
    _delete_image(db, upload_id)


def _delete_image(db: Session, upload_id: str) -> None:
    db.execute(text("delete from public.upload_images where upload_id = :u"), {"u": upload_id})
    db.execute(
        text(
            "update public.uploads set image_deleted_at = coalesce(image_deleted_at, now())"
            " where id = :u"
        ),
        {"u": upload_id},
    )


def _json(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False)


# ---- The Inbox view --------------------------------------------------------------------------


def _local_day(at: datetime, tz: ZoneInfo) -> date:
    return at.astimezone(tz).date()


def inbox(db: Session) -> dict[str, Any]:
    s = get_settings()
    profile = _profile(db)
    tz = zone(profile["time_zone"])
    accounts = (
        db.execute(
            text(
                "select id, name, type, currency from public.accounts where archived_at is null"
                " order by created_at"
            )
        )
        .mappings()
        .all()
    )
    uploads = (
        db.execute(
            text(
                "select id, created_at, status, error_code, declined_count, request_count,"
                " dropped, delete_after,"
                " (image_deleted_at is null and delete_after > now()) as has_image"
                " from public.uploads"
                " where status in ('reading', 'ready')"
                "  or created_at > now() - interval '2 days'"
                " order by created_at desc limit 50"
            )
        )
        .mappings()
        .all()
    )
    today = datetime.now(UTC).astimezone(tz).date()
    split_groups = splits.split_targets(db)
    past_splits = (
        splits.recent_splits(db, today - timedelta(days=SPLIT_BUDDY_DAYS)) if split_groups else []
    )
    active_seats = {m["id"] for g in split_groups for m in g["members"] if m["status"] != "left"}
    my_seats = {m["id"] for g in split_groups for m in g["members"] if m["status"] == "you"}
    proposals = (
        db.execute(
            text(
                "select id, upload_id, payload, created_at from public.proposals"
                " where status = 'pending' and source_lane = 'inbox'"
                " order by created_at, dedupe_key"
            )
        )
        .mappings()
        .all()
    )
    # Compare with every transaction from a week before the earliest reading onwards, however
    # old: a statement from last month must still find the purchase typed in last month, and a
    # final charge must find a hold from up to 7 days before it.
    days = [_payload_day(p["payload"], p["created_at"], tz) for p in proposals]
    txns = (
        db.execute(
            text(
                "select id, account_id, amount_minor, currency, merchant, occurred_at, status,"
                " original_amount_minor, original_currency from public.transactions"
                " where occurred_at >= :start"
            ),
            {"start": datetime.combine(min(days) - timedelta(days=LOOKBACK_DAYS), time(0), UTC)},
        )
        .mappings()
        .all()
        if days
        else []
    )
    seen: list[Seen] = []
    for t in txns:
        day = _local_day(t["occurred_at"], tz)
        common = {
            "ref": str(t["id"]),
            "source": "transaction",
            "merchant": t["merchant"],
            "on": day,
        }
        seen.append(
            Seen(
                **common,
                amount_minor=t["amount_minor"],
                currency=t["currency"],
                pending=t["status"] == "pending",
                account_id=str(t["account_id"]),
            )
        )
        if t["original_currency"]:  # a foreign receipt matches in the currency it showed
            seen.append(
                Seen(
                    **common,
                    amount_minor=t["original_amount_minor"],
                    currency=t["original_currency"],
                )
            )
    # A settled hold keeps the hold's date, so the screenshot that settled it also stands for that
    # transaction at the date it showed: a later copy of the final charge is still flagged.
    if days:
        for a in db.execute(
            text(
                "select t.id, t.amount_minor, t.currency, t.merchant, p.payload ->> 'occurred_on'"
                " as shown_on, p.created_at from public.proposals p"
                " join public.transactions t on t.id = (p.payload ->> 'transaction_id')::uuid"
                " where p.status = 'applied' and p.source_lane = 'inbox'"
                " and p.applied_at >= :start"
            ),
            {"start": datetime.combine(min(days) - timedelta(days=LOOKBACK_DAYS), time(0), UTC)},
        ).mappings():
            shown = date.fromisoformat(a["shown_on"]) if a["shown_on"] else None
            seen.append(
                Seen(
                    ref=str(a["id"]),
                    source="transaction",
                    amount_minor=a["amount_minor"],
                    currency=a["currency"],
                    merchant=a["merchant"],
                    on=shown or _local_day(a["created_at"], tz),
                )
            )
    for p in proposals:
        pay = p["payload"]
        if pay.get("amount_minor") and pay.get("currency"):
            seen.append(
                Seen(
                    ref=str(p["id"]),
                    source="proposal",
                    amount_minor=signed(pay["kind"], pay["amount_minor"]),
                    currency=pay["currency"],
                    merchant=pay.get("merchant"),
                    on=_payload_day(pay, p["created_at"], tz),
                    upload_id=str(p["upload_id"]) if p["upload_id"] else None,
                )
            )
    bills = [
        DueBill(str(b.id), b.name, b.amount_minor, b.currency, b.next_due_on)
        for b in db.execute(
            text(
                # Not a due date that is already paid or skipped (a paid one-time bill stays on
                # its date): offering it would mark the next one paid by mistake.
                "select b.id, b.name, b.amount_minor, b.currency, b.next_due_on"
                " from public.bills b where b.archived_at is null and not exists ("
                "  select 1 from public.bill_occurrences o where o.bill_id = b.id"
                "  and o.due_on = b.next_due_on and o.status in ('paid', 'skipped'))"
            )
        )
    ]

    by_upload: dict[str, list[dict[str, Any]]] = {}
    for p in proposals:
        pay = p["payload"]
        day = _payload_day(pay, p["created_at"], tz)
        duplicates: list[dict[str, Any]] = []
        hold: dict[str, Any] | None = None
        pays_bill: dict[str, Any] | None = None
        if pay.get("amount_minor") and pay.get("currency"):
            f = flags_for(
                ref=str(p["id"]),
                upload_id=str(p["upload_id"]) if p["upload_id"] else None,
                amount_minor=signed(pay["kind"], pay["amount_minor"]),
                currency=pay["currency"],
                merchant=pay.get("merchant"),
                on=day,
                pending=bool(pay.get("pending")),
                seen=seen,
            )
            duplicates = [_seen_view(d) for d in f.duplicates]
            hold = _seen_view(f.hold) if f.hold else None
            if pay["kind"] in MONEY_OUT and not pay.get("pending"):
                found = find_bill(
                    pay["amount_minor"], pay["currency"], pay.get("merchant"), day, bills
                )
                if found is not None:
                    bill, preselect = found
                    pays_bill = {
                        "id": bill.id,
                        "name": bill.name,
                        "due_on": bill.due_on.isoformat(),
                        "amount_minor": bill.amount_minor,
                        "currency": bill.currency,
                        "preselect": preselect,
                    }
        suggestion = None
        if pay["kind"] == "purchase" and not pay.get("pending"):
            suggestion = split_buddy(past_splits, pay.get("merchant"), active_seats, my_seats)
        by_upload.setdefault(str(p["upload_id"]), []).append(
            {
                "id": str(p["id"]),
                **{k: pay.get(k) for k in _PAYLOAD_KEYS},
                "suggested_date": day.isoformat(),
                "duplicates": duplicates,
                "replaces_hold": hold,
                "pays_bill": pays_bill,
                "split_suggestion": suggestion,
            }
        )

    old_holds = (
        db.execute(
            text(
                "select t.id, t.amount_minor, t.currency, t.merchant, t.occurred_at,"
                " a.name as account_name from public.transactions t"
                " join public.accounts a on a.id = t.account_id"
                " where t.status = 'pending' and t.occurred_at < now() - interval '7 days'"
                " order by t.occurred_at"
            )
        )
        .mappings()
        .all()
    )
    return {
        "allowance": {"used": _reads_this_month(db), "limit": s.screenshot_monthly_allowance},
        "accounts": [{**a, "id": str(a["id"])} for a in accounts],
        "uploads": [
            {
                "id": str(u["id"]),
                "created_at": u["created_at"].isoformat(),
                "status": u["status"],
                "error_code": u["error_code"],
                "declined_count": u["declined_count"],
                "request_count": u["request_count"],
                "dropped": u["dropped"],
                "has_image": u["has_image"],
                "image_deleted_by": u["delete_after"].isoformat(),
                "proposals": by_upload.get(str(u["id"]), []),
            }
            for u in uploads
        ],
        "split_groups": split_groups,
        "old_holds": [
            {
                "id": str(h["id"]),
                "amount_minor": -h["amount_minor"],
                "currency": h["currency"],
                "merchant": h["merchant"],
                "date": _local_day(h["occurred_at"], tz).isoformat(),
                "account_name": h["account_name"],
            }
            for h in old_holds
        ],
    }


def split_buddy(
    past: list[splits.PastSplit],
    merchant: str | None,
    active_seats: set[str] | None = None,
    my_seats: set[str] | None = None,
) -> dict[str, Any] | None:
    """SPEC §7.1 step 5, as a lookup (D-018): if the same merchant was split in exactly one of the
    user's groups lately, suggest that group with the same people and method. Two groups, or none,
    means no suggestion (rule 8: don't guess)."""
    if not merchant:
        return None
    matches = [p for p in past if similar_merchant(p.description, merchant)]
    if not matches or len({m.group_id for m in matches}) != 1:
        return None
    latest = matches[0]  # newest first
    people = [
        (member_id, weight)
        for member_id, weight in latest.shares
        if active_seats is None or member_id in active_seats
    ]
    # Nobody left, or only the user: that "split" would just be their own purchase.
    if not people or all(member_id in (my_seats or set()) for member_id, _ in people):
        return None
    # Exact amounts belonged to that total, and weights no longer add up once someone has left:
    # then the same people split equally fits a new one.
    method = latest.split_method
    if method == "exact" or len(people) != len(latest.shares):
        method = "equal"
    return {
        "group_id": latest.group_id,
        "group_name": latest.group_name,
        "split_method": method,
        "participants": [
            {"member_id": member_id, "value": weight if method != "equal" else None}
            for member_id, weight in people
        ],
        "because": {
            "description": latest.description,
            "occurred_on": latest.occurred_on.isoformat(),
        },
    }


_PAYLOAD_KEYS = (
    "kind", "pending", "amount_minor", "currency", "merchant", "occurred_on", "category",
    "unsure_about", "account_id", "amount_text",
)  # fmt: skip


def _payload_day(payload: dict[str, Any], created_at: datetime, tz: ZoneInfo) -> date:
    on = payload.get("occurred_on")
    return date.fromisoformat(on) if on else _local_day(created_at, tz)


def _seen_view(s: Seen) -> dict[str, Any]:
    return {
        "id": s.ref,
        "source": s.source,
        "account_id": s.account_id,
        "amount_minor": abs(s.amount_minor),
        "currency": s.currency,
        "merchant": s.merchant,
        "date": s.on.isoformat(),
    }


# ---- Confirm and discard ---------------------------------------------------------------------


@dataclass(frozen=True)
class SplitRequest:
    group_id: UUID
    split_method: splits.Method
    participants: list[splits.Participant]


@dataclass(frozen=True)
class Edits:
    account_id: UUID
    kind: str | None
    amount_minor: int | None
    merchant: str | None
    category: str | None
    occurred_on: date | None
    replace_hold_id: UUID | None
    pays_bill_id: UUID | None = None
    pays_bill_due_on: date | None = None  # the due date the card showed
    merchant_set: bool = False  # the user sent a merchant, even an empty one (cleared it)
    split: SplitRequest | None = None


def _lock_pending(db: Session, proposal_id: UUID) -> dict[str, Any]:
    """Lock the screenshot first, then the proposal: always in that order (discarding a whole
    screenshot does the same), so two taps can never deadlock and the last one sees the truth."""
    upload_id = db.execute(
        text("select upload_id from public.proposals where id = :id and source_lane = 'inbox'"),
        {"id": proposal_id},
    ).one_or_none()
    if upload_id is None:
        raise InboxError(404, "That item isn't in your inbox.")
    if upload_id[0] is not None:
        db.execute(
            text("select id from public.uploads where id = :u for update"), {"u": upload_id[0]}
        )
    row = (
        db.execute(
            text(
                "select id, upload_id, status, kind, payload, created_at from public.proposals"
                " where id = :id for update"
            ),
            {"id": proposal_id},
        )
        .mappings()
        .one()
    )
    if row["status"] != "pending":
        done = "added." if row["status"] == "applied" else "removed."
        raise InboxError(409, "That was already " + done)
    return dict(row)


def confirm(db: Session, proposal_id: UUID, edits: Edits) -> dict[str, Any]:
    row = _lock_pending(db, proposal_id)
    pay = row["payload"]
    account = (
        db.execute(
            text("select id, currency from public.accounts where id = :id and archived_at is null"),
            {"id": edits.account_id},
        )
        .mappings()
        .one_or_none()
    )
    if account is None:
        raise InboxError(404, "Account not found.")
    currency = account["currency"]

    kind = edits.kind or pay["kind"]
    original: tuple[int, str] | None = None
    if edits.amount_minor is not None:
        amount = edits.amount_minor
        if pay.get("currency") and pay["currency"] != currency and pay.get("amount_minor"):
            original = (pay["amount_minor"], pay["currency"])
    elif pay.get("currency") == currency and pay.get("amount_minor"):
        amount = pay["amount_minor"]
    elif pay.get("currency") and pay["currency"] != currency:
        # The screenshot was in another currency: only the user knows what the account paid.
        raise InboxError(
            422,
            f"This was in {pay['currency']}. Type what it cost in {currency}, "
            f"or pick a {pay['currency']} account.",
        )
    else:
        # No currency was clear on the screen: read it again with the account's currency
        # ("¥1,200" is 1200 in yen and 120000 in yuan).
        again = parse_amount_text(pay.get("amount_text"), currency)
        if again is None or again.minor == 0:
            raise InboxError(422, "Type the amount first.")
        amount = again.minor

    tz = zone(_profile(db)["time_zone"])
    day = (
        edits.occurred_on
        or (date.fromisoformat(pay["occurred_on"]) if pay.get("occurred_on") else None)
        or _local_day(row["created_at"], tz)
    )
    now = datetime.now(UTC)
    occurred_at = (
        None if day >= now.astimezone(tz).date() else datetime.combine(day, time(12, 0), UTC)
    )
    merchant = (edits.merchant or None) if edits.merchant_set else pay.get("merchant")
    category = edits.category or pay.get("category")
    pending = bool(pay.get("pending")) and kind == "purchase"
    amount_signed = signed(kind, amount)

    if edits.replace_hold_id is not None and edits.pays_bill_id is not None:
        raise InboxError(422, "A payment can settle a hold or pay a bill, not both.")
    if edits.split is not None and edits.replace_hold_id is not None:
        raise InboxError(422, "Split the final charge as new, not one that replaces a hold.")
    if edits.replace_hold_id is not None:
        if kind != "purchase":
            raise InboxError(422, "Only a purchase can replace a pending hold.")
        hold = (
            db.execute(
                text(
                    "select t.account_id, t.status, t.kind, a.name from public.transactions t"
                    " join public.accounts a on a.id = t.account_id where t.id = :h for update"
                ),
                {"h": edits.replace_hold_id},
            )
            .mappings()
            .one_or_none()
        )
        if hold is None or hold["status"] != "pending" or hold["kind"] != "purchase":
            raise InboxError(
                409, "That hold was already settled or removed. Add this as new instead."
            )
        if hold["account_id"] != account["id"]:
            raise InboxError(
                422, f"That hold is on {hold['name']}. Pick that account to replace it."
            )
        # Only the difference moves the balance: the hold keeps its date and account.
        txn_id = db.execute(
            text(
                "update public.transactions set amount_minor = :amt, status = 'posted',"
                " merchant = coalesce(:m, merchant), category = coalesce(:c, category)"
                " where id = :h returning id"
            ),
            {"amt": amount_signed, "m": merchant, "c": category, "h": edits.replace_hold_id},
        ).scalar_one()
    else:
        paying_bill = edits.pays_bill_id is not None
        if paying_bill and kind not in MONEY_OUT:
            raise InboxError(422, "Only money going out can pay a bill.")
        expense_id = None
        if edits.split is not None:
            if kind != "purchase" or pending or paying_bill:
                raise InboxError(
                    422, "Only a finished purchase can be split (not a hold or a bill payment)."
                )
            expense_id = _split(db, edits.split, amount, currency, merchant, day)
        txn_id = db.execute(
            text(
                "insert into public.transactions (account_id, amount_minor, currency, kind,"
                " merchant, category, occurred_at, source, status, original_amount_minor,"
                " original_currency, excluded_from_spend, expense_id)"
                " values (:a, :amt, :cur, :k, :m, :c, coalesce(:at, now()), 'screenshot', :st,"
                " :oa, :oc, :ex, :e) returning id"
            ),
            {
                "a": account["id"],
                "amt": amount_signed,
                "cur": currency,
                "k": kind,
                "m": merchant,
                "c": category,
                "at": occurred_at,
                "st": "pending" if pending else "posted",
                "oa": signed(kind, original[0]) if original else None,
                "oc": original[1] if original else None,
                # A bill payment lowers the balance but is never everyday spending (D-016).
                "ex": paying_bill,
                # Split: only the user's share counts as their spending (SPEC §7.4).
                "e": expense_id,
            },
        ).scalar_one()
        if edits.pays_bill_id is not None:
            _pay_bill_with(db, edits.pays_bill_id, edits.pays_bill_due_on, txn_id, currency)

    db.execute(
        text(
            "update public.proposals set status = 'applied', applied_at = now(),"
            " payload = payload || jsonb_build_object('transaction_id', cast(:t as text))"
            " where id = :id and status = 'pending'"
        ),
        {"t": str(txn_id), "id": proposal_id},
    )
    _finish_upload(db, row["upload_id"])
    return {"status": "applied", "transaction_id": str(txn_id)}


def _split(
    db: Session, req: SplitRequest, amount: int, currency: str, merchant: str | None, day: date
) -> UUID:
    """The shared expense for a split screenshot: paid by the user's seat, in the account's
    currency (the purchase links to it, so only their share counts as spending)."""
    my_seat = db.execute(
        text("select public.my_seat(:g)"), {"g": req.group_id}
    ).scalar_one_or_none()
    if my_seat is None:
        raise InboxError(404, "That group isn't available to you.")
    data = splits.ExpenseInput(
        description=(merchant or "Shared purchase")[:120],
        total_minor=amount,
        refund=False,
        currency=currency,
        payer_member_id=my_seat,
        split_method=req.split_method,
        participants=req.participants,
        occurred_on=day,
    )
    try:
        made = splits.create_expense(db, req.group_id, data, payer_must_be_me=True)
    except splits.SplitsError as error:
        raise InboxError(error.status, error.message) from None
    return UUID(made["id"])


def _pay_bill_with(
    db: Session, bill_id: UUID, due_on: date | None, txn_id: UUID, currency: str
) -> None:
    """The confirmed screenshot is the bill's payment: the bill's current due date is marked paid
    and linked to it, so neither the bill nor a "Mark paid" can count it a second time."""
    bill_currency = db.execute(
        text("select currency from public.bills where id = :b and archived_at is null"),
        {"b": bill_id},
    ).scalar_one_or_none()
    if bill_currency is None:
        raise InboxError(404, "Bill not found.")
    if bill_currency != currency:
        raise InboxError(422, f"That bill is in {bill_currency}. Pick a {bill_currency} account.")
    try:
        # The due date the card showed: if it was marked paid meanwhile, this refuses (409)
        # rather than quietly paying the next one.
        pay_bill(db, bill_id, due_on, record_payment=False, paid_transaction_id=txn_id)
    except BillError as error:
        raise InboxError(error.status, error.message) from None


def discard(db: Session, proposal_id: UUID) -> dict[str, Any]:
    row = _lock_pending(db, proposal_id)
    db.execute(
        text("update public.proposals set status = 'discarded' where id = :id"),
        {"id": proposal_id},
    )
    _finish_upload(db, row["upload_id"])
    return {"status": "discarded"}


def discard_upload(db: Session, upload_id: UUID) -> dict[str, Any]:
    found = db.execute(
        text("select id from public.uploads where id = :u for update"), {"u": upload_id}
    ).scalar_one_or_none()
    if found is None:
        raise InboxError(404, "That screenshot isn't in your inbox.")
    db.execute(
        text(
            "update public.proposals set status = 'discarded'"
            " where upload_id = :u and status = 'pending'"
        ),
        {"u": upload_id},
    )
    _finish_upload(db, upload_id)
    return {"status": "discarded"}


def _finish_upload(db: Session, upload_id: UUID | None) -> None:
    """Once nothing from a screenshot is waiting, its image goes (SPEC §7.1 step 7)."""
    if upload_id is None:
        return
    waiting = db.execute(
        text(
            "select exists (select 1 from public.proposals"
            " where upload_id = :u and status = 'pending')"
        ),
        {"u": upload_id},
    ).scalar_one()
    if waiting:
        return
    db.execute(
        text(
            "update public.uploads set status = 'done'"
            " where id = :u and status in ('ready', 'reading', 'failed', 'not_financial')"
        ),
        {"u": upload_id},
    )
    _delete_image(db, str(upload_id))


def image(db: Session, upload_id: UUID) -> bytes:
    data = db.execute(
        text(
            "select i.bytes from public.upload_images i join public.uploads u on u.id = i.upload_id"
            " where u.id = :u and u.delete_after > now() and u.image_deleted_at is null"
        ),
        {"u": upload_id},
    ).scalar_one_or_none()
    if data is None:
        raise InboxError(404, "That image has been deleted.")
    return bytes(data)


# ---- Pending holds that never settled ("Did this go through?") ---------------------------


def settle_old_hold(db: Session, transaction_id: UUID, went_through: bool) -> dict[str, Any]:
    if went_through:
        found = db.execute(
            text(
                "update public.transactions set status = 'posted'"
                " where id = :id and status = 'pending' returning id"
            ),
            {"id": transaction_id},
        ).scalar_one_or_none()
    else:
        found = db.execute(
            text(
                "delete from public.transactions where id = :id and status = 'pending' returning id"
            ),
            {"id": transaction_id},
        ).scalar_one_or_none()
    if found is None:
        raise InboxError(404, "That hold isn't pending any more.")
    return {"status": "posted" if went_through else "removed"}
