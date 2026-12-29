"""Open signup, the public demo, export and delete against the real stack (SPEC §9, §12 M8;
DECISIONS D-025). Fresh users per test, deleted afterwards."""

import json
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from core.admin_db import get_admin_engine
from core.auth import Claims
from core.config import get_settings
from core.llm import Usage
from main import app
from pipelines.coach import agent
from routes import launch
from services.export import EXPORTED, LEFT_OUT

pytestmark = pytest.mark.db
PASSWORD = "Launch-test-1"


@dataclass(frozen=True)
class Person:
    id: str
    email: str
    auth: dict[str, str]


def _url(path: str) -> str:
    return f"{get_settings().supabase_url}/auth/v1{path}"


def _key() -> dict[str, str]:
    return {"apikey": get_settings().supabase_secret_key}


def _admin() -> dict[str, str]:
    return {**_key(), "Authorization": f"Bearer {get_settings().supabase_secret_key}"}


def _sql(statement: str, **params: Any) -> Any:
    with get_admin_engine().begin() as conn:
        result = conn.execute(text(statement), params)
        return result.all() if result.returns_rows else None


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("READER_MODE", "fake")
    get_settings.cache_clear()
    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


@pytest.fixture
def make() -> Iterator[Callable[[], Person]]:
    made: list[str] = []

    def person() -> Person:
        email = f"launch-{uuid.uuid4().hex[:10]}@example.test"
        r = httpx.post(
            _url("/admin/users"),
            headers=_admin(),
            json={"email": email, "password": PASSWORD, "email_confirm": True},
            timeout=10,
        )
        r.raise_for_status()
        made.append(r.json()["id"])
        token = httpx.post(
            _url("/token?grant_type=password"),
            headers=_key(),
            json={"email": email, "password": PASSWORD},
            timeout=10,
        ).json()["access_token"]
        return Person(r.json()["id"], email, {"Authorization": f"Bearer {token}"})

    yield person
    for uid in made:
        httpx.delete(_url(f"/admin/users/{uid}"), headers=_admin(), timeout=10)


@pytest.fixture
def visitor() -> Iterator[Callable[[], Person]]:
    made: list[str] = []

    def anonymous() -> Person:
        r = httpx.post(_url("/signup"), headers=_key(), json={}, timeout=10)
        r.raise_for_status()
        body = r.json()
        made.append(body["user"]["id"])
        return Person(made[-1], "", {"Authorization": f"Bearer {body['access_token']}"})

    yield anonymous
    for uid in made:
        httpx.delete(_url(f"/admin/users/{uid}"), headers=_admin(), timeout=10)


@pytest.fixture
def signups() -> Iterator[Callable[[str], None]]:
    yield lambda mode: _sql("update public.app_settings set signups = :m", m=mode)
    _sql("update public.app_settings set signups = 'auto', monthly_cap_micro_usd = 20000000,"
         " demo_max_active = 200")  # fmt: skip


# ---- The demo -----------------------------------------------------------------------------------


@pytest.mark.parametrize("persona", ["maya", "devon", "rosa", "walt"])
def test_a_stranger_gets_their_own_copy_of_any_demo_person(
    client: TestClient, visitor: Callable[[], Person], persona: str
) -> None:
    v = visitor()
    assert client.post("/demo", headers=v.auth, json={"persona": persona}).status_code == 201
    runway = client.get("/runway", headers=v.auth).json()
    assert runway["has_accounts"] and runway["balance_minor"] > 0 and runway["departures"]
    assert client.get("/groups", headers=v.auth).status_code == 200
    # Once only, so a reload can't double the data.
    assert client.post("/demo", headers=v.auth, json={"persona": persona}).status_code == 409


def test_demo_visitors_never_share_anything(
    client: TestClient, visitor: Callable[[], Person]
) -> None:
    a, b = visitor(), visitor()
    for v in (a, b):
        client.post("/demo", headers=v.auth, json={"persona": "maya"})
    bill = client.get("/bills", headers=a.auth).json()[0]["id"]
    assert client.delete(f"/bills/{bill}", headers=b.auth).status_code == 404
    assert client.delete(f"/bills/{bill}", headers=a.auth).status_code == 204
    ids = [{x["id"] for x in client.get("/accounts", headers=v.auth).json()} for v in (a, b)]
    assert ids[0] and ids[1] and not ids[0] & ids[1]


