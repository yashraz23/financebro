"""Reading an .ics calendar safely (SPEC §7.3, §2 rule 5; DECISIONS D-022).

A calendar file is untrusted input. Before parsing, the raw text is checked: size, how many events,
how deeply components nest, and every repeat rule (only daily, weekly, monthly and yearly, with a
sane interval). Repeat rules are never expanded from the file: an event's repeat is read from its
rule (weekly, every 2 weeks, monthly, yearly) and its next date comes from the money core's own
schedule code, so no file can make the server count millions of occurrences. Errors are fixed
codes; nothing from the file is ever put in an error or a log.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal

import icalendar

from money.schedule import occurrences, parse_rule
from services.bills import repeat_rule

MAX_EVENTS = 2000
MAX_DEPTH = 4  # VCALENDAR > VEVENT > VALARM is 3; a little room, no more
MAX_DATE_LINES = 5000  # RDATE/EXDATE lines in the whole file
MAX_INTERVAL = 400
LOOKAHEAD_DAYS = 400
ALLOWED_FREQ = {"DAILY", "WEEKLY", "MONTHLY", "YEARLY"}

ErrorCode = Literal["ics_too_large", "ics_unreadable", "ics_too_complex"]
Repeat = Literal["once", "weekly", "biweekly", "monthly", "yearly"]


class IcsError(Exception):
    def __init__(self, code: ErrorCode) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Event:
    uid: str
    summary: str
    description: str
    start: date
    rule_text: str  # the raw RRULE, only for the fingerprint
    repeat: Repeat
    next_on: date
    organizer: str | None  # email, lower case
    has_attendees: bool


_FOLD = re.compile(r"(\r?\n)+[ \t]")  # as icalendar unfolds


def _name(line: str) -> str:
    """A content line's name the way icalendar reads it: up to the first ';' or ':'."""
    cut = min((i for i in (line.find(";"), line.find(":")) if i >= 0), default=len(line))
    return line[:cut].strip().upper()


def _value(line: str) -> str:
    return line.split(":", 1)[1].strip().upper() if ":" in line else ""


def prescan(raw: bytes, limit: int) -> str:
    """The decoded text, minus any VTIMEZONE (never needed: only dates are used, and icalendar
    caches every zone it sees for the life of the process), or IcsError. Lines are unfolded and
    named exactly as icalendar does it, so nothing can hide from these limits."""
    if len(raw) > limit:
        raise IcsError("ics_too_large")
    text = raw.decode("utf-8", errors="replace").lstrip("\ufeff \t\r\n")
    if not text.upper().startswith("BEGIN:VCALENDAR"):
        raise IcsError("ics_unreadable")
    text = _FOLD.sub("", text)
    depth = events = date_lines = 0
    in_zone = 0
    kept: list[str] = []
    for line in text.splitlines():
        name = _name(line)
        if name == "BEGIN":
            depth += 1
            kind = _value(line)
            events += kind == "VEVENT"
            if depth > MAX_DEPTH or events > MAX_EVENTS:
                raise IcsError("ics_too_complex")
            if kind == "VTIMEZONE" or in_zone:
                in_zone += 1
                continue
        elif name == "END":
            depth -= 1
            if in_zone:
                in_zone -= 1
                continue
        elif in_zone:
            continue
        elif name in ("RDATE", "EXDATE"):
            date_lines += 1
            if date_lines > MAX_DATE_LINES:
                raise IcsError("ics_too_complex")
        elif name == "RRULE":
            parts = dict(p.split("=", 1) for p in _value(line).split(";") if "=" in p)
            if parts.get("FREQ") not in ALLOWED_FREQ:
                raise IcsError("ics_too_complex")
            interval = parts.get("INTERVAL", "1")
            if not interval.isdigit() or not 1 <= int(interval) <= MAX_INTERVAL:
                raise IcsError("ics_too_complex")
        kept.append(line)
    return "\r\n".join(kept) + "\r\n"


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return None


_WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
_PERIOD_DAYS = {"weekly": 7, "biweekly": 14, "monthly": 31, "yearly": 366}


