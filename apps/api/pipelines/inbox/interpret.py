"""Turn what the reader saw into proposals for the user to confirm (SPEC §7.1 steps 3-4, Rules).

Pure code: no I/O, no clock (the caller passes the user's local `today`), no AI. The rules that
must never bend live here, not in the prompt:
- declined payments and payment requests never become spending: they are only counted, never
  stored (DECISIONS D-007), so nothing about them can be applied;
- refunds and money in are positive, purchases and money out negative (the kind sets the sign);
- pending holds become pending purchases, settled by the final charge later;
- amounts come from money.parse; anything unclear stays blank and is listed in `unsure_about`;
- long digit runs (card and account numbers) are never stored, only the last four digits;
- nothing the model wrote is stored raw: every string is cleaned, cut to length or mapped to a
  fixed list.

Duplicate and hold flags are not decided here: they depend on what else exists when the user
looks, so the Inbox computes them each time it renders (pipelines.inbox.dedupe).
"""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from money.currency import MINOR_UNIT_EXPONENTS
from money.parse import parse_amount_text
from pipelines.inbox.schema import MAX_TRANSACTIONS, ReadTransaction, ScreenshotResult

PAYLOAD_VERSION = 1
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
MONEY_OUT = frozenset({"purchase", "transfer_out"})
# Card and account numbers: 8+ digits split by any spaces or dashes ("4111 1111 1111 1234",
# "4111 - 1111 ..."), or 12+ digits split by dots or slashes. Commas never split a number, and
# shorter dotted runs are left alone, so amounts like "1.234.567,89" survive. Text is normalised
# (NFKC, one plain space) first, so no-break and thin spaces can't hide a number.
_LONG_NUMBER = re.compile(r"(?<!\d)\d(?:[ -]*\d){7,}(?!\d)")
# Every dash (Unicode "Pd"), the minus sign, the middle dot and the underscore separate digits
# like "-" does. Mapped one character for one, so match positions stay valid in the original text.
_SEPARATORS = {
    cp: "-"
    for cp in range(0x110000)
    if unicodedata.category(chr(cp)) == "Pd" or cp in (0x2212, 0x00B7, 0x30FB, ord("_"))
}
_DOTTED_NUMBER = re.compile(r"(?<!\d)\d(?:[ ./-]*\d){11,}(?!\d)")
_MARKER = re.compile(r"[^\d\s.,'+\-()\u2019\u2212]")  # a currency symbol or code
_CREDIT_MARK = re.compile(r"(?<![A-Za-z])(?:CR|credit)\b", re.IGNORECASE)
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]){11,30}\b")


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


@dataclass(frozen=True)
class Interpretation:
    drafts: list[dict[str, Any]]  # add_transaction payloads, in the order they were read
    declined: int  # declined payments seen: counted, never stored
    requests: int  # payment requests seen: counted, never stored
    dropped: int  # readings past MAX_TRANSACTIONS, reported to the user rather than hidden


def interpret(result: ScreenshotResult, ctx: Context) -> Interpretation:
    if not result.is_financial:
        return Interpretation(drafts=[], declined=0, requests=0, dropped=0)
    kept = result.transactions[:MAX_TRANSACTIONS]
    drafts = [_payload(t, ctx) for t in kept if t.kind not in ("declined", "payment_request")]
    return Interpretation(
        drafts=drafts,
        declined=sum(t.kind == "declined" for t in kept),
        requests=sum(t.kind == "payment_request" for t in kept),
        dropped=len(result.transactions) - len(kept),
    )


def _last4(match: re.Match[str]) -> str:
    return "•••• " + re.sub(r"\W", "", match.group())[-4:]


def redact_numbers(text: str) -> str:
    """Card and account numbers become "•••• 1234" (SPEC §7.1: never save full numbers)."""
    text = " ".join(unicodedata.normalize("NFKC", text).split())
    for pattern in (_IBAN, _DOTTED_NUMBER, _LONG_NUMBER):
        shadow = text.translate(_SEPARATORS)  # same length, dashes unified, for matching only
        for match in reversed(list(pattern.finditer(shadow))):
            text = text[: match.start()] + _last4(match) + text[match.end() :]
    return text


