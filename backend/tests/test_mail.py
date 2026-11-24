"""Mailers: SMTP against the Compose Mailpit (skipped when it is down) and the in-memory one."""

import os
import socket
import uuid
from urllib.parse import urlparse

import httpx
import pytest
from pydantic import SecretStr

from app.config import get_settings
from app.mail import SMTP_TIMEOUT_SECONDS, MemoryMailer, SentMail, SmtpMailer

# The Mailpit web API; the test runner maps localhost to the Compose service name.
MAILPIT_URL = os.environ.get("BINA_MAILPIT_URL", "http://localhost:8025")


def _mailpit_up(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


async def test_smtp_mailer_against_mailpit() -> None:
    host = urlparse(MAILPIT_URL).hostname or "localhost"
    if not (_mailpit_up(host, 1025) and _mailpit_up(host, urlparse(MAILPIT_URL).port or 8025)):
        pytest.skip(f"Mailpit not reachable at {host} (docker compose up -d mail)")
    settings = get_settings().model_copy(
        update={"smtp_host": host, "smtp_port": 1025, "smtp_starttls": False}
    )
    mailer = SmtpMailer(settings)
    marker = uuid.uuid4().hex
    subject = f"تذكير: 20.2.1 – {marker}"

    await mailer.send(
        ["owner@tenant.test", "cm@tenant.test"],
        subject,
        f"Plain {marker}",
        f'<html lang="ar" dir="rtl"><body>{marker}</body></html>',
    )

    async with httpx.AsyncClient(base_url=MAILPIT_URL, timeout=5) as client:
        found = (await client.get("/api/v1/search", params={"query": marker})).json()
        assert found["messages_count"] == 1
        (summary,) = found["messages"]
        assert summary["Subject"] == subject
        assert {a["Address"] for a in summary["To"]} == {"owner@tenant.test", "cm@tenant.test"}
        listed = (await client.get("/api/v1/messages")).json()
        assert any(m["ID"] == summary["ID"] for m in listed["messages"])
        message = (await client.get(f"/api/v1/message/{summary['ID']}")).json()
        assert marker in message["Text"] and 'dir="rtl"' in message["HTML"]
        await client.request("DELETE", "/api/v1/messages", json={"IDs": [summary["ID"]]})


def test_smtp_mailer_bounds_each_send_and_hides_the_password() -> None:
    settings = get_settings().model_copy(update={"smtp_password": SecretStr("hunter2-secret")})
    mailer = SmtpMailer(settings)

    assert mailer.timeout == SMTP_TIMEOUT_SECONDS <= 30
    assert "hunter2" not in repr(mailer)


async def test_memory_mailer_keeps_messages_and_refuses_bad_headers() -> None:
    mailer = MemoryMailer()
    await mailer.send(["a@tenant.test"], "Subject", "text", "<p>html</p>")
    assert mailer.sent == [SentMail(["a@tenant.test"], "Subject", "text", "<p>html</p>")]

    with pytest.raises(ValueError):
        await mailer.send([], "Subject", "text", "html")
    with pytest.raises(ValueError):
        await mailer.send(["a@tenant.test"], "Sub\r\nBcc: x@y.z", "text", "html")


def test_which_send_failures_may_have_been_delivered() -> None:
    import aiosmtplib

    from app.mail import may_have_been_delivered

    assert may_have_been_delivered(TimeoutError())
    assert may_have_been_delivered(aiosmtplib.SMTPServerDisconnected("gone"))
    assert may_have_been_delivered(aiosmtplib.SMTPReadTimeoutError("slow"))
    assert not may_have_been_delivered(ConnectionRefusedError())
    assert not may_have_been_delivered(aiosmtplib.SMTPConnectTimeoutError("no connect"))
    assert not may_have_been_delivered(aiosmtplib.SMTPRecipientsRefused([]))
