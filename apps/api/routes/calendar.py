"""Calendar import and suggested bills (SPEC §7.3; DECISIONS D-022)."""

import threading
import time
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from core.auth import Claims, current_user
from core.config import get_settings
from core.crypto import CryptoUnavailable, encrypt
from core.db import UserDb, user_session
from core.demo import real_account
from core.llm import OpenRouter
from pipelines.calendar import google
from pipelines.calendar.ics import IcsError, read_events
from pipelines.calendar.spotter import OpenRouterSpotter, Spotter
from pipelines.calendar.suggest import suggest, today_for
from routes.entries import BillType, DueDate, Repeat, SafeText
from services import suggestions

router = APIRouter(tags=["calendar"])

MAX_ICS_BYTES = 1_000_000
ICS_MESSAGES = {
    "ics_too_large": "That calendar file is over 1 MB. Export a shorter range.",
    "ics_unreadable": "That doesn't look like a calendar file (.ics).",
    "ics_too_complex": "That calendar file is too complicated to read safely.",
}
FETCH_MESSAGES = {
    "redirect": "Google didn't send the calendar. Copy the secret address again.",
    "not_found": "Google says that address doesn't work. Copy the secret address again.",
    "too_large": "That calendar is over 2 MB, too big to read.",
    "timeout": "Google took too long to answer. Try again in a minute.",
    "unreachable": "Couldn't reach Google Calendar. Try again in a minute.",
    "not_calendar": "Google didn't send a calendar. Copy the secret address again.",
    "reconnect": "Connect your Google calendar again.",
    "ics_too_large": "Your Google calendar is too big to read.",
    "ics_unreadable": "Google sent something that isn't a calendar.",
    "ics_too_complex": "Your Google calendar is too complicated to read safely.",
}


def get_spotter() -> Spotter | None:
    """The model when the strict key is set (D-012); otherwise the word list stands in. Browser
    tests run with READER_MODE=fake, which keeps the Spotter off too (local database only)."""
    s = get_settings()
    if not s.openrouter_api_key_strict or (s.reader_mode == "fake" and s.database_is_local):
        return None
    return OpenRouterSpotter(OpenRouter(s.openrouter_api_key_strict))


UPLOADS_PER_HOUR = 10
_recent: dict[str, list[float]] = {}
_recent_lock = threading.Lock()


def _too_many(user_id: str) -> bool:
    """A few calendar reads an hour per person in this process: each costs seconds of CPU."""
    now = time.monotonic()
    with _recent_lock:
        times = [t for t in _recent.get(user_id, []) if now - t < 3600]
        if len(times) >= UPLOADS_PER_HOUR:
            _recent[user_id] = times
            return True
        _recent[user_id] = [*times, now]
        return False


def _limit(user_id: str) -> None:
    if _too_many(user_id):
        raise HTTPException(429, "That's a lot of calendar imports. Try again in an hour.")


def _spotter_for(db: Any) -> Spotter | None:
    demo = db.execute(text("select is_demo from public.profiles")).scalar_one_or_none()
    return None if demo else get_spotter()


def _home(db: Any) -> str | None:
    value = db.execute(text("select home_currency from public.profiles")).scalar_one_or_none()
    return str(value) if value else None


@router.get("/calendar")
def calendar_status(db: UserDb) -> dict[str, Any]:
    row = (
        db.execute(
            text(
                "select label, created_at, last_fetched_at, last_error_code"
                " from public.calendar_sources where kind = 'google'"
            )
        )
        .mappings()
        .first()
    )
    return {
        "google": None
        if row is None
        else {
            "label": row["label"],
            "connected_at": row["created_at"].isoformat(),
            "last_checked_at": row["last_fetched_at"].isoformat()
            if row["last_fetched_at"]
            else None,
            "problem": FETCH_MESSAGES.get(row["last_error_code"] or ""),
        }
    }