def _repeat(rrule: Any, start: date) -> Repeat | None:
    """The bill repeat an event's rule describes, or None: daily, every 3 months, or any BY* part
    that changes the dates (the 2nd Tuesday, the 1st and 15th) is not a schedule a bill here can
    keep, so the event is skipped rather than given wrong dates."""
    if not rrule:
        return "once"
    freq = (rrule.get("FREQ") or [""])[0]
    interval = int((rrule.get("INTERVAL") or [1])[0])
    by = {k: [str(v).upper() for v in vals] for k, vals in rrule.items() if k.startswith("BY")}
    restates = {
        "BYDAY": [_WEEKDAYS[start.weekday()]],
        "BYMONTHDAY": [str(start.day)],
        "BYMONTH": [str(start.month)],
    }
    if any(restates.get(k) != v for k, v in by.items()):
        return None
    if freq == "WEEKLY" and interval in (1, 2) and set(by) <= {"BYDAY"}:
        return "weekly" if interval == 1 else "biweekly"
    if freq == "MONTHLY" and interval == 1 and set(by) <= {"BYMONTHDAY"}:
        return "monthly"
    if freq == "YEARLY" and interval == 1 and set(by) <= {"BYMONTH", "BYMONTHDAY"}:
        return "yearly"
    return None


def _next_on(start: date, repeat: Repeat, rrule: Any, today: date) -> date | None:
    horizon = today + timedelta(days=LOOKAHEAD_DAYS)
    if repeat == "once":
        return start if today <= start <= horizon else None
    rule = parse_rule(repeat_rule(repeat, start))
    if rule is None:
        return None
    until = _as_date((rrule.get("UNTIL") or [None])[0])
    count = rrule.get("COUNT")
    if count:
        n = int(count[0])
        if not 1 <= n <= 1000:
            return None
        # The series' own last date: at most 1000 dates are listed, whatever the start.
        listed = occurrences(rule, start, start + timedelta(days=_PERIOD_DAYS[repeat] * n))
        last = listed[n - 1] if len(listed) >= n else (listed[-1] if listed else start)
        until = min(until, last) if until else last
    ahead = [d for d in occurrences(rule, max(start, today), horizon) if d >= start]
    if not ahead or (until is not None and ahead[0] > until):
        return None
    return ahead[0]


def _email(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    return text.removeprefix("mailto:") or None


def read_events(raw: bytes, today: date, limit: int = 1_000_000) -> list[Event]:
    """Upcoming events (next date within 400 days) that could be a bill's schedule."""
    text = prescan(raw, limit)
    try:
        cal = icalendar.Calendar.from_ical(text)
    except Exception:
        raise IcsError("ics_unreadable") from None
    found: list[Event] = []
    for comp in cal.walk("VEVENT"):
        try:
            if any(isinstance(comp.get(k), list) for k in ("RRULE", "SUMMARY", "DTSTART", "UID")):
                continue  # a property given twice: an odd event, skipped
            if str(comp.get("STATUS", "")).upper() == "CANCELLED":
                continue
            start = _as_date(comp.decoded("DTSTART")) if comp.get("DTSTART") else None
            if start is None:
                continue
            rrule = comp.get("RRULE")
            repeat = _repeat(rrule, start)
            if repeat is None:
                continue
            next_on = _next_on(start, repeat, rrule or {}, today)
            if next_on is None:
                continue
            found.append(
                Event(
                    uid=str(comp.get("UID", ""))[:300],
                    summary=str(comp.get("SUMMARY", ""))[:300],
                    description=str(comp.get("DESCRIPTION", ""))[:1000],
                    start=start,
                    rule_text=rrule.to_ical().decode() if rrule else "",
                    repeat=repeat,
                    next_on=next_on,
                    organizer=_email(comp.get("ORGANIZER")),
                    has_attendees=comp.get("ATTENDEE") is not None,
                )
            )
        except Exception:  # noqa: S112 (logging it could quote the event)
            continue  # one odd event never stops the rest
    return found
