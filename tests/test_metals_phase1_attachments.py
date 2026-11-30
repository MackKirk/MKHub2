"""Phase 1 tests: staff ACL and customer attachment download authorization."""
from __future__ import annotations

import unittest
import uuid
from unittest.mock import MagicMock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import get_db
from app.models.models import (
    Base,
    FileObject,
    MetalsClient,
    MetalsClientContact,
    MetalsRateLimitEvent,
    MetalsWebsiteSubmission,
    MetalsWebsiteSubmissionFile,
    MetalsWebsiteSubmissionItem,
    PortalMetalsEmailVerification,
    PortalMetalsMembership,
    PortalMetalsPasswordReset,
    PortalMetalsRefreshToken,
    PortalMetalsUser,
    User,
)
from app.routes.portal_metals import router as portal_metals_router
from app.services.file_access_control import assert_can_read_file_object


def _make_staff_user(**perms):
    user = MagicMock()
    user.id = uuid.uuid4()
    user.roles = []
    user.permissions_override = perms
    return user


class _QueryStub:
    def __init__(self, result=None):
        self._result = result

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return self._result


class TestMetalsPhase1Attachments(unittest.TestCase):
    def setUp(self):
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
            MetalsWebsiteSubmission.__table__,
            MetalsWebsiteSubmissionItem.__table__,
            MetalsWebsiteSubmissionFile.__table__,
            MetalsRateLimitEvent.__table__,
        ]
        Base.metadata.create_all(bind=engine, tables=tables)
        self.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

        self.app = FastAPI()
        self.app.include_router(portal_metals_router)

        def _override_db():
            db = self.SessionLocal()
            try:
                yield db
            finally:
                db.close()

        self.app.dependency_overrides[get_db] = _override_db
        self.client = TestClient(self.app)

    def test_staff_acl_allows_metals_website_read_and_denies_unauthorized_staff(self):
        fo = FileObject(
            id=uuid.uuid4(),
            provider="local",
            container="local",
            key="/org/2026/metals-website/drawing.pdf",
            size_bytes=10,
            content_type="application/pdf",
            checksum_sha256="na",
            source_ref="metals-website",
        )
        mwsf = MetalsWebsiteSubmissionFile(
            id=uuid.uuid4(),
            submission_id=uuid.uuid4(),
            file_object_id=fo.id,
            original_name="drawing.pdf",
        )

        db = MagicMock()

        def query(model, *args, **kwargs):
            if model is MetalsWebsiteSubmissionFile:
                return _QueryStub(mwsf)
            return _QueryStub(None)

        db.query.side_effect = query

        authorized_staff = _make_staff_user(**{"metals:website:read": True})
        unauthorized_staff = _make_staff_user(**{"hr:users:read": True})

        with patch(
            "app.services.file_access_control._resolve_file_scope_from_references",
            return_value=(None, None, None),
        ), patch(
            "app.services.file_access_control._is_employee_profile_photo_file",
            return_value=False,
        ), patch(
            "app.services.file_access_control._is_community_post_media_file",
            return_value=False,
        ), patch(
            "app.services.file_access_control._is_own_employee_profile_document",
            return_value=False,
        ), patch(
            "app.services.file_access_control._is_training_course_material_blob",
            return_value=False,
        ), patch(
            "app.services.file_access_control._is_tutorial_media_blob",
            return_value=False,
        ), patch(
            "app.services.file_access_control._is_organization_logo_library_blob",
            return_value=False,
        ), patch(
            "app.services.file_access_control._is_certificate_background_library_blob",
            return_value=False,
        ), patch(
            "app.services.file_access_control._user_has_document_creator_api_read_permission",
            return_value=False,
        ), patch(
            "app.services.file_access_control.is_admin",
            return_value=False,
        ):
            # Authorized staff passes without raising
            assert_can_read_file_object(authorized_staff, db, fo)

            # Unauthorized staff gets 403
            with self.assertRaises(HTTPException) as ctx:
                assert_can_read_file_object(unauthorized_staff, db, fo)
            self.assertEqual(ctx.exception.status_code, 403)

    def test_customer_attachment_download_auth_and_isolation(self):
        with patch("app.routes.portal_metals._send_metals_verification_email", return_value=True):
            r_owner = self.client.post(
                "/portal/metals/auth/register",
                json={"email": "owner@example.com", "password": "Password123!", "name": "Owner"},
            )
            r_other = self.client.post(
                "/portal/metals/auth/register",
                json={"email": "other@example.com", "password": "Password123!", "name": "Other"},
            )
        owner_tok = r_owner.json()["access_token"]
        other_tok = r_other.json()["access_token"]

        db = self.SessionLocal()
        try:
            owner = db.query(PortalMetalsUser).filter_by(email="owner@example.com").first()
            fo = FileObject(
                provider="local",
                container="local",
                key="/org/2026/metals-website/plan.pdf",
                size_bytes=12,
                content_type="application/pdf",
                checksum_sha256="na",
                source_ref="metals-website",
            )
            db.add(fo)
            db.flush()
            sub = MetalsWebsiteSubmission(
                submission_code="MKE-2026-00010",
                kind="estimate",
                status="new",
                contact_name="Owner",
                contact_email="owner@example.com",
                metals_user_id=owner.id,
            )
            db.add(sub)
            db.flush()
            sf = MetalsWebsiteSubmissionFile(
                submission_id=sub.id,
                file_object_id=fo.id,
                original_name="shop-plan.pdf",
            )
            db.add(sf)
            db.commit()
            sub_id, file_id = str(sub.id), str(sf.id)
        finally:
            db.close()

        url = f"/portal/metals/submissions/{sub_id}/files/{file_id}"

        # Unauthenticated -> 401
        self.assertEqual(self.client.get(url).status_code, 401)

        # Cross-customer -> 404
        self.assertEqual(
            self.client.get(url, headers={"Authorization": f"Bearer {other_tok}"}).status_code,
            404,
        )

        # Nonexistent file -> 404
        missing_url = f"/portal/metals/submissions/{sub_id}/files/{uuid.uuid4()}"
        self.assertEqual(
            self.client.get(missing_url, headers={"Authorization": f"Bearer {owner_tok}"}).status_code,
            404,
        )

        # Owner download -> 200 with attachment headers and bytes
        with patch("app.routes.portal_metals.read_file_object_bytes", return_value=b"%PDF-1.4-test"):
            ok = self.client.get(url, headers={"Authorization": f"Bearer {owner_tok}"})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.content, b"%PDF-1.4-test")
        self.assertEqual(ok.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(ok.headers.get("cache-control"), "private, no-store")
        self.assertIn('attachment; filename="shop-plan.pdf"', ok.headers.get("content-disposition", ""))

    def test_cross_submission_file_association_and_legacy_membership_blocked(self):
        with patch("app.routes.portal_metals._send_metals_verification_email", return_value=True):
            r_a = self.client.post(
                "/portal/metals/auth/register",
                json={"email": "a-org@example.com", "password": "Password123!", "name": "Alice"},
            )
            r_b = self.client.post(
                "/portal/metals/auth/register",
                json={"email": "b-org@example.com", "password": "Password123!", "name": "Bob"},
            )
        tok_a = r_a.json()["access_token"]
        tok_b = r_b.json()["access_token"]

        db = self.SessionLocal()
        try:
            user_a = db.query(PortalMetalsUser).filter_by(email="a-org@example.com").first()
            user_b = db.query(PortalMetalsUser).filter_by(email="b-org@example.com").first()
            shared_client = MetalsClient(name="Shared Co", display_name="Shared Co")
            db.add(shared_client)
            db.flush()
            # Pre-Phase-1 legacy admin membership on shared_client must NOT bypass individual ownership
            db.add_all(
                [
                    PortalMetalsMembership(
                        metals_user_id=user_a.id,
                        metals_client_id=shared_client.id,
                        role="member",
                        status="active",
                    ),
                    PortalMetalsMembership(
                        metals_user_id=user_b.id,
                        metals_client_id=shared_client.id,
                        role="admin",
                        status="active",
                    ),
                ]
            )
            fo_a = FileObject(
                provider="blob",
                container="mk-files",
                key="/org/2026/metals-website/secret-a.pdf",
                size_bytes=16,
                content_type="application/pdf",
                checksum_sha256="na",
                source_ref="metals-website",
            )
            db.add(fo_a)
            db.flush()
            sub_a = MetalsWebsiteSubmission(
                submission_code="MKE-2026-00021",
                kind="estimate",
                status="new",
                contact_name="Alice",
                contact_email="a-org@example.com",
                metals_client_id=shared_client.id,
                metals_user_id=user_a.id,
            )
            sub_b = MetalsWebsiteSubmission(
                submission_code="MKE-2026-00022",
                kind="estimate",
                status="new",
                contact_name="Bob",
                contact_email="b-org@example.com",
                metals_client_id=shared_client.id,
                metals_user_id=user_b.id,
            )
            db.add_all([sub_a, sub_b])
            db.flush()
            sf_a = MetalsWebsiteSubmissionFile(
                submission_id=sub_a.id,
                file_object_id=fo_a.id,
                original_name='evil"; filename="pwn.exe\r\nX-Test: 1.pdf',
            )
            db.add(sf_a)
            db.commit()
            sub_a_id, sub_b_id, sf_a_id = str(sub_a.id), str(sub_b.id), str(sf_a.id)
        finally:
            db.close()

        # Bob has legacy admin membership on shared_client -> still denied (404) on Alice's file
        self.assertEqual(
            self.client.get(
                f"/portal/metals/submissions/{sub_a_id}/files/{sf_a_id}",
                headers={"Authorization": f"Bearer {tok_b}"},
            ).status_code,
            404,
        )
        # Bob pairs his OWN submission_id with Alice's file_id -> denied (404)
        self.assertEqual(
            self.client.get(
                f"/portal/metals/submissions/{sub_b_id}/files/{sf_a_id}",
                headers={"Authorization": f"Bearer {tok_b}"},
            ).status_code,
            404,
        )
        # Alice downloads her own blob-backed file -> filename is sanitized against header injection
        with patch("app.routes.portal_metals.read_file_object_bytes", return_value=b"%PDF-blob"):
            res = self.client.get(
                f"/portal/metals/submissions/{sub_a_id}/files/{sf_a_id}",
                headers={"Authorization": f"Bearer {tok_a}"},
            )
        self.assertEqual(res.status_code, 200)
        cd = res.headers.get("content-disposition", "")
        self.assertTrue(cd.startswith('attachment; filename="'))
        self.assertNotIn("\r", cd)
        self.assertNotIn("\n", cd)
        self.assertEqual(cd.count('"'), 2)


if __name__ == "__main__":
    unittest.main()
