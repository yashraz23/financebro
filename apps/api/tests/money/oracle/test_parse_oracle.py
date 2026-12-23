"""Oracle tests for money.parse, written from docs/money-core.md ("money.parse") alone.

Neither money/parse.py nor tests/money/test_parse.py was read. Every expected value comes from
the contract's numbered rules and goldens (each test names its rule), the ISO exponent table in
money/currency.py, or plain facts about currency symbols that the contract leans on (for example
that GBP is one of the codes written with the shared symbol "£" and EUR is not one of "$").
Non-ASCII characters are built with chr() so this file stays ASCII (ruff RUF001).
"""

import itertools
import string
import unicodedata
from typing import NamedTuple

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from money.currency import MINOR_UNIT_EXPONENTS, minor_unit_exponent
from money.parse import MAX_MINOR, ParsedAmount, parse_amount_text

SETTINGS = settings(max_examples=200, deadline=None)

EURO = chr(0x20AC)
RUPEE = chr(0x20B9)
YEN = chr(0x00A5)
POUND = chr(0x00A3)
FULL_WIDTH_YEN = chr(0xFFE5)
HALF = chr(0x00BD)  # VULGAR FRACTION ONE HALF; NFKC turns it into "1", FRACTION SLASH, "2"
MINUS = chr(0x2212)  # MINUS SIGN, as in the golden "<minus>$23.40 USD"
NBSP = chr(0x00A0)  # NO-BREAK SPACE
NNBSP = chr(0x202F)  # NARROW NO-BREAK SPACE
# Unicode minus/dash characters (rule 1): minus sign, figure dash, en dash, em dash, small
# hyphen-minus, full-width hyphen-minus.
DASHES = tuple(chr(c) for c in (0x2212, 0x2012, 0x2013, 0x2014, 0xFE63, 0xFF0D))
# Zeros of digit sets that NFKC leaves alone (Arabic-Indic, extended Arabic-Indic, Devanagari,
# Bengali, Thai). Python's int() accepts every one of them; rule 1 refuses them.
FOREIGN_ZEROS = (0x0660, 0x06F0, 0x0966, 0x09E6, 0x0E50)

CODES = sorted(MINOR_UNIT_EXPONENTS)
JUNK_HINTS = ("XYZ", "RUB", "BTC", "EURO", "US")  # RUB is real ISO but not in the table

# --------------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------------


def amt(minor: int, currency: str, negative: bool = False) -> ParsedAmount:
    return ParsedAmount(minor=minor, currency=currency, negative=negative)


def check(text: str | None, hint: str | None, expected: ParsedAmount | None) -> None:
    got = parse_amount_text(text, hint)
    assert got == expected
    if got is not None:
        assert type(got.minor) is int
        assert type(got.negative) is bool


def nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def to_full_width(text: str) -> str:
    """ASCII '!'..'~' to their full-width forms, space to IDEOGRAPHIC SPACE (NFKC undoes it)."""
    out = []
    for ch in text:
        if ch == " ":
            out.append(chr(0x3000))
        elif "!" <= ch <= "~":
            out.append(chr(ord(ch) + 0xFEE0))
        else:
            out.append(ch)
    return "".join(out)


def in_script(text: str, zero: int) -> str:
    """Rewrite the ASCII digits of `text` in the digit set whose zero is `zero`."""
    return "".join(chr(zero + int(c)) if "0" <= c <= "9" else c for c in text)


class Style(NamedTuple):
    group: str
    decimal: str
    indian: bool = False


STYLES = (
    Style(",", "."),  # 1,234,567.89
    Style(".", ","),  # 1.234.567,89
    Style(" ", ","),  # 1 234 567,89
    Style(" ", "."),  # 1 234 567.89
    Style("'", "."),  # 1'234'567.89
    Style(",", ".", indian=True),  # 12,34,567.89
    Style("", "."),  # 1234567.89
    Style("", ","),  # 1234567,89
)
US = STYLES[0]


def group_digits(digits: str, sep: str, indian: bool = False) -> str:
    if not sep:
        return digits
    parts: list[str] = []
    if indian and len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        return sep.join([head, *parts, tail])
    while len(digits) > 3:
        parts.insert(0, digits[-3:])
        digits = digits[:-3]
    return sep.join([digits, *parts])


def format_number(minor: int, exponent: int, style: Style) -> str:
    units, frac = divmod(minor, 10**exponent)
    text = group_digits(str(units), style.group, style.indian)
    if exponent:
        text += style.decimal + str(frac).zfill(exponent)
    return text


class Marker(NamedTuple):
    kind: str  # none | prefix_code | suffix | prefix_symbol | symbol_code
    prefix: str = ""
    suffix: str = ""
    needs_hint: bool = False


# Symbol markers whose currency the contract fixes: one-code symbols name their code; shared
# symbols only with the hint (USD for "$", JPY for "¥" and "Rs." for INR are goldens).
SYMBOL_MARKERS: dict[str, tuple[Marker, ...]] = {
    "USD": (
        Marker("prefix_symbol", "US$"),
        Marker("prefix_symbol", "$", needs_hint=True),
        Marker("symbol_code", "$", " USD"),
    ),
    "EUR": (
        Marker("prefix_symbol", EURO),
        Marker("suffix", suffix=f" {EURO}"),
        Marker("symbol_code", EURO, " EUR"),
    ),
    "INR": (
        Marker("prefix_symbol", RUPEE),
        Marker("prefix_symbol", "Rs. ", needs_hint=True),
    ),
    "JPY": (
        Marker("prefix_symbol", YEN, needs_hint=True),
        Marker("symbol_code", YEN, " JPY"),
    ),
    "CNY": (Marker("prefix_symbol", YEN, needs_hint=True),),
    "GBP": (
        Marker("prefix_symbol", POUND, needs_hint=True),
        Marker("symbol_code", POUND, " GBP"),
    ),
    "SEK": (Marker("suffix", suffix=" kr", needs_hint=True),),
}

