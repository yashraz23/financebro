"""Splits routes (SPEC §7.2; DECISIONS D-018). Thin: validate, then services/splits.py.

Every route runs as the signed-in user (UserDb), so another group's ids answer 404. 422s never
echo what was sent (main.validation_error), and nothing here logs names or amounts (SPEC §9).
"""

import unicodedata
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import AfterValidator, BaseModel, Field

from core.auth import Claims, current_user
from core.db import UserDb
from core.demo import real_account
from money.currency import UnknownCurrencyError, minor_unit_exponent
from routes.entries import MAX_MINOR, SafeText
from services import splits
from services.splits import ExpenseInput, Participant, SplitsError

router = APIRouter(tags=["splits"])

GroupKind = Literal["roommates", "couple", "family", "trip", "event", "other"]
Method = Literal["equal", "exact", "percent", "shares"]


def _currency(code: str) -> str:
    upper = code.upper()
    try:
        minor_unit_exponent(upper)
    except UnknownCurrencyError:
        raise ValueError("unknown currency code") from None
    return upper


def _expense_date(value: date) -> date:
    """Within the last two years, up to tomorrow (a day of slack for time zones)."""
    today = datetime.now(UTC).date()
    if not today - timedelta(days=731) <= value <= today + timedelta(days=1):
        raise ValueError("pick a date within the last two years, up to today")
    return value


def _repeat_start(value: date) -> date:
    today = datetime.now(UTC).date()
    if not today - timedelta(days=32) <= value <= today + timedelta(days=367):
        raise ValueError("start it within the last month or the next year")
    return value


def _not_blank(value: str) -> str:
    """Names and descriptions are trimmed and must have something visible in them (spaces and
    invisible format characters such as zero-width spaces don't count)."""
    stripped = value.strip()
    if not any(not ch.isspace() and unicodedata.category(ch) != "Cf" for ch in stripped):
        raise ValueError("this can't be blank")
    return stripped


def _blank_to_none(value: str | None) -> str | None:
    return (value or "").strip() or None


Currency = Annotated[str, AfterValidator(_currency)]
ExpenseDate = Annotated[date, AfterValidator(_expense_date)]
RepeatStart = Annotated[date, AfterValidator(_repeat_start)]
Name = Annotated[SafeText, Field(min_length=1, max_length=60), AfterValidator(_not_blank)]
GroupName = Annotated[SafeText, Field(min_length=1, max_length=80), AfterValidator(_not_blank)]
Description = Annotated[SafeText, Field(min_length=1, max_length=120), AfterValidator(_not_blank)]


def _call[T](fn: Callable[[], T]) -> T:
    try:
        return fn()
    except SplitsError as error:
        raise HTTPException(error.status, error.message) from None


# ---- Groups ------------------------------------------------------------------------------------


class NewGroup(BaseModel):
    name: GroupName
    kind: GroupKind = "other"
    my_name: Name
    guests: list[Name] = Field(default_factory=list, max_length=20)  # added in the same go


class GroupChange(BaseModel):
    name: GroupName | None = None
    kind: GroupKind | None = None
    simplify_debts: bool | None = None


@router.get("/groups")
def list_groups(db: UserDb) -> dict[str, Any]:
    return _call(lambda: splits.list_groups(db))


@router.post("/groups", status_code=status.HTTP_201_CREATED)
def create_group(body: NewGroup, db: UserDb) -> dict[str, Any]:
    return _call(lambda: splits.create_group(db, body.name, body.kind, body.my_name, body.guests))


@router.get("/groups/{group_id}")
def get_group(group_id: UUID, db: UserDb) -> dict[str, Any]:
    return _call(lambda: splits.group_detail(db, group_id))


@router.patch("/groups/{group_id}")
def update_group(group_id: UUID, body: GroupChange, db: UserDb) -> dict[str, Any]:
    return _call(
        lambda: splits.update_group(db, group_id, body.name, body.kind, body.simplify_debts)
    )


@router.delete("/groups/{group_id}")
def delete_group(group_id: UUID, db: UserDb) -> dict[str, Any]:
    return _call(lambda: splits.delete_group(db, group_id))


@router.post("/groups/{group_id}/leave")
def leave_group(group_id: UUID, db: UserDb) -> dict[str, Any]:
    return _call(lambda: splits.leave_group(db, group_id))


# ---- Seats and invites -------------------------------------------------------------------------


class NewGuest(BaseModel):
    display_name: Name


class MemberChange(BaseModel):
    display_name: Name | None = None
    role: Literal["owner", "member"] | None = None


class InviteToken(BaseModel):
    token: str = Field(min_length=1, max_length=100)


class Claim(InviteToken):
    age_confirmed: bool = False


@router.post("/groups/{group_id}/members", status_code=status.HTTP_201_CREATED)
def add_guest(group_id: UUID, body: NewGuest, db: UserDb) -> dict[str, Any]:
    return _call(lambda: splits.add_guest(db, group_id, body.display_name))


@router.patch("/groups/{group_id}/members/{member_id}")
def update_member(
    group_id: UUID, member_id: UUID, body: MemberChange, db: UserDb
) -> dict[str, Any]:
    return _call(
        lambda: splits.update_member(db, group_id, member_id, body.display_name, body.role)
    )


@router.delete("/groups/{group_id}/members/{member_id}")
def delete_guest(group_id: UUID, member_id: UUID, db: UserDb) -> dict[str, Any]:
    return _call(lambda: splits.delete_guest(db, group_id, member_id))


@router.post("/groups/{group_id}/members/{member_id}/remove")
def remove_member(group_id: UUID, member_id: UUID, db: UserDb) -> dict[str, Any]:
    return _call(lambda: splits.remove_member(db, group_id, member_id))


