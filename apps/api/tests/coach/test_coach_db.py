"""The Coach against the real database (SPEC §3, §7.5, §12 M6; DECISIONS D-023). Fresh users per
test, deleted afterwards. Models are scripted: no network."""

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from core.admin_db import get_admin_engine
from core.config import get_settings
from core.llm import StreamEvent, ToolCall
from main import app
from pipelines.coach import agent
from pipelines.night_watch.job import job_claims

pytestmark = pytest.mark.db


def _admin() -> dict[str, str]:
    key = get_settings().supabase_secret_key
    return {"apikey": key, "Authorization": f"Bearer {key}"}


def _person() -> tuple[str, dict[str, str]]:
    s = get_settings()
    email = f"coach-{uuid.uuid4().hex[:10]}@example.test"
    made = httpx.post(
        f"{s.supabase_url}/auth/v1/admin/users",
        headers=_admin(),
        json={"email": email, "password": "Coach-test-1", "email_confirm": True},
        timeout=10,
    )
    made.raise_for_status()
    uid = made.json()["id"]
    now = datetime.now(UTC)
    with get_admin_engine().begin() as conn:
        conn.execute(
            text(
                "update public.profiles set age_confirmed_at = now(), home_currency = 'USD',"
                " time_zone = 'UTC', buffer_minor = 10000 where user_id = :u"
            ),
            {"u": uid},
        )
        acct = conn.execute(
            text(
                "insert into public.accounts (user_id, name, type, currency)"
                " values (:u, 'Checking', 'checking', 'USD') returning id"
            ),
            {"u": uid},
        ).scalar_one()
        conn.execute(
            text(
                "insert into public.balance_snapshots (user_id, account_id, amount_minor, currency,"
                " as_of, source) values (:u, :a, 114000, 'USD', :t, 'manual')"
            ),
            {"u": uid, "a": acct, "t": now - timedelta(minutes=5)},
        )
        for i in range(1, 20):
            conn.execute(
                text(
                    "insert into public.transactions (user_id, account_id, amount_minor, currency,"
                    " kind, merchant, category, occurred_at, source)"
                    " values (:u, :a, -2200, 'USD', 'purchase', 'Shop', 'groceries', :t, 'manual')"
                ),
                {"u": uid, "a": acct, "t": now - timedelta(days=i)},
            )
    token = httpx.post(
        f"{s.supabase_url}/auth/v1/token?grant_type=password",
        headers={"apikey": s.supabase_secret_key},
        json={"email": email, "password": "Coach-test-1"},
        timeout=10,
    ).json()["access_token"]
    return uid, {"Authorization": f"Bearer {token}"}


@pytest.fixture
def person() -> Iterator[tuple[str, dict[str, str]]]:
    made = _person()
    yield made
    httpx.delete(
        f"{get_settings().supabase_url}/auth/v1/admin/users/{made[0]}", headers=_admin(), timeout=10
    )


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("READER_MODE", "fake")  # the fake Coach: no model
    get_settings.cache_clear()
    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


def _events(raw: str) -> list[tuple[str, dict[str, Any]]]:
    out = []
    for block in raw.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        out.append((lines["event"], json.loads(lines["data"])))
    return out


