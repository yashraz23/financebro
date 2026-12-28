"""The writer model phrases a low-balance notice (SPEC §7.3 step 4; DECISIONS D-020).

It never sees a name or a number: it gets placeholders ({bill}, {amount}, {low_amount}, ...) and
writes words around them. Code rejects any reply with a digit or numeral in any script, a number
word, a currency (sign, code or name), a link, an unknown placeholder, a required one missing or
used twice, {keep} after {buffer}, or words that assume a job or joke about money, then puts the
money core's own figures into the placeholders and adds the template's own caveats. Anything
doubtful, and any error, falls back to the template. Only in-app text is written this way; lock
screens and email subjects use fixed short texts.
"""

import json
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from core.llm import OpenRouter, Usage

REQUIRED = {
    "tight": ("low_amount", "low_when", "keep", "buffer"),
    "trouble": ("keep", "buffer"),
}
TITLE_MAX, BODY_MAX = 80, 300
_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")
_NUMBER_WORDS = re.compile(
    r"\b(zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen"
    r"|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy"
    r"|eighty|ninety|hundreds?|thousands?|millions?|billions?|dozens?|half|halves|quarters?"
    r"|double|twice|triple|couple|grand|k"
    r"|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|twelfth|twentieth"
    r"|dollars?|bucks?|cents?|euros?|pounds?|pence|yen|yuan|rupees?|pesos?|francs?"
    r"|rub(?:le|el)s?|roubles?|dinars?|dirhams?|rand|kron(?:a|e|or|er)|liras?|shekels?|baht"
    r"|ringgits?|nairas?|reais|quid|bitcoins?|lakhs?|crores?|thrice|trillions?|tens|twenties"
    r"|zeroe?s|\w+(?:teenth|ieth))\b",
    re.IGNORECASE,
)
_FORBIDDEN = re.compile(
    r"\d|https?:|www\.|\w\.\w{2,}|@"
    r"|\b(payday|paycheck|salary|broke|yikes|lol|oops|haha|cheers)\b",
    re.IGNORECASE,
)
_CURRENCY_CODE = re.compile(r"\b[A-Z]{3}\b")  # case-sensitive: "USD", not "the"
_COMMON_CODES = re.compile(
    r"\b(usd|eur|gbp|inr|jpy|cny|cad|aud|chf|mxn|brl|rub|krw|sgd|hkd|nzd|zar|sek|nok|dkk)\b",
    re.IGNORECASE,
)
TITLE_PLACEHOLDERS = {"bill", "when"}  # no figure in a title: they can't be checked in place


def _has_number_or_money(text: str) -> bool:
    """Any digit in any script, fraction, numeral or currency sign."""
    for ch in text:
        if unicodedata.category(ch) == "Sc" or unicodedata.numeric(ch, None) is not None:
            return True
    return False


SCHEMA = {
    "type": "object",
    "properties": {"title": {"type": "string"}, "body": {"type": "string"}},
    "required": ["title", "body"],
    "additionalProperties": False,
}

PROMPT = (
    "You write one short notice for a personal money app, in plain, calm, everyday words. "
    "The app has already worked out every fact. Write a title (at most 8 words) and a body "
    "(1 to 3 short sentences) using ONLY these placeholders, in curly braces, for every name, "
    "amount and date: {slots}. The body must use each of these exactly once: {required}. "
    "Write no numbers, no number words, no amounts, no currency, no dates and no links of your "
    "own. Never assume the reader has a job (no 'payday' or 'salary'). No jokes about money, debt "
    "or a low balance. The situation: {situation}. Reply with JSON: title, body."
)

SITUATIONS = {
    "tight": "at their usual pace the balance gets close to, but stays above, zero before more "
    "money arrives; adding {keep} would keep their {buffer} safety buffer",
    "trouble": "at their usual pace the balance goes below zero before more money arrives; "
    "adding {keep} would keep their {buffer} safety buffer",
}


@dataclass(frozen=True)
class Phrased:
    title: str
    body: str


class Writer(Protocol):
    def phrase(
        self, variant: str, slots: Mapping[str, str | None]
    ) -> tuple[Phrased | None, Usage | None]: ...


def fill(template: str, slots: Mapping[str, str | None]) -> str:
    return _PLACEHOLDER.sub(lambda m: slots[m.group(1)] or "", template)


def check(title: str, body: str, variant: str, slots: Mapping[str, str | None]) -> bool:
    """True only if the reply is words around allowed placeholders, nothing else."""
    available = {k for k, v in slots.items() if v}
    for part, limit in ((title, TITLE_MAX), (body, BODY_MAX)):
        if not part.strip() or len(part) > limit or "\n" in part.strip():
            return False
        bare = unicodedata.normalize("NFKC", _PLACEHOLDER.sub(" ", part))  # look-alikes too
        if (
            _FORBIDDEN.search(bare)
            or _NUMBER_WORDS.search(bare)
            or _CURRENCY_CODE.search(bare)
            or _COMMON_CODES.search(bare)
            or _has_number_or_money(bare)
            or "{" in bare
            or "}" in bare
        ):
            return False
        if any(name not in available for name in _PLACEHOLDER.findall(part)):
            return False
    if any(name not in TITLE_PLACEHOLDERS for name in _PLACEHOLDER.findall(title)):
        return False
    used = _PLACEHOLDER.findall(body)
    if not all(used.count(name) == 1 for name in REQUIRED.get(variant, ())):
        return False
    if any(used.count(name) > 1 for name in ("keep", "buffer", "amount", "low_amount")):
        return False
    # Each figure stays in its role: the low point with its day, the bill's amount after the
    # bill, the amount to add before the buffer it protects.
    if "low_amount" in used and "{low_amount} {low_when}" not in body:
        return False
    if "amount" in used and ("bill" not in used or used.index("bill") > used.index("amount")):
        return False
    # "{keep} ... {buffer}": the amount to add comes before the buffer it protects, so the two
    # figures can't swap places ("set aside $100 to protect your $80").
    if "keep" in used and "buffer" in used and used.index("keep") > used.index("buffer"):
        return False
    return len(fill(title, slots)) <= TITLE_MAX


class OpenRouterWriter:
    def __init__(self, client: OpenRouter) -> None:
        self._client = client

    def phrase(
        self, variant: str, slots: Mapping[str, str | None]
    ) -> tuple[Phrased | None, Usage | None]:
        if variant not in REQUIRED:
            return None, None
        available = [f"{{{k}}}" for k, v in slots.items() if v]
        required = [f"{{{k}}}" for k in REQUIRED[variant] if slots.get(k)]
        prompt = PROMPT.format(
            slots=", ".join(available),
            required=", ".join(required),
            situation=SITUATIONS[variant],
        )
        reply = self._client.chat("writer", [{"role": "user", "content": prompt}], SCHEMA, 20.0)
        if reply.content is None:
            return None, reply.usage
        try:
            raw = json.loads(reply.content)
            title, body = str(raw["title"]).strip(), str(raw["body"]).strip()
        except (ValueError, KeyError, TypeError):
            return None, reply.usage
        if not check(title, body, variant, slots):
            return None, reply.usage
        return Phrased(fill(title, slots), fill(body, slots)), reply.usage
