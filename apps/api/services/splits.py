"""Splits (SPEC §7.2; DECISIONS D-018): groups, seats, invites, shared expenses, settlements,
repeating shared bills and the group's history.

Everything runs as the signed-in user, so row-level security decides what they see. Split math
comes from money.splits and balances from money.simplify (SPEC §2 rule 1); the database functions
in the splits migration guard every change to who is in a group, and a deferred check refuses any
split that doesn't add up. Never log names, descriptions or amounts (SPEC §9).
"""

import hashlib
import re
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import Row, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from money.schedule import occurrences, parse_rule
from money.simplify import (
    Expense,
    Payment,
    Settlement,
    group_net_balances,
    member_effect,
    pairwise_debts,
    simplify,
    totals_by_currency,
)
from money.splits import SplitError, split_equal, split_exact, split_percent, split_shares

Method = Literal["equal", "exact", "percent", "shares"]
Freq = Literal["weekly", "biweekly", "monthly"]

MAX_EXPENSES_SHOWN = 100
MAX_ACTIVITY_SHOWN = 60
MAX_POSTS_PER_VIEW = 60
MAX_SHARE_WEIGHT = 1_000_000  # "shares" weights; the column is a 32-bit integer
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")


class SplitsError(Exception):
    """A refusal with an HTTP status and a message safe to show (no amounts, names or ids)."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


# ---- Database errors ---------------------------------------------------------------------------

_STATUS = {
    "SP403": 403,
    "SP404": 404,
    "SP409": 409,
    "SP410": 410,
    "23505": 409,
    "40P01": 409,
    "23503": 409,
    "23514": 422,
    "22003": 422,
    "42501": 403,
}

# Messages for a database code where the status alone would mislead.
_CODE_MESSAGES = {"22003": "That number is too big."}

_DEFAULT_MESSAGES = {
    403: "You can't do that in this group.",
    404: "That isn't in any of your groups.",
    409: "Someone else changed this group at the same time. Reload and try again.",
    410: "This invite link no longer works. Ask the person who sent it for a new one.",
    422: "The shares must add up exactly to the total.",
}


def _sqlstate(exc: DBAPIError) -> str | None:
    code = getattr(exc.orig, "sqlstate", None)
    return code if isinstance(code, str) else None


def _db_message(exc: DBAPIError) -> str:
    """The first line of a database error we raised ourselves (they never carry amounts)."""
    diag = getattr(exc.orig, "diag", None)
    primary = getattr(diag, "message_primary", None) if diag is not None else None
    return primary if isinstance(primary, str) else ""


_FRIENDLY = {
    "make someone else an owner first": "Make someone else an owner first.",
    "you are the last person in this group: delete it instead": (
        "You're the last person in this group. Delete the group instead."
    ),
    "someone else is still in this group": (
        "Someone else is still in this group, so it can't be deleted. Leave it instead."
    ),
    "this person has already joined": "This person has already joined.",
    "already in this group": "You're already in this group.",
    "use leave to remove yourself": "To take yourself out, leave the group.",
    "this person is already a guest": "This person isn't signed in to the group.",
    "you recorded this payment: delete it instead": (
        "You recorded this payment, so delete it instead of disputing it."
    ),
    "only the two people in a payment can dispute it": (
        "Only the two people in a payment can dispute it."
    ),
    "only the person who disputed it can withdraw that": (
        "Only the person who disputed it can withdraw the dispute."
    ),
    "only someone who has joined can be an owner": "Only someone who has joined can be an owner.",
    "only whoever added it or an owner can stop it": (
        "Only whoever added it or an owner can stop it."
    ),
    "you are in the most groups allowed": "You're in 50 groups, the most allowed.",
    "this group has the most people allowed": "This group has 50 people, the most allowed.",
    "a group needs at least one person in it": "A group needs at least one person in it.",
    "a deleted entry stays deleted": "That was already deleted.",
}


def _run(
    db: Session,
    sql: str,
    params: dict[str, Any] | None = None,
    messages: dict[int, str] | None = None,
) -> Any:
    """Run one statement in a savepoint and turn database refusals into SplitsError."""
    try:
        with db.begin_nested():
            return db.execute(text(sql), params or {})
    except DBAPIError as exc:
        status = _STATUS.get(_sqlstate(exc) or "")
        if status is None:
            raise
        message = (
            (messages or {}).get(status)
            or _FRIENDLY.get(_db_message(exc))
            or _CODE_MESSAGES.get(_sqlstate(exc) or "")
        )
        raise SplitsError(status, message or _DEFAULT_MESSAGES[status]) from None


def _check_now(db: Session, messages: dict[int, str] | None = None) -> None:
    """Fire the deferred checks now, so a split that doesn't add up (or a group left without an
    owner) is a clear 4xx here instead of a failed commit later."""
    _run(db, "set constraints all immediate", messages=messages)
    _run(db, "set constraints all deferred")


# ---- Small helpers -----------------------------------------------------------------------------


def _today(db: Session) -> date:
    """The user's local date (falls back to UTC)."""
    name = db.execute(text("select time_zone from public.profiles")).scalar_one_or_none()
    try:
        tz = ZoneInfo(name) if name else ZoneInfo("UTC")
    except (ZoneInfoNotFoundError, ValueError):
        tz = ZoneInfo("UTC")
    return datetime.now(UTC).astimezone(tz).date()


def _s(value: Any) -> str | None:
    return None if value is None else str(value)


def token_hash(token: str) -> bytes:
    """Invite tokens are hashed here; only the hash ever reaches the database."""
    if not TOKEN_RE.fullmatch(token):
        raise SplitsError(404, "This invite link isn't valid.")
    return hashlib.sha256(token.encode("ascii")).digest()