def test_nothing_in_the_demo_reaches_outside_it(
    client: TestClient, visitor: Callable[[], Person], make: Callable[[], Person]
) -> None:
    v = visitor()
    client.post("/demo", headers=v.auth, json={"persona": "maya"})
    group = client.get("/groups", headers=v.auth).json()["groups"][0]["id"]
    seats = client.get(f"/groups/{group}", headers=v.auth).json()["members"]
    guest = next(s["id"] for s in seats if s["id"] is not None)
    tries: list[tuple[str, str, Any]] = [
        ("POST", "/uploads", None),
        ("POST", f"/groups/{group}/members/{guest}/invite", None),
        ("POST", "/invites/claim", {"token": "x" * 43, "age_confirmed": True}),
        ("PATCH", "/notifications/settings", {"notify_email": True}),
        ("POST", "/push/subscriptions", {}),
        ("POST", "/calendar/google", {"url": "https://calendar.google.com/x"}),
    ]
    for method, path, body in tries:
        r = client.request(method, path, headers=v.auth, json=body)
        assert r.status_code == 403 and "demo" in r.json()["detail"], path
    # And a real account can't be filled with demo data.
    assert client.post("/demo", headers=make().auth, json={"persona": "maya"}).status_code == 403


def test_demo_coach_messages_are_few_and_capped_for_everyone(
    client: TestClient, visitor: Callable[[], Person], monkeypatch: pytest.MonkeyPatch
) -> None:
    v = visitor()
    client.post("/demo", headers=v.auth, json={"persona": "devon"})
    ask = {"text": "How am I doing?"}
    codes = [
        client.post("/coach/messages", headers=v.auth, json=ask).status_code
        for _ in range(agent.DEMO_ALLOWANCE + 1)
    ]
    assert codes == [200] * agent.DEMO_ALLOWANCE + [429]
    monkeypatch.setenv("DEMO_DAILY_CAP_MICRO_USD", "0")
    get_settings.cache_clear()
    other = visitor()
    client.post("/demo", headers=other.auth, json={"persona": "devon"})
    assert client.post("/coach/messages", headers=other.auth, json=ask).status_code == 503


def test_demo_rows_for_someone_else_are_refused(
    visitor: Callable[[], Person], make: Callable[[], Person]
) -> None:
    v, victim = visitor(), make()
    row = {"id": str(uuid.uuid4()), "user_id": victim.id, "name": "x", "type": "cash"}
    with (
        pytest.raises(Exception, match="belong to the visitor"),
        get_admin_engine().begin() as conn,
    ):
        conn.execute(
            text("select set_config('request.jwt.claims', :c, true)"), {"c": f'{{"sub":"{v.id}"}}'}
        )
        conn.execute(
            text("select public.load_demo('{}', jsonb_build_array(jsonb_build_object("
                 "'table', 'accounts', 'rows', jsonb_build_array(cast(:r as jsonb)))))"),
            {"r": json.dumps(row)},
        )  # fmt: skip


def test_the_demo_is_erased_after_a_day_and_real_people_are_not(
    client: TestClient, visitor: Callable[[], Person], make: Callable[[], Person]
) -> None:
    old, new, real = visitor(), visitor(), make()
    client.post("/demo", headers=old.auth, json={"persona": "maya"})
    _sql(
        "update auth.users set created_at = now() - interval '2 days' where id in (:a, :b)",
        a=old.id,
        b=real.id,
    )
    _sql("select public.sweep_demos()")
    left = {str(r[0]) for r in _sql("select user_id from public.profiles")}
    assert old.id not in left and {new.id, real.id} <= left
    assert _sql("select count(*) from public.transactions where user_id = :u", u=old.id)[0][0] == 0


def test_a_visitor_is_a_demo_before_picking_anyone(visitor: Callable[[], Person]) -> None:
    """The paid jobs (calendar, notices) skip is_demo, so it can't depend on /demo being called."""
    v = visitor()
    assert _sql("select is_demo from public.profiles where user_id = :u", u=v.id)[0][0] is True


def test_a_swept_visitor_is_told_to_start_again(
    client: TestClient, visitor: Callable[[], Person]
) -> None:
    v = visitor()
    _sql("delete from auth.users where id = :u", u=v.id)
    assert client.post("/demo", headers=v.auth, json={"persona": "walt"}).status_code == 401


def test_deleting_during_a_coach_answer_still_counts_its_cost(
    visitor: Callable[[], Person],
) -> None:
    v = visitor()
    _sql("delete from auth.users where id = :u", u=v.id)
    claims = Claims(
        user_id=uuid.UUID(v.id),
        email=None,
        raw={"sub": v.id, "role": "authenticated", "is_anonymous": True},
    )
    usage = Usage(
        model="test-gone", provider="t", input_tokens=1, output_tokens=1, cost_micro_usd=700
    )
    before = _sql("select public.demo_spend_today()")[0][0]
    try:
        agent._save(claims, agent.Answer(usages=[(usage, True)]))
        assert _sql("select public.demo_spend_today()")[0][0] == before + 700
    finally:
        _sql("delete from public.llm_usage where model = 'test-gone'")


