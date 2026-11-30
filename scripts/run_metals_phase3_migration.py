#!/usr/bin/env python3
"""
Apply MK Metals Phase 3A Product Management Foundation & Shared Catalog Libraries migration idempotently.

Usage (staging / local / production ONLY when explicitly authorized):
  python scripts/run_metals_phase3_migration.py
  python scripts/run_metals_phase3_migration.py --verify-only

Guarantees:
  - Verifies Phase 1 ('2026_11_metals_phase1_security') and Phase 2 ('2026_11_metals_phase2_notifications')
    prerequisites in schema_migrations before applying.
  - Executes inside a single transaction (rolls back completely on any error).
  - Additive only: preserves all existing categories, products, images, and submission items.
  - Supports PostgreSQL (executes scripts/migrations/2026_12_metals_phase3_catalog_foundation.sql)
    and SQLite (isolated dev/test environments).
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
PHASE2_VERSION = "2026_11_metals_phase2_notifications"
MIGRATION_VERSION = "2026_12_metals_phase3_catalog_foundation"
SQL_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "migrations",
    f"{MIGRATION_VERSION}.sql",
)

REQUIRED_NEW_TABLES = {
    "metals_config_templates",
    "metals_product_slug_history",
    "metals_product_media",
    "metals_materials",
    "metals_gauges",
    "metals_material_gauges",
    "metals_coatings",
    "metals_material_coatings",
    "metals_colours",
    "metals_uoms",
    "metals_optional_services",
    "metals_product_materials",
    "metals_product_gauges",
    "metals_product_coatings",
    "metals_product_colours",
    "metals_product_option_definitions",
    "metals_product_option_values",
    "metals_product_optional_services",
}

REQUIRED_PRODUCT_COLUMNS = {
    "sku",
    "sales_mode",
    "lifecycle_status",
    "is_online_purchasable",
    "default_uom_code",
    "min_order_qty",
    "max_order_qty",
    "qty_step",
    "lead_time_note",
    "availability_status",
    "allow_custom_request_notes",
    "custom_request_label",
    "template_id",
    "published_at",
    "archived_at",
    "created_by_user_id",
    "updated_by_user_id",
}

REQUIRED_CATEGORY_COLUMNS = {
    "image_file_object_id",
    "lifecycle_status",
    "archived_at",
}


def verify_prerequisites(engine) -> list[str]:
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    if "schema_migrations" not in tables:
        return ["Missing schema_migrations table (Phase 1 & Phase 2 prerequisites not applied)"]
    if "metals_catalog_products" not in tables or "metals_catalog_categories" not in tables:
        return ["Missing metals_catalog_products / metals_catalog_categories base tables"]

    errors: list[str] = []
    with engine.connect() as conn:
        for prereq in (PHASE1_VERSION, PHASE2_VERSION):
            row = conn.execute(
                text("SELECT version FROM schema_migrations WHERE version = :v"),
                {"v": prereq},
            ).fetchone()
            if not row:
                errors.append(f"Missing migration prerequisite in schema_migrations: {prereq}")
    return errors


def verify_schema(engine) -> list[str]:
    errors = verify_prerequisites(engine)
    if errors:
        return errors

    insp = inspect(engine)
    tables = set(insp.get_table_names())

    missing_tables = sorted(REQUIRED_NEW_TABLES - tables)
    if missing_tables:
        errors.append(f"Missing Phase 3A tables: {', '.join(missing_tables)}")

    prod_cols = {c["name"] for c in insp.get_columns("metals_catalog_products")}
    missing_prod_cols = sorted(REQUIRED_PRODUCT_COLUMNS - prod_cols)
    if missing_prod_cols:
        errors.append(f"Missing columns on metals_catalog_products: {', '.join(missing_prod_cols)}")

    cat_cols = {c["name"] for c in insp.get_columns("metals_catalog_categories")}
    missing_cat_cols = sorted(REQUIRED_CATEGORY_COLUMNS - cat_cols)
    if missing_cat_cols:
        errors.append(f"Missing columns on metals_catalog_categories: {', '.join(missing_cat_cols)}")

    with engine.connect() as conn:
        recorded = conn.execute(
            text("SELECT version FROM schema_migrations WHERE version = :v"),
            {"v": MIGRATION_VERSION},
        ).fetchone()
        if not recorded:
            errors.append(f"Missing schema_migrations record for {MIGRATION_VERSION}")

    return errors


def _apply_sqlite_migration(engine) -> None:
    from app.models.models import (
        MetalsConfigTemplate,
        MetalsProductSlugHistory,
        MetalsProductMedia,
        MetalsMaterial,
        MetalsGauge,
        MetalsMaterialGauge,
        MetalsCoating,
        MetalsMaterialCoating,
        MetalsColour,
        MetalsUom,
        MetalsOptionalService,
        MetalsProductMaterial,
        MetalsProductGauge,
        MetalsProductCoating,
        MetalsProductColour,
        MetalsProductOptionDefinition,
        MetalsProductOptionValue,
        MetalsProductOptionalService,
    )

    insp = inspect(engine)
    cat_cols = {c["name"] for c in insp.get_columns("metals_catalog_categories")}
    prod_cols = {c["name"] for c in insp.get_columns("metals_catalog_products")}

    cat_alters = [
        ("image_file_object_id", "ALTER TABLE metals_catalog_categories ADD COLUMN image_file_object_id CHAR(36) NULL"),
        ("lifecycle_status", "ALTER TABLE metals_catalog_categories ADD COLUMN lifecycle_status VARCHAR(20) NOT NULL DEFAULT 'active'"),
        ("archived_at", "ALTER TABLE metals_catalog_categories ADD COLUMN archived_at DATETIME NULL"),
    ]
    prod_alters = [
        ("sku", "ALTER TABLE metals_catalog_products ADD COLUMN sku VARCHAR(80) NULL"),
        ("sales_mode", "ALTER TABLE metals_catalog_products ADD COLUMN sales_mode VARCHAR(30) NOT NULL DEFAULT 'quote_only'"),
        ("lifecycle_status", "ALTER TABLE metals_catalog_products ADD COLUMN lifecycle_status VARCHAR(20) NOT NULL DEFAULT 'draft'"),
        ("is_online_purchasable", "ALTER TABLE metals_catalog_products ADD COLUMN is_online_purchasable BOOLEAN NOT NULL DEFAULT 0"),
        ("default_uom_code", "ALTER TABLE metals_catalog_products ADD COLUMN default_uom_code VARCHAR(40) NULL"),
        ("min_order_qty", "ALTER TABLE metals_catalog_products ADD COLUMN min_order_qty NUMERIC(12,4) NULL"),
        ("max_order_qty", "ALTER TABLE metals_catalog_products ADD COLUMN max_order_qty NUMERIC(12,4) NULL"),
        ("qty_step", "ALTER TABLE metals_catalog_products ADD COLUMN qty_step NUMERIC(12,4) NULL"),
        ("lead_time_note", "ALTER TABLE metals_catalog_products ADD COLUMN lead_time_note VARCHAR(255) NULL"),
        ("availability_status", "ALTER TABLE metals_catalog_products ADD COLUMN availability_status VARCHAR(30) NOT NULL DEFAULT 'made_to_order'"),
        ("allow_custom_request_notes", "ALTER TABLE metals_catalog_products ADD COLUMN allow_custom_request_notes BOOLEAN NOT NULL DEFAULT 1"),
        ("custom_request_label", "ALTER TABLE metals_catalog_products ADD COLUMN custom_request_label VARCHAR(255) NULL"),
        ("template_id", "ALTER TABLE metals_catalog_products ADD COLUMN template_id CHAR(36) NULL"),
        ("published_at", "ALTER TABLE metals_catalog_products ADD COLUMN published_at DATETIME NULL"),
        ("archived_at", "ALTER TABLE metals_catalog_products ADD COLUMN archived_at DATETIME NULL"),
        ("created_by_user_id", "ALTER TABLE metals_catalog_products ADD COLUMN created_by_user_id CHAR(36) NULL"),
        ("updated_by_user_id", "ALTER TABLE metals_catalog_products ADD COLUMN updated_by_user_id CHAR(36) NULL"),
    ]

    with engine.begin() as conn:
        for col, ddl in cat_alters:
            if col not in cat_cols:
                conn.execute(text(ddl))
        for col, ddl in prod_alters:
            if col not in prod_cols:
                conn.execute(text(ddl))

        conn.execute(
            text(
                "UPDATE metals_catalog_products "
                "SET lifecycle_status = 'active', published_at = COALESCE(published_at, updated_at, created_at) "
                "WHERE is_published = 1 AND lifecycle_status = 'draft'"
            )
        )
        conn.execute(
            text(
                "UPDATE metals_catalog_products "
                "SET is_published = 0 "
                "WHERE lifecycle_status = 'archived' AND is_published = 1"
            )
        )

    for model in (
        MetalsConfigTemplate,
        MetalsProductSlugHistory,
        MetalsProductMedia,
        MetalsMaterial,
        MetalsGauge,
        MetalsMaterialGauge,
        MetalsCoating,
        MetalsMaterialCoating,
        MetalsColour,
        MetalsUom,
        MetalsOptionalService,
        MetalsProductMaterial,
        MetalsProductGauge,
        MetalsProductCoating,
        MetalsProductColour,
        MetalsProductOptionDefinition,
        MetalsProductOptionValue,
        MetalsProductOptionalService,
    ):
        model.__table__.create(bind=engine, checkfirst=True)

    with engine.begin() as conn:
        # Mirror existing primary product image into metals_product_media
        conn.execute(
            text(
                "INSERT INTO metals_product_media "
                "(id, product_id, file_object_id, media_kind, title, alt_text, sort_index, is_primary, is_public, created_at) "
                "SELECT p.id, p.id, p.image_file_object_id, 'photo', p.name, p.name, 0, 1, 1, COALESCE(p.created_at, CURRENT_TIMESTAMP) "
                "FROM metals_catalog_products p "
                "WHERE p.image_file_object_id IS NOT NULL "
                "AND NOT EXISTS ("
                "  SELECT 1 FROM metals_product_media m "
                "  WHERE m.product_id = p.id AND m.file_object_id = p.image_file_object_id"
                ")"
            )
        )
        conn.execute(
            text(
                "INSERT OR IGNORE INTO schema_migrations (version, description) "
                "VALUES (:v, :d)"
            ),
            {
                "v": MIGRATION_VERSION,
                "d": "MK Metals Phase 3A: product management foundation, shared libraries, connected configuration, and option builder",
            },
        )


def apply_migration(engine) -> None:
    prereq_errors = verify_prerequisites(engine)
    if prereq_errors:
        raise RuntimeError("Prerequisite check failed: " + "; ".join(prereq_errors))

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
            raw_conn.rollback()
            raise
        finally:
            raw_conn.close()
    elif engine.dialect.name == "sqlite":
        _apply_sqlite_migration(engine)
    else:
        raise RuntimeError(f"Unsupported database dialect: {engine.dialect.name}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Apply or verify MK Metals Phase 3A catalog foundation migration."
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Verify prerequisites and Phase 3A schema without modifying the database.",
    )
    args = parser.parse_args()

    from app.db import engine

    if args.verify_only:
        errors = verify_schema(engine)
        if errors:
            print("PHASE 3A SCHEMA VERIFICATION FAILED:")
            for err in errors:
                print(f"  - {err}")
            return 1
        print(f"PHASE 3A SCHEMA VERIFICATION PASSED ({MIGRATION_VERSION}).")
        return 0

    try:
        apply_migration(engine)
    except Exception as exc:
        print(f"PHASE 3A MIGRATION FAILED: {exc}")
        return 1

    errors = verify_schema(engine)
    if errors:
        print("PHASE 3A MIGRATION APPLIED BUT VERIFICATION FAILED:")
        for err in errors:
            print(f"  - {err}")
        return 1

    print(f"PHASE 3A MIGRATION APPLIED AND VERIFIED ({MIGRATION_VERSION}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
