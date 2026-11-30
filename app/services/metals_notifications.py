"""Durable commit-first outbox email notification service for MK Metals.

Delivery semantics:
- Notification events are persisted in ``metals_notification_outbox`` within the same
  database transaction as the quote/order submission or status change.
- HTTP responses return immediately after commit with an accurate non-blocking state
  (``queued`` or ``skipped``) and never wait on SMTP I/O.
- Delivery is performed asynchronously via FastAPI ``BackgroundTasks`` (fast path) and
  recovered automatically via an in-process periodic worker loop (plus optional CLI
  script ``scripts/process_metals_notifications.py``) after crashes or restarts.
- Concurrent workers are protected via ``SELECT ... FOR UPDATE SKIP LOCKED`` on
  PostgreSQL (and atomic conditional UPDATE on SQLite) plus ``locked_at`` stale-lock
  recovery.
- Retries use bounded exponential backoff (30s, 2m, 10m, 30m) up to ``max_attempts`` (5),
  after which rows enter terminal ``failed`` state to avoid unbounded retry loops.
- Note on SMTP semantics: SMTP cannot guarantee exactly-once delivery (e.g., if a process
  crashes after SMTP DATA acceptance before the database commit marks ``sent``). This
  service provides durable at-least-once delivery with idempotency keys and atomic row
  claiming to minimize duplicates.
"""
from __future__ import annotations

import html
import logging
import os
import re
import smtplib
import socket
import threading
import uuid
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import BackgroundTasks
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.orm import Session, joinedload, sessionmaker

from ..config import settings
from ..db import SessionLocal
from ..models.models import MetalsNotificationOutbox, MetalsWebsiteSubmission
from .metals_website import (
    KIND_ESTIMATE,
    KIND_ORDER,
    STATUS_CANCELLED,
    STATUS_CONFIRMED,
    STATUS_IN_PRODUCTION,
    STATUS_IN_REVIEW,
    STATUS_QUOTED,
    STATUS_READY,
    STATUS_SHIPPED,
)

logger = logging.getLogger(__name__)

OUTBOX_STATUS_PENDING = "pending"
OUTBOX_STATUS_PROCESSING = "processing"
OUTBOX_STATUS_SENT = "sent"
OUTBOX_STATUS_FAILED = "failed"
OUTBOX_STATUS_SKIPPED = "skipped"

TYPE_ESTIMATE_CONFIRMATION = "estimate_confirmation"
TYPE_ORDER_CONFIRMATION = "order_confirmation"
TYPE_STAFF_NEW_SUBMISSION = "staff_new_submission"
TYPE_STATUS_CHANGE = "status_change"

DEFAULT_MAX_ATTEMPTS = 5
BACKOFF_SECONDS: Tuple[int, ...] = (30, 120, 600, 1800)
STALE_LOCK_SECONDS = 300  # 5 minutes

CUSTOMER_NOTIFIABLE_STATUSES = {
    STATUS_IN_REVIEW,
    STATUS_QUOTED,
    STATUS_CONFIRMED,
    STATUS_IN_PRODUCTION,
    STATUS_READY,
    STATUS_SHIPPED,
    STATUS_CANCELLED,
}

_SQLITE_CLAIM_LOCK = threading.Lock()
_EMAIL_SCRUB_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _worker_id() -> str:
    return f"{socket.gethostname()[:60]}:{os.getpid()}"


def is_smtp_configured() -> bool:
    return bool((settings.smtp_host or "").strip() and (settings.mail_from or "").strip())


def parse_staff_notification_emails() -> List[str]:
    raw = (settings.metals_notification_emails or "").strip()
    if not raw:
        return []
    seen: set[str] = set()
    out: List[str] = []
    for part in re.split(r"[,;]+", raw):
        addr = part.strip().lower()
        if addr and "@" in addr and "." in addr.split("@")[-1] and addr not in seen:
            seen.add(addr)
            out.append(addr)
    return out


def _website_base_url() -> str:
    raw = (settings.metals_website_public_url or "").strip().rstrip("/")
    if raw:
        return raw
    return f"{settings.public_base_url.rstrip('/')}/website"


def _hub_base_url() -> str:
    return settings.public_base_url.rstrip("/")


def _scrub_error(exc: Exception) -> str:
    msg = f"{type(exc).__name__}: {exc}"
    msg = _EMAIL_SCRUB_RE.sub("[redacted-email]", msg)
    for secret in (settings.smtp_password, settings.smtp_username):
        if secret and len(secret) >= 3:
            msg = msg.replace(secret, "[redacted]")
    return msg[:500]


