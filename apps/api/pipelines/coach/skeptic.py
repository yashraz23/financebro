"""The Skeptic's code check (SPEC §3 "The Skeptic runs code first"; §2 rule 1; DECISIONS D-023).

Every amount in an answer must match a number the Coach was given: a tool result, something the
person said, or a memory. Amounts may be rounded to a whole unit ("about $1,140" for 114,050) but
never worked out: a sum, a difference or an estimate fails the check. Answers are checked a
sentence at a time, before each sentence is shown.

It fails closed: anything that looks like an amount but can't be read exactly (an unfamiliar
format, a "k" or "M" suffix, a sign the person's currency doesn't use) counts as unchecked, never
as "no amount". Bare numbers of 4 or more digits (or with thousands commas) are treated as amounts
in the person's currency; years, dates and small counts are not.
"""

import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

from money.currency import minor_unit_exponent
from money.parse import parse_amount_text

_CODES = "USD|EUR|GBP|INR|JPY|CAD|AUD|CHF|MXN|BRL|KRW|CNY|NZD|SGD|HKD|ZAR|SEK|NOK|DKK|RS"
_WORDS = r"dollars?|bucks?|euros?|pounds?|quid|rupees?|yen"
_NUM = r"\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d+)?|\d[\d.,']*\d|\d"
_SUFFIX = r"(?:\s?(?:k|m|mn|bn|thousand|million|billion)\b)?"
_AMOUNT = re.compile(
    rf"(?:[$€£¥₹₩]|\b(?:{_CODES})\s?|\b[A-Z]{{1,2}}\$)\s?-?(?:{_NUM}){_SUFFIX}"
    rf"|(?:{_NUM}){_SUFFIX}\s?(?:[$€£¥₹₩]|(?:{_CODES})\b|\b(?:{_WORDS})\b)",
    re.IGNORECASE,
)
# A bare number that could be money: thousands commas, or 4+ digits that aren't a year.
_BARE = re.compile(
    r"(?<![\w.,/$€£¥₹₩:])"
    r"(\d{1,3}(?:[, \u00a0\u202f]\d{3})+(?:\.\d+)?|\d{4,}(?:\.\d+)?)"
    r"(?![\w/:]|\.\d)"
)
_LABEL = re.compile(
    r"(?i)\b(form|forms|schedule|publication|pub\.?|line|lines|part|page|chapter|section|"
    r"notice|letter|code|zip|no\.?|#)\s*$"
)
_FORM_NUMBERS = frozenset(
    {"1040", "1098", "1099", "1095", "2441", "4868", "5329", "8606", "8812", "8863", "8949", "8962"}
)
_YEARISH = re.compile(
    r"(?i)\b(in|by|since|until|till|year|of|from|to|for|before|after|through|during|tax|"
    r"jan\w*|feb\w*|mar\w*|apr\w*|may|jun\w*|jul\w*|aug\w*|sep\w*|oct\w*|nov\w*|dec\w*)"
    r"(?:\.?\s+\d{1,2}(?:st|nd|rd|th)?)?\W*$"
)
_ISO_DATE = re.compile(r"^-\d\d-\d\d")
_NUMBER_WORDS = re.compile(
    r"(?i)\b(one|two|three|four|five|six|seven|eight|nine|ten|twenty|thirty|forty|fifty|hundred|"
    r"thousand|million|a few|several|a couple of)\b[\w\s-]{0,30}\b(dollars?|bucks|euros?|pounds?|"
    r"rupees?|grand)\b"
)
_SUFFIXED = re.compile(r"(?i)\d\s?(k|m|mn|bn|thousand|million|billion)\b")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")
UNREADABLE = (-1, "?")  # an amount that couldn't be read exactly: never grounded


def _hint_from(word: str, currency: str | None) -> str | None:
    w = word.lower()
    if "euro" in w or "€" in w:
        return "EUR"
    if "pound" in w or "quid" in w or "£" in w:
        return "GBP"
    if "rupee" in w or "₹" in w or re.search(r"\brs\b", w):
        return "INR"
    if "yen" in w or "¥" in w:
        return "JPY"
    return currency


