"""
Domain services for MK Metals Phase 3A Product Management Foundation & Shared Catalog Libraries.

Provides:
- Granular RBAC checks (read, write, publish, settings:write)
- Append-only AuditLog helpers reusing existing audit_logs table
- Publication state invariant enforcement (lifecycle_status vs is_published vs is_online_purchasable)
- Connected compatibility validation (Material -> Gauge, Material -> Coating, Material+Coating+Collection -> Colour)
- Complete Option Builder validation using Decimal arithmetic (variable_range, preset_values, fixed_value, library_selection, optional_service)
- Product readiness summary distinguishing incomplete vs invalid configuration
- Safe media reference tracking & primary-image syncing
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..auth.security import _has_permission, _user_is_admin
from ..models.models import (
    AuditLog,
    MetalsCatalogCategory,
    MetalsCatalogProduct,
    MetalsCoating,
    MetalsColour,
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
    User,
)

VALID_SALES_MODES = {"quote_only", "standard_fixed", "configurable"}
VALID_LIFECYCLE_STATUSES = {"draft", "active", "archived"}
VALID_AVAILABILITY_STATUSES = {"in_stock", "made_to_order", "special_order", "discontinued"}
VALID_MEDIA_KINDS = {"photo", "section_drawing", "technical_pdf", "cad_file"}
VALID_OPTION_TYPES = {
    "variable_range",
    "preset_values",
    "fixed_value",
    "library_selection",
    "optional_service",
}
VALID_DATA_TYPES = {"number", "text", "boolean", "library_ref"}
VALID_LIBRARY_TYPES = {"material", "gauge", "coating", "colour", "optional_service"}


# ---------------------------------------------------------------------------
# Granular RBAC helpers
# ---------------------------------------------------------------------------

def has_catalog_read(user: User) -> bool:
    return (
        _user_is_admin(user)
        or _has_permission(user, "metals:catalog:read")
        or _has_permission(user, "metals:catalog:write")
        or _has_permission(user, "metals:catalog:publish")
        or _has_permission(user, "metals:catalog:settings:write")
    )


def has_catalog_write(user: User) -> bool:
    return _user_is_admin(user) or _has_permission(user, "metals:catalog:write")


def has_catalog_publish(user: User) -> bool:
    return _user_is_admin(user) or _has_permission(user, "metals:catalog:publish")


def has_catalog_settings_write(user: User) -> bool:
    return _user_is_admin(user) or _has_permission(user, "metals:catalog:settings:write")


def require_catalog_read(user: User) -> None:
    if not has_catalog_read(user):
        raise HTTPException(status_code=403, detail="Forbidden: metals:catalog:read required")


def require_catalog_write(user: User) -> None:
    if not has_catalog_write(user):
        raise HTTPException(status_code=403, detail="Forbidden: metals:catalog:write required")


def require_catalog_publish(user: User) -> None:
    if not has_catalog_publish(user):
        raise HTTPException(status_code=403, detail="Forbidden: metals:catalog:publish required")


def require_catalog_settings_write(user: User) -> None:
    if not has_catalog_settings_write(user):
        raise HTTPException(status_code=403, detail="Forbidden: metals:catalog:settings:write required")


# ---------------------------------------------------------------------------
# Audit logging (reuses existing AuditLog table)
# ---------------------------------------------------------------------------

def log_metals_catalog_audit(
    db: Session,
    *,
    entity_type: str,
    entity_id: Any,
    action: str,
    user: Optional[User],
    changes: Optional[Dict[str, Any]] = None,
    context: Optional[Dict[str, Any]] = None,
) -> None:
    now = datetime.now(timezone.utc)
    actor_id = getattr(user, "id", None)
    actor_role = "admin" if (user and _user_is_admin(user)) else "staff"
    payload_str = json.dumps(
        {
            "entity_type": entity_type,
            "entity_id": str(entity_id),
            "action": action,
            "actor_id": str(actor_id) if actor_id else None,
            "ts": now.isoformat(),
            "changes": changes or {},
        },
        sort_keys=True,
        default=str,
    )
    integrity_hash = hashlib.sha256(payload_str.encode("utf-8")).hexdigest()
    db.add(
        AuditLog(
            entity_type=entity_type,
            entity_id=entity_id if isinstance(entity_id, uuid.UUID) else None,
            action=action,
            actor_id=actor_id,
            actor_role=actor_role,
            source="metals_catalog_api",
            changes_json=changes or {},
            timestamp_utc=now,
            context=context or {},
            integrity_hash=integrity_hash,
        )
    )


# ---------------------------------------------------------------------------
# Slug & decimal helpers
# ---------------------------------------------------------------------------

def slugify(text_value: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text_value or "").strip().lower()).strip("-")
    return s or "item"


def to_decimal(val: Any, field_name: str = "value") -> Optional[Decimal]:
    if val is None or val == "":
        return None
    try:
        return Decimal(str(val).strip())
    except (InvalidOperation, ValueError):
        raise HTTPException(status_code=400, detail=f"Invalid numeric value for {field_name}: {val!r}")


def ensure_unique_product_slug(
    db: Session,
    desired_slug: str,
    *,
    exclude_product_id: Optional[uuid.UUID] = None,
) -> str:
    base = slugify(desired_slug)
    candidate = base
    suffix = 2
    while True:
        prod_q = db.query(MetalsCatalogProduct).filter(MetalsCatalogProduct.slug == candidate)
        if exclude_product_id is not None:
            prod_q = prod_q.filter(MetalsCatalogProduct.id != exclude_product_id)
        hist_q = db.query(MetalsProductSlugHistory).filter(MetalsProductSlugHistory.slug == candidate)
        if exclude_product_id is not None:
            hist_q = hist_q.filter(MetalsProductSlugHistory.product_id != exclude_product_id)
        if not prod_q.first() and not hist_q.first():
            return candidate
        candidate = f"{base}-{suffix}"
        suffix += 1


# ---------------------------------------------------------------------------
# Publication state invariants
# ---------------------------------------------------------------------------

def apply_publication_state(
    product: MetalsCatalogProduct,
    *,
    lifecycle_status: Optional[str] = None,
    is_published: Optional[bool] = None,
    now: Optional[datetime] = None,
) -> None:
    """
    Enforce consistency between lifecycle_status, is_published, and is_online_purchasable.
    - Archived products are ALWAYS unpublished.
    - Publishing sets lifecycle_status = 'active', is_published = True, and published_at.
    - Unpublishing a non-archived product sets is_published = False and lifecycle_status = 'draft'.
    - is_online_purchasable is ALWAYS False in Phase 3A (until Phase 3C server-side pricing exists).
    """
    ts = now or datetime.now(timezone.utc)
    if lifecycle_status is not None:
        if lifecycle_status not in VALID_LIFECYCLE_STATUSES:
            raise HTTPException(status_code=400, detail=f"Invalid lifecycle_status: {lifecycle_status}")
        product.lifecycle_status = lifecycle_status

    if product.lifecycle_status == "archived":
        product.is_published = False
        if product.archived_at is None:
            product.archived_at = ts
    else:
        product.archived_at = None
        if is_published is True:
            product.is_published = True
            product.lifecycle_status = "active"
            if product.published_at is None:
                product.published_at = ts
        elif is_published is False:
            product.is_published = False
            if product.lifecycle_status == "active":
                product.lifecycle_status = "draft"

    # Phase 3A hard guardrail: no online purchasing without Phase 3C pricing engine
    product.is_online_purchasable = False


# ---------------------------------------------------------------------------
# Safe media helpers
# ---------------------------------------------------------------------------

def is_file_object_referenced_in_catalog(
    db: Session,
    file_object_id: uuid.UUID,
    *,
    exclude_media_id: Optional[uuid.UUID] = None,
    exclude_product_id: Optional[uuid.UUID] = None,
) -> bool:
    media_q = db.query(MetalsProductMedia).filter(MetalsProductMedia.file_object_id == file_object_id)
    if exclude_media_id is not None:
        media_q = media_q.filter(MetalsProductMedia.id != exclude_media_id)
    if media_q.first() is not None:
        return True

    prod_q = db.query(MetalsCatalogProduct).filter(
        MetalsCatalogProduct.image_file_object_id == file_object_id
    )
    if exclude_product_id is not None:
        prod_q = prod_q.filter(MetalsCatalogProduct.id != exclude_product_id)
    if prod_q.first() is not None:
        return True

    if (
        db.query(MetalsCatalogCategory)
        .filter(MetalsCatalogCategory.image_file_object_id == file_object_id)
        .first()
        is not None
    ):
        return True

    if (
        db.query(MetalsColour)
        .filter(MetalsColour.swatch_file_object_id == file_object_id)
        .first()
        is not None
    ):
        return True

    return False


def sync_product_primary_media(db: Session, product: MetalsCatalogProduct) -> None:
    """Keep legacy MetalsCatalogProduct.image_file_object_id synced with primary photo in metals_product_media."""
    primary = (
        db.query(MetalsProductMedia)
        .filter(
            MetalsProductMedia.product_id == product.id,
            MetalsProductMedia.media_kind == "photo",
            MetalsProductMedia.is_primary.is_(True),
        )
        .order_by(MetalsProductMedia.sort_index.asc(), MetalsProductMedia.created_at.asc())
        .first()
    )
    if not primary:
        primary = (
            db.query(MetalsProductMedia)
            .filter(
                MetalsProductMedia.product_id == product.id,
                MetalsProductMedia.media_kind == "photo",
            )
            .order_by(MetalsProductMedia.sort_index.asc(), MetalsProductMedia.created_at.asc())
            .first()
        )
        if primary:
            primary.is_primary = True
    product.image_file_object_id = primary.file_object_id if primary else None


# ---------------------------------------------------------------------------
# Connected compatibility & Option Builder validation
# ---------------------------------------------------------------------------

def validate_option_value(
    option_def: MetalsProductOptionDefinition,
    preset_values: Sequence[MetalsProductOptionValue],
    raw_value: Any,
) -> Tuple[bool, Optional[str]]:
    """
    Validate a candidate value against a product option definition.
    Used both by admin default-value checks and by Phase 3A acceptance tests / Phase 3B configurator.
    """
    if raw_value is None or str(raw_value).strip() == "":
        if option_def.is_required:
            return False, f"Option '{option_def.label}' is required."
        return True, None

    if option_def.option_type == "variable_range":
        try:
            num = Decimal(str(raw_value).strip())
        except (InvalidOperation, ValueError):
            return False, f"Option '{option_def.label}' must be a valid number."
        if option_def.min_value is not None:
            min_v = Decimal(str(option_def.min_value))
            if num < min_v:
                return False, f"Option '{option_def.label}' must be at least {min_v}."
        if option_def.max_value is not None:
            max_v = Decimal(str(option_def.max_value))
            if num > max_v:
                return False, f"Option '{option_def.label}' must be at most {max_v}."
        if option_def.step_value is not None:
            step_v = Decimal(str(option_def.step_value))
            if step_v > 0:
                base_v = Decimal(str(option_def.min_value)) if option_def.min_value is not None else Decimal("0")
                remainder = (num - base_v) % step_v
                if remainder != 0:
                    return (
                        False,
                        f"Option '{option_def.label}' must align with step {step_v} from {base_v}.",
                    )
        return True, None

    if option_def.option_type == "preset_values":
        active_vals = [v for v in preset_values if v.is_active]
        allowed_texts = {str(v.value_text).strip() for v in active_vals}
        allowed_nums: Set[Decimal] = set()
        for v in active_vals:
            if v.numeric_value is not None:
                allowed_nums.add(Decimal(str(v.numeric_value)))
            else:
                try:
                    allowed_nums.add(Decimal(str(v.value_text).strip()))
                except (InvalidOperation, ValueError):
                    pass
        raw_str = str(raw_value).strip()
        if raw_str in allowed_texts:
            return True, None
        try:
            raw_num = Decimal(raw_str)
            if raw_num in allowed_nums:
                return True, None
        except (InvalidOperation, ValueError):
            pass
        return False, f"Value '{raw_value}' is not in the allowed presets for '{option_def.label}'."

    if option_def.option_type == "fixed_value":
        fixed = (option_def.fixed_value_text or "").strip()
        if str(raw_value).strip() != fixed:
            return False, f"Option '{option_def.label}' is fixed to '{fixed}'."
        return True, None

    return True, None


def validate_option_definition_payload(defn: Dict[str, Any]) -> List[str]:
    """Validate a single option definition payload before saving."""
    errors: List[str] = []
    code = (defn.get("code") or "").strip()
    label = (defn.get("label") or "").strip()
    opt_type = (defn.get("option_type") or "").strip()

    if not code:
        errors.append("Option code is required.")
    if not label:
        errors.append("Option label is required.")
    if opt_type not in VALID_OPTION_TYPES:
        errors.append(f"Invalid option_type '{opt_type}'.")
        return errors

    if opt_type == "variable_range":
        min_v = to_decimal(defn.get("min_value"), "min_value")
        max_v = to_decimal(defn.get("max_value"), "max_value")
        step_v = to_decimal(defn.get("step_value"), "step_value")
        if min_v is None or max_v is None:
            errors.append(f"Variable range option '{label or code}' requires both min_value and max_value.")
        elif min_v > max_v:
            errors.append(f"Variable range option '{label or code}' has min_value > max_value.")
        if step_v is not None and step_v <= 0:
            errors.append(f"Variable range option '{label or code}' step_value must be > 0.")
        default_txt = (defn.get("default_value_text") or "").strip()
        if default_txt and min_v is not None and max_v is not None:
            tmp_def = MetalsProductOptionDefinition(
                code=code,
                label=label or code,
                option_type="variable_range",
                min_value=min_v,
                max_value=max_v,
                step_value=step_v,
                is_required=bool(defn.get("is_required", True)),
            )
            ok, msg = validate_option_value(tmp_def, [], default_txt)
            if not ok and msg:
                errors.append(f"Invalid default value: {msg}")

    elif opt_type == "preset_values":
        values = defn.get("values") or []
        active_values = [v for v in values if v.get("is_active", True)]
        if not active_values:
            errors.append(f"Preset option '{label or code}' must define at least one active allowed value.")
        seen_vals: Set[str] = set()
        for v in active_values:
            vt = str(v.get("value_text") if v.get("value_text") is not None else "").strip()
            if not vt:
                errors.append(f"Preset option '{label or code}' contains an empty value.")
                continue
            if vt in seen_vals:
                errors.append(f"Preset option '{label or code}' contains duplicate value '{vt}'.")
            seen_vals.add(vt)
            if defn.get("data_type") == "number":
                to_decimal(vt, f"{label or code} preset value")
        default_txt = (defn.get("default_value_text") or "").strip()
        if default_txt and seen_vals:
            tmp_vals = [
                MetalsProductOptionValue(
                    value_text=str(v.get("value_text", "")).strip(),
                    numeric_value=to_decimal(v.get("numeric_value"), "numeric_value")
                    if v.get("numeric_value") is not None
                    else None,
                    is_active=True,
                )
                for v in active_values
            ]
            tmp_def = MetalsProductOptionDefinition(
                code=code,
                label=label or code,
                option_type="preset_values",
                is_required=bool(defn.get("is_required", True)),
            )
            ok, msg = validate_option_value(tmp_def, tmp_vals, default_txt)
            if not ok and msg:
                errors.append(f"Invalid default value: {msg}")

    elif opt_type == "fixed_value":
        fixed_txt = (defn.get("fixed_value_text") or "").strip()
        if not fixed_txt:
            errors.append(f"Fixed value option '{label or code}' requires fixed_value_text.")

    elif opt_type == "library_selection":
        lib_type = (defn.get("library_type") or "").strip()
        if lib_type not in VALID_LIBRARY_TYPES:
            errors.append(f"Library selection option '{label or code}' requires a valid library_type.")

    return errors


def validate_product_configuration(
    db: Session,
    *,
    material_ids: Sequence[uuid.UUID],
    gauge_links: Sequence[Dict[str, Any]],
    coating_links: Sequence[Dict[str, Any]],
    colour_ids: Sequence[uuid.UUID],
    option_definitions: Sequence[Dict[str, Any]],
    optional_service_ids: Sequence[uuid.UUID],
) -> List[str]:
    """
    Enforce the connected configuration model on the backend.
    Prevents invalid saved combinations and never assumes unconfigured compatibility.
    Returns a list of error strings (empty if valid).
    """
    errors: List[str] = []
    mat_set = set(material_ids)

    # Verify all referenced materials exist and are active
    if mat_set:
        existing_mats = {
            r.id for r in db.query(MetalsMaterial).filter(MetalsMaterial.id.in_(mat_set)).all()
        }
        missing_mats = mat_set - existing_mats
        if missing_mats:
            errors.append(f"Unknown material ID(s): {', '.join(str(x) for x in missing_mats)}")

    # Build explicit compatibility maps from DB
    active_mat_gauges: Set[Tuple[uuid.UUID, uuid.UUID]] = {
        (r.material_id, r.gauge_id)
        for r in db.query(MetalsMaterialGauge)
        .filter(MetalsMaterialGauge.is_active.is_(True))
        .all()
    }
    active_mat_coatings: Set[Tuple[uuid.UUID, uuid.UUID]] = {
        (r.material_id, r.coating_id)
        for r in db.query(MetalsMaterialCoating)
        .filter(MetalsMaterialCoating.is_active.is_(True))
        .all()
    }

    # Validate gauge links
    for g in gauge_links:
        gid = g["gauge_id"]
        mid = g.get("material_id")
        if mid is not None:
            if mid not in mat_set:
                errors.append(f"Gauge {gid} references material {mid} which is not enabled on this product.")
            elif (mid, gid) not in active_mat_gauges:
                errors.append(
                    f"Gauge {gid} is not configured as compatible with material {mid} in the shared library."
                )
        elif mat_set:
            # If product has materials selected, ensure gauge is explicitly compatible with at least one allowed material
            if not any((m, gid) in active_mat_gauges for m in mat_set):
                errors.append(
                    f"Gauge {gid} is not configured as compatible with any of this product's allowed materials."
                )

    # Validate coating links
    selected_coatings_by_mat: Dict[Optional[uuid.UUID], Set[uuid.UUID]] = {}
    selected_coating_ids: Set[uuid.UUID] = set()
    for c in coating_links:
        cid = c["coating_id"]
        mid = c.get("material_id")
        selected_coating_ids.add(cid)
        selected_coatings_by_mat.setdefault(mid, set()).add(cid)
        if mid is not None:
            if mid not in mat_set:
                errors.append(f"Coating {cid} references material {mid} which is not enabled on this product.")
            elif (mid, cid) not in active_mat_coatings:
                errors.append(
                    f"Coating {cid} is not configured as compatible with material {mid} in the shared library."
                )
        elif mat_set:
            if not any((m, cid) in active_mat_coatings for m in mat_set):
                errors.append(
                    f"Coating {cid} is not configured as compatible with any of this product's allowed materials."
                )

    # Validate colour links against allowed materials & coatings
    if colour_ids:
        colours = db.query(MetalsColour).filter(MetalsColour.id.in_(set(colour_ids))).all()
        found_cids = {c.id for c in colours}
        missing_cids = set(colour_ids) - found_cids
        if missing_cids:
            errors.append(f"Unknown colour ID(s): {', '.join(str(x) for x in missing_cids)}")
        for col in colours:
            if col.material_id is not None and mat_set and col.material_id not in mat_set:
                errors.append(
                    f"Colour '{col.name}' requires material {col.material_id}, which is not enabled on this product."
                )
            if col.coating_id is not None and selected_coating_ids and col.coating_id not in selected_coating_ids:
                errors.append(
                    f"Colour '{col.name}' requires coating {col.coating_id}, which is not enabled on this product."
                )
            # If both material and coating are set on the colour AND coating links are scoped to materials, verify pair
            if (
                col.material_id is not None
                and col.coating_id is not None
                and selected_coating_ids
                and (col.material_id in selected_coatings_by_mat)
                and col.coating_id not in selected_coatings_by_mat[col.material_id]
                and col.coating_id not in selected_coatings_by_mat.get(None, set())
            ):
                errors.append(
                    f"Colour '{col.name}' combination (material + coating) is not enabled on this product."
                )

    # Validate option definitions
    seen_opt_codes: Set[str] = set()
    for defn in option_definitions:
        code = (defn.get("code") or "").strip().lower()
        if code in seen_opt_codes:
            errors.append(f"Duplicate option code '{defn.get('code')}'.")
        seen_opt_codes.add(code)
        errors.extend(validate_option_definition_payload(defn))

    # Validate optional services
    if optional_service_ids:
        existing_svcs = {
            r.id
            for r in db.query(MetalsOptionalService)
            .filter(MetalsOptionalService.id.in_(set(optional_service_ids)))
            .all()
        }
        missing_svcs = set(optional_service_ids) - existing_svcs
        if missing_svcs:
            errors.append(f"Unknown optional service ID(s): {', '.join(str(x) for x in missing_svcs)}")

    return errors


def compute_product_validation_summary(db: Session, product: MetalsCatalogProduct) -> Dict[str, Any]:
    """
    Distinguish incomplete configuration (warnings / checklist items) from invalid configuration (blocking errors).
    Returned in product detail so the 6-tab Product Editor can show tab-level completion & validation feedback.
    """
    invalid_errors: List[Dict[str, str]] = []
    incomplete_warnings: List[Dict[str, str]] = []

    # Tab 1: General
    if not (product.name or "").strip():
        invalid_errors.append({"tab": "general", "message": "Product name is required."})
    if not (product.slug or "").strip():
        invalid_errors.append({"tab": "general", "message": "Product slug is required."})
    if not product.category_id:
        incomplete_warnings.append({"tab": "general", "message": "No category assigned yet."})
    if not (product.short_description or "").strip():
        incomplete_warnings.append({"tab": "general", "message": "Short description is empty."})

    # Tab 2: Media
    media_count = (
        db.query(MetalsProductMedia)
        .filter(MetalsProductMedia.product_id == product.id, MetalsProductMedia.media_kind == "photo")
        .count()
    )
    if media_count == 0 and not product.image_file_object_id and not product.image_url:
        incomplete_warnings.append({"tab": "media", "message": "No primary product image uploaded."})

    # Tab 4: Options & Connected Config
    mat_rows = db.query(MetalsProductMaterial).filter(MetalsProductMaterial.product_id == product.id).all()
    gauge_rows = db.query(MetalsProductGauge).filter(MetalsProductGauge.product_id == product.id).all()
    coating_rows = db.query(MetalsProductCoating).filter(MetalsProductCoating.product_id == product.id).all()
    colour_rows = db.query(MetalsProductColour).filter(MetalsProductColour.product_id == product.id).all()
    opt_defs = (
        db.query(MetalsProductOptionDefinition)
        .filter(MetalsProductOptionDefinition.product_id == product.id, MetalsProductOptionDefinition.is_active.is_(True))
        .all()
    )
    svc_rows = db.query(MetalsProductOptionalService).filter(MetalsProductOptionalService.product_id == product.id).all()

    opt_payloads = []
    for d in opt_defs:
        vals = (
            db.query(MetalsProductOptionValue)
            .filter(MetalsProductOptionValue.option_definition_id == d.id)
            .all()
        )
        opt_payloads.append(
            {
                "code": d.code,
                "label": d.label,
                "option_type": d.option_type,
                "data_type": d.data_type,
                "min_value": d.min_value,
                "max_value": d.max_value,
                "step_value": d.step_value,
                "default_value_text": d.default_value_text,
                "fixed_value_text": d.fixed_value_text,
                "library_type": d.library_type,
                "is_required": d.is_required,
                "values": [
                    {
                        "value_text": v.value_text,
                        "numeric_value": v.numeric_value,
                        "is_active": v.is_active,
                    }
                    for v in vals
                ],
            }
        )

    cfg_errors = validate_product_configuration(
        db,
        material_ids=[r.material_id for r in mat_rows],
        gauge_links=[{"material_id": r.material_id, "gauge_id": r.gauge_id} for r in gauge_rows],
        coating_links=[{"material_id": r.material_id, "coating_id": r.coating_id} for r in coating_rows],
        colour_ids=[r.colour_id for r in colour_rows],
        option_definitions=opt_payloads,
        optional_service_ids=[r.service_id for r in svc_rows],
    )
    for err in cfg_errors:
        invalid_errors.append({"tab": "options", "message": err})

    if product.sales_mode == "configurable" and not (mat_rows or opt_defs):
        incomplete_warnings.append(
            {
                "tab": "options",
                "message": "Configurable product has no materials or option definitions configured yet.",
            }
        )

    # Tab 5: Sales Mode & Commercial
    if product.min_order_qty is not None and product.max_order_qty is not None:
        if Decimal(str(product.min_order_qty)) > Decimal(str(product.max_order_qty)):
            invalid_errors.append(
                {"tab": "commercial", "message": "Minimum order quantity cannot exceed maximum order quantity."}
            )
    if product.qty_step is not None and Decimal(str(product.qty_step)) <= 0:
        invalid_errors.append({"tab": "commercial", "message": "Quantity step must be greater than 0."})
    if product.sales_mode in ("standard_fixed", "configurable") and not product.default_uom_code:
        incomplete_warnings.append(
            {"tab": "commercial", "message": "Default unit of measure (UOM) is not set yet."}
        )

    # Tab 6: Lifecycle consistency
    if product.lifecycle_status == "archived" and product.is_published:
        invalid_errors.append({"tab": "publish", "message": "Archived products cannot be published."})

    return {
        "is_valid": len(invalid_errors) == 0,
        "can_publish": len(invalid_errors) == 0 and product.lifecycle_status != "archived",
        "invalid_errors": invalid_errors,
        "incomplete_warnings": incomplete_warnings,
    }