def _backoff_delta(attempt_number: int) -> timedelta:
    idx = max(0, min(attempt_number - 1, len(BACKOFF_SECONDS) - 1))
    return timedelta(seconds=BACKOFF_SECONDS[idx])


def _customer_email_enabled(submission: MetalsWebsiteSubmission) -> bool:
    prefs = submission.notification_prefs or {}
    if isinstance(prefs, dict) and prefs.get("email") is False:
        return False
    return bool((submission.contact_email or "").strip())


def _safe_insert_outbox(
    db: Session,
    *,
    submission_id: uuid.UUID,
    notification_type: str,
    idempotency_key: str,
    recipient_scope: str,
    recipient_count: int,
    status: str,
    payload: Optional[Dict[str, Any]] = None,
    last_error: Optional[str] = None,
    now: Optional[datetime] = None,
) -> Optional[MetalsNotificationOutbox]:
    ts = now or utcnow()
    try:
        with db.begin_nested():
            existing = (
                db.query(MetalsNotificationOutbox)
                .filter(MetalsNotificationOutbox.idempotency_key == idempotency_key)
                .first()
            )
            if existing:
                return existing

            row = MetalsNotificationOutbox(
                submission_id=submission_id,
                notification_type=notification_type,
                idempotency_key=idempotency_key,
                recipient_scope=recipient_scope,
                recipient_count=recipient_count,
                status=status,
                attempts=0,
                max_attempts=DEFAULT_MAX_ATTEMPTS,
                next_attempt_at=ts,
                locked_at=None,
                locked_by=None,
                payload=payload or {},
                last_error=last_error,
                created_at=ts,
                updated_at=ts,
            )
            db.add(row)
            db.flush()
            return row
    except IntegrityError:
        existing = (
            db.query(MetalsNotificationOutbox)
            .filter(MetalsNotificationOutbox.idempotency_key == idempotency_key)
            .first()
        )
        if existing:
            return existing
        raise
    except (OperationalError, ProgrammingError):
        logger.warning(
            "metals_notification_outbox table unavailable; skipping outbox enqueue for %s",
            notification_type,
        )
        return None


def enqueue_submission_notifications(
    db: Session,
    submission: MetalsWebsiteSubmission,
) -> str:
    """Persist customer confirmation and staff alert outbox rows in the current DB transaction.

    Returns the accurate non-blocking customer notification state: ``queued`` or ``skipped``.
    Never performs SMTP network I/O and never returns ``sent`` before confirmed delivery.
    """
    now = utcnow()
    smtp_ready = is_smtp_configured()

    # 1. Customer confirmation
    cust_type = TYPE_ESTIMATE_CONFIRMATION if submission.kind == KIND_ESTIMATE else TYPE_ORDER_CONFIRMATION
    cust_enabled = _customer_email_enabled(submission)
    if not cust_enabled:
        cust_status = OUTBOX_STATUS_SKIPPED
        cust_reason = "customer_opted_out"
        cust_count = 0
    elif not smtp_ready:
        cust_status = OUTBOX_STATUS_SKIPPED
        cust_reason = "smtp_not_configured"
        cust_count = 1
    else:
        cust_status = OUTBOX_STATUS_PENDING
        cust_reason = None
        cust_count = 1

    cust_row = _safe_insert_outbox(
        db,
        submission_id=submission.id,
        notification_type=cust_type,
        idempotency_key=f"cust_confirm:{submission.id}",
        recipient_scope="customer",
        recipient_count=cust_count,
        status=cust_status,
        payload={
            "submission_code": submission.submission_code,
            "kind": submission.kind,
            "delivery_method": submission.delivery_method,
            "is_authenticated": submission.metals_user_id is not None,
        },
        last_error=cust_reason,
        now=now,
    )

    # 2. Internal MKHub staff alert
    staff_recipients = parse_staff_notification_emails()
    if not staff_recipients:
        staff_status = OUTBOX_STATUS_SKIPPED
        staff_reason = "staff_recipients_not_configured"
    elif not smtp_ready:
        staff_status = OUTBOX_STATUS_SKIPPED
        staff_reason = "smtp_not_configured"
    else:
        staff_status = OUTBOX_STATUS_PENDING
        staff_reason = None

    _safe_insert_outbox(
        db,
        submission_id=submission.id,
        notification_type=TYPE_STAFF_NEW_SUBMISSION,
        idempotency_key=f"staff_new:{submission.id}",
        recipient_scope="staff",
        recipient_count=len(staff_recipients),
        status=staff_status,
        payload={
            "submission_code": submission.submission_code,
            "kind": submission.kind,
        },
        last_error=staff_reason,
        now=now,
    )

    return "queued" if (cust_row is not None and cust_status == OUTBOX_STATUS_PENDING) else "skipped"


