#!/usr/bin/env python3
"""
Read-only, PII-free audit for legacy MK Metals customer accounts (Phase 1 pre-deploy check).

IMPORTANT:
  - Strictly READ-ONLY: executes only SELECT COUNT(*) / aggregate queries.
  - Emits ZERO customer PII (no emails, names, phone numbers, company names, or tokens).
  - Never deletes, detaches, or modifies any database records.
  - Do NOT run against production without explicit authorization.

Usage:
  # Print the read-only SQL queries without connecting to any database:
  python scripts/audit_metals_legacy_accounts.py --sql-only

  # Run read-only aggregate audit against DATABASE_URL (with optional Phase 1 cutoff ISO timestamp):
  python scripts/audit_metals_legacy_accounts.py [--phase1-cutoff 2026-11-26T00:00:00Z] [--json]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone

from sqlalchemy import inspect, text

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:
    pass


READ_ONLY_AUDIT_SQL = """-- MK Metals Phase 1: Read-Only, PII-Free Legacy Account Audit (PostgreSQL)
-- Strictly aggregate counts and anomaly classifications; returns NO customer emails or names.
-- Replace :'phase1_cutoff' with the Phase 1 deployment UTC timestamp if desired.

-- 1. Account verification breakdown
SELECT
  COUNT(*) AS total_portal_users,
  COUNT(*) FILTER (WHERE is_active) AS active_portal_users,
  COUNT(*) FILTER (WHERE email_verified_at IS NOT NULL) AS verified_users,
  COUNT(*) FILTER (WHERE email_verified_at IS NULL) AS unverified_users
FROM portal_metals_users;

-- 2. Submissions associated with unverified accounts (and pre-account-creation claim anomalies)
SELECT
  COUNT(*) AS submissions_linked_to_unverified_users,
  COUNT(DISTINCT s.metals_user_id) AS distinct_unverified_users_with_submissions,
  COUNT(*) FILTER (
    WHERE s.created_at IS NOT NULL
      AND u.created_at IS NOT NULL
      AND s.created_at < u.created_at
  ) AS submissions_predating_unverified_account_creation,
  COUNT(DISTINCT s.metals_user_id) FILTER (
    WHERE s.created_at IS NOT NULL
      AND u.created_at IS NOT NULL
      AND s.created_at < u.created_at
  ) AS distinct_unverified_users_with_predating_submissions,
  COUNT(*) FILTER (
    WHERE LOWER(TRIM(COALESCE(s.contact_email, ''))) <> LOWER(TRIM(COALESCE(u.email, '')))
  ) AS email_mismatch_linked_submissions
FROM metals_website_submissions s
JOIN portal_metals_users u ON u.id = s.metals_user_id
WHERE u.email_verified_at IS NULL;

-- 3. Submission ownership overview (claimed vs unclaimed guest rows)
SELECT
  COUNT(*) AS total_submissions,
  COUNT(*) FILTER (WHERE metals_user_id IS NULL) AS unclaimed_guest_submissions,
  COUNT(*) FILTER (WHERE metals_user_id IS NOT NULL) AS linked_submissions
FROM metals_website_submissions;

-- 4. Legacy automatic company memberships (neutralized in Phase 1, retained non-destructively)
SELECT
  COUNT(*) AS total_memberships,
  COUNT(*) FILTER (WHERE status = 'active') AS active_memberships,
  COUNT(*) FILTER (WHERE status = 'active' AND role = 'admin') AS active_admin_memberships,
  COUNT(DISTINCT metals_user_id) FILTER (WHERE status = 'active') AS distinct_users_with_active_membership,
  COUNT(*) FILTER (
    WHERE status = 'active' AND metals_client_id IN (
      SELECT metals_client_id
      FROM portal_metals_memberships
      WHERE status = 'active'
      GROUP BY metals_client_id
      HAVING COUNT(DISTINCT metals_user_id) > 1
    )
  ) AS multi_user_company_memberships
FROM portal_metals_memberships;

-- 5. Outstanding password reset rows (pre-migration legacy plaintext check)
SELECT
  COUNT(*) AS total_password_resets,
  COUNT(*) FILTER (WHERE used_at IS NULL AND expires_at >= NOW()) AS active_unused_resets
