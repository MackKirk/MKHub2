"""Shared helpers for MK Metals public website submissions and catalog."""
from __future__ import annotations

import base64
import hashlib
import io
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import HTTPException, UploadFile
from slugify import slugify
from sqlalchemy import func, text
from sqlalchemy.orm import Session, joinedload

from ..config import settings
from ..models.models import (
    FileObject,
    MetalsCatalogProduct,
    MetalsClient,
    MetalsClientContact,
    MetalsSubmissionCounter,
    MetalsWebsiteSubmission,
    MetalsWebsiteSubmissionFile,
    MetalsWebsiteSubmissionItem,
    PortalMetalsMembership,
    PortalMetalsUser,
    Quote,
)
from ..routes.files import get_storage, unique_upload_key
from ..storage.blob_provider import BlobStorageProvider
from ..storage.local_provider import LocalStorageProvider

logger = logging.getLogger(__name__)

KIND_ESTIMATE = "estimate"
KIND_ORDER = "order"
ALLOWED_KINDS = {KIND_ESTIMATE, KIND_ORDER}

STATUS_NEW = "new"
STATUS_IN_REVIEW = "in_review"
STATUS_QUOTED = "quoted"
STATUS_CONFIRMED = "confirmed"
STATUS_IN_PRODUCTION = "in_production"
STATUS_READY = "ready"
STATUS_SHIPPED = "shipped"
STATUS_CANCELLED = "cancelled"

STATUS_LABELS = {
    STATUS_NEW: "New",
    STATUS_IN_REVIEW: "In review",
    STATUS_QUOTED: "Quoted",
    STATUS_CONFIRMED: "Confirmed",
    STATUS_IN_PRODUCTION: "In production",
    STATUS_READY: "Ready",
    STATUS_SHIPPED: "Shipped",
    STATUS_CANCELLED: "Cancelled",
}
ALLOWED_STATUSES = set(STATUS_LABELS.keys())

ALLOWED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png", ".dwg", ".dxf"}
ALLOWED_CONTENT_TYPES = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/jpg",
    "application/acad",
    "application/x-acad",
    "application/dxf",
    "image/vnd.dwg",
    "application/octet-stream",
}
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_FILES = 10
MAX_ITEMS = 30


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def _max_existing_submission_number(db: Session, prefix: str, year: int) -> int:
    full_prefix = f"{prefix}-{year}-"
    rows = (
        db.query(MetalsWebsiteSubmission.submission_code)
        .filter(MetalsWebsiteSubmission.submission_code.like(f"{full_prefix}%"))
        .all()
    )
    highest = 0
    for (code,) in rows:
        if not code:
            continue
        try:
            num = int(str(code).rsplit("-", 1)[-1])
            if num > highest:
                highest = num
        except Exception:
            continue
    return highest


def next_submission_code(db: Session, kind: str) -> str:
    """Generate a concurrency-safe unique submission code (MKE-YYYY-NNNNN / MKO-YYYY-NNNNN).

    Uses an atomic counter table seeded lazily from existing submissions so historical
    sequences are preserved and concurrent requests never produce duplicates.
    """
    year = utcnow().year
    prefix = "MKE" if kind == KIND_ESTIMATE else "MKO"
    dialect = db.bind.dialect.name if db.bind is not None else ""

    if dialect == "postgresql":
        # Atomic single-statement upsert + increment on PostgreSQL; row lock on PK prevents duplicates
        existing_max = _max_existing_submission_number(db, prefix, year)
        res = db.execute(
            text(
                "INSERT INTO metals_submission_counters (prefix, year, last_number) "
                "VALUES (:prefix, :year, :seed_next) "
                "ON CONFLICT (prefix, year) DO UPDATE "
                "SET last_number = GREATEST(metals_submission_counters.last_number, :seed) + 1 "
                "RETURNING last_number"
            ),
            {"prefix": prefix, "year": year, "seed": existing_max, "seed_next": existing_max + 1},
        )
        n = int(res.scalar_one())
        return f"{prefix}-{year}-{n:05d}"

    if dialect == "sqlite":
        existing_max = _max_existing_submission_number(db, prefix, year)
        res = db.execute(
            text(
                "INSERT INTO metals_submission_counters (prefix, year, last_number) "
                "VALUES (:prefix, :year, :seed_next) "
                "ON CONFLICT (prefix, year) DO UPDATE "
                "SET last_number = MAX(metals_submission_counters.last_number, :seed) + 1 "
                "RETURNING last_number"
            ),
            {"prefix": prefix, "year": year, "seed": existing_max, "seed_next": existing_max + 1},
        )
        n = int(res.scalar_one())
        return f"{prefix}-{year}-{n:05d}"

    # SQLite / generic transactional fallback
    counter = (
        db.query(MetalsSubmissionCounter)
        .filter(MetalsSubmissionCounter.prefix == prefix, MetalsSubmissionCounter.year == year)
        .first()
    )
    existing_max = _max_existing_submission_number(db, prefix, year)
    if counter is None:
        n = existing_max + 1
        db.add(MetalsSubmissionCounter(prefix=prefix, year=year, last_number=n))
        db.flush()
    else:
        n = max(int(counter.last_number or 0), existing_max) + 1
        counter.last_number = n
        db.flush()
    return f"{prefix}-{year}-{n:05d}"


