"""Oracle tests for money.simplify.pairwise_debts, written from docs/money-core.md alone.

Neither money/simplify.py nor tests/money/test_*.py was read. Every expected value comes from the
contract's "pairwise_debts" bullet (its numbered rules 1 to 5, its property and its goldens) and
the "Clarifications" section; each test names the rule it checks and works the arithmetic out in
comments. Payments are written P(debtor, creditor, amount) in the comments.
"""

from collections.abc import Callable, Sequence

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from money.simplify import (
    Expense,
    Payment,
    Settlement,
    group_net_balances,
    net_balances,
    pairwise_debts,
)

SETTINGS = settings(max_examples=200, deadline=None)

MEMBERS = ("A", "B", "C", "D", "E")
CURRENCIES = ("USD", "EUR", "JPY")

# --------------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------------


def golden_expenses() -> list[Expense]:
    """The contract's running golden: A paid 9000 for A, B, C; then B paid 3000 for A and B."""
    return [
        Expense("A", "USD", 9000, {"A": 3000, "B": 3000, "C": 3000}),
        Expense("B", "USD", 3000, {"A": 1500, "B": 1500}),
    ]


def by_names(payments: Sequence[Payment]) -> list[Payment]:
    """Order-free view of a payment list, for checks that are about content only."""
    return sorted(payments, key=lambda p: (p.from_member, p.to_member))


def reference_pairwise(
    expenses: Sequence[Expense], settlements: Sequence[Settlement]
) -> dict[str, list[Payment]]:
    """A plain model of rules 1 to 5, ranking members per currency (see the rule 4 tests)."""
    owed: dict[str, dict[tuple[str, str], int]] = {}
    ranks: dict[str, dict[str, int]] = {}

    def book_for(currency: str, *members: str) -> dict[tuple[str, str], int]:
        rank = ranks.setdefault(currency, {})
        for member in members:
            rank.setdefault(member, len(rank))
        return owed.setdefault(currency, {})

    def owe(book: dict[tuple[str, str], int], debtor: str, creditor: str, amount: int) -> None:
        book[(debtor, creditor)] = book.get((debtor, creditor), 0) + amount

    for expense in expenses:
        book = book_for(expense.currency.upper(), expense.payer, *expense.shares)
        for member, share in expense.shares.items():
            if member == expense.payer or share == 0:
                continue  # rule 1: the payer's own share and zero shares create no debt
            if share > 0:
                owe(book, member, expense.payer, share)
            else:
                owe(book, expense.payer, member, -share)  # rule 1: a refund reverses it
    for settlement in settlements:
        book = book_for(settlement.currency.upper(), settlement.from_member, settlement.to_member)
        # Rule 2: a settlement is a debt of `amount` from `to` back to `from`.
        owe(book, settlement.to_member, settlement.from_member, settlement.amount_minor)

    result: dict[str, list[Payment]] = {}
    for currency, book in owed.items():
        rank = ranks[currency]
        payments: list[Payment] = []
        for low, high in {(min(d, c), max(d, c)) for d, c in book}:
            net = book.get((low, high), 0) - book.get((high, low), 0)  # rule 3
            if net > 0:
                payments.append(Payment(low, high, net))
            elif net < 0:
                payments.append(Payment(high, low, -net))
        payments.sort(key=lambda p: (rank[p.from_member], rank[p.to_member]))  # rule 4
        result[currency] = payments  # rule 5: present even when empty
    return result


@st.composite
def expense_strategy(draw: st.DrawFn, currencies: tuple[str, ...] = CURRENCIES) -> Expense:
    payer = draw(st.sampled_from(MEMBERS))
    currency = draw(st.sampled_from(currencies))
    keys = draw(st.lists(st.sampled_from(MEMBERS), min_size=1, max_size=5, unique=True))
    amounts = st.one_of(st.just(0), st.integers(-3000, 10000), st.sampled_from([500, 1000]))
    shares = {key: draw(amounts) for key in keys}
    return Expense(payer, currency, sum(shares.values()), shares)


@st.composite
def settlement_strategy(draw: st.DrawFn, currencies: tuple[str, ...] = CURRENCIES) -> Settlement:
    pair = draw(st.lists(st.sampled_from(MEMBERS), min_size=2, max_size=2, unique=True))
    amount = draw(st.one_of(st.integers(1, 10000), st.sampled_from([500, 1000])))
    return Settlement(pair[0], pair[1], amount, draw(st.sampled_from(currencies)))