def enqueue_status_change_notification(
    db: Session,
    submission: MetalsWebsiteSubmission,
    old_status: Optional[str],
    new_status: Optional[str],
) -> Optional[MetalsNotificationOutbox]:
    """Persist a customer status-change outbox row in the current DB transaction if eligible."""
    if not new_status or new_status == old_status:
        return None
    if new_status not in CUSTOMER_NOTIFIABLE_STATUSES:
        return None
    if not _customer_email_enabled(submission):
        return None

    now = utcnow()
    status_ts = _ensure_utc(submission.status_updated_at) or now
    idempotency_key = f"status_change:{submission.id}:{new_status}:{status_ts.isoformat()}"

    smtp_ready = is_smtp_configured()
    row_status = OUTBOX_STATUS_PENDING if smtp_ready else OUTBOX_STATUS_SKIPPED
    reason = None if smtp_ready else "smtp_not_configured"

    return _safe_insert_outbox(
        db,
        submission_id=submission.id,
        notification_type=TYPE_STATUS_CHANGE,
        idempotency_key=idempotency_key,
        recipient_scope="customer",
        recipient_count=1,
        status=row_status,
        payload={
            "submission_code": submission.submission_code,
            "kind": submission.kind,
            "old_status": old_status,
            "new_status": new_status,
        },
        last_error=reason,
        now=now,
    )


def _format_date(dt: Optional[datetime]) -> str:
    d = _ensure_utc(dt) or utcnow()
    return d.strftime("%B %d, %Y")


def _status_copy(kind: str, status: str) -> Tuple[str, str]:
    """Return (customer-readable status label, accurate explanatory sentence)."""
    is_order = kind == KIND_ORDER
    if status == STATUS_IN_REVIEW:
        return (
            "In Review",
            "Our MK Metals team is currently reviewing your request and specifications.",
        )
    if status == STATUS_QUOTED:
        return (
            "Quote Prepared",
            "Your estimate request has been reviewed and priced by our team. We will follow up with your quote details directly.",
        )
    if status == STATUS_CONFIRMED:
        return (
            "Order Confirmed" if is_order else "Confirmed",
            "Your order request has been reviewed and confirmed by our team.",
        )
    if status == STATUS_IN_PRODUCTION:
        return (
            "In Production",
            "Your custom metal fabrication is now in production at our shop.",
        )
    if status == STATUS_READY:
        return (
            "Ready for Pickup / Delivery",
            "Your order is ready for pickup or scheduled delivery. Our team will coordinate handoff with you.",
        )
    if status == STATUS_SHIPPED:
        return (
            "Shipped / Completed",
            "Your order has been shipped or completed.",
        )
    if status == STATUS_CANCELLED:
        return (
            "Cancelled",
            "This request has been marked as cancelled. Please contact our team if you have any questions.",
        )
    return (status.replace("_", " ").title(), "Your request status has been updated.")


def _wrap_html(title: str, eyebrow: str, body_html: str) -> str:
    safe_title = html.escape(title, quote=True)
    safe_eyebrow = html.escape(eyebrow, quote=True)
    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>{safe_title}</title></head>
