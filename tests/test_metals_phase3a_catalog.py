"""
Isolated end-to-end tests for MK Metals Phase 3A:
Product Management Foundation & Shared Catalog Libraries.

Uses an isolated temporary SQLite database (NullPool) and temporary local storage.
NEVER touches the shared PostgreSQL database.

Covers Acceptance Scenarios A through J plus:
- Migration prerequisite check & idempotency
- Cascadia Metals 2026 colour importer dry-run, apply, & idempotency
- Public vs private product media enforcement & safe FileObject reuse
"""
from __future__ import annotations

import io
import os
import tempfile
import unittest
import uuid
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.auth.security import get_current_user, get_current_user_bearer_or_query_token
from app.db import Base, get_db
from app.models.models import (
    AuditLog,
    FileObject,
    MetalsCatalogCategory,
    MetalsCatalogProduct,
    MetalsCoating,
    MetalsColour,
    MetalsConfigTemplate,
    MetalsGauge,
    MetalsMaterial,
    MetalsMaterialCoating,
    MetalsMaterialGauge,
    MetalsOptionalService,
    MetalsProductCoating,
    MetalsProductColour,
    MetalsProductGauge,
    MetalsProductMaterial,
    MetalsProductMedia,
    MetalsProductOptionDefinition,
    MetalsProductOptionValue,
    MetalsProductOptionalService,
    MetalsProductSlugHistory,
    MetalsUom,
    MetalsWebsiteSubmission,
    MetalsWebsiteSubmissionItem,
    Role,
    User,
    user_roles,
)
from app.routes.metals_catalog import router as metals_catalog_router
from app.routes.metals_catalog_libraries import router as metals_catalog_libraries_router
from app.routes.public_metals import router as public_metals_router
from app.storage.local_provider import LocalStorageProvider
from scripts.import_cascadia_colours_2026 import run_import
from scripts.run_metals_phase3_migration import (
    MIGRATION_VERSION,
    PHASE1_VERSION,
    PHASE2_VERSION,
    apply_migration,
    verify_schema,
)


def _make_user(db, *, username: str, email: str, role_name: str, permissions: dict) -> User:
    role = Role(name=role_name, permissions=permissions)
    db.add(role)
    db.flush()
    u = User(
        username=username,
        email_personal=email,
        password_hash="x",
        is_active=True,
    )
    u.roles.append(role)
    db.add(u)
    db.flush()
    return u


