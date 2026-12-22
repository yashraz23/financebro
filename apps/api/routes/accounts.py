from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from core.db import get_user_db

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
def list_accounts(db: Annotated[Session, Depends(get_user_db)]) -> list[Account]:
    """The caller's own accounts. Row-level security filters out everyone else's."""
    return [Account(**r) for r in db.execute(_LIST).mappings()]


@router.get("/{account_id}")
def read_account(account_id: UUID, db: Annotated[Session, Depends(get_user_db)]) -> Account:
    """Another user's account id returns 404, the same as an id that doesn't exist."""
    row = db.execute(_ONE, {"id": account_id}).mappings().one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Account not found.")
    return Account(**row)
