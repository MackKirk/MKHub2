"""Phase 2 MK Metals UX, Durable Outbox Notifications & Prefill tests.

All tests run against isolated temporary SQLite databases with mocked SMTP.
Never touches the configured DATABASE_URL or sends real emails.
"""
from __future__ import annotations

import email as email_lib
import json
import os
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.auth.metals_portal_security import create_metals_access_token, get_password_hash
from app.auth.security import get_current_user, require_permissions
from app.config import settings
from app.db import get_db
from app.models.models import (
    Base,
    FileObject,
    MetalsCatalogCategory,
    MetalsCatalogProduct,
    MetalsClient,
    MetalsClientContact,
    MetalsNotificationOutbox,
    MetalsRateLimitEvent,
    MetalsSubmissionCounter,
    MetalsWebsiteSubmission,
    MetalsWebsiteSubmissionFile,
    MetalsWebsiteSubmissionItem,
    PortalMetalsEmailVerification,
    PortalMetalsMembership,
    PortalMetalsPasswordReset,
    PortalMetalsRefreshToken,
    PortalMetalsUser,
    Quote,
    User,
)
from app.routes.metals_website import router as metals_website_router
from app.routes.portal_metals import router as portal_metals_router
from app.routes.public_metals import router as public_metals_router
from app.services.metals_notifications import (
    DEFAULT_MAX_ATTEMPTS,
    OUTBOX_STATUS_FAILED,
    OUTBOX_STATUS_PENDING,
    OUTBOX_STATUS_PROCESSING,
    OUTBOX_STATUS_SENT,
    OUTBOX_STATUS_SKIPPED,
    STALE_LOCK_SECONDS,
    TYPE_ESTIMATE_CONFIRMATION,
    TYPE_ORDER_CONFIRMATION,
    TYPE_STAFF_NEW_SUBMISSION,
    TYPE_STATUS_CHANGE,
    enqueue_submission_notifications,
    process_due_metals_notifications,
    utcnow,
)

TABLES = [
    User.__table__,
    FileObject.__table__,
    MetalsClient.__table__,
    MetalsClientContact.__table__,
    Quote.__table__,
    PortalMetalsUser.__table__,
    PortalMetalsEmailVerification.__table__,
    PortalMetalsRefreshToken.__table__,
    PortalMetalsPasswordReset.__table__,
    PortalMetalsMembership.__table__,
    MetalsCatalogCategory.__table__,
    MetalsCatalogProduct.__table__,
    MetalsWebsiteSubmission.__table__,
    MetalsWebsiteSubmissionItem.__table__,
    MetalsWebsiteSubmissionFile.__table__,
    MetalsSubmissionCounter.__table__,
    MetalsRateLimitEvent.__table__,
    MetalsNotificationOutbox.__table__,
]


def _decode_mime(raw_msg: str) -> tuple[str, str]:
    """Return (plain_text, html_text) decoded from a MIME multipart email string."""
    parsed = email_lib.message_from_string(raw_msg)
    plain = ""
    html_part = ""
    for part in parsed.walk():
        ctype = part.get_content_type()
        payload = part.get_payload(decode=True)
        if not payload:
            continue
        text = payload.decode("utf-8", errors="replace")
        if ctype == "text/plain":
            plain += text
        elif ctype == "text/html":
            html_part += text
    return plain, html_part


class _FakeSMTP:
    """In-memory SMTP stub recording all sent messages."""

    sent_messages: list[tuple[str, list[str], str]] = []
    fail_with: Exception | None = None

    def __init__(self, host: str, port: int, timeout: int = 15):
        self.host = host
        self.port = port
        self.timeout = timeout

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def starttls(self):
        return None

    def login(self, user: str, password: str):
        return None

    def sendmail(self, from_addr: str, to_addrs: list[str], msg: str):
        if self.fail_with is not None:
            raise self.fail_with
        self.sent_messages.append((from_addr, list(to_addrs), msg))


