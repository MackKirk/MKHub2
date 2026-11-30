import os
import uuid
from datetime import datetime
from types import SimpleNamespace
from typing import Optional

from urllib.parse import unquote, quote

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Form, File, UploadFile
from fastapi.responses import RedirectResponse, Response, StreamingResponse
from sqlalchemy.orm import Session
from slugify import slugify
import httpx

# Register HEIF opener early to support HEIC/HEIF files
try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except Exception:
    pass  # pillow-heif not available, continue without HEIC support

from ..config import settings
from ..db import get_db
from ..auth.security import (
    get_current_user,
    get_current_user_bearer_or_query_token,
    http_bearer,
    decode_token,
)
from fastapi.security import HTTPAuthorizationCredentials
from ..models.models import FileObject, User
from ..schemas.files import UploadRequest, UploadResponse, ConfirmRequest
from ..services.file_access_control import (
    assert_can_initiate_upload,
    assert_can_read_file_object,
    assert_can_read_storage_key,
    file_object_row_fields,
    infer_scope_from_storage_key,
    merge_confirm_scope,
)
from ..services.image_thumbnails import (
    cache_lookup,
    cache_store,
    clamp_thumb_width,
    render_thumbnail,
    thumbnail_slot,
    DISPLAY_THUMB_WIDTH,
)
from ..storage.blob_provider import BlobStorageProvider
from ..storage.local_provider import LocalStorageProvider
from ..storage.provider import StorageProvider


router = APIRouter(prefix="/files", tags=["files"])


def _upload_via_backend_local_dev_bypass(request: Request) -> bool:
    """Browser PUT to upload-via-backend cannot attach Bearer; allow only non-prod + localhost origin."""
    if (settings.environment or "").lower() in ("prod", "production"):
        return False
    return _is_local_origin(request.headers.get("origin"))


def _user_for_upload_via_backend(
    request: Request,
    db: Session = Depends(get_db),
    creds: Optional[HTTPAuthorizationCredentials] = Depends(http_bearer),
):
    if _upload_via_backend_local_dev_bypass(request):
        return None
    if creds is None:
        from fastapi import HTTPException, status

        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    import uuid as _uuid

    payload = decode_token(creds.credentials)
    user_id_raw = payload.get("sub")
    try:
        user_uuid = _uuid.UUID(str(user_id_raw))
    except Exception:
        from fastapi import HTTPException, status

        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid subject")
    u = db.query(User).filter(User.id == user_uuid).first()
    if u is None or not u.is_active:
        from fastapi import HTTPException, status

        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not active")
    return u


def get_storage() -> StorageProvider:
    """
    Get storage provider based on configuration.
    Uses LocalStorageProvider for local development when Azure Blob is not configured.
    Uses BlobStorageProvider in production (Render) when Azure Blob is configured.
    """
    # Check if Azure Blob Storage is configured
    if settings.azure_blob_connection and settings.azure_blob_container:
        return BlobStorageProvider()
    else:
        # Use local filesystem storage for development
        return LocalStorageProvider()


def get_storage_for_file(fo: FileObject) -> StorageProvider:
    """
    Get the appropriate storage provider for a specific file.
    This ensures that files stored in blob storage can be accessed even in local development
    if Azure credentials are available, and files stored locally can be accessed locally.
    """
    # If the file was stored with blob provider, try to use blob storage
    if fo.provider == "blob":
        # Check if Azure Blob Storage is configured (even in local dev)
        if settings.azure_blob_connection and settings.azure_blob_container:
            try:
                return BlobStorageProvider()
            except Exception:
                # If blob provider fails, fall back to local storage
                pass
    
    # For local files or if blob is not available, use local storage
    return LocalStorageProvider()


def canonical_key(
    project_code: Optional[str], slug: Optional[str], category: Optional[str], original_name: str
) -> str:
    today = datetime.utcnow().strftime("%Y-%m-%d")
    year = datetime.utcnow().strftime("%Y")
    safe_name = slugify(os.path.splitext(original_name)[0])
    ext = os.path.splitext(original_name)[1]
    proj = slugify(project_code or "misc")
    folder = slugify(category or "files")
    slug_part = f"-{slugify(slug)}" if slug else ""
    return f"/org/{year}/{proj}{slug_part}/{folder}/{today}_{safe_name}{ext}"


def unique_upload_key(base_key: str) -> str:
    """Make an upload key unique so repeated pasted images never overwrite earlier blobs."""
    root, ext = os.path.splitext(base_key)
    return f"{root}_{uuid.uuid4().hex[:12]}{ext}"


def _file_url_with_access_token(base_url: str, request: Request) -> str:
    """Append JWT for local-inline / img follow-up requests when client used Bearer."""
    t = (request.query_params.get("access_token") or "").strip()
    if not t:
        auth = request.headers.get("authorization") or ""
        if auth.lower().startswith("bearer "):
            t = auth[7:].strip()
    if not t:
        return base_url
    sep = "&" if "?" in base_url else "?"
    return f"{base_url}{sep}access_token={quote(t)}"


def _is_local_origin(origin: Optional[str]) -> bool:
    """True if the request is from a local dev origin (avoids CORS when PUTting to Azure)."""
    if not origin:
        return False
    o = (origin or "").strip().lower()
    return "localhost" in o or o.startswith("http://127.0.0.1") or o.startswith("https://127.0.0.1")