EXPENSES = st.lists(expense_strategy(), max_size=6)
SETTLEMENTS = st.lists(settlement_strategy(), max_size=4)
USD_EXPENSES = st.lists(expense_strategy(("USD",)), max_size=6)
USD_SETTLEMENTS = st.lists(settlement_strategy(("USD",)), max_size=4)

# --------------------------------------------------------------------------------------------
# Goldens (the contract's "Goldens" line)
# --------------------------------------------------------------------------------------------


def test_golden_a_paid_9000_for_three() -> None:
    # Rule 1: B and C each owe A their 3000 share; A's own share is no debt.
    # Rule 4: ranks A=0, B=1, C=2 -> (1, 0) then (2, 0).
    expenses = golden_expenses()[:1]
    assert pairwise_debts(expenses) == {"USD": [Payment("B", "A", 3000), Payment("C", "A", 3000)]}


def test_golden_add_b_paid_3000_for_a_and_b() -> None:
    # B owes A 3000 (first expense), A owes B 1500 (second) -> rule 3 nets to P(B, A, 1500).
    # C still owes A 3000.
    assert pairwise_debts(golden_expenses()) == {
        "USD": [Payment("B", "A", 1500), Payment("C", "A", 3000)]
    }


def test_golden_add_settlement_c_pays_a_3000() -> None:
    # Rule 2: C pays A 3000 is a 3000 debt from A back to C; C owed A 3000 -> nets to 0 and the
    # pair disappears (rule 3). P(B, A, 1500) stays.
    settlements = [Settlement("C", "A", 3000, "USD")]
    assert pairwise_debts(golden_expenses(), settlements) == {"USD": [Payment("B", "A", 1500)]}


def test_golden_instead_b_pays_a_2000() -> None:
    # B owed A 1500; B pays A 2000 -> 500 excess, so A now owes B 500 (rule 2).
    # Rule 4: P(A, B) is (0, 1), P(C, A) is (2, 0).
    settlements = [Settlement("B", "A", 2000, "USD")]
    assert pairwise_debts(golden_expenses(), settlements) == {
        "USD": [Payment("A", "B", 500), Payment("C", "A", 3000)]
    }


def test_golden_refund() -> None:
    # Standalone: A's total -3000, shares A -1500, B -1500. Rule 1: B's negative share means the
    # payer A owes B 1500; A's own share is no debt. (Added to the running golden instead it
    # would give P(B, A, 1500) and P(C, A, 1500), not the contract's [A->B 1500].)
    expenses = [Expense("A", "USD", -3000, {"A": -1500, "B": -1500})]
    assert pairwise_debts(expenses) == {"USD": [Payment("A", "B", 1500)]}


def test_golden_usd_and_eur_are_two_lists() -> None:
    # Per currency, never netted across: USD B and C owe A 3000; EUR A owes B 2000. Netting
    # across currencies would wrongly cut B's USD debt.
    expenses = [
        Expense("A", "USD", 9000, {"A": 3000, "B": 3000, "C": 3000}),
        Expense("B", "EUR", 4000, {"A": 2000, "B": 2000}),
    ]
    assert pairwise_debts(expenses) == {
        "USD": [Payment("B", "A", 3000), Payment("C", "A", 3000)],
        "EUR": [Payment("A", "B", 2000)],
    }


# --------------------------------------------------------------------------------------------
# Per currency: upper-cased, never netted across currencies
# --------------------------------------------------------------------------------------------


def test_per_currency_lower_case_codes_merge_with_upper_case() -> None:
    # "usd", "USD" and "Usd" are one currency. B owes A 1000; A owes B 300; B pays A 200 is a
    # debt of 200 from A to B. Net: B owes A 1000 - 300 - 200 = 500. Only the "USD" key.
    expenses = [
        Expense("A", "usd", 2000, {"A": 1000, "B": 1000}),
        Expense("B", "USD", 600, {"A": 300, "B": 300}),
    ]
    settlements = [Settlement("B", "A", 200, "Usd")]
    assert pairwise_debts(expenses, settlements) == {"USD": [Payment("B", "A", 500)]}


