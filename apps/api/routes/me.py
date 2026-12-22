from datetime import datetime, time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from core.auth import Claims, current_user
from core.db import get_user_db

router = APIRouter(tags=["me"])


class Profile(BaseModel):
    user_id: UUID
    email: str | None
    country: str | None
    home_currency: str | None
    time_zone: str | None
    income_pattern: str | None
    help_first: str | None
    buffer_minor: int
    daily_spend_estimate_minor: int | None
    quiet_hours_start: time | None
    quiet_hours_end: time | None
    notify_push: bool
    notify_email: bool
    age_confirmed_at: datetime | None


class ProfileUpdate(BaseModel):
    """Only the fields sent are changed. The rough-forecast note edits the estimate here."""

    daily_spend_estimate_minor: int | None = Field(default=None, ge=0, le=10**12)
    buffer_minor: int | None = Field(default=None, ge=0, le=10**12)


@router.patch("/me")
def update_me(
    body: ProfileUpdate,
    claims: Annotated[Claims, Depends(current_user)],
    db: Annotated[Session, Depends(get_user_db)],
) -> Profile:
    sent = body.model_dump(exclude_unset=True)
    if "daily_spend_estimate_minor" in sent:
        db.execute(
            text("update public.profiles set daily_spend_estimate_minor = :v"),
            {"v": sent["daily_spend_estimate_minor"]},
        )
    if sent.get("buffer_minor") is not None:
        db.execute(
            text("update public.profiles set buffer_minor = :v"), {"v": sent["buffer_minor"]}
        )
    return read_me(claims, db)


@router.get("/me")
def read_me(
    claims: Annotated[Claims, Depends(current_user)],
    db: Annotated[Session, Depends(get_user_db)],
) -> Profile:
    """The signed-in user's own profile. Row-level security means no one else's can be returned."""
    row = (
        db.execute(
            text(
                "select user_id, country, home_currency, time_zone, income_pattern, help_first,"
                " buffer_minor, daily_spend_estimate_minor, quiet_hours_start, quiet_hours_end,"
                " notify_push, notify_email,"
                " age_confirmed_at from public.profiles"
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No profile yet.")
    return Profile(email=claims.email, **row)