@router.post("/upload", response_model=UploadResponse)
def upload(
    req: UploadRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    storage: StorageProvider = Depends(get_storage),
):
    assert_can_initiate_upload(
        user,
        db,
        project_id=req.project_id,
        client_id=req.client_id,
        employee_id=req.employee_id,
        category_id=req.category_id,
    )
    # Use project_id OR client_id to partition blob paths so uploads from different
    # entities never overwrite when original_name is stable (e.g., 'client-logo.jpg').
    key = canonical_key(
        project_code=(req.project_id or req.client_id or "misc"),
        slug=None,
        category=req.category_id or "files",
        original_name=req.original_name,
    )
    origin = request.headers.get("origin")
    # When running locally with blob configured, return backend proxy URL so the browser
    # does not hit CORS when PUTting to Azure. File goes: browser -> our backend -> blob.
    if isinstance(storage, BlobStorageProvider) and _is_local_origin(origin):
        base = str(request.base_url).rstrip("/")
        url = f"{base}/files/upload-via-backend?key={quote(key)}"
        return UploadResponse(key=key, upload_url=url, expires_in=900)
    url = storage.generate_upload_url(key, req.content_type, expires_s=900)
    return UploadResponse(key=key, upload_url=url, expires_in=900)


@router.post("/upload-proxy")
async def upload_proxy(
    request: Request,
    file: UploadFile = File(...),
    original_name: str = Form(...),
    content_type: str = Form("application/octet-stream"),
    project_id: Optional[str] = Form(None),
    client_id: Optional[str] = Form(None),
    employee_id: Optional[str] = Form(None),
    category_id: str = Form("files"),
    pending_safety_sign_inspection_id: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    storage: StorageProvider = Depends(get_storage)
):
    from ..services.safety_sign_request_access import user_has_pending_safety_sign_request_for_inspection

    if (
        pending_safety_sign_inspection_id
        and project_id
        and user_has_pending_safety_sign_request_for_inspection(
            db, user, project_id, pending_safety_sign_inspection_id
        )
    ):
        pass
    else:
        assert_can_initiate_upload(
            user,
            db,
            project_id=project_id,
            client_id=client_id,
            employee_id=employee_id,
            category_id=category_id,
        )
    """
    Proxy endpoint for file uploads when direct Azure Blob upload fails due to CORS.
    This endpoint receives the file data and uploads it to Azure Blob Storage on behalf of the client.
    For HEIC files, it converts them to JPG before saving.
    """
    import logging
    logger = logging.getLogger(__name__)

    max_bytes = settings.upload_max_mb * 1024 * 1024
    content_length = request.headers.get("content-length")
    if content_length and int(content_length) > max_bytes:
        try:
            from ..services.system_log import write_system_log
            write_system_log(
                db,
                "warning",
                "upload",
                "File too large",
                request_id=getattr(request.state, "request_id", None),
                path=request.url.path,
                method=request.method,
                status_code=413,
                detail="file_too_large",
            )
        except Exception:
            pass
        raise HTTPException(
            status_code=413,
            detail=f"File too large. Maximum size is {settings.upload_max_mb} MB.",
        )

    # Read file content (in chunks to enforce size limit when Content-Length is missing)
    file_content = b""
    chunk_size = 1024 * 1024  # 1 MB
    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        file_content += chunk
        if len(file_content) > max_bytes:
            try:
                from ..services.system_log import write_system_log
                write_system_log(
                    db,
                    "warning",
                    "upload",
                    "File too large",
                    request_id=getattr(request.state, "request_id", None),
                    path=request.url.path,
                    method=request.method,
                    status_code=413,
                    detail="file_too_large",
                )
            except Exception:
                pass
            raise HTTPException(
                status_code=413,
                detail=f"File too large. Maximum size is {settings.upload_max_mb} MB.",
            )

    # Use provided original_name or filename from upload
    if not original_name or original_name == "upload":
        original_name = file.filename or "upload"
    
    # Check if this is a HEIC file that needs conversion
    is_heic = False
    if 'heic' in content_type.lower() or 'heif' in content_type.lower():
        is_heic = True
    if original_name.lower().endswith(('.heic', '.heif')):
        is_heic = True
    
    # If HEIC, convert to JPG first
    final_content = file_content
    final_content_type = content_type
    final_key = canonical_key(
        project_code=(project_id or client_id or "misc"),
        slug=None,
        category=category_id,
        original_name=original_name,
    )
    final_key = unique_upload_key(final_key)
    
    if is_heic:
        logger.info(f"Detected HEIC file in upload-proxy: {original_name}, converting to JPG")
        try:
            import io
            from PIL import Image as PILImage
            
            # Try to register pillow-heif
            pillow_heif_available = False
            try:
                from pillow_heif import register_heif_opener
                register_heif_opener()
                pillow_heif_available = True
                logger.info("pillow-heif opener registered successfully in upload-proxy")
            except Exception as heif_err:
                logger.warning(f"Could not register pillow-heif opener: {heif_err}")
            
            if pillow_heif_available:
                # Convert using pillow-heif
                try:
                    buf = io.BytesIO(file_content)
                    im = PILImage.open(buf)
                    if im.mode != "RGB":
                        im = im.convert("RGB")
                    out = io.BytesIO()
                    im.save(out, format="JPEG", quality=95)
                    final_content = out.getvalue()
                    final_content_type = "image/jpeg"
                    # Update key to use .jpg extension
                    if final_key.lower().endswith(('.heic', '.heif')):
                        final_key = final_key.rsplit('.', 1)[0] + '.jpg'
                    else:
                        final_key = final_key + '.jpg'
                    im.close()
                    logger.info(f"Successfully converted HEIC to JPG: {original_name}")
                except Exception as convert_err:
                    logger.error(f"Failed to convert HEIC using pillow-heif: {convert_err}")
                    # Try CLI fallback if available
                    try:
                        import tempfile
                        import subprocess
                        import platform
                        # Check if we're on Windows - heif-convert may not be available
                        if platform.system() == 'Windows':
                            raise Exception("heif-convert not available on Windows")
                        with tempfile.TemporaryDirectory() as td:
                            src_path = os.path.join(td, "in.heic")
                            dst_path = os.path.join(td, "out.jpg")
                            with open(src_path, "wb") as fsrc:
                                fsrc.write(file_content)
                            subprocess.run(["heif-convert", "-q", "95", src_path, dst_path], check=True, timeout=30)
                            with open(dst_path, "rb") as fdst:
                                final_content = fdst.read()
                        final_content_type = "image/jpeg"
                        if final_key.lower().endswith(('.heic', '.heif')):
                            final_key = final_key.rsplit('.', 1)[0] + '.jpg'
                        else:
                            final_key = final_key + '.jpg'
                        logger.info(f"Successfully converted HEIC to JPG using heif-convert: {original_name}")
                    except Exception as cli_err:
                        logger.error(f"HEIC conversion failed completely: {cli_err}. The file will be saved as HEIC and conversion will be attempted on access.")
                        raise HTTPException(status_code=400, detail=f"Cannot convert HEIC file. Please install pillow-heif: pip install pillow-heif. Error: {convert_err}")
            else:
                # Try CLI fallback if available (non-Windows)
                try:
                    import tempfile
                    import subprocess
                    import platform
                    if platform.system() == 'Windows':
                        raise Exception("heif-convert not available on Windows, pillow-heif required")
                    with tempfile.TemporaryDirectory() as td:
                        src_path = os.path.join(td, "in.heic")
                        dst_path = os.path.join(td, "out.jpg")
                        with open(src_path, "wb") as fsrc:
                            fsrc.write(file_content)
                        subprocess.run(["heif-convert", "-q", "95", src_path, dst_path], check=True, timeout=30)
                        with open(dst_path, "rb") as fdst:
                            final_content = fdst.read()
                    final_content_type = "image/jpeg"
                    if final_key.lower().endswith(('.heic', '.heif')):
                        final_key = final_key.rsplit('.', 1)[0] + '.jpg'
                    else:
                        final_key = final_key + '.jpg'
                    logger.info(f"Successfully converted HEIC to JPG using heif-convert: {original_name}")
                except Exception as cli_err:
                    logger.error(f"HEIC conversion failed: {cli_err}")
                    raise HTTPException(status_code=400, detail=f"Cannot convert HEIC file. Please install pillow-heif: pip install pillow-heif")
        except HTTPException:
            raise
        except Exception as conv_err:
            logger.error(f"HEIC conversion error: {conv_err}")
            raise HTTPException(status_code=400, detail=f"Cannot convert HEIC file. Please install pillow-heif: pip install pillow-heif. Error: {conv_err}")
    
    # Generate upload URL with final key and content type
    upload_url = storage.generate_upload_url(final_key, final_content_type, expires_s=900)
    
    # Upload to Azure Blob Storage via backend
    async with httpx.AsyncClient() as client:
        try:
            put_resp = await client.put(
                upload_url,
                content=final_content,
                headers={
                    "Content-Type": final_content_type,
                    "x-ms-blob-type": "BlockBlob"
                },
                timeout=60.0
            )
            put_resp.raise_for_status()
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Failed to upload to Azure: {str(e)}")
    
    # Confirm upload
    try:
        # Determine provider and container
        if isinstance(storage, LocalStorageProvider):
            provider = "local"
            container = "local"
        else:
            provider = "blob"
            container = settings.azure_blob_container or ""
        
        _fo_kw = file_object_row_fields(
            user,
            project_id=project_id,
            client_id=client_id,
            employee_id=employee_id,
        )
        fo = FileObject(
            provider=provider,
            container=container,
            key=final_key,
            size_bytes=len(final_content),
            checksum_sha256="na",
            content_type=final_content_type,
            **_fo_kw,
        )
        db.add(fo)
        db.commit()
        db.refresh(fo)
        return {"id": str(fo.id), "key": final_key}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to confirm upload: {str(e)}")