def test_per_currency_settlement_only_in_lower_case() -> None:
    # A settlement alone in "eur": B pays A 700 -> A owes B 700, keyed "EUR".
    assert pairwise_debts([], [Settlement("B", "A", 700, "eur")]) == {
        "EUR": [Payment("A", "B", 700)]
    }


def test_per_currency_settlement_does_not_pay_another_currency() -> None:
    # B owes A 3000 USD. B pays A 3000 in EUR: the EUR settlement is a debt from A back to B in
    # EUR (rule 2) and leaves the USD debt alone.
    expenses = [Expense("A", "USD", 6000, {"A": 3000, "B": 3000})]
    settlements = [Settlement("B", "A", 3000, "EUR")]
    assert pairwise_debts(expenses, settlements) == {
        "USD": [Payment("B", "A", 3000)],
        "EUR": [Payment("A", "B", 3000)],
    }


# --------------------------------------------------------------------------------------------
# Rule 1: expenses
# --------------------------------------------------------------------------------------------


def test_rule1_payer_only_expense_creates_no_debt() -> None:
    """Rule 1: the payer's own share creates no debt (rule 5: the currency still shows, [])."""
    assert pairwise_debts([Expense("A", "USD", 5000, {"A": 5000})]) == {"USD": []}
    assert pairwise_debts([Expense("A", "USD", -500, {"A": -500})]) == {"USD": []}


def test_rule1_payer_need_not_have_a_share() -> None:
    """Rule 1: every non-payer with a nonzero share owes the payer exactly that share."""
    expenses = [Expense("A", "USD", 2000, {"B": 1200, "C": 800})]
    assert pairwise_debts(expenses) == {"USD": [Payment("B", "A", 1200), Payment("C", "A", 800)]}


def test_rule1_zero_share_creates_no_debt() -> None:
    """Rule 1: only a nonzero share makes a debt; no 0-amount payment for C."""
    expenses = [Expense("A", "USD", 2000, {"A": 1000, "B": 1000, "C": 0})]
    assert pairwise_debts(expenses) == {"USD": [Payment("B", "A", 1000)]}


def test_rule1_refund_reverses_against_earlier_debts() -> None:
    """Rule 1: a negative share means the payer owes that member |share|."""
    # First expense: B and C owe A 3000 each. Refund (A's total -3000, B -1500, C -1500): A owes
    # B 1500 and C 1500. Rule 3 nets: B owes A 1500, C owes A 1500.
    expenses = [
        *golden_expenses()[:1],
        Expense("A", "USD", -3000, {"B": -1500, "C": -1500}),
    ]
    assert pairwise_debts(expenses) == {"USD": [Payment("B", "A", 1500), Payment("C", "A", 1500)]}


def test_rule1_mixed_signs_are_not_simplified_across_members() -> None:
    """Rule 1 with mixed signs: B owes A, A owes C; B never pays C directly (rule 3 is per pair)."""
    # Total 500 = 500 + 1000 - 1000. Ranks A=0, B=1, C=2: P(A, C) is (0, 2), P(B, A) is (1, 0).
    expenses = [Expense("A", "USD", 500, {"A": 500, "B": 1000, "C": -1000})]
    assert pairwise_debts(expenses) == {"USD": [Payment("A", "C", 1000), Payment("B", "A", 1000)]}


@pytest.mark.parametrize(
    ("total", "shares"),
    [
        (9000, {"A": 3000, "B": 3000}),  # 6000 != 9000
        (1, {"A": 0}),  # 0 != 1
        (-100, {"A": -50, "B": -49}),  # -99 != -100
        (1000, {"A": 500, "B": 501}),  # 1001 != 1000
    ],
)
def test_rule1_shares_must_sum_to_total(total: int, shares: dict[str, int]) -> None:
    """Rule 1: shares that don't sum to the total raise ValueError when the function is called."""
    with pytest.raises(ValueError):
        pairwise_debts([*golden_expenses(), Expense("A", "USD", total, shares)])


# --------------------------------------------------------------------------------------------
# Rule 2: settlements
# --------------------------------------------------------------------------------------------