# Rule 2 sign placements per marker kind; the first form of each is unsigned.
SIGN_FORMS: dict[str, tuple[str, ...]] = {
    "none": ("{n}", "-{n}", "+{n}", "{n}-", "{n}+", "({n})"),
    "prefix_symbol": ("{p}{n}", "-{p}{n}", "+{p}{n}", "{p}-{n}", "{p}+{n}", "({p}{n})"),
    "suffix": ("{n}{s}", "-{n}{s}", "+{n}{s}"),
    "prefix_code": ("{p}{n}",),
    "symbol_code": ("{p}{n}{s}", "-{p}{n}{s}"),
}


def markers_for(code: str) -> tuple[Marker, ...]:
    return (
        Marker("none", needs_hint=True),
        Marker("prefix_code", f"{code} "),
        Marker("suffix", suffix=f" {code}"),
        *SYMBOL_MARKERS.get(code, ()),
    )


class Shown(NamedTuple):
    text: str
    hint: str | None
    expected: ParsedAmount
    marker: Marker


minors = st.one_of(st.integers(0, 10**6), st.integers(0, MAX_MINOR))
hints = st.one_of(st.none(), st.sampled_from(CODES), st.sampled_from(JUNK_HINTS))


@st.composite
def shown_amounts(draw: st.DrawFn, signed: bool = True) -> Shown:
    """An amount formatted the way a screen might show it, and what the contract says it is."""
    code = draw(st.sampled_from(CODES))
    exponent = minor_unit_exponent(code)
    minor = draw(minors)
    style = draw(st.sampled_from(STYLES))
    number = format_number(minor, exponent, style)
    if exponent == 3 and style.decimal == "," and "." not in number:
        # Rule 4: a lone "," followed by three digits is never a 3-decimal currency's point.
        number = format_number(minor, exponent, US)
    marker = draw(st.sampled_from(markers_for(code)))
    forms = SIGN_FORMS[marker.kind] if signed else SIGN_FORMS[marker.kind][:1]
    form = draw(st.sampled_from(forms))
    text = form.format(p=marker.prefix, n=number, s=marker.suffix)
    hint = code if marker.needs_hint else draw(st.sampled_from([None, code]))
    negative = "-" in form or "(" in form
    return Shown(text, hint, amt(minor, code, negative), marker)


def assert_well_formed(text: str, hint: str | None) -> None:
    got = parse_amount_text(text, hint)
    if got is None:
        return
    assert isinstance(got, ParsedAmount)
    assert type(got.minor) is int
    assert 0 <= got.minor <= MAX_MINOR
    assert type(got.negative) is bool
    assert got.currency in MINOR_UNIT_EXPONENTS
    if hint is not None:
        # A code or symbol never overrides a hint: it either agrees with it or gives None.
        assert got.currency == hint
    assert 0 < len(text) <= 64


# --------------------------------------------------------------------------------------------
# Shape and goldens
# --------------------------------------------------------------------------------------------


def test_max_minor_is_ten_to_the_thirteenth() -> None:
    assert MAX_MINOR == 10**13


def test_parsed_amount_fields() -> None:
    got = parse_amount_text("$23.40", "USD")
    assert got is not None
    assert (got.minor, got.currency, got.negative) == (2340, "USD", False)
    assert got == ParsedAmount(2340, "USD", False)
    # currency_hint defaults to None.
    assert parse_amount_text("USD 23.40") == amt(2340, "USD")


GOLDENS: list[tuple[str, str | None, ParsedAmount | None]] = [
    ("$23.40", "USD", amt(2340, "USD")),
    ("$23.40", None, None),
    ("US$23.40", None, amt(2340, "USD")),
    (f"{EURO}1.234,56", None, amt(123456, "EUR")),
    (f"1 234,56 {EURO}", None, amt(123456, "EUR")),
    (f"{RUPEE}1,23,456.78", None, amt(12345678, "INR")),
    ("Rs. 450", "INR", amt(45000, "INR")),
    ("-$5.00", "USD", amt(500, "USD", True)),
    ("$-5.00", "USD", amt(500, "USD", True)),
    ("5.00-", "USD", amt(500, "USD", True)),
    ("($12.00)", "USD", amt(1200, "USD", True)),
    ("(-$5)", "USD", None),
    (f"{YEN}1,234", "JPY", amt(1234, "JPY")),
    (f"{YEN}1.5", "JPY", None),
    ("KWD 1.234", None, amt(1234, "KWD")),
    ("1,234", "USD", amt(123400, "USD")),
    ("1.234", "EUR", None),
    (f"{EURO}23.40", "USD", None),
    (f"{MINUS}$23.40 USD", None, amt(2340, "USD", True)),
    ("$23.40 EUR", None, None),
    ("12,34.56", None, None),
    ("Total $5", None, None),
]


@pytest.mark.parametrize(("text", "hint", "expected"), GOLDENS)
def test_contract_golden(text: str, hint: str | None, expected: ParsedAmount | None) -> None:
    check(text, hint, expected)


@pytest.mark.parametrize(
    ("text", "hint"),
    [
        # The None goldens stay None whatever the hint is.
        ("(-$5)", None),
        ("(-$5)", "USD"),
        (f"{YEN}1.5", None),  # (with CNY it is 150: CNY has two decimals)
        ("1.234", "USD"),
        ("$23.40 EUR", "EUR"),
        ("$23.40 EUR", "USD"),
        ("12,34.56", "USD"),
        ("12,34.56", "INR"),
        ("12,34.56", "EUR"),
        ("Total $5", "USD"),
    ],
)
def test_contract_golden_none_whatever_the_hint(text: str, hint: str | None) -> None:
    check(text, hint, None)


