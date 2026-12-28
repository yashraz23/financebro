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

from money.schedule import ScheduleError, occurrences, parse_rule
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


_FOLD = re.compile(r"\r?\n[ \t]")


def prescan(raw: bytes, limit: int) -> str:
    """The decoded text, or IcsError. Cheap checks that bound everything after."""
    if len(raw) > limit:
        raise IcsError("ics_too_large")
    text = raw.decode("utf-8", errors="replace").lstrip("﻿ \t\r\n")
    if not text.upper().startswith("BEGIN:VCALENDAR"):
        raise IcsError("ics_unreadable")
    text = _FOLD.sub("", text)  # unfold continuation lines first, so nothing hides across lines
    depth = events = date_lines = 0
    for line in text.splitlines():
        upper = line.upper()
        if upper.startswith("BEGIN:"):
            depth += 1
            events += upper.startswith("BEGIN:VEVENT")
            if depth > MAX_DEPTH or events > MAX_EVENTS:
                raise IcsError("ics_too_complex")
        elif upper.startswith("END:"):
            depth -= 1
        elif upper.startswith(("RDATE", "EXDATE")):
            date_lines += 1
            if date_lines > MAX_DATE_LINES:
                raise IcsError("ics_too_complex")
        elif upper.startswith("RRULE"):
            parts = dict(p.split("=", 1) for p in upper.split(":", 1)[-1].split(";") if "=" in p)
            if parts.get("FREQ") not in ALLOWED_FREQ:
                raise IcsError("ics_too_complex")
            interval = parts.get("INTERVAL", "1")
            if not interval.isdigit() or not 1 <= int(interval) <= MAX_INTERVAL:
                raise IcsError("ics_too_complex")
    return text


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return None


def _repeat(rrule: Any) -> Repeat | None:
    """The bill repeat an event's rule describes, or None (daily, every 3 months, ...)."""
    if not rrule:
        return "once"
    freq = (rrule.get("FREQ") or [""])[0]
    interval = int((rrule.get("INTERVAL") or [1])[0])
    if freq == "WEEKLY" and interval in (1, 2):
        return "weekly" if interval == 1 else "biweekly"
    if freq == "MONTHLY" and interval == 1:
        return "monthly"
    if freq == "YEARLY" and interval == 1:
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
        if n > 1000:
            return None
        seen = occurrences(rule, start, min(horizon, start + timedelta(days=400 * 20)))
        if len(seen) >= n:
            until = min(until, seen[n - 1]) if until else seen[n - 1]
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
            if str(comp.get("STATUS", "")).upper() == "CANCELLED":
                continue
            start = _as_date(comp.decoded("DTSTART")) if comp.get("DTSTART") else None
            if start is None:
                continue
            rrule = comp.get("RRULE")
            repeat = _repeat(rrule)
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
        except (ValueError, TypeError, KeyError, ScheduleError, OverflowError):
            continue  # one odd event never stops the rest
    return found