@dataclass(frozen=True)
class Seat:
    id: str
    display_name: str
    position: int
    role: str
    user_id: str | None
    left_at: datetime | None


def _seats(db: Session, group_id: UUID) -> list[Seat]:
    rows = db.execute(
        text(
            "select id, display_name, position, role, user_id, left_at from public.group_members"
            " where group_id = :g order by position"
        ),
        {"g": group_id},
    ).mappings()
    return [
        Seat(str(r["id"]), r["display_name"], r["position"], r["role"], _s(r["user_id"]),
             r["left_at"])
        for r in rows
    ]  # fmt: skip


def _seats_for(db: Session, group_ids: list[UUID]) -> dict[str, list[Seat]]:
    """Seats of several groups in one query, each list in seat order."""
    out: dict[str, list[Seat]] = {str(g): [] for g in group_ids}
    if not group_ids:
        return out
    for r in db.execute(
        text(
            "select id, group_id, display_name, position, role, user_id, left_at"
            " from public.group_members where group_id = any(:g) order by group_id, position"
        ),
        {"g": group_ids},
    ).mappings():
        out[str(r["group_id"])].append(
            Seat(str(r["id"]), r["display_name"], r["position"], r["role"], _s(r["user_id"]),
                 r["left_at"])
        )  # fmt: skip
    return out


def _my_user_id(db: Session) -> str:
    return str(db.execute(text("select auth.uid()")).scalar_one())


def _group_or_404(db: Session, group_id: UUID) -> tuple[dict[str, Any], list[Seat], Seat]:
    group = (
        db.execute(
            text("select id, name, kind, simplify_debts from public.groups where id = :g"),
            {"g": group_id},
        )
        .mappings()
        .one_or_none()
    )
    if group is None:
        raise SplitsError(404, "This group isn't available to you. You may have left it.")
    seats = _seats(db, group_id)
    me = _my_user_id(db)
    mine = next((s for s in seats if s.user_id == me), None)
    if mine is None:
        raise SplitsError(404, "This group isn't available to you. You may have left it.")
    return dict(group), seats, mine


# ---- Split math (money core) -------------------------------------------------------------------


@dataclass(frozen=True)
class Participant:
    member_id: UUID
    value: int | None = None


def compute_shares(
    total_minor: int, method: Method, participants: Sequence[Participant], seat_order: list[str]
) -> list[tuple[str, int, int | None]]:
    """(member_id, amount, weight) per participant, in seat order (ties go to the earlier seat,
    SPEC §7.2). `total_minor` is signed (a refund is negative); exact amounts are magnitudes."""
    if not participants:
        raise SplitsError(422, "Pick at least one person to split with.")
    ids = [str(p.member_id) for p in participants]
    if len(set(ids)) != len(ids):
        raise SplitsError(422, "Each person can be in a split once.")
    if any(i not in seat_order for i in ids):
        raise SplitsError(422, "Everyone in a split has to be in this group.")
    ordered = sorted(participants, key=lambda p: seat_order.index(str(p.member_id)))
    values = [p.value for p in ordered]
    sign = -1 if total_minor < 0 else 1
    try:
        if method == "equal":
            amounts = split_equal(total_minor, len(ordered))
            weights: list[int | None] = [None] * len(ordered)
        elif method == "shares":
            if any(v is None or not 1 <= v <= MAX_SHARE_WEIGHT for v in values):
                raise SplitsError(
                    422, "Give everyone a whole number of shares, from 1 to 1,000,000."
                )
            amounts = split_shares(total_minor, [int(v or 0) for v in values])
            weights = list(values)
        elif method == "percent":
            if any(v is None or v < 1 for v in values):
                raise SplitsError(422, "Leave out anyone at 0%, and give everyone else a percent.")
            if sum(int(v or 0) for v in values) != 10_000:
                raise SplitsError(422, "The percentages must add up to exactly 100%.")
            amounts = split_percent(total_minor, [int(v or 0) for v in values])
            weights = list(values)
        else:
            if any(v is None or v < 0 for v in values):
                raise SplitsError(422, "Give everyone an amount (0 or more).")
            exact = [sign * int(v or 0) for v in values]
            if sum(exact) != total_minor:
                raise SplitsError(422, "The amounts must add up to the total.")
            amounts = split_exact(total_minor, exact)
            weights = [None] * len(ordered)
    except SplitError:
        raise SplitsError(422, "Those shares don't work for this total.") from None
    return [
        (str(p.member_id), amount, weight)
        for p, amount, weight in zip(ordered, amounts, weights, strict=True)
    ]


def preview(total_minor: int, method: Method, values: Sequence[int | None]) -> list[int]:
    """Shares for the expense form, in the order given (the web never does split math)."""
    fake = [Participant(UUID(int=i + 1), v) for i, v in enumerate(values)]
    order = [str(p.member_id) for p in fake]
    return [amount for _, amount, _ in compute_shares(total_minor, method, fake, order)]


# ---- Reading a group's books -------------------------------------------------------------------


@dataclass
class Book:
    expenses: list[dict[str, Any]]
    shares: dict[str, list[dict[str, Any]]]
    settlements: list[dict[str, Any]]