# --------------------------------------------------------------------------------------------
# Rule 1: length, NFKC, minus/dash characters, ASCII digits, unknown hint
# --------------------------------------------------------------------------------------------


def test_rule1_none_and_empty() -> None:
    check(None, None, None)
    check(None, "USD", None)
    check("", None, None)
    check("", "USD", None)


def test_rule1_longer_than_64_characters() -> None:
    # Rule 4 allows extra zero decimals, so valid text can be made any length.
    at_limit = "$5." + "0" * 61
    over = "$5." + "0" * 62
    assert (len(at_limit), len(over)) == (64, 65)
    check(at_limit, "USD", amt(500, "USD"))
    check(over, "USD", None)
    check("5." + "0" * 62, "USD", amt(500, "USD"))  # 64 characters
    check("5." + "0" * 63, "USD", None)  # 65 characters


@pytest.mark.parametrize(
    ("ascii_text", "hint", "expected"),
    [
        ("$23.40", "USD", amt(2340, "USD")),
        ("USD 23.40", None, amt(2340, "USD")),
        ("1,234.56", "USD", amt(123456, "USD")),
        ("-$5.00", "USD", amt(500, "USD", True)),
        ("($12.00)", "USD", amt(1200, "USD", True)),
        ("1'234.50", "CHF", amt(123450, "CHF")),
        ("KWD 1.234", None, amt(1234, "KWD")),
    ],
)
def test_rule1_full_width_text_is_normalised(
    ascii_text: str, hint: str | None, expected: ParsedAmount
) -> None:
    text = to_full_width(ascii_text)
    assert text != ascii_text
    assert nfkc(text) == ascii_text
    check(text, hint, expected)


def test_rule1_full_width_yen_sign() -> None:
    text = FULL_WIDTH_YEN + to_full_width("1,234")
    assert nfkc(text) == f"{YEN}1,234"
    check(text, "JPY", amt(1234, "JPY"))


@pytest.mark.parametrize("space", [NBSP, NNBSP])
def test_rule1_no_break_spaces(space: str) -> None:
    assert nfkc(space) == " "
    check(f"1{space}234,56{space}{EURO}", None, amt(123456, "EUR"))
    check(f"1{space}234{space}567,89", "EUR", amt(123456789, "EUR"))
    check(f"USD{space}23.40", None, amt(2340, "USD"))
    check(f"Rs.{space}450", "INR", amt(45000, "INR"))


@pytest.mark.parametrize("dash", DASHES)
def test_rule1_unicode_minus_and_dashes_count_as_minus(dash: str) -> None:
    check(f"{dash}$5.00", "USD", amt(500, "USD", True))
    check(f"${dash}5.00", "USD", amt(500, "USD", True))
    check(f"5.00{dash}", "USD", amt(500, "USD", True))
    check(f"{dash}23.40 USD", None, amt(2340, "USD", True))
    check(f"{dash}{dash}5", "USD", None)  # two signs
    check(f"-{dash}5", "USD", None)  # two signs
    check(f"({dash}$5)", "USD", None)  # sign inside parentheses


@pytest.mark.parametrize("zero", FOREIGN_ZEROS)
def test_rule1_digits_must_be_ascii(zero: int) -> None:
    texts = [
        in_script("$23.40", zero),
        in_script("23.40", zero),
        "$2" + chr(zero + 3) + ".40",
        in_script("USD 1,234.56", zero),
    ]
    for text in texts:
        assert nfkc(text) == text  # NFKC does not turn these into ASCII digits
        check(text, "USD", None)


@pytest.mark.parametrize(
    ("text", "hint"),
    [
        ("5.00", "XYZ"),
        ("$5.00", "XYZ"),
        ("USD 5.00", "XYZ"),
        (f"{EURO}5", "XYZ"),
        ("US$5", "BTC"),
        ("5.00", "RUB"),  # real ISO code, but not in the minor-unit table
        ("5.00", "BTC"),
        ("5.00", "EURO"),
    ],
)
def test_rule1_unknown_hint(text: str, hint: str) -> None:
    check(text, hint, None)


# --------------------------------------------------------------------------------------------
# Rule 2: sign
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "hint", "expected"),
    [
        ("-$5", "USD", amt(500, "USD", True)),
        ("$-5", "USD", amt(500, "USD", True)),
        ("5.00-", "USD", amt(500, "USD", True)),
        ("$5.00-", "USD", amt(500, "USD", True)),
        ("+$20", "USD", amt(2000, "USD")),
        ("$+20", "USD", amt(2000, "USD")),
        ("-5.00", "USD", amt(500, "USD", True)),
        ("+5.00", "USD", amt(500, "USD")),
        ("5.00+", "USD", amt(500, "USD")),
        (f"-{EURO}5", None, amt(500, "EUR", True)),
        (f"{EURO}-5", None, amt(500, "EUR", True)),
        (f"-1.234,56 {EURO}", None, amt(123456, "EUR", True)),
        ("-23.40 USD", None, amt(2340, "USD", True)),
        ("-Rs. 450", "INR", amt(45000, "INR", True)),
        ("($12.00)", "USD", amt(1200, "USD", True)),
        ("(12.00)", "USD", amt(1200, "USD", True)),
        (f"({EURO}12.00)", None, amt(1200, "EUR", True)),
        ("(US$12.00)", None, amt(1200, "USD", True)),
        # `negative` says the text showed a minus, even on zero.
        ("-$0.00", "USD", amt(0, "USD", True)),
        ("$0.00", "USD", amt(0, "USD")),
    ],
)
def test_rule2_sign_positions(text: str, hint: str | None, expected: ParsedAmount) -> None:
    check(text, hint, expected)


