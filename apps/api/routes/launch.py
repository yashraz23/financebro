"""Signing up, the public demo, exporting and deleting (SPEC §4, §9, §12 M8; DECISIONS D-025)."""

import json
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from core.auth import Claims, current_user
from core.brand import brand
from core.config import get_settings
from core.db import UserDb, get_engine
from core.demo import is_demo_visitor
from core.ratelimit import RateLimit
from demo.generate import generate, local_today
from services.export import export

router = APIRouter(tags=["account"])
_waitlist_limit = RateLimit(5, 3600)
_waitlist_total = RateLimit(300, 3600)  # everyone together
_export_limit = RateLimit(6, 3600)


# ---- Public: no login (listed in tests/test_isolation_http.py PUBLIC) ---------------------------


@router.get("/signup-status")
def signup_status() -> dict[str, bool]:
    """Whether new accounts are open. The database enforces it too (before_user_created)."""
    with get_engine().begin() as conn:
        is_open = conn.execute(
            text("select public.signup_status(:cap)"),
            {"cap": get_settings().llm_monthly_cap_micro_usd},
        ).scalar_one()
    return {"open": bool(is_open)}


class WaitlistEntry(BaseModel):
    email: str = Field(max_length=254, pattern=r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")


@router.post("/waitlist")
def join_waitlist(body: WaitlistEntry, request: Request) -> dict[str, str]:
    """The same answer whether or not the address is already there."""
    # Cloudflare, in front of Render, overwrites this header; a caller can fake X-Forwarded-For.
    who = request.headers.get("cf-connecting-ip") or (
        request.client.host if request.client else "?"
    )
    if not _waitlist_limit.hit(who) or not _waitlist_total.hit("all"):
        raise HTTPException(429, "Too many tries. Wait an hour and try again.")
    with get_engine().begin() as conn:
        conn.execute(text("select public.join_waitlist(:e)"), {"e": body.email})
    return {"status": "joined"}


# ---- The demo -----------------------------------------------------------------------------------


class DemoChoice(BaseModel):
    persona: Literal["maya", "devon", "rosa", "walt"]


@router.post("/demo", status_code=status.HTTP_201_CREATED)
def start_demo(
    body: DemoChoice, claims: Annotated[Claims, Depends(current_user)], db: UserDb
) -> dict[str, str]:
    """Fill this visitor's empty anonymous account with their own copy of a made-up person."""
    if not is_demo_visitor(claims):
        raise HTTPException(403, "The demo is for visitors without an account.")
    data = generate(body.persona, claims.user_id, local_today(body.persona, datetime.now(UTC)))
    tables = [{"table": name, "rows": rows} for name, rows in data.tables()]
    try:
        db.execute(
            text("select public.load_demo(cast(:p as jsonb), cast(:t as jsonb))"),
            {"p": json.dumps(data.profile, default=str), "t": json.dumps(tables, default=str)},
        )
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == "SP409":
            raise HTTPException(409, "This demo is already set up.") from None
        if getattr(exc.orig, "sqlstate", None) == "SP403":  # swept while its token was still valid
            raise HTTPException(401, "This demo has ended. Start a new one.") from None
        raise
    return {"persona": body.persona}


# ---- Your data ----------------------------------------------------------------------------------


@router.get("/me/export")
def export_my_data(claims: Annotated[Claims, Depends(current_user)], db: UserDb) -> Response:
    if not _export_limit.hit(str(claims.user_id)):
        raise HTTPException(429, "That's a lot of exports. Try again in an hour.")
    body = json.dumps(export(db, claims.email), ensure_ascii=False, indent=1)
    name = f"{brand.short_name.lower()}-data-{datetime.now(UTC):%Y-%m-%d}.json"
    return Response(
        body,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


class DeleteConfirm(BaseModel):
    confirm: Literal["delete everything"]


@router.post("/me/delete")
def delete_everything(body: DeleteConfirm, db: UserDb) -> dict[str, str]:
    """The login and every row that is only theirs. Shared expenses stay with the group."""
    del body  # its one allowed value is the confirmation
    db.execute(text("select public.delete_my_account()"))
    return {"status": "deleted"}