def _attachment_key(original_name: str) -> str:
    today = utcnow().strftime("%Y-%m-%d")
    year = utcnow().strftime("%Y")
    safe_name = slugify(os.path.splitext(original_name)[0]) or "attachment"
    ext = os.path.splitext(original_name)[1].lower()
    if ext == ".jpeg":
        ext = ".jpg"
    base = f"/org/{year}/metals-website/{today}_{safe_name}{ext}"
    return unique_upload_key(base)


def store_attachment(
    *,
    content: bytes,
    content_type: str,
    original_name: str,
    created_by: Optional[uuid.UUID],
    db: Session,
) -> FileObject:
    storage = get_storage()
    key = _attachment_key(original_name)
    try:
        storage.copy_in(io.BytesIO(content), key)
    except Exception as e:
        logger.exception("Failed to store metals website attachment")
        raise HTTPException(status_code=500, detail=f"Failed to store file: {e}") from e

    if isinstance(storage, LocalStorageProvider):
        provider = "local"
        container = "local"
    elif isinstance(storage, BlobStorageProvider):
        provider = "blob"
        container = settings.azure_blob_container or ""
    else:
        provider = getattr(storage, "provider", "blob")
        container = settings.azure_blob_container or "local"

    fo = FileObject(
        provider=provider,
        container=container,
        key=key,
        size_bytes=len(content),
        content_type=content_type,
        checksum_sha256="na",
        created_by=created_by,
        source_ref="metals-website",
        tags={"original_name": original_name, "scope": "metals-website"},
    )
    db.add(fo)
    db.flush()
    return fo


async def read_upload(file: UploadFile) -> tuple[bytes, str, str]:
    original_name = (file.filename or "attachment").strip() or "attachment"
    ext = os.path.splitext(original_name)[1].lower()
    content_type = (file.content_type or "").strip().lower() or "application/octet-stream"

    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="Files must be PDF, JPG, PNG, DWG, or DXF",
        )
    if ext == ".pdf":
        content_type = "application/pdf"
    elif ext == ".png":
        content_type = "image/png"
    elif ext in {".jpg", ".jpeg"}:
        content_type = "image/jpeg"
    elif ext == ".dwg":
        content_type = "application/acad"
    elif ext == ".dxf":
        content_type = "application/dxf"

    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_FILE_BYTES:
            raise HTTPException(status_code=413, detail="File too large (max 25 MB)")
        chunks.append(chunk)
    content = b"".join(chunks)
    if not content:
        raise HTTPException(status_code=400, detail="File is empty")
    return content, content_type, original_name


def find_or_create_metals_client(
    db: Session,
    *,
    email: str,
    company_name: Optional[str],
    contact_name: str,
    phone: Optional[str],
) -> MetalsClient:
    email_n = normalize_email(email)
    # Prefer matching an existing contact email
    contact = (
        db.query(MetalsClientContact)
        .filter(func.lower(MetalsClientContact.email) == email_n)
        .first()
    )
    if contact:
        client = (
            db.query(MetalsClient)
            .filter(MetalsClient.id == contact.client_id, MetalsClient.deleted_at.is_(None))
            .first()
        )
        if client:
            return client

    # Match by billing_email
    client = (
        db.query(MetalsClient)
        .filter(
            MetalsClient.deleted_at.is_(None),
            func.lower(MetalsClient.billing_email) == email_n,
        )
        .first()
    )
    if client:
        return client

    name = (company_name or "").strip() or contact_name.strip() or email_n
    client = MetalsClient(
        name=name,
        display_name=name,
        billing_email=email_n,
        client_status="lead",
        lead_source="website",
        created_at=utcnow(),
    )
    db.add(client)
    db.flush()
    db.add(
        MetalsClientContact(
            client_id=client.id,
            name=contact_name.strip() or name,
            email=email_n,
            phone=(phone or "").strip() or None,
            is_primary=True,
            sort_index=0,
        )
    )
    db.flush()
    return client