def _should_warm_document_display(content_type: Optional[str], category: Optional[str], key: str) -> bool:
    """Document photos only. Other uploads stay out of the display cache until someone views them."""
    cat = (category or "").lower()
    if not cat.startswith("document-creator"):
        return False
    ctype = (content_type or "").lower()
    if ctype.startswith("image/"):
        return True
    name = (key or "").lower()
    return name.endswith((".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif", ".bmp"))


def _warm_document_display_image(
    file_id: str, key: str, size_bytes: int, content_type: str, provider: str
) -> None:
    """Queue the on-screen copy. Two workers upload it to storage; this call returns immediately."""
    from ..services.document_display_image import enqueue_display_job

    enqueue_display_job(
        file_id=file_id,
        source_key=key,
        size_bytes=int(size_bytes or 0),
        content_type=content_type or "",
        provider=provider or "",
    )


def _schedule_document_display_warm(
    background_tasks: BackgroundTasks,
    *,
    file_id: str,
    key: str,
    size_bytes: int,
    content_type: Optional[str],
    provider: str,
    category: Optional[str],
) -> None:
    if not _should_warm_document_display(content_type, category, key):
        return
    background_tasks.add_task(
        _warm_document_display_image,
        str(file_id),
        str(key or ""),
        int(size_bytes or 0),
        str(content_type or ""),
        str(provider or ""),
    )