def _read(raw: str, currency: str | None) -> tuple[int, str]:
    if _SUFFIXED.search(raw):
        return UNREADABLE  # "$1.1k": never checked as $1.10 or $1,100 by guesswork
    hint = _hint_from(raw, currency)
    cleaned = re.sub(rf"(?i)\s?\b({_WORDS})\b", "", raw)
    cleaned = re.sub(r"(?i)\brs\b\.?\s?", "₹", cleaned)
    cleaned = re.sub(r"(?i)^([A-Z]{3})(?=\d)", r"\1 ", cleaned)
    parsed = parse_amount_text(cleaned, hint)
    if parsed is None and re.match(r"^\s*-?\$", cleaned):
        parsed = parse_amount_text(cleaned, "USD")  # a bare "$" is US dollars (IRS figures, too)
    if parsed is None or not parsed.currency:
        return UNREADABLE
    return parsed.minor, parsed.currency


def amounts_in(text: str, currency: str | None) -> list[tuple[int, str]]:
    """(minor units, currency) for every amount written in the text. Anything that looks like an
    amount but can't be read exactly comes back as UNREADABLE."""
    norm = "".join(
        ch for ch in unicodedata.normalize("NFKC", text) if unicodedata.category(ch) != "Cf"
    )
    found: list[tuple[int, str]] = []
    if _NUMBER_WORDS.search(norm):
        found.append(UNREADABLE)  # "two thousand dollars": never read, so never shown unchecked
    for i, ch in enumerate(norm):  # a currency sign the reader doesn't know, next to a number
        if unicodedata.category(ch) == "Sc" and ch not in "$€£¥₹₩":
            near = norm[max(0, i - 2) : i + 3]
            if any(c.isdigit() for c in near):
                found.append(UNREADABLE)
    spans: list[tuple[int, int]] = []
    for match in _AMOUNT.finditer(norm):
        spans.append(match.span())
        found.append(_read(match.group(0), currency))
    for match in _BARE.finditer(norm):
        if any(a <= match.start() < b for a, b in spans):
            continue
        digits = match.group(1)
        before = norm[max(0, match.start() - 16) : match.start()]
        is_year = re.fullmatch(r"(19|20)\d\d", digits) is not None
        if is_year and (_YEARISH.search(before) or _ISO_DATE.match(norm[match.end() :])):
            continue  # "in 2027", "tax year 2025", "Jan 7, 2027", "2027-01-15": a year
        if digits in _FORM_NUMBERS or _LABEL.search(
            norm[max(0, match.start() - 16) : match.start()]
        ):
            continue  # "Form 1040", "Publication 5307", "line 1234": a name, not money
        if not currency:
            found.append(UNREADABLE)
            continue
        parsed = parse_amount_text(digits, currency)
        found.append((parsed.minor, currency) if parsed else UNREADABLE)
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
            self.known.update(a for a in amounts_in(t, self.currency) if a != UNREADABLE)

    def add_result(self, result: Any) -> None:
        collect(result, self.currency, self.known)

    def ok(self, minor: int, currency: str) -> bool:
        if (minor, currency) == UNREADABLE:
            return False
        try:
            unit = 10 ** minor_unit_exponent(currency)
        except Exception:
            return False
        return any(c == currency and abs(minor - k) < unit for k, c in self.known)

    def ungrounded(self, sentence: str) -> list[tuple[int, str]]:
        return [a for a in amounts_in(sentence, self.currency) if not self.ok(*a)]


_THINK = re.compile(r"<think>.*?(</think>|$)", re.S | re.I)


def strip_reasoning(text: str) -> str:
    """Hidden reasoning a model may leak (<think>...</think>) never reaches the person."""
    text = _THINK.sub("", text)
    lower = text.lower()
    if "</think>" in lower:
        text = text[lower.rfind("</think>") + len("</think>") :]
    return text


def split_sentences(buffer: str) -> tuple[list[str], str]:
    """Complete sentences (with their trailing space) and the unfinished rest."""
    parts: list[str] = []
    last = 0
    for match in _SENTENCE_END.finditer(buffer):
        parts.append(buffer[last : match.end()])
        last = match.end()
    return parts, buffer[last:]