@pytest.mark.parametrize(
    "text",
    [
        "--5",
        "++5",
        "+-5",
        "-+5",
        "-5-",
        "-5+",
        "+5-",
        "--$5",
        "-$-5",
        "$--5",
        "$-5-",
        "-$5-",
        "-$5.00-",
        "(-$5)",
        "($-5)",
        "(+$5)",
        "(-5)",
        "(5-)",
        "($5-)",
        "-($5)",
        "+($5)",
        "($5)-",
        "-(5)",
        "-($12.00)",
    ],
)
def test_rule2_two_signs_or_sign_inside_parentheses(text: str) -> None:
    check(text, "USD", None)


@pytest.mark.parametrize("text", ["($12.00", "$12.00)", "(5", "5)", ")5(", "()", "(5))"])
def test_rule2_unbalanced_parentheses(text: str) -> None:
    check(text, "USD", None)


# --------------------------------------------------------------------------------------------
# Rule 3: currency
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("USD 23.40", amt(2340, "USD")),
        ("23.40 USD", amt(2340, "USD")),
        ("EUR 23,40", amt(2340, "EUR")),
        ("23,40 EUR", amt(2340, "EUR")),
        ("JPY 1,234", amt(1234, "JPY")),
        ("1,234 JPY", amt(1234, "JPY")),
        ("BHD 12.345", amt(12345, "BHD")),
        ("CHF 1'234.50", amt(123450, "CHF")),
        ("INR 1,23,456.78", amt(12345678, "INR")),
    ],
)
def test_rule3_iso_code_at_start_or_end(text: str, expected: ParsedAmount) -> None:
    check(text, None, expected)
    check(text, expected.currency, expected)  # an agreeing hint changes nothing


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (f"{EURO}23.40", amt(2340, "EUR")),
        (f"23,40 {EURO}", amt(2340, "EUR")),
        (f"{RUPEE}450", amt(45000, "INR")),
        ("US$23.40", amt(2340, "USD")),
    ],
)
def test_rule3_one_code_symbol_names_the_currency(text: str, expected: ParsedAmount) -> None:
    check(text, None, expected)
    check(text, expected.currency, expected)


@pytest.mark.parametrize(
    ("text", "hint", "expected"),
    [
        ("$5", "USD", amt(500, "USD")),
        (f"{YEN}500", "JPY", amt(500, "JPY")),
        (f"{YEN}5", "CNY", amt(500, "CNY")),
        (f"{POUND}5", "GBP", amt(500, "GBP")),
        ("Rs 450", "INR", amt(45000, "INR")),
        ("Rs. 450", "INR", amt(45000, "INR")),
        ("100 kr", "SEK", amt(10000, "SEK")),
    ],
)
def test_rule3_shared_symbol_takes_a_matching_hint(
    text: str, hint: str, expected: ParsedAmount
) -> None:
    check(text, hint, expected)
    check(text, None, None)  # no hint: ambiguous


@pytest.mark.parametrize(
    ("text", "hint"),
    [
        ("$5", "EUR"),
        ("$5", "JPY"),
        ("$5", "GBP"),
        ("$5", "INR"),
        (f"{YEN}5", "USD"),
        (f"{YEN}5", "EUR"),
        (f"{POUND}5", "USD"),
        (f"{POUND}5", "EUR"),
        ("Rs 450", "USD"),
        ("Rs. 450", "EUR"),
        ("100 kr", "USD"),
        ("100 kr", "EUR"),
    ],
)
def test_rule3_shared_symbol_with_a_hint_outside_its_codes(text: str, hint: str) -> None:
    check(text, hint, None)


@pytest.mark.parametrize(
    ("text", "hint"),
    [
        (f"{EURO}23.40", "USD"),
        (f"23,40 {EURO}", "GBP"),
        (f"{RUPEE}450", "USD"),
        ("US$23.40", "CAD"),
        ("USD 23.40", "EUR"),
        ("23.40 USD", "EUR"),
        ("KWD 1.234", "USD"),
        ("JPY 1,234", "CNY"),
    ],
)
def test_rule3_code_or_one_code_symbol_disagreeing_with_hint(text: str, hint: str) -> None:
    check(text, hint, None)


@pytest.mark.parametrize(
    ("text", "hint", "expected"),
    [
        ("$23.40 USD", None, amt(2340, "USD")),
        ("$23.40 USD", "USD", amt(2340, "USD")),
        (f"{EURO}23.40 EUR", None, amt(2340, "EUR")),
        ("US$23.40 USD", None, amt(2340, "USD")),
        (f"{POUND}5 GBP", None, amt(500, "GBP")),
        (f"{YEN}1,234 JPY", None, amt(1234, "JPY")),
        (f"{RUPEE}450 INR", None, amt(45000, "INR")),
        # No code fits both, or the code disagrees with the hint.
        ("$23.40 EUR", None, None),
        ("$23.40 USD", "EUR", None),
        ("$23.40 USD", "CAD", None),
        (f"{EURO}23.40 USD", None, None),
        (f"{POUND}5 USD", None, None),
        (f"{RUPEE}5 USD", None, None),
        (f"{YEN}5 USD", None, None),
    ],
)
def test_rule3_symbol_and_code_together(
    text: str, hint: str | None, expected: ParsedAmount | None
) -> None:
    check(text, hint, expected)


@pytest.mark.parametrize(
    ("text", "hint", "expected"),
    [
        ("23.40", "USD", amt(2340, "USD")),
        ("23,40", "EUR", amt(2340, "EUR")),
        ("1234", "JPY", amt(1234, "JPY")),
        # The same text means different minor units depending on the hint's exponent.
        ("1.5", "USD", amt(150, "USD")),
        ("1.5", "KWD", amt(1500, "KWD")),
        ("1.5", "JPY", None),
        # No marker and no hint.
        ("23.40", None, None),
        ("5", None, None),
        ("-5", None, None),
        ("(5)", None, None),
    ],
)
def test_rule3_no_marker_uses_the_hint(
    text: str, hint: str | None, expected: ParsedAmount | None
) -> None:
    check(text, hint, expected)


