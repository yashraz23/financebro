"""Calendar import and suggested bills against the real database (SPEC §7.3, §2 rules 3, 6;
DECISIONS D-022). Fresh users per test, deleted afterwards."""

import base64
import logging
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, time, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from core import crypto
from core.admin_db import get_admin_engine
from core.config import get_settings
from main import app
from pipelines.calendar import google
from pipelines.night_watch import job

pytestmark = pytest.mark.db
KEYS = "k1:" + base64.urlsafe_b64encode(b"\x44" * 32).decode()
SAMPLE = (Path(__file__).parent / "sample.ics").read_bytes()
SECRET = (
    "https://calendar.google.com/calendar/ical/me%40example.test/private-" + "b" * 32 + "/basic.ics"
)


@pytest.fixture(autouse=True)
def secrets_keys(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("SECRETS_KEYS", KEYS)
    monkeypatch.setenv("OPENROUTER_API_KEY_STRICT", "")  # the word list decides: no model calls
    get_settings.cache_clear()
    crypto.keyring.cache_clear()
    yield
    get_settings.cache_clear()
    crypto.keyring.cache_clear()


def _admin() -> dict[str, str]:
    key = get_settings().supabase_secret_key
    return {"apikey": key, "Authorization": f"Bearer {key}"}


def _person() -> tuple[str, dict[str, str]]:
    s = get_settings()
    email = f"cal-{uuid.uuid4().hex[:10]}@example.test"
    made = httpx.post(
        f"{s.supabase_url}/auth/v1/admin/users",
        headers=_admin(),
        json={"email": email, "password": "Calendar-1x", "email_confirm": True},
        timeout=10,
    )
    made.raise_for_status()
    uid = made.json()["id"]
    with get_admin_engine().begin() as conn:
        conn.execute(
            text(
                "update public.profiles set age_confirmed_at = now(), home_currency = 'USD',"
                " time_zone = 'UTC' where user_id = :u"
            ),
            {"u": uid},
        )
    token = httpx.post(
        f"{s.supabase_url}/auth/v1/token?grant_type=password",
        headers={"apikey": s.supabase_secret_key},
        json={"email": email, "password": "Calendar-1x"},
        timeout=10,
    ).json()["access_token"]
    return uid, {"Authorization": f"Bearer {token}"}


@pytest.fixture
def people() -> Iterator[list[tuple[str, dict[str, str]]]]:
    made = [_person(), _person()]
    yield made
    for uid, _ in made:
        httpx.delete(
            f"{get_settings().supabase_url}/auth/v1/admin/users/{uid}", headers=_admin(), timeout=10
        )


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


def _upload(client: TestClient, auth: dict[str, str], body: bytes) -> httpx.Response:
    response: httpx.Response = client.post(
        "/calendar/ics", headers={**auth, "Content-Type": "text/calendar"}, content=body
    )
    return response


def test_an_ics_file_becomes_suggestions_confirmed_once(
    client: TestClient, people: list[tuple[str, dict[str, str]]]
) -> None:
    (_, auth), (_, other) = people
    first = _upload(client, auth, SAMPLE)
    assert first.status_code == 200, first.text
    assert first.json()["suggested"] >= 3
    shown = client.get("/bills/suggestions", headers=auth).json()
    names = {s["name"] for s in shown}
    assert {"Pay rent $900", "Phone bill", "Gym membership payment"} <= names
    assert not any("tax" in n.lower() or "birthday" in n.lower() for n in names)
    assert client.get("/bills/suggestions", headers=other).json() == []  # nobody else's

    # The same file again: nothing new, nothing sent for checking again.
    again = _upload(client, auth, SAMPLE).json()
    assert again == {"events": first.json()["events"], "checked": 0, "suggested": 0}

    rent = next(s for s in shown if s["name"] == "Pay rent $900")
    assert (rent["amount_minor"], rent["repeat"], rent["source"]) == (90000, "monthly", "calendar")
    made = client.post(f"/bills/suggestions/{rent['id']}/confirm", headers=auth, json={})
    assert made.status_code == 201
    twice = client.post(f"/bills/suggestions/{rent['id']}/confirm", headers=auth, json={})
    assert twice.status_code == 409
    bills = client.get("/bills", headers=auth).json()
    assert [(b["name"], b["amount_minor"]) for b in bills] == [("Pay rent $900", 90000)]

    phone = next(s for s in shown if s["name"] == "Phone bill")
    assert client.post(f"/bills/suggestions/{phone['id']}/discard", headers=auth).status_code == 200
    with get_admin_engine().connect() as conn:
        payload = conn.execute(
            text("select payload from public.proposals where id = :i"), {"i": phone["id"]}
        ).scalar_one()
    assert payload == {"source": "calendar"}  # the event's text is gone
    assert _upload(client, auth, SAMPLE).json()["suggested"] == 0  # and it won't come back


def test_a_bad_file_gets_a_clear_answer(
    client: TestClient, people: list[tuple[str, dict[str, str]]]
) -> None:
    _, auth = people[0]
    bad = _upload(client, auth, b"<html>not a calendar</html>")
    assert bad.status_code == 422 and "calendar file" in bad.json()["detail"]
    boom = b"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:x\r\nDTSTART:20270101T000000Z\r\n"
    boom += b"RRULE:FREQ=SECONDLY\r\nSUMMARY:rent\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    assert _upload(client, auth, boom).status_code == 422
    assert _upload(client, auth, b"BEGIN:VCALENDAR" + b"x" * 1_100_000).status_code == 413


def test_night_watch_finds_repeat_charges_and_reads_the_google_calendar(
    client: TestClient,
    people: list[tuple[str, dict[str, str]]],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    uid, auth = people[0]
    calls: list[str] = []

    def fake_fetch(address: google.Address, client: object = None) -> google.Fetched:
        calls.append(address.url)
        return google.Fetched(SAMPLE, None)

    monkeypatch.setattr(google, "fetch", fake_fetch)
    connected = client.post("/calendar/google", headers=auth, json={"url": SECRET})
    assert connected.status_code == 201 and connected.json()["suggested"] >= 3
    status = client.get("/calendar", headers=auth).json()["google"]
    assert status["label"] == "Google Calendar" and SECRET not in str(status)
    with get_admin_engine().begin() as conn:
        stored = conn.execute(
            text("select url_enc from public.calendar_sources where user_id = :u"), {"u": uid}
        ).scalar_one()
        assert "calendar.google.com" not in stored  # encrypted at rest
        acct = conn.execute(
            text(
                "insert into public.accounts (user_id, name, type, currency)"
                " values (:u, 'Checking', 'checking', 'USD') returning id"
            ),
            {"u": uid},
        ).scalar_one()
        today = datetime.now(UTC).date()
        for months_ago in (0, 1, 2):
            conn.execute(
                text(
                    "insert into public.transactions (user_id, account_id, amount_minor, currency,"
                    " kind, merchant, occurred_at, source)"
                    " values (:u, :a, -1699, 'USD', 'purchase', 'LARK STREAMING', :at, 'manual')"
                ),
                {
                    "u": uid,
                    "a": acct,
                    "at": datetime.combine(
                        today - timedelta(days=2 + 30 * months_ago), time(12), UTC
                    ),
                },
            )
        # Make the calendar due for its daily read again.
        conn.execute(
            text("update public.calendar_sources set last_attempt_on = null where user_id = :u"),
            {"u": uid},
        )

    caplog.set_level(logging.DEBUG)
    only = {uuid.UUID(uid)}
    deps = job.Deps(fetch=fake_fetch)
    report = job.run(deps, datetime.combine(today, time(8, 5), UTC), only=lambda u: u in only)
    assert report.errors == {}
    assert calls == [SECRET, SECRET]  # once when connected, once by the daily run
    job.run(deps, datetime.combine(today, time(9, 5), UTC), only=lambda u: u in only)
    assert len(calls) == 2  # read at most once a day
    shown = client.get("/bills/suggestions", headers=auth).json()
    lark = [s for s in shown if s["source"] == "repeat"]
    assert [(s["name"], s["amount_minor"], s["repeat"]) for s in lark] == [
        ("LARK STREAMING", 1699, "monthly")
    ]
    assert SECRET not in caplog.text and "private-" not in caplog.text

    assert client.delete("/calendar/google", headers=auth).status_code == 204
    assert client.get("/calendar", headers=auth).json() == {"google": None}


def test_only_a_google_secret_address_is_accepted(
    client: TestClient, people: list[tuple[str, dict[str, str]]]
) -> None:
    _, auth = people[0]
    for url in ("https://evil.example/basic.ics", SECRET.replace("https", "http"), SECRET + "x"):
        assert client.post("/calendar/google", headers=auth, json={"url": url}).status_code == 422


def test_an_existing_bill_isn_t_suggested_again_and_a_31st_stays_a_31st(
    client: TestClient, people: list[tuple[str, dict[str, str]]]
) -> None:
    _, auth = people[0]
    made = client.post(
        "/bills",
        headers=auth,
        json={"name": "Pay rent $900", "amount_minor": 90000, "due_on": "2027-01-01"},
    )
    assert made.status_code == 201
    last_day = (
        b"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:end-of-month\r\nDTSTART;VALUE=DATE:20260131\r\n"
        b"RRULE:FREQ=MONTHLY\r\nSUMMARY:Car loan payment\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    assert _upload(client, auth, SAMPLE).status_code == 200
    assert _upload(client, auth, last_day).status_code == 200
    shown = client.get("/bills/suggestions", headers=auth).json()
    assert "Pay rent $900" not in {s["name"] for s in shown}  # already a bill
    loan = next(s for s in shown if s["name"] == "Car loan payment")
    client.post(f"/bills/suggestions/{loan['id']}/confirm", headers=auth, json={})
    bill = next(
        b for b in client.get("/bills", headers=auth).json() if b["name"] == "Car loan payment"
    )
    assert bill["repeat_rule"]["anchor_date"] == "2026-01-31"  # Feb 28 now, the 31st again later


def test_repeat_charges_leave_out_what_the_runway_already_counts(
    people: list[tuple[str, dict[str, str]]],
) -> None:
    uid, _ = people[0]
    today = datetime.now(UTC).date()
    with get_admin_engine().begin() as conn:
        acct = conn.execute(
            text(
                "insert into public.accounts (user_id, name, type, currency)"
                " values (:u, 'Checking', 'checking', 'USD') returning id"
            ),
            {"u": uid},
        ).scalar_one()
        bill = conn.execute(
            text(
                "insert into public.bills (user_id, name, currency, type, next_due_on)"
                " values (:u, 'Rent', 'USD', 'housing', :d) returning id"
            ),
            {"u": uid, "d": today},
        ).scalar_one()

        def three(merchant: str, **cols: object) -> list[object]:
            ids = []
            for k in range(3):
                extra = "".join(f", {c}" for c in cols)
                values = "".join(f", :{c}" for c in cols)
                ids.append(
                    conn.execute(
                        text(
                            "insert into public.transactions (user_id, account_id, amount_minor,"  # noqa: S608 (fixed names)
                            f" currency, kind, merchant, occurred_at, source{extra}) values"
                            f" (:u, :a, -5000, 'USD', 'purchase', :m, :at, 'manual'{values})"
                            " returning id"
                        ),
                        {
                            "u": uid,
                            "a": acct,
                            "m": merchant,
                            "at": datetime.combine(
                                today - timedelta(days=3 + 30 * k), time(12), UTC
                            ),
                            **cols,
                        },
                    ).scalar_one()
                )
            return ids

        three("Held Gym", status="pending")
        three("Excluded Club", excluded_from_spend=True)
        three("Transfer Co", transfer_group_id=uuid.uuid4())
        for k, tid in enumerate(three("Oakview Property")):
            conn.execute(
                text(
                    "insert into public.bill_occurrences (user_id, bill_id, due_on, currency,"
                    " status, paid_transaction_id) values (:u, :b, :d, 'USD', 'paid', :t)"
                ),
                {"u": uid, "b": bill, "d": today - timedelta(days=30 * (k + 1)), "t": tid},
            )
        three("Lark Streaming")
    only = {uuid.UUID(uid)}
    job.run(job.Deps(), datetime.combine(today, time(8, 5), UTC), only=lambda u: u in only)
    with get_admin_engine().connect() as conn:
        names = [
            r[0]
            for r in conn.execute(
                text(
                    "select payload->>'name' from public.proposals where user_id = :u"
                    " and payload->>'source' = 'repeat'"
                ),
                {"u": uid},
            )
        ]
    assert names == ["Lark Streaming"]
