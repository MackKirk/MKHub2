"""Staff APIs for MK Metals Product Management Foundation (Hub Our Products)."""
from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from ..auth.security import get_current_user, get_current_user_bearer_or_query_token
from ..db import get_db
from ..models.models import (
    FileObject,
    MetalsCatalogCategory,
    MetalsCatalogProduct,
    MetalsConfigTemplate,
    MetalsProductCoating,
    MetalsProductColour,
    MetalsProductGauge,
    MetalsProductMaterial,
    MetalsProductMedia,
    MetalsProductOptionDefinition,
    MetalsProductOptionValue,
    MetalsProductOptionalService,
    MetalsProductSlugHistory,
    MetalsWebsiteSubmissionItem,
    User,
)
from ..services.file_object_read import read_file_object_bytes
from ..services.metals_catalog import (
    VALID_AVAILABILITY_STATUSES,
    VALID_MEDIA_KINDS,
    VALID_SALES_MODES,
    apply_publication_state,
    compute_product_validation_summary,
    ensure_unique_product_slug,
    is_file_object_referenced_in_catalog,
    log_metals_catalog_audit,
    require_catalog_publish,
    require_catalog_read,
    require_catalog_write,
    slugify,
    sync_product_primary_media,
    to_decimal,
    validate_option_value,
    validate_product_configuration,
)
from ..services.metals_website import (
    decode_image_data_url,
    serialize_catalog_product,
    store_catalog_image,
    store_catalog_media_file,
    utcnow,
)

router = APIRouter(prefix="/metals/catalog", tags=["metals-catalog"])


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------