@pytest.mark.parametrize(
    "text",
    [
        "Total $5",
        "$5 total",
        "approx 5.00",
        "5.00 approx",
        "5 dollars",
        "XYZ 5.00",
        "5.00 XYZ",
        "RUB 5.00",
        "5 USDT",
        "USD 5 EUR",
        "EUR 5 USD",
        "$$5",
        "$5$",
        "#5",
        "5%",
        "$5*",
        "~$5",
        "$5?",
        "5e3",
        "1e5",
        "NaN",
        "nan",
        "inf",
        "Infinity",
        "0x10",
        "1_000",
        "5:00",
        "5/3",
        "$5 $6",
        "$5 or $6",
        HALF,
        f"$1{HALF}",
    ],
)
def test_rule3_other_letters_or_symbols(text: str) -> None:
    check(text, "USD", None)
    check(text, None, None)


# --------------------------------------------------------------------------------------------
# Rule 4: number
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "hint", "minor"),
    [
        ("1,234,567", "USD", 123456700),
        ("1.234.567", "EUR", 123456700),
        ("1 234 567", "EUR", 123456700),
        ("1'234'567", "CHF", 123456700),
        ("1,23,45,678", "INR", 1234567800),
        ("12,34,567", "INR", 123456700),
        ("1,234,567.89", "USD", 123456789),
        ("1.234.567,89", "EUR", 123456789),
        ("1 234 567,89", "EUR", 123456789),
        ("1 234,56", "EUR", 123456),
        ("1 234.56", "USD", 123456),
        ("1'234'567.89", "CHF", 123456789),
        ("1'234.50", "CHF", 123450),
        ("12,34,567.89", "INR", 123456789),
    ],
)
def test_rule4_groups_of_three_or_indian(text: str, hint: str, minor: int) -> None:
    check(text, hint, amt(minor, hint))


@pytest.mark.parametrize(
    ("text", "hint"),
    [
        ("12,34.56", "USD"),
        ("1,2345,678", "USD"),
        ("1,23,4567", "INR"),
        ("1234,567", "USD"),
        ("1234,567", "JPY"),
        ("1234.567", "JPY"),
        ("1,234,56", "USD"),
        ("1,000,00", "USD"),
        ("1.23.45", "EUR"),
        ("123,45,678", "INR"),
        ("1,,234", "USD"),
        (",123", "USD"),
        (",123", "JPY"),
        ("1,234,", "USD"),
        ("123,4567.00", "USD"),
        ("1.234.56", "EUR"),
        ("$5.00.00", "USD"),
    ],
)
def test_rule4_any_other_grouping(text: str, hint: str) -> None:
    check(text, hint, None)


@pytest.mark.parametrize(
    ("text", "hint", "expected"),
    [
        ("1,234.56", "USD", amt(123456, "USD")),
        ("1.234,56", "EUR", amt(123456, "EUR")),
        ("1.234,56", "USD", amt(123456, "USD")),
        ("1,234.5", "USD", amt(123450, "USD")),
        ("1,234.567", "KWD", amt(1234567, "KWD")),
        ("1.234,567", "KWD", amt(1234567, "KWD")),
        ("1,234.00", "JPY", amt(1234, "JPY")),
        ("1.234,560", "USD", amt(123456, "USD")),  # extra decimal is a zero
        ("1.234,567", "USD", None),  # extra decimal 7 is not
        # The last separator must appear once.
        ("1,234.567.890", "USD", None),
        ("1.234,567,890", "EUR", None),
        ("1,234.5.6", "USD", None),
        ("1.234,5,6", "EUR", None),
    ],
)
def test_rule4_both_separators_last_is_the_decimal_point(
    text: str, hint: str, expected: ParsedAmount | None
) -> None:
    check(text, hint, expected)


@pytest.mark.parametrize(
    ("text", "hint", "minor"),
    [
        ("1,234,567", "KWD", 1234567000),
        ("1.234.567", "KWD", 1234567000),
        ("1.234.567", "USD", 123456700),
        ("1.234.567", "JPY", 1234567),
        ("1,234,567", "JPY", 1234567),
        ("12,345,678", "EUR", 1234567800),
    ],
)
def test_rule4_one_separator_several_times_is_grouping(text: str, hint: str, minor: int) -> None:
    check(text, hint, amt(minor, hint))


@pytest.mark.parametrize(
    ("text", "hint", "expected"),
    [
        # Exponent 0: grouping.
        ("1,234", "JPY", amt(1234, "JPY")),
        ("1.234", "JPY", amt(1234, "JPY")),
        ("123.456", "KRW", amt(123456, "KRW")),
        (f"{YEN}1.234", "JPY", amt(1234, "JPY")),
        # Exponent 2: grouping if ",", None if ".".
        ("1,234", "USD", amt(123400, "USD")),
        ("1,234", "EUR", amt(123400, "EUR")),
        ("12,345", "USD", amt(1234500, "USD")),
        ("123,456", "USD", amt(12345600, "USD")),
        ("USD 1,234", None, amt(123400, "USD")),
        ("1.234", "USD", None),
        ("1.234", "EUR", None),
        ("123.456", "USD", None),
        ("$1.234", "USD", None),
        (f"{EURO}1.234", None, None),
        # Exponent 3: decimal if ".", None if ",".
        ("1.234", "KWD", amt(1234, "KWD")),
        ("1.234", "BHD", amt(1234, "BHD")),
        ("123.456", "KWD", amt(123456, "KWD")),
        ("1234.567", "KWD", amt(1234567, "KWD")),
        ("1,234", "KWD", None),
        ("1,234", "OMR", None),
        ("KWD 1,234", None, None),
    ],
)
def test_rule4_one_separator_once_then_three_digits(
    text: str, hint: str | None, expected: ParsedAmount | None
) -> None:
    check(text, hint, expected)


