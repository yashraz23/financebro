"""Possible duplicates and pending-hold matches (SPEC §7.1 step 4 and Rules). Pure code, no AI.

- A possible duplicate is the same signed amount in the same currency (so a refund never matches
  a purchase), with a similar merchant, within 2 local days. A missing merchant on either side
  still counts as a possible match. It is flagged on the card, never dropped silently.
- A pending hold is matched to a later final charge from a similar merchant within 7 days; the
  amounts may differ (a $1 fuel hold, a tip added at a restaurant). The match is only a
  suggestion: the user ticks "Replaces your pending hold" on the card.
- Flags are worked out each time the Inbox is shown, against current transactions and every
  other upload's pending proposals, so confirming one copy flags the other at once. Readings from
  the same image are not compared with each other: two identical lines on one statement are two
  purchases.
"""

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from difflib import SequenceMatcher
from typing import Literal

DUPLICATE_WINDOW_DAYS = 2
HOLD_WINDOW_DAYS = 7
BILL_WINDOW_DAYS = 10

# Words that differ between a bank's statement line and a receipt for the same shop.
_NOISE = {
    "inc", "llc", "ltd", "co", "corp", "the", "pos", "debit", "credit", "purchase", "payment",
    "card", "sq", "tst", "pp", "paypal", "www", "com", "store", "shop", "online", "intl",
}  # fmt: skip


@dataclass(frozen=True)
class Seen:
    """Something already recorded or already proposed, to compare a new reading against."""

    ref: str
    source: Literal["transaction", "proposal"]
    amount_minor: int  # signed: negative = money out
    currency: str
    merchant: str | None
    on: date
    pending: bool = False  # a pending hold (transactions.status = 'pending')
    upload_id: str | None = None  # for proposals: readings from one image never flag each other
    account_id: str | None = None  # for transactions: a hold is settled on its own account


def normalize_merchant(name: str | None) -> str:
    if not name:
        return ""
    text = unicodedata.normalize("NFKC", name).casefold()
    text = re.sub(r"[#*]\s*\w*\d\w*", " ", text)  # store numbers, "SQ *", "#1234"
    text = re.sub(r"[^\w\s]", " ", text)
    words = [w for w in text.split() if w not in _NOISE and not w.isdigit()]
    return " ".join(words)


def similar_merchant(a: str | None, b: str | None) -> bool:
    na, nb = normalize_merchant(a), normalize_merchant(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    ta, tb = set(na.split()), set(nb.split())
    if ta <= tb or tb <= ta:
        return True
    first_a, first_b = na.split()[0], nb.split()[0]
    if first_a == first_b and len(first_a) >= 4:
        return True
    return SequenceMatcher(None, na, nb).ratio() >= 0.8


def find_duplicates(
    amount_minor: int, currency: str, merchant: str | None, on: date, seen: Iterable[Seen]
) -> list[Seen]:
    """Same signed amount and currency within 2 days, and a similar merchant. When either side
    has no merchant, the amount and date alone are enough to ask (flagging is cheap; a silent
    double count is not)."""
    found = []
    for s in seen:
        if s.amount_minor != amount_minor or s.currency != currency:
            continue
        if abs((s.on - on).days) > DUPLICATE_WINDOW_DAYS:
            continue
        if merchant and s.merchant and not similar_merchant(merchant, s.merchant):
            continue
        found.append(s)
    return found


def find_hold(
    amount_minor: int, currency: str, merchant: str | None, on: date, seen: Sequence[Seen]
) -> Seen | None:
    """The pending hold a final charge most likely replaces: a pending purchase in the same
    currency from a similar merchant, up to 7 days earlier. Exact amount first, then the most
    recent. A merchant is required: an anonymous hold is never matched automatically."""
    if not merchant or amount_minor >= 0:
        return None
    holds = [
        s
        for s in seen
        if s.pending
        and s.source == "transaction"
        and s.currency == currency
        and s.amount_minor < 0
        and 0 <= (on - s.on).days <= HOLD_WINDOW_DAYS
        and similar_merchant(merchant, s.merchant)
    ]
    if not holds:
        return None
    return max(holds, key=lambda s: (s.amount_minor == amount_minor, s.on, s.ref))


LOOKBACK_DAYS = max(DUPLICATE_WINDOW_DAYS, HOLD_WINDOW_DAYS) + 1  # +1 for time zones


@dataclass(frozen=True)
class Flags:
    duplicates: list[Seen]
    hold: Seen | None


def flags_for(
    ref: str,
    upload_id: str | None,
    amount_minor: int,
    currency: str,
    merchant: str | None,
    on: date,
    pending: bool,
    seen: Sequence[Seen],
) -> Flags:
    """Duplicate and hold flags for one pending proposal (amount signed, money out negative)."""
    others = [s for s in seen if s.ref != ref and (upload_id is None or s.upload_id != upload_id)]
    hold = None if pending else find_hold(amount_minor, currency, merchant, on, others)
    duplicates: list[Seen] = []
    for s in find_duplicates(amount_minor, currency, merchant, on, others):
        if (hold is None or s.ref != hold.ref) and all(s.ref != d.ref for d in duplicates):
            duplicates.append(s)  # the hold it replaces is not a duplicate; each record once
    return Flags(duplicates=duplicates, hold=hold)


@dataclass(frozen=True)
class DueBill:
    id: str
    name: str
    amount_minor: int | None
    currency: str
    due_on: date  # the bill's current (possibly overdue) due date


def find_bill(
    amount_minor: int, currency: str, merchant: str | None, on: date, bills: Sequence[DueBill]
) -> tuple[DueBill, bool] | None:
    """The bill a payment screenshot most likely pays, and whether to pre-tick "This pays your
    ... bill": a bill in the same currency due within 10 days of the payment, matched by a
    similar name (pre-ticked when the amount matches too, or the bill has no set amount) or
    else by the exact amount (offered, not ticked). Recording the
    payment against the bill keeps it from being counted twice (SPEC §6, D-016)."""
    near = [
        b for b in bills if b.currency == currency and abs((on - b.due_on).days) <= BILL_WINDOW_DAYS
    ]
    named = [b for b in near if similar_merchant(merchant, b.name)]
    if named:
        best = min(named, key=lambda b: (b.amount_minor != amount_minor, abs((on - b.due_on).days)))
        # Pre-ticked only when the amount fits too: an Uber Eats order is not the Uber One bill.
        return best, best.amount_minor in (None, amount_minor)
    same = [b for b in near if b.amount_minor == amount_minor]
    if same:
        return min(same, key=lambda b: abs((on - b.due_on).days)), False
    return None
