"""
Authorization helpers for file upload and download (see app/routes/files.py).
"""
from __future__ import annotations

import uuid
from typing import Any, Optional, Set, Tuple

from fastapi import HTTPException
from sqlalchemy import cast, func, String, or_
from sqlalchemy.orm import Session

from ..auth.security import (
    User,
    _forbidden,
    _has_any_project_line_read_permission,
    _has_permission,
    _has_project_feature_permission,
    _user_is_admin,
    can_read_metals_client_for_quotes,
    expand_project_permission_aliases,
    has_project_files_category_permission,
    has_customer_tab_permission,
    has_metals_customer_list_permission,
    has_metals_customer_tab_permission,
    can_access_business_line,
    can_write_business_line,
    user_has_any_project_documents_permission,
)
from ..models.models import (
    FileObject,
    Project,
    Client,
    ClientFile,
    ClientDocument,
    DocumentTemplate,
    EmployeeDocument,
    EmployeeProfile,
    UserDocument,
    WorkOrderFile,
    Proposal,
    PrintShopRequest,
    PrintShopRequestFile,
    PrintShopSupplyOrderFile,
    CommunityPost,
    PropertyFile,
    Property,
    MetalsClient,
    MetalsClientFile,
    MetalsClientIdMap,
    MetalsWebsiteSubmissionFile,
    MetalsCatalogProduct,
    MetalsProductMedia,
    MetalsColour,
)
from ..services.permissions import is_admin
from ..services.safety_sign_request_access import user_has_any_sign_request_on_project

# Upload categories / path segments from ProposalForm & ImagePicker (see frontend ProposalForm.tsx).
_PROPOSAL_TAB_CLIENT_FILE_MARKERS = (
    "proposal-cover-derived",
    "proposal-page2-derived",
    "proposal-section-derived",
    "proposal-upload",
    "opportunity-cover-derived",
    "opportunity-cover",
    "client-logo-derived",
    "project-cover-derived",
    "project-cover",
    "site-cover-derived",
    "cover",
    "hero-cover",
    "image-picker-temp",
    "document-creator",
)


def _category_is_proposal_tab_client_asset(category: Optional[str]) -> bool:
    c = (category or "").lower().strip()
    if not c:
        return False
    if c in _PROPOSAL_TAB_CLIENT_FILE_MARKERS:
        return True
    if c.startswith("contact-photo-"):
        return True
    return False


def _storage_key_suggests_proposal_tab_client_asset(key: Optional[str]) -> bool:
    if not key:
        return False
    k = key.replace("\\", "/").lower().strip()
    return any(f"/{m}/" in k for m in _PROPOSAL_TAB_CLIENT_FILE_MARKERS) or "/contact-photo-" in k


def _storage_key_is_proposal_builder_upload(key: Optional[str]) -> bool:
    """True for blob keys produced by proposal cover / page2 / sections / image picker uploads."""
    return _storage_key_suggests_proposal_tab_client_asset(key)


def can_access_project_for_proposal_assets(user: User, proj: Project) -> bool:
    """
    Normal business-line rules OR business:projects:proposal:read alone.

    Services roles often grant proposal:read without business:rm:projects:read /
    business:construction:projects:read; can_access_business_line would block thumbnails otherwise.
    """
    if can_access_business_line(user, getattr(proj, "business_line", None)):
        return True
    return _has_permission(user, "business:projects:proposal:read")


def _user_can_access_any_project_for_client(user: User, db: Session, client_id: uuid.UUID) -> bool:
    projs = (
        db.query(Project)
        .filter(Project.client_id == client_id, Project.deleted_at.is_(None))
        .all()
    )
    for proj in projs:
        if can_access_project_for_proposal_assets(user, proj):
            return True
    return False


def _parse_uuid(s: Optional[str]) -> Optional[uuid.UUID]:
    if not s or not str(s).strip():
        return None
    try:
        return uuid.UUID(str(s).strip())
    except ValueError:
        return None


def infer_scope_from_storage_key(
    db: Session, key: str
) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str]]:
    """
    Parse /org/{year}/{segment}/... keys from canonical_key().
    Returns (project_id, client_id, employee_id, category_id) as optional strings.
    category_id is the path folder slug (e.g. client-docs, company-files).
    """
    parts = key.strip().replace("\\", "/").strip("/").split("/")
    if len(parts) < 3 or parts[0] != "org":
        return None, None, None, None
    seg = parts[2]
    cat_slug = parts[3] if len(parts) > 3 else None
    category_hint = (cat_slug or "files").strip() or "files"

    if seg == "misc":
        return None, None, None, category_hint

    uid = _parse_uuid(seg)
    if uid:
        proj = db.query(Project).filter(Project.id == uid, Project.deleted_at.is_(None)).first()
        if proj:
            return str(proj.id), None, None, category_hint
        cl = db.query(Client).filter(Client.id == uid).first()
        if cl:
            return None, str(cl.id), None, category_hint

    proj = (
        db.query(Project)
        .filter(Project.deleted_at.is_(None), func.lower(Project.code) == seg.lower())
        .first()
    )
    if proj:
        return str(proj.id), None, None, category_hint

    return None, None, None, category_hint


