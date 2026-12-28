"""Notices, settings and push devices over HTTP (SPEC §7.3, §2 rule 6; DECISIONS D-020)."""

import base64
import os
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from core import crypto
from core.admin_db import get_admin_engine
from core.config import get_settings
from main import app

pytestmark = pytest.mark.db
KEYS = "k1:" + base64.urlsafe_b64encode(b"\x22" * 32).decode()


@pytest.fixture(autouse=True)
def secrets_keys(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("SECRETS_KEYS", KEYS)
    monkeypatch.setenv("JOB_TOKEN", "j" * 40)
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
    email = f"nwh-{uuid.uuid4().hex[:10]}@example.test"
    made = httpx.post(
        f"{s.supabase_url}/auth/v1/admin/users",
        headers=_admin(),
        json={"email": email, "password": "Notices-1x", "email_confirm": True},
        timeout=10,
    )
    made.raise_for_status()
    token = httpx.post(
        f"{s.supabase_url}/auth/v1/token?grant_type=password",
        headers={"apikey": s.supabase_secret_key},
        json={"email": email, "password": "Notices-1x"},
        timeout=10,
    ).json()["access_token"]
    return made.json()["id"], {"Authorization": f"Bearer {token}"}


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


def _device(endpoint: str) -> dict[str, Any]:
    return {
        "endpoint": endpoint,
        "keys": {
            "p256dh": base64.urlsafe_b64encode(b"\x04" + os.urandom(64)).decode().rstrip("="),
            "auth": base64.urlsafe_b64encode(os.urandom(16)).decode().rstrip("="),
        },
        "device_label": "Phone",
    }


def test_a_shared_device_only_gets_the_latest_persons_notices(
    client: TestClient, people: list[tuple[str, dict[str, str]]]
) -> None:
    (_, a_auth), (b, b_auth) = people
    endpoint = f"https://fcm.googleapis.com/fcm/send/{uuid.uuid4().hex}"
    assert (
        client.post("/push/subscriptions", headers=a_auth, json=_device(endpoint)).status_code
        == 201
    )
    assert len(client.get("/notifications/settings", headers=a_auth).json()["devices"]) == 1
    # B signs in on the same browser and turns notifications on: A's row for it is gone.
    assert (
        client.post("/push/subscriptions", headers=b_auth, json=_device(endpoint)).status_code
        == 201
    )
    assert client.get("/notifications/settings", headers=a_auth).json()["devices"] == []
    assert len(client.get("/notifications/settings", headers=b_auth).json()["devices"]) == 1
    with get_admin_engine().connect() as conn:
        stored = conn.execute(
            text("select endpoint_enc, keys_enc from public.push_subscriptions where user_id = :u"),
            {"u": b},
        ).one()
    assert "fcm.googleapis.com" not in stored[0]  # encrypted at rest
    # Signing out forgets this device.
    gone = client.post("/push/subscriptions/forget", headers=b_auth, json={"endpoint": endpoint})
    assert gone.json() == {"removed": 1}


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://fcm.googleapis.com/fcm/send/x",
        "https://169.254.169.254/latest/meta-data",
        "https://evil.example/push",
        "https://user:pw@fcm.googleapis.com/x",
        "https://fcm.googleapis.com:8443/x",
        "https://fcm.googleapis.com.evil.example/x",
        "https://evil.example" + chr(92) + ".push.apple.com/x",  # requests would go to evil.example
        "https://fcm.googleapis.com:abc/x",
    ],
)
def test_only_real_push_services_are_accepted(
    client: TestClient, people: list[tuple[str, dict[str, str]]], endpoint: str
) -> None:
    _, auth = people[0]
    assert (
        client.post("/push/subscriptions", headers=auth, json=_device(endpoint)).status_code == 422
    )


def test_settings_alerts_and_stopping_everything(
    client: TestClient, people: list[tuple[str, dict[str, str]]]
) -> None:
    _, auth = people[0]
    bad = client.patch("/notifications/settings", headers=auth, json={"time_zone": "Mars/Base"})
    assert bad.status_code == 422
    same = {"quiet_hours_start": "22:00", "quiet_hours_end": "22:00"}
    assert client.patch("/notifications/settings", headers=auth, json=same).status_code == 422
    view = client.patch(
        "/notifications/settings",
        headers=auth,
        json={"notify_email": True, "quiet_hours_start": "22:00", "quiet_hours_end": "07:30",
              "time_zone": "America/Chicago"},
    ).json()  # fmt: skip
    assert view["notify_email"] is True and view["quiet_hours_start"] == "22:00:00"
    assert view["time_zone"] == "America/Chicago" and view["notify_show_amounts"] is False
    tested = client.post("/notifications/test", headers=auth)
    assert tested.status_code == 200
    for _ in range(2):
        client.post("/notifications/test", headers=auth)
    assert client.post("/notifications/test", headers=auth).status_code == 429
    alerts = client.get("/alerts?unread=true", headers=auth).json()
    assert [a["type"] for a in alerts] == ["test", "test", "test"]
    assert client.post(f"/alerts/{alerts[0]['id']}/read", headers=auth).status_code == 200
    assert client.post("/alerts/read-all", headers=auth).json()["count"] == 2
    endpoint = f"https://fcm.googleapis.com/fcm/send/{uuid.uuid4().hex}"
    client.post("/push/subscriptions", headers=auth, json=_device(endpoint))
    stopped = client.post("/notifications/stop-all", headers=auth).json()
    assert stopped == {"status": "stopped", "devices_removed": 1}
    after = client.get("/notifications/settings", headers=auth).json()
    assert after["notify_push"] is False and after["notify_email"] is False
    with pytest.raises(Exception):  # noqa: B017 (any refusal: signed-in users can't forge notices)
        with get_admin_engine().connect() as conn:
            conn.execute(text("set role authenticated"))
            conn.execute(
                text("insert into public.alerts (local_date, type, key, severity, title, body,"
                     " short_text) values (current_date, 'test', 'forged', 'info', 'x', 'x', 'x')")
            )  # fmt: skip


