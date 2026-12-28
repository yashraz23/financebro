"""Night Watch rules on real Runway output (SPEC §7.3, §12 M5 "the rent example triggers Tight";
DECISIONS D-020). No database: inputs are built the way load_inputs builds them."""

from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from money.ledger import Snapshot, Txn
from pipelines.night_watch import text as T
from pipelines.night_watch.rules import AlertState, BillFacts, decide, due_dates
from services.runway import AccountRow, BillRow, IncomeRow, RunwayInputs, build_runway

TODAY = date(2026, 12, 28)


def golden(pay_day: int = 11, rent_day: int = 9, balance: int = 114000) -> dict[str, Any]:
    """SPEC §10: $1,140, $22 a day, $900 rent on day 9, $620 pay on day 11, $100 buffer."""
    now = datetime.combine(TODAY, time(8, 5), UTC)
    history = [
        Txn(f"t{i}", "chk", -2200, "USD", "purchase",
            datetime.combine(TODAY - timedelta(days=i), time(12), UTC))
        for i in range(1, 57)
    ]  # fmt: skip
    inputs = RunwayInputs(
        now=now,
        time_zone="UTC",
        home_currency="USD",
        buffer_minor=10000,
        daily_spend_estimate_minor=None,
        accounts=[AccountRow("chk", "Checking", "checking", "USD")],
        snapshots=[Snapshot("chk", balance, "USD", now - timedelta(minutes=5))],
        transactions=history,
        my_shares={},
        bills=[
            BillRow(
                "rent",
                "Rent",
                "housing",
                90000,
                False,
                "USD",
                TODAY + timedelta(days=rent_day),
                None,
            )
        ],
        incomes=[
            IncomeRow(
                "pay",
                "Paycheck",
                62000,
                "USD",
                "regular",
                TODAY + timedelta(days=pay_day),
                None,
                False,
            )
        ],
        history_start=TODAY - timedelta(days=56),
    )
    return build_runway(inputs)


def rent(due_in: int, **kw: Any) -> BillFacts:
    base = BillFacts("rent", "Rent", 90000, "USD", TODAY + timedelta(days=due_in), None)
    return replace(base, **kw)


def test_the_rent_example_triggers_tight_once() -> None:
    runway = golden()
    assert runway["status"] == "tight"
    first = decide(TODAY, runway, [rent(9)], AlertState())
    assert [a.type for a in first.alerts] == ["low_balance"]  # rent is 9 days out: no reminder yet
    alert = first.alerts[0]
    assert alert.status == "tight" and alert.severity == "warning"
    assert alert.key == f"low:{TODAY.isoformat()}:2"  # 1 cautious, 2 tight, 3 trouble
    assert alert.title == "Tight: Rent leaves in 9 days"
    assert alert.body == (
        "Rent ($900) leaves in 9 days. At your usual pace you'd be down to about $20 on Thu, Jan 7,"
        " the day before Paycheck arrives. Adding $80 before then would keep your $100 buffer."
    )
    assert alert.data["low_minor"] == 2000 and alert.data["keep_minor"] == 8000
    assert "$" not in alert.short_text  # lock screens get no amounts unless turned on
    again = decide(TODAY, runway, [rent(9)], first.state)
    assert again.alerts == []  # running it twice: one alert


def test_savings_that_cover_the_gap_are_suggested() -> None:
    alert = decide(TODAY, golden(), [rent(9)], AlertState(), savings_minor=50000).alerts[0]
    assert alert.body.endswith("Moving $80 from savings would keep your $100 buffer.")
    small = decide(TODAY, golden(), [rent(9)], AlertState(), savings_minor=7999).alerts[0]
    assert "Adding $80" in small.body


def test_getting_worse_warns_again_and_flickering_does_not() -> None:
    tight = decide(TODAY, golden(), [], AlertState())
    trouble_runway = golden(pay_day=12)  # pay a day late: below $0 on day 11
    assert trouble_runway["status"] == "trouble"
    worse = decide(TODAY, trouble_runway, [], tight.state)
    assert [a.key for a in worse.alerts] == [f"low:{TODAY.isoformat()}:3"]
    assert worse.alerts[0].title.startswith("Trouble: you could go below $0 around")
    assert decide(TODAY, golden(), [], worse.state).alerts == []  # back to Tight: not worse
    clear = golden(balance=400000)
    assert clear["status"] == "clear"
    state = worse.state
    for _ in range(2):
        state = decide(TODAY, clear, [], state).state
    assert decide(TODAY, golden(), [], state).alerts == []  # 2 clear runs: still the same episode
    state = decide(TODAY, clear, [], state).state  # the third clear run resets
    assert state == AlertState()
    assert len(decide(TODAY, golden(), [], state).alerts) == 1