<body style="margin:0;padding:0;background:#f4f5f6;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#111315;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f4f5f6;padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="600" cellspacing="0" cellpadding="0" style="max-width:600px;width:100%;background:#ffffff;border:1px solid #e3e5e8;border-radius:4px;overflow:hidden;">
          <tr>
            <td style="background:#111315;padding:20px 28px;border-bottom:3px solid #d11616;">
              <div style="font-size:11px;letter-spacing:0.14em;text-transform:uppercase;color:#d11616;font-weight:700;">{safe_eyebrow}</div>
              <div style="font-size:20px;font-weight:700;color:#ffffff;margin-top:4px;">{safe_title}</div>
            </td>
          </tr>
          <tr>
            <td style="padding:26px 28px;font-size:14px;line-height:1.6;color:#272b30;">
              {body_html}
            </td>
          </tr>
          <tr>
            <td style="background:#f9fafb;padding:16px 28px;border-top:1px solid #e3e5e8;font-size:12px;color:#6c727a;">
              MK Metals &middot; Custom Metal Flashings &amp; Architectural Sheet Metal
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def _render_email(
    outbox: MetalsNotificationOutbox,
    submission: MetalsWebsiteSubmission,
) -> Tuple[List[str], str, str, str]:
    """Build (recipients, subject, text_body, html_body) for a given outbox record."""
    code = submission.submission_code
    name = (submission.contact_name or "Customer").strip()
    safe_name = html.escape(name, quote=True)
    safe_code = html.escape(code, quote=True)
    submitted_date = _format_date(submission.created_at)
    website_base = _website_base_url()
    portal_url = f"{website_base}/account/submissions/{submission.id}"
    safe_portal_url = html.escape(portal_url, quote=True)

    if outbox.notification_type == TYPE_ESTIMATE_CONFIRMATION:
        recipients = [submission.contact_email.strip()] if submission.contact_email else []
        subject = f"MK Metals — Estimate Request Received [{code}]"
        portal_text = (
            f"\nTrack your request in your Customer Portal:\n{portal_url}\n"
            if submission.metals_user_id is not None
            else f"\nYou can also view our catalog or create an account anytime at {website_base}\n"
        )
        portal_html = (
            f'<p style="margin:18px 0 0;"><a href="{safe_portal_url}" style="display:inline-block;background:#d11616;color:#ffffff;text-decoration:none;padding:10px 18px;border-radius:4px;font-weight:600;">View Request in Portal</a></p>'
            if submission.metals_user_id is not None
            else ""
        )
        text_body = (
            f"Hi {name},\n\n"
            f"Thank you for contacting MK Metals. We have received your estimate request.\n\n"
            f"Reference Number: {code}\n"
            f"Date Submitted: {submitted_date}\n\n"
            f"Our estimating team will review your project details and drawings and follow up with you directly.\n"
            f"{portal_text}\n"
            f"Please keep your reference number ({code}) for your records.\n\n"
            f"— MK Metals Team"
        )
        body_html = (
            f"<p style='margin:0 0 14px;'>Hi {safe_name},</p>"
            f"<p style='margin:0 0 16px;'>Thank you for contacting MK Metals. We have received your estimate request.</p>"
            f"<div style='background:#f9fafb;border:1px solid #e3e5e8;border-radius:4px;padding:14px 16px;margin:0 0 16px;'>"
            f"<div><strong>Reference Number:</strong> <span style='font-family:monospace;'>{safe_code}</span></div>"
            f"<div style='margin-top:4px;'><strong>Date Submitted:</strong> {html.escape(submitted_date, quote=True)}</div>"
            f"</div>"
            f"<p style='margin:0 0 12px;'>Our estimating team will review your project details and follow up with you directly.</p>"
            f"<p style='margin:0;color:#6c727a;font-size:13px;'>Please keep reference <strong>{safe_code}</strong> for your records.</p>"
            f"{portal_html}"
        )
        return recipients, subject, text_body, _wrap_html("Estimate Request Received", "MK Metals", body_html)

    if outbox.notification_type == TYPE_ORDER_CONFIRMATION:
        recipients = [submission.contact_email.strip()] if submission.contact_email else []
        subject = f"MK Metals — Order Request Received [{code}]"
        items = list(submission.items or [])
        delivery_label = "Delivery" if submission.delivery_method == "delivery" else "Shop Pickup"
        item_lines_txt = []
        item_lines_html = []
        for idx, it in enumerate(items[:20], start=1):
            desc = (it.description or "Custom item").strip()
            parts = [desc]
            if it.gauge:
                parts.append(f"Gauge: {it.gauge}")
            if it.colour:
                parts.append(f"Colour: {it.colour}")
            if it.quantity is not None:
                parts.append(f"Qty: {it.quantity}")
            summary = " | ".join(parts)
            item_lines_txt.append(f"  {idx}. {summary}")
            item_lines_html.append(f"<li style='margin:0 0 4px;'>{html.escape(summary, quote=True)}</li>")
        if len(items) > 20:
            extra = len(items) - 20
            item_lines_txt.append(f"  ...and {extra} more item(s)")
            item_lines_html.append(f"<li style='color:#6c727a;'>...and {extra} more item(s)</li>")

        items_txt_block = "\nItems:\n" + "\n".join(item_lines_txt) + "\n" if item_lines_txt else ""
        items_html_block = (
            f"<div style='margin:0 0 16px;'><strong>Requested Items ({len(items)}):</strong>"
            f"<ul style='margin:6px 0 0;padding-left:20px;'>{''.join(item_lines_html)}</ul></div>"
            if item_lines_html
            else ""
        )
        portal_text = (
            f"\nView your order request status in your Customer Portal:\n{portal_url}\n"
            if submission.metals_user_id is not None
            else ""
        )
        portal_html = (
            f'<p style="margin:18px 0 0;"><a href="{safe_portal_url}" style="display:inline-block;background:#d11616;color:#ffffff;text-decoration:none;padding:10px 18px;border-radius:4px;font-weight:600;">View Order Request</a></p>'
            if submission.metals_user_id is not None
            else ""
        )
        text_body = (
            f"Hi {name},\n\n"
            f"We have received your custom order request.\n\n"
            f"Reference Number: {code}\n"
            f"Date Submitted: {submitted_date}\n"
            f"Fulfillment Preference: {delivery_label}\n"
            f"{items_txt_block}\n"
            f"Important: This is a custom fabrication order request awaiting review and confirmation by our team — "
            f"it is not a finalized or paid online purchase.\n"
            f"{portal_text}\n"
            f"— MK Metals Team"
        )
        body_html = (
            f"<p style='margin:0 0 14px;'>Hi {safe_name},</p>"
            f"<p style='margin:0 0 16px;'>We have received your custom order request.</p>"
            f"<div style='background:#f9fafb;border:1px solid #e3e5e8;border-radius:4px;padding:14px 16px;margin:0 0 16px;'>"
            f"<div><strong>Reference Number:</strong> <span style='font-family:monospace;'>{safe_code}</span></div>"
            f"<div style='margin-top:4px;'><strong>Date Submitted:</strong> {html.escape(submitted_date, quote=True)}</div>"
            f"<div style='margin-top:4px;'><strong>Fulfillment Preference:</strong> {html.escape(delivery_label, quote=True)}</div>"
            f"</div>"
            f"{items_html_block}"
            f"<p style='margin:0 0 12px;'><strong>Please note:</strong> This is a custom order request awaiting review and confirmation by our team, not a finalized or paid online purchase.</p>"
            f"{portal_html}"
        )
        return recipients, subject, text_body, _wrap_html("Order Request Received", "MK Metals", body_html)

    if outbox.notification_type == TYPE_STAFF_NEW_SUBMISSION:
        recipients = parse_staff_notification_emails()
        kind_label = "Estimate Request" if submission.kind == KIND_ESTIMATE else "Order Request"
        subject = f"[MK Metals] New {kind_label}: {code}"
        hub_url = f"{_hub_base_url()}/metals/website/{submission.id}"
        safe_hub_url = html.escape(hub_url, quote=True)
        company = (submission.company_name or "").strip() or "—"
        safe_company = html.escape(company, quote=True)
        text_body = (
            f"A new MK Metals website {kind_label.lower()} has been submitted.\n\n"
            f"Type: {kind_label}\n"
            f"Reference: {code}\n"
            f"Contact: {name}\n"
            f"Company: {company}\n"
            f"Submitted: {submitted_date}\n\n"
            f"Open in MKHub (staff login required):\n{hub_url}\n"
        )
        body_html = (
            f"<p style='margin:0 0 14px;'>A new MK Metals website <strong>{html.escape(kind_label.lower(), quote=True)}</strong> has been submitted.</p>"
            f"<div style='background:#f9fafb;border:1px solid #e3e5e8;border-radius:4px;padding:14px 16px;margin:0 0 18px;'>"
            f"<div><strong>Type:</strong> {html.escape(kind_label, quote=True)}</div>"
            f"<div style='margin-top:4px;'><strong>Reference:</strong> <span style='font-family:monospace;'>{safe_code}</span></div>"
            f"<div style='margin-top:4px;'><strong>Contact:</strong> {safe_name}</div>"
            f"<div style='margin-top:4px;'><strong>Company:</strong> {safe_company}</div>"
            f"<div style='margin-top:4px;'><strong>Submitted:</strong> {html.escape(submitted_date, quote=True)}</div>"
            f"</div>"
            f"<p style='margin:0;'><a href='{safe_hub_url}' style='display:inline-block;background:#d11616;color:#ffffff;text-decoration:none;padding:10px 18px;border-radius:4px;font-weight:600;'>Open in MKHub Inbox</a></p>"
            f"<p style='margin:12px 0 0;font-size:12px;color:#6c727a;'>Standard MKHub staff authentication is required to view full details and attachments.</p>"
        )
        return recipients, subject, text_body, _wrap_html(f"New {kind_label}", "MKHub Internal Alert", body_html)

    if outbox.notification_type == TYPE_STATUS_CHANGE:
        recipients = [submission.contact_email.strip()] if submission.contact_email else []
        payload = outbox.payload or {}
        new_status = str(payload.get("new_status") or submission.status)
        status_label, status_detail = _status_copy(submission.kind, new_status)
        kind_word = "Order Request" if submission.kind == KIND_ORDER else "Estimate Request"
        subject = f"MK Metals — {kind_word} Update [{code}]: {status_label}"
        portal_text = (
            f"\nView your request in the MK Metals Customer Portal:\n{portal_url}\n"
            if submission.metals_user_id is not None
            else ""
        )
        portal_html = (
            f'<p style="margin:18px 0 0;"><a href="{safe_portal_url}" style="display:inline-block;background:#d11616;color:#ffffff;text-decoration:none;padding:10px 18px;border-radius:4px;font-weight:600;">View Request Status</a></p>'
            if submission.metals_user_id is not None
            else ""
        )
        text_body = (
            f"Hi {name},\n\n"
            f"Your MK Metals {kind_word.lower()} ({code}) has been updated.\n\n"
            f"Reference Number: {code}\n"
            f"Current Status: {status_label}\n\n"
            f"{status_detail}\n"
            f"{portal_text}\n"
            f"— MK Metals Team"
        )
        body_html = (
            f"<p style='margin:0 0 14px;'>Hi {safe_name},</p>"
            f"<p style='margin:0 0 16px;'>Your MK Metals {html.escape(kind_word.lower(), quote=True)} has an update.</p>"
            f"<div style='background:#f9fafb;border:1px solid #e3e5e8;border-radius:4px;padding:14px 16px;margin:0 0 16px;'>"
            f"<div><strong>Reference Number:</strong> <span style='font-family:monospace;'>{safe_code}</span></div>"
            f"<div style='margin-top:4px;'><strong>Current Status:</strong> {html.escape(status_label, quote=True)}</div>"
            f"</div>"
            f"<p style='margin:0 0 12px;'>{html.escape(status_detail, quote=True)}</p>"
            f"{portal_html}"
        )
        return recipients, subject, text_body, _wrap_html(f"{kind_word} Update", "MK Metals", body_html)

    raise ValueError(f"Unsupported notification_type: {outbox.notification_type}")


