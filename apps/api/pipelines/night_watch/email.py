"""Reminder emails (SPEC §4 "optional email", §7.3, §11; DECISIONS D-020).

One digest per run with that run's new notices, to the address the user signed up with (read by
the job through notification_email(); no route accepts a recipient). The subject is fixed text
with no names or amounts (inbox previews and lock screens); the body may show amounts, as it
goes to the user's own inbox. Render's free tier blocks SMTP ports, so hosted sending is an HTTPS
API (Resend); locally it's SMTP to Mailpit. Off unless configured.
"""

import html
import smtplib
from collections.abc import Sequence
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formataddr
from typing import Protocol

import httpx

from core.brand import brand
from core.config import get_settings

RESEND_URL = "https://api.resend.com/emails"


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


def compose(to: str, notices: Sequence[Notice]) -> Email:
    count = len(notices)
    subject = f"{count} new notice{'s' if count != 1 else ''} from {brand.name}"
    settings_url = f"{get_settings().web_origin.rstrip('/')}/more/notifications"
    footer = (
        "You get these because reminder emails are on. Turn them off any time in More, "
        f"Notifications: {settings_url}"
    )
    text = "\n\n".join(f"{n.title}\n{n.body}" for n in notices) + f"\n\n--\n{footer}\n"
    items = "".join(
        f'<h2 style="font-size:16px;margin:16px 0 4px">{html.escape(n.title)}</h2>'
        f'<p style="margin:0">{html.escape(n.body)}</p>'
        for n in notices
    )
    body = (
        f'<div style="font-family:sans-serif;max-width:560px">{items}'
        f'<p style="color:#555;font-size:13px;margin-top:24px">{html.escape(footer)}</p></div>'
    )
    return Email(to, subject, text, body)


class Sender(Protocol):
    def send(self, email: Email) -> bool: ...


def _from() -> str:
    s = get_settings()
    return formataddr((brand.name, s.email_from)) if s.email_from else ""


class SmtpSender:
    def send(self, email: Email) -> bool:
        s = get_settings()
        message = EmailMessage()
        message["From"] = _from() or formataddr((brand.name, "notices@localhost"))
        message["To"] = email.to
        message["Subject"] = email.subject
        message.set_content(email.text)
        message.add_alternative(email.html, subtype="html")
        try:
            with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=10) as smtp:
                smtp.send_message(message)
        except (OSError, smtplib.SMTPException):
            return False
        return True


class ResendSender:
    def __init__(self, http: httpx.Client | None = None) -> None:
        self._http = http or httpx.Client(trust_env=False)

    def send(self, email: Email) -> bool:
        s = get_settings()
        if not s.resend_api_key or not s.email_from:
            return False
        try:
            response = self._http.post(
                RESEND_URL,
                headers={"Authorization": f"Bearer {s.resend_api_key}"},
                json={
                    "from": _from(),
                    "to": [email.to],
                    "subject": email.subject,
                    "text": email.text,
                    "html": email.html,
                },
                timeout=15.0,
            )
        except httpx.HTTPError:
            return False
        return response.status_code in (200, 201, 202)


@dataclass
class FakeSender:
    sent: list[Email] = field(default_factory=list)

    def send(self, email: Email) -> bool:
        self.sent.append(email)
        return True


def sender_for() -> Sender | None:
    transport = get_settings().email_transport
    if transport == "smtp":
        return SmtpSender()
    if transport == "resend":
        return ResendSender()
    return None