def test_bill_reminders_cross_7_3_1_0_once_each() -> None:
    keys = {}
    for due_in in range(8, -1, -1):
        alerts = decide(TODAY, golden(balance=900000), [rent(due_in)], AlertState()).alerts
        keys[due_in] = [a.key.rsplit(":", 1)[1] for a in alerts if a.type == "bill_due"]
    assert keys == {8: [], 7: ["7"], 6: ["7"], 5: ["7"], 4: ["7"], 3: ["3"], 2: ["3"],
                    1: ["1"], 0: ["0"]}  # fmt: skip
    today = decide(TODAY, golden(balance=900000), [rent(0)], AlertState()).alerts
    assert today[0].title == "Rent leaves today"


def test_unpaid_bills_and_autopay_check_ins() -> None:
    late = decide(TODAY, golden(balance=900000), [rent(-2)], AlertState()).alerts
    assert [(a.type, a.key.rsplit(":", 1)[1]) for a in late] == [("bill_overdue", "overdue")]
    auto = decide(TODAY, golden(balance=900000), [rent(-2, autopay=True)], AlertState()).alerts
    assert [a.type for a in auto] == ["bill_checkin"]
    assert auto[0].title == "Did Rent go through?"
    early = decide(TODAY, golden(balance=900000), [rent(5, autopay=True)], AlertState()).alerts
    assert early == []  # autopay, money is fine: no early nagging
    soon = decide(TODAY, golden(balance=900000), [rent(1, autopay=True)], AlertState()).alerts
    assert [a.severity for a in soon] == ["info"]
    old = decide(TODAY, golden(balance=900000), [rent(-9)], AlertState()).alerts
    assert old == []  # older than a week: the Runway shows it, no notice


def test_bills_without_amounts_paid_dates_and_other_accounts() -> None:
    no_amount = rent(3, amount_minor=None)
    alert = decide(TODAY, golden(balance=900000), [no_amount], AlertState()).alerts[0]
    assert "Add the amount" in alert.body
    paid = rent(3, paid_dates=frozenset({TODAY + timedelta(days=3)}))
    assert decide(TODAY, golden(balance=900000), [paid], AlertState()).alerts == []
    tax = rent(1, name="Estimated tax", paid_from="Tax set-aside")
    assert (
        "It's paid from Tax set-aside."
        in decide(TODAY, golden(balance=900000), [tax], AlertState()).alerts[0].body
    )


def test_repeating_bills_list_each_unpaid_date_in_the_window() -> None:
    monthly = BillFacts("b", "Phone", 3500, "USD", TODAY - timedelta(days=3),
                        {"freq": "weekly", "interval": 1, "anchor_date": (TODAY - timedelta(days=3)).isoformat()})  # fmt: skip  # noqa: E501
    assert due_dates(monthly, TODAY) == [TODAY - timedelta(days=3), TODAY + timedelta(days=4)]


def test_no_balance_no_low_balance_notice() -> None:
    runway = {**golden(), "has_accounts": False}
    assert decide(TODAY, runway, [], AlertState()).alerts == []


def test_cautious_only_tight_never_says_add_zero() -> None:
    runway = golden(balance=200000)
    runway = {
        **runway,
        "status": "tight",
        "amount_to_keep_buffer_minor": 0,
        "cautious_daily_spend_minor": 3050,
        "first_below": {"zero": None, "buffer": None,
                        "cautious_zero": {"day": 20, "date": "2027-01-17"}},
    }  # fmt: skip
    alert = decide(TODAY, runway, [], AlertState()).alerts[0]
    assert alert.data["variant"] == "cautious"
    assert "$0 from" not in alert.body and "Adding $0" not in alert.body
    assert "about $31 a day" in alert.body and "Sun, Jan 17" in alert.body


def test_money_formatting_rounds_the_safe_way() -> None:
    assert T.money(90000, "USD") == "$900"
    assert T.money(2340, "USD") == "$23.40"
    assert T.money(1301, "USD", "down") == "$13"
    assert T.money(8001, "USD", "up") == "$81"
    assert T.money(123456, "EUR") == "€1,234.56"
    assert T.money(1234, "JPY") == "¥1,234"
    assert T.money(1234, "KWD") == "KWD 1.234"
    assert T.day_text(date(2027, 1, 6)) == "Wed, Jan 6"


def test_fake_push_only_runs_against_a_local_database(monkeypatch: Any) -> None:
    from core.config import get_settings
    from pipelines.night_watch.push import FakePusher, pusher_for

    monkeypatch.setenv("PUSH_MODE", "fake")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://api_user:x@127.0.0.1:54322/postgres")
    get_settings.cache_clear()
    try:
        assert isinstance(pusher_for(), FakePusher)
        monkeypatch.setenv(
            "DATABASE_URL", "postgresql+psycopg://api_user:x@db.example.com/postgres"
        )
        get_settings.cache_clear()
        assert not isinstance(pusher_for(), FakePusher)
    finally:
        get_settings.cache_clear()


def _cautious() -> dict[str, Any]:
    return {
        **golden(balance=200000),
        "status": "tight",
        "amount_to_keep_buffer_minor": 0,
        "cautious_daily_spend_minor": 3050,
        "first_below": {"zero": None, "buffer": None,
                        "cautious_zero": {"day": 20, "date": "2027-01-17"}},
    }  # fmt: skip