class MetalsPhase3ACatalogTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmpdir.name, "phase3a_test.db")
        self.storage_dir = os.path.join(self._tmpdir.name, "storage")
        os.makedirs(self.storage_dir, exist_ok=True)

        self.engine = create_engine(
            f"sqlite:///{self.db_path}",
            connect_args={"check_same_thread": False},
            poolclass=NullPool,
        )
        Base.metadata.create_all(
            bind=self.engine,
            tables=[
                User.__table__,
                Role.__table__,
                user_roles,
                FileObject.__table__,
                AuditLog.__table__,
                MetalsCatalogCategory.__table__,
                MetalsConfigTemplate.__table__,
                MetalsCatalogProduct.__table__,
                MetalsProductSlugHistory.__table__,
                MetalsProductMedia.__table__,
                MetalsMaterial.__table__,
                MetalsGauge.__table__,
                MetalsMaterialGauge.__table__,
                MetalsCoating.__table__,
                MetalsMaterialCoating.__table__,
                MetalsColour.__table__,
                MetalsUom.__table__,
                MetalsOptionalService.__table__,
                MetalsProductMaterial.__table__,
                MetalsProductGauge.__table__,
                MetalsProductCoating.__table__,
                MetalsProductColour.__table__,
                MetalsProductOptionDefinition.__table__,
                MetalsProductOptionValue.__table__,
                MetalsProductOptionalService.__table__,
                MetalsWebsiteSubmission.__table__,
                MetalsWebsiteSubmissionItem.__table__,
            ],
        )
        self.SessionLocal = sessionmaker(bind=self.engine, autocommit=False, autoflush=False)
        self.db = self.SessionLocal()

        # Users with different permission sets
        self.admin_user = _make_user(
            self.db,
            username="admin_p3a",
            email="admin@example.com",
            role_name="admin",
            permissions={},
        )
        self.editor_user = _make_user(
            self.db,
            username="editor_p3a",
            email="editor@example.com",
            role_name="catalog_editor",
            permissions={
                "metals:catalog:read": True,
                "metals:catalog:write": True,
            },
        )
        self.viewer_user = _make_user(
            self.db,
            username="viewer_p3a",
            email="viewer@example.com",
            role_name="catalog_viewer",
            permissions={"metals:catalog:read": True},
        )
        self.db.commit()

        self.current_user: User = self.admin_user
        self.local_storage = LocalStorageProvider(self.storage_dir)

        self.app = FastAPI()
        self.app.include_router(metals_catalog_router)
        self.app.include_router(metals_catalog_libraries_router)
        self.app.include_router(public_metals_router)

        def _override_db():
            sess = self.SessionLocal()
            try:
                yield sess
            finally:
                sess.close()

        def _override_user():
            from sqlalchemy.orm import joinedload
            sess = self.SessionLocal()
            try:
                u = sess.query(User).options(joinedload(User.roles)).filter(User.id == self.current_user.id).first()
                yield u
            finally:
                sess.close()

        self.app.dependency_overrides[get_db] = _override_db
        self.app.dependency_overrides[get_current_user] = _override_user
        self.app.dependency_overrides[get_current_user_bearer_or_query_token] = _override_user

        self._storage_patch = patch("app.services.metals_website.get_storage", return_value=self.local_storage)
        self._storage_patch.start()
        self._read_storage_patch = patch("app.services.file_object_read.get_storage_for_file", return_value=self.local_storage)
        self._read_storage_patch.start()

        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self._storage_patch.stop()
        self._read_storage_patch.stop()
        self.db.close()
        self.engine.dispose()
        self._tmpdir.cleanup()

    # ------------------------------------------------------------------
    # Scenario A: Quote Only product published without price
    # ------------------------------------------------------------------
    def test_scenario_a_quote_only_publish_without_price(self):
        res = self.client.post(
            "/metals/catalog/products",
            json={
                "name": "Custom Parapet Cap",
                "sales_mode": "quote_only",
                "short_description": "Architectural parapet cap fabricated to order",
            },
        )
        self.assertEqual(res.status_code, 201, res.text)
        prod = res.json()
        self.assertEqual(prod["sales_mode"], "quote_only")
        self.assertEqual(prod["lifecycle_status"], "draft")
        self.assertFalse(prod["is_published"])
        self.assertFalse(prod["is_online_purchasable"])

        pub = self.client.post(f"/metals/catalog/products/{prod['id']}/publish")
        self.assertEqual(pub.status_code, 200, pub.text)
        pub_data = pub.json()
        self.assertEqual(pub_data["lifecycle_status"], "active")
        self.assertTrue(pub_data["is_published"])
        self.assertFalse(pub_data["is_online_purchasable"])

        # Public endpoint returns it as quote_only & not online purchasable
        pub_get = self.client.get(f"/public/metals/catalog/{pub_data['slug']}")
        self.assertEqual(pub_get.status_code, 200)
        self.assertEqual(pub_get.json()["sales_mode"], "quote_only")
        self.assertFalse(pub_get.json()["is_online_purchasable"])

    # ------------------------------------------------------------------
    # Scenario B: Piece A variable length 10-100 in (boundary & step)
    # ------------------------------------------------------------------
    def test_scenario_b_piece_a_variable_length_validation(self):
        prod = self.client.post(
            "/metals/catalog/products",
            json={"name": "Piece A Trim", "sales_mode": "configurable"},
        ).json()
        pid = prod["id"]

        cfg_res = self.client.put(
            f"/metals/catalog/products/{pid}/configuration",
            json={
                "option_definitions": [
                    {
                        "code": "length",
                        "label": "Length",
                        "option_type": "variable_range",
                        "data_type": "number",
                        "unit_code": "in",
                        "is_required": True,
                        "min_value": 10,
                        "max_value": 100,
                        "step_value": 5,
                        "default_value_text": "20",
                    }
                ]
            },
        )
        self.assertEqual(cfg_res.status_code, 200, cfg_res.text)

        # Reload and confirm persisted option definition
        reloaded = self.client.get(f"/metals/catalog/products/{pid}").json()
        defs = reloaded["configuration"]["option_definitions"]
        self.assertEqual(len(defs), 1)
        self.assertEqual(defs[0]["min_value"], 10.0)
        self.assertEqual(defs[0]["max_value"], 100.0)
        self.assertEqual(defs[0]["step_value"], 5.0)

        # Boundary & step validation
        for valid_val in ("10", "55", "100"):
            v = self.client.post(f"/metals/catalog/products/{pid}/validate-selection", json={"values": {"length": valid_val}}).json()
            self.assertTrue(v["valid"], f"Expected {valid_val} to be valid: {v}")
        for invalid_val in ("9", "101", "12.5", "abc"):
            v = self.client.post(f"/metals/catalog/products/{pid}/validate-selection", json={"values": {"length": invalid_val}}).json()
            self.assertFalse(v["valid"], f"Expected {invalid_val} to be rejected")

    # ------------------------------------------------------------------
    # Scenario C: Piece B preset lengths 20, 50, 80 in
    # ------------------------------------------------------------------
    def test_scenario_c_piece_b_preset_lengths_validation(self):
        prod = self.client.post(
            "/metals/catalog/products",
            json={"name": "Piece B Panel", "sales_mode": "configurable"},
        ).json()
        pid = prod["id"]

        cfg_res = self.client.put(
            f"/metals/catalog/products/{pid}/configuration",
            json={
                "option_definitions": [
                    {
                        "code": "length",
                        "label": "Preset Length",
                        "option_type": "preset_values",
                        "data_type": "number",
                        "unit_code": "in",
                        "is_required": True,
                        "default_value_text": "20",
                        "values": [
                            {"value_text": "20", "numeric_value": 20, "label": "20 in", "is_default": True, "sort_index": 0},
                            {"value_text": "50", "numeric_value": 50, "label": "50 in", "is_default": False, "sort_index": 1},
                            {"value_text": "80", "numeric_value": 80, "label": "80 in", "is_default": False, "sort_index": 2},
                        ],
                    }
                ]
            },
        )
        self.assertEqual(cfg_res.status_code, 200, cfg_res.text)

        reloaded = self.client.get(f"/metals/catalog/products/{pid}").json()
        vals = [v["value_text"] for v in reloaded["configuration"]["option_definitions"][0]["values"]]
        self.assertEqual(vals, ["20", "50", "80"])

        for ok_val in ("20", "50", "80"):
            self.assertTrue(
                self.client.post(f"/metals/catalog/products/{pid}/validate-selection", json={"values": {"length": ok_val}}).json()["valid"]
            )
        for bad_val in ("10", "30", "60", "100"):
            self.assertFalse(
                self.client.post(f"/metals/catalog/products/{pid}/validate-selection", json={"values": {"length": bad_val}}).json()["valid"]
            )

    # ------------------------------------------------------------------
    # Scenario D & E: Multi-material connected compatibility + Cascadia collection select-all & exclude
    # ------------------------------------------------------------------
    def test_scenarios_d_and_e_connected_materials_and_cascadia_colours(self):
        # Import Cascadia 2026 into isolated SQLite DB (dry-run first, then apply)
        dry = run_import(self.db, pdf_path=None, apply=False)
        self.assertEqual(dry["total_manifest_swatches"], 104)
        self.assertEqual(dry["colours_created"], 104)

        applied = run_import(self.db, pdf_path=None, apply=True)
        self.assertEqual(applied["colours_created"], 104)

        # Idempotent second run creates 0 duplicates
        rerun = run_import(self.db, pdf_path=None, apply=True)
        self.assertEqual(rerun["colours_created"], 0)
        self.assertEqual(rerun["colours_unchanged"], 104)

        # Create explicit gauges and map ONLY compatible gauges to steel & aluminum
        g24 = self.client.post("/metals/catalog/libraries/gauges", json={"code": "24ga", "label": "24 ga"}).json()
        g032 = self.client.post("/metals/catalog/libraries/gauges", json={"code": "032-al", "label": "0.032 in Aluminum"}).json()

        summary = self.client.get("/metals/catalog/libraries/summary").json()
        steel = next(m for m in summary["materials"] if m["code"] == "prepainted-steel")
        alum = next(m for m in summary["materials"] if m["code"] == "prepainted-aluminum")
        pvdf = next(c for c in summary["coatings"] if c["code"] == "pvdf")
        smp = next(c for c in summary["coatings"] if c["code"] == "smp")

        # Explicitly configure material-gauge & material-coating compatibility
        self.client.put(
            f"/metals/catalog/libraries/materials/{steel['id']}/compatibility",
            json={"gauge_ids": [g24["id"]], "coating_ids": [pvdf["id"], smp["id"]]},
        )
        self.client.put(
            f"/metals/catalog/libraries/materials/{alum['id']}/compatibility",
            json={"gauge_ids": [g032["id"]], "coating_ids": [pvdf["id"]]},
        )

        prod = self.client.post(
            "/metals/catalog/products",
            json={"name": "Multi-Material Flashing", "sales_mode": "configurable"},
        ).json()
        pid = prod["id"]

        # Backend MUST reject invalid combination (Aluminum + 24ga Steel gauge, or Aluminum + SMP)
        bad_cfg = self.client.put(
            f"/metals/catalog/products/{pid}/configuration",
            json={
                "materials": [{"material_id": alum["id"], "is_default": True, "sort_index": 0}],
                "gauges": [{"material_id": alum["id"], "gauge_id": g24["id"], "is_default": True, "sort_index": 0}],
                "coatings": [{"material_id": alum["id"], "coating_id": smp["id"], "is_default": True, "sort_index": 0}],
            },
        )
        self.assertEqual(bad_cfg.status_code, 422)

        # Scenario E: Select all compatible Signature Colours for Steel+PVDF and Aluminum+PVDF, then exclude 2 individual colours
        sig_colours = [
            c for c in summary["colours"]
            if c["collection"] == "Signature Colours"
            and c["coating_id"] == pvdf["id"]
            and c["material_id"] in (steel["id"], alum["id"])
        ]
        self.assertEqual(len(sig_colours), 29)  # 23 steel PVDF + 6 aluminum PVDF
        kept_colours = sig_colours[:-2]  # exclude 2 individual colours

        good_cfg = self.client.put(
            f"/metals/catalog/products/{pid}/configuration",
            json={
                "materials": [
                    {"material_id": steel["id"], "is_default": True, "sort_index": 0},
                    {"material_id": alum["id"], "is_default": False, "sort_index": 1},
                ],
                "gauges": [
                    {"material_id": steel["id"], "gauge_id": g24["id"], "is_default": True, "sort_index": 0},
                    {"material_id": alum["id"], "gauge_id": g032["id"], "is_default": False, "sort_index": 1},
                ],
                "coatings": [
                    {"material_id": steel["id"], "coating_id": pvdf["id"], "is_default": True, "sort_index": 0},
                    {"material_id": alum["id"], "coating_id": pvdf["id"], "is_default": False, "sort_index": 1},
                ],
                "colours": [
                    {"colour_id": c["id"], "is_default": idx == 0, "sort_index": idx}
                    for idx, c in enumerate(kept_colours)
                ],
            },
        )
        self.assertEqual(good_cfg.status_code, 200, good_cfg.text)
        saved_cfg = good_cfg.json()["configuration"]
        self.assertEqual(len(saved_cfg["materials"]), 2)
        self.assertEqual(len(saved_cfg["colours"]), 27)

    # ------------------------------------------------------------------
    # Scenario F: Duplicate configured product safely (new identity, draft, preserved options & media)
    # ------------------------------------------------------------------
    def test_scenario_f_duplicate_product_and_safe_media_reuse(self):
        prod = self.client.post(
            "/metals/catalog/products",
            json={"name": "Standing Seam Panel", "sku": "MKM-SS-1", "sales_mode": "configurable"},
        ).json()
        pid = prod["id"]

        # Upload a public photo and a private technical PDF
        photo_res = self.client.post(
            f"/metals/catalog/products/{pid}/media",
            files={"file": ("panel.png", b"\x89PNG\r\n\x1a\nfakeimg", "image/png")},
            data={"media_kind": "photo", "is_primary": "true", "is_public": "true"},
        )
        self.assertEqual(photo_res.status_code, 201, photo_res.text)
        media_id = photo_res.json()["id"]

        pdf_res = self.client.post(
            f"/metals/catalog/products/{pid}/media",
            files={"file": ("internal-spec.pdf", b"%PDF-1.4\n%fake", "application/pdf")},
            data={"media_kind": "technical_pdf", "is_public": "false"},
        )
        self.assertEqual(pdf_res.status_code, 201, pdf_res.text)
        private_pdf_id = pdf_res.json()["id"]

        # Add an option definition
        self.client.put(
            f"/metals/catalog/products/{pid}/configuration",
            json={
                "option_definitions": [
                    {
                        "code": "length",
                        "label": "Panel Length",
                        "option_type": "variable_range",
                        "min_value": 12,
                        "max_value": 240,
                        "step_value": 1,
                    }
                ]
            },
        )
        self.client.post(f"/metals/catalog/products/{pid}/publish")

        # Verify private PDF is blocked (404) on public endpoint even when product is published
        self.assertEqual(
            self.client.get(f"/public/metals/catalog/products/{pid}/media/{private_pdf_id}").status_code,
            404,
        )
        # Verify public photo works with nosniff header
        pub_photo = self.client.get(f"/public/metals/catalog/products/{pid}/media/{media_id}")
        self.assertEqual(pub_photo.status_code, 200)
        self.assertEqual(pub_photo.headers.get("x-content-type-options"), "nosniff")

        # Duplicate product
        dup = self.client.post(f"/metals/catalog/products/{pid}/duplicate")
        self.assertEqual(dup.status_code, 201, dup.text)
        dup_data = dup.json()
        self.assertNotEqual(dup_data["id"], pid)
        self.assertNotEqual(dup_data["slug"], prod["slug"])
        self.assertIsNone(dup_data["sku"])
        self.assertEqual(dup_data["lifecycle_status"], "draft")
        self.assertFalse(dup_data["is_published"])
        self.assertEqual(len(dup_data["configuration"]["option_definitions"]), 1)
        self.assertEqual(len(dup_data["media"]), 2)

        # Removing media from clone MUST NOT break original product's shared FileObject
        clone_photo_id = next(m["id"] for m in dup_data["media"] if m["media_kind"] == "photo")
        del_res = self.client.delete(f"/metals/catalog/products/{dup_data['id']}/media/{clone_photo_id}")
        self.assertEqual(del_res.status_code, 200)
        self.assertTrue(del_res.json()["file_object_still_referenced"])
        # Original product's public image still streams cleanly!
        self.assertEqual(
            self.client.get(f"/public/metals/catalog/products/{pid}/image").status_code,
            200,
        )

    # ------------------------------------------------------------------
    # Scenario G: Archive published product preserving historical submission refs
    # ------------------------------------------------------------------
    def test_scenario_g_archive_preserves_submission_references(self):
        prod = self.client.post(
            "/metals/catalog/products",
            json={"name": "Drip Edge 2in", "sales_mode": "quote_only"},
        ).json()
        pid = prod["id"]
        self.client.post(f"/metals/catalog/products/{pid}/publish")

        # Attach a historical MetalsWebsiteSubmissionItem referencing this product
        sub = MetalsWebsiteSubmission(
            submission_code="MKM-TEST-001",
            kind="estimate",
            status="new",
            contact_name="Jane Builder",
            contact_email="jane@builder.com",
        )
        self.db.add(sub)
        self.db.flush()
        item = MetalsWebsiteSubmissionItem(
            submission_id=sub.id,
            catalog_product_id=uuid.UUID(pid),
            description="Drip Edge 2in",
            quantity=10,
        )
        self.db.add(item)
        self.db.commit()

        # Hard delete is blocked with 409
        self.assertEqual(self.client.delete(f"/metals/catalog/products/{pid}").status_code, 409)

        # Archive succeeds non-destructively & hides from public catalog
        arch = self.client.post(f"/metals/catalog/products/{pid}/archive")
        self.assertEqual(arch.status_code, 200)
        self.assertEqual(arch.json()["lifecycle_status"], "archived")
        self.assertFalse(arch.json()["is_published"])
        self.assertEqual(self.client.get(f"/public/metals/catalog/{prod['slug']}").status_code, 404)

        # Historical submission item still references catalog_product_id intact
        self.db.expire_all()
        ref = self.db.query(MetalsWebsiteSubmissionItem).filter(MetalsWebsiteSubmissionItem.id == item.id).first()
        self.assertIsNotNone(ref)
        self.assertEqual(str(ref.catalog_product_id), pid)

    # ------------------------------------------------------------------
    # Scenario H: Rename published product slug preserving legacy URL compatibility
    # ------------------------------------------------------------------
    def test_scenario_h_slug_change_preserves_legacy_url(self):
        prod = self.client.post(
            "/metals/catalog/products",
            json={"name": "Z-Bar Classic", "slug": "z-bar-classic"},
        ).json()
        pid = prod["id"]
        self.client.post(f"/metals/catalog/products/{pid}/publish")

        upd = self.client.put(
            f"/metals/catalog/products/{pid}",
            json={"slug": "z-bar-architectural"},
        )
        self.assertEqual(upd.status_code, 200)
        self.assertEqual(upd.json()["slug"], "z-bar-architectural")
        self.assertIn("z-bar-classic", upd.json()["slug_history"])

        # Both new slug AND legacy slug resolve on public API
        new_res = self.client.get("/public/metals/catalog/z-bar-architectural")
        self.assertEqual(new_res.status_code, 200)
        self.assertEqual(new_res.json()["id"], pid)

        old_res = self.client.get("/public/metals/catalog/z-bar-classic")
        self.assertEqual(old_res.status_code, 200)
        self.assertEqual(old_res.json()["id"], pid)
        self.assertEqual(old_res.json()["canonical_slug"], "z-bar-architectural")
        self.assertEqual(old_res.json()["redirected_from_slug"], "z-bar-classic")

    # ------------------------------------------------------------------
    # Scenario I: Unauthorized publishing & library modification denied (403)
    # ------------------------------------------------------------------
    def test_scenario_i_rbac_denies_unauthorized_publish_and_library_edits(self):
        # Editor (has read + write, NO publish and NO settings:write)
        self.current_user = self.editor_user
        prod_res = self.client.post("/metals/catalog/products", json={"name": "Editor Draft"})
        self.assertEqual(prod_res.status_code, 201)
        pid = prod_res.json()["id"]

        # Editor CANNOT publish
        self.assertEqual(self.client.post(f"/metals/catalog/products/{pid}/publish").status_code, 403)
        # Editor CANNOT archive
        self.assertEqual(self.client.post(f"/metals/catalog/products/{pid}/archive").status_code, 403)
        # Editor CANNOT modify shared libraries
        self.assertEqual(
            self.client.post("/metals/catalog/libraries/materials", json={"name": "Copper"}).status_code,
            403,
        )

        # Viewer (read only) CANNOT create products
        self.current_user = self.viewer_user
        self.assertEqual(
            self.client.post("/metals/catalog/products", json={"name": "Nope"}).status_code,
            403,
        )

    # ------------------------------------------------------------------
    # Scenario J: Existing catalog products remain visible with original images & quote links
    # ------------------------------------------------------------------
    def test_scenario_j_existing_products_remain_visible(self):
        cat = MetalsCatalogCategory(slug="flashings", name="Flashings", is_published=True)
        self.db.add(cat)
        self.db.flush()
        legacy = MetalsCatalogProduct(
            category_id=cat.id,
            slug="j-channel",
            name="J-Channel",
            short_description="Legacy J-Channel",
            specs={"gauges": ["24 ga"]},
            image_url="/assets/j-channel.jpg",
            is_published=True,
            lifecycle_status="active",
            sales_mode="quote_only",
        )
        self.db.add(legacy)
        self.db.commit()

        pub_list = self.client.get("/public/metals/catalog")
        self.assertEqual(pub_list.status_code, 200)
        items = pub_list.json()["items"]
        match = next((x for x in items if x["slug"] == "j-channel"), None)
        self.assertIsNotNone(match)
        self.assertEqual(match["image_url"], "/assets/j-channel.jpg")
        self.assertEqual(match["sales_mode"], "quote_only")
        self.assertFalse(match["is_online_purchasable"])

    # ------------------------------------------------------------------
    # Canonical UOMs: seeded on summary, write endpoints locked
    # ------------------------------------------------------------------
    def test_canonical_uoms_seeded_and_writes_locked(self):
        from app.services.metals_canonical_uoms import CANONICAL_METALS_UOM_CODES

        # Custom non-canonical row should be deactivated by ensure
        self.db.add(
            MetalsUom(
                code="custom-box",
                label="Custom Box",
                symbol="box",
                sort_index=999,
                is_active=True,
            )
        )
        self.db.commit()

        summary = self.client.get("/metals/catalog/libraries/summary")
        self.assertEqual(summary.status_code, 200, summary.text)
        uoms = summary.json()["uoms"]
        codes = {u["code"] for u in uoms}
        self.assertEqual(codes, set(CANONICAL_METALS_UOM_CODES))
        self.assertTrue(all(u["is_active"] for u in uoms))

        # Writes are locked even for admin/settings-write
        self.assertEqual(
            self.client.post(
                "/metals/catalog/libraries/uoms",
                json={"name": "Litre", "label": "Litre", "code": "l"},
            ).status_code,
            403,
        )
        any_id = uoms[0]["id"]
        self.assertEqual(
            self.client.put(
                f"/metals/catalog/libraries/uoms/{any_id}",
                json={"label": "Hacked", "code": uoms[0]["code"]},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete(f"/metals/catalog/libraries/uoms/{any_id}").status_code,
            403,
        )

        # Non-canonical remains in DB but inactive
        self.db.expire_all()
        custom = self.db.query(MetalsUom).filter(MetalsUom.code == "custom-box").first()
        self.assertIsNotNone(custom)
        self.assertFalse(custom.is_active)

    # ------------------------------------------------------------------
    # Migration runner prerequisite & idempotency check (isolated SQLite)
    # ------------------------------------------------------------------
    def test_phase3a_migration_prerequisites_and_idempotency(self):
        mig_path = os.path.join(self._tmpdir.name, "mig_test.db")
        mig_engine = create_engine(f"sqlite:///{mig_path}", poolclass=NullPool)
        try:
            with mig_engine.begin() as conn:
                conn.execute(text("CREATE TABLE schema_migrations (version VARCHAR(120) PRIMARY KEY, description TEXT, applied_at DATETIME DEFAULT CURRENT_TIMESTAMP)"))
                conn.execute(text("CREATE TABLE file_objects (id CHAR(36) PRIMARY KEY)"))
                conn.execute(text("CREATE TABLE users (id CHAR(36) PRIMARY KEY)"))
                conn.execute(text("CREATE TABLE metals_catalog_categories (id CHAR(36) PRIMARY KEY, slug VARCHAR(100) UNIQUE, name VARCHAR(255), description TEXT, sort_index INTEGER DEFAULT 0, is_published BOOLEAN DEFAULT 1, created_at DATETIME, updated_at DATETIME)"))
                conn.execute(text("CREATE TABLE metals_catalog_products (id CHAR(36) PRIMARY KEY, category_id CHAR(36), slug VARCHAR(150) UNIQUE, name VARCHAR(255), short_description VARCHAR(500), description TEXT, specs JSON, image_url VARCHAR(1024), image_file_object_id CHAR(36), is_published BOOLEAN DEFAULT 0, sort_index INTEGER DEFAULT 0, created_at DATETIME, updated_at DATETIME)"))

            # Fails without Phase 1 & 2 prerequisites
            with self.assertRaises(RuntimeError):
                apply_migration(mig_engine)

            # Seed Phase 1 & 2 records + a legacy published product
            with mig_engine.begin() as conn:
                conn.execute(text("INSERT INTO schema_migrations (version, description) VALUES (:v, 'p1')"), {"v": PHASE1_VERSION})
                conn.execute(text("INSERT INTO schema_migrations (version, description) VALUES (:v, 'p2')"), {"v": PHASE2_VERSION})
                conn.execute(text("INSERT INTO metals_catalog_products (id, slug, name, is_published) VALUES ('11111111-1111-1111-1111-111111111111', 'legacy-z', 'Legacy Z', 1)"))

            # Apply twice (idempotency)
            apply_migration(mig_engine)
            apply_migration(mig_engine)
            self.assertEqual(verify_schema(mig_engine), [])

            # Verify legacy published product backfilled to active + quote_only + not online purchasable
            with mig_engine.connect() as conn:
                row = conn.execute(
                    text("SELECT lifecycle_status, sales_mode, is_online_purchasable FROM metals_catalog_products WHERE slug = 'legacy-z'")
                ).fetchone()
                self.assertEqual(tuple(row), ("active", "quote_only", 0))
        finally:
            mig_engine.dispose()


if __name__ == "__main__":
    unittest.main()
