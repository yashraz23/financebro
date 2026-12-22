"""Onboarding, manual entry, bills and balance correction, end to end (needs the local stack).

SPEC §12 M2: "a new user gets a Runway in under 2 minutes". These tests take a brand-new user
from nothing to a Runway with one request, then check entries move the line.
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from core.config import get_settings
from main import app

pytestmark = pytest.mark.db
PASSWORD = "Entries-test-1"


def _admin() -> dict[str, str]:
    key = get_settings().supabase_secret_key
    return {"apikey": key, "Authorization": f"Bearer {key}"}


@pytest.fixture
def fresh() -> Iterator[dict[str, str]]:
    """A brand-new user with no data; yields auth headers."""
    s = get_settings()
    email = f"entries-{uuid.uuid4().hex[:10]}@example.test"
    created = httpx.post(
        f"{s.supabase_url}/auth/v1/admin/users",
        headers=_admin(),
        json={"email": email, "password": PASSWORD, "email_confirm": True},
        timeout=10,
    )
    created.raise_for_status()
    token = httpx.post(
        f"{s.supabase_url}/auth/v1/token?grant_type=password",
        headers={"apikey": s.supabase_secret_key},
        json={"email": email, "password": PASSWORD},
        timeout=10,
    ).json()["access_token"]
    yield {"Authorization": f"Bearer {token}"}
    httpx.delete(
        f"{s.supabase_url}/auth/v1/admin/users/{created.json()['id']}", headers=_admin(), timeout=10
    )


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


TODAY = datetime.now(UTC).date()


def _onboard(client: TestClient, auth: dict[str, str]) -> dict[str, str]:
    r = client.post(
        "/onboarding",
        headers=auth,
        json={
            "age_confirmed": True,
            "country": "US",
            "home_currency": "usd",
            "time_zone": "UTC",
            "income_pattern": "regular",
            "help_first": "bills",
            "balance_minor": 120000,
            "daily_spend_estimate_minor": 2500,
            "next_income": {
                "name": "Paycheck",
                "amount_minor": 150000,
                "date": (TODAY + timedelta(days=9)).isoformat(),
                "repeat": "biweekly",
            },
            "biggest_bill": {
                "name": "Rent",
                "amount_minor": 90000,
                "due_on": (TODAY + timedelta(days=4)).isoformat(),
                "type": "housing",
            },
        },
    )
    assert r.status_code == 200, r.text
    created: dict[str, str] = r.json()
    return created


def test_a_new_user_gets_a_runway_from_one_onboarding_request(
    client: TestClient, fresh: dict[str, str]
) -> None:
    empty = client.get("/runway", headers=fresh).json()
    assert empty["has_accounts"] is False
    created = _onboard(client, fresh)
    assert all(created.values())
    r = client.get("/runway", headers=fresh).json()
    assert r["has_accounts"] and r["currency"] == "USD" and r["balance_minor"] == 120000
    assert r["rough"] is True and r["daily_spend_minor"] == 2500  # no history yet: the estimate
    assert [d["name"] for d in r["departures"]][:1] == ["Rent"]
    assert [a["day"] for a in r["arrivals"]] == [9, 23]
    me = client.get("/me", headers=fresh).json()
    assert me["home_currency"] == "USD" and me["age_confirmed_at"] is not None


def test_onboarding_needs_the_18_plus_answer_and_nothing_else(
    client: TestClient, fresh: dict[str, str]
) -> None:
    assert client.post("/onboarding", headers=fresh, json={}).status_code == 422
    r = client.post("/onboarding", headers=fresh, json={"age_confirmed": True})
    assert r.status_code == 200 and r.json() == {
        "account_id": None,
        "income_id": None,
        "bill_id": None,
    }
    assert (
        client.post(
            "/onboarding", headers=fresh, json={"age_confirmed": True, "home_currency": "ZZZ"}
        ).status_code
        == 422
    )


def test_entries_move_the_line(client: TestClient, fresh: dict[str, str]) -> None:
    created = _onboard(client, fresh)
    account = created["account_id"]
    before = client.get("/runway", headers=fresh).json()

    spent = client.post(
        "/transactions",
        headers=fresh,
        json={
            "account_id": account,
            "kind": "purchase",
            "amount_minor": 2340,
            "merchant": "Corner Grocer",
        },
    )
    assert spent.status_code == 201 and spent.json()["amount_minor"] == -2340
    after_spend = client.get("/runway", headers=fresh).json()
    assert after_spend["balance_minor"] == before["balance_minor"] - 2340

    bill = client.post(
        "/bills",
        headers=fresh,
        json={
            "name": "Phone",
            "amount_minor": 3500,
            "due_on": (TODAY + timedelta(days=6)).isoformat(),
            "type": "utilities",
        },
    )
    assert bill.status_code == 201
    with_bill = client.get("/runway", headers=fresh).json()
    assert "Phone" in {d["name"] for d in with_bill["departures"]}

    paid = client.post(
        f"/bills/{bill.json()['id']}/paid",
        headers=fresh,
        json={"due_on": (TODAY + timedelta(days=6)).isoformat()},
    )
    assert paid.status_code == 200
    after_paid = client.get("/runway", headers=fresh).json()
    assert "Phone" not in {d["name"] for d in after_paid["departures"] if d["day"] == 6}

    corrected = client.post(
        f"/accounts/{account}/balance", headers=fresh, json={"amount_minor": 50000}
    )
    assert corrected.status_code == 201
    assert client.get("/runway", headers=fresh).json()["balance_minor"] == 50000

    assert client.delete(f"/bills/{bill.json()['id']}", headers=fresh).status_code == 204
    assert client.get("/bills", headers=fresh).json()[0]["name"] == "Rent"
    txns = client.get("/transactions", headers=fresh).json()
    assert txns[0]["merchant"] == "Corner Grocer"


def test_a_transaction_on_someone_elses_or_no_account_is_refused(
    client: TestClient, fresh: dict[str, str]
) -> None:
    r = client.post(
        "/transactions",
        headers=fresh,
        json={"account_id": str(uuid.uuid4()), "kind": "purchase", "amount_minor": 100},
    )
    assert r.status_code == 404
    assert (
        client.post(
            "/transactions",
            headers=fresh,
            json={"account_id": str(uuid.uuid4()), "kind": "purchase", "amount_minor": 0},
        ).status_code
        == 422
    )