FROM portal_metals_password_resets;
"""


def _scalar_int(conn, sql: str, params: dict | None = None) -> int:
    val = conn.execute(text(sql), params or {}).scalar()
    return int(val or 0)


def run_read_only_audit(engine, *, phase1_cutoff: str | None = None) -> dict:
    """Execute strictly read-only aggregate queries (compatible with PostgreSQL and SQLite)."""
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    pmu_cols = {c["name"] for c in insp.get_columns("portal_metals_users")} if "portal_metals_users" in tables else set()
    has_verified_col = "email_verified_at" in pmu_cols
    unverified_cond = "u.email_verified_at IS NULL" if has_verified_col else "1 = 1"
    verified_cond = "u.email_verified_at IS NOT NULL" if has_verified_col else "1 = 0"

    report: dict = {
        "audit_timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "dialect": engine.dialect.name,
        "schema_has_email_verified_at": has_verified_col,
        "phase1_cutoff": phase1_cutoff,
        "accounts": {},
        "submissions": {},
        "memberships": {},
        "anomalies": {},
    }

    with engine.connect() as conn:
        if "portal_metals_users" in tables:
            report["accounts"] = {
                "total_portal_users": _scalar_int(conn, "SELECT COUNT(*) FROM portal_metals_users"),
                "active_portal_users": _scalar_int(
                    conn, "SELECT COUNT(*) FROM portal_metals_users WHERE is_active = TRUE"
                    if engine.dialect.name == "postgresql"
                    else "SELECT COUNT(*) FROM portal_metals_users WHERE is_active = 1"
                ),
                "verified_users": _scalar_int(
                    conn, f"SELECT COUNT(*) FROM portal_metals_users u WHERE {verified_cond}"
                ),
                "unverified_users": _scalar_int(
                    conn, f"SELECT COUNT(*) FROM portal_metals_users u WHERE {unverified_cond}"
                ),
            }

        if "metals_website_submissions" in tables:
            report["submissions"] = {
                "total_submissions": _scalar_int(conn, "SELECT COUNT(*) FROM metals_website_submissions"),
                "unclaimed_guest_submissions": _scalar_int(
                    conn, "SELECT COUNT(*) FROM metals_website_submissions WHERE metals_user_id IS NULL"
                ),
                "linked_submissions": _scalar_int(
                    conn, "SELECT COUNT(*) FROM metals_website_submissions WHERE metals_user_id IS NOT NULL"
                ),
            }

        if "metals_website_submissions" in tables and "portal_metals_users" in tables:
            linked_unverified = _scalar_int(
                conn,
                f"SELECT COUNT(*) FROM metals_website_submissions s "
                f"JOIN portal_metals_users u ON u.id = s.metals_user_id "
                f"WHERE {unverified_cond}",
            )
            users_unverified_with_subs = _scalar_int(
                conn,
                f"SELECT COUNT(DISTINCT s.metals_user_id) FROM metals_website_submissions s "
                f"JOIN portal_metals_users u ON u.id = s.metals_user_id "
                f"WHERE {unverified_cond}",
            )
            predating_subs = _scalar_int(
                conn,
                f"SELECT COUNT(*) FROM metals_website_submissions s "
                f"JOIN portal_metals_users u ON u.id = s.metals_user_id "
                f"WHERE {unverified_cond} "
                f"AND s.created_at IS NOT NULL AND u.created_at IS NOT NULL "
                f"AND s.created_at < u.created_at",
            )
            predating_users = _scalar_int(
                conn,
                f"SELECT COUNT(DISTINCT s.metals_user_id) FROM metals_website_submissions s "
                f"JOIN portal_metals_users u ON u.id = s.metals_user_id "
                f"WHERE {unverified_cond} "
                f"AND s.created_at IS NOT NULL AND u.created_at IS NOT NULL "
                f"AND s.created_at < u.created_at",
            )
            email_mismatch = _scalar_int(
                conn,
                f"SELECT COUNT(*) FROM metals_website_submissions s "
                f"JOIN portal_metals_users u ON u.id = s.metals_user_id "
                f"WHERE {unverified_cond} "
                f"AND LOWER(TRIM(COALESCE(s.contact_email, ''))) <> LOWER(TRIM(COALESCE(u.email, '')))",
            )
            pre_phase1_linked = None
            if phase1_cutoff:
                pre_phase1_linked = _scalar_int(
                    conn,
                    f"SELECT COUNT(*) FROM metals_website_submissions s "
                    f"JOIN portal_metals_users u ON u.id = s.metals_user_id "
                    f"WHERE {unverified_cond} AND s.created_at < :cutoff",
                    {"cutoff": phase1_cutoff},
                )

            report["anomalies"] = {
                "submissions_linked_to_unverified_accounts": linked_unverified,
                "distinct_unverified_accounts_with_submissions": users_unverified_with_subs,
                "high_risk_submissions_predating_unverified_account_creation": predating_subs,
                "high_risk_unverified_accounts_with_predating_submissions": predating_users,
                "high_risk_email_mismatch_on_unverified_account_links": email_mismatch,
                "pre_phase1_cutoff_submissions_on_unverified_accounts": pre_phase1_linked,
            }

        if "portal_metals_memberships" in tables:
            report["memberships"] = {
                "total_memberships": _scalar_int(conn, "SELECT COUNT(*) FROM portal_metals_memberships"),
                "active_memberships": _scalar_int(
                    conn, "SELECT COUNT(*) FROM portal_metals_memberships WHERE status = 'active'"
                ),
                "active_admin_memberships": _scalar_int(
                    conn,
                    "SELECT COUNT(*) FROM portal_metals_memberships "
                    "WHERE status = 'active' AND role = 'admin'",
                ),
                "distinct_users_with_active_membership": _scalar_int(
                    conn,
                    "SELECT COUNT(DISTINCT metals_user_id) FROM portal_metals_memberships "
                    "WHERE status = 'active'",
                ),
                "shared_company_active_memberships": _scalar_int(
                    conn,
                    "SELECT COUNT(*) FROM portal_metals_memberships "
                    "WHERE status = 'active' AND metals_client_id IN ("
                    "  SELECT metals_client_id FROM portal_metals_memberships "
                    "  WHERE status = 'active' GROUP BY metals_client_id "
                    "  HAVING COUNT(DISTINCT metals_user_id) > 1"
                    ")",
                ),
            }

    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only PII-free MK Metals legacy account audit")
    parser.add_argument("--sql-only", action="store_true", help="Print PostgreSQL read-only audit SQL and exit")
    parser.add_argument("--phase1-cutoff", default=None, help="Optional UTC ISO timestamp cutoff for pre-Phase-1 check")
    parser.add_argument("--json", dest="as_json", action="store_true", help="Output JSON summary")
    args = parser.parse_args()

    if args.sql_only:
        print(READ_ONLY_AUDIT_SQL)
        return 0

    from app.db import engine

    report = run_read_only_audit(engine, phase1_cutoff=args.phase1_cutoff)
    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        print("=== MK Metals Phase 1 Read-Only Legacy Account Audit (PII-Free) ===")
        print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
