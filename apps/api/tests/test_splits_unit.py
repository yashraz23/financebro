"""Splits service logic that needs no database: balances views and Split Buddy (D-018)."""

from datetime import date

from services.inbox import split_buddy
from services.splits import Book, PastSplit, Seat, balances


def _seats(*names: str) -> list[Seat]:
    return [Seat(n, n, i, "owner" if i == 0 else "member", n, None) for i, n in enumerate(names)]


def _book(*expenses: tuple[str, int, dict[str, int]]) -> Book:
    rows, shares = [], {}
    for i, (payer, total, split) in enumerate(expenses):
        rows.append(
            {"id": f"e{i}", "payer_member_id": payer, "currency": "USD", "total_minor": total}
        )
        shares[f"e{i}"] = [{"member_id": m, "amount_minor": a} for m, a in split.items()]
    return Book(rows, shares, [])


def test_a_cycle_is_even_but_not_settled_with_simplify_off() -> None:
    book = _book(("A", 2000, {"B": 2000}), ("B", 2000, {"C": 2000}), ("C", 2000, {"A": 2000}))
    pairwise = balances(book, _seats("A", "B", "C"), simplify_debts=False)[0]
    assert pairwise["even"] is True
    assert pairwise["settled"] is False  # three payments are still listed
    assert len(pairwise["debts"]) == 3
    simplified = balances(book, _seats("A", "B", "C"), simplify_debts=True)[0]
    assert simplified["settled"] is True and simplified["debts"] == []


def test_split_buddy_drops_people_who_left_and_falls_back_to_equal() -> None:
    past = [
        PastSplit("g1", "Flat", "Corner Cafe", date(2026, 12, 20), "percent",
                  [("A", 5000), ("B", 3000), ("C", 2000)]),
    ]  # fmt: skip
    full = split_buddy(past, "CORNER CAFE", {"A", "B", "C"})
    assert full is not None and full["split_method"] == "percent"
    without_c = split_buddy(past, "Corner Cafe", {"A", "B"})
    assert without_c is not None and without_c["split_method"] == "equal"
    assert [p["member_id"] for p in without_c["participants"]] == ["A", "B"]
    assert all(p["value"] is None for p in without_c["participants"])
    assert split_buddy(past, "Corner Cafe", set()) is None
    assert split_buddy(past, "Corner Cafe", {"A"}, {"A"}) is None  # only the user is left
    # Someone splitting with one friend (the user's own seat wasn't in it) still gets a suggestion.
    one_friend = [PastSplit("g1", "Flat", "Bakery", date(2026, 12, 20), "equal", [("B", None)])]
    suggestion = split_buddy(one_friend, "Bakery", {"A", "B"}, {"A"})
    assert suggestion is not None and [p["member_id"] for p in suggestion["participants"]] == ["B"]