@router.post("/groups/{group_id}/members/{member_id}/invite", dependencies=[Depends(real_account)])
def issue_invite(group_id: UUID, member_id: UUID, db: UserDb) -> dict[str, Any]:
    return _call(lambda: splits.issue_invite(db, group_id, member_id))


@router.post("/groups/{group_id}/members/{member_id}/invite/revoke")
def revoke_invite(group_id: UUID, member_id: UUID, db: UserDb) -> dict[str, Any]:
    return _call(lambda: splits.revoke_invite(db, group_id, member_id))


@router.post("/invites/preview", dependencies=[Depends(real_account)])
def preview_invite(body: InviteToken, db: UserDb) -> dict[str, Any]:
    return _call(lambda: splits.preview_invite(db, body.token))


@router.post("/invites/claim", dependencies=[Depends(real_account)])
def claim_invite(body: Claim, db: UserDb) -> dict[str, Any]:
    return _call(lambda: splits.claim_invite(db, body.token, body.age_confirmed))


# ---- Expenses ----------------------------------------------------------------------------------


class ParticipantIn(BaseModel):
    member_id: UUID
    # Exact: minor units. Percent: basis points (25% = 2500). Shares: a whole number of shares.
    value: int | None = Field(default=None, ge=0, le=MAX_MINOR)


class ExpenseIn(BaseModel):
    description: Description
    total_minor: int = Field(
        gt=0, le=MAX_MINOR, description="always positive; refund sets the sign"
    )
    refund: bool = False
    currency: Currency
    payer_member_id: UUID
    split_method: Method = "equal"
    participants: list[ParticipantIn] = Field(min_length=1, max_length=50)
    occurred_on: ExpenseDate

    def to_input(self) -> ExpenseInput:
        return ExpenseInput(
            description=self.description,
            total_minor=self.total_minor,
            refund=self.refund,
            currency=self.currency,
            payer_member_id=self.payer_member_id,
            split_method=self.split_method,
            participants=[Participant(p.member_id, p.value) for p in self.participants],
            occurred_on=self.occurred_on,
        )


class NewExpense(ExpenseIn):
    record_on_account_id: UUID | None = None


@router.post("/groups/{group_id}/expenses", status_code=status.HTTP_201_CREATED)
def add_expense(group_id: UUID, body: NewExpense, db: UserDb) -> dict[str, Any]:
    return _call(
        lambda: splits.create_expense(db, group_id, body.to_input(), body.record_on_account_id)
    )


@router.patch("/expenses/{expense_id}")
def edit_expense(expense_id: UUID, body: ExpenseIn, db: UserDb) -> dict[str, Any]:
    return _call(lambda: splits.edit_expense(db, expense_id, body.to_input()))


@router.delete("/expenses/{expense_id}")
def delete_expense(expense_id: UUID, db: UserDb) -> dict[str, Any]:
    return _call(lambda: splits.delete_expense(db, expense_id))


class Preview(BaseModel):
    total_minor: int = Field(gt=0, le=MAX_MINOR)
    refund: bool = False
    split_method: Method
    values: list[int | None] = Field(min_length=1, max_length=50)


@router.post("/splits/preview")
def split_preview(body: Preview, _: Annotated[Claims, Depends(current_user)]) -> dict[str, Any]:
    """The shares a split would give, in the order sent (the web shows these; it never splits)."""
    total = -body.total_minor if body.refund else body.total_minor
    return _call(lambda: {"shares": splits.preview(total, body.split_method, body.values)})


# ---- Settlements -------------------------------------------------------------------------------


class NewSettlement(BaseModel):
    from_member_id: UUID
    to_member_id: UUID
    amount_minor: int = Field(gt=0, le=MAX_MINOR)
    currency: Currency
    occurred_on: ExpenseDate
    method_note: Annotated[SafeText | None, AfterValidator(_blank_to_none)] = Field(
        default=None, max_length=120
    )


@router.post("/groups/{group_id}/settlements", status_code=status.HTTP_201_CREATED)
def record_settlement(group_id: UUID, body: NewSettlement, db: UserDb) -> dict[str, Any]:
    return _call(
        lambda: splits.record_settlement(
            db,
            group_id,
            body.from_member_id,
            body.to_member_id,
            body.amount_minor,
            body.currency,
            body.occurred_on,
            body.method_note or None,
        )
    )


@router.post("/settlements/{settlement_id}/dispute")
def dispute_settlement(settlement_id: UUID, db: UserDb) -> dict[str, Any]:
    return _call(lambda: splits.dispute_settlement(db, settlement_id))


@router.post("/settlements/{settlement_id}/withdraw-dispute")
def withdraw_dispute(settlement_id: UUID, db: UserDb) -> dict[str, Any]:
    return _call(lambda: splits.withdraw_dispute(db, settlement_id))


@router.delete("/settlements/{settlement_id}")
def delete_settlement(settlement_id: UUID, db: UserDb) -> dict[str, Any]:
    return _call(lambda: splits.delete_settlement(db, settlement_id))


# ---- Repeats -----------------------------------------------------------------------------------


class NewRepeat(ExpenseIn):
    occurred_on: RepeatStart  # the first date, which may be ahead
    freq: Literal["weekly", "biweekly", "monthly"]


@router.post("/groups/{group_id}/repeats", status_code=status.HTTP_201_CREATED)
def add_repeat(group_id: UUID, body: NewRepeat, db: UserDb) -> dict[str, Any]:
    return _call(lambda: splits.create_repeat(db, group_id, body.to_input(), body.freq))


@router.post("/repeats/{repeat_id}/stop")
def stop_repeat(repeat_id: UUID, db: UserDb) -> dict[str, Any]:
    return _call(lambda: splits.stop_repeat(db, repeat_id))