def active_metals_client_ids(db: Session, user: PortalMetalsUser) -> list[uuid.UUID]:
    rows = (
        db.query(PortalMetalsMembership.metals_client_id)
        .filter(
            PortalMetalsMembership.metals_user_id == user.id,
            PortalMetalsMembership.status == "active",
        )
        .all()
    )
    return [r[0] for r in rows]


def metals_client_display_name(db: Session, client_id: uuid.UUID) -> Optional[str]:
    c = db.query(MetalsClient).filter(MetalsClient.id == client_id).first()
    if not c:
        return None
    return c.display_name or c.name


def claim_submissions_for_user(
    db: Session,
    user: PortalMetalsUser,
    metals_client_id: Optional[uuid.UUID] = None,
) -> int:
    """Attach historical unclaimed guest submissions matching the user's VERIFIED email.

    Defense-in-depth: refuses to claim anything if email_verified_at is not set, and never
    overwrites an existing metals_user_id or grants company-wide membership.
    """
    if getattr(user, "email_verified_at", None) is None:
        return 0
    email = normalize_email(user.email)
    if not email:
        return 0
    rows = (
        db.query(MetalsWebsiteSubmission)
        .filter(
            func.lower(MetalsWebsiteSubmission.contact_email) == email,
            MetalsWebsiteSubmission.metals_user_id.is_(None),
        )
        .all()
    )
    n = 0
    for row in rows:
        row.metals_user_id = user.id
        if metals_client_id is not None and row.metals_client_id is None:
            row.metals_client_id = metals_client_id
        n += 1
    return n


def catalog_product_image_url(p: MetalsCatalogProduct, *, for_public: bool = True) -> Optional[str]:
    """Prefer streamed file endpoint when a file object is attached; else stored image_url."""
    if p.image_file_object_id:
        v = str(p.image_file_object_id)
        if for_public:
            return f"/public/metals/catalog/products/{p.id}/image?v={v}"
        return f"/metals/catalog/products/{p.id}/image?v={v}"
    return p.image_url or None


def serialize_catalog_product(
    p: MetalsCatalogProduct,
    *,
    include_unpublished: bool = False,
    for_public: bool = True,
) -> dict[str, Any]:
    cat = p.category
    sales_mode = getattr(p, "sales_mode", None) or "quote_only"
    lifecycle_status = getattr(p, "lifecycle_status", None) or ("active" if p.is_published else "draft")
    data: dict[str, Any] = {
        "id": str(p.id),
        "sku": getattr(p, "sku", None),
        "slug": p.slug,
        "name": p.name,
        "short_description": p.short_description,
        "description": p.description,
        "specs": p.specs or {},
        "image_url": catalog_product_image_url(p, for_public=for_public),
        "image_file_object_id": str(p.image_file_object_id) if p.image_file_object_id else None,
        "sales_mode": sales_mode,
        "lifecycle_status": lifecycle_status,
        "is_published": bool(p.is_published),
        "is_online_purchasable": False,
        "default_uom_code": getattr(p, "default_uom_code", None),
        "min_order_qty": float(p.min_order_qty) if getattr(p, "min_order_qty", None) is not None else None,
        "max_order_qty": float(p.max_order_qty) if getattr(p, "max_order_qty", None) is not None else None,
        "qty_step": float(p.qty_step) if getattr(p, "qty_step", None) is not None else None,
        "lead_time_note": getattr(p, "lead_time_note", None),
        "availability_status": getattr(p, "availability_status", None) or "made_to_order",
        "allow_custom_request_notes": bool(getattr(p, "allow_custom_request_notes", True)),
        "custom_request_label": getattr(p, "custom_request_label", None),
        "template_id": str(p.template_id) if getattr(p, "template_id", None) else None,
        "sort_index": p.sort_index,
        "category_id": str(p.category_id) if p.category_id else None,
        "category": (
            {
                "id": str(cat.id),
                "slug": cat.slug,
                "name": cat.name,
            }
            if cat
            else None
        ),
    }
    if include_unpublished:
        data["published_at"] = p.published_at.isoformat() if getattr(p, "published_at", None) else None
        data["archived_at"] = p.archived_at.isoformat() if getattr(p, "archived_at", None) else None
        data["created_at"] = p.created_at.isoformat() if p.created_at else None
        data["updated_at"] = p.updated_at.isoformat() if p.updated_at else None
    return data


