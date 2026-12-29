"""Notices, notification settings and this device's push (SPEC §4, §7.3; DECISIONS D-020).

Everything runs as the signed-in user. A user reads their own notices and marks them read; the job
writes them. Push endpoints are credentials: saved encrypted, never returned.
"""

from datetime import time
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text

from core.auth import Claims, current_user
from core.config import get_settings
from core.db import UserDb, affected
from core.demo import real_account
from pipelines.night_watch import notices
from pipelines.night_watch.email import email_ready
from pipelines.night_watch.push import pusher_for
from routes.entries import SafeText, TimeZone

router = APIRouter(tags=["notifications"])


def _refuse(error: notices.NoticeError) -> HTTPException:
    return HTTPException(error.status, error.message)


@router.get("/alerts")
def list_alerts(db: UserDb, limit: int = 50, unread: bool = False) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "select id, created_at, local_date, type, severity, status, title, body, read_at,"
            " bill_id, data ->> 'due_on' as due_on from public.alerts"
            " where (:unread = false or read_at is null)"
            " order by created_at desc limit :n"
        ),
        {"unread": unread, "n": max(1, min(limit, 200))},
    ).mappings()
    return [
        {
            **r,
            "id": str(r["id"]),
            "bill_id": str(r["bill_id"]) if r["bill_id"] else None,
            "created_at": r["created_at"].isoformat(),
            "local_date": r["local_date"].isoformat(),
            "read_at": r["read_at"].isoformat() if r["read_at"] else None,
        }
        for r in rows
    ]


@router.post("/alerts/{alert_id}/read")
def mark_read(alert_id: UUID, db: UserDb) -> dict[str, Any]:
    done = affected(
        db.execute(
            text("update public.alerts set read_at = coalesce(read_at, now()) where id = :i"),
            {"i": alert_id},
        )
    )
    if not done:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That notice isn't yours.")
    return {"status": "read"}


@router.post("/alerts/read-all")
def mark_all_read(db: UserDb) -> dict[str, Any]:
    count = affected(
        db.execute(text("update public.alerts set read_at = now() where read_at is null"))
    )
    return {"status": "read", "count": count}


class SettingsChange(BaseModel):
    notify_push: bool | None = None
    notify_email: bool | None = None
    notify_show_amounts: bool | None = None
    quiet_hours_start: time | None = None
    quiet_hours_end: time | None = None
    clear_quiet_hours: bool = False
    time_zone: TimeZone | None = None


@router.get("/notifications/settings")
def get_settings_view(db: UserDb) -> dict[str, Any]:
    s = get_settings()
    prefs = (
        db.execute(
            text(
                "select notify_push, notify_email, notify_show_amounts, quiet_hours_start,"
                " quiet_hours_end, time_zone from public.profiles"
            )
        )
        .mappings()
        .one()
    )
    devices = db.execute(
        text(
            "select id, device_label, created_at, last_ok_at from public.push_subscriptions"
            " order by created_at"
        )
    ).mappings()
    return {
        **{k: (v.isoformat() if isinstance(v, time) else v) for k, v in prefs.items()},
        "push_available": pusher_for() is not None,
        "vapid_public_key": s.vapid_public_key or None,
        "email_available": email_ready(),
        "devices": [
            {
                "id": str(d["id"]),
                "label": d["device_label"],
                "created_at": d["created_at"].isoformat(),
                "last_ok_at": d["last_ok_at"].isoformat() if d["last_ok_at"] else None,
            }
            for d in devices
        ],
    }


@router.patch("/notifications/settings", dependencies=[Depends(real_account)])
def change_settings(body: SettingsChange, db: UserDb) -> dict[str, Any]:
    sent = body.model_dump(exclude_unset=True)
    for column in ("notify_push", "notify_email", "notify_show_amounts", "time_zone"):
        if sent.get(column) is not None:
            db.execute(
                text(f"update public.profiles set {column} = :v"),  # noqa: S608 (fixed names)
                {"v": sent[column]},
            )
    if body.clear_quiet_hours:
        db.execute(
            text("update public.profiles set quiet_hours_start = null, quiet_hours_end = null")
        )
    elif "quiet_hours_start" in sent or "quiet_hours_end" in sent:
        if body.quiet_hours_start is None or body.quiet_hours_end is None:
            raise HTTPException(422, "Give both a start and an end for quiet hours.")
        if body.quiet_hours_start == body.quiet_hours_end:
            raise HTTPException(422, "Quiet hours need different start and end times.")
        db.execute(
            text("update public.profiles set quiet_hours_start = :a, quiet_hours_end = :b"),
            {"a": body.quiet_hours_start, "b": body.quiet_hours_end},
        )
    return get_settings_view(db)


class PushKeys(BaseModel):
    p256dh: str = Field(min_length=1, max_length=200)
    auth: str = Field(min_length=1, max_length=100)


class NewDevice(BaseModel):
    endpoint: str = Field(min_length=1, max_length=2048)
    keys: PushKeys
    device_label: SafeText | None = Field(default=None, max_length=60)


class Device(BaseModel):
    endpoint: str = Field(min_length=1, max_length=2048)


@router.post(
    "/push/subscriptions",
    status_code=status.HTTP_201_CREATED,
    response_model=None,
    dependencies=[Depends(real_account)],
)
def save_device(
    body: NewDevice, claims: Annotated[Claims, Depends(current_user)], db: UserDb
) -> dict[str, Any] | JSONResponse:
    try:
        sub_id = notices.save_device(
            db, str(claims.user_id), body.endpoint, body.keys.p256dh, body.keys.auth,
            body.device_label,
        )  # fmt: skip
    except notices.DeviceCapReached as error:
        # Returned, not raised: the session commits, so the browser still leaves any other
        # account that had it (claim_push_subscription).
        return JSONResponse(status_code=error.status, content={"detail": error.message})
    except notices.NoticeError as error:
        raise _refuse(error) from None
    return {"id": sub_id}


@router.post("/push/subscriptions/forget")
def forget_this_device(body: Device, db: UserDb) -> dict[str, Any]:
    """Signing out, or "Turn off on this device": the browser says which endpoint is its own."""
    return {"removed": notices.forget_device(db, body.endpoint)}


@router.delete("/push/subscriptions/{subscription_id}")
def remove_device(subscription_id: UUID, db: UserDb) -> dict[str, Any]:
    done = affected(
        db.execute(
            text("delete from public.push_subscriptions where id = :i"), {"i": subscription_id}
        )
    )
    if not done:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That device isn't yours.")
    return {"status": "removed"}


@router.post("/notifications/stop-all")
def stop_all(db: UserDb) -> dict[str, Any]:
    """Push and email off, every device forgotten. Notices still appear in the app."""
    db.execute(text("update public.profiles set notify_push = false, notify_email = false"))
    removed = affected(db.execute(text("delete from public.push_subscriptions")))
    return {"status": "stopped", "devices_removed": removed}


@router.post("/notifications/test")
def test_notice(claims: Annotated[Claims, Depends(current_user)], db: UserDb) -> dict[str, Any]:
    try:
        return notices.send_test(db, str(claims.user_id), pusher_for())
    except notices.NoticeError as error:
        raise _refuse(error) from None
