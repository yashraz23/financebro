"""The screenshot Inbox end to end, with a stand-in reader (needs the local stack).

SPEC §7.1 and §12 M3: proposals are applied once, declined payments never become spending, images
are deleted on confirm or discard, holds settle, the allowance holds under retries.
"""

import io
import logging
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text

import routes.inbox
import services.inbox
from core.admin_db import get_admin_engine
from core.config import get_settings
from core.llm import Usage
from main import app
from pipelines.inbox.reader import ReadOutcome
from pipelines.inbox.schema import ScreenshotResult

pytestmark = pytest.mark.db
PASSWORD = "Inbox-test-1"
TODAY = datetime.now(UTC).date()
MERCHANT = "Juniper Grocers"


def _admin() -> dict[str, str]:
    key = get_settings().supabase_secret_key
    return {"apikey": key, "Authorization": f"Bearer {key}"}


@dataclass
class Person:
    id: str
    auth: dict[str, str]
    usd: str  # checking account id
    eur: str  # euro cash account id


@pytest.fixture
def person() -> Iterator[Person]:
    s = get_settings()
    email = f"inbox-{uuid.uuid4().hex[:10]}@example.test"
    created = httpx.post(
        f"{s.supabase_url}/auth/v1/admin/users",
        headers=_admin(),
        json={"email": email, "password": PASSWORD, "email_confirm": True},
        timeout=10,
    )
    created.raise_for_status()
    user_id = created.json()["id"]
    with get_admin_engine().begin() as conn:
        conn.execute(
            text(
                "update public.profiles set home_currency = 'USD', time_zone = 'UTC'"
                " where user_id = :u"
            ),
            {"u": user_id},
        )
        usd, eur = (
            conn.execute(
                text(
                    "insert into public.accounts (user_id, name, type, currency)"
                    " values (:u, :n, :t, :c) returning id"
                ),
                {"u": user_id, "n": n, "t": t, "c": c},
            ).scalar_one()
            for n, t, c in (("Checking", "checking", "USD"), ("Travel cash", "cash", "EUR"))
        )
    token = httpx.post(
        f"{s.supabase_url}/auth/v1/token?grant_type=password",
        headers={"apikey": s.supabase_secret_key},
        json={"email": email, "password": PASSWORD},
        timeout=10,
    ).json()["access_token"]
    yield Person(user_id, {"Authorization": f"Bearer {token}"}, str(usd), str(eur))
    httpx.delete(f"{s.supabase_url}/auth/v1/admin/users/{user_id}", headers=_admin(), timeout=10)


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


def png(seed: int, size: tuple[int, int] = (60, 120)) -> bytes:
    """A distinct little image per seed (different pixels, so a different fingerprint)."""
    image = Image.new("RGB", size, (seed % 256, (seed * 7) % 256, (seed * 13) % 256))
    image.putpixel((seed % size[0], 0), (255, 255, 255))
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def txn(kind: str, amount_text: str | None, **kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "kind": kind,
        "amount_text": amount_text,
        "currency": "USD",
        "merchant": MERCHANT,
        "occurred_at": TODAY.isoformat(),
        "suggested_category": "groceries",
        "unsure_about": [],
    }
    return {**base, **kw}


class StubReader:
    model = "stub/reader"

    def __init__(self, *readings: dict[str, Any], error: str | None = None) -> None:
        self.readings = list(readings)
        self.error = error
        self.calls = 0

    def read(self, jpeg: bytes, width: int, height: int, today: date) -> ReadOutcome:
        self.calls += 1
        usage = Usage(self.model, "stub", 1000, 100, 900)
        if self.error:
            return ReadOutcome(None, None, self.error, self.model)  # type: ignore[arg-type]
        reading = self.readings[min(self.calls, len(self.readings)) - 1]
        return ReadOutcome(ScreenshotResult.model_validate(reading), usage, None, self.model)


@pytest.fixture
def use_reader(monkeypatch: pytest.MonkeyPatch) -> Any:
    def install(reader: StubReader | None) -> StubReader | None:
        monkeypatch.setattr(routes.inbox, "get_reader", lambda: reader)
        return reader

    return install


def send(client: TestClient, p: Person, data: bytes, **params: Any) -> httpx.Response:
    response: httpx.Response = client.post(
        "/uploads", headers={**p.auth, "Content-Type": "image/png"}, content=data, params=params
    )
    return response


