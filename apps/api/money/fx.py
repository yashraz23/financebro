"""Currency conversion (SPEC §2 rule 2; docs/money-core.md).

Rates are `Decimal`, never float. A rate is the number of `to_currency` units per one
`from_currency` unit. Rates are fetched and stored outside the money core; this module only does
the arithmetic. The result is `amount * rate * 10**(exp_to - exp_from)` computed exactly (integer
arithmetic, independent of any decimal context or precision) and rounded half-even to a whole
minor unit.
"""

from decimal import Decimal

from money.currency import minor_unit_exponent


def _round_half_even(numerator: int, denominator: int) -> int:
    """numerator / denominator rounded half-even; denominator > 0. Works for negatives too."""
    q, r = divmod(numerator, denominator)  # floor division: 0 <= r < denominator
    if 2 * r > denominator or (2 * r == denominator and q % 2 == 1):
        q += 1
    return q


def convert(amount_minor: int, from_currency: str, to_currency: str, rate: Decimal) -> int:
    """Convert minor units of one currency into minor units of another."""
    if not isinstance(rate, Decimal):
        raise TypeError("rate must be a decimal.Decimal, never a float")
    if not rate.is_finite() or rate <= 0:
        raise ValueError("rate must be a finite number greater than 0")
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int):
        raise TypeError("amount_minor must be an int")

    source, target = from_currency.upper(), to_currency.upper()
    shift = minor_unit_exponent(target) - minor_unit_exponent(source)  # unknown codes raise
    if source == target:
        if rate != 1:
            raise ValueError(f"converting {source} to itself needs a rate of 1, got {rate}")
        return amount_minor

    num, den = rate.as_integer_ratio()
    return _round_half_even(amount_minor * num * 10 ** max(shift, 0), den * 10 ** max(-shift, 0))
