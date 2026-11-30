#!/usr/bin/env python3
"""
Idempotent Cascadia Metals 2026 Colour Selection Guide importer.

Source of truth: Official Cascadia Metals "Colour Selection Guide — Edition 2026" (6-page PDF).
Contains 104 official catalogue swatches across 7 sections:
  - Page 2: Signature Colours — PVDF (Prepainted Steel) [23 swatches, with printed SRI]
  - Page 2: Signature Colours — PVDF (Prepainted Aluminum) [6 swatches]
  - Page 3: Classic Colours — SMP (Prepainted Steel) [43 swatches; Appliance White noted as Polyester]
  - Page 4: Printed Series — PVDF (Steel) [16 swatches]
  - Page 4: Printed Series — SMP (Steel) [6 swatches]
  - Page 5: TEX Series — SMP (Prepainted Textured Steel) [6 swatches]
  - Page 5: RHEINZINK — Zinc (prePATINA & GRANUM EXTRA) [4 swatches]

Guarantees:
  - NEVER writes to the database unless --apply is explicitly passed (safe dry-run by default).
  - Stable, deterministic import_key per (material, coating, collection, name) without relying on
    unavailable manufacturer codes.
  - NEVER invents HEX values, manufacturer codes, prices, SRI values, or gauge availability.
  - Extracts swatch PNG tiles from the PDF when --pdf <path> is provided and PyMuPDF + Pillow are
    available; sets needs_swatch_review=True whenever swatch extraction is unavailable or uncertain.
  - Fully idempotent: re-running updates metadata cleanly without creating duplicates.

Usage:
  python scripts/import_cascadia_colours_2026.py --dry-run
  python scripts/import_cascadia_colours_2026.py --dry-run --pdf "path/to/colour-selection-guide-2026.pdf"
  python scripts/import_cascadia_colours_2026.py --apply --pdf "path/to/colour-selection-guide-2026.pdf"
"""
from __future__ import annotations

import argparse
import io
import os
import re
import sys
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:
    pass


def _slug(val: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (val or "").strip().lower()).strip("-") or "item"


@dataclass(frozen=True)
class CascadiaSwatchSpec:
    name: str
    collection: str
    material_code: str
    coating_code: str
    page: int
    section_key: str
    row_idx: int
    col_idx: int
    sri_value: Optional[str] = None
    finish_note: Optional[str] = None

    @property
    def import_key(self) -> str:
        return (
            f"cascadia-2026:{self.material_code}:{self.coating_code}:"
            f"{_slug(self.collection)}:{_slug(self.name)}"
        )

    @property
    def source_reference(self) -> str:
        return f"Cascadia Metals Colour Selection Guide 2026 (p.{self.page}, {self.collection})"


CASCADIA_MATERIALS = [
    ("prepainted-steel", "Prepainted Steel", "Cascadia Metals prepainted steel substrate", 10),
    ("prepainted-aluminum", "Prepainted Aluminum", "Cascadia Metals prepainted aluminum substrate", 20),
    ("zinc", "Zinc (RHEINZINK)", "RHEINZINK architectural titanium-zinc", 30),
]

CASCADIA_COATINGS = [
    ("pvdf", "PVDF", "Cascadia Metals", "PVDF (40-Year Limited Warranty)", 10),
    ("smp", "SMP", "Cascadia Metals", "SMP (40-Year Limited Warranty)", 20),
    ("polyester", "Polyester", "Cascadia Metals", "Polyester (Appliance White)", 30),
    ("smp-textured", "SMP Textured (TEX Series)", "Cascadia Metals", "Textured SMP", 40),
    ("rheinzink-prepatina", "RHEINZINK prePATINA", "RHEINZINK", "prePATINA", 50),
    ("rheinzink-granum-extra", "RHEINZINK GRANUM EXTRA", "RHEINZINK", "GRANUM EXTRA", 60),
]

# Explicit material <-> coating compatibility strictly from the 2026 PDF (no invented gauges!)
CASCADIA_MATERIAL_COATINGS = [
    ("prepainted-steel", "pvdf"),
    ("prepainted-steel", "smp"),
    ("prepainted-steel", "polyester"),
    ("prepainted-steel", "smp-textured"),
    ("prepainted-aluminum", "pvdf"),
    ("zinc", "rheinzink-prepatina"),
    ("zinc", "rheinzink-granum-extra"),
]

