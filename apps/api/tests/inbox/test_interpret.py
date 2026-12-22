"""From a reading to proposals (SPEC §7.1): the rules live in code, not in the prompt."""

from datetime import date, datetime

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from pipelines.inbox.dedupe import Seen, find_duplicates, find_hold, similar_merchant
from pipelines.inbox.interpret import (
    AccountRef,
    Context,
    category_for,
    clean_merchant,
    interpret,
    redact_numbers,
)
from pipelines.inbox.schema import MAX_TRANSACTIONS, ReadTransaction, ScreenshotResult

TODAY = date(2026, 12, 22)
ACCOUNTS = [
    AccountRef("sav", "savings", "USD"),
    AccountRef("chk", "checking", "USD"),
    AccountRef("eur", "cash", "EUR"),
]


def ctx(seen: list[Seen] | None = None, home: str | None = "USD") -> Context:
    return Context(today=TODAY, home_currency=home, accounts=ACCOUNTS, seen=seen or [])


def read(**kw: object) -> ReadTransaction:
    base: dict[str, object] = {
        "kind": "purchase",
        "amount_text": "$23.40",
        "currency": "USD",
        "merchant": "Corner Cafe",
        "occurred_at": datetime(2026, 12, 21, 9, 30),
        "suggested_category": "Food & Drink",
        "unsure_about": [],
    }
    base.update(kw)
    return ReadTransaction.model_validate(base)


def one(t: ReadTransaction, c: Context | None = None) -> dict[str, object]:
    result = interpret(ScreenshotResult(is_financial=True, transactions=[t]), c or ctx())
    assert len(result.drafts) == 1
    draft = result.drafts[0]
    return {"_kind": draft.kind, **draft.payload}


def test_a_purchase_becomes_an_add_transaction_proposal() -> None:
    p = one(read())
    assert p["_kind"] == "add_transaction"
    assert p["kind"] == "purchase"
    assert p["amount_minor"] == 2340
    assert p["currency"] == "USD"
    assert p["occurred_on"] == "2026-12-21"
    assert p["category"] == "dining"
    assert p["account_id"] == "chk"  # checking before savings
    assert p["unsure_about"] == []
    assert p["pending"] is False


@pytest.mark.parametrize("kind", ["declined", "payment_request"])
def test_declined_and_requests_never_become_spending(kind: str) -> None:
    p = one(read(kind=kind))
    assert p["_kind"] == "ignored_item"
    assert p["read_kind"] == kind
    assert "kind" not in p  # nothing here can be applied as a transaction


@settings(max_examples=200, deadline=None)
@given(
    kinds=st.lists(
        st.sampled_from(["purchase", "refund", "declined", "payment_request", "pending_hold"]),
        max_size=10,
    )
)
def test_only_spendable_kinds_ever_become_transactions(kinds: list[str]) -> None:
    result = interpret(
        ScreenshotResult(is_financial=True, transactions=[read(kind=k) for k in kinds]), ctx()
    )
    for k, d in zip(kinds, result.drafts, strict=True):
        if k in ("declined", "payment_request"):
            assert d.kind == "ignored_item"
        else:
            assert d.kind == "add_transaction"


def test_refund_is_money_in_even_when_the_screen_shows_a_plus() -> None:
    p = one(read(kind="refund", amount_text="+$12.00"))
    assert (p["kind"], p["amount_minor"]) == ("refund", 1200)
    assert "kind" not in p["unsure_about"]  # type: ignore[operator]


def test_refund_shown_as_money_out_is_flagged() -> None:
    p = one(read(kind="refund", amount_text="-$12.00"))
    assert "kind" in p["unsure_about"]  # type: ignore[operator]


def test_bank_style_minus_on_a_purchase_is_normal() -> None:
    p = one(read(amount_text="-$23.40"))
    assert p["amount_minor"] == 2340
    assert p["unsure_about"] == []


def test_pending_hold_is_a_pending_purchase() -> None:
    p = one(read(kind="pending_hold"))
    assert (p["kind"], p["pending"]) == ("purchase", True)


def test_unreadable_amount_stays_blank() -> None:
    p = one(read(amount_text="$2?.40"))
    assert p["amount_minor"] is None
    assert "amount" in p["unsure_about"]  # type: ignore[operator]


def test_missing_currency_uses_home_currency_but_says_so() -> None:
    p = one(read(currency=None))
    assert (p["amount_minor"], p["currency"]) == (2340, "USD")
    assert "currency" in p["unsure_about"]  # type: ignore[operator]


def test_screen_currency_that_disagrees_with_the_reader_stays_blank() -> None:
    p = one(read(amount_text="€23.40", currency="USD"))
    assert p["amount_minor"] is None


def test_euro_screenshot_suggests_the_euro_account() -> None:
    p = one(read(amount_text="23,40 €", currency="EUR"))
    assert (p["amount_minor"], p["currency"], p["account_id"]) == (2340, "EUR", "eur")


def test_no_account_in_that_currency_means_no_suggestion() -> None:
    p = one(read(amount_text="₹450.00", currency="INR"))
    assert (p["currency"], p["account_id"]) == ("INR", None)