def test_cautious_then_real_tight_warns_again() -> None:
    first = decide(TODAY, _cautious(), [], AlertState())
    assert [(a.data["variant"], a.key) for a in first.alerts] == [
        ("cautious", f"low:{TODAY.isoformat()}:1")
    ]
    worse = decide(TODAY, golden(), [], first.state)  # now short at the usual pace: add $80
    assert [(a.data["variant"], a.key) for a in worse.alerts] == [
        ("tight", f"low:{TODAY.isoformat()}:2")
    ]
    assert decide(TODAY, _cautious(), [], worse.state).alerts == []  # better again: quiet


def test_low_balance_names_the_bill_s_own_day() -> None:
    due_today = decide(TODAY, golden(rent_day=0), [rent(0)], AlertState()).alerts
    low = next(a for a in due_today if a.type == "low_balance")
    assert "Rent ($900) leaves today" in low.body and "tomorrow" not in low.body
    overdue = decide(TODAY, golden(rent_day=-2), [rent(-2)], AlertState()).alerts
    low = next(a for a in overdue if a.type == "low_balance")
    assert "Rent ($900) was due on Sat, Dec 26" in low.body and "leaves" not in low.body
    assert low.data["slots"]["when"] is None and low.data["slots"]["bill"] is None


def test_the_writer_only_places_code_s_figures() -> None:
    from pipelines.night_watch.writer import check

    slots = {"bill": "Rent", "amount": "$900", "when": "in 9 days", "low_amount": "$20",
             "low_when": "on Thu, Jan 7", "keep": "$80", "buffer": "$100"}  # fmt: skip
    good = (
        "At your usual pace you'd be down to about {low_amount} {low_when}. Adding {keep} keeps"
        " your {buffer} buffer, and you won't be caught short."
    )
    assert check("Money gets tight soon", good, "tight", slots)
    for extra in ("Add 5 more.", "Add ٣.", "About ½.", "三百.", "Fifth time.",
                  "In rupees.", "Hundreds left.", "In USD.", "A few k.", "₽.", "See t.me/x.",
                  "Visit example.org.", "Before payday."):  # fmt: skip
        assert not check("Money gets tight soon", f"{good} {extra}", "tight", slots), extra
    swapped = (
        "You'd reach {low_amount} {low_when}. Setting aside {buffer} protects your {keep} cushion."
    )
    assert not check("Heads up", swapped, "tight", slots)
    twice = good + " Remember {keep}."
    assert not check("Heads up", twice, "tight", slots)


def test_a_reworded_notice_keeps_the_caveats_word_for_word() -> None:
    from pipelines.night_watch import job
    from pipelines.night_watch.writer import Phrased

    runway = {**golden(), "rough": True}
    alert = decide(TODAY, runway, [], AlertState()).alerts[0]
    assert alert.body.endswith("This is a rough guess until there's more history.")

    phrased = job.merge_phrased(alert, Phrased("Money gets tight", "Reworded."))
    assert phrased.title == "Money gets tight"
    assert phrased.body == "Reworded. This is a rough guess until there's more history."


def test_the_writer_keeps_each_figure_in_its_role() -> None:
    from pipelines.night_watch.writer import check

    slots = {"bill": "Rent", "amount": "$900", "when": "in 9 days", "low_amount": "$20",
             "low_when": "on Thu, Jan 7", "keep": "$80", "buffer": "$100"}  # fmt: skip
    ok = "You'd be down to about {low_amount} {low_when}. Adding {keep} keeps your {buffer} buffer."
    assert check("Money gets tight soon", ok, "tight", slots)
    assert check("{bill} is coming {when}", ok, "tight", slots)
    for title, body in (
        ("Add {keep} soon", ok),  # a figure in the title
        ("Heads up", ok.replace("{low_amount} {low_when}", "{low_when}, about {low_amount}")),
        ("Heads up", "{amount} for {bill}. " + ok),  # the bill's amount before the bill
        ("Heads up", ok + " Or about 20 usd."),
        ("Heads up", ok + " In eur."),
        ("Heads up", ok + " See example" + chr(0xFF0E) + "com."),  # a fullwidth dot is still a link
        ("Heads up", ok + " Thrice over."),
    ):
        assert not check(title, body, "tight", slots), (title, body)


def test_trouble_and_cautious_notices_name_the_bill_s_own_day() -> None:
    trouble = golden(pay_day=12, rent_day=0)
    alerts = decide(TODAY, trouble, [rent(0)], AlertState()).alerts
    low = next(a for a in alerts if a.type == "low_balance")
    if trouble["first_below"]["zero"]["date"] != TODAY.isoformat():
        assert "Rent ($900) leaves today" in low.body and "when Rent" not in low.body
    cautious = {**_cautious(), **{"departures": golden(rent_day=0)["departures"]}}
    body = decide(TODAY, cautious, [rent(0)], AlertState()).alerts[0].body
    assert "when Rent leaves" not in body and "Rent ($900) leaves today" in body
