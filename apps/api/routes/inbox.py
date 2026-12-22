"""The screenshot Inbox over HTTP (SPEC §7.1). The work is in services/inbox.py.

Images arrive as a raw body (Content-Type image/png, image/jpeg or image/webp), read in chunks
and refused past 10 MB, so nothing is parsed as multipart, no file name is ever seen, and nothing
is spooled to a temporary file on disk.
"""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from core.auth import Claims, current_user
from core.db import UserDb
from pipelines.inbox.image import MAX_BYTES, ImageRejected, clean_image
from pipelines.inbox.interpret import CATEGORIES
from pipelines.inbox.reader import get_reader
from routes.entries import MAX_MINOR, SafeText, SpentDate
from services import inbox as service

router = APIRouter(tags=["inbox"])
IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp"}
Category = Literal[CATEGORIES]  # type: ignore[valid-type]


def _refuse(error: service.InboxError) -> HTTPException:
    return HTTPException(error.status, error.message)


async def _read_body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "That image is over 10 MB.")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BYTES:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "That image is over 10 MB.")
    return bytes(body)


@router.post("/uploads", status_code=status.HTTP_201_CREATED)
async def upload(
    request: Request,
    claims: Annotated[Claims, Depends(current_user)],
    force: bool = False,
) -> dict[str, Any]:
    """Read one screenshot into proposals. `force` reads a screenshot again even if something
    from it was already added (the user asked for it after seeing "Already added")."""
    kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if kind not in IMAGE_TYPES:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Send a PNG, JPEG or WebP image."
        )
    data = await _read_body(request)

    def work() -> dict[str, Any]:
        try:
            image = clean_image(data)
        except ImageRejected as rejected:
            code = 413 if rejected.code == "too_large" else 422
            raise HTTPException(code, str(rejected)) from None
        try:
            return service.upload(claims, image, get_reader(), force)
        except service.InboxError as error:
            raise _refuse(error) from None

    return await run_in_threadpool(work)


@router.get("/inbox")
def get_inbox(db: UserDb) -> dict[str, Any]:
    return service.inbox(db)


@router.get("/uploads/{upload_id}/image")
def get_image(upload_id: UUID, db: UserDb) -> Response:
    try:
        data = service.image(db, upload_id)
    except service.InboxError as error:
        raise _refuse(error) from None
    return Response(
        content=data,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/uploads/{upload_id}/discard")
def discard_upload(upload_id: UUID, db: UserDb) -> dict[str, Any]:
    try:
        return service.discard_upload(db, upload_id)
    except service.InboxError as error:
        raise _refuse(error) from None


class Confirm(BaseModel):
    account_id: UUID
    kind: Literal["purchase", "refund", "transfer_in", "transfer_out"] | None = None
    amount_minor: int | None = Field(default=None, gt=0, le=MAX_MINOR)
    merchant: SafeText | None = Field(default=None, max_length=120)
    category: Category | None = None
    occurred_on: SpentDate | None = None
    replace_hold_id: UUID | None = None


@router.post("/proposals/{proposal_id}/confirm")
def confirm(proposal_id: UUID, body: Confirm, db: UserDb) -> dict[str, Any]:
    edits = service.Edits(
        account_id=body.account_id,
        kind=body.kind,
        amount_minor=body.amount_minor,
        merchant=body.merchant.strip() or None if body.merchant is not None else None,
        category=body.category,
        occurred_on=body.occurred_on,
        replace_hold_id=body.replace_hold_id,
    )
    try:
        return service.confirm(db, proposal_id, edits)
    except service.InboxError as error:
        raise _refuse(error) from None


@router.post("/proposals/{proposal_id}/discard")
def discard(proposal_id: UUID, db: UserDb) -> dict[str, Any]:
    try:
        return service.discard(db, proposal_id)
    except service.InboxError as error:
        raise _refuse(error) from None


class HoldAnswer(BaseModel):
    went_through: bool


@router.post("/holds/{transaction_id}")
def answer_hold(transaction_id: UUID, body: HoldAnswer, db: UserDb) -> dict[str, Any]:
    """ "Did this go through?" for a pending hold older than a week: yes posts it, no removes it."""
    try:
        return service.settle_old_hold(db, transaction_id, body.went_through)
    except service.InboxError as error:
        raise _refuse(error) from None