def test_rule2_partial_settlement_pays_down() -> None:
    """Rule 2: B pays A 1000 against B's 3000 debt -> B still owes 2000."""
    expenses = [Expense("A", "USD", 6000, {"A": 3000, "B": 3000})]
    settlements = [Settlement("B", "A", 1000, "USD")]
    assert pairwise_debts(expenses, settlements) == {"USD": [Payment("B", "A", 2000)]}


def test_rule2_overpaying_settlement_flips_the_debt() -> None:
    """Rule 2: B owed A 2000 and pays 5000 -> the 3000 excess means A now owes B."""
    expenses = [Expense("A", "USD", 2000, {"B": 2000})]
    settlements = [Settlement("B", "A", 5000, "USD")]
    assert pairwise_debts(expenses, settlements) == {"USD": [Payment("A", "B", 3000)]}


def test_rule2_settlement_with_no_expenses() -> None:
    """Rule 2: A pays B 1000 with nothing owed -> B owes A 1000."""
    assert pairwise_debts([], [Settlement("A", "B", 1000, "USD")]) == {
        "USD": [Payment("B", "A", 1000)]
    }


def test_rule2_settlement_only_touches_its_own_pair() -> None:
    """Rule 2: B paying A doesn't reduce what C owes A (no netting through A)."""
    # B and C owe A 3000 each; B pays A 6000 -> A owes B 3000; C still owes A 3000.
    # Ranks A=0, B=1, C=2: P(A, B) is (0, 1), P(C, A) is (2, 0).
    settlements = [Settlement("B", "A", 6000, "USD")]
    assert pairwise_debts(golden_expenses()[:1], settlements) == {
        "USD": [Payment("A", "B", 3000), Payment("C", "A", 3000)]
    }


def test_rule2_settlements_add_up() -> None:
    """Rule 2: two settlements both pay down the same debt; the sum of 3000 clears it."""
    expenses = [Expense("A", "USD", 6000, {"A": 3000, "B": 3000})]
    settlements = [Settlement("B", "A", 1000, "USD"), Settlement("B", "A", 2000, "USD")]
    assert pairwise_debts(expenses, settlements) == {"USD": []}


@pytest.mark.parametrize("amount", [0, -1, -3000])
def test_rule2_settlement_amount_must_be_positive(amount: int) -> None:
    """Rule 2: amount_minor <= 0 raises ValueError (built inside the block: either place is OK)."""
    with pytest.raises(ValueError):
        pairwise_debts(golden_expenses(), [Settlement("B", "A", amount, "USD")])


# --------------------------------------------------------------------------------------------
# Rule 3: at most one payment per pair, positive, zero pairs disappear
# --------------------------------------------------------------------------------------------


def test_rule3_same_direction_debts_add_up() -> None:
    """Rule 3: two debts from B to A become one payment of 1000 + 250."""
    expenses = [
        Expense("A", "USD", 1000, {"B": 1000}),
        Expense("A", "USD", 500, {"A": 250, "B": 250}),
    ]
    assert pairwise_debts(expenses) == {"USD": [Payment("B", "A", 1250)]}


def test_rule3_opposite_debts_net_into_one_payment() -> None:
    """Rule 3: B owes A 400, A owes B 1000 -> one payment, A pays B 600."""
    expenses = [
        Expense("A", "USD", 400, {"B": 400}),
        Expense("B", "USD", 1000, {"A": 1000}),
    ]
    assert pairwise_debts(expenses) == {"USD": [Payment("A", "B", 600)]}


def test_rule3_many_debts_between_two_members() -> None:
    """Rule 3: five debts between A and B net into a single payment."""
    # B owes A 700 + 300 + 50 = 1050; A owes B 200 + 900 = 1100 -> A pays B 50.
    expenses = [
        Expense("A", "USD", 700, {"B": 700}),
        Expense("B", "USD", 200, {"A": 200}),
        Expense("A", "USD", 600, {"A": 300, "B": 300}),
        Expense("B", "USD", 900, {"A": 900}),
        Expense("A", "USD", 50, {"B": 50}),
    ]
    assert pairwise_debts(expenses) == {"USD": [Payment("A", "B", 50)]}


def test_rule3_pair_netting_to_zero_disappears() -> None:
    """Rule 3: A and B owe each other 700 -> no payment; C's debt to A is untouched."""
    expenses = [
        Expense("A", "USD", 1400, {"B": 700, "C": 700}),
        Expense("B", "USD", 700, {"A": 700}),
    ]
    assert pairwise_debts(expenses) == {"USD": [Payment("C", "A", 700)]}


