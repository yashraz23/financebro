"""Splits over HTTP with real tokens (SPEC §7.2, §12 M4: two people share an expense and agree on
the balance). Fresh users per module, deleted afterwards. Needs the local stack.
"""

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from core.admin_db import get_admin_engine
from core.config import get_settings
from main import app

pytestmark = pytest.mark.db

PASSWORD = "Splits-test-1"


def _today() -> date:
    """The server's today for these users (no time zone set, so UTC), not this machine's."""
    return datetime.now(UTC).date()


@dataclass(frozen=True)
class Person:
    id: str
    token: str
    account_id: str

    @property
    def auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


def _admin() -> dict[str, str]:
    key = get_settings().supabase_secret_key
    return {"apikey": key, "Authorization": f"Bearer {key}"}


def _person(label: str, adult: bool = True) -> Person:
    s = get_settings()
    email = f"splits-{label}-{uuid.uuid4().hex[:10]}@example.test"
    made = httpx.post(
        f"{s.supabase_url}/auth/v1/admin/users",
        headers=_admin(),
        json={"email": email, "password": PASSWORD, "email_confirm": True},
        timeout=10,
    )
    made.raise_for_status()
    uid = made.json()["id"]
    with get_admin_engine().begin() as conn:
        account = conn.execute(
            text(
                "insert into public.accounts (user_id, name, type, currency)"
                " values (:u, 'Checking', 'checking', 'USD') returning id"
            ),
            {"u": uid},
        ).scalar_one()
        if adult:
            conn.execute(
                text("update public.profiles set age_confirmed_at = now() where user_id = :u"),
                {"u": uid},
            )
    token = httpx.post(
        f"{s.supabase_url}/auth/v1/token?grant_type=password",
        headers={"apikey": s.supabase_secret_key},
        json={"email": email, "password": PASSWORD},
        timeout=10,
    )
    token.raise_for_status()
    return Person(uid, token.json()["access_token"], str(account))


@pytest.fixture(scope="module")
def people() -> Iterator[tuple[Person, Person, Person]]:
    a, b, c = _person("a"), _person("b", adult=False), _person("c")
    yield a, b, c
    for p in (a, b, c):
        httpx.delete(
            f"{get_settings().supabase_url}/auth/v1/admin/users/{p.id}",
            headers=_admin(),
            timeout=10,
        )


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


def _ok(r: httpx.Response, code: int = 200) -> Any:
    assert r.status_code == code, r.text
    return r.json()


def _group(client: TestClient, p: Person, gid: str) -> dict[str, Any]:
    return _ok(client.get(f"/groups/{gid}", headers=p.auth))  # type: ignore[no-any-return]


def _member(group: dict[str, Any], name: str) -> str:
    return next(m["id"] for m in group["members"] if m["display_name"] == name)  # type: ignore[no-any-return]


def _neutral(
    group: dict[str, Any],
) -> list[tuple[str, list[tuple[str, int]], list[tuple[str, str, int]]]]:
    """Balances with member ids swapped for names, so two people's views can be compared."""
    names = {m["id"]: m["display_name"] for m in group["members"]}
    return [
        (
            b["currency"],
            [(names[n["member_id"]], n["net_minor"]) for n in b["nets"]],
            [
                (names[d["from_member_id"]], names[d["to_member_id"]], d["amount_minor"])
                for d in b["debts"]
            ],
        )
        for b in group["balances"]
    ]


