"""The writer model phrases a low-balance notice (SPEC §7.3 step 4; DECISIONS D-020).

It never sees a name or a number: it gets placeholders ({bill}, {amount}, {low_amount}, ...) and
writes words around them. Code rejects any reply with a digit, a number word, a currency, a link,
an unknown placeholder, a required one missing, or words that assume a job or joke about money,
then puts the money core's own figures into the placeholders. Anything doubtful, and any error,
falls back to the template. Only in-app text is written this way; lock screens and emails use the
fixed short texts.
"""

import json
import re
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
    r"|eighty|ninety|hundred|thousand|million|billion|dozen|half|double|twice|triple|couple"
    r"|first|second|third)\b",
    re.IGNORECASE,
)
_FORBIDDEN = re.compile(
    r"\d|[$€£¥₹₩]|https?:|www\.|\.(com|org|net|io|co)\b|@|\b[A-Z]{3}\b"
    r"|\b(payday|paycheck|salary|broke|yikes|lol|oops|haha|cheers)\b",
    re.IGNORECASE,
)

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
        bare = _PLACEHOLDER.sub(" ", part)
        if _FORBIDDEN.search(bare) or _NUMBER_WORDS.search(bare) or "{" in bare or "}" in bare:
            return False
        if any(name not in available for name in _PLACEHOLDER.findall(part)):
            return False
    used = _PLACEHOLDER.findall(body)
    return (
        all(used.count(name) == 1 for name in REQUIRED.get(variant, ()))
        and len(fill(title, slots)) <= TITLE_MAX
    )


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