def merge_confirm_scope(
    db: Session,
    key: str,
    project_id: Optional[str],
    client_id: Optional[str],
    employee_id: Optional[str],
    category_id: Optional[str],
) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str]]:
    """Explicit confirm body fields override inference from storage key."""
    ip, ic, ie, ikat = infer_scope_from_storage_key(db, key)
    return (
        project_id or ip,
        client_id or ic,
        employee_id or ie,
        category_id or ikat,
    )


def _user_can_read_metals_client_files(user: User) -> bool:
    # List/hero logos use /files thumbnails; Files tab and Quotations also need reads.
    return (
        has_metals_customer_tab_permission(user, "files", "read")
        or has_metals_customer_list_permission(user)
        or can_read_metals_client_for_quotes(user)
    )


def _user_can_write_metals_client_files(user: User) -> bool:
    return has_metals_customer_tab_permission(user, "files", "write")


def _metals_user_may_read_client_scoped_file(
    user: User, db: Session, fo: FileObject, cid: uuid.UUID
) -> bool:
    """
    Migrated Metals CRM reuses Hub FileObjects (client_id often still a Hub clients.id).
    Allow Metals / Quotations readers when the FO is tied to Metals via map, attachment, or quote JSON.
    """
    if not _user_can_read_metals_client_files(user):
        return False

    if (
        db.query(MetalsClient.id)
        .filter(MetalsClient.id == cid, MetalsClient.deleted_at.is_(None))
        .first()
    ):
        return True

    if (
        db.query(MetalsClientFile.id)
        .filter(
            MetalsClientFile.file_object_id == fo.id,
            MetalsClientFile.deleted_at.is_(None),
        )
        .first()
    ):
        return True

    if db.query(MetalsClientIdMap.hub_client_id).filter(MetalsClientIdMap.hub_client_id == cid).first():
        return True

    # Quotations UI loads customer logos / covers by FO id (often still stamped with Hub client_id)
    return can_read_metals_client_for_quotes(user)


def assert_can_initiate_upload(
    user: User,
    db: Session,
    *,
    project_id: Optional[str],
    client_id: Optional[str],
    employee_id: Optional[str],
    category_id: Optional[str],
) -> None:
    """Raise 403 if user may not upload under the given scope."""
    pid = _parse_uuid(project_id)
    cid = _parse_uuid(client_id)
    eid = _parse_uuid(employee_id)

    if pid:
        proj = db.query(Project).filter(Project.id == pid, Project.deleted_at.is_(None)).first()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")
        if not can_write_business_line(user, getattr(proj, "business_line", None)):
            raise _forbidden("cannot write files for this project business line")
        cat_norm = (category_id or "").strip().lower()
        if cat_norm.startswith("document-creator"):
            if not _has_project_feature_permission(
                user, getattr(proj, "business_line", None), "documents", "write"
            ):
                raise _forbidden("missing project documents:write")
            return
        if not has_project_files_category_permission(
            user, category_id, action="write", project=proj
        ):
            raise _forbidden(f"missing project files:write for category ({category_id or 'uncategorized'})")
        return

    if cid:
        cl = db.query(Client).filter(Client.id == cid).first()
        if cl:
            if has_customer_tab_permission(user, "files", "write"):
                return
            # Customer Notes / History attachments
            cat_norm = (category_id or "").strip().lower()
            if cat_norm in ("client-note", "project-report") and has_customer_tab_permission(
                user, "notes", "write"
            ):
                return
            raise _forbidden("missing business:customers:files:write")
        mcl = (
            db.query(MetalsClient)
            .filter(MetalsClient.id == cid, MetalsClient.deleted_at.is_(None))
            .first()
        )
        if not mcl:
            raise HTTPException(status_code=404, detail="Client not found")
        if _user_can_write_metals_client_files(user):
            return
        cat_norm = (category_id or "").strip().lower()
        if cat_norm in ("client-note", "project-report") and has_metals_customer_tab_permission(
            user, "notes", "write"
        ):
            return
        # Quote cover / contact photos attached while editing quotations
        if can_read_metals_client_for_quotes(user) and _has_permission(user, "sales:quotations:write"):
            return
        raise _forbidden("missing metals:customers:files:write")

    if eid:
        ep = db.query(EmployeeProfile).filter(EmployeeProfile.id == eid).first()
        if not ep:
            ep = db.query(EmployeeProfile).filter(EmployeeProfile.user_id == eid).first()
        if not ep:
            raise HTTPException(status_code=404, detail="Employee not found")
        if not (
            _has_permission(user, "hr:users:write")
            or _has_permission(user, "users:write")
        ):
            raise _forbidden("missing hr:users:write / users:write")
        return

    cat = (category_id or "").strip().lower()
    if cat in ("community-attachment", "community-banner"):
        if _has_permission(user, "hr:community:write"):
            return
        raise _forbidden("missing hr:community:write")

    if cat == "tutorial-media":
        if _user_is_admin(user):
            return
        raise _forbidden("Admin role required to upload tutorial media")

    # Fleet misc uploads (no project/client/employee) — authorize by Fleet keys only
    # for these categories; if missing, fall through to the legacy misc allowlist
    # so other-area writers who already uploaded here keep working.
    if cat in ("work-order-files", "fleet-work-order-photos", "fleet-work-order"):
        if _has_permission(user, "fleet:work_orders:files:write"):
            return
    elif cat == "fleet-inspection":
        if (
            _has_permission(user, "fleet:inspections:execution:write")
            or _has_permission(user, "fleet:inspections:write")
        ):
            return
    elif cat == "fleet-compliance":
        if _has_permission(user, "fleet:vehicles:compliance:write"):
            return
    elif cat == "fleet-assignment-photos":
        if (
            _has_permission(user, "fleet:vehicles:general:write")
            or _has_permission(user, "fleet:equipment:general:write")
            or _has_permission(user, "fleet:vehicles:write")
            or _has_permission(user, "fleet:equipment:write")
        ):
            return

    # "misc" uploads (no project/client/employee)
    if not (
        _has_permission(user, "business:projects:files:write")
        or _has_permission(user, "business:customers:write")
        or _has_permission(user, "metals:customers:write")
        or _user_can_write_metals_client_files(user)
        or _has_permission(user, "users:write")
        or _has_permission(user, "hr:users:write")
        or _has_permission(user, "documents:write")
        or _has_permission(user, "training:admin:write")
        or _has_permission(user, "training:manage")
        or _has_permission(user, "settings:files_assets:write")
        or _has_permission(user, "sales:quotations:write")
    ):
        raise _forbidden("missing upload permission for misc scope")