class CategoryBody(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    slug: Optional[str] = Field(default=None, max_length=100)
    description: Optional[str] = None
    sort_index: int = 0
    is_published: bool = True


class ProductCreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    sku: Optional[str] = Field(default=None, max_length=80)
    slug: Optional[str] = None
    category_id: Optional[str] = None
    short_description: Optional[str] = Field(default=None, max_length=500)
    description: Optional[str] = None
    specs: Optional[dict] = None
    image_url: Optional[str] = Field(default=None, max_length=1024)
    sales_mode: str = "quote_only"
    default_uom_code: Optional[str] = Field(default=None, max_length=40)
    min_order_qty: Optional[float] = None
    max_order_qty: Optional[float] = None
    qty_step: Optional[float] = None
    lead_time_note: Optional[str] = Field(default=None, max_length=255)
    availability_status: str = "made_to_order"
    allow_custom_request_notes: bool = True
    custom_request_label: Optional[str] = Field(default=None, max_length=255)
    is_published: bool = False
    sort_index: int = 0
    image_base64: Optional[str] = None


class ProductUpdateBody(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    sku: Optional[str] = Field(default=None, max_length=80)
    slug: Optional[str] = None
    category_id: Optional[str] = None
    short_description: Optional[str] = Field(default=None, max_length=500)
    description: Optional[str] = None
    specs: Optional[dict] = None
    image_url: Optional[str] = Field(default=None, max_length=1024)
    sales_mode: Optional[str] = None
    default_uom_code: Optional[str] = Field(default=None, max_length=40)
    min_order_qty: Optional[float] = None
    max_order_qty: Optional[float] = None
    qty_step: Optional[float] = None
    lead_time_note: Optional[str] = Field(default=None, max_length=255)
    availability_status: Optional[str] = None
    allow_custom_request_notes: Optional[bool] = None
    custom_request_label: Optional[str] = Field(default=None, max_length=255)
    is_published: Optional[bool] = None
    lifecycle_status: Optional[str] = None
    sort_index: Optional[int] = None
    image_base64: Optional[str] = None
    clear_image: bool = False


class ProductPatchBody(BaseModel):
    is_published: Optional[bool] = None
    lifecycle_status: Optional[str] = None
    sort_index: Optional[int] = None


class ImageBase64Body(BaseModel):
    image_base64: str


class MediaPatchBody(BaseModel):
    title: Optional[str] = Field(default=None, max_length=255)
    alt_text: Optional[str] = Field(default=None, max_length=500)
    is_primary: Optional[bool] = None
    is_public: Optional[bool] = None
    sort_index: Optional[int] = None


class MediaReorderBody(BaseModel):
    media_ids: List[str] = Field(default_factory=list)


class ProductMaterialLinkIn(BaseModel):
    material_id: str
    is_default: bool = False
    sort_index: int = 0


class ProductGaugeLinkIn(BaseModel):
    material_id: Optional[str] = None
    gauge_id: str
    is_default: bool = False
    sort_index: int = 0


class ProductCoatingLinkIn(BaseModel):
    material_id: Optional[str] = None
    coating_id: str
    is_default: bool = False
    sort_index: int = 0


class ProductColourLinkIn(BaseModel):
    colour_id: str
    is_default: bool = False
    sort_index: int = 0


class OptionValueIn(BaseModel):
    value_text: str = Field(min_length=1, max_length=160)
    numeric_value: Optional[float] = None
    label: Optional[str] = Field(default=None, max_length=255)
    is_default: bool = False
    sort_index: int = 0
    is_active: bool = True


class OptionDefinitionIn(BaseModel):
    code: str = Field(min_length=1, max_length=80)
    label: str = Field(min_length=1, max_length=255)
    option_type: str
    data_type: str = "number"
    unit_code: Optional[str] = Field(default=None, max_length=40)
    is_required: bool = True
    sort_index: int = 0
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    step_value: Optional[float] = None
    default_value_text: Optional[str] = Field(default=None, max_length=255)
    fixed_value_text: Optional[str] = Field(default=None, max_length=255)
    library_type: Optional[str] = Field(default=None, max_length=40)
    help_text: Optional[str] = Field(default=None, max_length=500)
    is_active: bool = True
    values: List[OptionValueIn] = Field(default_factory=list)


class ProductServiceLinkIn(BaseModel):
    service_id: str
    is_default: bool = False
    sort_index: int = 0


class ProductConfigurationBody(BaseModel):
    materials: List[ProductMaterialLinkIn] = Field(default_factory=list)
    gauges: List[ProductGaugeLinkIn] = Field(default_factory=list)
    coatings: List[ProductCoatingLinkIn] = Field(default_factory=list)
    colours: List[ProductColourLinkIn] = Field(default_factory=list)
    option_definitions: List[OptionDefinitionIn] = Field(default_factory=list)
    optional_services: List[ProductServiceLinkIn] = Field(default_factory=list)


class ApplyTemplateBody(BaseModel):
    template_id: str


class ValidateSelectionBody(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_uuid(value: Optional[str], *, field: str = "id") -> Optional[uuid.UUID]:
    if value is None or value == "":
        return None
    try:
        return uuid.UUID(str(value))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid {field}") from e


def _get_product(db: Session, product_id: str) -> MetalsCatalogProduct:
    try:
        pid = uuid.UUID(product_id)
    except Exception as e:
        raise HTTPException(status_code=404, detail="Not found") from e
    row = (
        db.query(MetalsCatalogProduct)
        .options(joinedload(MetalsCatalogProduct.category))
        .filter(MetalsCatalogProduct.id == pid)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Not found")
    return row


def _resolve_category_id(db: Session, category_id: Optional[str]) -> Optional[uuid.UUID]:
    if category_id is None or category_id == "":
        return None
    cid = _parse_uuid(category_id, field="category_id")
    assert cid is not None
    cat = db.query(MetalsCatalogCategory).filter(MetalsCatalogCategory.id == cid).first()
    if not cat:
        raise HTTPException(status_code=400, detail="Category not found")
    return cid


def _validate_sku_unique(db: Session, sku: Optional[str], *, exclude_id: Optional[uuid.UUID] = None) -> Optional[str]:
    cleaned = (sku or "").strip() or None
    if not cleaned:
        return None
    q = db.query(MetalsCatalogProduct).filter(MetalsCatalogProduct.sku == cleaned)
    if exclude_id is not None:
        q = q.filter(MetalsCatalogProduct.id != exclude_id)
    if q.first():
        raise HTTPException(status_code=409, detail=f"SKU '{cleaned}' is already in use")
    return cleaned


def _serialize_media_row(m: MetalsProductMedia, *, product_id: uuid.UUID) -> dict[str, Any]:
    return {
        "id": str(m.id),
        "product_id": str(m.product_id),
        "file_object_id": str(m.file_object_id),
        "media_kind": m.media_kind,
        "title": m.title,
        "alt_text": m.alt_text,
        "sort_index": m.sort_index,
        "is_primary": bool(m.is_primary),
        "is_public": bool(m.is_public),
        "staff_url": f"/metals/catalog/products/{product_id}/media/{m.id}/file?v={m.file_object_id}",
        "public_url": (
            f"/public/metals/catalog/products/{product_id}/media/{m.id}?v={m.file_object_id}"
            if m.is_public
            else None
        ),
        "created_at": m.created_at.isoformat() if m.created_at else None,
    }


def _serialize_product_configuration(db: Session, product_id: uuid.UUID) -> dict[str, Any]:
    mats = (
        db.query(MetalsProductMaterial)
        .filter(MetalsProductMaterial.product_id == product_id)
        .order_by(MetalsProductMaterial.sort_index.asc())
        .all()
    )
    gauges = (
        db.query(MetalsProductGauge)
        .filter(MetalsProductGauge.product_id == product_id)
        .order_by(MetalsProductGauge.sort_index.asc())
        .all()
    )
    coatings = (
        db.query(MetalsProductCoating)
        .filter(MetalsProductCoating.product_id == product_id)
        .order_by(MetalsProductCoating.sort_index.asc())
        .all()
    )
    colours = (
        db.query(MetalsProductColour)
        .filter(MetalsProductColour.product_id == product_id)
        .order_by(MetalsProductColour.sort_index.asc())
        .all()
    )
    opt_defs = (
        db.query(MetalsProductOptionDefinition)
        .filter(MetalsProductOptionDefinition.product_id == product_id)
        .order_by(MetalsProductOptionDefinition.sort_index.asc(), MetalsProductOptionDefinition.label.asc())
        .all()
    )
    opt_def_ids = [d.id for d in opt_defs]
    vals_by_def: dict[uuid.UUID, list[MetalsProductOptionValue]] = {}
    if opt_def_ids:
        all_vals = (
            db.query(MetalsProductOptionValue)
            .filter(MetalsProductOptionValue.option_definition_id.in_(opt_def_ids))
            .order_by(MetalsProductOptionValue.sort_index.asc())
            .all()
        )
        for v in all_vals:
            vals_by_def.setdefault(v.option_definition_id, []).append(v)

    svcs = (
        db.query(MetalsProductOptionalService)
        .filter(MetalsProductOptionalService.product_id == product_id)
        .order_by(MetalsProductOptionalService.sort_index.asc())
        .all()
    )

    return {
        "materials": [
            {"material_id": str(r.material_id), "is_default": bool(r.is_default), "sort_index": r.sort_index}
            for r in mats
        ],
        "gauges": [
            {
                "material_id": str(r.material_id) if r.material_id else None,
                "gauge_id": str(r.gauge_id),
                "is_default": bool(r.is_default),
                "sort_index": r.sort_index,
            }
            for r in gauges
        ],
        "coatings": [
            {
                "material_id": str(r.material_id) if r.material_id else None,
                "coating_id": str(r.coating_id),
                "is_default": bool(r.is_default),
                "sort_index": r.sort_index,
            }
            for r in coatings
        ],
        "colours": [
            {"colour_id": str(r.colour_id), "is_default": bool(r.is_default), "sort_index": r.sort_index}
            for r in colours
        ],
        "option_definitions": [
            {
                "id": str(d.id),
                "code": d.code,
                "label": d.label,
                "option_type": d.option_type,
                "data_type": d.data_type,
                "unit_code": d.unit_code,
                "is_required": bool(d.is_required),
                "sort_index": d.sort_index,
                "min_value": float(d.min_value) if d.min_value is not None else None,
                "max_value": float(d.max_value) if d.max_value is not None else None,
                "step_value": float(d.step_value) if d.step_value is not None else None,
                "default_value_text": d.default_value_text,
                "fixed_value_text": d.fixed_value_text,
                "library_type": d.library_type,
                "help_text": d.help_text,
                "is_active": bool(d.is_active),
                "values": [
                    {
                        "id": str(v.id),
                        "value_text": v.value_text,
                        "numeric_value": float(v.numeric_value) if v.numeric_value is not None else None,
                        "label": v.label,
                        "is_default": bool(v.is_default),
                        "sort_index": v.sort_index,
                        "is_active": bool(v.is_active),
                    }
                    for v in vals_by_def.get(d.id, [])
                ],
            }
            for d in opt_defs
        ],
        "optional_services": [
            {"service_id": str(r.service_id), "is_default": bool(r.is_default), "sort_index": r.sort_index}
            for r in svcs
        ],
    }


def _staff_serialize(p: MetalsCatalogProduct) -> dict[str, Any]:
    return serialize_catalog_product(p, include_unpublished=True, for_public=False)


def _staff_serialize_detail(db: Session, p: MetalsCatalogProduct) -> dict[str, Any]:
    data = _staff_serialize(p)
    media_rows = (
        db.query(MetalsProductMedia)
        .filter(MetalsProductMedia.product_id == p.id)
        .order_by(MetalsProductMedia.is_primary.desc(), MetalsProductMedia.sort_index.asc(), MetalsProductMedia.created_at.asc())
        .all()
    )
    slug_hist = (
        db.query(MetalsProductSlugHistory)
        .filter(MetalsProductSlugHistory.product_id == p.id)
        .order_by(MetalsProductSlugHistory.created_at.desc())
        .all()
    )
    data["media"] = [_serialize_media_row(m, product_id=p.id) for m in media_rows]
    data["slug_history"] = [h.slug for h in slug_hist]
    data["configuration"] = _serialize_product_configuration(db, p.id)
    data["validation"] = compute_product_validation_summary(db, p)
    return data


def _attach_image_from_base64(
    db: Session,
    product: MetalsCatalogProduct,
    image_base64: str,
    user: User,
) -> None:
    content, content_type, original_name = decode_image_data_url(image_base64)
    fo = store_catalog_image(
        content=content,
        content_type=content_type,
        original_name=original_name,
        created_by=user.id,
        db=db,
    )
    db.query(MetalsProductMedia).filter(
        MetalsProductMedia.product_id == product.id,
        MetalsProductMedia.media_kind == "photo",
    ).update({"is_primary": False})
    db.add(
        MetalsProductMedia(
            product_id=product.id,
            file_object_id=fo.id,
            media_kind="photo",
            title=product.name,
            alt_text=product.name,
            sort_index=0,
            is_primary=True,
            is_public=True,
            created_at=utcnow(),
        )
    )
    product.image_file_object_id = fo.id
    product.image_url = f"/public/metals/catalog/products/{product.id}/image"


# ---------------------------------------------------------------------------
# Categories CRUD
# ---------------------------------------------------------------------------

@router.get("/categories")
def list_categories(
    include_archived: bool = Query(default=False),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_read(user)
    q = db.query(MetalsCatalogCategory)
    if not include_archived:
        q = q.filter(MetalsCatalogCategory.lifecycle_status != "archived")
    rows = q.order_by(MetalsCatalogCategory.sort_index.asc(), MetalsCatalogCategory.name.asc()).all()
    counts = dict(
        db.query(MetalsCatalogProduct.category_id, func.count(MetalsCatalogProduct.id))
        .group_by(MetalsCatalogProduct.category_id)
        .all()
    )
    return {
        "items": [
            {
                "id": str(c.id),
                "slug": c.slug,
                "name": c.name,
                "description": c.description,
                "sort_index": c.sort_index,
                "is_published": bool(c.is_published),
                "lifecycle_status": getattr(c, "lifecycle_status", None) or "active",
                "archived_at": c.archived_at.isoformat() if getattr(c, "archived_at", None) else None,
                "product_count": int(counts.get(c.id, 0)),
            }
            for c in rows
        ],
        "total": len(rows),
    }


@router.post("/categories", status_code=201)
def create_category(
    body: CategoryBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_write(user)
    base_slug = slugify(body.slug or body.name)[:100]
    if db.query(MetalsCatalogCategory).filter(MetalsCatalogCategory.slug == base_slug).first():
        raise HTTPException(status_code=409, detail=f"Category slug '{base_slug}' already exists")
    now = utcnow()
    row = MetalsCatalogCategory(
        slug=base_slug,
        name=body.name.strip(),
        description=(body.description or "").strip() or None,
        sort_index=body.sort_index,
        is_published=bool(body.is_published),
        lifecycle_status="active",
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    log_metals_catalog_audit(
        db, entity_type="metals_catalog_category", entity_id=row.id, action="create", user=user, changes={"name": row.name, "slug": row.slug}
    )
    db.commit()
    db.refresh(row)
    return {
        "id": str(row.id),
        "slug": row.slug,
        "name": row.name,
        "description": row.description,
        "sort_index": row.sort_index,
        "is_published": bool(row.is_published),
        "lifecycle_status": row.lifecycle_status,
        "product_count": 0,
    }


@router.put("/categories/{category_id}")
def update_category(
    category_id: str,
    body: CategoryBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_write(user)
    cid = _parse_uuid(category_id, field="category_id")
    row = db.query(MetalsCatalogCategory).filter(MetalsCatalogCategory.id == cid).first()
    if not row:
        raise HTTPException(status_code=404, detail="Category not found")
    if body.slug is not None and body.slug.strip():
        new_slug = slugify(body.slug)[:100]
        if (
            new_slug != row.slug
            and db.query(MetalsCatalogCategory).filter(MetalsCatalogCategory.slug == new_slug).first()
        ):
            raise HTTPException(status_code=409, detail=f"Category slug '{new_slug}' already exists")
        row.slug = new_slug
    row.name = body.name.strip()
    row.description = (body.description or "").strip() or None
    row.sort_index = body.sort_index
    row.is_published = bool(body.is_published) if row.lifecycle_status != "archived" else False
    row.updated_at = utcnow()
    log_metals_catalog_audit(
        db, entity_type="metals_catalog_category", entity_id=row.id, action="update", user=user, changes={"name": row.name, "slug": row.slug, "is_published": row.is_published}
    )
    db.commit()
    db.refresh(row)
    count = db.query(MetalsCatalogProduct).filter(MetalsCatalogProduct.category_id == row.id).count()
    return {
        "id": str(row.id),
        "slug": row.slug,
        "name": row.name,
        "description": row.description,
        "sort_index": row.sort_index,
        "is_published": bool(row.is_published),
        "lifecycle_status": row.lifecycle_status,
        "product_count": count,
    }


@router.post("/categories/{category_id}/archive")
def archive_category(
    category_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_write(user)
    cid = _parse_uuid(category_id, field="category_id")
    row = db.query(MetalsCatalogCategory).filter(MetalsCatalogCategory.id == cid).first()
    if not row:
        raise HTTPException(status_code=404, detail="Category not found")
    row.lifecycle_status = "archived"
    row.is_published = False
    row.archived_at = utcnow()
    row.updated_at = utcnow()
    log_metals_catalog_audit(db, entity_type="metals_catalog_category", entity_id=row.id, action="archive", user=user)
    db.commit()
    return {"ok": True, "lifecycle_status": "archived"}


@router.post("/categories/{category_id}/restore")
def restore_category(
    category_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_write(user)
    cid = _parse_uuid(category_id, field="category_id")
    row = db.query(MetalsCatalogCategory).filter(MetalsCatalogCategory.id == cid).first()
    if not row:
        raise HTTPException(status_code=404, detail="Category not found")
    row.lifecycle_status = "active"
    row.archived_at = None
    row.updated_at = utcnow()
    log_metals_catalog_audit(db, entity_type="metals_catalog_category", entity_id=row.id, action="restore", user=user)
    db.commit()
    return {"ok": True, "lifecycle_status": "active"}


@router.delete("/categories/{category_id}")
def delete_category(
    category_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_write(user)
    cid = _parse_uuid(category_id, field="category_id")
    row = db.query(MetalsCatalogCategory).filter(MetalsCatalogCategory.id == cid).first()
    if not row:
        raise HTTPException(status_code=404, detail="Category not found")
    prod_count = db.query(MetalsCatalogProduct).filter(MetalsCatalogProduct.category_id == cid).count()
    if prod_count > 0:
        raise HTTPException(
            status_code=409,
            detail=f"Category is assigned to {prod_count} product(s). Reassign or archive instead of deleting.",
        )
    db.delete(row)
    log_metals_catalog_audit(db, entity_type="metals_catalog_category", entity_id=cid, action="delete", user=user)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Products List, Create, Detail, Update, Publish, Archive, Duplicate
# ---------------------------------------------------------------------------

@router.get("/products")
def list_products(
    q: Optional[str] = Query(default=None),
    category_id: Optional[str] = Query(default=None),
    sales_mode: Optional[str] = Query(default=None),
    lifecycle_status: Optional[str] = Query(default=None),
    is_published: Optional[bool] = Query(default=None),
    include_archived: bool = Query(default=True),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_read(user)
    query = db.query(MetalsCatalogProduct).options(joinedload(MetalsCatalogProduct.category))
    if category_id:
        cid = _parse_uuid(category_id, field="category_id")
        query = query.filter(MetalsCatalogProduct.category_id == cid)
    if sales_mode:
        query = query.filter(MetalsCatalogProduct.sales_mode == sales_mode)
    if lifecycle_status:
        query = query.filter(MetalsCatalogProduct.lifecycle_status == lifecycle_status)
    elif not include_archived:
        query = query.filter(MetalsCatalogProduct.lifecycle_status != "archived")
    if is_published is not None:
        query = query.filter(MetalsCatalogProduct.is_published.is_(is_published))
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(
            or_(
                MetalsCatalogProduct.name.ilike(like),
                MetalsCatalogProduct.slug.ilike(like),
                MetalsCatalogProduct.sku.ilike(like),
                MetalsCatalogProduct.short_description.ilike(like),
            )
        )
    rows = (
        query.order_by(
            MetalsCatalogProduct.sort_index.asc(),
            MetalsCatalogProduct.name.asc(),
        ).all()
    )
    return {
        "items": [_staff_serialize(p) for p in rows],
        "total": len(rows),
    }


@router.get("/products/{product_id}")
def get_product(
    product_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_read(user)
    p = _get_product(db, product_id)
    return _staff_serialize_detail(db, p)


@router.post("/products", status_code=201)
def create_product(
    body: ProductCreateBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_write(user)
    if body.is_published:
        require_catalog_publish(user)
    if body.sales_mode not in VALID_SALES_MODES:
        raise HTTPException(status_code=400, detail=f"Invalid sales_mode: {body.sales_mode}")
    if body.availability_status not in VALID_AVAILABILITY_STATUSES:
        raise HTTPException(status_code=400, detail=f"Invalid availability_status: {body.availability_status}")

    cat_id = _resolve_category_id(db, body.category_id)
    sku = _validate_sku_unique(db, body.sku)
    slug = ensure_unique_product_slug(db, (body.slug or body.name).strip())
    now = utcnow()
    p = MetalsCatalogProduct(
        name=body.name.strip(),
        sku=sku,
        slug=slug,
        category_id=cat_id,
        short_description=(body.short_description or "").strip() or None,
        description=(body.description or "").strip() or None,
        specs=body.specs or {},
        image_url=(body.image_url or "").strip() or None,
        sales_mode=body.sales_mode,
        default_uom_code=(body.default_uom_code or "").strip() or None,
        min_order_qty=to_decimal(body.min_order_qty, "min_order_qty"),
        max_order_qty=to_decimal(body.max_order_qty, "max_order_qty"),
        qty_step=to_decimal(body.qty_step, "qty_step"),
        lead_time_note=(body.lead_time_note or "").strip() or None,
        availability_status=body.availability_status,
        allow_custom_request_notes=bool(body.allow_custom_request_notes),
        custom_request_label=(body.custom_request_label or "").strip() or None,
        sort_index=body.sort_index,
        created_by_user_id=user.id,
        updated_by_user_id=user.id,
        created_at=now,
        updated_at=now,
    )
    apply_publication_state(p, lifecycle_status="active" if body.is_published else "draft", is_published=body.is_published, now=now)
    db.add(p)
    db.flush()
    if body.image_base64:
        _attach_image_from_base64(db, p, body.image_base64, user)
    log_metals_catalog_audit(
        db,
        entity_type="metals_catalog_product",
        entity_id=p.id,
        action="create",
        user=user,
        changes={"name": p.name, "slug": p.slug, "sales_mode": p.sales_mode, "is_published": p.is_published},
    )
    db.commit()
    db.refresh(p)
    return _staff_serialize_detail(db, _get_product(db, str(p.id)))


@router.put("/products/{product_id}")
def update_product(
    product_id: str,
    body: ProductUpdateBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_write(user)
    p = _get_product(db, product_id)
    now = utcnow()
    fields = body.model_fields_set

    # Check publish/archive permission if publication state is being changed
    if (
        ("is_published" in fields and body.is_published is not None and bool(body.is_published) != bool(p.is_published))
        or (
            "lifecycle_status" in fields
            and body.lifecycle_status is not None
            and body.lifecycle_status != p.lifecycle_status
        )
    ):
        require_catalog_publish(user)

    if "name" in fields and body.name is not None:
        p.name = body.name.strip()
    if "sku" in fields:
        p.sku = _validate_sku_unique(db, body.sku, exclude_id=p.id)
    if "slug" in fields and body.slug is not None and body.slug.strip():
        new_slug = ensure_unique_product_slug(db, body.slug.strip(), exclude_product_id=p.id)
        if new_slug != p.slug:
            old_slug = p.slug
            # Record old slug in history if product was ever published
            if p.is_published or p.published_at is not None:
                existing_hist = (
                    db.query(MetalsProductSlugHistory)
                    .filter(MetalsProductSlugHistory.slug == old_slug)
                    .first()
                )
                if not existing_hist:
                    db.add(MetalsProductSlugHistory(product_id=p.id, slug=old_slug, created_at=now))
            # If the new slug previously belonged to this product's history, remove it from history
            db.query(MetalsProductSlugHistory).filter(
                MetalsProductSlugHistory.product_id == p.id,
                MetalsProductSlugHistory.slug == new_slug,
            ).delete()
            p.slug = new_slug
    if "category_id" in fields:
        p.category_id = _resolve_category_id(db, body.category_id)
    if "short_description" in fields:
        p.short_description = (body.short_description or "").strip() or None
    if "description" in fields:
        p.description = (body.description or "").strip() or None
    if "specs" in fields:
        p.specs = body.specs if body.specs is not None else {}
    if "sales_mode" in fields and body.sales_mode is not None:
        if body.sales_mode not in VALID_SALES_MODES:
            raise HTTPException(status_code=400, detail=f"Invalid sales_mode: {body.sales_mode}")
        p.sales_mode = body.sales_mode
    if "default_uom_code" in fields:
        p.default_uom_code = (body.default_uom_code or "").strip() or None
    if "min_order_qty" in fields:
        p.min_order_qty = to_decimal(body.min_order_qty, "min_order_qty")
    if "max_order_qty" in fields:
        p.max_order_qty = to_decimal(body.max_order_qty, "max_order_qty")
    if "qty_step" in fields:
        p.qty_step = to_decimal(body.qty_step, "qty_step")
    if "lead_time_note" in fields:
        p.lead_time_note = (body.lead_time_note or "").strip() or None
    if "availability_status" in fields and body.availability_status is not None:
        if body.availability_status not in VALID_AVAILABILITY_STATUSES:
            raise HTTPException(status_code=400, detail=f"Invalid availability_status: {body.availability_status}")
        p.availability_status = body.availability_status
    if "allow_custom_request_notes" in fields and body.allow_custom_request_notes is not None:
        p.allow_custom_request_notes = bool(body.allow_custom_request_notes)
    if "custom_request_label" in fields:
        p.custom_request_label = (body.custom_request_label or "").strip() or None
    if "sort_index" in fields and body.sort_index is not None:
        p.sort_index = body.sort_index

    if "lifecycle_status" in fields or "is_published" in fields:
        apply_publication_state(
            p,
            lifecycle_status=body.lifecycle_status if "lifecycle_status" in fields else None,
            is_published=body.is_published if "is_published" in fields else None,
            now=now,
        )

    if body.clear_image:
        p.image_file_object_id = None
        p.image_url = None
    elif body.image_base64:
        _attach_image_from_base64(db, p, body.image_base64, user)
    elif "image_url" in fields and body.image_url is not None:
        if not body.image_url.startswith("/public/metals/catalog/products/"):
            p.image_file_object_id = None
            p.image_url = body.image_url.strip() or None

    p.updated_by_user_id = user.id
    p.updated_at = now
    log_metals_catalog_audit(
        db,
        entity_type="metals_catalog_product",
        entity_id=p.id,
        action="update",
        user=user,
        changes={"fields": sorted(list(fields))},
    )
    db.commit()
    return _staff_serialize_detail(db, _get_product(db, str(p.id)))


@router.patch("/products/{product_id}")
def patch_product(
    product_id: str,
    body: ProductPatchBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    p = _get_product(db, product_id)
    now = utcnow()
    if body.is_published is not None or body.lifecycle_status is not None:
        require_catalog_publish(user)
        apply_publication_state(
            p,
            lifecycle_status=body.lifecycle_status,
            is_published=body.is_published,
            now=now,
        )
    else:
        require_catalog_write(user)
    if body.sort_index is not None:
        p.sort_index = body.sort_index
    p.updated_by_user_id = user.id
    p.updated_at = now
    log_metals_catalog_audit(
        db,
        entity_type="metals_catalog_product",
        entity_id=p.id,
        action="patch",
        user=user,
        changes={"is_published": p.is_published, "lifecycle_status": p.lifecycle_status, "sort_index": p.sort_index},
    )
    db.commit()
    return _staff_serialize_detail(db, _get_product(db, str(p.id)))


@router.post("/products/{product_id}/publish")
def publish_product(
    product_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_publish(user)
    p = _get_product(db, product_id)
    if p.lifecycle_status == "archived":
        raise HTTPException(status_code=409, detail="Restore archived product before publishing.")
    validation = compute_product_validation_summary(db, p)
    if not validation["is_valid"]:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Product has invalid configuration errors and cannot be published.",
                "errors": validation["invalid_errors"],
            },
        )
    now = utcnow()
    apply_publication_state(p, lifecycle_status="active", is_published=True, now=now)
    p.updated_by_user_id = user.id
    p.updated_at = now
    log_metals_catalog_audit(db, entity_type="metals_catalog_product", entity_id=p.id, action="publish", user=user)
    db.commit()
    return _staff_serialize_detail(db, _get_product(db, str(p.id)))


@router.post("/products/{product_id}/unpublish")
def unpublish_product(
    product_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_publish(user)
    p = _get_product(db, product_id)
    now = utcnow()
    apply_publication_state(p, lifecycle_status="draft", is_published=False, now=now)
    p.updated_by_user_id = user.id
    p.updated_at = now
    log_metals_catalog_audit(db, entity_type="metals_catalog_product", entity_id=p.id, action="unpublish", user=user)
    db.commit()
    return _staff_serialize_detail(db, _get_product(db, str(p.id)))


@router.post("/products/{product_id}/archive")
def archive_product(
    product_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_publish(user)
    p = _get_product(db, product_id)
    now = utcnow()
    apply_publication_state(p, lifecycle_status="archived", is_published=False, now=now)
    p.updated_by_user_id = user.id
    p.updated_at = now
    log_metals_catalog_audit(db, entity_type="metals_catalog_product", entity_id=p.id, action="archive", user=user)
    db.commit()
    return _staff_serialize_detail(db, _get_product(db, str(p.id)))


@router.post("/products/{product_id}/restore")
def restore_product(
    product_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_publish(user)
    p = _get_product(db, product_id)
    now = utcnow()
    apply_publication_state(p, lifecycle_status="draft", is_published=False, now=now)
    p.updated_by_user_id = user.id
    p.updated_at = now
    log_metals_catalog_audit(db, entity_type="metals_catalog_product", entity_id=p.id, action="restore", user=user)
    db.commit()
    return _staff_serialize_detail(db, _get_product(db, str(p.id)))


@router.post("/products/{product_id}/duplicate", status_code=201)
def duplicate_product(
    product_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_write(user)
    src = _get_product(db, product_id)
    now = utcnow()
    new_name = f"{src.name} (Copy)"[:255]
    new_slug = ensure_unique_product_slug(db, f"{src.slug}-copy")
    clone = MetalsCatalogProduct(
        category_id=src.category_id,
        sku=None,
        slug=new_slug,
        name=new_name,
        short_description=src.short_description,
        description=src.description,
        specs=dict(src.specs or {}),
        image_url=src.image_url,
        image_file_object_id=src.image_file_object_id,
        sales_mode=src.sales_mode,
        lifecycle_status="draft",
        is_published=False,
        is_online_purchasable=False,
        default_uom_code=src.default_uom_code,
        min_order_qty=src.min_order_qty,
        max_order_qty=src.max_order_qty,
        qty_step=src.qty_step,
        lead_time_note=src.lead_time_note,
        availability_status=src.availability_status,
        allow_custom_request_notes=src.allow_custom_request_notes,
        custom_request_label=src.custom_request_label,
        template_id=src.template_id,
        sort_index=src.sort_index,
        created_by_user_id=user.id,
        updated_by_user_id=user.id,
        created_at=now,
        updated_at=now,
    )
    db.add(clone)
    db.flush()
    if clone.image_file_object_id:
        clone.image_url = f"/public/metals/catalog/products/{clone.id}/image"

    # Safely reuse FileObject references in metals_product_media
    for m in db.query(MetalsProductMedia).filter(MetalsProductMedia.product_id == src.id).all():
        db.add(
            MetalsProductMedia(
                product_id=clone.id,
                file_object_id=m.file_object_id,
                media_kind=m.media_kind,
                title=m.title,
                alt_text=m.alt_text,
                sort_index=m.sort_index,
                is_primary=m.is_primary,
                is_public=m.is_public,
                created_at=now,
            )
        )

    for r in db.query(MetalsProductMaterial).filter(MetalsProductMaterial.product_id == src.id).all():
        db.add(MetalsProductMaterial(product_id=clone.id, material_id=r.material_id, is_default=r.is_default, sort_index=r.sort_index))
    for r in db.query(MetalsProductGauge).filter(MetalsProductGauge.product_id == src.id).all():
        db.add(MetalsProductGauge(product_id=clone.id, material_id=r.material_id, gauge_id=r.gauge_id, is_default=r.is_default, sort_index=r.sort_index))
    for r in db.query(MetalsProductCoating).filter(MetalsProductCoating.product_id == src.id).all():
        db.add(MetalsProductCoating(product_id=clone.id, material_id=r.material_id, coating_id=r.coating_id, is_default=r.is_default, sort_index=r.sort_index))
    for r in db.query(MetalsProductColour).filter(MetalsProductColour.product_id == src.id).all():
        db.add(MetalsProductColour(product_id=clone.id, colour_id=r.colour_id, is_default=r.is_default, sort_index=r.sort_index))
    for r in db.query(MetalsProductOptionalService).filter(MetalsProductOptionalService.product_id == src.id).all():
        db.add(MetalsProductOptionalService(product_id=clone.id, service_id=r.service_id, is_default=r.is_default, sort_index=r.sort_index))

    for d in db.query(MetalsProductOptionDefinition).filter(MetalsProductOptionDefinition.product_id == src.id).all():
        new_def = MetalsProductOptionDefinition(
            product_id=clone.id,
            code=d.code,
            label=d.label,
            option_type=d.option_type,
            data_type=d.data_type,
            unit_code=d.unit_code,
            is_required=d.is_required,
            sort_index=d.sort_index,
            min_value=d.min_value,
            max_value=d.max_value,
            step_value=d.step_value,
            default_value_text=d.default_value_text,
            fixed_value_text=d.fixed_value_text,
            library_type=d.library_type,
            help_text=d.help_text,
            is_active=d.is_active,
            created_at=now,
            updated_at=now,
        )
        db.add(new_def)
        db.flush()
        for v in db.query(MetalsProductOptionValue).filter(MetalsProductOptionValue.option_definition_id == d.id).all():
            db.add(
                MetalsProductOptionValue(
                    option_definition_id=new_def.id,
                    value_text=v.value_text,
                    numeric_value=v.numeric_value,
                    label=v.label,
                    is_default=v.is_default,
                    sort_index=v.sort_index,
                    is_active=v.is_active,
                )
            )

    log_metals_catalog_audit(
        db,
        entity_type="metals_catalog_product",
        entity_id=clone.id,
        action="duplicate",
        user=user,
        changes={"source_product_id": str(src.id), "slug": clone.slug},
    )
    db.commit()
    return _staff_serialize_detail(db, _get_product(db, str(clone.id)))


@router.delete("/products/{product_id}")
def delete_product(
    product_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_publish(user)
    p = _get_product(db, product_id)
    ref_count = (
        db.query(MetalsWebsiteSubmissionItem)
        .filter(MetalsWebsiteSubmissionItem.catalog_product_id == p.id)
        .count()
    )
    if ref_count > 0:
        raise HTTPException(
            status_code=409,
            detail=(
                f"This product is referenced by {ref_count} website submission item(s). "
                "Archive it instead of deleting."
            ),
        )
    pid = p.id
    db.delete(p)
    log_metals_catalog_audit(db, entity_type="metals_catalog_product", entity_id=pid, action="delete", user=user)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Product Connected Configuration & Option Builder
# ---------------------------------------------------------------------------

@router.put("/products/{product_id}/configuration")
def save_product_configuration(
    product_id: str,
    body: ProductConfigurationBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_write(user)
    p = _get_product(db, product_id)
    now = utcnow()

    material_ids = [_parse_uuid(m.material_id, field="material_id") for m in body.materials]
    gauge_links = [
        {
            "material_id": _parse_uuid(g.material_id, field="material_id") if g.material_id else None,
            "gauge_id": _parse_uuid(g.gauge_id, field="gauge_id"),
            "is_default": g.is_default,
            "sort_index": g.sort_index,
        }
        for g in body.gauges
    ]
    coating_links = [
        {
            "material_id": _parse_uuid(c.material_id, field="material_id") if c.material_id else None,
            "coating_id": _parse_uuid(c.coating_id, field="coating_id"),
            "is_default": c.is_default,
            "sort_index": c.sort_index,
        }
        for c in body.coatings
    ]
    colour_ids = [_parse_uuid(c.colour_id, field="colour_id") for c in body.colours]
    service_ids = [_parse_uuid(s.service_id, field="service_id") for s in body.optional_services]
    opt_dicts = [d.model_dump() for d in body.option_definitions]

    errors = validate_product_configuration(
        db,
        material_ids=[x for x in material_ids if x is not None],
        gauge_links=gauge_links,
        coating_links=coating_links,
        colour_ids=[x for x in colour_ids if x is not None],
        option_definitions=opt_dicts,
        optional_service_ids=[x for x in service_ids if x is not None],
    )
    if errors:
        raise HTTPException(
            status_code=422,
            detail={"message": "Invalid product configuration.", "errors": errors},
        )

    # Replace configuration links atomically
    db.query(MetalsProductMaterial).filter(MetalsProductMaterial.product_id == p.id).delete()
    for idx, m in enumerate(body.materials):
        mid = _parse_uuid(m.material_id, field="material_id")
        if mid:
            db.add(MetalsProductMaterial(product_id=p.id, material_id=mid, is_default=m.is_default, sort_index=m.sort_index or idx))

    db.query(MetalsProductGauge).filter(MetalsProductGauge.product_id == p.id).delete()
    for idx, g in enumerate(gauge_links):
        if g["gauge_id"]:
            db.add(
                MetalsProductGauge(
                    product_id=p.id,
                    material_id=g["material_id"],
                    gauge_id=g["gauge_id"],
                    is_default=bool(g["is_default"]),
                    sort_index=g["sort_index"] or idx,
                )
            )

    db.query(MetalsProductCoating).filter(MetalsProductCoating.product_id == p.id).delete()
    for idx, c in enumerate(coating_links):
        if c["coating_id"]:
            db.add(
                MetalsProductCoating(
                    product_id=p.id,
                    material_id=c["material_id"],
                    coating_id=c["coating_id"],
                    is_default=bool(c["is_default"]),
                    sort_index=c["sort_index"] or idx,
                )
            )

    db.query(MetalsProductColour).filter(MetalsProductColour.product_id == p.id).delete()
    for idx, c in enumerate(body.colours):
        cid = _parse_uuid(c.colour_id, field="colour_id")
        if cid:
            db.add(MetalsProductColour(product_id=p.id, colour_id=cid, is_default=c.is_default, sort_index=c.sort_index or idx))

    db.query(MetalsProductOptionalService).filter(MetalsProductOptionalService.product_id == p.id).delete()
    for idx, s in enumerate(body.optional_services):
        sid = _parse_uuid(s.service_id, field="service_id")
        if sid:
            db.add(MetalsProductOptionalService(product_id=p.id, service_id=sid, is_default=s.is_default, sort_index=s.sort_index or idx))

    # Replace option definitions & values
    existing_def_ids = [
        d.id for d in db.query(MetalsProductOptionDefinition).filter(MetalsProductOptionDefinition.product_id == p.id).all()
    ]
    if existing_def_ids:
        db.query(MetalsProductOptionValue).filter(
            MetalsProductOptionValue.option_definition_id.in_(existing_def_ids)
        ).delete(synchronize_session=False)
    db.query(MetalsProductOptionDefinition).filter(MetalsProductOptionDefinition.product_id == p.id).delete()

    for idx, d in enumerate(body.option_definitions):
        new_def = MetalsProductOptionDefinition(
            product_id=p.id,
            code=slugify(d.code)[:80],
            label=d.label.strip(),
            option_type=d.option_type,
            data_type=d.data_type,
            unit_code=(d.unit_code or "").strip() or None,
            is_required=bool(d.is_required),
            sort_index=d.sort_index if d.sort_index is not None else idx,
            min_value=to_decimal(d.min_value, "min_value"),
            max_value=to_decimal(d.max_value, "max_value"),
            step_value=to_decimal(d.step_value, "step_value"),
            default_value_text=(d.default_value_text or "").strip() or None,
            fixed_value_text=(d.fixed_value_text or "").strip() or None,
            library_type=(d.library_type or "").strip() or None,
            help_text=(d.help_text or "").strip() or None,
            is_active=bool(d.is_active),
            created_at=now,
            updated_at=now,
        )
        db.add(new_def)
        db.flush()
        for v_idx, v in enumerate(d.values):
            num_val = to_decimal(v.numeric_value, "numeric_value")
            if num_val is None and d.data_type == "number":
                try:
                    num_val = Decimal(str(v.value_text).strip())
                except Exception:
                    num_val = None
            db.add(
                MetalsProductOptionValue(
                    option_definition_id=new_def.id,
                    value_text=v.value_text.strip(),
                    numeric_value=num_val,
                    label=(v.label or "").strip() or None,
                    is_default=bool(v.is_default),
                    sort_index=v.sort_index if v.sort_index is not None else v_idx,
                    is_active=bool(v.is_active),
                )
            )

    p.updated_by_user_id = user.id
    p.updated_at = now
    log_metals_catalog_audit(
        db,
        entity_type="metals_catalog_product",
        entity_id=p.id,
        action="update_configuration",
        user=user,
        changes={
            "materials": len(body.materials),
            "gauges": len(body.gauges),
            "coatings": len(body.coatings),
            "colours": len(body.colours),
            "option_definitions": len(body.option_definitions),
            "optional_services": len(body.optional_services),
        },
    )
    db.commit()
    return _staff_serialize_detail(db, _get_product(db, str(p.id)))


@router.post("/products/{product_id}/apply-template")
def apply_template_to_product(
    product_id: str,
    body: ApplyTemplateBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_write(user)
    p = _get_product(db, product_id)
    tid = _parse_uuid(body.template_id, field="template_id")
    tpl = db.query(MetalsConfigTemplate).filter(MetalsConfigTemplate.id == tid).first()
    if not tpl:
        raise HTTPException(status_code=404, detail="Template not found")
    cfg = tpl.config_json or {}
    payload = ProductConfigurationBody(
        materials=cfg.get("materials", []),
        gauges=cfg.get("gauges", []),
        coatings=cfg.get("coatings", []),
        colours=cfg.get("colours", []),
        option_definitions=cfg.get("option_definitions", []),
        optional_services=cfg.get("optional_services", []),
    )
    p.template_id = tpl.id
    return save_product_configuration(product_id, payload, db=db, user=user)


@router.post("/products/{product_id}/validate-selection")
def validate_product_selection(
    product_id: str,
    body: ValidateSelectionBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_read(user)
    p = _get_product(db, product_id)
    opt_defs = (
        db.query(MetalsProductOptionDefinition)
        .filter(
            MetalsProductOptionDefinition.product_id == p.id,
            MetalsProductOptionDefinition.is_active.is_(True),
        )
        .all()
    )
    errors: dict[str, str] = {}
    for d in opt_defs:
        vals = (
            db.query(MetalsProductOptionValue)
            .filter(MetalsProductOptionValue.option_definition_id == d.id)
            .all()
        )
        candidate = body.values.get(d.code)
        ok, msg = validate_option_value(d, vals, candidate)
        if not ok and msg:
            errors[d.code] = msg
    return {"valid": len(errors) == 0, "errors": errors}


# ---------------------------------------------------------------------------
# Multi-Media Gallery & Technical Documents + Legacy Image Endpoints
# ---------------------------------------------------------------------------

@router.post("/products/{product_id}/media", status_code=201)
async def upload_product_media(
    product_id: str,
    file: UploadFile = File(...),
    media_kind: str = Form("photo"),
    title: Optional[str] = Form(None),
    alt_text: Optional[str] = Form(None),
    is_primary: bool = Form(False),
    is_public: bool = Form(True),
    sort_index: int = Form(0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_write(user)
    p = _get_product(db, product_id)
    if media_kind not in VALID_MEDIA_KINDS:
        raise HTTPException(status_code=400, detail=f"Invalid media_kind: {media_kind}")
    content = await file.read()
    fo = store_catalog_media_file(
        content=content,
        content_type=file.content_type or "application/octet-stream",
        original_name=file.filename or f"{media_kind}.bin",
        media_kind=media_kind,
        created_by=user.id,
        db=db,
    )
    existing_photo_count = (
        db.query(MetalsProductMedia)
        .filter(MetalsProductMedia.product_id == p.id, MetalsProductMedia.media_kind == "photo")
        .count()
    )
    make_primary = media_kind == "photo" and (is_primary or existing_photo_count == 0)
    if make_primary:
        db.query(MetalsProductMedia).filter(
            MetalsProductMedia.product_id == p.id,
            MetalsProductMedia.media_kind == "photo",
        ).update({"is_primary": False})

    row = MetalsProductMedia(
        product_id=p.id,
        file_object_id=fo.id,
        media_kind=media_kind,
        title=(title or "").strip() or (file.filename or "").strip() or None,
        alt_text=(alt_text or "").strip() or None,
        sort_index=sort_index,
        is_primary=make_primary,
        is_public=bool(is_public),
        created_at=utcnow(),
    )
    db.add(row)
    db.flush()
    if media_kind == "photo":
        sync_product_primary_media(db, p)
        if p.image_file_object_id:
            p.image_url = f"/public/metals/catalog/products/{p.id}/image"
    p.updated_by_user_id = user.id
    p.updated_at = utcnow()
    log_metals_catalog_audit(
        db,
        entity_type="metals_product_media",
        entity_id=row.id,
        action="upload",
        user=user,
        changes={"product_id": str(p.id), "media_kind": media_kind, "is_public": bool(is_public)},
    )
    db.commit()
    db.refresh(row)
    return _serialize_media_row(row, product_id=p.id)


@router.patch("/products/{product_id}/media/{media_id}")
def patch_product_media(
    product_id: str,
    media_id: str,
    body: MediaPatchBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_write(user)
    p = _get_product(db, product_id)
    mid = _parse_uuid(media_id, field="media_id")
    row = (
        db.query(MetalsProductMedia)
        .filter(MetalsProductMedia.id == mid, MetalsProductMedia.product_id == p.id)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Media item not found")
    if body.title is not None:
        row.title = body.title.strip() or None
    if body.alt_text is not None:
        row.alt_text = body.alt_text.strip() or None
    if body.is_public is not None:
        row.is_public = bool(body.is_public)
    if body.sort_index is not None:
        row.sort_index = body.sort_index
    if body.is_primary is True and row.media_kind == "photo":
        db.query(MetalsProductMedia).filter(
            MetalsProductMedia.product_id == p.id,
            MetalsProductMedia.media_kind == "photo",
        ).update({"is_primary": False})
        row.is_primary = True
        sync_product_primary_media(db, p)
        if p.image_file_object_id:
            p.image_url = f"/public/metals/catalog/products/{p.id}/image"
    p.updated_by_user_id = user.id
    p.updated_at = utcnow()
    db.commit()
    db.refresh(row)
    return _serialize_media_row(row, product_id=p.id)


@router.put("/products/{product_id}/media/reorder")
def reorder_product_media(
    product_id: str,
    body: MediaReorderBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_write(user)
    p = _get_product(db, product_id)
    for idx, mid_str in enumerate(body.media_ids):
        mid = _parse_uuid(mid_str, field="media_id")
        db.query(MetalsProductMedia).filter(
            MetalsProductMedia.id == mid,
            MetalsProductMedia.product_id == p.id,
        ).update({"sort_index": idx})
    p.updated_by_user_id = user.id
    p.updated_at = utcnow()
    db.commit()
    return {"ok": True}


@router.delete("/products/{product_id}/media/{media_id}")
def delete_product_media(
    product_id: str,
    media_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_write(user)
    p = _get_product(db, product_id)
    mid = _parse_uuid(media_id, field="media_id")
    row = (
        db.query(MetalsProductMedia)
        .filter(MetalsProductMedia.id == mid, MetalsProductMedia.product_id == p.id)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Media item not found")
    fo_id = row.file_object_id
    was_photo = row.media_kind == "photo"
    db.delete(row)
    db.flush()
    if was_photo:
        sync_product_primary_media(db, p)
        if not p.image_file_object_id:
            p.image_url = None
    # Safely check if FileObject is still referenced anywhere else before considering cleanup
    still_referenced = is_file_object_referenced_in_catalog(db, fo_id, exclude_media_id=mid)
    log_metals_catalog_audit(
        db,
        entity_type="metals_product_media",
        entity_id=mid,
        action="delete",
        user=user,
        changes={"product_id": str(p.id), "file_object_preserved": True, "still_referenced": still_referenced},
    )
    db.commit()
    return {"ok": True, "file_object_still_referenced": still_referenced}


@router.get("/products/{product_id}/media/{media_id}/file")
def get_product_media_staff(
    product_id: str,
    media_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user_bearer_or_query_token),
):
    require_catalog_read(user)
    p = _get_product(db, product_id)
    mid = _parse_uuid(media_id, field="media_id")
    row = (
        db.query(MetalsProductMedia)
        .filter(MetalsProductMedia.id == mid, MetalsProductMedia.product_id == p.id)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Media not found")
    fo = db.query(FileObject).filter(FileObject.id == row.file_object_id).first()
    if not fo:
        raise HTTPException(status_code=404, detail="File not found")
    data = read_file_object_bytes(fo)
    if data is None:
        raise HTTPException(status_code=404, detail="File unreadable")
    return Response(
        content=data,
        media_type=fo.content_type or "application/octet-stream",
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=3600",
        },
    )


@router.post("/products/{product_id}/image")
def upload_product_image(
    product_id: str,
    body: ImageBase64Body,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_catalog_write(user)
    p = _get_product(db, product_id)
    _attach_image_from_base64(db, p, body.image_base64, user)
    p.updated_by_user_id = user.id
    p.updated_at = utcnow()
    db.commit()
    return _staff_serialize_detail(db, _get_product(db, str(p.id)))


@router.get("/products/{product_id}/image")
def get_product_image_staff(
    product_id: str,
    v: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user_bearer_or_query_token),
):
    """Serve a catalog product image to authenticated Hub staff (including drafts)."""
    require_catalog_read(user)
    p = _get_product(db, product_id)
    if not p.image_file_object_id:
        raise HTTPException(status_code=404, detail="Not found")
    fo = db.query(FileObject).filter(FileObject.id == p.image_file_object_id).first()
    if not fo:
        raise HTTPException(status_code=404, detail="Not found")
    data = read_file_object_bytes(fo)
    if data is None:
        raise HTTPException(status_code=404, detail="Not found")
    cache_header = (
        "private, max-age=31536000, immutable"
        if v and v == str(p.image_file_object_id)
        else "private, max-age=3600"
    )
    return Response(
        content=data,
        media_type=fo.content_type or "image/jpeg",
        headers={"Cache-Control": cache_header, "X-Content-Type-Options": "nosniff"},
    )
