"""Amount text to minor units (SPEC §7.1 step 3; docs/money-core.md `money.parse`).

The Screenshot Reader copies an amount exactly as shown ("$23.40", "1.234,56 €", "₹1,23,456").
Code, never the model, turns that into an integer count of minor units. Anything ambiguous gives
`None`, so the amount stays blank and the user is asked (SPEC §2 rule 8): a wrong number that
looks right is worse than an empty box.
"""

import re
import unicodedata
from dataclasses import dataclass

from money.currency import MINOR_UNIT_EXPONENTS

MAX_MINOR = 10**13
MAX_TEXT = 64

# Symbols and abbreviations as they appear on screen. One code = unambiguous; several = the
# currency must come from the hint. Longest markers are matched first ("US$" before "$").
SYMBOLS: dict[str, tuple[str, ...]] = {
    "US$": ("USD",),
    "C$": ("CAD",),
    "CA$": ("CAD",),
    "A$": ("AUD",),
    "AU$": ("AUD",),
    "NZ$": ("NZD",),
    "HK$": ("HKD",),
    "S$": ("SGD",),
    "R$": ("BRL",),
    "MX$": ("MXN",),
    "NT$": ("TWD",),
    "$": ("USD", "CAD", "AUD", "NZD", "MXN", "SGD", "HKD", "TWD", "COP", "ARS", "CLP"),
    "€": ("EUR",),
    "£": ("GBP", "EGP"),
    "₹": ("INR",),
    "Rs.": ("INR", "PKR", "LKR", "NPR"),
    "Rs": ("INR", "PKR", "LKR", "NPR"),
    "¥": ("JPY", "CNY"),
    "円": ("JPY",),
    "元": ("CNY",),
    "₩": ("KRW",),
    "₦": ("NGN",),
    "₱": ("PHP",),
    "₺": ("TRY",),
    "₪": ("ILS",),
    "₫": ("VND",),
    "฿": ("THB",),
    "₴": ("UAH",),
    "zł": ("PLN",),
    "Kč": ("CZK",),
    "Ft": ("HUF",),
    "RM": ("MYR",),
    "Rp": ("IDR",),
    "KSh": ("KES",),
    "Fr.": ("CHF",),
    "kr.": ("SEK", "NOK", "DKK", "ISK"),
    "kr": ("SEK", "NOK", "DKK", "ISK"),
}
_MARKERS = sorted(SYMBOLS, key=len, reverse=True)


def _digit_lookalike(ch: str) -> bool:
    """A character that only becomes a digit by normalising: superscripts, subscripts, circled or
    parenthesised digits, fractions. Full-width digits are fine."""
    if ch.isascii():
        return False
    folded = unicodedata.normalize("NFKC", ch)
    return any(c.isdigit() for c in folded) and not unicodedata.decomposition(ch).startswith(
        "<wide>"
    )


_DASHES = dict.fromkeys(map(ord, "\u2212\u2012\u2013\u2014\ufe63\uff0d"), "-")
_GROUP_ONLY = re.compile(r"[ '\u2019\u2009\u202f]")  # spaces and apostrophes only group digits
_NUMBER = re.compile(r"[0-9][0-9.,' \u2019\u2009\u202f]*[0-9]|[0-9]")


@dataclass(frozen=True)
class ParsedAmount:
    minor: int  # magnitude, never negative
    currency: str
    negative: bool  # the text showed a minus sign or parentheses


def parse_amount_text(text: str | None, currency_hint: str | None = None) -> ParsedAmount | None:
    """Minor units, currency and sign from amount text, or `None` if anything is unclear."""
    if text is None:
        return None
    hint = currency_hint.upper() if currency_hint else None
    if hint is not None and hint not in MINOR_UNIT_EXPONENTS:
        return None
    if any(_digit_lookalike(ch) for ch in text):
        return None  # "$12⁹⁹" would normalise to "$1299": refuse rather than misread
    s = unicodedata.normalize("NFKC", text).translate(_DASHES).strip()
    if not s or len(s) > MAX_TEXT:
        return None

    paren = s.startswith("(") and s.endswith(")")  # accounting style: (12.00) is minus 12.00
    if paren:
        s = s[1:-1].strip()
    s, sign = _take_sign(s)
    if sign is None:
        return None  # more than one sign
    s, candidates = _take_currency(s)
    if candidates is None:
        return None  # a currency marker we don't know, two that disagree, or extra words
    # A sign can also sit between the symbol and the number: "$-5.00".
    s, inner = _take_sign(s)
    if inner is None or (inner and sign) or (paren and (sign or inner)):
        return None  # "-$-5", "(-$5)": said twice, refuse rather than guess
    negative = paren or "-" in (sign, inner)

    currency = _resolve(candidates, hint)
    if currency is None or not _NUMBER.fullmatch(s):
        return None
    minor = _digits_to_minor(s, MINOR_UNIT_EXPONENTS[currency])
    if minor is None or minor > MAX_MINOR:
        return None
    return ParsedAmount(minor=minor, currency=currency, negative=negative)