def assert_can_read_storage_key(user: User, db: Session, storage_key: str) -> None:
    """Authorize GET /files/local/* using the same rules as FileObject reads (no DB row)."""
    norm = storage_key.strip().replace("\\", "/").lstrip("/")
    if norm:
        for candidate in (norm, f"/{norm}"):
            fo = db.query(FileObject).filter(FileObject.key == candidate).first()
            if fo and (_is_employee_profile_photo_file(db, fo) or _is_community_post_media_file(db, fo)):
                return
    fo_by_key = _find_file_object_by_storage_key(db, storage_key)
    if fo_by_key:
        assert_can_read_file_object(user, db, fo_by_key)
        return
    if "/metals-website/" in f"/{norm.lower()}":
        if _has_permission(user, "metals:website:read") or _has_permission(user, "metals:website:write"):
            return
        raise _forbidden("missing metals:website:read for metals website attachment")
    if "/metals-catalog/" in f"/{norm.lower()}":
        if (
            _has_permission(user, "metals:catalog:read")
            or _has_permission(user, "metals:catalog:write")
            or _has_permission(user, "metals:catalog:settings:write")
        ):
            return
        raise _forbidden("missing metals:catalog:read for metals catalog file")
    p, c, e, cat = infer_scope_from_storage_key(db, storage_key)
    if p:
        try:
            puid = uuid.UUID(str(p))
        except ValueError:
            raise _forbidden("invalid project id in storage key")
        proj = db.query(Project).filter(Project.id == puid, Project.deleted_at.is_(None)).first()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")
        line_ok = can_access_business_line(user, getattr(proj, "business_line", None))
        cat_ok = has_project_files_category_permission(user, cat, action="read", project=proj)
        if line_ok and cat_ok:
            return
        if user_has_any_sign_request_on_project(db, user, str(proj.id)):
            return
        raise _forbidden("cannot read project file from storage key")
    if c:
        if has_customer_tab_permission(user, "files", "read"):
            return
        if _user_can_read_metals_client_files(user):
            return
        raise _forbidden("missing customers:files:read")
    if e:
        if not (
            _has_permission(user, "hr:users:read")
            or _has_permission(user, "users:read")
        ):
            raise _forbidden("missing hr:users:read / users:read")
        return
    if not (
        _has_permission(user, "business:projects:files:read")
        or _has_permission(user, "business:projects:files:write")
        or _has_permission(user, "business:customers:read")
        or _has_permission(user, "metals:customers:read")
        or can_read_metals_client_for_quotes(user)
        or _has_permission(user, "users:read")
        or _has_permission(user, "hr:users:read")
        or _has_permission(user, "documents:read")
    ):
        raise _forbidden("missing file read permission for inferred scope")