# Normalized page-grid swatch crop rectangles (x0, y0, w, h, dx, dy) at 1275x1650 (150 DPI)
# Fractions of page width/height so extraction is DPI-independent.
SECTION_GRID_LAYOUTS: Dict[str, Dict[str, float]] = {
    "p2_pvdf_steel": {"x0": 0.035, "y0": 0.120, "w": 0.150, "h": 0.064, "dx": 0.194, "dy": 0.100},
    "p2_pvdf_aluminum": {"x0": 0.035, "y0": 0.718, "w": 0.150, "h": 0.064, "dx": 0.194, "dy": 0.100},
    "p3_smp_steel": {"x0": 0.028, "y0": 0.116, "w": 0.154, "h": 0.064, "dx": 0.195, "dy": 0.0935},
    "p4_printed_pvdf": {"x0": 0.035, "y0": 0.118, "w": 0.196, "h": 0.092, "dx": 0.244, "dy": 0.133},
    "p4_printed_smp": {"x0": 0.035, "y0": 0.716, "w": 0.196, "h": 0.092, "dx": 0.244, "dy": 0.133},
    "p5_tex_smp": {"x0": 0.032, "y0": 0.118, "w": 0.152, "h": 0.064, "dx": 0.194, "dy": 0.100},
    "p5_rheinzink": {"x0": 0.032, "y0": 0.480, "w": 0.152, "h": 0.064, "dx": 0.194, "dy": 0.100},
}