@router.post("/confirm")
def confirm(
    req: ConfirmRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    storage: StorageProvider = Depends(get_storage),
    user: User = Depends(get_current_user),
):
    mp, mc, me, mcat = merge_confirm_scope(
        db,
        req.key,
        req.project_id,
        req.client_id,
        req.employee_id,
        req.category_id,
    )
    assert_can_initiate_upload(
        user,
        db,
        project_id=mp,
        client_id=mc,
        employee_id=me,
        category_id=mcat,
    )
    row_extras = file_object_row_fields(user, project_id=mp, client_id=mc, employee_id=me)
    # Check if this is a HEIC file that needs conversion
    is_heic = False
    content_type = req.content_type or ""
    original_key = req.key
    
    # Check by content type
    if 'heic' in content_type.lower() or 'heif' in content_type.lower():
        is_heic = True
    
    # Check by file extension (case-insensitive)
    if original_key.lower().endswith(('.heic', '.heif')):
        is_heic = True
    
    import logging
    logger = logging.getLogger(__name__)
    
    # If it's HEIC, convert to JPG before saving
    if is_heic:
        logger.info(f"Detected HEIC file: {original_key}, content_type: {content_type}")
        try:
            import io
            import httpx
            import time
            from PIL import Image as PILImage
            
            # Ensure pillow-heif is registered and working
            pillow_heif_available = False
            try:
                from pillow_heif import register_heif_opener
                register_heif_opener()
                logger.info("pillow-heif opener registered successfully")
                pillow_heif_available = True
                
                # Test if pillow-heif is actually working by checking if HEIC format is available
                try:
                    # Check if HEIC is in the list of supported formats
                    # registered_extensions() returns a dict mapping extensions to formats
                    registered_exts = PILImage.registered_extensions()
                    has_heic = any(fmt == 'HEIC' for fmt in registered_exts.values()) or '.heic' in registered_exts or '.heif' in registered_exts
                    if not has_heic:
                        logger.warning("HEIC format may not be fully supported - libheif may be missing")
                        pillow_heif_available = False
                except Exception as test_err:
                    logger.warning(f"Could not verify HEIC support: {test_err}")
                    pillow_heif_available = False
            except ImportError as import_err:
                logger.warning(f"pillow-heif module not found. HEIC conversion will be skipped. Install with: pip install pillow-heif. Error: {import_err}")
                pillow_heif_available = False
            except Exception as heif_err:
                logger.warning(f"Failed to register pillow-heif opener: {heif_err}. HEIC conversion will be skipped. Make sure libheif is installed (apt-get install libheif-dev libde265-dev x265). Error: {heif_err}")
                pillow_heif_available = False
            
            # If pillow-heif is not available, try CLI fallback (heif-convert); otherwise save HEIC as-is
            if not pillow_heif_available:
                logger.info(f"pillow-heif not available for {original_key}. Attempting heif-convert CLI fallback.")
                try:
                    import tempfile
                    import subprocess
                    # Small delay to ensure Azure blob is available
                    time.sleep(0.5)
                    download_url = storage.get_download_url(original_key, expires_s=300)
                    if not download_url:
                        raise ValueError("Could not get download URL for HEIC file")
                    with httpx.stream("GET", download_url, timeout=30.0) as r:
                        r.raise_for_status()
                        file_content = b""
                        for chunk in r.iter_bytes():
                            file_content += chunk
                    if len(file_content) == 0:
                        raise ValueError("Downloaded HEIC file is empty")
                    with tempfile.TemporaryDirectory() as td:
                        src_path = os.path.join(td, "in.heic")
                        dst_path = os.path.join(td, "out.jpg")
                        with open(src_path, "wb") as fsrc:
                            fsrc.write(file_content)
                        # heif-convert outputs JPEG
                        subprocess.run(["heif-convert", "-q", "95", src_path, dst_path], check=True, timeout=30)
                        with open(dst_path, "rb") as fdst:
                            jpg_content = fdst.read()
                    # Upload the converted JPG file
                    jpg_key = original_key.rsplit('.', 1)[0] + '.jpg'
                    if jpg_key == original_key:
                        jpg_key = original_key + '.jpg'
                    if original_key.lower().endswith('.heic'):
                        jpg_key = original_key[:-5] + '.jpg'
                    elif original_key.lower().endswith('.heif'):
                        jpg_key = original_key[:-5] + '.jpg'
                    else:
                        jpg_key = original_key.rsplit('.', 1)[0] + '.jpg'
                    upload_url = storage.generate_upload_url(jpg_key, "image/jpeg", expires_s=900)
                    put_resp = httpx.put(
                        upload_url,
                        content=jpg_content,
                        headers={"Content-Type": "image/jpeg", "x-ms-blob-type": "BlockBlob"},
                        timeout=30.0
                    )
                    put_resp.raise_for_status()
                    # Determine provider and container based on storage type
                    if isinstance(storage, LocalStorageProvider):
                        provider = "local"
                        container = "local"
                    else:
                        provider = "blob"
                        container = settings.azure_blob_container or ""
                    
                    fo = FileObject(
                        provider=provider,
                        container=container,
                        key=jpg_key,
                        size_bytes=len(jpg_content),
                        checksum_sha256=req.checksum_sha256,
                        content_type="image/jpeg",
                        **row_extras,
                    )
                    db.add(fo)
                    db.commit()
                    _schedule_document_display_warm(
                        background_tasks,
                        file_id=str(fo.id),
                        key=jpg_key,
                        size_bytes=len(jpg_content),
                        content_type="image/jpeg",
                        provider=provider,
                        category=mcat,
                    )
                    return {"id": str(fo.id)}
                except Exception as cli_err:
                    logger.warning(f"heif-convert fallback failed for {original_key}: {cli_err}. Saving HEIC as-is.", exc_info=True)
                    # Fall through to save the original HEIC file
            
            # Small delay to ensure Azure blob is available
            time.sleep(0.5)
            
            # Download the HEIC file from storage
            download_url = storage.get_download_url(original_key, expires_s=300)
            if not download_url:
                raise ValueError("Could not get download URL for HEIC file")
            
            logger.info(f"Downloading HEIC from Azure: {download_url[:100]}...")
            
            # Download and convert
            with httpx.stream("GET", download_url, timeout=30.0) as r:
                r.raise_for_status()
                file_content = b""
                for chunk in r.iter_bytes():
                    file_content += chunk
            
            logger.info(f"Downloaded {len(file_content)} bytes")
            
            if len(file_content) == 0:
                raise ValueError("Downloaded HEIC file is empty")
            
            # Convert HEIC to JPG
            buf = io.BytesIO(file_content)
            buf.seek(0)
            logger.info("Opening HEIC image with PIL...")
            
            try:
                im = PILImage.open(buf)
                logger.info(f"Opened image: {im.format}, size: {im.size}, mode: {im.mode}")
            except Exception as open_err:
                logger.error(f"Failed to open HEIC with PIL: {open_err}", exc_info=True)
                error_msg = f"Cannot open HEIC file. The pillow-heif library is registered but may not be working correctly. This usually means libheif is not installed on the system. Please install libheif-dev, libde265-dev, and x265. Error: {open_err}"
                raise ValueError(error_msg)
            
            try:
                # Convert to RGB (required for JPG)
                if im.mode != "RGB":
                    im = im.convert("RGB")
                
                # Save as JPG
                jpg_buf = io.BytesIO()
                im.save(jpg_buf, format="JPEG", quality=95, optimize=True)
                jpg_buf.seek(0)
                jpg_content = jpg_buf.read()
                
                logger.info(f"Converted to JPG: {len(jpg_content)} bytes")
            finally:
                im.close()
            
            # Upload the converted JPG file
            jpg_key = original_key.rsplit('.', 1)[0] + '.jpg'
            if jpg_key == original_key:
                jpg_key = original_key + '.jpg'
            
            # Handle case-insensitive extension replacement
            if original_key.lower().endswith('.heic'):
                jpg_key = original_key[:-5] + '.jpg'
            elif original_key.lower().endswith('.heif'):
                jpg_key = original_key[:-5] + '.jpg'
            else:
                jpg_key = original_key.rsplit('.', 1)[0] + '.jpg'
            
            logger.info(f"Uploading converted JPG to Azure: {jpg_key}")
            
            # Generate upload URL for JPG
            upload_url = storage.generate_upload_url(jpg_key, "image/jpeg", expires_s=900)
            
            # Upload JPG
            put_resp = httpx.put(
                upload_url,
                content=jpg_content,
                headers={"Content-Type": "image/jpeg", "x-ms-blob-type": "BlockBlob"},
                timeout=30.0
            )
            put_resp.raise_for_status()
            
            logger.info(f"Successfully converted and uploaded JPG: {jpg_key}")
            
            # Create FileObject with JPG instead of HEIC
            # Determine provider and container based on storage type
            if isinstance(storage, LocalStorageProvider):
                provider = "local"
                container = "local"
            else:
                provider = "blob"
                container = settings.azure_blob_container or ""
            
            fo = FileObject(
                provider=provider,
                container=container,
                key=jpg_key,
                size_bytes=len(jpg_content),
                checksum_sha256=req.checksum_sha256,  # Keep original checksum
                content_type="image/jpeg",  # Changed to JPEG
                **row_extras,
            )
            db.add(fo)
            db.commit()
            _schedule_document_display_warm(
                background_tasks,
                file_id=str(fo.id),
                key=jpg_key,
                size_bytes=len(jpg_content),
                content_type="image/jpeg",
                provider=provider,
                category=mcat,
            )
            return {"id": str(fo.id)}
        except Exception as e:
            # If conversion fails, log warning but fall back to saving HEIC as-is
            # This allows uploads to succeed even if libheif is not yet installed
            logger.warning(f"Failed to convert HEIC to JPG for {original_key}: {str(e)}. Saving HEIC file as-is. Error: {str(e)}", exc_info=True)
            # Fall through to save the original HEIC file
    
    # Original code for non-HEIC files
    # Determine provider and container based on storage type
    if isinstance(storage, LocalStorageProvider):
        provider = "local"
        container = "local"
    else:
        provider = "blob"
        container = settings.azure_blob_container or ""
    
    fo = FileObject(
        provider=provider,
        container=container,
        key=req.key,
        size_bytes=req.size_bytes,
        checksum_sha256=req.checksum_sha256,
        content_type=req.content_type,
        **row_extras,
    )
    db.add(fo)
    db.commit()
    _schedule_document_display_warm(
        background_tasks,
        file_id=str(fo.id),
        key=req.key,
        size_bytes=int(req.size_bytes or 0),
        content_type=req.content_type,
        provider=provider,
        category=mcat,
    )
    return {"id": str(fo.id)}