def test_rule3_refund_netting_to_zero_disappears() -> None:
    """Rule 3: a full refund of B's share leaves nothing between A and B."""
    expenses = [
        Expense("A", "USD", 3000, {"A": 1500, "B": 1500}),
        Expense("A", "USD", -1500, {"B": -1500}),
    ]
    assert pairwise_debts(expenses) == {"USD": []}


# --------------------------------------------------------------------------------------------
# Rule 4: order
# --------------------------------------------------------------------------------------------


def test_rule4_debtor_rank_comes_first_even_after_its_creditor() -> None:
    """Rule 4: sort by debtor's rank; a debtor that appears after its creditor sorts later."""
    # Ranks B=0, A=1, C=2 (payer B, then A; payer C). A owes B 2000 -> (1, 0); B owes C 2000 ->
    # (0, 2). Pairwise keeps both (no A->C shortcut). Alphabetical order would put A->B first.
    expenses = [
        Expense("B", "USD", 2000, {"A": 2000}),
        Expense("C", "USD", 2000, {"B": 2000}),
    ]
    assert pairwise_debts(expenses) == {"USD": [Payment("B", "C", 2000), Payment("A", "B", 2000)]}


def test_rule4_same_debtor_sorts_by_creditor_rank() -> None:
    """Rule 4: same debtor Y; creditor Z (rank 0) before X (rank 2), not alphabetical."""
    expenses = [
        Expense("Z", "USD", 100, {"Y": 100}),
        Expense("X", "USD", 100, {"Y": 100}),
    ]
    assert pairwise_debts(expenses) == {"USD": [Payment("Y", "Z", 100), Payment("Y", "X", 100)]}


def test_rule4_share_keys_rank_in_mapping_order() -> None:
    """Rule 4: share keys are ranked in mapping order: B before A here."""
    # Ranks C=0, B=1, A=2 -> P(B, C) is (1, 0), P(A, C) is (2, 0).
    expenses = [Expense("C", "USD", 300, {"B": 100, "A": 100, "C": 100})]
    assert pairwise_debts(expenses) == {"USD": [Payment("B", "C", 100), Payment("A", "C", 100)]}


def test_rule4_payer_ranks_before_its_share_keys() -> None:
    """Rule 4: the payer is ranked first, then the share keys."""
    # Expense 1: payer C, shares A, B -> ranks C=0, A=1, B=2; A and B owe C 100 each.
    # Expense 2: payer A, C's share 500 -> C owes A 500; net with A's 100: C owes A 400.
    # P(C, A) is (0, 1), P(B, C) is (2, 0). Ranking share keys before the payer (A=0, B=1, C=2)
    # or alphabetically would put B->C first.
    expenses = [
        Expense("C", "USD", 200, {"A": 100, "B": 100}),
        Expense("A", "USD", 500, {"C": 500}),
    ]
    assert pairwise_debts(expenses) == {"USD": [Payment("C", "A", 400), Payment("B", "C", 100)]}


def test_rule4_zero_share_key_still_takes_a_rank() -> None:
    """Rule 4: ranking scans "the share keys in mapping order", including a zero share."""
    # Expense 1: payer A, keys A, C (share 0), B -> ranks A=0, C=1, B=2; B owes A 500.
    # Expense 2: payer B, keys B, C -> C owes B 500.
    # P(C, B) is (1, 2), P(B, A) is (2, 0). Skipping C's zero key would rank B=1, C=2 instead
    # and put B->A first.
    expenses = [
        Expense("A", "USD", 1000, {"A": 500, "C": 0, "B": 500}),
        Expense("B", "USD", 1000, {"B": 500, "C": 500}),
    ]
    assert pairwise_debts(expenses) == {"USD": [Payment("C", "B", 500), Payment("B", "A", 500)]}


