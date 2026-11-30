"""Phase 1 tests: strict individual ownership, company isolation, and verified-only guest claim."""
from __future__ import annotations

import re
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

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
from app.routes.public_metals import router as public_metals_router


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
    app.include_router(public_metals_router)

    def _override_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    return app, SessionLocal


def _extract_token(link: str) -> str:
    m = re.search(r"token=([^&\s]+)", link)
    assert m
    return m.group(1)


class TestMetalsPhase1Authorization(unittest.TestCase):
    def setUp(self):
        self.app, self.SessionLocal = _build_test_app()
        self.client = TestClient(self.app)

    def test_unverified_registration_cannot_claim_guest_or_see_company_submissions(self):
        # Seed an existing company with two contacts and a colleague's submission
        db = self.SessionLocal()
        try:
            company = MetalsClient(
                name="ABC Roofing",
                display_name="ABC Roofing",
                billing_email="billing@abcroofing.test",
                client_status="active",
            )
            db.add(company)
            db.flush()
            db.add(
                MetalsClientContact(
                    client_id=company.id,
                    name="Victim",
                    email="victim@abcroofing.test",
                    is_primary=True,
                )
            )
            db.add(
                MetalsClientContact(
                    client_id=company.id,
                    name="Colleague",
                    email="colleague@abcroofing.test",
                    is_primary=False,
                )
            )
            colleague_sub = MetalsWebsiteSubmission(
                submission_code="MKE-2026-00001",
                kind="estimate",
                status="new",
                contact_name="Colleague",
                contact_email="colleague@abcroofing.example.com",
                metals_client_id=company.id,
                metals_user_id=None,
            )
            guest_victim_sub = MetalsWebsiteSubmission(
                submission_code="MKE-2026-00002",
                kind="estimate",
                status="new",
                contact_name="Victim",
                contact_email="victim@abcroofing.example.com",
                metals_client_id=company.id,
                metals_user_id=None,
            )
            db.add_all([colleague_sub, guest_victim_sub])
            db.commit()
            colleague_sub_id = str(colleague_sub.id)
            guest_victim_sub_id = str(guest_victim_sub.id)
        finally:
            db.close()

        # Register as victim@abcroofing.example.com WITHOUT verifying email
        sent_links: list[str] = []
        with patch(
            "app.routes.portal_metals._send_metals_verification_email",
            side_effect=lambda *, to_email, verify_link: sent_links.append(verify_link) or True,
        ):
            reg = self.client.post(
                "/portal/metals/auth/register",
                json={
                    "email": "victim@abcroofing.example.com",
                    "password": "Password123!",
                    "name": "Unverified Attacker",
                    "company_name": "ABC Roofing",
                },
            )
        self.assertEqual(reg.status_code, 200)
        token = reg.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # Before email verification: sees 0 submissions, cannot access guest or colleague rows
        list_before = self.client.get("/portal/metals/submissions", headers=headers)
        self.assertEqual(list_before.status_code, 200)
        self.assertEqual(list_before.json()["total"], 0)
        self.assertEqual(
            self.client.get(f"/portal/metals/submissions/{guest_victim_sub_id}", headers=headers).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(f"/portal/metals/submissions/{colleague_sub_id}", headers=headers).status_code,
            404,
        )

        # Verify email ownership
        v = self.client.post(
            "/portal/metals/auth/verify-email",
            json={"token": _extract_token(sent_links[0])},
        )
        self.assertEqual(v.status_code, 200)
        self.assertEqual(v.json()["claimed_count"], 1)

        # After verification: sees ONLY their own claimed guest submission, NOT colleague's company row
        list_after = self.client.get("/portal/metals/submissions", headers=headers)
        self.assertEqual(list_after.status_code, 200)
        codes = [it["submission_code"] for it in list_after.json()["items"]]
        self.assertEqual(codes, ["MKE-2026-00002"])
        self.assertEqual(
            self.client.get(f"/portal/metals/submissions/{guest_victim_sub_id}", headers=headers).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(f"/portal/metals/submissions/{colleague_sub_id}", headers=headers).status_code,
            404,
        )

    def test_cross_customer_isolation_and_direct_authenticated_submission(self):
        with patch("app.routes.portal_metals._send_metals_verification_email", return_value=True):
            r1 = self.client.post(
                "/portal/metals/auth/register",
                json={"email": "u1@example.com", "password": "Password123!", "name": "User One"},
            )
            r2 = self.client.post(
                "/portal/metals/auth/register",
                json={"email": "u2@example.com", "password": "Password123!", "name": "User Two"},
            )
        t1 = r1.json()["access_token"]
        t2 = r2.json()["access_token"]

        # User 1 submits an estimate while authenticated
        sub = self.client.post(
            "/public/metals/estimates",
            data={
                "contact_name": "User One",
                "contact_email": "u1@example.com",
                "notes": "Custom flashing",
                "items_json": "[]",
            },
            headers={"Authorization": f"Bearer {t1}"},
        )
        self.assertEqual(sub.status_code, 200)
        sub_id = sub.json()["id"]

        # User 1 can view it; User 2 receives 404 and empty list
        self.assertEqual(
            self.client.get(f"/portal/metals/submissions/{sub_id}", headers={"Authorization": f"Bearer {t1}"}).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(f"/portal/metals/submissions/{sub_id}", headers={"Authorization": f"Bearer {t2}"}).status_code,
            404,
        )
        self.assertEqual(
            self.client.get("/portal/metals/submissions", headers={"Authorization": f"Bearer {t2}"}).json()["total"],
            0,
        )


if __name__ == "__main__":
    unittest.main()