@pytest.mark.parametrize(
    "when", [datetime(2024, 12, 21), datetime(2027, 1, 30), None], ids=["old", "future", "none"]
)
def test_misread_or_missing_dates_stay_blank(when: datetime | None) -> None:
    p = one(read(occurred_at=when))
    assert p["occurred_on"] is None
    assert "date" in p["unsure_about"]  # type: ignore[operator]


def test_reader_unsure_fields_are_kept_with_plain_names() -> None:
    p = one(read(unsure_about=["amount_text", "occurred_at", "bogus"]))
    assert p["unsure_about"] == ["amount", "date"]


def test_card_numbers_are_never_stored() -> None:
    assert redact_numbers("Card 4111 1111 1111 1234") == "Card •••• 1234"
    assert redact_numbers("acct 000123456789") == "acct •••• 6789"
    assert redact_numbers("Order 1234567") == "Order 1234567"  # 7 digits: not an account number
    p = one(read(merchant="CORNER CAFE 4111-1111-1111-1234"))
    assert p["merchant"] == "CORNER CAFE •••• 1234"


def test_merchant_control_characters_and_length() -> None:
    assert clean_merchant("Cafe\x00\x1b[31m") == "Cafe[31m"
    assert clean_merchant("x" * 300) == "x" * 120
    assert clean_merchant("   ") is None


def test_not_financial_gives_nothing() -> None:
    result = interpret(ScreenshotResult(is_financial=False, transactions=[read()]), ctx())
    assert result.drafts == []


def test_too_many_readings_are_reported_not_hidden() -> None:
    many = [read() for _ in range(MAX_TRANSACTIONS + 3)]
    result = interpret(ScreenshotResult(is_financial=True, transactions=many), ctx())
    assert (len(result.drafts), result.dropped) == (MAX_TRANSACTIONS, 3)


def test_categories_map_to_the_fixed_list() -> None:
    assert category_for("Groceries") == "groceries"
    assert category_for("Gas & Fuel") == "transport"
    assert category_for("Something new") == "other"


# ---- Duplicates and holds --------------------------------------------------------------------


def seen(**kw: object) -> Seen:
    base: dict[str, object] = {
        "ref": "t1",
        "source": "transaction",
        "amount_minor": -2340,
        "currency": "USD",
        "merchant": "CORNER CAFE #0042",
        "on": date(2026, 12, 20),
    }
    base.update(kw)
    return Seen(**base)  # type: ignore[arg-type]


def test_same_amount_similar_merchant_within_two_days_is_flagged() -> None:
    p = one(read(), ctx([seen()]))
    assert [d["ref"] for d in p["duplicate_of"]] == ["t1"]  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "other",
    [
        {"amount_minor": -2341},
        {"currency": "EUR"},
        {"on": date(2026, 12, 18)},
        {"merchant": "Gas Station"},
        {"amount_minor": 2340},  # a refund of the same amount is not a duplicate purchase
    ],
)
def test_anything_different_is_not_a_duplicate(other: dict[str, object]) -> None:
    p = one(read(), ctx([seen(**other)]))
    assert p["duplicate_of"] == []


def test_missing_merchant_still_gets_asked_about() -> None:
    assert find_duplicates(-2340, "USD", None, date(2026, 12, 21), [seen()]) != []


def test_merchant_similarity() -> None:
    assert similar_merchant("SQ *CORNER CAFE", "Corner Cafe")
    assert similar_merchant("STARBUCKS #1234", "Starbucks Coffee")
    assert similar_merchant("Trader Joe's", "TRADER JOES")
    assert not similar_merchant("Shell", "Safeway")
    assert not similar_merchant(None, "Safeway")


def test_final_charge_replaces_the_pending_hold() -> None:
    hold = seen(ref="h1", amount_minor=-100, pending=True, merchant="SHELL OIL 123")
    p = one(read(amount_text="$45.10", merchant="Shell"), ctx([hold]))
    assert p["replaces_hold_id"] == "h1"


def test_hold_with_the_exact_amount_wins() -> None:
    a = seen(ref="a", amount_minor=-2340, pending=True, on=date(2026, 12, 19))
    b = seen(ref="b", amount_minor=-2000, pending=True, on=date(2026, 12, 21))
    found = find_hold(-2340, "USD", "Corner Cafe", date(2026, 12, 21), [b, a])
    assert found is not None and found.ref == "a"
    p = one(read(), ctx([a]))
    assert p["replaces_hold_id"] == "a"
    assert p["duplicate_of"] == []  # the hold being replaced is not also a duplicate


def test_holds_need_a_merchant_and_a_recent_date() -> None:
    hold = seen(pending=True, on=date(2026, 12, 10))
    assert find_hold(-2340, "USD", "Corner Cafe", TODAY, [hold]) is None
    assert find_hold(-2340, "USD", None, TODAY, [seen(pending=True)]) is None


def test_a_pending_hold_never_replaces_another_hold() -> None:
    p = one(read(kind="pending_hold"), ctx([seen(pending=True)]))
    assert p["replaces_hold_id"] is None