@router.put("/upload-via-backend")
async def upload_via_backend(
    request: Request,
    key: str = "",
    db: Session = Depends(get_db),
    user: Optional[User] = Depends(_user_for_upload_via_backend),
    storage: StorageProvider = Depends(get_storage),
):
    """
    Proxy upload to storage (Azure Blob). Used when the client runs on localhost
    so that the browser does not hit CORS when PUTting to blob. Backend receives
    the file and uploads to blob; client then calls POST /files/confirm as usual.
    """
    if not key:
        raise HTTPException(status_code=400, detail="key is required")
    if not isinstance(storage, BlobStorageProvider):
        raise HTTPException(
            status_code=400,
            detail="upload-via-backend is only for blob storage; configure AZURE_BLOB_* locally",
        )
    key_decoded = unquote(key).lstrip("/").replace("..", "").replace("\\", "/")
    if not key_decoded:
        raise HTTPException(status_code=400, detail="Invalid key")
    sk = key_decoded if key_decoded.startswith("org/") else f"org/{key_decoded}"
    p, c, e, cat = infer_scope_from_storage_key(db, sk)
    if user is not None:
        assert_can_initiate_upload(
            user,
            db,
            project_id=p,
            client_id=c,
            employee_id=e,
            category_id=cat,
        )
    body = await request.body()
    try:
        import io
        storage.copy_in(io.BytesIO(body), key_decoded)
    except Exception as e:
        import logging
        logging.getLogger(__name__).exception("upload_via_backend failed")
        raise HTTPException(status_code=500, detail=str(e))
    return Response(status_code=200)


