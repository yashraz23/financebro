from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text

from core.db import UserDb
from money.currency import UnknownCurrencyError, minor_unit_exponent
from routes.entries import SafeText

router = APIRouter(prefix="/accounts", tags=["accounts"])


class Account(BaseModel):
    id: UUID
    name: str
    type: Literal["checking", "savings", "cash", "credit_card", "loan"]
    currency: str


_LIST = text(
    "select id, name, type, currency from public.accounts"
    " where archived_at is null order by created_at"
)
_ONE = text("select id, name, type, currency from public.accounts where id = :id")


@router.get("")
def list_accounts(db: UserDb) -> list[Account]:
    """The caller's own accounts. Row-level security filters out everyone else's."""
    return [Account(**r) for r in db.execute(_LIST).mappings()]


@router.get("/{account_id}")
def read_account(account_id: UUID, db: UserDb) -> Account:
    """Another user's account id returns 404, the same as an id that doesn't exist."""
    row = db.execute(_ONE, {"id": account_id}).mappings().one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Account not found.")
    return Account(**row)


class NewAccount(BaseModel):
    name: SafeText = Field(min_length=1, max_length=80)
    type: Literal["checking", "savings", "cash", "credit_card"]
    currency: str = Field(pattern=r"^[A-Za-z]{3}$")

    @field_validator("name")
    @classmethod
    def _named(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("give the account a name")
        return value.strip()

    @field_validator("currency")
    @classmethod
    def _known(cls, value: str) -> str:
        upper = value.upper()
        try:
            minor_unit_exponent(upper)
        except UnknownCurrencyError:
            raise ValueError("unknown currency code") from None
        return upper


@router.post("", status_code=status.HTTP_201_CREATED)
def add_account(body: NewAccount, db: UserDb) -> Account:
    """A new account, e.g. a card for screenshot purchases or a euro account for a trip. Its
    balance starts unknown until the user corrects it."""
    row = (
        db.execute(
            text(
                "insert into public.accounts (name, type, currency) values (:n, :t, :c)"
                " returning id, name, type, currency"
            ),
            {"n": body.name, "t": body.type, "c": body.currency},
        )
        .mappings()
        .one()
    )
    return Account(**row)