@pytest.mark.parametrize(
    ("text", "hint", "expected"),
    [
        # Fewer decimals than the currency has are padded.
        ("$5.5", "USD", amt(550, "USD")),
        ("5,5", "EUR", amt(550, "EUR")),
        (f"5,5 {EURO}", None, amt(550, "EUR")),
        ("KWD 1.5", None, amt(1500, "KWD")),
        ("KWD 1.25", None, amt(1250, "KWD")),
        ("1,2", "KWD", amt(1200, "KWD")),
        # More decimals only if the extra digits are zeros.
        ("$5.0", "USD", amt(500, "USD")),
        ("$5.5000", "USD", amt(550, "USD")),
        ("$5.50000", "USD", amt(550, "USD")),
        ("$5.5001", "USD", None),
        (f"{YEN}1,234.00", "JPY", amt(1234, "JPY")),
        (f"{YEN}1.00", "JPY", amt(1, "JPY")),
        (f"{YEN}5,0", "JPY", amt(5, "JPY")),
        (f"{YEN}1.5", "JPY", None),
        (f"{YEN}1.10", "JPY", None),
        ("12.34", "JPY", None),
        ("KWD 1.2340", None, amt(1234, "KWD")),
        ("KWD 1.2345", None, None),
    ],
)
def test_rule4_decimal_point_padding_and_extra_digits(
    text: str, hint: str | None, expected: ParsedAmount | None
) -> None:
    check(text, hint, expected)


@pytest.mark.parametrize(
    ("text", "hint", "expected"),
    [
        ("5", "USD", amt(500, "USD")),
        ("$5", "USD", amt(500, "USD")),
        ("5", "JPY", amt(5, "JPY")),
        ("5", "KWD", amt(5000, "KWD")),
        ("0", "USD", amt(0, "USD")),
    ],
)
def test_rule4_whole_numbers(text: str, hint: str, expected: ParsedAmount) -> None:
    check(text, hint, expected)


@pytest.mark.parametrize("text", ["$", "USD", "US$", "-", "+", "-$", ".", ",", "$.", "' '", " "])
def test_rule4_needs_digits(text: str) -> None:
    check(text, "USD", None)


# --------------------------------------------------------------------------------------------
# Rule 5: more than 10^13 minor units
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "hint", "expected"),
    [
        ("100,000,000,000.00", "USD", amt(10**13, "USD")),
        ("100,000,000,000.01", "USD", None),
        ("-100,000,000,000.00", "USD", amt(10**13, "USD", True)),
        ("-100,000,000,000.01", "USD", None),
        ("10,000,000,000,000", "JPY", amt(10**13, "JPY")),
        ("10000000000000", "JPY", amt(10**13, "JPY")),
        ("10,000,000,000,001", "JPY", None),
        ("10000000000001", "JPY", None),
        ("10,000,000,000.000", "KWD", amt(10**13, "KWD")),
        ("10,000,000,000.001", "KWD", None),
        ("99999999999999999999", "USD", None),
        ("1" + "0" * 40, "JPY", None),
    ],
)
def test_rule5_limit(text: str, hint: str, expected: ParsedAmount | None) -> None:
    check(text, hint, expected)


# --------------------------------------------------------------------------------------------
# Properties
# --------------------------------------------------------------------------------------------


@SETTINGS
@given(shown=shown_amounts())
def test_prop_formatted_amounts_round_trip(shown: Shown) -> None:
    # Every style, marker and sign placement the contract allows parses back to the same amount.
    check(shown.text, shown.hint, shown.expected)


@SETTINGS
@given(
    shown=shown_amounts(),
    variant=st.sampled_from(["full_width", "nbsp", "nnbsp", "dash"]),
    dash=st.sampled_from(DASHES),
)
def test_prop_unicode_forms_parse_the_same(shown: Shown, variant: str, dash: str) -> None:
    if variant == "full_width":
        text = to_full_width(shown.text)
    elif variant == "nbsp":
        text = shown.text.replace(" ", NBSP)
    elif variant == "nnbsp":
        text = shown.text.replace(" ", NNBSP)
    else:
        text = shown.text.replace("-", dash)
    if variant != "dash":
        assert nfkc(text) == shown.text
    check(text, shown.hint, shown.expected)


@SETTINGS
@given(shown=shown_amounts(), zero=st.sampled_from(FOREIGN_ZEROS), data=st.data())
def test_prop_non_ascii_digits_refused(shown: Shown, zero: int, data: st.DataObject) -> None:
    positions = [i for i, c in enumerate(shown.text) if "0" <= c <= "9"]
    if data.draw(st.booleans()):
        text = in_script(shown.text, zero)
    else:
        i = data.draw(st.sampled_from(positions))
        text = shown.text[:i] + chr(zero + int(shown.text[i])) + shown.text[i + 1 :]
    assert nfkc(text) == text
    check(text, shown.hint, None)


words = st.one_of(
    st.sampled_from(["Total", "Subtotal", "paid", "approx", "balance", "tip", "fee", "Amount"]),
    st.text(alphabet=string.ascii_letters, min_size=4, max_size=10),
).filter(lambda w: w.upper() not in MINOR_UNIT_EXPONENTS)


@SETTINGS
@given(
    shown=shown_amounts(),
    word=words,
    where=st.sampled_from(["{w} {t}", "{t} {w}", "{w}{t}", "{t}{w}"]),
)
def test_prop_extra_words_return_none(shown: Shown, word: str, where: str) -> None:
    check(where.format(w=word, t=shown.text), shown.hint, None)