@router.get("/local/{file_path:path}")
def serve_local_file(
    file_path: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user_bearer_or_query_token),
):
    """Serve files from local storage for development."""
    from pathlib import Path
    from fastapi.responses import FileResponse
    
    # Security: prevent directory traversal
    clean_path = unquote(file_path).lstrip("/").replace("..", "").replace("\\", "/")
    assert_can_read_storage_key(user, db, clean_path)
    local_storage = LocalStorageProvider()
    file_path_obj = local_storage._get_path(clean_path)
    
    # Ensure the file is within the storage directory
    storage_base = local_storage.base_dir.resolve()
    file_resolved = file_path_obj.resolve()
    
    if not str(file_resolved).startswith(str(storage_base)):
        raise HTTPException(status_code=403, detail="Access denied")
    
    if not file_path_obj.exists():
        raise HTTPException(status_code=404, detail="File not found")
    
    # Determine content type
    content_type = "application/octet-stream"
    if file_path_obj.suffix:
        from mimetypes import guess_type
        guessed = guess_type(str(file_path_obj))
        if guessed[0]:
            content_type = guessed[0]
    
    return FileResponse(
        path=str(file_path_obj),
        media_type=content_type,
        filename=file_path_obj.name,
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.get("/local-inline/{file_path:path}")
def serve_local_file_inline(
    file_path: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user_bearer_or_query_token),
):
    """Serve local files inline for preview (no attachment filename)."""
    from fastapi.responses import FileResponse

    clean_path = unquote(file_path).lstrip("/").replace("..", "").replace("\\", "/")
    assert_can_read_storage_key(user, db, clean_path)
    local_storage = LocalStorageProvider()
    file_path_obj = local_storage._get_path(clean_path)

    storage_base = local_storage.base_dir.resolve()
    file_resolved = file_path_obj.resolve()

    if not str(file_resolved).startswith(str(storage_base)):
        raise HTTPException(status_code=403, detail="Access denied")

    if not file_path_obj.exists():
        raise HTTPException(status_code=404, detail="File not found")

    content_type = "application/octet-stream"
    if file_path_obj.suffix:
        from mimetypes import guess_type
        guessed = guess_type(str(file_path_obj))
        if guessed[0]:
            content_type = guessed[0]

    # Intentionally omit "filename" to avoid forced attachment download.
    return FileResponse(
        path=str(file_path_obj),
        media_type=content_type,
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.get("/{file_id:uuid}")
def serve_file_inline_by_id(
    file_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user_bearer_or_query_token),
):
    """
    Return raw file bytes for inline use (<img src="/files/{id}?access_token=…">, PDF iframes, etc.).
    Blob-backed files are proxied from storage with the correct Content-Type (unlike /download, which
    returns JSON with a SAS URL for API clients).
    """
    import logging
    from pathlib import Path
    from mimetypes import guess_type

    from fastapi.responses import FileResponse

    logger = logging.getLogger(__name__)

    fo: Optional[FileObject] = db.query(FileObject).filter(FileObject.id == file_id).first()
    if not fo:
        raise HTTPException(status_code=404, detail="File not found")
    assert_can_read_file_object(user, db, fo)

    storage = get_storage_for_file(fo)
    content_type = fo.content_type or "application/octet-stream"

    if isinstance(storage, LocalStorageProvider):
        file_path = storage._get_path(fo.key)
        if not file_path.exists():
            if fo.provider == "blob":
                logger.warning(
                    "Inline file %s (key: %s) missing locally; blob file needs Azure or sync",
                    file_id,
                    fo.key,
                )
            raise HTTPException(status_code=404, detail="File not found")
        ct = content_type
        if file_path.suffix:
            guessed = guess_type(str(file_path))
            if guessed[0]:
                ct = guessed[0]
        headers = {
            "Content-Disposition": "inline",
            "Accept-Ranges": "bytes",
            "X-Content-Type-Options": "nosniff",
        }
        if ct.startswith("video/"):
            headers["Cache-Control"] = "private, max-age=3600"
        return FileResponse(
            path=str(file_path),
            media_type=ct,
            headers=headers,
        )

    video = content_type.startswith("video/") or fo.key.lower().endswith(
        (".mp4", ".webm", ".mov", ".m4v")
    )
    # The player buffers straight from storage. Proxying the whole clip made play wait
    # until the API had downloaded it first.
    if video:
        direct = storage.get_download_url(fo.key, expires_s=3600)
        if direct:
            return RedirectResponse(direct, status_code=307)

    url = storage.get_download_url(fo.key, expires_s=300)
    if not url:
        raise HTTPException(status_code=404, detail="File not available in blob storage")
    upstream_headers = {}
    range_header = request.headers.get("range")
    if range_header:
        upstream_headers["Range"] = range_header
    client = httpx.Client(timeout=httpx.Timeout(120.0, connect=10.0))
    try:
        upstream = client.send(client.build_request("GET", url, headers=upstream_headers), stream=True)
    except httpx.HTTPError as e:
        client.close()
        logger.warning("Inline fetch failed for file %s: %s", file_id, e)
        raise HTTPException(status_code=502, detail="Could not read file from storage") from e
    if upstream.status_code not in (200, 206):
        upstream.close()
        client.close()
        logger.warning("Inline fetch failed for file %s: HTTP %s", file_id, upstream.status_code)
        raise HTTPException(status_code=502, detail="Could not read file from storage")

    headers = {
        "Content-Disposition": "inline",
        "Accept-Ranges": "bytes",
        "X-Content-Type-Options": "nosniff",
    }
    content_range = upstream.headers.get("content-range")
    if content_range:
        headers["Content-Range"] = content_range
    content_length = upstream.headers.get("content-length")
    if content_length:
        headers["Content-Length"] = content_length

    def chunks():
        try:
            for chunk in upstream.iter_bytes(chunk_size=64 * 1024):
                yield chunk
        finally:
            upstream.close()
            client.close()

    return StreamingResponse(
        chunks(),
        status_code=upstream.status_code,
        media_type=content_type,
        headers=headers,
    )


