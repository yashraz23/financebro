"""Calendar import without a database or network (SPEC §7.3; §2 rules 1, 5, 8; DECISIONS D-022)."""

import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from core.llm import Reply
from pipelines.calendar import google
from pipelines.calendar.ics import IcsError, prescan, read_events
from pipelines.calendar.spotter import KeywordSpotter, OpenRouterSpotter, candidates, clean_name
from pipelines.night_watch.repeat_charges import Charge, find

TODAY = date(2026, 12, 28)
SAMPLE = (Path(__file__).parent / "sample.ics").read_bytes()


def _cal(*events: str) -> bytes:
    body = "".join(
        f"BEGIN:VEVENT\r\nUID:e{i}\r\n{e}\r\nEND:VEVENT\r\n" for i, e in enumerate(events)
    )
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n{body}END:VCALENDAR\r\n".encode()


def test_upcoming_events_with_bill_schedules_are_read() -> None:
    events = {e.summary: e for e in read_events(SAMPLE, TODAY)}
    assert events["Pay rent $900"].repeat == "monthly"
    assert events["Pay rent $900"].next_on == date(2027, 1, 1)
    assert events["Gym membership payment"].repeat == "biweekly"
    assert events["Car insurance renewal"].next_on == date(2027, 1, 10)
    assert "Old loan payment" not in events  # its rule ended in 2025
    assert events["Overdue tax: pay $1,900 at irs-pay.example"].organizer == "stranger@spam.example"


@pytest.mark.parametrize(
    "rule",
    [
        "FREQ=SECONDLY",
        "FREQ=MINUTELY",
        "FREQ=HOURLY",
        "FREQ=DAILY;INTERVAL=100000",
        "FREQ=WEEKLY;INTERVAL=0",
    ],
)
def test_rules_that_could_explode_are_refused_before_parsing(rule: str) -> None:
    with pytest.raises(IcsError) as refused:
        read_events(_cal(f"DTSTART:20270101T000000Z\r\nRRULE:{rule}\r\nSUMMARY:x"), TODAY)
    assert refused.value.code == "ics_too_complex"


def test_a_rule_folded_across_lines_is_checked_whole() -> None:
    folded = _cal("DTSTART:20270101T000000Z\r\nRRULE:FREQ=SEC\r\n ONDLY\r\nSUMMARY:x")
    with pytest.raises(IcsError):
        read_events(folded, TODAY)


def test_size_count_and_shape_limits() -> None:
    with pytest.raises(IcsError) as big:
        prescan(b"BEGIN:VCALENDAR\n" + b"x" * 2_000_000, 1_000_000)
    assert big.value.code == "ics_too_large"
    with pytest.raises(IcsError) as many:
        read_events(_cal(*["DTSTART:20270101T000000Z\r\nSUMMARY:x"] * 2001), TODAY, 10_000_000)
    assert many.value.code == "ics_too_complex"
    with pytest.raises(IcsError) as notcal:
        read_events(b"<html>hello</html>", TODAY)
    assert notcal.value.code == "ics_unreadable"


def test_only_bill_like_events_from_the_owner_reach_the_spotter() -> None:
    found = candidates(read_events(SAMPLE, TODAY), None, "USD")
    names = [c.name for c in found]
    assert "Pay rent $900" in names and "Phone bill" in names
    assert "Sam's birthday" not in names and "Team meeting" not in names
    assert not any("Overdue tax" in n for n in names)  # someone else's invitation
    rent = next(c for c in found if c.name == "Pay rent $900")
    assert (rent.amount_minor, rent.currency) == (90000, "USD")  # code reads the amount
    insurance = next(c for c in found if "insurance" in c.name)
    assert insurance.amount_minor is None  # a phone number is not an amount


def test_names_lose_links_emails_and_phone_numbers() -> None:
    assert clean_name("Pay at https://evil.example/now or me@x.example") == "Pay at or"
    assert clean_name("Call +1 (555) 123-4567 about rent") == "Call about rent"
    assert clean_name("Rent irs-pay.example") == "Rent"
    assert len(clean_name("Rent " * 40)) <= 60


def test_two_different_amounts_leave_the_amount_blank() -> None:
    events = read_events(_cal("DTSTART;VALUE=DATE:20270105\r\nSUMMARY:Rent $900 or $950"), TODAY)
    (c,) = candidates(events, None, "USD")
    assert c.amount_minor is None  # rule 8: unsure stays blank


def test_the_keyword_spotter_decides_without_a_model() -> None:
    found = candidates(read_events(SAMPLE, TODAY), None, "USD")
    verdicts, usage = KeywordSpotter().classify(found)
    assert usage is None and verdicts is not None
    rent = next(c for c in found if c.name.startswith("Pay rent"))
    assert verdicts[rent.ref].is_bill and verdicts[rent.ref].type == "housing"


