"""Risk checks against the real database (SPEC §7.7; D-024). Fresh users, deleted afterwards."""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import Connection, text

from core.admin_db import get_admin_engine
from core.config import get_settings
from core.db import user_session
from pipelines.night_watch.job import job_claims
from services.risk import run_checks

pytestmark = pytest.mark.db
NOW = datetime.now(UTC)


def _admin() -> dict[str, str]:
    key = get_settings().supabase_secret_key
    return {"apikey": key, "Authorization": f"Bearer {key}"}


@pytest.fixture
def person() -> Iterator[str]:
    s = get_settings()
    made = httpx.post(
        f"{s.supabase_url}/auth/v1/admin/users",
        headers=_admin(),
        json={
            "email": f"risk-{uuid.uuid4().hex[:10]}@example.test",
            "password": "Risk-test-1",
            "email_confirm": True,
        },
        timeout=10,
    )
    made.raise_for_status()
    uid = made.json()["id"]
    with get_admin_engine().begin() as conn:
        conn.execute(
            text(
                "update public.profiles set age_confirmed_at = now(), home_currency = 'USD', time_zone = 'UTC' where user_id = :u"
            ),
            {"u": uid},
        )
    yield uid
    httpx.delete(f"{s.supabase_url}/auth/v1/admin/users/{uid}", headers=_admin(), timeout=10)


def _account(conn: Connection, uid: str, kind: str, name: str, balance: int | None = None) -> str:
    acct = conn.execute(
        text(
            "insert into public.accounts (user_id, name, type, currency) values (:u, :n, :t, 'USD') returning id"
        ),
        {"u": uid, "n": name, "t": kind},
    ).scalar_one()
    if balance is not None:
        conn.execute(
            text(
                "insert into public.balance_snapshots (user_id, account_id, amount_minor, currency, as_of, source) values (:u, :a, :b, 'USD', :t, 'manual')"
            ),
            {"u": uid, "a": acct, "b": balance, "t": NOW - timedelta(minutes=5)},
        )
    return str(acct)


def _spend(
    conn: Connection,
    uid: str,
    acct: str,
    amount: int,
    days_ago: float,
    merchant: str = "Shop",
    category: str = "groceries",
    kind: str = "purchase",
) -> None:
    conn.execute(
        text(
            "insert into public.transactions (user_id, account_id, amount_minor, currency, kind, merchant, category, occurred_at, source)"
            " values (:u, :a, :m, 'USD', :k, :mer, :c, :t, 'manual')"
        ),
        {
            "u": uid,
            "a": acct,
            "m": -amount if kind == "purchase" else amount,
            "k": kind,
            "mer": merchant,
            "c": category,
            "t": NOW - timedelta(days=days_ago),
        },
    )


def _checks(uid: str) -> dict[str, tuple[str, str]]:
    with user_session(job_claims(uuid.UUID(uid))) as db:
        return {c.id: (c.status, c.reason) for c in run_checks(db, NOW)}


def test_a_new_person_gets_not_enough_data_not_guesses(person: str) -> None:
    with get_admin_engine().begin() as conn:
        acct = _account(conn, person, "checking", "Checking", 100000)
        _spend(conn, person, acct, 2000, 2)
    checks = _checks(person)
    assert checks["cushion"][0] == "unknown"
    assert checks["unusual_spend"][0] == "unknown"
    assert checks["tax"][0] == "unknown"  # never asked how they're paid
    assert checks["housing"][0] == "unknown"


def test_spikes_and_double_charges_are_flagged_with_reasons(person: str) -> None:
    with get_admin_engine().begin() as conn:
        acct = _account(conn, person, "checking", "Checking", 500000)
        for day in range(8, 75, 7):  # about $30 a week of groceries for 10 weeks
            _spend(conn, person, acct, 3000, day)
        _spend(conn, person, acct, 20000, 2)  # then $200 this week
        _spend(conn, person, acct, 4599, 1.0, merchant="Corner Cafe", category="dining")
        _spend(conn, person, acct, 4599, 0.9, merchant="Corner Cafe", category="dining")
    checks = _checks(person)
    assert checks["unusual_spend"][0] == "flag" and "groceries" in checks["unusual_spend"][1]
    assert checks["double_charge"][0] == "flag" and "Corner Cafe" in checks["double_charge"][1]


def test_a_card_paid_off_in_the_app_isnt_called_growing(person: str) -> None:
    with get_admin_engine().begin() as conn:
        checking = _account(conn, person, "checking", "Checking", 300000)
        card = _account(conn, person, "credit_card", "Visa")
        bill = conn.execute(
            text(
                "insert into public.bills (user_id, name, amount_minor, currency, type, next_due_on, card_account_id)"
                " values (:u, 'Visa bill', 10000, 'USD', 'card_payment', current_date + 10, :c) returning id"
            ),
            {"u": person, "c": card},
        ).scalar_one()
        for months_back in (1, 2, 3):
            day = NOW.replace(day=1) - timedelta(days=30 * months_back - 10)
            _spend(conn, person, card, 9000, (NOW - day).days)
            conn.execute(
                text(
                    "insert into public.bill_occurrences (user_id, bill_id, due_on, amount_minor, currency, status)"
                    " values (:u, :b, :d, 10000, 'USD', 'paid')"
                ),
                {"u": person, "b": bill, "d": day.date()},
            )
        del checking
    status, reason = _checks(person)["cards"]
    assert status == "ok", reason