def test_the_job_route_needs_its_token(client: TestClient) -> None:
    assert client.post("/jobs/night-watch").status_code == 401
    assert client.post("/jobs/night-watch", headers={"X-Job-Token": "wrong"}).status_code == 401
    odd = {"X-Job-Token": ("é" * 40).encode("latin-1")}  # a crafted non-ASCII header: 401, not 500
    assert client.post("/jobs/night-watch", headers=odd).status_code == 401


def test_a_sixth_device_gets_a_clear_answer(
    client: TestClient, people: list[tuple[str, dict[str, str]]]
) -> None:
    _, auth = people[0]
    codes = [
        client.post(
            "/push/subscriptions",
            headers=auth,
            json=_device(f"https://fcm.googleapis.com/fcm/send/{uuid.uuid4().hex}"),
        ).status_code
        for _ in range(6)
    ]
    assert codes == [201, 201, 201, 201, 201, 409]
    sixth = client.post(
        "/push/subscriptions",
        headers=auth,
        json=_device(f"https://fcm.googleapis.com/fcm/send/{uuid.uuid4().hex}"),
    )
    assert "Remove one first" in sixth.json()["detail"]


def test_a_shared_device_still_moves_after_a_key_rotation(
    client: TestClient,
    people: list[tuple[str, dict[str, str]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (_, a_auth), (_, b_auth) = people
    endpoint = f"https://fcm.googleapis.com/fcm/send/{uuid.uuid4().hex}"
    assert (
        client.post("/push/subscriptions", headers=a_auth, json=_device(endpoint)).status_code
        == 201
    )
    newer = "k2:" + base64.urlsafe_b64encode(b"3" * 32).decode()
    monkeypatch.setenv("SECRETS_KEYS", f"{newer},{KEYS}")  # DEPLOY.md 2b: new key first
    get_settings.cache_clear()
    crypto.keyring.cache_clear()
    assert (
        client.post("/push/subscriptions", headers=b_auth, json=_device(endpoint)).status_code
        == 201
    )
    assert client.get("/notifications/settings", headers=a_auth).json()["devices"] == []
    gone = client.post("/push/subscriptions/forget", headers=b_auth, json={"endpoint": endpoint})
    assert gone.json() == {"removed": 1}


def test_a_browser_leaves_the_other_account_even_when_this_one_is_full(
    client: TestClient, people: list[tuple[str, dict[str, str]]]
) -> None:
    (_, a_auth), (_, b_auth) = people
    shared = f"https://fcm.googleapis.com/fcm/send/{uuid.uuid4().hex}"
    assert (
        client.post("/push/subscriptions", headers=b_auth, json=_device(shared)).status_code == 201
    )
    for _ in range(5):
        client.post(
            "/push/subscriptions",
            headers=a_auth,
            json=_device(f"https://fcm.googleapis.com/fcm/send/{uuid.uuid4().hex}"),
        )
    full = client.post("/push/subscriptions", headers=a_auth, json=_device(shared))
    assert full.status_code == 409
    assert client.get("/notifications/settings", headers=b_auth).json()["devices"] == []


def test_parallel_saves_can_t_pass_the_cap(
    client: TestClient, people: list[tuple[str, dict[str, str]]]
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    _, auth = people[0]
    for _ in range(4):
        client.post(
            "/push/subscriptions",
            headers=auth,
            json=_device(f"https://fcm.googleapis.com/fcm/send/{uuid.uuid4().hex}"),
        )

    def save(_: int) -> int:
        with TestClient(app) as c:
            code: int = c.post(
                "/push/subscriptions",
                headers=auth,
                json=_device(f"https://fcm.googleapis.com/fcm/send/{uuid.uuid4().hex}"),
            ).status_code
            return code

    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = sorted(pool.map(save, range(4)))
    assert codes == [201, 409, 409, 409]
    assert len(client.get("/notifications/settings", headers=auth).json()["devices"]) == 5
