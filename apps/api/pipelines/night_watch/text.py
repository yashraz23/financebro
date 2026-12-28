"""Words and numbers for notices (SPEC §7.3, §8: everyday words; D-020).

Every number here was worked out by the money core (build_runway); this only formats it. Rounding
is chosen so a message never understates what's needed: a low point "about $13" rounds down, an
amount to add rounds up. Interface text stays in this one file (SPEC §1: one place to translate).
"""

from datetime import date

from money.currency import minor_unit_exponent

SYMBOLS = {
    "USD": "$", "EUR": "€", "GBP": "£", "INR": "₹", "JPY": "¥", "CAD": "CA$", "AUD": "A$",
    "NZD": "NZ$", "MXN": "MX$", "CHF": "CHF ", "BRL": "R$", "KRW": "₩",
}  # fmt: skip


def money(minor: int, currency: str, rounding: str = "exact") -> str:
    """'$900' / '$23.40' (exact, dropping .00), or whole units rounded 'down' or 'up'."""
    exp = minor_unit_exponent(currency)
    unit = 10**exp
    sign = "-" if minor < 0 else ""
    value = abs(minor)
    if rounding == "down":
        value = (value // unit) * unit
    elif rounding == "up":
        value = -(-value // unit) * unit
    whole, frac = divmod(value, unit)
    text = f"{whole:,}"
    if exp and frac:
        text += "." + str(frac).rjust(exp, "0")
    symbol = SYMBOLS.get(currency, f"{currency} ")
    return f"{sign}{symbol}{text}"


def day_text(d: date) -> str:
    """'Wed, Jan 6' (no platform-specific strftime flags)."""
    return f"{d:%a}, {d:%b} {d.day}"


def when_text(days: int) -> str:
    if days <= 0:
        return "today"
    if days == 1:
        return "tomorrow"
    return f"in {days} days"


STATUS_WORD = {"clear": "Clear", "tight": "Tight", "trouble": "Trouble"}

# ---- Lock-screen texts: no amounts and no names unless the user turned them on --------------

SHORT_BILL_DUE = "A bill is due {when}."
SHORT_BILL_UNPAID = "A bill looks unpaid. Open to check."
SHORT_CHECKIN = "Did a bill go through? Open to check."
SHORT_TIGHT = "Your money looks Tight soon. Open to see your Runway."
SHORT_TROUBLE = "Your money looks like Trouble soon. Open to see your Runway."
SHORT_SUMMARY = "{first} And {more} more notice{s}."
SHORT_TEST = "Notifications are working."