@router.post("/calendar/ics")
async def import_ics(
    request: Request, claims: Annotated[Claims, Depends(current_user)]
) -> dict[str, Any]:
    """An exported .ics file: read once, never kept (only the suggestions it makes are)."""
    _limit(str(claims.user_id))
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_ICS_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, ICS_MESSAGES["ics_too_large"])
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_ICS_BYTES:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, ICS_MESSAGES["ics_too_large"])

    def work() -> dict[str, Any]:
        with user_session(claims) as db:
            try:
                events = read_events(bytes(body), today_for(db), MAX_ICS_BYTES)
            except IcsError as error:
                raise HTTPException(422, ICS_MESSAGES[error.code]) from None
            try:
                outcome = suggest(db, events, None, _spotter_for(db), _home(db))
            except CryptoUnavailable:
                raise HTTPException(
                    503, "Calendar import isn't set up on this server yet."
                ) from None
            return outcome.__dict__

    return await run_in_threadpool(work)


class GoogleLink(BaseModel):
    url: str = Field(min_length=10, max_length=600)


@router.post(
    "/calendar/google", status_code=status.HTTP_201_CREATED, dependencies=[Depends(real_account)]
)
def connect_google(
    body: GoogleLink, claims: Annotated[Claims, Depends(current_user)], db: UserDb
) -> dict[str, Any]:
    """The "Secret address in iCal format": checked, read now, then kept encrypted and read once a
    day by Night Watch. It's never shown again or logged."""
    _limit(str(claims.user_id))
    address = google.parse_address(body.url)
    if address is None:
        raise HTTPException(
            422,
            "That isn't a Google Calendar secret address. In Google Calendar's settings, copy "
            '"Secret address in iCal format" (it ends in basic.ics).',
        )
    fetched = google.fetch(address)
    if fetched.body is None:
        raise HTTPException(422, FETCH_MESSAGES[fetched.error or "unreachable"])
    today = today_for(db)
    try:
        events = read_events(fetched.body, today, google.MAX_BYTES)
    except IcsError as error:
        raise HTTPException(422, ICS_MESSAGES[error.code]) from None
    try:
        sealed = encrypt(address.url, f"calendar_sources.url_enc.{claims.user_id}")
    except CryptoUnavailable:
        raise HTTPException(503, "Calendar import isn't set up on this server yet.") from None
    db.execute(text("delete from public.calendar_sources where kind = 'google'"))
    db.execute(
        text(
            "insert into public.calendar_sources (kind, url_enc, label, last_attempt_on,"
            " last_fetched_at) values ('google', :u, 'Google Calendar', :d, now())"
        ),
        {"u": sealed, "d": today},
    )
    outcome = suggest(db, events, address.calendar_id, _spotter_for(db), _home(db))
    return outcome.__dict__


@router.delete("/calendar/google", status_code=status.HTTP_204_NO_CONTENT)
def disconnect_google(db: UserDb) -> None:
    db.execute(text("delete from public.calendar_sources where kind = 'google'"))


@router.get("/bills/suggestions")
def list_suggestions(db: UserDb) -> list[dict[str, Any]]:
    return suggestions.pending(db)


class Confirm(BaseModel):
    name: SafeText | None = Field(default=None, min_length=1, max_length=80)
    amount_minor: int | None = Field(default=None, ge=0, le=10**13)
    due_on: DueDate | None = None
    repeat: Repeat | None = None
    type: BillType | None = None


@router.post("/bills/suggestions/{suggestion_id}/confirm", status_code=status.HTTP_201_CREATED)
def confirm_suggestion(suggestion_id: UUID, body: Confirm, db: UserDb) -> dict[str, Any]:
    try:
        return suggestions.confirm(db, suggestion_id, body.model_dump(exclude_unset=True))
    except suggestions.SuggestionError as error:
        raise HTTPException(error.status, error.message) from None


@router.post("/bills/suggestions/{suggestion_id}/discard")
def discard_suggestion(suggestion_id: UUID, db: UserDb) -> dict[str, Any]:
    try:
        return suggestions.discard(db, suggestion_id)
    except suggestions.SuggestionError as error:
        raise HTTPException(error.status, error.message) from None