@router.get("/{file_id}/download")
def download(
    file_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user_bearer_or_query_token),
):
    import logging
    from pathlib import Path
    logger = logging.getLogger(__name__)

    fo: Optional[FileObject] = db.query(FileObject).filter(FileObject.id == file_id).first()
    if not fo:
        raise HTTPException(status_code=404, detail="File not found")
    assert_can_read_file_object(user, db, fo)

    # Get the appropriate storage provider for this specific file
    storage = get_storage_for_file(fo)

    # Use storage key basename for download filename to avoid extra DB query in this hot path (reduces pool pressure)
    download_filename = Path(fo.key).name
    
    # If using local storage, serve directly
    if isinstance(storage, LocalStorageProvider):
        from fastapi.responses import FileResponse
        
        file_path = storage._get_path(fo.key)
        if not file_path.exists():
            # File not found locally
            # If this file was stored in blob storage, it won't be available locally
            # unless Azure credentials are configured in local environment
            if fo.provider == "blob":
                logger.warning(
                    f"File {file_id} (key: {fo.key}) not found locally. "
                    f"This file was stored in blob storage. "
                    f"To access it locally, configure AZURE_BLOB_CONNECTION and AZURE_BLOB_CONTAINER environment variables."
                )
            raise HTTPException(status_code=404, detail="File not found")
        
        # Determine content type
        content_type = fo.content_type or "application/octet-stream"
        if file_path.suffix:
            from mimetypes import guess_type
            guessed = guess_type(str(file_path))
            if guessed[0]:
                content_type = guessed[0]
        
        return FileResponse(
            path=str(file_path),
            media_type=content_type,
            filename=download_filename,
            headers={"X-Content-Type-Options": "nosniff"},
        )
    
    # For blob storage, return download URL
    url = storage.get_download_url(fo.key, expires_s=300)
    if not url:
        raise HTTPException(status_code=404, detail="File not available in blob storage")
    return {"download_url": url, "expires_in": 300}


