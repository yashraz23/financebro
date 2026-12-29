"""The Skeptic's code check (SPEC §3 "The Skeptic runs code first"; §2 rule 1).

Every amount in an answer must match a number the Coach was given: a tool result, something the
person said, or a memory. Amounts may be rounded to a whole unit ("about $1,140" for 114,050) but
never worked out: a sum, a difference or an estimate the model made up fails the check. Answers are
checked a sentence at a time, before each sentence is shown.
"""

import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

from money.currency import minor_unit_exponent
from money.parse import parse_amount_text

# An amount with a currency sign or code next to it: "$1,140.00", "€12", "1,140 USD", "-$45".
_AMOUNT = re.compile(
    r"(?:[$€£¥₹₩]|\b(?:USD|EUR|GBP|INR|JPY|CAD|AUD|CHF|MXN|BRL|KRW)\b)\s?-?\d[\d,]*(?:\.\d+)?"
    r"|\d[\d,]*(?:\.\d+)?\s?(?:[$€£¥₹₩]|\b(?:USD|EUR|GBP|INR|JPY|CAD|AUD|CHF|MXN|BRL|KRW|dollars?|euros?|pounds?|rupees?)\b)",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")


def amounts_in(text: str, currency: str | None) -> list[tuple[int, str]]:
    """(minor units, currency) for every amount written in the text."""
    found = []
    for match in _AMOUNT.finditer(unicodedata.normalize("NFKC", text)):
        raw = re.sub(r"(?i)\s?(dollars?|euros?|pounds?|rupees?)$", "", match.group(0))
        word = match.group(0).lower()
        hint = currency
        if "euro" in word:
            hint = "EUR"
        elif "pound" in word:
            hint = "GBP"
        elif "rupee" in word:
            hint = "INR"
        parsed = parse_amount_text(raw, hint) or parse_amount_text(
            raw, None
        )  # "€12" for a USD user
        if parsed is not None and parsed.currency:
            found.append((parsed.minor, parsed.currency))
    return found


def collect(value: Any, currency: str | None, into: set[tuple[int, str]]) -> None:
    """Every money figure in a tool result: keys ending in _minor (and per-day balance lists)."""
    if isinstance(value, Mapping):
        cur = value.get("currency") if isinstance(value.get("currency"), str) else currency
        for key, item in value.items():
            if isinstance(item, int) and not isinstance(item, bool) and key.endswith("_minor"):
                if cur:
                    into.add((abs(item), cur))
            elif key in ("expected", "cautious") and isinstance(item, list):
                for v in item:
                    if isinstance(v, int) and cur:
                        into.add((abs(v), cur))
            else:
                collect(item, cur, into)
    elif isinstance(value, list):
        for item in value:
            collect(item, currency, into)


class Grounding:
    def __init__(self, currency: str | None) -> None:
        self.currency = currency
        self.known: set[tuple[int, str]] = set()

    def add_text(self, texts: Iterable[str]) -> None:
        for t in texts:
            self.known.update(amounts_in(t, self.currency))

    def add_result(self, result: Any) -> None:
        collect(result, self.currency, self.known)

    def ok(self, minor: int, currency: str) -> bool:
        try:
            unit = 10 ** minor_unit_exponent(currency)
        except Exception:
            return False
        return any(c == currency and abs(minor - k) < unit for k, c in self.known)

    def ungrounded(self, sentence: str) -> list[tuple[int, str]]:
        return [a for a in amounts_in(sentence, self.currency) if not self.ok(*a)]


def split_sentences(buffer: str) -> tuple[list[str], str]:
    """Complete sentences (with their trailing space) and the unfinished rest."""
    parts: list[str] = []
    last = 0
    for match in _SENTENCE_END.finditer(buffer):
        parts.append(buffer[last : match.end()])
        last = match.end()
    return parts, buffer[last:]
