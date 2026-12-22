"""Currency conversion (SPEC §2 rule 2; docs/money-core.md).

Rates are `Decimal`, never float. A rate is the number of `to_currency` units per one
`from_currency` unit. Rates are fetched and stored outside the money core; this module only does
the arithmetic. Results round half-even (banker's rounding) to a whole minor unit.
"""

from decimal import ROUND_HALF_EVEN, Decimal

from money.currency import minor_unit_exponent


def convert(amount_minor: int, from_currency: str, to_currency: str, rate: Decimal) -> int:
    """Convert minor units of one currency into minor units of another."""
    if not isinstance(rate, Decimal):
        raise TypeError("rate must be a decimal.Decimal, never a float")
    if not rate.is_finite() or rate <= 0:
        raise ValueError("rate must be a finite number greater than 0")
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int):
        raise TypeError("amount_minor must be an int")

    source, target = from_currency.upper(), to_currency.upper()
    if source == target:
        if rate != 1:
            raise ValueError(f"converting {source} to itself needs a rate of 1, got {rate}")
        return amount_minor

    shift = minor_unit_exponent(target) - minor_unit_exponent(source)
    exact = Decimal(amount_minor) * rate * (Decimal(10) ** shift)
    return int(exact.quantize(Decimal(1), rounding=ROUND_HALF_EVEN))
