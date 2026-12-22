"""Turn what the reader saw into proposals for the user to confirm (SPEC §7.1 steps 3-4, Rules).

Pure code: no I/O, no clock (the caller passes the user's local `today`), no AI. The rules that
must never bend live here, not in the prompt:
- declined payments and payment requests never become spending (they become `ignored_item`
  proposals whose only action is Dismiss);
- refunds and money in are positive, purchases and money out negative (the kind sets the sign);
- pending holds are pending purchases, matched to a final charge later;
- amounts come from money.parse; anything unclear stays blank and is listed in `unsure_about`;
- long digit runs (card and account numbers) are never stored, only the last four digits.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal

from money.currency import MINOR_UNIT_EXPONENTS
from money.parse import parse_amount_text
from pipelines.inbox.dedupe import Seen, find_duplicates, find_hold
from pipelines.inbox.schema import MAX_TRANSACTIONS, ReadTransaction, ScreenshotResult

CATEGORIES = (
    "groceries", "dining", "transport", "shopping", "bills", "entertainment", "health",
    "travel", "education", "personal", "income", "transfer", "other",
)  # fmt: skip
_CATEGORY_WORDS = {
    "grocer": "groceries", "supermarket": "groceries", "food": "dining", "restaurant": "dining",
    "dining": "dining", "coffee": "dining", "cafe": "dining", "drink": "dining", "bar": "dining",
    "transport": "transport", "gas": "transport", "fuel": "transport", "taxi": "transport",
    "ride": "transport", "transit": "transport", "parking": "transport", "shop": "shopping",
    "retail": "shopping", "cloth": "shopping", "electronic": "shopping", "bill": "bills",
    "utilit": "bills", "phone": "bills", "internet": "bills", "rent": "bills",
    "subscription": "entertainment", "entertain": "entertainment", "stream": "entertainment",
    "movie": "entertainment", "game": "entertainment", "music": "entertainment",
    "health": "health", "pharmac": "health", "medical": "health", "doctor": "health",
    "travel": "travel", "hotel": "travel", "flight": "travel", "airline": "travel",
    "educat": "education", "tuition": "education", "book": "education", "personal": "personal",
    "beauty": "personal", "income": "income", "salary": "income", "transfer": "transfer",
}  # fmt: skip
ACCOUNT_PREFERENCE = ("checking", "credit_card", "cash", "savings")
UNSURE_NAMES = {
    "kind": "kind", "amount": "amount", "amount_text": "amount", "currency": "currency",
    "merchant": "merchant", "occurred_at": "date", "date": "date", "category": "category",
    "suggested_category": "category",
}  # fmt: skip
TXN_KIND = {
    "purchase": "purchase", "pending_hold": "purchase", "refund": "refund",
    "transfer_in": "transfer_in", "transfer_out": "transfer_out",
}  # fmt: skip
MONEY_OUT = {"purchase", "transfer_out"}
_LONG_NUMBER = re.compile(r"(?<!\d)\d(?:[ -]?\d){7,}(?!\d)")


@dataclass(frozen=True)
class AccountRef:
    id: str
    type: str
    currency: str


@dataclass(frozen=True)
class Context:
    today: date  # the user's local date
    home_currency: str | None
    accounts: Sequence[AccountRef]
    seen: Sequence[Seen]  # recent transactions and other uploads' pending proposals


@dataclass(frozen=True)
class Draft:
    kind: Literal["add_transaction", "ignored_item"]
    payload: dict[str, Any]


@dataclass(frozen=True)
class Interpretation:
    drafts: list[Draft]
    dropped: int  # readings past MAX_TRANSACTIONS, reported to the user rather than hidden


def interpret(result: ScreenshotResult, ctx: Context) -> Interpretation:
    if not result.is_financial:
        return Interpretation(drafts=[], dropped=0)
    kept = result.transactions[:MAX_TRANSACTIONS]
    drafts = [_draft(t, ctx) for t in kept]
    return Interpretation(drafts=drafts, dropped=len(result.transactions) - len(kept))


def redact_numbers(text: str) -> str:
    """Card and account numbers become "•••• 1234" (SPEC §7.1: never save full numbers)."""
    return _LONG_NUMBER.sub(lambda m: "•••• " + re.sub(r"\D", "", m.group())[-4:], text)


def clean_merchant(name: str | None) -> str | None:
    if name is None:
        return None
    text = "".join(ch for ch in name if ord(ch) >= 32 and ord(ch) != 127)
    text = " ".join(redact_numbers(text).split())[:120]
    return text or None


def category_for(suggested: str) -> str:
    lowered = suggested.casefold()
    if lowered in CATEGORIES:
        return lowered
    for word, category in _CATEGORY_WORDS.items():
        if word in lowered:
            return category
    return "other"


def _draft(t: ReadTransaction, ctx: Context) -> Draft:
    unsure = {UNSURE_NAMES[f] for f in t.unsure_about if f in UNSURE_NAMES}
    reader_currency = _known_currency(t.currency)
    if t.currency and reader_currency is None:
        unsure.add("currency")

    amount, currency, negative = _amount(t.amount_text, reader_currency, ctx, unsure)
    merchant = clean_merchant(t.merchant)
    on = _local_date(t, ctx, unsure)

    if t.kind in ("declined", "payment_request"):
        return Draft(
            kind="ignored_item",
            payload={
                "read_kind": t.kind,
                "amount_minor": amount,
                "currency": currency,
                "merchant": merchant,
                "occurred_on": on.isoformat() if on else None,
            },
        )

    kind = TXN_KIND[t.kind]
    if negative and kind in ("refund", "transfer_in"):
        unsure.add("kind")  # the screen shows money out but the reader said money in
    payload: dict[str, Any] = {
        "kind": kind,
        "pending": t.kind == "pending_hold",
        "amount_minor": amount,
        "currency": currency,
        "merchant": merchant,
        "occurred_on": on.isoformat() if on else None,
        "category": category_for(t.suggested_category),
        "unsure_about": sorted(unsure),
        "account_id": _suggest_account(currency, ctx.accounts),
        "duplicate_of": [],
        "replaces_hold_id": None,
    }
    if amount is not None and currency is not None:
        signed = -amount if kind in MONEY_OUT else amount
        day = on or ctx.today
        payload["duplicate_of"] = [
            {
                "ref": s.ref,
                "source": s.source,
                "amount_minor": abs(s.amount_minor),
                "merchant": s.merchant,
                "on": s.on.isoformat(),
            }
            for s in find_duplicates(signed, currency, merchant, day, ctx.seen)
        ]
        if kind == "purchase" and not payload["pending"]:
            hold = find_hold(signed, currency, merchant, day, ctx.seen)
            payload["replaces_hold_id"] = hold.ref if hold else None
            if hold is not None:
                # The hold is what the final charge replaces, not a duplicate of it.
                payload["duplicate_of"] = [
                    d for d in payload["duplicate_of"] if d["ref"] != hold.ref
                ]
    return Draft(kind="add_transaction", payload=payload)


def _known_currency(code: str | None) -> str | None:
    if not code:
        return None
    upper = code.strip().upper()
    return upper if upper in MINOR_UNIT_EXPONENTS else None


def _amount(
    text: str | None, reader_currency: str | None, ctx: Context, unsure: set[str]
) -> tuple[int | None, str | None, bool]:
    parsed = parse_amount_text(text, reader_currency)
    if parsed is None and reader_currency is None and ctx.home_currency:
        # "$23.40" with no code: the user's own currency is the likely one, but say it's a guess.
        parsed = parse_amount_text(text, ctx.home_currency)
        if parsed is not None:
            unsure.add("currency")
    if parsed is None or parsed.minor == 0:
        unsure.add("amount")
        return None, reader_currency, False
    return parsed.minor, parsed.currency, parsed.negative


def _local_date(t: ReadTransaction, ctx: Context, unsure: set[str]) -> date | None:
    if t.occurred_at is None:
        unsure.add("date")
        return None
    day = t.occurred_at.date()  # as shown on screen, which is the user's local time
    if not ctx.today - timedelta(days=366) <= day <= ctx.today + timedelta(days=1):
        unsure.add("date")  # a misread year, or a date in the future
        return None
    return day


def _suggest_account(currency: str | None, accounts: Sequence[AccountRef]) -> str | None:
    if currency is None:
        return None
    matching = [a for a in accounts if a.currency == currency]
    for kind in ACCOUNT_PREFERENCE:
        for account in matching:
            if account.type == kind:
                return account.id
    return None