def unique_catalog_slug(db: Session, base: str, *, exclude_id: Optional[uuid.UUID] = None) -> str:
    raw = slugify(base or "") or "product"
    candidate = raw[:150]
    n = 2
    while True:
        q = db.query(MetalsCatalogProduct).filter(MetalsCatalogProduct.slug == candidate)
        if exclude_id is not None:
            q = q.filter(MetalsCatalogProduct.id != exclude_id)
        if not q.first():
            return candidate
        suffix = f"-{n}"
        candidate = f"{raw[: 150 - len(suffix)]}{suffix}"
        n += 1


def store_catalog_image(
    *,
    content: bytes,
    content_type: str,
    original_name: str,
    created_by: Optional[uuid.UUID],
    db: Session,
) -> FileObject:
    storage = get_storage()
    today = utcnow().strftime("%Y-%m-%d")
    year = utcnow().strftime("%Y")
    safe_name = slugify(os.path.splitext(original_name)[0]) or "product"
    ext = os.path.splitext(original_name)[1].lower()
    if ext == ".jpeg":
        ext = ".jpg"
    if ext not in {".jpg", ".png", ".webp", ".gif"}:
        if "png" in (content_type or ""):
            ext = ".png"
        else:
            ext = ".jpg"
    key = unique_upload_key(f"/org/{year}/metals-catalog/{today}_{safe_name}{ext}")
    try:
        storage.copy_in(io.BytesIO(content), key)
    except Exception as e:
        logger.exception("Failed to store metals catalog image")
        raise HTTPException(status_code=500, detail=f"Failed to store image: {e}") from e

    if isinstance(storage, LocalStorageProvider):
        provider = "local"
        container = "local"
    elif isinstance(storage, BlobStorageProvider):
        provider = "blob"
        container = settings.azure_blob_container or ""
    else:
        provider = getattr(storage, "provider", "blob")
        container = settings.azure_blob_container or "local"

    fo = FileObject(
        provider=provider,
        container=container,
        key=key,
        size_bytes=len(content),
        content_type=content_type or "image/jpeg",
        checksum_sha256="na",
        created_by=created_by,
        source_ref="metals-catalog",
        tags={"original_name": original_name, "scope": "metals-catalog"},
    )
    db.add(fo)
    db.flush()
    return fo


CATALOG_MEDIA_ALLOWED_EXTS = {
    "photo": {".jpg", ".jpeg", ".png", ".webp", ".gif"},
    "section_drawing": {".jpg", ".jpeg", ".png", ".webp", ".svg", ".pdf"},
    "technical_pdf": {".pdf"},
    "cad_file": {".dwg", ".dxf", ".step", ".stp", ".pdf"},
    "swatch": {".jpg", ".jpeg", ".png", ".webp"},
}
MAX_CATALOG_MEDIA_BYTES = 15 * 1024 * 1024


