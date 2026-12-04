#!/usr/bin/env python3
"""Apply canonical metals UOM seed migration (PostgreSQL) or ensure via ORM."""
from __future__ import annotations

import argparse
import os
import sys

from sqlalchemy import create_engine, text

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:
    pass

MIGRATION_VERSION = "2026_12_metals_canonical_uoms"
SQL_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "migrations",
    f"{MIGRATION_VERSION}.sql",
)


def apply_sql(engine) -> None:
    with open(SQL_PATH, "r", encoding="utf-8") as f:
        sql = f.read()
    with engine.begin() as conn:
        conn.execute(text(sql))


def apply_orm(engine) -> dict:
    from sqlalchemy.orm import sessionmaker

    from app.services.metals_canonical_uoms import ensure_canonical_metals_uoms

    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = SessionLocal()
    try:
        return ensure_canonical_metals_uoms(db)
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed canonical metals UOMs")
    parser.add_argument(
        "--orm-only",
        action="store_true",
        help="Use ORM ensure helper instead of SQL file (works on SQLite too)",
    )
    args = parser.parse_args()

    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL is required", file=sys.stderr)
        return 1

    engine = create_engine(database_url)
    if args.orm_only or database_url.startswith("sqlite"):
        result = apply_orm(engine)
        print(f"Canonical UOMs ensured via ORM: {result}")
    else:
        apply_sql(engine)
        print(f"Applied {MIGRATION_VERSION}.sql")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