def _take_sign(s: str) -> tuple[str, str | None]:
    """Strip one leading or trailing + or -. The sign is "" when there is none and None when
    there is more than one."""
    found = ""
    if s[:1] in "+-" and s:
        found, s = s[0], s[1:].strip()
    if s[-1:] in "+-" and s:
        if found:
            return s, None
        found, s = s[-1], s[:-1].strip()
    if s[:1] in "+-" and s:
        return s, None
    return s, found


def _take_currency(s: str) -> tuple[str, tuple[str, ...] | None]:
    """Remove the currency code or symbol at either end. () means none was shown; None means it
    can't be read (unknown marker, two that disagree, or anything that isn't part of a number)."""
    found: tuple[str, ...] = ()
    for end in ("start", "end"):
        marker = _marker_at(s, end)
        if marker is None:
            continue
        token, codes = marker
        if found:
            # "$23.40 USD" (PayPal style) is fine when the two agree; "$23.40 EUR" is not.
            codes = tuple(c for c in found if c in codes)
            if len(codes) != 1:
                return s, None
        s = (s[len(token) :] if end == "start" else s[: -len(token)]).strip()
        found = codes
    if re.search(r"[^\d.,' \u2019\u2009\u202f+-]", s):
        return s, None  # letters or symbols left over: unknown currency or extra words
    return s, found


def _marker_at(s: str, end: str) -> tuple[str, tuple[str, ...]] | None:
    code = re.match(r"^([A-Za-z]{3})(?![A-Za-z])", s) if end == "start" else None
    if end == "end":
        code = re.search(r"(?<![A-Za-z])([A-Za-z]{3})$", s)
    if code and code.group(1).upper() in MINOR_UNIT_EXPONENTS:
        return code.group(1), (code.group(1).upper(),)
    for token in _MARKERS:
        if (end == "start" and s.startswith(token)) or (end == "end" and s.endswith(token)):
            # A letter marker must not be the edge of a longer word ("Rspec", "Ft." is fine).
            rest = s[len(token) :] if end == "start" else s[: -len(token)]
            edge = rest[:1] if end == "start" else rest[-1:]
            if token[-1].isalpha() and end == "start" and edge.isalpha():
                continue
            if token[0].isalpha() and end == "end" and edge.isalpha():
                continue
            return token, SYMBOLS[token]
    return None


def _resolve(candidates: tuple[str, ...], hint: str | None) -> str | None:
    if not candidates:
        return hint  # no marker on screen: only the hint can say which currency
    if len(candidates) == 1:
        if hint is not None and hint != candidates[0]:
            return None  # the screen and the hint disagree
        return candidates[0]
    return hint if hint in candidates else None


def _digits_to_minor(s: str, exponent: int) -> int | None:
    seps = [ch for ch in s if ch in ".,"]
    integer, fraction = s, ""
    if "." in seps and "," in seps:
        decimal = s[max(s.rfind("."), s.rfind(",")) :][0]
        if seps.count(decimal) != 1:
            return None
        integer, fraction = s.rsplit(decimal, 1)
        group = "," if decimal == "." else "."
        if decimal in integer or group in fraction:
            return None
        integer = integer.replace(group, ",")
    elif len(seps) == 1:
        sep = seps[0]
        before, after = s.split(sep)
        if len(after) == 3 and not _GROUP_ONLY.search(after):
            # One separator then exactly three digits: thousands or a decimal point?
            if exponent == 0 or (exponent == 2 and sep == ","):
                integer = before + "," + after
            elif exponent == 3 and sep == ".":
                integer, fraction = before, after
            else:
                return None
        else:
            integer, fraction = before, after
    elif seps:
        integer = s  # the same separator several times: thousands ("1,234,567")

    if _GROUP_ONLY.search(fraction):
        return None
    if len(fraction) > exponent:
        if fraction[exponent:].strip("0"):
            return None  # more decimals than the currency has ("¥1.5", "$2.345")
        fraction = fraction[:exponent]
    units = _grouped_int(integer)
    if units is None:
        return None
    scale: int = 10**exponent
    return units * scale + int(fraction.ljust(exponent, "0") or "0")


def _grouped_int(s: str) -> int | None:
    """An integer with optional grouping (",", ".", space, apostrophe): 1,234,567 or the Indian
    1,23,45,678. Groups of any other shape are refused ("12,34.56" is not a number)."""
    parts = re.split(r"[.,' \u2019\u2009\u202f]", s)
    if not all(p.isdigit() and p.isascii() for p in parts):
        return None
    if len(parts) > 1:
        head, *rest = parts
        if head.startswith("0"):
            return None  # nobody groups 123 as "0,123"; it is a misread decimal
        western = 1 <= len(head) <= 3 and all(len(p) == 3 for p in rest)
        indian = (
            1 <= len(head) <= 2
            and len(rest) >= 2
            and all(len(p) == 2 for p in rest[:-1])
            and len(rest[-1]) == 3
        )
        if not (western or indian):
            return None
    return int("".join(parts))
