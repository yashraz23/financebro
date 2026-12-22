"""Balances, everyday spending and credit cards (SPEC §6, §7.4; docs/money-core.md).

Amounts are signed minor units: negative = money out. A credit card purchase is spending on the
day it happens; the card payment is a linked pair of transfers (checking out, card in), which is
never spending, so a purchase is never counted twice.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

AccountType = Literal["checking", "savings", "cash", "credit_card", "loan"]
TxnKind = Literal[
    "purchase",
    "refund",
    "income",
    "transfer_in",
    "transfer_out",
    "settlement_in",
    "settlement_out",
    "adjustment",
]
TxnStatus = Literal["posted", "pending"]

CASH_TYPES: frozenset[str] = frozenset({"checking", "cash"})  # the forecast line (SPEC §7.4)
SPEND_ACCOUNT_TYPES: frozenset[str] = frozenset({"checking", "cash", "credit_card"})
SPEND_KINDS: frozenset[str] = frozenset({"purchase", "refund"})


@dataclass(frozen=True)
class Account:
    id: str
    type: AccountType
    currency: str
    statement_balance_minor: int | None = None  # credit cards: closed, unpaid statement
    planned_payment_minor: int | None = None


@dataclass(frozen=True)
class Txn:
    id: str
    account_id: str
    amount_minor: int
    currency: str
    kind: TxnKind
    occurred_at: datetime
    status: TxnStatus = "posted"
    transfer_group_id: str | None = None
    expense_id: str | None = None
    excluded_from_spend: bool = False


@dataclass(frozen=True)
class Snapshot:
    account_id: str
    amount_minor: int
    currency: str
    as_of: datetime


def balance(snapshot: Snapshot, txns: Iterable[Txn]) -> int:
    """Latest snapshot plus the account's posted and pending transactions after it (SPEC §6)."""
    total = snapshot.amount_minor
    for t in txns:
        if t.account_id != snapshot.account_id or t.occurred_at <= snapshot.as_of:
            continue
        if t.currency != snapshot.currency:
            raise ValueError(
                f"transaction {t.id} is in {t.currency} but the account is in {snapshot.currency}"
            )
        total += t.amount_minor
    return total


def is_everyday_spend(txn: Txn, account: Account) -> bool:
    """Purchases and refunds on checking, cash or card accounts, unless marked as a one-off."""
    return (
        txn.kind in SPEND_KINDS
        and account.type in SPEND_ACCOUNT_TYPES
        and not txn.excluded_from_spend
    )


def spend_amount(txn: Txn, my_shares: Mapping[str, int] | None = None) -> int:
    """Positive = spending. For a shared expense only the user's share counts (SPEC §7.4):
    a purchase adds the share, a refund on that expense takes the share back off."""
    if txn.kind in SPEND_KINDS and my_shares and txn.expense_id is not None:
        share = my_shares.get(txn.expense_id)
        if share is not None:
            return abs(share) if txn.kind == "purchase" else -abs(share)
    return -txn.amount_minor


def spending_total(
    txns: Iterable[Txn],
    accounts: Mapping[str, Account],
    my_shares: Mapping[str, int] | None = None,
) -> int:
    """Net everyday spending: purchases minus refunds, card purchases included, transfers not.

    All counted transactions must be in one currency, matching their accounts; convert first
    otherwise (two currencies are never added together, SPEC §2 rule 2).
    """
    total = 0
    currency: str | None = None
    for t in txns:
        account = accounts[t.account_id]
        if not is_everyday_spend(t, account):
            continue
        if t.currency != account.currency:
            raise ValueError(
                f"transaction {t.id} is in {t.currency} but its account is in {account.currency}"
            )
        if currency is None:
            currency = t.currency
        elif t.currency != currency:
            raise ValueError(
                f"spending mixes {currency} and {t.currency}; convert to one currency first"
            )
        total += spend_amount(t, my_shares)
    return total


def card_bill_amount(account: Account, current_balance_minor: int) -> tuple[int, bool]:
    """(amount, is_estimate) for a card's next bill: statement, else planned, else what's owed."""
    if account.type != "credit_card":
        raise ValueError(f"account {account.id} is not a credit card")
    if account.statement_balance_minor is not None:
        return max(0, account.statement_balance_minor), False
    if account.planned_payment_minor is not None:
        return max(0, account.planned_payment_minor), False
    return max(0, -current_balance_minor), True
