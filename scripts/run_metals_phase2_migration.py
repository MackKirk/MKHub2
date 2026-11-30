#!/usr/bin/env python3
"""
Apply MK Metals Phase 2 Durable Notification Outbox migration idempotently.

Usage (staging / local / production when explicitly authorized):
  python scripts/run_metals_phase2_migration.py
  python scripts/run_metals_phase2_migration.py --verify-only

Guarantees:
  - Verifies Phase 1 prerequisite ('2026_11_metals_phase1_security') is present before applying.
  - Executes inside a single transaction (rolls back completely on any error).
  - Additive only: preserves all existing data.
  - Supports PostgreSQL (executes scripts/migrations/2026_11_metals_phase2_notifications.sql)
    and SQLite (dev/test environments).
"""
from __future__ import annotations

import argparse
import os
import sys

from sqlalchemy import inspect, text

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:
    pass

PHASE1_VERSION = "2026_11_metals_phase1_security"
MIGRATION_VERSION = "2026_11_metals_phase2_notifications"
SQL_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "migrations",
    f"{MIGRATION_VERSION}.sql",
)

REQUIRED_OUTBOX_COLUMNS = {
    "id",
    "submission_id",
    "notification_type",
    "idempotency_key",
    "recipient_scope",
    "recipient_count",
    "status",
    "attempts",
    "max_attempts",
    "next_attempt_at",
    "locked_at",
    "locked_by",
    "payload",
    "last_error",
    "created_at",
    "sent_at",
    "updated_at",
}


def verify_phase1_prerequisite(engine) -> list[str]:
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    if "schema_migrations" not in tables:
        return [f"Missing schema_migrations table (Phase 1 prerequisite '{PHASE1_VERSION}' not applied)"]
    if "metals_website_submissions" not in tables:
        return ["Missing metals_website_submissions table (Phase 1 prerequisite not met)"]
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT version FROM schema_migrations WHERE version = :v"),
            {"v": PHASE1_VERSION},
        ).fetchone()
        if not row:
            return [f"Missing Phase 1 migration prerequisite in schema_migrations: {PHASE1_VERSION}"]
    return []


def verify_schema(engine) -> list[str]:
    errors = verify_phase1_prerequisite(engine)
    if errors:
        return errors

    insp = inspect(engine)
    tables = set(insp.get_table_names())
    if "metals_notification_outbox" not in tables:
        errors.append("Missing table: metals_notification_outbox")
        return errors

    cols = {c["name"] for c in insp.get_columns("metals_notification_outbox")}
    missing_cols = sorted(REQUIRED_OUTBOX_COLUMNS - cols)
    if missing_cols:
        errors.append(f"Missing columns on metals_notification_outbox: {', '.join(missing_cols)}")

    with engine.connect() as conn:
        recorded = conn.execute(
            text("SELECT version FROM schema_migrations WHERE version = :v"),
            {"v": MIGRATION_VERSION},
        ).fetchone()
        if not recorded:
            errors.append(f"Missing schema_migrations record for {MIGRATION_VERSION}")

    return errors


def apply_migration(engine) -> None:
    prereq_errors = verify_phase1_prerequisite(engine)
    if prereq_errors:
        raise RuntimeError("Phase 1 prerequisite check failed: " + "; ".join(prereq_errors))

    if engine.dialect.name == "postgresql":
        with open(SQL_PATH, "r", encoding="utf-8") as f:
            sql_text = f.read()
        raw_conn = engine.raw_connection()
        try:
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
    from app.models.models import Base, MetalsNotificationOutbox

    Base.metadata.create_all(
        bind=engine,
        tables=[MetalsNotificationOutbox.__table__],
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version VARCHAR(120) PRIMARY KEY, "
                "applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP"
                ")"
            )
        )
        conn.execute(
            text(
                "INSERT OR IGNORE INTO schema_migrations (version, applied_at) "
                "VALUES (:v, CURRENT_TIMESTAMP)"
            ),
            {"v": MIGRATION_VERSION},
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply or verify MK Metals Phase 2 notification migration.")
    parser.add_argument("--verify-only", action="store_true", help="Verify schema without applying changes.")
    args = parser.parse_args()

    from app.db import engine

    print(f"[phase2-migration] dialect={engine.dialect.name} verify_only={args.verify_only}")
    if not args.verify_only:
        apply_migration(engine)
        print(f"[phase2-migration] Applied {MIGRATION_VERSION}")

    errors = verify_schema(engine)
    if errors:
        for err in errors:
            print(f"[phase2-migration] ERROR: {err}", file=sys.stderr)
        return 1

    print(f"[phase2-migration] Verification PASSED ({MIGRATION_VERSION})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