def _resolve_file_scope_from_references(
    db: Session, fo: FileObject
) -> Tuple[Optional[uuid.UUID], Optional[uuid.UUID], Optional[uuid.UUID]]:
    """Best-effort: infer project/client/employee from FKs on FileObject or ClientFile/MetalsClientFile."""
    if fo.project_id or fo.client_id or fo.employee_id:
        return fo.project_id, fo.client_id, fo.employee_id

    cf = (
        db.query(ClientFile)
        .filter(ClientFile.file_object_id == fo.id, ClientFile.deleted_at.is_(None))
        .first()
    )
    if cf and cf.client_id:
        return None, cf.client_id, None

    mcf = (
        db.query(MetalsClientFile)
        .filter(MetalsClientFile.file_object_id == fo.id, MetalsClientFile.deleted_at.is_(None))
        .first()
    )
    if mcf and mcf.client_id:
        return None, mcf.client_id, None

    return None, None, None


def _find_file_object_by_storage_key(db: Session, storage_key: str) -> Optional[FileObject]:
    """Resolve FileObject row from blob/local storage path (preview uses local-inline paths)."""
    norm = storage_key.strip().replace("\\", "/").lstrip("/")
    if not norm:
        return None
    candidates: list[str] = []
    for key in (norm, f"/{norm}", norm if norm.startswith("org/") else f"org/{norm}"):
        if key not in candidates:
            candidates.append(key)
        slash_key = key if key.startswith("/") else f"/{key}"
        if slash_key not in candidates:
            candidates.append(slash_key)
    for key in candidates:
        fo = db.query(FileObject).filter(FileObject.key == key).first()
        if fo:
            return fo
    return None


def _client_file_category_for_file_object(
    db: Session,
    fo: FileObject,
    *,
    project_id: Optional[uuid.UUID] = None,
    client_id: Optional[uuid.UUID] = None,
) -> Optional[str]:
    """
    Project/customer files store the permission category on ClientFile.category (slug),
    not on FileObject.category_id (legacy UUID column).
    """
    q = db.query(ClientFile).filter(
        ClientFile.file_object_id == fo.id,
        ClientFile.deleted_at.is_(None),
    )
    if client_id:
        q = q.filter(ClientFile.client_id == client_id)
    elif project_id:
        proj = (
            db.query(Project)
            .filter(Project.id == project_id, Project.deleted_at.is_(None))
            .first()
        )
        if proj and proj.client_id:
            q = q.filter(ClientFile.client_id == proj.client_id)
    row = q.order_by(ClientFile.uploaded_at.desc()).first()
    return (row.category or None) if row else None


def _is_employee_profile_photo_file(db: Session, fo: FileObject) -> bool:
    """Avatar shown app-wide; /employees is visible to any logged-in user, so reads must not require HR."""
    return (
        db.query(EmployeeProfile.id)
        .filter(EmployeeProfile.profile_photo_file_id == fo.id)
        .first()
        is not None
    )


def _is_community_post_media_file(db: Session, fo: FileObject) -> bool:
    """Banner and attachments on community posts; feed readers load these via <img>/download."""
    fid = str(fo.id)
    return (
        db.query(CommunityPost.id)
        .filter(
            or_(
                CommunityPost.photo_file_id == fo.id,
                CommunityPost.document_file_id == fo.id,
                cast(CommunityPost.attachment_files, String).like(f"%{fid}%"),
            )
        )
        .first()
        is not None
    )


def _is_own_employee_profile_document(db: Session, user: User, fo: FileObject) -> bool:
    """My Information docs tab — file linked to this user's employee_documents row."""
    return (
        db.query(EmployeeDocument.id)
        .filter(EmployeeDocument.user_id == user.id, EmployeeDocument.file_id == fo.id)
        .first()
        is not None
    )


def _collect_file_object_ids_from_proposal_data(data: Any, out: Set[uuid.UUID]) -> None:
    """Walk proposal JSON (cover, page2, section images, etc.) and collect file_object UUIDs."""
    if isinstance(data, dict):
        for k, v in data.items():
            if k in ("cover_file_object_id", "page2_file_object_id", "file_object_id") and v:
                try:
                    out.add(uuid.UUID(str(v)))
                except (ValueError, TypeError):
                    pass
            else:
                _collect_file_object_ids_from_proposal_data(v, out)
    elif isinstance(data, list):
        for item in data:
            _collect_file_object_ids_from_proposal_data(item, out)


def _is_file_object_referenced_in_project_proposals(
    db: Session, project_id: uuid.UUID, fo_id: uuid.UUID
) -> bool:
    rows = (
        db.query(Proposal)
        .filter(
            Proposal.project_id == project_id,
            Proposal.deleted_at.is_(None),
        )
        .all()
    )
    for r in rows:
        blob = r.data if isinstance(r.data, dict) else None
        found: Set[uuid.UUID] = set()
        _collect_file_object_ids_from_proposal_data(blob, found)
        if fo_id in found:
            return True
    return False


