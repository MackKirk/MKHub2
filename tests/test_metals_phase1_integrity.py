"""Phase 1 tests: concurrency-safe submission codes, Quote order_number safety, guest intake."""
from __future__ import annotations

import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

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
from app.routes.public_metals import router as public_metals_router
from app.services.metals_website import (
    KIND_ESTIMATE,
    KIND_ORDER,
    QUOTE_IDENTIFIER_MAX_LEN,
    convert_estimate_to_quote,
    format_quote_code,
    next_submission_code,
    utcnow,
)


def _build_env():
    fd, db_path = tempfile.mkstemp(prefix="mk_metals_p1_int_", suffix=".db")
    os.close(fd)
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 30},
        poolclass=NullPool,
    )

    @event.listens_for(engine, "connect")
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
    app.include_router(public_metals_router)

    def _override_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    return app, SessionLocal, engine, db_path


class TestMetalsPhase1Integrity(unittest.TestCase):
    def setUp(self):
        self.app, self.SessionLocal, self.engine, self.db_path = _build_env()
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

    def test_next_submission_code_preserves_existing_sequence(self):
        year = utcnow().year
        db = self.SessionLocal()
        try:
            # Existing historical submission at 00042 must not be reset
            db.add(
                MetalsWebsiteSubmission(
                    submission_code=f"MKE-{year}-00042",
                    kind=KIND_ESTIMATE,
                    status="new",
                    contact_name="Historical",
                    contact_email="hist@example.com",
                )
            )
            db.commit()

            c1 = next_submission_code(db, KIND_ESTIMATE)
            c2 = next_submission_code(db, KIND_ESTIMATE)
            o1 = next_submission_code(db, KIND_ORDER)
            db.commit()

            self.assertEqual(c1, f"MKE-{year}-00043")
            self.assertEqual(c2, f"MKE-{year}-00044")
            self.assertEqual(o1, f"MKO-{year}-00001")
        finally:
            db.close()

    def test_concurrent_guest_submissions_produce_unique_codes(self):
        lock = threading.Lock()
        codes: list[str] = []

        def submit(idx: int):
            res = self.client.post(
                "/public/metals/estimates",
                data={
                    "contact_name": f"Guest {idx}",
                    "contact_email": f"guest{idx}@example.com",
                    "notes": f"Run {idx}",
                    "items_json": "[]",
                },
                headers={"X-Forwarded-For": f"198.51.100.{idx + 1}"},
            )
            self.assertEqual(res.status_code, 200, res.text)
            with lock:
                codes.append(res.json()["submission_code"])

        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(submit, range(10)))

        self.assertEqual(len(codes), 10)
        self.assertEqual(len(set(codes)), 10)

    def test_guest_order_submission_still_works(self):
        res = self.client.post(
            "/public/metals/orders",
            data={
                "contact_name": "Order Guest",
                "contact_email": "orderguest@example.com",
                "delivery_method": "pickup",
                "items_json": '[{"description":"J-Channel","gauge":"24ga","colour":"Charcoal","quantity":4}]',
            },
            headers={"X-Forwarded-For": "203.0.113.55"},
        )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertTrue(body["submission_code"].startswith("MKO-"))
        self.assertEqual(len(body["items"]), 1)

    def test_quote_identifier_length_safe_for_long_client_codes(self):
        # Standard 5-char client code preserves existing format exactly
        std = format_quote_code(1, "00001", 2026)
        self.assertEqual(std, "MKS-00001/00001-2026")

        # Very long client code is safely bounded within VARCHAR(50)
        long_code = "SUPER-LONG-CLIENT-CODE-1234567890-EXTRA-CHARACTERS-XYZ"
        formatted = format_quote_code(123456, long_code, 2026)
        self.assertLessEqual(len(formatted), QUOTE_IDENTIFIER_MAX_LEN)
        self.assertTrue(formatted.startswith("MKS-123456/"))
        self.assertTrue(formatted.endswith("-2026"))

        # End-to-end convert_estimate_to_quote with a 35-char client.code
        db = self.SessionLocal()
        try:
            client = MetalsClient(
                name="Long Code Corp",
                display_name="Long Code Corp",
                code="LONG-CLIENT-CODE-000000000000000001",
                billing_email="long@example.com",
            )
            db.add(client)
            db.flush()
            sub = MetalsWebsiteSubmission(
                submission_code="MKE-2026-00999",
                kind=KIND_ESTIMATE,
                status="new",
                contact_name="Long",
                contact_email="long@example.com",
                metals_client_id=client.id,
            )
            db.add(sub)
            db.flush()
            q = convert_estimate_to_quote(db, sub, estimator_id=None)
            db.commit()
            self.assertLessEqual(len(q.code), 50)
            self.assertLessEqual(len(q.order_number), 50)
            self.assertEqual(q.code, q.order_number)
            self.assertEqual(sub.converted_quote_id, q.id)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
