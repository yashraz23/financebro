"""Notices a signed-in user acts on directly (SPEC §7.3; DECISIONS D-020): saving this device for
push, and a test notice. Runs in the user's own request session (row-level security)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from core.brand import brand
from core.crypto import CryptoUnavailable, DecryptFailed, decrypt, encrypt, keyed_hashes
from core.db import affected
from pipelines.night_watch import text as T
from pipelines.night_watch.push import Pusher, Subscription, endpoint_ok, keys_ok
from services.runway import _zone

TEST_NOTICES_PER_DAY = 3
MAX_DEVICES = 5  # enforced by claim_push_subscription (SP409)


class NoticeError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class DeviceCapReached(NoticeError):
    """5 devices already. The route returns (not raises) this, so the hand-over commits."""

    def __init__(self) -> None:
        super().__init__(
            409, f"Notifications are on for {MAX_DEVICES} devices already. Remove one first."
        )


def endpoint_hashes(endpoint: str) -> list[bytes]:
    """This endpoint hashed under every key, the current one first (survives key rotation)."""
    return keyed_hashes(endpoint, "push-endpoint")


def save_device(
    db: Session, user_id: str, endpoint: str, p256dh: str, auth: str, label: str | None
) -> str:
    """This browser now gets this user's pushes, and nobody else's (a shared phone)."""
    if not endpoint_ok(endpoint) or not keys_ok(p256dh, auth):
        raise NoticeError(422, "That doesn't look like a browser's notification address.")
    try:
        row = db.execute(
            text("select public.claim_push_subscription(:h, :e, :k, :l)"),
            {
                "h": endpoint_hashes(endpoint),
                "e": encrypt(endpoint, f"push_subscriptions.endpoint_enc.{user_id}"),
                "k": encrypt(f"{p256dh} {auth}", f"push_subscriptions.keys_enc.{user_id}"),
                "l": label,
            },
        ).scalar_one_or_none()
    except CryptoUnavailable:
        raise NoticeError(503, "Notifications aren't set up on this server yet.") from None
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == "SP409":
            raise NoticeError(
                409,
                f"Notifications are on for {MAX_DEVICES} devices already. Remove one first.",
            ) from None
        raise
    if row is None:  # at the cap; the browser has still left any other account
        raise DeviceCapReached
    db.execute(text("update public.profiles set notify_push = true"))
    return str(row)


def forget_device(db: Session, endpoint: str) -> int:
    try:
        hashed = endpoint_hashes(endpoint)
    except CryptoUnavailable:
        return 0
    return affected(
        db.execute(
            text("delete from public.push_subscriptions where endpoint_hash = any(:h)"),
            {"h": hashed},
        )
    )


def send_test(db: Session, user_id: str, pusher: Pusher | None) -> dict[str, Any]:
    """A notice now, to every device: ignores quiet hours and the 2-a-day limit, at most 3 a day."""
    tz = db.execute(text("select time_zone from public.profiles")).scalar_one_or_none()
    today = datetime.now(UTC).astimezone(_zone(tz)).date()
    used = db.execute(
        text("select count(*) from public.alerts where type = 'test' and local_date = :d"),
        {"d": today},
    ).scalar_one()
    if used >= TEST_NOTICES_PER_DAY:
        raise NoticeError(429, "That's 3 test notices today. Try again tomorrow.")
    db.execute(text("set local role night_watch"))
    db.execute(
        text(
            "insert into public.alerts (local_date, type, key, severity, title, body, short_text,"
            " short_text_full) values (:d, 'test', :k, 'info', :t, :b, :s, :s)"
        ),
        {
            "d": today,
            "k": f"test:{today.isoformat()}:{used + 1}",
            "t": "Test notice",
            "b": "Notifications are working. Your reminders will look like this.",
            "s": T.SHORT_TEST,
        },
    )
    subs = (
        db.execute(text("select id, endpoint_enc, keys_enc from public.push_subscriptions"))
        .mappings()
        .all()
    )
    sent = 0
    if pusher is not None:
        payload = {"title": brand.name, "body": T.SHORT_TEST, "tag": "night-watch-test"}
        ready: list[Subscription] = []
        for s in subs:
            try:
                endpoint = decrypt(s["endpoint_enc"], f"push_subscriptions.endpoint_enc.{user_id}")
                p256dh, auth = decrypt(
                    s["keys_enc"], f"push_subscriptions.keys_enc.{user_id}"
                ).split(" ", 1)
            except (DecryptFailed, CryptoUnavailable, ValueError):
                db.execute(
                    text("delete from public.push_subscriptions where id = :i"), {"i": s["id"]}
                )
                continue
            ready.append(Subscription(str(s["id"]), endpoint, p256dh, auth))
        # All devices at once, so the request waits at most one send's deadline.
        with ThreadPoolExecutor(max_workers=MAX_DEVICES) as pool:
            results = list(pool.map(lambda sub: pusher.send(sub, payload, "test"), ready))
        for sub, result in zip(ready, results, strict=True):
            if result == "ok":
                sent += 1
            elif result == "gone":
                db.execute(
                    text("delete from public.push_subscriptions where id = :i"), {"i": sub.id}
                )
    return {"devices": len(subs), "pushed": sent}
