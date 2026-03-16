from __future__ import annotations

import asyncio
import os
import smtplib
import logging
from email.message import EmailMessage
from typing import Any, Dict, Optional


logger = logging.getLogger("omniloop-email")


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def is_email_configured() -> bool:
    host = _env("OMNILOOP_SMTP_HOST")
    user = _env("OMNILOOP_SMTP_USER")
    pw = _env("OMNILOOP_SMTP_PASS")
    to = _env("OMNILOOP_ADMIN_EMAIL")
    return bool(host and user and pw and to)


async def send_admin_report_email(
    *,
    subject: str,
    body_text: str,
    pdf_bytes: bytes,
    filename: str,
    admin_email: Optional[str] = None,
) -> Dict[str, Any]:
    host = _env("OMNILOOP_SMTP_HOST", "smtp.gmail.com")
    port = int(_env("OMNILOOP_SMTP_PORT", "587") or "587")
    user = _env("OMNILOOP_SMTP_USER")
    pw = _env("OMNILOOP_SMTP_PASS")
    sender = _env("OMNILOOP_SMTP_FROM", user)
    to = (admin_email or _env("OMNILOOP_ADMIN_EMAIL") or "fancybeardarmies@gmail.com").strip()

    if not (host and port and user and pw and to and sender):
        return {
            "ok": False,
            "error": "smtp_not_configured",
            "host": host,
            "port": port,
            "user": user,
            "from": sender,
            "to": to,
        }

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = to
    msg.set_content(body_text)
    msg.add_attachment(pdf_bytes, maintype="application", subtype="pdf", filename=filename)

    def _send_sync() -> None:
        with smtplib.SMTP(host, port, timeout=20) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            smtp.login(user, pw)
            smtp.send_message(msg)

    try:
        await asyncio.to_thread(_send_sync)
        return {"ok": True, "error": "", "host": host, "port": port, "user": user, "from": sender, "to": to}
    except Exception as e:
        # Important: surface the reason to the API caller (UI) for debugging.
        err = (str(e) or repr(e))[:500]
        logger.warning("SMTP send failed (%s:%s user=%s to=%s): %s", host, port, user, to, err)
        return {"ok": False, "error": err, "host": host, "port": port, "user": user, "from": sender, "to": to}