def _load_books(db: Session, group_ids: list[UUID]) -> dict[str, Book]:
    """Every live expense and settlement in these groups, oldest first (a total order, so both
    phones build the same balances)."""
    books = {str(g): Book([], {}, []) for g in group_ids}
    if not group_ids:
        return books
    for r in db.execute(
        text(
            "select id, group_id, payer_member_id, description, total_minor, currency,"
            " split_method, occurred_on, created_at, created_by, created_by_member_id,"
            " recurring_id from public.expenses"
            " where group_id = any(:g) and deleted_at is null"
            " order by occurred_on, created_at, id"
        ),
        {"g": group_ids},
    ).mappings():
        books[str(r["group_id"])].expenses.append(dict(r))
    for r in db.execute(
        text(
            "select s.expense_id, s.member_id, s.amount_minor, s.weight, s.group_id"
            " from public.expense_shares s join public.expenses e on e.id = s.expense_id"
            " join public.group_members m on m.id = s.member_id"
            " where s.group_id = any(:g) and e.deleted_at is null order by m.position"
        ),
        {"g": group_ids},
    ).mappings():
        books[str(r["group_id"])].shares.setdefault(str(r["expense_id"]), []).append(dict(r))
    for r in db.execute(
        text(
            "select id, group_id, from_member_id, to_member_id, amount_minor, currency,"
            " method_note, occurred_on, status, disputed_by_member_id, created_by,"
            " created_by_member_id, created_at from public.settlements"
            " where group_id = any(:g) and deleted_at is null"
            " order by occurred_on, created_at, id"
        ),
        {"g": group_ids},
    ).mappings():
        books[str(r["group_id"])].settlements.append(dict(r))
    return books


def _money_book(book: Book) -> tuple[list[Expense], list[Settlement]]:
    expenses = [
        Expense(
            str(e["payer_member_id"]),
            e["currency"],
            e["total_minor"],
            {str(s["member_id"]): s["amount_minor"] for s in book.shares.get(str(e["id"]), [])},
        )
        for e in book.expenses
    ]
    # Disputed payments don't count until the dispute is withdrawn or the payment deleted.
    settlements = [
        Settlement(str(s["from_member_id"]), str(s["to_member_id"]), s["amount_minor"],
                   s["currency"])
        for s in book.settlements
        if s["status"] == "recorded"
    ]  # fmt: skip
    return expenses, settlements


def _payment_view(p: Payment) -> dict[str, Any]:
    return {"from_member_id": p.from_member, "to_member_id": p.to_member,
            "amount_minor": p.amount_minor}  # fmt: skip


def balances(book: Book, seats: list[Seat], simplify_debts: bool) -> list[dict[str, Any]]:
    """Per currency (never netted across currencies): everyone's net, and who pays whom."""
    expenses, settlements = _money_book(book)
    nets = group_net_balances(expenses, settlements)
    pairs = pairwise_debts(expenses, settlements)
    order = [s.id for s in seats]
    out = []
    for currency, net in nets.items():
        by_seat = {m: net.get(m, 0) for m in order if m in net}
        if simplify_debts:
            debts = simplify(by_seat)
        else:
            debts = pairs.get(currency, [])
        out.append(
            {
                "currency": currency,
                "nets": [{"member_id": m, "net_minor": v} for m, v in by_seat.items()],
                "debts": [_payment_view(p) for p in debts],
                # Settled means nobody owes anybody in this view. With Simplify off, everyone can
                # be even overall while pairwise payments remain (a cycle): that isn't settled.
                "settled": not debts and all(v == 0 for v in by_seat.values()),
                "even": all(v == 0 for v in by_seat.values()),
            }
        )
    return out


# ---- Repeats: posting due dates ----------------------------------------------------------------


def _rule(freq: str, anchor: date) -> dict[str, Any]:
    return {"freq": freq, "interval": 1, "anchor_date": anchor.isoformat()}


def post_due_repeats(db: Session, group_id: UUID, today: date) -> int:
    """Posts every due date of the group's repeats, oldest first, each in its own savepoint so a
    refused date never breaks the page. The money core says which dates are due; the database
    checks each one and posts it once. Night Watch (M5) will call this too."""
    posted = 0
    rows = db.execute(
        text(
            "select id, freq, anchor_date, last_posted_on, ended_on from public.recurring_expenses"
            " where group_id = :g order by id"
        ),
        {"g": group_id},
    ).mappings()
    for r in rows:
        start = r["anchor_date"]
        if r["last_posted_on"] is not None:
            start = max(start, r["last_posted_on"] + timedelta(days=1))
        end = today
        if r["ended_on"] is not None:  # dates from the stop day on don't post
            end = min(end, r["ended_on"] - timedelta(days=1))
        if start > end:
            continue
        rule = parse_rule(_rule(r["freq"], r["anchor_date"]))
        assert rule is not None
        for day in occurrences(rule, start, end):
            if posted >= MAX_POSTS_PER_VIEW:
                return posted
            try:
                with db.begin_nested():
                    status = db.execute(
                        text("select public.post_recurring_expense(:r, :d)"),
                        {"r": r["id"], "d": day},
                    ).scalar_one()
            except DBAPIError:
                continue
            if status == "posted":
                posted += 1
    return posted


# ---- Groups ------------------------------------------------------------------------------------