def store_catalog_media_file(
    *,
    content: bytes,
    content_type: str,
    original_name: str,
    media_kind: str,
    created_by: Optional[uuid.UUID],
    db: Session,
) -> FileObject:
    """Validate and store a catalog media/document/swatch file under /org/{year}/metals-catalog/."""
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")
    if len(content) > MAX_CATALOG_MEDIA_BYTES:
        raise HTTPException(status_code=400, detail="File exceeds 15 MB limit")

    allowed_exts = CATALOG_MEDIA_ALLOWED_EXTS.get(media_kind)
    if not allowed_exts:
        raise HTTPException(status_code=400, detail=f"Invalid media_kind: {media_kind}")

    ext = os.path.splitext(original_name or "")[1].lower()
    if ext not in allowed_exts:
        raise HTTPException(
            status_code=400,
            detail=f"File extension '{ext or '(none)'}' is not allowed for {media_kind}. Allowed: {', '.join(sorted(allowed_exts))}",
        )

    # Basic magic-byte validation for PDFs
    if ext == ".pdf" and not content.lstrip()[:5].startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="Invalid PDF file header")

    if ext == ".jpeg":
        ext = ".jpg"

    storage = get_storage()
    today = utcnow().strftime("%Y-%m-%d")
    year = utcnow().strftime("%Y")
    safe_name = slugify(os.path.splitext(original_name or "file")[0]) or media_kind
    key = unique_upload_key(f"/org/{year}/metals-catalog/{media_kind}/{today}_{safe_name}{ext}")
    try:
        storage.copy_in(io.BytesIO(content), key)
    except Exception as e:
        logger.exception("Failed to store metals catalog media file")
        raise HTTPException(status_code=500, detail=f"Failed to store media file: {e}") from e

    if isinstance(storage, LocalStorageProvider):
        provider = "local"
        container = "local"
    elif isinstance(storage, BlobStorageProvider):
        provider = "blob"
        container = settings.azure_blob_container or ""
    else:
        provider = getattr(storage, "provider", "blob")
        container = settings.azure_blob_container or "local"

    fo = FileObject(
        provider=provider,
        container=container,
        key=key,
        size_bytes=len(content),
        content_type=content_type or "application/octet-stream",
        checksum_sha256=hashlib.sha256(content).hexdigest(),
        created_by=created_by,
        source_ref="metals-catalog",
        tags={"original_name": original_name, "scope": "metals-catalog", "media_kind": media_kind},
    )
    db.add(fo)
    db.flush()
    return fo


def decode_image_data_url(raw: str) -> tuple[bytes, str, str]:
    """Parse a data:image/...;base64,... URL into bytes, content_type, filename."""
    s = (raw or "").strip()
    if not s.startswith("data:"):
        raise HTTPException(status_code=400, detail="image_base64 must be a data URL")
    try:
        header, b64 = s.split(",", 1)
    except ValueError as e:
        raise HTTPException(status_code=400, detail="Invalid image data URL") from e
    content_type = "image/jpeg"
    if ";" in header:
        meta = header[5:]
        content_type = meta.split(";", 1)[0].strip() or content_type

    try:
        content = base64.b64decode(b64, validate=False)
    except Exception as e:
        raise HTTPException(status_code=400, detail="Invalid image base64") from e
    if not content:
        raise HTTPException(status_code=400, detail="Image is empty")
    if len(content) > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="File too large (max 25 MB)")
    ext = ".jpg"
    if "png" in content_type:
        ext = ".png"
    elif "webp" in content_type:
        ext = ".webp"
    elif "gif" in content_type:
        ext = ".gif"
    return content, content_type, f"product{ext}"


def serialize_submission(row: MetalsWebsiteSubmission, *, include_internal: bool = False) -> dict[str, Any]:
    items = []
    for it in row.items or []:
        items.append(
            {
                "id": str(it.id),
                "sort_index": it.sort_index,
                "catalog_product_id": str(it.catalog_product_id) if it.catalog_product_id else None,
                "description": it.description,
                "gauge": it.gauge,
                "colour": it.colour,
                "quantity": it.quantity,
                "notes": it.notes,
            }
        )
    files = []
    for f in row.files or []:
        files.append(
            {
                "id": str(f.id),
                "file_object_id": str(f.file_object_id),
                "original_name": f.original_name,
                "sort_index": f.sort_index,
                "item_id": str(f.item_id) if f.item_id else None,
            }
        )
    data: dict[str, Any] = {
        "id": str(row.id),
        "submission_code": row.submission_code,
        "kind": row.kind,
        "status": row.status,
        "status_label": STATUS_LABELS.get(row.status, row.status),
        "contact_name": row.contact_name,
        "contact_email": row.contact_email,
        "contact_phone": row.contact_phone,
        "company_name": row.company_name,
        "customer_type": row.customer_type,
        "project_po": row.project_po,
        "notes": row.notes,
        "delivery_method": row.delivery_method,
        "delivery_address": row.delivery_address,
        "notification_prefs": row.notification_prefs or {},
        "metals_client_id": str(row.metals_client_id) if row.metals_client_id else None,
        "metals_user_id": str(row.metals_user_id) if row.metals_user_id else None,
        "converted_quote_id": str(row.converted_quote_id) if row.converted_quote_id else None,
        "source": row.source,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "status_updated_at": row.status_updated_at.isoformat() if row.status_updated_at else None,
        "items": items,
        "files": files,
    }
    if include_internal:
        data["internal_notes"] = row.internal_notes
    return data