def test_two_people_share_an_expense_and_agree(
    client: TestClient, people: tuple[Person, Person, Person]
) -> None:
    a, b, c = people
    gid = _ok(
        client.post(
            "/groups", headers=a.auth, json={"name": "Flat", "kind": "roommates", "my_name": "Ana"}
        ),
        201,
    )["id"]
    bea = _ok(
        client.post(f"/groups/{gid}/members", headers=a.auth, json={"display_name": "Bea"}), 201
    )["id"]

    # Only an owner makes links; a link is shown once and works once.
    invite = _ok(client.post(f"/groups/{gid}/members/{bea}/invite", headers=a.auth))
    token = invite["token"]
    assert (
        client.post("/invites/preview", headers=b.auth, json={"token": "x" * 43}).status_code == 404
    )
    preview = _ok(client.post("/invites/preview", headers=b.auth, json={"token": token}))
    assert preview["group_name"] == "Flat" and preview["seat_name"] == "Bea"
    assert preview["inviter_name"] == "Ana" and preview["needs_age_confirmation"] is True
    assert client.post("/invites/claim", headers=b.auth, json={"token": token}).status_code == 422
    joined = _ok(
        client.post("/invites/claim", headers=b.auth, json={"token": token, "age_confirmed": True})
    )
    assert joined["group_id"] == gid
    assert (
        client.post(
            "/invites/claim", headers=c.auth, json={"token": token, "age_confirmed": True}
        ).status_code
        == 410
    )
    assert client.get(f"/groups/{gid}", headers=c.auth).status_code == 404

    # Ana adds a $60.00 dinner she paid, split equally, and puts it on her own account too.
    group = _group(client, a, gid)
    ana = group["my_member_id"]
    dinner = _ok(
        client.post(
            f"/groups/{gid}/expenses",
            headers=a.auth,
            json={
                "description": "Dinner",
                "total_minor": 6000,
                "currency": "USD",
                "payer_member_id": ana,
                "participants": [{"member_id": ana}, {"member_id": bea}],
                "occurred_on": _today().isoformat(),
                "record_on_account_id": a.account_id,
            },
        ),
        201,
    )["id"]
    seen_by_a, seen_by_b = _group(client, a, gid), _group(client, b, gid)
    assert _neutral(seen_by_a) == _neutral(seen_by_b)
    assert _neutral(seen_by_a) == [("USD", [("Ana", 3000), ("Bea", -3000)], [("Bea", "Ana", 3000)])]
    assert seen_by_a["expenses"][0]["my_effect_minor"] == 3000
    assert seen_by_b["expenses"][0]["my_effect_minor"] == -3000
    assert seen_by_b["expenses"][0]["can_edit"] is False
    assert {m["display_name"]: m["status"] for m in seen_by_b["members"]} == {
        "Ana": "joined",
        "Bea": "you",
    }

    # Bea pays Ana back; both see it settled. Ana says it never came; it stops counting for both.
    paid = _ok(
        client.post(
            f"/groups/{gid}/settlements",
            headers=b.auth,
            json={
                "from_member_id": bea,
                "to_member_id": ana,
                "amount_minor": 3000,
                "currency": "USD",
                "occurred_on": _today().isoformat(),
            },
        ),
        201,
    )["id"]
    assert all(
        x["balances"][0]["settled"] for x in (_group(client, a, gid), _group(client, b, gid))
    )
    assert client.post(f"/settlements/{paid}/dispute", headers=b.auth).status_code == 403
    _ok(client.post(f"/settlements/{paid}/dispute", headers=a.auth))
    seen_by_a, seen_by_b = _group(client, a, gid), _group(client, b, gid)
    assert _neutral(seen_by_a) == _neutral(seen_by_b)
    assert seen_by_a["balances"][0]["settled"] is False
    assert seen_by_b["settlements"][0]["status"] == "disputed"
    _ok(client.post(f"/settlements/{paid}/withdraw-dispute", headers=a.auth))
    assert _group(client, b, gid)["balances"][0]["settled"] is True

    # Edits keep the history and move Ana's own purchase with the total.
    edited = _ok(
        client.patch(
            f"/expenses/{dinner}",
            headers=a.auth,
            json={
                "description": "Dinner and drinks",
                "total_minor": 9000,
                "currency": "USD",
                "payer_member_id": ana,
                "participants": [{"member_id": ana}, {"member_id": bea}],
                "occurred_on": _today().isoformat(),
            },
        )
    )
    assert edited["linked_purchase_updated"] is True
    with get_admin_engine().connect() as conn:
        assert (
            conn.execute(
                text("select amount_minor from public.transactions where expense_id = :e"),
                {"e": dinner},
            ).scalar_one()
            == -9000
        )
    history = _group(client, b, gid)["activity"]
    edit = next(h for h in history if h["action"] == "expense_edited")
    assert edit["previous"]["total_minor"] == 6000 and edit["snapshot"]["total_minor"] == 9000
    assert _neutral(_group(client, b, gid))[0][2] == [("Bea", "Ana", 1500)]
    assert (
        client.patch(
            f"/expenses/{dinner}",
            headers=b.auth,
            json={
                "description": "mine now",
                "total_minor": 1,
                "currency": "USD",
                "payer_member_id": bea,
                "participants": [{"member_id": bea}],
                "occurred_on": _today().isoformat(),
            },
        ).status_code
        == 403
    )

    # Deleting is soft, logged, and the purchase then counts in full for Ana.
    deleted = _ok(client.delete(f"/expenses/{dinner}", headers=a.auth))
    assert deleted["linked_purchase_counts_in_full"] is True
    seen_by_b = _group(client, b, gid)
    assert seen_by_b["expenses"] == []
    assert any(h["action"] == "expense_deleted" for h in seen_by_b["activity"])

    # Leaving: Bea's seat stays (with its history) as "left"; she no longer sees the group.
    _ok(client.post(f"/groups/{gid}/leave", headers=b.auth))
    assert client.get(f"/groups/{gid}", headers=b.auth).status_code == 404
    assert {m["display_name"]: m["status"] for m in _group(client, a, gid)["members"]}[
        "Bea"
    ] == "left"
    assert client.post(f"/groups/{gid}/leave", headers=a.auth).status_code == 409