def _can_read_project_file_via_proposal_tab(
    user: User, db: Session, proj: Project, fo: FileObject
) -> bool:
    """
    Proposal tab uses business:projects:proposal:read; project Files use business:projects:files:read.
    Allow viewing images embedded in proposal flows — either listed in proposal JSON or stored under a
    known proposal-upload path (covers timing where JSON and FileObject rows differ).
    """
    if not can_access_project_for_proposal_assets(user, proj):
        return False
    if not _has_permission(user, "business:projects:proposal:read"):
        return False
    if _is_file_object_referenced_in_project_proposals(db, proj.id, fo.id):
        return True
    # Proposal uploads use org/{year}/{project_id OR client_id}/proposal-*/… — match either segment to this project.
    if _storage_key_is_proposal_builder_upload(getattr(fo, "key", None)):
        try:
            parts = str(fo.key or "").replace("\\", "/").strip("/").split("/")
            if len(parts) >= 3 and parts[0] == "org":
                uid = _parse_uuid(parts[2])
                if uid:
                    if str(proj.id) == str(uid):
                        return True
                    if getattr(proj, "client_id", None) and str(proj.client_id) == str(uid):
                        return True
        except Exception:
            pass
    return False


def _can_read_client_scoped_file_via_proposal(
    user: User, db: Session, fo: FileObject, client_id: uuid.UUID
) -> bool:
    """
    Proposal uploads often set client_id on FileObject (and ClientFile) without listing the UUID in
    proposal JSON (e.g. proposal-cover-derived). User may have business:projects:proposal:read but not
    business:customers:read — still allow thumbnails for known proposal/opportunity asset categories.
    """
    if not _has_permission(user, "business:projects:proposal:read"):
        return False
    rows = (
        db.query(Proposal)
        .filter(Proposal.client_id == client_id, Proposal.deleted_at.is_(None))
        .all()
    )
    for r in rows:
        pid = getattr(r, "project_id", None)
        if not pid:
            continue
        blob = r.data if isinstance(r.data, dict) else None
        found: Set[uuid.UUID] = set()
        _collect_file_object_ids_from_proposal_data(blob, found)
        if fo.id not in found:
            continue
        proj = (
            db.query(Project)
            .filter(Project.id == pid, Project.deleted_at.is_(None))
            .first()
        )
        if proj and can_access_project_for_proposal_assets(user, proj):
            return True

    cf = (
        db.query(ClientFile)
        .filter(
            ClientFile.file_object_id == fo.id,
            ClientFile.client_id == client_id,
            ClientFile.deleted_at.is_(None),
        )
        .first()
    )
    if cf:
        if _category_is_proposal_tab_client_asset(cf.category) or _storage_key_suggests_proposal_tab_client_asset(
            getattr(fo, "key", None)
        ):
            return _user_can_access_any_project_for_client(user, db, client_id)
    elif _storage_key_suggests_proposal_tab_client_asset(getattr(fo, "key", None)):
        return _user_can_access_any_project_for_client(user, db, client_id)

    return False


def _can_read_file_object_via_inferred_storage_scope(
    user: User, db: Session, fo: FileObject
) -> bool:
    """
    Legacy / buggy uploads can leave FileObject rows orphaned (no project_id/client_id/created_by),
    while the blob key still encodes the owning client/project. Use that path as a last scoped check.
    """
    key = getattr(fo, "key", None)
    if not key:
        return False

    p, c, e, cat = infer_scope_from_storage_key(db, key)
    pid = _parse_uuid(p)
    cid = _parse_uuid(c)
    eid = _parse_uuid(e)

    if pid:
        proj = db.query(Project).filter(Project.id == pid, Project.deleted_at.is_(None)).first()
        if not proj:
            return False
        effective_cat = _client_file_category_for_file_object(db, fo, project_id=pid) or cat
        if has_project_files_category_permission(user, effective_cat, action="read", project=proj):
            return True
        return _can_read_project_file_via_proposal_tab(user, db, proj, fo)

    if cid:
        if _has_permission(user, "business:customers:read"):
            return True
        if _user_can_read_metals_client_files(user):
            return True
        return _can_read_client_scoped_file_via_proposal(user, db, fo, cid)

    if eid:
        return bool(
            _has_permission(user, "hr:users:read")
            or _has_permission(user, "users:read")
        )

    return False


def _is_training_course_material_blob(fo: FileObject) -> bool:
    """
    LMS uploads (images/PDF for lessons) use canonical_key(..., 'misc', 'training-course-content', ...).
    Any authenticated user may read these so learners can view published course materials
    (UUID is still unguessable; scope is limited to this upload category).
    """
    key = (getattr(fo, "key", None) or "").replace("\\", "/").lower()
    return "/misc/training-course-content/" in key


