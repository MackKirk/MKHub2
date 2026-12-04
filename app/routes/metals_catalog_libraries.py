"""Staff APIs for MK Metals Phase 3A Shared Catalog Libraries & Configuration Templates."""
from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..auth.security import get_current_user, get_current_user_bearer_or_query_token
from ..db import get_db
from ..models.models import (
    FileObject,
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
    MetalsProductOptionalService,
    MetalsUom,
    User,
)
from ..services.file_object_read import read_file_object_bytes
from ..services.metals_catalog import (
    log_metals_catalog_audit,
    require_catalog_read,
    require_catalog_settings_write,
    slugify,
    to_decimal,
)
from ..services.metals_canonical_uoms import ensure_canonical_metals_uoms
from ..services.metals_website import store_catalog_media_file, utcnow

router = APIRouter(prefix="/metals/catalog/libraries", tags=["metals-catalog-libraries"])


def _parse_uuid(value: Optional[str], field: str = "id") -> Optional[uuid.UUID]:
    if value is None or value == "":
        return None
    try:
        return uuid.UUID(str(value))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid {field}") from e


def _ensure_material_coating_pair(
    db: Session,
    *,
    material_id: Optional[uuid.UUID],
    coating_id: Optional[uuid.UUID],
) -> None:
    """Ensure colour material+coating pairs exist in the compatibility map."""
    if material_id is None or coating_id is None:
        return
    existing = (
        db.query(MetalsMaterialCoating)
        .filter(
            MetalsMaterialCoating.material_id == material_id,
            MetalsMaterialCoating.coating_id == coating_id,
        )
        .first()
    )
    if existing:
        if not existing.is_active:
            existing.is_active = True
        return
    db.add(
        MetalsMaterialCoating(
            material_id=material_id,
            coating_id=coating_id,
            is_active=True,
            created_at=utcnow(),
        )
    )


def _serialize_material(m: MetalsMaterial) -> dict[str, Any]:
    return {
        "id": str(m.id),
        "code": m.code,
        "name": m.name,
        "description": m.description,
        "sort_index": m.sort_index,
        "is_active": bool(m.is_active),
    }


def _serialize_gauge(g: MetalsGauge) -> dict[str, Any]:
    return {
        "id": str(g.id),
        "code": g.code,
        "label": g.label,
        "thickness_in": float(g.thickness_in) if g.thickness_in is not None else None,
        "thickness_mm": float(g.thickness_mm) if g.thickness_mm is not None else None,
        "sort_index": g.sort_index,
        "is_active": bool(g.is_active),
    }


def _serialize_coating(c: MetalsCoating) -> dict[str, Any]:
    return {
        "id": str(c.id),
        "code": c.code,
        "name": c.name,
        "supplier": c.supplier,
        "finish_type": c.finish_type,
        "description": c.description,
        "sort_index": c.sort_index,
        "is_active": bool(c.is_active),
    }


def _serialize_colour(c: MetalsColour) -> dict[str, Any]:
    swatch_url = c.swatch_image_url
    if c.swatch_file_object_id:
        swatch_url = f"/metals/catalog/libraries/colours/{c.id}/swatch?v={c.swatch_file_object_id}"
    return {
        "id": str(c.id),
        "import_key": c.import_key,
        "name": c.name,
        "supplier": c.supplier,
        "collection": c.collection,
        "manufacturer_code": c.manufacturer_code,
        "material_id": str(c.material_id) if c.material_id else None,
        "coating_id": str(c.coating_id) if c.coating_id else None,
        "hex_code": c.hex_code,
        "swatch_file_object_id": str(c.swatch_file_object_id) if c.swatch_file_object_id else None,
        "swatch_image_url": swatch_url,
        "finish_note": c.finish_note,
        "sri_value": c.sri_value,
        "needs_swatch_review": bool(c.needs_swatch_review),
        "source_reference": c.source_reference,
        "sort_index": c.sort_index,
        "is_active": bool(c.is_active),
    }


def _serialize_uom(u: MetalsUom) -> dict[str, Any]:
    return {
        "id": str(u.id),
        "code": u.code,
        "label": u.label,
        "symbol": u.symbol,
        "sort_index": u.sort_index,
        "is_active": bool(u.is_active),
    }


def _serialize_service(s: MetalsOptionalService) -> dict[str, Any]:
    return {
        "id": str(s.id),
        "code": s.code,
        "name": s.name,
        "description": s.description,
        "sort_index": s.sort_index,
        "is_active": bool(s.is_active),
    }


