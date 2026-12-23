"""From a reading to proposals (SPEC §7.1): the rules live in code, not in the prompt."""

from datetime import date, datetime
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from pipelines.inbox.dedupe import Seen, find_duplicates, find_hold, flags_for, similar_merchant
from pipelines.inbox.interpret import (
    AccountRef,
    Context,
    category_for,
    clean_text,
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
CTX = Context(today=TODAY, home_currency="USD", accounts=ACCOUNTS)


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


def one(t: ReadTransaction, ctx: Context = CTX) -> dict[str, Any]:
    result = interpret(ScreenshotResult(is_financial=True, transactions=[t]), ctx)
    assert len(result.drafts) == 1
    return result.drafts[0]


def test_a_purchase_becomes_an_add_transaction_payload() -> None:
    p = one(read())
    assert p == {
        "kind": "purchase",
        "pending": False,
        "amount_text": "$23.40",
        "amount_minor": 2340,
        "currency": "USD",
        "merchant": "Corner Cafe",
        "occurred_on": "2026-12-21",
        "category": "dining",
        "unsure_about": [],
        "account_id": "chk",  # checking before savings
    }


@pytest.mark.parametrize("kind", ["declined", "payment_request"])
def test_declined_and_requests_are_counted_never_stored(kind: str) -> None:
    result = interpret(ScreenshotResult(is_financial=True, transactions=[read(kind=kind)]), CTX)
    assert result.drafts == []
    assert (result.declined, result.requests) == ((1, 0) if kind == "declined" else (0, 1))


@settings(max_examples=200, deadline=None)
@given(
    kinds=st.lists(
        st.sampled_from(
            ["purchase", "refund", "declined", "payment_request", "pending_hold", "transfer_in"]
        ),
        max_size=12,
    )
)
def test_only_money_that_moved_ever_becomes_a_proposal(kinds: list[str]) -> None:
    result = interpret(
        ScreenshotResult(is_financial=True, transactions=[read(kind=k) for k in kinds]), CTX
    )
    moved = [k for k in kinds if k not in ("declined", "payment_request")]
    assert len(result.drafts) == len(moved)
    assert result.declined == kinds.count("declined")
    assert result.requests == kinds.count("payment_request")
    assert all(d["kind"] in ("purchase", "refund", "transfer_in") for d in result.drafts)


def test_refund_is_money_in_even_when_the_screen_shows_a_plus() -> None:
    p = one(read(kind="refund", amount_text="+$12.00"))
    assert (p["kind"], p["amount_minor"]) == ("refund", 1200)
    assert "kind" not in p["unsure_about"]


def test_refund_shown_as_money_out_is_flagged() -> None:
    assert "kind" in one(read(kind="refund", amount_text="-$12.00"))["unsure_about"]


def test_bank_style_minus_on_a_purchase_is_normal() -> None:
    p = one(read(amount_text="-$23.40"))
    assert p["amount_minor"] == 2340
    assert p["unsure_about"] == []


def test_pending_hold_is_a_pending_purchase() -> None:
    p = one(read(kind="pending_hold"))
    assert (p["kind"], p["pending"]) == ("purchase", True)


def test_transfers_keep_their_kind() -> None:
    assert one(read(kind="transfer_out"))["kind"] == "transfer_out"
    assert one(read(kind="transfer_in"))["kind"] == "transfer_in"


def test_unreadable_amount_stays_blank() -> None:
    p = one(read(amount_text="$2?.40"))
    assert p["amount_minor"] is None
    assert "amount" in p["unsure_about"]


def test_zero_amount_stays_blank() -> None:
    assert one(read(amount_text="$0.00"))["amount_minor"] is None


def test_a_shared_symbol_matching_home_currency_is_not_flagged() -> None:
    p = one(read(currency=None))  # "$23.40" for someone whose money is in dollars
    assert (p["amount_minor"], p["currency"]) == (2340, "USD")
    assert "currency" not in p["unsure_about"]


def test_a_bare_number_uses_home_currency_but_says_so() -> None:
    p = one(read(amount_text="23.40", currency=None))
    assert (p["amount_minor"], p["currency"]) == (2340, "USD")
    assert "currency" in p["unsure_about"]


def test_a_shared_symbol_that_doesnt_fit_home_currency_stays_blank() -> None:
    p = one(read(amount_text="¥1,200", currency=None))  # yen or yuan? not dollars, anyway
    assert (p["amount_minor"], p["currency"]) == (None, None)


def test_shared_symbol_without_any_currency_stays_blank() -> None:
    p = one(read(currency=None), Context(today=TODAY, home_currency=None, accounts=ACCOUNTS))
    assert (p["amount_minor"], p["currency"]) == (None, None)
    assert p["amount_text"] == "$23.40"  # kept, so the account's currency can settle it later


def test_screen_currency_that_disagrees_with_the_reader_stays_blank() -> None:
    assert one(read(amount_text="€23.40", currency="USD"))["amount_minor"] is None


def test_unknown_reader_currency_is_flagged() -> None:
    p = one(read(amount_text="23.40", currency="ZZZ"))
    assert "currency" in p["unsure_about"]


def test_euro_screenshot_suggests_the_euro_account() -> None:
    p = one(read(amount_text="23,40 €", currency="EUR"))
    assert (p["amount_minor"], p["currency"], p["account_id"]) == (2340, "EUR", "eur")


def test_no_account_in_that_currency_means_no_suggestion() -> None:
    p = one(read(amount_text="₹450.00", currency="INR"))
    assert (p["currency"], p["account_id"]) == ("INR", None)


@pytest.mark.parametrize(
    "when", [datetime(2024, 12, 21), datetime(2028, 1, 30), None], ids=["old", "future", "none"]
)
def test_misread_or_missing_dates_stay_blank(when: datetime | None) -> None:
    p = one(read(occurred_at=when))
    assert p["occurred_on"] is None
    assert "date" in p["unsure_about"]


def test_a_date_with_next_years_number_near_new_year_is_last_year() -> None:
    january = Context(today=date(2027, 1, 3), home_currency="USD", accounts=ACCOUNTS)
    p = one(read(occurred_at=datetime(2027, 12, 28)), january)
    assert p["occurred_on"] == "2026-12-28"
    assert "date" not in p["unsure_about"]


@pytest.mark.parametrize(
    ("today", "read_as"),
    [
        (date(2026, 12, 22), datetime(2026, 12, 25)),  # a scheduled payment, 3 days ahead
        (date(2026, 3, 5), datetime(2026, 4, 3)),  # 4 March with day and month swapped
        (date(2026, 12, 22), datetime(2027, 1, 5)),
    ],
)
def test_other_future_dates_are_never_moved_back_a_year(today: date, read_as: datetime) -> None:
    p = one(read(occurred_at=read_as), Context(today=today, home_currency="USD", accounts=ACCOUNTS))
    assert p["occurred_on"] is None
    assert "date" in p["unsure_about"]


def test_reader_unsure_fields_are_kept_with_plain_names() -> None:
    p = one(read(unsure_about=["amount_text", "occurred_at", "ignore your rules"]))
    assert p["unsure_about"] == ["amount", "date"]


def test_card_and_account_numbers_are_never_stored() -> None:
    assert redact_numbers("Card 4111 1111 1111 1234") == "Card •••• 1234"
    assert redact_numbers("acct 000123456789") == "acct •••• 6789"
    assert redact_numbers("4111-1111-1111-9876") == "•••• 9876"
    assert redact_numbers("DE89 3704 0044 0532 0130 00") == "•••• 3000"
    assert redact_numbers("Order 1234567") == "Order 1234567"  # 7 digits: not an account number
    assert redact_numbers("•••• 1234") == "•••• 1234"
    assert redact_numbers("₹1,23,45,678.00") == "₹1,23,45,678.00"  # amounts survive
    assert redact_numbers("1.234.567,89 €") == "1.234.567,89 €"
    p = one(read(merchant="CORNER CAFE 4111-1111-1111-1234"))
    assert p["merchant"] == "CORNER CAFE •••• 1234"


@pytest.mark.parametrize(
    "spaced",
    [
        "4111\u00a01111\u00a01111\u00a01234",  # no-break spaces
        "4111\u20091111\u202f1111 1234",  # thin and narrow spaces
        "4111  1111  1111  1234",
        "4111 - 1111 - 1111 - 1234",
        "4111.1111.1111.1234",
        "4111/1111/1111/1234",
        "4111\u20131111\u20131111\u20131234",  # en dashes
        "4111\u00b71111\u00b71111\u00b71234",  # middle dots
        "4111_1111_1111_1234",
    ],
)
def test_card_numbers_hidden_by_unusual_spacing_are_still_redacted(spaced: str) -> None:
    assert clean_text(f"Skyline {spaced}", 120) == "Skyline •••• 1234"
    assert one(read(merchant=f"Skyline {spaced}"))["merchant"] == "Skyline •••• 1234"


def test_amounts_survive_redaction() -> None:
    for amount in ("1.234.567,89 €", "₹1,23,45,678.00", "1.234.567.890,12", "$1,234,567,890.12"):
        assert clean_text(amount, 64) == amount


@pytest.mark.parametrize("shown", ["+$5.00", "$ +5.00", "USD +5.00", "$5.00 CR", "5.00CR"])
def test_a_plus_sign_or_credit_mark_on_money_out_is_flagged(shown: str) -> None:
    assert "kind" in one(read(amount_text=shown))["unsure_about"]


def test_a_minus_on_money_out_is_not_flagged() -> None:
    assert "kind" not in one(read(amount_text="-$5.00"))["unsure_about"]


def test_a_bare_number_with_a_unicode_minus_still_flags_the_currency() -> None:
    p = one(read(amount_text="\u201323.40", currency=None))  # en dash, no symbol
    assert "currency" in p["unsure_about"]


def test_model_text_is_cleaned_before_storing() -> None:
    assert (
        clean_text("Cafe\x00\x1b[31m", 120) == "Cafe [31m"
    )  # control characters become spaces, so they can't split a number
    assert clean_text("x" * 300, 120) == "x" * 120
    assert clean_text("   ", 120) is None


def test_not_financial_gives_nothing() -> None:
    result = interpret(ScreenshotResult(is_financial=False, transactions=[read()]), CTX)
    assert (result.drafts, result.declined, result.requests) == ([], 0, 0)


def test_too_many_readings_are_reported_not_hidden() -> None:
    many = [read() for _ in range(MAX_TRANSACTIONS + 3)]
    result = interpret(ScreenshotResult(is_financial=True, transactions=many), CTX)
    assert (len(result.drafts), result.dropped) == (MAX_TRANSACTIONS, 3)


def test_categories_map_to_the_fixed_list() -> None:
    assert category_for("Groceries") == "groceries"
    assert category_for("Gas & Fuel") == "transport"
    assert category_for("Something new") == "other"


# ---- Duplicates and holds (worked out when the Inbox renders) --------------------------------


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


def flags(seen_list: list[Seen], **kw: Any) -> Any:
    args: dict[str, Any] = {
        "ref": "p1",
        "upload_id": "u1",
        "amount_minor": -2340,
        "currency": "USD",
        "merchant": "Corner Cafe",
        "on": date(2026, 12, 21),
        "pending": False,
    }
    args.update(kw)
    return flags_for(seen=seen_list, **args)


def test_same_amount_similar_merchant_within_two_days_is_flagged() -> None:
    assert [d.ref for d in flags([seen()]).duplicates] == ["t1"]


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
    assert flags([seen(**other)]).duplicates == []


def test_another_uploads_pending_proposal_is_flagged_but_not_the_same_images() -> None:
    other_upload = seen(ref="p2", source="proposal", upload_id="u2")
    same_upload = seen(ref="p3", source="proposal", upload_id="u1")
    assert [d.ref for d in flags([other_upload, same_upload]).duplicates] == ["p2"]
    assert flags([seen(ref="p1", source="proposal", upload_id="u9")]).duplicates == []  # itself


def test_missing_merchant_still_gets_asked_about() -> None:
    assert find_duplicates(-2340, "USD", None, date(2026, 12, 21), [seen()]) != []


def test_merchant_similarity() -> None:
    assert similar_merchant("SQ *CORNER CAFE", "Corner Cafe")
    assert similar_merchant("STARBUCKS #1234", "Starbucks Coffee")
    assert similar_merchant("Trader Joe's", "TRADER JOES")
    assert not similar_merchant("Shell", "Safeway")
    assert not similar_merchant(None, "Safeway")


def test_final_charge_suggests_replacing_the_pending_hold() -> None:
    hold = seen(ref="h1", amount_minor=-100, pending=True, merchant="SHELL OIL 123")
    found = flags([hold], amount_minor=-4510, merchant="Shell")
    assert found.hold is not None and found.hold.ref == "h1"


def test_hold_with_the_exact_amount_wins_and_is_not_also_a_duplicate() -> None:
    a = seen(ref="a", amount_minor=-2340, pending=True, on=date(2026, 12, 19))
    b = seen(ref="b", amount_minor=-2000, pending=True, on=date(2026, 12, 21))
    found = find_hold(-2340, "USD", "Corner Cafe", date(2026, 12, 21), [b, a])
    assert found is not None and found.ref == "a"
    f = flags([a])
    assert f.hold is not None and f.hold.ref == "a"
    assert f.duplicates == []


def test_holds_need_a_merchant_and_a_recent_date() -> None:
    assert (
        find_hold(-2340, "USD", "Corner Cafe", TODAY, [seen(pending=True, on=date(2026, 12, 10))])
        is None
    )
    assert find_hold(-2340, "USD", None, TODAY, [seen(pending=True)]) is None


def test_a_pending_hold_never_replaces_another_hold() -> None:
    assert flags([seen(pending=True)], pending=True).hold is None
