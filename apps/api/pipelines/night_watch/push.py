"""Web push (SPEC §4 notifications, §7.3; DECISIONS D-020).

A push endpoint is a URL the browser hands us and the server later POSTs to, so it's checked
twice (when saved and before each send): https only, a known push service, no user info, port
443, and keys of the right shape. Sends use a 10 s timeout, no redirects and no proxy settings, a
12-hour lifetime, and a per-day Topic so a newer notice replaces an older one. Only the status
code is ever looked at or logged (exception text contains the endpoint).
"""

import base64
import ipaddress
import json
from dataclasses import dataclass
from typing import Literal, Protocol
from urllib.parse import urlsplit

import requests
from pywebpush import WebPushException, webpush

from core import crypto
from core.config import get_settings

PUSH_HOSTS = ("fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com")
PUSH_SUFFIXES = (".notify.windows.com", ".push.apple.com")
TTL_SECONDS = 12 * 60 * 60
TIMEOUT_SECONDS = 10.0
MAX_ENDPOINT = 2048

Result = Literal["ok", "gone", "retry", "failed"]


@dataclass(frozen=True)
class Subscription:
    id: str
    endpoint: str
    p256dh: str
    auth: str


def _extra_hosts() -> set[str]:
    s = get_settings()
    if s.env not in ("local", "test"):
        return set()
    return {h.strip().lower() for h in s.push_test_hosts.split(",") if h.strip()}


def endpoint_ok(url: str) -> bool:
    if len(url) > MAX_ENDPOINT or not url.isascii():
        return False
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    extra = _extra_hosts()
    if parts.username or parts.password or not host:
        return False
    try:
        ipaddress.ip_address(host)
        return host in extra  # an IP is only ever a local test service
    except ValueError:
        pass
    if host in extra:
        return parts.scheme in ("https", "http")
    if parts.scheme != "https" or parts.port not in (None, 443):
        return False
    return host in PUSH_HOSTS or host.endswith(PUSH_SUFFIXES)


def _b64(value: str) -> bytes | None:
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (ValueError, TypeError):
        return None


def keys_ok(p256dh: str, auth: str) -> bool:
    point, secret = _b64(p256dh), _b64(auth)
    return (
        point is not None
        and len(point) == 65
        and point[0] == 4
        and secret is not None
        and (len(secret) == 16)
    )


class Pusher(Protocol):
    def send(self, sub: Subscription, payload: dict[str, str], topic: str) -> Result: ...


def _session() -> requests.Session:
    session = requests.Session()
    session.max_redirects = 0
    session.trust_env = False  # no proxy variables, no .netrc
    return session


class WebPusher:
    def __init__(self) -> None:
        s = get_settings()
        self._key = s.vapid_private_key
        self._subject = s.vapid_subject

    @staticmethod
    def available() -> bool:
        s = get_settings()
        return bool(s.vapid_private_key and s.vapid_public_key)

    def send(self, sub: Subscription, payload: dict[str, str], topic: str) -> Result:
        if not endpoint_ok(sub.endpoint) or not keys_ok(sub.p256dh, sub.auth):
            return "gone"
        data = json.dumps(payload, ensure_ascii=False)[:1024]
        try:
            webpush(
                {"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}},
                data=data,
                vapid_private_key=self._key,
                vapid_claims={"sub": self._subject},
                timeout=TIMEOUT_SECONDS,
                ttl=TTL_SECONDS,
                headers={"Urgency": "normal", "Topic": topic},
                requests_session=_session(),
            )
        except WebPushException as exc:
            code = exc.response.status_code if exc.response is not None else None
            if code in (404, 410):
                return "gone"
            if code is None or code == 429 or code >= 500:
                return "retry"
            return "failed"
        except (requests.RequestException, ValueError, TypeError):
            return "retry"
        return "ok"


@dataclass
class FakePusher:
    """Records sends instead of making them (tests, local runs without VAPID keys)."""

    result: Result = "ok"
    sent: list[tuple[str, dict[str, str], str]] | None = None

    def send(self, sub: Subscription, payload: dict[str, str], topic: str) -> Result:
        if self.sent is None:
            self.sent = []
        self.sent.append((sub.id, payload, topic))
        return self.result


def pusher_for() -> Pusher | None:
    """The real pusher when VAPID and encryption keys are set; a recorder in local browser tests
    (PUSH_MODE=fake, refused unless the database is local); otherwise none (push is off)."""
    s = get_settings()
    if s.push_mode == "fake" and s.database_is_local:
        return FakePusher()
    return WebPusher() if WebPusher.available() and crypto.available() else None