def test_a_demo_login_cannot_become_an_account(visitor: Callable[[], Person]) -> None:
    """Supabase Auth would allow it by adding an email, which skips the signup pause."""
    v = visitor()
    email = f"launch-{uuid.uuid4().hex[:10]}@example.test"
    r = httpx.put(
        _url(f"/admin/users/{v.id}"),
        headers=_admin(),
        json={"email": email, "email_confirm": True},
        timeout=10,
    )
    still = _sql("select is_anonymous, email from auth.users where id = :u", u=v.id)[0]
    assert still[0] is True, r.status_code
    with pytest.raises(DBAPIError, match="cannot become an account"):
        _sql("update auth.users set is_anonymous = false where id = :u", u=v.id)


# ---- Open signup and the waitlist ---------------------------------------------------------------


def _sign_up(email: str) -> httpx.Response:
    return httpx.post(
        _url("/signup"), headers=_key(), json={"email": email, "password": PASSWORD}, timeout=10
    )


def test_paused_signups_hold_even_without_the_page_and_invited_people_get_in(
    client: TestClient, signups: Callable[[str], None]
) -> None:
    email = f"wait-{uuid.uuid4().hex[:8]}@example.test"
    assert client.get("/signup-status").json() == {"open": True}
    signups("paused")
    assert client.get("/signup-status").json() == {"open": False}
    refused = _sign_up(email)
    assert refused.status_code == 403 and "waitlist" in refused.text
    assert _sql("select 1 from auth.users where email = :e", e=email) == []
    launch._waitlist_limit._seen.clear()
    for address in (email.upper(), email):  # the same answer the second time
        r = client.post("/waitlist", json={"email": address})
        assert r.status_code == 200 and r.json() == {"status": "joined"}
    assert client.post("/waitlist", json={"email": "not an email"}).status_code == 422
    _sql("update public.waitlist set invited_at = now() where email = :e", e=email)
    allowed = _sign_up(email)
    assert "waitlist" not in allowed.text  # past the pause (sending mail may be rate limited)
    _sql("delete from auth.users where email = :e", e=email)
    _sql("delete from public.waitlist where email = :e", e=email)


def test_signing_up_leaves_the_waitlist(make: Callable[[], Person]) -> None:
    p = make()
    _sql("select public.join_waitlist(:e)", e=p.email)  # already has an account: not added
    fresh = f"launch-{uuid.uuid4().hex[:10]}@example.test"
    _sql("select public.join_waitlist(:e)", e=fresh)
    waiting = "select count(*) from public.waitlist where email in (:a, :b)"
    assert _sql(waiting, a=p.email, b=fresh)[0][0] == 1
    uid = _sign_up(fresh).json()["id"]
    try:
        assert _sql(waiting, a=p.email, b=fresh)[0][0] == 0
    finally:
        httpx.delete(_url(f"/admin/users/{uid}"), headers=_admin(), timeout=10)


def test_signups_pause_by_themselves_at_80_percent_of_the_ai_budget(
    client: TestClient, make: Callable[[], Person], signups: Callable[[str], None]
) -> None:
    p = make()
    cap = get_settings().llm_monthly_cap_micro_usd
    _sql(
        "insert into public.llm_usage (user_id, role, model, provider, input_tokens, output_tokens,"
        " cost_micro_usd, ok) select :u, 'coach', 'test-budget', 't', 0, 0, 1000000, true"
        " from generate_series(1, :n)",  # one row may cost at most $1
        u=p.id,
        n=cap * 8 // 10 // 1_000_000,
    )
    try:
        assert client.get("/signup-status").json() == {"open": False}
        # Deleting the account that spent it doesn't give the budget back.
        client.post("/me/delete", headers=p.auth, json={"confirm": "delete everything"})
        assert client.get("/signup-status").json() == {"open": False}
    finally:
        _sql("delete from public.llm_usage where model = 'test-budget'")
    assert client.get("/signup-status").json() == {"open": True}


def test_the_waitlist_limits_each_address(client: TestClient) -> None:
    launch._waitlist_limit._seen.clear()
    codes = [
        client.post(
            "/waitlist",
            json={"email": f"lim{i}@example.test"},
            # Making up a different X-Forwarded-For each time doesn't help.
            headers={"CF-Connecting-IP": "203.0.113.9", "X-Forwarded-For": f"198.51.100.{i}"},
        ).status_code
        for i in range(6)
    ]
    _sql("delete from public.waitlist where email like 'lim%@example.test'")
    assert codes == [200] * 5 + [429]


