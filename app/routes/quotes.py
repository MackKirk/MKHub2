import os
import uuid
import shutil
import json
import mimetypes
from typing import Optional

from fastapi import APIRouter, UploadFile, Form, Request, Depends, HTTPException, Body, Query
from fastapi.responses import FileResponse

from ..config import settings
from ..logging import RequestIdMiddleware
from ..db import get_db
from ..models.models import FileObject, Quote, MetalsClient, Material, User, EmployeeProfile
from ..auth.security import get_current_user, require_permissions
from sqlalchemy.orm import Session
from sqlalchemy import or_, cast, String, Date, func
import uuid
from ..storage.provider import StorageProvider
from ..storage.blob_provider import BlobStorageProvider
from ..storage.hybrid_provider import HybridStorageProvider
from ..storage.provider import StorageProvider
from ..models import models
from ..schemas import files as file_schemas
from datetime import datetime, timezone
from collections import defaultdict

from ..proposals.pdf_merge import generate_pdf
from ..proposals.pdf_image_optimizer import optimize_image_bytes
import httpx
from PIL import Image as PILImage
try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except Exception:
    pass


router = APIRouter(prefix="/quotes", tags=["quotes"])


# Serve quote assets (logo, templates, etc.) - reuse proposal assets
@router.get("/assets/{filename:path}")
def serve_quote_asset(filename: str):
    """Serve static assets for quotes (logo, templates, etc.)"""
    assets_dir = os.path.join("app", "proposals", "assets")
    file_path = os.path.join(assets_dir, filename)
    
    # Security: prevent directory traversal
    if not os.path.abspath(file_path).startswith(os.path.abspath(assets_dir)):
        raise HTTPException(status_code=403, detail="Forbidden")
    
    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="File not found")
    
    # Determine content type
    content_type, _ = mimetypes.guess_type(file_path)
    if not content_type:
        content_type = "application/octet-stream"
    
    return FileResponse(file_path, media_type=content_type)


UPLOAD_DIR = "var/uploads/quotes"
os.makedirs(UPLOAD_DIR, exist_ok=True)

QUOTE_OUTCOME_STATUSES = ("pending", "successful", "not_successful")
QUOTE_LOST_REASONS = ("price", "competitor", "timing", "scope", "no_response", "other")
OUTCOME_STATUS_LABELS = {
    "pending": "Pending",
    "successful": "Successful",
    "not_successful": "Not successful",
}


def _quote_num(v) -> float:
    try:
        if v is None:
            return 0.0
        if isinstance(v, str):
            vv = v.replace("$", "").replace(",", "").strip()
            if vv == "":
                return 0.0
            return float(vv)
        return float(v)
    except Exception:
        return 0.0


def _compute_estimated_value(data: dict) -> float:
    """
    Compute the Estimated Value shown on quote cards.
    If multiple pricing sections exist, use the MAX Final Total (with GST) among them.
    """
    if not data:
        return 0.0

    pricing_sections = data.get("pricing_sections")
    if pricing_sections and isinstance(pricing_sections, list) and len(pricing_sections) > 0:
        max_total = 0.0
        for section in pricing_sections:
            if not isinstance(section, dict):
                continue

            section_total = _quote_num(section.get("total"))
            if section_total > max_total:
                max_total = section_total
                continue

            items = section.get("items") or []
            if isinstance(items, str):
                try:
                    import json as _json
                    items = _json.loads(items) or []
                except Exception:
                    items = []
            if not isinstance(items, list) or not items:
                continue

            section_pst_rate = _quote_num(section.get("pstRate") or section.get("pst_rate") or data.get("pst_rate"))
            section_gst_rate = _quote_num(section.get("gstRate") or section.get("gst_rate") or data.get("gst_rate"))

            total_num = 0.0
            total_for_pst = 0.0
            total_for_gst = 0.0
            for item in items:
                if not isinstance(item, dict):
                    continue
                price = _quote_num(item.get("price"))
                qty = _quote_num(item.get("quantity", 1))
                line_total = price * qty
                total_num += line_total
                if item.get("pst") is True:
                    total_for_pst += line_total
                if item.get("gst") is True:
                    total_for_gst += line_total

            pst_val = total_for_pst * (section_pst_rate / 100.0)
            gst_val = total_for_gst * (section_gst_rate / 100.0)
            grand_total = total_num + pst_val + gst_val
            if grand_total > max_total:
                max_total = grand_total

        if max_total > 0:
            return max_total

    display_total = _quote_num(data.get("display_total"))
    if display_total > 0:
        return display_total

    pst_rate = _quote_num(data.get("pst_rate"))
    gst_rate = _quote_num(data.get("gst_rate"))

    additional_costs = data.get("additional_costs") or []
    if isinstance(additional_costs, str):
        try:
            import json as _json
            additional_costs = _json.loads(additional_costs) or []
        except Exception:
            additional_costs = []

    if not isinstance(additional_costs, list):
        additional_costs = []

    total_num = 0.0
    total_for_pst = 0.0
    total_for_gst = 0.0

    if additional_costs:
        for item in additional_costs:
            if not isinstance(item, dict):
                continue
            val = _quote_num(item.get("value"))
            quantity = _quote_num(item.get("quantity", 1))
            line_total = val * quantity
            total_num += line_total
            if item.get("pst") is True:
                total_for_pst += line_total
            if item.get("gst") is True:
                total_for_gst += line_total
    else:
        total_num = _quote_num(data.get("total"))

    pst_val = total_for_pst * (pst_rate / 100.0)
    gst_val = total_for_gst * (gst_rate / 100.0)
    grand_total = total_num + pst_val + gst_val
    if grand_total > 0:
        return grand_total
    return total_num