def test_rule4_settlement_members_rank_after_expense_members() -> None:
    """Rule 4: expenses are scanned before settlements, whatever the names."""
    # Expense: payer Z, keys Z, Y -> ranks Z=0, Y=1; Y owes Z 500.
    # Settlement A pays Y 200 -> Y owes A 200; A is new -> rank 2.
    # P(Y, Z) is (1, 0), P(Y, A) is (1, 2). Alphabetical creditor order would put Y->A first.
    expenses = [Expense("Z", "USD", 1000, {"Z": 500, "Y": 500})]
    settlements = [Settlement("A", "Y", 200, "USD")]
    assert pairwise_debts(expenses, settlements) == {
        "USD": [Payment("Y", "Z", 500), Payment("Y", "A", 200)]
    }


def test_rule4_settlement_from_ranks_before_to() -> None:
    """Rule 4: within a settlement, `from` is ranked before `to`."""
    # Z pays Y 700 -> Y owes Z 700; Y pays X 300 -> X owes Y 300. Ranks Z=0, Y=1, X=2.
    # P(Y, Z) is (1, 0), P(X, Y) is (2, 1).
    settlements = [Settlement("Z", "Y", 700, "USD"), Settlement("Y", "X", 300, "USD")]
    assert pairwise_debts([], settlements) == {
        "USD": [Payment("Y", "Z", 700), Payment("X", "Y", 300)]
    }


def test_rule4_ranks_are_per_currency() -> None:
    """Rule 4 sits under "Per currency": each currency ranks only its own expenses."""
    # EUR comes first in the list: payer C, key B -> B owes C 100.
    # USD: payer A, keys B, C -> USD ranks A=0, B=1, C=2: P(B, A) then P(C, A).
    # A single ranking over all expenses (C=0, B=1, A=2) would put C->A first instead.
    expenses = [
        Expense("C", "EUR", 100, {"B": 100}),
        Expense("A", "USD", 200, {"B": 100, "C": 100}),
    ]
    assert pairwise_debts(expenses) == {
        "EUR": [Payment("B", "C", 100)],
        "USD": [Payment("B", "A", 100), Payment("C", "A", 100)],
    }


# --------------------------------------------------------------------------------------------
# Rule 5: which currencies appear
# --------------------------------------------------------------------------------------------


def test_rule5_nothing_in_nothing_out() -> None:
    """Rule 5: no expenses and no settlements -> no currencies at all."""
    assert pairwise_debts([]) == {}
    assert pairwise_debts([], []) == {}
    assert pairwise_debts([], settlements=()) == {}


def test_rule5_square_currency_is_an_empty_list() -> None:
    """Rule 5: a currency that was used but is square shows as []."""
    expenses = [Expense("A", "USD", 1000, {"B": 1000})]
    settlements = [Settlement("B", "A", 1000, "USD")]
    assert pairwise_debts(expenses, settlements) == {"USD": []}


def test_rule5_square_currency_next_to_an_open_one() -> None:
    """Rule 5: USD square ([]) and JPY open; EUR was never used so it is absent."""
    expenses = [
        Expense("A", "USD", 1000, {"A": 1000}),
        Expense("B", "JPY", 900, {"A": 300, "B": 300, "C": 300}),
    ]
    assert pairwise_debts(expenses) == {
        "USD": [],
        "JPY": [Payment("A", "B", 300), Payment("C", "B", 300)],
    }


# --------------------------------------------------------------------------------------------
# Properties
# --------------------------------------------------------------------------------------------


@SETTINGS
@given(expenses=EXPENSES, settlements=SETTLEMENTS)
def test_property_nets_match_group_net_balances(
    expenses: list[Expense], settlements: list[Settlement]
) -> None:
    """The contract's property: applying result[c] gives group_net_balances(...)[c]."""
    result = pairwise_debts(expenses, settlements)
    nets = group_net_balances(expenses, settlements)
    used = {e.currency.upper() for e in expenses} | {s.currency.upper() for s in settlements}
    assert set(result) == used  # rule 5
    assert set(result) == set(nets)
    for currency, payments in result.items():
        applied = net_balances((p.from_member, p.to_member, p.amount_minor) for p in payments)
        expected = {m: v for m, v in nets[currency].items() if v != 0}
        assert {m: v for m, v in applied.items() if v != 0} == expected