@router.get("/{file_id}/preview")
def preview(
    request: Request,
    file_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user_bearer_or_query_token),
):
    """Return an inline-friendly preview URL for browser viewers."""
    fo: Optional[FileObject] = db.query(FileObject).filter(FileObject.id == file_id).first()
    if not fo:
        raise HTTPException(status_code=404, detail="File not found")
    assert_can_read_file_object(user, db, fo)

    storage = get_storage_for_file(fo)

    if isinstance(storage, LocalStorageProvider):
        key = quote(fo.key.lstrip("/"))
        base = (settings.public_base_url or "").rstrip("/")
        u = f"{base}/files/local-inline/{key}"
        return {"preview_url": _file_url_with_access_token(u, request), "expires_in": 300}

    # Blob storage: generate SAS URL with inline content disposition.
    try:
        from datetime import timedelta
        from azure.storage.blob import generate_blob_sas, BlobSasPermissions
        expiry = datetime.utcnow() + timedelta(seconds=300)
        service = storage._service
        container = storage._container
        blob_name = fo.key.lstrip("/")
        sas = generate_blob_sas(
            account_name=service.account_name,
            container_name=container,
            blob_name=blob_name,
            account_key=service.credential.account_key,
            permission=BlobSasPermissions(read=True),
            expiry=expiry,
            content_disposition="inline",
            content_type=(fo.content_type or None),
        )
        blob_url = service.get_blob_client(container, blob_name).url
        return {"preview_url": f"{blob_url}?{sas}", "expires_in": 300}
    except Exception:
        # Fallback to regular signed URL when inline override isn't available.
        url = storage.get_download_url(fo.key, expires_s=300)
        if not url:
            raise HTTPException(status_code=404, detail="File not available in blob storage")
        return {"preview_url": url, "expires_in": 300}


def _read_storage_bytes_for_thumbnail(storage, fo, file_id: str, logger) -> bytes:
    """Load original file bytes without quadratic concatenation."""
    if isinstance(storage, LocalStorageProvider):
        file_path = storage._get_path(fo.key)
        if not file_path.exists():
            if fo.provider == "blob":
                logger.warning(
                    f"File {file_id} (key: {fo.key}) not found locally. "
                    f"This file was stored in blob storage. "
                    f"To access it locally, configure AZURE_BLOB_CONNECTION and AZURE_BLOB_CONTAINER environment variables."
                )
            raise HTTPException(status_code=404, detail="File not found")
        return file_path.read_bytes()

    url = storage.get_download_url(fo.key, expires_s=300)
    if not url:
        raise HTTPException(status_code=404, detail="File not available in blob storage")
    max_bytes = int(settings.upload_max_mb) * 1024 * 1024
    with httpx.stream("GET", url, timeout=30.0) as r:
        if r.status_code == 404:
            logger.warning(
                "Thumbnail: blob missing (404) for file %s (key: %s)",
                file_id,
                fo.key,
            )
            raise HTTPException(status_code=404, detail="File not found in storage")
        if 400 <= r.status_code < 500:
            logger.warning(
                "Thumbnail: upstream HTTP %s for file %s (key: %s)",
                r.status_code,
                file_id,
                fo.key,
            )
            raise HTTPException(status_code=404, detail="File not available in storage")
        r.raise_for_status()
        buf = bytearray()
        for chunk in r.iter_bytes(65536):
            buf.extend(chunk)
            if len(buf) > max_bytes:
                raise HTTPException(status_code=413, detail="File too large to thumbnail")
        return bytes(buf)


@router.get("/{file_id}/thumbnail")
def thumbnail(
    file_id: str,
    w: int = 200,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user_bearer_or_query_token),
):
    import logging

    logger = logging.getLogger(__name__)
    
    fo: Optional[FileObject] = db.query(FileObject).filter(FileObject.id == file_id).first()
    if not fo:
        raise HTTPException(status_code=404, detail="File not found")
    assert_can_read_file_object(user, db, fo)

    target_w = clamp_thumb_width(w)
    size_bytes = fo.size_bytes
    cached = cache_lookup(file_id, target_w, size_bytes)
    if cached is not None:
        return Response(
            content=cached.content,
            media_type=cached.media_type,
            headers={"Cache-Control": "private, max-age=86400"},
        )

    # Copy what rendering needs, then return the DB connection before the download and Pillow work.
    # A document with many photos must not hold a pool connection for each one.
    storage = get_storage_for_file(fo)
    thumb_file = SimpleNamespace(
        key=fo.key,
        provider=fo.provider,
        content_type=fo.content_type,
    )
    db.close()
    try:
        if target_w == DISPLAY_THUMB_WIDTH:
            from ..services.document_display_image import ensure_display_copy

            result = ensure_display_copy(
                storage,
                file_id=file_id,
                source_key=str(thumb_file.key or ""),
                size_bytes=int(size_bytes or 0),
                content_type=str(thumb_file.content_type or ""),
            )
            return Response(
                content=result.content,
                media_type=result.media_type,
                headers={"Cache-Control": "private, max-age=86400"},
            )
        with thumbnail_slot():
            cached = cache_lookup(file_id, target_w, size_bytes)
            if cached is not None:
                return Response(
                    content=cached.content,
                    media_type=cached.media_type,
                    headers={"Cache-Control": "private, max-age=86400"},
                )
            file_content = _read_storage_bytes_for_thumbnail(storage, thumb_file, file_id, logger)
            result = render_thumbnail(
                file_content,
                target_w,
                original_name=str(thumb_file.key or ""),
                content_type=str(thumb_file.content_type or ""),
            )
        cache_store(file_id, target_w, size_bytes, result)
        return Response(
            content=result.content,
            media_type=result.media_type,
            headers={"Cache-Control": "private, max-age=86400"},
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            f"Thumbnail generation failed for file {file_id} (key: {thumb_file.key or 'unknown'}, "
            f"content_type: {thumb_file.content_type or 'unknown'}): {str(e)}",
            exc_info=True,
        )
        raise HTTPException(status_code=500, detail=f"Failed to generate thumbnail: {str(e)}")

