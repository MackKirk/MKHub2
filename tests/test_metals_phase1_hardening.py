"""Phase 1 final hardening regression tests.

Covers:
1. PostgreSQL advisory lock derivation & invocation + concurrent rate-limit enforcement.
2. SMTP 15s timeout, env var usage, commit-before-send, and safe failure handling.
3. Authentication principal isolation (metals_portal & hub_portal rejected by staff auth)
   and verified-email dependency guard for future checkout.
4. Logout with expired access token, cross-customer logout isolation, multi-device sessions,
   and concurrent refresh-token rotation.
5. Password reset rate limiting, SHA-256 token_hash storage, concurrent single-use consumption,
   and full multi-device session revocation.
6. Attachment hardening (orphaned metals-website FileObject ACL, storage-key ACL, data is None,
   and X-Content-Type-Options: nosniff on staff /files/{id}).
7. Read-only PII-free legacy account audit script.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import jwt
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.auth.metals_portal_security import (
    METALS_PORTAL_PRINCIPAL,
    create_metals_access_token,
    get_password_hash,
    get_verified_metals_portal_user,
)
from app.auth.metals_rate_limit import advisory_lock_key, check_and_record_hit
from app.auth.portal_security import create_portal_access_token, create_portal_refresh_token
from app.auth.security import (
    create_access_token,
    get_current_user,
    get_current_user_bearer_or_query_token,
)
from app.config import settings
from app.db import get_db
from app.models.models import (
    Base,
    FileObject,
    MetalsClient,
    MetalsClientContact,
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
from app.routes.files import router as files_router
from app.routes.portal_metals import SMTP_TIMEOUT_SECONDS, _send_metals_email
from app.routes.portal_metals import router as portal_metals_router
from app.services.file_access_control import (
    assert_can_read_file_object,
    assert_can_read_storage_key,
)
from scripts.audit_metals_legacy_accounts import run_read_only_audit


def _extract_token(link: str) -> str:
    m = re.search(r"token=([^&\s]+)", link)
    assert m, f"No token found in {link}"
    return m.group(1)


class _QueryStub:
    def __init__(self, result=None):
        self._result = result

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return self._result


class TestMetalsPhase1Hardening(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(prefix="mk_metals_harden_", suffix=".db")
        os.close(fd)
        self.engine = create_engine(
            f"sqlite:///{self.db_path}",
            connect_args={"check_same_thread": False, "timeout": 30},
            poolclass=NullPool,
        )

        @event.listens_for(self.engine, "connect")
        def _set_sqlite_pragma(dbapi_conn, _conn_record):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=30000")
            cur.close()

        tables = [
            User.__table__,
            FileObject.__table__,
            MetalsClient.__table__,
            MetalsClientContact.__table__,
            PortalMetalsUser.__table__,
            PortalMetalsEmailVerification.__table__,
            PortalMetalsRefreshToken.__table__,
            PortalMetalsPasswordReset.__table__,
            PortalMetalsMembership.__table__,
            MetalsWebsiteSubmission.__table__,
            MetalsWebsiteSubmissionItem.__table__,
            MetalsWebsiteSubmissionFile.__table__,
            MetalsSubmissionCounter.__table__,
            MetalsRateLimitEvent.__table__,
            Quote.__table__,
        ]
        Base.metadata.create_all(bind=self.engine, tables=tables)
        self.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)

        self.app = FastAPI()
        self.app.include_router(portal_metals_router)
        self.app.include_router(files_router)

        @self.app.get("/_test/staff-only")
        def _staff_only(user: User = Depends(get_current_user)):
            return {"staff_id": str(user.id)}

        @self.app.get("/_test/staff-query")
        def _staff_query(user: User = Depends(get_current_user_bearer_or_query_token)):
            return {"staff_id": str(user.id)}

        @self.app.get("/_test/verified-only")
        def _verified_only(user: PortalMetalsUser = Depends(get_verified_metals_portal_user)):
            return {"metals_user_id": str(user.id)}

        def _override_db():
            db = self.SessionLocal()
            try:
                yield db
            finally:
                db.close()

        self.app.dependency_overrides[get_db] = _override_db
        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()
        self.engine.dispose()
        for suffix in ("", "-wal", "-shm"):
            p = f"{self.db_path}{suffix}"
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass

    # 1. Rate-limit advisory locking & concurrency
    def test_advisory_lock_key_stable_signed_64bit_and_pg_invoked(self):
        k1 = advisory_lock_key("metals:login_ip:abc")
        k2 = advisory_lock_key("metals:login_ip:abc")
        k3 = advisory_lock_key("metals:login_ip:def")
        self.assertEqual(k1, k2)
        self.assertNotEqual(k1, k3)
        self.assertGreaterEqual(k1, -(2**63))
        self.assertLessEqual(k1, 2**63 - 1)

        # Verify PostgreSQL dialect acquires pg_advisory_xact_lock BEFORE querying/inserting
        call_order: list[str] = []
        fake_db = MagicMock()
        fake_bind = MagicMock()
        fake_bind.dialect.name = "postgresql"
        fake_db.get_bind.return_value = fake_bind

        def _exec(stmt, params=None):
            sql = str(stmt)
            if "pg_advisory_xact_lock" in sql:
                call_order.append("lock")
                self.assertEqual(params["lock_key"], k1)
            return MagicMock()

        fake_db.execute.side_effect = _exec

        q_mock = MagicMock()
        q_mock.filter.return_value = q_mock
        q_mock.delete.side_effect = lambda **kw: call_order.append("delete")
        q_mock.order_by.return_value = q_mock
        q_mock.all.side_effect = lambda: (call_order.append("select") or [])
        fake_db.query.return_value = q_mock
        fake_db.add.side_effect = lambda obj: call_order.append("insert")
        fake_db.commit.side_effect = lambda: call_order.append("commit")

        check_and_record_hit(fake_db, "metals:login_ip:abc", max_hits=5, window_seconds=60)
        self.assertEqual(call_order, ["lock", "delete", "select", "insert", "commit"])

    def test_concurrent_rate_limited_requests_cannot_bypass_cap(self):
        with patch("app.routes.portal_metals._send_metals_verification_email", return_value=True):
            reg = self.client.post(
                "/portal/metals/auth/register",
                json={"email": "burst@example.com", "password": "Password123!", "name": "Burst"},
                headers={"X-Forwarded-For": "198.51.100.1"},
            )
            self.assertEqual(reg.status_code, 200)
            tok = reg.json()["access_token"]

            def _hit(_i: int) -> int:
                r = self.client.post(
                    "/portal/metals/auth/resend-verification",
                    json={},
                    headers={
                        "Authorization": f"Bearer {tok}",
                        "X-Forwarded-For": "198.51.100.2",
                    },
                )
                return r.status_code

            # Cooldown cap is 1 request per 60 seconds; 8 parallel requests must allow ONLY 1
            with ThreadPoolExecutor(max_workers=6) as pool:
                statuses = list(pool.map(_hit, range(8)))

        self.assertEqual(statuses.count(200), 1, statuses)
        self.assertEqual(statuses.count(429), 7, statuses)

    # 3. SMTP reliability & transaction safety
    def test_smtp_uses_15s_timeout_and_actual_env_settings(self):
        fake_smtp_inst = MagicMock()
        fake_smtp_ctx = MagicMock()
        fake_smtp_ctx.__enter__.return_value = fake_smtp_inst
        fake_smtp_ctx.__exit__.return_value = False

        with patch.object(settings, "smtp_host", "smtp.office365.com"), \
             patch.object(settings, "smtp_port", 587), \
             patch.object(settings, "smtp_username", "no-reply@mackkirk.com"), \
             patch.object(settings, "smtp_password", "secret-val"), \
             patch.object(settings, "smtp_tls", True), \
             patch.object(settings, "mail_from", "no-reply@mackkirk.com"), \
             patch("app.routes.portal_metals.smtplib.SMTP", return_value=fake_smtp_ctx) as smtp_cls:
            ok = _send_metals_email(
                to_email="user@example.com",
                subject="Test",
                text_content="hello",
                html_content="<p>hello</p>",
                log_tag="test_tag",
            )
        self.assertTrue(ok)
        smtp_cls.assert_called_once_with("smtp.office365.com", 587, timeout=SMTP_TIMEOUT_SECONDS)
        fake_smtp_inst.starttls.assert_called_once()
        fake_smtp_inst.login.assert_called_once_with("no-reply@mackkirk.com", "secret-val")
        fake_smtp_inst.send_message.assert_called_once()

    def test_smtp_failure_and_commit_before_send_behavior(self):
        # 1. Temporary SMTP failure still commits user + hashed token cleanly
        with patch.object(settings, "smtp_host", "smtp.office365.com"), \
             patch.object(settings, "mail_from", "no-reply@mackkirk.com"), \
             patch("app.routes.portal_metals.smtplib.SMTP", side_effect=TimeoutError("SMTP timeout")):
            res = self.client.post(
                "/portal/metals/auth/register",
                json={"email": "smtpfail@example.com", "password": "Password123!", "name": "Smtp Fail"},
                headers={"X-Forwarded-For": "198.51.100.30"},
            )
        self.assertEqual(res.status_code, 200)
        db = self.SessionLocal()
        try:
            u = db.query(PortalMetalsUser).filter_by(email="smtpfail@example.com").first()
            self.assertIsNotNone(u)
            self.assertEqual(
                db.query(PortalMetalsEmailVerification).filter_by(metals_user_id=u.id).count(),
                1,
            )
        finally:
            db.close()

        # 2. If DB commit fails, verification email is NEVER sent
        send_spy = MagicMock(return_value=True)
        with patch("app.routes.portal_metals._send_metals_verification_email", send_spy), \
             patch("app.routes.portal_metals._issue_tokens", side_effect=RuntimeError("DB commit failed")):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    "/portal/metals/auth/register",
                    json={"email": "rollback@example.com", "password": "Password123!", "name": "Rollback"},
                    headers={"X-Forwarded-For": "198.51.100.31"},
                )
        send_spy.assert_not_called()

    # 4. Principal isolation & verified-email guard
    def test_metals_portal_and_hub_portal_tokens_rejected_by_staff_auth(self):
        shared_uuid = uuid.uuid4()
        db = self.SessionLocal()
        try:
            staff = User(
                id=shared_uuid,
                username="staff_user",
                email_personal="staff@mackkirk.com",
                password_hash=get_password_hash("Password123!"),
                is_active=True,
                session_version=0,
            )
            db.add(staff)
            db.commit()
        finally:
            db.close()

        # Even if a portal token's `sub` collides with a real staff User.id, staff endpoints MUST reject it
        metals_tok = create_metals_access_token(str(shared_uuid), session_version=0)
        hub_portal_tok = create_portal_access_token(str(shared_uuid), session_version=0)
        staff_tok = create_access_token(str(shared_uuid), roles=[], session_version=0)

        with patch("app.services.offboarding_service.enforce_due_revocation_for_user", return_value=None):
            self.assertEqual(
                self.client.get("/_test/staff-only", headers={"Authorization": f"Bearer {metals_tok}"}).status_code,
                401,
            )
            self.assertEqual(
                self.client.get("/_test/staff-only", headers={"Authorization": f"Bearer {hub_portal_tok}"}).status_code,
                401,
            )
            self.assertEqual(
                self.client.get(f"/_test/staff-query?access_token={metals_tok}").status_code,
                401,
            )
            ok = self.client.get("/_test/staff-only", headers={"Authorization": f"Bearer {staff_tok}"})
            self.assertEqual(ok.status_code, 200)
            self.assertEqual(ok.json()["staff_id"], str(shared_uuid))

    def test_get_verified_metals_portal_user_blocks_unverified_and_allows_verified(self):
        sent: list[str] = []
        with patch(
            "app.routes.portal_metals._send_metals_verification_email",
            side_effect=lambda *, to_email, verify_link: sent.append(verify_link) or True,
        ):
            reg = self.client.post(
                "/portal/metals/auth/register",
                json={"email": "checkout@example.com", "password": "Password123!", "name": "Checkout"},
            )
        tok = reg.json()["access_token"]
        self.assertEqual(
            self.client.get("/_test/verified-only", headers={"Authorization": f"Bearer {tok}"}).status_code,
            403,
        )
        v = self.client.post("/portal/metals/auth/verify-email", json={"token": _extract_token(sent[0])})
        self.assertEqual(v.status_code, 200)
        self.assertEqual(
            self.client.get("/_test/verified-only", headers={"Authorization": f"Bearer {tok}"}).status_code,
            200,
        )

    # 5. Logout & concurrent refresh token safety
    def test_logout_expired_access_token_multi_device_and_cross_user_isolation(self):
        with patch("app.routes.portal_metals._send_metals_verification_email", return_value=True):
            r_a = self.client.post(
                "/portal/metals/auth/register",
                json={"email": "device-a@example.com", "password": "Password123!", "name": "User A"},
                headers={"X-Forwarded-For": "198.51.100.40"},
            )
            r_b = self.client.post(
                "/portal/metals/auth/register",
                json={"email": "device-b@example.com", "password": "Password123!", "name": "User B"},
                headers={"X-Forwarded-For": "198.51.100.41"},
            )
        # User A logs in on Device 2
        login_a2 = self.client.post(
            "/portal/metals/auth/login",
            json={"email": "device-a@example.com", "password": "Password123!"},
            headers={"X-Forwarded-For": "198.51.100.42"},
        )
        self.assertEqual(login_a2.status_code, 200)
        rt_a1 = r_a.json()["refresh_token"]
        rt_a2 = login_a2.json()["refresh_token"]
        at_a1 = r_a.json()["access_token"]
        rt_b = r_b.json()["refresh_token"]

        # Cross-customer protection: User A cannot revoke User B's refresh token
        cross = self.client.post(
            "/portal/metals/auth/logout",
            json={"refresh_token": rt_b},
            headers={"Authorization": f"Bearer {at_a1}"},
        )
        self.assertEqual(cross.status_code, 200)
        # User B's refresh token MUST still work
        ref_b = self.client.post("/portal/metals/auth/refresh", json={"refresh_token": rt_b})
        self.assertEqual(ref_b.status_code, 200)

        # Wrong-principal refresh token rejected on /refresh and ignored on /logout
        wrong_rt = create_portal_refresh_token(str(uuid.uuid4()))
        self.assertEqual(
            self.client.post("/portal/metals/auth/refresh", json={"refresh_token": wrong_rt}).status_code,
            400,
        )

        # Logout with EXPIRED access token + valid refresh token (Device 1) revokes Device 1 ONLY
        db = self.SessionLocal()
        try:
            u_a = db.query(PortalMetalsUser).filter_by(email="device-a@example.com").first()
            uid_a = str(u_a.id)
        finally:
            db.close()

        expired_access = jwt.encode(
            {
                "sub": uid_a,
                "iat": int((datetime.now(timezone.utc) - timedelta(hours=2)).timestamp()),
                "exp": int((datetime.now(timezone.utc) - timedelta(hours=1)).timestamp()),
                "jti": str(uuid.uuid4()),
                "principal": METALS_PORTAL_PRINCIPAL,
                "sv": 0,
            },
            settings.jwt_secret,
            algorithm=settings.jwt_algorithm,
        )
        lo = self.client.post(
            "/portal/metals/auth/logout",
            json={"refresh_token": rt_a1},
            headers={"Authorization": f"Bearer {expired_access}"},
        )
        self.assertEqual(lo.status_code, 200)

        # Device 1 refresh token is now revoked
        self.assertEqual(
            self.client.post("/portal/metals/auth/refresh", json={"refresh_token": rt_a1}).status_code,
            401,
        )
        # Device 2 session remains active (multi-device preserved!)
        self.assertEqual(
            self.client.post("/portal/metals/auth/refresh", json={"refresh_token": rt_a2}).status_code,
            200,
        )

    def test_concurrent_refresh_rotation_allows_only_one_winner(self):
        with patch("app.routes.portal_metals._send_metals_verification_email", return_value=True):
            reg = self.client.post(
                "/portal/metals/auth/register",
                json={"email": "race-rt@example.com", "password": "Password123!", "name": "Race"},
            )
        rt = reg.json()["refresh_token"]

        def _refresh(_i: int) -> int:
            return self.client.post("/portal/metals/auth/refresh", json={"refresh_token": rt}).status_code

        with ThreadPoolExecutor(max_workers=6) as pool:
            statuses = list(pool.map(_refresh, range(6)))

        self.assertEqual(statuses.count(200), 1, statuses)
        self.assertEqual(statuses.count(401), 5, statuses)

    # 6. Password reset hardening
    def test_password_reset_hashed_concurrent_single_use_revokes_all_sessions_and_rate_limits(self):
        with patch("app.routes.portal_metals._send_metals_verification_email", return_value=True):
            reg = self.client.post(
                "/portal/metals/auth/register",
                json={"email": "resetme@example.com", "password": "OldPassword123!", "name": "Reset"},
            )
        d1_access = reg.json()["access_token"]
        d1_refresh = reg.json()["refresh_token"]
        d2_login = self.client.post(
            "/portal/metals/auth/login",
            json={"email": "resetme@example.com", "password": "OldPassword123!"},
        )
        d2_refresh = d2_login.json()["refresh_token"]

        reset_links: list[str] = []
        with patch(
            "app.routes.portal_metals._send_metals_password_reset_email",
            side_effect=lambda *, to_email, reset_link: reset_links.append(reset_link) or True,
        ):
            fp = self.client.post(
                "/portal/metals/auth/forgot-password",
                json={"email": "resetme@example.com"},
                headers={"X-Forwarded-For": "198.51.100.60"},
            )
        self.assertEqual(fp.status_code, 200)
        raw_reset_token = _extract_token(reset_links[0])

        # Verify DB stores SHA-256 token_hash and NULL plaintext token
        db = self.SessionLocal()
        try:
            rec = db.query(PortalMetalsPasswordReset).first()
            self.assertIsNotNone(rec)
            self.assertIsNone(rec.token)
            self.assertEqual(rec.token_hash, hashlib.sha256(raw_reset_token.encode()).hexdigest())
        finally:
            db.close()

        # Concurrent reset attempts with the same token -> ONLY ONE succeeds
        def _do_reset(i: int) -> int:
            return self.client.post(
                "/portal/metals/auth/reset-password",
                json={"token": raw_reset_token, "new_password": f"NewPassword123!{i}"},
                headers={"X-Forwarded-For": f"198.51.100.{70 + i}"},
            ).status_code

        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = list(pool.map(_do_reset, range(4)))
        self.assertEqual(statuses.count(200), 1, statuses)
        self.assertEqual(statuses.count(400), 3, statuses)

        # Reusing token fails
        self.assertEqual(
            self.client.post(
                "/portal/metals/auth/reset-password",
                json={"token": raw_reset_token, "new_password": "AnotherPassword123!"},
                headers={"X-Forwarded-For": "198.51.100.80"},
            ).status_code,
            400,
        )

        # All previous sessions (access + refresh across both devices) are revoked
        self.assertEqual(
            self.client.get("/portal/metals/me", headers={"Authorization": f"Bearer {d1_access}"}).status_code,
            401,
        )
        self.assertEqual(
            self.client.post("/portal/metals/auth/refresh", json={"refresh_token": d1_refresh}).status_code,
            401,
        )
        self.assertEqual(
            self.client.post("/portal/metals/auth/refresh", json={"refresh_token": d2_refresh}).status_code,
            401,
        )

        # Expired reset token rejected
        db = self.SessionLocal()
        try:
            u = db.query(PortalMetalsUser).filter_by(email="resetme@example.com").first()
            exp_raw = "expired-reset-token"
            db.add(
                PortalMetalsPasswordReset(
                    metals_user_id=u.id,
                    token=None,
                    token_hash=hashlib.sha256(exp_raw.encode()).hexdigest(),
                    expires_at=datetime.now(timezone.utc) - timedelta(minutes=10),
                )
            )
            db.commit()
        finally:
            db.close()

        self.assertEqual(
            self.client.post(
                "/portal/metals/auth/reset-password",
                json={"token": exp_raw, "new_password": "ValidPassword123!"},
                headers={"X-Forwarded-For": "198.51.100.81"},
            ).status_code,
            400,
        )

        # Rate limit on reset-password (15 attempts / 15m per IP -> 16th returns 429)
        for _ in range(15):
            r = self.client.post(
                "/portal/metals/auth/reset-password",
                json={"token": "invalid-token", "new_password": "ValidPassword123!"},
                headers={"X-Forwarded-For": "203.0.113.99"},
            )
            self.assertEqual(r.status_code, 400)
        r16 = self.client.post(
            "/portal/metals/auth/reset-password",
            json={"token": "invalid-token", "new_password": "ValidPassword123!"},
            headers={"X-Forwarded-For": "203.0.113.99"},
        )
        self.assertEqual(r16.status_code, 429)
        self.assertIn("Retry-After", r16.headers)

    # 7. Attachment security hardening
    def test_orphaned_metals_website_file_acl_storage_key_and_nosniff(self):
        orphan_fo = FileObject(
            id=uuid.uuid4(),
            provider="local",
            container="local",
            key="/org/2026/metals-website/2026-11-26_orphan.pdf",
            size_bytes=12,
            content_type="application/pdf",
            checksum_sha256="na",
            source_ref="metals-website",
            tags={"scope": "metals-website"},
        )
        db_mock = MagicMock()
        db_mock.query.return_value = _QueryStub(None)  # No MetalsWebsiteSubmissionFile row!

        auth_staff = MagicMock()
        auth_staff.id = uuid.uuid4()
        auth_staff.roles = []
        auth_staff.permissions_override = {"metals:website:read": True}

        unauth_staff = MagicMock()
        unauth_staff.id = uuid.uuid4()
        unauth_staff.roles = []
        unauth_staff.permissions_override = {"business:customers:read": True}

        with patch("app.services.file_access_control._resolve_file_scope_from_references", return_value=(None, None, None)), \
             patch("app.services.file_access_control._is_employee_profile_photo_file", return_value=False), \
             patch("app.services.file_access_control._is_community_post_media_file", return_value=False), \
             patch("app.services.file_access_control._is_own_employee_profile_document", return_value=False), \
             patch("app.services.file_access_control._is_training_course_material_blob", return_value=False), \
             patch("app.services.file_access_control._is_tutorial_media_blob", return_value=False), \
             patch("app.services.file_access_control._is_organization_logo_library_blob", return_value=False), \
             patch("app.services.file_access_control._is_certificate_background_library_blob", return_value=False), \
             patch("app.services.file_access_control._user_has_document_creator_api_read_permission", return_value=False), \
             patch("app.services.file_access_control.is_admin", return_value=False):
            # Orphaned metals-website FileObject allowed for metals:website:read
            assert_can_read_file_object(auth_staff, db_mock, orphan_fo)
            # Denied with 403 for unrelated staff (cannot fall through!)
            with self.assertRaises(HTTPException) as ctx:
                assert_can_read_file_object(unauth_staff, db_mock, orphan_fo)
            self.assertEqual(ctx.exception.status_code, 403)

            # Storage-key path without FileObject row is also guarded
            assert_can_read_storage_key(auth_staff, db_mock, "/org/2026/metals-website/2026-11-26_orphan.pdf")
            with self.assertRaises(HTTPException) as ctx2:
                assert_can_read_storage_key(unauth_staff, db_mock, "/org/2026/metals-website/2026-11-26_orphan.pdf")
            self.assertEqual(ctx2.exception.status_code, 403)

        # Verify staff /files/{id} sends X-Content-Type-Options: nosniff
        staff_id = uuid.uuid4()
        with tempfile.TemporaryDirectory() as tmpdir:
            import io
            from app.storage.local_provider import LocalStorageProvider

            provider = LocalStorageProvider(base_dir=tmpdir)
            key = "/org/2026/metals-website/sample.pdf"
            provider.copy_in(io.BytesIO(b"%PDF-1.4"), key)

            db = self.SessionLocal()
            try:
                staff_user = User(
                    id=staff_id,
                    username="metals_staff",
                    email_personal="metals@mackkirk.com",
                    password_hash=get_password_hash("Password123!"),
                    is_active=True,
                    session_version=0,
                    permissions_override={"metals:website:read": True},
                )
                fo = FileObject(
                    provider="local",
                    container="local",
                    key=key,
                    size_bytes=8,
                    content_type="application/pdf",
                    checksum_sha256="na",
                    source_ref="metals-website",
                )
                db.add_all([staff_user, fo])
                db.commit()
                fo_id = str(fo.id)
            finally:
                db.close()

            staff_tok = create_access_token(str(staff_id), roles=[], session_version=0)
            with patch("app.services.offboarding_service.enforce_due_revocation_for_user", return_value=None), \
                 patch("app.routes.files.assert_can_read_file_object", return_value=None), \
                 patch("app.routes.files.get_storage_for_file", return_value=provider):
                res = self.client.get(f"/files/{fo_id}", headers={"Authorization": f"Bearer {staff_tok}"})
            self.assertEqual(res.status_code, 200, res.text)
            self.assertEqual(res.headers.get("x-content-type-options"), "nosniff")

        # Verify customer download distinguishes None (404) vs empty bytes b"" (200)
        with patch("app.routes.portal_metals._send_metals_verification_email", return_value=True):
            reg = self.client.post(
                "/portal/metals/auth/register",
                json={"email": "bytescheck@example.com", "password": "Password123!", "name": "Bytes"},
                headers={"X-Forwarded-For": "198.51.100.88"},
            )
        tok = reg.json()["access_token"]
        db = self.SessionLocal()
        try:
            u = db.query(PortalMetalsUser).filter_by(email="bytescheck@example.com").first()
            fo2 = FileObject(
                provider="local",
                container="local",
                key="/org/2026/metals-website/empty.pdf",
                size_bytes=0,
                content_type="application/pdf",
                checksum_sha256="na",
                source_ref="metals-website",
            )
            db.add(fo2)
            db.flush()
            sub = MetalsWebsiteSubmission(
                submission_code="MKE-2026-00555",
                kind="estimate",
                status="new",
                contact_name="Bytes",
                contact_email="bytescheck@example.com",
                metals_user_id=u.id,
            )
            db.add(sub)
            db.flush()
            sf = MetalsWebsiteSubmissionFile(
                submission_id=sub.id,
                file_object_id=fo2.id,
                original_name="empty.pdf",
            )
            db.add(sf)
            db.commit()
            dl_url = f"/portal/metals/submissions/{sub.id}/files/{sf.id}"
        finally:
            db.close()

        with patch("app.routes.portal_metals.read_file_object_bytes", return_value=None):
            self.assertEqual(
                self.client.get(dl_url, headers={"Authorization": f"Bearer {tok}"}).status_code,
                404,
            )
        with patch("app.routes.portal_metals.read_file_object_bytes", return_value=b""):
            ok_empty = self.client.get(dl_url, headers={"Authorization": f"Bearer {tok}"})
            self.assertEqual(ok_empty.status_code, 200)
            self.assertEqual(ok_empty.content, b"")
            self.assertEqual(ok_empty.headers.get("x-content-type-options"), "nosniff")

    # 8. Read-only PII-free legacy account audit
    def test_legacy_account_audit_is_read_only_accurate_and_pii_free(self):
        db = self.SessionLocal()
        try:
            c1 = MetalsClient(name="Secret Roofing Corp", display_name="Secret Roofing Corp")
            db.add(c1)
            db.flush()

            t_old = datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc)
            t_mid = datetime(2026, 2, 10, 12, 0, tzinfo=timezone.utc)
            t_new = datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc)

            u_unverified = PortalMetalsUser(
                email="sensitive.person@example.com",
                password_hash="h",
                name="Sensitive Person",
                is_active=True,
                email_verified_at=None,
                created_at=t_mid,
            )
            u_verified = PortalMetalsUser(
                email="verified.person@example.com",
                password_hash="h",
                name="Verified Person",
                is_active=True,
                email_verified_at=t_new,
                created_at=t_mid,
            )
            db.add_all([u_unverified, u_verified])
            db.flush()

            # Legacy admin memberships on shared company
            db.add_all(
                [
                    PortalMetalsMembership(
                        metals_user_id=u_unverified.id,
                        metals_client_id=c1.id,
                        role="admin",
                        status="active",
                    ),
                    PortalMetalsMembership(
                        metals_user_id=u_verified.id,
                        metals_client_id=c1.id,
                        role="admin",
                        status="active",
                    ),
                ]
            )
            # 1) Submission predating unverified account creation (high-risk pre-Phase-1 claim)
            # 2) Submission created after account creation with mismatched email
            # 3) Unclaimed guest submission
            db.add_all(
                [
                    MetalsWebsiteSubmission(
                        submission_code="MKE-2026-00001",
                        kind="estimate",
                        status="new",
                        contact_name="Sensitive Person",
                        contact_email="sensitive.person@example.com",
                        metals_user_id=u_unverified.id,
                        created_at=t_old,
                    ),
                    MetalsWebsiteSubmission(
                        submission_code="MKE-2026-00002",
                        kind="order",
                        status="new",
                        contact_name="Other Contact",
                        contact_email="other@example.com",
                        metals_user_id=u_unverified.id,
                        created_at=t_new,
                    ),
                    MetalsWebsiteSubmission(
                        submission_code="MKE-2026-00003",
                        kind="estimate",
                        status="new",
                        contact_name="Guest",
                        contact_email="guest@example.com",
                        metals_user_id=None,
                        created_at=t_old,
                    ),
                ]
            )
            db.commit()
        finally:
            db.close()

        report = run_read_only_audit(self.engine, phase1_cutoff="2026-02-01T00:00:00Z")
        serialized = json.dumps(report)

        # Zero PII anywhere in output
        self.assertNotIn("sensitive.person@example.com", serialized)
        self.assertNotIn("verified.person@example.com", serialized)
        self.assertNotIn("Secret Roofing Corp", serialized)
        self.assertNotIn("Sensitive Person", serialized)

        self.assertEqual(report["accounts"]["total_portal_users"], 2)
        self.assertEqual(report["accounts"]["verified_users"], 1)
        self.assertEqual(report["accounts"]["unverified_users"], 1)
        self.assertEqual(report["submissions"]["total_submissions"], 3)
        self.assertEqual(report["submissions"]["unclaimed_guest_submissions"], 1)
        self.assertEqual(report["anomalies"]["submissions_linked_to_unverified_accounts"], 2)
        self.assertEqual(report["anomalies"]["high_risk_submissions_predating_unverified_account_creation"], 1)
        self.assertEqual(report["anomalies"]["high_risk_email_mismatch_on_unverified_account_links"], 1)
        self.assertEqual(report["memberships"]["active_admin_memberships"], 2)
        self.assertEqual(report["memberships"]["shared_company_active_memberships"], 2)


if __name__ == "__main__":
    unittest.main()
