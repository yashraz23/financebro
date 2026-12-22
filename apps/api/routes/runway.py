from datetime import UTC, date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from core.db import get_user_db
from services.runway import build_runway, load_inputs

router = APIRouter(prefix="/runway", tags=["runway"])


@router.get("")
def read_runway(db: Annotated[Session, Depends(get_user_db)]) -> dict[str, Any]:
    """The next 35 days: balance line, status, departures (bills) and arrivals (income)."""
    return build_runway(load_inputs(db, datetime.now(UTC)))


class WhatIf(BaseModel):
    amount_minor: int = Field(gt=0, le=10**12, description="the extra purchase, in minor units")
    date: date


@router.post("/what-if")
def what_if(body: WhatIf, db: Annotated[Session, Depends(get_user_db)]) -> dict[str, Any]:
    """The Runway with one extra purchase ("$400 flight, March 3"): before and after."""
    try:
        return build_runway(
            load_inputs(db, datetime.now(UTC)), extra=(body.amount_minor, body.date)
        )
    except ValueError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Pick a date between tomorrow and 35 days from now.",
        ) from exc