def build_cascadia_2026_manifest() -> List[CascadiaSwatchSpec]:
    items: List[CascadiaSwatchSpec] = []

    # Page 2 — Signature Colours: PVDF (Prepainted Steel) [23 swatches]
    p2_steel = [
        ("Regal White", "78", None),
        ("Parchment", "58", None),
        ("Sierra Tan", "58", None),
        ("Champagne Metallic", "49", "Metallic; batch-sensitive and directional"),
        ("Mocha", "35", None),
        ("Weathered Copper", "27", None),
        ("Bronze", "25", None),
        ("Dark Bronze", "27", None),
        ("Copper Penny", "42", "Metallic; batch-sensitive and directional"),
        ("Terra Cotta", "42", None),
        ("Colonial Red", "34", None),
        ("Retro Red", "25", None),
        ("Hemlock Green", "37", None),
        ("Forest Green", "30", None),
        ("Hartford Green", "27", None),
        ("Twilight Blue", "25", None),
        ("Regal Blue", "25", None),
        ("Silver Metallic", "58", "Metallic; batch-sensitive and directional"),
        ("Old Town Grey", "42", None),
        ("Weathered Zinc", "40", "Metallic; batch-sensitive and directional"),
        ("Old Zinc Grey", "40", None),
        ("Slate Grey", "30", None),
        ("Black", "24", None),
    ]
    for idx, (name, sri, note) in enumerate(p2_steel):
        items.append(
            CascadiaSwatchSpec(
                name=name,
                collection="Signature Colours",
                material_code="prepainted-steel",
                coating_code="pvdf",
                page=2,
                section_key="p2_pvdf_steel",
                row_idx=idx // 5,
                col_idx=idx % 5,
                sri_value=sri,
                finish_note=note,
            )
        )

    # Page 2 — Signature Colours: PVDF (Prepainted Aluminum) [6 swatches]
    p2_alum = [
        ("Polar White", None),
        ("Weathered Zinc", "Metallic; batch-sensitive and directional"),
        ("Dark Bronze", None),
        ("Slate Grey", None),
        ("Charcoal", None),
        ("Black", None),
    ]
    for idx, (name, note) in enumerate(p2_alum):
        items.append(
            CascadiaSwatchSpec(
                name=name,
                collection="Signature Colours",
                material_code="prepainted-aluminum",
                coating_code="pvdf",
                page=2,
                section_key="p2_pvdf_aluminum",
                row_idx=idx // 5,
                col_idx=idx % 5,
                sri_value=None,
                finish_note=note,
            )
        )

    # Page 3 — Classic Colours: SMP (Prepainted Steel) [43 swatches]
    p3_classic = [
        "Bright White", "Polar White", "Appliance White", "Cambridge White", "White-White",
        "Bone White", "Surf White", "Cashmere", "Antique Linen", "Wicker",
        "Tan", "Briarwood Tan", "Buckskin", "Gold", "Pebblestone",
        "Stone Grey", "Regent Grey", "Charcoal", "Iron Ore", "Dark Graphite",
        "Dusk Black", "Black", "Metro Brown", "Coffee Brown", "Dark Brown",
        "Mist Green", "Sage Green", "Turquoise", "Pacific Turquoise", "Deep Water Green",
        "Forest Green", "Spruce Green", "Melchers Green", "Dark Green", "Bright Red",
        "Tile Red", "Dark Red", "Burgundy", "Sapphire Blue", "Royal Blue",
        "Slate Blue", "Heron Blue", "Labrador Blue",
    ]
    for idx, name in enumerate(p3_classic):
        coating = "polyester" if name == "Appliance White" else "smp"
        note = "Polyester finish per 2026 guide" if name == "Appliance White" else None
        items.append(
            CascadiaSwatchSpec(
                name=name,
                collection="Classic Colours",
                material_code="prepainted-steel",
                coating_code=coating,
                page=3,
                section_key="p3_smp_steel",
                row_idx=idx // 5,
                col_idx=idx % 5,
                sri_value=None,
                finish_note=note,
            )
        )

    # Page 4 — Printed Series: PVDF (Steel) [16 swatches]
    p4_pvdf = [
        "Saddle", "Frontier", "Acorn", "Gunstock",
        "Espresso", "Durango", "Homestead", "Autumn",
        "Birch", "Ponderosa", "Canyon", "Barnboard",
        "Light Zinc", "Dark Zinc", "Rustic Red", "Aged Copper",
    ]
    for idx, name in enumerate(p4_pvdf):
        items.append(
            CascadiaSwatchSpec(
                name=name,
                collection="Printed Series",
                material_code="prepainted-steel",
                coating_code="pvdf",
                page=4,
                section_key="p4_printed_pvdf",
                row_idx=idx // 4,
                col_idx=idx % 4,
                sri_value=None,
                finish_note="Printed Series; batch-sensitive and directional",
            )
        )

    # Page 4 — Printed Series: SMP (Steel) [6 swatches]
    p4_smp = ["Light Pine", "Knotty Pine", "Ash Wood", "Mesquite", "Corten", "Concrete"]
    for idx, name in enumerate(p4_smp):
        items.append(
            CascadiaSwatchSpec(
                name=name,
                collection="Printed Series",
                material_code="prepainted-steel",
                coating_code="smp",
                page=4,
                section_key="p4_printed_smp",
                row_idx=idx // 4,
                col_idx=idx % 4,
                sri_value=None,
                finish_note="Printed Series; batch-sensitive and directional",
            )
        )

    # Page 5 — TEX Series: SMP (Prepainted Textured Steel) [6 swatches]
    p5_tex = ["Kona Brown", "Graphite", "Burnished Slate", "Sepia Brown", "Dark Graphite", "Onyx Black"]
    for idx, name in enumerate(p5_tex):
        items.append(
            CascadiaSwatchSpec(
                name=name,
                collection="TEX Series",
                material_code="prepainted-steel",
                coating_code="smp-textured",
                page=5,
                section_key="p5_tex_smp",
                row_idx=idx // 5,
                col_idx=idx % 5,
                sri_value=None,
                finish_note="TEX Series textured finish; batch-sensitive and directional",
            )
        )

    # Page 5 — RHEINZINK: Zinc (prePATINA & GRANUM EXTRA) [4 swatches]
    p5_zinc = [
        ("Blue Grey", "rheinzink-prepatina", "prePATINA"),
        ("Graphite Grey", "rheinzink-prepatina", "prePATINA"),
        ("Basalte", "rheinzink-granum-extra", "GRANUM EXTRA"),
        ("Granite", "rheinzink-granum-extra", "GRANUM EXTRA"),
    ]
    for idx, (name, coating, note) in enumerate(p5_zinc):
        items.append(
            CascadiaSwatchSpec(
                name=name,
                collection="RHEINZINK",
                material_code="zinc",
                coating_code=coating,
                page=5,
                section_key="p5_rheinzink",
                row_idx=0,
                col_idx=idx,
                sri_value=None,
                finish_note=note,
            )
        )

    return items


