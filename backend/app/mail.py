"""Sending email: the ``Mailer`` protocol, SMTP for real use and an in-memory one for tests.

Callers log ids only: never an address, a subject or a body at info level or above.
"""

import asyncio
from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Protocol

import aiosmtplib

from app.config import Settings

# One SMTP send never waits longer than this (connect, TLS, auth and DATA together).
SMTP_TIMEOUT_SECONDS = 30.0


def may_have_been_delivered(exc: BaseException) -> bool:
    """Whether a failed send may still have reached the recipients.

    A refused connection or a server's refusal means it did not. A timeout or a dropped
    connection after the session started may have come after the server accepted the
    message, so it is treated as possibly delivered.
    """
    if isinstance(exc, aiosmtplib.SMTPConnectError | ConnectionRefusedError):
        return False
    return isinstance(exc, TimeoutError | aiosmtplib.SMTPServerDisconnected)


class Mailer(Protocol):
    async def send(self, to: list[str], subject: str, text: str, html: str) -> None: ...


def build_message(sender: str, to: list[str], subject: str, text: str, html: str) -> EmailMessage:
    """A multipart/alternative message (plain text and HTML, both UTF-8)."""
    message = EmailMessage()
    message["From"] = sender
    message["To"] = ", ".join(to)
    message["Subject"] = subject  # EmailMessage refuses CR/LF in a header value
    message.set_content(text)
    message.add_alternative(html, subtype="html")
    return message


class SmtpMailer:
    """SMTP with an overall timeout of ``SMTP_TIMEOUT_SECONDS``; one connection per send."""

    def __init__(self, settings: Settings) -> None:
        self.host = settings.smtp_host
        self.port = settings.smtp_port
        self.sender = settings.smtp_from
        self.start_tls = settings.smtp_starttls
        self._username = settings.smtp_username
        self._password = settings.smtp_password
        self.timeout = SMTP_TIMEOUT_SECONDS

    def __repr__(self) -> str:
        return f"SmtpMailer(host={self.host!r}, port={self.port!r})"

    async def send(self, to: list[str], subject: str, text: str, html: str) -> None:
        if not to:
            raise ValueError("an email needs at least one recipient")
        password = self._password.get_secret_value()
        # aiosmtplib's timeout is per command; asyncio.timeout bounds the whole send.
        async with asyncio.timeout(self.timeout):
            await aiosmtplib.send(
                build_message(self.sender, to, subject, text, html),
                recipients=to,
                hostname=self.host,
                port=self.port,
                username=self._username or None,
                password=password or None,
                start_tls=self.start_tls,
                use_tls=False,
                timeout=self.timeout,
            )


@dataclass(frozen=True)
class SentMail:
    to: list[str]
    subject: str
    text: str
    html: str


@dataclass
class MemoryMailer:
    """Keeps every message in ``sent``; for tests and local runs without SMTP."""

    sent: list[SentMail] = field(default_factory=list)

    async def send(self, to: list[str], subject: str, text: str, html: str) -> None:
        if not to:
            raise ValueError("an email needs at least one recipient")
        # Build it as SMTP would, so a header that SMTP refuses fails here too.
        build_message("test@bina.test", to, subject, text, html)
        self.sent.append(SentMail(list(to), subject, text, html))