def _quote_metric_value(row: Quote) -> float:
    """Prefer outcome_value snapshot; otherwise live estimated value from data."""
    if row.outcome_value is not None:
        try:
            v = float(row.outcome_value)
            if v > 0:
                return v
        except Exception:
            pass
    return _compute_estimated_value(row.data or {})


def _serialize_outcome_fields(row: Quote) -> dict:
    status = (getattr(row, "outcome_status", None) or "pending").strip() or "pending"
    if status not in QUOTE_OUTCOME_STATUSES:
        status = "pending"
    outcome_value = None
    if row.outcome_value is not None:
        try:
            outcome_value = float(row.outcome_value)
        except Exception:
            outcome_value = None
    return {
        "outcome_status": status,
        "outcome_at": row.outcome_at.isoformat() if row.outcome_at else None,
        "outcome_set_by_id": str(row.outcome_set_by_id) if row.outcome_set_by_id else None,
        "outcome_note": row.outcome_note,
        "lost_reason": row.lost_reason,
        "outcome_value": outcome_value,
    }


def _apply_quote_list_filters(
    query,
    *,
    client_id: Optional[str] = None,
    client_id_not: Optional[str] = None,
    creation_date_start: Optional[str] = None,
    creation_date_end: Optional[str] = None,
    update_date_start: Optional[str] = None,
    update_date_end: Optional[str] = None,
    estimator_id: Optional[str] = None,
    estimator_id_not: Optional[str] = None,
    outcome_status: Optional[str] = None,
    q: Optional[str] = None,
):
    if client_id:
        try:
            query = query.filter(Quote.client_id == uuid.UUID(client_id))
        except ValueError:
            pass

    if client_id_not:
        try:
            query = query.filter(Quote.client_id != uuid.UUID(client_id_not))
        except ValueError:
            pass

    if creation_date_start:
        try:
            start_d = datetime.strptime(creation_date_start, "%Y-%m-%d").date()
            query = query.filter(cast(Quote.created_at, Date) >= start_d)
        except Exception:
            pass

    if creation_date_end:
        try:
            end_d = datetime.strptime(creation_date_end, "%Y-%m-%d").date()
            query = query.filter(cast(Quote.created_at, Date) <= end_d)
        except Exception:
            pass

    if update_date_start:
        try:
            start_d = datetime.strptime(update_date_start, "%Y-%m-%d").date()
            query = query.filter(cast(Quote.updated_at, Date) >= start_d)
        except Exception:
            pass

    if update_date_end:
        try:
            end_d = datetime.strptime(update_date_end, "%Y-%m-%d").date()
            query = query.filter(cast(Quote.updated_at, Date) <= end_d)
        except Exception:
            pass

    if estimator_id:
        try:
            query = query.filter(Quote.estimator_id == uuid.UUID(estimator_id))
        except ValueError:
            pass

    if estimator_id_not:
        try:
            query = query.filter(Quote.estimator_id != uuid.UUID(estimator_id_not))
        except ValueError:
            pass

    if outcome_status:
        statuses = [s.strip() for s in outcome_status.split(",") if s.strip()]
        statuses = [s for s in statuses if s in QUOTE_OUTCOME_STATUSES]
        if len(statuses) == 1:
            query = query.filter(Quote.outcome_status == statuses[0])
        elif len(statuses) > 1:
            query = query.filter(Quote.outcome_status.in_(statuses))

    if q:
        query = query.outerjoin(MetalsClient, Quote.client_id == MetalsClient.id)
        query = query.filter(
            or_(
                Quote.name.ilike(f"%{q}%"),
                Quote.code.ilike(f"%{q}%"),
                Quote.order_number.ilike(f"%{q}%"),
                MetalsClient.display_name.ilike(f"%{q}%"),
                MetalsClient.name.ilike(f"%{q}%"),
            )
        )

    return query


def _user_display_name(user: Optional[User], profile: Optional[EmployeeProfile] = None) -> str:
    if profile:
        preferred = (profile.preferred_name or "").strip()
        if preferred:
            return preferred
        parts = [profile.first_name or "", profile.last_name or ""]
        name = " ".join(p for p in parts if p).strip()
        if name:
            return name
    if user:
        return user.username or str(user.id)
    return "Unknown"


def _load_estimator_maps(db: Session, estimator_ids) -> tuple[dict, dict]:
    """Batch-load User + EmployeeProfile keyed by user id string."""
    ids = [eid for eid in estimator_ids if eid]
    if not ids:
        return {}, {}
    users = db.query(User).filter(User.id.in_(list(ids))).all()
    users_map = {str(u.id): u for u in users}
    profiles = (
        db.query(EmployeeProfile)
        .filter(EmployeeProfile.user_id.in_(list(ids)))
        .all()
    )
    profiles_map = {str(p.user_id): p for p in profiles}
    return users_map, profiles_map