@SETTINGS
@given(expenses=EXPENSES, settlements=SETTLEMENTS)
def test_property_at_most_one_payment_per_pair(
    expenses: list[Expense], settlements: list[Settlement]
) -> None:
    """Rule 3: at most one payment per unordered pair in each currency."""
    for payments in pairwise_debts(expenses, settlements).values():
        pairs = [frozenset((p.from_member, p.to_member)) for p in payments]
        assert len(pairs) == len(set(pairs))


@SETTINGS
@given(expenses=EXPENSES, settlements=SETTLEMENTS)
def test_property_amounts_positive_ints(
    expenses: list[Expense], settlements: list[Settlement]
) -> None:
    """Rule 3: every payment amount is a positive int."""
    for payments in pairwise_debts(expenses, settlements).values():
        for p in payments:
            assert type(p.amount_minor) is int
            assert p.amount_minor > 0


@SETTINGS
@given(expenses=EXPENSES, settlements=SETTLEMENTS)
def test_property_no_self_payments(expenses: list[Expense], settlements: list[Settlement]) -> None:
    """Rule 1 (the payer's own share is no debt) and rule 3 (debtor, creditor): never a self-pay."""
    for payments in pairwise_debts(expenses, settlements).values():
        assert all(p.from_member != p.to_member for p in payments)


@SETTINGS
@given(expenses=EXPENSES, settlements=SETTLEMENTS)
def test_property_deterministic(expenses: list[Expense], settlements: list[Settlement]) -> None:
    """Rule 4: the output, order included, is fixed by the input."""
    first = pairwise_debts(expenses, settlements)
    again = pairwise_debts(list(expenses), tuple(settlements))
    assert first == again  # list equality: same payments in the same order


@SETTINGS
@given(data=st.data(), expenses=EXPENSES, settlements=SETTLEMENTS)
def test_property_settling_a_payment_removes_exactly_it(
    data: st.DataObject, expenses: list[Expense], settlements: list[Settlement]
) -> None:
    """Rules 2 to 5: settling one listed payment removes it and changes nothing else."""
    before = pairwise_debts(expenses, settlements)
    listed = [(currency, p) for currency, ps in before.items() for p in ps]
    assume(len(listed) > 0)
    currency, paid = data.draw(st.sampled_from(listed))
    settle = Settlement(paid.from_member, paid.to_member, paid.amount_minor, currency)
    after = pairwise_debts(expenses, [*settlements, settle])
    # Both members already have a rank, so the rest keeps its order (rule 4); the currency stays
    # even if it is now square (rule 5).
    expected = {c: [p for p in ps if (c, p) != (currency, paid)] for c, ps in before.items()}
    assert after == expected


@SETTINGS
@given(expenses=EXPENSES, settlements=SETTLEMENTS)
def test_property_content_matches_a_model_of_rules_1_to_3(
    expenses: list[Expense], settlements: list[Settlement]
) -> None:
    """Rules 1 to 3 and 5: the same payments as a plain model, per currency (order aside)."""
    got = pairwise_debts(expenses, settlements)
    want = reference_pairwise(expenses, settlements)
    assert {c: by_names(ps) for c, ps in got.items()} == {c: by_names(ps) for c, ps in want.items()}


@SETTINGS
@given(expenses=USD_EXPENSES, settlements=USD_SETTLEMENTS)
def test_property_single_currency_order_follows_rule4(
    expenses: list[Expense], settlements: list[Settlement]
) -> None:
    """Rule 4: with one currency, the exact list (order included) matches the model."""
    assert pairwise_debts(expenses, settlements) == reference_pairwise(expenses, settlements)


@SETTINGS
@given(expenses=EXPENSES, settlements=SETTLEMENTS)
def test_property_currency_case_does_not_matter(
    expenses: list[Expense], settlements: list[Settlement]
) -> None:
    """Per currency, upper-cased: lower- or mixed-case codes give the same result."""
    cases: tuple[Callable[[str], str], ...] = (str.lower, str.title, str.upper)
    mixed_expenses = [
        Expense(e.payer, cases[i % 3](e.currency), e.total_minor, e.shares)
        for i, e in enumerate(expenses)
    ]
    mixed_settlements = [
        Settlement(s.from_member, s.to_member, s.amount_minor, cases[(i + 1) % 3](s.currency))
        for i, s in enumerate(settlements)
    ]
    assert pairwise_debts(mixed_expenses, mixed_settlements) == pairwise_debts(
        expenses, settlements
    )
