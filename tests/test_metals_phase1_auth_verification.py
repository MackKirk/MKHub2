"""Phase 1 tests: email verification lifecycle, legacy handling, rate limits, refresh rotation."""
from __future__ import annotations

import hashlib
import re
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth.metals_portal_security import get_password_hash
from app.db import get_db
from app.models.models import (
    Base,
    FileObject,
    MetalsCatalogCategory,
    MetalsCatalogProduct,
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
from app.routes.portal_metals import router as portal_metals_router


def _build_test_app():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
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
        MetalsCatalogCategory.__table__,
        MetalsCatalogProduct.__table__,
        MetalsWebsiteSubmission.__table__,
        MetalsWebsiteSubmissionItem.__table__,
        MetalsWebsiteSubmissionFile.__table__,
        MetalsSubmissionCounter.__table__,
        MetalsRateLimitEvent.__table__,
        Quote.__table__,
    ]
    Base.metadata.create_all(bind=engine, tables=tables)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    app = FastAPI()
    app.include_router(portal_metals_router)

    def _override_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    return app, SessionLocal


def _extract_token(verify_link: str) -> str:
    m = re.search(r"token=([^&\s]+)", verify_link)
    assert m, f"No token found in {verify_link}"
    return m.group(1)


class TestMetalsPhase1AuthVerification(unittest.TestCase):
    def setUp(self):
        self.app, self.SessionLocal = _build_test_app()
        self.client = TestClient(self.app)

    def test_register_pending_stores_hashed_token_and_verifies_once(self):
        sent_links: list[str] = []

        def fake_send(*, to_email: str, verify_link: str) -> bool:
            sent_links.append(verify_link)
            return True

        with patch("app.routes.portal_metals._send_metals_verification_email", side_effect=fake_send):
            res = self.client.post(
                "/portal/metals/auth/register",
                json={"email": "alice@example.com", "password": "Password123!", "name": "Alice"},
            )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertFalse(body["email_verified"])
        self.assertIn("access_token", body)
        self.assertEqual(len(sent_links), 1)
        raw_token = _extract_token(sent_links[0])
        self.assertNotIn(raw_token, res.text)

        # Verify DB stores only SHA-256 hash and does NOT auto-create company membership
        db = self.SessionLocal()
        try:
            user = db.query(PortalMetalsUser).filter(PortalMetalsUser.email == "alice@example.com").first()
            self.assertIsNotNone(user)
            self.assertIsNone(user.email_verified_at)
            ver = db.query(PortalMetalsEmailVerification).filter_by(metals_user_id=user.id).first()
            self.assertIsNotNone(ver)
            self.assertNotEqual(ver.token_hash, raw_token)
            self.assertEqual(ver.token_hash, hashlib.sha256(raw_token.encode()).hexdigest())
            self.assertEqual(db.query(PortalMetalsMembership).count(), 0)
        finally:
            db.close()

        # /me shows unverified
        me_res = self.client.get(
            "/portal/metals/me",
            headers={"Authorization": f"Bearer {body['access_token']}"},
        )
        self.assertEqual(me_res.status_code, 200)
        self.assertFalse(me_res.json()["email_verified"])

        # Verify email succeeds
        v_res = self.client.post("/portal/metals/auth/verify-email", json={"token": raw_token})
        self.assertEqual(v_res.status_code, 200)
        self.assertTrue(v_res.json()["email_verified"])

        # Reusing the same token must fail
        reuse_res = self.client.post("/portal/metals/auth/verify-email", json={"token": raw_token})
        self.assertEqual(reuse_res.status_code, 400)

        # /me now shows verified
        me_after = self.client.get(
            "/portal/metals/me",
            headers={"Authorization": f"Bearer {body['access_token']}"},
        )
        self.assertTrue(me_after.json()["email_verified"])

    def test_invalid_and_expired_verification_tokens_rejected(self):
        bad = self.client.post("/portal/metals/auth/verify-email", json={"token": "not-a-real-token"})
        self.assertEqual(bad.status_code, 400)

        # Insert an expired token directly
        db = self.SessionLocal()
        try:
            u = PortalMetalsUser(
                email="expired@example.com",
                password_hash=get_password_hash("Password123!"),
                name="Expired",
                is_active=True,
                email_verified_at=None,
            )
            db.add(u)
            db.flush()
            raw = "expired-raw-token-value"
            db.add(
                PortalMetalsEmailVerification(
                    metals_user_id=u.id,
                    token_hash=hashlib.sha256(raw.encode()).hexdigest(),
                    expires_at=datetime.now(timezone.utc) - timedelta(minutes=5),
                )
            )
            db.commit()
        finally:
            db.close()

        exp_res = self.client.post("/portal/metals/auth/verify-email", json={"token": raw})
        self.assertEqual(exp_res.status_code, 400)

    def test_legacy_unverified_account_can_sign_in_and_resend_verification(self):
        db = self.SessionLocal()
        try:
            u = PortalMetalsUser(
                email="legacy@example.com",
                password_hash=get_password_hash("Password123!"),
                name="Legacy User",
                is_active=True,
                email_verified_at=None,
            )
            db.add(u)
            db.commit()
        finally:
            db.close()

        login_res = self.client.post(
            "/portal/metals/auth/login",
            json={"email": "legacy@example.com", "password": "Password123!"},
        )
        self.assertEqual(login_res.status_code, 200)
        self.assertFalse(login_res.json()["email_verified"])
        token = login_res.json()["access_token"]

        sent_links: list[str] = []
        with patch(
            "app.routes.portal_metals._send_metals_verification_email",
            side_effect=lambda *, to_email, verify_link: sent_links.append(verify_link) or True,
        ):
            resend_res = self.client.post(
                "/portal/metals/auth/resend-verification",
                json={},
                headers={"Authorization": f"Bearer {token}"},
            )
            self.assertEqual(resend_res.status_code, 200)
            self.assertEqual(len(sent_links), 1)

            # Second immediate resend is rate-limited (60s cooldown)
            resend_2 = self.client.post(
                "/portal/metals/auth/resend-verification",
                json={},
                headers={"Authorization": f"Bearer {token}"},
            )
            self.assertEqual(resend_2.status_code, 429)
            self.assertIn("Retry-After", resend_2.headers)

        # Completing verification transitions legacy user to verified
        v_res = self.client.post(
            "/portal/metals/auth/verify-email",
            json={"token": _extract_token(sent_links[0])},
        )
        self.assertEqual(v_res.status_code, 200)
        self.assertTrue(v_res.json()["email_verified"])

    def test_login_rate_limiting_and_refresh_rotation(self):
        with patch("app.routes.portal_metals._send_metals_verification_email", return_value=True):
            reg = self.client.post(
                "/portal/metals/auth/register",
                json={"email": "bob@example.com", "password": "Password123!", "name": "Bob"},
            )
        self.assertEqual(reg.status_code, 200)
        rt1 = reg.json()["refresh_token"]

        # Refresh token rotation works and invalidates old refresh token
        ref = self.client.post("/portal/metals/auth/refresh", json={"refresh_token": rt1})
        self.assertEqual(ref.status_code, 200)
        self.assertNotEqual(ref.json()["refresh_token"], rt1)
        reuse_rt = self.client.post("/portal/metals/auth/refresh", json={"refresh_token": rt1})
        self.assertEqual(reuse_rt.status_code, 401)

        # 5 failed login attempts trigger 429 on the 6th
        for _ in range(5):
            bad = self.client.post(
                "/portal/metals/auth/login",
                json={"email": "bob@example.com", "password": "WrongPassword!"},
                headers={"X-Forwarded-For": "203.0.113.10"},
            )
            self.assertEqual(bad.status_code, 400)

        blocked = self.client.post(
            "/portal/metals/auth/login",
            json={"email": "bob@example.com", "password": "Password123!"},
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked.headers)

    def test_register_and_forgot_password_rate_limiting(self):
        # 5 forgot-password requests for the same email allowed; 6th returns 429 (non-enumerating)
        for _ in range(5):
            r = self.client.post(
                "/portal/metals/auth/forgot-password",
                json={"email": "nobody@example.com"},
                headers={"X-Forwarded-For": "198.51.100.2"},
            )
            self.assertEqual(r.status_code, 200)
        r6 = self.client.post(
            "/portal/metals/auth/forgot-password",
            json={"email": "nobody@example.com"},
            headers={"X-Forwarded-For": "198.51.100.2"},
        )
        self.assertEqual(r6.status_code, 429)

        # Register rate limit per email (5 / hour)
        with patch("app.routes.portal_metals._send_metals_verification_email", return_value=True):
            for idx in range(5):
                res = self.client.post(
                    "/portal/metals/auth/register",
                    json={"email": "repeat@example.com", "password": "Password123!", "name": f"U{idx}"},
                    headers={"X-Forwarded-For": f"198.51.100.{20 + idx}"},
                )
                self.assertIn(res.status_code, (200, 400))
            blocked = self.client.post(
                "/portal/metals/auth/register",
                json={"email": "repeat@example.com", "password": "Password123!", "name": "U6"},
                headers={"X-Forwarded-For": "198.51.100.99"},
            )
            self.assertEqual(blocked.status_code, 429)


if __name__ == "__main__":
    unittest.main()