# ---- Export and delete --------------------------------------------------------------------------


def test_every_table_is_exported_or_left_out_on_purpose() -> None:
    tables = {
        r[0]
        for r in _sql(
            "select table_name from information_schema.tables where table_schema='public'"
        )
    }
    assert set(EXPORTED) | set(LEFT_OUT) == tables
    assert not set(EXPORTED) & set(LEFT_OUT)


def _onboard(client: TestClient, p: Person) -> None:
    r = client.post(
        "/onboarding",
        headers=p.auth,
        json={"age_confirmed": True, "home_currency": "USD", "time_zone": "UTC",
              "balance_minor": 120000},
    )  # fmt: skip
    assert r.status_code < 300


def _shared_group(client: TestClient, a: Person, b: Person) -> str:
    gid: str = client.post(
        "/groups", headers=a.auth, json={"name": "Flat 4", "my_name": "Ana"}
    ).json()["id"]
    seat = client.post(
        f"/groups/{gid}/members", headers=a.auth, json={"display_name": "Bo"}
    ).json()["id"]
    invite = client.post(f"/groups/{gid}/members/{seat}/invite", headers=a.auth).json()
    claimed = client.post(
        "/invites/claim", headers=b.auth, json={"token": invite["token"], "age_confirmed": True}
    )
    assert claimed.status_code < 300, claimed.text
    me = client.get(f"/groups/{gid}", headers=a.auth).json()["my_member_id"]
    client.post(
        f"/groups/{gid}/expenses",
        headers=a.auth,
        json={"description": "Pizza", "total_minor": 3000, "currency": "USD",
              "payer_member_id": me, "participants": [{"member_id": me}, {"member_id": seat}],
              "occurred_on": "2026-12-20"},
    )  # fmt: skip
    return gid


def test_export_has_everything_of_mine_and_nothing_of_theirs(
    client: TestClient, make: Callable[[], Person]
) -> None:
    a, b = make(), make()
    for p in (a, b):
        _onboard(client, p)
    _shared_group(client, a, b)
    client.post("/memories", headers=b.auth, json={"key": "style", "value": "B's private note"})
    client.post(
        "/bills",
        headers=a.auth,
        json={"name": "Rent", "amount_minor": 90000, "due_on": "2027-01-05"},
    )
    launch._export_limit._seen.clear()
    r = client.get("/me/export", headers=a.auth)
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    data = r.json()
    assert data["email"] == a.email
    assert [x["name"] for x in data["bills"]] == ["Rent"]
    assert [x["description"] for x in data["expenses"]] == ["Pizza"]  # the shared group, too
    assert len(data["accounts"]) == 1 and len(data["profiles"]) == 1
    assert "private note" not in r.text and b.email not in r.text and b.id not in r.text


def test_delete_everything_really_deletes_and_leaves_the_group_to_the_others(
    client: TestClient, make: Callable[[], Person]
) -> None:
    a, b = make(), make()
    for p in (a, b):
        _onboard(client, p)
    shared = _shared_group(client, a, b)
    alone = client.post(
        "/groups", headers=a.auth, json={"name": "Just me", "my_name": "Ana"}
    ).json()["id"]
    assert client.post("/me/delete", headers=a.auth, json={"confirm": "yes"}).status_code == 422
    done = client.post("/me/delete", headers=a.auth, json={"confirm": "delete everything"})
    assert done.status_code == 200, done.text

    assert _sql("select 1 from auth.users where id = :u", u=a.id) == []
    owned = _sql(
        "select table_name from information_schema.columns where table_schema = 'public'"
        " and column_name in ('user_id') "
    )
    for (table,) in owned:
        rows = _sql(f"select 1 from public.{table} where user_id = :u", u=a.id)  # noqa: S608
        assert rows == [], table
    assert _sql("select 1 from public.groups where id = :g", g=alone) == []
    # B still has the group, the expense and the balance, and now owns it.
    group = client.get(f"/groups/{shared}", headers=b.auth).json()
    assert [e["description"] for e in group["expenses"]] == ["Pizza"]
    assert client.patch(
        f"/groups/{shared}", headers=b.auth, json={"name": "Flat 5"}
    ).status_code == 200  # fmt: skip
    # The old token (valid until it expires) finds nothing and can't write.
    assert client.get("/bills", headers=a.auth).json() == []
    login = httpx.post(
        _url("/token?grant_type=password"),
        headers=_key(),
        json={"email": a.email, "password": PASSWORD},
        timeout=10,
    )
    assert login.status_code == 400
