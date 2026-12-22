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