def _send_smtp_message(
    *,
    recipients: List[str],
    subject: str,
    text_content: str,
    html_content: str,
) -> None:
    if not is_smtp_configured():
        raise RuntimeError("SMTP is not configured")
    if not recipients:
        raise RuntimeError("No recipients specified")

    msg = MIMEMultipart("alternative")
    msg["From"] = settings.mail_from or ""
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = subject
    msg.attach(MIMEText(text_content, "plain", "utf-8"))
    msg.attach(MIMEText(html_content, "html", "utf-8"))

    with smtplib.SMTP(settings.smtp_host or "", settings.smtp_port, timeout=15) as server:
        if settings.smtp_tls:
            server.starttls()
        if settings.smtp_username and settings.smtp_password:
            server.login(settings.smtp_username, settings.smtp_password)
        server.sendmail(settings.mail_from or "", recipients, msg.as_string())


def reclaim_stale_processing_rows(db: Session, *, now: Optional[datetime] = None) -> int:
    """Reclaim outbox rows stuck in ``processing`` past STALE_LOCK_SECONDS (crash/restart recovery)."""
    ts = now or utcnow()
    cutoff = ts - timedelta(seconds=STALE_LOCK_SECONDS)
    stale_rows = (
        db.query(MetalsNotificationOutbox)
        .filter(
            MetalsNotificationOutbox.status == OUTBOX_STATUS_PROCESSING,
            MetalsNotificationOutbox.locked_at.isnot(None),
            MetalsNotificationOutbox.locked_at < cutoff,
        )
        .all()
    )
    reclaimed = 0
    for row in stale_rows:
        if row.attempts >= row.max_attempts:
            row.status = OUTBOX_STATUS_FAILED
            row.last_error = row.last_error or "max_attempts_exceeded_after_stale_lock"
        else:
            row.status = OUTBOX_STATUS_PENDING
            row.next_attempt_at = ts
            row.last_error = row.last_error or "reclaimed_stale_processing_lock"
        row.locked_at = None
        row.locked_by = None
        row.updated_at = ts
        reclaimed += 1
    if reclaimed:
        db.commit()
    return reclaimed