def _is_tutorial_media_blob(fo: FileObject) -> bool:
    """Hub tutorial media slots use canonical_key(..., 'misc', 'tutorial-media', ...)."""
    key = (getattr(fo, "key", None) or "").replace("\\", "/").lower()
    return "/misc/tutorial-media/" in key


def _is_organization_logo_library_blob(fo: FileObject) -> bool:
    key = (getattr(fo, "key", None) or "").replace("\\", "/").lower()
    return "/misc/organization-logos/" in key


def _is_certificate_background_library_blob(fo: FileObject) -> bool:
    key = (getattr(fo, "key", None) or "").replace("\\", "/").lower()
    return "/misc/certificate-backgrounds/" in key


def _user_has_document_creator_api_read_permission(user: User) -> bool:
    """
    Same permission bundle as read-only document-creator API routes
    (e.g. list templates, list documents) — see app/routes/document_creator.py.
    """
    return bool(
        _has_permission(user, "documents:read")
        or _has_permission(user, "documents:write")
        or user_has_any_project_documents_permission(user, "read")
    )


def _is_document_creator_blob(fo: FileObject) -> bool:
    """True for uploads under document-creator* categories / path folders.

    Template editor images use category ``document-creator-template`` (key folder
    ``document-creator-template``). ImagePicker derived assets use
    ``document-creator-derived``. Matching only ``/document-creator/`` missed those
    folders, so non-admins got 403 on template logos while admins still passed
    ``is_admin``. Does not grant access by itself — callers still require
    document-creator read (or project documents) permission.
    """
    cat = (str(fo.category_id).lower().strip() if fo.category_id else "")
    if cat.startswith("document-creator"):
        return True
    key = (getattr(fo, "key", None) or "").replace("\\", "/").lower()
    for part in key.strip("/").split("/"):
        if part == "document-creator" or part.startswith("document-creator-"):
            return True
    return False


def _is_document_signature_template_blob(fo: FileObject) -> bool:
    cat = (str(fo.category_id).lower().strip() if fo.category_id else "")
    if cat.startswith("document-signature-template"):
        return True
    key = (getattr(fo, "key", None) or "").replace("\\", "/").lower()
    return "/document-signature-template" in key


def _is_document_signature_request_blob(fo: FileObject) -> bool:
    key = (getattr(fo, "key", None) or "").replace("\\", "/").lower()
    return "/document-signature-request" in key or "/document-signature-signed" in key


def _is_file_referenced_in_project_documents(
    db: Session, project_id: uuid.UUID, file_id: uuid.UUID
) -> bool:
    """True if any UserDocument for this project embeds this file id (e.g. image element content)."""
    fid = str(file_id)
    row = (
        db.query(UserDocument.id)
        .filter(
            UserDocument.project_id == project_id,
            cast(UserDocument.pages, String).like(f"%{fid}%"),
        )
        .first()
    )
    return row is not None


def _can_read_via_document_creator_for_project(
    user: User, db: Session, proj: Project, fo: FileObject
) -> bool:
    """
    Project-scoped file: allow read when the user has document-creator access for this
    project (business line + documents permissions) and the file is a document-creator
    upload or embedded in a project-linked user document.
    Template backgrounds are handled separately (before this branch).
    """
    if not can_access_business_line(user, getattr(proj, "business_line", None)):
        return False
    line = getattr(proj, "business_line", None)
    if not (
        _has_project_feature_permission(user, line, "documents", "read")
        or _user_has_document_creator_api_read_permission(user)
    ):
        return False
    if _is_document_creator_blob(fo):
        return True
    return _is_file_referenced_in_project_documents(db, proj.id, fo.id)


