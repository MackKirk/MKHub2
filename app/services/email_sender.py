"""Plain SMTP delivery for system emails (uses the same SMTP_* settings as the rest of the app)."""
from __future__ import annotations

import re
import smtplib
from email.message import EmailMessage
from typing import Optional

import structlog

from ..config import settings

logger = structlog.get_logger()

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def is_deliverable_email(address: Optional[str]) -> bool:
    return bool(address) and bool(_EMAIL_RE.match(str(address).strip()))


def send_system_email(
    *,
    to_email: str,
    subject: str,
    text_body: str,
    html_body: Optional[str] = None,
    log_label: str = "system email",
) -> bool:
    """Send one email. Returns False (never raises) when disabled, unconfigured or failing."""
    if not settings.enable_email:
        logger.info("email_skipped_disabled", label=log_label)
        return False
    if not settings.smtp_host or not settings.mail_from:
        logger.warning("email_skipped_smtp_not_configured", label=log_label)
        return False
    to_email = (to_email or "").strip()
    if not is_deliverable_email(to_email):
        logger.info("email_skipped_no_recipient", label=log_label)
        return False

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.mail_from
    msg["To"] = to_email
    msg.set_content(text_body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")

    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as s:
            if settings.smtp_tls:
                s.starttls()
            if settings.smtp_username and settings.smtp_password:
                s.login(settings.smtp_username, settings.smtp_password)
            s.send_message(msg)
        return True
    except Exception:
        logger.exception("email_send_failed", label=log_label)
        return False
