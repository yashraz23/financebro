"""HTTP-level isolation: two fresh users with real Supabase tokens (SPEC §12 M0, §9).

Needs the local stack (`pnpm dev`, or `pnpm exec supabase start` + `node scripts/env.mjs`).
Each run creates its own users and deletes them afterwards, so tests never share state.
"""

import re
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError

from core.admin_db import get_admin_engine
from core.auth import get_verifier
from core.config import get_settings
from core.db import user_session
from main import app

pytestmark = pytest.mark.db

PASSWORD = "Isolation-test-1"


@dataclass(frozen=True)
class User:
    id: str
    email: str
    token: str
    account_id: str
    bill_id: str
    upload_id: str
    proposal_id: str
    hold_id: str
    group_id: str
    member_id: str
    expense_id: str
    settlement_id: str
    repeat_id: str
    alert_id: str
    subscription_id: str
    suggestion_id: str
    memory_id: str


def _admin_headers() -> dict[str, str]:
    key = get_settings().supabase_secret_key
    return {"apikey": key, "Authorization": f"Bearer {key}"}


def _make_user(label: str) -> User:
    s = get_settings()
    email = f"iso-{label}-{uuid.uuid4().hex[:10]}@example.test"
    created = httpx.post(
        f"{s.supabase_url}/auth/v1/admin/users",
        headers=_admin_headers(),
        json={"email": email, "password": PASSWORD, "email_confirm": True},
        timeout=10,
    )
    created.raise_for_status()
    user_id = created.json()["id"]
    with get_admin_engine().begin() as conn:
        account_id = conn.execute(
            text(
                "insert into public.accounts (user_id, name, type, currency)"
                " values (:u, :n, 'checking', 'USD') returning id"
            ),
            {"u": user_id, "n": f"{label} checking"},
        ).scalar_one()
        bill_id = conn.execute(
            text(
                "insert into public.bills"
                " (user_id, name, amount_minor, currency, type, next_due_on)"
                " values (:u, :n, 5000, 'USD', 'other', current_date + 5) returning id"
            ),
            {"u": user_id, "n": f"{label} bill"},
        ).scalar_one()
        # A screenshot with its image, one inbox proposal read from it, and a pending hold.
        upload_id = conn.execute(
            text(
                "insert into public.uploads (user_id, image_sha256, width, height, byte_size,"
                " status) values (:u, :h, 10, 10, 4, 'ready') returning id"
            ),
            {"u": user_id, "h": uuid.uuid4().hex * 2},
        ).scalar_one()
        conn.execute(
            text(
                "insert into public.upload_images (upload_id, user_id, bytes) values (:id, :u, :b)"
            ),
            {"id": upload_id, "u": user_id, "b": b"\xff\xd8\xff\xd9"},
        )
        proposal_id = conn.execute(
            text(
                "insert into public.proposals (user_id, kind, payload, source_lane, dedupe_key,"
                " upload_id) values (:u, 'add_transaction', cast(:p as jsonb), 'inbox', :k, :id)"
                " returning id"
            ),
            {
                "u": user_id,
                "p": '{"kind": "purchase", "amount_minor": 100, "currency": "USD"}',
                "k": f"upload:{upload_id}:0",
                "id": upload_id,
            },
        ).scalar_one()
        hold_id = conn.execute(
            text(
                "insert into public.transactions (user_id, account_id, amount_minor, currency,"
                " kind, occurred_at, source, status)"
                " values (:u, :a, -100, 'USD', 'purchase', now(), 'manual', 'pending')"
                " returning id"
            ),
            {"u": user_id, "a": account_id},
        ).scalar_one()
        # A group of their own: the owner seat, a guest, an expense, a payment and a repeat.
        group_id = conn.execute(
            text("insert into public.groups (created_by, name) values (:u, :n) returning id"),
            {"u": user_id, "n": f"{label} group"},
        ).scalar_one()
        owner_seat = conn.execute(
            text(
                "insert into public.group_members (group_id, user_id, display_name, position,"
                " role) values (:g, :u, 'Me', 0, 'owner') returning id"
            ),
            {"g": group_id, "u": user_id},
        ).scalar_one()
        guest_seat = conn.execute(
            text(
                "insert into public.group_members (group_id, display_name, position)"
                " values (:g, 'Guest', 1) returning id"
            ),
            {"g": group_id},
        ).scalar_one()
        expense_id = conn.execute(
            text(
                "insert into public.expenses (group_id, created_by, payer_member_id, description,"
                " total_minor, currency, split_method, occurred_on)"
                " values (:g, :u, :p, 'Dinner', 2000, 'USD', 'equal', current_date) returning id"
            ),
            {"g": group_id, "u": user_id, "p": owner_seat},
        ).scalar_one()
        repeat_id = conn.execute(
            text(
                "insert into public.recurring_expenses (group_id, created_by, payer_member_id,"
                " description, total_minor, currency, split_method, freq, anchor_date)"
                " values (:g, :u, :p, 'Rent', 2000, 'USD', 'equal', 'monthly',"
                " current_date + 3) returning id"
            ),
            {"g": group_id, "u": user_id, "p": owner_seat},
        ).scalar_one()
        for seat in (owner_seat, guest_seat):
            conn.execute(
                text(
                    "insert into public.expense_shares (group_id, expense_id, member_id,"
                    " amount_minor) values (:g, :e, :m, 1000)"
                ),
                {"g": group_id, "e": expense_id, "m": seat},
            )
            conn.execute(
                text(
                    "insert into public.recurring_expense_shares (group_id, recurring_id,"
                    " member_id, amount_minor) values (:g, :r, :m, 1000)"
                ),
                {"g": group_id, "r": repeat_id, "m": seat},
            )
        settlement_id = conn.execute(
            text(
                "insert into public.settlements (group_id, created_by, from_member_id,"
                " to_member_id, amount_minor, currency, occurred_on)"
                " values (:g, :u, :f, :t, 500, 'USD', current_date) returning id"
            ),
            {"g": group_id, "u": user_id, "f": guest_seat, "t": owner_seat},
        ).scalar_one()
        # Night Watch rows: a notice and a saved push device.
        alert_id = conn.execute(
            text(
                "insert into public.alerts (user_id, local_date, type, key, severity, title, body,"
                " short_text) values (:u, current_date, 'test', 'test:iso', 'info', 'T', 'B', 'S')"
                " returning id"
            ),
            {"u": user_id},
        ).scalar_one()
        subscription_id = conn.execute(
            text(
                "insert into public.push_subscriptions (user_id, endpoint_hash, endpoint_enc,"
                " keys_enc) values (:u, :h, 'x', 'y') returning id"
            ),
            {"u": user_id, "h": uuid.uuid4().bytes * 2},
        ).scalar_one()
        memory_id = conn.execute(
            text(
                "insert into public.memories (user_id, key, value)"
                " values (:u, 'coaching_style', 'Short answers') returning id"
            ),
            {"u": user_id},
        ).scalar_one()
        # A suggested bill (calendar or repeat charge).
        suggestion_id = conn.execute(
            text(
                "insert into public.proposals (user_id, kind, payload, source_lane, dedupe_key)"
                ' values (:u, \'add_bill\', \'{"name": "Rent", "due_on": "2027-01-01",'
                ' "repeat": "monthly", "source": "calendar"}\', \'night_watch\','
                " 'cal:iso') returning id"
            ),
            {"u": user_id},
        ).scalar_one()
    token = httpx.post(
        f"{s.supabase_url}/auth/v1/token?grant_type=password",
        headers={"apikey": s.supabase_secret_key},
        json={"email": email, "password": PASSWORD},
        timeout=10,
    )
    token.raise_for_status()
    return User(
        user_id,
        email,
        token.json()["access_token"],
        str(account_id),
        str(bill_id),
        str(upload_id),
        str(proposal_id),
        str(hold_id),
        str(group_id),
        str(guest_seat),
        str(expense_id),
        str(settlement_id),
        str(repeat_id),
        str(alert_id),
        str(subscription_id),
        str(suggestion_id),
        str(memory_id),
    )