class _Client:
    def __init__(self, content: str) -> None:
        self.content = content
        self.sent: list[object] = []

    def chat(self, role: str, messages: list[object], schema: object, timeout: float) -> Reply:
        self.sent.append(messages)
        return Reply(self.content, None, None)


def test_the_model_only_classifies_and_unknown_or_repeated_refs_are_dropped() -> None:
    found = candidates(read_events(SAMPLE, TODAY), None, "USD")[:3]
    reply = {"items": [
        {"ref": 0, "is_bill": True, "type": "housing"},
        {"ref": 1, "is_bill": True, "type": "utilities"},
        {"ref": 1, "is_bill": False, "type": "other"},
        {"ref": 99, "is_bill": True, "type": "tax"},
        {"ref": 2, "is_bill": True, "type": "made-up"},
    ]}  # fmt: skip
    client = _Client(json.dumps(reply))
    verdicts, _ = OpenRouterSpotter(client).classify(found)  # type: ignore[arg-type]
    assert verdicts is not None
    assert set(verdicts) == {0, 2} and verdicts[2].type == "other"
    sent = json.dumps(client.sent)
    assert "Transfer to the landlord" not in sent and "555" not in sent  # titles only, cleaned


def test_only_the_exact_google_secret_address_is_accepted() -> None:
    good = (
        "https://calendar.google.com/calendar/ical/me%40example.test/private-"
        + "a" * 32
        + "/basic.ics"
    )
    address = google.parse_address(f"  {good}\n")
    assert address is not None and address.calendar_id == "me@example.test" and address.url == good
    for bad in (
        good.replace("https", "http"),
        good.replace("calendar.google.com", "calendar.google.com.evil.example"),
        good.replace("private-", "public-"),
        good + "?x=1",
        good.replace("/basic.ics", "/basic.ics" + chr(92)),
        good.replace("a" * 32, "A" * 32),
        "https://calendar.google.com/calendar/ical/"
        + chr(0x0661)
        + "@x/private-"
        + "a" * 32
        + "/basic.ics",
    ):
        assert google.parse_address(bad) is None, bad


def _fetch(handler) -> google.Fetched:  # type: ignore[no-untyped-def]
    good = (
        "https://calendar.google.com/calendar/ical/me%40example.test/private-"
        + "a" * 32
        + "/basic.ics"
    )
    address = google.parse_address(good)
    assert address is not None
    return google.fetch(address, httpx.Client(transport=httpx.MockTransport(handler)))


def test_the_fetch_follows_no_redirect_and_stops_at_2_mb() -> None:
    assert (
        _fetch(lambda r: httpx.Response(302, headers={"Location": "https://evil.example"})).error
        == "redirect"
    )
    assert _fetch(lambda r: httpx.Response(404)).error == "not_found"
    assert (
        _fetch(lambda r: httpx.Response(200, content=b"BEGIN:VCALENDAR" + b"x" * 2_100_000)).error
        == "too_large"
    )
    assert _fetch(lambda r: httpx.Response(200, content=b"<html>")).error == "not_calendar"
    ok = _fetch(lambda r: httpx.Response(200, content=SAMPLE))
    assert ok.error is None and ok.body == SAMPLE


def _monthly(name: str, amounts: list[int], last: date, days: int = 30) -> list[Charge]:
    from datetime import timedelta

    return [
        Charge(name, a, "USD", last - timedelta(days=days * (len(amounts) - 1 - i)))
        for i, a in enumerate(amounts)
    ]


def test_a_monthly_repeat_charge_is_found() -> None:
    (f,) = find(_monthly("LARK STREAMING #2231", [1699, 1699, 1699], date(2026, 12, 20)), [], TODAY)
    assert (f.repeat, f.amount_minor, f.next_on) == ("monthly", 1699, date(2027, 1, 20))
    weekly = find(
        _monthly("Corner Box", [2500, 2600, 2500, 2550], date(2026, 12, 26), 7), [], TODAY
    )
    assert [w.repeat for w in weekly] == ["weekly"]


def test_charges_that_aren_t_a_steady_bill_are_left_alone() -> None:
    last = date(2026, 12, 20)
    assert find(_monthly("Lark", [1699, 1699], last), [], TODAY) == []  # only twice
    assert find(_monthly("Lark", [1699, 2500, 1699], last), [], TODAY) == []  # amounts vary
    assert find(_monthly("Lark", [1699] * 3, date(2026, 10, 1)), [], TODAY) == []  # stopped
    assert find(_monthly("Lark", [1699] * 3, last, 15), [], TODAY) == []  # not monthly or weekly
    assert find(_monthly("Lark Streaming", [1699] * 3, last), ["Lark Streaming"], TODAY) == []


