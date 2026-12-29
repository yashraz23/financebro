"""Taxes and risk checks (SPEC §7.6, §7.7; DECISIONS D-024)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from core.auth import Claims, current_user
from core.db import UserDb
from pipelines.tax.facts import TAX_PAGE
from services import risk

router = APIRouter(tags=["taxes", "risk"])


@router.get("/taxes")
def taxes(_: Annotated[Claims, Depends(current_user)]) -> dict[str, Any]:
    """Deadlines, a document checklist, forms explained and free help: every claim linked to the
    IRS page it comes from, with its tax year."""
    return TAX_PAGE


@router.get("/risk")
def risk_checks(db: UserDb) -> list[dict[str, str]]:
    return risk.as_dicts(risk.run_checks(db))


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


@router.post("/risk/scam-check")
def scam_check(body: Message, db: UserDb) -> dict[str, Any]:
    """Warning signs in a pasted message. Never says it's safe. The text isn't stored."""
    del db  # signed in, like every route; nothing is read or written
    return risk.scam_check(body.text)