@SETTINGS
@given(
    shown=shown_amounts(signed=False),
    wrap=st.sampled_from(
        [
            "--{u}",
            "++{u}",
            "-{u}-",
            "+{u}-",
            "-{u}+",
            "(-{u})",
            "(+{u})",
            "({u}-)",
            "-({u})",
            "({u})-",
        ]
    ),
)
def test_prop_two_signs_return_none(shown: Shown, wrap: str) -> None:
    check(wrap.format(u=shown.text), shown.hint, None)


@SETTINGS
@given(shown=shown_amounts())
def test_prop_unknown_hint_returns_none(shown: Shown) -> None:
    for junk in JUNK_HINTS:
        check(shown.text, junk, None)


@SETTINGS
@given(shown=shown_amounts())
def test_prop_shared_symbol_or_no_marker_needs_the_hint(shown: Shown) -> None:
    if shown.marker.needs_hint:
        check(shown.text, None, None)
    else:
        check(shown.text, None, shown.expected)


@SETTINGS
@given(
    code=st.sampled_from(CODES),
    hint=st.sampled_from(CODES),
    minor=minors,
    style=st.sampled_from(STYLES[:2]),
    at_end=st.booleans(),
)
def test_prop_code_on_screen_never_loses_to_a_disagreeing_hint(
    code: str, hint: str, minor: int, style: Style, at_end: bool
) -> None:
    assume(code != hint)
    exponent = minor_unit_exponent(code)
    number = format_number(minor, exponent, style)
    if exponent == 3 and "." not in number:
        number = format_number(minor, exponent, US)
    text = f"{number} {code}" if at_end else f"{code} {number}"
    check(text, None, amt(minor, code))
    check(text, code, amt(minor, code))
    check(text, hint, None)


ONE_CODE_SYMBOLS = (
    (EURO, "", "EUR"),
    ("", f" {EURO}", "EUR"),
    (RUPEE, "", "INR"),
    ("US$", "", "USD"),
)


@SETTINGS
@given(
    symbol=st.sampled_from(ONE_CODE_SYMBOLS),
    hint=st.sampled_from(CODES),
    minor=minors,
    with_code=st.booleans(),
)
def test_prop_one_code_symbol_never_loses_to_a_disagreeing_hint(
    symbol: tuple[str, str, str], hint: str, minor: int, with_code: bool
) -> None:
    prefix, suffix, code = symbol
    assume(code != hint)
    text = prefix + format_number(minor, minor_unit_exponent(code), US) + suffix
    if with_code and not suffix:
        text += f" {code}"
    check(text, None, amt(minor, code))
    check(text, code, amt(minor, code))
    check(text, hint, None)


# (prefix, suffix, a code of the symbol, hints that are certainly not codes of the symbol)
SHARED_SYMBOLS = (
    ("$", "", "USD", ("EUR", "GBP", "JPY", "INR", "KWD", "CHF", "SEK")),
    (YEN, "", "JPY", ("USD", "EUR", "GBP", "INR", "KWD")),
    (POUND, "", "GBP", ("USD", "EUR", "JPY", "INR", "KWD")),
    ("Rs. ", "", "INR", ("USD", "EUR", "GBP", "JPY", "KWD")),
    ("", " kr", "SEK", ("USD", "EUR", "GBP", "JPY", "INR")),
)


@SETTINGS
@given(case=st.sampled_from(SHARED_SYMBOLS), minor=minors)
def test_prop_shared_symbol_needs_one_of_its_codes(
    case: tuple[str, str, str, tuple[str, ...]], minor: int
) -> None:
    prefix, suffix, code, foreign = case
    text = prefix + format_number(minor, minor_unit_exponent(code), US) + suffix
    check(text, code, amt(minor, code))
    check(text, None, None)
    for hint in foreign:
        check(text, hint, None)


AMOUNTISH = "0123456789,.' -+()$" + EURO + YEN + POUND + RUPEE + MINUS + NBSP + "USDEKWJPYINRsk"


@SETTINGS
@given(
    text=st.one_of(st.text(max_size=80), st.text(alphabet=AMOUNTISH, max_size=24)),
    hint=hints,
)
def test_prop_any_text_gives_none_or_a_valid_amount(text: str, hint: str | None) -> None:
    assert_well_formed(text, hint)


@SETTINGS
@given(shown=shown_amounts(), hint=hints, data=st.data())
def test_prop_near_valid_text_gives_none_or_a_valid_amount(
    shown: Shown, hint: str | None, data: st.DataObject
) -> None:
    text = shown.text
    for _ in range(data.draw(st.integers(1, 3))):
        i = data.draw(st.integers(0, len(text)))
        op = data.draw(st.sampled_from(["insert", "delete", "replace"]))
        ch = data.draw(st.sampled_from(AMOUNTISH))
        if op == "insert":
            text = text[:i] + ch + text[i:]
        elif op == "delete":
            text = text[:i] + text[i + 1 :]
        else:
            text = text[:i] + ch + text[i + 1 :]
    assert_well_formed(text, hint)
    assert_well_formed(text, shown.hint)


@SETTINGS
@given(text=st.text(min_size=65, max_size=200), hint=hints)
def test_prop_longer_than_64_characters_is_none(text: str, hint: str | None) -> None:
    check(text, hint, None)


@SETTINGS
@given(zeros=st.integers(1, 70), code=st.sampled_from(["USD", "KWD"]))
def test_prop_length_limit_on_valid_text(zeros: int, code: str) -> None:
    text = f"{code} 5." + "0" * zeros
    exponent = minor_unit_exponent(code)
    if len(text) > 64:
        expected = None
    elif zeros == 3 and exponent == 2:
        expected = None  # "." once followed by exactly three digits, exponent 2
    else:
        expected = amt(5 * 10**exponent, code)
    check(text, None, expected)