class TestMetalsPhase2Notifications(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "phase2_test.db")
        self.engine = create_engine(
            f"sqlite:///{self.db_path}",
            connect_args={"check_same_thread": False},
            poolclass=NullPool,
        )
        Base.metadata.create_all(bind=self.engine, tables=TABLES)
        self.Session = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)

        # Seed one staff user for metals_website staff routes
        self.staff_user_id = uuid.uuid4()
        db = self.Session()
        try:
            db.add(
                User(
                    id=self.staff_user_id,
                    username="staff_metals",
                    email_personal="staff@example.com",
                    password_hash="x",
                    is_active=True,
                )
            )
            db.commit()
        finally:
            db.close()

        self.app = FastAPI()
        self.app.include_router(public_metals_router)
        self.app.include_router(portal_metals_router)
        self.app.include_router(metals_website_router)

        def _override_get_db():
            s = self.Session()
            try:
                yield s
            finally:
                s.close()

        def _override_staff_user():
            s = self.Session()
            try:
                return s.query(User).filter(User.id == self.staff_user_id).first()
            finally:
                s.close()

        self.app.dependency_overrides[get_db] = _override_get_db
        self.app.dependency_overrides[get_current_user] = _override_staff_user
        self.client = TestClient(self.app)

        _FakeSMTP.sent_messages = []
        _FakeSMTP.fail_with = None

        # Save original settings so we restore cleanly
        self._orig_settings = {
            "smtp_host": settings.smtp_host,
            "smtp_port": settings.smtp_port,
            "smtp_username": settings.smtp_username,
            "smtp_password": settings.smtp_password,
            "smtp_tls": settings.smtp_tls,
            "mail_from": settings.mail_from,
            "metals_notification_emails": settings.metals_notification_emails,
            "metals_website_public_url": settings.metals_website_public_url,
            "public_base_url": settings.public_base_url,
        }
        settings.smtp_host = "smtp.test.local"
        settings.smtp_port = 587
        settings.smtp_username = "user"
        settings.smtp_password = "super-secret-password"
        settings.smtp_tls = True
        settings.mail_from = "noreply@mkmetals.test"
        settings.metals_notification_emails = "sales@mkmetals.test, shop@mkmetals.test"
        settings.metals_website_public_url = "https://metals.test/website"
        settings.public_base_url = "https://hub.test"

    def tearDown(self):
        for k, v in self._orig_settings.items():
            setattr(settings, k, v)
        self.engine.dispose()
        self.tmpdir.cleanup()

    def test_estimate_submission_non_blocking_queued_and_async_delivery(self):
        with patch("app.services.metals_notifications.smtplib.SMTP", _FakeSMTP):
            res = self.client.post(
                "/public/metals/estimates",
                data={
                    "contact_name": "Alice <script>alert(1)</script>",
                    "contact_email": "alice@example.com",
                    "contact_phone": "604-555-0100",
                    "company_name": "Acme Roofing",
                    "customer_type": "roofing",
                    "notes": "Need 24ga standing seam flashing",
                },
            )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        # Non-blocking response must return 'queued', never 'sent' before delivery
        self.assertEqual(body["confirmation_email_status"], "queued")
        self.assertTrue(body["submission_code"].startswith("MKE-"))

        # TestClient executes BackgroundTasks after response; both customer + staff emails should be delivered
        self.assertEqual(len(_FakeSMTP.sent_messages), 2)
        recipients_all = [m[1] for m in _FakeSMTP.sent_messages]
        self.assertIn(["alice@example.com"], recipients_all)
        self.assertIn(["sales@mkmetals.test", "shop@mkmetals.test"], recipients_all)

        cust_raw = next(m[2] for m in _FakeSMTP.sent_messages if m[1] == ["alice@example.com"])
        cust_text, cust_html = _decode_mime(cust_raw)
        self.assertIn(body["submission_code"], cust_text)
        self.assertIn(body["submission_code"], cust_html)
        # HTML escaping verified in HTML part
        self.assertNotIn("<script>alert(1)</script>", cust_html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", cust_html)

        staff_raw = next(m[2] for m in _FakeSMTP.sent_messages if "sales@mkmetals.test" in m[1])
        staff_text, staff_html = _decode_mime(staff_raw)
        self.assertIn(f"https://hub.test/metals/website/{body['id']}", staff_text)
        self.assertIn("Acme Roofing", staff_html)

        # Outbox rows marked sent
        db = self.Session()
        try:
            rows = db.query(MetalsNotificationOutbox).all()
            self.assertEqual(len(rows), 2)
            self.assertTrue(all(r.status == OUTBOX_STATUS_SENT for r in rows))
            self.assertTrue(all(r.sent_at is not None for r in rows))
        finally:
            db.close()

    def test_order_submission_email_includes_unpriced_disclaimer_and_items(self):
        with patch("app.services.metals_notifications.smtplib.SMTP", _FakeSMTP):
            res = self.client.post(
                "/public/metals/orders",
                data={
                    "contact_name": "Bob Builder",
                    "contact_email": "bob@example.com",
                    "contact_phone": "604-555-0199",
                    "delivery_method": "delivery",
                    "delivery_address": "123 Main St",
                    "notify_email": "true",
                    "notify_sms": "false",
                    "items_json": json.dumps(
                        [{"description": "J-Trim 10ft", "gauge": "24ga", "colour": "Charcoal", "quantity": 12}]
                    ),
                },
            )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["confirmation_email_status"], "queued")
        cust_raw = next(m[2] for m in _FakeSMTP.sent_messages if m[1] == ["bob@example.com"])
        cust_text, cust_html = _decode_mime(cust_raw)
        self.assertIn("J-Trim 10ft", cust_text)
        self.assertIn("not a finalized or paid online purchase", cust_text)
        self.assertIn("Delivery", cust_html)

    def test_unconfigured_smtp_returns_skipped_and_never_fails_submission(self):
        settings.smtp_host = None
        settings.mail_from = None
        with patch("app.services.metals_notifications.smtplib.SMTP", _FakeSMTP):
            res = self.client.post(
                "/public/metals/estimates",
                data={
                    "contact_name": "Guest User",
                    "contact_email": "guest@example.com",
                    "contact_phone": "604-555-0111",
                    "customer_type": "homeowner",
                },
            )
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["confirmation_email_status"], "skipped")
        self.assertEqual(len(_FakeSMTP.sent_messages), 0)

    def test_customer_opt_out_skips_customer_email_but_notifies_staff(self):
        with patch("app.services.metals_notifications.smtplib.SMTP", _FakeSMTP):
            res = self.client.post(
                "/public/metals/orders",
                data={
                    "contact_name": "Opt Out",
                    "contact_email": "optout@example.com",
                    "contact_phone": "604-555-0122",
                    "notify_email": "false",
                    "items_json": json.dumps([{"description": "Drip Edge", "quantity": 4}]),
                },
            )
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["confirmation_email_status"], "skipped")
        self.assertEqual(len(_FakeSMTP.sent_messages), 1)
        self.assertEqual(_FakeSMTP.sent_messages[0][1], ["sales@mkmetals.test", "shop@mkmetals.test"])

    def test_smtp_failure_never_rolls_back_and_retries_with_bounded_backoff(self):
        _FakeSMTP.fail_with = RuntimeError("SMTP auth failed for user super-secret-password alice@example.com")
        with patch("app.services.metals_notifications.smtplib.SMTP", _FakeSMTP):
            res = self.client.post(
                "/public/metals/estimates",
                data={
                    "contact_name": "Retry Tester",
                    "contact_email": "retry@example.com",
                    "contact_phone": "604-555-0133",
                    "customer_type": "general",
                },
            )
        # Submission still committed and succeeded!
        self.assertEqual(res.status_code, 200, res.text)
        sub_id = uuid.UUID(res.json()["id"])

        db = self.Session()
        try:
            cust_row = (
                db.query(MetalsNotificationOutbox)
                .filter(
                    MetalsNotificationOutbox.submission_id == sub_id,
                    MetalsNotificationOutbox.notification_type == TYPE_ESTIMATE_CONFIRMATION,
                )
                .first()
            )
            self.assertIsNotNone(cust_row)
            self.assertEqual(cust_row.status, OUTBOX_STATUS_PENDING)
            self.assertEqual(cust_row.attempts, 1)
            # Secrets and emails must be scrubbed from last_error
            self.assertNotIn("super-secret-password", cust_row.last_error or "")
            self.assertNotIn("alice@example.com", cust_row.last_error or "")
            self.assertIn("[redacted]", cust_row.last_error or "")
        finally:
            db.close()

        # Simulate remaining failures up to max_attempts -> terminal failed
        future = utcnow()
        with patch("app.services.metals_notifications.smtplib.SMTP", _FakeSMTP):
            for _ in range(DEFAULT_MAX_ATTEMPTS):
                future = future + timedelta(hours=2)
                process_due_metals_notifications(db_factory=self.Session, now=future)

        db = self.Session()
        try:
            cust_row = (
                db.query(MetalsNotificationOutbox)
                .filter(
                    MetalsNotificationOutbox.submission_id == sub_id,
                    MetalsNotificationOutbox.notification_type == TYPE_ESTIMATE_CONFIRMATION,
                )
                .first()
            )
            self.assertEqual(cust_row.status, OUTBOX_STATUS_FAILED)
            self.assertEqual(cust_row.attempts, DEFAULT_MAX_ATTEMPTS)
        finally:
            db.close()

        # Further sweeps must NOT retry terminal failed rows (no unbounded retry loop)
        with patch("app.services.metals_notifications.smtplib.SMTP", _FakeSMTP):
            stats = process_due_metals_notifications(
                db_factory=self.Session, now=future + timedelta(days=1)
            )
        self.assertEqual(stats["claimed"], 0)

    def test_stale_processing_lock_recovered_after_crash(self):
        # Create submission without running background drain
        with patch("app.routes.public_metals.schedule_outbox_drain"):
            res = self.client.post(
                "/public/metals/estimates",
                data={
                    "contact_name": "Crash Recovery",
                    "contact_email": "crash@example.com",
                    "contact_phone": "604-555-0144",
                    "customer_type": "siding",
                },
            )
        self.assertEqual(res.status_code, 200)
        sub_id = uuid.UUID(res.json()["id"])

        # Simulate a worker crashing mid-send 10 minutes ago
        stale_time = utcnow() - timedelta(seconds=STALE_LOCK_SECONDS + 120)
        db = self.Session()
        try:
            row = (
                db.query(MetalsNotificationOutbox)
                .filter(
                    MetalsNotificationOutbox.submission_id == sub_id,
                    MetalsNotificationOutbox.notification_type == TYPE_ESTIMATE_CONFIRMATION,
                )
                .first()
            )
            row.status = OUTBOX_STATUS_PROCESSING
            row.locked_at = stale_time
            row.locked_by = "dead-worker:999"
            db.commit()
        finally:
            db.close()

        with patch("app.services.metals_notifications.smtplib.SMTP", _FakeSMTP):
            stats = process_due_metals_notifications(db_factory=self.Session)
        self.assertGreaterEqual(stats["reclaimed"], 1)
        self.assertGreaterEqual(stats["sent"], 1)
        self.assertTrue(any(m[1] == ["crash@example.com"] for m in _FakeSMTP.sent_messages))

    def test_concurrent_workers_do_not_double_send_same_outbox_row(self):
        settings.metals_notification_emails = None  # Only customer outbox row pending
        with patch("app.routes.public_metals.schedule_outbox_drain"):
            res = self.client.post(
                "/public/metals/estimates",
                data={
                    "contact_name": "Concurrent User",
                    "contact_email": "concurrent@example.com",
                    "contact_phone": "604-555-0155",
                    "customer_type": "other",
                },
            )
        self.assertEqual(res.status_code, 200)

        with patch("app.services.metals_notifications.smtplib.SMTP", _FakeSMTP):
            with ThreadPoolExecutor(max_workers=4) as pool:
                futures = [
                    pool.submit(process_due_metals_notifications, self.Session)
                    for _ in range(4)
                ]
                results = [f.result() for f in futures]

        total_sent = sum(r["sent"] for r in results)
        self.assertEqual(total_sent, 1)
        self.assertEqual(len(_FakeSMTP.sent_messages), 1)

    def test_idempotency_key_prevents_duplicate_enqueue(self):
        with patch("app.routes.public_metals.schedule_outbox_drain"):
            res = self.client.post(
                "/public/metals/estimates",
                data={
                    "contact_name": "Idem User",
                    "contact_email": "idem@example.com",
                    "contact_phone": "604-555-0166",
                    "customer_type": "architect",
                },
            )
        sub_id = uuid.UUID(res.json()["id"])
        db = self.Session()
        try:
            sub = db.query(MetalsWebsiteSubmission).filter(MetalsWebsiteSubmission.id == sub_id).first()
            enqueue_submission_notifications(db, sub)
            db.commit()
            count = (
                db.query(MetalsNotificationOutbox)
                .filter(MetalsNotificationOutbox.submission_id == sub_id)
                .count()
            )
            self.assertEqual(count, 2)  # still exactly 1 customer + 1 staff
        finally:
            db.close()

    def test_status_change_emails_and_deduplication_and_no_internal_notes(self):
        # Override permission check for staff routes
        for route in self.app.routes:
            if hasattr(route, "dependant"):
                for dep in route.dependant.dependencies:
                    if dep.call and getattr(dep.call, "__name__", "") == "_dep":
                        self.app.dependency_overrides[dep.call] = lambda: True

        with patch("app.services.metals_notifications.smtplib.SMTP", _FakeSMTP):
            res = self.client.post(
                "/public/metals/estimates",
                data={
                    "contact_name": "Status Customer",
                    "contact_email": "status@example.com",
                    "contact_phone": "604-555-0177",
                    "customer_type": "roofing",
                },
            )
            sub_id = res.json()["id"]
            _FakeSMTP.sent_messages.clear()

            # 1. Updating internal_notes only (no status change) -> 0 emails
            r1 = self.client.patch(
                f"/metals/website/submissions/{sub_id}",
                json={"internal_notes": "SECRET_MARGIN_42_PERCENT"},
            )
            self.assertEqual(r1.status_code, 200, r1.text)
            self.assertEqual(len(_FakeSMTP.sent_messages), 0)

            # 2. Changing status to 'quoted' -> 1 email, accurate wording, no internal_notes
            r2 = self.client.patch(
                f"/metals/website/submissions/{sub_id}",
                json={"status": "quoted", "internal_notes": "SECRET_MARGIN_42_PERCENT"},
            )
            self.assertEqual(r2.status_code, 200, r2.text)
            self.assertEqual(len(_FakeSMTP.sent_messages), 1)
            msg_text, msg_html = _decode_mime(_FakeSMTP.sent_messages[0][2])
            self.assertIn("Quote Prepared", msg_text)
            self.assertIn("reviewed and priced by our team", msg_html)
            self.assertNotIn("SECRET_MARGIN_42_PERCENT", msg_text)
            self.assertNotIn("SECRET_MARGIN_42_PERCENT", msg_html)
            self.assertNotIn("PDF", msg_text)

            # 3. Re-saving 'quoted' -> 0 additional emails
            r3 = self.client.patch(
                f"/metals/website/submissions/{sub_id}",
                json={"status": "quoted"},
            )
            self.assertEqual(r3.status_code, 200)
            self.assertEqual(len(_FakeSMTP.sent_messages), 1)

    def test_portal_me_prefill_strictly_scoped_to_own_submissions(self):
        db = self.Session()
        try:
            u1 = PortalMetalsUser(
                email="user1@example.com",
                password_hash=get_password_hash("Password123!"),
                name="User One",
                is_active=True,
                email_verified_at=utcnow(),
            )
            u2 = PortalMetalsUser(
                email="user2@example.com",
                password_hash=get_password_hash("Password123!"),
                name="User Two",
                is_active=True,
                email_verified_at=utcnow(),
            )
            db.add_all([u1, u2])
            db.flush()

            # User 2 has a submission with sensitive company/phone
            db.add(
                MetalsWebsiteSubmission(
                    submission_code="MKE-2026-0001",
                    kind="estimate",
                    status="new",
                    contact_name="User Two",
                    contact_email="user2@example.com",
                    contact_phone="604-999-9999",
                    company_name="Secret Rival Co",
                    metals_user_id=u2.id,
                    created_at=utcnow(),
                )
            )
            # User 1 has a submission with their own company/phone
            db.add(
                MetalsWebsiteSubmission(
                    submission_code="MKE-2026-0002",
                    kind="estimate",
                    status="new",
                    contact_name="User One",
                    contact_email="user1@example.com",
                    contact_phone="604-111-2222",
                    company_name="User One Metals",
                    metals_user_id=u1.id,
                    created_at=utcnow(),
                )
            )
            db.commit()
            token_u1 = create_metals_access_token(str(u1.id))
        finally:
            db.close()

        res = self.client.get(
            "/portal/metals/me",
            headers={"Authorization": f"Bearer {token_u1}"},
        )
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.assertEqual(data["name"], "User One")
        self.assertEqual(data["company_name"], "User One Metals")
        self.assertEqual(data["phone"], "604-111-2222")
        self.assertNotEqual(data["company_name"], "Secret Rival Co")

    def test_phase2_migration_runner_prerequisite_and_idempotency(self):
        from scripts.run_metals_phase1_migration import apply_migration as apply_p1
        from scripts.run_metals_phase2_migration import (
            apply_migration as apply_p2,
            verify_schema as verify_p2,
        )

        # Fresh isolated SQLite DB without Phase 1 migration record
        mig_path = os.path.join(self.tmpdir.name, "mig_check.db")
        mig_engine = create_engine(
            f"sqlite:///{mig_path}",
            connect_args={"check_same_thread": False},
            poolclass=NullPool,
        )
        try:
            # Create base tables needed by Phase 1 runner (excluding outbox)
            Base.metadata.create_all(
                bind=mig_engine,
                tables=[
                    User.__table__,
                    FileObject.__table__,
                    MetalsClient.__table__,
                    Quote.__table__,
                    PortalMetalsUser.__table__,
                    MetalsWebsiteSubmission.__table__,
                ],
            )
            # Phase 2 MUST refuse if Phase 1 prerequisite is missing
            with self.assertRaises(RuntimeError):
                apply_p2(mig_engine)

            # Apply Phase 1, then Phase 2 twice (idempotency), then verify
            apply_p1(mig_engine)
            apply_p2(mig_engine)
            apply_p2(mig_engine)
            self.assertEqual(verify_p2(mig_engine), [])
        finally:
            mig_engine.dispose()


if __name__ == "__main__":
    unittest.main()
