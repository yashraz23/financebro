"""Push and email delivery without a network (SPEC §7.3; DECISIONS D-020): a notice goes out at
most once, so only a send that certainly didn't reach the service is tried again."""

import json
import time
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import requests
from pywebpush import WebPushException
from urllib3.exceptions import MaxRetryError, NewConnectionError

from core.config import get_settings
from pipelines.night_watch import email as mail
from pipelines.night_watch import push
from pipelines.night_watch.push import Subscription, WebPusher, endpoint_ok

SUB = Subscription("s1", "https://fcm.googleapis.com/fcm/send/abc", "B" * 87, "A" * 22)


@pytest.fixture
def pusher(monkeypatch: pytest.MonkeyPatch) -> WebPusher:
    monkeypatch.setattr(push, "keys_ok", lambda p, a: True)
    p = object.__new__(WebPusher)  # no VAPID keys needed: webpush itself is stubbed
    p._key, p._subject = "k", "mailto:x@example.test"
    return p


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[pytest.MonkeyPatch]:
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


def _raising(exc: BaseException) -> Any:
    def stub(*args: Any, **kwargs: Any) -> None:
        raise exc

    return stub


def _never_connected() -> MaxRetryError:
    """What requests wraps when the connection was refused or the name didn't resolve."""
    refused = NewConnectionError(None, "refused")  # type: ignore[arg-type]
    return MaxRetryError(None, "/", refused)  # type: ignore[arg-type]


def _status(code: int) -> WebPushException:
    response = requests.Response()
    response.status_code = code
    return WebPushException("push failed", response=response)


def test_backslashes_odd_ports_and_lookalike_hosts_are_refused() -> None:
    bs = chr(92)
    for url in (
        f"https://evil.example{bs}.push.apple.com/x",
        f"https://127.0.0.1{bs}.notify.windows.com/x",
        "https://fcm.googleapis.com:abc/x",
        "https://fcm.googleapis.com:8443/x",
        "https://fcm.googleapis.com./x",
        "https://fcm%2egoogleapis.com/x",
        "https://fcm.googleapis.com /x",
        "https://u@fcm.googleapis.com/x",
        "https://fcm.googleapis.com.evil.example/x",
        "http://fcm.googleapis.com/x",
    ):
        assert not endpoint_ok(url), url
    assert endpoint_ok("https://fcm.googleapis.com:443/fcm/send/abc")
    assert endpoint_ok("https://wns2-par02p.notify.windows.com/w/?token=abc%2Bdef")


@pytest.mark.parametrize(
    ("raised", "result"),
    [
        (requests.ConnectTimeout(), "retry"),
        (requests.ConnectionError(_never_connected()), "retry"),
        (requests.ConnectionError("reset after sending"), "failed"),
        (requests.ReadTimeout(), "failed"),
        (_status(503), "retry"),
        (_status(429), "retry"),
        (_status(410), "gone"),
        (_status(400), "failed"),
    ],
)
def test_only_a_push_that_certainly_failed_is_retried(
    pusher: WebPusher, monkeypatch: pytest.MonkeyPatch, raised: BaseException, result: str
) -> None:
    monkeypatch.setattr(push, "webpush", _raising(raised))
    assert pusher.send(SUB, {"title": "t", "body": "b"}, "nw") == result


def test_a_push_service_that_drips_bytes_can_t_hold_the_job(
    pusher: WebPusher, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(push, "SEND_DEADLINE_SECONDS", 0.2)
    monkeypatch.setattr(push, "webpush", lambda *a, **k: time.sleep(2))
    started = time.monotonic()
    assert pusher.send(SUB, {"title": "t", "body": "b"}, "nw") == "failed"  # may have arrived
    assert time.monotonic() - started < 1


def test_a_long_push_body_is_shortened_not_the_json() -> None:
    data = push._fit({"title": "t", "body": "word " * 400, "tag": "x"})
    assert len(data.encode()) <= 1024 and json.loads(data)["tag"] == "x"


def test_email_opens_without_names_or_amounts(settings: pytest.MonkeyPatch) -> None:
    sent = mail.compose("me@example.test", [mail.Notice("Rent leaves soon", "Rent ($900) ...")])
    assert sent.text.splitlines()[0] == "You have 1 new notice. The details are below."
    assert "$" not in sent.subject and "Rent" not in sent.subject


def test_the_email_switch_needs_a_working_sender(settings: pytest.MonkeyPatch) -> None:
    settings.setenv("EMAIL_TRANSPORT", "resend")
    settings.setenv("RESEND_API_KEY", "")
    settings.setenv("EMAIL_FROM", "")
    get_settings.cache_clear()
    assert not mail.email_ready() and mail.sender_for() is None
    settings.setenv("RESEND_API_KEY", "re_test")
    settings.setenv("EMAIL_FROM", "notices@example.test")
    get_settings.cache_clear()
    assert mail.email_ready() and isinstance(mail.sender_for(), mail.ResendSender)


@pytest.mark.parametrize(
    ("answer", "result"),
    [
        (httpx.ConnectError("refused"), "retry"),
        (httpx.ReadTimeout("slow"), "failed"),
        (500, "retry"),
        (429, "retry"),
        (422, "failed"),
        (200, "ok"),
    ],
)
def test_resend_is_tried_again_only_when_it_surely_didn_t_take_it(
    settings: pytest.MonkeyPatch, answer: Any, result: str
) -> None:
    settings.setenv("RESEND_API_KEY", "re_test")
    settings.setenv("EMAIL_FROM", "notices@example.test")
    get_settings.cache_clear()
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer, json={})

    sender = mail.ResendSender(httpx.Client(transport=httpx.MockTransport(handle)))
    email = mail.compose("me@example.test", [mail.Notice("t", "b")], "nw-abc")
    assert sender.send(email) == result
    assert seen[0].headers["Idempotency-Key"] == "nw-abc"


def test_an_empty_port_is_refused_and_nothing_escapes_the_send(
    pusher: WebPusher, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert not endpoint_ok("https://fcm.googleapis.com:/x")
    monkeypatch.setattr(push, "webpush", _raising(RuntimeError("anything")))
    assert pusher.send(SUB, {"title": "t", "body": "b"}, "nw") == "failed"


def test_email_preview_text_carries_only_the_count(settings: pytest.MonkeyPatch) -> None:
    sent = mail.compose("me@example.test", [mail.Notice("Rent leaves soon", "Rent ($900) ...")])
    preheader = sent.html.split("</span>", 1)[0]
    assert "You have 1 new notice." in preheader
    assert "Rent" not in preheader and "$" not in preheader