def _serialize_estimator_fields(
    estimator_id,
    users_map: dict,
    profiles_map: dict,
) -> dict:
    if not estimator_id:
        return {
            "estimator_name": None,
            "estimator_avatar_file_id": None,
        }
    key = str(estimator_id)
    user = users_map.get(key)
    profile = profiles_map.get(key)
    avatar = None
    if profile and getattr(profile, "profile_photo_file_id", None):
        avatar = str(profile.profile_photo_file_id)
    return {
        "estimator_name": _user_display_name(user, profile) if (user or profile) else None,
        "estimator_avatar_file_id": avatar,
    }


@router.post("/generate")
async def generate_quote(
    request: Request,
    cover_title: str = Form("Quote"),
    template_style: str = Form("Mack Kirk"),
    order_number: str = Form(""),
    company_name: str = Form(""),
    company_address: str = Form(""),
    date: str = Form(""),
    project_name_description: str = Form(""),
    project_name: str = Form(""),
    site_address: str = Form(""),
    client_name: str = Form(""),
    proposal_created_for: str = Form(""),
    primary_contact_name: str = Form(""),
    primary_contact_phone: str = Form(""),
    primary_contact_email: str = Form(""),
    type_of_project: str = Form(""),
    other_notes: str = Form(""),
    project_description: str = Form(""),
    additional_project_notes: str = Form(""),
    bid_price: float = Form(0.0),
    total: float = Form(0.0),
    show_total_in_pdf: str = Form("true"),
    show_pst_in_pdf: str = Form("true"),
    show_gst_in_pdf: str = Form("true"),
    pst_value: float = Form(0.0),
    gst_value: float = Form(0.0),
    estimate_total_estimate: float = Form(0.0),
    pricing_type: str = Form("pricing"),
    terms_text: str = Form(""),
    pricing_sections: str = Form("[]"),  # New format: multiple pricing sections
    additional_costs: str = Form("[]"),  # Legacy format: kept for backward compatibility
    optional_services: str = Form("[]"),
    cover_image: UploadFile = None,
    page2_image: UploadFile = None,
    sections: str = Form("[]"),
    cover_file_object_id: Optional[str] = Form(None),
    page2_file_object_id: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    file_id = str(uuid.uuid4())
    output_path = os.path.join(UPLOAD_DIR, f"quote_{file_id}.pdf")

    cover_path, page2_path = None, None

    if cover_image and getattr(cover_image, "filename", ""):
        # Normalize and optimize image using PIL (handles HEIC via pillow-heif)
        tmp_ext = mimetypes.guess_extension(getattr(cover_image, "content_type", "") or "") or ".bin"
        tmp_in = os.path.join(UPLOAD_DIR, f"cover_in_{file_id}{tmp_ext}")
        with open(tmp_in, "wb") as buffer:
            shutil.copyfileobj(cover_image.file, buffer)
        try:
            # Skip empty uploads
            if os.path.getsize(tmp_in) > 0:
                # Read image bytes and optimize
                with open(tmp_in, "rb") as f:
                    image_bytes = f.read()
                
                # Optimize image before saving
                optimized_bytes = optimize_image_bytes(image_bytes, preset="cover")
                
                # Save optimized image as JPEG (optimizer already converted to JPEG)
                cover_path = os.path.join(UPLOAD_DIR, f"cover_{file_id}.jpg")
                with open(cover_path, "wb") as f:
                    f.write(optimized_bytes)
        except Exception:
            # Ignore invalid image; proceed without cover
            cover_path = None
        finally:
            try:
                if os.path.exists(tmp_in):
                    os.remove(tmp_in)
            except Exception:
                pass

    if page2_image and getattr(page2_image, "filename", ""):
        tmp_ext = mimetypes.guess_extension(getattr(page2_image, "content_type", "") or "") or ".bin"
        tmp_in = os.path.join(UPLOAD_DIR, f"page2_in_{file_id}{tmp_ext}")
        with open(tmp_in, "wb") as buffer:
            shutil.copyfileobj(page2_image.file, buffer)
        try:
            if os.path.getsize(tmp_in) > 0:
                # Read image bytes and optimize
                with open(tmp_in, "rb") as f:
                    image_bytes = f.read()
                
                # Optimize image before saving
                optimized_bytes = optimize_image_bytes(image_bytes, preset="section")
                
                # Save optimized image as JPEG (optimizer already converted to JPEG)
                page2_path = os.path.join(UPLOAD_DIR, f"page2_{file_id}.jpg")
                with open(page2_path, "wb") as f:
                    f.write(optimized_bytes)
        except Exception:
            page2_path = None
        finally:
            try:
                if os.path.exists(tmp_in):
                    os.remove(tmp_in)
            except Exception:
                pass

    # If no direct upload, but a file_object_id is provided, download the image from storage
    storage: StorageProvider = BlobStorageProvider()
    async def _download_fileobject_to_tmp(file_object_id: str, prefix: str) -> Optional[str]:
        try:
            fo = db.query(FileObject).filter(FileObject.id == file_object_id).first()
            if not fo:
                return None
            url = storage.get_download_url(fo.key, expires_s=300)
            if not url:
                return None
            # Download original then optimize
            in_ext = mimetypes.guess_extension(fo.content_type or "") or ".bin"
            tmp_in = os.path.join(UPLOAD_DIR, f"{prefix}_in_{file_id}{in_ext}")
            tmp_path = os.path.join(UPLOAD_DIR, f"{prefix}_{file_id}.jpg")
            async with httpx.AsyncClient(timeout=30.0) as client:
                async with client.stream("GET", url) as r:
                    r.raise_for_status()
                    with open(tmp_in, "wb") as out:
                        async for chunk in r.aiter_bytes():
                            out.write(chunk)
            # Optimize image before saving
            try:
                with open(tmp_in, "rb") as f:
                    image_bytes = f.read()
                
                # Determine preset based on prefix
                preset = "cover" if prefix == "cover" else "section"
                optimized_bytes = optimize_image_bytes(image_bytes, preset=preset)
                
                # Save optimized image as JPEG (optimizer already converted to JPEG)
                with open(tmp_path, "wb") as f:
                    f.write(optimized_bytes)
            finally:
                try:
                    os.remove(tmp_in)
                except Exception:
                    pass
            return tmp_path
        except Exception:
            return None

    if (not cover_path) and cover_file_object_id:
        cover_path = await _download_fileobject_to_tmp(cover_file_object_id, "cover")
    if (not page2_path) and page2_file_object_id:
        page2_path = await _download_fileobject_to_tmp(page2_file_object_id, "page2")

    # Parse pricing_sections (new format) or fallback to additional_costs (legacy)
    try:
        parsed_pricing_sections = json.loads(pricing_sections)
    except Exception:
        parsed_pricing_sections = []
    
    try:
        parsed_costs = json.loads(additional_costs)
    except Exception:
        parsed_costs = []

    # Helper function to process product images
    async def _process_product_image(product_id: int) -> Optional[str]:
        """Fetch product image and save it temporarily for PDF generation"""
        try:
            product = db.query(Material).filter(Material.id == product_id).first()
            if not product or not product.image_base64:
                return None
            
            # Decode base64 image
            import base64
            image_data = base64.b64decode(product.image_base64.split(',')[-1] if ',' in product.image_base64 else product.image_base64)
            
            # Optimize image
            optimized_bytes = optimize_image_bytes(image_data, preset="section")
            
            # Save to temporary file
            tmp_path = os.path.join(UPLOAD_DIR, f"product_{product_id}_{uuid.uuid4().hex}.jpg")
            with open(tmp_path, "wb") as f:
                f.write(optimized_bytes)
            
            return tmp_path
        except Exception:
            return None

    # Process product images for pricing sections (new format)
    if parsed_pricing_sections:
        for section in parsed_pricing_sections:
            if not isinstance(section, dict) or "items" not in section:
                continue
            items = section.get("items", [])
            for item in items:
                if not isinstance(item, dict):
                    continue
                product_id = item.get("product_id") or item.get("productId")
                if product_id and not item.get("image_path"):
                    image_path = await _process_product_image(int(product_id))
                    if image_path:
                        item["image_path"] = image_path

    # Process product images for additional_costs (legacy format)
    for cost in parsed_costs:
        if not isinstance(cost, dict):
            continue
        product_id = cost.get("product_id")
        if product_id and not cost.get("image_path"):
            image_path = await _process_product_image(int(product_id))
            if image_path:
                cost["image_path"] = image_path

    try:
        parsed_optional_services = json.loads(optional_services)
    except Exception:
        parsed_optional_services = []

    try:
        parsed_sections = json.loads(sections)
    except Exception:
        parsed_sections = []

    form_data = await request.form()

    def _is_upload(v):
        return hasattr(v, "file") and hasattr(v, "filename")

    for sec in parsed_sections:
        if sec.get("type") == "images":
            for img in sec.get("images", []):
                # Prefer site-linked file object if present; fallback to uploaded field
                if img.get("file_object_id"):
                    tmp = await _download_fileobject_to_tmp(img["file_object_id"], f"secimg_{uuid.uuid4().hex}")
                    if tmp:
                        img["path"] = tmp
                else:
                    field_name = img.get("file_field")
                    found = None
                    for key, value in form_data.items():
                        if key == field_name and _is_upload(value):
                            found = value
                            break
                    if found:
                        in_ext = mimetypes.guess_extension(getattr(found, "content_type", "") or "") or ".bin"
                        tmp_in = os.path.join(UPLOAD_DIR, f"{field_name}_{uuid.uuid4()}{in_ext}")
                        with open(tmp_in, "wb") as buffer:
                            shutil.copyfileobj(found.file, buffer)
                        try:
                            # Read image bytes and optimize
                            with open(tmp_in, "rb") as f:
                                image_bytes = f.read()
                            
                            # Optimize image before saving
                            optimized_bytes = optimize_image_bytes(image_bytes, preset="section")
                            
                            # Save optimized image as JPEG (optimizer already converted to JPEG)
                            tmp_out = os.path.join(UPLOAD_DIR, f"{field_name}_{uuid.uuid4()}.jpg")
                            with open(tmp_out, "wb") as f:
                                f.write(optimized_bytes)
                            img["path"] = tmp_out
                        finally:
                            try:
                                os.remove(tmp_in)
                            except Exception:
                                pass

    quote_data = {
        "company_name": company_name,
        "company_address": company_address,
        "cover_title": cover_title,
        "template_style": template_style,
        "order_number": order_number,
        "date": date,
        "project_name_description": project_name_description,
        "project_name": project_name,
        "site_address": site_address,
        "client_name": client_name,
        "proposal_created_for": proposal_created_for,
        "primary_contact_name": primary_contact_name,
        "primary_contact_phone": primary_contact_phone,
        "primary_contact_email": primary_contact_email,
        "type_of_project": type_of_project,
        "other_notes": other_notes,
        "project_description": project_description,
        "additional_project_notes": additional_project_notes,
        "bid_price": bid_price,
        "total": total,
        "show_total_in_pdf": show_total_in_pdf.lower() == "true",
        "show_pst_in_pdf": show_pst_in_pdf.lower() == "true",
        "show_gst_in_pdf": show_gst_in_pdf.lower() == "true",
        "pst_value": pst_value,
        "gst_value": gst_value,
        "estimate_total_estimate": estimate_total_estimate,
        "pricing_type": pricing_type,
        "terms_text": terms_text,
        "cover_image": cover_path,
        "page2_image": page2_path,
        "pricing_sections": parsed_pricing_sections if parsed_pricing_sections else None,  # New format
        "additional_costs": parsed_costs,  # Legacy format - kept for backward compatibility
        "optional_services": parsed_optional_services,
        "sections": parsed_sections,
        "is_quote": True,  # Flag to identify quotes vs proposals
    }

    await generate_pdf(quote_data, output_path)

    # Clean up temporary files
    if cover_path and os.path.exists(cover_path):
        try:
            os.remove(cover_path)
        except Exception:
            pass
    if page2_path and os.path.exists(page2_path):
        try:
            os.remove(page2_path)
        except Exception:
            pass
    
    # Clean up product image temporary files
    all_product_images = []
    if parsed_pricing_sections:
        for section in parsed_pricing_sections:
            if isinstance(section, dict) and "items" in section:
                for item in section.get("items", []):
                    if isinstance(item, dict) and item.get("image_path"):
                        all_product_images.append(item["image_path"])
    for cost in parsed_costs:
        if isinstance(cost, dict) and cost.get("image_path"):
            all_product_images.append(cost["image_path"])
    
    for img_path in all_product_images:
        if img_path and os.path.exists(img_path):
            try:
                os.remove(img_path)
            except Exception:
                pass

    return FileResponse(output_path, media_type="application/pdf", filename="Quote.pdf")


@router.get("/next-code")
def next_code(client_id: str, db: Session = Depends(get_db)):
    # Get client to retrieve its code
    try:
        client_uuid = uuid.UUID(str(client_id))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid client_id format")
    
    client = db.query(MetalsClient).filter(MetalsClient.id == client_uuid, MetalsClient.deleted_at.is_(None)).first()
    if not client:
        raise HTTPException(status_code=404, detail="Metals client not found")
    
    if not client.code:
        raise HTTPException(status_code=400, detail="Client must have a code. Please update the client first.")
    
    client_code = client.code  # Should be 5-digit number (00001, 00002, etc.)
    
    from datetime import datetime as _dt
    from sqlalchemy import func
    year = _dt.utcnow().year
    
    # Get sequence number (5 digits: 00001, 00002, etc.) - global sequence (non-deleted only)
    seq = db.query(func.count(Quote.id)).filter(Quote.deleted_at.is_(None)).scalar() or 0
    seq += 1

    # Format: MKS-<seq>/<client_code>-<year> (capped safely to VARCHAR(50))
    from ..services.metals_website import format_quote_code

    code = format_quote_code(seq, client_code, year)

    # Ensure uniqueness among non-deleted quotes
    while db.query(Quote).filter(Quote.code == code, Quote.deleted_at.is_(None)).first():
        seq += 1
        code = format_quote_code(seq, client_code, year)

    return {"order_number": code}


@router.post("")
def save_quote(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user=Depends(require_permissions("sales:quotations:write")),
):
    pid = payload.get('id')
    title = payload.get('cover_title') or payload.get('title') or 'Quotation'
    client_id = payload.get('client_id')
    if not client_id:
        raise HTTPException(status_code=400, detail='client_id is required')
    
    # Auto-generate code if not provided (same format as projects)
    if not payload.get('code'):
        try:
            client_uuid = uuid.UUID(str(client_id))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid client_id format")
        
        client = db.query(MetalsClient).filter(MetalsClient.id == client_uuid, MetalsClient.deleted_at.is_(None)).first()
        if not client:
            raise HTTPException(status_code=404, detail="Metals client not found")
        
        if not client.code:
            raise HTTPException(status_code=400, detail="Client must have a code. Please update the client first.")
        
        client_code = client.code  # Should be 5-digit number (00001, 00002, etc.)

        from datetime import datetime as _dt
        from sqlalchemy import func
        year = _dt.utcnow().year

        # Get sequence number (5 digits: 00001, 00002, etc.) - global sequence (non-deleted only)
        seq = db.query(func.count(Quote.id)).filter(Quote.deleted_at.is_(None)).scalar() or 0
        seq += 1

        # Format: MKS-<seq>/<client_code>-<year> (capped safely to VARCHAR(50))
        from ..services.metals_website import format_quote_code

        code = format_quote_code(seq, client_code, year)

        # Ensure uniqueness among non-deleted quotes
        while db.query(Quote).filter(Quote.code == code, Quote.deleted_at.is_(None)).first():
            seq += 1
            code = format_quote_code(seq, client_code, year)

        payload['code'] = code
        if not payload.get('order_number'):
            payload['order_number'] = code
    
    if pid:
        q = db.query(Quote).filter(Quote.id == pid, Quote.deleted_at.is_(None)).first()
        if not q:
            raise HTTPException(status_code=404, detail='Quote not found')
        q.client_id = payload.get('client_id') or q.client_id
        q.code = payload.get('code') or q.code
        q.name = payload.get('name') or q.name
        # estimator_id should never change after creation - keep original value
        # q.estimator_id is not updated here to preserve the original creator
        q.project_division_ids = payload.get('project_division_ids') or q.project_division_ids
        q.order_number = payload.get('order_number') or q.order_number
        q.title = title
        # Store only serializable snapshot; avoid mutable references
        try:
            import copy as _copy
            q.data = _copy.deepcopy(payload)
        except Exception:
            q.data = payload
        from datetime import datetime
        q.updated_at = datetime.utcnow()
        db.commit()
        return {"id": str(q.id)}
    else:
        # Ensure data has cover_title set to 'Quotation' by default if not provided
        quote_data = dict(payload) if payload else {}
        if 'cover_title' not in quote_data:
            quote_data['cover_title'] = title  # Use the title we determined (defaults to 'Quotation')
        
        q = Quote(
            client_id=client_id,
            code=payload.get('code'),
            name=payload.get('name'),
            estimator_id=getattr(user, 'id', None),  # Auto-set to current user
            project_division_ids=payload.get('project_division_ids'),
            order_number=payload.get('order_number') or payload.get('code'),
            title=title,
            data=quote_data,
        )
        db.add(q)
        db.commit()
        return {"id": str(q.id)}


@router.get("")
def list_quotes(
    client_id: Optional[str] = Query(None),
    client_id_not: Optional[str] = Query(None),
    creation_date_start: Optional[str] = Query(None),
    creation_date_end: Optional[str] = Query(None),
    update_date_start: Optional[str] = Query(None),
    update_date_end: Optional[str] = Query(None),
    estimator_id: Optional[str] = Query(None),
    estimator_id_not: Optional[str] = Query(None),
    value_min: Optional[float] = Query(None),
    value_max: Optional[float] = Query(None),
    outcome_status: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    _user=Depends(require_permissions("sales:quotations:read")),
):
    query = db.query(Quote).filter(Quote.deleted_at.is_(None))
    query = _apply_quote_list_filters(
        query,
        client_id=client_id,
        client_id_not=client_id_not,
        creation_date_start=creation_date_start,
        creation_date_end=creation_date_end,
        update_date_start=update_date_start,
        update_date_end=update_date_end,
        estimator_id=estimator_id,
        estimator_id_not=estimator_id_not,
        outcome_status=outcome_status,
        q=q,
    )

    rows = query.order_by(Quote.created_at.desc()).limit(500).all()

    client_ids = list(set([r.client_id for r in rows if r.client_id]))
    clients_map = {}
    if client_ids:
        clients = db.query(MetalsClient).filter(MetalsClient.id.in_(client_ids)).all()
        for client in clients:
            clients_map[str(client.id)] = {
                "id": str(client.id),
                "name": client.name,
                "display_name": client.display_name,
            }

    estimator_ids = {r.estimator_id for r in rows if r.estimator_id}
    users_map, profiles_map = _load_estimator_maps(db, estimator_ids)

    result = []
    value_min_num = _quote_num(value_min) if value_min is not None else None
    value_max_num = _quote_num(value_max) if value_max is not None else None

    for r in rows:
        data = r.data or {}
        document_type = (data.get("cover_title") or r.title or "Quotation")
        estimated_value = _compute_estimated_value(data)
        if value_min_num is not None and estimated_value < value_min_num:
            continue
        if value_max_num is not None and estimated_value > value_max_num:
            continue

        quote_dict = {
            "id": str(r.id),
            "client_id": str(r.client_id) if r.client_id else None,
            "code": r.code,
            "name": r.name,
            "estimator_id": str(r.estimator_id) if r.estimator_id else None,
            "project_division_ids": r.project_division_ids or [],
            "order_number": r.order_number,
            "title": r.title,
            "document_type": document_type,
            "estimated_value": estimated_value,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            "client_name": None,
            "client_display_name": None,
            **_serialize_estimator_fields(r.estimator_id, users_map, profiles_map),
            **_serialize_outcome_fields(r),
        }

        client_id_str = str(r.client_id) if r.client_id else None
        if client_id_str and client_id_str in clients_map:
            client_info = clients_map[client_id_str]
            quote_dict["client_name"] = client_info.get("name")
            quote_dict["client_display_name"] = client_info.get("display_name")

        result.append(quote_dict)

    return result


@router.get("/insights")
def quotes_insights(
    client_id: Optional[str] = Query(None),
    client_id_not: Optional[str] = Query(None),
    creation_date_start: Optional[str] = Query(None),
    creation_date_end: Optional[str] = Query(None),
    update_date_start: Optional[str] = Query(None),
    update_date_end: Optional[str] = Query(None),
    estimator_id: Optional[str] = Query(None),
    estimator_id_not: Optional[str] = Query(None),
    value_min: Optional[float] = Query(None),
    value_max: Optional[float] = Query(None),
    outcome_status: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    _user=Depends(require_permissions("sales:quotations:read")),
):
    """Aggregated quote outcome insights (not capped like the list endpoint)."""
    query = db.query(Quote).filter(Quote.deleted_at.is_(None))
    query = _apply_quote_list_filters(
        query,
        client_id=client_id,
        client_id_not=client_id_not,
        creation_date_start=creation_date_start,
        creation_date_end=creation_date_end,
        update_date_start=update_date_start,
        update_date_end=update_date_end,
        estimator_id=estimator_id,
        estimator_id_not=estimator_id_not,
        outcome_status=outcome_status,
        q=q,
    )
    rows = query.all()

    value_min_num = _quote_num(value_min) if value_min is not None else None
    value_max_num = _quote_num(value_max) if value_max is not None else None

    filtered = []
    for r in rows:
        live_value = _compute_estimated_value(r.data or {})
        if value_min_num is not None and live_value < value_min_num:
            continue
        if value_max_num is not None and live_value > value_max_num:
            continue
        filtered.append(r)

    by_status = {
        s: {"count": 0, "value": 0.0, "label": OUTCOME_STATUS_LABELS[s]}
        for s in QUOTE_OUTCOME_STATUSES
    }
    by_estimator = {}
    by_lost_reason = {}
    monthly = defaultdict(
        lambda: {
            "pending": 0,
            "successful": 0,
            "not_successful": 0,
            "value_won": 0.0,
            "value_lost": 0.0,
        }
    )

    estimator_ids = {r.estimator_id for r in filtered if r.estimator_id}
    users_map, profiles_map = _load_estimator_maps(db, estimator_ids)

    for r in filtered:
        status = (getattr(r, "outcome_status", None) or "pending").strip() or "pending"
        if status not in QUOTE_OUTCOME_STATUSES:
            status = "pending"
        value = _quote_metric_value(r)
        by_status[status]["count"] += 1
        by_status[status]["value"] += value

        est_key = str(r.estimator_id) if r.estimator_id else "unassigned"
        if est_key not in by_estimator:
            if r.estimator_id:
                name = _user_display_name(users_map.get(est_key), profiles_map.get(est_key))
            else:
                name = "Unassigned"
            by_estimator[est_key] = {
                "estimator_id": None if est_key == "unassigned" else est_key,
                "name": name,
                "pending": 0,
                "successful": 0,
                "not_successful": 0,
                "value_won": 0.0,
                "value_lost": 0.0,
            }
        by_estimator[est_key][status] += 1
        if status == "successful":
            by_estimator[est_key]["value_won"] += value
        elif status == "not_successful":
            by_estimator[est_key]["value_lost"] += value

        if status == "not_successful":
            reason = (r.lost_reason or "other").strip() or "other"
            if reason not in QUOTE_LOST_REASONS:
                reason = "other"
            if reason not in by_lost_reason:
                by_lost_reason[reason] = {"reason": reason, "count": 0, "value": 0.0}
            by_lost_reason[reason]["count"] += 1
            by_lost_reason[reason]["value"] += value

        when = r.outcome_at if status != "pending" and r.outcome_at else r.created_at
        if when:
            month_key = when.strftime("%Y-%m")
            monthly[month_key][status] += 1
            if status == "successful":
                monthly[month_key]["value_won"] += value
            elif status == "not_successful":
                monthly[month_key]["value_lost"] += value

    successful = by_status["successful"]["count"]
    not_successful = by_status["not_successful"]["count"]
    decided = successful + not_successful
    win_rate = (successful / decided) if decided > 0 else None

    months_sorted = sorted(monthly.keys())
    monthly_series = []
    for m in months_sorted:
        decided_m = monthly[m]["successful"] + monthly[m]["not_successful"]
        monthly_series.append({
            "month": m,
            "pending": monthly[m]["pending"],
            "successful": monthly[m]["successful"],
            "not_successful": monthly[m]["not_successful"],
            "value_won": round(monthly[m]["value_won"], 2),
            "value_lost": round(monthly[m]["value_lost"], 2),
            "win_rate": round(monthly[m]["successful"] / decided_m, 4) if decided_m > 0 else None,
        })

    estimator_list = sorted(
        by_estimator.values(),
        key=lambda e: (e["successful"] + e["not_successful"] + e["pending"]),
        reverse=True,
    )
    for e in estimator_list:
        d = e["successful"] + e["not_successful"]
        e["win_rate"] = round(e["successful"] / d, 4) if d > 0 else None
        e["value_won"] = round(e["value_won"], 2)
        e["value_lost"] = round(e["value_lost"], 2)

    return {
        "total_count": len(filtered),
        "by_status": {
            s: {
                "count": by_status[s]["count"],
                "value": round(by_status[s]["value"], 2),
                "label": by_status[s]["label"],
            }
            for s in QUOTE_OUTCOME_STATUSES
        },
        "win_rate": round(win_rate, 4) if win_rate is not None else None,
        "value_won": round(by_status["successful"]["value"], 2),
        "value_lost": round(by_status["not_successful"]["value"], 2),
        "by_estimator": estimator_list,
        "by_lost_reason": sorted(
            by_lost_reason.values(), key=lambda x: x["count"], reverse=True
        ),
        "monthly": monthly_series,
    }


@router.get("/{quote_id}")
def get_quote(
    quote_id: str,
    db: Session = Depends(get_db),
    _user=Depends(require_permissions("sales:quotations:read")),
):
    q = db.query(Quote).filter(Quote.id == quote_id, Quote.deleted_at.is_(None)).first()
    if not q:
        raise HTTPException(status_code=404, detail='Not found')
    users_map, profiles_map = _load_estimator_maps(
        db, [q.estimator_id] if q.estimator_id else []
    )
    return {
        "id": str(q.id),
        "client_id": str(q.client_id) if q.client_id else None,
        "code": q.code,
        "name": q.name,
        "estimator_id": str(q.estimator_id) if q.estimator_id else None,
        "project_division_ids": q.project_division_ids or [],
        "order_number": q.order_number,
        "title": q.title,
        "data": q.data or {},
        "created_at": q.created_at.isoformat() if q.created_at else None,
        "updated_at": q.updated_at.isoformat() if q.updated_at else None,
        **_serialize_estimator_fields(q.estimator_id, users_map, profiles_map),
        **_serialize_outcome_fields(q),
        "customer_visible": bool(getattr(q, "customer_visible", False)),
        "shared_with_customer_at": q.shared_with_customer_at.isoformat()
        if getattr(q, "shared_with_customer_at", None)
        else None,
    }


@router.post("/{quote_id}/outcome")
def set_quote_outcome(
    quote_id: str,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user=Depends(require_permissions("sales:quotations:write")),
):
    q = db.query(Quote).filter(Quote.id == quote_id, Quote.deleted_at.is_(None)).first()
    if not q:
        raise HTTPException(status_code=404, detail="Quote not found")

    status = (payload.get("status") or "").strip()
    if status not in QUOTE_OUTCOME_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"status must be one of: {', '.join(QUOTE_OUTCOME_STATUSES)}",
        )

    note = payload.get("note")
    if note is not None:
        note = str(note).strip() or None

    lost_reason = payload.get("lost_reason")
    if lost_reason is not None:
        lost_reason = str(lost_reason).strip() or None

    if status == "not_successful":
        if lost_reason and lost_reason not in QUOTE_LOST_REASONS:
            raise HTTPException(
                status_code=400,
                detail=f"lost_reason must be one of: {', '.join(QUOTE_LOST_REASONS)}",
            )
        if not lost_reason:
            lost_reason = "other"
    else:
        lost_reason = None

    now = datetime.now(timezone.utc)
    estimated = _compute_estimated_value(q.data or {})

    q.outcome_status = status
    q.outcome_note = note
    q.lost_reason = lost_reason
    q.updated_at = now

    if status == "pending":
        q.outcome_at = None
        q.outcome_set_by_id = None
        q.outcome_value = None
    else:
        q.outcome_at = now
        q.outcome_set_by_id = getattr(user, "id", None)
        q.outcome_value = estimated if estimated > 0 else None

    db.commit()
    db.refresh(q)
    return {
        "id": str(q.id),
        **_serialize_outcome_fields(q),
    }


