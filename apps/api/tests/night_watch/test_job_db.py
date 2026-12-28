"""Night Watch against the real database (SPEC §12 M5: "Running the job twice sends one alert.
The rent example triggers 'Tight'."; DECISIONS D-020). Fresh users per test, deleted afterwards.
"""

import base64
import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, time, timedelta
from typing import Literal

import httpx
import pytest
from sqlalchemy import text

from core import crypto
from core.admin_db import get_admin_engine
from core.config import get_settings
from pipelines.night_watch import job
from pipelines.night_watch.email import FakeSender
from pipelines.night_watch.push import FakePusher

pytestmark = pytest.mark.db

KEYS = "k1:" + base64.urlsafe_b64encode(b"\x11" * 32).decode()


@pytest.fixture(autouse=True)
def secrets_keys(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("SECRETS_KEYS", KEYS)
    get_settings.cache_clear()
    crypto.keyring.cache_clear()
    yield
    get_settings.cache_clear()
    crypto.keyring.cache_clear()


def _admin() -> dict[str, str]:
    key = get_settings().supabase_secret_key
    return {"apikey": key, "Authorization": f"Bearer {key}"}


NOW = datetime.combine(datetime.now(UTC).date(), time(8, 5), UTC)
TODAY = NOW.date()


def _golden_user(tz: str = "UTC", push: bool = True) -> str:
    """SPEC §10: $1,140, $22 a day for 8 weeks, $900 rent in 9 days, $620 pay in 11, $100 buffer."""
    s = get_settings()
    made = httpx.post(
        f"{s.supabase_url}/auth/v1/admin/users",
        headers=_admin(),
        json={
            "email": f"nw-{uuid.uuid4().hex[:10]}@example.test",
            "password": "Night-watch-1",
            "email_confirm": True,
        },
        timeout=10,
    )
    made.raise_for_status()
    uid = made.json()["id"]
    with get_admin_engine().begin() as conn:
        conn.execute(
            text(
                "update public.profiles set age_confirmed_at = now(), time_zone = :tz,"
                " home_currency = 'USD', buffer_minor = 10000, notify_push = :p,"
                " notify_email = true where user_id = :u"
            ),
            {"tz": tz, "p": push, "u": uid},
        )
        acct = conn.execute(
            text(
                "insert into public.accounts (user_id, name, type, currency)"
                " values (:u, 'Checking', 'checking', 'USD') returning id"
            ),
            {"u": uid},
        ).scalar_one()
        for i in range(1, 57):
            conn.execute(
                text(
                    "insert into public.transactions (user_id, account_id, amount_minor, currency,"
                    " kind, merchant, occurred_at, source)"
                    " values (:u, :a, -2200, 'USD', 'purchase', 'Shop', :at, 'manual')"
                ),
                {"u": uid, "a": acct, "at": NOW - timedelta(days=i, hours=-4)},
            )
        conn.execute(
            text(
                "insert into public.balance_snapshots (user_id, account_id, amount_minor,"
                " currency, as_of, source) values (:u, :a, 114000, 'USD', :at, 'manual')"
            ),
            {"u": uid, "a": acct, "at": NOW - timedelta(minutes=5)},
        )
        conn.execute(
            text(
                "insert into public.bills (user_id, name, amount_minor, currency, type,"
                " next_due_on) values (:u, 'Rent', 90000, 'USD', 'housing', :d)"
            ),
            {"u": uid, "d": TODAY + timedelta(days=9)},
        )
        conn.execute(
            text(
                "insert into public.incomes (user_id, name, amount_minor, currency, pattern,"
                " next_on) values (:u, 'Paycheck', 62000, 'USD', 'regular', :d)"
            ),
            {"u": uid, "d": TODAY + timedelta(days=11)},
        )
        endpoint = f"https://fcm.googleapis.com/fcm/send/{uuid.uuid4().hex}"
        point = base64.urlsafe_b64encode(b"\x04" + os.urandom(64)).decode().rstrip("=")
        secret = base64.urlsafe_b64encode(os.urandom(16)).decode().rstrip("=")
        conn.execute(
            text(
                "insert into public.push_subscriptions (user_id, endpoint_hash, endpoint_enc,"
                " keys_enc) values (:u, :h, :e, :k)"
            ),
            {
                "u": uid,
                "h": crypto.keyed_hash(endpoint, "push-endpoint"),
                "e": crypto.encrypt(endpoint, f"push_subscriptions.endpoint_enc.{uid}"),
                "k": crypto.encrypt(f"{point} {secret}", f"push_subscriptions.keys_enc.{uid}"),
            },
        )
    return str(uid)


@pytest.fixture
def made() -> Iterator[list[str]]:
    users: list[str] = []
    yield users
    for uid in users:
        httpx.delete(
            f"{get_settings().supabase_url}/auth/v1/admin/users/{uid}", headers=_admin(), timeout=10
        )


def _alerts(uid: str) -> list[dict[str, object]]:
    with get_admin_engine().connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                text(
                    "select type, key, status, severity, push_sent_at is not null as pushed,"
                    " email_sent_at is not null as emailed, user_id, data from public.alerts"
                    " where user_id = :u order by created_at"
                ),
                {"u": uid},
            ).mappings()
        ]