def assert_can_read_file_object(user: User, db: Session, fo: FileObject) -> None:
    """Raise 403 if user may not read/download this file."""
    if _is_employee_profile_photo_file(db, fo):
        return

    if _is_community_post_media_file(db, fo):
        return

    if _is_own_employee_profile_document(db, user, fo):
        return

    if _is_training_course_material_blob(fo):
        return

    if _is_tutorial_media_blob(fo):
        return

    if _is_organization_logo_library_blob(fo):
        if (
            _has_permission(user, "training:admin:read")
            or _has_permission(user, "training:admin:write")
            or _has_permission(user, "training:manage")
            or _has_permission(user, "users:write")
            or _has_permission(user, "settings:files_assets:read")
            or _has_permission(user, "settings:files_assets:write")
        ):
            return
        raise _forbidden("missing permission to read organization logo library")

    if _is_certificate_background_library_blob(fo):
        if (
            _has_permission(user, "training:admin:read")
            or _has_permission(user, "training:admin:write")
            or _has_permission(user, "training:manage")
            or _has_permission(user, "users:write")
            or _has_permission(user, "settings:files_assets:read")
            or _has_permission(user, "settings:files_assets:write")
        ):
            return
        raise _forbidden("missing permission to read certificate background library")

    pid, cid, eid = _resolve_file_scope_from_references(db, fo)

    # Document template backgrounds (often stored without project_id on FileObject).
    if _user_has_document_creator_api_read_permission(user):
        if (
            db.query(DocumentTemplate.id)
            .filter(DocumentTemplate.background_file_id == fo.id)
            .first()
        ):
            return

    if pid:
        proj = db.query(Project).filter(Project.id == pid, Project.deleted_at.is_(None)).first()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")
        if not can_access_project_for_proposal_assets(user, proj):
            if not user_has_any_sign_request_on_project(db, user, str(proj.id)):
                raise _forbidden("no access to project for file read")
        cat = _client_file_category_for_file_object(db, fo, project_id=pid)
        if has_project_files_category_permission(
            user, cat, action="read", project=proj
        ):
            return
        if _can_read_project_file_via_proposal_tab(user, db, proj, fo):
            return
        if user_has_any_sign_request_on_project(db, user, str(proj.id)):
            return
        if _can_read_via_document_creator_for_project(user, db, proj, fo):
            return
        raise _forbidden(f"missing project files:read for category ({cat or 'uncategorized'})")

    if cid:
        if _metals_user_may_read_client_scoped_file(user, db, fo, cid):
            return

        cl = db.query(Client).filter(Client.id == cid).first()
        if cl:
            if has_customer_tab_permission(user, "files", "read"):
                return
            if _can_read_client_scoped_file_via_proposal(user, db, fo, cid):
                return
            raise _forbidden("missing business:customers:files:read")
        mcl = (
            db.query(MetalsClient)
            .filter(MetalsClient.id == cid, MetalsClient.deleted_at.is_(None))
            .first()
        )
        if not mcl:
            raise HTTPException(status_code=404, detail="Client not found")
        raise _forbidden("missing metals:customers:files:read")

    if eid:
        ep = db.query(EmployeeProfile).filter(EmployeeProfile.id == eid).first()
        if not ep:
            ep = db.query(EmployeeProfile).filter(EmployeeProfile.user_id == eid).first()
        if not ep:
            raise HTTPException(status_code=404, detail="Employee not found")
        if ep.user_id == user.id or eid == user.id:
            return
        if not (
            _has_permission(user, "hr:users:read")
            or _has_permission(user, "users:read")
        ):
            raise _forbidden("missing hr:users:read / users:read")
        return

    wof = db.query(WorkOrderFile).filter(WorkOrderFile.file_object_id == fo.id).first()
    if wof:
        if _has_permission(user, "fleet:access"):
            return
        raise _forbidden("missing fleet:access for work order file")

    pf = db.query(PropertyFile).filter(PropertyFile.file_object_id == fo.id).first()
    if pf:
        from ..services.properties import can_read_property_documents, user_can_view_property

        prop = db.query(Property).filter(Property.id == pf.property_id, Property.deleted_at.is_(None)).first()
        if not prop:
            raise HTTPException(status_code=404, detail="Property not found")
        if not can_read_property_documents(user):
            raise _forbidden("missing properties:documents:read")
        if not user_can_view_property(db, user, prop):
            raise _forbidden("no access to property file")
        return

    psr = db.query(PrintShopRequest).filter(PrintShopRequest.artwork_file_id == fo.id).first()
    if psr:
        if _has_permission(user, "print_shop:read") or _has_permission(user, "print_shop:write"):
            return
        raise _forbidden("missing print_shop:read for print shop artwork")

    psf = db.query(PrintShopRequestFile).filter(PrintShopRequestFile.file_object_id == fo.id).first()
    if psf:
        if _has_permission(user, "print_shop:read") or _has_permission(user, "print_shop:write"):
            return
        raise _forbidden("missing print_shop:read for print shop artwork")

    psof = db.query(PrintShopSupplyOrderFile).filter(PrintShopSupplyOrderFile.file_object_id == fo.id).first()
    if psof:
        if _has_permission(user, "print_shop:read") or _has_permission(user, "print_shop:write"):
            return
        raise _forbidden("missing print_shop:read for print shop supply file")

    if (fo.source_ref or "") == "print-shop" or (
        isinstance(fo.tags, dict) and fo.tags.get("scope") == "print-shop"
    ):
        if _has_permission(user, "print_shop:read") or _has_permission(user, "print_shop:write"):
            return
        raise _forbidden("missing print_shop:read for print shop artwork")

    if (fo.source_ref or "") == "print-shop-supplies" or (
        isinstance(fo.tags, dict) and fo.tags.get("scope") == "print-shop-supplies"
    ):
        if _has_permission(user, "print_shop:read") or _has_permission(user, "print_shop:write"):
            return
        raise _forbidden("missing print_shop:read for print shop supply file")

    mwsf = (
        db.query(MetalsWebsiteSubmissionFile)
        .filter(MetalsWebsiteSubmissionFile.file_object_id == fo.id)
        .first()
    )
    if mwsf:
        if _has_permission(user, "metals:website:read") or _has_permission(user, "metals:website:write"):
            return
        raise _forbidden("missing metals:website:read for metals website attachment")

    if (
        (fo.source_ref or "") == "metals-website"
        or (isinstance(fo.tags, dict) and fo.tags.get("scope") == "metals-website")
        or "/metals-website/" in (getattr(fo, "key", None) or "").replace("\\", "/").lower()
    ):
        if _has_permission(user, "metals:website:read") or _has_permission(user, "metals:website:write"):
            return
        raise _forbidden("missing metals:website:read for metals website attachment")

    if (
        (fo.source_ref or "") == "metals-catalog"
        or (isinstance(fo.tags, dict) and fo.tags.get("scope") == "metals-catalog")
        or "/metals-catalog/" in (getattr(fo, "key", None) or "").replace("\\", "/").lower()
        or db.query(MetalsProductMedia).filter(MetalsProductMedia.file_object_id == fo.id).first() is not None
        or db.query(MetalsCatalogProduct).filter(MetalsCatalogProduct.image_file_object_id == fo.id).first() is not None
        or db.query(MetalsColour).filter(MetalsColour.swatch_file_object_id == fo.id).first() is not None
    ):
        if (
            _has_permission(user, "metals:catalog:read")
            or _has_permission(user, "metals:catalog:write")
            or _has_permission(user, "metals:catalog:settings:write")
        ):
            return
        raise _forbidden("missing metals:catalog:read for metals catalog file")

    proj_img = (
        db.query(Project)
        .filter(
            Project.deleted_at.is_(None),
            Project.image_file_object_id == fo.id,
        )
        .first()
    )
    if proj_img:
        if not can_access_project_for_proposal_assets(user, proj_img):
            raise _forbidden("no access to project image")
        if not (
            _has_any_project_line_read_permission(user)
            or any(
                _has_permission(user, k)
                for k in expand_project_permission_aliases("business:projects:files:read")
            )
            or any(
                _has_permission(user, k)
                for k in expand_project_permission_aliases("business:projects:files:write")
            )
            or any(
                _has_permission(user, k)
                for k in expand_project_permission_aliases("business:projects:proposal:read")
            )
        ):
            raise _forbidden("missing permission to read project image")
        return

    cdoc = db.query(ClientDocument).filter(ClientDocument.file_id == fo.id).first()
    if cdoc:
        if (
            _has_permission(user, "documents:read")
            or _has_permission(user, "clients:read")
        ):
            return
        raise _forbidden("missing documents:read / clients:read")

    # Misc document-creator uploads (no project_id on FileObject) used by the editor.
    if _is_document_creator_blob(fo) and _user_has_document_creator_api_read_permission(user):
        return

    if _is_document_signature_template_blob(fo) and (
        _has_permission(user, "documents:read") or _has_permission(user, "documents:write")
    ):
        return

    if _is_document_signature_request_blob(fo):
        # Signer / requester / anyone with documents:read may open request PDFs.
        if fo.created_by and fo.created_by == user.id:
            return
        if fo.employee_id and fo.employee_id == user.id:
            return
        if _has_permission(user, "documents:read") or _has_permission(user, "documents:write"):
            return

    _, _, _, cat_slug = infer_scope_from_storage_key(db, fo.key)
    if cat_slug == "form-template-reference":
        if (
            _has_any_project_line_read_permission(user)
            or any(
                _has_permission(user, k)
                for k in expand_project_permission_aliases("business:projects:files:read")
            )
            or any(
                _has_permission(user, k)
                for k in expand_project_permission_aliases("business:projects:files:write")
            )
            or _has_permission(user, "documents:read")
        ):
            return
    if _can_read_file_object_via_inferred_storage_scope(user, db, fo):
        return

    if fo.created_by and fo.created_by == user.id:
        return
    if is_admin(user, db):
        return
    raise _forbidden("no file read permission for this object")


def file_object_row_fields(
    user: User,
    *,
    project_id: Optional[str],
    client_id: Optional[str],
    employee_id: Optional[str],
) -> dict:
    """Map string ids to FileObject columns."""
    out: dict = {"created_by": user.id}
    pid = _parse_uuid(project_id)
    cid = _parse_uuid(client_id)
    eid = _parse_uuid(employee_id)
    if pid:
        out["project_id"] = pid
    if cid:
        out["client_id"] = cid
    if eid:
        out["employee_id"] = eid
    return out