def extract_swatch_pngs(pdf_path: Optional[str], manifest: List[CascadiaSwatchSpec]) -> Tuple[Dict[str, bytes], List[str]]:
    """
    Attempt to extract cropped PNG swatch tiles from the official PDF using PyMuPDF + Pillow.
    Returns (mapping import_key -> png_bytes, warnings).
    """
    warnings: List[str] = []
    if not pdf_path:
        warnings.append("No --pdf path supplied; entries will be marked needs_swatch_review=True.")
        return {}, warnings
    if not os.path.isfile(pdf_path):
        warnings.append(f"PDF file not found at '{pdf_path}'; entries will be marked needs_swatch_review=True.")
        return {}, warnings

    try:
        import fitz  # type: ignore
        from PIL import Image  # type: ignore
    except Exception as exc:
        warnings.append(f"PyMuPDF/Pillow unavailable ({exc}); swatch images not extracted.")
        return {}, warnings

    extracted: Dict[str, bytes] = {}
    doc = fitz.open(pdf_path)
    try:
        page_images: Dict[int, Any] = {}
        for page_num in sorted({item.page for item in manifest}):
            if page_num < 1 or page_num > len(doc):
                warnings.append(f"PDF page {page_num} out of range (total pages: {len(doc)}).")
                continue
            pix = doc[page_num - 1].get_pixmap(dpi=150)
            page_images[page_num] = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)

        for item in manifest:
            img = page_images.get(item.page)
            layout = SECTION_GRID_LAYOUTS.get(item.section_key)
            if img is None or not layout:
                continue
            W, H = img.size
            x0 = int((layout["x0"] + item.col_idx * layout["dx"]) * W)
            y0 = int((layout["y0"] + item.row_idx * layout["dy"]) * H)
            x1 = int(x0 + layout["w"] * W)
            y1 = int(y0 + layout["h"] * H)
            # Trim 6% inset margin to avoid border bleed
            pad_x = max(2, int((x1 - x0) * 0.06))
            pad_y = max(2, int((y1 - y0) * 0.06))
            box = (max(0, x0 + pad_x), max(0, y0 + pad_y), min(W, x1 - pad_x), min(H, y1 - pad_y))
            if box[2] <= box[0] or box[3] <= box[1]:
                warnings.append(f"Invalid crop box for {item.import_key}")
                continue
            tile = img.crop(box)
            buf = io.BytesIO()
            tile.save(buf, format="PNG")
            extracted[item.import_key] = buf.getvalue()
    finally:
        doc.close()

    return extracted, warnings


