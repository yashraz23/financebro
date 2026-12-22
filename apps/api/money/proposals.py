"""Apply-once proposals (SPEC §2 rule 3; docs/money-core.md).

An AI agent can only propose; the user confirms; normal code applies the proposal once. This is the
pure model of that rule: applying the same proposal twice changes nothing the second time. The
database version is the same idea (`update proposals set status = 'applied' where id = $1 and
status = 'pending' returning ...` in the same transaction as the writes; DECISIONS D-007).
"""

from dataclasses import dataclass, field
from typing import Literal

from money.ledger import Txn

ProposalKind = Literal["add_transaction"]


@dataclass(frozen=True)
class Proposal:
    id: str
    kind: ProposalKind
    txn: Txn


@dataclass(frozen=True)
class LedgerState:
    transactions: tuple[Txn, ...] = ()
    applied: frozenset[str] = field(default_factory=frozenset)


def apply(state: LedgerState, proposal: Proposal) -> LedgerState:
    """The state with the proposal applied; unchanged if it was applied before."""
    if proposal.id in state.applied:
        return state
    if proposal.kind != "add_transaction":
        raise ValueError(f"unknown proposal kind {proposal.kind!r}")
    return LedgerState(
        transactions=(*state.transactions, proposal.txn),
        applied=state.applied | {proposal.id},
    )