def test_split_methods_round_by_seat_order(
    client: TestClient, people: tuple[Person, Person, Person]
) -> None:
    a, _, _ = people
    gid = _ok(client.post("/groups", headers=a.auth, json={"name": "Trip", "my_name": "Ana"}), 201)[
        "id"
    ]
    for name in ("Cy", "Di"):
        client.post(f"/groups/{gid}/members", headers=a.auth, json={"display_name": name})
    g = _group(client, a, gid)
    seats = [m["id"] for m in g["members"]]
    today = _today().isoformat()

    def add(method: str, total: int, values: list[int | None]) -> list[int]:
        _ok(
            client.post(
                f"/groups/{gid}/expenses",
                headers=a.auth,
                json={
                    "description": method,
                    "total_minor": total,
                    "currency": "USD",
                    "payer_member_id": seats[0],
                    "split_method": method,
                    # Sent in reverse: the order of the seats decides who gets the extra cent.
                    "participants": [
                        {"member_id": s, "value": v}
                        for s, v in reversed(list(zip(seats, values, strict=True)))
                    ],
                    "occurred_on": today,
                },
            ),
            201,
        )
        latest = _group(client, a, gid)["expenses"][0]
        return [s["amount_minor"] for s in latest["shares"]]

    assert add("equal", 10000, [None, None, None]) == [3334, 3333, 3333]
    assert add("equal", 5, [None, None, None]) == [2, 2, 1]
    assert add("shares", 8000, [2, 1, 1]) == [4000, 2000, 2000]
    assert add("percent", 10000, [3334, 3333, 3333]) == [3334, 3333, 3333]
    assert add("exact", 1000, [500, 250, 250]) == [500, 250, 250]
    bad = client.post(
        f"/groups/{gid}/expenses",
        headers=a.auth,
        json={
            "description": "x",
            "total_minor": 1000,
            "currency": "USD",
            "payer_member_id": seats[0],
            "split_method": "percent",
            "participants": [{"member_id": seats[0], "value": 5000}],
            "occurred_on": today,
        },
    )
    assert bad.status_code == 422 and "100%" in bad.json()["detail"]
    preview = _ok(
        client.post(
            "/splits/preview",
            headers=a.auth,
            json={"total_minor": 10000, "split_method": "equal", "values": [None, None, None]},
        )
    )
    assert preview["shares"] == [3334, 3333, 3333]

    # Simplify debts (owner): Cy owes Ana and Ana owes Di -> Cy pays Di; nets unchanged.
    g = _group(client, a, gid)
    before = {n["member_id"]: n["net_minor"] for n in g["balances"][0]["nets"]}
    _ok(client.patch(f"/groups/{gid}", headers=a.auth, json={"simplify_debts": True}))
    g = _group(client, a, gid)
    assert {n["member_id"]: n["net_minor"] for n in g["balances"][0]["nets"]} == before
    assert len(g["balances"][0]["debts"]) <= len(seats) - 1
    assert any(h["action"] == "simplify_on" for h in g["activity"])


