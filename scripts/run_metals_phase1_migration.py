#!/usr/bin/env python3
"""
Apply MK Metals Phase 1 Security & Reliability migration idempotently.

Usage (staging / local / production when explicitly authorized):
  python scripts/run_metals_phase1_migration.py
  python scripts/run_metals_phase1_migration.py --verify-only

Guarantees:
  - Executes inside a single transaction (rolls back completely on any error).
  - Preserves all existing rows and does NOT auto-verify legacy portal_metals_users.
  - Supports PostgreSQL (executes scripts/migrations/2026_11_metals_phase1_security.sql)
    and SQLite (dev/test environments).
  - Verifies expected tables, columns, migration tracking row, and quotes.order_number length.
"""
from __future__ import annotations

import argparse
import os
import re
import sys

from sqlalchemy import inspect, text

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:
    pass

MIGRATION_VERSION = "2026_11_metals_phase1_security"
SQL_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "migrations",
    f"{MIGRATION_VERSION}.sql",
)
_SAFE_CODE_RE = re.compile(r"^(MKE|MKO)-([0-9]{4})-([0-9]{1,9})$")


def verify_schema(engine) -> list[str]:
    insp = inspect(engine)
    errors: list[str] = []
    tables = set(insp.get_table_names())
    required_tables = {
        "schema_migrations",
        "portal_metals_users",
        "portal_metals_email_verifications",
        "portal_metals_password_resets",
        "metals_submission_counters",
        "metals_rate_limit_events",
        "quotes",
    }
    missing_tables = sorted(required_tables - tables)
    if missing_tables:
        errors.append(f"Missing tables: {', '.join(missing_tables)}")
        return errors

    pmu_cols = {c["name"] for c in insp.get_columns("portal_metals_users")}
    if "email_verified_at" not in pmu_cols:
        errors.append("Missing column: portal_metals_users.email_verified_at")

    pw_cols = {c["name"]: c for c in insp.get_columns("portal_metals_password_resets")}
    if "token_hash" not in pw_cols:
        errors.append("Missing column: portal_metals_password_resets.token_hash")
    if "token" in pw_cols and not pw_cols["token"].get("nullable", True):
        errors.append("Column portal_metals_password_resets.token must be nullable")

    if engine.dialect.name == "postgresql":
        quote_cols = {c["name"]: c for c in insp.get_columns("quotes")}
        order_col = quote_cols.get("order_number")
        length = getattr(order_col["type"], "length", None) if order_col else None
        if length is not None and length < 50:
            errors.append(f"quotes.order_number length is {length} (expected >= 50)")

    with engine.connect() as conn:
        recorded = conn.execute(
            text("SELECT version FROM schema_migrations WHERE version = :v"),
            {"v": MIGRATION_VERSION},
        ).fetchone()
        if not recorded:
            errors.append(f"Missing schema_migrations record for {MIGRATION_VERSION}")

    return errors


def apply_migration(engine) -> None:
    if engine.dialect.name == "postgresql":
        with open(SQL_PATH, "r", encoding="utf-8") as f:
            sql_text = f.read()
        raw_conn = engine.raw_connection()
        try:
            # Explicit single-transaction boundary so any DDL/DML error rolls back cleanly
            raw_conn.autocommit = False
            with raw_conn.cursor() as cur:
                cur.execute(sql_text)
            raw_conn.commit()
        except Exception:
            try:
                raw_conn.rollback()
            except Exception:
                pass
            raise
        finally:
            raw_conn.close()
        return

    # SQLite dev/test path
    from app.models.models import (
        Base,
        MetalsRateLimitEvent,
        MetalsSubmissionCounter,
        PortalMetalsEmailVerification,
        PortalMetalsPasswordReset,
    )

    Base.metadata.create_all(
        bind=engine,
        tables=[
            PortalMetalsEmailVerification.__table__,
            PortalMetalsPasswordReset.__table__,
            MetalsSubmissionCounter.__table__,
            MetalsRateLimitEvent.__table__,
        ],
    )
    insp = inspect(engine)
    pmu_cols = {c["name"] for c in insp.get_columns("portal_metals_users")}
    pw_cols = {c["name"] for c in insp.get_columns("portal_metals_password_resets")}
    with engine.begin() as conn:
        if "email_verified_at" not in pmu_cols:
            conn.execute(text("ALTER TABLE portal_metals_users ADD COLUMN email_verified_at DATETIME NULL"))
        if "token_hash" not in pw_cols:
            conn.execute(text("ALTER TABLE portal_metals_password_resets ADD COLUMN token_hash VARCHAR(64) NULL"))
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ix_portal_metals_password_resets_token_hash "
                    "ON portal_metals_password_resets (token_hash)"
                )
            )
        # Invalidate any legacy plaintext password reset tokens
        if "token" in pw_cols and "used_at" in pw_cols:
            conn.execute(
                text(
                    "UPDATE portal_metals_password_resets "
                    "SET used_at = COALESCE(used_at, CURRENT_TIMESTAMP), token = NULL "
                    "WHERE token IS NOT NULL"
                )
            )
        # Seed counters from existing submissions safely
        if "metals_website_submissions" in set(insp.get_table_names()):
            rows = conn.execute(text("SELECT submission_code FROM metals_website_submissions")).fetchall()
            max_by_key: dict[tuple[str, int], int] = {}
            for (code,) in rows:
                m = _SAFE_CODE_RE.match(str(code or ""))
                if not m:
                    continue
                k = (m.group(1), int(m.group(2)))
                v = int(m.group(3))
                if v > max_by_key.get(k, 0):
                    max_by_key[k] = v
            for (prefix, year), last_num in max_by_key.items():
                conn.execute(
                    text(
                        "INSERT INTO metals_submission_counters (prefix, year, last_number) "
                        "VALUES (:p, :y, :n) "
                        "ON CONFLICT (prefix, year) DO UPDATE "
                        "SET last_number = MAX(metals_submission_counters.last_number, excluded.last_number)"
                    ),
                    {"p": prefix, "y": year, "n": last_num},
                )
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version VARCHAR(128) PRIMARY KEY, "
                "applied_at DATETIME DEFAULT CURRENT_TIMESTAMP)"
            )
        )
        conn.execute(
            text("INSERT OR IGNORE INTO schema_migrations (version) VALUES (:v)"),
            {"v": MIGRATION_VERSION},
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run MK Metals Phase 1 DB migration")
    parser.add_argument("--verify-only", action="store_true", help="Only verify schema without modifying DB")
    args = parser.parse_args()

    from app.db import engine

    print(f"Database dialect: {engine.dialect.name}")
    if not args.verify_only:
        apply_migration(engine)
        print(f"Applied migration: {MIGRATION_VERSION}")

    errors = verify_schema(engine)
    if errors:
        for err in errors:
            print(f"SCHEMA CHECK FAILED: {err}")
        return 1
    print("Schema verification PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