@pytest.fixture(scope="module")
def users() -> Iterator[tuple[User, User]]:
    assert get_settings().supabase_secret_key, "run `node scripts/env.mjs` to write apps/api/.env"
    a, b = _make_user("a"), _make_user("b")
    yield a, b
    for u in (a, b):
        httpx.delete(
            f"{get_settings().supabase_url}/auth/v1/admin/users/{u.id}",
            headers=_admin_headers(),
            timeout=10,
        )


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


def _auth(u: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {u.token}"}


# The only routes that answer without a login (D-025): each has its own tests in tests/launch.
PUBLIC = {"/signup-status", "/waitlist"}


def _api_routes() -> list[tuple[str, str]]:
    """Every documented route and method, read from the OpenAPI schema (FastAPI 0.168 nests
    included routers, so app.routes no longer lists them flat)."""
    paths: dict[str, dict[str, object]] = app.openapi()["paths"]
    return sorted(
        (path, method.upper())
        for path, ops in paths.items()
        if path != "/health" and path not in PUBLIC
        for method in ops
        if method in {"get", "post", "put", "patch", "delete"}
    )


# Every path parameter must say how to find "the other user's" record, so each new route with an
# id is isolation-tested. A route whose parameter is missing here fails the test below.
OTHER_USERS_ID: dict[str, Callable[[User], str]] = {
    "account_id": lambda u: u.account_id,
    "bill_id": lambda u: u.bill_id,
    "upload_id": lambda u: u.upload_id,
    "proposal_id": lambda u: u.proposal_id,
    "transaction_id": lambda u: u.hold_id,
    "group_id": lambda u: u.group_id,
    "member_id": lambda u: u.member_id,
    "expense_id": lambda u: u.expense_id,
    "settlement_id": lambda u: u.settlement_id,
    "repeat_id": lambda u: u.repeat_id,
    "alert_id": lambda u: u.alert_id,
    "subscription_id": lambda u: u.subscription_id,
    "suggestion_id": lambda u: u.suggestion_id,
    "memory_id": lambda u: u.memory_id,
}

_TODAY = date.today().isoformat()
_EXPENSE: dict[str, object] = {
    "description": "x",
    "total_minor": 100,
    "currency": "USD",
    "payer_member_id": str(uuid.uuid4()),
    "participants": [{"member_id": str(uuid.uuid4())}],
    "occurred_on": _TODAY,
}

# A valid body for every id route that takes one, so the test proves 404 (not just a 422).
SAMPLE_BODIES: dict[tuple[str, str], dict[str, object]] = {
    ("POST", "/bills/{bill_id}/paid"): {"due_on": "2027-01-01"},
    ("POST", "/bills/suggestions/{suggestion_id}/confirm"): {},
    ("PATCH", "/memories/{memory_id}"): {"value": "Long answers"},
    ("POST", "/accounts/{account_id}/balance"): {"amount_minor": 1},
    ("POST", "/proposals/{proposal_id}/confirm"): {"account_id": str(uuid.uuid4())},
    ("POST", "/holds/{transaction_id}"): {"went_through": True},
    ("PATCH", "/groups/{group_id}"): {"name": "x"},
    ("POST", "/groups/{group_id}/members"): {"display_name": "x"},
    ("PATCH", "/groups/{group_id}/members/{member_id}"): {"display_name": "x"},
    ("POST", "/groups/{group_id}/expenses"): _EXPENSE,
    ("PATCH", "/expenses/{expense_id}"): _EXPENSE,
    ("POST", "/groups/{group_id}/settlements"): {
        "from_member_id": str(uuid.uuid4()),
        "to_member_id": str(uuid.uuid4()),
        "amount_minor": 100,
        "currency": "USD",
        "occurred_on": _TODAY,
    },
    ("POST", "/groups/{group_id}/repeats"): {**_EXPENSE, "freq": "monthly"},
}


def _takes_body(method: str, path: str) -> bool:
    op = app.openapi()["paths"][path][method.lower()]
    return "requestBody" in op


def test_me_returns_only_the_caller(client: TestClient, users: tuple[User, User]) -> None:
    for u in users:
        r = client.get("/me", headers=_auth(u))
        assert r.status_code == 200
        assert r.json()["user_id"] == u.id
        assert r.json()["email"] == u.email


def test_accounts_lists_only_the_callers(client: TestClient, users: tuple[User, User]) -> None:
    for u in users:
        ids = [acc["id"] for acc in client.get("/accounts", headers=_auth(u)).json()]
        assert ids == [u.account_id]


def test_every_id_route_hides_other_users_records(
    client: TestClient, users: tuple[User, User]
) -> None:
    a, b = users
    id_routes = [(p, m) for p, m in _api_routes() if "{" in p]
    assert id_routes, "expected at least one route with an id in its path"
    for path, method in id_routes:
        params = re.findall(r"{(\w+)}", path)
        missing = [p for p in params if p not in OTHER_USERS_ID]
        assert not missing, f"add {missing} to OTHER_USERS_ID so {path} is isolation-tested"
        if _takes_body(method, path):
            assert (method, path) in SAMPLE_BODIES, f"add a sample body for {method} {path}"
        body = SAMPLE_BODIES.get((method, path))
        for me, other in ((a, b), (b, a)):
            theirs = path.format(**{p: OTHER_USERS_ID[p](other) for p in params})
            r = client.request(method, theirs, headers=_auth(me), json=body)
            assert r.status_code == 404, f"{method} {theirs} as another user gave {r.status_code}"
            if method == "GET":
                mine = path.format(**{p: OTHER_USERS_ID[p](me) for p in params})
                assert client.get(mine, headers=_auth(me)).status_code == 200


def test_every_route_needs_a_login(client: TestClient) -> None:
    for path, method in _api_routes():
        url = re.sub(r"{\w+}", str(uuid.uuid4()), path)
        assert client.request(method, url).status_code == 401, f"{method} {path} without login"


def test_pooled_connection_keeps_no_login_between_requests(users: tuple[User, User]) -> None:
    a, b = users
    verifier = get_verifier()
    engine = create_engine(get_settings().database_url, pool_size=1, max_overflow=0)
    try:
        for u in (a, b, a):
            with user_session(verifier.verify(u.token), engine) as s:
                assert str(s.execute(text("select auth.uid()")).scalar_one()) == u.id
                assert s.execute(text("select count(*) from public.accounts")).scalar_one() == 1
        with engine.connect() as conn:  # the same single pooled connection, outside user_session
            role, claims = conn.execute(
                text(
                    "select current_user::text,"
                    " coalesce(current_setting('request.jwt.claims', true), '')"
                )
            ).one()
        assert role == "api_user"
        assert claims == ""
    finally:
        engine.dispose()


def test_forgetting_the_role_switch_fails_closed() -> None:
    engine = create_engine(get_settings().database_url, pool_size=1, max_overflow=0)
    try:
        with engine.connect() as conn, pytest.raises(ProgrammingError, match="permission denied"):
            conn.execute(text("select * from public.accounts"))
    finally:
        engine.dispose()
