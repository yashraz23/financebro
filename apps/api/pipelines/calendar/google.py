"""A Google Calendar "secret address in iCal format" (SPEC §7.3; DECISIONS D-022).

The address reads the whole calendar, so it's treated like a password: only the exact Google
format is accepted, it's rebuilt from its parts before use (no user-typed string is ever fetched),
it's stored encrypted, and it's never logged or sent back to the browser. The fetch follows no
redirects, uses no proxy settings, stops at 2 MB of decoded data and 15 seconds in total, and
needs the body to be a calendar. Every failure is a fixed code.
"""

import re
import time
from dataclasses import dataclass
from typing import Literal

import httpx

MAX_BYTES = 2_000_000
DEADLINE_SECONDS = 15.0
_ADDRESS = re.compile(
    r"https://calendar\.google\.com/calendar/ical/"
    r"([A-Za-z0-9._%+-]{1,200}(?:%40|@)[A-Za-z0-9.-]{1,200})/private-([0-9a-f]{32})/basic\.ics",
    re.ASCII,
)

FetchError = Literal["redirect", "not_found", "too_large", "timeout", "unreachable", "not_calendar"]


@dataclass(frozen=True)
class Address:
    calendar_id: str  # the owner's address (percent-decoded @)
    url: str  # canonical, rebuilt from the parts


def parse_address(text: str) -> Address | None:
    match = _ADDRESS.fullmatch(text.strip())
    if match is None:
        return None
    raw_id, token = match.groups()
    calendar_id = raw_id.replace("%40", "@").lower()
    quoted = calendar_id.replace("@", "%40")
    url = f"https://calendar.google.com/calendar/ical/{quoted}/private-{token}/basic.ics"
    return Address(calendar_id, url)


@dataclass(frozen=True)
class Fetched:
    body: bytes | None
    error: FetchError | None


def fetch(address: Address, client: httpx.Client | None = None) -> Fetched:
    http = client or httpx.Client(trust_env=False, follow_redirects=False)
    started = time.monotonic()
    try:
        with http.stream(
            "GET",
            address.url,
            headers={"Accept": "text/calendar", "Accept-Encoding": "identity"},
            timeout=10.0,
        ) as response:
            if 300 <= response.status_code < 400:
                return Fetched(None, "redirect")
            if response.status_code in (401, 403, 404, 410):
                return Fetched(None, "not_found")
            if response.status_code != 200:
                return Fetched(None, "unreachable")
            chunks: list[bytes] = []
            size = 0
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > MAX_BYTES:
                    return Fetched(None, "too_large")
                if time.monotonic() - started > DEADLINE_SECONDS:
                    return Fetched(None, "timeout")
                chunks.append(chunk)
    except httpx.TimeoutException:
        return Fetched(None, "timeout")
    except httpx.HTTPError:
        return Fetched(None, "unreachable")
    finally:
        if client is None:
            http.close()
    body = b"".join(chunks)
    if not body.lstrip(b"\xef\xbb\xbf \t\r\n").upper().startswith(b"BEGIN:VCALENDAR"):
        return Fetched(None, "not_calendar")
    return Fetched(body, None)
