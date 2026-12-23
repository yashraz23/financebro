"""Group balances and debt simplification (SPEC §7.2; docs/money-core.md).

Balances are kept per currency and never netted across currencies. Simplifying matches the
biggest debtor with the biggest creditor until everyone is square. It keeps every net balance the
same and uses at most n - 1 payments; it does not claim to find the fewest possible payments.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Payment:
    from_member: str
    to_member: str
    amount_minor: int


@dataclass(frozen=True)
class Expense:
    payer: str
    currency: str
    total_minor: int
    shares: Mapping[str, int]


@dataclass(frozen=True)
class Settlement:
    from_member: str
    to_member: str
    amount_minor: int
    currency: str


def net_balances(debts: Iterable[tuple[str, str, int]]) -> dict[str, int]:
    """(debtor, creditor, amount) triples -> net per member (negative = owes)."""
    net: dict[str, int] = {}
    for debtor, creditor, amount in debts:
        net[debtor] = net.get(debtor, 0) - amount
        net[creditor] = net.get(creditor, 0) + amount
    return net


def simplify(net: Mapping[str, int]) -> list[Payment]:
    """Payments that settle everyone, biggest debtor to biggest creditor; ties by member order."""
    if sum(net.values()) != 0:
        raise ValueError("net balances must add up to 0")
    order = {member: i for i, member in enumerate(net)}
    remaining = dict(net)
    payments: list[Payment] = []
    while True:
        debtors = [m for m, v in remaining.items() if v < 0]
        creditors = [m for m, v in remaining.items() if v > 0]
        if not debtors:
            break
        debtor = min(debtors, key=lambda m: (remaining[m], order[m]))
        creditor = max(creditors, key=lambda m: (remaining[m], -order[m]))
        amount = min(-remaining[debtor], remaining[creditor])
        payments.append(Payment(debtor, creditor, amount))
        remaining[debtor] += amount
        remaining[creditor] -= amount
    return payments


def group_net_balances(
    expenses: Iterable[Expense], settlements: Iterable[Settlement] = ()
) -> dict[str, dict[str, int]]:
    """Net balance per currency per member. The payer is owed; each member owes their share."""
    result: dict[str, dict[str, int]] = {}
    for e in expenses:
        if sum(e.shares.values()) != e.total_minor:
            raise ValueError(f"shares add up to {sum(e.shares.values())}, not {e.total_minor}")
        book = result.setdefault(e.currency.upper(), {})
        book[e.payer] = book.get(e.payer, 0) + e.total_minor
        for member, share in e.shares.items():
            book[member] = book.get(member, 0) - share
    for s in settlements:
        if s.amount_minor <= 0:
            raise ValueError("a settlement must be a positive amount")
        book = result.setdefault(s.currency.upper(), {})
        book[s.from_member] = book.get(s.from_member, 0) + s.amount_minor
        book[s.to_member] = book.get(s.to_member, 0) - s.amount_minor
    return result


def _book_order(
    expenses: list[Expense], settlements: list[Settlement]
) -> dict[str, dict[str, int]]:
    """Rank of each member by first appearance, separately in each currency."""
    ranks: dict[str, dict[str, int]] = {}
    for e in expenses:
        rank = ranks.setdefault(e.currency.upper(), {})
        for member in (e.payer, *e.shares):
            rank.setdefault(member, len(rank))
    for s in settlements:
        rank = ranks.setdefault(s.currency.upper(), {})
        for member in (s.from_member, s.to_member):
            rank.setdefault(member, len(rank))
    return ranks


def pairwise_debts(
    expenses: Iterable[Expense], settlements: Iterable[Settlement] = ()
) -> dict[str, list[Payment]]:
    """Who owes whom with Simplify debts off: one payment per pair per currency, never netted
    across currencies (docs/money-core.md, "pairwise_debts")."""
    expense_list = list(expenses)
    settlement_list = list(settlements)
    ranks = _book_order(expense_list, settlement_list)
    # owed[currency][(debtor, creditor)] = amount; the pair is netted at the end.
    owed: dict[str, dict[tuple[str, str], int]] = {}
    for e in expense_list:
        if sum(e.shares.values()) != e.total_minor:
            raise ValueError(f"shares add up to {sum(e.shares.values())}, not {e.total_minor}")
        book = owed.setdefault(e.currency.upper(), {})
        for member, share in e.shares.items():
            if member == e.payer or share == 0:
                continue
            if share > 0:
                book[(member, e.payer)] = book.get((member, e.payer), 0) + share
            else:
                book[(e.payer, member)] = book.get((e.payer, member), 0) - share
    for s in settlement_list:
        if s.amount_minor <= 0:
            raise ValueError("a settlement must be a positive amount")
        book = owed.setdefault(s.currency.upper(), {})
        # from paid to: a debt of the amount from `to` back to `from`.
        key = (s.to_member, s.from_member)
        book[key] = book.get(key, 0) + s.amount_minor

    result: dict[str, list[Payment]] = {}
    for currency, book in owed.items():
        rank = ranks[currency]
        pairs: dict[tuple[str, str], int] = {}
        for (debtor, creditor), amount in book.items():
            if debtor == creditor:
                continue
            low, high = sorted((debtor, creditor), key=lambda m: rank[m])
            # Positive = low owes high.
            signed = amount if debtor == low else -amount
            pairs[(low, high)] = pairs.get((low, high), 0) + signed
        payments: list[Payment] = []
        for (low, high), net in pairs.items():
            if net > 0:
                payments.append(Payment(low, high, net))
            elif net < 0:
                payments.append(Payment(high, low, -net))
        payments.sort(key=lambda p: (rank[p.from_member], rank[p.to_member]))
        result[currency] = payments
    return result


def member_effect(expense: Expense, member: str) -> int:
    """+total if the member paid, minus their share: positive = they lent, negative = they owe."""
    paid = expense.total_minor if expense.payer == member else 0
    return paid - expense.shares.get(member, 0)


def totals_by_currency(amounts: Iterable[tuple[str, int]]) -> dict[str, int]:
    """Sum amounts per currency, never across currencies; zeros are kept."""
    totals: dict[str, int] = {}
    for currency, amount in amounts:
        code = currency.upper()
        totals[code] = totals.get(code, 0) + amount
    return totals