def list_groups(db: Session) -> dict[str, Any]:
    me = _my_user_id(db)
    rows = list(
        db.execute(
            text(
                "select g.id, g.name, g.kind, g.simplify_debts, m.id as my_seat, m.role"
                " from public.groups g join public.group_members m"
                " on m.group_id = g.id and m.user_id = :me order by g.created_at, g.id"
            ),
            {"me": me},
        ).mappings()
    )
    books = _load_books(db, [r["id"] for r in rows])
    seats_by_group = _seats_for(db, [r["id"] for r in rows])
    groups = []
    mine: list[tuple[str, int]] = []
    open_currencies: set[str] = set()
    for r in rows:
        seats = seats_by_group[str(r["id"])]
        my_seat = str(r["my_seat"])
        rows_by_currency = []
        for b in balances(books[str(r["id"])], seats, r["simplify_debts"]):
            net = next((n["net_minor"] for n in b["nets"] if n["member_id"] == my_seat), 0)
            mine.append((b["currency"], net))
            # "Open": the user still pays or gets paid in this view, even if their net is 0.
            open_ = any(my_seat in (d["from_member_id"], d["to_member_id"]) for d in b["debts"])
            if open_:
                open_currencies.add(b["currency"])
            rows_by_currency.append({"currency": b["currency"], "net_minor": net, "open": open_})
        groups.append(
            {
                "id": str(r["id"]),
                "name": r["name"],
                "kind": r["kind"],
                "role": r["role"],
                "seats": len(seats),
                "my_balances": rows_by_currency,
            }
        )
    totals = totals_by_currency(mine)
    return {
        "groups": groups,
        # "open": some group still has the user paying or being paid in that currency.
        "totals": [
            {"currency": c, "net_minor": v, "open": c in open_currencies} for c, v in totals.items()
        ],
    }


def create_group(
    db: Session, name: str, kind: str, my_name: str, guests: Sequence[str] = ()
) -> dict[str, Any]:
    """The group, the caller's owner seat and any guests, in this one request's transaction (a
    failure leaves nothing behind)."""
    gid = _run(
        db,
        "select public.create_group(:n, :k, :m)",
        {"n": name, "k": kind, "m": my_name},
    ).scalar_one()
    guest_ids = [
        str(_run(db, "select public.add_guest(:g, :n)", {"g": gid, "n": guest}).scalar_one())
        for guest in guests
    ]
    my_seat = db.execute(text("select public.my_seat(:g)"), {"g": gid}).scalar_one()
    return {"id": str(gid), "my_member_id": str(my_seat), "guest_ids": guest_ids}


def update_group(
    db: Session, group_id: UUID, name: str | None, kind: str | None, simplify_debts: bool | None
) -> dict[str, Any]:
    _, _, mine = _group_or_404(db, group_id)
    if mine.role != "owner":
        raise SplitsError(403, "Only an owner can change the group's settings.")
    # Fixed statements only (no string-built SQL): each setting is its own update.
    if name is not None:
        _run(db, "update public.groups set name = :v where id = :g", {"v": name, "g": group_id})
    if kind is not None:
        _run(db, "update public.groups set kind = :v where id = :g", {"v": kind, "g": group_id})
    if simplify_debts is not None:
        _run(
            db,
            "update public.groups set simplify_debts = :v where id = :g",
            {"v": simplify_debts, "g": group_id},
        )
    return {"status": "updated"}


def delete_group(db: Session, group_id: UUID) -> dict[str, Any]:
    _run(db, "select public.delete_group(:g)", {"g": group_id})
    return {"status": "deleted"}


def leave_group(db: Session, group_id: UUID) -> dict[str, Any]:
    _run(db, "select public.leave_group(:g, :d)", {"g": group_id, "d": _today(db)})
    return {"status": "left"}


def _member_status(seat: Seat, me: str) -> str:
    if seat.user_id == me:
        return "you"
    if seat.user_id is not None:
        return "joined"
    return "left" if seat.left_at is not None else "guest"


def group_detail(db: Session, group_id: UUID) -> dict[str, Any]:
    group, seats, mine = _group_or_404(db, group_id)
    if post_due_repeats(db, group_id, _today(db)):
        seats = _seats(db, group_id)
    me = mine.user_id or ""
    is_owner = mine.role == "owner"
    open_invites: set[str] = set()
    if is_owner:
        open_invites = {
            str(r[0])
            for r in db.execute(
                text(
                    "select member_id from public.group_invites where group_id = :g"
                    " and used_at is null and revoked_at is null and expires_at > now()"
                ),
                {"g": group_id},
            )
        }
    seat_by_user = {s.user_id: s.id for s in seats if s.user_id}
    book = _load_books(db, [group_id])[str(group_id)]

    expenses_view = []
    for e in reversed(book.expenses[-MAX_EXPENSES_SHOWN:]):
        shares = book.shares.get(str(e["id"]), [])
        money = Expense(
            str(e["payer_member_id"]),
            e["currency"],
            e["total_minor"],
            {str(s["member_id"]): s["amount_minor"] for s in shares},
        )
        expenses_view.append(
            {
                "id": str(e["id"]),
                "description": e["description"],
                "total_minor": e["total_minor"],
                "currency": e["currency"],
                "occurred_on": e["occurred_on"].isoformat(),
                "payer_member_id": str(e["payer_member_id"]),
                "split_method": e["split_method"],
                "shares": [
                    {
                        "member_id": str(s["member_id"]),
                        "amount_minor": s["amount_minor"],
                        "weight": s["weight"],
                    }
                    for s in shares
                ],
                "added_by_member_id": _s(e["created_by_member_id"]),
                "repeat": e["recurring_id"] is not None,
                "my_effect_minor": member_effect(money, mine.id),
                "can_edit": is_owner or _s(e["created_by"]) == me,
            }
        )
    settlements_view = [
        {
            "id": str(s["id"]),
            "from_member_id": str(s["from_member_id"]),
            "to_member_id": str(s["to_member_id"]),
            "amount_minor": s["amount_minor"],
            "currency": s["currency"],
            "method_note": s["method_note"],
            "occurred_on": s["occurred_on"].isoformat(),
            "status": s["status"],
            "disputed_by_member_id": _s(s["disputed_by_member_id"]),
            "recorded_by_member_id": _s(s["created_by_member_id"])
            or seat_by_user.get(str(s["created_by"])),
            "can_delete": is_owner or _s(s["created_by"]) == me,
            "can_dispute": (
                mine.id in (str(s["from_member_id"]), str(s["to_member_id"]))
                and _s(s["created_by"]) != me
                and s["status"] == "recorded"
            ),
            "can_withdraw": s["status"] == "disputed" and _s(s["disputed_by_member_id"]) == mine.id,
        }
        for s in reversed(book.settlements)
    ]
    repeats = [
        {
            "id": str(r["id"]),
            "description": r["description"],
            "total_minor": r["total_minor"],
            "currency": r["currency"],
            "freq": r["freq"],
            "anchor_date": r["anchor_date"].isoformat(),
            "payer_member_id": str(r["payer_member_id"]),
            "last_posted_on": r["last_posted_on"].isoformat() if r["last_posted_on"] else None,
            "can_stop": is_owner or _s(r["created_by"]) == me,
        }
        for r in db.execute(
            text(
                "select id, description, total_minor, currency, freq, anchor_date,"
                " payer_member_id, last_posted_on, created_by from public.recurring_expenses"
                " where group_id = :g and ended_at is null order by created_at, id"
            ),
            {"g": group_id},
        ).mappings()
    ]
    currencies = [e["currency"] for e in reversed(book.expenses)]
    return {
        "id": str(group["id"]),
        "name": group["name"],
        "kind": group["kind"],
        "simplify_debts": group["simplify_debts"],
        "my_member_id": mine.id,
        "is_owner": is_owner,
        "members": [
            {
                "id": s.id,
                "display_name": s.display_name,
                "position": s.position,
                "role": s.role,
                "status": _member_status(s, me),
                "has_open_invite": s.id in open_invites,
            }
            for s in seats
        ],
        "balances": balances(book, seats, group["simplify_debts"]),
        "expenses": expenses_view,
        "settlements": settlements_view,
        "repeats": repeats,
        "activity": activity(db, group_id),
        "default_currency": currencies[0] if currencies else _home_currency(db),
    }