def test_repeats_post_once_and_guests_can_be_paid(
    client: TestClient, people: tuple[Person, Person, Person]
) -> None:
    a, _, c = people
    gid = _ok(
        client.post("/groups", headers=a.auth, json={"name": "House", "my_name": "Ana"}), 201
    )["id"]
    sam = _ok(
        client.post(f"/groups/{gid}/members", headers=a.auth, json={"display_name": "Sam"}), 201
    )["id"]
    kim = _ok(
        client.post(f"/groups/{gid}/members", headers=a.auth, json={"display_name": "Kim"}), 201
    )["id"]
    ana = _group(client, a, gid)["my_member_id"]
    start = _today() - timedelta(days=20)
    _ok(
        client.post(
            f"/groups/{gid}/repeats",
            headers=a.auth,
            json={
                "description": "Internet",
                "total_minor": 6000,
                "currency": "USD",
                "payer_member_id": ana,
                "participants": [{"member_id": ana}, {"member_id": sam}],
                "occurred_on": start.isoformat(),
                "freq": "weekly",
            },
        ),
        201,
    )
    first = _group(client, a, gid)
    posted = [e for e in first["expenses"] if e["repeat"]]
    assert len(posted) == 3  # days -20, -13, -6
    assert len([e for e in _group(client, a, gid)["expenses"] if e["repeat"]]) == 3  # once
    assert any(
        h["action"] == "repeat_posted" and h["actor_member_id"] is None for h in first["activity"]
    )

    # An owner records a payment between two guests; a stranger can't touch the group.
    _ok(
        client.post(
            f"/groups/{gid}/settlements",
            headers=a.auth,
            json={
                "from_member_id": sam,
                "to_member_id": kim,
                "amount_minor": 100,
                "currency": "USD",
                "occurred_on": _today().isoformat(),
            },
        ),
        201,
    )
    repeat_id = first["repeats"][0]["id"]
    assert client.post(f"/repeats/{repeat_id}/stop", headers=c.auth).status_code == 404
    _ok(client.post(f"/repeats/{repeat_id}/stop", headers=a.auth))
    assert _group(client, a, gid)["repeats"] == []

    # Guests with history stay; an empty one can be deleted; the owner alone can delete the group.
    assert client.delete(f"/groups/{gid}/members/{sam}", headers=a.auth).status_code == 409
    typo = _ok(
        client.post(f"/groups/{gid}/members", headers=a.auth, json={"display_name": "Tpyo"}), 201
    )["id"]
    _ok(client.delete(f"/groups/{gid}/members/{typo}", headers=a.auth))
    _ok(client.delete(f"/groups/{gid}", headers=a.auth))
    assert client.get(f"/groups/{gid}", headers=a.auth).status_code == 404


def test_inbox_split_links_the_purchase(
    client: TestClient, people: tuple[Person, Person, Person]
) -> None:
    a, _, _ = people
    gid = _ok(
        client.post("/groups", headers=a.auth, json={"name": "Corner Cafe club", "my_name": "Ana"}),
        201,
    )["id"]
    jo = _ok(
        client.post(f"/groups/{gid}/members", headers=a.auth, json={"display_name": "Jo"}), 201
    )["id"]
    ana = _group(client, a, gid)["my_member_id"]
    with get_admin_engine().begin() as conn:
        upload = conn.execute(
            text(
                "insert into public.uploads (user_id, image_sha256, width, height, byte_size,"
                " status)"
                " values (:u, :h, 10, 10, 4, 'ready') returning id"
            ),
            {"u": a.id, "h": uuid.uuid4().hex * 2},
        ).scalar_one()
        proposal = conn.execute(
            text(
                "insert into public.proposals (user_id, kind, payload, source_lane, dedupe_key,"
                " upload_id)"
                " values (:u, 'add_transaction', cast(:p as jsonb), 'inbox', :k, :id) returning id"
            ),
            {
                "u": a.id,
                "p": '{"kind": "purchase", "amount_minor": 4500, "currency": "USD",'
                ' "merchant": "Corner Cafe"}',
                "k": f"upload:{upload}:0",
                "id": upload,
            },
        ).scalar_one()
    bad = client.post(
        f"/proposals/{proposal}/confirm",
        headers=a.auth,
        json={
            "account_id": a.account_id,
            "kind": "refund",
            "split": {"group_id": gid, "participants": [{"member_id": ana}, {"member_id": jo}]},
        },
    )
    assert bad.status_code == 422
    done = _ok(
        client.post(
            f"/proposals/{proposal}/confirm",
            headers=a.auth,
            json={
                "account_id": a.account_id,
                "split": {"group_id": gid, "participants": [{"member_id": ana}, {"member_id": jo}]},
            },
        )
    )
    g = _group(client, a, gid)
    assert g["expenses"][0]["total_minor"] == 4500
    assert [s["amount_minor"] for s in g["expenses"][0]["shares"]] == [2250, 2250]
    with get_admin_engine().connect() as conn:
        linked = conn.execute(
            text("select expense_id from public.transactions where id = :t"),
            {"t": done["transaction_id"]},
        ).scalar_one()
    assert str(linked) == g["expenses"][0]["id"]

    # Split Buddy: the next Corner Cafe screenshot suggests this group, with the reason.
    with get_admin_engine().begin() as conn:
        upload2 = conn.execute(
            text(
                "insert into public.uploads (user_id, image_sha256, width, height, byte_size,"
                " status)"
                " values (:u, :h, 10, 10, 4, 'ready') returning id"
            ),
            {"u": a.id, "h": uuid.uuid4().hex * 2},
        ).scalar_one()
        conn.execute(
            text(
                "insert into public.proposals (user_id, kind, payload, source_lane, dedupe_key,"
                " upload_id)"
                " values (:u, 'add_transaction', cast(:p as jsonb), 'inbox', :k, :id)"
            ),
            {
                "u": a.id,
                "p": '{"kind": "purchase", "amount_minor": 3000, "currency": "USD",'
                ' "merchant": "CORNER CAFE #12"}',
                "k": f"upload:{upload2}:0",
                "id": upload2,
            },
        )
    inbox = _ok(client.get("/inbox", headers=a.auth))
    card = next(p for u in inbox["uploads"] for p in u["proposals"] if p["amount_minor"] == 3000)
    assert card["split_suggestion"]["group_id"] == gid
    assert card["split_suggestion"]["because"]["description"] == "Corner Cafe"
    assert any(t["id"] == gid for t in inbox["split_groups"])


