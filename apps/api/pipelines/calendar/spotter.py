"""Which calendar events are bills (SPEC §3 Bill Spotter, §7.3; §2 rules 1, 5, 8; DECISIONS D-022).

Code does almost everything. An event reaches the model only if its title or description has a bill
word or an amount, and only its cleaned title is sent (no description, no links, emails or phone
numbers). The model only classifies: is it a bill, and its type. The suggestion's name is the
cleaned title, its amount is the single amount written in the event (several or none: left blank,
rule 8), and its repeat and next date come from the event's own schedule. Invitations from other
people are skipped (calendar spam is a known phishing route). Without the strict model key a word
list stands in, so it works everywhere.
"""

import json
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from core.llm import OpenRouter, Usage
from core.prompts import load_prompt
from money.parse import parse_amount_text
from pipelines.calendar.ics import Event

BATCH = 25
TYPES = (
    "housing", "utilities", "insurance", "card_payment", "loan", "childcare",
    "medical", "education", "subscription", "tax", "other",
)  # fmt: skip

# Word -> bill type. Matching any of these (or an amount) is what lets an event be considered.
KEYWORDS: dict[str, str] = {
    "rent": "housing", "mortgage": "housing", "hoa": "housing",
    "electric": "utilities", "electricity": "utilities", "water": "utilities",
    "gas bill": "utilities", "utility": "utilities", "utilities": "utilities",
    "internet": "utilities", "phone bill": "utilities", "broadband": "utilities",
    "insurance": "insurance", "premium": "insurance",
    "credit card": "card_payment", "card payment": "card_payment", "statement": "card_payment",
    "loan": "loan", "car payment": "loan", "student loan": "loan", "installment": "loan",
    "daycare": "childcare", "childcare": "childcare", "nanny": "childcare",
    "tuition": "education", "school fees": "education",
    "subscription": "subscription", "membership": "subscription", "renewal": "subscription",
    "tax": "tax", "estimated tax": "tax",
    "bill": "other", "payment": "other", "pay": "other", "due": "other", "invoice": "other",
}  # fmt: skip
# Words that only suggest a bill when the event also states an amount.
WEAK = {"pay", "payment", "due", "statement", "water", "electric", "renewal", "premium"}
_WORDS = re.compile(
    r"\b(" + "|".join(sorted((re.escape(k) for k in KEYWORDS), key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)
_URL = re.compile(r"(https?://|www\.)\S+|\S*[A-Za-z0-9-]\.[A-Za-z]{2,}\S*")
_EMAIL = re.compile(r"\S+@\S+")
_PHONE = re.compile(r"\+?\d[\d\s().-]{6,}\d")
_AMOUNT = re.compile(
    r"(?:[$€£¥₹]\s?\d[\d,.]*|\d[\d,.]*\s?(?:[$€£¥₹]|usd|eur|gbp|inr|jpy|cad|aud)\b)", re.I
)


@dataclass(frozen=True)
class Candidate:
    ref: int
    event: Event
    name: str  # cleaned title, what the suggestion is called
    amount_minor: int | None
    currency: str | None
    keyword_type: str | None  # the word list's guess


@dataclass(frozen=True)
class Verdict:
    is_bill: bool
    type: str


class Spotter(Protocol):
    def classify(
        self, items: Sequence[Candidate]
    ) -> tuple[dict[int, Verdict] | None, Usage | None]: ...


def _type_of(words: Sequence[str]) -> str:
    """The most specific type named: "Pay rent" is housing, not just a payment."""
    kinds = [KEYWORDS[w.lower()] for w in words]
    return next((k for k in kinds if k != "other"), "other")


def clean_name(summary: str) -> str:
    text = unicodedata.normalize("NFKC", summary)
    text = "".join(ch for ch in text if unicodedata.category(ch)[0] != "C")
    for pattern in (_URL, _EMAIL, _PHONE):
        text = pattern.sub(" ", text)
    text = text.replace("@", " ")
    return " ".join(text.split())[:60].strip(" -:|,.")


def _amount(event: Event, home_currency: str | None) -> tuple[int | None, str | None]:
    """The one amount the event states, or blank (none, or several that disagree: rule 8)."""
    found: set[tuple[int, str]] = set()
    for text in (event.summary, event.description[:500]):
        for match in _AMOUNT.finditer(unicodedata.normalize("NFKC", text)):
            parsed = parse_amount_text(match.group(0), home_currency)
            if parsed is not None and parsed.currency:
                found.add((parsed.minor, parsed.currency))
    if len(found) == 1:
        ((amount, currency),) = found
        return amount, currency
    return None, None


def candidates(
    events: Sequence[Event], owner: str | None, home_currency: str | None
) -> list[Candidate]:
    """Events that might be bills: someone else's invitation never is."""
    out: list[Candidate] = []
    for event in events:
        if event.organizer and (owner is None or event.organizer != owner):
            continue  # an invitation from someone else
        if owner is None and event.has_attendees:
            continue
        words = _WORDS.findall(f"{event.summary} {event.description[:500]}")
        amount, currency = _amount(event, home_currency)
        if not words and amount is None:
            continue
        name = clean_name(event.summary)
        if not name:
            continue
        guess = _type_of(words) if words else None
        out.append(Candidate(len(out), event, name, amount, currency, guess))
    return out


class KeywordSpotter:
    """Stands in for the model: a bill word in the title makes it a bill."""

    def classify(
        self, items: Sequence[Candidate]
    ) -> tuple[dict[int, Verdict] | None, Usage | None]:
        verdicts = {}
        for c in items:
            words = [w.lower() for w in _WORDS.findall(c.name)]
            strong = any(w not in WEAK for w in words)
            # "Pay", "due" or "water" alone isn't a bill; with a stated amount it probably is.
            verdicts[c.ref] = Verdict(
                strong or (bool(words) and c.amount_minor is not None), _type_of(words)
            )
        return verdicts, None


SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "ref": {"type": "integer"},
                    "is_bill": {"type": "boolean"},
                    "type": {"type": "string", "enum": list(TYPES)},
                },
                "required": ["ref", "is_bill", "type"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}


class OpenRouterSpotter:
    def __init__(self, client: OpenRouter) -> None:
        self._client = client

    def classify(
        self, items: Sequence[Candidate]
    ) -> tuple[dict[int, Verdict] | None, Usage | None]:
        listing = "\n".join(f"{c.ref}. {c.name}" for c in items)
        reply = self._client.chat(
            "spotter",
            [
                {"role": "system", "content": load_prompt("spotter")},
                {"role": "user", "content": f"Titles:\n{listing}"},
            ],
            SCHEMA,
            30.0,
        )
        if reply.content is None:
            return None, reply.usage
        try:
            raw = json.loads(reply.content)["items"]
        except (ValueError, KeyError, TypeError):
            return None, reply.usage
        rows = [i for i in raw if isinstance(i, dict)] if isinstance(raw, list) else []
        rows = [i for i in rows if type(i.get("ref")) is int]  # not a bool, a float or a list
        sent = {c.ref for c in items}
        times = Counter(i["ref"] for i in rows)
        verdicts: dict[int, Verdict] = {}
        for item in rows:
            ref = item.get("ref")
            if not isinstance(ref, int) or ref not in sent or times[ref] != 1:
                continue  # a ref that wasn't sent, or one given twice: dropped
            kind = item.get("type")
            verdicts[ref] = Verdict(item.get("is_bill") is True, kind if kind in TYPES else "other")
        return verdicts, reply.usage