@router.patch("/{quote_id}")
def update_quote(
    quote_id: str,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user=Depends(require_permissions("sales:quotations:write")),
):
    q = db.query(Quote).filter(Quote.id == quote_id, Quote.deleted_at.is_(None)).first()
    if not q:
        raise HTTPException(status_code=404, detail='Quote not found')

    if 'name' in payload:
        q.name = payload['name']
    if 'client_id' in payload:
        q.client_id = payload['client_id']
    if 'code' in payload:
        q.code = payload['code']
    if 'project_division_ids' in payload:
        q.project_division_ids = payload['project_division_ids']
    if 'order_number' in payload:
        q.order_number = payload['order_number']
    if 'title' in payload:
        q.title = payload['title']
    if 'data' in payload:
        try:
            import copy as _copy
            q.data = _copy.deepcopy(payload['data'])
        except Exception:
            q.data = payload['data']

    q.updated_at = datetime.utcnow()
    db.commit()
    return {"id": str(q.id)}


@router.delete("/{quote_id}")
def delete_quote(
    quote_id: str,
    db: Session = Depends(get_db),
    user=Depends(require_permissions("sales:quotations:write")),
):
    q = db.query(Quote).filter(Quote.id == quote_id, Quote.deleted_at.is_(None)).first()
    if not q:
        raise HTTPException(status_code=404, detail='Quote not found')
    q.deleted_at = datetime.now(timezone.utc)
    q.deleted_by_id = user.id if user else None
    db.commit()
    try:
        from ..services.audit import create_audit_log
        create_audit_log(
            db=db,
            entity_type="quote",
            entity_id=quote_id,
            action="DELETE",
            actor_id=str(user.id) if user else None,
            actor_role="user",
            source="api",
            changes_json={"deleted_quote": {"title": getattr(q, "title", None), "status": getattr(q, "outcome_status", None)}, "soft_delete": True},
            context={"quote_title": getattr(q, "title", None)},
        )
    except Exception:
        pass
    return {"status": "ok"}


@router.post("/{quote_id}/restore")
def restore_quote(
    quote_id: str,
    db: Session = Depends(get_db),
    user=Depends(require_permissions("sales:quotations:write")),
):
    """Restore a soft-deleted quote. Does not filter by deleted_at so deleted quotes can be found."""
    q = db.query(Quote).filter(Quote.id == quote_id).first()
    if not q:
        raise HTTPException(status_code=404, detail='Quote not found')
    if q.deleted_at is None:
        return {"status": "ok", "message": "Quote was not deleted"}
    q.deleted_at = None
    q.deleted_by_id = None
    q.updated_at = datetime.utcnow()
    db.commit()
    try:
        from ..services.audit import create_audit_log
        create_audit_log(
            db=db,
            entity_type="quote",
            entity_id=quote_id,
            action="RESTORE",
            actor_id=str(user.id) if user else None,
            actor_role="user",
            source="api",
            changes_json={"restored": True},
            context={},
        )
    except Exception:
        pass
    return {"status": "ok", "message": "Quote restored"}