def _claim_due_outbox_ids(
    db: Session,
    *,
    batch_size: int,
    now: datetime,
    worker_id: str,
) -> List[uuid.UUID]:
    dialect = db.bind.dialect.name if db.bind is not None else ""
    if dialect == "postgresql":
        rows = (
            db.query(MetalsNotificationOutbox)
            .filter(
                MetalsNotificationOutbox.status == OUTBOX_STATUS_PENDING,
                MetalsNotificationOutbox.next_attempt_at <= now,
                MetalsNotificationOutbox.attempts < MetalsNotificationOutbox.max_attempts,
            )
            .order_by(MetalsNotificationOutbox.next_attempt_at.asc(), MetalsNotificationOutbox.created_at.asc())
            .limit(batch_size)
            .with_for_update(skip_locked=True)
            .all()
        )
        claimed: List[uuid.UUID] = []
        for r in rows:
            r.status = OUTBOX_STATUS_PROCESSING
            r.locked_at = now
            r.locked_by = worker_id
            r.updated_at = now
            claimed.append(r.id)
        db.commit()
        return claimed

    # SQLite / other dialects: serialize claim + atomic conditional UPDATE
    with _SQLITE_CLAIM_LOCK:
        candidates = (
            db.query(MetalsNotificationOutbox.id)
            .filter(
                MetalsNotificationOutbox.status == OUTBOX_STATUS_PENDING,
                MetalsNotificationOutbox.next_attempt_at <= now,
                MetalsNotificationOutbox.attempts < MetalsNotificationOutbox.max_attempts,
            )
            .order_by(MetalsNotificationOutbox.next_attempt_at.asc(), MetalsNotificationOutbox.created_at.asc())
            .limit(batch_size)
            .all()
        )
        claimed = []
        for (oid,) in candidates:
            res = db.execute(
                update(MetalsNotificationOutbox)
                .where(
                    MetalsNotificationOutbox.id == oid,
                    MetalsNotificationOutbox.status == OUTBOX_STATUS_PENDING,
                    MetalsNotificationOutbox.attempts < MetalsNotificationOutbox.max_attempts,
                )
                .values(
                    status=OUTBOX_STATUS_PROCESSING,
                    locked_at=now,
                    locked_by=worker_id,
                    updated_at=now,
                )
            )
            if res.rowcount == 1:
                claimed.append(oid)
        db.commit()
        return claimed


