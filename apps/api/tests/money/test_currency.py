import pytest

from money.currency import UnknownCurrencyError, minor_unit_exponent


@pytest.mark.parametrize(
    ("code", "exponent"), [("USD", 2), ("eur", 2), ("JPY", 0), ("KWD", 3), ("INR", 2)]
)
def test_minor_unit_exponent(code: str, exponent: int) -> None:
    assert minor_unit_exponent(code) == exponent


def test_unknown_currency_is_refused_not_guessed() -> None:
    with pytest.raises(UnknownCurrencyError):
        minor_unit_exponent("XYZ")