def submission_query(db: Session):
    return db.query(MetalsWebsiteSubmission).options(
        joinedload(MetalsWebsiteSubmission.items),
        joinedload(MetalsWebsiteSubmission.files),
    )


QUOTE_IDENTIFIER_MAX_LEN = 50


def format_quote_code(seq: int, client_code: Optional[str], year: int) -> str:
    """Build MKS-<seq>/<client_code>-<year> guaranteed to fit within VARCHAR(50)."""
    prefix = f"MKS-{seq:05d}/"
    suffix = f"-{year}"
    raw_client = (client_code or "00000").strip() or "00000"
    max_client_len = max(1, QUOTE_IDENTIFIER_MAX_LEN - len(prefix) - len(suffix))
    safe_client = raw_client[:max_client_len]
    return f"{prefix}{safe_client}{suffix}"


def convert_estimate_to_quote(db: Session, row: MetalsWebsiteSubmission, *, estimator_id: Optional[uuid.UUID]) -> Quote:
    if row.kind != KIND_ESTIMATE:
        raise HTTPException(status_code=400, detail="Only estimates can be converted to quotes")
    if not row.metals_client_id:
        raise HTTPException(status_code=400, detail="Submission has no metals client")
    if row.converted_quote_id:
        existing = db.query(Quote).filter(Quote.id == row.converted_quote_id).first()
        if existing:
            return existing

    client = (
        db.query(MetalsClient)
        .filter(MetalsClient.id == row.metals_client_id, MetalsClient.deleted_at.is_(None))
        .first()
    )
    if not client:
        raise HTTPException(status_code=404, detail="Metals client not found")

    # Generate a website-sourced code that always fits within quotes.code & quotes.order_number (50 chars)
    year = utcnow().year
    seq = db.query(func.count(Quote.id)).filter(Quote.deleted_at.is_(None)).scalar() or 0
    seq += 1
    code = format_quote_code(seq, client.code, year)
    while db.query(Quote).filter(Quote.code == code, Quote.deleted_at.is_(None)).first():
        seq += 1
        code = format_quote_code(seq, client.code, year)

    line_notes = []
    for it in row.items or []:
        parts = [it.description]
        if it.gauge:
            parts.append(f"gauge={it.gauge}")
        if it.colour:
            parts.append(f"colour={it.colour}")
        parts.append(f"qty={it.quantity}")
        line_notes.append(" | ".join(parts))

    payload = {
        "cover_title": "Quotation",
        "title": f"Website estimate {row.submission_code}",
        "client_id": str(client.id),
        "code": code,
        "order_number": code,
        "name": row.company_name or row.contact_name,
        "source": "website",
        "website_submission_id": str(row.id),
        "website_submission_code": row.submission_code,
        "notes": row.notes,
        "line_summary": line_notes,
        "contact": {
            "name": row.contact_name,
            "email": row.contact_email,
            "phone": row.contact_phone,
        },
    }
    q = Quote(
        client_id=client.id,
        code=code,
        name=payload["name"],
        estimator_id=estimator_id,
        order_number=code,
        title=payload["title"],
        data=payload,
        created_at=utcnow(),
        updated_at=utcnow(),
        customer_visible=False,
        outcome_status="pending",
    )
    db.add(q)
    db.flush()
    row.converted_quote_id = q.id
    row.status = STATUS_QUOTED
    row.status_updated_at = utcnow()
    row.updated_at = utcnow()
    return q


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def validate_contact(name: str, email: str, phone: Optional[str] = None) -> tuple[str, str, Optional[str]]:
    n = (name or "").strip()
    e = normalize_email(email)
    p = (phone or "").strip() or None
    if not n:
        raise HTTPException(status_code=400, detail="Name is required")
    if not e or not _EMAIL_RE.match(e):
        raise HTTPException(status_code=400, detail="Valid email is required")
    return n, e, p
