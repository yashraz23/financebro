"""money.parse: amount text to minor units (docs/money-core.md; SPEC §7.1 step 3, §2 rule 8)."""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from money.currency import MINOR_UNIT_EXPONENTS
from money.parse import MAX_MINOR, ParsedAmount, parse_amount_text

PROPS = settings(max_examples=400, deadline=None)


def amt(minor: int, currency: str, negative: bool = False) -> ParsedAmount:
    return ParsedAmount(minor=minor, currency=currency, negative=negative)


GOLDENS: list[tuple[str | None, str | None, ParsedAmount | None]] = [
    ("$23.40", "USD", amt(2340, "USD")),
    ("$23.40", None, None),  # "$" is shared by a dozen currencies: never guess
    ("US$23.40", None, amt(2340, "USD")),
    ("€1.234,56", None, amt(123456, "EUR")),
    ("1 234,56 €", None, amt(123456, "EUR")),
    ("23,40 €", None, amt(2340, "EUR")),
    ("₹1,23,456.78", None, amt(12345678, "INR")),
    ("1,23,45,678", "INR", amt(1234567800, "INR")),
    ("Rs. 450", "INR", amt(45000, "INR")),
    ("Rs 450", None, None),
    ("-$5.00", "USD", amt(500, "USD", True)),
    ("$-5.00", "USD", amt(500, "USD", True)),
    ("5.00-", "USD", amt(500, "USD", True)),
    ("($12.00)", "USD", amt(1200, "USD", True)),
    ("+$20.00", "USD", amt(2000, "USD")),
    ("(-$5)", "USD", None),
    ("--5", "USD", None),
    ("+5-", "USD", None),
    ("¥1,234", "JPY", amt(1234, "JPY")),
    ("¥1,234", None, None),
    ("¥1.5", "JPY", None),
    ("¥1,234.00", "JPY", amt(1234, "JPY")),
    ("１２３円", None, amt(123, "JPY")),  # full-width digits
    ("KWD 1.234", None, amt(1234, "KWD")),
    ("1.234 KWD", None, amt(1234, "KWD")),
    ("1,234", "KWD", None),
    ("23.40", "EUR", amt(2340, "EUR")),
    ("23.40", None, None),
    ("€5", None, amt(500, "EUR")),
    ("$5.5", "USD", amt(550, "USD")),
    ("1,234", "USD", amt(123400, "USD")),
    ("1.234", "EUR", None),
    ("€23.40", "USD", None),  # the screen and the hint disagree
    ("\u2212$23.40 USD", None, amt(2340, "USD", True)),  # PayPal style, Unicode minus
    ("$23.40 EUR", None, None),
    ("€23.40 EUR", None, amt(2340, "EUR")),
    ("\u22125,00\u00a0€", None, amt(500, "EUR", True)),
    ("1'234.50", "CHF", amt(123450, "CHF")),
    ("CHF 1'234.50", None, amt(123450, "CHF")),
    ("5 kr", "SEK", amt(500, "SEK")),
    ("$ 23.40", "USD", amt(2340, "USD")),
    ("0.00", "USD", amt(0, "USD")),
    ("23.4000", "USD", amt(2340, "USD")),
    ("$100,000,000,000.00", "USD", amt(MAX_MINOR, "USD")),
    ("$1,000,000,000,000.00", "USD", None),
    ("$12.34.56", "USD", None),
    ("12,34.56", "USD", None),
    ("1,234.567,89", "EUR", None),
    ("abc", "USD", None),
    ("Total $5", "USD", None),
    ("Rspec 5", "INR", None),
    ("XYZ 5.00", None, None),
    ("$5", "XYZ", None),
    ("", None, None),
    ("   ", "USD", None),
    (None, "USD", None),
    ("$" + "1" * 70, "USD", None),
    ("$12\u2079\u2079", "USD", None),  # superscript cents
    ("$12\u00b9", "USD", None),  # a footnote mark
    ("\u2474", "USD", None),  # parenthesised digit
    ("\u00bd", "USD", None),  # a fraction
    ("0,123", "USD", None),
    ("0.500", "JPY", None),
    ("0,50 €", None, amt(50, "EUR")),
]


@pytest.mark.parametrize(("text", "hint", "expected"), GOLDENS)
def test_goldens(text: str | None, hint: str | None, expected: ParsedAmount | None) -> None:
    assert parse_amount_text(text, hint) == expected


def test_hint_is_case_insensitive() -> None:
    assert parse_amount_text("23.40", "usd") == amt(2340, "USD")


# ---- Properties ------------------------------------------------------------------------------

codes = st.sampled_from(sorted(MINOR_UNIT_EXPONENTS))
magnitudes = st.integers(min_value=0, max_value=MAX_MINOR)


def _format(minor: int, exponent: int, group: str, decimal: str) -> str:
    units, frac = divmod(minor, 10**exponent)
    digits = f"{units:,}".replace(",", group)
    return digits if exponent == 0 else f"{digits}{decimal}{frac:0{exponent}d}"


@PROPS
@given(minor=magnitudes, code=codes, negative=st.booleans())
def test_us_style_round_trip(minor: int, code: str, negative: bool) -> None:
    exponent = MINOR_UNIT_EXPONENTS[code]
    text = ("-" if negative else "") + _format(minor, exponent, ",", ".") + f" {code}"
    assert parse_amount_text(text) == amt(minor, code, negative)


@PROPS
@given(minor=magnitudes, code=codes)
def test_european_style_round_trip(minor: int, code: str) -> None:
    exponent = MINOR_UNIT_EXPONENTS[code]
    parsed = parse_amount_text(f"{code} " + _format(minor, exponent, ".", ","))
    if exponent == 3 and minor < 10**6:
        # "KWD 0,123": a lone comma before three digits in a 3-decimal currency is unclear.
        assert parsed is None
    else:
        assert parsed == amt(minor, code)


@PROPS
@given(text=st.text(max_size=80), hint=st.one_of(st.none(), codes))
def test_never_crashes_and_never_negative(text: str, hint: str | None) -> None:
    parsed = parse_amount_text(text, hint)
    if parsed is not None:
        assert 0 <= parsed.minor <= MAX_MINOR
        assert parsed.currency in MINOR_UNIT_EXPONENTS
        assert hint is None or parsed.currency == hint


@PROPS
@given(minor=magnitudes)
def test_explicit_currency_beats_nothing_but_never_beats_a_disagreeing_hint(minor: int) -> None:
    text = "€" + _format(minor, 2, ".", ",")
    assert parse_amount_text(text) == amt(minor, "EUR")
    assert parse_amount_text(text, "EUR") == amt(minor, "EUR")
    assert parse_amount_text(text, "USD") is None
