"""Canonical MK Metals units of measure (system-managed; not user-editable)."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.models.models import MetalsUom
from app.services.metals_website import utcnow

# Fixed catalog for product default_uom_code dropdowns.
CANONICAL_METALS_UOMS: tuple[dict[str, Any], ...] = (
    {"code": "ea", "label": "Each", "symbol": "ea", "sort_index": 10},
    {"code": "pc", "label": "Piece", "symbol": "pc", "sort_index": 20},
    {"code": "in", "label": "Inch", "symbol": "in", "sort_index": 30},
    {"code": "ft", "label": "Foot", "symbol": "ft", "sort_index": 40},
    {"code": "lf", "label": "Linear Foot", "symbol": "lf", "sort_index": 50},
    {"code": "li", "label": "Linear Inch", "symbol": "li", "sort_index": 60},
    {"code": "sf", "label": "Square Foot", "symbol": "sf", "sort_index": 70},
    {"code": "si", "label": "Square Inch", "symbol": "si", "sort_index": 80},
    {"code": "sq", "label": "Square", "symbol": "sq", "sort_index": 90},
)

CANONICAL_METALS_UOM_CODES: frozenset[str] = frozenset(u["code"] for u in CANONICAL_METALS_UOMS)


def ensure_canonical_metals_uoms(db: Session) -> dict[str, int]:
    """
    Upsert canonical UOMs and deactivate any non-canonical rows.
    Idempotent; safe to call from summary/list endpoints.
    """
    now = utcnow()
    created = 0
    updated = 0
    deactivated = 0

    existing = {row.code: row for row in db.query(MetalsUom).all()}

    for spec in CANONICAL_METALS_UOMS:
        code = spec["code"]
        row = existing.get(code)
        if row is None:
            db.add(
                MetalsUom(
                    code=code,
                    label=spec["label"],
                    symbol=spec["symbol"],
                    sort_index=int(spec["sort_index"]),
                    is_active=True,
                    created_at=now,
                    updated_at=now,
                )
            )
            created += 1
            continue

        changed = False
        if row.label != spec["label"]:
            row.label = spec["label"]
            changed = True
        if (row.symbol or None) != spec["symbol"]:
            row.symbol = spec["symbol"]
            changed = True
        if int(row.sort_index or 0) != int(spec["sort_index"]):
            row.sort_index = int(spec["sort_index"])
            changed = True
        if not row.is_active:
            row.is_active = True
            changed = True
        if changed:
            row.updated_at = now
            updated += 1

    for code, row in existing.items():
        if code not in CANONICAL_METALS_UOM_CODES and row.is_active:
            row.is_active = False
            row.updated_at = now
            deactivated += 1

    if created or updated or deactivated:
        db.commit()

    return {"created": created, "updated": updated, "deactivated": deactivated}