def _deliver_claimed_outbox_id(
    outbox_id: uuid.UUID,
    db_factory: Callable[[], Session],
    *,
    now: datetime,
) -> str:
    # 1. Load row & render email inside a short-lived session (no DB lock held during SMTP)
    db = db_factory()
    try:
        outbox = (
            db.query(MetalsNotificationOutbox)
            .filter(MetalsNotificationOutbox.id == outbox_id)
            .first()
        )
        if not outbox or outbox.status != OUTBOX_STATUS_PROCESSING:
            return "ignored"

        submission = (
            db.query(MetalsWebsiteSubmission)
            .options(joinedload(MetalsWebsiteSubmission.items))
            .filter(MetalsWebsiteSubmission.id == outbox.submission_id)
            .first()
        )
        if not submission:
            outbox.status = OUTBOX_STATUS_SKIPPED
            outbox.locked_at = None
            outbox.locked_by = None
            outbox.last_error = "submission_not_found"
            outbox.updated_at = now
            db.commit()
            return OUTBOX_STATUS_SKIPPED

        if not is_smtp_configured():
            outbox.status = OUTBOX_STATUS_SKIPPED
            outbox.locked_at = None
            outbox.locked_by = None
            outbox.last_error = "smtp_not_configured"
            outbox.updated_at = now
            db.commit()
            return OUTBOX_STATUS_SKIPPED

        if outbox.recipient_scope == "customer" and not _customer_email_enabled(submission):
            outbox.status = OUTBOX_STATUS_SKIPPED
            outbox.locked_at = None
            outbox.locked_by = None
            outbox.last_error = "customer_opted_out"
            outbox.updated_at = now
            db.commit()
            return OUTBOX_STATUS_SKIPPED

        recipients, subject, text_body, html_body = _render_email(outbox, submission)
        if not recipients:
            outbox.status = OUTBOX_STATUS_SKIPPED
            outbox.locked_at = None
            outbox.locked_by = None
            outbox.last_error = "no_recipients_configured"
            outbox.updated_at = now
            db.commit()
            return OUTBOX_STATUS_SKIPPED
        recipient_count = len(recipients)
        notification_type = outbox.notification_type
    finally:
        db.close()

    # 2. Perform SMTP I/O completely outside any open DB transaction
    send_error: Optional[str] = None
    try:
        _send_smtp_message(
            recipients=recipients,
            subject=subject,
            text_content=text_body,
            html_content=html_body,
        )
    except Exception as exc:
        send_error = _scrub_error(exc)
        logger.warning(
            "MK Metals outbox delivery failed (outbox_id=%s type=%s): %s",
            outbox_id,
            notification_type,
            send_error,
        )

    # 3. Record outcome in a fresh short-lived session
    db = db_factory()
    try:
        outbox = (
            db.query(MetalsNotificationOutbox)
            .filter(MetalsNotificationOutbox.id == outbox_id)
            .first()
        )
        if not outbox:
            return "ignored"
        outbox.attempts = int(outbox.attempts or 0) + 1
        outbox.recipient_count = recipient_count
        outbox.locked_at = None
        outbox.locked_by = None
        outbox.updated_at = now

        if send_error is None:
            outbox.status = OUTBOX_STATUS_SENT
            outbox.sent_at = now
            outbox.last_error = None
            db.commit()
            return OUTBOX_STATUS_SENT

        outbox.last_error = send_error
        if outbox.attempts >= int(outbox.max_attempts or DEFAULT_MAX_ATTEMPTS):
            outbox.status = OUTBOX_STATUS_FAILED
        else:
            outbox.status = OUTBOX_STATUS_PENDING
            outbox.next_attempt_at = now + _backoff_delta(outbox.attempts)
        db.commit()
        return outbox.status
    finally:
        db.close()


