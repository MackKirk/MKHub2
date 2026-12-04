import copy
import logging
from fastapi import APIRouter, Depends, HTTPException, Query, Body
from sqlalchemy.orm import Session, aliased, defer, object_session
from sqlalchemy.orm.attributes import flag_modified
from sqlalchemy.exc import ProgrammingError
from sqlalchemy import func, extract, select, literal, or_
from typing import List, Optional
import uuid

from ..db import get_db
from ..models.models import (
    Project,
    ClientFile,
    FileObject,
    Proposal,
    ProjectUpdate,
    ProjectReport,
    ClientNote,
    ProjectSafetyInspection,
    ProjectSafetyInspectionSignRequest,
    ProjectSafetyFollowUp,
    ProjectEvent,
    ProjectTimeEntry,
    ProjectTimeEntryLog,
    User,
    EmployeeProfile,
    Client,
    ClientSite,
    ClientFolder,
    ClientContact,
    SettingList,
    SettingItem,
    Shift,
    AuditLog,
    Estimate,
    EstimateItem,
    ProjectFolder,
    FormTemplate,
    ProjectMember,
    ProjectFavorite,
    ProjectStartReminder,
)
from datetime import date, datetime, timezone, time, timedelta
from ..auth.security import (
    get_current_user,
    require_permissions,
    require_roles,
    can_approve_timesheet,
    has_project_files_category_permission,
    can_access_business_line,
    can_write_business_line,
    has_project_permission,
    has_any_project_permission,
    has_project_reports_category_permission,
    _has_project_feature_permission,
    _has_permission,
)
from ..auth.mass_assignment import sanitize_orm_patch
from ..services.safety_sign_request_access import (
    user_has_pending_safety_sign_request_for_inspection,
    user_has_sign_request_for_inspection,
)
from ..services.business_line import (
    BUSINESS_LINE_CONSTRUCTION,
    BUSINESS_LINE_REPAIRS_MAINTENANCE,
    normalize_business_line,
)
from ..services.rm_pictures_folders import ensure_rm_pictures_default_folders
from ..services.project_visibility import (
    can_change_project_owner,
    can_manage_project_members,
    can_view_all_projects_in_line,
    filter_projects_with_section_access,
    is_project_visible_to_user,
    project_related_to_user_clause,
    project_visibility_clause_for_user,
    user_has_any_project_section_permission,
)
from ..services.project_change_owner import change_project_owner
from sqlalchemy import or_, and_, cast, String, Date


from ..services.project_utils import (
    equal_division_percentages,
    reconcile_project_division_ids,
    sanitize_division_onsite_leads,
)
from ..services.project_duplicate import generate_project_code, duplicate_project_deep
from ..services.project_customer_participation import project_site_address_payload
from ..services.optional_service_status import coerce_optional_service_approval
from ..services.leak_investigation import (
    get_leak_investigation_division_id,
    project_has_leak_investigation_division,
)
from ..services.billing_snapshot import (
    BILLING_SNAPSHOT_FIELDS,
    apply_billing_snapshot_to_project,
    billing_snapshot_differs_from_client,
    billing_snapshot_from_client,
    normalize_purchase_order_number,
    project_billing_response_fields,
)
from ..routes.form_templates import (
    FOLLOW_UP_CATEGORY,
    _normalize_definition,
    _normalized_template_category,
)

router = APIRouter(prefix="/projects", tags=["projects"])

from .project_warranties import router as project_warranties_router
router.include_router(project_warranties_router)

_BILLING_PATCH_FIELDS = frozenset(
    {
        "purchase_order_number",
        *BILLING_SNAPSHOT_FIELDS,
    }
)


def _normalize_optional_text(value) -> Optional[str]:
    if value is None:
        return None
    s = str(value).strip()
    return s if s else None


def _normalize_crew_material_list(raw) -> Optional[list]:
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise HTTPException(status_code=400, detail="crew_material_list must be an array")
    out: list = []
    for item in raw:
        if not isinstance(item, dict):
            raise HTTPException(status_code=400, detail="crew_material_list items must be objects")
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        item_id = item.get("id")
        try:
            normalized_id = str(uuid.UUID(str(item_id))) if item_id else str(uuid.uuid4())
        except (ValueError, TypeError, AttributeError):
            normalized_id = str(uuid.uuid4())
        out.append(
            {
                "id": normalized_id,
                "name": name,
                "quantity": _normalize_optional_text(item.get("quantity")),
                "unit": _normalize_optional_text(item.get("unit")),
                "notes": _normalize_optional_text(item.get("notes")),
            }
        )
        source = item.get("source")
        if source in ("estimate", "manual"):
            out[-1]["source"] = source
        source_ref = _normalize_optional_text(item.get("source_ref"))
        if source_ref:
            out[-1]["source_ref"] = source_ref
    return out if out else None


def _normalize_field_brief_patch(payload: dict) -> None:
    if "project_number" in payload:
        raw = payload.get("project_number")
        if raw is None:
            payload["project_number"] = None
        else:
            s = str(raw).strip()
            if len(s) > 100:
                raise HTTPException(status_code=400, detail="project_number must be 100 characters or less")
            payload["project_number"] = s if s else None
    if "scope_of_work" in payload:
        payload["scope_of_work"] = _normalize_optional_text(payload.get("scope_of_work"))
    if "job_completion_estimate" in payload:
        raw = payload.get("job_completion_estimate")
        if raw is None:
            payload["job_completion_estimate"] = None
        else:
            s = str(raw).strip()
            if len(s) > 500:
                raise HTTPException(status_code=400, detail="job_completion_estimate must be 500 characters or less")
            payload["job_completion_estimate"] = s if s else None
    if "crew_material_list" in payload:
        payload["crew_material_list"] = _normalize_crew_material_list(payload.get("crew_material_list"))


def _field_brief_audit_snapshot(p: Project) -> dict:
    return {
        "scope_of_work": getattr(p, "scope_of_work", None),
        "job_completion_estimate": getattr(p, "job_completion_estimate", None),
        "crew_material_list": getattr(p, "crew_material_list", None),
    }


def _is_active_project_for_billing(p: Project) -> bool:
    return not bool(getattr(p, "is_bidding", False))


def _assert_active_project_for_billing(p: Project) -> None:
    if not _is_active_project_for_billing(p):
        raise HTTPException(
            status_code=400,
            detail="Billing information is only available for active projects",
        )


def _normalize_billing_patch(payload: dict) -> None:
    if "purchase_order_number" in payload:
        raw = payload.get("purchase_order_number")
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            payload["purchase_order_number"] = None
        else:
            payload["purchase_order_number"] = normalize_purchase_order_number(str(raw))
    if "po_required" in payload and payload["po_required"] is not None:
        payload["po_required"] = bool(payload["po_required"])
    for key in BILLING_SNAPSHOT_FIELDS:
        if key == "po_required":
            continue
        if key in payload:
            val = payload.get(key)
            if val is None:
                continue
            if isinstance(val, str):
                s = val.strip()
                payload[key] = s or None


def _billing_differs_from_customer(p: Project, client: Optional[Client]) -> bool:
    if client is None:
        return False
    try:
        return billing_snapshot_differs_from_client(p, client)
    except Exception:
        return False


def _should_apply_billing_snapshot_on_create(payload: dict) -> bool:
    return not bool(payload.get("is_bidding"))


def _resolve_user_display_names(db: Session, user_ids: list) -> dict:
    """Batch-resolve user ids to display names (preferred_name, full name, or username)."""
    if not user_ids:
        return {}
    unique_ids: list[uuid.UUID] = []
    for raw in user_ids:
        if not raw:
            continue
        try:
            unique_ids.append(uuid.UUID(str(raw)))
        except (ValueError, TypeError):
            continue
    if not unique_ids:
        return {}
    rows = (
        db.query(User, EmployeeProfile)
        .outerjoin(EmployeeProfile, EmployeeProfile.user_id == User.id)
        .filter(User.id.in_(unique_ids))
        .all()
    )
    out: dict[str, str] = {}
    for u, ep in rows:
        name = (getattr(ep, "preferred_name", None) or "").strip() if ep else ""
        if not name and ep:
            first = (getattr(ep, "first_name", None) or "").strip()
            last = (getattr(ep, "last_name", None) or "").strip()
            name = " ".join(x for x in (first, last) if x)
        if not name:
            name = u.username
        out[str(u.id)] = name
    return out


def _user_display_label_expr(user_entity, profile_entity):
    """Lower-case display name expression for already-joined User + EmployeeProfile."""
    full_name = func.trim(
        func.concat(
            func.coalesce(profile_entity.first_name, literal("")),
            literal(" "),
            func.coalesce(profile_entity.last_name, literal("")),
        )
    )
    # preferred_name is often '' (not NULL); COALESCE must skip blanks or every row sorts equal.
    return func.lower(
        func.coalesce(
            func.nullif(func.trim(profile_entity.preferred_name), literal("")),
            func.nullif(full_name, literal("")),
            func.nullif(user_entity.username, literal("")),
            literal(""),
        )
    )


def _business_list_sort_key(sort: Optional[str], *, opportunities: bool) -> str:
    s = (sort or "").strip().lower()
    if not s:
        return "opportunity" if opportunities else "project"
    return s


def _apply_business_list_sort(
    query,
    sort: Optional[str],
    sort_dir: Optional[str],
    *,
    opportunities: bool,
    db: Optional[Session] = None,
):
    """
    Apply JOIN-based sort keys for expensive columns and return (query, order_parts).
    Callers must handle sort=value via _paginate_projects_by_display_value instead.
    """
    asc = (sort_dir or "asc").lower() != "desc"
    s = _business_list_sort_key(sort, opportunities=opportunities)
    dialect_name = db.get_bind().dialect.name if db is not None else "postgresql"
    code_k = func.lower(func.coalesce(Project.code, literal("")))

    if s in ("opportunity", "project"):
        name_k = func.lower(func.coalesce(Project.name, literal("")))
        if asc:
            return query, (name_k.asc(), code_k.asc())
        return query, (name_k.desc(), code_k.desc())

    if s == "start":
        eff = cast(func.coalesce(Project.date_start, Project.created_at), Date)
        secondary = func.coalesce(Project.date_start, Project.created_at)
        if asc:
            return query, (eff.asc().nulls_last(), secondary.asc().nulls_last(), Project.code.asc())
        return query, (eff.desc().nulls_last(), secondary.desc().nulls_last(), Project.code.desc())

    if s == "eta":
        eff = cast(Project.date_eta, Date)
        if asc:
            return query, (eff.asc().nulls_last(), Project.date_eta.asc().nulls_last(), Project.code.asc())
        return query, (eff.desc().nulls_last(), Project.date_eta.desc().nulls_last(), Project.code.desc())

    if s == "value":
        # Prefer _paginate_projects_by_display_value; this is a DB fallback only.
        v = func.coalesce(Project.service_value, Project.cost_estimated, literal(0))
        if asc:
            return query, (v.asc().nulls_last(), code_k.asc())
        return query, (v.desc().nulls_last(), code_k.desc())

    if s == "status":
        st = func.nullif(func.lower(func.trim(func.coalesce(Project.status_label, literal("")))), literal(""))
        if asc:
            return query, (st.asc().nulls_last(), code_k.asc())
        return query, (st.desc().nulls_last(), code_k.desc())

    if s == "address":
        Site = aliased(ClientSite, name="list_sort_site")
        query = query.outerjoin(Site, Site.id == Project.site_id)
        # Match list hero address; blank keys sort last (same idea as NULLS LAST).
        key = func.nullif(
            func.lower(
                func.coalesce(
                    func.nullif(Site.site_address_line1, ""),
                    func.nullif(Site.site_city, ""),
                    func.nullif(Site.site_postal_code, ""),
                    func.nullif(Project.address, ""),
                    func.nullif(Project.address_city, ""),
                    func.nullif(Project.address_province, ""),
                    literal(""),
                )
            ),
            literal(""),
        )
        if asc:
            return query, (key.asc().nulls_last(), code_k.asc())
        return query, (key.desc().nulls_last(), code_k.desc())

    if s in ("division", "divisions"):
        if dialect_name != "postgresql":
            key = func.lower(func.coalesce(cast(Project.project_division_ids, String), literal("")))
            if asc:
                return query, (key.asc().nulls_last(), code_k.asc())
            return query, (key.desc().nulls_last(), code_k.desc())

        from sqlalchemy import case
        from sqlalchemy.dialects.postgresql import JSONB

        empty_arr = cast(literal("[]"), JSONB)
        div_raw = func.coalesce(cast(Project.project_division_ids, JSONB), empty_arr)
        div_json = case(
            (func.jsonb_typeof(div_raw) == literal("array"), div_raw),
            else_=empty_arr,
        )
        expanded = (
            select(
                Project.id.label("pid"),
                func.jsonb_array_elements_text(div_json).label("div_id"),
            )
        ).subquery("list_sort_proj_divs")
        div_labels = (
            select(
                expanded.c.pid.label("pid"),
                func.min(func.lower(SettingItem.label)).label("min_label"),
            )
            .select_from(expanded)
            .outerjoin(SettingItem, cast(SettingItem.id, String) == expanded.c.div_id)
            .group_by(expanded.c.pid)
        ).subquery("list_sort_div_labels")
        query = query.outerjoin(div_labels, div_labels.c.pid == Project.id)
        key = func.coalesce(div_labels.c.min_label, literal(""))
        if asc:
            return query, (key.asc().nulls_last(), code_k.asc())
        return query, (key.desc().nulls_last(), code_k.desc())

    if opportunities and s == "estimator":
        SortUser = aliased(User, name="list_sort_estimator")
        SortProfile = aliased(EmployeeProfile, name="list_sort_estimator_profile")
        query = query.outerjoin(SortUser, SortUser.id == Project.estimator_id)
        query = query.outerjoin(SortProfile, SortProfile.user_id == SortUser.id)
        key = func.nullif(_user_display_label_expr(SortUser, SortProfile), literal(""))
        if asc:
            return query, (key.asc().nulls_last(), code_k.asc())
        return query, (key.desc().nulls_last(), code_k.desc())

    if not opportunities and s == "admin":
        SortUser = aliased(User, name="list_sort_admin")
        SortProfile = aliased(EmployeeProfile, name="list_sort_admin_profile")
        query = query.outerjoin(SortUser, SortUser.id == Project.project_admin_id)
        query = query.outerjoin(SortProfile, SortProfile.user_id == SortUser.id)
        key = func.nullif(_user_display_label_expr(SortUser, SortProfile), literal(""))
        if asc:
            return query, (key.asc().nulls_last(), code_k.asc())
        return query, (key.desc().nulls_last(), code_k.desc())

    if s in ("created_at", "created"):
        if asc:
            return query, (Project.created_at.asc().nulls_last(), Project.code.asc())
        return query, (Project.created_at.desc().nulls_last(), Project.code.desc())

    return query, (Project.created_at.desc(),)


def _user_is_related_to_project(db: Session, user: User, project: Project) -> bool:
    """ACL/legacy related (ignores section permissions)."""
    if can_view_all_projects_in_line(user, getattr(project, "business_line", None)):
        return True
    if getattr(project, "created_by_user_id", None) == user.id:
        return True
    rel = (
        db.query(ProjectMember.id)
        .filter(ProjectMember.project_id == project.id, ProjectMember.user_id == user.id)
        .first()
    )
    if rel:
        return True
    user_id_str = str(user.id)
    legacy_strings = (
        str(getattr(project, "estimator_ids", None) or ""),
        str(getattr(project, "division_onsite_leads", None) or ""),
    )
    return bool(
        getattr(project, "estimator_id", None) == user.id
        or getattr(project, "project_admin_id", None) == user.id
        or getattr(project, "onsite_lead_id", None) == user.id
        or any(user_id_str in raw for raw in legacy_strings)
    )


def _assert_project_line_read(user: User, proj: Project) -> None:
    from ..services.warranty_review import user_can_warranty_review_read

    if user_can_warranty_review_read(user, proj):
        return
    if not can_access_business_line(user, getattr(proj, "business_line", None)):
        raise HTTPException(status_code=403, detail="Forbidden")
    db = object_session(proj)
    if db is None:
        raise HTTPException(status_code=403, detail="Forbidden")
    if not _user_is_related_to_project(db, user, proj):
        raise HTTPException(status_code=403, detail="Forbidden")
    if not user_has_any_project_section_permission(user, proj):
        raise HTTPException(
            status_code=403,
            detail="No project section permissions",
        )


def _assert_project_line_write(user: User, proj: Project) -> None:
    if not can_write_business_line(user, getattr(proj, "business_line", None)):
        raise HTTPException(status_code=403, detail="Forbidden")


def _assert_project_visible(user: User, proj: Project) -> None:
    _assert_project_line_read(user, proj)


def _assert_project_reports_read(user: User, proj: Project) -> None:
    from ..services.warranty_review import user_can_warranty_review_read

    _assert_project_visible(user, proj)
    line = getattr(proj, "business_line", None)
    if _has_project_feature_permission(user, line, "reports", "read"):
        return
    if user_can_warranty_review_read(user, proj) and _has_project_feature_permission(
        user, BUSINESS_LINE_REPAIRS_MAINTENANCE, "reports", "read"
    ):
        return
    raise HTTPException(status_code=403, detail="Forbidden")


def _assert_project_reports_write(user: User, proj: Project) -> None:
    _assert_project_visible(user, proj)
    line = getattr(proj, "business_line", None)
    if not _has_project_feature_permission(user, line, "reports", "write"):
        raise HTTPException(status_code=403, detail="Forbidden")


def _assert_awarded_project_for_safety(p: Project) -> None:
    if getattr(p, "is_bidding", False):
        raise HTTPException(
            status_code=403,
            detail="Safety inspections are only available for awarded projects",
        )


def _assert_awarded_project_for_warranties(p: Project) -> None:
    if getattr(p, "is_bidding", False):
        raise HTTPException(
            status_code=403,
            detail="Warranties are only available for awarded projects",
        )


def _file_object_id_from_client_file(db: Session, cf_id: Optional[uuid.UUID]) -> Optional[str]:
    """Resolve ClientFile row to FileObject id (same bytes as linked in Project files)."""
    if cf_id is None:
        return None
    cf = (
        db.query(ClientFile)
        .filter(ClientFile.id == cf_id, ClientFile.deleted_at.is_(None))
        .first()
    )
    if not cf or not getattr(cf, "file_object_id", None):
        return None
    return str(cf.file_object_id)


def _null_inspection_pdf_fk_if_client_file_missing_or_deleted(
    db: Session, row: ProjectSafetyInspection, *, clear_interim: bool, clear_final: bool
) -> None:
    """Clear FK when the ClientFile row is missing or soft-deleted (e.g. user removed PDF from Files)."""
    changed = False
    if clear_final and getattr(row, "final_pdf_client_file_id", None):
        cid = row.final_pdf_client_file_id
        cf = db.query(ClientFile).filter(ClientFile.id == cid).first()
        if cf is None or getattr(cf, "deleted_at", None) is not None:
            row.final_pdf_client_file_id = None
            changed = True
    if clear_interim and getattr(row, "interim_pdf_client_file_id", None):
        cid = row.interim_pdf_client_file_id
        cf = db.query(ClientFile).filter(ClientFile.id == cid).first()
        if cf is None or getattr(cf, "deleted_at", None) is not None:
            row.interim_pdf_client_file_id = None
            changed = True
    if changed:
        db.add(row)
        db.commit()
        db.refresh(row)


def _inspection_pdf_client_file_active(db: Session, row: ProjectSafetyInspection, *, interim: bool) -> bool:
    cid = row.interim_pdf_client_file_id if interim else row.final_pdf_client_file_id
    if not cid:
        return False
    cf = db.query(ClientFile).filter(ClientFile.id == cid).first()
    return bool(cf and getattr(cf, "deleted_at", None) is None)


def _backfill_first_finalized_snapshot_if_missing(db: Session, row: ProjectSafetyInspection, user: User) -> None:
    """Inspections finalized before first_finalized_* columns were added."""
    if (getattr(row, "status", None) or "").lower() != "finalized":
        return
    if getattr(row, "first_finalized_at", None) is not None:
        return
    cand = getattr(row, "updated_at", None) or getattr(row, "inspection_date", None) or datetime.now(timezone.utc)
    by = getattr(row, "updated_by", None) or getattr(row, "created_by", None) or user.id
    row.first_finalized_at = cand
    row.first_finalized_by_id = by
    db.add(row)
    db.commit()
    db.refresh(row)


def _safety_inspection_to_dict(db: Session, row: ProjectSafetyInspection) -> dict:
    st = getattr(row, "status", None) or "draft"
    if st not in ("draft", "finalized", "pending_signatures"):
        st = "draft"
    ft_tid = getattr(row, "form_template_id", None)
    asg_id = getattr(row, "assigned_user_id", None)
    template_name = None
    template_version_label = None
    if ft_tid:
        tpl = db.query(FormTemplate).filter(FormTemplate.id == ft_tid).first()
        if tpl:
            template_name = tpl.name or ""
            template_version_label = (getattr(tpl, "version_label", None) or "").strip() or None
    worker_name = None
    if asg_id:
        u = db.query(User).filter(User.id == asg_id).first()
        if u:
            ep = db.query(EmployeeProfile).filter(EmployeeProfile.user_id == u.id).first()
            if ep:
                wn = (getattr(ep, "preferred_name", None) or "").strip()
                if not wn:
                    wn = " ".join(
                        x
                        for x in [
                            (getattr(ep, "first_name", None) or "").strip(),
                            (getattr(ep, "last_name", None) or "").strip(),
                        ]
                        if x
                    )
                worker_name = wn or u.username
            else:
                worker_name = u.username
    snap = getattr(row, "form_definition_snapshot", None)
    req_rows = (
        db.query(ProjectSafetyInspectionSignRequest)
        .filter(ProjectSafetyInspectionSignRequest.inspection_id == row.id)
        .order_by(ProjectSafetyInspectionSignRequest.created_at.asc())
        .all()
    )
    sign_requests_out = [
        {
            "id": str(r.id),
            "signer_user_id": str(r.signer_user_id),
            "status": r.status or "pending",
            "signed_at": r.signed_at.isoformat() if r.signed_at else None,
            "signer_display_name_snapshot": r.signer_display_name_snapshot,
            "signature_file_object_id": str(r.signature_file_object_id) if r.signature_file_object_id else None,
            "signature_location_label": (r.signature_location_label or "").strip() or None,
        }
        for r in req_rows
    ]
    interim_cf = getattr(row, "interim_pdf_client_file_id", None)
    final_cf = getattr(row, "final_pdf_client_file_id", None)
    interim_pdf_fo = _file_object_id_from_client_file(db, interim_cf)
    finalized_pdf_fo = _file_object_id_from_client_file(db, final_cf)
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "inspection_date": row.inspection_date.isoformat() if row.inspection_date else None,
        "template_version": row.template_version or "mki_safety_v1",
        "form_template_id": str(ft_tid) if ft_tid else None,
        "form_definition_snapshot": snap if isinstance(snap, dict) else None,
        "assigned_user_id": str(asg_id) if asg_id else None,
        "template_name": template_name,
        "template_version_label": template_version_label,
        "worker_name": worker_name,
        "status": st,
        "form_payload": row.form_payload if isinstance(row.form_payload, dict) else {},
        "sign_requests": sign_requests_out,
        "interim_pdf_client_file_id": str(interim_cf) if interim_cf else None,
        "final_pdf_client_file_id": str(final_cf) if final_cf else None,
        "interim_pdf_file_object_id": interim_pdf_fo,
        "finalized_pdf_file_object_id": finalized_pdf_fo,
        "first_finalized_at": getattr(row, "first_finalized_at", None).isoformat()
        if getattr(row, "first_finalized_at", None)
        else None,
        "first_finalized_by_id": str(getattr(row, "first_finalized_by_id", None))
        if getattr(row, "first_finalized_by_id", None)
        else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "created_by": str(row.created_by) if row.created_by else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "updated_by": str(row.updated_by) if row.updated_by else None,
    }


def _safety_inspection_user_display_name(db: Session, u: User) -> str:
    ep = db.query(EmployeeProfile).filter(EmployeeProfile.user_id == u.id).first()
    if ep:
        wn = (getattr(ep, "preferred_name", None) or "").strip()
        if not wn:
            wn = " ".join(
                x
                for x in [
                    (getattr(ep, "first_name", None) or "").strip(),
                    (getattr(ep, "last_name", None) or "").strip(),
                ]
                if x
            )
        if wn:
            return wn
    return (u.username or str(u.id)).strip()


def _parse_additional_signer_user_ids(payload: dict) -> List[uuid.UUID]:
    raw = payload.get("additional_signer_user_ids")
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise HTTPException(status_code=400, detail="additional_signer_user_ids must be a list")
    out: List[uuid.UUID] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            continue
        try:
            u = uuid.UUID(str(item).strip())
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid user id in additional_signer_user_ids")
        s = str(u)
        if s not in seen:
            seen.add(s)
            out.append(u)
    return out


def _extra_signers_pdf_payload(db: Session, inspection_id: uuid.UUID) -> List[dict]:
    rows = (
        db.query(ProjectSafetyInspectionSignRequest)
        .filter(ProjectSafetyInspectionSignRequest.inspection_id == inspection_id)
        .order_by(ProjectSafetyInspectionSignRequest.created_at.asc())
        .all()
    )
    out: List[dict] = []
    for r in rows:
        su = db.query(User).filter(User.id == r.signer_user_id).first()
        disp = (r.signer_display_name_snapshot or "").strip()
        if not disp and su:
            disp = _safety_inspection_user_display_name(db, su)
        if not disp:
            disp = str(r.signer_user_id)
        st = (r.status or "").lower()
        pending = st != "signed"
        fid = str(r.signature_file_object_id) if r.signature_file_object_id else None
        meta_ts = (r.signature_meta_signed_at or "").strip()
        if not meta_ts and r.signed_at:
            meta_ts = r.signed_at.isoformat()
        out.append(
            {
                "display_name": disp,
                "pending": pending,
                "signature_file_object_id": fid,
                "signed_at_utc": meta_ts,
                "location_label": (r.signature_location_label or "").strip(),
            }
        )
    return out


def _soft_delete_client_file_row(db: Session, cf_id: uuid.UUID, actor_id: uuid.UUID) -> None:
    cf = db.query(ClientFile).filter(ClientFile.id == cf_id).first()
    if cf and getattr(cf, "deleted_at", None) is None:
        cf.deleted_at = datetime.now(timezone.utc)
        cf.deleted_by_id = actor_id


def _attach_safety_inspection_pdf(
    db: Session,
    p: Project,
    row: ProjectSafetyInspection,
    user: User,
    *,
    document_kind: str,
    log: logging.Logger,
    name_suffix: str,
    audit_source: str,
) -> tuple[Optional[str], Optional[str], Optional[uuid.UUID]]:
    """Returns (pdf_attachment_error, file_object_id_str for API, client_file_id)."""
    from slugify import slugify

    from ..services.onboarding_storage import save_project_pdf_bytes_as_file_object
    from ..services.safety_inspection_pdf import build_safety_inspection_pdf_bytes

    fp = row.form_payload if isinstance(row.form_payload, dict) else {}
    defn = row.form_definition_snapshot
    tpl = db.query(FormTemplate).filter(FormTemplate.id == row.form_template_id).first()
    template_name = (tpl.name if tpl else None) or "Safety inspection"
    tv_label = ""
    if tpl and getattr(tpl, "version_label", None):
        tv_label = str(tpl.version_label).strip()
    finalizer = _safety_inspection_user_display_name(db, user)
    ff_uid = getattr(row, "first_finalized_by_id", None)
    if document_kind == "final" and ff_uid:
        fu = db.query(User).filter(User.id == ff_uid).first()
        if fu:
            finalizer = _safety_inspection_user_display_name(db, fu)
    project_address = (getattr(p, "address", None) or "").strip()
    extra = _extra_signers_pdf_payload(db, row.id)
    ff_at = getattr(row, "first_finalized_at", None) if document_kind == "final" else None
    try:
        pdf_bytes = build_safety_inspection_pdf_bytes(
            db,
            definition=defn,
            form_payload=fp,
            project_name=str(p.name or ""),
            project_code=str(p.code or ""),
            project_address=project_address,
            template_name=str(template_name),
            template_version_label=tv_label,
            inspection_id=str(row.id),
            inspection_date=row.inspection_date,
            finalized_by_name=finalizer,
            document_kind=document_kind,
            extra_signers=extra,
            first_finalized_at=ff_at,
        )
    except Exception:
        log.exception("Safety inspection PDF generation failed inspection_id=%s", row.id)
        return "pdf_build_failed", None, None
    if not getattr(p, "client_id", None):
        return "project_missing_client", None, None
    if not has_project_files_category_permission(user, "safety", action="write", project=p):
        return "missing_files_write_or_safety_category", None, None
    date_part = (
        row.inspection_date.strftime("%Y-%m-%d")
        if row.inspection_date
        else datetime.now(timezone.utc).strftime("%Y-%m-%d")
    )
    slug_base = f"{template_name} {date_part} {str(row.id)[:8]}{name_suffix}"
    safe_stem = slugify(slug_base, allow_unicode=True) or "safety-inspection"
    original_name = f"{safe_stem[:170]}.pdf"
    try:
        fo = save_project_pdf_bytes_as_file_object(
            db,
            pdf_bytes,
            project_id=p.id,
            project_code=str(p.code or "misc"),
            original_name=original_name,
            created_by_id=user.id,
        )
        cf = ClientFile(
            client_id=p.client_id,
            site_id=None,
            file_object_id=fo.id,
            category="safety",
            folder_id=None,
            key=fo.key,
            original_name=original_name,
        )
        db.add(cf)
        db.commit()
        try:
            from ..services.audit import create_audit_log

            create_audit_log(
                db=db,
                entity_type="project_file",
                entity_id=str(cf.id),
                action="UPLOAD",
                actor_id=str(user.id) if user else None,
                actor_role="user",
                source="api",
                changes_json={
                    "file_name": original_name,
                    "category": "safety",
                    "content_type": "application/pdf",
                    "source": audit_source,
                },
                context={"project_id": str(p.id), "file_object_id": str(fo.id)},
            )
        except Exception:
            pass
        return None, str(fo.id), cf.id
    except Exception:
        log.exception("Safety inspection PDF attach failed inspection_id=%s", row.id)
        db.rollback()
        return "pdf_attach_failed", None, None


def _try_remove_orphan_file_object(db: Session, file_object_id: uuid.UUID) -> None:
    """After removing a ClientFile row, delete storage + FileObject if no other rows reference it."""
    if db.query(ClientFile).filter(ClientFile.file_object_id == file_object_id).count() > 0:
        return
    from ..models.models import WorkOrderFile

    if db.query(WorkOrderFile).filter(WorkOrderFile.file_object_id == file_object_id).count() > 0:
        return
    from ..services.fieldwork_files import file_object_referenced_by_fieldwork

    # Never destroy bytes still referenced as Fieldwork evidence (RESTRICT + soft guard).
    if file_object_referenced_by_fieldwork(db, file_object_id):
        return
    fo = db.query(FileObject).filter(FileObject.id == file_object_id).first()
    if not fo:
        return
    try:
        from ..routes.files import get_storage_for_file

        storage = get_storage_for_file(fo)
        storage.delete(fo.key)
        from ..services.document_display_image import delete_display_copies

        delete_display_copies(storage, str(fo.id))
    except Exception:
        pass
    db.delete(fo)


def _effective_awarded_related_client_ids(p: Project) -> list[str]:
    """JSON list of awarded related client IDs, or legacy single UUID column."""
    out: list[str] = []
    raw = getattr(p, "awarded_related_client_ids", None)
    if isinstance(raw, list):
        for x in raw:
            if x is None:
                continue
            s = str(x).strip()
            if s:
                out.append(s)
    seen: set[str] = set()
    uniq: list[str] = []
    for s in out:
        if s not in seen:
            seen.add(s)
            uniq.append(s)
    if uniq:
        return uniq
    leg = getattr(p, "awarded_related_client_id", None)
    if leg:
        return [str(leg)]
    return []


def _build_related_customers_activity_summary(db: Session, before_state: dict, after_state: dict) -> Optional[str]:
    """Human-readable lines for Recent Activity when related / bid-winner lists change."""
    from ..services.audit import _resolve_client_name

    br = set(before_state.get("related_client_ids") or [])
    ar = set(after_state.get("related_client_ids") or [])
    ba = set(before_state.get("awarded_related_client_ids") or [])
    aa = set(after_state.get("awarded_related_client_ids") or [])

    if br == ar and ba == aa:
        return None

    def _label(cid: str) -> str:
        return _resolve_client_name(db, str(cid)) or str(cid)

    removed_rel = br - ar
    added_rel = ar - br
    added_aw = aa - ba
    removed_aw = ba - aa

    parts: List[str] = []
    for cid in sorted(removed_rel, key=str):
        parts.append(f'{_label(cid)} removed from related customers')
    for cid in sorted(removed_aw, key=str):
        if cid in removed_rel:
            continue
        if cid in ar:
            parts.append(f'{_label(cid)} no longer a bid winner')
    for cid in sorted(added_aw, key=str):
        parts.append(f'{_label(cid)} marked as bid winner')
    for cid in sorted(added_rel - added_aw, key=str):
        parts.append(f'{_label(cid)} added to related customers')

    return " · ".join(parts) if parts else None


def _unapprove_pricing_items_for_divisions_removed_from_project(db: Session, project: Project) -> None:
    """
    When project_division_ids is reduced, pricing rows and optional services tied to a division
    no longer on the project must be marked not approved so the Pricing tab stays consistent.
    """
    prop = (
        db.query(Proposal)
        .filter(
            Proposal.project_id == project.id,
            Proposal.is_change_order == False,
            Proposal.deleted_at.is_(None),
        )
        .order_by(Proposal.created_at.asc())
        .first()
    )
    if not prop:
        return
    allowed = {str(d) for d in (getattr(project, "project_division_ids", None) or [])}
    raw = prop.data
    if not isinstance(raw, dict):
        return
    changed = False
    new_data = copy.deepcopy(dict(raw))

    ac = raw.get("additional_costs")
    if isinstance(ac, list):
        new_ac = []
        for item in ac:
            if not isinstance(item, dict):
                new_ac.append(item)
                continue
            nid = copy.deepcopy(item)
            did = nid.get("division_id")
            if did is not None and str(did).strip() != "" and str(did) not in allowed:
                if nid.get("approved", True) is not False:
                    nid["approved"] = False
                    changed = True
            new_ac.append(nid)
        new_data["additional_costs"] = new_ac

    os_list = raw.get("optional_services")
    if isinstance(os_list, list):
        new_os = []
        for item in os_list:
            if not isinstance(item, dict):
                new_os.append(item)
                continue
            nid = copy.deepcopy(item)
            did = nid.get("division_id")
            if did is not None and str(did).strip() != "" and str(did) not in allowed:
                if nid.get("status") != "not_approved":
                    nid["status"] = "not_approved"
                    nid.pop("approved", None)
                    changed = True
            new_os.append(nid)
        new_data["optional_services"] = new_os

    if not changed:
        return
    prop.data = new_data
    flag_modified(prop, "data")


def _business_line_filter_for_user(user: User):
    """SQLAlchemy OR conditions for projects the user may see (by business line)."""
    conds = []
    if can_access_business_line(user, BUSINESS_LINE_CONSTRUCTION):
        conds.append(Project.business_line == BUSINESS_LINE_CONSTRUCTION)
    if can_access_business_line(user, BUSINESS_LINE_REPAIRS_MAINTENANCE):
        conds.append(Project.business_line == BUSINESS_LINE_REPAIRS_MAINTENANCE)
    if not conds:
        return None
    if len(conds) == 1:
        return conds[0]
    return or_(*conds)


def _dashboard_business_line_clause(user: User, business_line: Optional[str]):
    """
    Single business line (query param) or union of lines the user can access.
    Returns None if the user cannot access any line (dashboard should return zeros).
    Raises 403 if an explicit business_line is not allowed for the user.
    """
    if business_line:
        bl = normalize_business_line(business_line)
        if not can_access_business_line(user, bl):
            raise HTTPException(status_code=403, detail="Forbidden")
        base_clause = Project.business_line == bl
    else:
        base_clause = _business_line_filter_for_user(user)
    if base_clause is None:
        return None
    return and_(base_clause, project_visibility_clause_for_user(user))


def _paginate_projects_with_section_access(
    user: User,
    query,
    order_parts,
    page: int,
    limit: int,
    business_line: Optional[str] = None,
    apply_section_access: bool = True,
):
    """
    Apply section-permission gate after ACL SQL, then paginate.

    Related-only users (no read:all): load matching rows, filter, paginate in memory
    (set is small). read:all users: SQL offset/limit then drop rows without sections.
    """
    offset = (page - 1) * limit
    if not apply_section_access:
        total = query.count()
        rows = query.order_by(*order_parts).offset(offset).limit(limit).all()
        return rows, total
    related_only = True
    if any((getattr(r, "name", None) or "").lower() == "admin" for r in user.roles):
        related_only = False
    elif business_line:
        related_only = not can_view_all_projects_in_line(user, business_line)
    else:
        related_only = not (
            can_view_all_projects_in_line(user, BUSINESS_LINE_CONSTRUCTION)
            or can_view_all_projects_in_line(user, BUSINESS_LINE_REPAIRS_MAINTENANCE)
        )

    if related_only:
        rows = query.order_by(*order_parts).all()
        filtered = filter_projects_with_section_access(user, rows)
        return filtered[offset : offset + limit], len(filtered)

    total = query.count()
    rows = query.order_by(*order_parts).offset(offset).limit(limit).all()
    return filter_projects_with_section_access(user, rows), total


def _display_list_value_for_project(p: Project, values_map: dict[str, float], *, opportunities: bool) -> float:
    """Same value source as list cards: latest proposal grand total, else stored fields."""
    pid = str(p.id)
    grand = values_map.get(pid)
    if grand is not None and grand > 0:
        return float(grand)
    if opportunities:
        return float(getattr(p, "cost_estimated", None) or 0)
    sv = getattr(p, "service_value", None)
    if sv is not None:
        return float(sv)
    return float(getattr(p, "cost_estimated", None) or 0)


def _paginate_projects_by_display_value(
    db: Session,
    user: User,
    query,
    page: int,
    limit: int,
    sort_dir: Optional[str],
    *,
    opportunities: bool,
    business_line: Optional[str] = None,
    apply_section_access: bool = True,
):
    """
    Sort/paginate by the same proposal-derived Value shown on list cards.
    Loads the filtered set, applies section access, sorts in Python, then slices.
    """
    asc = (sort_dir or "asc").lower() != "desc"
    offset = (page - 1) * limit
    rows = query.all()
    filtered = rows if not apply_section_access else filter_projects_with_section_access(user, rows)
    values_map, _, _, _ = _load_latest_proposals_by_project(db, [p.id for p in filtered])

    def sort_key(p: Project):
        return (
            _display_list_value_for_project(p, values_map, opportunities=opportunities),
            (getattr(p, "code", None) or "").lower(),
            (getattr(p, "name", None) or "").lower(),
        )

    filtered.sort(key=sort_key, reverse=not asc)
    return filtered[offset : offset + limit], len(filtered)


def _approved_optional_line_total(item: dict) -> float:
    if item.get("status") != "approved":
        return 0.0
    try:
        return float(item.get("price") or 0)
    except (TypeError, ValueError):
        return 0.0


def calculate_proposal_grand_total(proposal_data: dict) -> float:
    """
    Project/list Value from proposal pricing: sum of (value * quantity) for approved
    additional_costs plus approved optional services — base amount, without PST or GST.
    """
    if not proposal_data:
        return 0.0
    
    additional_costs = proposal_data.get('additional_costs', [])
    total_direct_costs = 0.0

    if isinstance(additional_costs, list):
        for item in additional_costs:
            if not isinstance(item, dict):
                continue
            # Only include approved items (default True for backward compatibility)
            if item.get('approved', True) is not True:
                continue

            value = float(item.get('value', 0) or 0)
            quantity = float(item.get('quantity', 1) or 1)
            total_direct_costs += value * quantity

    optional_services = proposal_data.get("optional_services") or []
    if isinstance(optional_services, list):
        for item in optional_services:
            if not isinstance(item, dict):
                continue
            total_direct_costs += _approved_optional_line_total(item)
    
    return total_direct_costs


def calculate_proposal_values_for_division(proposal_data: dict, division_id: Optional[str] = None) -> tuple[float, float]:
    """
    Base pricing value from proposal additional_costs and approved optionals (no PST/GST).
    If division_id is provided, division_value sums only items with that division_id.
    If division_id is None, returns (total_value, total_value).
    
    Returns: (total_base, division_base) for approved items only.
    """
    if not proposal_data:
        return (0.0, 0.0)
    
    additional_costs = proposal_data.get('additional_costs', [])
    total_direct_costs = 0.0
    division_direct_costs = 0.0

    if isinstance(additional_costs, list):
        for item in additional_costs:
            if not isinstance(item, dict):
                continue
            # Only include approved items (default True for backward compatibility)
            if item.get('approved', True) is not True:
                continue

            value = float(item.get('value', 0) or 0)
            quantity = float(item.get('quantity', 1) or 1)
            line_total = value * quantity

            total_direct_costs += line_total

            if not division_id or str(item.get('division_id', '')) == str(division_id):
                division_direct_costs += line_total

    optional_services = proposal_data.get("optional_services") or []
    if isinstance(optional_services, list):
        for item in optional_services:
            if not isinstance(item, dict):
                continue
            line_total = _approved_optional_line_total(item)
            if line_total <= 0 and item.get("status") != "approved":
                continue
            if item.get("status") != "approved":
                continue
            total_direct_costs += line_total
            if not division_id or str(item.get("division_id") or "") == str(division_id):
                division_direct_costs += line_total
    
    return (total_direct_costs, division_direct_costs)


@router.post("")
def create_project(payload: dict, db: Session = Depends(get_db), user=Depends(get_current_user)):
    # Minimal validation: require client_id
    if not payload.get("client_id"):
        raise HTTPException(status_code=400, detail="client_id is required")
    bl = normalize_business_line(payload.get("business_line"))
    if not can_write_business_line(user, bl):
        raise HTTPException(status_code=403, detail="Forbidden")
    payload["business_line"] = bl

    is_bidding = bool(payload.get("is_bidding"))
    payload["is_bidding"] = is_bidding
    payload.pop("related_leak_investigation_id", None)
    payload.pop("source_production_project_id", None)

    creating_leak_investigation = False
    if bl == BUSINESS_LINE_REPAIRS_MAINTENANCE:
        leak_div_id = get_leak_investigation_division_id(db)
        division_ids = payload.get("project_division_ids") or []
        if leak_div_id and str(leak_div_id) in {str(d) for d in division_ids}:
            payload["is_bidding"] = False
            is_bidding = False
            creating_leak_investigation = True

    # Always auto-generate project code: MK-<seq>/<client_code>-<year>
    client_id = payload.get("client_id")
    if not client_id:
        raise HTTPException(status_code=400, detail="client_id is required")

    try:
        client_uuid = uuid.UUID(str(client_id))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid client_id format")

    client = db.query(Client).filter(Client.id == client_uuid).first()
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")

    payload["code"] = generate_project_code(db, client)
    
    # If this is an opportunity, set status to "Prospecting"
    if payload.get("is_bidding", False):
        status_list = db.query(SettingList).filter(SettingList.name == "project_statuses").first()
        if status_list:
            prospecting_status = db.query(SettingItem).filter(
                SettingItem.list_id == status_list.id,
                SettingItem.label == "Prospecting"
            ).first()
            if prospecting_status:
                payload["status_id"] = prospecting_status.id
                payload["status_label"] = "Prospecting"
                payload["status_changed_at"] = datetime.now(timezone.utc)

    if creating_leak_investigation:
        status_list = db.query(SettingList).filter(SettingList.name == "project_statuses").first()
        if status_list:
            in_progress_status = db.query(SettingItem).filter(
                SettingItem.list_id == status_list.id,
                SettingItem.label == "In Progress",
            ).first()
            if in_progress_status:
                payload["status_id"] = in_progress_status.id
                payload["status_label"] = "In Progress"
                payload["status_changed_at"] = datetime.now(timezone.utc)
    
    # If status_label is provided in payload, also set status_changed_at
    if payload.get("status_label") and not payload.get("status_changed_at"):
        payload["status_changed_at"] = datetime.now(timezone.utc)
    
    # If site_id is provided, copy lat/lng from site to project for geofencing
    if payload.get("site_id"):
        site = db.query(ClientSite).filter(ClientSite.id == payload["site_id"]).first()
        if site:
            if getattr(site, 'site_lat', None) is not None:
                payload["lat"] = float(site.site_lat)
            if getattr(site, 'site_lng', None) is not None:
                payload["lng"] = float(site.site_lng)
            # Also copy address fields from site if not provided in payload
            if not payload.get("address") and site.site_address_line1:
                payload["address"] = site.site_address_line1
            if not payload.get("address_city") and site.site_city:
                payload["address_city"] = site.site_city
            if not payload.get("address_province") and site.site_province:
                payload["address_province"] = site.site_province
            if not payload.get("address_country") and site.site_country:
                payload["address_country"] = site.site_country
    
    # Validate and normalize related_client_ids (optional; exclude main client_id)
    if "related_client_ids" in payload:
        raw_ids = payload.get("related_client_ids")
        if raw_ids is None:
            payload["related_client_ids"] = None
        elif isinstance(raw_ids, list):
            main_id_str = str(client_id) if client_id else None
            validated = []
            for cid in raw_ids:
                if not cid:
                    continue
                try:
                    cid_uuid = uuid.UUID(str(cid))
                except ValueError:
                    raise HTTPException(status_code=400, detail=f"Invalid related_client_id: {cid}")
                if str(cid_uuid) == main_id_str:
                    continue  # Exclude main customer
                if db.query(Client).filter(Client.id == cid_uuid).first() is None:
                    raise HTTPException(status_code=400, detail=f"Related client not found: {cid}")
                validated.append(str(cid_uuid))
            payload["related_client_ids"] = validated if validated else None
        else:
            raise HTTPException(status_code=400, detail="related_client_ids must be a list or null")
    
    if _should_apply_billing_snapshot_on_create(payload):
        payload.update(billing_snapshot_from_client(client))
    else:
        for key in _BILLING_PATCH_FIELDS:
            payload.pop(key, None)

    payload["created_by_user_id"] = user.id
    proj = Project(**payload)
    db.add(proj)
    db.commit()
    db.refresh(proj)

    try:
        exists_member = (
            db.query(ProjectMember.id)
            .filter(ProjectMember.project_id == proj.id, ProjectMember.user_id == user.id)
            .first()
        )
        if not exists_member:
            db.add(
                ProjectMember(
                    project_id=proj.id,
                    user_id=user.id,
                    member_role="creator",
                    added_by_user_id=user.id,
                )
            )
            db.commit()
    except Exception:
        db.rollback()

    # Create audit log for project/opportunity creation (immediately after commit, before any other logic)
    try:
        from ..services.audit import create_audit_log
        print(f"[AUDIT-DEBUG] Creating audit log for project {proj.id} (is_bidding={getattr(proj, 'is_bidding', False)})")
        audit_entry = create_audit_log(
            db=db,
            entity_type="project",
            entity_id=str(proj.id),
            action="CREATE",
            actor_id=str(user.id) if user else None,
            actor_role="user",
            source="api",
            changes_json={
                "name": proj.name,
                "code": proj.code,
                "client_id": str(proj.client_id) if proj.client_id else None,
                "is_bidding": getattr(proj, 'is_bidding', False),
                "status_label": getattr(proj, 'status_label', None),
            },
            context={
                "project_id": str(proj.id),
                "client_name": getattr(client, 'display_name', None) or getattr(client, 'legal_name', None) if client else None,
                "is_bidding": getattr(proj, 'is_bidding', False),
            }
        )
        print(f"[AUDIT-DEBUG] Audit log created OK: id={audit_entry.id}, entity_id={audit_entry.entity_id}, entity_type={audit_entry.entity_type}")
    except Exception as e:
        import traceback
        print(f"[AUDIT-DEBUG] FAILED to create audit log: {e}")
        traceback.print_exc()

    # Auto-create a folder for this project under the site's folder if available, else under client root
    try:
        name = (proj.name or str(proj.id) or "project").strip()
        if name:
            parent_id = None
            if getattr(proj, 'site_id', None):
                # find site folder by site name/address
                site = db.query(ClientSite).filter(ClientSite.id == proj.site_id).first()
                if site:
                    sname = (getattr(site,'site_name', None) or getattr(site,'site_address_line1', None) or str(site.id)).strip()
                    parent = db.query(ClientFolder).filter(ClientFolder.client_id == proj.client_id, ClientFolder.name == sname, ClientFolder.parent_id == None).first()
                    if parent:
                        parent_id = parent.id
            # Check if folder already exists for this project
            exists = db.query(ClientFolder).filter(ClientFolder.project_id == proj.id).first()
            if not exists:
                # Also check by name to avoid duplicates
                exists = db.query(ClientFolder).filter(ClientFolder.client_id == proj.client_id, ClientFolder.name == name, ClientFolder.parent_id == parent_id).first()
            if not exists:
                f = ClientFolder(client_id=proj.client_id, name=name, parent_id=parent_id, project_id=proj.id)
                db.add(f)
                db.commit()
                db.refresh(f)
                # Create default subfolders for the project
                try:
                    # Import here to avoid circular dependency
                    from ..routes.clients import create_default_folders_for_parent
                    create_default_folders_for_parent(db, proj.client_id, f.id, proj.id)
                except Exception as e:
                    # If subfolder creation fails, don't fail project creation
                    import logging
                    logging.getLogger(__name__).warning(f"Failed to create default subfolders: {e}")
                    pass
    except Exception:
        db.rollback()

    try:
        ensure_rm_pictures_default_folders(db, proj)
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning("Failed to create R&M Pictures default folders: %s", e)

    try:
        from ..services.project_geocoding_service import (
            is_valid_coordinate,
            maybe_schedule_geocoding_after_project_save,
            mark_manual_geocoding,
        )
        if is_valid_coordinate(proj.lat, proj.lng):
            mark_manual_geocoding(proj)
            db.commit()
        else:
            maybe_schedule_geocoding_after_project_save(db, proj, payload)
    except Exception:
        pass

    return {"id": str(proj.id)}


@router.get("")
def list_projects(
    client: Optional[str] = None,
    site: Optional[str] = None,
    status: Optional[str] = None,
    q: Optional[str] = None,
    year: Optional[int] = None,
    is_bidding: Optional[bool] = None,
    business_line: Optional[str] = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    query = db.query(Project).filter(Project.deleted_at.is_(None))  # soft delete: exclude removed projects
    bl_clause = _dashboard_business_line_clause(user, business_line)
    if bl_clause is None:
        return []
    query = query.filter(bl_clause)
    if client:
        query = query.filter(Project.client_id == client)
    if site:
        # site link via custom field if present later; for now stored in slug or notes? Keeping placeholder
        pass
    if status:
        # Accept status UUID or label (e.g. "In Progress") — same idea as business list filters.
        try:
            status_uuid = uuid.UUID(str(status))
            status_item = db.query(SettingItem).filter(SettingItem.id == status_uuid).first()
            status_label = status_item.label if status_item else None
            if status_label:
                query = query.filter(
                    or_(
                        Project.status_id == status_uuid,
                        and_(Project.status_id.is_(None), Project.status_label == status_label),
                    )
                )
            else:
                query = query.filter(Project.status_id == status_uuid)
        except (ValueError, AttributeError, TypeError):
            query = query.filter(Project.status_label == status)
    if q:
        qn = f"%{q}%"
        query = query.filter(
            or_(
                Project.name.ilike(qn),
                Project.code.ilike(qn),
                Project.slug.ilike(qn),
                Project.address.ilike(qn),
                Project.address_city.ilike(qn),
                Project.address_province.ilike(qn),
                Project.address_country.ilike(qn),
            )
        )
    if year:
        from sqlalchemy import extract
        query = query.filter(extract('year', Project.created_at) == int(year))
    if is_bidding is not None:
        query = query.filter(Project.is_bidding == is_bidding)
    # Never return soft-deleted projects (belt-and-suspenders after ORM fetch).
    rows = [
        p
        for p in query.order_by(Project.created_at.desc()).limit(200).all()
        if getattr(p, "deleted_at", None) is None
    ]
    rows = filter_projects_with_section_access(user, rows)[:100]
    return [
        {
            "id": str(p.id),
            "code": p.code,
            "name": p.name,
            "slug": p.slug,
            "client_id": str(p.client_id) if getattr(p, 'client_id', None) else None,
            "created_at": p.created_at.isoformat() if getattr(p, 'created_at', None) else None,
            "date_start": p.date_start.isoformat() if getattr(p, 'date_start', None) else None,
            "date_eta": getattr(p, 'date_eta', None).isoformat() if getattr(p, 'date_eta', None) else None,
            "date_awarded": getattr(p, 'date_awarded', None).isoformat() if getattr(p, 'date_awarded', None) else None,
            "date_end": p.date_end.isoformat() if getattr(p, 'date_end', None) else None,
            "progress": getattr(p, 'progress', None),
            "status_label": getattr(p, 'status_label', None),
            "status_changed_at": getattr(p, 'status_changed_at', None).isoformat() if getattr(p, 'status_changed_at', None) else None,
            "sent_to_customer_at": getattr(p, 'sent_to_customer_at', None).isoformat() if getattr(p, 'sent_to_customer_at', None) else None,
            "division_ids": getattr(p, 'division_ids', None),  # Legacy
            "project_division_ids": getattr(p, 'project_division_ids', None),
            "project_division_percentages": getattr(p, 'project_division_percentages', None),
            "is_bidding": getattr(p, 'is_bidding', False),
            "has_leak_investigation_division": project_has_leak_investigation_division(db, p),
            "business_line": getattr(p, "business_line", None) or BUSINESS_LINE_CONSTRUCTION,
            "estimator_id": str(getattr(p, 'estimator_id', None)) if getattr(p, 'estimator_id', None) else None,
            "estimator_ids": [str(eid) for eid in (getattr(p, 'estimator_ids', None) or [])] if getattr(p, 'estimator_ids', None) else ([str(getattr(p, 'estimator_id', None))] if getattr(p, 'estimator_id', None) else []),
            "project_admin_id": str(getattr(p, 'project_admin_id', None)) if getattr(p, 'project_admin_id', None) else None,
            "address": getattr(p, "address", None),
            "address_city": getattr(p, "address_city", None),
            "address_province": getattr(p, "address_province", None),
            "address_postal_code": getattr(p, "address_postal_code", None),
            "address_country": getattr(p, "address_country", None),
        }
        for p in rows
    ]


def _source_production_project_summary(db: Session, project: Project) -> Optional[dict]:
    source_id = getattr(project, "source_production_project_id", None)
    if not source_id:
        return None
    source = db.query(Project).filter(Project.id == source_id, Project.deleted_at.is_(None)).first()
    if source is None:
        return None
    return {"id": str(source.id), "name": source.name, "code": source.code}


def _related_rm_opportunities(db: Session, project_id) -> list[dict]:
    rows = (
        db.query(Project)
        .filter(
            Project.source_production_project_id == project_id,
            Project.deleted_at.is_(None),
            Project.is_bidding == True,
            Project.business_line == BUSINESS_LINE_REPAIRS_MAINTENANCE,
        )
        .order_by(Project.created_at.desc())
        .all()
    )
    return [
        {
            "id": str(row.id),
            "name": row.name,
            "code": row.code,
            "status_label": getattr(row, "status_label", None),
        }
        for row in rows
    ]


def _serialize_project_list_rows(db: Session, projects: list) -> list[dict]:
    project_ids = [p.id for p in projects]
    client_ids = list({p.client_id for p in projects if getattr(p, "client_id", None)})
    site_ids = list({getattr(p, "site_id", None) for p in projects if getattr(p, "site_id", None)})
    sites_map = {}
    if site_ids:
        for site in db.query(ClientSite).filter(ClientSite.id.in_(site_ids)).all():
            sites_map[str(site.id)] = site
    cover_images = _load_legacy_cover_images(db, project_ids)
    clients_map = _build_clients_map(db, client_ids)
    estimated_values_map, proposal_cover_by_project, proposal_card_totals, proposal_division_pcts = (
        _load_latest_proposals_by_project(db, project_ids)
    )
    admin_ids = [getattr(p, "project_admin_id", None) for p in projects if getattr(p, "project_admin_id", None)]
    estimator_ids = [getattr(p, "estimator_id", None) for p in projects if getattr(p, "estimator_id", None)]
    users_map = _build_users_display_map(db, list(set(admin_ids + estimator_ids)))
    result = []
    for p in projects:
        raw_percentages = getattr(p, "project_division_percentages", None)
        percentages_payload = None
        if isinstance(raw_percentages, dict):
            percentages_payload = {str(k): v for k, v in raw_percentages.items()}
        project_dict = {
            "id": str(p.id),
            "code": p.code,
            "name": p.name,
            "business_line": getattr(p, "business_line", None) or BUSINESS_LINE_CONSTRUCTION,
            "slug": p.slug,
            "client_id": str(p.client_id) if getattr(p, "client_id", None) else None,
            "created_at": p.created_at.isoformat() if getattr(p, "created_at", None) else None,
            "date_start": p.date_start.isoformat() if getattr(p, "date_start", None) else None,
            "date_eta": getattr(p, "date_eta", None).isoformat() if getattr(p, "date_eta", None) else None,
            "date_end": p.date_end.isoformat() if getattr(p, "date_end", None) else None,
            "status_label": getattr(p, "status_label", None),
            "division_ids": getattr(p, "division_ids", None),
            "project_division_ids": getattr(p, "project_division_ids", None),
            "project_division_percentages": percentages_payload,
            "service_value": getattr(p, "service_value", None),
            "proposal_card_total": proposal_card_totals.get(str(p.id), 0),
            "division_value_pcts": proposal_division_pcts.get(str(p.id)) or {},
            "is_bidding": False,
            "cover_image_url": None,
            "client_name": None,
            "client_display_name": None,
            "project_admin_id": str(p.project_admin_id) if getattr(p, "project_admin_id", None) else None,
        }
        pid = str(p.id)
        if getattr(p, "image_manually_set", False) and getattr(p, "image_file_object_id", None):
            project_dict["cover_image_url"] = f"/files/{str(p.image_file_object_id)}/thumbnail?w=400"
        if (not project_dict["cover_image_url"]) and pid in cover_images:
            cover_file = cover_images[pid]
            timestamp = cover_file.uploaded_at.isoformat() if cover_file.uploaded_at else None
            timestamp_param = f"&t={timestamp}" if timestamp else ""
            project_dict["cover_image_url"] = f"/files/{cover_file.file_object_id}/thumbnail?w=400{timestamp_param}"
        if (not project_dict["cover_image_url"]) and getattr(p, "image_file_object_id", None):
            project_dict["cover_image_url"] = f"/files/{str(p.image_file_object_id)}/thumbnail?w=400"
        if (not project_dict["cover_image_url"]) and pid in proposal_cover_by_project:
            project_dict["cover_image_url"] = f"/files/{proposal_cover_by_project[pid]}/thumbnail?w=400"
        if not project_dict["cover_image_url"]:
            project_dict["cover_image_url"] = "/ui/assets/placeholders/project.png"
        client_id_str = str(p.client_id) if getattr(p, "client_id", None) else None
        if client_id_str and client_id_str in clients_map:
            client_info = clients_map[client_id_str]
            project_dict["client_name"] = client_info.get("name")
            project_dict["client_display_name"] = client_info.get("display_name")
        admin_id = str(p.project_admin_id) if getattr(p, "project_admin_id", None) else None
        if admin_id and admin_id in users_map:
            user_row = users_map[admin_id]
            if isinstance(user_row, dict):
                project_dict["project_admin_name"] = user_row.get("name")
                if user_row.get("profile_photo_file_id"):
                    project_dict["project_admin_avatar_file_id"] = user_row["profile_photo_file_id"]
            else:
                project_dict["project_admin_name"] = user_row
        if pid in estimated_values_map:
            project_dict["service_value"] = estimated_values_map[pid]
        site = sites_map.get(str(getattr(p, "site_id", None))) if getattr(p, "site_id", None) else None
        project_dict.update(project_site_address_payload(p, site))
        result.append(project_dict)
    return result


@router.get("/rm/warranty-review")
def warranty_review_projects(
    q: Optional[str] = None,
    page: int = Query(1, ge=1),
    limit: int = Query(25, ge=1, le=200),
    sort: Optional[str] = None,
    sort_dir: Optional[str] = Query("asc", alias="dir"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Finished Production projects for the R&M Warranty Review list. Ignores Construction ACL."""
    from ..services.warranty_review import user_has_rm_projects_opportunities_permission

    # Same gate as R&M "Projects & Opportunities" — not any residual section/line crumb.
    if not user_has_rm_projects_opportunities_permission(user):
        raise HTTPException(status_code=403, detail="Forbidden")
    finished_id = None
    status_list = db.query(SettingList).filter(SettingList.name == "project_statuses").first()
    if status_list:
        finished = (
            db.query(SettingItem)
            .filter(SettingItem.list_id == status_list.id, func.lower(SettingItem.label) == "finished")
            .first()
        )
        if finished:
            finished_id = finished.id
    query = db.query(Project).filter(
        Project.deleted_at.is_(None),
        Project.is_bidding == False,
        Project.business_line == BUSINESS_LINE_CONSTRUCTION,
    )
    finished_label = func.lower(func.trim(Project.status_label)) == "finished"
    if finished_id is not None:
        query = query.filter(or_(finished_label, Project.status_id == finished_id))
    else:
        query = query.filter(finished_label)
    query = _apply_business_opportunity_list_filters(
        query,
        db,
        user,
        False,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        q,
    )
    if _business_list_sort_key(sort, opportunities=False) == "value":
        projects, total = _paginate_projects_by_display_value(
            db,
            user,
            query,
            page,
            limit,
            sort_dir,
            opportunities=False,
            business_line=BUSINESS_LINE_CONSTRUCTION,
            apply_section_access=False,
        )
    else:
        query, order_parts = _apply_business_list_sort(
            query, sort, sort_dir, opportunities=False, db=db
        )
        projects, total = _paginate_projects_with_section_access(
            user,
            query,
            order_parts,
            page,
            limit,
            business_line=BUSINESS_LINE_CONSTRUCTION,
            apply_section_access=False,
        )
    return {
        "items": _serialize_project_list_rows(db, projects),
        "total": total,
        "page": page,
        "limit": limit,
    }


@router.get("/{project_id}")
def get_project(
    project_id: str,
    sign_inspection_id: Optional[str] = Query(
        None,
        description="When set with a pending sign request for this user+inspection, allows project read without business-line project access.",
    ),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # Handle special routes like "new" that shouldn't be treated as UUIDs
    if project_id == "new":
        raise HTTPException(status_code=404, detail="Not found")
    
    # Validate that project_id is a valid UUID format before querying
    try:
        uuid.UUID(str(project_id))
    except ValueError:
        raise HTTPException(status_code=404, detail="Invalid project ID format")
    
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    if sign_inspection_id and user_has_sign_request_for_inspection(db, user, project_id, sign_inspection_id):
        pass
    else:
        _assert_project_line_read(user, p)
    client = None
    if getattr(p, 'client_id', None):
        try:
            client = db.query(Client).filter(Client.id == p.client_id).first()
        except ProgrammingError as e:
            error_msg = str(e.orig) if hasattr(e, 'orig') else str(e)
            if 'is_system' in error_msg and 'does not exist' in error_msg:
                db.rollback()
                client = db.query(Client).options(defer(Client.is_system)).filter(Client.id == p.client_id).first()
            else:
                raise
    site = db.query(ClientSite).filter(ClientSite.id == getattr(p,'site_id',None)).first() if getattr(p,'site_id',None) else None
    contact = db.query(ClientContact).filter(ClientContact.id == getattr(p,'contact_id',None)).first() if getattr(p,'contact_id',None) else None
    # Build related_client_ids and related_client_display_names
    related_ids = getattr(p, 'related_client_ids', None) or []
    related_display_names = []
    if isinstance(related_ids, list):
        for cid in related_ids:
            try:
                cid_uuid = uuid.UUID(str(cid))
            except (ValueError, TypeError):
                related_display_names.append(None)
                continue
            c = db.query(Client).filter(Client.id == cid_uuid).first()
            name = (getattr(c, 'display_name', None) or getattr(c, 'name', None)) if c else None
            related_display_names.append(name)
    else:
        related_ids = []
    _awarded_ids = _effective_awarded_related_client_ids(p)

    return {
        "id": str(p.id),
        "code": p.code,
        "project_number": getattr(p, "project_number", None),
        "name": p.name,
        "slug": p.slug,
        "client_id": str(p.client_id) if p.client_id else None,
        "client_display_name": getattr(client,'display_name', None) or getattr(client,'name', None),
        "related_client_ids": [str(x) for x in related_ids],
        "related_client_display_names": related_display_names,
        "awarded_related_client_ids": _awarded_ids,
        "awarded_related_client_id": _awarded_ids[0] if len(_awarded_ids) == 1 else None,
        "address": getattr(p, 'address', None),
        "address_city": getattr(p, 'address_city', None),
        "address_province": getattr(p, 'address_province', None),
        "address_country": getattr(p, 'address_country', None),
        "address_postal_code": getattr(p, 'address_postal_code', None),
        "description": getattr(p, 'description', None),
        "scope_of_work": getattr(p, 'scope_of_work', None),
        "job_completion_estimate": getattr(p, 'job_completion_estimate', None),
        "crew_material_list": getattr(p, 'crew_material_list', None),
        "work_phases": getattr(p, "work_phases", None) or [],
        "work_phase_template_id": str(getattr(p, "work_phase_template_id", None))
        if getattr(p, "work_phase_template_id", None)
        else None,
        "status_id": getattr(p, 'status_id', None),
        "division_id": getattr(p, 'division_id', None),
        "status_label": getattr(p, 'status_label', None),
        "status_changed_at": getattr(p, 'status_changed_at', None).isoformat() if getattr(p, 'status_changed_at', None) else None,
        "sent_to_customer_at": getattr(p, 'sent_to_customer_at', None).isoformat() if getattr(p, 'sent_to_customer_at', None) else None,
        "division_ids": getattr(p, 'division_ids', None),  # Legacy
        "project_division_ids": getattr(p, 'project_division_ids', None),
        "project_division_percentages": getattr(p, 'project_division_percentages', None),
        "site_id": str(getattr(p,'site_id', None)) if getattr(p,'site_id', None) else None,
        "site_name": getattr(site, 'site_name', None),
        "site_address_line1": getattr(site, 'site_address_line1', None),
        "site_address_line1_complement": getattr(site, 'site_address_line1_complement', None),
        "site_address_line2": getattr(site, 'site_address_line2', None),
        "site_address_line2_complement": getattr(site, 'site_address_line2_complement', None),
        "site_address_line3": getattr(site, 'site_address_line3', None),
        "site_address_line3_complement": getattr(site, 'site_address_line3_complement', None),
        "site_city": getattr(site, 'site_city', None),
        "site_province": getattr(site, 'site_province', None),
        "site_country": getattr(site, 'site_country', None),
        "site_postal_code": getattr(site, 'site_postal_code', None),
        "estimator_id": str(getattr(p, 'estimator_id', None)) if getattr(p, 'estimator_id', None) else None,
        "estimator_ids": [str(eid) for eid in (getattr(p, 'estimator_ids', None) or [])] if getattr(p, 'estimator_ids', None) else ([str(getattr(p, 'estimator_id', None))] if getattr(p, 'estimator_id', None) else []),
        "project_admin_id": str(getattr(p, 'project_admin_id', None)) if getattr(p, 'project_admin_id', None) else None,
        "onsite_lead_id": str(getattr(p, 'onsite_lead_id', None)) if getattr(p, 'onsite_lead_id', None) else None,
        "division_onsite_leads": sanitize_division_onsite_leads(
            getattr(p, 'division_onsite_leads', None) or {},
            getattr(p, 'project_division_ids', None) or []
        ),
        "contact_id": getattr(p, 'contact_id', None),
        "contact_name": getattr(contact, 'name', None) if contact else None,
        "contact_email": getattr(contact, 'email', None) if contact else None,
        "contact_phone": getattr(contact, 'phone', None) if contact else None,
        "date_start": p.date_start.isoformat() if getattr(p, 'date_start', None) else None,
        "date_eta": getattr(p, 'date_eta', None).isoformat() if getattr(p, 'date_eta', None) else None,
        "date_awarded": getattr(p, 'date_awarded', None).isoformat() if getattr(p, 'date_awarded', None) else None,
        "date_end": p.date_end.isoformat() if getattr(p, 'date_end', None) else None,
        "progress": getattr(p, 'progress', None),
        "cost_estimated": getattr(p, 'cost_estimated', None),
        "cost_actual": getattr(p, 'cost_actual', None),
        "service_value": getattr(p, 'service_value', None),
        "lead_source": getattr(p, 'lead_source', None),
        "lat": float(p.lat) if getattr(p, 'lat', None) is not None else None,
        "lng": float(p.lng) if getattr(p, 'lng', None) is not None else None,
        "timezone": getattr(p, 'timezone', None),
        "is_bidding": getattr(p, 'is_bidding', False),
        "has_leak_investigation_division": project_has_leak_investigation_division(db, p),
        "business_line": getattr(p, "business_line", None) or BUSINESS_LINE_CONSTRUCTION,
        "image_file_object_id": str(getattr(p, 'image_file_object_id', None)) if getattr(p, 'image_file_object_id', None) else None,
        "image_manually_set": getattr(p, 'image_manually_set', False),
        "cover_image_url": _resolve_project_cover_url(db, p, width=800),
        "created_at": p.created_at.isoformat() if getattr(p, 'created_at', None) else None,
        **project_billing_response_fields(p),
        "billing_differs_from_customer": _billing_differs_from_customer(p, client),
        "related_rm_opportunities": _related_rm_opportunities(db, p.id),
        "source_production_project": _source_production_project_summary(db, p),
        "favorited": db.query(ProjectFavorite.project_id)
        .filter(ProjectFavorite.user_id == user.id, ProjectFavorite.project_id == p.id)
        .first()
        is not None,
    }


def _optional_rm_opportunity_fields(db: Session, source: Project, body: Optional[dict]) -> dict:
    """Optional name, R&M divisions, and estimator from the Warranty Review modal."""
    from ..services.business_line import repairs_maintenance_division_ids

    raw = body if isinstance(body, dict) else {}
    name = str(raw.get("name") or "").strip() or str(getattr(source, "name", None) or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name is required")

    out: dict = {"name": name}
    raw_divs = raw.get("project_division_ids")
    if raw_divs not in (None, "", []):
        if not isinstance(raw_divs, list):
            raise HTTPException(status_code=400, detail="project_division_ids must be a list")
        cleaned: list[str] = []
        seen: set[str] = set()
        for item in raw_divs:
            text = str(item or "").strip()
            if not text:
                continue
            try:
                division_id = str(uuid.UUID(text))
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid division id")
            if division_id in seen:
                continue
            seen.add(division_id)
            cleaned.append(division_id)
        if cleaned:
            allowed = repairs_maintenance_division_ids(db)
            if any(division_id not in allowed for division_id in cleaned):
                raise HTTPException(status_code=400, detail="Division must belong to Repairs & Maintenance")
            leak_div_id = get_leak_investigation_division_id(db)
            if leak_div_id and str(leak_div_id) in seen:
                raise HTTPException(
                    status_code=400,
                    detail="Leak Investigations are created as projects, not opportunities",
                )
            count = len(cleaned)
            base = 100 // count
            remainder = 100 - (base * count)
            out["project_division_ids"] = cleaned
            out["project_division_percentages"] = {
                division_id: base + (remainder if index == count - 1 else 0)
                for index, division_id in enumerate(cleaned)
            }

    estimator_raw = raw.get("estimator_id")
    if estimator_raw not in (None, ""):
        try:
            estimator_uuid = uuid.UUID(str(estimator_raw))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid estimator_id")
        if db.query(User.id).filter(User.id == estimator_uuid).first() is None:
            raise HTTPException(status_code=400, detail="Estimator not found")
        estimator_id = str(estimator_uuid)
        out["estimator_id"] = estimator_id
        out["estimator_ids"] = [estimator_id]
    return out


@router.post("/{project_id}/rm-opportunity")
def create_rm_opportunity_from_project(
    project_id: str,
    body: Optional[dict] = Body(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Create an R&M opportunity linked to a Finished Production project."""
    if not can_write_business_line(user, BUSINESS_LINE_REPAIRS_MAINTENANCE):
        raise HTTPException(status_code=403, detail="Forbidden")
    try:
        source_uuid = uuid.UUID(str(project_id))
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")
    source = db.query(Project).filter(Project.id == source_uuid, Project.deleted_at.is_(None)).first()
    if not source:
        raise HTTPException(status_code=404, detail="Not found")
    from ..services.warranty_review import is_finished_construction_project

    finished = is_finished_construction_project(source)
    if not finished and getattr(source, "status_id", None):
        status_item = db.query(SettingItem).filter(SettingItem.id == source.status_id).first()
        finished = bool(
            status_item
            and (status_item.label or "").strip().lower() == "finished"
            and normalize_business_line(getattr(source, "business_line", None)) == BUSINESS_LINE_CONSTRUCTION
            and not bool(getattr(source, "is_bidding", False))
        )
    if not finished:
        raise HTTPException(status_code=400, detail="Only Finished Production projects can create an R&M opportunity")
    if not getattr(source, "client_id", None):
        raise HTTPException(status_code=400, detail="Project owner is required")

    optional = _optional_rm_opportunity_fields(db, source, body)
    payload = {
        "name": optional["name"],
        "client_id": str(source.client_id),
        "business_line": BUSINESS_LINE_REPAIRS_MAINTENANCE,
        "is_bidding": True,
    }
    if optional.get("project_division_ids"):
        payload["project_division_ids"] = optional["project_division_ids"]
        payload["project_division_percentages"] = optional["project_division_percentages"]
    if optional.get("estimator_id"):
        payload["estimator_id"] = optional["estimator_id"]
        payload["estimator_ids"] = optional["estimator_ids"]
    if getattr(source, "contact_id", None):
        payload["contact_id"] = str(source.contact_id)
    if getattr(source, "site_id", None):
        payload["site_id"] = str(source.site_id)
    for key in ("address", "address_city", "address_province", "address_country", "lat", "lng"):
        value = getattr(source, key, None)
        if value is not None:
            payload[key] = value

    created = create_project(payload, db, user)
    created_id = created.get("id")
    opp = db.query(Project).filter(Project.id == created_id).first()
    if opp is None:
        raise HTTPException(status_code=500, detail="Opportunity was not created")
    opp.source_production_project_id = source.id
    db.commit()
    return {"id": str(opp.id)}


def _is_sent_to_customer_label(label: Optional[str]) -> bool:
    return (label or "").strip().lower() == "sent to customer"


@router.patch("/{project_id}")
def update_project(project_id: str, payload: dict, db: Session = Depends(get_db), user=Depends(get_current_user)):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_write(user, p)
    if "business_line" in payload:
        payload.pop("business_line", None)
    payload.pop("source_production_project_id", None)
    payload.pop("is_bidding", None)
    payload.pop("related_leak_investigation_id", None)
    payload.pop("sent_to_customer_at", None)
    # Owner changes must go through POST /{project_id}/change-owner (folders/files/validation).
    payload.pop("client_id", None)

    # Capture before state for audit log (hero and key project fields)
    before_state = {
        "name": getattr(p, 'name', None),
        "project_number": getattr(p, 'project_number', None),
        "status_label": getattr(p, 'status_label', None),
        "estimator_id": str(getattr(p, 'estimator_id', None)) if getattr(p, 'estimator_id', None) else None,
        "estimator_ids": [str(e) for e in (getattr(p, 'estimator_ids', None) or [])] if getattr(p, 'estimator_ids', None) else None,
        "project_admin_id": str(getattr(p, 'project_admin_id', None)) if getattr(p, 'project_admin_id', None) else None,
        "onsite_lead_id": str(getattr(p, 'onsite_lead_id', None)) if getattr(p, 'onsite_lead_id', None) else None,
        "contact_id": str(getattr(p, 'contact_id', None)) if getattr(p, 'contact_id', None) else None,
        "site_id": str(getattr(p, 'site_id', None)) if getattr(p, 'site_id', None) else None,
        "division_ids": getattr(p, 'division_ids', None),
        "project_division_ids": getattr(p, 'project_division_ids', None),
        "progress": getattr(p, 'progress', None),
        "date_start": str(getattr(p, 'date_start', None)) if getattr(p, 'date_start', None) else None,
        "date_end": str(getattr(p, 'date_end', None)) if getattr(p, 'date_end', None) else None,
        "date_eta": str(getattr(p, 'date_eta', None)) if getattr(p, 'date_eta', None) else None,
        "date_awarded": str(getattr(p, 'date_awarded', None)) if getattr(p, 'date_awarded', None) else None,
        "address": getattr(p, 'address', None),
        "lat": str(getattr(p, 'lat', None)) if getattr(p, 'lat', None) else None,
        "lng": str(getattr(p, 'lng', None)) if getattr(p, 'lng', None) else None,
        "lead_source": getattr(p, 'lead_source', None),
        "related_client_ids": sorted(
            str(x) for x in (getattr(p, "related_client_ids", None) or []) if x
        )
        or None,
        "awarded_related_client_ids": sorted(_effective_awarded_related_client_ids(p)) or None,
        **_field_brief_audit_snapshot(p),
    }
    
    # Do not allow changing auto-generated code
    if "code" in payload:
        payload.pop("code", None)
    
    # Check if status_label is being updated
    old_status_label = getattr(p, 'status_label', None)
    old_status_id = getattr(p, 'status_id', None)
    status_change_reason = payload.pop("status_reason", None)
    new_status_label = payload.get("status_label")
    
    # If status is changing, update status_changed_at timestamp
    if new_status_label and new_status_label != old_status_label:
        payload["status_changed_at"] = datetime.now(timezone.utc)
        # First transition into Sent to Customer starts the 30/60/90 follow-up clock.
        # Later returns do not move it.
        if (
            _is_sent_to_customer_label(new_status_label)
            and not _is_sent_to_customer_label(old_status_label)
            and not getattr(p, "sent_to_customer_at", None)
        ):
            payload["sent_to_customer_at"] = datetime.now(timezone.utc)
    
    # If status is changing, check if we need to update dates
    if new_status_label and new_status_label != old_status_label:
        # Look up the status setting to check its meta
        status_list = db.query(SettingList).filter(SettingList.name == "project_statuses").first()
        if status_list:
            status_item = db.query(SettingItem).filter(
                SettingItem.list_id == status_list.id,
                SettingItem.label == new_status_label
            ).first()
            if status_item and status_item.meta:
                meta = status_item.meta if isinstance(status_item.meta, dict) else {}
                # If this status sets start date and project doesn't have one yet, set it
                if meta.get("sets_start_date") and not getattr(p, 'date_start', None):
                    payload["date_start"] = datetime.now(timezone.utc)
                # If this status sets end date and project doesn't have one yet, set it
                if meta.get("sets_end_date") and not getattr(p, 'date_end', None):
                    payload["date_end"] = datetime.now(timezone.utc)
    
    # Check if coordinates (lat/lng) are being updated
    old_lat = getattr(p, 'lat', None)
    old_lng = getattr(p, 'lng', None)
    new_lat = payload.get('lat')
    new_lng = payload.get('lng')
    
    # Check if coordinates actually changed
    coordinates_changed = False
    if new_lat is not None or new_lng is not None:
        # Convert to float for comparison if they exist
        if new_lat is not None:
            new_lat = float(new_lat)
        if new_lng is not None:
            new_lng = float(new_lng)
        if old_lat is not None:
            old_lat = float(old_lat)
        if old_lng is not None:
            old_lng = float(old_lng)
        
        # Check if coordinates changed (with small tolerance for floating point)
        if (new_lat is not None and old_lat is None) or (new_lat is None and old_lat is not None):
            coordinates_changed = True
        elif new_lat is not None and old_lat is not None:
            if abs(new_lat - old_lat) > 0.0001:  # ~11 meters tolerance
                coordinates_changed = True
        
        if (new_lng is not None and old_lng is None) or (new_lng is None and old_lng is not None):
            coordinates_changed = True
        elif new_lng is not None and old_lng is not None:
            if abs(new_lng - old_lng) > 0.0001:  # ~11 meters tolerance
                coordinates_changed = True
    
    # Check if project name is being updated (to sync folder name)
    old_name = getattr(p, 'name', None)
    new_name = payload.get('name')
    name_changed = new_name is not None and new_name != old_name
    
    # Handle image_file_object_id update: if user is setting it manually, mark as manually set
    if 'image_file_object_id' in payload:
        # If user is explicitly setting the image, mark it as manually set
        # This prevents auto-updates from proposals
        if payload.get('image_file_object_id') is not None:
            payload['image_manually_set'] = True
        else:
            # If clearing the image, also clear the manually_set flag
            payload['image_manually_set'] = False
    
    # Validate project_division_percentages if provided
    if 'project_division_percentages' in payload:
        percentages = payload.get('project_division_percentages')
        if percentages is not None:
            if not isinstance(percentages, dict):
                raise HTTPException(status_code=400, detail="project_division_percentages must be a dictionary")
            # Calculate sum of percentages
            total = sum(float(v) for v in percentages.values() if v is not None)
            # Allow small tolerance for floating point (0.01%)
            if abs(total - 100.0) > 0.01:
                raise HTTPException(status_code=400, detail=f"Division percentages must total exactly 100%. Current total: {total:.2f}%")
    
    # Handle estimator_ids and backward compatibility with estimator_id
    if 'estimator_ids' in payload:
        estimator_ids = payload.get('estimator_ids')
        # If estimator_ids is provided and is a list with at least one element, 
        # also update estimator_id with the first element for backward compatibility
        if isinstance(estimator_ids, list) and len(estimator_ids) > 0:
            # Validate all IDs are valid UUIDs
            try:
                for eid in estimator_ids:
                    if eid:  # Skip None/empty values
                        uuid.UUID(str(eid))
                payload['estimator_id'] = estimator_ids[0]  # Set first as estimator_id for backward compatibility
            except (ValueError, AttributeError):
                raise HTTPException(status_code=400, detail="estimator_ids must contain valid UUIDs")
        elif estimator_ids is None or (isinstance(estimator_ids, list) and len(estimator_ids) == 0):
            # Clear both fields if empty
            payload['estimator_id'] = None
    elif 'estimator_id' in payload and not hasattr(p, 'estimator_ids') or getattr(p, 'estimator_ids', None) is None:
        # If only estimator_id is provided and estimator_ids doesn't exist, migrate it
        estimator_id = payload.get('estimator_id')
        if estimator_id:
            payload['estimator_ids'] = [estimator_id]
        else:
            payload['estimator_ids'] = []
    elif not hasattr(p, 'estimator_ids') or getattr(p, 'estimator_ids', None) is None:
        # If estimator_ids doesn't exist on project but estimator_id does, migrate it
        old_estimator_id = getattr(p, 'estimator_id', None)
        if old_estimator_id:
            payload['estimator_ids'] = [old_estimator_id]
    
    # Validate related_client_ids if provided
    if "related_client_ids" in payload:
        raw_ids = payload.get("related_client_ids")
        if raw_ids is None:
            payload["related_client_ids"] = None
        elif isinstance(raw_ids, list):
            main_id_str = str(p.client_id) if getattr(p, 'client_id', None) else None
            validated = []
            for cid in raw_ids:
                if not cid:
                    continue
                try:
                    cid_uuid = uuid.UUID(str(cid))
                except ValueError:
                    raise HTTPException(status_code=400, detail=f"Invalid related_client_id: {cid}")
                if str(cid_uuid) == main_id_str:
                    continue  # Exclude main customer
                if db.query(Client).filter(Client.id == cid_uuid).first() is None:
                    raise HTTPException(status_code=400, detail=f"Related client not found: {cid}")
                validated.append(str(cid_uuid))
            payload["related_client_ids"] = validated if validated else None
        else:
            raise HTTPException(status_code=400, detail="related_client_ids must be a list or null")
    
    # Final related IDs after this PATCH (for awarded_* validation)
    if "related_client_ids" in payload:
        _final_related_set = set(str(x) for x in (payload.get("related_client_ids") or []) if x)
    else:
        _final_related_set = set(str(x) for x in (getattr(p, "related_client_ids", None) or []) if x)

    if (
        "related_client_ids" in payload
        and "awarded_related_client_ids" not in payload
        and "awarded_related_client_id" not in payload
    ):
        _cur_aw_list = _effective_awarded_related_client_ids(p)
        _filtered_aw = [x for x in _cur_aw_list if x in _final_related_set]
        payload["awarded_related_client_ids"] = _filtered_aw if _filtered_aw else None
        payload["awarded_related_client_id"] = None

    if "awarded_related_client_ids" in payload:
        _raw_list = payload.get("awarded_related_client_ids")
        if _raw_list is None:
            payload["awarded_related_client_ids"] = None
            payload["awarded_related_client_id"] = None
        elif isinstance(_raw_list, list):
            _validated_aw: list[str] = []
            for cid in _raw_list:
                if not cid:
                    continue
                try:
                    _cid_uuid = uuid.UUID(str(cid))
                except (ValueError, TypeError):
                    raise HTTPException(status_code=400, detail=f"Invalid awarded_related_client_ids entry: {cid}")
                if str(_cid_uuid) not in _final_related_set:
                    raise HTTPException(
                        status_code=400,
                        detail="Awarded customers must be among related customers",
                    )
                if db.query(Client).filter(Client.id == _cid_uuid).first() is None:
                    raise HTTPException(status_code=400, detail=f"Awarded client not found: {cid}")
                _s = str(_cid_uuid)
                if _s not in _validated_aw:
                    _validated_aw.append(_s)
            payload["awarded_related_client_ids"] = _validated_aw if _validated_aw else None
            payload["awarded_related_client_id"] = None
        else:
            raise HTTPException(status_code=400, detail="awarded_related_client_ids must be a list or null")
    elif "awarded_related_client_id" in payload:
        _raw_aw = payload.get("awarded_related_client_id")
        if _raw_aw is None or (isinstance(_raw_aw, str) and not str(_raw_aw).strip()):
            payload["awarded_related_client_ids"] = None
            payload["awarded_related_client_id"] = None
        else:
            try:
                _aw_uuid = uuid.UUID(str(_raw_aw))
            except (ValueError, TypeError):
                raise HTTPException(status_code=400, detail="Invalid awarded_related_client_id")
            if db.query(Client).filter(Client.id == _aw_uuid).first() is None:
                raise HTTPException(status_code=400, detail="Awarded client not found")
            if str(_aw_uuid) not in _final_related_set:
                raise HTTPException(
                    status_code=400,
                    detail="Awarded customer must be one of the related customers",
                )
            payload["awarded_related_client_ids"] = [str(_aw_uuid)]
            payload["awarded_related_client_id"] = None

    if "date_awarded" in payload:
        raw_awarded = payload.get("date_awarded")
        if raw_awarded is None or (isinstance(raw_awarded, str) and not str(raw_awarded).strip()):
            payload["date_awarded"] = None
        else:
            try:
                s = str(raw_awarded).strip()
                if "T" in s or " " in s:
                    payload["date_awarded"] = datetime.fromisoformat(s.replace("Z", "+00:00"))
                else:
                    payload["date_awarded"] = datetime.combine(
                        datetime.strptime(s[:10], "%Y-%m-%d").date(), time.min
                    ).replace(tzinfo=timezone.utc)
            except Exception:
                raise HTTPException(status_code=400, detail="Invalid date_awarded")
    
    billing_keys_in_payload = [k for k in payload if k in _BILLING_PATCH_FIELDS]
    if billing_keys_in_payload:
        _assert_active_project_for_billing(p)
        _normalize_billing_patch(payload)

    _normalize_field_brief_patch(payload)

    payload = sanitize_orm_patch(payload)

    # Update project
    for k, v in payload.items():
        setattr(p, k, v)

    if "awarded_related_client_ids" in payload:
        flag_modified(p, "awarded_related_client_ids")
    if "crew_material_list" in payload:
        flag_modified(p, "crew_material_list")

    # Edit Project Divisions: items priced under a removed division → not approved (original proposal)
    if "project_division_ids" in payload:
        _unapprove_pricing_items_for_divisions_removed_from_project(db, p)

    # Enforce invariant: no on-site lead for a division that does not exist in the project
    dol = getattr(p, "division_onsite_leads", None) or {}
    if isinstance(dol, dict) and dol:
        filtered = sanitize_division_onsite_leads(dol, getattr(p, "project_division_ids", None) or [])
        if filtered != dol:
            p.division_onsite_leads = filtered
            flag_modified(p, "division_onsite_leads")

    db.commit()

    if (
        not getattr(p, "is_bidding", False)
        and (
            str(getattr(p, "status_id", None) or "") != str(old_status_id or "")
            or (getattr(p, "status_label", None) or "") != (old_status_label or "")
        )
    ):
        try:
            from ..services.project_workflow import log_manual_status_change, reopen_completion_report

            reopened_from = log_manual_status_change(
                db,
                p,
                old_status_id=old_status_id,
                old_status_label=old_status_label,
                actor_id=getattr(user, "id", None),
                reason=(str(status_change_reason).strip() or None) if status_change_reason else None,
            )
            db.commit()
            if reopened_from:
                reopen_completion_report(db, p, user, None)
        except Exception:
            db.rollback()

    try:
        from ..services.project_geocoding_service import maybe_schedule_geocoding_after_project_save
        maybe_schedule_geocoding_after_project_save(
            db,
            p,
            payload,
            before_address={
                "address": before_state.get("address"),
                "site_id": before_state.get("site_id"),
            },
            coordinates_changed=coordinates_changed,
        )
    except Exception:
        pass
    
    # If project name changed, update the associated folder name
    if name_changed and new_name:
        try:
            project_folder = db.query(ClientFolder).filter(ClientFolder.project_id == project_id).first()
            if project_folder:
                project_folder.name = new_name.strip()
                db.commit()
        except Exception:
            # If folder update fails, don't fail the project update
            pass
    
    # If coordinates changed, update shifts to use new coordinates
    if coordinates_changed:
        from ..config import settings
        
        # Get final coordinates (use new values if provided, otherwise keep old ones)
        final_lat = new_lat if new_lat is not None else old_lat
        final_lng = new_lng if new_lng is not None else old_lng
        
        # Only update if we have valid coordinates
        if final_lat is not None and final_lng is not None:
            # Get all shifts for this project
            shifts = db.query(Shift).filter(Shift.project_id == project_id).all()
            
            # Update shifts that don't have custom geofences (geofences is None or empty)
            # Clear their geofences so they use the project coordinates in real-time
            updated_count = 0
            for shift in shifts:
                # If shift has no geofences or empty geofences, clear them to use project coordinates
                if not shift.geofences or len(shift.geofences) == 0:
                    # Shift already uses project coordinates, no need to update
                    continue
                
                # Check if shift's geofences match the old project coordinates (within tolerance)
                # If they do, update them to use new coordinates (or clear them to use project in real-time)
                shift_uses_project_coords = False
                if shift.geofences and len(shift.geofences) > 0:
                    for geofence in shift.geofences:
                        if isinstance(geofence, dict):
                            geofence_lat = geofence.get('lat')
                            geofence_lng = geofence.get('lng')
                            if geofence_lat is not None and geofence_lng is not None:
                                # Check if geofence matches old project coordinates (within tolerance)
                                if old_lat is not None and old_lng is not None:
                                    lat_diff = abs(float(geofence_lat) - float(old_lat))
                                    lng_diff = abs(float(geofence_lng) - float(old_lng))
                                    if lat_diff < 0.0001 and lng_diff < 0.0001:
                                        shift_uses_project_coords = True
                                        break
                
                # If shift's geofences match old project coordinates, clear them to use new project coordinates
                if shift_uses_project_coords:
                    shift.geofences = None  # Clear geofences to use project coordinates in real-time
                    shift.updated_at = datetime.now(timezone.utc)
                    updated_count += 1
            
            if updated_count > 0:
                db.commit()
    
    # Create audit log for project update
    try:
        from ..services.audit import create_audit_log, compute_diff
        after_state = {
            "name": getattr(p, 'name', None),
            "project_number": getattr(p, 'project_number', None),
            "status_label": getattr(p, 'status_label', None),
            "estimator_id": str(getattr(p, 'estimator_id', None)) if getattr(p, 'estimator_id', None) else None,
            "estimator_ids": [str(e) for e in (getattr(p, 'estimator_ids', None) or [])] if getattr(p, 'estimator_ids', None) else None,
            "project_admin_id": str(getattr(p, 'project_admin_id', None)) if getattr(p, 'project_admin_id', None) else None,
            "onsite_lead_id": str(getattr(p, 'onsite_lead_id', None)) if getattr(p, 'onsite_lead_id', None) else None,
            "contact_id": str(getattr(p, 'contact_id', None)) if getattr(p, 'contact_id', None) else None,
            "site_id": str(getattr(p, 'site_id', None)) if getattr(p, 'site_id', None) else None,
            "division_ids": getattr(p, 'division_ids', None),
            "project_division_ids": getattr(p, 'project_division_ids', None),
            "progress": getattr(p, 'progress', None),
            "date_start": str(getattr(p, 'date_start', None)) if getattr(p, 'date_start', None) else None,
            "date_end": str(getattr(p, 'date_end', None)) if getattr(p, 'date_end', None) else None,
            "date_eta": str(getattr(p, 'date_eta', None)) if getattr(p, 'date_eta', None) else None,
            "date_awarded": str(getattr(p, 'date_awarded', None)) if getattr(p, 'date_awarded', None) else None,
            "address": getattr(p, 'address', None),
            "lat": str(getattr(p, 'lat', None)) if getattr(p, 'lat', None) else None,
            "lng": str(getattr(p, 'lng', None)) if getattr(p, 'lng', None) else None,
            "lead_source": getattr(p, 'lead_source', None),
            "related_client_ids": sorted(
                str(x) for x in (getattr(p, "related_client_ids", None) or []) if x
            )
            or None,
            "awarded_related_client_ids": sorted(_effective_awarded_related_client_ids(p)) or None,
            **_field_brief_audit_snapshot(p),
        }
        changes = compute_diff(before_state, after_state)
        if changes:  # Only log if there were actual changes
            audit_context: dict = {
                "project_id": str(p.id),
                "changed_fields": list(changes.keys()),
            }
            if "related_client_ids" in changes or "awarded_related_client_ids" in changes:
                rel_summary = _build_related_customers_activity_summary(db, before_state, after_state)
                if rel_summary:
                    audit_context["related_customers_summary"] = rel_summary
            create_audit_log(
                db=db,
                entity_type="project",
                entity_id=str(p.id),
                action="UPDATE",
                actor_id=str(user.id) if user else None,
                actor_role="user",
                source="api",
                changes_json={"before": before_state, "after": after_state},
                context=audit_context,
            )
    except Exception:
        pass  # Don't fail project update if audit log fails
    
    return {"status": "ok"}


@router.post("/{project_id}/change-owner")
def change_project_owner_endpoint(
    project_id: str,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    """Atomically change primary customer (project owner) with site/contact and folder move."""
    try:
        uuid.UUID(str(project_id))
    except ValueError:
        raise HTTPException(status_code=404, detail="Invalid project ID format")

    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_write(user, p)
    if not can_change_project_owner(user, getattr(p, "business_line", None)):
        raise HTTPException(status_code=403, detail="Forbidden")

    before_client_id = str(p.client_id) if getattr(p, "client_id", None) else None
    before_site_id = str(p.site_id) if getattr(p, "site_id", None) else None
    before_contact_id = str(p.contact_id) if getattr(p, "contact_id", None) else None
    before_related = sorted(str(x) for x in (getattr(p, "related_client_ids", None) or []) if x) or None
    before_awarded = sorted(_effective_awarded_related_client_ids(p)) or None

    audit_meta = change_project_owner(db, p, payload or {})
    db.commit()
    db.refresh(p)

    try:
        from ..services.audit import create_audit_log, compute_diff

        after_state = {
            "client_id": str(p.client_id) if p.client_id else None,
            "site_id": str(p.site_id) if getattr(p, "site_id", None) else None,
            "contact_id": str(p.contact_id) if getattr(p, "contact_id", None) else None,
            "related_client_ids": sorted(
                str(x) for x in (getattr(p, "related_client_ids", None) or []) if x
            )
            or None,
            "awarded_related_client_ids": sorted(_effective_awarded_related_client_ids(p)) or None,
        }
        before_state = {
            "client_id": before_client_id,
            "site_id": before_site_id,
            "contact_id": before_contact_id,
            "related_client_ids": before_related,
            "awarded_related_client_ids": before_awarded,
        }
        diff = compute_diff(before_state, after_state)
        create_audit_log(
            db=db,
            entity_type="project",
            entity_id=str(p.id),
            action="UPDATE",
            actor_id=str(user.id) if user else None,
            actor_role="user",
            source="change-owner",
            changes_json={"before": before_state, "after": after_state},
            context={
                "project_id": str(p.id),
                "source": "change-owner",
                "old_client_name": audit_meta.get("old_client_name"),
                "new_client_name": audit_meta.get("new_client_name"),
                "resync_billing_from_client": audit_meta.get("resync_billing_from_client"),
                "changed_fields": list(diff.keys()) if isinstance(diff, dict) else [],
            },
        )
    except Exception:
        pass

    return get_project(project_id=str(p.id), sign_inspection_id=None, db=db, user=user)


@router.post("/{project_id}/billing/sync-from-client")
def sync_project_billing_from_client(
    project_id: str,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_write(user, p)
    _assert_active_project_for_billing(p)
    if not getattr(p, "client_id", None):
        raise HTTPException(status_code=400, detail="Project has no linked customer")
    client_row = db.query(Client).filter(Client.id == p.client_id).first()
    if not client_row:
        raise HTTPException(status_code=404, detail="Customer not found")
    apply_billing_snapshot_to_project(p, client_row)
    db.commit()
    db.refresh(p)
    return {
        **project_billing_response_fields(p),
        "billing_differs_from_customer": False,
    }


@router.delete("/{project_id}")
def delete_project(project_id: str, db: Session = Depends(get_db), user=Depends(get_current_user)):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        return {"status": "ok"}
    _assert_project_line_write(user, p)
    
    # Capture project info before soft delete for audit log
    project_info = {
        "name": getattr(p, 'name', None),
        "code": getattr(p, 'code', None),
        "client_id": str(getattr(p, 'client_id', None)) if getattr(p, 'client_id', None) else None,
        "is_bidding": getattr(p, 'is_bidding', False),
        "status_label": getattr(p, 'status_label', None),
    }
    
    # Soft delete: mark as deleted instead of removing the row
    from datetime import timezone
    p.deleted_at = datetime.now(timezone.utc)
    p.deleted_by_id = user.id
    db.commit()
    
    # Create audit log for project deletion
    try:
        from ..services.audit import create_audit_log
        create_audit_log(
            db=db,
            entity_type="project",
            entity_id=project_id,
            action="DELETE",
            actor_id=str(user.id) if user else None,
            actor_role="user",
            source="api",
            changes_json={"deleted_project": project_info, "soft_delete": True},
            context={
                "project_id": project_id,
                "project_name": project_info.get("name"),
                "was_bidding": project_info.get("is_bidding"),
            }
        )
    except Exception:
        pass  # Don't fail if audit log fails
    
    return {"status": "ok"}


@router.post("/{project_id}/purge")
def purge_project(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin")),
):
    """Admin-only: permanently erase a project, its files, and related history."""
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    from ..services.project_purge import purge_project_permanently

    actor_id = str(user.id) if user else None
    info = purge_project_permanently(db, project)
    try:
        from ..services.audit import create_audit_log

        create_audit_log(
            db=db,
            entity_type="project",
            entity_id=project_id,
            action="DELETE",
            actor_id=actor_id,
            actor_role="admin",
            source="api",
            changes_json={"purged_project": info, "permanent_purge": True},
            context={
                "project_id": project_id,
                "project_name": info.get("name"),
                "was_bidding": info.get("is_bidding"),
            },
        )
    except Exception:
        pass
    return {"status": "ok", "files_removed": info.get("files_removed", 0)}


@router.post("/{project_id}/restore")
def restore_project(project_id: str, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Restore a soft-deleted project (admin or project write permission)."""
    p = db.query(Project).filter(Project.id == project_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_write(user, p)
    if getattr(p, "deleted_at", None) is None:
        return {"status": "ok", "message": "Project is not deleted"}
    p.deleted_at = None
    p.deleted_by_id = None
    db.commit()
    try:
        from ..services.audit import create_audit_log
        create_audit_log(
            db=db,
            entity_type="project",
            entity_id=project_id,
            action="RESTORE",
            actor_id=str(user.id) if user else None,
            actor_role="user",
            source="api",
            changes_json={"restored": True},
            context={"project_name": getattr(p, "name", None)},
        )
    except Exception:
        pass
    return {"status": "ok", "message": "Project restored"}


@router.post("/{project_id}/duplicate")
def duplicate_project(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Admin or users:write only. Deep copy with new MK code (see project_duplicate.duplicate_project_deep)."""
    if not _has_permission(user, "users:write"):
        raise HTTPException(status_code=403, detail="Forbidden")
    src = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not src:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_write(user, src)
    new_id = duplicate_project_deep(db, src, user)
    return {"id": str(new_id)}


# ---- Files scoped to Project ----
@router.get("/{project_id}/folders")
def list_project_folders(
    project_id: str,
    category: Optional[str] = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _=Depends(require_permissions("business:projects:files:read", "business:projects:files:write")),
):
    """List subfolders for a project. Optional category filter (e.g. drawings, bid-documents)."""
    proj = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_read(user, proj)
    try:
        ensure_rm_pictures_default_folders(db, proj)
    except Exception:
        pass
    q = db.query(ProjectFolder).filter(ProjectFolder.project_id == project_id)
    if category is not None and category != "":
        q = q.filter(ProjectFolder.category == category)
    rows = q.order_by(ProjectFolder.sort_index.asc(), ProjectFolder.name.asc()).all()
    out = []
    for f in rows:
        if not has_project_files_category_permission(user, f.category, action="read", project=proj):
            continue
        out.append({
            "id": str(f.id),
            "name": f.name,
            "category": f.category,
            "parent_id": str(f.parent_id) if f.parent_id else None,
            "sort_index": f.sort_index,
            "created_at": f.created_at.isoformat() if f.created_at else None,
        })
    return out


@router.post("/{project_id}/folders")
def create_project_folder(
    project_id: str,
    payload: dict,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _=Depends(require_permissions("business:projects:files:write")),
):
    """Create a subfolder inside a project file category. Body: name, category, parent_id (optional)."""
    proj = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_write(user, proj)
    name = (payload.get("name") or "").strip()
    category = (payload.get("category") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Folder name required")
    if not category:
        raise HTTPException(status_code=400, detail="Category required")
    if not has_project_files_category_permission(user, category, action="write", project=proj):
        raise HTTPException(status_code=403, detail="Forbidden")
    parent_id = None
    if payload.get("parent_id"):
        try:
            parent_id = uuid.UUID(str(payload["parent_id"]))
            parent = db.query(ProjectFolder).filter(
                ProjectFolder.id == parent_id,
                ProjectFolder.project_id == project_id,
                ProjectFolder.category == category,
            ).first()
            if not parent:
                raise HTTPException(status_code=400, detail="Parent folder not found or category mismatch")
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid parent_id")
    folder = ProjectFolder(project_id=proj.id, category=category, parent_id=parent_id, name=name)
    db.add(folder)
    db.commit()
    db.refresh(folder)

    try:
        from ..services.audit import create_audit_log
        create_audit_log(
            db=db,
            entity_type="project_folder",
            entity_id=str(folder.id),
            action="CREATE",
            actor_id=str(user.id) if user else None,
            actor_role="user",
            source="api",
            changes_json={
                "name": folder.name,
                "category": folder.category,
                "parent_id": str(folder.parent_id) if folder.parent_id else None,
            },
            context={
                "project_id": project_id,
                "folder_name": folder.name,
            }
        )
    except Exception:
        pass

    return {"id": str(folder.id), "name": folder.name, "category": folder.category, "parent_id": str(folder.parent_id) if folder.parent_id else None}


@router.put("/{project_id}/folders/{folder_id}")
def update_project_folder(
    project_id: str,
    folder_id: str,
    payload: dict,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _=Depends(require_permissions("business:projects:files:write")),
):
    """Update folder name, parent, or category. Body: name (optional), parent_id (optional), category (optional). When category is changed, all files in the folder are updated to the new category."""
    proj = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_write(user, proj)
    try:
        fid = uuid.UUID(str(folder_id))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid folder id")
    folder = db.query(ProjectFolder).filter(ProjectFolder.id == fid, ProjectFolder.project_id == project_id).first()
    if not folder:
        raise HTTPException(status_code=404, detail="Folder not found")
    if not has_project_files_category_permission(user, folder.category, action="write", project=proj):
        raise HTTPException(status_code=403, detail="Forbidden")
    before_state = {
        "name": folder.name,
        "category": folder.category,
        "parent_id": str(folder.parent_id) if folder.parent_id else None,
    }
    if "name" in payload:
        name = (payload.get("name") or "").strip()
        if not name:
            raise HTTPException(status_code=400, detail="Folder name required")
        folder.name = name
    if "parent_id" in payload:
        parent_val = payload.get("parent_id")
        if parent_val is None or parent_val == "":
            folder.parent_id = None
        else:
            try:
                pid = uuid.UUID(str(parent_val))
                if pid == folder.id:
                    raise HTTPException(status_code=400, detail="Folder cannot be its own parent")
                parent = db.query(ProjectFolder).filter(
                    ProjectFolder.id == pid,
                    ProjectFolder.project_id == project_id,
                    ProjectFolder.category == folder.category,
                ).first()
                if not parent:
                    raise HTTPException(status_code=400, detail="Parent folder not found or category mismatch")
                # Prevent cycles: parent must not be a descendant of folder
                check = pid
                while check:
                    if check == folder.id:
                        raise HTTPException(status_code=400, detail="Cannot create folder cycle")
                    p = db.query(ProjectFolder).filter(ProjectFolder.id == check).first()
                    check = p.parent_id if p else None
                folder.parent_id = pid
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid parent_id")
    if "category" in payload:
        new_category = (payload.get("category") or "").strip()
        if not new_category:
            raise HTTPException(status_code=400, detail="Category required")
        if new_category != folder.category:
            if not has_project_files_category_permission(user, new_category, action="write", project=proj):
                raise HTTPException(status_code=403, detail="Forbidden")
            # Update this folder and all descendant folders and their files to the new category
            def update_folder_and_descendants(folder_id_uuid):
                db.query(ProjectFolder).filter(ProjectFolder.id == folder_id_uuid).update(
                    {ProjectFolder.category: new_category},
                    synchronize_session="fetch"
                )
                db.query(ClientFile).filter(ClientFile.folder_id == folder_id_uuid).update(
                    {ClientFile.category: new_category},
                    synchronize_session="fetch"
                )
                for child in db.query(ProjectFolder).filter(ProjectFolder.parent_id == folder_id_uuid).all():
                    update_folder_and_descendants(child.id)
            update_folder_and_descendants(folder.id)
    db.commit()

    try:
        from ..services.audit import create_audit_log, compute_diff
        after_state = {
            "name": folder.name,
            "category": folder.category,
            "parent_id": str(folder.parent_id) if folder.parent_id else None,
        }
        diff = compute_diff(before_state, after_state)
        if diff:
            create_audit_log(
                db=db,
                entity_type="project_folder",
                entity_id=str(folder.id),
                action="UPDATE",
                actor_id=str(user.id) if user else None,
                actor_role="user",
                source="api",
                changes_json={"before": before_state, "after": after_state},
                context={
                    "project_id": project_id,
                    "folder_name": folder.name,
                }
            )
    except Exception:
        pass

    return {"status": "ok"}


@router.delete("/{project_id}/folders/{folder_id}")
def delete_project_folder(
    project_id: str,
    folder_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _=Depends(require_permissions("business:projects:files:write")),
):
    """Delete a folder only if it has no files and no subfolders."""
    proj = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_write(user, proj)
    try:
        fid = uuid.UUID(str(folder_id))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid folder id")
    folder = db.query(ProjectFolder).filter(ProjectFolder.id == fid, ProjectFolder.project_id == project_id).first()
    if not folder:
        raise HTTPException(status_code=404, detail="Folder not found")
    if not has_project_files_category_permission(user, folder.category, action="write", project=proj):
        raise HTTPException(status_code=403, detail="Forbidden")
    # Check for subfolders
    subfolders = db.query(ProjectFolder).filter(ProjectFolder.parent_id == fid).count()
    if subfolders > 0:
        raise HTTPException(status_code=400, detail="Folder has subfolders; remove them first")
    # Check for files (ClientFile with folder_id and FileObject.project_id = project_id)
    file_count = (
        db.query(ClientFile)
        .join(FileObject, ClientFile.file_object_id == FileObject.id)
        .filter(
            ClientFile.folder_id == fid,
            FileObject.project_id == project_id,
            ClientFile.deleted_at.is_(None),
        )
        .count()
    )
    if file_count > 0:
        raise HTTPException(status_code=400, detail="Folder is not empty; move or delete files first")
    folder_info = {
        "name": folder.name,
        "category": folder.category,
        "parent_id": str(folder.parent_id) if folder.parent_id else None,
    }
    db.delete(folder)
    db.commit()

    try:
        from ..services.audit import create_audit_log
        create_audit_log(
            db=db,
            entity_type="project_folder",
            entity_id=folder_id,
            action="DELETE",
            actor_id=str(user.id) if user else None,
            actor_role="user",
            source="api",
            changes_json={"deleted_folder": folder_info},
            context={
                "project_id": project_id,
                "folder_name": folder_info.get("name"),
            }
        )
    except Exception:
        pass

    return {"status": "ok"}


def _serialize_project_member_row(db: Session, row: ProjectMember, creator_id: Optional[uuid.UUID]) -> dict:
    member_user = (
        db.query(User, EmployeeProfile)
        .outerjoin(EmployeeProfile, EmployeeProfile.user_id == User.id)
        .filter(User.id == row.user_id)
        .first()
    )
    user_obj = member_user[0] if member_user else None
    profile_obj = member_user[1] if member_user else None
    full_name = " ".join(
        [x for x in [getattr(profile_obj, "first_name", None), getattr(profile_obj, "last_name", None)] if x]
    ).strip()
    display_name = (
        (getattr(profile_obj, "preferred_name", None) or "").strip()
        or full_name
        or (getattr(user_obj, "username", None) or "")
    )
    return {
        "id": str(row.id),
        "user_id": str(row.user_id),
        "name": display_name or str(row.user_id),
        "username": getattr(user_obj, "username", None) if user_obj else None,
        "member_role": getattr(row, "member_role", None),
        "is_creator": bool(creator_id and row.user_id == creator_id),
        "created_at": row.created_at.isoformat() if getattr(row, "created_at", None) else None,
    }


@router.get("/{project_id}/members")
def list_project_members(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    proj = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_read(user, proj)
    rows = (
        db.query(ProjectMember)
        .filter(ProjectMember.project_id == proj.id)
        .order_by(ProjectMember.created_at.asc())
        .all()
    )
    return [_serialize_project_member_row(db, row, getattr(proj, "created_by_user_id", None)) for row in rows]


@router.post("/{project_id}/members")
def add_project_member(
    project_id: str,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    proj = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_read(user, proj)
    if not can_manage_project_members(user, getattr(proj, "business_line", None)):
        raise HTTPException(status_code=403, detail="Forbidden")

    raw_user_id = payload.get("user_id")
    if not raw_user_id:
        raise HTTPException(status_code=400, detail="user_id is required")
    try:
        member_user_id = uuid.UUID(str(raw_user_id))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid user_id")

    target_user = db.query(User).filter(User.id == member_user_id, User.is_active.is_(True)).first()
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found")

    existing = (
        db.query(ProjectMember)
        .filter(ProjectMember.project_id == proj.id, ProjectMember.user_id == member_user_id)
        .first()
    )
    if existing:
        return _serialize_project_member_row(db, existing, getattr(proj, "created_by_user_id", None))

    row = ProjectMember(
        project_id=proj.id,
        user_id=member_user_id,
        member_role=(payload.get("member_role") or None),
        added_by_user_id=user.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)

    if member_user_id != user.id:
        try:
            from ..services.notifications import create_notification

            is_rm = getattr(proj, "business_line", None) == BUSINESS_LINE_REPAIRS_MAINTENANCE
            is_opportunity = bool(getattr(proj, "is_bidding", False))
            if is_rm:
                link = f"/rm-opportunities/{proj.id}" if is_opportunity else f"/rm-projects/{proj.id}"
            else:
                link = f"/opportunities/{proj.id}" if is_opportunity else f"/projects/{proj.id}"
            name = str(proj.name or proj.code or "Project")
            kind = "opportunity" if is_opportunity else "project"
            create_notification(
                db,
                str(member_user_id),
                "push",
                template_key="project_team_added",
                payload_json={
                    "title": "Added to project team",
                    "message": f"You were added to the team on {kind} {name}.",
                    "link": link,
                    "read": False,
                    "type": "project_team",
                    "metadata": {
                        "project_id": str(proj.id),
                        "added_by_user_id": str(user.id),
                    },
                },
            )
        except Exception:
            logging.getLogger(__name__).exception(
                "Project team add notification failed project_id=%s user_id=%s",
                proj.id,
                member_user_id,
            )

    return _serialize_project_member_row(db, row, getattr(proj, "created_by_user_id", None))


@router.delete("/{project_id}/members/{member_user_id}")
def remove_project_member(
    project_id: str,
    member_user_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    proj = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_read(user, proj)
    if not can_manage_project_members(user, getattr(proj, "business_line", None)):
        raise HTTPException(status_code=403, detail="Forbidden")
    try:
        member_uid = uuid.UUID(str(member_user_id))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid user id")

    row = (
        db.query(ProjectMember)
        .filter(ProjectMember.project_id == proj.id, ProjectMember.user_id == member_uid)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Member not found")
    db.delete(row)
    db.commit()
    return {"status": "ok"}


def _load_project_for_reminders(db: Session, project_id: str, user: User) -> Project:
    proj = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_visible(user, proj)
    return proj


def _project_favorited_by_user_filter(user_id):
    """Filter to projects the user has favorited."""
    return Project.id.in_(
        select(ProjectFavorite.project_id).where(ProjectFavorite.user_id == user_id)
    )


def _favorited_project_id_set(db: Session, user_id, project_ids: list) -> set[str]:
    if not project_ids:
        return set()
    rows = (
        db.query(ProjectFavorite.project_id)
        .filter(ProjectFavorite.user_id == user_id, ProjectFavorite.project_id.in_(project_ids))
        .all()
    )
    return {str(r[0]) for r in rows}


@router.post("/{project_id}/favorite")
def add_project_favorite(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        pid = uuid.UUID(str(project_id))
    except ValueError:
        raise HTTPException(status_code=404, detail="Invalid project ID format")
    proj = db.query(Project).filter(Project.id == pid, Project.deleted_at.is_(None)).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_read(user, proj)
    existing = (
        db.query(ProjectFavorite)
        .filter(ProjectFavorite.user_id == user.id, ProjectFavorite.project_id == proj.id)
        .first()
    )
    if not existing:
        db.add(ProjectFavorite(user_id=user.id, project_id=proj.id))
        db.commit()
    return {"favorited": True}


@router.delete("/{project_id}/favorite")
def remove_project_favorite(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        pid = uuid.UUID(str(project_id))
    except ValueError:
        raise HTTPException(status_code=404, detail="Invalid project ID format")
    proj = db.query(Project).filter(Project.id == pid, Project.deleted_at.is_(None)).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_read(user, proj)
    row = (
        db.query(ProjectFavorite)
        .filter(ProjectFavorite.user_id == user.id, ProjectFavorite.project_id == proj.id)
        .first()
    )
    if row:
        db.delete(row)
        db.commit()
    return {"favorited": False}


@router.get("/{project_id}/start-reminders")
def list_project_start_reminders(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from ..services.project_start_reminders import serialize_reminder

    proj = _load_project_for_reminders(db, project_id, user)
    rows = (
        db.query(ProjectStartReminder)
        .filter(ProjectStartReminder.project_id == proj.id)
        .order_by(ProjectStartReminder.created_at.asc())
        .all()
    )
    return [serialize_reminder(row, proj) for row in rows]


@router.post("/{project_id}/start-reminders")
def create_project_start_reminder(
    project_id: str,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from ..services.project_start_reminders import (
        all_occurrences_past,
        compute_window_and_occurrences,
        project_anchor_date,
        serialize_reminder,
        validate_reminder_fields,
        _today,
    )

    proj = _load_project_for_reminders(db, project_id, user)
    _assert_project_line_write(user, proj)

    try:
        fields = validate_reminder_fields(payload or {}, partial=False)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    is_active = bool(fields.get("is_active", True))
    anchor = project_anchor_date(proj)
    start_mode = fields.get("start_mode", "relative")
    if is_active and (start_mode == "absolute" or anchor):
        tmp = ProjectStartReminder(
            project_id=proj.id,
            recipient_user_ids=fields["recipient_user_ids"],
            anchor=fields.get("anchor", "date_start"),
            start_mode=start_mode,
            absolute_start_date=fields.get("absolute_start_date"),
            offset_direction=fields.get("offset_direction", "before"),
            offset_unit=fields.get("offset_unit", "days"),
            offset_value=fields.get("offset_value", 0),
            recurrence=fields["recurrence"],
            recurrence_interval=fields.get("recurrence_interval"),
            ends=fields["ends"],
            end_count=fields.get("end_count"),
            end_date=fields.get("end_date"),
            send_time_local=fields.get("send_time_local", "08:00"),
            timezone=fields.get("timezone", "America/Vancouver"),
            message=fields.get("message"),
            is_active=True,
        )
        _ws, _we, occurrences = compute_window_and_occurrences(tmp, anchor)
        if all_occurrences_past(occurrences, _today(tmp.timezone)):
            raise HTTPException(
                status_code=400,
                detail="All reminder dates are in the past. Save as paused or adjust the schedule.",
            )

    row = ProjectStartReminder(
        project_id=proj.id,
        recipient_user_ids=fields["recipient_user_ids"],
        anchor=fields.get("anchor", "date_start"),
        start_mode=start_mode,
        absolute_start_date=fields.get("absolute_start_date"),
        offset_direction=fields.get("offset_direction", "before"),
        offset_unit=fields.get("offset_unit", "days"),
        offset_value=fields.get("offset_value", 0),
        recurrence=fields["recurrence"],
        recurrence_interval=fields.get("recurrence_interval"),
        ends=fields["ends"],
        end_count=fields.get("end_count"),
        end_date=fields.get("end_date"),
        send_time_local=fields.get("send_time_local", "08:00"),
        timezone=fields.get("timezone", "America/Vancouver"),
        message=fields.get("message"),
        is_active=is_active,
        created_by_user_id=user.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return serialize_reminder(row, proj)


@router.patch("/{project_id}/start-reminders/{reminder_id}")
def update_project_start_reminder(
    project_id: str,
    reminder_id: str,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from ..services.project_start_reminders import (
        all_occurrences_past,
        compute_window_and_occurrences,
        project_anchor_date,
        serialize_reminder,
        validate_reminder_fields,
        _today,
    )

    proj = _load_project_for_reminders(db, project_id, user)
    _assert_project_line_write(user, proj)

    try:
        rid = uuid.UUID(str(reminder_id))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid reminder id")

    row = (
        db.query(ProjectStartReminder)
        .filter(ProjectStartReminder.id == rid, ProjectStartReminder.project_id == proj.id)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Reminder not found")

    try:
        fields = validate_reminder_fields(payload or {}, partial=True)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    for key, value in fields.items():
        if key == "anchor":
            continue
        setattr(row, key, value)

    will_be_active = bool(row.is_active)
    anchor = project_anchor_date(proj)
    if will_be_active and anchor:
        _ws, _we, occurrences = compute_window_and_occurrences(row, anchor)
        if all_occurrences_past(occurrences, _today(row.timezone or "America/Vancouver")):
            raise HTTPException(
                status_code=400,
                detail="All reminder dates are in the past. Pause the reminder or adjust the schedule.",
            )

    row.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return serialize_reminder(row, proj)


@router.delete("/{project_id}/start-reminders/{reminder_id}")
def delete_project_start_reminder(
    project_id: str,
    reminder_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    proj = _load_project_for_reminders(db, project_id, user)
    _assert_project_line_write(user, proj)

    try:
        rid = uuid.UUID(str(reminder_id))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid reminder id")

    row = (
        db.query(ProjectStartReminder)
        .filter(ProjectStartReminder.id == rid, ProjectStartReminder.project_id == proj.id)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Reminder not found")
    db.delete(row)
    db.commit()
    return {"status": "ok"}


@router.get("/{project_id}/files")
def list_project_files(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _=Depends(require_permissions("business:projects:files:read", "business:projects:files:write")),
):
    from ..services.warranty_review import user_can_warranty_review_read

    proj = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_read(user, proj)
    rows = (
        db.query(ClientFile, FileObject)
        .join(FileObject, FileObject.id == ClientFile.file_object_id)
        .filter(ClientFile.client_id == proj.client_id, ClientFile.deleted_at.is_(None))
        .order_by(ClientFile.uploaded_at.desc())
        .all()
    )
    visible_pairs = []
    for cf, fo in rows:
        if str(getattr(fo, "project_id", "") or "") != str(project_id):
            continue
        # Category-level permission filter (default allow-all if config not set)
        cat = getattr(cf, "category", None)
        if not has_project_files_category_permission(user, cat, action="read", project=proj):
            # Document Creator gallery originals/edited use document-creator* categories.
            if not (
                str(cat or "").strip().lower().startswith("document-creator")
                and (
                    _has_project_feature_permission(
                        user, getattr(proj, "business_line", None), "documents", "read"
                    )
                    or (
                        user_can_warranty_review_read(user, proj)
                        and _has_project_feature_permission(
                            user, BUSINESS_LINE_REPAIRS_MAINTENANCE, "documents", "read"
                        )
                    )
                )
            ):
                continue
        visible_pairs.append((cf, fo))

    from ..services.fieldwork_files import batch_fieldwork_file_meta

    fw_meta = batch_fieldwork_file_meta(db, project_id=proj.id, pairs=visible_pairs)

    out = []
    for cf, fo in visible_pairs:
        ct = getattr(fo, 'content_type', None)
        name = cf.original_name or cf.key or ''
        ext = (name.rsplit('.', 1)[-1] if '.' in name else '').lower()
        is_img_ext = ext in { 'png','jpg','jpeg','webp','gif','bmp','heic','heif' }
        is_image = (ct or '').startswith('image/') or is_img_ext
        item = {
            "id": str(cf.id),
            "file_object_id": str(cf.file_object_id),
            "category": cf.category,
            "folder_id": str(cf.folder_id) if getattr(cf, "folder_id", None) else None,
            "key": cf.key,
            "original_name": cf.original_name,
            "notes": getattr(cf, "notes", None),
            "uploaded_at": cf.uploaded_at.isoformat() if cf.uploaded_at else None,
            "content_type": ct,
            "is_image": is_image,
        }
        meta = fw_meta.get(str(cf.id))
        if meta:
            item["fieldwork"] = meta
            item["needs_classification"] = bool(meta.get("needs_classification"))
        out.append(item)
    return out


@router.get("/{project_id}/files/deleted")
def list_deleted_project_files(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin")),
):
    """Admin-only: project files soft-deleted from the Files tab (pending permanent purge)."""
    proj = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_read(user, proj)
    out = []
    for cf, fo in _deleted_project_file_rows(db, proj, project_id):
        ct = getattr(fo, "content_type", None)
        name = cf.original_name or cf.key or ""
        ext = (name.rsplit(".", 1)[-1] if "." in name else "").lower()
        is_img_ext = ext in {"png", "jpg", "jpeg", "webp", "gif", "bmp", "heic", "heif"}
        is_image = (ct or "").startswith("image/") or is_img_ext
        out.append(
            {
                "id": str(cf.id),
                "file_object_id": str(cf.file_object_id),
                "category": cf.category,
                "folder_id": str(cf.folder_id) if getattr(cf, "folder_id", None) else None,
                "key": cf.key,
                "original_name": cf.original_name,
                "uploaded_at": cf.uploaded_at.isoformat() if cf.uploaded_at else None,
                "deleted_at": cf.deleted_at.isoformat() if cf.deleted_at else None,
                "deleted_by_id": str(cf.deleted_by_id) if getattr(cf, "deleted_by_id", None) else None,
                "content_type": ct,
                "is_image": is_image,
            }
        )
    return out


@router.post("/{project_id}/files/deleted/{file_id}/restore")
def restore_deleted_project_file(
    project_id: str,
    file_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin")),
):
    """Admin-only: clear soft-delete so the file appears again in the project library."""
    proj = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_write(user, proj)
    try:
        fid = uuid.UUID(str(file_id))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid file id")
    cf = db.query(ClientFile).filter(ClientFile.id == fid, ClientFile.client_id == proj.client_id).first()
    if not cf or cf.deleted_at is None:
        raise HTTPException(status_code=404, detail="Deleted file not found")
    fo = db.query(FileObject).filter(FileObject.id == cf.file_object_id).first()
    if not fo or str(getattr(fo, "project_id", "") or "") != str(project_id):
        raise HTTPException(status_code=404, detail="Deleted file not found in project")
    file_info = {
        "file_name": getattr(cf, "original_name", None) or getattr(cf, "key", None),
        "category": getattr(cf, "category", None),
    }
    cf.deleted_at = None
    cf.deleted_by_id = None
    db.commit()
    try:
        from ..services.audit import create_audit_log

        create_audit_log(
            db=db,
            entity_type="project_file",
            entity_id=file_id,
            action="RESTORE",
            actor_id=str(user.id) if user else None,
            actor_role="admin",
            source="api",
            changes_json={"restored_file": file_info},
            context={"project_id": project_id, "file_name": file_info.get("file_name")},
        )
    except Exception:
        pass
    return {"status": "ok", "id": str(cf.id)}


def _permanently_purge_deleted_project_client_file(
    db: Session,
    project_id: str,
    proj: Project,
    cf: ClientFile,
) -> dict:
    """Remove a soft-deleted project file row and its blob when unreferenced. Does not commit."""
    if cf.deleted_at is None or str(getattr(cf, "client_id", "") or "") != str(proj.client_id):
        raise HTTPException(status_code=404, detail="Deleted file not found")
    fo = db.query(FileObject).filter(FileObject.id == cf.file_object_id).first()
    if not fo or str(getattr(fo, "project_id", "") or "") != str(project_id):
        raise HTTPException(status_code=404, detail="Deleted file not found")

    from ..services.fieldwork_files import (
        assert_client_file_not_protected_fieldwork_evidence,
        file_object_referenced_by_fieldwork,
    )

    assert_client_file_not_protected_fieldwork_evidence(db, cf, action="delete")
    if file_object_referenced_by_fieldwork(db, fo.id):
        raise HTTPException(
            status_code=409,
            detail=(
                "This file is still linked to a Fieldwork photo observation. "
                "Remove the observation from an editable report before permanently deleting storage."
            ),
        )

    fo_id = fo.id
    file_info = {
        "id": str(cf.id),
        "file_name": getattr(cf, "original_name", None) or getattr(cf, "key", None),
        "category": getattr(cf, "category", None),
        "permanent": True,
    }
    db.delete(cf)
    db.flush()
    _try_remove_orphan_file_object(db, fo_id)
    return file_info


def _deleted_project_file_rows(db: Session, proj: Project, project_id: str):
    rows = (
        db.query(ClientFile, FileObject)
        .join(FileObject, FileObject.id == ClientFile.file_object_id)
        .filter(ClientFile.client_id == proj.client_id, ClientFile.deleted_at.isnot(None))
        .order_by(ClientFile.deleted_at.desc())
        .all()
    )
    return [(cf, fo) for cf, fo in rows if str(getattr(fo, "project_id", "") or "") == str(project_id)]


@router.delete("/{project_id}/files/deleted/{file_id}")
def permanently_delete_project_file_admin(
    project_id: str,
    file_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin")),
):
    """Admin-only: remove soft-deleted file row and blob storage when unreferenced."""
    proj = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_read(user, proj)
    try:
        fid = uuid.UUID(str(file_id))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid file id")
    cf = db.query(ClientFile).filter(ClientFile.id == fid, ClientFile.client_id == proj.client_id).first()
    if not cf or cf.deleted_at is None:
        raise HTTPException(status_code=404, detail="Deleted file not found")
    file_info = _permanently_purge_deleted_project_client_file(db, project_id, proj, cf)
    db.commit()
    try:
        from ..services.audit import create_audit_log

        create_audit_log(
            db=db,
            entity_type="project_file",
            entity_id=file_id,
            action="DELETE",
            actor_id=str(user.id) if user else None,
            actor_role="admin",
            source="api",
            changes_json={"deleted_file": file_info, "permanent_purge": True},
            context={"project_id": project_id, "file_name": file_info.get("file_name")},
        )
    except Exception:
        pass
    return {"status": "ok"}


@router.post("/{project_id}/files/deleted/purge-all")
def purge_all_deleted_project_files(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin")),
):
    """Admin-only: permanently purge every soft-deleted file on this project.

    Files still used as Fieldwork evidence are skipped and reported.
    """
    proj = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_read(user, proj)

    purged: list[dict] = []
    skipped: list[dict] = []
    for cf, _fo in _deleted_project_file_rows(db, proj, project_id):
        name = getattr(cf, "original_name", None) or getattr(cf, "key", None)
        try:
            with db.begin_nested():
                file_info = _permanently_purge_deleted_project_client_file(db, project_id, proj, cf)
            purged.append(file_info)
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
            skipped.append({"id": str(cf.id), "name": name, "detail": detail})
        except Exception:
            skipped.append({"id": str(cf.id), "name": name, "detail": "Could not purge this file"})

    db.commit()
    if purged:
        try:
            from ..services.audit import create_audit_log

            create_audit_log(
                db=db,
                entity_type="project",
                entity_id=project_id,
                action="DELETE",
                actor_id=str(user.id) if user else None,
                actor_role="admin",
                source="api",
                changes_json={
                    "permanent_purge_all": True,
                    "purged_count": len(purged),
                    "skipped_count": len(skipped),
                    "purged_files": [
                        {"id": row.get("id"), "file_name": row.get("file_name")} for row in purged[:50]
                    ],
                },
                context={"project_id": project_id},
            )
        except Exception:
            pass
    return {
        "status": "ok",
        "purged": len(purged),
        "skipped": len(skipped),
        "skipped_files": skipped,
    }


@router.post("/{project_id}/files")
def attach_project_file(
    project_id: str,
    file_object_id: str,
    category: Optional[str] = None,
    original_name: Optional[str] = None,
    folder_id: Optional[str] = None,
    related_warranty_id: Optional[str] = None,
    related_warranty_claim_id: Optional[str] = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _=Depends(require_permissions("business:projects:files:write")),
):
    proj = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_write(user, proj)
    # If folder_id is provided, category is taken from the folder and must have write permission
    if folder_id:
        try:
            fid = uuid.UUID(str(folder_id))
            folder = db.query(ProjectFolder).filter(ProjectFolder.id == fid, ProjectFolder.project_id == project_id).first()
            if not folder:
                raise HTTPException(status_code=400, detail="Folder not found")
            if not has_project_files_category_permission(user, folder.category, action="write", project=proj):
                raise HTTPException(status_code=403, detail="Forbidden")
            category = folder.category
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid folder_id")
    elif str(category or "").strip().lower().startswith("document-creator"):
        if not _has_project_feature_permission(
            user, getattr(proj, "business_line", None), "documents", "write"
        ):
            raise HTTPException(status_code=403, detail="Forbidden")
    elif not has_project_files_category_permission(user, category, action="write", project=proj):
        raise HTTPException(status_code=403, detail="Forbidden")
    fo = db.query(FileObject).filter(FileObject.id == file_object_id).first()
    if not fo:
        raise HTTPException(status_code=404, detail="File not found")
    # Stamp project_id on FileObject to enable filtering
    fo.project_id = proj.id

    # Idempotent attach: reuse existing ClientFile for the same FileObject (no duplicate library rows).
    if not related_warranty_id and not related_warranty_claim_id:
        from ..services.fieldwork_files import find_existing_client_file_for_object

        existing_cf = find_existing_client_file_for_object(db, project=proj, file_object_id=fo.id)
        if existing_cf:
            if category and not existing_cf.category:
                existing_cf.category = category
            if folder_id:
                try:
                    existing_cf.folder_id = uuid.UUID(str(folder_id))
                except ValueError:
                    pass
            if original_name and not existing_cf.original_name:
                existing_cf.original_name = original_name
            db.commit()
            return {"id": str(existing_cf.id), "reused": True}

    cf_folder_id = uuid.UUID(str(folder_id)) if folder_id else None
    rw_id = None
    rwc_id = None
    if related_warranty_id:
        try:
            rw_id = uuid.UUID(str(related_warranty_id))
            from ..models.models import ProjectWarranty
            w = db.query(ProjectWarranty).filter(
                ProjectWarranty.id == rw_id, ProjectWarranty.project_id == project_id
            ).first()
            if not w:
                raise HTTPException(status_code=400, detail="Warranty not found in project")
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid related_warranty_id")
    if related_warranty_claim_id:
        try:
            rwc_id = uuid.UUID(str(related_warranty_claim_id))
            from ..models.models import WarrantyClaim
            c = db.query(WarrantyClaim).filter(
                WarrantyClaim.id == rwc_id, WarrantyClaim.project_id == project_id
            ).first()
            if not c:
                raise HTTPException(status_code=400, detail="Claim not found in project")
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid related_warranty_claim_id")
    if (related_warranty_id or related_warranty_claim_id) and (category or "").strip().lower() != "warranty":
        category = category or "warranty"
    row = ClientFile(
        client_id=proj.client_id,
        site_id=None,
        file_object_id=fo.id,
        category=category,
        folder_id=cf_folder_id,
        key=fo.key,
        original_name=original_name,
        related_warranty_id=rw_id,
        related_warranty_claim_id=rwc_id,
    )
    db.add(row)
    db.commit()
    
    # Create audit log for file upload
    try:
        from ..services.audit import create_audit_log
        create_audit_log(
            db=db,
            entity_type="project_file",
            entity_id=str(row.id),
            action="UPLOAD",
            actor_id=str(user.id) if user else None,
            actor_role="user",
            source="api",
            changes_json={
                "file_name": original_name or fo.key,
                "category": category,
                "content_type": getattr(fo, 'content_type', None),
            },
            context={
                "project_id": project_id,
                "file_object_id": str(fo.id),
            }
        )
    except Exception:
        pass
    
    return {"id": str(row.id)}


@router.put("/{project_id}/files/{file_id}")
def update_project_file(
    project_id: str,
    file_id: str,
    payload: dict,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _=Depends(require_permissions("business:projects:files:write")),
):
    """Update a project file (e.g., change category)"""
    proj = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_write(user, proj)
    cf = db.query(ClientFile).filter(ClientFile.id == file_id, ClientFile.client_id == proj.client_id).first()
    if not cf:
        raise HTTPException(status_code=404, detail="File not found")
    if getattr(cf, "deleted_at", None) is not None:
        raise HTTPException(status_code=404, detail="File not found")
    # Must have write access to the current category
    if not has_project_files_category_permission(user, getattr(cf, "category", None), action="write", project=proj):
        raise HTTPException(status_code=403, detail="Forbidden")
    # Verify file belongs to this project
    fo = db.query(FileObject).filter(FileObject.id == cf.file_object_id).first()
    if not fo or str(getattr(fo, 'project_id', '') or '') != str(project_id):
        raise HTTPException(status_code=404, detail="File not found in project")

    moving = "category" in payload or "folder_id" in payload
    if moving:
        from ..services.fieldwork_files import assert_client_file_not_protected_fieldwork_evidence

        assert_client_file_not_protected_fieldwork_evidence(db, cf, action="move")
    
    # Capture before state for audit log
    before_state = {
        "category": getattr(cf, "category", None),
        "folder_id": str(cf.folder_id) if getattr(cf, "folder_id", None) else None,
        "original_name": getattr(cf, "original_name", None),
        "notes": getattr(cf, "notes", None),
    }
    
    # Update category if provided
    if "category" in payload:
        # Must have write access to the destination category as well
        if not has_project_files_category_permission(user, payload.get("category"), action="write", project=proj):
            raise HTTPException(status_code=403, detail="Forbidden")
        cf.category = payload["category"]
    if "folder_id" in payload:
        fid_val = payload.get("folder_id")
        if fid_val is None or fid_val == "":
            cf.folder_id = None
        else:
            try:
                fid = uuid.UUID(str(fid_val))
                folder = db.query(ProjectFolder).filter(ProjectFolder.id == fid, ProjectFolder.project_id == project_id).first()
                if not folder:
                    raise HTTPException(status_code=400, detail="Folder not found")
                if not has_project_files_category_permission(user, folder.category, action="write", project=proj):
                    raise HTTPException(status_code=403, detail="Forbidden")
                # File category must match folder category
                cf.folder_id = fid
                cf.category = folder.category
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid folder_id")
    if "original_name" in payload:
        cf.original_name = payload["original_name"]
    if "notes" in payload:
        raw_notes = payload.get("notes")
        if raw_notes is None or raw_notes == "":
            cf.notes = None
        else:
            notes_str = str(raw_notes).strip()
            if len(notes_str) > 1000:
                raise HTTPException(status_code=400, detail="Notes must be 1000 characters or fewer")
            cf.notes = notes_str or None
    db.commit()
    
    # Create audit log for file update
    try:
        from ..services.audit import create_audit_log, compute_diff
        after_state = {
            "category": getattr(cf, "category", None),
            "folder_id": str(cf.folder_id) if getattr(cf, "folder_id", None) else None,
            "original_name": getattr(cf, "original_name", None),
            "notes": getattr(cf, "notes", None),
        }
        changes = compute_diff(before_state, after_state)
        if changes:
            create_audit_log(
                db=db,
                entity_type="project_file",
                entity_id=str(cf.id),
                action="UPDATE",
                actor_id=str(user.id) if user else None,
                actor_role="user",
                source="api",
                changes_json={"before": before_state, "after": after_state},
                context={
                    "project_id": project_id,
                    "file_name": getattr(cf, "original_name", None),
                }
            )
    except Exception:
        pass
    
    return {"id": str(cf.id)}


@router.delete("/{project_id}/files/{file_id}")
def delete_project_file(
    project_id: str,
    file_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _=Depends(require_permissions("business:projects:files:write")),
):
    """Delete a project file"""
    proj = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_write(user, proj)
    cf = db.query(ClientFile).filter(ClientFile.id == file_id, ClientFile.client_id == proj.client_id).first()
    if not cf:
        raise HTTPException(status_code=404, detail="File not found")
    if getattr(cf, "deleted_at", None) is not None:
        raise HTTPException(status_code=404, detail="File not found")
    if not has_project_files_category_permission(user, getattr(cf, "category", None), action="write", project=proj):
        raise HTTPException(status_code=403, detail="Forbidden")
    # Verify file belongs to this project
    fo = db.query(FileObject).filter(FileObject.id == cf.file_object_id).first()
    if not fo or str(getattr(fo, 'project_id', '') or '') != str(project_id):
        raise HTTPException(status_code=404, detail="File not found in project")

    from ..services.fieldwork_files import assert_client_file_not_protected_fieldwork_evidence

    assert_client_file_not_protected_fieldwork_evidence(db, cf, action="delete")
    
    # Capture file info before deletion for audit log
    file_info = {
        "file_name": getattr(cf, "original_name", None) or getattr(cf, "key", None),
        "category": getattr(cf, "category", None),
        "content_type": getattr(fo, "content_type", None) if fo else None,
    }
    
    cf.deleted_at = datetime.now(timezone.utc)
    cf.deleted_by_id = user.id
    db.commit()
    
    # Create audit log for soft removal from project files
    try:
        from ..services.audit import create_audit_log
        create_audit_log(
            db=db,
            entity_type="project_file",
            entity_id=file_id,
            action="DELETE",
            actor_id=str(user.id) if user else None,
            actor_role="user",
            source="api",
            changes_json={"deleted_file": file_info, "soft_delete": True},
            context={
                "project_id": project_id,
                "file_name": file_info.get("file_name"),
            }
        )
    except Exception:
        pass
    
    return {"status": "ok"}


# ---- Updates ----
@router.get("/{project_id}/updates")
def list_project_updates(project_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_read(user, p)
    rows = db.query(ProjectUpdate).filter(ProjectUpdate.project_id == project_id).order_by(ProjectUpdate.timestamp.desc()).all()
    return [
        {
            "id": str(u.id),
            "timestamp": u.timestamp.isoformat() if u.timestamp else None,
            "text": u.text,
            "images": u.images or {},
        }
        for u in rows
    ]


@router.post("/{project_id}/updates")
def create_project_update(project_id: str, payload: dict, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_write(user, p)
    text = payload.get("text")
    images = payload.get("images")
    category = payload.get("category")
    meta = images if isinstance(images, dict) else {}
    if category:
        meta = {**meta, "category": category}
    row = ProjectUpdate(project_id=project_id, text=text, images=meta)
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"id": str(row.id)}


@router.delete("/{project_id}/updates/{update_id}")
def delete_project_update(project_id: str, update_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_write(user, p)
    row = db.query(ProjectUpdate).filter(ProjectUpdate.id == update_id, ProjectUpdate.project_id == project_id).first()
    if not row:
        return {"status": "ok"}
    db.delete(row)
    db.commit()
    return {"status": "ok"}


# ---- Reports ----
@router.get("/{project_id}/reports")
def list_project_reports(project_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_reports_read(user, p)
    from ..services.client_notes import serialize_client_note

    rows = db.query(ProjectReport).filter(ProjectReport.project_id == project_id).order_by(ProjectReport.created_at.desc() if hasattr(ProjectReport, 'created_at') else ProjectReport.id.desc()).all()
    client_notes = (
        db.query(ClientNote)
        .filter(ClientNote.project_id == project_id)
        .order_by(ClientNote.created_at.desc())
        .all()
    )
    creator_ids = [getattr(r, "created_by", None) for r in rows if getattr(r, "created_by", None)]
    creator_ids.extend([getattr(r, "created_by", None) for r in client_notes if getattr(r, "created_by", None)])
    names_by_id = _resolve_user_display_names(db, creator_ids)
    out = []
    for r in rows:
        cat_id = getattr(r, "category_id", None)
        if not has_project_reports_category_permission(user, cat_id, action="read", project=p):
            continue
        created_by = getattr(r, "created_by", None)
        out.append({
            "id": str(r.id),
            "source": "project_report",
            "client_id": str(p.client_id) if getattr(p, "client_id", None) else None,
            "project_id": str(project_id),
            "title": getattr(r, 'title', None),
            "category_id": getattr(r, 'category_id', None),
            "division_id": getattr(r, 'division_id', None),
            "description": getattr(r, 'description', None),
            "images": getattr(r, 'images', None),
            "status": getattr(r, 'status', None),
            "created_at": getattr(r, 'created_at', None).isoformat() if getattr(r, 'created_at', None) else None,
            "created_by": str(created_by) if created_by else None,
            "created_by_name": names_by_id.get(str(created_by)) if created_by else None,
            "financial_value": getattr(r, 'financial_value', None),
            "financial_type": getattr(r, 'financial_type', None),
            "estimate_data": getattr(r, 'estimate_data', None),
            "approval_status": getattr(r, 'approval_status', None),
            "approved_by": str(getattr(r, 'approved_by', None)) if getattr(r, 'approved_by', None) else None,
            "approved_at": getattr(r, 'approved_at', None).isoformat() if getattr(r, 'approved_at', None) else None,
        })
    for cn in client_notes:
        cat_id = getattr(cn, "category_id", None)
        if not has_project_reports_category_permission(user, cat_id, action="read", project=p):
            continue
        out.append(
            serialize_client_note(
                cn,
                names_by_id=names_by_id,
                project_code=getattr(p, "code", None),
                project_name=getattr(p, "name", None),
            )
        )
    out.sort(key=lambda item: item.get("created_at") or "", reverse=True)
    return out


@router.post("/{project_id}/reports")
def create_project_report(project_id: str, payload: dict, db: Session = Depends(get_db), user=Depends(get_current_user)):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_reports_write(user, p)
    category_id = payload.get("category_id")
    if not has_project_reports_category_permission(user, category_id, action="write", project=p):
        raise HTTPException(status_code=403, detail="Forbidden")

    from ..services.client_notes import is_client_communication_category

    # Communication categories are stored on the customer log and linked to this project
    if is_client_communication_category(category_id):
        client_id = getattr(p, "client_id", None)
        if not client_id:
            raise HTTPException(status_code=400, detail="Project has no customer to attach this note to")
        row = ClientNote(
            client_id=client_id,
            project_id=p.id,
            title=payload.get("title"),
            category_id=category_id,
            description=payload.get("description"),
            images=payload.get("images"),
            status=payload.get("status"),
            created_by=user.id,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        try:
            from ..services.audit import create_audit_log
            create_audit_log(
                db=db,
                entity_type="client_note",
                entity_id=str(row.id),
                action="CREATE",
                actor_id=str(user.id) if user else None,
                actor_role="user",
                source="api",
                changes_json={
                    "title": payload.get("title"),
                    "category_id": category_id,
                    "project_id": project_id,
                },
                context={
                    "project_id": project_id,
                    "client_id": str(client_id),
                    "report_title": payload.get("title"),
                },
            )
        except Exception:
            pass
        return {"id": str(row.id), "source": "client_note", "client_id": str(client_id)}

    financial_type = payload.get("financial_type")
    approval_status = None
    if financial_type == "estimate-changes":
        approval_status = "pending"
    
    row = ProjectReport(
        project_id=project_id,
        title=payload.get("title"),
        category_id=payload.get("category_id"),
        division_id=payload.get("division_id"),
        description=payload.get("description"),
        images=payload.get("images"),
        status=payload.get("status"),
        created_by=user.id,
        financial_value=payload.get("financial_value"),
        financial_type=financial_type,
        estimate_data=payload.get("estimate_data"),
        approval_status=approval_status,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    
    # Create audit log for report creation
    try:
        from ..services.audit import create_audit_log
        create_audit_log(
            db=db,
            entity_type="report",
            entity_id=str(row.id),
            action="CREATE",
            actor_id=str(user.id) if user else None,
            actor_role="user",
            source="api",
            changes_json={
                "title": payload.get("title"),
                "category_id": payload.get("category_id"),
                "division_id": payload.get("division_id"),
                "financial_type": financial_type,
                "financial_value": payload.get("financial_value"),
                "approval_status": approval_status,
            },
            context={
                "project_id": project_id,
                "report_title": payload.get("title"),
            }
        )
    except Exception:
        pass
    
    return {"id": str(row.id), "source": "project_report"}


@router.patch("/{project_id}/reports/{report_id}")
def update_project_report(
    project_id: str,
    report_id: str,
    payload: dict,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_reports_write(user, p)

    from ..services.client_notes import is_client_communication_category

    client_note = (
        db.query(ClientNote)
        .filter(ClientNote.id == report_id, ClientNote.project_id == project_id)
        .first()
    )
    if client_note:
        old_category_id = getattr(client_note, "category_id", None)
        if not has_project_reports_category_permission(user, old_category_id, action="write", project=p):
            raise HTTPException(status_code=403, detail="Forbidden")
        new_category_id = payload.get("category_id", old_category_id)
        if new_category_id != old_category_id and not has_project_reports_category_permission(
            user, new_category_id, action="write", project=p
        ):
            raise HTTPException(status_code=403, detail="Forbidden")
        if new_category_id and not is_client_communication_category(new_category_id):
            raise HTTPException(
                status_code=400,
                detail="Client contact notes must stay in a communication category",
            )
        before = {
            "title": client_note.title,
            "category_id": old_category_id,
            "description": client_note.description,
        }
        if "title" in payload:
            client_note.title = payload.get("title")
        if "category_id" in payload:
            client_note.category_id = payload.get("category_id")
        if "description" in payload:
            client_note.description = payload.get("description")
        if "status" in payload:
            client_note.status = payload.get("status")
        if "images" in payload:
            incoming_images = payload.get("images")
            if isinstance(incoming_images, dict):
                existing_images = client_note.images if isinstance(client_note.images, dict) else {}
                client_note.images = {**(existing_images or {}), **incoming_images}
            else:
                client_note.images = incoming_images
        client_note.updated_at = datetime.now(timezone.utc)
        client_note.updated_by = user.id
        db.commit()
        db.refresh(client_note)
        try:
            from ..services.audit import create_audit_log

            create_audit_log(
                db=db,
                entity_type="client_note",
                entity_id=str(client_note.id),
                action="UPDATE",
                actor_id=str(user.id) if user else None,
                actor_role="user",
                source="api",
                changes_json={
                    "before": before,
                    "after": {
                        "title": client_note.title,
                        "category_id": client_note.category_id,
                        "description": client_note.description,
                    },
                },
                context={"project_id": project_id, "client_id": str(client_note.client_id)},
            )
        except Exception:
            pass
        return {"id": str(client_note.id), "source": "client_note"}

    row = db.query(ProjectReport).filter(
        ProjectReport.id == report_id,
        ProjectReport.project_id == project_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="Not found")

    old_category_id = getattr(row, "category_id", None)
    if not has_project_reports_category_permission(user, old_category_id, action="write", project=p):
        raise HTTPException(status_code=403, detail="Forbidden")

    new_category_id = payload.get("category_id", old_category_id)
    if new_category_id != old_category_id and not has_project_reports_category_permission(
        user, new_category_id, action="write", project=p
    ):
        raise HTTPException(status_code=403, detail="Forbidden")

    if is_client_communication_category(new_category_id) and not is_client_communication_category(old_category_id):
        client_id = getattr(p, "client_id", None)
        if not client_id:
            raise HTTPException(status_code=400, detail="Project has no customer to attach this note to")
        moved = ClientNote(
            client_id=client_id,
            project_id=p.id,
            title=payload.get("title", getattr(row, "title", None)),
            category_id=new_category_id,
            description=payload.get("description", getattr(row, "description", None)),
            images=payload.get("images", getattr(row, "images", None)),
            status=payload.get("status", getattr(row, "status", None)),
            created_by=getattr(row, "created_by", None) or user.id,
            created_at=getattr(row, "created_at", None) or datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
            updated_by=user.id,
        )
        db.add(moved)
        db.delete(row)
        db.commit()
        db.refresh(moved)
        return {"id": str(moved.id), "source": "client_note", "client_id": str(client_id)}

    before = {
        "title": getattr(row, "title", None),
        "category_id": old_category_id,
        "description": getattr(row, "description", None),
        "financial_value": getattr(row, "financial_value", None),
    }

    if "title" in payload:
        row.title = payload.get("title")
    if "category_id" in payload:
        row.category_id = payload.get("category_id")
    if "description" in payload:
        row.description = payload.get("description")
    if "division_id" in payload:
        row.division_id = payload.get("division_id")
    if "status" in payload:
        row.status = payload.get("status")
    if "financial_value" in payload and getattr(row, "financial_type", None) in (
        "additional-income",
        "additional-expense",
    ):
        row.financial_value = payload.get("financial_value")
    if "images" in payload:
        incoming_images = payload.get("images")
        if isinstance(incoming_images, dict):
            existing_images = getattr(row, "images", None) or {}
            if not isinstance(existing_images, dict):
                existing_images = {}
            merged = {**existing_images, **incoming_images}
            if "status_change" not in incoming_images and existing_images.get("status_change"):
                merged["status_change"] = existing_images["status_change"]
            row.images = merged
        else:
            row.images = incoming_images

    db.commit()
    db.refresh(row)

    try:
        from ..services.audit import create_audit_log

        create_audit_log(
            db=db,
            entity_type="report",
            entity_id=str(row.id),
            action="UPDATE",
            actor_id=str(user.id) if user else None,
            actor_role="user",
            source="api",
            changes_json={
                "before": before,
                "after": {
                    "title": getattr(row, "title", None),
                    "category_id": getattr(row, "category_id", None),
                    "description": getattr(row, "description", None),
                    "financial_value": getattr(row, "financial_value", None),
                },
            },
            context={
                "project_id": project_id,
                "report_title": getattr(row, "title", None),
            },
        )
    except Exception:
        pass

    return {"id": str(row.id), "source": "project_report"}


@router.delete("/{project_id}/reports/{report_id}")
def delete_project_report(project_id: str, report_id: str, db: Session = Depends(get_db), user=Depends(get_current_user)):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_reports_write(user, p)

    client_note = (
        db.query(ClientNote)
        .filter(ClientNote.id == report_id, ClientNote.project_id == project_id)
        .first()
    )
    if client_note:
        if not has_project_reports_category_permission(
            user, getattr(client_note, "category_id", None), action="write", project=p
        ):
            raise HTTPException(status_code=403, detail="Forbidden")
        note_info = {
            "title": client_note.title,
            "category_id": client_note.category_id,
            "source": "client_note",
        }
        db.delete(client_note)
        db.commit()
        try:
            from ..services.audit import create_audit_log

            create_audit_log(
                db=db,
                entity_type="client_note",
                entity_id=report_id,
                action="DELETE",
                actor_id=str(user.id) if user else None,
                actor_role="user",
                source="api",
                changes_json=note_info,
                context={"project_id": project_id},
            )
        except Exception:
            pass
        return {"status": "ok"}

    row = db.query(ProjectReport).filter(ProjectReport.id == report_id, ProjectReport.project_id == project_id).first()
    if not row:
        return {"status": "ok"}
    if not has_project_reports_category_permission(user, getattr(row, "category_id", None), action="write", project=p):
        raise HTTPException(status_code=403, detail="Forbidden")
    
    # Capture report info before deletion for audit log
    report_info = {
        "title": getattr(row, 'title', None),
        "category_id": getattr(row, 'category_id', None),
        "division_id": getattr(row, 'division_id', None),
        "financial_type": getattr(row, 'financial_type', None),
        "financial_value": getattr(row, 'financial_value', None),
        "approval_status": getattr(row, 'approval_status', None),
        "created_by": str(getattr(row, 'created_by', None)) if getattr(row, 'created_by', None) else None,
    }

    # If this is an "Estimate Changes" report, deleting the report should also delete the estimate items
    # that were added via this report (instead of detaching them).
    if getattr(row, "financial_type", None) == "estimate-changes":
        import json

        items_to_delete = db.query(EstimateItem).filter(EstimateItem.added_via_report_id == row.id).all()
        deleted_item_ids = [it.id for it in items_to_delete]

        if items_to_delete:
            # Delete the items first
            for it in items_to_delete:
                db.delete(it)
            db.flush()

            # Clean up any saved item_extras for the deleted items and recompute estimate total_cost
            estimate = db.query(Estimate).filter(Estimate.project_id == project_id).first()
            if estimate:
                # Update notes: remove item_extras entries for deleted items
                if estimate.notes:
                    try:
                        ui_state = json.loads(estimate.notes) or {}
                    except Exception:
                        ui_state = {}
                    item_extras = ui_state.get("item_extras") or {}
                    if isinstance(item_extras, dict) and deleted_item_ids:
                        for iid in deleted_item_ids:
                            item_extras.pop(f"item_{iid}", None)
                        ui_state["item_extras"] = item_extras
                        estimate.notes = json.dumps(ui_state) if ui_state else None

                # Recompute total_cost (basic sum; detailed totals are computed in /estimate endpoints using extras)
                remaining = db.query(EstimateItem).filter(EstimateItem.estimate_id == estimate.id).all()
                estimate.total_cost = sum((it.quantity or 0.0) * (it.unit_price or 0.0) for it in remaining)

    else:
        # For non estimate-changes reports, detach any estimate items referencing this report
        # (keeps the items in the estimate, but removes the FK reference).
        db.query(EstimateItem).filter(EstimateItem.added_via_report_id == report_id).update({
            EstimateItem.added_via_report_id: None,
            EstimateItem.added_via_report_date: None
        })

    db.delete(row)
    db.commit()
    
    # Create audit log for report deletion
    try:
        from ..services.audit import create_audit_log
        create_audit_log(
            db=db,
            entity_type="report",
            entity_id=report_id,
            action="DELETE",
            actor_id=str(user.id) if user else None,
            actor_role="user",
            source="api",
            changes_json={"deleted_report": report_info},
            context={
                "project_id": project_id,
                "report_title": report_info.get("title"),
            }
        )
    except Exception:
        pass
    
    return {"status": "ok"}


# ---- Project safety inspections (awarded projects only) ----
@router.get("/{project_id}/safety-inspections")
def list_project_safety_inspections(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _=Depends(require_permissions("business:projects:safety:read")),
):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_read(user, p)
    _assert_awarded_project_for_safety(p)
    rows = (
        db.query(ProjectSafetyInspection)
        .filter(ProjectSafetyInspection.project_id == project_id)
        .order_by(ProjectSafetyInspection.inspection_date.desc())
        .all()
    )
    return [_safety_inspection_to_dict(db, r) for r in rows]


@router.post("/{project_id}/safety-inspections")
def create_project_safety_inspection(
    project_id: str,
    payload: dict = Body(default={}),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _=Depends(require_permissions("business:projects:safety:write")),
):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_write(user, p)
    _assert_awarded_project_for_safety(p)
    raw_date = payload.get("inspection_date") if isinstance(payload, dict) else None
    if raw_date:
        try:
            if isinstance(raw_date, str):
                inspection_date = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
            else:
                inspection_date = datetime.now(timezone.utc)
        except Exception:
            inspection_date = datetime.now(timezone.utc)
    else:
        inspection_date = datetime.now(timezone.utc)
    form_payload = payload.get("form_payload") if isinstance(payload, dict) else None
    if form_payload is not None and not isinstance(form_payload, dict):
        raise HTTPException(status_code=400, detail="form_payload must be an object")
    raw_ft = payload.get("form_template_id") if isinstance(payload, dict) else None
    form_template_id: Optional[uuid.UUID] = None
    form_definition_snapshot: Optional[dict] = None
    template_version = (payload.get("template_version") if isinstance(payload, dict) else None) or "mki_safety_v1"
    if not isinstance(template_version, str):
        template_version = "mki_safety_v1"
    if raw_ft:
        try:
            form_template_id = uuid.UUID(str(raw_ft).strip())
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid form_template_id")
        tpl = db.query(FormTemplate).filter(FormTemplate.id == form_template_id).first()
        if not tpl:
            raise HTTPException(status_code=400, detail="Form template not found")
        if (tpl.status or "").lower() != "active":
            raise HTTPException(status_code=400, detail="Form template must be active")
        if _normalized_template_category(getattr(tpl, "category", None)) == FOLLOW_UP_CATEGORY:
            raise HTTPException(
                status_code=400,
                detail="Form template is a follow-up form, not an inspection",
            )
        form_definition_snapshot = _normalize_definition(getattr(tpl, "definition", None) or {})
        secs = form_definition_snapshot.get("sections")
        if not isinstance(secs, list) or len(secs) == 0:
            raise HTTPException(status_code=400, detail="Form template has no sections")
        template_version = "form_template"
    assigned_user_id: Optional[uuid.UUID] = None
    raw_asg = payload.get("assigned_user_id") if isinstance(payload, dict) else None
    if raw_asg:
        try:
            assigned_user_id = uuid.UUID(str(raw_asg).strip())
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid assigned_user_id")
        if not db.query(User).filter(User.id == assigned_user_id).first():
            raise HTTPException(status_code=400, detail="assigned_user_id not found")
    row = ProjectSafetyInspection(
        project_id=uuid.UUID(str(project_id)),
        inspection_date=inspection_date,
        template_version=template_version[:50],
        status="draft",
        form_payload=form_payload if isinstance(form_payload, dict) else {},
        form_template_id=form_template_id,
        form_definition_snapshot=form_definition_snapshot,
        assigned_user_id=assigned_user_id,
        created_by=user.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _safety_inspection_to_dict(db, row)


def _gps_field_keys_from_definition(definition: Optional[dict]) -> set:
    keys: set = set()
    if not isinstance(definition, dict):
        return keys
    sections = definition.get("sections")
    if not isinstance(sections, list):
        return keys
    for sec in sections:
        if not isinstance(sec, dict):
            continue
        fields = sec.get("fields")
        if not isinstance(fields, list):
            continue
        for f in fields:
            if not isinstance(f, dict):
                continue
            if str(f.get("type") or "").strip().lower() != "gps":
                continue
            k = str(f.get("key") or "").strip()
            if k:
                keys.add(k)
    return keys


def _duplicate_safety_form_payload(definition: Optional[dict], payload: Optional[dict]) -> dict:
    """Copy answers for a duplicated inspection; strip signatures and GPS values."""
    if not isinstance(payload, dict):
        return {}
    out = copy.deepcopy(payload)
    for key in list(out.keys()):
        if key == "_custom_signatures" or key.startswith("_worker_signature"):
            del out[key]
    for gk in _gps_field_keys_from_definition(definition):
        out.pop(gk, None)
    return out


@router.post("/{project_id}/safety-inspections/{inspection_id}/duplicate")
def duplicate_project_safety_inspection(
    project_id: str,
    inspection_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _=Depends(require_permissions("business:projects:safety:write")),
):
    """SiteDocs-style Duplicate: new draft with answers copied; signatures/PDF cleared; today's date."""
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_write(user, p)
    _assert_awarded_project_for_safety(p)
    src = (
        db.query(ProjectSafetyInspection)
        .filter(
            ProjectSafetyInspection.id == inspection_id,
            ProjectSafetyInspection.project_id == project_id,
        )
        .first()
    )
    if not src:
        raise HTTPException(status_code=404, detail="Inspection not found")
    src_status = (getattr(src, "status", None) or "draft").strip().lower()
    if src_status not in ("draft", "finalized", "pending_signatures"):
        raise HTTPException(status_code=400, detail="Inspection cannot be duplicated")

    snap = getattr(src, "form_definition_snapshot", None)
    definition_snapshot = copy.deepcopy(snap) if isinstance(snap, dict) else None
    if definition_snapshot is not None:
        definition_snapshot = _normalize_definition(definition_snapshot)

    src_payload = src.form_payload if isinstance(src.form_payload, dict) else {}
    new_payload = _duplicate_safety_form_payload(definition_snapshot, src_payload)

    row = ProjectSafetyInspection(
        project_id=uuid.UUID(str(project_id)),
        inspection_date=datetime.now(timezone.utc),
        template_version=(src.template_version or "mki_safety_v1")[:50],
        status="draft",
        form_payload=new_payload,
        form_template_id=getattr(src, "form_template_id", None),
        form_definition_snapshot=definition_snapshot,
        assigned_user_id=getattr(src, "assigned_user_id", None),
        created_by=user.id,
        interim_pdf_client_file_id=None,
        final_pdf_client_file_id=None,
        first_finalized_at=None,
        first_finalized_by_id=None,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _safety_inspection_to_dict(db, row)


def _field_meta_from_definition(definition: Optional[dict], field_key: str) -> dict:
    """Return {label, required, field_type} for a field key from a form definition snapshot."""
    key = (field_key or "").strip()
    out = {"label": key or None, "required": False, "field_type": None}
    if not key or not isinstance(definition, dict):
        return out
    sections = definition.get("sections")
    if not isinstance(sections, list):
        return out
    for sec in sections:
        if not isinstance(sec, dict):
            continue
        fields = sec.get("fields")
        if not isinstance(fields, list):
            continue
        for f in fields:
            if not isinstance(f, dict):
                continue
            if str(f.get("key") or "").strip() != key:
                continue
            label = str(f.get("label") or "").strip()
            out["label"] = label or key
            out["required"] = bool(f.get("required"))
            ft = str(f.get("type") or "").strip().lower() or None
            out["field_type"] = ft
            return out
    return out


def _field_label_from_definition(definition: Optional[dict], field_key: str) -> Optional[str]:
    return _field_meta_from_definition(definition, field_key).get("label")


def _format_follow_up_field_display(raw: object, field_type: Optional[str]) -> str:
    """Human-readable display string for a flagged field value."""
    if raw is None:
        return ""
    ft = (field_type or "").strip().lower()
    if isinstance(raw, dict):
        if ft == "yes_no_na" or "status" in raw:
            st = str(raw.get("status") or "").strip().lower()
            if st in ("yes", "no", "na"):
                return {"yes": "Yes", "no": "No", "na": "N/A"}.get(st, st)
            comments = raw.get("comments")
            if isinstance(comments, str) and comments.strip():
                return comments.strip()
        if ft == "pass_fail_total" or ("pass" in raw and "fail" in raw):
            return f"P {raw.get('pass', 0)} / F {raw.get('fail', 0)} / NA {raw.get('na', 0)}"
        if "lat" in raw or "lng" in raw:
            lat, lng = raw.get("lat"), raw.get("lng")
            if lat is not None and lng is not None:
                return f"{lat}, {lng}"
        if "text" in raw and isinstance(raw.get("text"), str):
            return (raw.get("text") or "").strip()
        try:
            import json as _json

            return _json.dumps(raw, ensure_ascii=False)[:500]
        except Exception:
            return str(raw)[:500]
    if isinstance(raw, list):
        parts = [str(x).strip() for x in raw if x is not None and str(x).strip()]
        return ", ".join(parts)
    if isinstance(raw, bool):
        return "Yes" if raw else "No"
    s = str(raw).strip()
    if ft == "pass_fail_na":
        return {"pass": "Pass", "fail": "Fail", "na": "N/A"}.get(s.lower(), s)
    if ft == "yes_no_na":
        return {"yes": "Yes", "no": "No", "na": "N/A"}.get(s.lower(), s)
    return s


def _build_source_value_snapshot(
    definition: Optional[dict], field_key: str, insp_payload: dict
) -> Optional[dict]:
    meta = _field_meta_from_definition(definition, field_key)
    has_val = field_key in insp_payload
    raw = copy.deepcopy(insp_payload.get(field_key)) if has_val else None
    display = _format_follow_up_field_display(raw, meta.get("field_type")) if has_val else ""
    return {
        "value": raw,
        "display": display,
        "required": bool(meta.get("required")),
        "field_type": meta.get("field_type"),
    }


def _parse_follow_up_label(payload: dict) -> Optional[str]:
    if "label" not in payload:
        return None
    raw = payload.get("label")
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise HTTPException(status_code=400, detail="label must be a string")
    return raw.strip()[:255]


def _assert_follow_up_worker_signature(definition: dict, form_payload: dict) -> None:
    """Follow-ups always require a worker signature on create (SiteDocs parity)."""
    policy = {}
    if isinstance(definition, dict):
        sp = definition.get("signature_policy")
        if isinstance(sp, dict):
            worker = sp.get("worker")
            if isinstance(worker, dict):
                policy = worker
    mode = str(policy.get("mode") or "drawn").strip().lower()
    if mode not in ("drawn", "typed", "any"):
        mode = "drawn"
    typed = isinstance(form_payload.get("_worker_signature"), str) and bool(
        str(form_payload.get("_worker_signature") or "").strip()
    )
    drawn = isinstance(form_payload.get("_worker_signature_file_id"), str) and bool(
        str(form_payload.get("_worker_signature_file_id") or "").strip()
    )
    ok = False
    if mode == "typed":
        ok = typed
    elif mode == "any":
        ok = typed or drawn
    else:
        ok = drawn
    if not ok:
        raise HTTPException(status_code=400, detail="Worker signature is required")


def _safety_follow_up_to_dict(db: Session, row: ProjectSafetyFollowUp) -> dict:
    st = (getattr(row, "status", None) or "pending").strip().lower()
    if st not in ("pending", "completed"):
        st = "pending"
    tpl_name = None
    ft_id = getattr(row, "form_template_id", None)
    if ft_id:
        tpl = db.query(FormTemplate).filter(FormTemplate.id == ft_id).first()
        if tpl:
            tpl_name = tpl.name or ""
    asg_id = getattr(row, "assigned_user_id", None)
    worker_name = None
    if asg_id:
        u = db.query(User).filter(User.id == asg_id).first()
        if u:
            worker_name = _safety_inspection_user_display_name(db, u)
    snap = getattr(row, "form_definition_snapshot", None)
    src_date = getattr(row, "source_inspection_date_snapshot", None)
    proj = db.query(Project).filter(Project.id == row.project_id).first()
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "project_name": (proj.name or "") if proj else "",
        "project_code": (proj.code or "") if proj else "",
        "project_address": (getattr(proj, "address", None) or "") if proj else "",
        "project_address_city": (getattr(proj, "address_city", None) or "") if proj else "",
        "project_address_province": (getattr(proj, "address_province", None) or "") if proj else "",
        "source_inspection_id": str(row.source_inspection_id),
        "source_field_key": row.source_field_key or "",
        "source_field_label_snapshot": row.source_field_label_snapshot,
        "source_value_snapshot": row.source_value_snapshot if isinstance(row.source_value_snapshot, dict) else None,
        "source_inspection_date": src_date.isoformat() if src_date else None,
        "source_template_name": getattr(row, "source_template_name_snapshot", None) or None,
        "form_template_id": str(ft_id) if ft_id else None,
        "template_name": tpl_name,
        "form_definition_snapshot": snap if isinstance(snap, dict) else None,
        "form_payload": row.form_payload if isinstance(row.form_payload, dict) else {},
        "label": (getattr(row, "label", None) or "") or None,
        "assigned_user_id": str(asg_id) if asg_id else None,
        "worker_name": worker_name,
        "due_date": row.due_date.isoformat() if getattr(row, "due_date", None) else None,
        "status": st,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "created_by": str(row.created_by) if row.created_by else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
    }


@router.get("/{project_id}/safety-inspections/{inspection_id}/follow-ups")
def list_inspection_safety_follow_ups(
    project_id: str,
    inspection_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _=Depends(require_permissions("business:projects:safety:read")),
):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_read(user, p)
    _assert_awarded_project_for_safety(p)
    insp = (
        db.query(ProjectSafetyInspection)
        .filter(
            ProjectSafetyInspection.id == inspection_id,
            ProjectSafetyInspection.project_id == project_id,
        )
        .first()
    )
    if not insp:
        raise HTTPException(status_code=404, detail="Inspection not found")
    rows = (
        db.query(ProjectSafetyFollowUp)
        .filter(ProjectSafetyFollowUp.source_inspection_id == insp.id)
        .order_by(ProjectSafetyFollowUp.created_at.desc())
        .all()
    )
    return [_safety_follow_up_to_dict(db, r) for r in rows]


@router.post("/{project_id}/safety-inspections/{inspection_id}/follow-ups")
def create_inspection_safety_follow_up(
    project_id: str,
    inspection_id: str,
    payload: dict = Body(default={}),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _=Depends(require_permissions("business:projects:safety:write")),
):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_write(user, p)
    _assert_awarded_project_for_safety(p)
    insp = (
        db.query(ProjectSafetyInspection)
        .filter(
            ProjectSafetyInspection.id == inspection_id,
            ProjectSafetyInspection.project_id == project_id,
        )
        .first()
    )
    if not insp:
        raise HTTPException(status_code=404, detail="Inspection not found")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid body")

    field_key = str(payload.get("field_key") or "").strip()
    if not field_key:
        raise HTTPException(status_code=400, detail="field_key is required")

    existing_fu = (
        db.query(ProjectSafetyFollowUp)
        .filter(
            ProjectSafetyFollowUp.source_inspection_id == insp.id,
            ProjectSafetyFollowUp.source_field_key == field_key[:255],
        )
        .first()
    )
    if existing_fu:
        raise HTTPException(status_code=409, detail="Follow-up already exists for this field")

    raw_ft = payload.get("form_template_id")
    try:
        form_template_id = uuid.UUID(str(raw_ft).strip())
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid form_template_id")
    tpl = db.query(FormTemplate).filter(FormTemplate.id == form_template_id).first()
    if not tpl:
        raise HTTPException(status_code=400, detail="Form template not found")
    if (tpl.status or "").lower() != "active":
        raise HTTPException(status_code=400, detail="Form template must be active")
    if _normalized_template_category(getattr(tpl, "category", None)) != FOLLOW_UP_CATEGORY:
        raise HTTPException(status_code=400, detail="Form template must be a follow-up form")
    form_definition_snapshot = _normalize_definition(getattr(tpl, "definition", None) or {})
    secs = form_definition_snapshot.get("sections")
    if not isinstance(secs, list) or len(secs) == 0:
        raise HTTPException(status_code=400, detail="Form template has no sections")

    raw_asg = payload.get("assigned_user_id")
    if not raw_asg:
        raise HTTPException(status_code=400, detail="assigned_user_id is required")
    try:
        assigned_user_id = uuid.UUID(str(raw_asg).strip())
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid assigned_user_id")
    if not db.query(User).filter(User.id == assigned_user_id).first():
        raise HTTPException(status_code=400, detail="assigned_user_id not found")

    due_date_val: Optional[date] = None
    raw_due = payload.get("due_date")
    if raw_due:
        try:
            if isinstance(raw_due, str):
                due_date_val = date.fromisoformat(raw_due.strip()[:10])
            elif isinstance(raw_due, date):
                due_date_val = raw_due
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid due_date")

    # Follow-ups are finalized on create (SiteDocs parity); ignore client pending.
    status = "completed"

    form_payload = payload.get("form_payload")
    if form_payload is not None and not isinstance(form_payload, dict):
        raise HTTPException(status_code=400, detail="form_payload must be an object")
    if not isinstance(form_payload, dict):
        form_payload = {}
    _assert_follow_up_worker_signature(form_definition_snapshot, form_payload)

    insp_def = insp.form_definition_snapshot if isinstance(insp.form_definition_snapshot, dict) else None
    insp_payload = insp.form_payload if isinstance(insp.form_payload, dict) else {}
    field_meta = _field_meta_from_definition(insp_def, field_key)
    field_label = field_meta.get("label") or field_key
    value_snapshot = _build_source_value_snapshot(insp_def, field_key, insp_payload)

    follow_up_label = None
    if "label" in payload:
        follow_up_label = _parse_follow_up_label(payload)
        if follow_up_label == "":
            follow_up_label = None

    source_tpl_name = None
    if getattr(insp, "form_template_id", None):
        src_tpl = db.query(FormTemplate).filter(FormTemplate.id == insp.form_template_id).first()
        if src_tpl:
            source_tpl_name = (src_tpl.name or "").strip() or None
    if not source_tpl_name and (insp.template_version or "").startswith("mki"):
        source_tpl_name = "MKI Safety Inspection"

    now = datetime.now(timezone.utc)
    row = ProjectSafetyFollowUp(
        project_id=uuid.UUID(str(project_id)),
        source_inspection_id=insp.id,
        source_field_key=field_key[:255],
        source_field_label_snapshot=(field_label or field_key)[:500] if field_label or field_key else None,
        source_value_snapshot=value_snapshot,
        source_inspection_date_snapshot=getattr(insp, "inspection_date", None),
        source_template_name_snapshot=(source_tpl_name or "")[:255] or None,
        form_template_id=form_template_id,
        form_definition_snapshot=form_definition_snapshot,
        form_payload=form_payload,
        label=follow_up_label,
        assigned_user_id=assigned_user_id,
        due_date=due_date_val,
        status=status,
        created_by=user.id,
        completed_at=now,
    )
    db.add(row)
    db.commit()
    db.refresh(row)

    return _safety_follow_up_to_dict(db, row)


@router.get("/{project_id}/safety-follow-ups/{follow_up_id}")
def get_project_safety_follow_up(
    project_id: str,
    follow_up_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _=Depends(require_permissions("business:projects:safety:read")),
):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_read(user, p)
    _assert_awarded_project_for_safety(p)
    row = (
        db.query(ProjectSafetyFollowUp)
        .filter(
            ProjectSafetyFollowUp.id == follow_up_id,
            ProjectSafetyFollowUp.project_id == project_id,
        )
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Follow-up not found")
    return _safety_follow_up_to_dict(db, row)


@router.put("/{project_id}/safety-follow-ups/{follow_up_id}")
def update_project_safety_follow_up(
    project_id: str,
    follow_up_id: str,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _=Depends(require_permissions("business:projects:safety:write")),
):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_write(user, p)
    _assert_awarded_project_for_safety(p)
    row = (
        db.query(ProjectSafetyFollowUp)
        .filter(
            ProjectSafetyFollowUp.id == follow_up_id,
            ProjectSafetyFollowUp.project_id == project_id,
        )
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Follow-up not found")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid body")

    if "form_payload" in payload:
        fp = payload.get("form_payload")
        if fp is not None and not isinstance(fp, dict):
            raise HTTPException(status_code=400, detail="form_payload must be an object")
        row.form_payload = fp if isinstance(fp, dict) else {}
        try:
            flag_modified(row, "form_payload")
        except Exception:
            pass

    if "label" in payload:
        parsed = _parse_follow_up_label(payload)
        row.label = parsed if parsed else None

    if "assigned_user_id" in payload:
        raw_asg = payload.get("assigned_user_id")
        if raw_asg is None or raw_asg == "":
            row.assigned_user_id = None
        else:
            try:
                aid = uuid.UUID(str(raw_asg).strip())
            except Exception:
                raise HTTPException(status_code=400, detail="Invalid assigned_user_id")
            if not db.query(User).filter(User.id == aid).first():
                raise HTTPException(status_code=400, detail="assigned_user_id not found")
            row.assigned_user_id = aid

    if "due_date" in payload:
        raw_due = payload.get("due_date")
        if raw_due is None or raw_due == "":
            row.due_date = None
        else:
            try:
                if isinstance(raw_due, str):
                    row.due_date = date.fromisoformat(raw_due.strip()[:10])
                elif isinstance(raw_due, date):
                    row.due_date = raw_due
                else:
                    raise ValueError("bad due_date")
            except Exception:
                raise HTTPException(status_code=400, detail="Invalid due_date")

    if "status" in payload and payload["status"] is not None:
        st = str(payload["status"]).strip().lower()
        if st not in ("pending", "completed"):
            raise HTTPException(status_code=400, detail="status must be pending or completed")
        prev = (row.status or "pending").strip().lower()
        row.status = st
        if st == "completed" and prev != "completed":
            row.completed_at = datetime.now(timezone.utc)
        elif st == "pending":
            row.completed_at = None

    row.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return _safety_follow_up_to_dict(db, row)


@router.get("/{project_id}/safety-inspections/{inspection_id}")
def get_project_safety_inspection(
    project_id: str,
    inspection_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    row = (
        db.query(ProjectSafetyInspection)
        .filter(
            ProjectSafetyInspection.id == inspection_id,
            ProjectSafetyInspection.project_id == project_id,
        )
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Inspection not found")
    if _has_project_feature_permission(
        user, getattr(p, "business_line", None), "safety", "read"
    ):
        _assert_project_line_read(user, p)
    elif user_has_sign_request_for_inspection(db, user, project_id, inspection_id):
        # Invited signer: can read draft, pending_signatures, or finalized (return visits via notification link)
        pass
    else:
        raise HTTPException(status_code=403, detail="Forbidden")
    _assert_awarded_project_for_safety(p)
    _null_inspection_pdf_fk_if_client_file_missing_or_deleted(db, row, clear_interim=True, clear_final=True)
    return _safety_inspection_to_dict(db, row)


@router.post("/{project_id}/safety-inspections/{inspection_id}/regenerate-pdf")
def regenerate_project_safety_inspection_pdf(
    project_id: str,
    inspection_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _=Depends(require_permissions("business:projects:safety:write")),
):
    """Rebuild inspection PDF and attach a new Project file (same payload as Files). Use when the PDF was removed from Files."""
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_write(user, p)
    _assert_awarded_project_for_safety(p)
    row = (
        db.query(ProjectSafetyInspection)
        .filter(
            ProjectSafetyInspection.id == inspection_id,
            ProjectSafetyInspection.project_id == project_id,
        )
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Inspection not found")
    st = (getattr(row, "status", None) or "").strip().lower()
    if not getattr(row, "form_template_id", None) or not isinstance(getattr(row, "form_definition_snapshot", None), dict):
        raise HTTPException(status_code=400, detail="This inspection has no template snapshot; PDF cannot be rebuilt.")
    log = logging.getLogger(__name__)

    if st == "finalized":
        _null_inspection_pdf_fk_if_client_file_missing_or_deleted(db, row, clear_interim=False, clear_final=True)
        db.refresh(row)
        if _inspection_pdf_client_file_active(db, row, interim=False):
            raise HTTPException(
                status_code=400,
                detail="Inspection PDF is still linked to an active Project file. Remove it from Files first to regenerate.",
            )
        _backfill_first_finalized_snapshot_if_missing(db, row, user)
        err, fo_id, cf_id = _attach_safety_inspection_pdf(
            db,
            p,
            row,
            user,
            document_kind="final",
            log=log,
            name_suffix="",
            audit_source="safety_inspection_pdf_regenerate",
        )
        if err:
            out = dict(_safety_inspection_to_dict(db, row))
            out["pdf_regeneration_error"] = err
            return out
        if cf_id:
            row.final_pdf_client_file_id = cf_id
            db.add(row)
            db.commit()
            db.refresh(row)
        return _safety_inspection_to_dict(db, row)

    if st == "pending_signatures":
        _null_inspection_pdf_fk_if_client_file_missing_or_deleted(db, row, clear_interim=True, clear_final=False)
        db.refresh(row)
        if _inspection_pdf_client_file_active(db, row, interim=True):
            raise HTTPException(
                status_code=400,
                detail="Interim PDF is still linked to an active Project file. Remove it from Files first to regenerate.",
            )
        err, fo_id, cf_id = _attach_safety_inspection_pdf(
            db,
            p,
            row,
            user,
            document_kind="interim",
            log=log,
            name_suffix="-interim",
            audit_source="safety_inspection_pdf_regenerate_interim",
        )
        out = dict(_safety_inspection_to_dict(db, row))
        if err:
            out["pdf_regeneration_error"] = err
            return out
        if cf_id:
            row.interim_pdf_client_file_id = cf_id
            db.add(row)
            db.commit()
            db.refresh(row)
        return _safety_inspection_to_dict(db, row)

    raise HTTPException(status_code=400, detail="PDF can only be regenerated for finalized or pending-signatures inspections.")


@router.delete("/{project_id}/safety-inspections/{inspection_id}")
def delete_project_safety_inspection(
    project_id: str,
    inspection_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("admin")),
):
    """Hard-delete an inspection (admin only). Sign requests cascade."""
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    row = (
        db.query(ProjectSafetyInspection)
        .filter(
            ProjectSafetyInspection.id == inspection_id,
            ProjectSafetyInspection.project_id == project_id,
        )
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Inspection not found")
    db.delete(row)
    db.commit()
    return {"status": "ok"}


@router.put("/{project_id}/safety-inspections/{inspection_id}")
def update_project_safety_inspection(
    project_id: str,
    inspection_id: str,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _=Depends(require_permissions("business:projects:safety:write")),
):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_write(user, p)
    _assert_awarded_project_for_safety(p)
    row = (
        db.query(ProjectSafetyInspection)
        .filter(
            ProjectSafetyInspection.id == inspection_id,
            ProjectSafetyInspection.project_id == project_id,
        )
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Inspection not found")
    prev_status = (getattr(row, "status", None) or "draft").strip().lower()
    if prev_status not in ("draft", "finalized", "pending_signatures"):
        prev_status = "draft"
    if prev_status == "pending_signatures":
        raise HTTPException(
            status_code=400,
            detail="This inspection is awaiting additional signatures; it cannot be edited here.",
        )
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid body")
    additional_signer_ids = [u for u in _parse_additional_signer_user_ids(payload) if str(u) != str(user.id)]
    if (
        additional_signer_ids
        and isinstance(payload.get("status"), str)
        and payload["status"].strip().lower() == "finalized"
        and prev_status == "draft"
    ):
        if not getattr(row, "form_template_id", None) or not isinstance(
            getattr(row, "form_definition_snapshot", None), dict
        ):
            raise HTTPException(
                status_code=400,
                detail="Additional signers are only supported for template-based inspections.",
            )
    if "inspection_date" in payload and payload["inspection_date"] is not None:
        try:
            raw = payload["inspection_date"]
            if isinstance(raw, str):
                row.inspection_date = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except Exception:
            pass
    if "form_template_id" in payload and payload["form_template_id"] is not None:
        raise HTTPException(status_code=400, detail="form_template_id cannot be changed after creation")
    if "form_template_version_id" in payload and payload["form_template_version_id"] is not None:
        raise HTTPException(status_code=400, detail="form_template_version_id is no longer supported; use form_template_id")
    if "template_version" in payload and payload["template_version"] is not None:
        tv = payload["template_version"]
        if isinstance(tv, str) and tv.strip():
            if getattr(row, "form_template_id", None):
                raise HTTPException(status_code=400, detail="template_version is fixed for template-based inspections")
            row.template_version = tv.strip()[:50]
    if "assigned_user_id" in payload:
        raw_asg = payload.get("assigned_user_id")
        if raw_asg is None or raw_asg == "":
            row.assigned_user_id = None
        else:
            try:
                aid = uuid.UUID(str(raw_asg).strip())
            except Exception:
                raise HTTPException(status_code=400, detail="Invalid assigned_user_id")
            if not db.query(User).filter(User.id == aid).first():
                raise HTTPException(status_code=400, detail="assigned_user_id not found")
            row.assigned_user_id = aid
    if "form_payload" in payload:
        fp = payload["form_payload"]
        if fp is not None and not isinstance(fp, dict):
            raise HTTPException(status_code=400, detail="form_payload must be an object")
        row.form_payload = fp if isinstance(fp, dict) else {}
        try:
            flag_modified(row, "form_payload")
        except Exception:
            pass
    if "status" in payload and payload["status"] is not None:
        st = payload["status"]
        if not isinstance(st, str) or st not in ("draft", "finalized"):
            raise HTTPException(status_code=400, detail="status must be 'draft' or 'finalized'")
        if prev_status == "draft" and st == "finalized":
            if additional_signer_ids:
                row.status = "pending_signatures"
            else:
                row.status = "finalized"
        else:
            row.status = st
    new_st = (getattr(row, "status", None) or "draft").strip().lower()
    if prev_status == "draft" and new_st == "finalized" and getattr(row, "first_finalized_at", None) is None:
        row.first_finalized_at = datetime.now(timezone.utc)
        row.first_finalized_by_id = user.id
    row.updated_by = user.id
    row.updated_at = datetime.now(timezone.utc)

    if getattr(row, "status", None) == "pending_signatures" and prev_status == "draft" and additional_signer_ids:
        for uid in additional_signer_ids:
            su = db.query(User).filter(User.id == uid).first()
            if not su:
                raise HTTPException(status_code=400, detail=f"Signer user not found: {uid}")
            snap = _safety_inspection_user_display_name(db, su)
            db.add(
                ProjectSafetyInspectionSignRequest(
                    inspection_id=row.id,
                    signer_user_id=uid,
                    status="pending",
                    signer_display_name_snapshot=snap[:255] if snap else None,
                )
            )

    db.commit()
    db.refresh(row)

    pdf_attachment_error: Optional[str] = None
    finalized_pdf_file_object_id: Optional[str] = None
    interim_pdf_file_object_id: Optional[str] = None
    interim_pdf_attachment_error: Optional[str] = None
    log = logging.getLogger(__name__)
    new_status = (getattr(row, "status", None) or "draft").strip().lower()

    if (
        prev_status == "draft"
        and new_status == "finalized"
        and getattr(row, "form_template_id", None)
        and isinstance(getattr(row, "form_definition_snapshot", None), dict)
    ):
        err, fo_id, cf_id = _attach_safety_inspection_pdf(
            db,
            p,
            row,
            user,
            document_kind="final",
            log=log,
            name_suffix="",
            audit_source="safety_inspection_finalize",
        )
        pdf_attachment_error = err
        finalized_pdf_file_object_id = fo_id
        if not err and cf_id:
            row.final_pdf_client_file_id = cf_id
            db.add(row)
            db.commit()
            db.refresh(row)

    elif (
        prev_status == "draft"
        and new_status == "pending_signatures"
        and getattr(row, "form_template_id", None)
        and isinstance(getattr(row, "form_definition_snapshot", None), dict)
    ):
        err, fo_id, cf_id = _attach_safety_inspection_pdf(
            db,
            p,
            row,
            user,
            document_kind="interim",
            log=log,
            name_suffix="-interim",
            audit_source="safety_inspection_interim",
        )
        interim_pdf_attachment_error = err
        if not err and fo_id:
            interim_pdf_file_object_id = fo_id
        if not err and cf_id:
            row.interim_pdf_client_file_id = cf_id
            db.add(row)
            db.commit()
            db.refresh(row)
        if not interim_pdf_attachment_error:
            try:
                from ..services.notifications import create_notification

                proj_label = str(p.name or p.code or "Project")
                proj_base = (
                    "/rm-projects"
                    if getattr(p, "business_line", None) == BUSINESS_LINE_REPAIRS_MAINTENANCE
                    else "/projects"
                )
                for uid in additional_signer_ids:
                    # Open the project Safety tab with this inspection selected (same context as the requester).
                    link = f"{proj_base}/{project_id}?tab=safety&safety_inspection={row.id}&sign_only=1"
                    create_notification(
                        db,
                        str(uid),
                        "push",
                        template_key="safety_inspection_sign_request",
                        payload_json={
                            "title": "Safety inspection signature requested",
                            "message": f"You were asked to sign a safety inspection on {proj_label}.",
                            "link": link,
                            "read": False,
                            "type": "safety_sign",
                            "metadata": {
                                "project_id": str(project_id),
                                "inspection_id": str(row.id),
                            },
                        },
                    )
            except Exception:
                log.exception("Safety sign request notifications failed inspection_id=%s", row.id)

    out = _safety_inspection_to_dict(db, row)
    if pdf_attachment_error:
        out["pdf_attachment_error"] = pdf_attachment_error
    if interim_pdf_attachment_error:
        out["interim_pdf_attachment_error"] = interim_pdf_attachment_error
    if interim_pdf_file_object_id:
        out["interim_pdf_file_object_id"] = interim_pdf_file_object_id
    if finalized_pdf_file_object_id:
        out["finalized_pdf_file_object_id"] = finalized_pdf_file_object_id
    return out


@router.post("/{project_id}/safety-inspections/{inspection_id}/signatures/complete")
def complete_safety_inspection_signer_signature(
    project_id: str,
    inspection_id: str,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Record an additional signer's signature; auto-finalizes and attaches final PDF when all are signed."""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid body")
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    if _has_project_feature_permission(
        user, getattr(p, "business_line", None), "safety", "read"
    ):
        _assert_project_line_read(user, p)
    elif user_has_pending_safety_sign_request_for_inspection(db, user, project_id, inspection_id):
        pass
    else:
        raise HTTPException(status_code=403, detail="Forbidden")
    _assert_awarded_project_for_safety(p)
    row = (
        db.query(ProjectSafetyInspection)
        .filter(
            ProjectSafetyInspection.id == inspection_id,
            ProjectSafetyInspection.project_id == project_id,
        )
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Inspection not found")
    st = (getattr(row, "status", None) or "").strip().lower()
    if st != "pending_signatures":
        raise HTTPException(status_code=400, detail="Inspection is not awaiting additional signatures")
    try:
        req_id = uuid.UUID(str(payload.get("sign_request_id") or "").strip())
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid sign_request_id")
    try:
        sig_fo_id = uuid.UUID(str(payload.get("signature_file_object_id") or "").strip())
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid signature_file_object_id")
    req = (
        db.query(ProjectSafetyInspectionSignRequest)
        .filter(
            ProjectSafetyInspectionSignRequest.id == req_id,
            ProjectSafetyInspectionSignRequest.inspection_id == row.id,
        )
        .first()
    )
    if not req:
        raise HTTPException(status_code=404, detail="Sign request not found")
    if str(req.signer_user_id) != str(user.id):
        raise HTTPException(status_code=403, detail="You are not the assigned signer for this request")
    if (req.status or "").lower() == "signed":
        return _safety_inspection_to_dict(db, row)
    fo_sig = db.query(FileObject).filter(FileObject.id == sig_fo_id).first()
    if not fo_sig:
        raise HTTPException(status_code=404, detail="Signature file not found")
    req.signature_file_object_id = sig_fo_id
    req.status = "signed"
    req.signed_at = datetime.now(timezone.utc)
    raw_meta = payload.get("signed_at")
    if isinstance(raw_meta, str) and raw_meta.strip():
        req.signature_meta_signed_at = raw_meta.strip()[:64]
    loc = payload.get("location_label")
    if isinstance(loc, str) and loc.strip():
        req.signature_location_label = loc.strip()[:500]
    db.commit()
    db.refresh(row)

    n_pending = (
        db.query(ProjectSafetyInspectionSignRequest)
        .filter(
            ProjectSafetyInspectionSignRequest.inspection_id == row.id,
            ProjectSafetyInspectionSignRequest.status == "pending",
        )
        .count()
    )
    pdf_attachment_error: Optional[str] = None
    finalized_pdf_file_object_id: Optional[str] = None
    if n_pending == 0:
        submitter = db.query(User).filter(User.id == row.created_by).first() if getattr(row, "created_by", None) else user
        if getattr(row, "first_finalized_at", None) is None:
            row.first_finalized_at = datetime.now(timezone.utc)
            row.first_finalized_by_id = user.id
        if row.interim_pdf_client_file_id:
            _soft_delete_client_file_row(db, row.interim_pdf_client_file_id, user.id)
            row.interim_pdf_client_file_id = None
        row.status = "finalized"
        db.add(row)
        db.commit()
        db.refresh(row)
        log = logging.getLogger(__name__)
        err, fo_id, cf_id = _attach_safety_inspection_pdf(
            db,
            p,
            row,
            submitter,
            document_kind="final",
            log=log,
            name_suffix="",
            audit_source="safety_inspection_finalize",
        )
        pdf_attachment_error = err
        finalized_pdf_file_object_id = fo_id
        if not err and cf_id:
            row.final_pdf_client_file_id = cf_id
            db.add(row)
            db.commit()
            db.refresh(row)
    out = _safety_inspection_to_dict(db, row)
    if pdf_attachment_error:
        out["pdf_attachment_error"] = pdf_attachment_error
    if finalized_pdf_file_object_id:
        out["finalized_pdf_file_object_id"] = finalized_pdf_file_object_id
    return out


@router.post("/{project_id}/reports/{report_id}/approve")
def approve_estimate_changes_report(project_id: str, report_id: str, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Approve an Estimate Changes report and add its items to the project's estimate"""
    from ..models.models import Material
    import json

    proj_scope = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not proj_scope:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_reports_write(user, proj_scope)
    
    # Get the report
    report = db.query(ProjectReport).filter(
        ProjectReport.id == report_id,
        ProjectReport.project_id == project_id
    ).first()
    
    if not report:
        raise HTTPException(status_code=404, detail="Report not found")
    if not has_project_reports_category_permission(
        user, getattr(report, "category_id", None), action="write", project=proj_scope
    ):
        raise HTTPException(status_code=403, detail="Forbidden")
    
    # Validate it's an estimate-changes report
    if getattr(report, 'financial_type', None) != "estimate-changes":
        raise HTTPException(status_code=400, detail="This endpoint only applies to Estimate Changes reports")
    
    # Validate it's pending approval
    if getattr(report, 'approval_status', None) != "pending":
        raise HTTPException(status_code=400, detail="Report is not pending approval")
    
    # Get estimate_data or proposal_data
    estimate_data = getattr(report, 'estimate_data', None)
    proposal_data = estimate_data.get('proposal_data') if estimate_data and isinstance(estimate_data, dict) else None
    
    # Check if there's already a Change Order linked to this report
    from ..models.models import Proposal
    existing_change_order = db.query(Proposal).filter(Proposal.approved_report_id == report.id).first()
    
    # If we have proposal_data and no existing Change Order, create a new Proposal (Change Order)
    # This is for backward compatibility with old reports
    if proposal_data and not existing_change_order:
        # Find the latest approved proposal (Change Order or original)
        latest_proposal = db.query(Proposal).filter(
            Proposal.project_id == project_id,
            Proposal.is_change_order == True,
            Proposal.approved_report_id.isnot(None)
        ).order_by(Proposal.change_order_number.desc()).first()
        
        # If no Change Orders, find the original proposal
        if not latest_proposal:
            latest_proposal = db.query(Proposal).filter(
                Proposal.project_id == project_id,
                Proposal.is_change_order == False
            ).order_by(Proposal.created_at.asc()).first()
        
        # Determine the next change order number and find the original proposal
        original_proposal = None
        if latest_proposal:
            if latest_proposal.is_change_order:
                next_change_order_number = (latest_proposal.change_order_number or 0) + 1
                # Find the original proposal using parent_proposal_id
                if latest_proposal.parent_proposal_id:
                    original_proposal = db.query(Proposal).filter(Proposal.id == latest_proposal.parent_proposal_id).first()
            else:
                # latest_proposal is the original
                original_proposal = latest_proposal
                next_change_order_number = 1
        
        # If we still don't have original_proposal, try to find it
        if not original_proposal:
            original_proposal = db.query(Proposal).filter(
                Proposal.project_id == project_id,
                Proposal.is_change_order == False
            ).order_by(Proposal.created_at.asc()).first()
        
        parent_proposal_id = original_proposal.id if original_proposal else None
        
        # Get project to get client_id and site_id
        project = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
        if not project:
            raise HTTPException(status_code=404, detail="Project not found")
        
        # Create new Proposal (Change Order)
        new_proposal = Proposal(
            project_id=project_id,
            client_id=project.client_id,
            site_id=project.site_id,
            is_change_order=True,
            change_order_number=next_change_order_number,
            parent_proposal_id=parent_proposal_id,
            approved_report_id=report.id,
            order_number=latest_proposal.order_number if latest_proposal else None,
            title=f"Change Order {next_change_order_number}",
            data=proposal_data,
        )
        db.add(new_proposal)
        db.flush()
        existing_change_order = new_proposal
    
    # Update report status and related Change Order
    report.approval_status = "approved"
    report.approved_by = user.id
    report.approved_at = datetime.now(timezone.utc)
    
    # Update related Change Order if it exists
    if existing_change_order:
        existing_change_order.approval_status = "approved"
    
    # Continue with estimate logic for compatibility (if estimate_data exists and has items)
    if not estimate_data:
        db.commit()
        return {"status": "ok"}
    
    # Check if we have items to add to estimate (for backward compatibility)
    items = estimate_data.get('items', [])
    if not items:
        db.commit()
        return {"status": "ok"}
    
    # Get or create estimate for the project
    estimate = db.query(Estimate).filter(Estimate.project_id == project_id).first()
    if not estimate:
        # Create new estimate
        estimate = Estimate(
            project_id=project_id,
            markup=estimate_data.get('markup', 0.0),
            notes=None,
            created_by=user.id,
        )
        db.add(estimate)
        db.flush()
    
    # Parse existing UI state from estimate notes
    existing_ui_state = {}
    if estimate.notes:
        try:
            existing_ui_state = json.loads(estimate.notes)
        except:
            pass
    
    # Get items from estimate_data
    items = estimate_data.get('items', [])
    if not items:
        raise HTTPException(status_code=400, detail="Estimate data contains no items")
    
    # Get existing sections from the project's estimate to match section names.
    #
    # IMPORTANT: the EstimateBuilder uses unique section keys (e.g. "Product Section 173...") and
    # stores user-facing labels in `section_names` (e.g. "Product Section"). So matching only by raw
    # section key will create duplicates that *look* identical. We therefore match by display name.
    #
    # Also, sections can exist in UI state (`section_order`) even if there are no items yet,
    # so we must consider both `section_order` and existing items.
    def _norm_section_name(name: str) -> str:
        # normalize for comparison: trim and collapse whitespace, case-insensitive
        return " ".join(str(name).split()).strip().lower()

    section_order_existing = existing_ui_state.get('section_order') or []
    section_names_existing = existing_ui_state.get('section_names') or {}
    if not isinstance(section_names_existing, dict):
        section_names_existing = {}

    canonical_section_key_by_display_norm: dict[str, str] = {}
    canonical_section_key_by_key_norm: dict[str, str] = {}

    def _existing_display_for_key(section_key: str) -> str:
        return str(section_names_existing.get(section_key) or section_key)

    # Prefer the exact section key already present in section_order (source of truth for UI sections)
    for section_key in section_order_existing:
        if not section_key:
            continue
        section_key = str(section_key)
        nk = _norm_section_name(section_key)
        if nk:
            canonical_section_key_by_key_norm.setdefault(nk, section_key)
        nd = _norm_section_name(_existing_display_for_key(section_key))
        if nd:
            canonical_section_key_by_display_norm.setdefault(nd, section_key)

    # Also consider sections from existing items (in case notes is missing / older estimates)
    if estimate.id:
        existing_items = db.query(EstimateItem).filter(EstimateItem.estimate_id == estimate.id).all()
        for it in existing_items:
            if not it.section:
                continue
            section_key = str(it.section)
            nk = _norm_section_name(section_key)
            if nk:
                canonical_section_key_by_key_norm.setdefault(nk, section_key)
            # if the section isn't in section_order, treat its key as its display too
            nd = _norm_section_name(section_key)
            if nd:
                canonical_section_key_by_display_norm.setdefault(nd, section_key)
    
    # Add items to estimate
    total = estimate.total_cost or 0.0
    item_extras = existing_ui_state.get('item_extras', {})
    now = datetime.now(timezone.utc)
    
    # Create a mapping of report section keys to canonical existing section keys.
    # We match primarily by the display name (report sectionNames -> "Product Section"),
    # falling back to key matching.
    report_section_names = estimate_data.get('sectionNames') or estimate_data.get('section_names') or {}
    if not isinstance(report_section_names, dict):
        report_section_names = {}

    section_mapping: dict[str, str] = {}
    for report_section_key in {item.get('section', '') for item in items if item.get('section')}:
        if not report_section_key:
            continue
        rkey = str(report_section_key).strip()
        if not rkey:
            continue

        rdisp = str(report_section_names.get(rkey) or rkey)
        mapped = canonical_section_key_by_display_norm.get(_norm_section_name(rdisp))
        if not mapped:
            mapped = canonical_section_key_by_key_norm.get(_norm_section_name(rkey))
        section_mapping[rkey] = mapped or rkey
    
    for item_data in items:
        price = item_data.get('unit_price')
        if price is None and item_data.get('material_id'):
            material = db.query(Material).filter(Material.id == item_data['material_id']).first()
            price = (material.price or 0.0) if material else 0.0
        elif price is None:
            price = 0.0
        
        quantity = item_data.get('quantity', 0.0)
        line_total = quantity * price
        total += line_total
        
        # Map the section key to match an existing section if it exists (see mapping above).
        report_section = str(item_data.get('section') or '').strip()
        mapped_section = section_mapping.get(report_section, report_section) if report_section else item_data.get('section')
        
        estimate_item = EstimateItem(
            estimate_id=estimate.id,
            material_id=item_data.get('material_id'),
            quantity=quantity,
            unit_price=price,
            total_price=line_total,
            section=mapped_section,
            description=item_data.get('description'),
            item_type=item_data.get('item_type', 'product'),
            added_via_report_id=report.id,
            added_via_report_date=now,
        )
        db.add(estimate_item)
        db.flush()
        
        # Store item extras if they exist
        extras = {}
        if 'qty_required' in item_data:
            extras['qty_required'] = item_data['qty_required']
        if 'unit_required' in item_data:
            extras['unit_required'] = item_data['unit_required']
        if 'markup' in item_data:
            extras['markup'] = item_data['markup']
        if 'taxable' in item_data:
            extras['taxable'] = item_data['taxable']
        if 'labour_journey' in item_data:
            extras['labour_journey'] = item_data['labour_journey']
        if 'labour_men' in item_data:
            extras['labour_men'] = item_data['labour_men']
        if 'labour_journey_type' in item_data:
            extras['labour_journey_type'] = item_data['labour_journey_type']
        if 'unit' in item_data:
            extras['unit'] = item_data['unit']
        
        if extras:
            item_extras[f'item_{estimate_item.id}'] = extras
    
    # Update estimate total_cost
    estimate.total_cost = total
    
    # Update estimate notes with item_extras
    if item_extras:
        existing_ui_state['item_extras'] = item_extras
    estimate.notes = json.dumps(existing_ui_state) if existing_ui_state else None
    
    # Update report approval status
    report.approval_status = "approved"
    report.approved_by = user.id
    report.approved_at = now
    
    db.commit()
    db.refresh(estimate)
    
    # Create audit log for report approval
    try:
        from ..services.audit import create_audit_log
        create_audit_log(
            db=db,
            entity_type="report",
            entity_id=str(report.id),
            action="APPROVE",
            actor_id=str(user.id) if user else None,
            actor_role="user",
            source="api",
            changes_json={
                "approval_status": "approved",
                "items_added": len(items),
                "total_value": total,
            },
            context={
                "project_id": project_id,
                "report_title": getattr(report, 'title', None),
                "estimate_id": str(estimate.id),
            }
        )
    except Exception:
        pass
    
    return {"status": "ok", "estimate_id": estimate.id}


@router.get("/{project_id}/financial-totals")
def get_project_financial_totals(project_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Get total Additional Income and Additional Expense for a project"""
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_read(user, p)
    reports = db.query(ProjectReport).filter(
        ProjectReport.project_id == project_id,
        ProjectReport.financial_type.in_(["additional-income", "additional-expense"])
    ).all()
    
    additional_income = 0.0
    additional_expense = 0.0
    
    for report in reports:
        if not has_project_reports_category_permission(
            user, getattr(report, "category_id", None), action="read", project=p
        ):
            continue
        financial_value = getattr(report, 'financial_value', None) or 0.0
        financial_type = getattr(report, 'financial_type', None)
        
        if financial_type == "additional-income":
            additional_income += financial_value
        elif financial_type == "additional-expense":
            additional_expense += financial_value
    
    return {
        "additional_income": additional_income,
        "additional_expense": additional_expense
    }


# ---- Events ----
@router.get("/{project_id}/events")
def list_project_events(project_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_read(user, p)
    rows = db.query(ProjectEvent).filter(ProjectEvent.project_id == project_id).order_by(ProjectEvent.start_datetime.asc()).all()
    return [
        {
            "id": str(e.id),
            "project_id": str(e.project_id),
            "name": e.name,
            "location": e.location,
            "start_datetime": e.start_datetime.isoformat() if e.start_datetime else None,
            "end_datetime": e.end_datetime.isoformat() if e.end_datetime else None,
            "notes": e.notes,
            "is_all_day": getattr(e, 'is_all_day', False),
            "timezone": getattr(e, 'timezone', None),
            "repeat_type": getattr(e, 'repeat_type', None) or "none",
            "repeat_config": getattr(e, 'repeat_config', None),
            "repeat_until": e.repeat_until.isoformat() if getattr(e, 'repeat_until', None) else None,
            "repeat_count": getattr(e, 'repeat_count', None),
            "exceptions": getattr(e, 'exceptions', None) if isinstance(getattr(e, 'exceptions', None), list) else [],
            "extra_dates": getattr(e, 'extra_dates', None) if isinstance(getattr(e, 'extra_dates', None), list) else [],
            "overrides": getattr(e, 'overrides', None) or {},
            "created_at": e.created_at.isoformat() if e.created_at else None,
            "created_by": str(e.created_by) if e.created_by else None,
        }
        for e in rows
    ]


@router.post("/{project_id}/events")
def create_project_event(project_id: str, payload: dict, db: Session = Depends(get_db), user=Depends(get_current_user)):
    # Validate project exists
    proj = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_write(user, proj)
    
    # Validate required fields
    name = payload.get("name")
    if not name:
        raise HTTPException(status_code=400, detail="name is required")
    
    # Parse datetime strings
    start_datetime_str = payload.get("start_datetime")
    end_datetime_str = payload.get("end_datetime")
    
    if not start_datetime_str:
        raise HTTPException(status_code=400, detail="start_datetime is required")
    if not end_datetime_str:
        raise HTTPException(status_code=400, detail="end_datetime is required")
    
    try:
        # Parse ISO format datetime strings
        start_datetime = datetime.fromisoformat(start_datetime_str.replace('Z', '+00:00'))
        end_datetime = datetime.fromisoformat(end_datetime_str.replace('Z', '+00:00'))
        
        # Ensure timezone-aware
        if start_datetime.tzinfo is None:
            start_datetime = start_datetime.replace(tzinfo=timezone.utc)
        if end_datetime.tzinfo is None:
            end_datetime = end_datetime.replace(tzinfo=timezone.utc)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid datetime format: {str(e)}")
    
    # Validate end is after start
    if end_datetime <= start_datetime:
        raise HTTPException(status_code=400, detail="end_datetime must be after start_datetime")
    
    # Handle recurrence fields
    is_all_day = payload.get("is_all_day", False)
    timezone_str = payload.get("timezone", "America/Vancouver")
    repeat_type = payload.get("repeat_type", "none")
    repeat_config = payload.get("repeat_config")
    repeat_until = payload.get("repeat_until")
    repeat_count = payload.get("repeat_count")
    exceptions = payload.get("exceptions", [])
    extra_dates = payload.get("extra_dates", [])
    overrides = payload.get("overrides", {})
    
    # Parse repeat_until if provided
    repeat_until_dt = None
    if repeat_until:
        try:
            repeat_until_dt = datetime.fromisoformat(str(repeat_until).replace('Z', '+00:00'))
            if repeat_until_dt.tzinfo is None:
                repeat_until_dt = repeat_until_dt.replace(tzinfo=timezone.utc)
        except Exception:
            pass
    
    row = ProjectEvent(
        project_id=project_id,
        name=name,
        location=payload.get("location"),
        start_datetime=start_datetime,
        end_datetime=end_datetime,
        notes=payload.get("notes"),
        is_all_day=is_all_day,
        timezone=timezone_str,
        repeat_type=repeat_type if repeat_type != "none" else None,
        repeat_config=repeat_config,
        repeat_until=repeat_until_dt,
        repeat_count=repeat_count,
        exceptions=exceptions if exceptions else None,
        extra_dates=extra_dates if extra_dates else None,
        overrides=overrides if overrides else None,
        created_by=user.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "name": row.name,
        "location": row.location,
        "start_datetime": row.start_datetime.isoformat() if row.start_datetime else None,
        "end_datetime": row.end_datetime.isoformat() if row.end_datetime else None,
        "notes": row.notes,
        "is_all_day": getattr(row, 'is_all_day', False),
        "timezone": getattr(row, 'timezone', None),
        "repeat_type": getattr(row, 'repeat_type', None) or "none",
        "repeat_config": getattr(row, 'repeat_config', None),
        "repeat_until": row.repeat_until.isoformat() if getattr(row, 'repeat_until', None) else None,
        "repeat_count": getattr(row, 'repeat_count', None),
        "exceptions": getattr(row, 'exceptions', None) if isinstance(getattr(row, 'exceptions', None), list) else [],
        "extra_dates": getattr(row, 'extra_dates', None) if isinstance(getattr(row, 'extra_dates', None), list) else [],
        "overrides": getattr(row, 'overrides', None) or {},
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "created_by": str(row.created_by) if row.created_by else None,
    }


@router.get("/{project_id}/events/{event_id}")
def get_project_event(project_id: str, event_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_read(user, p)
    row = db.query(ProjectEvent).filter(ProjectEvent.id == event_id, ProjectEvent.project_id == project_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Event not found")
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "name": row.name,
        "location": row.location,
        "start_datetime": row.start_datetime.isoformat() if row.start_datetime else None,
        "end_datetime": row.end_datetime.isoformat() if row.end_datetime else None,
        "notes": row.notes,
        "is_all_day": getattr(row, 'is_all_day', False),
        "timezone": getattr(row, 'timezone', None),
        "repeat_type": getattr(row, 'repeat_type', None) or "none",
        "repeat_config": getattr(row, 'repeat_config', None),
        "repeat_until": row.repeat_until.isoformat() if getattr(row, 'repeat_until', None) else None,
        "repeat_count": getattr(row, 'repeat_count', None),
        "exceptions": getattr(row, 'exceptions', None) if isinstance(getattr(row, 'exceptions', None), list) else [],
        "extra_dates": getattr(row, 'extra_dates', None) if isinstance(getattr(row, 'extra_dates', None), list) else [],
        "overrides": getattr(row, 'overrides', None) or {},
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "created_by": str(row.created_by) if row.created_by else None,
    }


@router.patch("/{project_id}/events/{event_id}")
def update_project_event(project_id: str, event_id: str, payload: dict, db: Session = Depends(get_db), user=Depends(get_current_user)):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_write(user, p)
    row = db.query(ProjectEvent).filter(ProjectEvent.id == event_id, ProjectEvent.project_id == project_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Event not found")
    
    # Update fields
    if "name" in payload:
        if not payload["name"]:
            raise HTTPException(status_code=400, detail="name cannot be empty")
        row.name = payload["name"]
    
    if "location" in payload:
        row.location = payload["location"]
    
    if "notes" in payload:
        row.notes = payload["notes"]
    
    # Update recurrence fields
    if "is_all_day" in payload:
        row.is_all_day = bool(payload["is_all_day"])
    
    if "timezone" in payload:
        row.timezone = payload["timezone"]
    
    if "repeat_type" in payload:
        row.repeat_type = payload["repeat_type"] if payload["repeat_type"] != "none" else None
    
    if "repeat_config" in payload:
        row.repeat_config = payload["repeat_config"]
    
    if "repeat_until" in payload:
        if payload["repeat_until"]:
            try:
                repeat_until_dt = datetime.fromisoformat(str(payload["repeat_until"]).replace('Z', '+00:00'))
                if repeat_until_dt.tzinfo is None:
                    repeat_until_dt = repeat_until_dt.replace(tzinfo=timezone.utc)
                row.repeat_until = repeat_until_dt
            except Exception:
                pass
        else:
            row.repeat_until = None
    
    if "repeat_count" in payload:
        row.repeat_count = payload["repeat_count"]
    
    if "exceptions" in payload:
        row.exceptions = payload["exceptions"] if payload["exceptions"] else None
    
    if "extra_dates" in payload:
        row.extra_dates = payload["extra_dates"] if payload["extra_dates"] else None
    
    if "overrides" in payload:
        row.overrides = payload["overrides"] if payload["overrides"] else None
    
    # Handle datetime updates
    start_datetime = row.start_datetime
    end_datetime = row.end_datetime
    
    if "start_datetime" in payload:
        try:
            start_datetime_str = payload["start_datetime"]
            start_datetime = datetime.fromisoformat(start_datetime_str.replace('Z', '+00:00'))
            if start_datetime.tzinfo is None:
                start_datetime = start_datetime.replace(tzinfo=timezone.utc)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Invalid start_datetime format: {str(e)}")
    
    if "end_datetime" in payload:
        try:
            end_datetime_str = payload["end_datetime"]
            end_datetime = datetime.fromisoformat(end_datetime_str.replace('Z', '+00:00'))
            if end_datetime.tzinfo is None:
                end_datetime = end_datetime.replace(tzinfo=timezone.utc)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Invalid end_datetime format: {str(e)}")
    
    # Validate end is after start
    if end_datetime <= start_datetime:
        raise HTTPException(status_code=400, detail="end_datetime must be after start_datetime")
    
    row.start_datetime = start_datetime
    row.end_datetime = end_datetime
    
    db.commit()
    db.refresh(row)
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "name": row.name,
        "location": row.location,
        "start_datetime": row.start_datetime.isoformat() if row.start_datetime else None,
        "end_datetime": row.end_datetime.isoformat() if row.end_datetime else None,
        "notes": row.notes,
        "is_all_day": getattr(row, 'is_all_day', False),
        "timezone": getattr(row, 'timezone', None),
        "repeat_type": getattr(row, 'repeat_type', None) or "none",
        "repeat_config": getattr(row, 'repeat_config', None),
        "repeat_until": row.repeat_until.isoformat() if getattr(row, 'repeat_until', None) else None,
        "repeat_count": getattr(row, 'repeat_count', None),
        "exceptions": getattr(row, 'exceptions', None) if isinstance(getattr(row, 'exceptions', None), list) else [],
        "extra_dates": getattr(row, 'extra_dates', None) if isinstance(getattr(row, 'extra_dates', None), list) else [],
        "overrides": getattr(row, 'overrides', None) or {},
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "created_by": str(row.created_by) if row.created_by else None,
    }


@router.delete("/{project_id}/events/{event_id}")
def delete_project_event(project_id: str, event_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_write(user, p)
    row = db.query(ProjectEvent).filter(ProjectEvent.id == event_id, ProjectEvent.project_id == project_id).first()
    if not row:
        return {"status": "ok"}
    db.delete(row)
    db.commit()
    return {"status": "ok"}


# ---- Timesheets ----
@router.get("/{project_id}/timesheet")
def list_timesheet(project_id: str, month: Optional[str] = None, user_id: Optional[str] = None, db: Session = Depends(get_db), user: User = Depends(get_current_user), _=Depends(require_permissions("business:projects:timesheet:read", "hr:timesheet:read", "timesheet:read"))):
    from ..routes.settings import calculate_break_minutes

    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_read(user, p)
    
    # Calculate date range for month filter
    date_start = None
    date_end = None
    if month:
        try:
            from datetime import datetime
            dt = datetime.strptime(month+"-01", "%Y-%m-%d").date()
            y = dt.year; m = dt.month
            from datetime import date as date_type
            from calendar import monthrange
            date_start = date_type(y, m, 1)
            date_end = date_type(y, m, monthrange(y, m)[1])
        except Exception:
            pass
    
    # First, get all attendances for this project through shifts
    # This ensures we use the same data source as the attendance table
    from ..models.models import Shift, Attendance
    from sqlalchemy import and_, or_, func
    
    # Get all shifts for this project
    shifts_query = db.query(Shift).filter(Shift.project_id == project_id)
    if date_start and date_end:
        shifts_query = shifts_query.filter(Shift.date >= date_start, Shift.date <= date_end)
    shifts = shifts_query.all()
    shift_ids = [s.id for s in shifts]
    
    # Get all attendances for these shifts
    attendances = []
    if shift_ids:
        # Build date range for attendance query
        if date_start and date_end:
            date_start_dt = datetime.combine(date_start, time.min).replace(tzinfo=timezone.utc)
            date_end_dt = datetime.combine(date_end + timedelta(days=1), time.min).replace(tzinfo=timezone.utc)
            attendances_query = db.query(Attendance).filter(
                Attendance.shift_id.in_(shift_ids),
                or_(
                    and_(
                        Attendance.clock_in_time.isnot(None),
                        Attendance.clock_in_time >= date_start_dt,
                        Attendance.clock_in_time < date_end_dt
                    ),
                    and_(
                        Attendance.clock_in_time.is_(None),
                        Attendance.clock_out_time.isnot(None),
                        Attendance.clock_out_time >= date_start_dt,
                        Attendance.clock_out_time < date_end_dt
                    )
                )
            )
        else:
            attendances_query = db.query(Attendance).filter(Attendance.shift_id.in_(shift_ids))
        
        if user_id:
            attendances_query = attendances_query.filter(Attendance.worker_id == user_id)
        
        attendances = attendances_query.order_by(
            func.coalesce(Attendance.clock_in_time, Attendance.clock_out_time).asc()
        ).all()
    
    seen_att_ids = {a.id for a in attendances}
    try:
        project_uuid = uuid.UUID(str(project_id))
    except (ValueError, TypeError):
        project_uuid = None
    if project_uuid is not None:
        extra_q = db.query(Attendance).filter(
            or_(
                Attendance.project_id == project_uuid,
                and_(
                    Attendance.shift_id.is_(None),
                    Attendance.reason_text.like(f"JOB_TYPE:{project_id}%"),
                ),
            )
        )
        if date_start and date_end:
            date_start_dt = datetime.combine(date_start, time.min).replace(tzinfo=timezone.utc)
            date_end_dt = datetime.combine(date_end + timedelta(days=1), time.min).replace(tzinfo=timezone.utc)
            extra_q = extra_q.filter(
                or_(
                    and_(
                        Attendance.clock_in_time.isnot(None),
                        Attendance.clock_in_time >= date_start_dt,
                        Attendance.clock_in_time < date_end_dt,
                    ),
                    and_(
                        Attendance.clock_in_time.is_(None),
                        Attendance.clock_out_time.isnot(None),
                        Attendance.clock_out_time >= date_start_dt,
                        Attendance.clock_out_time < date_end_dt,
                    ),
                )
            )
        if user_id:
            extra_q = extra_q.filter(Attendance.worker_id == user_id)
        for extra in extra_q.all():
            if extra.id not in seen_att_ids:
                attendances.append(extra)
                seen_att_ids.add(extra.id)
    
    # Get user and profile info for attendances
    worker_ids = list(set([str(a.worker_id) for a in attendances]))
    users_dict = {}
    profiles_dict = {}
    if worker_ids:
        try:
            worker_ids_uuid = [uuid.UUID(wid) for wid in worker_ids]
            users = db.query(User).filter(User.id.in_(worker_ids_uuid)).all()
            users_dict = {str(u.id): u for u in users}
            profiles = db.query(EmployeeProfile).filter(EmployeeProfile.user_id.in_(worker_ids_uuid)).all()
            profiles_dict = {str(p.user_id): p for p in profiles}
        except Exception:
            pass
    
    # Build shifts dict for quick lookup
    shifts_dict = {str(s.id): s for s in shifts}
    
    # Convert attendances to timesheet format (same as attendance table)
    out = []
    for att in attendances:
        worker = users_dict.get(str(att.worker_id))
        profile = profiles_dict.get(str(att.worker_id))
        
        # Get worker name
        worker_name = worker.username if worker else "Unknown"
        if profile:
            name = (profile.preferred_name or '').strip()
            if not name:
                first = (profile.first_name or '').strip()
                last = (profile.last_name or '').strip()
                name = ' '.join([x for x in [first, last] if x])
            if name:
                worker_name = name
        
        # Get work_date from clock_in_time or clock_out_time
        work_date = None
        if att.clock_in_time:
            work_date = att.clock_in_time.date()
        elif att.clock_out_time:
            work_date = att.clock_out_time.date()
        
        if not work_date:
            continue
        
        # Calculate hours_worked (same as attendance table)
        hours_worked = None
        if att.clock_in_time and att.clock_out_time:
            diff = att.clock_out_time - att.clock_in_time
            hours_worked = diff.total_seconds() / 3600  # Convert to hours
        
        # Use break_minutes from database (already calculated and saved, including manual breaks)
        # Only calculate if not already set in database
        break_minutes = att.break_minutes
        if break_minutes is None and att.clock_in_time and att.clock_out_time:
            # Fallback: calculate if not set (for old records or edge cases)
            break_minutes = calculate_break_minutes(
                db, att.worker_id, att.clock_in_time, att.clock_out_time
            )
        
        # Calculate net hours (hours - break)
        net_hours = hours_worked
        if hours_worked is not None and break_minutes is not None and break_minutes > 0:
            net_hours = max(0, hours_worked - (break_minutes / 60))
        
        # Get shift for notes
        shift = shifts_dict.get(str(att.shift_id)) if att.shift_id else None
        shift_deleted = False
        shift_deleted_by = None
        shift_deleted_at = None
        
        # Check if shift was deleted (soft-delete uses status="deleted")
        if att.shift_id and (not shift or getattr(shift, "status", None) == "deleted"):
            shift_deleted = True
            # Get information about who deleted the shift from audit log
            delete_log = db.query(AuditLog).filter(
                AuditLog.entity_type == "shift",
                AuditLog.entity_id == att.shift_id,
                AuditLog.action == "DELETE"
            ).order_by(AuditLog.timestamp_utc.desc()).first()
            
            if delete_log:
                shift_deleted_at = delete_log.timestamp_utc.isoformat() if delete_log.timestamp_utc else None
                # Get actor name
                actor = db.query(User).filter(User.id == delete_log.actor_id).first()
                if actor:
                    shift_deleted_by = actor.username or actor.email or str(delete_log.actor_id)
                else:
                    shift_deleted_by = str(delete_log.actor_id)
        
        notes = f"Clock-in via attendance system"
        if shift and shift.job_name:
            notes = f"Clock-in via attendance system - {shift.job_name}"
        
        # Format times - convert from UTC to local timezone before extracting time
        from ..config import settings
        import pytz
        start_time_str = None
        end_time_str = None
        local_tz = pytz.timezone(settings.tz_default)
        if att.clock_in_time:
            # Convert UTC to local timezone
            local_time = att.clock_in_time.astimezone(local_tz)
            start_time_str = local_time.time().isoformat()
        if att.clock_out_time:
            # Convert UTC to local timezone
            local_time = att.clock_out_time.astimezone(local_tz)
            end_time_str = local_time.time().isoformat()
        
        entry_dict = {
            "id": f"attendance_{att.id}",  # Prefix to distinguish from ProjectTimeEntry
            "project_id": str(project_id),
            "user_id": str(att.worker_id),
            "user_name": worker_name,
            "user_avatar_file_id": str(profile.profile_photo_file_id) if (profile and profile.profile_photo_file_id) else None,
            "work_date": work_date.isoformat(),
            "start_time": start_time_str,
            "end_time": end_time_str,
            "minutes": int(net_hours * 60) if net_hours is not None else 0,  # Net minutes (after break)
            "break_minutes": break_minutes if break_minutes is not None else 0,
            "notes": notes,
            "created_at": att.created_at.isoformat() if att.created_at else None,
            "is_approved": att.status == "approved",
            "approved_at": att.approved_at.isoformat() if att.approved_at else None,
            "approved_by": str(att.approved_by) if att.approved_by else None,
            "is_from_attendance": True,  # Flag to indicate this comes from attendance
            "attendance_id": str(att.id),  # Store attendance ID for reference
        }
        
        # Add shift deleted information if applicable
        if shift_deleted:
            entry_dict["shift_deleted"] = True
            entry_dict["shift_deleted_by"] = shift_deleted_by
            entry_dict["shift_deleted_at"] = shift_deleted_at
        
        out.append(entry_dict)
    
    # Also include regular ProjectTimeEntry records (manual entries without attendance)
    # join with users and employee_profiles for display
    q = db.query(ProjectTimeEntry, User, EmployeeProfile).join(User, User.id == ProjectTimeEntry.user_id).outerjoin(EmployeeProfile, EmployeeProfile.user_id == User.id).filter(ProjectTimeEntry.project_id == project_id)
    if month:
        try:
            from datetime import datetime
            dt = datetime.strptime(month+"-01", "%Y-%m-%d").date()
            y = dt.year; m = dt.month
            from sqlalchemy import extract
            q = q.filter(extract('year', ProjectTimeEntry.work_date) == y, extract('month', ProjectTimeEntry.work_date) == m)
        except Exception:
            pass
    if user_id:
        q = q.filter(ProjectTimeEntry.user_id == user_id)
    rows = q.order_by(ProjectTimeEntry.work_date.asc(), ProjectTimeEntry.start_time.asc()).all()
    for r,u,ep in rows:
        # Check if this entry already has an attendance record (to avoid duplicates)
        # We'll skip manual entries that have corresponding attendance
        entry_date = r.work_date
        entry_user_id = str(r.user_id)
        if getattr(r, "source_attendance_id", None):
            continue
        has_attendance = any(
            str(a.worker_id) == entry_user_id and 
            ((a.clock_in_time and a.clock_in_time.date() == entry_date) or 
             (a.clock_out_time and a.clock_out_time.date() == entry_date))
            for a in attendances
        )
        
        # Only include leftover orphan rows that don't have attendance
        if not has_attendance:
            out.append({
                "id": str(r.id),
                "project_id": str(r.project_id),
                "user_id": str(r.user_id),
                "user_name": (getattr(ep,'preferred_name',None) or ((' '.join([getattr(ep,'first_name',None) or '', getattr(ep,'last_name',None) or '']).strip()) if ep else '') or u.username),
                "user_avatar_file_id": str(getattr(ep,'profile_photo_file_id')) if (ep and getattr(ep,'profile_photo_file_id', None)) else None,
                "work_date": r.work_date.isoformat(),
                "start_time": getattr(r,'start_time', None).isoformat() if getattr(r,'start_time', None) else None,
                "end_time": getattr(r,'end_time', None).isoformat() if getattr(r,'end_time', None) else None,
                "minutes": r.minutes,
                "break_minutes": 0,  # Manual entries don't have break
                "notes": r.notes,
                "created_at": r.created_at.isoformat() if getattr(r,'created_at', None) else None,
                "is_approved": bool(getattr(r,'is_approved', False)),
                "approved_at": getattr(r,'approved_at', None).isoformat() if getattr(r,'approved_at', None) else None,
                "approved_by": str(getattr(r,'approved_by', None)) if getattr(r,'approved_by', None) else None,
                "is_from_attendance": False,
            })
    
    # Sort by work_date and start_time (handle None values)
    out.sort(key=lambda x: (x.get("work_date") or "", x.get("start_time") or ""))
    
    return out


@router.post("/{project_id}/timesheet")
def create_time_entry(project_id: str, payload: dict, db: Session = Depends(get_db), user=Depends(get_current_user), _=Depends(require_permissions("business:projects:timesheet:write", "hr:timesheet:write", "timesheet:write"))):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_write(user, p)
    from datetime import datetime as _dt
    from datetime import time as _time
    from datetime import timedelta as _td
    from ..config import settings as _settings
    from ..services.time_rules import local_to_utc as _local_to_utc
    from ..services.time_calculation import round_clock_datetime as _round_clock
    from ..services.attendance_period import apply_attendance_period_fields as _apply_period
    from ..routes.settings import calculate_break_minutes as _calc_break
    from ..models.models import Attendance as _Attendance
    from ..routes.dispatch import _maybe_sync_pte_from_attendance

    work_date = payload.get("work_date")
    minutes = int(payload.get("minutes") or 0)
    notes = payload.get("notes")
    start_time = payload.get("start_time")
    end_time = payload.get("end_time")
    target_user_id = payload.get("user_id") or str(user.id)
    if not work_date:
        raise HTTPException(status_code=400, detail="work_date required")
    try:
        d = _dt.strptime(work_date, "%Y-%m-%d").date()
    except Exception:
        raise HTTPException(status_code=400, detail="invalid date")
    st = None; et = None
    try:
        if start_time: st = _time.fromisoformat(start_time)
    except Exception:
        st = None
    try:
        if end_time: et = _time.fromisoformat(end_time)
    except Exception:
        et = None
    try:
        from uuid import UUID as _UUID
        target_uuid = _UUID(str(target_user_id))
    except Exception:
        target_uuid = user.id

    hours_only = (not st or not et) and minutes > 0
    clock_in = None
    clock_out = None
    if st:
        clock_in = _local_to_utc(_dt.combine(d, st), _settings.tz_default)
        if clock_in.tzinfo is None:
            clock_in = clock_in.replace(tzinfo=timezone.utc)
        if not hours_only:
            clock_in = _round_clock(clock_in)
    if et:
        clock_out = _local_to_utc(_dt.combine(d, et), _settings.tz_default)
        if clock_out.tzinfo is None:
            clock_out = clock_out.replace(tzinfo=timezone.utc)
        if not hours_only:
            clock_out = _round_clock(clock_out)
    declared = None
    entry_kind = "hours_only" if hours_only else "clock"
    if hours_only:
        declared = minutes / 60.0
        if clock_in is None:
            clock_in = _local_to_utc(_dt.combine(d, _time.min), _settings.tz_default)
            if clock_in.tzinfo is None:
                clock_in = clock_in.replace(tzinfo=timezone.utc)
        if clock_out is None:
            clock_out = clock_in + _td(minutes=minutes)

    now_utc = datetime.now(timezone.utc)
    break_minutes = None
    if clock_in and clock_out and not hours_only:
        break_minutes = _calc_break(db, target_uuid, clock_in, clock_out)

    attendance = _Attendance(
        shift_id=None,
        worker_id=target_uuid,
        clock_in_time=clock_in,
        clock_in_entered_utc=now_utc if clock_in else None,
        clock_out_time=clock_out,
        clock_out_entered_utc=now_utc if clock_out else None,
        status="approved",
        source="admin",
        created_by=user.id,
        break_minutes=break_minutes,
        mocked_flag=False,
    )
    attendance.approved_at = now_utc
    attendance.approved_by = user.id
    _apply_period(
        db,
        attendance,
        {
            "project_id": str(project_id),
            "entry_kind": entry_kind,
            "declared_hours": declared,
            "reason_text": notes or "",
        },
        job_type=str(project_id),
    )
    attendance.updated_at = now_utc
    attendance.updated_by = user.id
    db.add(attendance)
    db.commit()
    db.refresh(attendance)
    _maybe_sync_pte_from_attendance(db, attendance, _settings.tz_default, True)

    row_id = f"attendance_{attendance.id}"
    
    # Create audit log with rich context
    try:
        from ..services.audit import create_audit_log
        from ..services.permissions import is_admin, is_supervisor
        
        # Determine actor role
        actor_role = "worker"
        if is_admin(user, db):
            actor_role = "admin"
        elif is_supervisor(user, db):
            actor_role = "supervisor"
        
        # Get affected user name
        affected_user = db.query(User, EmployeeProfile).outerjoin(
            EmployeeProfile, EmployeeProfile.user_id == User.id
        ).filter(User.id == target_uuid).first()
        affected_user_name = None
        if affected_user:
            u, ep = affected_user
            if ep:
                affected_user_name = f"{ep.first_name or ''} {ep.last_name or ''}".strip() or u.username
            else:
                affected_user_name = u.username
        
        # Get project name
        proj = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
        project_name = proj.name if proj else None
        
        create_audit_log(
            db=db,
            entity_type="timesheet_entry",
            entity_id=str(attendance.id),
            action="CREATE",
            actor_id=str(user.id),
            actor_role=actor_role,
            source="api",
            changes_json={
                "minutes": minutes,
                "work_date": d.isoformat(),
                "notes": notes or None,
                "start_time": start_time,
                "end_time": end_time,
                "attendance_id": str(attendance.id),
            },
            context={
                "project_id": str(project_id),
                "project_name": project_name,
                "affected_user_id": str(target_uuid),
                "affected_user_name": affected_user_name,
            }
        )
    except Exception:
        pass
    
    return {"id": row_id}


@router.patch("/{project_id}/timesheet/{entry_id}")
def update_time_entry(project_id: str, entry_id: str, payload: dict, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """
    Update a timesheet entry.
    - For manual ProjectTimeEntry: requires timesheet write permission.
    - For attendance-backed entries (id startswith "attendance_"): requires HR Attendance write permission.
    """
    from ..auth.security import _has_permission
    from ..services.permissions import is_admin
    from fastapi import HTTPException

    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_write(user, p)

    # Attendance-backed entry (prefixed with "attendance_")
    if entry_id.startswith("attendance_"):
        if not (is_admin(user, db) or _has_permission(user, "hr:attendance:write") or _has_permission(user, "hr:users:edit:timesheet") or _has_permission(user, "users:write")):
            raise HTTPException(status_code=403, detail="You do not have permission to edit attendance records")

        attendance_id_str = entry_id.replace("attendance_", "")
        try:
            attendance_uuid = uuid.UUID(attendance_id_str)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid attendance ID format")

        from ..models.models import Attendance, Shift, Project, ProjectTimeEntry
        attendance = db.query(Attendance).filter(Attendance.id == attendance_uuid).first()
        if not attendance:
            raise HTTPException(status_code=404, detail="Attendance not found")

        # Verify attendance belongs to this project through shift
        shift = None
        if attendance.shift_id:
            shift = db.query(Shift).filter(Shift.id == attendance.shift_id).first()
            if shift and str(shift.project_id) != project_id:
                raise HTTPException(status_code=403, detail="Attendance does not belong to this project")
        else:
            # Direct attendances (no shift) cannot be edited from a project-scoped timesheet
            raise HTTPException(status_code=403, detail="Attendance is not linked to a project shift")

        # Parse start/end times (local HH:MM:SS)
        start_time = payload.get("start_time")
        end_time = payload.get("end_time")
        if not start_time or not end_time:
            raise HTTPException(status_code=400, detail="start_time and end_time are required")
        try:
            from datetime import time as _time
            st = _time.fromisoformat(str(start_time))
            et = _time.fromisoformat(str(end_time))
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid time format")

        # Convert local times to UTC datetimes using the same timezone used by the timesheet UI
        base_dt = attendance.clock_in_time or attendance.clock_out_time
        if not base_dt:
            raise HTTPException(status_code=400, detail="Attendance has no time data to update")

        from ..config import settings
        import pytz
        from datetime import datetime, timedelta

        local_tz = pytz.timezone(settings.tz_default)
        local_date = base_dt.astimezone(local_tz).date()

        start_local = local_tz.localize(datetime.combine(local_date, st))
        end_local = local_tz.localize(datetime.combine(local_date, et))
        if end_local <= start_local:
            end_local = end_local + timedelta(days=1)

        start_utc = start_local.astimezone(pytz.UTC)
        end_utc = end_local.astimezone(pytz.UTC)

        # Conflict check (reuse existing helper)
        from ..routes.settings import check_attendance_conflict, calculate_break_minutes
        conflict_error = check_attendance_conflict(
            db, attendance.worker_id, start_utc, end_utc, exclude_attendance_id=attendance.id, timezone_str=settings.tz_default
        )
        if conflict_error:
            # Improve message to "update" context
            raise HTTPException(status_code=400, detail=str(conflict_error).replace("Cannot create attendance:", "Cannot update attendance:"))

        before = {
            "clock_in_time": attendance.clock_in_time.isoformat() if attendance.clock_in_time else None,
            "clock_out_time": attendance.clock_out_time.isoformat() if attendance.clock_out_time else None,
            "break_minutes": attendance.break_minutes,
        }

        attendance.clock_in_time = start_utc
        attendance.clock_out_time = end_utc
        # Use break_minutes from payload if provided, otherwise preserve existing manual break
        manual_break = None
        if "break_minutes" in payload and payload["break_minutes"] is not None:
            manual_break = int(payload["break_minutes"])
        elif attendance.break_minutes is not None:
            manual_break = attendance.break_minutes
        attendance.break_minutes = calculate_break_minutes(db, attendance.worker_id, attendance.clock_in_time, attendance.clock_out_time, manual_break_minutes=manual_break)

        # Keep ProjectTimeEntry (synced row) in sync when present
        te = db.query(ProjectTimeEntry).filter(ProjectTimeEntry.source_attendance_id == attendance.id).first()
        if not te:
            try:
                project_uuid = uuid.UUID(project_id)
                work_date = shift.date if shift else local_date
                te = db.query(ProjectTimeEntry).filter(
                    ProjectTimeEntry.project_id == project_uuid,
                    ProjectTimeEntry.user_id == attendance.worker_id,
                    ProjectTimeEntry.work_date == work_date,
                    ProjectTimeEntry.notes.ilike("%attendance system%")
                ).first()
            except Exception:
                te = None

        if te:
            total_minutes = int((end_utc - start_utc).total_seconds() / 60)
            break_min = attendance.break_minutes or 0
            te.start_time = st
            te.end_time = et
            te.minutes = max(0, total_minutes - break_min)
            try:
                if getattr(te, "source_attendance_id", None) is None:
                    te.source_attendance_id = attendance.id
            except Exception:
                pass

        db.commit()

        after = {
            "clock_in_time": attendance.clock_in_time.isoformat() if attendance.clock_in_time else None,
            "clock_out_time": attendance.clock_out_time.isoformat() if attendance.clock_out_time else None,
            "break_minutes": attendance.break_minutes,
        }

        # Create audit log with rich context
        try:
            from ..services.audit import create_audit_log
            from ..services.permissions import is_admin, is_supervisor
            
            # Determine actor role
            actor_role = "worker"
            if is_admin(user, db):
                actor_role = "admin"
            elif is_supervisor(user, db):
                actor_role = "supervisor"
            
            # Get affected user name
            affected_user = db.query(User, EmployeeProfile).outerjoin(
                EmployeeProfile, EmployeeProfile.user_id == User.id
            ).filter(User.id == attendance.worker_id).first()
            affected_user_name = None
            if affected_user:
                u, ep = affected_user
                if ep:
                    affected_user_name = f"{ep.first_name or ''} {ep.last_name or ''}".strip() or u.username
                else:
                    affected_user_name = u.username
            
            # Get project name
            proj = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
            project_name = proj.name if proj else None
            
            # Get work date
            work_date = local_date.isoformat() if local_date else None
            
            create_audit_log(
                db=db,
                entity_type="timesheet_entry",
                entity_id=str(attendance.id),
                action="UPDATE",
                actor_id=str(user.id),
                actor_role=actor_role,
                source="api",
                changes_json={
                    "before": before,
                    "after": after,
                    "source": "attendance",
                },
                context={
                    "project_id": str(project_id),
                    "project_name": project_name,
                    "affected_user_id": str(attendance.worker_id),
                    "affected_user_name": affected_user_name,
                    "attendance_id": str(attendance.id),
                    "work_date": work_date,
                }
            )
        except Exception:
            pass

        return {"status": "ok"}

    # Manual ProjectTimeEntry update
    if not (is_admin(user, db) or _has_permission(user, "business:projects:timesheet:write") or _has_permission(user, "hr:timesheet:write") or _has_permission(user, "timesheet:write")):
        raise HTTPException(status_code=403, detail="You do not have permission to edit time entries")

    row = db.query(ProjectTimeEntry).filter(ProjectTimeEntry.id == entry_id, ProjectTimeEntry.project_id == project_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Not found")

    before = {"work_date": row.work_date.isoformat(), "minutes": row.minutes, "notes": row.notes, "start_time": getattr(row,'start_time', None).isoformat() if getattr(row,'start_time', None) else None, "end_time": getattr(row,'end_time', None).isoformat() if getattr(row,'end_time', None) else None, "is_approved": bool(getattr(row,'is_approved', False))}
    work_date = payload.get("work_date")
    minutes = payload.get("minutes")
    notes = payload.get("notes")
    start_time = payload.get("start_time")
    end_time = payload.get("end_time")
    if work_date is not None:
        try:
            from datetime import datetime as _dt
            row.work_date = _dt.strptime(str(work_date), "%Y-%m-%d").date()
        except Exception:
            pass
    if minutes is not None:
        try:
            row.minutes = int(minutes)
        except Exception:
            pass
    if notes is not None:
        row.notes = notes
    if start_time is not None:
        try:
            from datetime import time as _time
            row.start_time = _time.fromisoformat(str(start_time)) if start_time else None
        except Exception:
            pass
    if end_time is not None:
        try:
            from datetime import time as _time
            row.end_time = _time.fromisoformat(str(end_time)) if end_time else None
        except Exception:
            pass
    db.commit()
    after = {"work_date": row.work_date.isoformat(), "minutes": row.minutes, "notes": row.notes, "start_time": getattr(row,'start_time', None).isoformat() if getattr(row,'start_time', None) else None, "end_time": getattr(row,'end_time', None).isoformat() if getattr(row,'end_time', None) else None, "is_approved": bool(getattr(row,'is_approved', False))}
    
    # Create audit log with rich context
    try:
        from ..services.audit import create_audit_log
        from ..services.permissions import is_admin, is_supervisor
        
        # Determine actor role
        actor_role = "worker"
        if is_admin(user, db):
            actor_role = "admin"
        elif is_supervisor(user, db):
            actor_role = "supervisor"
        
        # Get affected user name
        affected_user = db.query(User, EmployeeProfile).outerjoin(
            EmployeeProfile, EmployeeProfile.user_id == User.id
        ).filter(User.id == row.user_id).first()
        affected_user_name = None
        if affected_user:
            u, ep = affected_user
            if ep:
                affected_user_name = f"{ep.first_name or ''} {ep.last_name or ''}".strip() or u.username
            else:
                affected_user_name = u.username
        
        # Get project name
        proj = db.query(Project).filter(Project.id == row.project_id, Project.deleted_at.is_(None)).first()
        project_name = proj.name if proj else None
        
        create_audit_log(
            db=db,
            entity_type="timesheet_entry",
            entity_id=str(row.id),
            action="UPDATE",
            actor_id=str(user.id),
            actor_role=actor_role,
            source="api",
            changes_json={
                "before": before,
                "after": after,
            },
            context={
                "project_id": str(row.project_id),
                "project_name": project_name,
                "affected_user_id": str(row.user_id),
                "affected_user_name": affected_user_name,
            }
        )
    except Exception:
        pass
    
    return {"status":"ok"}


@router.delete("/{project_id}/timesheet/{entry_id}")
def delete_time_entry(project_id: str, entry_id: str, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """
    Delete a timesheet entry.
    - For manual ProjectTimeEntry: requires timesheet write permission.
    - For attendance-backed entries (id startswith "attendance_"): requires HR Attendance write permission.
    """
    from ..auth.security import _has_permission
    from ..services.permissions import is_admin
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_write(user, p)
    # Attendance-backed entry (prefixed with "attendance_")
    if entry_id.startswith("attendance_"):
        if not (is_admin(user, db) or _has_permission(user, "hr:attendance:write") or _has_permission(user, "hr:users:edit:timesheet") or _has_permission(user, "users:write")):
            from fastapi import HTTPException
            raise HTTPException(status_code=403, detail="You do not have permission to delete attendance records")

        # Extract attendance ID
        attendance_id_str = entry_id.replace("attendance_", "")
        try:
            attendance_uuid = uuid.UUID(attendance_id_str)
        except ValueError:
            from fastapi import HTTPException
            raise HTTPException(status_code=400, detail="Invalid attendance ID format")
        
        # Get attendance record
        from ..models.models import Attendance
        attendance = db.query(Attendance).filter(Attendance.id == attendance_uuid).first()
        if not attendance:
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="Attendance not found")
        
        # Verify attendance belongs to this project through shift
        if attendance.shift_id:
            from ..models.models import Shift
            shift = db.query(Shift).filter(Shift.id == attendance.shift_id).first()
            if shift and str(shift.project_id) != project_id:
                from fastapi import HTTPException
                raise HTTPException(status_code=403, detail="Attendance does not belong to this project")
        
        # Get work_date for log
        work_date = None
        if attendance.clock_in_time:
            work_date = attendance.clock_in_time.date()
        elif attendance.clock_out_time:
            work_date = attendance.clock_out_time.date()
        
        # Calculate hours and break for log
        hours_worked = None
        break_minutes = None
        if attendance.clock_in_time and attendance.clock_out_time:
            diff = attendance.clock_out_time - attendance.clock_in_time
            hours_worked = diff.total_seconds() / 3600
            from ..routes.settings import calculate_break_minutes
            break_minutes = calculate_break_minutes(
                db, attendance.worker_id, attendance.clock_in_time, attendance.clock_out_time
            )
        
        # Format times for log
        start_time_str = None
        end_time_str = None
        if attendance.clock_in_time:
            start_time_str = attendance.clock_in_time.time().isoformat()
        if attendance.clock_out_time:
            end_time_str = attendance.clock_out_time.time().isoformat()
        
        # Create audit log with rich context before deleting
        try:
            from ..services.audit import create_audit_log
            from ..services.permissions import is_admin, is_supervisor
            
            # Determine actor role
            actor_role = "worker"
            if is_admin(user, db):
                actor_role = "admin"
            elif is_supervisor(user, db):
                actor_role = "supervisor"
            
            # Get affected user name
            affected_user = db.query(User, EmployeeProfile).outerjoin(
                EmployeeProfile, EmployeeProfile.user_id == User.id
            ).filter(User.id == attendance.worker_id).first()
            affected_user_name = None
            if affected_user:
                u, ep = affected_user
                if ep:
                    affected_user_name = f"{ep.first_name or ''} {ep.last_name or ''}".strip() or u.username
                else:
                    affected_user_name = u.username
            
            # Get project name
            proj = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
            project_name = proj.name if proj else None
            
            create_audit_log(
                db=db,
                entity_type="timesheet_entry",
                entity_id=str(attendance_uuid),
                action="DELETE",
                actor_id=str(user.id),
                actor_role=actor_role,
                source="api",
                changes_json={
                    "work_date": work_date.isoformat() if work_date else None,
                    "start_time": start_time_str,
                    "end_time": end_time_str,
                    "hours_worked": hours_worked,
                    "break_minutes": break_minutes,
                    "source": "attendance",
                },
                context={
                    "project_id": str(project_id),
                    "project_name": project_name,
                    "affected_user_id": str(attendance.worker_id),
                    "affected_user_name": affected_user_name,
                    "attendance_id": str(attendance_uuid),
                }
            )
        except Exception:
            pass
        
        # If this attendance had a synced ProjectTimeEntry (created on approval), delete it too.
        # Prefer precise linkage by source_attendance_id; fallback to legacy note pattern.
        try:
            from ..models.models import ProjectTimeEntry
            from sqlalchemy import or_, and_
            q = db.query(ProjectTimeEntry).filter(
                ProjectTimeEntry.project_id == uuid.UUID(project_id) if isinstance(project_id, str) else project_id,
                ProjectTimeEntry.user_id == attendance.worker_id,
            )
            if work_date:
                q = q.filter(ProjectTimeEntry.work_date == work_date)
            q = q.filter(
                or_(
                    ProjectTimeEntry.source_attendance_id == attendance.id,
                    and_(
                        ProjectTimeEntry.source_attendance_id.is_(None),
                        ProjectTimeEntry.notes.ilike("%attendance system%"),
                    ),
                )
            )
            for te in q.all():
                db.delete(te)
        except Exception:
            # Non-critical: do not block attendance deletion if cleanup fails
            pass
        
        # Delete the attendance record
        db.delete(attendance)
        db.commit()

        # For attendance deletes, we are done (do not run the ProjectTimeEntry reset logic below)
        return {"status": "ok"}

    # Manual ProjectTimeEntry delete
    if not (is_admin(user, db) or _has_permission(user, "business:projects:timesheet:write") or _has_permission(user, "hr:timesheet:write") or _has_permission(user, "timesheet:write")):
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="You do not have permission to delete time entries")

    else:
        # Regular ProjectTimeEntry
        row = db.query(ProjectTimeEntry).filter(ProjectTimeEntry.id == entry_id, ProjectTimeEntry.project_id == project_id).first()
        if not row:
            return {"status":"ok"}
        
        # Store entry data before deletion for attendance lookup
        entry_user_id = row.user_id
        entry_work_date = row.work_date
        entry_start_time = row.start_time
        entry_end_time = row.end_time
        entry_minutes = row.minutes
        entry_notes = row.notes
        entry_project_id = row.project_id
        entry_id = row.id
        
        # Create audit log with rich context before deleting
        try:
            from ..services.audit import create_audit_log
            from ..services.permissions import is_supervisor
            
            # Determine actor role
            actor_role = "worker"
            if is_admin(user, db):
                actor_role = "admin"
            elif is_supervisor(user, db):
                actor_role = "supervisor"
            
            # Get affected user name
            affected_user = db.query(User, EmployeeProfile).outerjoin(
                EmployeeProfile, EmployeeProfile.user_id == User.id
            ).filter(User.id == entry_user_id).first()
            affected_user_name = None
            if affected_user:
                u, ep = affected_user
                if ep:
                    affected_user_name = f"{ep.first_name or ''} {ep.last_name or ''}".strip() or u.username
                else:
                    affected_user_name = u.username
            
            # Get project name
            proj = db.query(Project).filter(Project.id == entry_project_id, Project.deleted_at.is_(None)).first()
            project_name = proj.name if proj else None
            
            create_audit_log(
                db=db,
                entity_type="timesheet_entry",
                entity_id=str(entry_id),
                action="DELETE",
                actor_id=str(user.id),
                actor_role=actor_role,
                source="api",
                changes_json={
                    "work_date": entry_work_date.isoformat() if entry_work_date else None,
                    "start_time": entry_start_time.isoformat() if entry_start_time else None,
                    "end_time": entry_end_time.isoformat() if entry_end_time else None,
                    "minutes": entry_minutes,
                    "notes": entry_notes,
                },
                context={
                    "project_id": str(entry_project_id),
                    "project_name": project_name,
                    "affected_user_id": str(entry_user_id),
                    "affected_user_name": affected_user_name,
                }
            )
        except Exception:
            pass
        
        db.delete(row)
        db.commit()
    
    # Reset related attendance records if this entry was created from attendance
    # Find shifts for this project, user, and date
    from ..models.models import Shift, Attendance
    from ..services.audit import create_audit_log
    from ..services.permissions import is_supervisor
    
    shifts = db.query(Shift).filter(
        Shift.project_id == project_id,
        Shift.worker_id == entry_user_id,
        Shift.date == entry_work_date,
        Shift.status == "scheduled"
    ).all()
    
    # Determine user role for audit log
    actor_role = "worker"
    if is_admin(user, db):
        actor_role = "admin"
    elif is_supervisor(user, db):
        actor_role = "supervisor"
    
    # For each shift, find and reset approved attendance records
    for shift in shifts:
        # Find all approved attendance records for this shift
        attendances = db.query(Attendance).filter(
            Attendance.shift_id == shift.id,
            Attendance.status == "approved"
        ).all()
        
        for attendance in attendances:
            # Reset attendance status to pending
            attendance.status = "pending"
            attendance.approved_at = None
            attendance.approved_by = None
            
            # Create audit log
            create_audit_log(
                db=db,
                entity_type="attendance",
                entity_id=str(attendance.id),
                action="RESET",
                actor_id=str(user.id),
                actor_role=actor_role,
                source="api",
                changes_json={"before": {"status": "approved"}, "after": {"status": "pending"}},
                context={
                    "project_id": project_id,
                    "worker_id": str(attendance.worker_id),
                    "shift_id": str(attendance.shift_id),
                    "reason": "Timesheet entry deleted",
                }
            )
    
    db.commit()
    return {"status":"ok"}


@router.get("/{project_id}/timesheet/logs")
def list_time_logs(project_id: str, month: Optional[str] = None, user_id: Optional[str] = None, limit: int = 50, offset: int = 0, db: Session = Depends(get_db), user: User = Depends(get_current_user), _=Depends(require_permissions("business:projects:timesheet:read", "hr:timesheet:read", "timesheet:read"))):
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_read(user, p)
    q = db.query(ProjectTimeEntryLog, User, EmployeeProfile).outerjoin(User, User.id == ProjectTimeEntryLog.user_id).outerjoin(EmployeeProfile, EmployeeProfile.user_id == User.id).filter(ProjectTimeEntryLog.project_id == project_id)
    if month:
        try:
            from datetime import datetime
            dt = datetime.strptime(month+"-01", "%Y-%m-%d").date()
            y = dt.year; m = dt.month
            from sqlalchemy import extract
            q = q.filter(extract('year', ProjectTimeEntryLog.timestamp) == y, extract('month', ProjectTimeEntryLog.timestamp) == m)
        except Exception:
            pass
    if user_id:
        q = q.filter(ProjectTimeEntryLog.user_id == user_id)
    try:
        limit = max(1, min(200, int(limit)))
    except Exception:
        limit = 50
    try:
        offset = max(0, int(offset))
    except Exception:
        offset = 0
    rows = q.order_by(ProjectTimeEntryLog.timestamp.desc()).offset(offset).limit(limit).all()
    out = []
    for r,u,ep in rows:
        out.append({
            "id": str(r.id),
            "entry_id": str(r.entry_id),
            "action": r.action,
            "timestamp": r.timestamp.isoformat() if r.timestamp else None,
            "user_id": str(getattr(r,'user_id', '') or '') or None,
            "user_name": getattr(u,'username', None),
            "user_avatar_file_id": str(getattr(ep,'profile_photo_file_id')) if (ep and getattr(ep,'profile_photo_file_id', None)) else None,
            "changes": r.changes or None,
        })
    return out


# ---- Timesheet summary (across projects) ----
@router.get("/timesheet/summary")
def timesheet_summary(month: Optional[str] = None, user_id: Optional[str] = None, db: Session = Depends(get_db), _=Depends(require_permissions("hr:timesheet:read", "timesheet:read"))):
    q = db.query(ProjectTimeEntry.user_id, func.sum(ProjectTimeEntry.minutes).label("minutes"))
    if month:
        try:
            from datetime import datetime
            dt = datetime.strptime(month+"-01", "%Y-%m-%d").date()
            y = dt.year; m = dt.month
            q = q.filter(extract('year', ProjectTimeEntry.work_date) == y, extract('month', ProjectTimeEntry.work_date) == m)
        except Exception:
            pass
    if user_id:
        q = q.filter(ProjectTimeEntry.user_id == user_id)
    rows = q.group_by(ProjectTimeEntry.user_id).all()
    out = []
    for uid, minutes in rows:
        out.append({
            "user_id": str(uid),
            "minutes": int(minutes or 0),
        })
    return out


@router.patch("/{project_id}/timesheet/{entry_id}/approve")
def approve_time_entry(project_id: str, entry_id: str, approved: bool = True, db: Session = Depends(get_db), user=Depends(get_current_user)):
    # Gate: must have timesheet:approve or be in supervisor chain of the entry's user
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_write(user, p)
    row = db.query(ProjectTimeEntry).filter(ProjectTimeEntry.id == entry_id, ProjectTimeEntry.project_id == project_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Not found")
    if not can_approve_timesheet(user, str(row.user_id), db):
        raise HTTPException(status_code=403, detail="Forbidden")
    from datetime import datetime, timezone
    
    before_approved = row.is_approved
    row.is_approved = bool(approved)
    if row.is_approved:
        row.approved_at = datetime.now(timezone.utc)
        row.approved_by = user.id
        action = "APPROVE"
    else:
        row.approved_at = None
        row.approved_by = None
        action = "UNAPPROVE"
    db.commit()
    
    # Create audit log with rich context
    try:
        from ..services.audit import create_audit_log
        from ..services.permissions import is_admin, is_supervisor
        
        # Determine actor role
        actor_role = "worker"
        if is_admin(user, db):
            actor_role = "admin"
        elif is_supervisor(user, db):
            actor_role = "supervisor"
        
        # Get affected user name
        affected_user = db.query(User, EmployeeProfile).outerjoin(
            EmployeeProfile, EmployeeProfile.user_id == User.id
        ).filter(User.id == row.user_id).first()
        affected_user_name = None
        if affected_user:
            u, ep = affected_user
            if ep:
                affected_user_name = f"{ep.first_name or ''} {ep.last_name or ''}".strip() or u.username
            else:
                affected_user_name = u.username
        
        # Get project name
        proj = db.query(Project).filter(Project.id == row.project_id, Project.deleted_at.is_(None)).first()
        project_name = proj.name if proj else None
        
        create_audit_log(
            db=db,
            entity_type="timesheet_entry",
            entity_id=str(row.id),
            action=action,
            actor_id=str(user.id),
            actor_role=actor_role,
            source="api",
            changes_json={
                "before": {"is_approved": before_approved},
                "after": {"is_approved": row.is_approved},
                "work_date": row.work_date.isoformat() if row.work_date else None,
                "minutes": row.minutes,
            },
            context={
                "project_id": str(row.project_id),
                "project_name": project_name,
                "affected_user_id": str(row.user_id),
                "affected_user_name": affected_user_name,
            }
        )
    except Exception:
        pass
    
    return {"status": "ok", "is_approved": row.is_approved}


# ---- Timesheet: list across all projects for a user ----
@router.get("/timesheet/user")
def timesheet_by_user(month: Optional[str] = None, user_id: Optional[str] = None, db: Session = Depends(get_db), _=Depends(require_permissions("hr:timesheet:read", "timesheet:read"))):
    q = db.query(ProjectTimeEntry, Project).join(Project, Project.id == ProjectTimeEntry.project_id)
    if month:
        try:
            from datetime import datetime
            dt = datetime.strptime(month+"-01", "%Y-%m-%d").date()
            y = dt.year; m = dt.month
            q = q.filter(extract('year', ProjectTimeEntry.work_date) == y, extract('month', ProjectTimeEntry.work_date) == m)
        except Exception:
            pass
    if user_id:
        q = q.filter(ProjectTimeEntry.user_id == user_id)
    rows = q.order_by(ProjectTimeEntry.work_date.asc(), ProjectTimeEntry.start_time.asc()).all()
    out = []
    for r,p in rows:
        out.append({
            "id": str(r.id),
            "project_id": str(r.project_id),
            "project_name": getattr(p,'name', None),
            "project_code": getattr(p,'code', None),
            "user_id": str(r.user_id),
            "work_date": r.work_date.isoformat(),
            "start_time": getattr(r,'start_time', None).isoformat() if getattr(r,'start_time', None) else None,
            "end_time": getattr(r,'end_time', None).isoformat() if getattr(r,'end_time', None) else None,
            "minutes": r.minutes,
            "notes": r.notes,
            "created_at": r.created_at.isoformat() if getattr(r,'created_at', None) else None,
            "is_approved": bool(getattr(r,'is_approved', False)),
        })
    return out


# ---- Project Audit Logs ----
@router.get("/{project_id}/audit-logs")
def get_project_audit_logs(
    project_id: str,
    section: Optional[str] = None,
    month: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _=Depends(require_permissions("business:projects:read"))
):
    """
    Get audit logs for a specific project/opportunity.
    
    Args:
        project_id: Project/Opportunity ID
        section: Filter by section (reports|files|proposal|estimate|orders|workload|timesheet|general)
        month: Filter by month (YYYY-MM format)
        limit: Maximum number of results (default 50, max 200)
        offset: Offset for pagination
    
    Returns:
        List of audit log entries with user information
    """
    from ..services.audit import get_project_audit_logs as fetch_logs
    
    # Validate project exists
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_line_read(user, p)
    
    # Validate and clamp limit
    try:
        limit = max(1, min(200, int(limit)))
    except (ValueError, TypeError):
        limit = 50
    
    try:
        offset = max(0, int(offset))
    except (ValueError, TypeError):
        offset = 0
    
    return fetch_logs(db, project_id, section, month, limit, offset)


@router.post("/{project_id}/convert-to-project")
def convert_to_project(
    project_id: str,
    db: Session = Depends(get_db),
    payload: Optional[dict] = Body(None),
    user=Depends(get_current_user),
):
    """Convert a bidding to an active project. Sets date_awarded to conversion day (UTC). Optional body: project_admin_id, division_onsite_leads, date_eta, date_start, lead_source, pricing_item_approvals, optional_service_approvals, awarded_related_client_ids (subset of related_client_ids; may be empty). Legacy awarded_related_client_id (single) is still accepted.

    Opportunity and Project share the same project row / FileObject.project_id / ClientFile links /
    Fieldwork records — conversion flips is_bidding and status; it does not relocate or rewrite
    historical photographs.
    """
    p = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_project_line_write(user, p)
    if not getattr(p, 'is_bidding', False):
        raise HTTPException(status_code=400, detail="This is already a project, not a bidding")

    # Capture before state for audit log
    before_state = {
        "status_label": getattr(p, 'status_label', None),
        "status_id": str(getattr(p, 'status_id', None)) if getattr(p, 'status_id', None) else None,
        "project_admin_id": str(getattr(p, 'project_admin_id', None)) if getattr(p, 'project_admin_id', None) else None,
        "division_onsite_leads": dict(getattr(p, 'division_onsite_leads', None) or {}),
        "date_eta": str(getattr(p, 'date_eta', None))[:10] if getattr(p, 'date_eta', None) else None,
        "date_start": str(getattr(p, 'date_start', None))[:10] if getattr(p, 'date_start', None) else None,
        "date_awarded": str(getattr(p, 'date_awarded', None))[:10] if getattr(p, 'date_awarded', None) else None,
        "lead_source": getattr(p, 'lead_source', None),
        "project_division_ids": list(getattr(p, 'project_division_ids', None) or []),
        "is_bidding": getattr(p, 'is_bidding', True),
        "awarded_related_client_ids": list(_effective_awarded_related_client_ids(p)),
        "awarded_related_client_id": str(getattr(p, "awarded_related_client_id", None)) if getattr(p, "awarded_related_client_id", None) else None,
    }
    proposal_updated = False
    proposal_id_for_audit = None

    # Approved projects wait for a crew; shifts and the foreman drive the later statuses
    from ..services.project_workflow import apply_conversion_status

    apply_conversion_status(db, p, actor_id=getattr(user, "id", None))

    # Apply optional project fields from body
    if payload:
        if payload.get("project_admin_id") is not None:
            try:
                p.project_admin_id = uuid.UUID(str(payload["project_admin_id"])) if payload["project_admin_id"] else None
            except (ValueError, TypeError):
                pass
        if payload.get("division_onsite_leads") is not None and isinstance(payload["division_onsite_leads"], dict):
            p.division_onsite_leads = payload["division_onsite_leads"]
        if payload.get("date_eta") is not None:
            try:
                s = str(payload["date_eta"]).strip()
                if s:
                    if "T" in s or " " in s:
                        p.date_eta = datetime.fromisoformat(s.replace("Z", "+00:00"))
                    else:
                        p.date_eta = datetime.combine(datetime.strptime(s[:10], "%Y-%m-%d").date(), time.min).replace(tzinfo=timezone.utc)
                else:
                    p.date_eta = None
            except Exception:
                pass
        if payload.get("date_start") is not None:
            try:
                s = str(payload["date_start"]).strip()
                if s:
                    if "T" in s or " " in s:
                        p.date_start = datetime.fromisoformat(s.replace("Z", "+00:00"))
                    else:
                        p.date_start = datetime.combine(datetime.strptime(s[:10], "%Y-%m-%d").date(), time.min).replace(tzinfo=timezone.utc)
                else:
                    p.date_start = None
            except Exception:
                pass
        if payload.get("lead_source") is not None:
            p.lead_source = str(payload["lead_source"]) if payload["lead_source"] else None

        # Update proposal additional_costs / optional_services with approved flags
        pricing_item_approvals = payload.get("pricing_item_approvals")
        optional_service_approvals = payload.get("optional_service_approvals")
        needs_proposal_update = isinstance(pricing_item_approvals, list) or isinstance(optional_service_approvals, list)
        if needs_proposal_update:
            proposal = db.query(Proposal).filter(
                Proposal.project_id == project_id,
                Proposal.is_change_order == False,
                Proposal.deleted_at.is_(None),
            ).order_by(Proposal.created_at.asc()).first()
            if proposal and proposal.data is not None:
                raw_data = proposal.data or {}
                data = copy.deepcopy(dict(raw_data))
                updated_costs = None

                if isinstance(pricing_item_approvals, list):
                    additional_costs = list(raw_data.get("additional_costs") or [])
                    if isinstance(additional_costs, list):
                        updated_costs = []
                        for i, item in enumerate(additional_costs):
                            if isinstance(item, dict):
                                approved = pricing_item_approvals[i] if i < len(pricing_item_approvals) else True
                                new_item = copy.deepcopy(item)
                                new_item["approved"] = bool(approved)
                                updated_costs.append(new_item)
                            else:
                                updated_costs.append(copy.deepcopy(item) if item is not None else {})
                        data["additional_costs"] = updated_costs

                if isinstance(optional_service_approvals, list):
                    optional_services = list(raw_data.get("optional_services") or [])
                    if isinstance(optional_services, list):
                        updated_services = []
                        for i, item in enumerate(optional_services):
                            if isinstance(item, dict):
                                status_raw = (
                                    optional_service_approvals[i]
                                    if i < len(optional_service_approvals)
                                    else "pending"
                                )
                                status = coerce_optional_service_approval(status_raw)
                                new_item = copy.deepcopy(item)
                                new_item["status"] = status
                                # Drop legacy boolean so loaders use the 3-state field.
                                new_item.pop("approved", None)
                                if "pst" not in new_item:
                                    new_item["pst"] = False
                                if "gst" not in new_item:
                                    new_item["gst"] = False
                                updated_services.append(new_item)
                            else:
                                updated_services.append(copy.deepcopy(item) if item is not None else {})
                        data["optional_services"] = updated_services

                if updated_costs is not None or isinstance(optional_service_approvals, list):
                    proposal.data = data
                    flag_modified(proposal, "data")
                    proposal_updated = True
                    proposal_id_for_audit = str(proposal.id)

                if updated_costs is not None or isinstance(optional_service_approvals, list):
                    current_division_ids = list(getattr(p, "project_division_ids", None) or [])
                    costs_for_reconcile = (
                        updated_costs
                        if updated_costs is not None
                        else list((data.get("additional_costs") or []) if isinstance(data.get("additional_costs"), list) else [])
                    )
                    optionals_for_reconcile = list(
                        (data.get("optional_services") or [])
                        if isinstance(data.get("optional_services"), list)
                        else []
                    )
                    new_division_ids = reconcile_project_division_ids(
                        current_division_ids,
                        costs_for_reconcile,
                        optionals_for_reconcile,
                    )
                    if [str(d) for d in new_division_ids] != [str(d) for d in current_division_ids]:
                        p.project_division_ids = new_division_ids
                        p.project_division_percentages = equal_division_percentages(
                            p.project_division_ids or []
                        )
                        flag_modified(p, "project_division_percentages")
                    else:
                        # Still drop orphan percentage keys if any
                        pct = getattr(p, "project_division_percentages", None) or {}
                        if isinstance(pct, dict) and pct:
                            kept_ids = set(str(did) for did in (p.project_division_ids or []))
                            filtered_pct = {k: v for k, v in pct.items() if str(k) in kept_ids}
                            if filtered_pct != pct:
                                p.project_division_percentages = filtered_pct
                                flag_modified(p, "project_division_percentages")

    # Enforce invariant: no on-site lead for a division that does not exist in the project
    dol = getattr(p, "division_onsite_leads", None) or {}
    if isinstance(dol, dict) and dol:
        filtered_dol = sanitize_division_onsite_leads(dol, getattr(p, "project_division_ids", None) or [])
        if filtered_dol != dol:
            p.division_onsite_leads = filtered_dol
            flag_modified(p, "division_onsite_leads")

    # Awarded related customers: 0+ entries, each must be in related_client_ids (JSON list; legacy single id accepted)
    _related = [str(x) for x in (getattr(p, "related_client_ids", None) or []) if x]
    _awarded_payload: list = []
    if payload:
        if isinstance(payload.get("awarded_related_client_ids"), list):
            _awarded_payload = list(payload.get("awarded_related_client_ids") or [])
        elif payload.get("awarded_related_client_id"):
            _awarded_payload = [payload.get("awarded_related_client_id")]
    _validated_awarded: list[str] = []
    if len(_related) == 0:
        p.awarded_related_client_ids = None
        p.awarded_related_client_id = None
        flag_modified(p, "awarded_related_client_ids")
    else:
        for cid in _awarded_payload:
            if not cid:
                continue
            try:
                _u = uuid.UUID(str(cid))
            except (ValueError, TypeError):
                raise HTTPException(status_code=400, detail=f"Invalid awarded_related_client_ids entry: {cid}")
            if str(_u) not in _related:
                raise HTTPException(
                    status_code=400,
                    detail="Awarded customers must be among related customers",
                )
            if db.query(Client).filter(Client.id == _u).first() is None:
                raise HTTPException(status_code=400, detail=f"Awarded client not found: {cid}")
            _s = str(_u)
            if _s not in _validated_awarded:
                _validated_awarded.append(_s)
        p.awarded_related_client_ids = _validated_awarded if _validated_awarded else None
        p.awarded_related_client_id = None
        flag_modified(p, "awarded_related_client_ids")

    p.date_awarded = datetime.combine(datetime.now(timezone.utc).date(), time.min).replace(tzinfo=timezone.utc)
    p.is_bidding = False

    if getattr(p, "client_id", None):
        client_row = db.query(Client).filter(Client.id == p.client_id).first()
        if client_row:
            apply_billing_snapshot_to_project(p, client_row)

    db.commit()

    from ..services.project_workflow import safe_sync_crew_status

    safe_sync_crew_status(db, p.id, actor_id=getattr(user, "id", None))

    # Create audit logs for Recent Activity
    try:
        from ..services.audit import create_audit_log, compute_diff
        after_state = {
            "status_label": getattr(p, 'status_label', None),
            "status_id": str(getattr(p, 'status_id', None)) if getattr(p, 'status_id', None) else None,
            "project_admin_id": str(getattr(p, 'project_admin_id', None)) if getattr(p, 'project_admin_id', None) else None,
            "division_onsite_leads": dict(getattr(p, 'division_onsite_leads', None) or {}),
            "date_eta": str(getattr(p, 'date_eta', None))[:10] if getattr(p, 'date_eta', None) else None,
            "date_start": str(getattr(p, 'date_start', None))[:10] if getattr(p, 'date_start', None) else None,
            "date_awarded": str(getattr(p, 'date_awarded', None))[:10] if getattr(p, 'date_awarded', None) else None,
            "lead_source": getattr(p, 'lead_source', None),
            "project_division_ids": list(getattr(p, 'project_division_ids', None) or []),
            "is_bidding": getattr(p, 'is_bidding', False),
            "awarded_related_client_ids": list(_effective_awarded_related_client_ids(p)),
            "awarded_related_client_id": str(getattr(p, "awarded_related_client_id", None)) if getattr(p, "awarded_related_client_id", None) else None,
        }
        changes = compute_diff(before_state, after_state)
        if changes:
            create_audit_log(
                db=db,
                entity_type="project",
                entity_id=str(p.id),
                action="UPDATE",
                actor_id=str(user.id) if user else None,
                actor_role="user",
                source="api",
                changes_json={"before": before_state, "after": after_state},
                context={
                    "project_id": str(p.id),
                    "changed_fields": list(changes.keys()),
                    "conversion": True,
                }
            )
        if proposal_updated and proposal_id_for_audit:
            conversion_changes: dict = {}
            if isinstance((payload or {}).get("pricing_item_approvals"), list):
                conversion_changes["additional_costs_approved"] = True
            if isinstance((payload or {}).get("optional_service_approvals"), list):
                conversion_changes["optional_services_approved"] = True
            create_audit_log(
                db=db,
                entity_type="proposal",
                entity_id=proposal_id_for_audit,
                action="UPDATE",
                actor_id=str(user.id) if user else None,
                actor_role="user",
                source="api",
                changes_json=conversion_changes or {"additional_costs_approved": True},
                context={
                    "project_id": str(p.id),
                    "source": "conversion",
                }
            )
    except Exception:
        pass  # Don't fail conversion if audit log fails

    return {"status": "ok", "id": str(p.id)}


# =====================
# Business Dashboard
# =====================

def calculate_estimate_values(estimate, db: Session) -> tuple[Optional[float], Optional[float]]:
    """
    Calculate Final Total (With GST) and Profit from an estimate.
    Returns: (final_total_with_gst, profit) or (None, None) if calculation fails.
    """
    if not estimate or not estimate.notes:
        return (None, None)
    
    try:
        import json
        ui_state = json.loads(estimate.notes)
        pst_rate = ui_state.get('pst_rate', 7.0)
        gst_rate = ui_state.get('gst_rate', 5.0)
        profit_rate = ui_state.get('profit_rate', 20.0)
        markup = estimate.markup or 0.0
        
        items = db.query(EstimateItem).filter(EstimateItem.estimate_id == estimate.id).all()
        item_extras_map = ui_state.get('item_extras', {})
        
        # Calculate total with markup applied per item (matching EstimateBuilder logic)
        # Each item can have its own markup, or use the global markup
        total = 0.0
        taxable_total = 0.0
        for item in items:
            # Get item-specific markup or use global markup
            item_extras = item_extras_map.get(f'item_{item.id}', {})
            item_markup = item_extras.get('markup')
            if item_markup is None:
                item_markup = markup
            
            # Calculate item base total based on item type
            if item.item_type == 'labour' and item_extras.get('labour_journey_type'):
                if item_extras.get('labour_journey_type') == 'contract':
                    item_base_total = (item_extras.get('labour_journey', 0) or 0) * (item.unit_price or 0.0)
                else:
                    item_base_total = (item_extras.get('labour_journey', 0) or 0) * (item_extras.get('labour_men', 0) or 0) * (item.unit_price or 0.0)
            else:
                item_base_total = (item.quantity or 0.0) * (item.unit_price or 0.0)
            
            # Apply markup to item (matching EstimateBuilder: itemTotal * (1 + markup/100))
            item_total = item_base_total * (1 + (item_markup / 100))
            
            total += item_total
            # PST only applies to taxable items - and it's calculated on the total WITH markup
            # (matching EstimateBuilder: taxableTotal includes markup)
            if item_extras.get('taxable', True) is not False:
                taxable_total += item_total  # PST is calculated on total WITH markup
        
        # Calculate PST, subtotal, profit, final_total, GST, grand_total
        # Following EstimateBuilder logic exactly
        pst = taxable_total * (pst_rate / 100)
        subtotal = total + pst  # total already includes markup per item
        profit_value = subtotal * (profit_rate / 100)
        final_total = subtotal + profit_value
        gst = final_total * (gst_rate / 100)
        final_total_with_gst = final_total + gst
        
        return (final_total_with_gst, profit_value)
    except Exception:
        return (None, None)


def _project_related_to_user_filter(user_id):
    """Filter projects/opportunities where the user is related via ACL (creator/member) or legacy fields."""
    return project_related_to_user_clause(user_id, include_legacy=True)


@router.get("/business/dashboard")
def business_dashboard(
    division_id: Optional[str] = None,
    subdivision_id: Optional[str] = None,
    customer_id: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    mode: Optional[str] = "quantity",
    opportunity_status_labels: Optional[List[str]] = Query(None),
    project_status_labels: Optional[List[str]] = Query(None),
    related_to_me: Optional[bool] = False,
    business_line: Optional[str] = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user)
):
    """Get business dashboard statistics. opportunity_status_labels / project_status_labels: optional lists to filter by status. customer_id: optional filter by customer (client). related_to_me: if True, only projects/opportunities where the current user is estimator, project_admin, or onsite_lead."""
    bl_clause = _dashboard_business_line_clause(user, business_line)
    if bl_clause is None:
        return {
            "total_opportunities": 0,
            "total_projects": 0,
            "opportunities_by_status": {},
            "projects_by_status": {},
            "total_estimated_value": 0.0,
            "total_actual_value": 0.0,
            "division_id": division_id,
        }
    # Base queries
    opportunities_query = db.query(Project).filter(Project.is_bidding == True, Project.deleted_at.is_(None)).filter(bl_clause)
    projects_query = (
        db.query(Project)
        .filter(
            Project.is_bidding == False,
            Project.deleted_at.is_(None),
        )
        .filter(bl_clause)
    )

    if related_to_me:
        related_filter = _project_related_to_user_filter(user.id)
        opportunities_query = opportunities_query.filter(related_filter)
        projects_query = projects_query.filter(related_filter)

    # Filter by customer (client) if provided
    if customer_id:
        try:
            cid = uuid.UUID(customer_id)
            opportunities_query = opportunities_query.filter(Project.client_id == cid)
            projects_query = projects_query.filter(Project.client_id == cid)
        except ValueError:
            pass

    def _apply_status_filter(query, labels_param):
        if not labels_param or len(labels_param) == 0:
            return query
        labels_set = {s.strip() for s in labels_param if s and s.strip()}
        if not labels_set:
            return query
        return query.filter(Project.status_label.in_(labels_set))

    opportunities_query = _apply_status_filter(opportunities_query, opportunity_status_labels)
    projects_query = _apply_status_filter(projects_query, project_status_labels)
    
    # Apply date filtering
    effective_start_dt = func.coalesce(Project.date_start, Project.created_at)
    if date_from:
        try:
            start_d = datetime.strptime(date_from, "%Y-%m-%d").date()
            opportunities_query = opportunities_query.filter(cast(effective_start_dt, Date) >= start_d)
            projects_query = projects_query.filter(cast(effective_start_dt, Date) >= start_d)
        except Exception:
            pass
    
    if date_to:
        try:
            end_d = datetime.strptime(date_to, "%Y-%m-%d").date()
            opportunities_query = opportunities_query.filter(cast(effective_start_dt, Date) <= end_d)
            projects_query = projects_query.filter(cast(effective_start_dt, Date) <= end_d)
        except Exception:
            pass
    
    # Filter by project division/subdivision if provided
    if subdivision_id:
        # Filter by specific subdivision
        try:
            subdiv_uuid = uuid.UUID(subdivision_id)
            opportunities_query = opportunities_query.filter(
                or_(
                    cast(Project.project_division_ids, String).like(f'%{subdivision_id}%'),
                    # Legacy support
                    Project.division_id == subdiv_uuid,
                    cast(Project.division_ids, String).like(f'%{subdivision_id}%')
                )
            )
            projects_query = projects_query.filter(
                or_(
                    cast(Project.project_division_ids, String).like(f'%{subdivision_id}%'),
                    # Legacy support
                    Project.division_id == subdiv_uuid,
                    cast(Project.division_ids, String).like(f'%{subdivision_id}%')
                )
            )
        except ValueError:
            pass
    elif division_id:
        # Filter by main division (includes all its subdivisions)
        try:
            div_uuid = uuid.UUID(division_id)
            # Get all subdivision IDs for this division
            from ..models.models import SettingList, SettingItem
            divisions_list = db.query(SettingList).filter(SettingList.name == "project_divisions").first()
            
            all_conditions = []
            
            if divisions_list:
                # Get division and all its subdivisions
                division_items = db.query(SettingItem).filter(
                    SettingItem.list_id == divisions_list.id,
                    or_(
                        SettingItem.id == div_uuid,
                        SettingItem.parent_id == div_uuid
                    )
                ).all()
                division_ids_list = [str(item.id) for item in division_items]
                
                # Build filter condition for any of these IDs (main division + all subdivisions)
                for div_id_str in division_ids_list:
                    try:
                        div_id_uuid = uuid.UUID(div_id_str)
                        # Project matches if it has this division/subdivision ID in any format
                        all_conditions.append(
                            or_(
                                Project.division_id == div_id_uuid,
                                cast(Project.project_division_ids, String).like(f'%{div_id_str}%'),
                                cast(Project.division_ids, String).like(f'%{div_id_str}%')
                            )
                        )
                    except ValueError:
                        pass
            
            # Always include the main division_id even if not in division_ids_list
            all_conditions.append(
                or_(
                    Project.division_id == div_uuid,
                    cast(Project.division_ids, String).like(f'%{division_id}%')
                )
            )
            
            # Apply all conditions with OR (project matches if it has division or any subdivision)
            if all_conditions:
                opportunities_query = opportunities_query.filter(or_(*all_conditions))
                projects_query = projects_query.filter(or_(*all_conditions))
        except ValueError:
            pass
    
    # Get counts
    total_opportunities = opportunities_query.count()
    total_projects = projects_query.count()
    
    # Get opportunities by status
    opportunities_by_status = {}
    if mode == "value":
        # Calculate values from proposals
        for opp in opportunities_query.all():
            status = getattr(opp, 'status_label', None) or 'No Status'
            proposal = db.query(Proposal).filter(Proposal.project_id == opp.id).order_by(Proposal.created_at.desc()).first()
            
            final_total = None
            if proposal and proposal.data:
                try:
                    final_total, _ = calculate_proposal_values_for_division(proposal.data, division_id=None)
                except Exception:
                    pass
            
            # Fallback to cost_estimated if no proposal
            if final_total is None or final_total == 0:
                final_total = getattr(opp, 'cost_estimated', 0) or 0
            
            if status not in opportunities_by_status:
                opportunities_by_status[status] = {"final_total_with_gst": 0.0, "profit": 0.0}
            
            opportunities_by_status[status]["final_total_with_gst"] += final_total
            # Proposals don't have separate profit calculation, so profit remains 0.0
    else:
        # Count by status (quantity mode)
        for opp in opportunities_query.all():
            status = getattr(opp, 'status_label', None) or 'No Status'
            opportunities_by_status[status] = opportunities_by_status.get(status, 0) + 1
    
    # Get projects by status
    projects_by_status = {}
    if mode == "value":
        # Calculate values from proposals
        for proj in projects_query.all():
            status = getattr(proj, 'status_label', None) or 'No Status'
            proposal = db.query(Proposal).filter(Proposal.project_id == proj.id).order_by(Proposal.created_at.desc()).first()
            
            final_total = None
            if proposal and proposal.data:
                try:
                    final_total, _ = calculate_proposal_values_for_division(proposal.data, division_id=None)
                except Exception:
                    pass
            
            # Fallback to cost_actual if no proposal
            if final_total is None or final_total == 0:
                final_total = getattr(proj, 'cost_actual', 0) or 0
            
            if status not in projects_by_status:
                projects_by_status[status] = {"final_total_with_gst": 0.0, "profit": 0.0}
            
            projects_by_status[status]["final_total_with_gst"] += final_total
            # Proposals don't have separate profit calculation, so profit remains 0.0
    else:
        # Count by status (quantity mode)
        for proj in projects_query.all():
            status = getattr(proj, 'status_label', None) or 'No Status'
            projects_by_status[status] = projects_by_status.get(status, 0) + 1
    
    # Get total estimated value (from proposals/estimates like Opportunities list, fallback to cost_estimated)
    total_estimated_value = 0.0
    for opp in opportunities_query.all():
        proposal = db.query(Proposal).filter(Proposal.project_id == opp.id).order_by(Proposal.created_at.desc()).first()
        final_total = None
        if proposal and proposal.data:
            try:
                final_total, _ = calculate_proposal_values_for_division(proposal.data, division_id=None)
            except Exception:
                pass
        if final_total is None or final_total == 0:
            final_total = getattr(opp, 'cost_estimated', 0) or 0
        total_estimated_value += float(final_total)

    # Get total actual value (from proposals like Projects list, fallback to cost_actual)
    total_actual_value = 0.0
    for proj in projects_query.all():
        proposal = db.query(Proposal).filter(Proposal.project_id == proj.id).order_by(Proposal.created_at.desc()).first()
        final_total = None
        if proposal and proposal.data:
            try:
                final_total, _ = calculate_proposal_values_for_division(proposal.data, division_id=None)
            except Exception:
                pass
        if final_total is None or final_total == 0:
            final_total = getattr(proj, 'cost_actual', 0) or 0
        total_actual_value += float(final_total)
    
    return {
        "total_opportunities": total_opportunities,
        "total_projects": total_projects,
        "opportunities_by_status": opportunities_by_status,
        "projects_by_status": projects_by_status,
        "total_estimated_value": total_estimated_value,
        "total_actual_value": total_actual_value,
        "division_id": division_id,
    }


def _month_range(date_from: Optional[str], date_to: Optional[str], default_months: int = 12):
    """Return list of month keys (YYYY-MM) from date_from to date_to, or last default_months months."""
    from calendar import monthrange
    today = datetime.now(timezone.utc).date()
    if date_from and date_to:
        try:
            start_d = datetime.strptime(date_from, "%Y-%m-%d").date()
            end_d = datetime.strptime(date_to, "%Y-%m-%d").date()
        except Exception:
            end_d = today
            start_d = today - timedelta(days=365)
    else:
        end_d = today
        start_d = today - timedelta(days=365)
    months = []
    y, m = start_d.year, start_d.month
    ey, em = end_d.year, end_d.month
    while (y, m) <= (ey, em):
        months.append(f"{y}-{m:02d}")
        m += 1
        if m > 12:
            m = 1
            y += 1
    return months[-default_months:] if len(months) > default_months else months


@router.get("/business/dashboard-timeseries")
def business_dashboard_timeseries(
    division_id: Optional[str] = None,
    subdivision_id: Optional[str] = None,
    customer_id: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    mode: Optional[str] = "quantity",
    metric: Optional[str] = "opportunities_by_status",
    related_to_me: Optional[bool] = False,
    business_line: Optional[str] = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user)
):
    """Get dashboard stats by month for line charts. Returns months (X) and series (one line per status/division). customer_id: optional filter by customer (client). related_to_me: if True, only projects/opportunities related to the current user."""
    from ..models.models import SettingList, SettingItem
    bl_clause = _dashboard_business_line_clause(user, business_line)
    if bl_clause is None:
        return {"months": [], "series": []}
    months = _month_range(date_from, date_to)
    if not months:
        return {"months": [], "series": []}

    effective_start_dt = func.coalesce(Project.date_start, Project.created_at)

    # Base filters for date range (full range; we bucket by month in Python)
    try:
        start_d = datetime.strptime(months[0] + "-01", "%Y-%m-%d").date()
        end_last = months[-1].split("-")
        from calendar import monthrange
        _, last_day = monthrange(int(end_last[0]), int(end_last[1]))
        end_d = datetime.strptime(f"{months[-1]}-{last_day}", "%Y-%m-%d").date()
    except Exception:
        return {"months": [], "series": []}

    def apply_division_filters(q, *, subdiv_id: Optional[str] = None, div_id: Optional[str] = None):
        if subdiv_id:
            try:
                opportunities_query = q.filter(
                    or_(
                        cast(Project.project_division_ids, String).like(f'%{subdiv_id}%'),
                        Project.division_id == uuid.UUID(subdiv_id),
                        cast(Project.division_ids, String).like(f'%{subdiv_id}%')
                    )
                )
                return opportunities_query
            except ValueError:
                return q
        if div_id:
            try:
                div_uuid = uuid.UUID(div_id)
                divisions_list = db.query(SettingList).filter(SettingList.name == "project_divisions").first()
                if divisions_list:
                    division_items = db.query(SettingItem).filter(
                        SettingItem.list_id == divisions_list.id,
                        or_(SettingItem.id == div_uuid, SettingItem.parent_id == div_uuid)
                    ).all()
                    division_ids_list = [str(item.id) for item in division_items]
                else:
                    division_ids_list = [div_id]
                all_conditions = []
                for did in division_ids_list:
                    try:
                        all_conditions.append(
                            or_(
                                Project.division_id == uuid.UUID(did),
                                cast(Project.project_division_ids, String).like(f'%{did}%'),
                                cast(Project.division_ids, String).like(f'%{did}%')
                            )
                        )
                    except ValueError:
                        pass
                if all_conditions:
                    return q.filter(or_(*all_conditions))
            except ValueError:
                pass
        return q

    if metric in ("opportunities_by_status", "projects_by_status"):
        is_opp = metric == "opportunities_by_status"
        base = db.query(Project).filter(
            Project.is_bidding == is_opp,
            Project.deleted_at.is_(None),
            cast(effective_start_dt, Date) >= start_d,
            cast(effective_start_dt, Date) <= end_d
        ).filter(bl_clause)
        if related_to_me:
            base = base.filter(_project_related_to_user_filter(user.id))
        base = apply_division_filters(base, subdiv_id=subdivision_id, div_id=division_id)
        if customer_id:
            try:
                base = base.filter(Project.client_id == uuid.UUID(customer_id))
            except ValueError:
                pass
        rows = base.all()
        # Bucket (month, status) -> count or value
        agg = {}
        for p in rows:
            dt = getattr(p, "date_start", None)
            if not dt:
                dt = getattr(p, "created_at", None)
            if not dt:
                continue
            month_key = dt.strftime("%Y-%m") if hasattr(dt, "strftime") else f"{getattr(dt, 'year')}-{getattr(dt, 'month', 1):02d}"
            if month_key not in months:
                continue
            status = getattr(p, "status_label", None) or "No Status"
            key = (month_key, status)
            if mode == "value":
                proposal = db.query(Proposal).filter(Proposal.project_id == p.id).order_by(Proposal.created_at.desc()).first()
                final_total = None
                if proposal and proposal.data:
                    try:
                        final_total, _ = calculate_proposal_values_for_division(proposal.data, division_id=None)
                    except Exception:
                        pass
                if final_total is None or final_total == 0:
                    final_total = getattr(p, "cost_estimated" if is_opp else "cost_actual", 0) or 0
                agg[key] = agg.get(key, 0) + final_total
            else:
                agg[key] = agg.get(key, 0) + 1

        statuses = sorted({k[1] for k in agg.keys()})
        series = []
        for status in statuses:
            values = [agg.get((m, status), 0) for m in months]
            series.append({"label": status, "values": values})
        return {"months": months, "series": series}

    # By division: need divisions list and bucket (month, division_label)
    if metric in ("opportunities_by_division", "projects_by_division"):
        is_opp = metric == "opportunities_by_division"
        divisions_list = db.query(SettingList).filter(SettingList.name == "project_divisions").first()
        if not divisions_list:
            return {"months": months, "series": []}
        if division_id:
            try:
                div_uuid = uuid.UUID(division_id)
                selected = db.query(SettingItem).filter(
                    SettingItem.list_id == divisions_list.id, SettingItem.id == div_uuid
                ).first()
                if not selected:
                    return {"months": months, "series": []}
                subs = db.query(SettingItem).filter(
                    SettingItem.list_id == divisions_list.id, SettingItem.parent_id == div_uuid
                ).order_by(SettingItem.sort_index.asc()).all()
                division_items = [selected] + subs if subs else [selected]
                div_id_to_label = {str(d.id): d.label for d in division_items}
            except ValueError:
                return {"months": months, "series": []}
        else:
            main_divisions = db.query(SettingItem).filter(
                SettingItem.list_id == divisions_list.id, SettingItem.parent_id.is_(None)
            ).order_by(SettingItem.sort_index.asc()).all()
            div_id_to_label = {}
            for md in main_divisions:
                div_id_to_label[str(md.id)] = md.label
                subs = db.query(SettingItem).filter(
                    SettingItem.list_id == divisions_list.id, SettingItem.parent_id == md.id
                ).all()
                for s in subs:
                    div_id_to_label[str(s.id)] = md.label
            division_items = main_divisions
        base = db.query(Project).filter(
            Project.is_bidding == is_opp,
            Project.deleted_at.is_(None),
            cast(effective_start_dt, Date) >= start_d,
            cast(effective_start_dt, Date) <= end_d
        ).filter(bl_clause)
        if related_to_me:
            base = base.filter(_project_related_to_user_filter(user.id))
        base = apply_division_filters(base, subdiv_id=subdivision_id, div_id=division_id)
        if customer_id:
            try:
                base = base.filter(Project.client_id == uuid.UUID(customer_id))
            except ValueError:
                pass
        rows = base.all()
        agg = {}
        for p in rows:
            dt = getattr(p, "date_start", None)
            if not dt:
                dt = getattr(p, "created_at", None)
            if not dt:
                continue
            month_key = dt.strftime("%Y-%m") if hasattr(dt, "strftime") else f"{getattr(dt, 'year')}-{getattr(dt, 'month', 1):02d}"
            if month_key not in months:
                continue
            div_ids = getattr(p, "project_division_ids", None) or []
            if not isinstance(div_ids, list):
                div_ids = [div_ids] if div_ids else []
            for did in div_ids:
                label = div_id_to_label.get(str(did))
                if not label:
                    continue
                key = (month_key, label)
                if mode == "value":
                    proposal = db.query(Proposal).filter(Proposal.project_id == p.id).order_by(Proposal.created_at.desc()).first()
                    final_total = None
                    if proposal and proposal.data:
                        try:
                            final_total, div_val = calculate_proposal_values_for_division(
                                proposal.data, division_id=str(did)
                            )
                            percentages = getattr(p, "project_division_percentages", None)
                            if percentages and isinstance(percentages, dict):
                                pct = percentages.get(str(did), 0) or percentages.get(did, 0) or 0
                                if pct > 0:
                                    final_total = (final_total or 0) * (pct / 100.0)
                                else:
                                    final_total = div_val
                            else:
                                final_total = div_val
                        except Exception:
                            final_total = getattr(p, "cost_estimated" if is_opp else "cost_actual", 0) or 0
                    if final_total is None or final_total == 0:
                        final_total = getattr(p, "cost_estimated" if is_opp else "cost_actual", 0) or 0
                    agg[key] = agg.get(key, 0) + (final_total or 0)
                else:
                    agg[key] = agg.get(key, 0) + 1

        labels = sorted({k[1] for k in agg.keys()})
        series = [{"label": label, "values": [agg.get((m, label), 0) for m in months]} for label in labels]
        return {"months": months, "series": series}

    return {"months": months, "series": []}


def _apply_business_opportunity_list_filters(
    query,
    db: Session,
    user: User,
    related_to_me: bool,
    division_id: Optional[List[str]],
    division_id_not: Optional[List[str]],
    subdivision_id: Optional[str],
    status: Optional[List[str]],
    status_not: Optional[List[str]],
    client_id: Optional[List[str]],
    client_id_not: Optional[List[str]],
    date_start: Optional[str],
    date_end: Optional[str],
    estimator_id: Optional[List[str]],
    estimator_id_not: Optional[List[str]],
    eta_start: Optional[str],
    eta_end: Optional[str],
    value_min: Optional[int],
    value_max: Optional[int],
    q: Optional[str],
    favorited: bool = False,
):
    if related_to_me:
        query = query.filter(_project_related_to_user_filter(user.id))
    if favorited:
        query = query.filter(_project_favorited_by_user_filter(user.id))

    from ..services.project_list_filters import apply_any_clients, apply_excluded_clients

    query = apply_any_clients(query, client_id)
    query = apply_excluded_clients(query, client_id_not)
    
    # Filter by date range (Start Date shown on cards)
    # The UI displays: (project.date_start || project.created_at).slice(0,10)
    # So we filter by COALESCE(date_start, created_at) using DATE-only comparisons.
    effective_start_dt = func.coalesce(Project.date_start, Project.created_at)
    if date_start:
        try:
            from datetime import datetime
            start_d = datetime.strptime(date_start, "%Y-%m-%d").date()
            query = query.filter(cast(effective_start_dt, Date) >= start_d)
        except Exception:
            pass

    if date_end:
        try:
            from datetime import datetime
            end_d = datetime.strptime(date_end, "%Y-%m-%d").date()
            query = query.filter(cast(effective_start_dt, Date) <= end_d)
        except Exception:
            pass
    
    # Filter by project division/subdivision
    if subdivision_id:
        try:
            subdiv_uuid = uuid.UUID(subdivision_id)
            query = query.filter(
                or_(
                    cast(Project.project_division_ids, String).like(f'%{subdivision_id}%'),
                    # Legacy support
                    Project.division_id == subdiv_uuid,
                    cast(Project.division_ids, String).like(f'%{subdivision_id}%')
                )
            )
        except ValueError:
            pass
    elif division_id:
        from ..services.project_list_filters import apply_any_divisions
        query = apply_any_divisions(query, db, division_id)

    from ..services.project_list_filters import apply_excluded_divisions, apply_any_statuses, apply_excluded_statuses
    query = apply_excluded_divisions(query, db, division_id_not)
    query = apply_any_statuses(query, db, status)
    query = apply_excluded_statuses(query, db, status_not)

    from ..services.project_list_filters import apply_any_estimators, apply_excluded_estimators

    query = apply_any_estimators(query, estimator_id)
    query = apply_excluded_estimators(query, estimator_id_not)
    
    # Filter by ETA date range
    if eta_start:
        try:
            from datetime import datetime
            eta_start_d = datetime.strptime(eta_start, "%Y-%m-%d").date()
            query = query.filter(cast(Project.date_eta, Date) >= eta_start_d)
        except Exception:
            pass
    
    if eta_end:
        try:
            from datetime import datetime
            eta_end_d = datetime.strptime(eta_end, "%Y-%m-%d").date()
            query = query.filter(cast(Project.date_eta, Date) <= eta_end_d)
        except Exception:
            pass
    
    # Filter by cost_estimated range
    if value_min is not None:
        query = query.filter(Project.cost_estimated >= value_min)
    
    if value_max is not None:
        query = query.filter(Project.cost_estimated <= value_max)
    
    # Search - include client name and address fields (project + client + site)
    if q:
        from ..models.models import Client
        like = f"%{q}%"
        query = query.outerjoin(Client, Project.client_id == Client.id)
        query = query.outerjoin(ClientSite, Project.site_id == ClientSite.id)
        query = query.filter(
            or_(
                Project.name.ilike(like),
                Project.code.ilike(like),
                Client.display_name.ilike(like),
                Client.name.ilike(like),
                Project.address.ilike(like),
                Project.address_city.ilike(like),
                Project.address_province.ilike(like),
                Project.address_country.ilike(like),
                Client.address_line1.ilike(like),
                Client.address_line2.ilike(like),
                Client.city.ilike(like),
                Client.province.ilike(like),
                Client.postal_code.ilike(like),
                Client.country.ilike(like),
                ClientSite.site_name.ilike(like),
                ClientSite.site_address_line1.ilike(like),
                ClientSite.site_address_line1_complement.ilike(like),
                ClientSite.site_address_line2.ilike(like),
                ClientSite.site_address_line2_complement.ilike(like),
                ClientSite.site_address_line3.ilike(like),
                ClientSite.site_address_line3_complement.ilike(like),
                ClientSite.site_city.ilike(like),
                ClientSite.site_province.ilike(like),
                ClientSite.site_postal_code.ilike(like),
                ClientSite.site_country.ilike(like),
            )
        )
    
    return query


_LEGACY_COVER_CATEGORIES = frozenset({
    "project-cover-derived",
    "project-cover",
    "cover",
    "hero-cover",
    "opportunity-cover-derived",
    "opportunity-cover",
})

_PROJECT_TAB_COUNT_STATUS_SPECS = (
    ("in_progress", ("in progress", "on progress")),
    ("on_hold", ("on hold",)),
    ("finished", ("finished",)),
    ("cancelled", ("cancelled", "canceled")),
    ("conflict", ("conflict", "schedule conflict")),
)

_OPPORTUNITY_TAB_COUNT_STATUS_SPECS = (
    ("prospecting", ("prospecting",)),
    ("refused", ("refused",)),
    ("cancelled", ("cancelled", "canceled")),
    ("sent_to_customer", ("sent to customer",)),
    ("conflict", ("conflict", "schedule conflict")),
    (
        "low_and_awarded",
        ("low & awarded", "low and awarded", "lost & awarded", "lost and awarded"),
    ),
)


def _status_id_and_label_by_labels(db: Session, labels: tuple[str, ...]) -> tuple[Optional[uuid.UUID], Optional[str]]:
    status_list = db.query(SettingList).filter(SettingList.name == "project_statuses").first()
    if not status_list:
        return None, None
    label_set = {label.lower().strip() for label in labels}
    items = db.query(SettingItem).filter(SettingItem.list_id == status_list.id).all()
    for item in items:
        item_label = (item.label or "").strip()
        if item_label.lower() in label_set:
            return item.id, item_label
    return None, None


def _build_clients_map(db: Session, client_ids: list) -> dict[str, dict]:
    clients_map: dict[str, dict] = {}
    if not client_ids:
        return clients_map
    clients = db.query(Client).filter(Client.id.in_(client_ids)).all()
    for client in clients:
        clients_map[str(client.id)] = {
            "id": str(client.id),
            "name": client.name,
            "display_name": client.display_name,
        }
    return clients_map


def _build_users_display_map(db: Session, user_ids: list) -> dict[str, dict]:
    users_map: dict[str, dict] = {}
    if not user_ids:
        return users_map
    rows = (
        db.query(User, EmployeeProfile)
        .outerjoin(EmployeeProfile, EmployeeProfile.user_id == User.id)
        .filter(User.id.in_(user_ids))
        .all()
    )
    for user_row, ep in rows:
        name = (getattr(ep, "preferred_name", None) or "").strip() if ep else ""
        if not name:
            first = (getattr(ep, "first_name", None) or "").strip() if ep else ""
            last = (getattr(ep, "last_name", None) or "").strip() if ep else ""
            name = " ".join([x for x in [first, last] if x])
        avatar_file_id = (
            str(getattr(ep, "profile_photo_file_id", None))
            if getattr(ep, "profile_photo_file_id", None)
            else None
        )
        users_map[str(user_row.id)] = {"name": name or None, "profile_photo_file_id": avatar_file_id}
    return users_map


def _resolve_project_cover_url(db: Session, p, *, width: int = 400) -> str:
    """Same cover priority as opportunity/project list cards."""
    pid = str(p.id)
    if getattr(p, "image_manually_set", False) and getattr(p, "image_file_object_id", None):
        return f"/files/{str(p.image_file_object_id)}/thumbnail?w={width}"
    cover_images = _load_legacy_cover_images(db, [p.id])
    if pid in cover_images:
        cover_file = cover_images[pid]
        timestamp = cover_file.uploaded_at.isoformat() if cover_file.uploaded_at else None
        timestamp_param = f"&t={timestamp}" if timestamp else ""
        return f"/files/{cover_file.file_object_id}/thumbnail?w={width}{timestamp_param}"
    if getattr(p, "image_file_object_id", None):
        return f"/files/{str(p.image_file_object_id)}/thumbnail?w={width}"
    _, proposal_cover_by_project, _, _ = _load_latest_proposals_by_project(db, [p.id])
    if pid in proposal_cover_by_project:
        return f"/files/{proposal_cover_by_project[pid]}/thumbnail?w={width}"
    return "/ui/assets/placeholders/project.png"


def _load_legacy_cover_images(db: Session, project_ids: list) -> dict[str, ClientFile]:
    cover_images: dict[str, ClientFile] = {}
    if not project_ids:
        return cover_images

    project_id_set = {str(pid) for pid in project_ids}
    file_objects = db.query(FileObject).filter(FileObject.project_id.in_(project_ids)).all()
    if not file_objects:
        return cover_images

    fo_by_id = {str(fo.id): fo for fo in file_objects}
    cover_files = (
        db.query(ClientFile)
        .filter(
            ClientFile.file_object_id.in_([fo.id for fo in file_objects]),
            ClientFile.deleted_at.is_(None),
        )
        .order_by(ClientFile.uploaded_at.desc())
        .all()
    )

    for cf in cover_files:
        fo = fo_by_id.get(str(cf.file_object_id))
        if not fo or not getattr(fo, "project_id", None):
            continue
        pid = str(fo.project_id)
        if pid not in project_id_set:
            continue
        ct = getattr(fo, "content_type", None) or ""
        if not ct.startswith("image/"):
            continue
        cat = (cf.category or "").lower().strip()
        if cat not in _LEGACY_COVER_CATEGORIES:
            continue
        if pid not in cover_images:
            cover_images[pid] = cf
        elif cat == "project-cover-derived":
            cover_images[pid] = cf
    return cover_images


def _proposal_division_pcts(proposal_data: dict) -> dict[str, float]:
    """Match the list cards: share of newest proposal pricing by division, including unapproved lines."""
    totals: dict[str, float] = {}
    items = (proposal_data or {}).get("additional_costs") or []
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict) or not item.get("division_id"):
                continue
            raw_qty = item.get("quantity", 1)
            try:
                qty = int(float(raw_qty if raw_qty not in (None, "") else 1))
            except (TypeError, ValueError):
                qty = 1
            if qty == 0:
                qty = 1
            totals[str(item["division_id"])] = totals.get(str(item["division_id"]), 0.0) + float(item.get("value") or 0) * qty
    optionals = (proposal_data or {}).get("optional_services") or []
    if isinstance(optionals, list):
        for item in optionals:
            if not isinstance(item, dict) or not item.get("division_id"):
                continue
            try:
                price = float(item.get("price") or 0)
            except (TypeError, ValueError):
                price = 0.0
            did = str(item["division_id"])
            totals[did] = totals.get(did, 0.0) + price
    grand = sum(totals.values())
    if grand <= 0:
        return {}
    return {key: (value / grand) * 100 for key, value in totals.items()}


def _proposal_card_total(proposals: list) -> float:
    """Newest non-change-order plus every change order. Same sum the project card shows."""

    def line_sum(proposal_data: dict) -> float:
        items = (proposal_data or {}).get("additional_costs") or []
        if not isinstance(items, list):
            return 0.0
        total = 0.0
        for item in items:
            if not isinstance(item, dict) or item.get("approved") is False:
                continue
            try:
                qty = float(item.get("quantity") or 1)
            except (TypeError, ValueError):
                qty = 1.0
            if qty == 0:
                qty = 1.0
            total += float(item.get("value") or 0) * qty
        return total

    original = next((prop for prop in proposals if not getattr(prop, "is_change_order", False)), None)
    total = line_sum((original.data if original else None) or {})
    for prop in proposals:
        if getattr(prop, "is_change_order", False):
            total += line_sum(prop.data or {})
    return total


def _load_latest_proposals_by_project(db: Session, project_ids: list) -> tuple[dict[str, float], dict[str, str], dict[str, float], dict[str, dict]]:
    estimated_values_map: dict[str, float] = {}
    proposal_cover_by_project: dict[str, str] = {}
    proposal_card_totals: dict[str, float] = {}
    proposal_division_pcts: dict[str, dict] = {}
    if not project_ids:
        return estimated_values_map, proposal_cover_by_project, proposal_card_totals, proposal_division_pcts

    rows = (
        db.query(Proposal)
        .filter(Proposal.project_id.in_(project_ids), Proposal.deleted_at.is_(None))
        .order_by(Proposal.created_at.desc())
        .all()
    )
    grouped: dict[str, list] = {}
    for prop in rows:
        pid = str(prop.project_id) if prop.project_id else None
        if not pid:
            continue
        grouped.setdefault(pid, []).append(prop)

    for pid, props in grouped.items():
        newest = props[0]
        try:
            grand_total = calculate_proposal_grand_total(newest.data or {})
            if grand_total > 0:
                estimated_values_map[pid] = grand_total
        except Exception:
            pass
        data = newest.data or {}
        if isinstance(data, dict):
            foid = data.get("cover_file_object_id")
            if foid:
                proposal_cover_by_project[pid] = str(foid)
        try:
            proposal_card_totals[pid] = _proposal_card_total(props)
            proposal_division_pcts[pid] = _proposal_division_pcts(data if isinstance(data, dict) else {})
        except Exception:
            proposal_card_totals[pid] = 0
            proposal_division_pcts[pid] = {}
    return estimated_values_map, proposal_cover_by_project, proposal_card_totals, proposal_division_pcts


def _count_with_status_filter(query, status_id: uuid.UUID, status_label: Optional[str]) -> int:
    if status_label:
        return query.filter(
            or_(
                Project.status_id == status_id,
                and_(Project.status_id.is_(None), Project.status_label == status_label),
            )
        ).count()
    return query.filter(Project.status_id == status_id).count()


def _business_list_tab_counts(
    db: Session,
    user: User,
    *,
    is_bidding: bool,
    business_line: Optional[str],
    status_specs: tuple[tuple[str, tuple[str, ...]], ...],
    division_id: Optional[List[str]] = None,
    division_id_not: Optional[List[str]] = None,
    subdivision_id: Optional[str] = None,
    client_id: Optional[List[str]] = None,
    client_id_not: Optional[List[str]] = None,
    date_start: Optional[str] = None,
    date_end: Optional[str] = None,
    estimator_id: Optional[List[str]] = None,
    estimator_id_not: Optional[List[str]] = None,
    eta_start: Optional[str] = None,
    eta_end: Optional[str] = None,
    value_min: Optional[int] = None,
    value_max: Optional[int] = None,
    q: Optional[str] = None,
) -> dict[str, int]:
    bl_clause = _dashboard_business_line_clause(user, business_line)
    if bl_clause is None:
        return {"related_to_me": 0, "favorited": 0, **{key: 0 for key, _ in status_specs}}

    base = (
        db.query(Project)
        .filter(Project.is_bidding == is_bidding, Project.deleted_at.is_(None))
        .filter(bl_clause)
    )
    base = _apply_business_opportunity_list_filters(
        base,
        db,
        user,
        False,
        division_id,
        division_id_not,
        subdivision_id,
        None,
        None,
        client_id,
        client_id_not,
        date_start,
        date_end,
        estimator_id,
        estimator_id_not,
        eta_start,
        eta_end,
        value_min,
        value_max,
        q,
    )

    counts: dict[str, int] = {
        "related_to_me": base.filter(_project_related_to_user_filter(user.id)).count(),
        "favorited": base.filter(_project_favorited_by_user_filter(user.id)).count(),
    }
    # Per-status UUID keys so list chips always get a count (not only hardcoded labels).
    status_list = db.query(SettingList).filter(SettingList.name == "project_statuses").first()
    if status_list:
        for item in db.query(SettingItem).filter(SettingItem.list_id == status_list.id).all():
            counts[str(item.id)] = _count_with_status_filter(base, item.id, item.label)
    # Keep legacy slug keys for any older consumers / Related-style chips.
    for key, labels in status_specs:
        status_id, status_label = _status_id_and_label_by_labels(db, labels)
        if status_id:
            counts[key] = counts.get(str(status_id), _count_with_status_filter(base, status_id, status_label))
        else:
            counts[key] = 0
    return counts


def _paginate_and_serialize_business_opportunity_style(
    db: Session,
    user: User,
    query,
    page: int,
    limit: int,
    sort: Optional[str],
    sort_dir: str,
    *,
    list_kind: str,
    business_line: Optional[str] = None,
):
    if _business_list_sort_key(sort, opportunities=True) == "value":
        projects, total = _paginate_projects_by_display_value(
            db,
            user,
            query,
            page,
            limit,
            sort_dir,
            opportunities=True,
            business_line=business_line,
        )
    else:
        query, order_parts = _apply_business_list_sort(
            query, sort, sort_dir, opportunities=True, db=db
        )
        projects, total = _paginate_projects_with_section_access(
            user, query, order_parts, page, limit, business_line=business_line
        )

    # Build cover_image_url for cards (same source priority as General Information)
    project_ids = [p.id for p in projects]
    client_ids = list(set([p.client_id for p in projects if getattr(p, 'client_id', None)]))
    site_ids = list(set([getattr(p, 'site_id', None) for p in projects if getattr(p, 'site_id', None)]))

    sites_map = {}
    if site_ids:
        sites = db.query(ClientSite).filter(ClientSite.id.in_(site_ids)).all()
        for site in sites:
            sites_map[str(site.id)] = site

    cover_images = _load_legacy_cover_images(db, project_ids)
    estimated_values_map, proposal_cover_by_project, proposal_card_totals, proposal_division_pcts = _load_latest_proposals_by_project(db, project_ids)
    clients_map = _build_clients_map(db, client_ids)
    leak_div_id = get_leak_investigation_division_id(db)
    favorited_ids = _favorited_project_id_set(db, user.id, project_ids)

    estimator_ids = list(set([getattr(p, 'estimator_id', None) for p in projects if getattr(p, 'estimator_id', None)]))
    onsite_lead_ids = list(set([getattr(p, 'onsite_lead_id', None) for p in projects if getattr(p, 'onsite_lead_id', None)]))
    all_user_ids = list(set(estimator_ids + onsite_lead_ids))
    users_map = _build_users_display_map(db, all_user_ids)

    out = []
    for p in projects:
        pid = str(p.id)
        cover_url = None

        # 1) Manual new field
        if getattr(p, "image_manually_set", False) and getattr(p, "image_file_object_id", None):
            cover_url = f"/files/{str(p.image_file_object_id)}/thumbnail?w=400"
        # 2) Legacy manual cover from files
        if not cover_url and pid in cover_images:
            cf = cover_images[pid]
            ts = cf.uploaded_at.isoformat() if getattr(cf, "uploaded_at", None) else None
            tparam = f"&t={ts}" if ts else ""
            cover_url = f"/files/{str(cf.file_object_id)}/thumbnail?w=400{tparam}"
        # 3) Synced image field (proposal auto or other)
        if not cover_url and getattr(p, "image_file_object_id", None):
            cover_url = f"/files/{str(p.image_file_object_id)}/thumbnail?w=400"
        # 4) Latest proposal cover (if not synced yet)
        if not cover_url and pid in proposal_cover_by_project:
            cover_url = f"/files/{proposal_cover_by_project[pid]}/thumbnail?w=400"
        # 5) Default blueprint
        if not cover_url:
            cover_url = "/ui/assets/placeholders/project.png"

        opp_dict = {
            "id": str(p.id),
            "code": p.code,
            "name": p.name,
            "slug": p.slug,
            "client_id": str(p.client_id) if getattr(p, 'client_id', None) else None,
            "created_at": p.created_at.isoformat() if getattr(p, 'created_at', None) else None,
            "date_start": p.date_start.isoformat() if getattr(p, 'date_start', None) else None,
            "date_eta": getattr(p, 'date_eta', None).isoformat() if getattr(p, 'date_eta', None) else None,
            "date_awarded": getattr(p, 'date_awarded', None).isoformat() if getattr(p, 'date_awarded', None) else None,
            "date_end": p.date_end.isoformat() if getattr(p, 'date_end', None) else None,
            "progress": getattr(p, 'progress', None),
            "status_label": getattr(p, 'status_label', None),
            "division_ids": getattr(p, 'division_ids', None),  # Legacy
            "project_division_ids": getattr(p, 'project_division_ids', None),
            "cost_estimated": getattr(p, 'cost_estimated', None),
            "proposal_card_total": proposal_card_totals.get(pid, 0),
            "division_value_pcts": proposal_division_pcts.get(pid) or {},
            "site_id": str(getattr(p, "site_id", None)) if getattr(p, "site_id", None) else None,
            "is_bidding": list_kind == "opportunity",
            "has_leak_investigation_division": project_has_leak_investigation_division(db, p, leak_div_id=leak_div_id),
            "cover_image_url": cover_url,
            "client_name": None,
            "client_display_name": None,
            "estimator_id": str(getattr(p, 'estimator_id', None)) if getattr(p, 'estimator_id', None) else None,
            "estimator_ids": [str(eid) for eid in (getattr(p, 'estimator_ids', None) or [])] if getattr(p, 'estimator_ids', None) else ([str(getattr(p, 'estimator_id', None))] if getattr(p, 'estimator_id', None) else []),
            "onsite_lead_id": getattr(p, 'onsite_lead_id', None),
            "lead_source": getattr(p, 'lead_source', None),
            "favorited": pid in favorited_ids,
        }
    
        # Add estimator name and avatar from list so UI does not wait for /employees
        estimator_id_str = str(getattr(p, 'estimator_id', None)) if getattr(p, 'estimator_id', None) else None
        if estimator_id_str and estimator_id_str in users_map:
            u = users_map[estimator_id_str]
            if isinstance(u, dict):
                opp_dict["estimator_name"] = u.get("name")
                if u.get("profile_photo_file_id"):
                    opp_dict["estimator_avatar_file_id"] = u["profile_photo_file_id"]
            else:
                opp_dict["estimator_name"] = u
    
        # Add onsite lead name if found
        onsite_lead_id_str = str(getattr(p, 'onsite_lead_id', None)) if getattr(p, 'onsite_lead_id', None) else None
        if onsite_lead_id_str and onsite_lead_id_str in users_map:
            u = users_map[onsite_lead_id_str]
            opp_dict["onsite_lead_name"] = u.get("name") if isinstance(u, dict) else u
    
        # Add estimated value from estimate (Final Total with GST) if available, otherwise use cost_estimated
        if pid in estimated_values_map:
            opp_dict["cost_estimated"] = estimated_values_map[pid]

        client_id_str = str(p.client_id) if getattr(p, 'client_id', None) else None
        if client_id_str and client_id_str in clients_map:
            client_info = clients_map[client_id_str]
            opp_dict["client_name"] = client_info.get("name")
            opp_dict["client_display_name"] = client_info.get("display_name")

        site_id_str = str(getattr(p, 'site_id', None)) if getattr(p, 'site_id', None) else None
        site = sites_map.get(site_id_str) if site_id_str else None
        opp_dict.update(project_site_address_payload(p, site))
    
        out.append(opp_dict)

    return {"items": out, "total": total, "page": page, "limit": limit}


@router.get("/business/opportunities")
def business_opportunities(
    division_id: Optional[List[str]] = Query(None),
    division_id_not: Optional[List[str]] = Query(None),
    subdivision_id: Optional[str] = None,
    status: Optional[List[str]] = Query(None),
    status_not: Optional[List[str]] = Query(None),
    client_id: Optional[List[str]] = Query(None),
    client_id_not: Optional[List[str]] = Query(None),
    date_start: Optional[str] = None,
    date_end: Optional[str] = None,
    estimator_id: Optional[List[str]] = Query(None),
    estimator_id_not: Optional[List[str]] = Query(None),
    eta_start: Optional[str] = None,
    eta_end: Optional[str] = None,
    value_min: Optional[int] = None,
    value_max: Optional[int] = None,
    q: Optional[str] = None,
    page: int = Query(1, ge=1),
    limit: int = Query(25, ge=1, le=200),
    business_line: Optional[str] = None,
    related_to_me: Optional[bool] = False,
    favorited: Optional[bool] = False,
    sort: Optional[str] = None,
    sort_dir: Optional[str] = Query("asc", alias="dir"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user)
):
    """Get opportunities filtered by project division/subdivision. Returns paginated list."""
    bl_clause = _dashboard_business_line_clause(user, business_line)
    if bl_clause is None:
        return {"items": [], "total": 0, "page": page, "limit": limit}
    query = db.query(Project).filter(Project.is_bidding == True, Project.deleted_at.is_(None)).filter(bl_clause)
    query = _apply_business_opportunity_list_filters(
        query, db, user, related_to_me,
        division_id, division_id_not, subdivision_id, status, status_not,
        client_id, client_id_not, date_start, date_end, estimator_id, estimator_id_not,
        eta_start, eta_end, value_min, value_max, q,
        favorited=bool(favorited),
    )
    return _paginate_and_serialize_business_opportunity_style(
        db, user, query, page, limit, sort, sort_dir,
        list_kind="opportunity",
        business_line=business_line,
    )


@router.get("/business/opportunities/tab-counts")
def business_opportunities_tab_counts(
    division_id: Optional[List[str]] = Query(None),
    division_id_not: Optional[List[str]] = Query(None),
    subdivision_id: Optional[str] = None,
    client_id: Optional[List[str]] = Query(None),
    client_id_not: Optional[List[str]] = Query(None),
    date_start: Optional[str] = None,
    date_end: Optional[str] = None,
    estimator_id: Optional[List[str]] = Query(None),
    estimator_id_not: Optional[List[str]] = Query(None),
    eta_start: Optional[str] = None,
    eta_end: Optional[str] = None,
    value_min: Optional[int] = None,
    value_max: Optional[int] = None,
    q: Optional[str] = None,
    business_line: Optional[str] = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Aggregated quick-filter counts for opportunities list (replaces N separate count requests)."""
    return _business_list_tab_counts(
        db,
        user,
        is_bidding=True,
        business_line=business_line,
        status_specs=_OPPORTUNITY_TAB_COUNT_STATUS_SPECS,
        division_id=division_id,
        division_id_not=division_id_not,
        subdivision_id=subdivision_id,
        client_id=client_id,
        client_id_not=client_id_not,
        date_start=date_start,
        date_end=date_end,
        estimator_id=estimator_id,
        estimator_id_not=estimator_id_not,
        eta_start=eta_start,
        eta_end=eta_end,
        value_min=value_min,
        value_max=value_max,
        q=q,
    )


@router.get("/business/leak-investigations")
def business_leak_investigations(
    division_id: Optional[List[str]] = Query(None),
    division_id_not: Optional[List[str]] = Query(None),
    subdivision_id: Optional[str] = None,
    status: Optional[List[str]] = Query(None),
    status_not: Optional[List[str]] = Query(None),
    client_id: Optional[List[str]] = Query(None),
    client_id_not: Optional[List[str]] = Query(None),
    date_start: Optional[str] = None,
    date_end: Optional[str] = None,
    estimator_id: Optional[List[str]] = Query(None),
    estimator_id_not: Optional[List[str]] = Query(None),
    eta_start: Optional[str] = None,
    eta_end: Optional[str] = None,
    value_min: Optional[int] = None,
    value_max: Optional[int] = None,
    q: Optional[str] = None,
    page: int = Query(1, ge=1),
    limit: int = Query(25, ge=1, le=200),
    business_line: Optional[str] = None,
    related_to_me: Optional[bool] = False,
    sort: Optional[str] = None,
    sort_dir: Optional[str] = Query("asc", alias="dir"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Deprecated alias: R&M projects with Leak Investigations division."""
    bl_clause = _dashboard_business_line_clause(user, business_line)
    if bl_clause is None:
        return {"items": [], "total": 0, "page": page, "limit": limit}
    leak_div_id = get_leak_investigation_division_id(db)
    if leak_div_id is None:
        return {"items": [], "total": 0, "page": page, "limit": limit}
    leak_div_str = str(leak_div_id)
    query = (
        db.query(Project)
        .filter(
            Project.is_bidding == False,
            Project.deleted_at.is_(None),
            cast(Project.project_division_ids, String).like(f"%{leak_div_str}%"),
        )
        .filter(bl_clause)
    )
    query = _apply_business_opportunity_list_filters(
        query,
        db,
        user,
        related_to_me,
        division_id,
        division_id_not,
        subdivision_id,
        status,
        status_not,
        client_id,
        client_id_not,
        date_start,
        date_end,
        estimator_id,
        estimator_id_not,
        eta_start,
        eta_end,
        value_min,
        value_max,
        q,
    )
    return _paginate_and_serialize_business_opportunity_style(
        db, user, query, page, limit, sort, sort_dir,
        list_kind="leak",
        business_line=business_line,
    )


@router.get("/business/projects")
def business_projects(
    division_id: Optional[List[str]] = Query(None),
    division_id_not: Optional[List[str]] = Query(None),
    subdivision_id: Optional[str] = None,
    status: Optional[List[str]] = Query(None),
    status_not: Optional[List[str]] = Query(None),
    q: Optional[str] = None,
    min_value: Optional[float] = None,
    client_id: Optional[List[str]] = Query(None),
    client_id_not: Optional[List[str]] = Query(None),
    date_start: Optional[str] = None,
    date_end: Optional[str] = None,
    estimator_id: Optional[List[str]] = Query(None),
    estimator_id_not: Optional[List[str]] = Query(None),
    eta_start: Optional[str] = None,
    eta_end: Optional[str] = None,
    value_min: Optional[int] = None,
    value_max: Optional[int] = None,
    page: int = Query(1, ge=1),
    limit: int = Query(25, ge=1, le=200),
    business_line: Optional[str] = None,
    related_to_me: Optional[bool] = False,
    favorited: Optional[bool] = False,
    sort: Optional[str] = None,
    sort_dir: Optional[str] = Query("asc", alias="dir"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user)
):
    """Get projects filtered by project division/subdivision. Returns paginated list."""
    bl_clause = _dashboard_business_line_clause(user, business_line)
    if bl_clause is None:
        return {"items": [], "total": 0, "page": page, "limit": limit}
    query = (
        db.query(Project)
        .filter(
            Project.is_bidding == False,
            Project.deleted_at.is_(None),
        )
        .filter(bl_clause)
    )
    if related_to_me:
        query = query.filter(_project_related_to_user_filter(user.id))
    if favorited:
        query = query.filter(_project_favorited_by_user_filter(user.id))

    from ..services.project_list_filters import apply_any_clients, apply_excluded_clients

    query = apply_any_clients(query, client_id)
    query = apply_excluded_clients(query, client_id_not)
    
    # Filter by date range (Start Date shown on cards)
    # The UI displays: (project.date_start || project.created_at).slice(0,10)
    # So we filter by COALESCE(date_start, created_at) using DATE-only comparisons.
    effective_start_dt = func.coalesce(Project.date_start, Project.created_at)
    if date_start:
        try:
            from datetime import datetime
            start_d = datetime.strptime(date_start, "%Y-%m-%d").date()
            query = query.filter(cast(effective_start_dt, Date) >= start_d)
        except Exception:
            pass

    if date_end:
        try:
            from datetime import datetime
            end_d = datetime.strptime(date_end, "%Y-%m-%d").date()
            query = query.filter(cast(effective_start_dt, Date) <= end_d)
        except Exception:
            pass
    
    # Filter by project division/subdivision
    if subdivision_id:
        try:
            subdiv_uuid = uuid.UUID(subdivision_id)
            query = query.filter(
                or_(
                    cast(Project.project_division_ids, String).like(f'%{subdivision_id}%'),
                    # Legacy support
                    Project.division_id == subdiv_uuid,
                    cast(Project.division_ids, String).like(f'%{subdivision_id}%')
                )
            )
        except ValueError:
            pass
    elif division_id:
        from ..services.project_list_filters import apply_any_divisions
        query = apply_any_divisions(query, db, division_id)

    from ..services.project_list_filters import apply_excluded_divisions, apply_any_statuses, apply_excluded_statuses
    query = apply_excluded_divisions(query, db, division_id_not)
    query = apply_any_statuses(query, db, status)
    query = apply_excluded_statuses(query, db, status_not)

    from ..services.project_list_filters import apply_any_estimators, apply_excluded_estimators

    query = apply_any_estimators(query, estimator_id)
    query = apply_excluded_estimators(query, estimator_id_not)
    
    # Filter by ETA date range
    if eta_start:
        try:
            from datetime import datetime
            eta_start_d = datetime.strptime(eta_start, "%Y-%m-%d").date()
            query = query.filter(cast(Project.date_eta, Date) >= eta_start_d)
        except Exception:
            pass
    
    if eta_end:
        try:
            from datetime import datetime
            eta_end_d = datetime.strptime(eta_end, "%Y-%m-%d").date()
            query = query.filter(cast(Project.date_eta, Date) <= eta_end_d)
        except Exception:
            pass
    
    # Filter by cost_estimated range (value_min/value_max)
    if value_min is not None:
        query = query.filter(Project.cost_estimated >= value_min)
    
    if value_max is not None:
        query = query.filter(Project.cost_estimated <= value_max)
    
    # Search (by name, code, client fields, or project/site address)
    if q:
        like = f"%{q}%"
        # First, find client IDs that match the search query (name or address)
        # Note: Client is imported at the top, but there's a conditional import later that causes UnboundLocalError
        # So we use the global Client directly by ensuring it's not shadowed
        matching_client_ids = db.query(Client.id).filter(
            or_(
                Client.name.ilike(like),
                Client.display_name.ilike(like),
                Client.address_line1.ilike(like),
                Client.address_line2.ilike(like),
                Client.city.ilike(like),
                Client.province.ilike(like),
                Client.postal_code.ilike(like),
                Client.country.ilike(like),
            )
        )
        
        # Get list of matching client IDs
        matching_ids = [str(cid[0]) for cid in matching_client_ids.all()]

        matching_site_ids = [
            sid[0]
            for sid in db.query(ClientSite.id)
            .filter(
                or_(
                    ClientSite.site_name.ilike(like),
                    ClientSite.site_address_line1.ilike(like),
                    ClientSite.site_address_line1_complement.ilike(like),
                    ClientSite.site_address_line2.ilike(like),
                    ClientSite.site_address_line2_complement.ilike(like),
                    ClientSite.site_address_line3.ilike(like),
                    ClientSite.site_address_line3_complement.ilike(like),
                    ClientSite.site_city.ilike(like),
                    ClientSite.site_province.ilike(like),
                    ClientSite.site_postal_code.ilike(like),
                    ClientSite.site_country.ilike(like),
                )
            )
            .all()
        ]
        
        # Then filter projects by name, code, address, or client_id in matching clients
        search_conditions = [
            Project.name.ilike(like),
            Project.code.ilike(like),
            Project.address.ilike(like),
            Project.address_city.ilike(like),
            Project.address_province.ilike(like),
            Project.address_country.ilike(like),
        ]
        
        # Add client_id filter if we have matching clients
        if matching_ids:
            try:
                # Convert to UUIDs for comparison
                matching_uuids = [uuid.UUID(cid) for cid in matching_ids]
                search_conditions.append(Project.client_id.in_(matching_uuids))
            except ValueError:
                pass

        if matching_site_ids:
            search_conditions.append(Project.site_id.in_(matching_site_ids))
        
        query = query.filter(or_(*search_conditions))
    
    total_count = query.count()
    offset = (page - 1) * limit
    # Get projects first (before value filtering if needed)
    if _business_list_sort_key(sort, opportunities=False) == "value" and min_value is None:
        projects, total_count = _paginate_projects_by_display_value(
            db,
            user,
            query,
            page,
            limit,
            sort_dir,
            opportunities=False,
            business_line=business_line,
        )
    else:
        query, order_parts = _apply_business_list_sort(
            query, sort, sort_dir, opportunities=False, db=db
        )
        if min_value is not None:
            # Legacy min_value path still over-fetches; section-gate after.
            projects = query.order_by(*order_parts).offset(offset).limit(limit * 2).all()
            projects = filter_projects_with_section_access(user, projects)
        else:
            projects, total_count = _paginate_projects_with_section_access(
                user, query, order_parts, page, limit, business_line=business_line
            )
    
    # Filter by minimum value (considering Grand Total from estimates)
    if min_value is not None:
        try:
            min_val = float(min_value)
            import json
            
            filtered_projects = []
            for p in projects:
                project_value = None
                
                # First, try to get Grand Total from estimate (using same logic as estimate.py)
                estimate = db.query(Estimate).filter(Estimate.project_id == p.id).order_by(Estimate.created_at.desc()).first()
                if estimate and estimate.notes:
                    try:
                        ui_state = json.loads(estimate.notes)
                        pst_rate = ui_state.get('pst_rate', 7.0)
                        gst_rate = ui_state.get('gst_rate', 5.0)
                        profit_rate = ui_state.get('profit_rate', 20.0)
                        markup = estimate.markup or 0.0
                        
                        items = db.query(EstimateItem).filter(EstimateItem.estimate_id == estimate.id).all()
                        item_extras_map = ui_state.get('item_extras', {})
                        
                        # Calculate total and taxable total (simplified version matching estimate.py)
                        total = 0.0
                        taxable_total = 0.0
                        for item in items:
                            # Calculate item total based on item type
                            if item.item_type == 'labour' and item_extras_map.get(f'item_{item.id}', {}).get('labour_journey_type'):
                                extras = item_extras_map.get(f'item_{item.id}', {})
                                if extras.get('labour_journey_type') == 'contract':
                                    item_total = (extras.get('labour_journey', 0) or 0) * (item.unit_price or 0.0)
                                else:
                                    item_total = (extras.get('labour_journey', 0) or 0) * (extras.get('labour_men', 0) or 0) * (item.unit_price or 0.0)
                            else:
                                item_total = (item.quantity or 0.0) * (item.unit_price or 0.0)
                            
                            total += item_total
                            # PST only applies to taxable items
                            if item_extras_map.get(f'item_{item.id}', {}).get('taxable', True) is not False:
                                taxable_total += item_total
                        
                        # Calculate PST, subtotal, markup, profit, total estimate, GST, grand total
                        pst = taxable_total * (pst_rate / 100)
                        subtotal = total + pst
                        markup_value = subtotal * (markup / 100)
                        profit_value = subtotal * (profit_rate / 100)
                        final_total = subtotal + markup_value + profit_value
                        gst = final_total * (gst_rate / 100)
                        project_value = final_total + gst
                    except Exception as e:
                        # If calculation fails, try estimate.total_cost
                        project_value = getattr(estimate, 'total_cost', None)
                
                # Fallback to service_value or cost_estimated
                if project_value is None:
                    project_value = getattr(p, 'service_value', None) or getattr(p, 'cost_estimated', None)
                
                # Include project if value >= min_value
                if project_value and project_value >= min_val:
                    filtered_projects.append(p)
                    if len(filtered_projects) >= limit:
                        break
            
            projects = filtered_projects
        except (ValueError, TypeError):
            pass
    
    # Get all project IDs and client IDs for efficient batch loading
    project_ids = [p.id for p in projects[:limit]]
    client_ids = list(set([p.client_id for p in projects[:limit] if getattr(p, 'client_id', None)]))
    site_ids = list(set([getattr(p, 'site_id', None) for p in projects[:limit] if getattr(p, 'site_id', None)]))

    sites_map = {}
    if site_ids:
        sites = db.query(ClientSite).filter(ClientSite.id.in_(site_ids)).all()
        for site in sites:
            sites_map[str(site.id)] = site
    
    # Fetch legacy cover images in one query (ONLY explicit cover categories; do NOT fall back to any image)
    cover_images = _load_legacy_cover_images(db, project_ids)
    clients_map = _build_clients_map(db, client_ids)
    estimated_values_map, proposal_cover_by_project, proposal_card_totals, proposal_division_pcts = _load_latest_proposals_by_project(db, project_ids)
    favorited_ids = _favorited_project_id_set(db, user.id, project_ids)

    # Fetch estimator, onsite lead and project_admin names/avatars in batch (so UI does not wait for /employees)
    estimator_ids = list(set([getattr(p, 'estimator_id', None) for p in projects[:limit] if getattr(p, 'estimator_id', None)]))
    onsite_lead_ids = list(set([getattr(p, 'onsite_lead_id', None) for p in projects[:limit] if getattr(p, 'onsite_lead_id', None)]))
    project_admin_ids = list(set([getattr(p, 'project_admin_id', None) for p in projects[:limit] if getattr(p, 'project_admin_id', None)]))
    all_user_ids = list(set(estimator_ids + onsite_lead_ids + project_admin_ids))
    users_map = _build_users_display_map(db, all_user_ids)

    # Build response with cover images and client info
    result = []
    for p in projects[:limit]:
        # Include division percentages on list cards so they match General Information
        raw_percentages = getattr(p, "project_division_percentages", None)
        percentages_payload = None
        if raw_percentages and isinstance(raw_percentages, dict):
            try:
                percentages_payload = {str(k): v for k, v in raw_percentages.items()}
            except Exception:
                percentages_payload = raw_percentages

        project_dict = {
            "id": str(p.id),
            "code": p.code,
            "name": p.name,
            "business_line": getattr(p, "business_line", None) or BUSINESS_LINE_CONSTRUCTION,
            "slug": p.slug,
            "client_id": str(p.client_id) if getattr(p, 'client_id', None) else None,
            "created_at": p.created_at.isoformat() if getattr(p, 'created_at', None) else None,
            "date_start": p.date_start.isoformat() if getattr(p, 'date_start', None) else None,
            "date_eta": getattr(p, 'date_eta', None).isoformat() if getattr(p, 'date_eta', None) else None,
            "date_awarded": getattr(p, 'date_awarded', None).isoformat() if getattr(p, 'date_awarded', None) else None,
            "date_end": p.date_end.isoformat() if getattr(p, 'date_end', None) else None,
            "progress": getattr(p, 'progress', None),
            "status_label": getattr(p, 'status_label', None),
            "division_ids": getattr(p, 'division_ids', None),  # Legacy
            "project_division_ids": getattr(p, 'project_division_ids', None),
            "project_division_percentages": percentages_payload,
            "cost_actual": getattr(p, 'cost_actual', None),
            "service_value": getattr(p, 'service_value', None),
            "proposal_card_total": proposal_card_totals.get(str(p.id), 0),
            "division_value_pcts": proposal_division_pcts.get(str(p.id)) or {},
            "is_bidding": False,
            "cover_image_url": None,
            "client_name": None,
            "client_display_name": None,
            "estimator_id": str(getattr(p, 'estimator_id', None)) if getattr(p, 'estimator_id', None) else None,
            "estimator_ids": [str(eid) for eid in (getattr(p, 'estimator_ids', None) or [])] if getattr(p, 'estimator_ids', None) else ([str(getattr(p, 'estimator_id', None))] if getattr(p, 'estimator_id', None) else []),
            "project_admin_id": str(getattr(p, 'project_admin_id', None)) if getattr(p, 'project_admin_id', None) else None,
            "onsite_lead_id": getattr(p, 'onsite_lead_id', None),
            "lead_source": getattr(p, 'lead_source', None),
            "favorited": str(p.id) in favorited_ids,
        }
        
        # Add cover image URL - same priority as General Information
        project_id_str = str(p.id)
        # 1) Manual new field
        if getattr(p, "image_manually_set", False) and getattr(p, "image_file_object_id", None):
            project_dict["cover_image_url"] = f"/files/{str(p.image_file_object_id)}/thumbnail?w=400"
        # 2) Legacy manual cover from files
        if (not project_dict["cover_image_url"]) and project_id_str in cover_images:
            cover_file = cover_images[project_id_str]
            timestamp = cover_file.uploaded_at.isoformat() if cover_file.uploaded_at else None
            timestamp_param = f"&t={timestamp}" if timestamp else ""
            project_dict["cover_image_url"] = f"/files/{cover_file.file_object_id}/thumbnail?w=400{timestamp_param}"
        # 3) Synced image field (proposal auto or other)
        if (not project_dict["cover_image_url"]) and getattr(p, "image_file_object_id", None):
            project_dict["cover_image_url"] = f"/files/{str(p.image_file_object_id)}/thumbnail?w=400"
        # 4) Latest proposal cover (if not synced yet)
        if (not project_dict["cover_image_url"]) and project_id_str in proposal_cover_by_project:
            project_dict["cover_image_url"] = f"/files/{proposal_cover_by_project[project_id_str]}/thumbnail?w=400"
        # 5) Default blueprint
        if not project_dict["cover_image_url"]:
            project_dict["cover_image_url"] = "/ui/assets/placeholders/project.png"
        
        # Add client information if found
        client_id_str = str(p.client_id) if getattr(p, 'client_id', None) else None
        if client_id_str and client_id_str in clients_map:
            client_info = clients_map[client_id_str]
            project_dict["client_name"] = client_info.get("name")
            project_dict["client_display_name"] = client_info.get("display_name")
        
        # Add estimator name and avatar from list
        estimator_id_str = str(getattr(p, 'estimator_id', None)) if getattr(p, 'estimator_id', None) else None
        if estimator_id_str and estimator_id_str in users_map:
            u = users_map[estimator_id_str]
            if isinstance(u, dict):
                project_dict["estimator_name"] = u.get("name")
                if u.get("profile_photo_file_id"):
                    project_dict["estimator_avatar_file_id"] = u["profile_photo_file_id"]
            else:
                project_dict["estimator_name"] = u
        
        # Add onsite lead name if found
        onsite_lead_id_str = str(getattr(p, 'onsite_lead_id', None)) if getattr(p, 'onsite_lead_id', None) else None
        if onsite_lead_id_str and onsite_lead_id_str in users_map:
            u = users_map[onsite_lead_id_str]
            project_dict["onsite_lead_name"] = u.get("name") if isinstance(u, dict) else u
        
        # Add project_admin name and avatar from list
        project_admin_id_str = str(getattr(p, 'project_admin_id', None)) if getattr(p, 'project_admin_id', None) else None
        if project_admin_id_str and project_admin_id_str in users_map:
            u = users_map[project_admin_id_str]
            if isinstance(u, dict):
                project_dict["project_admin_name"] = u.get("name")
                if u.get("profile_photo_file_id"):
                    project_dict["project_admin_avatar_file_id"] = u["profile_photo_file_id"]
            else:
                project_dict["project_admin_name"] = u
        
        # Add estimated value from estimate (Final Total with GST) if available, otherwise use service_value
        if project_id_str in estimated_values_map:
            project_dict["service_value"] = estimated_values_map[project_id_str]

        site_id_str = str(getattr(p, 'site_id', None)) if getattr(p, 'site_id', None) else None
        site = sites_map.get(site_id_str) if site_id_str else None
        project_dict.update(project_site_address_payload(p, site))
        
        result.append(project_dict)
    
    return {"items": result, "total": total_count, "page": page, "limit": limit}


@router.get("/business/projects/map-points")
def business_projects_map_points(
    division_id: Optional[List[str]] = Query(None),
    division_id_not: Optional[List[str]] = Query(None),
    subdivision_id: Optional[str] = None,
    status: Optional[List[str]] = Query(None),
    status_not: Optional[List[str]] = Query(None),
    q: Optional[str] = None,
    min_value: Optional[float] = None,
    client_id: Optional[List[str]] = Query(None),
    client_id_not: Optional[List[str]] = Query(None),
    date_start: Optional[str] = None,
    date_end: Optional[str] = None,
    estimator_id: Optional[List[str]] = Query(None),
    estimator_id_not: Optional[List[str]] = Query(None),
    eta_start: Optional[str] = None,
    eta_end: Optional[str] = None,
    value_min: Optional[int] = None,
    value_max: Optional[int] = None,
    business_line: Optional[str] = None,
    related_to_me: Optional[bool] = False,
    favorited: Optional[bool] = False,
    north: Optional[float] = None,
    south: Optional[float] = None,
    east: Optional[float] = None,
    west: Optional[float] = None,
    zoom: Optional[float] = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Lightweight map markers for projects list — same filters/permissions as business_projects."""
    from ..services.project_list_filters import filters_from_query_params
    from ..services.project_map_service import get_project_map_points

    filters = filters_from_query_params(
        division_id=division_id,
        division_id_not=division_id_not,
        subdivision_id=subdivision_id,
        status=status,
        status_not=status_not,
        q=q,
        min_value=min_value,
        client_id=client_id,
        client_id_not=client_id_not,
        date_start=date_start,
        date_end=date_end,
        estimator_id=estimator_id,
        estimator_id_not=estimator_id_not,
        eta_start=eta_start,
        eta_end=eta_end,
        value_min=value_min,
        value_max=value_max,
        related_to_me=related_to_me,
        favorited=favorited,
    )
    return get_project_map_points(
        db,
        user,
        business_line,
        filters,
        is_bidding=False,
        north=north,
        south=south,
        east=east,
        west=west,
        zoom=zoom,
    )


@router.get("/business/projects/calendar")
def business_projects_calendar(
    start: str,
    end: str,
    division_id: Optional[List[str]] = Query(None),
    division_id_not: Optional[List[str]] = Query(None),
    subdivision_id: Optional[str] = None,
    status: Optional[List[str]] = Query(None),
    status_not: Optional[List[str]] = Query(None),
    q: Optional[str] = None,
    min_value: Optional[float] = None,
    client_id: Optional[List[str]] = Query(None),
    client_id_not: Optional[List[str]] = Query(None),
    date_start: Optional[str] = None,
    date_end: Optional[str] = None,
    estimator_id: Optional[List[str]] = Query(None),
    estimator_id_not: Optional[List[str]] = Query(None),
    eta_start: Optional[str] = None,
    eta_end: Optional[str] = None,
    value_min: Optional[int] = None,
    value_max: Optional[int] = None,
    business_line: Optional[str] = None,
    related_to_me: Optional[bool] = False,
    favorited: Optional[bool] = False,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Calendar data for projects list — B1 visibility (active range ∪ shifts)."""
    from fastapi import HTTPException

    from ..services.project_calendar_service import get_project_calendar_data
    from ..services.project_list_filters import filters_from_query_params

    filters = filters_from_query_params(
        division_id=division_id,
        division_id_not=division_id_not,
        subdivision_id=subdivision_id,
        status=status,
        status_not=status_not,
        q=q,
        min_value=min_value,
        client_id=client_id,
        client_id_not=client_id_not,
        date_start=date_start,
        date_end=date_end,
        estimator_id=estimator_id,
        estimator_id_not=estimator_id_not,
        eta_start=eta_start,
        eta_end=eta_end,
        value_min=value_min,
        value_max=value_max,
        related_to_me=related_to_me,
        favorited=favorited,
    )
    try:
        return get_project_calendar_data(
            db,
            user,
            business_line,
            filters,
            start=start,
            end=end,
            is_bidding=False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/business/opportunities/map-points")
def business_opportunities_map_points(
    division_id: Optional[List[str]] = Query(None),
    division_id_not: Optional[List[str]] = Query(None),
    subdivision_id: Optional[str] = None,
    status: Optional[List[str]] = Query(None),
    status_not: Optional[List[str]] = Query(None),
    q: Optional[str] = None,
    client_id: Optional[List[str]] = Query(None),
    client_id_not: Optional[List[str]] = Query(None),
    date_start: Optional[str] = None,
    date_end: Optional[str] = None,
    estimator_id: Optional[List[str]] = Query(None),
    estimator_id_not: Optional[List[str]] = Query(None),
    eta_start: Optional[str] = None,
    eta_end: Optional[str] = None,
    value_min: Optional[int] = None,
    value_max: Optional[int] = None,
    business_line: Optional[str] = None,
    related_to_me: Optional[bool] = False,
    favorited: Optional[bool] = False,
    north: Optional[float] = None,
    south: Optional[float] = None,
    east: Optional[float] = None,
    west: Optional[float] = None,
    zoom: Optional[float] = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Lightweight map markers for opportunities list — same filters/permissions as business_opportunities."""
    from ..services.project_list_filters import filters_from_query_params
    from ..services.project_map_service import get_project_map_points

    filters = filters_from_query_params(
        division_id=division_id,
        division_id_not=division_id_not,
        subdivision_id=subdivision_id,
        status=status,
        status_not=status_not,
        q=q,
        client_id=client_id,
        client_id_not=client_id_not,
        date_start=date_start,
        date_end=date_end,
        estimator_id=estimator_id,
        estimator_id_not=estimator_id_not,
        eta_start=eta_start,
        eta_end=eta_end,
        value_min=value_min,
        value_max=value_max,
        related_to_me=related_to_me,
        favorited=favorited,
    )
    return get_project_map_points(
        db,
        user,
        business_line,
        filters,
        is_bidding=True,
        north=north,
        south=south,
        east=east,
        west=west,
        zoom=zoom,
    )


@router.get("/business/projects/tab-counts")
def business_projects_tab_counts(
    division_id: Optional[List[str]] = Query(None),
    division_id_not: Optional[List[str]] = Query(None),
    subdivision_id: Optional[str] = None,
    client_id: Optional[List[str]] = Query(None),
    client_id_not: Optional[List[str]] = Query(None),
    date_start: Optional[str] = None,
    date_end: Optional[str] = None,
    estimator_id: Optional[List[str]] = Query(None),
    estimator_id_not: Optional[List[str]] = Query(None),
    eta_start: Optional[str] = None,
    eta_end: Optional[str] = None,
    value_min: Optional[int] = None,
    value_max: Optional[int] = None,
    q: Optional[str] = None,
    business_line: Optional[str] = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Aggregated quick-filter counts for projects list (replaces N separate count requests)."""
    return _business_list_tab_counts(
        db,
        user,
        is_bidding=False,
        business_line=business_line,
        status_specs=_PROJECT_TAB_COUNT_STATUS_SPECS,
        division_id=division_id,
        division_id_not=division_id_not,
        subdivision_id=subdivision_id,
        client_id=client_id,
        client_id_not=client_id_not,
        date_start=date_start,
        date_end=date_end,
        estimator_id=estimator_id,
        estimator_id_not=estimator_id_not,
        eta_start=eta_start,
        eta_end=eta_end,
        value_min=value_min,
        value_max=value_max,
        q=q,
    )


def _apply_customer_filter(opp_query, proj_query, customer_id: Optional[str]):
    """Apply customer_id (client_id) filter to opportunity and project queries if customer_id is set."""
    if not customer_id:
        return opp_query, proj_query
    try:
        cid = uuid.UUID(customer_id)
        return (
            opp_query.filter(Project.client_id == cid),
            proj_query.filter(Project.client_id == cid),
        )
    except ValueError:
        return opp_query, proj_query


def _apply_related_to_me_filter(opp_query, proj_query, user_id):
    """Apply related_to_me filter to opportunity and project queries."""
    f = _project_related_to_user_filter(user_id)
    return opp_query.filter(f), proj_query.filter(f)


def _empty_divisions_stats_payload() -> dict:
    return {"divisions": [], "unique_opportunities_count": 0, "unique_projects_count": 0}


def _divisions_stats_payload(
    db: Session,
    user: User,
    bl_clause,
    stats: list,
    customer_id: Optional[str],
    date_from: Optional[str],
    date_to: Optional[str],
    related_to_me: bool,
    division_conditions: Optional[list] = None,
) -> dict:
    """Wrap per-division rows with distinct project/opportunity totals (avoids multi-division double count)."""
    from datetime import datetime

    opp_q = db.query(Project).filter(Project.is_bidding == True, Project.deleted_at.is_(None)).filter(bl_clause)
    proj_q = db.query(Project).filter(Project.is_bidding == False, Project.deleted_at.is_(None)).filter(bl_clause)
    opp_q, proj_q = _apply_customer_filter(opp_q, proj_q, customer_id)
    if related_to_me:
        opp_q, proj_q = _apply_related_to_me_filter(opp_q, proj_q, user.id)
    effective_start_dt = func.coalesce(Project.date_start, Project.created_at)
    if date_from:
        try:
            start_d = datetime.strptime(date_from, "%Y-%m-%d").date()
            opp_q = opp_q.filter(cast(effective_start_dt, Date) >= start_d)
            proj_q = proj_q.filter(cast(effective_start_dt, Date) >= start_d)
        except Exception:
            pass
    if date_to:
        try:
            end_d = datetime.strptime(date_to, "%Y-%m-%d").date()
            opp_q = opp_q.filter(cast(effective_start_dt, Date) <= end_d)
            proj_q = proj_q.filter(cast(effective_start_dt, Date) <= end_d)
        except Exception:
            pass
    if division_conditions:
        opp_q = opp_q.filter(or_(*division_conditions))
        proj_q = proj_q.filter(or_(*division_conditions))
    return {
        "divisions": stats,
        "unique_opportunities_count": opp_q.count(),
        "unique_projects_count": proj_q.count(),
    }


@router.get("/business/divisions-stats")
def business_divisions_stats(
    division_id: Optional[str] = None,
    customer_id: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    mode: Optional[str] = "quantity",
    related_to_me: Optional[bool] = False,
    business_line: Optional[str] = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user)
):
    """Get statistics for each project division, or subdivisions of a specific division. customer_id: optional filter by customer (client). related_to_me: if True, only projects/opportunities related to the current user."""
    from ..models.models import SettingList, SettingItem

    divisions_list = db.query(SettingList).filter(SettingList.name == "project_divisions").first()
    if not divisions_list:
        return _empty_divisions_stats_payload()
    bl_clause = _dashboard_business_line_clause(user, business_line)
    if bl_clause is None:
        return _empty_divisions_stats_payload()
    
    stats = []
    
    # If division_id is provided, return stats for its subdivisions
    if division_id:
        try:
            div_uuid = uuid.UUID(division_id)
            # Get the selected division
            selected_division = db.query(SettingItem).filter(
                SettingItem.list_id == divisions_list.id,
                SettingItem.id == div_uuid
            ).first()
            
            if not selected_division:
                return _empty_divisions_stats_payload()
            
            # Get all subdivisions of this division
            subdivisions = db.query(SettingItem).filter(
                SettingItem.list_id == divisions_list.id,
                SettingItem.parent_id == div_uuid
            ).order_by(SettingItem.sort_index.asc()).all()
            
            # If no subdivisions, return stats for the division itself
            if not subdivisions:
                # Calculate stats for the division itself
                div_id_str = str(selected_division.id)
                conditions = [
                    cast(Project.project_division_ids, String).like(f'%{div_id_str}%'),
                    # Legacy support
                    Project.division_id == selected_division.id,
                    cast(Project.division_ids, String).like(f'%{div_id_str}%')
                ]
                
                opportunities_count = 0
                projects_count = 0
                opportunities_value = 0
                projects_value = 0
                
                opp_query = db.query(Project).filter(
                    Project.is_bidding == True,
                    Project.deleted_at.is_(None),
                    or_(*conditions)
                ).filter(bl_clause)
                proj_query = db.query(Project).filter(
                    Project.is_bidding == False,
                    Project.deleted_at.is_(None),
                    or_(*conditions)
                ).filter(bl_clause)
                
                # Apply date filtering
                effective_start_dt = func.coalesce(Project.date_start, Project.created_at)
                if date_from:
                    try:
                        start_d = datetime.strptime(date_from, "%Y-%m-%d").date()
                        opp_query = opp_query.filter(cast(effective_start_dt, Date) >= start_d)
                        proj_query = proj_query.filter(cast(effective_start_dt, Date) >= start_d)
                    except Exception:
                        pass
                
                if date_to:
                    try:
                        end_d = datetime.strptime(date_to, "%Y-%m-%d").date()
                        opp_query = opp_query.filter(cast(effective_start_dt, Date) <= end_d)
                        proj_query = proj_query.filter(cast(effective_start_dt, Date) <= end_d)
                    except Exception:
                        pass
                
                opp_query, proj_query = _apply_customer_filter(opp_query, proj_query, customer_id)
                if related_to_me:
                    opp_query, proj_query = _apply_related_to_me_filter(opp_query, proj_query, user.id)

                opportunities_count = opp_query.count()
                projects_count = proj_query.count()
                
                opportunities_profit = 0
                projects_profit = 0
                
                if mode == "value":
                    # Calculate values from proposals, applying division percentages or division_id
                    for p in opp_query.all():
                        proposal = db.query(Proposal).filter(Proposal.project_id == p.id).order_by(Proposal.created_at.desc()).first()
                        if proposal and proposal.data:
                            try:
                                final_total, division_value = calculate_proposal_values_for_division(
                                    proposal.data, 
                                    division_id=str(selected_division.id)
                                )
                                
                                # Get division percentage for this division
                                percentages = getattr(p, 'project_division_percentages', None)
                                if percentages and isinstance(percentages, dict):
                                    # If percentages exist, use them (compatibility)
                                    div_percentage = percentages.get(str(selected_division.id), 0) or percentages.get(selected_division.id, 0) or 0
                                    if div_percentage > 0:
                                        opportunities_value += final_total * (div_percentage / 100.0)
                                        # Proposals don't have separate profit, so profit remains 0
                                else:
                                    # If no percentages, use division-specific value from proposal items
                                    opportunities_value += division_value
                            except Exception:
                                # Fallback to cost_estimated if calculation fails
                                opportunities_value += (getattr(p, 'cost_estimated', 0) or 0)
                        else:
                            # Fallback to cost_estimated if no proposal
                            opportunities_value += (getattr(p, 'cost_estimated', 0) or 0)
                    
                    for p in proj_query.all():
                        proposal = db.query(Proposal).filter(Proposal.project_id == p.id).order_by(Proposal.created_at.desc()).first()
                        if proposal and proposal.data:
                            try:
                                final_total, division_value = calculate_proposal_values_for_division(
                                    proposal.data, 
                                    division_id=str(selected_division.id)
                                )
                                
                                # Get division percentage for this division
                                percentages = getattr(p, 'project_division_percentages', None)
                                if percentages and isinstance(percentages, dict):
                                    # If percentages exist, use them (compatibility)
                                    div_percentage = percentages.get(str(selected_division.id), 0) or percentages.get(selected_division.id, 0) or 0
                                    if div_percentage > 0:
                                        projects_value += final_total * (div_percentage / 100.0)
                                        # Proposals don't have separate profit, so profit remains 0
                                else:
                                    # If no percentages, use division-specific value from proposal items
                                    projects_value += division_value
                            except Exception:
                                # Fallback to cost_actual if calculation fails
                                projects_value += (getattr(p, 'cost_actual', 0) or 0)
                        else:
                            # Fallback to cost_actual if no proposal
                            projects_value += (getattr(p, 'cost_actual', 0) or 0)
                else:
                    # Quantity mode: just count
                    for p in opp_query.all():
                        opportunities_value += (getattr(p, 'cost_estimated', 0) or 0)
                    for p in proj_query.all():
                        projects_value += (getattr(p, 'cost_actual', 0) or 0)
                
                stats.append({
                    "id": str(selected_division.id),
                    "label": selected_division.label,
                    "value": selected_division.value,
                    "opportunities_count": opportunities_count,
                    "projects_count": projects_count,
                    "opportunities_value": opportunities_value,
                    "projects_value": projects_value,
                    "opportunities_profit": opportunities_profit if mode == "value" else None,
                    "projects_profit": projects_profit if mode == "value" else None,
                    "subdivisions": []
                })
                
                return _divisions_stats_payload(
                    db,
                    user,
                    bl_clause,
                    stats,
                    customer_id,
                    date_from,
                    date_to,
                    bool(related_to_me),
                    conditions,
                )
            
            # For each subdivision, calculate stats
            for subdiv in subdivisions:
                subdiv_id_str = str(subdiv.id)
                
                # Count opportunities and projects for this subdivision
                conditions = [
                    cast(Project.project_division_ids, String).like(f'%{subdiv_id_str}%'),
                    # Legacy support
                    Project.division_id == subdiv.id,
                    cast(Project.division_ids, String).like(f'%{subdiv_id_str}%')
                ]
                
                opportunities_count = 0
                projects_count = 0
                opportunities_value = 0
                projects_value = 0
                opportunities_profit = 0
                projects_profit = 0
                
                opp_query = db.query(Project).filter(
                    Project.is_bidding == True,
                    Project.deleted_at.is_(None),
                    or_(*conditions)
                ).filter(bl_clause)
                proj_query = db.query(Project).filter(
                    Project.is_bidding == False,
                    Project.deleted_at.is_(None),
                    or_(*conditions)
                ).filter(bl_clause)
                
                # Apply date filtering
                effective_start_dt = func.coalesce(Project.date_start, Project.created_at)
                if date_from:
                    try:
                        start_d = datetime.strptime(date_from, "%Y-%m-%d").date()
                        opp_query = opp_query.filter(cast(effective_start_dt, Date) >= start_d)
                        proj_query = proj_query.filter(cast(effective_start_dt, Date) >= start_d)
                    except Exception:
                        pass
                
                if date_to:
                    try:
                        end_d = datetime.strptime(date_to, "%Y-%m-%d").date()
                        opp_query = opp_query.filter(cast(effective_start_dt, Date) <= end_d)
                        proj_query = proj_query.filter(cast(effective_start_dt, Date) <= end_d)
                    except Exception:
                        pass
                
                opp_query, proj_query = _apply_customer_filter(opp_query, proj_query, customer_id)
                if related_to_me:
                    opp_query, proj_query = _apply_related_to_me_filter(opp_query, proj_query, user.id)

                opportunities_count = opp_query.count()
                projects_count = proj_query.count()
                
                if mode == "value":
                    # Calculate values from proposals, applying division percentages or division_id
                    for p in opp_query.all():
                        proposal = db.query(Proposal).filter(Proposal.project_id == p.id).order_by(Proposal.created_at.desc()).first()
                        if proposal and proposal.data:
                            try:
                                final_total, division_value = calculate_proposal_values_for_division(
                                    proposal.data, 
                                    division_id=str(subdiv.id)
                                )
                                
                                # Get division percentage for this subdivision
                                percentages = getattr(p, 'project_division_percentages', None)
                                if percentages and isinstance(percentages, dict):
                                    # If percentages exist, use them (compatibility)
                                    subdiv_percentage = percentages.get(str(subdiv.id), 0) or percentages.get(subdiv.id, 0) or 0
                                    if subdiv_percentage > 0:
                                        opportunities_value += final_total * (subdiv_percentage / 100.0)
                                        # Proposals don't have separate profit, so profit remains 0
                                else:
                                    # If no percentages, use division-specific value from proposal items
                                    opportunities_value += division_value
                            except Exception:
                                # Fallback to cost_estimated if calculation fails
                                opportunities_value += (getattr(p, 'cost_estimated', 0) or 0)
                        else:
                            # Fallback to cost_estimated if no proposal
                            opportunities_value += (getattr(p, 'cost_estimated', 0) or 0)
                    
                    for p in proj_query.all():
                        proposal = db.query(Proposal).filter(Proposal.project_id == p.id).order_by(Proposal.created_at.desc()).first()
                        if proposal and proposal.data:
                            try:
                                final_total, division_value = calculate_proposal_values_for_division(
                                    proposal.data, 
                                    division_id=str(subdiv.id)
                                )
                                
                                # Get division percentage for this subdivision
                                percentages = getattr(p, 'project_division_percentages', None)
                                if percentages and isinstance(percentages, dict):
                                    # If percentages exist, use them (compatibility)
                                    subdiv_percentage = percentages.get(str(subdiv.id), 0) or percentages.get(subdiv.id, 0) or 0
                                    if subdiv_percentage > 0:
                                        projects_value += final_total * (subdiv_percentage / 100.0)
                                        # Proposals don't have separate profit, so profit remains 0
                                else:
                                    # If no percentages, use division-specific value from proposal items
                                    projects_value += division_value
                            except Exception:
                                # Fallback to cost_actual if calculation fails
                                projects_value += (getattr(p, 'cost_actual', 0) or 0)
                        else:
                            # Fallback to cost_actual if no proposal
                            projects_value += (getattr(p, 'cost_actual', 0) or 0)
                else:
                    # Quantity mode: just count (values are still used for display but calculated differently)
                    for p in opp_query.all():
                        opportunities_value += (getattr(p, 'cost_estimated', 0) or 0)
                    for p in proj_query.all():
                        projects_value += (getattr(p, 'cost_actual', 0) or 0)
                
                stats.append({
                    "id": str(subdiv.id),
                    "label": subdiv.label,
                    "value": subdiv.value,
                    "opportunities_count": opportunities_count,
                    "projects_count": projects_count,
                    "opportunities_value": opportunities_value,
                    "projects_value": projects_value,
                    "opportunities_profit": opportunities_profit if mode == "value" else None,
                    "projects_profit": projects_profit if mode == "value" else None,
                    "subdivisions": []  # Subdivisions of subdivisions are not shown
                })

            parent_conditions = []
            for subdiv in subdivisions:
                subdiv_id_str = str(subdiv.id)
                parent_conditions.extend(
                    [
                        cast(Project.project_division_ids, String).like(f"%{subdiv_id_str}%"),
                        Project.division_id == subdiv.id,
                        cast(Project.division_ids, String).like(f"%{subdiv_id_str}%"),
                    ]
                )
            # Include the parent division id itself (projects tagged only at parent level).
            parent_id_str = str(selected_division.id)
            parent_conditions.extend(
                [
                    cast(Project.project_division_ids, String).like(f"%{parent_id_str}%"),
                    Project.division_id == selected_division.id,
                    cast(Project.division_ids, String).like(f"%{parent_id_str}%"),
                ]
            )
            return _divisions_stats_payload(
                db,
                user,
                bl_clause,
                stats,
                customer_id,
                date_from,
                date_to,
                bool(related_to_me),
                parent_conditions,
            )
        except ValueError:
            return _empty_divisions_stats_payload()
    
    # Original behavior: Get all main divisions (no parent)
    main_divisions = db.query(SettingItem).filter(
        SettingItem.list_id == divisions_list.id,
        SettingItem.parent_id == None
    ).order_by(SettingItem.sort_index.asc()).all()
    
    for div in main_divisions:
        div_id_str = str(div.id)
        
        # Get all subdivision IDs for this division (including the division itself)
        subdivision_items = db.query(SettingItem).filter(
            SettingItem.list_id == divisions_list.id,
            or_(
                SettingItem.id == div.id,
                SettingItem.parent_id == div.id
            )
        ).all()
        division_ids_list = [str(item.id) for item in subdivision_items]
        
        # Count opportunities and projects for this division
        conditions = []
        for div_id in division_ids_list:
            conditions.append(cast(Project.project_division_ids, String).like(f'%{div_id}%'))
        
        opportunities_count = 0
        projects_count = 0
        opportunities_value = 0
        projects_value = 0
        
        if conditions:
            opp_query = db.query(Project).filter(
                Project.is_bidding == True,
                Project.deleted_at.is_(None),
                or_(*conditions)
            ).filter(bl_clause)
            proj_query = db.query(Project).filter(
                Project.is_bidding == False,
                Project.deleted_at.is_(None),
                or_(*conditions)
            ).filter(bl_clause)
            
            # Apply date filtering
            effective_start_dt = func.coalesce(Project.date_start, Project.created_at)
            if date_from:
                try:
                    start_d = datetime.strptime(date_from, "%Y-%m-%d").date()
                    opp_query = opp_query.filter(cast(effective_start_dt, Date) >= start_d)
                    proj_query = proj_query.filter(cast(effective_start_dt, Date) >= start_d)
                except Exception:
                    pass
            
            if date_to:
                try:
                    end_d = datetime.strptime(date_to, "%Y-%m-%d").date()
                    opp_query = opp_query.filter(cast(effective_start_dt, Date) <= end_d)
                    proj_query = proj_query.filter(cast(effective_start_dt, Date) <= end_d)
                except Exception:
                    pass
            
            opp_query, proj_query = _apply_customer_filter(opp_query, proj_query, customer_id)
            if related_to_me:
                opp_query, proj_query = _apply_related_to_me_filter(opp_query, proj_query, user.id)

            opportunities_count = opp_query.count()
            projects_count = proj_query.count()
            
            opportunities_profit = 0
            projects_profit = 0
            
            if mode == "value":
                # Calculate values from proposals, applying division percentages or division_id
                for p in opp_query.all():
                    proposal = db.query(Proposal).filter(Proposal.project_id == p.id).order_by(Proposal.created_at.desc()).first()
                    if proposal and proposal.data:
                        try:
                            # Get division percentage for this division
                            percentages = getattr(p, 'project_division_percentages', None)
                            if percentages and isinstance(percentages, dict):
                                # If percentages exist, use them (compatibility)
                                # Sum percentages for this division INCLUDING its subdivisions
                                div_percentage_total = 0.0
                                for div_item_id in division_ids_list:
                                    try:
                                        div_item_uuid = uuid.UUID(div_item_id)
                                    except Exception:
                                        div_item_uuid = None
                                    pct = 0
                                    if div_item_id in percentages:
                                        pct = percentages.get(div_item_id) or 0
                                    elif div_item_uuid is not None and div_item_uuid in percentages:
                                        pct = percentages.get(div_item_uuid) or 0
                                    elif div_item_uuid is not None and str(div_item_uuid) in percentages:
                                        pct = percentages.get(str(div_item_uuid)) or 0
                                    try:
                                        div_percentage_total += float(pct or 0)
                                    except Exception:
                                        pass
                                
                                if div_percentage_total > 0:
                                    final_total, _ = calculate_proposal_values_for_division(proposal.data, division_id=None)
                                    opportunities_value += final_total * (div_percentage_total / 100.0)
                                    # Proposals don't have separate profit, so profit remains 0
                            else:
                                # If no percentages, sum division-specific values from proposal items
                                division_sum = 0.0
                                for div_item_id in division_ids_list:
                                    _, div_value = calculate_proposal_values_for_division(proposal.data, division_id=div_item_id)
                                    division_sum += div_value
                                opportunities_value += division_sum
                        except Exception:
                            # Fallback to cost_estimated if calculation fails
                            opportunities_value += (getattr(p, 'cost_estimated', 0) or 0)
                    else:
                        # Fallback to cost_estimated if no proposal
                        opportunities_value += (getattr(p, 'cost_estimated', 0) or 0)
                
                for p in proj_query.all():
                    proposal = db.query(Proposal).filter(Proposal.project_id == p.id).order_by(Proposal.created_at.desc()).first()
                    if proposal and proposal.data:
                        try:
                            # Get division percentage for this division
                            percentages = getattr(p, 'project_division_percentages', None)
                            if percentages and isinstance(percentages, dict):
                                # If percentages exist, use them (compatibility)
                                # Sum percentages for this division INCLUDING its subdivisions
                                div_percentage_total = 0.0
                                for div_item_id in division_ids_list:
                                    try:
                                        div_item_uuid = uuid.UUID(div_item_id)
                                    except Exception:
                                        div_item_uuid = None
                                    pct = 0
                                    if div_item_id in percentages:
                                        pct = percentages.get(div_item_id) or 0
                                    elif div_item_uuid is not None and div_item_uuid in percentages:
                                        pct = percentages.get(div_item_uuid) or 0
                                    elif div_item_uuid is not None and str(div_item_uuid) in percentages:
                                        pct = percentages.get(str(div_item_uuid)) or 0
                                    try:
                                        div_percentage_total += float(pct or 0)
                                    except Exception:
                                        pass
                                
                                if div_percentage_total > 0:
                                    final_total, _ = calculate_proposal_values_for_division(proposal.data, division_id=None)
                                    projects_value += final_total * (div_percentage_total / 100.0)
                                    # Proposals don't have separate profit, so profit remains 0
                            else:
                                # If no percentages, sum division-specific values from proposal items
                                division_sum = 0.0
                                for div_item_id in division_ids_list:
                                    _, div_value = calculate_proposal_values_for_division(proposal.data, division_id=div_item_id)
                                    division_sum += div_value
                                projects_value += division_sum
                        except Exception:
                            # Fallback to cost_actual if calculation fails
                            projects_value += (getattr(p, 'cost_actual', 0) or 0)
                    else:
                        # Fallback to cost_actual if no proposal
                        projects_value += (getattr(p, 'cost_actual', 0) or 0)
            else:
                # Quantity mode: just count
                for p in opp_query.all():
                    opportunities_value += (getattr(p, 'cost_estimated', 0) or 0)
                for p in proj_query.all():
                    projects_value += (getattr(p, 'cost_actual', 0) or 0)
        
        # Get subdivisions
        subdivisions = db.query(SettingItem).filter(
            SettingItem.list_id == divisions_list.id,
            SettingItem.parent_id == div.id
        ).order_by(SettingItem.sort_index.asc()).all()
        
        stats.append({
            "id": str(div.id),
            "label": div.label,
            "value": div.value,
            "opportunities_count": opportunities_count,
            "projects_count": projects_count,
            "opportunities_value": opportunities_value,
            "projects_value": projects_value,
            "opportunities_profit": opportunities_profit if mode == "value" else None,
            "projects_profit": projects_profit if mode == "value" else None,
            "subdivisions": [{
                "id": str(sub.id),
                "label": sub.label,
                "value": sub.value,
            } for sub in subdivisions]
        })
    
    return _divisions_stats_payload(
        db,
        user,
        bl_clause,
        stats,
        customer_id,
        date_from,
        date_to,
        bool(related_to_me),
        None,
    )


@router.get("/business/bid-types")
def get_bid_types():
    """Get the structure of bid types with subcategories (deprecated - use /settings/project-divisions instead)"""
    return {
        "Roofing": {
            "SBS": [],
            "Shingles": [],
            "Single Ply": [],
            "Standing Seam Metal": [],
            "Hot Asphalt": [],
            "Cedar": [],
        },
        "Concrete Restoration & Waterproofing": {
            "SBS": [],
            "Liquid Membranes": [],
            "Concrete Surface Prep/Repair": [],
            "Expansion Joints": [],
            "Traffic Membranes": [],
        },
        "Cladding & Exterior Finishes": {
            "Steel Cladding": [],
            "ACM Panels": [],
            "Fibre Cement": [],
            "Phenolic": [],
            "Custom": [],
        },
        "Repairs & Maintenance": {},
        "Additional Services": {
            "Mechanical": [],
            "Electrical": [],
            "Carpentry": [],
            "Welding & Custom Fabrication": [],
            "Structural Upgrading": [],
            "Solar PV": [],
            "Green Roofing": [],
        },
    }