def run_import(
    db,
    *,
    pdf_path: Optional[str] = None,
    apply: bool = False,
    created_by=None,
) -> Dict[str, Any]:
    """
    Run Cascadia Metals 2026 colour import in dry-run (apply=False) or write (apply=True) mode.
    Returns structured summary counts.
    """
    from app.models.models import (
        MetalsCoating,
        MetalsColour,
        MetalsMaterial,
        MetalsMaterialCoating,
    )
    from app.services.metals_website import store_catalog_media_file, utcnow

    manifest = build_cascadia_2026_manifest()
    swatches, warnings = extract_swatch_pngs(pdf_path, manifest)

    stats: Dict[str, Any] = {
        "mode": "apply" if apply else "dry_run",
        "total_manifest_swatches": len(manifest),
        "swatches_extracted": len(swatches),
        "swatches_needing_review": len(manifest) - len(swatches),
        "materials_created": 0,
        "materials_existing": 0,
        "coatings_created": 0,
        "coatings_existing": 0,
        "material_coatings_created": 0,
        "material_coatings_existing": 0,
        "colours_created": 0,
        "colours_updated": 0,
        "colours_unchanged": 0,
        "warnings": warnings,
    }

    now = utcnow()
    mat_by_code: Dict[str, Any] = {
        m.code: m for m in db.query(MetalsMaterial).all()
    }
    for code, name, desc, sort_idx in CASCADIA_MATERIALS:
        if code in mat_by_code:
            stats["materials_existing"] += 1
        else:
            stats["materials_created"] += 1
            if apply:
                row = MetalsMaterial(
                    code=code,
                    name=name,
                    description=desc,
                    sort_index=sort_idx,
                    is_active=True,
                    created_at=now,
                    updated_at=now,
                )
                db.add(row)
                db.flush()
                mat_by_code[code] = row

    coat_by_code: Dict[str, Any] = {
        c.code: c for c in db.query(MetalsCoating).all()
    }
    for code, name, supplier, finish_type, sort_idx in CASCADIA_COATINGS:
        if code in coat_by_code:
            stats["coatings_existing"] += 1
        else:
            stats["coatings_created"] += 1
            if apply:
                row = MetalsCoating(
                    code=code,
                    name=name,
                    supplier=supplier,
                    finish_type=finish_type,
                    sort_index=sort_idx,
                    is_active=True,
                    created_at=now,
                    updated_at=now,
                )
                db.add(row)
                db.flush()
                coat_by_code[code] = row

    existing_pairs = {
        (r.material_id, r.coating_id)
        for r in db.query(MetalsMaterialCoating).all()
    }
    for mcode, ccode in CASCADIA_MATERIAL_COATINGS:
        m_obj = mat_by_code.get(mcode)
        c_obj = coat_by_code.get(ccode)
        if m_obj and c_obj and (m_obj.id, c_obj.id) in existing_pairs:
            stats["material_coatings_existing"] += 1
        else:
            stats["material_coatings_created"] += 1
            if apply and m_obj and c_obj:
                db.add(
                    MetalsMaterialCoating(
                        material_id=m_obj.id,
                        coating_id=c_obj.id,
                        is_active=True,
                        created_at=now,
                    )
                )
                existing_pairs.add((m_obj.id, c_obj.id))

    existing_colours = {c.import_key: c for c in db.query(MetalsColour).all()}

    for sort_idx, spec in enumerate(manifest, start=1):
        m_obj = mat_by_code.get(spec.material_code)
        c_obj = coat_by_code.get(spec.coating_code)
        png_bytes = swatches.get(spec.import_key)
        needs_review = png_bytes is None

        existing = existing_colours.get(spec.import_key)
        if existing is None:
            stats["colours_created"] += 1
            if apply:
                fo_id = None
                if png_bytes:
                    fo = store_catalog_media_file(
                        content=png_bytes,
                        content_type="image/png",
                        original_name=f"{_slug(spec.import_key)}.png",
                        media_kind="swatch",
                        created_by=created_by,
                        db=db,
                    )
                    fo_id = fo.id
                col = MetalsColour(
                    import_key=spec.import_key,
                    name=spec.name,
                    supplier="Cascadia Metals",
                    collection=spec.collection,
                    manufacturer_code=None,  # Not present in 2026 guide — never invented
                    material_id=m_obj.id if m_obj else None,
                    coating_id=c_obj.id if c_obj else None,
                    hex_code=None,  # Never invented from raster print swatches
                    swatch_file_object_id=fo_id,
                    finish_note=spec.finish_note,
                    sri_value=spec.sri_value,
                    needs_swatch_review=needs_review,
                    source_reference=spec.source_reference,
                    sort_index=sort_idx,
                    is_active=True,
                    created_at=now,
                    updated_at=now,
                )
                db.add(col)
                db.flush()
                if fo_id:
                    col.swatch_image_url = f"/public/metals/catalog/colours/{col.id}/swatch?v={fo_id}"
                existing_colours[spec.import_key] = col
        else:
            changed = (
                existing.name != spec.name
                or existing.collection != spec.collection
                or existing.sri_value != spec.sri_value
                or existing.finish_note != spec.finish_note
                or existing.source_reference != spec.source_reference
                or (m_obj is not None and existing.material_id != m_obj.id)
                or (c_obj is not None and existing.coating_id != c_obj.id)
                or (png_bytes is not None and existing.swatch_file_object_id is None)
            )
            if changed:
                stats["colours_updated"] += 1
                if apply:
                    existing.name = spec.name
                    existing.collection = spec.collection
                    existing.sri_value = spec.sri_value
                    existing.finish_note = spec.finish_note
                    existing.source_reference = spec.source_reference
                    if m_obj is not None:
                        existing.material_id = m_obj.id
                    if c_obj is not None:
                        existing.coating_id = c_obj.id
                    if png_bytes is not None and existing.swatch_file_object_id is None:
                        fo = store_catalog_media_file(
                            content=png_bytes,
                            content_type="image/png",
                            original_name=f"{_slug(spec.import_key)}.png",
                            media_kind="swatch",
                            created_by=created_by,
                            db=db,
                        )
                        existing.swatch_file_object_id = fo.id
                        existing.swatch_image_url = f"/public/metals/catalog/colours/{existing.id}/swatch?v={fo.id}"
                        existing.needs_swatch_review = False
                    existing.updated_at = now
            else:
                stats["colours_unchanged"] += 1

    if apply:
        db.commit()
    return stats


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Import official Cascadia Metals 2026 Colour Selection Guide swatches."
    )
    parser.add_argument(
        "--pdf",
        default=None,
        help="Path to official colour-selection-guide-2026.pdf for swatch image extraction.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview counts without modifying the database (default unless --apply is passed).",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write materials, coatings, compatibility, and colours to the configured database.",
    )
    args = parser.parse_args()
    do_apply = bool(args.apply) and not bool(args.dry_run)

    from app.db import SessionLocal

    db = SessionLocal()
    try:
        result = run_import(db, pdf_path=args.pdf, apply=do_apply)
        print(f"Cascadia Metals 2026 Import ({result['mode']}):")
        for k, v in result.items():
            if k == "warnings":
                if v:
                    print("  warnings:")
                    for w in v:
                        print(f"    - {w}")
            else:
                print(f"  {k}: {v}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