def test_running_twice_sends_one_alert_and_the_rent_example_is_tight(made: list[str]) -> None:
    uid = _golden_user()
    made.append(uid)
    pusher, sender = FakePusher(), FakeSender()
    deps = job.Deps(pusher=pusher, sender=sender)
    only = {uuid.UUID(uid)}

    first = job.run(deps, NOW, only=lambda u: u in only)
    second = job.run(deps, NOW, only=lambda u: u in only)
    # Even with the day marked undone and the low-balance memory wiped, the unique alert key
    # alone keeps the notice and its deliveries from repeating.
    with get_admin_engine().begin() as conn:
        conn.execute(text("delete from public.night_watch_runs where user_id = :u"), {"u": uid})
        conn.execute(text("delete from public.alert_state where user_id = :u"), {"u": uid})
    third = job.run(deps, NOW, only=lambda u: u in only)

    alerts = _alerts(uid)
    assert [(a["type"], a["status"]) for a in alerts] == [("low_balance", "tight")]
    data = alerts[0]["data"]
    assert isinstance(data, dict) and data["low_minor"] == 2000 and data["keep_minor"] == 8000
    assert alerts[0]["pushed"] and alerts[0]["emailed"]
    assert len(pusher.sent or []) == 1 and len(sender.sent) == 1
    _, payload, topic = (pusher.sent or [])[0]
    assert "$" not in payload["body"] and topic == f"nw{TODAY:%Y%m%d}"
    assert sender.sent[0].subject.startswith("1 new notice from ")
    assert "Rent ($900) leaves in 9 days" in sender.sent[0].text
    assert (first.alerts_created, second.alerts_created, third.alerts_created) == (1, 0, 0)
    assert first.errors == second.errors == third.errors == {}


def test_each_user_gets_only_their_own_and_a_bad_time_zone_stops_no_one(made: list[str]) -> None:
    a = _golden_user()
    b = _golden_user(tz="Not/AZone", push=False)  # falls back to UTC; must not stop the run
    made.extend([a, b])
    with get_admin_engine().begin() as conn:
        conn.execute(
            text("update public.bills set amount_minor = 10000 where user_id = :u"), {"u": b}
        )
    pusher, sender = FakePusher(), FakeSender()
    ids = {uuid.UUID(a), uuid.UUID(b)}
    report = job.run(job.Deps(pusher=pusher, sender=sender), NOW, only=lambda u: u in ids)
    assert report.errors == {}
    assert [x["type"] for x in _alerts(a)] == ["low_balance"]
    assert _alerts(b) == []  # B's money is fine: nothing, and nothing of A's
    assert all(str(x["user_id"]) == a for x in _alerts(a))
    assert len(pusher.sent or []) == 1  # only A had push on


def test_a_bill_reminder_is_made_and_sent_once_by_its_key(made: list[str]) -> None:
    uid = _golden_user()
    made.append(uid)
    with get_admin_engine().begin() as conn:  # plenty of money: only the reminder is due
        conn.execute(
            text("update public.balance_snapshots set amount_minor = 900000 where user_id = :u"),
            {"u": uid},
        )
        conn.execute(
            text("update public.bills set next_due_on = :d where user_id = :u"),
            {"d": TODAY + timedelta(days=3), "u": uid},
        )
    pusher, sender = FakePusher(), FakeSender()
    deps = job.Deps(pusher=pusher, sender=sender)
    only = {uuid.UUID(uid)}
    for _ in range(3):
        job.run(deps, NOW, only=lambda u: u in only)
        with get_admin_engine().begin() as conn:
            conn.execute(text("delete from public.night_watch_runs where user_id = :u"), {"u": uid})
    alerts = _alerts(uid)
    assert [(a["type"], a["key"]) for a in alerts] == [
        ("bill_due", f"bill:{alerts[0]['data']['bill_id']}:{TODAY + timedelta(days=3)}:3")  # type: ignore[index]
    ]
    assert len(pusher.sent or []) == 1 and len(sender.sent) == 1


def test_an_email_that_may_have_gone_out_is_never_sent_again(made: list[str]) -> None:
    uid = _golden_user(push=False)
    made.append(uid)

    class Unsure(FakeSender):
        def send(self, email: object) -> Literal["failed"]:
            super().send(email)  # type: ignore[arg-type]
            return "failed"  # e.g. a read timeout after the provider took it

    sender = Unsure()
    only = {uuid.UUID(uid)}
    job.run(job.Deps(pusher=None, sender=sender), NOW, only=lambda u: u in only)
    with get_admin_engine().begin() as conn:
        conn.execute(text("delete from public.night_watch_runs where user_id = :u"), {"u": uid})
    job.run(job.Deps(pusher=None, sender=FakeSender()), NOW, only=lambda u: u in only)
    with get_admin_engine().connect() as conn:
        row = conn.execute(
            text(
                "select email_claimed_at is not null as claimed, email_sent_at is null as unsent"
                " from public.alerts where user_id = :u"
            ),
            {"u": uid},
        ).one()
    assert len(sender.sent) == 1 and row.claimed and row.unsent
