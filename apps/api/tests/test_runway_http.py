"""/runway end to end: real login, real database, the money core (needs the local stack)."""

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from core.admin_db import get_admin_engine
from core.config import get_settings
from demo.generate import generate, local_today
from demo.seed import _write
from main import app

pytestmark = pytest.mark.db
PASSWORD = "Runway-test-1"


def _admin() -> dict[str, str]:
    key = get_settings().supabase_secret_key
    return {"apikey": key, "Authorization": f"Bearer {key}"}


@pytest.fixture(scope="module")
def maya() -> Iterator[tuple[str, date]]:
    """A fresh user holding Maya's demo story; yields (access token, her today)."""
    s = get_settings()
    email = f"runway-{uuid.uuid4().hex[:10]}@example.test"
    created = httpx.post(
        f"{s.supabase_url}/auth/v1/admin/users",
        headers=_admin(),
        json={"email": email, "password": PASSWORD, "email_confirm": True},
        timeout=10,
    )
    created.raise_for_status()
    user_id = uuid.UUID(created.json()["id"])
    today = local_today("maya", datetime.now(UTC))
    with get_admin_engine().begin() as conn:
        _write(conn, user_id, generate("maya", user_id, today))
    token = httpx.post(
        f"{s.supabase_url}/auth/v1/token?grant_type=password",
        headers={"apikey": s.supabase_secret_key},
        json={"email": email, "password": PASSWORD},
        timeout=10,
    ).json()["access_token"]
    yield token, today
    httpx.delete(f"{s.supabase_url}/auth/v1/admin/users/{user_id}", headers=_admin(), timeout=10)


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


def test_runway_shows_mayas_board(client: TestClient, maya: tuple[str, date]) -> None:
    token, today = maya
    r = client.get("/runway", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    body = r.json()
    assert body["today"] == today.isoformat()
    assert body["balance_minor"] == 114000 and body["currency"] == "USD"
    status = {d["name"]: d["status"] for d in body["departures"]}
    assert status["Rent (my share)"] == "tight" and status["Phone"] == "clear"
    assert len(body["expected"]) == 36


def test_what_if_bends_the_line(client: TestClient, maya: tuple[str, date]) -> None:
    token, today = maya
    on = today + timedelta(days=12)
    r = client.post(
        "/runway/what-if",
        headers={"Authorization": f"Bearer {token}"},
        json={"amount_minor": 40000, "date": on.isoformat()},
    )
    assert r.status_code == 200
    body = r.json()
    before, after = body["expected"], body["what_if"]["expected"]
    assert after[12] == before[12] - 40000 and after[11] == before[11]


def test_what_if_outside_35_days_is_a_clear_422(client: TestClient, maya: tuple[str, date]) -> None:
    token, today = maya
    r = client.post(
        "/runway/what-if",
        headers={"Authorization": f"Bearer {token}"},
        json={"amount_minor": 40000, "date": (today + timedelta(days=60)).isoformat()},
    )
    assert r.status_code == 422
    assert "35 days" in r.json()["detail"]