def _serialize_template(t: MetalsConfigTemplate) -> dict[str, Any]:
    return {
        "id": str(t.id),
        "code": t.code,
        "name": t.name,
        "description": t.description,
        "config_json": t.config_json or {},
        "is_active": bool(t.is_active),
    }


# ---------------------------------------------------------------------------
# Combined summary (for Product Editor & Libraries Admin)
# ---------------------------------------------------------------------------

@router.get("/summary")
def get_libraries_summary(
    include_inactive: bool = Query(default=False),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_read(user)
    ensure_canonical_metals_uoms(db)

    def _q(model):
        q = db.query(model)
        if not include_inactive and hasattr(model, "is_active"):
            q = q.filter(model.is_active.is_(True))
        if hasattr(model, "sort_index"):
            q = q.order_by(model.sort_index.asc())
        return q.all()

    materials = _q(MetalsMaterial)
    gauges = _q(MetalsGauge)
    coatings = _q(MetalsCoating)
    colours = _q(MetalsColour)
    uoms = _q(MetalsUom)
    services = _q(MetalsOptionalService)
    templates = _q(MetalsConfigTemplate)

    mg_rows = db.query(MetalsMaterialGauge).filter(MetalsMaterialGauge.is_active.is_(True)).all()
    mc_rows = db.query(MetalsMaterialCoating).filter(MetalsMaterialCoating.is_active.is_(True)).all()

    return {
        "materials": [_serialize_material(x) for x in materials],
        "gauges": [_serialize_gauge(x) for x in gauges],
        "coatings": [_serialize_coating(x) for x in coatings],
        "colours": [_serialize_colour(x) for x in colours],
        "uoms": [_serialize_uom(x) for x in uoms],
        "optional_services": [_serialize_service(x) for x in services],
        "templates": [_serialize_template(x) for x in templates],
        "material_gauges": [
            {"material_id": str(r.material_id), "gauge_id": str(r.gauge_id)} for r in mg_rows
        ],
        "material_coatings": [
            {"material_id": str(r.material_id), "coating_id": str(r.coating_id)} for r in mc_rows
        ],
    }


# ---------------------------------------------------------------------------
# Materials + Compatibility
# ---------------------------------------------------------------------------

class MaterialBody(BaseModel):
    code: Optional[str] = Field(default=None, max_length=80)
    name: str = Field(min_length=1, max_length=255)
    description: Optional[str] = None
    sort_index: int = 0
    is_active: bool = True


class MaterialCompatibilityBody(BaseModel):
    gauge_ids: List[str] = Field(default_factory=list)
    coating_ids: List[str] = Field(default_factory=list)


@router.get("/materials")
def list_materials(
    include_inactive: bool = Query(default=True),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_read(user)
    q = db.query(MetalsMaterial)
    if not include_inactive:
        q = q.filter(MetalsMaterial.is_active.is_(True))
    rows = q.order_by(MetalsMaterial.sort_index.asc(), MetalsMaterial.name.asc()).all()
    mg_rows = db.query(MetalsMaterialGauge).filter(MetalsMaterialGauge.is_active.is_(True)).all()
    mc_rows = db.query(MetalsMaterialCoating).filter(MetalsMaterialCoating.is_active.is_(True)).all()
    mg_map: dict[uuid.UUID, list[str]] = {}
    for r in mg_rows:
        mg_map.setdefault(r.material_id, []).append(str(r.gauge_id))
    mc_map: dict[uuid.UUID, list[str]] = {}
    for r in mc_rows:
        mc_map.setdefault(r.material_id, []).append(str(r.coating_id))
    items = []
    for m in rows:
        d = _serialize_material(m)
        d["compatible_gauge_ids"] = mg_map.get(m.id, [])
        d["compatible_coating_ids"] = mc_map.get(m.id, [])
        items.append(d)
    return {"items": items, "total": len(items)}


@router.post("/materials", status_code=201)
def create_material(
    body: MaterialBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    code = slugify(body.code or body.name)[:80]
    if db.query(MetalsMaterial).filter(MetalsMaterial.code == code).first():
        raise HTTPException(status_code=409, detail=f"Material code '{code}' already exists")
    row = MetalsMaterial(
        code=code,
        name=body.name.strip(),
        description=(body.description or "").strip() or None,
        sort_index=body.sort_index,
        is_active=body.is_active,
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    db.add(row)
    db.flush()
    log_metals_catalog_audit(
        db,
        entity_type="metals_material",
        entity_id=row.id,
        action="create",
        user=user,
        changes={"code": row.code, "name": row.name},
    )
    db.commit()
    db.refresh(row)
    return _serialize_material(row)


@router.put("/materials/{material_id}")
def update_material(
    material_id: str,
    body: MaterialBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    mid = _parse_uuid(material_id, "material_id")
    row = db.query(MetalsMaterial).filter(MetalsMaterial.id == mid).first()
    if not row:
        raise HTTPException(status_code=404, detail="Material not found")
    if body.code is not None and body.code.strip():
        new_code = slugify(body.code)[:80]
        if (
            new_code != row.code
            and db.query(MetalsMaterial).filter(MetalsMaterial.code == new_code).first()
        ):
            raise HTTPException(status_code=409, detail=f"Material code '{new_code}' already exists")
        row.code = new_code
    row.name = body.name.strip()
    row.description = (body.description or "").strip() or None
    row.sort_index = body.sort_index
    row.is_active = body.is_active
    row.updated_at = utcnow()
    log_metals_catalog_audit(
        db,
        entity_type="metals_material",
        entity_id=row.id,
        action="update",
        user=user,
        changes={"code": row.code, "name": row.name, "is_active": row.is_active},
    )
    db.commit()
    db.refresh(row)
    return _serialize_material(row)


@router.put("/materials/{material_id}/compatibility")
def update_material_compatibility(
    material_id: str,
    body: MaterialCompatibilityBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    mid = _parse_uuid(material_id, "material_id")
    row = db.query(MetalsMaterial).filter(MetalsMaterial.id == mid).first()
    if not row:
        raise HTTPException(status_code=404, detail="Material not found")

    gauge_uuids = [_parse_uuid(x, "gauge_id") for x in body.gauge_ids]
    coating_uuids = [_parse_uuid(x, "coating_id") for x in body.coating_ids]

    db.query(MetalsMaterialGauge).filter(MetalsMaterialGauge.material_id == mid).delete()
    for gid in dict.fromkeys([x for x in gauge_uuids if x is not None]):
        db.add(MetalsMaterialGauge(material_id=mid, gauge_id=gid, is_active=True, created_at=utcnow()))

    db.query(MetalsMaterialCoating).filter(MetalsMaterialCoating.material_id == mid).delete()
    for cid in dict.fromkeys([x for x in coating_uuids if x is not None]):
        db.add(MetalsMaterialCoating(material_id=mid, coating_id=cid, is_active=True, created_at=utcnow()))

    log_metals_catalog_audit(
        db,
        entity_type="metals_material",
        entity_id=mid,
        action="update_compatibility",
        user=user,
        changes={
            "gauge_ids": [str(x) for x in gauge_uuids if x],
            "coating_ids": [str(x) for x in coating_uuids if x],
        },
    )
    db.commit()
    return {
        "material_id": str(mid),
        "compatible_gauge_ids": [str(x) for x in gauge_uuids if x],
        "compatible_coating_ids": [str(x) for x in coating_uuids if x],
    }


@router.delete("/materials/{material_id}")
def delete_or_deactivate_material(
    material_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    mid = _parse_uuid(material_id, "material_id")
    row = db.query(MetalsMaterial).filter(MetalsMaterial.id == mid).first()
    if not row:
        raise HTTPException(status_code=404, detail="Material not found")
    in_use = (
        db.query(MetalsProductMaterial).filter(MetalsProductMaterial.material_id == mid).first() is not None
        or db.query(MetalsColour).filter(MetalsColour.material_id == mid).first() is not None
    )
    if in_use:
        row.is_active = False
        row.updated_at = utcnow()
        log_metals_catalog_audit(db, entity_type="metals_material", entity_id=mid, action="deactivate", user=user)
        db.commit()
        return {"ok": True, "deactivated": True}
    db.delete(row)
    log_metals_catalog_audit(db, entity_type="metals_material", entity_id=mid, action="delete", user=user)
    db.commit()
    return {"ok": True, "deleted": True}


# ---------------------------------------------------------------------------
# Gauges
# ---------------------------------------------------------------------------

class GaugeBody(BaseModel):
    code: Optional[str] = Field(default=None, max_length=80)
    label: str = Field(min_length=1, max_length=120)
    thickness_in: Optional[float] = None
    thickness_mm: Optional[float] = None
    sort_index: int = 0
    is_active: bool = True


@router.get("/gauges")
def list_gauges(
    include_inactive: bool = Query(default=True),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_read(user)
    q = db.query(MetalsGauge)
    if not include_inactive:
        q = q.filter(MetalsGauge.is_active.is_(True))
    rows = q.order_by(MetalsGauge.sort_index.asc(), MetalsGauge.label.asc()).all()
    return {"items": [_serialize_gauge(x) for x in rows], "total": len(rows)}


@router.post("/gauges", status_code=201)
def create_gauge(
    body: GaugeBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    code = slugify(body.code or body.label)[:80]
    if db.query(MetalsGauge).filter(MetalsGauge.code == code).first():
        raise HTTPException(status_code=409, detail=f"Gauge code '{code}' already exists")
    row = MetalsGauge(
        code=code,
        label=body.label.strip(),
        thickness_in=to_decimal(body.thickness_in, "thickness_in"),
        thickness_mm=to_decimal(body.thickness_mm, "thickness_mm"),
        sort_index=body.sort_index,
        is_active=body.is_active,
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    db.add(row)
    db.flush()
    log_metals_catalog_audit(db, entity_type="metals_gauge", entity_id=row.id, action="create", user=user, changes={"code": row.code, "label": row.label})
    db.commit()
    db.refresh(row)
    return _serialize_gauge(row)


@router.put("/gauges/{gauge_id}")
def update_gauge(
    gauge_id: str,
    body: GaugeBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    gid = _parse_uuid(gauge_id, "gauge_id")
    row = db.query(MetalsGauge).filter(MetalsGauge.id == gid).first()
    if not row:
        raise HTTPException(status_code=404, detail="Gauge not found")
    row.label = body.label.strip()
    row.thickness_in = to_decimal(body.thickness_in, "thickness_in")
    row.thickness_mm = to_decimal(body.thickness_mm, "thickness_mm")
    row.sort_index = body.sort_index
    row.is_active = body.is_active
    row.updated_at = utcnow()
    log_metals_catalog_audit(db, entity_type="metals_gauge", entity_id=gid, action="update", user=user, changes={"label": row.label, "is_active": row.is_active})
    db.commit()
    db.refresh(row)
    return _serialize_gauge(row)


@router.delete("/gauges/{gauge_id}")
def delete_or_deactivate_gauge(
    gauge_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    gid = _parse_uuid(gauge_id, "gauge_id")
    row = db.query(MetalsGauge).filter(MetalsGauge.id == gid).first()
    if not row:
        raise HTTPException(status_code=404, detail="Gauge not found")
    if db.query(MetalsProductGauge).filter(MetalsProductGauge.gauge_id == gid).first() is not None:
        row.is_active = False
        row.updated_at = utcnow()
        log_metals_catalog_audit(db, entity_type="metals_gauge", entity_id=gid, action="deactivate", user=user)
        db.commit()
        return {"ok": True, "deactivated": True}
    db.delete(row)
    log_metals_catalog_audit(db, entity_type="metals_gauge", entity_id=gid, action="delete", user=user)
    db.commit()
    return {"ok": True, "deleted": True}


# ---------------------------------------------------------------------------
# Coatings
# ---------------------------------------------------------------------------

class CoatingBody(BaseModel):
    code: Optional[str] = Field(default=None, max_length=80)
    name: str = Field(min_length=1, max_length=255)
    supplier: Optional[str] = Field(default=None, max_length=120)
    finish_type: Optional[str] = Field(default=None, max_length=120)
    description: Optional[str] = None
    sort_index: int = 0
    is_active: bool = True


@router.get("/coatings")
def list_coatings(
    include_inactive: bool = Query(default=True),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_read(user)
    q = db.query(MetalsCoating)
    if not include_inactive:
        q = q.filter(MetalsCoating.is_active.is_(True))
    rows = q.order_by(MetalsCoating.sort_index.asc(), MetalsCoating.name.asc()).all()
    return {"items": [_serialize_coating(x) for x in rows], "total": len(rows)}


@router.post("/coatings", status_code=201)
def create_coating(
    body: CoatingBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    code = slugify(body.code or body.name)[:80]
    if db.query(MetalsCoating).filter(MetalsCoating.code == code).first():
        raise HTTPException(status_code=409, detail=f"Coating code '{code}' already exists")
    row = MetalsCoating(
        code=code,
        name=body.name.strip(),
        supplier=(body.supplier or "").strip() or None,
        finish_type=(body.finish_type or "").strip() or None,
        description=(body.description or "").strip() or None,
        sort_index=body.sort_index,
        is_active=body.is_active,
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    db.add(row)
    db.flush()
    log_metals_catalog_audit(db, entity_type="metals_coating", entity_id=row.id, action="create", user=user, changes={"code": row.code, "name": row.name})
    db.commit()
    db.refresh(row)
    return _serialize_coating(row)


@router.put("/coatings/{coating_id}")
def update_coating(
    coating_id: str,
    body: CoatingBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    cid = _parse_uuid(coating_id, "coating_id")
    row = db.query(MetalsCoating).filter(MetalsCoating.id == cid).first()
    if not row:
        raise HTTPException(status_code=404, detail="Coating not found")
    if body.code is not None and body.code.strip():
        new_code = slugify(body.code)[:80]
        if (
            new_code != row.code
            and db.query(MetalsCoating).filter(MetalsCoating.code == new_code).first()
        ):
            raise HTTPException(status_code=409, detail=f"Coating code '{new_code}' already exists")
        row.code = new_code
    row.name = body.name.strip()
    row.supplier = (body.supplier or "").strip() or None
    row.finish_type = (body.finish_type or "").strip() or None
    row.description = (body.description or "").strip() or None
    row.sort_index = body.sort_index
    row.is_active = body.is_active
    row.updated_at = utcnow()
    log_metals_catalog_audit(db, entity_type="metals_coating", entity_id=cid, action="update", user=user, changes={"name": row.name, "code": row.code, "is_active": row.is_active})
    db.commit()
    db.refresh(row)
    return _serialize_coating(row)


@router.delete("/coatings/{coating_id}")
def delete_or_deactivate_coating(
    coating_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    cid = _parse_uuid(coating_id, "coating_id")
    row = db.query(MetalsCoating).filter(MetalsCoating.id == cid).first()
    if not row:
        raise HTTPException(status_code=404, detail="Coating not found")
    in_use = (
        db.query(MetalsProductCoating).filter(MetalsProductCoating.coating_id == cid).first() is not None
        or db.query(MetalsColour).filter(MetalsColour.coating_id == cid).first() is not None
    )
    if in_use:
        row.is_active = False
        row.updated_at = utcnow()
        log_metals_catalog_audit(db, entity_type="metals_coating", entity_id=cid, action="deactivate", user=user)
        db.commit()
        return {"ok": True, "deactivated": True}
    db.delete(row)
    log_metals_catalog_audit(db, entity_type="metals_coating", entity_id=cid, action="delete", user=user)
    db.commit()
    return {"ok": True, "deleted": True}


# ---------------------------------------------------------------------------
# Colours
# ---------------------------------------------------------------------------

class ColourBody(BaseModel):
    import_key: Optional[str] = Field(default=None, max_length=180)
    name: str = Field(min_length=1, max_length=255)
    supplier: Optional[str] = Field(default=None, max_length=120)
    collection: Optional[str] = Field(default=None, max_length=160)
    manufacturer_code: Optional[str] = Field(default=None, max_length=80)
    material_id: Optional[str] = None
    coating_id: Optional[str] = None
    hex_code: Optional[str] = Field(default=None, max_length=16)
    finish_note: Optional[str] = Field(default=None, max_length=255)
    sri_value: Optional[str] = Field(default=None, max_length=40)
    needs_swatch_review: bool = False
    source_reference: Optional[str] = Field(default=None, max_length=255)
    sort_index: int = 0
    is_active: bool = True


@router.get("/colours")
def list_colours(
    q: Optional[str] = Query(default=None),
    supplier: Optional[str] = Query(default=None),
    collection: Optional[str] = Query(default=None),
    material_id: Optional[str] = Query(default=None),
    coating_id: Optional[str] = Query(default=None),
    needs_swatch_review: Optional[bool] = Query(default=None),
    include_inactive: bool = Query(default=True),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_read(user)
    query = db.query(MetalsColour)
    if not include_inactive:
        query = query.filter(MetalsColour.is_active.is_(True))
    if supplier:
        query = query.filter(MetalsColour.supplier == supplier)
    if collection:
        query = query.filter(MetalsColour.collection == collection)
    if material_id:
        query = query.filter(MetalsColour.material_id == _parse_uuid(material_id, "material_id"))
    if coating_id:
        query = query.filter(MetalsColour.coating_id == _parse_uuid(coating_id, "coating_id"))
    if needs_swatch_review is not None:
        query = query.filter(MetalsColour.needs_swatch_review.is_(needs_swatch_review))
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(
            or_(
                MetalsColour.name.ilike(like),
                MetalsColour.collection.ilike(like),
                MetalsColour.manufacturer_code.ilike(like),
                MetalsColour.import_key.ilike(like),
            )
        )
    rows = query.order_by(MetalsColour.sort_index.asc(), MetalsColour.name.asc()).all()
    return {"items": [_serialize_colour(x) for x in rows], "total": len(rows)}


@router.post("/colours", status_code=201)
def create_colour(
    body: ColourBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    raw_key = body.import_key or f"{body.supplier or 'custom'}-{body.collection or 'general'}-{body.name}"
    import_key = slugify(raw_key)[:180]
    if db.query(MetalsColour).filter(MetalsColour.import_key == import_key).first():
        raise HTTPException(status_code=409, detail=f"Colour import_key '{import_key}' already exists")
    row = MetalsColour(
        import_key=import_key,
        name=body.name.strip(),
        supplier=(body.supplier or "").strip() or None,
        collection=(body.collection or "").strip() or None,
        manufacturer_code=(body.manufacturer_code or "").strip() or None,
        material_id=_parse_uuid(body.material_id, "material_id"),
        coating_id=_parse_uuid(body.coating_id, "coating_id"),
        hex_code=(body.hex_code or "").strip() or None,
        finish_note=(body.finish_note or "").strip() or None,
        sri_value=(body.sri_value or "").strip() or None,
        needs_swatch_review=body.needs_swatch_review,
        source_reference=(body.source_reference or "").strip() or None,
        sort_index=body.sort_index,
        is_active=body.is_active,
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    db.add(row)
    db.flush()
    _ensure_material_coating_pair(db, material_id=row.material_id, coating_id=row.coating_id)
    log_metals_catalog_audit(db, entity_type="metals_colour", entity_id=row.id, action="create", user=user, changes={"import_key": row.import_key, "name": row.name})
    db.commit()
    db.refresh(row)
    return _serialize_colour(row)


@router.put("/colours/{colour_id}")
def update_colour(
    colour_id: str,
    body: ColourBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    cid = _parse_uuid(colour_id, "colour_id")
    row = db.query(MetalsColour).filter(MetalsColour.id == cid).first()
    if not row:
        raise HTTPException(status_code=404, detail="Colour not found")
    row.name = body.name.strip()
    row.supplier = (body.supplier or "").strip() or None
    row.collection = (body.collection or "").strip() or None
    row.manufacturer_code = (body.manufacturer_code or "").strip() or None
    row.material_id = _parse_uuid(body.material_id, "material_id")
    row.coating_id = _parse_uuid(body.coating_id, "coating_id")
    row.hex_code = (body.hex_code or "").strip() or None
    row.finish_note = (body.finish_note or "").strip() or None
    row.sri_value = (body.sri_value or "").strip() or None
    row.needs_swatch_review = body.needs_swatch_review
    row.source_reference = (body.source_reference or "").strip() or None
    row.sort_index = body.sort_index
    row.is_active = body.is_active
    row.updated_at = utcnow()
    _ensure_material_coating_pair(db, material_id=row.material_id, coating_id=row.coating_id)
    log_metals_catalog_audit(db, entity_type="metals_colour", entity_id=cid, action="update", user=user, changes={"name": row.name, "is_active": row.is_active})
    db.commit()
    db.refresh(row)
    return _serialize_colour(row)


@router.post("/colours/{colour_id}/swatch")
async def upload_colour_swatch(
    colour_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    cid = _parse_uuid(colour_id, "colour_id")
    row = db.query(MetalsColour).filter(MetalsColour.id == cid).first()
    if not row:
        raise HTTPException(status_code=404, detail="Colour not found")
    content = await file.read()
    fo = store_catalog_media_file(
        content=content,
        content_type=file.content_type or "image/png",
        original_name=file.filename or "swatch.png",
        media_kind="swatch",
        created_by=user.id,
        db=db,
    )
    row.swatch_file_object_id = fo.id
    row.swatch_image_url = f"/public/metals/catalog/colours/{row.id}/swatch?v={fo.id}"
    row.needs_swatch_review = False
    row.updated_at = utcnow()
    log_metals_catalog_audit(db, entity_type="metals_colour", entity_id=cid, action="upload_swatch", user=user)
    db.commit()
    db.refresh(row)
    return _serialize_colour(row)


@router.get("/colours/{colour_id}/swatch")
def get_colour_swatch_staff(
    colour_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user_bearer_or_query_token),
):
    require_catalog_read(user)
    cid = _parse_uuid(colour_id, "colour_id")
    row = db.query(MetalsColour).filter(MetalsColour.id == cid).first()
    if not row or not row.swatch_file_object_id:
        raise HTTPException(status_code=404, detail="Swatch not found")
    fo = db.query(FileObject).filter(FileObject.id == row.swatch_file_object_id).first()
    if not fo:
        raise HTTPException(status_code=404, detail="Swatch file not found")
    data = read_file_object_bytes(fo)
    if data is None:
        raise HTTPException(status_code=404, detail="Swatch file unreadable")
    return Response(
        content=data,
        media_type=fo.content_type or "image/png",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"},
    )


@router.delete("/colours/{colour_id}")
def delete_or_deactivate_colour(
    colour_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    cid = _parse_uuid(colour_id, "colour_id")
    row = db.query(MetalsColour).filter(MetalsColour.id == cid).first()
    if not row:
        raise HTTPException(status_code=404, detail="Colour not found")
    if db.query(MetalsProductColour).filter(MetalsProductColour.colour_id == cid).first() is not None:
        row.is_active = False
        row.updated_at = utcnow()
        log_metals_catalog_audit(db, entity_type="metals_colour", entity_id=cid, action="deactivate", user=user)
        db.commit()
        return {"ok": True, "deactivated": True}
    db.delete(row)
    log_metals_catalog_audit(db, entity_type="metals_colour", entity_id=cid, action="delete", user=user)
    db.commit()
    return {"ok": True, "deleted": True}


# ---------------------------------------------------------------------------
# Units of Measure (UOMs)
# ---------------------------------------------------------------------------

class UomBody(BaseModel):
    code: Optional[str] = Field(default=None, max_length=40)
    label: str = Field(min_length=1, max_length=120)
    symbol: Optional[str] = Field(default=None, max_length=30)
    sort_index: int = 0
    is_active: bool = True


_UOM_LOCKED_DETAIL = "UOMs are system-managed and cannot be created, edited, or deleted."


@router.get("/uoms")
def list_uoms(
    include_inactive: bool = Query(default=True),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_read(user)
    ensure_canonical_metals_uoms(db)
    q = db.query(MetalsUom)
    if not include_inactive:
        q = q.filter(MetalsUom.is_active.is_(True))
    rows = q.order_by(MetalsUom.sort_index.asc(), MetalsUom.label.asc()).all()
    return {"items": [_serialize_uom(x) for x in rows], "total": len(rows)}


@router.post("/uoms", status_code=201)
def create_uom(
    body: UomBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    raise HTTPException(status_code=403, detail=_UOM_LOCKED_DETAIL)


@router.put("/uoms/{uom_id}")
def update_uom(
    uom_id: str,
    body: UomBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    raise HTTPException(status_code=403, detail=_UOM_LOCKED_DETAIL)


@router.delete("/uoms/{uom_id}")
def delete_uom(
    uom_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    raise HTTPException(status_code=403, detail=_UOM_LOCKED_DETAIL)


# ---------------------------------------------------------------------------
# Optional Services
# ---------------------------------------------------------------------------

class ServiceBody(BaseModel):
    code: Optional[str] = Field(default=None, max_length=80)
    name: str = Field(min_length=1, max_length=255)
    description: Optional[str] = None
    sort_index: int = 0
    is_active: bool = True


@router.get("/services")
def list_services(
    include_inactive: bool = Query(default=True),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_read(user)
    q = db.query(MetalsOptionalService)
    if not include_inactive:
        q = q.filter(MetalsOptionalService.is_active.is_(True))
    rows = q.order_by(MetalsOptionalService.sort_index.asc(), MetalsOptionalService.name.asc()).all()
    return {"items": [_serialize_service(x) for x in rows], "total": len(rows)}


@router.post("/services", status_code=201)
def create_service(
    body: ServiceBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    code = slugify(body.code or body.name)[:80]
    if db.query(MetalsOptionalService).filter(MetalsOptionalService.code == code).first():
        raise HTTPException(status_code=409, detail=f"Optional service code '{code}' already exists")
    row = MetalsOptionalService(
        code=code,
        name=body.name.strip(),
        description=(body.description or "").strip() or None,
        sort_index=body.sort_index,
        is_active=body.is_active,
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    db.add(row)
    db.flush()
    log_metals_catalog_audit(db, entity_type="metals_optional_service", entity_id=row.id, action="create", user=user, changes={"code": row.code})
    db.commit()
    db.refresh(row)
    return _serialize_service(row)


@router.put("/services/{service_id}")
def update_service(
    service_id: str,
    body: ServiceBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    sid = _parse_uuid(service_id, "service_id")
    row = db.query(MetalsOptionalService).filter(MetalsOptionalService.id == sid).first()
    if not row:
        raise HTTPException(status_code=404, detail="Optional service not found")
    row.name = body.name.strip()
    row.description = (body.description or "").strip() or None
    row.sort_index = body.sort_index
    row.is_active = body.is_active
    row.updated_at = utcnow()
    log_metals_catalog_audit(db, entity_type="metals_optional_service", entity_id=sid, action="update", user=user)
    db.commit()
    db.refresh(row)
    return _serialize_service(row)


@router.delete("/services/{service_id}")
def delete_or_deactivate_service(
    service_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    sid = _parse_uuid(service_id, "service_id")
    row = db.query(MetalsOptionalService).filter(MetalsOptionalService.id == sid).first()
    if not row:
        raise HTTPException(status_code=404, detail="Optional service not found")
    if (
        db.query(MetalsProductOptionalService)
        .filter(MetalsProductOptionalService.service_id == sid)
        .first()
        is not None
    ):
        row.is_active = False
        row.updated_at = utcnow()
        log_metals_catalog_audit(db, entity_type="metals_optional_service", entity_id=sid, action="deactivate", user=user)
        db.commit()
        return {"ok": True, "deactivated": True}
    db.delete(row)
    log_metals_catalog_audit(db, entity_type="metals_optional_service", entity_id=sid, action="delete", user=user)
    db.commit()
    return {"ok": True, "deleted": True}


# ---------------------------------------------------------------------------
# Configuration Templates
# ---------------------------------------------------------------------------

class TemplateBody(BaseModel):
    code: Optional[str] = Field(default=None, max_length=80)
    name: str = Field(min_length=1, max_length=255)
    description: Optional[str] = None
    config_json: dict = Field(default_factory=dict)
    is_active: bool = True


@router.get("/templates")
def list_templates(
    include_inactive: bool = Query(default=True),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_read(user)
    q = db.query(MetalsConfigTemplate)
    if not include_inactive:
        q = q.filter(MetalsConfigTemplate.is_active.is_(True))
    rows = q.order_by(MetalsConfigTemplate.name.asc()).all()
    return {"items": [_serialize_template(x) for x in rows], "total": len(rows)}


@router.post("/templates", status_code=201)
def create_template(
    body: TemplateBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    code = slugify(body.code or body.name)[:80]
    if db.query(MetalsConfigTemplate).filter(MetalsConfigTemplate.code == code).first():
        raise HTTPException(status_code=409, detail=f"Template code '{code}' already exists")
    row = MetalsConfigTemplate(
        code=code,
        name=body.name.strip(),
        description=(body.description or "").strip() or None,
        config_json=body.config_json or {},
        is_active=body.is_active,
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    db.add(row)
    db.flush()
    log_metals_catalog_audit(db, entity_type="metals_config_template", entity_id=row.id, action="create", user=user, changes={"code": row.code})
    db.commit()
    db.refresh(row)
    return _serialize_template(row)


@router.put("/templates/{template_id}")
def update_template(
    template_id: str,
    body: TemplateBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    tid = _parse_uuid(template_id, "template_id")
    row = db.query(MetalsConfigTemplate).filter(MetalsConfigTemplate.id == tid).first()
    if not row:
        raise HTTPException(status_code=404, detail="Template not found")
    row.name = body.name.strip()
    row.description = (body.description or "").strip() or None
    row.config_json = body.config_json or {}
    row.is_active = body.is_active
    row.updated_at = utcnow()
    log_metals_catalog_audit(db, entity_type="metals_config_template", entity_id=tid, action="update", user=user)
    db.commit()
    db.refresh(row)
    return _serialize_template(row)


@router.delete("/templates/{template_id}")
def delete_template(
    template_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_settings_write(user)
    tid = _parse_uuid(template_id, "template_id")
    row = db.query(MetalsConfigTemplate).filter(MetalsConfigTemplate.id == tid).first()
    if not row:
        raise HTTPException(status_code=404, detail="Template not found")
    db.delete(row)
    log_metals_catalog_audit(db, entity_type="metals_config_template", entity_id=tid, action="delete", user=user)
    db.commit()
    return {"ok": True}
