"""Currency minor units (ISO 4217 exponents).

Money is always an integer count of minor units plus an ISO 4217 code (SPEC §2 rule 2). "Cents"
is only right for 2-decimal currencies: JPY has 0 decimals and KWD has 3, so every parser and
formatter must go through this table. Milestone 0 ships the table; M1 adds parsing and formatting.
"""

from typing import Final

# ISO 4217 minor-unit exponents. Unlisted currencies are refused, not guessed (SPEC §2 rule 8).
MINOR_UNIT_EXPONENTS: Final[dict[str, int]] = {
    # 0 decimals
    "JPY": 0,
    "KRW": 0,
    "VND": 0,
    "CLP": 0,
    "ISK": 0,
    "UGX": 0,
    "XAF": 0,
    "XOF": 0,
    "PYG": 0,
    # 3 decimals
    "KWD": 3,
    "BHD": 3,
    "OMR": 3,
    "JOD": 3,
    "TND": 3,
    "LYD": 3,
    "IQD": 3,
    # 2 decimals
    "USD": 2,
    "EUR": 2,
    "GBP": 2,
    "INR": 2,
    "CAD": 2,
    "AUD": 2,
    "NZD": 2,
    "MXN": 2,
    "BRL": 2,
    "CHF": 2,
    "CNY": 2,
    "HKD": 2,
    "SGD": 2,
    "SEK": 2,
    "NOK": 2,
    "DKK": 2,
    "PLN": 2,
    "CZK": 2,
    "ZAR": 2,
    "NGN": 2,
    "KES": 2,
    "PHP": 2,
    "THB": 2,
    "MYR": 2,
    "IDR": 2,
    "TRY": 2,
    "AED": 2,
    "SAR": 2,
    "ILS": 2,
    "EGP": 2,
    "PKR": 2,
    "BDT": 2,
    "LKR": 2,
    "NPR": 2,
    "COP": 2,
    "PEN": 2,
    "ARS": 2,
    "TWD": 2,
    "HUF": 2,
    "RON": 2,
    "UAH": 2,
}


class UnknownCurrencyError(ValueError):
    """Raised for a currency code we don't have a minor-unit exponent for."""


def minor_unit_exponent(code: str) -> int:
    """Number of decimal places for a currency, e.g. USD -> 2, JPY -> 0, KWD -> 3."""
    try:
        return MINOR_UNIT_EXPONENTS[code.upper()]
    except KeyError:
        raise UnknownCurrencyError(f"unknown currency code: {code!r}") from None