def clean_text(value: str | None, limit: int) -> str | None:
    """Model text made safe to store: no control characters, numbers redacted, cut to length."""
    if value is None:
        return None
    text = "".join(ch if ord(ch) >= 32 and ord(ch) != 127 else " " for ch in value)
    text = redact_numbers(text)[:limit].strip()
    return text or None


def category_for(suggested: str) -> str:
    lowered = suggested.casefold()
    if lowered in CATEGORIES:
        return lowered
    for word, category in _CATEGORY_WORDS.items():
        if word in lowered:
            return category
    return "other"


def signed(kind: str, amount_minor: int) -> int:
    return -amount_minor if kind in MONEY_OUT else amount_minor


def suggest_account(currency: str | None, accounts: Sequence[AccountRef]) -> str | None:
    if currency is None:
        return None
    matching = [a for a in accounts if a.currency == currency]
    for kind in ACCOUNT_PREFERENCE:
        for account in matching:
            if account.type == kind:
                return account.id
    return None


def _payload(t: ReadTransaction, ctx: Context) -> dict[str, Any]:
    unsure = {UNSURE_NAMES[f] for f in t.unsure_about if f in UNSURE_NAMES}
    reader_currency = _known_currency(t.currency)
    if t.currency and reader_currency is None:
        unsure.add("currency")

    amount, currency, negative = _amount(t.amount_text, reader_currency, ctx, unsure)
    kind = TXN_KIND[t.kind]
    if negative and kind in ("refund", "transfer_in"):
        unsure.add("kind")  # the screen shows money out but the reader said money in
    if kind in MONEY_OUT and _shows_money_in(t.amount_text):
        unsure.add("kind")  # "+$5.00" or "5.00CR" read as money out: probably a refund
    on = _local_date(t, ctx, unsure)
    return {
        "kind": kind,
        "pending": t.kind == "pending_hold",
        # Kept (redacted) so the amount can be parsed again with the currency of the account the
        # user picks: "¥1,200" is 1200 yen but 120000 fen.
        "amount_text": clean_text(t.amount_text, 64),
        "amount_minor": amount,
        "currency": currency,
        "merchant": clean_text(t.merchant, 120),
        "occurred_on": on.isoformat() if on else None,
        "category": category_for(t.suggested_category),
        "unsure_about": sorted(unsure),
        "account_id": suggest_account(currency, ctx.accounts),
    }


def _normal(text: str | None) -> str:
    return unicodedata.normalize("NFKC", text or "").translate(_SEPARATORS)


def _shows_money_in(text: str | None) -> bool:
    """A plus sign anywhere (money.parse allows only one sign, so it is the sign) or a credit
    marker, after normalising: "+$5.00", "$ +5.00", "USD +5.00", "\uff0b5", "5.00CR"."""
    norm = _normal(text)
    return "+" in norm or bool(_CREDIT_MARK.search(norm))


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
        # "$23.40" with no code, from someone whose own currency uses "$": theirs is the likely
        # one, and the card shows it. A bare "23.40" with no symbol at all is a real guess.
        parsed = parse_amount_text(text, ctx.home_currency)
        if parsed is not None and not _MARKER.search(_normal(text)):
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
    earliest, latest = ctx.today - timedelta(days=366), ctx.today + timedelta(days=1)
    if day > latest and day.year == ctx.today.year:
        # "Dec 28" read in early January with this year's number: it was last year. Only right
        # across New Year (the result must be within the last month); any other future date is a
        # misread or a scheduled payment and stays blank.
        try:
            last_year = day.replace(year=day.year - 1)
        except ValueError:  # Feb 29
            last_year = day.replace(year=day.year - 1, day=28)
        if ctx.today - timedelta(days=31) <= last_year <= latest:
            return last_year
    if not earliest <= day <= latest:
        unsure.add("date")  # a misread year, or a date in the future
        return None
    return day