def _home_currency(db: Session) -> str | None:
    value = db.execute(text("select home_currency from public.profiles")).scalar_one_or_none()
    return value if isinstance(value, str) else None


def activity(db: Session, group_id: UUID) -> list[dict[str, Any]]:
    """The group's latest history, newest first. An expense edit carries the version before it,
    so the page can say what changed."""
    rows = db.execute(
        text(
            "select * from (select id, seq, created_at, actor_member_id, action, expense_id,"
            " settlement_id, member_id, recurring_id, snapshot,"
            " lag(snapshot) over (partition by expense_id order by seq) as previous"
            " from public.group_activity where group_id = :g) a"
            " order by seq desc limit :n"
        ),
        {"g": group_id, "n": MAX_ACTIVITY_SHOWN},
    ).mappings()
    return [
        {
            "id": str(r["id"]),
            "at": r["created_at"].isoformat(),
            "action": r["action"],
            "actor_member_id": _s(r["actor_member_id"]),
            "expense_id": _s(r["expense_id"]),
            "settlement_id": _s(r["settlement_id"]),
            "member_id": _s(r["member_id"]),
            "snapshot": r["snapshot"],
            "previous": r["previous"] if r["expense_id"] is not None else None,
        }
        for r in rows
    ]


# ---- Seats and invites -------------------------------------------------------------------------


def _seat_in_group(db: Session, group_id: UUID, member_id: UUID) -> Seat:
    _, seats, _ = _group_or_404(db, group_id)
    seat = next((s for s in seats if s.id == str(member_id)), None)
    if seat is None:
        raise SplitsError(404, "That person isn't in this group.")
    return seat


def add_guest(db: Session, group_id: UUID, name: str) -> dict[str, Any]:
    seat = _run(
        db,
        "select public.add_guest(:g, :n)",
        {"g": group_id, "n": name},
        {404: "Only an owner can add people to this group."},
    ).scalar_one()
    return {"id": str(seat)}


def update_member(
    db: Session, group_id: UUID, member_id: UUID, display_name: str | None, role: str | None
) -> dict[str, Any]:
    seat = _seat_in_group(db, group_id, member_id)
    _, _, mine = _group_or_404(db, group_id)
    if display_name is not None:
        if seat.id == mine.id:
            _run(db, "select public.rename_my_seat(:g, :n)", {"g": group_id, "n": display_name})
        elif mine.role == "owner":
            _run(
                db,
                "update public.group_members set display_name = :n where id = :m",
                {"n": display_name, "m": member_id},
            )
        else:
            raise SplitsError(403, "Only an owner can rename someone else.")
    if role is not None:
        if mine.role != "owner":
            raise SplitsError(403, "Only an owner can change who is an owner.")
        if seat.user_id is None:
            raise SplitsError(409, "Only someone who has joined can be an owner.")
        # Through the database function: it takes the group lock, so two owners stepping each
        # other down at once can't leave the group with no owner.
        _run(
            db,
            "select public.set_member_role(:m, :r)",
            {"m": member_id, "r": role},
            {404: "Only an owner can change who is an owner."},
        )
    return {"status": "updated"}


def delete_guest(db: Session, group_id: UUID, member_id: UUID) -> dict[str, Any]:
    seat = _seat_in_group(db, group_id, member_id)
    if seat.user_id is not None:
        raise SplitsError(409, "Someone has joined with this seat, so it can't be deleted.")
    result = _run(
        db,
        "delete from public.group_members where id = :m and group_id = :g",
        {"m": member_id, "g": group_id},
        {
            409: (
                "This person has expenses or payments in the group, so they stay."
                " You can rename them."
            )
        },
    )
    if result.rowcount == 0:
        raise SplitsError(403, "Only an owner can take people out of the group.")
    return {"status": "deleted"}


