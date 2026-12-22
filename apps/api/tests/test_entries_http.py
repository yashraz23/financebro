"""Onboarding, manual entry, bills and balance correction, end to end (needs the local stack).

SPEC §12 M2: "a new user gets a Runway in under 2 minutes". These tests take a brand-new user
from nothing to a Runway with one request, then check entries move the line.
"""

import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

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
    merchants = [t["merchant"] for t in txns]
    assert "Corner Grocer" in merchants
    assert "Phone" in merchants  # marking the bill paid recorded its payment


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


# ---- Regressions from the end-of-M2 review (DECISIONS D-016) ---------------------------------


def test_paying_a_bill_moves_it_on_and_records_the_payment(
    client: TestClient, fresh: dict[str, str]
) -> None:
    created = _onboard(client, fresh)
    start = TODAY - timedelta(days=60)
    bill = client.post(
        "/bills",
        headers=fresh,
        json={"name": "Gym", "amount_minor": 4000, "due_on": start.isoformat(), "type": "other"},
    ).json()["id"]
    overdue = [d for d in client.get("/runway", headers=fresh).json()["departures"] if d["overdue"]]
    assert sum(1 for d in overdue if d["name"] == "Gym") >= 2  # two missed months

    before = client.get("/runway", headers=fresh).json()
    for _ in range(3):  # pay each missed or current date in turn
        next_due = next(b for b in client.get("/bills", headers=fresh).json() if b["id"] == bill)[
            "next_due_on"
        ]
        if next_due > TODAY.isoformat():
            break
        paid = client.post(f"/bills/{bill}/paid", headers=fresh, json={"due_on": next_due})
        assert paid.status_code == 200
        # These dates are before the balance was given, so it already includes them: no new
        # payment is recorded (the current date's payment is covered by the history test).
        assert paid.json()["transaction_id"] is None
    after = client.get("/runway", headers=fresh).json()
    assert not [d for d in after["departures"] if d["name"] == "Gym" and d["overdue"]]
    assert after["balance_minor"] == before["balance_minor"]  # already in the given balance
    assert after["daily_spend_minor"] == before["daily_spend_minor"]  # never everyday spending
    assert created["bill_id"]


def test_onboarding_twice_never_doubles_the_paycheck_or_bill(
    client: TestClient, fresh: dict[str, str]
) -> None:
    _onboard(client, fresh)
    _onboard(client, fresh)
    r = client.get("/runway", headers=fresh).json()
    assert [a["day"] for a in r["arrivals"]] == [9, 23]
    assert len(client.get("/bills", headers=fresh).json()) == 1


def test_the_estimate_can_be_changed_on_its_own(client: TestClient, fresh: dict[str, str]) -> None:
    _onboard(client, fresh)
    r = client.patch("/me", headers=fresh, json={"daily_spend_estimate_minor": 4100})
    assert r.status_code == 200
    assert client.get("/runway", headers=fresh).json()["daily_spend_minor"] == 4100


def test_out_of_range_dates_and_control_characters_are_refused(
    client: TestClient, fresh: dict[str, str]
) -> None:
    created = _onboard(client, fresh)
    bill = {"name": "Typo", "amount_minor": 100, "type": "other"}
    assert (
        client.post("/bills", headers=fresh, json={**bill, "due_on": "0001-01-01"}).status_code
        == 422
    )
    old = (TODAY - timedelta(days=400)).isoformat()
    assert client.post("/bills", headers=fresh, json={**bill, "due_on": old}).status_code == 422
    ok = (TODAY - timedelta(days=30)).isoformat()
    assert client.post("/bills", headers=fresh, json={**bill, "due_on": ok}).status_code == 201
    txn = {"account_id": created["account_id"], "kind": "purchase", "amount_minor": 100}
    assert (
        client.post(
            "/transactions", headers=fresh, json={**txn, "occurred_on": "2000-01-01"}
        ).status_code
        == 422
    )
    nul = client.post("/transactions", headers=fresh, json={**txn, "merchant": "Corner\u0000Shop"})
    assert nul.status_code == 422 and "Corner" not in nul.text


# ---- Regressions from the M2 fix check (DECISIONS D-016) -------------------------------------


def _bill(client: TestClient, auth: dict[str, str], due: date) -> str:
    r = client.post(
        "/bills",
        headers=auth,
        json={"name": "Gym", "amount_minor": 4000, "due_on": due.isoformat(), "type": "other"},
    )
    assert r.status_code == 201
    bill_id: str = r.json()["id"]
    return bill_id


def test_a_recorded_bill_payment_never_starts_spending_history(
    client: TestClient, fresh: dict[str, str]
) -> None:
    _onboard(client, fresh)
    bill = _bill(client, fresh, TODAY)
    assert client.post(
        f"/bills/{bill}/paid", headers=fresh, json={"due_on": TODAY.isoformat()}
    ).json()["transaction_id"]
    r = client.get("/runway", headers=fresh).json()
    assert r["rough"] is True and r["daily_spend_minor"] == 2500  # still the estimate


def test_concurrent_mark_paid_records_one_payment(
    client: TestClient, fresh: dict[str, str]
) -> None:
    _onboard(client, fresh)
    bill = _bill(client, fresh, TODAY)
    before = client.get("/runway", headers=fresh).json()["balance_minor"]

    def pay() -> int:
        with TestClient(app) as own:  # separate clients: real concurrent requests to the database
            code: int = own.post(
                f"/bills/{bill}/paid", headers=fresh, json={"due_on": TODAY.isoformat()}
            ).status_code
            return code

    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(lambda _: pay(), range(4)))
    assert codes == [200, 200, 200, 200]
    after = client.get("/runway", headers=fresh).json()["balance_minor"]
    assert before - after == 4000  # one payment, not four


def test_a_second_onboarding_after_skipping_currency_still_adds_pay_and_bill(
    client: TestClient, fresh: dict[str, str]
) -> None:
    assert (
        client.post("/onboarding", headers=fresh, json={"age_confirmed": True}).status_code == 200
    )
    created = _onboard(client, fresh)
    assert created["income_id"] and created["bill_id"]


def test_only_real_due_dates_can_be_marked_paid(client: TestClient, fresh: dict[str, str]) -> None:
    _onboard(client, fresh)
    bill = _bill(client, fresh, TODAY)
    off = TODAY + timedelta(days=3)  # a monthly bill isn't due 3 days after its due date
    r = client.post(f"/bills/{bill}/paid", headers=fresh, json={"due_on": off.isoformat()})
    assert r.status_code == 422


def test_paying_a_date_before_the_balance_was_given_records_no_payment(
    client: TestClient, fresh: dict[str, str]
) -> None:
    _onboard(client, fresh)  # balance given today
    old = TODAY - timedelta(days=30)
    bill = _bill(client, fresh, old)
    before = client.get("/runway", headers=fresh).json()["balance_minor"]
    paid = client.post(f"/bills/{bill}/paid", headers=fresh, json={"due_on": old.isoformat()})
    assert paid.status_code == 200 and paid.json()["transaction_id"] is None
    assert client.get("/runway", headers=fresh).json()["balance_minor"] == before


def test_the_currency_error_does_not_repeat_what_was_typed(
    client: TestClient, fresh: dict[str, str]
) -> None:
    r = client.post(
        "/onboarding", headers=fresh, json={"age_confirmed": True, "home_currency": "SECRETX"}
    )
    assert r.status_code == 422 and "SECRETX" not in r.text