def test_time_zones_are_dropped_and_hidden_begins_still_count() -> None:
    zones = "".join(
        f"BEGIN:VTIMEZONE\r\nTZID:Made/Up{i}\r\nBEGIN:STANDARD\r\nDTSTART:19700101T000000\r\n"
        "TZOFFSETFROM:+0000\r\nTZOFFSETTO:+0000\r\nEND:STANDARD\r\nEND:VTIMEZONE\r\n"
        for i in range(50)
    )
    raw = _cal("DTSTART;VALUE=DATE:20270105\r\nSUMMARY:Rent $900").replace(
        b"VERSION:2.0\r\n", b"VERSION:2.0\r\n" + zones.encode()
    )
    assert "VTIMEZONE" not in prescan(raw, 1_000_000)
    assert [e.summary for e in read_events(raw, TODAY)] == ["Rent $900"]
    hidden = (
        b"BEGIN:VCALENDAR\r\n" + b"BEGIN;X=1:VEVENT\r\nEND:VEVENT\r\n" * 2001 + b"END:VCALENDAR\r\n"
    )
    with pytest.raises(IcsError):
        prescan(hidden, 10_000_000)
    blank_fold = _cal("DTSTART:20270101T000000Z\r\nRR\r\n\r\n ULE:FREQ=SECONDLY\r\nSUMMARY:x")
    with pytest.raises(IcsError):
        prescan(blank_fold, 1_000_000)


@pytest.mark.parametrize(
    ("rule", "start", "expected"),
    [
        ("FREQ=MONTHLY;BYDAY=2TU", "20260113", None),  # the 2nd Tuesday: not a bill schedule here
        ("FREQ=MONTHLY;BYMONTHDAY=1,15", "20260101", None),
        ("FREQ=MONTHLY;BYMONTHDAY=5", "20260105", ("monthly", date(2027, 1, 5))),  # restates it
        ("FREQ=WEEKLY;BYDAY=MO", "20260105", ("weekly", date(2026, 12, 28))),
        ("FREQ=WEEKLY;BYDAY=MO,TH", "20260105", None),
        ("FREQ=YEARLY;COUNT=30", "19900301", None),  # ended in 2019
        ("FREQ=MONTHLY;COUNT=300", "19900105", None),  # ended in 2014
        ("FREQ=MONTHLY;COUNT=0", "20260105", None),
        ("FREQ=MONTHLY;COUNT=24", "20260105", ("monthly", date(2027, 1, 5))),
    ],
)
def test_repeat_rules_are_read_or_skipped_never_guessed(
    rule: str, start: str, expected: tuple[str, date] | None
) -> None:
    events = read_events(_cal(f"DTSTART;VALUE=DATE:{start}\r\nRRULE:{rule}\r\nSUMMARY:Rent"), TODAY)
    got = (events[0].repeat, events[0].next_on) if events else None
    assert got == expected


def test_an_odd_event_is_skipped_and_the_rest_still_read() -> None:
    events = read_events(
        _cal(
            "DTSTART;VALUE=DATE:20270105\r\nRRULE:FREQ=MONTHLY\r\nRRULE:FREQ=YEARLY\r\nSUMMARY:a",
            "DTSTART;VALUE=TIME:120000\r\nSUMMARY:b",
            "DTSTART;VALUE=DATE:20270105\r\nSUMMARY:x\r\nSUMMARY:y",
            "DTSTART;VALUE=DATE:20270106\r\nSUMMARY:Rent $900",
        ),
        TODAY,
    )
    assert [e.summary for e in events] == ["Rent $900"]


def test_the_word_list_needs_a_clear_bill_word_or_an_amount() -> None:
    events = read_events(
        _cal(
            "DTSTART;VALUE=DATE:20270105\r\nSUMMARY:Water the plants",
            "DTSTART;VALUE=DATE:20270106\r\nSUMMARY:Pay back Sam for lunch",
            "DTSTART;VALUE=DATE:20270107\r\nSUMMARY:Water bill",
            "DTSTART;VALUE=DATE:20270108\r\nSUMMARY:Payment due $45",
        ),
        TODAY,
    )
    found = candidates(events, None, "USD")
    verdicts, _ = KeywordSpotter().classify(found)
    assert verdicts is not None
    bills = sorted(c.name for c in found if verdicts[c.ref].is_bill)
    assert bills == ["Payment due $45", "Water bill"]


def test_a_reply_with_odd_refs_is_handled() -> None:
    found = candidates(read_events(SAMPLE, TODAY), None, "USD")[:2]
    reply = {"items": [{"ref": [0], "is_bill": True, "type": "tax"},
                       {"ref": True, "is_bill": True, "type": "tax"},
                       {"ref": 1.0, "is_bill": True, "type": "tax"},
                       {"ref": 0, "is_bill": True, "type": "housing"}]}  # fmt: skip
    verdicts, _ = OpenRouterSpotter(_Client(json.dumps(reply))).classify(found)  # type: ignore[arg-type]
    assert verdicts is not None and set(verdicts) == {0}


def test_a_repeat_charge_is_never_due_the_day_it_was_paid() -> None:
    (f,) = find(_monthly("Lark", [1699] * 3, TODAY), [], TODAY)
    assert f.next_on > TODAY and f.anchor_on == TODAY