def remove_member(db: Session, group_id: UUID, member_id: UUID) -> dict[str, Any]:
    _seat_in_group(db, group_id, member_id)
    _run(
        db,
        "select public.remove_member(:m, :d)",
        {"m": member_id, "d": _today(db)},
        {404: "Only an owner can remove people."},
    )
    return {"status": "removed"}


def issue_invite(db: Session, group_id: UUID, member_id: UUID) -> dict[str, Any]:
    _seat_in_group(db, group_id, member_id)
    token = secrets.token_urlsafe(32)
    expires = _run(
        db,
        "select public.issue_invite(:m, :h)",
        {"m": member_id, "h": hashlib.sha256(token.encode("ascii")).digest()},
        {404: "Only an owner can make invite links."},
    ).scalar_one()
    return {"token": token, "expires_at": expires.isoformat()}


def revoke_invite(db: Session, group_id: UUID, member_id: UUID) -> dict[str, Any]:
    _seat_in_group(db, group_id, member_id)
    _run(db, "select public.revoke_invite(:m)", {"m": member_id},
         {404: "Only an owner can stop invite links."})  # fmt: skip
    return {"status": "revoked"}


def preview_invite(db: Session, token: str) -> dict[str, Any]:
    row = (
        db.execute(text("select * from public.invite_preview(:h)"), {"h": token_hash(token)})
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise SplitsError(404, "This invite link isn't valid.")
    if row["state"] == "gone":
        raise SplitsError(410, _DEFAULT_MESSAGES[410])
    needs_age = (
        db.execute(
            text("select age_confirmed_at is null from public.profiles")
        ).scalar_one_or_none()
        is not False
    )
    return {
        "state": row["state"],
        "group_id": _s(row["group_id"]),
        "group_name": row["group_name"],
        "seat_name": row["seat_name"],
        "inviter_name": row["inviter_name"],
        "member_count": row["member_count"],
        "expires_at": row["expires_at"].isoformat() if row["expires_at"] else None,
        "needs_age_confirmation": needs_age,
    }


def claim_invite(db: Session, token: str, age_confirmed: bool) -> dict[str, Any]:
    hashed = token_hash(token)
    confirmed = db.execute(
        text("select age_confirmed_at is not null from public.profiles")
    ).scalar_one_or_none()
    if not confirmed:
        if not age_confirmed:
            raise SplitsError(422, "Confirm you're 18 or older to join.")
        db.execute(
            text("update public.profiles set age_confirmed_at = coalesce(age_confirmed_at, now())")
        )
    gid = _run(db, "select public.claim_invite(:h)", {"h": hashed},
               {404: "This invite link isn't valid."}).scalar_one()  # fmt: skip
    return {"group_id": str(gid)}


# ---- Expenses ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class ExpenseInput:
    description: str
    total_minor: int  # always positive; refund sets the sign
    refund: bool
    currency: str
    payer_member_id: UUID
    split_method: Method
    participants: list[Participant]
    occurred_on: date


def _signed_total(data: ExpenseInput) -> int:
    return -data.total_minor if data.refund else data.total_minor


def create_expense(
    db: Session,
    group_id: UUID,
    data: ExpenseInput,
    record_on_account_id: UUID | None = None,
    payer_must_be_me: bool = False,
) -> dict[str, Any]:
    """Adds a shared expense with its split. With record_on_account_id (only for the payer), the
    user's own purchase is added too and linked, so only their share counts as spending."""
    _, seats, mine = _group_or_404(db, group_id)
    order = [s.id for s in seats]
    if str(data.payer_member_id) not in order:
        raise SplitsError(422, "Whoever paid has to be in this group.")
    if (payer_must_be_me or record_on_account_id) and str(data.payer_member_id) != mine.id:
        raise SplitsError(422, "Only what you paid can go on your own account.")
    total = _signed_total(data)
    shares = compute_shares(total, data.split_method, data.participants, order)
    eid = _run(
        db,
        "insert into public.expenses (group_id, payer_member_id, description, total_minor,"
        " currency, split_method, occurred_on) values (:g, :p, :d, :t, :c, :m, :o) returning id",
        {
            "g": group_id,
            "p": data.payer_member_id,
            "d": data.description,
            "t": total,
            "c": data.currency,
            "m": data.split_method,
            "o": data.occurred_on,
        },
    ).scalar_one()
    _insert_shares(db, group_id, eid, shares)
    if record_on_account_id is not None:
        _record_purchase(db, record_on_account_id, eid, data)
    _check_now(db)
    return {"id": str(eid)}


def _insert_shares(
    db: Session, group_id: UUID, expense_id: UUID, shares: list[tuple[str, int, int | None]]
) -> None:
    for member_id, amount, weight in shares:
        _run(
            db,
            "insert into public.expense_shares (group_id, expense_id, member_id, amount_minor,"
            " weight) values (:g, :e, :m, :a, :w)",
            {"g": group_id, "e": expense_id, "m": member_id, "a": amount, "w": weight},
        )


def _record_purchase(db: Session, account_id: UUID, expense_id: UUID, data: ExpenseInput) -> None:
    account = (
        db.execute(
            text("select currency from public.accounts where id = :a and archived_at is null"),
            {"a": account_id},
        )
        .mappings()
        .one_or_none()
    )
    if account is None:
        raise SplitsError(404, "Account not found.")
    if account["currency"] != data.currency:
        raise SplitsError(
            422, f"That account is in {account['currency']}. Pick a {data.currency} account."
        )
    today = datetime.now(UTC).date()
    occurred_at = (
        datetime.combine(data.occurred_on, time(12, 0), UTC) if data.occurred_on < today else None
    )
    _run(
        db,
        "insert into public.transactions (account_id, amount_minor, currency, kind, merchant,"
        " category, occurred_at, source, expense_id)"
        " values (:a, :amt, :c, :k, :m, 'shared', coalesce(:at, now()), 'manual', :e)",
        {
            "a": account_id,
            "amt": data.total_minor if data.refund else -data.total_minor,
            "c": data.currency,
            "k": "refund" if data.refund else "purchase",
            "m": data.description,
            "at": occurred_at,
            "e": expense_id,
        },
    )


def _expense_for_edit(db: Session, expense_id: UUID) -> Row[Any]:
    visible = db.execute(
        text("select group_id from public.expenses where id = :e"), {"e": expense_id}
    ).one_or_none()
    if visible is None:
        raise SplitsError(404, "That expense isn't in any of your groups.")
    row = db.execute(
        text(
            "select id, group_id, currency, total_minor, payer_member_id from public.expenses"
            " where id = :e and deleted_at is null for update"
        ),
        {"e": expense_id},
    ).one_or_none()
    if row is None:
        raise SplitsError(
            403, "Only whoever added this, or an owner, can change it. Deleted ones stay deleted."
        )
    return row


def edit_expense(db: Session, expense_id: UUID, data: ExpenseInput) -> dict[str, Any]:
    row = _expense_for_edit(db, expense_id)
    group_id = row.group_id
    _, seats, mine = _group_or_404(db, group_id)
    if data.currency != row.currency:
        raise SplitsError(422, "The currency can't change. Delete this one and add it again.")
    order = [s.id for s in seats]
    if str(data.payer_member_id) not in order:
        raise SplitsError(422, "Whoever paid has to be in this group.")
    total = _signed_total(data)
    shares = compute_shares(total, data.split_method, data.participants, order)

    # The editor's own linked purchase moves with the total; anything else would make their
    # account and the group disagree.
    linked = (
        db.execute(
            text("select id, kind from public.transactions where expense_id = :e for update"),
            {"e": expense_id},
        )
        .mappings()
        .one_or_none()
    )
    if linked is not None:
        if str(data.payer_member_id) != mine.id or (linked["kind"] == "refund") != data.refund:
            raise SplitsError(
                409,
                "This is also in your own spending. To change who paid, delete it and add it"
                " again.",
            )
    # Someone else (whoever paid) has it in their own spending: their purchase is the amount they
    # paid, so only they can change the total, who paid, or whether it's a refund.
    changes_money = total != row.total_minor or str(data.payer_member_id) != str(
        row.payer_member_id
    )
    if (
        changes_money
        and db.execute(
            text("select public.expense_linked_by_others(:e)"), {"e": expense_id}
        ).scalar_one()
    ):
        raise SplitsError(
            409,
            "Whoever paid has this in their own spending, so only they can change the total or"
            " who paid. You can still change the name, date or split.",
        )
    _run(
        db,
        "update public.expenses set payer_member_id = :p, description = :d, total_minor = :t,"
        " split_method = :m, occurred_on = :o where id = :e",
        {
            "p": data.payer_member_id,
            "d": data.description,
            "t": total,
            "m": data.split_method,
            "o": data.occurred_on,
            "e": expense_id,
        },
    )
    _run(db, "delete from public.expense_shares where expense_id = :e", {"e": expense_id})
    _insert_shares(db, group_id, expense_id, shares)
    if linked is not None:
        _run(
            db,
            "update public.transactions set amount_minor = :amt where id = :t",
            {"amt": data.total_minor if data.refund else -data.total_minor, "t": linked["id"]},
        )
    _check_now(db)
    return {"id": str(expense_id), "linked_purchase_updated": linked is not None}


def delete_expense(db: Session, expense_id: UUID) -> dict[str, Any]:
    _expense_for_edit(db, expense_id)
    _run(db, "update public.expenses set deleted_at = now() where id = :e", {"e": expense_id})
    linked = db.execute(
        text("select count(*) from public.transactions where expense_id = :e"), {"e": expense_id}
    ).scalar_one()
    _check_now(db)
    # The user's own purchase stays: they did pay it, and now nobody owes them, so it counts in
    # full on their Runway.
    return {"status": "deleted", "linked_purchase_counts_in_full": linked > 0}


# ---- Settlements -------------------------------------------------------------------------------


def record_settlement(
    db: Session,
    group_id: UUID,
    from_member_id: UUID,
    to_member_id: UUID,
    amount_minor: int,
    currency: str,
    occurred_on: date,
    method_note: str | None,
) -> dict[str, Any]:
    _, seats, _ = _group_or_404(db, group_id)
    ids = {s.id for s in seats}
    if str(from_member_id) not in ids or str(to_member_id) not in ids:
        raise SplitsError(422, "Both people have to be in this group.")
    if from_member_id == to_member_id:
        raise SplitsError(422, "Pick two different people.")
    sid = _run(
        db,
        "insert into public.settlements (group_id, from_member_id, to_member_id, amount_minor,"
        " currency, method_note, occurred_on) values (:g, :f, :t, :a, :c, :n, :o) returning id",
        {
            "g": group_id,
            "f": from_member_id,
            "t": to_member_id,
            "a": amount_minor,
            "c": currency,
            "n": method_note,
            "o": occurred_on,
        },
        {403: "You can record a payment you made or received."},
    ).scalar_one()
    return {"id": str(sid)}


def dispute_settlement(db: Session, settlement_id: UUID) -> dict[str, Any]:
    _run(db, "select public.dispute_settlement(:s)", {"s": settlement_id},
         {404: "That payment isn't in any of your groups."})  # fmt: skip
    return {"status": "disputed"}


def withdraw_dispute(db: Session, settlement_id: UUID) -> dict[str, Any]:
    _run(db, "select public.withdraw_dispute(:s)", {"s": settlement_id},
         {404: "That payment isn't in any of your groups."})  # fmt: skip
    return {"status": "recorded"}


def delete_settlement(db: Session, settlement_id: UUID) -> dict[str, Any]:
    visible = db.execute(
        text("select deleted_at from public.settlements where id = :s"), {"s": settlement_id}
    ).one_or_none()
    if visible is None:
        raise SplitsError(404, "That payment isn't in any of your groups.")
    result = _run(
        db,
        "update public.settlements set deleted_at = now() where id = :s and deleted_at is null",
        {"s": settlement_id},
    )
    if result.rowcount == 0:
        raise SplitsError(403, "Only whoever recorded it, or an owner, can delete it.")
    return {"status": "deleted"}


# ---- Repeats -----------------------------------------------------------------------------------


def create_repeat(db: Session, group_id: UUID, data: ExpenseInput, freq: Freq) -> dict[str, Any]:
    _, seats, _ = _group_or_404(db, group_id)
    order = [s.id for s in seats]
    if data.refund:
        raise SplitsError(422, "A repeating bill can't be a refund.")
    if str(data.payer_member_id) not in order:
        raise SplitsError(422, "Whoever pays has to be in this group.")
    today = _today(db)
    if not today - timedelta(days=31) <= data.occurred_on <= today + timedelta(days=366):
        raise SplitsError(422, "Start it within the last month or the next year.")
    shares = compute_shares(data.total_minor, data.split_method, data.participants, order)
    rid = _run(
        db,
        "insert into public.recurring_expenses (group_id, payer_member_id, description,"
        " total_minor, currency, split_method, freq, anchor_date)"
        " values (:g, :p, :d, :t, :c, :m, :f, :a) returning id",
        {
            "g": group_id,
            "p": data.payer_member_id,
            "d": data.description,
            "t": data.total_minor,
            "c": data.currency,
            "m": data.split_method,
            "f": freq,
            "a": data.occurred_on,
        },
    ).scalar_one()
    for member_id, amount, weight in shares:
        _run(
            db,
            "insert into public.recurring_expense_shares (group_id, recurring_id, member_id,"
            " amount_minor, weight) values (:g, :r, :m, :a, :w)",
            {"g": group_id, "r": rid, "m": member_id, "a": amount, "w": weight},
        )
    _check_now(db)
    post_due_repeats(db, group_id, today)
    return {"id": str(rid)}


def stop_repeat(db: Session, repeat_id: UUID) -> dict[str, Any]:
    # The stopper's own date: dates from it on don't post.
    _run(
        db,
        "select public.stop_repeat(:r, :d)",
        {"r": repeat_id, "d": _today(db)},
        {404: "That repeating bill isn't in any of your groups."},
    )
    return {"status": "stopped"}


# ---- For the Inbox: groups to split with, and Split Buddy --------------------------------------


def split_targets(db: Session) -> list[dict[str, Any]]:
    """The user's groups with their seats, for the Split panel on an Inbox card."""
    me = _my_user_id(db)
    groups = list(
        db.execute(
            text(
                "select g.id, g.name from public.groups g join public.group_members m"
                " on m.group_id = g.id and m.user_id = :me order by g.created_at, g.id"
            ),
            {"me": me},
        ).mappings()
    )
    seats_by_group = _seats_for(db, [g["id"] for g in groups])
    out = []
    for g in groups:
        seats = seats_by_group[str(g["id"])]
        out.append(
            {
                "id": str(g["id"]),
                "name": g["name"],
                "members": [
                    {"id": s.id, "display_name": s.display_name, "status": _member_status(s, me)}
                    for s in seats
                ],
            }
        )
    return out


@dataclass(frozen=True)
class PastSplit:
    group_id: str
    group_name: str
    description: str
    occurred_on: date
    split_method: str
    shares: list[tuple[str, int | None]]  # (member_id, weight)


def recent_splits(db: Session, since: date) -> list[PastSplit]:
    """Expenses in the user's groups since a date, newest first, for Split Buddy."""
    rows = list(
        db.execute(
            text(
                "select e.id, e.group_id, g.name, e.description, e.occurred_on, e.split_method"
                " from public.expenses e join public.groups g on g.id = e.group_id"
                " where e.deleted_at is null and e.occurred_on >= :since"
                " order by e.occurred_on desc, e.created_at desc limit 300"
            ),
            {"since": since},
        ).mappings()
    )
    if not rows:
        return []
    shares: dict[str, list[tuple[str, int | None]]] = {}
    for s in db.execute(
        text(
            "select s.expense_id, s.member_id, s.weight from public.expense_shares s"
            " join public.group_members m on m.id = s.member_id"
            " where s.expense_id = any(:ids) order by m.position"
        ),
        {"ids": [r["id"] for r in rows]},
    ).mappings():
        shares.setdefault(str(s["expense_id"]), []).append((str(s["member_id"]), s["weight"]))
    return [
        PastSplit(str(r["group_id"]), r["name"], r["description"], r["occurred_on"],
                  r["split_method"], shares.get(str(r["id"]), []))
        for r in rows
    ]  # fmt: skip