def test_an_answer_streams_with_a_card_and_is_kept_in_history(
    client: TestClient, person: tuple[str, dict[str, str]]
) -> None:
    _, auth = person
    r = client.post("/coach/messages", headers=auth, json={"text": "How am I doing?"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = _events(r.text)
    assert ("card", {"card": {"type": "ForecastCard"}}) in events
    words = "".join(d["text"] for e, d in events if e == "token")
    assert words.startswith("Your money looks") and "$" in words
    assert events[-1][0] == "done"
    history = client.get("/coach/messages", headers=auth).json()
    assert [m["role"] for m in history] == ["user", "assistant"]
    assert history[1]["cards"] == [{"type": "ForecastCard"}]


class Scripted:
    """Replies in order: a tool call, then texts."""

    def __init__(self, *replies: Any) -> None:
        self.replies = list(replies)
        self.seen: list[list[dict[str, Any]]] = []

    def stream(
        self, messages: list[dict[str, Any]], specs: list[dict[str, Any]]
    ) -> Iterator[StreamEvent]:
        self.seen.append(list(messages))
        reply = self.replies.pop(0) if self.replies else "Done."
        if isinstance(reply, ToolCall):
            yield StreamEvent(done=True, tool_calls=(reply,))
            return
        for part in reply.split(" "):
            yield StreamEvent(text=part + " ")
        yield StreamEvent(done=True)


def _run(uid: str, question: str, llm: Any) -> list[tuple[str, dict[str, Any]]]:
    return _events("".join(agent.answer(job_claims(uuid.UUID(uid)), question, llm)))


def test_a_made_up_amount_is_never_shown(person: tuple[str, dict[str, str]]) -> None:
    uid, _ = person
    llm = Scripted(
        ToolCall("c1", "get_runway", "{}"),
        "You're doing fine. After rent you'd have $740 left.",  # $740 is worked out: refused
        "You're doing fine. Your balance is $1,140.00.",
    )
    events = _run(uid, "How am I doing?", llm)
    kinds = [e for e, _ in events]
    shown = "".join(d["text"] for e, d in events if e == "token")
    assert "reset" in kinds and "$740" not in shown.split("reset")[-1]
    after_reset = "".join(d["text"] for e, d in events[kinds.index("reset") :] if e == "token")
    assert after_reset.strip() == "You're doing fine. Your balance is $1,140.00."
    assert "Checker" in json.dumps(llm.seen[-1])  # the retry was told why


def test_after_one_retry_an_unchecked_sentence_is_left_out(
    person: tuple[str, dict[str, str]],
) -> None:
    uid, _ = person
    llm = Scripted(
        ToolCall("c1", "get_runway", "{}"), "Spend $55 a day.", "Keep it to $55 a day. OK."
    )
    events = _run(uid, "Budget?", llm)
    shown = "".join(d["text"] for e, d in events if e == "token")
    assert "$55" not in shown and "left out a number" in shown


def test_the_tool_limit_holds(person: tuple[str, dict[str, str]]) -> None:
    uid, _ = person
    llm = Scripted(*[ToolCall(f"c{i}", "list_bills", "{}") for i in range(12)])
    events = _run(uid, "Bills?", llm)
    ran = [m for m in llm.seen[-1] if m["role"] == "tool" and "too many" not in m["content"]]
    assert len(ran) == 8 and events[-1] == (
        "error",
        {"message": "That needed too many steps. Try a simpler question."},
    )


def test_what_if_and_memory_work_as_the_person(
    client: TestClient, person: tuple[str, dict[str, str]]
) -> None:
    uid, auth = person
    soon = (datetime.now(UTC).date() + timedelta(days=5)).isoformat()
    flight = ToolCall("c1", "what_if", json.dumps({"amount": "400", "date": soon}))
    events = _run(uid, "Can I afford a $400 flight?", Scripted(flight, "Yes. The flight is $400."))
    cards = [d["card"] for e, d in events if e == "card"]
    assert (
        cards
        and cards[0]["type"] == "ForecastCard"
        and cards[0]["what_if"]["amount_minor"] == 40000
    )
    goal = json.dumps({"key": "savings_goal", "value": "Save $2,000 by June"})
    health = json.dumps({"key": "health", "value": "Has diabetes"})
    _run(
        uid,
        "Remember I want to save $2,000 by June",
        Scripted(ToolCall("c1", "remember", goal), ToolCall("c2", "remember", health), "Noted."),
    )
    mems = client.get("/memories", headers=auth).json()
    assert [(m["key"], m["value"]) for m in mems] == [("savings_goal", "Save $2,000 by June")]
    assert (
        client.post(
            "/memories", headers=auth, json={"key": "visa", "value": "Work visa"}
        ).status_code
        == 422
    )
    mid = mems[0]["id"]
    assert (
        client.patch(f"/memories/{mid}", headers=auth, json={"value": "Save $3,000"}).status_code
        == 200
    )
    assert client.delete(f"/memories/{mid}", headers=auth).status_code == 204
    assert client.get("/memories", headers=auth).json() == []


def test_the_monthly_allowance_stops_the_coach_and_clearing_doesnt_reset_it(
    client: TestClient, person: tuple[str, dict[str, str]]
) -> None:
    uid, auth = person
    with get_admin_engine().begin() as conn:
        conn.execute(
            text(
                "insert into public.coach_usage (user_id, month, messages)"
                " values (:u, date_trunc('month', now() at time zone 'utc')::date, :n)"
            ),
            {"u": uid, "n": agent.CHAT_MONTHLY_ALLOWANCE - 1},
        )
    assert client.post("/coach/messages", headers=auth, json={"text": "Hello"}).status_code == 200
    r = client.post("/coach/messages", headers=auth, json={"text": "Hello"})
    assert r.status_code == 429 and "still works" in r.json()["detail"]
    assert client.delete("/coach/messages", headers=auth).status_code == 204
    again = client.post("/coach/messages", headers=auth, json={"text": "Hello"})
    assert again.status_code == 429  # clearing the chat doesn't give the messages back


def test_each_tool_call_is_answered_once_and_what_if_reads_the_after_line(
    person: tuple[str, dict[str, str]],
) -> None:
    uid, _ = person
    soon = (datetime.now(UTC).date() + timedelta(days=3)).isoformat()
    big = json.dumps({"amount": "5000", "date": soon})
    llm = Scripted(
        ToolCall("a", "list_bills", "{}"),
        "Done.",
    )
    llm.replies[0] = StreamEvent(
        done=True, tool_calls=(ToolCall("a", "list_bills", "{}"), ToolCall("b", "get_runway", "{}"))
    )
    llm.stream = _with_raw(llm)  # type: ignore[method-assign]
    _run(uid, "Bills and runway?", llm)
    ids = [m["tool_call_id"] for m in llm.seen[-1] if m["role"] == "tool"]
    assert sorted(ids) == ["a", "b"]
    events = _run(
        uid, "Can I afford a $5,000 sofa?", Scripted(ToolCall("w", "what_if", big), "Hm.")
    )
    assert any(e == "card" for e, _ in events)
    from core.db import user_session
    from pipelines.coach import tools

    with user_session(job_claims(uuid.UUID(uid))) as db:
        turn = tools.Turn(db=db, now=datetime.now(UTC), currency="USD", user_text="$5,000")
        out = tools.what_if(turn, {"amount": "5000", "date": soon})
    assert (
        out["before"]["status"] != out["after"]["status"]
        or out["after"]["low"] != out["before"]["low"]
    )
    assert out["after"]["status"] == "trouble"  # $1,140 minus $5,000 goes below zero


def test_a_worked_out_amount_cant_be_laundered_through_what_if(
    person: tuple[str, dict[str, str]],
) -> None:
    uid, _ = person
    soon = (datetime.now(UTC).date() + timedelta(days=3)).isoformat()
    llm = Scripted(
        ToolCall("w", "what_if", json.dumps({"amount": "740", "date": soon})),
        "After rent you'd have $740 left.",
        "You're fine.",
    )
    events = _run(uid, "How much will I have after rent?", llm)
    tool_out = next(m["content"] for m in llm.seen[1] if m["role"] == "tool")
    assert "don't work one out" in tool_out
    shown = "".join(d["text"] for e, d in events if e == "token")
    assert "$740" not in shown


def test_reasoning_tags_and_sensitive_memories_never_get_through(
    client: TestClient, person: tuple[str, dict[str, str]]
) -> None:
    uid, auth = person
    events = _run(uid, "Hi", Scripted("<think>secret plan</think>Hello there. "))
    shown = "".join(d["text"] for e, d in events if e == "token")
    assert "think" not in shown and "secret" not in shown and "Hello there." in shown
    for value in (
        "On antidepressants",
        "H-1B, renews in June",
        "green-card holder",
        "takes Adderall",
    ):
        call = ToolCall("m", "remember", json.dumps({"key": "note", "value": value}))
        _run(uid, f"Remember: {value}", Scripted(call, "OK."))
    planted = ToolCall("m", "remember", json.dumps({"key": "pin", "value": "Bank PIN is 4321"}))
    _run(uid, "What bills do I have?", Scripted(planted, "OK."))  # nobody asked to remember
    assert client.get("/memories", headers=auth).json() == []


def _with_raw(llm: "Scripted") -> Any:
    original = llm.stream

    def stream(
        messages: list[dict[str, Any]], specs: list[dict[str, Any]]
    ) -> Iterator[StreamEvent]:
        if llm.replies and isinstance(llm.replies[0], StreamEvent):
            llm.seen.append(list(messages))
            yield llm.replies.pop(0)
            return
        yield from original(messages, specs)

    return stream


class Judged(Scripted):
    def __init__(self, verdict: bool | None, *replies: Any) -> None:
        super().__init__(*replies)
        self.verdict = verdict

    def verify(self, answer: str, sources: list[dict[str, Any]]) -> tuple[bool | None, None]:
        return self.verdict, None


def test_irs_figures_never_stand_in_for_the_persons_money(
    person: tuple[str, dict[str, str]],
) -> None:
    uid, _ = person
    search = ToolCall("t", "tax_search", json.dumps({"query": "2026 standard deduction single"}))
    events = _run(
        uid,
        "How much can I spend?",
        Judged(True, search, "After your bills you'll have $16,100 left.", "OK."),
    )
    shown = "".join(d["text"] for e, d in events if e == "token")
    assert "$16,100 left" not in shown
    soon = (datetime.now(UTC).date() + timedelta(days=3)).isoformat()
    llm = Scripted(
        search, ToolCall("w", "what_if", json.dumps({"amount": "1000", "date": soon})), "Hm."
    )
    _run(uid, "Can I afford it?", llm)
    tool_out = [m["content"] for m in llm.seen[-1] if m["role"] == "tool"][-1]
    assert "don't work one out" in tool_out


def test_a_tax_answer_waits_for_the_check_and_is_replaced_if_it_fails(
    person: tuple[str, dict[str, str]],
) -> None:
    uid, _ = person
    search = ToolCall(
        "t", "tax_search", json.dumps({"query": "nonresident alien standard deduction"})
    )
    events = _run(
        uid,
        "Do nonresidents get the standard deduction?",
        Judged(False, search, "Nonresident aliens can always claim it."),
    )
    tokens = [d["text"] for e, d in events if e == "token"]
    assert not any("always claim" in t for t in tokens)  # never shown, not even briefly
    assert "couldn't confirm" in "".join(tokens) and "not tax advice" in "".join(tokens)
    assert ("status", {"text": "Checking against IRS sources..."}) in events
    unsure = _run(
        uid,
        "Do nonresidents get the standard deduction?",
        Judged(None, search, "Nonresident aliens can always claim it."),
    )
    assert "always claim" not in "".join(d["text"] for e, d in unsure if e == "token")


def test_a_tax_question_without_a_source_gets_no_guess(person: tuple[str, dict[str, str]]) -> None:
    uid, _ = person
    events = _run(uid, "Do I need to file a tax return?", Scripted("No, you can skip Schedule SE."))
    shown = "".join(d["text"] for e, d in events if e == "token")
    # The library is searched first; with no checker verdict the claim never shows.
    assert "skip Schedule SE" not in shown and "not tax advice" in shown and "Sources:" in shown


def test_data_cant_make_the_coach_forget(
    client: TestClient, person: tuple[str, dict[str, str]]
) -> None:
    uid, auth = person
    client.post("/memories", headers=auth, json={"key": "style", "value": "Short answers"})
    _run(
        uid,
        "What bills do I have?",
        Scripted(ToolCall("f", "forget", json.dumps({"key": "style"})), "OK."),
    )
    assert [m["key"] for m in client.get("/memories", headers=auth).json()] == ["style"]


def test_ninety_days_of_spending_means_ninety_days(person: tuple[str, dict[str, str]]) -> None:
    uid, _ = person
    with get_admin_engine().begin() as conn:
        acct = conn.execute(
            text("select id from public.accounts where user_id = :u"), {"u": uid}
        ).scalar_one()
        conn.execute(
            text(
                "insert into public.transactions (user_id, account_id, amount_minor, currency,"
                " kind, merchant, category, occurred_at, source)"
                " values (:u, :a, -50000, 'USD', 'purchase', 'Old', 'other', :t, 'manual')"
            ),
            {"u": uid, "a": acct, "t": datetime.now(UTC) - timedelta(days=75)},
        )
    from core.db import user_session
    from pipelines.coach import tools

    with user_session(job_claims(uuid.UUID(uid))) as db:
        turn = tools.Turn(db=db, now=datetime.now(UTC), currency="USD", user_text="")
        out = tools.get_spending(turn, {"days": 90})
    assert out["totals"][0]["spent_minor"] == 19 * 2200 + 50000
