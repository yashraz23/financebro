"""Reminder emails (SPEC §4 "optional email", §7.3, §11; DECISIONS D-020).

One digest per run with that run's new notices, to the address the user signed up with (read by
the job through notification_email(); no route accepts a recipient). The subject says only how
many notices there are, and so does the HTML preview text (a hidden preheader, padded so mail
apps that show a preview stop there); the details below may show amounts, as they go to the
user's own inbox. Sent at most once: only a send the provider certainly didn't accept (no
connection, 429 or 5xx) is tried again, and Resend gets an idempotency key.
Render's free tier blocks SMTP ports, so hosted sending is an HTTPS API (Resend); locally it's
SMTP to Mailpit. Off unless configured.
"""

import html
import smtplib
from collections.abc import Sequence
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formataddr
from typing import Literal, Protocol

import httpx

from core.brand import brand
from core.config import get_settings

RESEND_URL = "https://api.resend.com/emails"
# Invisible filler after the preview text, so mail apps don't pull the notices into the preview.
_PREVIEW_PAD = "&zwnj;&nbsp;" * 120

Sent = Literal["ok", "retry", "failed"]  # retry: certainly not accepted, safe to send again


@dataclass(frozen=True)
class Notice:
    title: str
    body: str


@dataclass(frozen=True)
class Email:
    to: str
    subject: str
    text: str
    html: str
    idempotency_key: str = ""


def compose(to: str, notices: Sequence[Notice], idempotency_key: str = "") -> Email:
    count = len(notices)
    subject = f"{count} new notice{'s' if count != 1 else ''} from {brand.name}"
    # The preview line too: no names or amounts (the subject never has them).
    opening = f"You have {count} new notice{'s' if count != 1 else ''}. The details are below."
    settings_url = f"{get_settings().web_origin.rstrip('/')}/more/notifications"
    footer = (
        "You get these because reminder emails are on. Turn them off any time in More, "
        f"Notifications: {settings_url}"
    )
    text = (
        f"{opening}\n\n"
        + "\n\n".join(f"{n.title}\n{n.body}" for n in notices)
        + f"\n\n--\n{footer}\n"
    )
    items = "".join(
        f'<h2 style="font-size:16px;margin:16px 0 4px">{html.escape(n.title)}</h2>'
        f'<p style="margin:0">{html.escape(n.body)}</p>'
        for n in notices
    )
    body = (
        '<span style="display:none;max-height:0;overflow:hidden;opacity:0">'
        f"{html.escape(opening)}{_PREVIEW_PAD}</span>"
        f'<div style="font-family:sans-serif;max-width:560px">'
        f'<p style="margin:0 0 8px">{html.escape(opening)}</p>{items}'
        f'<p style="color:#555;font-size:13px;margin-top:24px">{html.escape(footer)}</p></div>'
    )
    return Email(to, subject, text, body, idempotency_key)


class Sender(Protocol):
    def send(self, email: Email) -> Sent: ...


def _from() -> str:
    s = get_settings()
    return formataddr((brand.name, s.email_from)) if s.email_from else ""


class SmtpSender:
    def send(self, email: Email) -> Sent:
        s = get_settings()
        message = EmailMessage()
        message["From"] = _from() or formataddr((brand.name, "notices@localhost"))
        message["To"] = email.to
        message["Subject"] = email.subject
        message.set_content(email.text)
        message.add_alternative(email.html, subtype="html")
        try:
            smtp = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=10)
        except OSError:
            return "retry"  # never connected
        try:
            with smtp:
                smtp.send_message(message)
        except (OSError, smtplib.SMTPException):
            return "failed"
        return "ok"


class ResendSender:
    def __init__(self, http: httpx.Client | None = None) -> None:
        self._http = http or httpx.Client(trust_env=False)

    def send(self, email: Email) -> Sent:
        s = get_settings()
        if not s.resend_api_key or not s.email_from:
            return "retry"
        headers = {"Authorization": f"Bearer {s.resend_api_key}"}
        if email.idempotency_key:
            headers["Idempotency-Key"] = email.idempotency_key  # Resend drops repeats for 24 h
        try:
            response = self._http.post(
                RESEND_URL,
                headers=headers,
                json={
                    "from": _from(),
                    "to": [email.to],
                    "subject": email.subject,
                    "text": email.text,
                    "html": email.html,
                },
                timeout=15.0,
            )
        except (httpx.ConnectError, httpx.ConnectTimeout):
            return "retry"
        except httpx.HTTPError:
            return "failed"  # e.g. a read timeout: it may have been accepted
        if response.status_code in (200, 201, 202):
            return "ok"
        return "retry" if response.status_code == 429 or response.status_code >= 500 else "failed"


@dataclass
class FakeSender:
    sent: list[Email] = field(default_factory=list)

    def send(self, email: Email) -> Sent:
        self.sent.append(email)
        return "ok"


def email_ready() -> bool:
    """Email can actually go out: SMTP (local Mailpit), or Resend with its key and a sender."""
    s = get_settings()
    if s.email_transport == "smtp":
        return True
    return s.email_transport == "resend" and bool(s.resend_api_key and s.email_from)


def sender_for() -> Sender | None:
    if not email_ready():
        return None
    return SmtpSender() if get_settings().email_transport == "smtp" else ResendSender()