def _pair_group(client: TestClient, a: Person, b: Person, name: str) -> tuple[str, str, str]:
    """A group owned by a, with b joined through an invite: (group id, a's seat, b's seat)."""
    gid = _ok(client.post("/groups", headers=a.auth, json={"name": name, "my_name": "Ana"}), 201)[
        "id"
    ]
    seat_b = _ok(
        client.post(f"/groups/{gid}/members", headers=a.auth, json={"display_name": "Bea"}), 201
    )["id"]
    token = _ok(client.post(f"/groups/{gid}/members/{seat_b}/invite", headers=a.auth))["token"]
    _ok(client.post("/invites/claim", headers=b.auth, json={"token": token, "age_confirmed": True}))
    return gid, _group(client, a, gid)["my_member_id"], seat_b


def test_two_owners_stepping_each_other_down_at_once_keep_an_owner(
    client: TestClient, people: tuple[Person, Person, Person]
) -> None:
    import threading

    from sqlalchemy.exc import DBAPIError

    from core.auth import get_verifier
    from core.db import user_session

    a, b, _ = people
    gid, seat_a, seat_b = _pair_group(client, a, b, "Race")
    _ok(client.patch(f"/groups/{gid}/members/{seat_b}", headers=a.auth, json={"role": "owner"}))
    barrier = threading.Barrier(2)
    outcome: dict[str, str] = {}

    def step_down(who: Person, target: str, key: str) -> None:
        claims = get_verifier().verify(who.token)
        try:
            with user_session(claims) as s:
                barrier.wait()
                s.execute(text("select public.set_member_role(:m, 'member')"), {"m": target})
            outcome[key] = "ok"
        except DBAPIError as exc:
            outcome[key] = getattr(exc.orig, "sqlstate", "?") or "?"

    threads = [
        threading.Thread(target=step_down, args=(a, seat_b, "a")),
        threading.Thread(target=step_down, args=(b, seat_a, "b")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert sorted(outcome.values())[0].startswith("SP"), outcome  # one of them was refused
    assert "ok" in outcome.values(), outcome
    roles = [m["role"] for m in _group(client, a if outcome["a"] == "ok" else b, gid)["members"]]
    assert roles.count("owner") == 1


def test_bad_input_is_refused_not_a_server_error(
    client: TestClient, people: tuple[Person, Person, Person]
) -> None:
    a, _, _ = people
    gid = _ok(client.post("/groups", headers=a.auth, json={"name": "Edge", "my_name": "Ana"}), 201)[
        "id"
    ]
    me = _group(client, a, gid)["my_member_id"]
    huge = client.post(
        f"/groups/{gid}/expenses",
        headers=a.auth,
        json={
            "description": "x",
            "total_minor": 100,
            "currency": "USD",
            "payer_member_id": me,
            "split_method": "shares",
            "participants": [{"member_id": me, "value": 2**31}],
            "occurred_on": _today().isoformat(),
        },
    )
    assert huge.status_code == 422
    blanks = [
        {"name": "   ", "my_name": "Ana"},
        {"name": "ok", "my_name": " ", "guests": ["Bo"]},
        {"name": "ok", "my_name": "Ana", "guests": ["  "]},
        {"name": chr(0x200B), "my_name": "Ana"},  # a zero-width space looks blank too
        {"name": "ok", "my_name": chr(0xFEFF) + chr(0x2060)},
    ]
    for blank in blanks:
        assert client.post("/groups", headers=a.auth, json=blank).status_code == 422
    for path, body in (
        ("/groups", '{"name": "ok", "my_name": "\\udfff"}'),
        (f"/groups/{gid}/members", '{"display_name": "\\udfff"}'),
    ):
        r = client.post(path, headers={**a.auth, "Content-Type": "application/json"}, content=body)
        assert r.status_code == 422, (path, r.status_code)


def test_only_the_payer_changes_money_on_an_expense_in_their_spending(
    client: TestClient, people: tuple[Person, Person, Person]
) -> None:
    a, b, _ = people
    gid, seat_a, seat_b = _pair_group(client, a, b, "Linked")
    body = {
        "description": "Groceries",
        "total_minor": 6000,
        "currency": "USD",
        "payer_member_id": seat_a,
        "participants": [{"member_id": seat_a}, {"member_id": seat_b}],
        "occurred_on": _today().isoformat(),
    }
    eid = _ok(
        client.post(
            f"/groups/{gid}/expenses",
            headers=a.auth,
            json={**body, "record_on_account_id": a.account_id},
        ),
        201,
    )["id"]
    _ok(client.patch(f"/groups/{gid}/members/{seat_b}", headers=a.auth, json={"role": "owner"}))
    # Bea (now an owner) can't change who paid or the total of Ana's purchase...
    for change in ({"payer_member_id": seat_b}, {"total_minor": 60000}):
        r = client.patch(f"/expenses/{eid}", headers=b.auth, json={**body, **change})
        assert r.status_code == 409, r.text
    # ...but can fix the name.
    _ok(client.patch(f"/expenses/{eid}", headers=b.auth, json={**body, "description": "Food shop"}))
    with get_admin_engine().connect() as conn:
        assert (
            conn.execute(
                text("select amount_minor from public.transactions where expense_id = :e"),
                {"e": eid},
            ).scalar_one()
            == -6000
        )


def test_group_list_says_when_payments_are_still_open(
    client: TestClient, people: tuple[Person, Person, Person]
) -> None:
    a, _, _ = people
    made = _ok(
        client.post(
            "/groups",
            headers=a.auth,
            json={"name": "Open", "my_name": "Ana", "guests": ["Bo", "Cy"]},
        ),
        201,
    )
    gid, ana, (bo, cy) = made["id"], made["my_member_id"], made["guest_ids"]
    today = _today().isoformat()
    # Bo paid $20 for Ana; Ana paid $20 for Cy: Ana is even overall but still owes Bo.
    for payer, share in ((bo, ana), (ana, cy)):
        _ok(
            client.post(
                f"/groups/{gid}/expenses",
                headers=a.auth,
                json={
                    "description": "x",
                    "total_minor": 2000,
                    "currency": "USD",
                    "payer_member_id": payer,
                    "participants": [{"member_id": share}],
                    "occurred_on": today,
                },
            ),
            201,
        )
    listed = _ok(client.get("/groups", headers=a.auth))
    # (This person has other groups too, so only the flag is checked, not the total.)
    assert next(t for t in listed["totals"] if t["currency"] == "USD")["open"] is True
    mine = next(g for g in listed["groups"] if g["id"] == gid)
    assert mine["seats"] == 3
    assert mine["my_balances"] == [{"currency": "USD", "net_minor": 0, "open": True}]
    detail = _group(client, a, gid)["balances"][0]
    assert detail["even"] is False and detail["settled"] is False
    bad = client.post(
        "/groups", headers=a.auth, json={"name": "Bad", "my_name": "Ana", "guests": ["x" * 61]}
    )
    assert bad.status_code == 422
    assert all(g["name"] != "Bad" for g in _ok(client.get("/groups", headers=a.auth))["groups"])