def inbox(client: TestClient, p: Person) -> dict[str, Any]:
    r = client.get("/inbox", headers=p.auth)
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def only_upload(client: TestClient, p: Person) -> dict[str, Any]:
    (upload,) = inbox(client, p)["uploads"]
    found: dict[str, Any] = upload
    return found


def transactions(client: TestClient, p: Person) -> list[dict[str, Any]]:
    r = client.get("/transactions", headers=p.auth)
    assert r.status_code == 200
    rows: list[dict[str, Any]] = r.json()
    return rows


def test_read_confirm_and_discard_delete_the_image(
    client: TestClient, person: Person, use_reader: Any, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    use_reader(
        StubReader(
            {
                "is_financial": True,
                "transactions": [
                    txn("purchase", "-$23.40"),
                    txn("refund", "+$5.00", merchant="Blue Fern Books"),
                    txn("declined", "$99.00", merchant="Pixel Plaza"),
                    txn("payment_request", "$15.00", merchant="Sam R."),
                ],
            }
        )
    )
    r = send(client, person, png(1))
    assert r.status_code == 201, r.text
    upload = only_upload(client, person)
    assert upload["status"] == "ready"
    assert (upload["declined_count"], upload["request_count"]) == (1, 1)
    assert upload["has_image"] is True
    purchase, refund = upload["proposals"]  # the declined payment and the request are not here
    assert (purchase["kind"], purchase["amount_minor"]) == ("purchase", 2340)
    assert purchase["account_id"] == person.usd
    image = client.get(f"/uploads/{upload['id']}/image", headers=person.auth)
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/jpeg"
    assert "no-store" in image.headers["cache-control"]

    ok = client.post(
        f"/proposals/{purchase['id']}/confirm", headers=person.auth, json={"account_id": person.usd}
    )
    assert ok.status_code == 200, ok.text
    again = client.post(
        f"/proposals/{purchase['id']}/confirm", headers=person.auth, json={"account_id": person.usd}
    )
    assert again.status_code == 409  # applied once
    assert client.get(f"/uploads/{upload['id']}/image", headers=person.auth).status_code == 200

    gone = client.post(f"/proposals/{refund['id']}/discard", headers=person.auth)
    assert gone.status_code == 200
    assert client.get(f"/uploads/{upload['id']}/image", headers=person.auth).status_code == 404
    assert only_upload(client, person)["status"] == "done"
    with get_admin_engine().connect() as conn:
        left = conn.execute(
            text("select count(*) from public.upload_images where upload_id = :u"),
            {"u": upload["id"]},
        ).scalar_one()
    assert left == 0

    rows = transactions(client, person)
    assert [(t["kind"], t["amount_minor"], t["merchant"]) for t in rows] == [
        ("purchase", -2340, MERCHANT)
    ]  # one purchase; the refund was discarded, the declined payment never became anything
    assert MERCHANT not in caplog.text and "23.40" not in caplog.text


def test_same_screenshot_again(client: TestClient, person: Person, use_reader: Any) -> None:
    reader = use_reader(
        StubReader({"is_financial": True, "transactions": [txn("purchase", "$8.00")]})
    )
    assert send(client, person, png(2)).json()["status"] == "read"
    assert send(client, person, png(2)).json()["status"] == "in_inbox"  # no second read
    assert reader.calls == 1
    (proposal,) = only_upload(client, person)["proposals"]
    client.post(
        f"/proposals/{proposal['id']}/confirm", headers=person.auth, json={"account_id": person.usd}
    )
    assert send(client, person, png(2)).json()["status"] == "already_added"
    assert reader.calls == 1
    assert send(client, person, png(2), force="true").json()["status"] == "read"
    assert reader.calls == 2


def test_not_financial_and_failed_reads_keep_no_image(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    use_reader(StubReader({"is_financial": False, "transactions": []}))
    send(client, person, png(3))
    use_reader(StubReader(error="unreadable_reply"))
    send(client, person, png(4))
    use_reader(None)  # no OpenRouter key and not a local fake
    send(client, person, png(5))
    uploads = {u["status"]: u for u in inbox(client, person)["uploads"]}
    assert set(uploads) == {"not_financial", "failed"}
    assert all(not u["has_image"] for u in inbox(client, person)["uploads"])
    codes = sorted(u["error_code"] or "" for u in inbox(client, person)["uploads"])
    assert codes == ["", "reader_unavailable", "unreadable_reply"]


def test_the_monthly_allowance_counts_reads_and_refuses_politely(
    client: TestClient, person: Person, use_reader: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings().model_copy(update={"screenshot_monthly_allowance": 2})
    monkeypatch.setattr(services.inbox, "get_settings", lambda: settings)
    use_reader(StubReader({"is_financial": True, "transactions": [txn("purchase", "$1.00")]}))
    assert send(client, person, png(10)).status_code == 201
    assert send(client, person, png(11)).status_code == 201
    refused = send(client, person, png(12))
    assert refused.status_code == 429
    assert "add it by hand" in refused.json()["detail"]
    assert inbox(client, person)["allowance"] == {"used": 2, "limit": 2}
    # Re-sending a screenshot already in the inbox costs nothing and isn't refused.
    assert send(client, person, png(10)).json()["status"] == "in_inbox"


def test_the_app_wide_cap_pauses_reading(
    client: TestClient, person: Person, use_reader: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings().model_copy(update={"llm_monthly_cap_micro_usd": 0})
    monkeypatch.setattr(services.inbox, "get_settings", lambda: settings)
    use_reader(StubReader({"is_financial": True, "transactions": []}))
    r = send(client, person, png(13))
    assert r.status_code == 503 and "by hand" in r.json()["detail"]


def test_a_euro_receipt_on_a_dollar_account_needs_the_dollar_amount(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    use_reader(
        StubReader(
            {"is_financial": True, "transactions": [txn("purchase", "12,50 €", currency="EUR")]}
        )
    )
    send(client, person, png(20))
    (p,) = only_upload(client, person)["proposals"]
    assert (p["amount_minor"], p["currency"], p["account_id"]) == (1250, "EUR", person.eur)
    url = f"/proposals/{p['id']}/confirm"
    refused = client.post(url, headers=person.auth, json={"account_id": person.usd})
    assert refused.status_code == 422
    assert "EUR" in refused.json()["detail"] and "USD" in refused.json()["detail"]
    ok = client.post(
        url, headers=person.auth, json={"account_id": person.usd, "amount_minor": 1371}
    )
    assert ok.status_code == 200
    with get_admin_engine().connect() as conn:
        row = conn.execute(
            text(
                "select amount_minor, currency, original_amount_minor, original_currency, source"
                " from public.transactions where id = :t"
            ),
            {"t": ok.json()["transaction_id"]},
        ).one()
    assert tuple(row) == (-1371, "USD", -1250, "EUR", "screenshot")


def test_a_shared_symbol_is_settled_by_the_accounts_currency(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    use_reader(
        StubReader(
            {"is_financial": True, "transactions": [txn("purchase", "€7.00", currency=None)]}
        )
    )
    send(client, person, png(21))
    (p,) = only_upload(client, person)["proposals"]
    assert p["currency"] == "EUR"  # the symbol names one currency
    ok = client.post(
        f"/proposals/{p['id']}/confirm", headers=person.auth, json={"account_id": person.eur}
    )
    assert ok.status_code == 200


def test_a_pending_hold_is_settled_by_the_final_charge(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    use_reader(
        StubReader(
            {
                "is_financial": True,
                "transactions": [txn("pending_hold", "$1.00", merchant="Metro Fuel 0042")],
            }
        )
    )
    send(client, person, png(30))
    (hold_p,) = only_upload(client, person)["proposals"]
    held = client.post(
        f"/proposals/{hold_p['id']}/confirm", headers=person.auth, json={"account_id": person.usd}
    )
    hold_id = held.json()["transaction_id"]
    assert transactions(client, person)[0]["amount_minor"] == -100

    use_reader(
        StubReader(
            {
                "is_financial": True,
                "transactions": [txn("purchase", "$45.10", merchant="METRO FUEL")],
            }
        )
    )
    send(client, person, png(31))
    final = next(u for u in inbox(client, person)["uploads"] if u["proposals"])["proposals"][0]
    assert final["replaces_hold"]["id"] == hold_id
    body = {"account_id": person.usd, "replace_hold_id": hold_id}
    settled = client.post(f"/proposals/{final['id']}/confirm", headers=person.auth, json=body)
    assert settled.status_code == 200
    assert settled.json()["transaction_id"] == hold_id  # the same row, now final
    rows = transactions(client, person)
    assert [t["amount_minor"] for t in rows] == [-4510]


def test_copies_from_two_screenshots_flag_each_other(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    reading = {"is_financial": True, "transactions": [txn("purchase", "$23.40")]}
    use_reader(StubReader(reading, reading))
    send(client, person, png(40))
    send(client, person, png(41))  # another device's screenshot of the same purchase
    first, second = (u["proposals"][0] for u in reversed(inbox(client, person)["uploads"]))
    assert [d["id"] for d in second["duplicates"]] == [first["id"]]
    client.post(
        f"/proposals/{first['id']}/confirm", headers=person.auth, json={"account_id": person.usd}
    )
    flagged = next(u for u in inbox(client, person)["uploads"] if u["proposals"])["proposals"][0]
    assert flagged["duplicates"][0]["source"] == "transaction"  # still flagged after confirming


def test_two_taps_at_once_still_delete_the_image(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    use_reader(
        StubReader(
            {
                "is_financial": True,
                "transactions": [
                    txn("purchase", "$3.00"),
                    txn("purchase", "$4.00", merchant="Corner Cafe"),
                ],
            }
        )
    )
    send(client, person, png(50))
    upload = only_upload(client, person)
    a, b = upload["proposals"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda p: (
                    client.post(
                        f"/proposals/{p['id']}/confirm",
                        headers=person.auth,
                        json={"account_id": person.usd},
                    ).status_code
                ),
                [a, b],
            )
        )
    assert results == [200, 200]
    assert client.get(f"/uploads/{upload['id']}/image", headers=person.auth).status_code == 404


def test_the_same_proposal_confirmed_twice_at_once_adds_one_transaction(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    use_reader(StubReader({"is_financial": True, "transactions": [txn("purchase", "$6.00")]}))
    send(client, person, png(51))
    (p,) = only_upload(client, person)["proposals"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = sorted(
            pool.map(
                lambda _: (
                    client.post(
                        f"/proposals/{p['id']}/confirm",
                        headers=person.auth,
                        json={"account_id": person.usd},
                    ).status_code
                ),
                range(4),
            )
        )
    assert codes == [200, 409, 409, 409]
    assert len(transactions(client, person)) == 1


def test_discarding_the_whole_screenshot(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    use_reader(
        StubReader(
            {
                "is_financial": True,
                "transactions": [txn("purchase", "$3.00"), txn("refund", "$1.00")],
            }
        )
    )
    send(client, person, png(60))
    upload = only_upload(client, person)
    assert client.post(f"/uploads/{upload['id']}/discard", headers=person.auth).status_code == 200
    after = only_upload(client, person)
    assert (after["status"], after["proposals"], after["has_image"]) == ("done", [], False)


def test_an_old_hold_can_be_answered(client: TestClient, person: Person) -> None:
    with get_admin_engine().begin() as conn:
        hold = conn.execute(
            text(
                "insert into public.transactions (user_id, account_id, amount_minor, currency,"
                " kind, occurred_at, source, status)"
                " values (:u, :a, -17500, 'USD', 'purchase', :at, 'manual', 'pending')"
                " returning id"
            ),
            {"u": person.id, "a": person.usd, "at": datetime.now(UTC) - timedelta(days=9)},
        ).scalar_one()
    (old,) = inbox(client, person)["old_holds"]
    assert (old["id"], old["amount_minor"]) == (str(hold), 17500)
    r = client.post(f"/holds/{hold}", headers=person.auth, json={"went_through": False})
    assert r.json() == {"status": "removed"}
    assert inbox(client, person)["old_holds"] == []
    assert (
        client.post(f"/holds/{hold}", headers=person.auth, json={"went_through": True}).status_code
        == 404
    )


@pytest.mark.parametrize(
    ("content_type", "data", "code"),
    [
        ("image/gif", b"GIF89a", 415),
        ("application/json", b"{}", 415),
        ("image/png", b"not really a png", 422),
        ("image/png", b"\x89PNG\r\n\x1a\n" + b"\0" * (10 * 1024 * 1024), 413),
    ],
)
def test_bad_uploads_are_refused(
    client: TestClient, person: Person, use_reader: Any, content_type: str, data: bytes, code: int
) -> None:
    use_reader(StubReader({"is_financial": True, "transactions": []}))
    r = client.post("/uploads", headers={**person.auth, "Content-Type": content_type}, content=data)
    assert r.status_code == code
    assert inbox(client, person)["uploads"] == []


def test_accounts_can_be_added(client: TestClient, person: Person) -> None:
    r = client.post(
        "/accounts",
        headers=person.auth,
        json={"name": "Visa", "type": "credit_card", "currency": "usd"},
    )
    assert r.status_code == 201
    assert (r.json()["type"], r.json()["currency"]) == ("credit_card", "USD")
    assert (
        client.post(
            "/accounts", headers=person.auth, json={"name": " ", "type": "cash", "currency": "USD"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/accounts", headers=person.auth, json={"name": "X", "type": "cash", "currency": "ZZZ"}
        ).status_code
        == 422
    )


# ---- Fixes from the end-of-M3 review -------------------------------------------------------


def _admin_insert_txn(p: Person, account: str, minor: int, merchant: str, days_ago: int) -> str:
    with get_admin_engine().begin() as conn:
        found = conn.execute(
            text(
                "insert into public.transactions (user_id, account_id, amount_minor, currency,"
                " kind, merchant, occurred_at, source)"
                " values (:u, :a, :m, 'USD', 'purchase', :mer, :at, 'manual') returning id"
            ),
            {
                "u": p.id,
                "a": account,
                "m": minor,
                "mer": merchant,
                "at": datetime.now(UTC) - timedelta(days=days_ago),
            },
        ).scalar_one()
    return str(found)


def test_a_hold_on_a_card_is_settled_on_the_card(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    card = client.post(
        "/accounts",
        headers=person.auth,
        json={"name": "Visa", "type": "credit_card", "currency": "USD"},
    ).json()["id"]
    use_reader(
        StubReader(
            {
                "is_financial": True,
                "transactions": [txn("pending_hold", "$175.00", merchant="Harborview Hotel")],
            }
        )
    )
    send(client, person, png(70))
    (hold_p,) = only_upload(client, person)["proposals"]
    hold_id = client.post(
        f"/proposals/{hold_p['id']}/confirm", headers=person.auth, json={"account_id": card}
    ).json()["transaction_id"]
    use_reader(
        StubReader(
            {
                "is_financial": True,
                "transactions": [txn("purchase", "$175.00", merchant="Harborview Hotel")],
            }
        )
    )
    send(client, person, png(71))
    final = next(u for u in inbox(client, person)["uploads"] if u["proposals"])["proposals"][0]
    assert final["replaces_hold"]["account_id"] == card  # so the card can switch to it
    url = f"/proposals/{final['id']}/confirm"
    wrong = client.post(
        url, headers=person.auth, json={"account_id": person.usd, "replace_hold_id": hold_id}
    )
    assert wrong.status_code == 422 and "Visa" in wrong.json()["detail"]
    ok = client.post(
        url, headers=person.auth, json={"account_id": card, "replace_hold_id": hold_id}
    )
    assert ok.status_code == 200 and ok.json()["transaction_id"] == hold_id


def test_an_old_purchase_is_still_flagged_as_a_duplicate(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    old = _admin_insert_txn(person, person.usd, -6418, MERCHANT, 40)
    when = (datetime.now(UTC) - timedelta(days=40)).date().isoformat()
    use_reader(
        StubReader(
            {"is_financial": True, "transactions": [txn("purchase", "$64.18", occurred_at=when)]}
        )
    )
    send(client, person, png(72))
    (p,) = only_upload(client, person)["proposals"]
    assert [d["id"] for d in p["duplicates"]] == [old]


def test_a_foreign_receipt_already_added_is_flagged_in_its_own_currency(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    receipt = {
        "is_financial": True,
        "transactions": [txn("purchase", "23,40 €", currency="EUR", merchant="Cafe Lumiere")],
    }
    use_reader(StubReader(receipt, receipt))
    send(client, person, png(73))
    (first,) = only_upload(client, person)["proposals"]
    client.post(
        f"/proposals/{first['id']}/confirm",
        headers=person.auth,
        json={"account_id": person.usd, "amount_minor": 2510},
    )
    send(client, person, png(74))
    second = next(u for u in inbox(client, person)["uploads"] if u["proposals"])["proposals"][0]
    assert second["duplicates"] and second["duplicates"][0]["currency"] == "EUR"


def test_a_screenshot_of_a_bill_payment_pays_the_bill_once(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    due = (TODAY + timedelta(days=3)).isoformat()
    bill = client.post(
        "/bills",
        headers=person.auth,
        json={
            "name": "Rent",
            "amount_minor": 90000,
            "due_on": due,
            "repeat": "monthly",
            "type": "housing",
        },
    )
    assert bill.status_code == 201, bill.text
    bill_id = bill.json()["id"]
    use_reader(
        StubReader(
            {
                "is_financial": True,
                "transactions": [txn("transfer_out", "-$900.00", merchant="Rent payment")],
            }
        )
    )
    send(client, person, png(75))
    (p,) = only_upload(client, person)["proposals"]
    assert p["pays_bill"]["id"] == bill_id and p["pays_bill"]["preselect"] is True
    ok = client.post(
        f"/proposals/{p['id']}/confirm",
        headers=person.auth,
        json={"account_id": person.usd, "pays_bill_id": bill_id},
    )
    assert ok.status_code == 200, ok.text
    with get_admin_engine().connect() as conn:
        excluded = conn.execute(
            text("select excluded_from_spend from public.transactions where id = :t"),
            {"t": ok.json()["transaction_id"]},
        ).scalar_one()
        linked = conn.execute(
            text(
                "select paid_transaction_id from public.bill_occurrences"
                " where bill_id = :b and due_on = :d and status = 'paid'"
            ),
            {"b": bill_id, "d": due},
        ).scalar_one()
    assert excluded is True and str(linked) == ok.json()["transaction_id"]
    bills = client.get("/bills", headers=person.auth).json()
    assert next(b for b in bills if b["id"] == bill_id)["next_due_on"] > due  # moved on
    # Marking that same due date paid again records nothing more.
    again = client.post(f"/bills/{bill_id}/paid", headers=person.auth, json={"due_on": due})
    assert again.status_code == 200 and again.json()["transaction_id"] is None
    assert [t["amount_minor"] for t in transactions(client, person)] == [-90000]


def test_clearing_the_merchant_stores_none_of_the_readers_text(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    use_reader(
        StubReader(
            {"is_financial": True, "transactions": [txn("purchase", "$9.00", merchant="Odd Text")]}
        )
    )
    send(client, person, png(76))
    (p,) = only_upload(client, person)["proposals"]
    client.post(
        f"/proposals/{p['id']}/confirm",
        headers=person.auth,
        json={"account_id": person.usd, "merchant": ""},
    )
    assert transactions(client, person)[0]["merchant"] is None


def test_another_currency_without_the_accounts_amount_is_refused(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    use_reader(
        StubReader(
            {"is_financial": True, "transactions": [txn("purchase", "C$25.00", currency="CAD")]}
        )
    )
    send(client, person, png(77))
    (p,) = only_upload(client, person)["proposals"]
    r = client.post(
        f"/proposals/{p['id']}/confirm", headers=person.auth, json={"account_id": person.usd}
    )
    assert r.status_code == 422 and "CAD" in r.json()["detail"]


def test_discarding_while_reading_stays_discarded(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    class DiscardMidRead(StubReader):
        def read(self, jpeg: bytes, width: int, height: int, today: date) -> ReadOutcome:
            with get_admin_engine().begin() as conn:  # the user taps Discard in another tab
                conn.execute(
                    text("update public.uploads set status = 'done' where user_id = :u"),
                    {"u": person.id},
                )
            return super().read(jpeg, width, height, today)

    use_reader(DiscardMidRead({"is_financial": True, "transactions": [txn("purchase", "$3.00")]}))
    send(client, person, png(78))
    upload = only_upload(client, person)
    assert (upload["status"], upload["proposals"]) == ("done", [])


# ---- Fixes from the M3 fix check ------------------------------------------------------------


def _admin_hold(p: Person, minor: int, merchant: str, days_ago: int) -> str:
    with get_admin_engine().begin() as conn:
        found = conn.execute(
            text(
                "insert into public.transactions (user_id, account_id, amount_minor, currency,"
                " kind, merchant, occurred_at, source, status)"
                " values (:u, :a, :m, 'USD', 'purchase', :mer, :at, 'screenshot', 'pending')"
                " returning id"
            ),
            {
                "u": p.id,
                "a": p.usd,
                "m": minor,
                "mer": merchant,
                "at": datetime.now(UTC) - timedelta(days=days_ago),
            },
        ).scalar_one()
    return str(found)


def test_a_hold_from_six_days_ago_is_offered(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    hold = _admin_hold(person, -20000, "Harborview Hotel", 6)
    use_reader(
        StubReader(
            {
                "is_financial": True,
                "transactions": [txn("purchase", "$180.00", merchant="Harborview Hotel")],
            }
        )
    )
    send(client, person, png(80))
    (p,) = only_upload(client, person)["proposals"]
    assert p["replaces_hold"]["id"] == hold


def test_a_settled_hold_still_flags_a_later_copy_of_the_final_charge(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    hold = _admin_hold(person, -20000, "Harborview Hotel", 5)
    final = {
        "is_financial": True,
        "transactions": [txn("purchase", "$180.00", merchant="Harborview Hotel")],
    }
    use_reader(StubReader(final, final))
    send(client, person, png(81))
    (p,) = only_upload(client, person)["proposals"]
    settled = client.post(
        f"/proposals/{p['id']}/confirm",
        headers=person.auth,
        json={"account_id": person.usd, "replace_hold_id": hold},
    )
    assert settled.status_code == 200
    send(client, person, png(82))  # the bank statement shows the same $180 charge
    again = next(u for u in inbox(client, person)["uploads"] if u["proposals"])["proposals"][0]
    assert [d["id"] for d in again["duplicates"]] == [hold]


def test_a_name_match_with_another_amount_is_offered_but_not_ticked(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    client.post(
        "/bills",
        headers=person.auth,
        json={
            "name": "Uber One",
            "amount_minor": 999,
            "due_on": (TODAY + timedelta(days=3)).isoformat(),
            "repeat": "monthly",
            "type": "subscription",
        },
    )
    use_reader(
        StubReader(
            {
                "is_financial": True,
                "transactions": [txn("purchase", "$23.10", merchant="Uber Eats")],
            }
        )
    )
    send(client, person, png(83))
    (p,) = only_upload(client, person)["proposals"]
    assert p["pays_bill"]["name"] == "Uber One" and p["pays_bill"]["preselect"] is False


def test_a_paid_one_time_bill_is_not_offered_again(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    due = (TODAY + timedelta(days=2)).isoformat()
    bill = client.post(
        "/bills",
        headers=person.auth,
        json={
            "name": "Dentist",
            "amount_minor": 12000,
            "due_on": due,
            "repeat": "once",
            "type": "medical",
        },
    ).json()["id"]
    client.post(
        f"/bills/{bill}/paid", headers=person.auth, json={"due_on": due, "record_payment": False}
    )
    use_reader(
        StubReader(
            {"is_financial": True, "transactions": [txn("purchase", "$120.00", merchant="Dentist")]}
        )
    )
    send(client, person, png(84))
    (p,) = only_upload(client, person)["proposals"]
    assert p["pays_bill"] is None


def test_a_stale_card_cannot_pay_the_next_due_date(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    due = (TODAY + timedelta(days=2)).isoformat()
    bill = client.post(
        "/bills",
        headers=person.auth,
        json={
            "name": "Rent",
            "amount_minor": 90000,
            "due_on": due,
            "repeat": "monthly",
            "type": "housing",
        },
    ).json()["id"]
    use_reader(
        StubReader(
            {
                "is_financial": True,
                "transactions": [txn("transfer_out", "-$900.00", merchant="Rent")],
            }
        )
    )
    send(client, person, png(85))
    (p,) = only_upload(client, person)["proposals"]
    assert p["pays_bill"]["due_on"] == due
    client.post(f"/bills/{bill}/paid", headers=person.auth, json={"due_on": due})  # another tab
    r = client.post(
        f"/proposals/{p['id']}/confirm",
        headers=person.auth,
        json={"account_id": person.usd, "pays_bill_id": bill, "pays_bill_due_on": due},
    )
    assert r.status_code == 409
    assert [t["amount_minor"] for t in transactions(client, person)] == [-90000]  # still once


def test_an_outsized_reported_cost_is_recorded_at_the_ceiling(
    client: TestClient, person: Person, use_reader: Any
) -> None:
    class Pricey(StubReader):
        def read(self, jpeg: bytes, width: int, height: int, today: date) -> ReadOutcome:
            out = super().read(jpeg, width, height, today)
            return ReadOutcome(
                out.result, Usage(self.model, "x", 20_000_000, 1, 1_500_000), None, self.model
            )

    use_reader(Pricey({"is_financial": True, "transactions": [txn("purchase", "$1.00")]}))
    assert send(client, person, png(86)).status_code == 201
    with get_admin_engine().connect() as conn:
        row = conn.execute(
            text("select input_tokens, cost_micro_usd from public.llm_usage where user_id = :u"),
            {"u": person.id},
        ).one()
    assert tuple(row) == (10_000_000, 1_000_000)