@SETTINGS
@given(
    code=st.sampled_from(CODES),
    units=st.one_of(st.integers(0, 10**6), st.integers(0, 10**16)),
    sign=st.sampled_from(["", "-", "+"]),
)
def test_prop_whole_number_uses_the_hint_exponent(code: str, units: int, sign: str) -> None:
    minor = units * 10 ** minor_unit_exponent(code)
    expected = amt(minor, code, sign == "-") if minor <= MAX_MINOR else None
    check(f"{sign}{units}", code, expected)


@SETTINGS
@given(code=st.sampled_from(CODES), offset=st.integers(-1000, 1000), style=st.sampled_from(STYLES))
def test_prop_limit_is_ten_to_the_thirteenth(code: str, offset: int, style: Style) -> None:
    exponent = minor_unit_exponent(code)
    minor = MAX_MINOR + offset
    number = format_number(minor, exponent, style)
    if exponent == 3 and style.decimal == "," and "." not in number:
        number = format_number(minor, exponent, US)
    expected = amt(minor, code) if minor <= MAX_MINOR else None
    check(f"{code} {number}", None, expected)


@SETTINGS
@given(
    head=st.integers(1, 999),
    tail=st.integers(0, 999),
    sep=st.sampled_from([",", "."]),
    code=st.sampled_from(CODES),
)
def test_prop_one_separator_once_then_three_digits(
    head: int, tail: int, sep: str, code: str
) -> None:
    exponent = minor_unit_exponent(code)
    joined = head * 1000 + tail
    expected: ParsedAmount | None
    if exponent == 0:
        expected = amt(joined, code)
    elif exponent == 2:
        expected = amt(joined * 100, code) if sep == "," else None
    else:
        expected = amt(joined, code) if sep == "." else None
    check(f"{head}{sep}{tail:03d}", code, expected)


def is_three_grouping(groups: list[str]) -> bool:
    return 1 <= len(groups[0]) <= 3 and all(len(g) == 3 for g in groups[1:])


def is_indian_grouping(groups: list[str]) -> bool:
    return (
        len(groups) >= 2
        and 1 <= len(groups[0]) <= 2
        and all(len(g) == 2 for g in groups[1:-1])
        and len(groups[-1]) == 3
    )


@st.composite
def cut_digits(draw: st.DrawFn) -> list[str]:
    """A digit string (no leading zero) cut into at least three non-empty groups."""
    digits = draw(st.from_regex("[1-9][0-9]{2,13}", fullmatch=True))
    cuts = sorted(draw(st.sets(st.integers(1, len(digits) - 1), min_size=2)))
    bounds = [0, *cuts, len(digits)]
    return [digits[a:b] for a, b in itertools.pairwise(bounds)]


@SETTINGS
@given(groups=cut_digits(), code=st.sampled_from(["USD", "EUR", "INR", "JPY", "KWD"]))
def test_prop_repeated_comma_is_grouping(groups: list[str], code: str) -> None:
    minor = int("".join(groups)) * 10 ** minor_unit_exponent(code)
    valid = is_three_grouping(groups) or is_indian_grouping(groups)
    expected = amt(minor, code) if valid and minor <= MAX_MINOR else None
    check(",".join(groups), code, expected)


@SETTINGS
@given(groups=cut_digits(), code=st.sampled_from(["USD", "EUR", "JPY", "KWD"]))
def test_prop_repeated_dot_is_grouping(groups: list[str], code: str) -> None:
    # Indian groups written with "." are left out: the contract only shows them with ",".
    assume(is_three_grouping(groups) or not is_indian_grouping(groups))
    minor = int("".join(groups)) * 10 ** minor_unit_exponent(code)
    valid = is_three_grouping(groups)
    expected = amt(minor, code) if valid and minor <= MAX_MINOR else None
    check(".".join(groups), code, expected)


@SETTINGS
@given(
    code=st.sampled_from(CODES),
    minor=minors,
    extra=st.integers(0, 4),
    strip=st.booleans(),
)
def test_prop_decimals_padded_or_zero_extended(
    code: str, minor: int, extra: int, strip: bool
) -> None:
    exponent = minor_unit_exponent(code)
    units, frac = divmod(minor, 10**exponent)
    int_text = group_digits(str(units), ",")
    frac_text = (str(frac).zfill(exponent) if exponent else "") + "0" * extra
    if strip:
        frac_text = frac_text.rstrip("0")
    # A lone "." followed by exactly three digits is not a decimal point below exponent 3.
    assume(not (len(frac_text) == 3 and exponent != 3 and "," not in int_text))
    text = f"{int_text}.{frac_text}" if frac_text else int_text
    expected: ParsedAmount | None = amt(minor, code)
    if not frac_text and exponent == 3 and int_text.count(",") == 1:
        expected = None  # whole "1,000" with exponent 3: a lone "," and three digits -> None
    check(text, code, expected)


@SETTINGS
@given(
    code=st.sampled_from(CODES),
    minor=minors,
    zeros=st.integers(0, 3),
    last=st.integers(1, 9),
)
def test_prop_non_zero_extra_decimals_return_none(
    code: str, minor: int, zeros: int, last: int
) -> None:
    exponent = minor_unit_exponent(code)
    units, frac = divmod(minor, 10**exponent)
    int_text = group_digits(str(units), ",")
    frac_text = (str(frac).zfill(exponent) if exponent else "") + "0" * zeros + str(last)
    # With exponent 0, a lone "." and three digits would be grouping, not decimals.
    assume(not (len(frac_text) == 3 and exponent == 0 and "," not in int_text))
    check(f"{int_text}.{frac_text}", code, None)