def process_due_metals_notifications(
    db_factory: Callable[[], Session] = SessionLocal,
    *,
    batch_size: int = 20,
    now: Optional[datetime] = None,
    worker_id: Optional[str] = None,
) -> Dict[str, int]:
    """Reclaim stale locks, atomically claim due outbox rows, and deliver them."""
    ts = now or utcnow()
    wid = worker_id or _worker_id()
    stats = {
        "reclaimed": 0,
        "claimed": 0,
        "sent": 0,
        "retried": 0,
        "failed": 0,
        "skipped": 0,
    }

    db = db_factory()
    try:
        stats["reclaimed"] = reclaim_stale_processing_rows(db, now=ts)
        claimed_ids = _claim_due_outbox_ids(db, batch_size=batch_size, now=ts, worker_id=wid)
    finally:
        db.close()

    stats["claimed"] = len(claimed_ids)
    for oid in claimed_ids:
        outcome = _deliver_claimed_outbox_id(oid, db_factory, now=ts)
        if outcome == OUTBOX_STATUS_SENT:
            stats["sent"] += 1
        elif outcome == OUTBOX_STATUS_PENDING:
            stats["retried"] += 1
        elif outcome == OUTBOX_STATUS_FAILED:
            stats["failed"] += 1
        elif outcome == OUTBOX_STATUS_SKIPPED:
            stats["skipped"] += 1
    return stats


def _safe_background_drain(db_factory: Callable[[], Session]) -> None:
    try:
        process_due_metals_notifications(db_factory=db_factory, batch_size=10)
    except Exception as exc:
        logger.warning("MK Metals background outbox drain failed: %s", _scrub_error(exc))


def schedule_outbox_drain(
    background_tasks: Optional[BackgroundTasks],
    db_factory: Optional[Callable[[], Session]] = None,
    *,
    bind: Any = None,
) -> None:
    """Trigger a non-blocking post-commit fast-path drain via FastAPI BackgroundTasks."""
    if background_tasks is None:
        return
    if db_factory is None:
        if bind is not None:
            db_factory = sessionmaker(autocommit=False, autoflush=False, bind=bind)
        else:
            db_factory = SessionLocal
    background_tasks.add_task(_safe_background_drain, db_factory)
