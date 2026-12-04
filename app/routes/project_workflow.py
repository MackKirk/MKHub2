"""Project execution workflow API: state, history, foreman/billing actions, admin override."""
from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..auth.security import _has_permission, _user_is_admin, get_current_user
from ..db import get_db
from ..models.models import FormTemplate, Project, ProjectStatusHistory, SettingItem, User
from ..services import project_workflow as wf
from ..services.form_engine import (
    COMPLETION_REPORT_CATEGORY,
    fieldwork_template_allows_business_line,
    normalized_template_category,
)
from ..services.work_phases import normalize_project_phases

router = APIRouter(tags=["project-workflow"])

BILLING_PERMISSION = "projects:billing"


class TransitionBody(BaseModel):
    workflow_key: Optional[str] = None
    status_id: Optional[str] = None
    reason: Optional[str] = None


class CompleteWorkBody(BaseModel):
    form_template_id: Optional[str] = None
    ignore_phases: bool = False


class BillingActionBody(BaseModel):
    reason: Optional[str] = None


def _load_project(db: Session, project_id: str) -> Project:
    try:
        pid = uuid.UUID(str(project_id))
    except Exception:
        raise HTTPException(status_code=404, detail="Project not found")
    project = db.query(Project).filter(Project.id == pid, Project.deleted_at.is_(None)).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


def _assert_visible(user: User, project: Project) -> None:
    from .projects import _assert_project_line_read

    _assert_project_line_read(user, project)


def _require_execution_project(project: Project) -> None:
    if getattr(project, "is_bidding", False):
        raise HTTPException(status_code=409, detail="Workflow applies to projects, not opportunities")


def _can_bill(user: User) -> bool:
    return _user_is_admin(user) or _has_permission(user, BILLING_PERMISSION)


def _history_dict(db: Session, row: ProjectStatusHistory) -> dict:
    actor = db.query(User).filter(User.id == row.actor_user_id).first() if row.actor_user_id else None
    return {
        "id": str(row.id),
        "from_status_label": row.from_status_label,
        "from_workflow_key": row.from_workflow_key,
        "to_status_label": row.to_status_label,
        "to_workflow_key": row.to_workflow_key,
        "source": row.source,
        "reason": row.reason,
        "actor_user_id": str(row.actor_user_id) if row.actor_user_id else None,
        "actor_name": getattr(actor, "username", None) if actor else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _statuses_payload(db: Session) -> List[dict]:
    out: Dict[str, dict] = {}
    for item in wf._status_items(db):
        key = wf._item_key(item)
        if key in wf.WORKFLOW_ORDER and key not in out:
            out[key] = {
                "key": key,
                "status_id": str(item.id),
                "label": item.label,
                "color": item.value,
            }
    return [out[k] for k in wf.WORKFLOW_ORDER if k in out]


def _state(db: Session, project: Project, user: User, *, history_limit: int = 50) -> dict:
    key = wf.current_workflow_key(db, project)
    is_admin = _user_is_admin(user)
    foreman = wf.user_is_project_foreman(db, user, project)
    ref = wf.foreman_reference_shift(db, project)
    phases = normalize_project_phases(getattr(project, "work_phases", None))
    done = sum(1 for p in phases if p.get("done"))
    completion = wf.latest_completion_record(db, project.id)
    history = (
        db.query(ProjectStatusHistory)
        .filter(ProjectStatusHistory.project_id == project.id)
        .order_by(ProjectStatusHistory.created_at.desc())
        .limit(history_limit)
        .all()
    )
    return {
        "project_id": str(project.id),
        "status_id": str(project.status_id) if project.status_id else None,
        "status_label": project.status_label,
        "workflow_key": key,
        "statuses": _statuses_payload(db),
        "foreman": {
            "worker_id": str(ref.worker_id) if ref else None,
            "shift_id": str(ref.id) if ref else None,
            "shift_date": ref.date.isoformat() if ref else None,
            "ack_status": ref.ack_status if ref else None,
            "is_current_user": foreman,
        },
        "phases": {"total": len(phases), "done": done},
        "completion_report": (
            {"id": str(completion.id), "status": completion.status} if completion else None
        ),
        "actions": {
            "start_work": key == wf.CONFIRMED and (is_admin or foreman),
            "complete_work": key == wf.IN_PROGRESS and (is_admin or foreman),
            "mark_invoiced": key == wf.READY_TO_BILL and _can_bill(user),
            "close": key == wf.WAITING_PAYMENT and _can_bill(user),
            "force_transition": is_admin,
        },
        "history": [_history_dict(db, h) for h in history],
    }


@router.get("/projects/{project_id}/workflow")
def get_project_workflow(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = _load_project(db, project_id)
    _assert_visible(user, project)
    return _state(db, project, user)


@router.post("/projects/{project_id}/workflow/transition")
def force_project_transition(
    project_id: str,
    body: TransitionBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Admin override: move to any project status, forward or back."""
    if not _user_is_admin(user):
        raise HTTPException(status_code=403, detail="Only admins can force a status change")
    project = _load_project(db, project_id)
    _require_execution_project(project)

    item: Optional[SettingItem] = None
    if body.workflow_key:
        wf.ensure_workflow_statuses(db)
        item = wf.status_item_for_key(db, body.workflow_key.strip().lower())
    elif body.status_id:
        lst = wf._status_list(db)
        if lst is not None:
            try:
                sid = uuid.UUID(str(body.status_id))
            except Exception:
                raise HTTPException(status_code=400, detail="Invalid status_id")
            item = (
                db.query(SettingItem)
                .filter(SettingItem.list_id == lst.id, SettingItem.id == sid)
                .first()
            )
            if item is not None:
                meta = item.meta if isinstance(item.meta, dict) else {}
                if meta.get("show_in_project") is False:
                    item = None
    else:
        raise HTTPException(status_code=400, detail="workflow_key or status_id is required")
    if item is None:
        raise HTTPException(status_code=404, detail="Status not found")

    from_key = wf.current_workflow_key(db, project)
    to_key = wf._item_key(item)
    if str(project.status_id or "") == str(item.id):
        return _state(db, project, user)

    from_id, from_label = project.status_id, project.status_label
    wf._apply_status_item(project, item)
    wf._history_row(
        db,
        project,
        from_id=from_id,
        from_label=from_label,
        to_item_id=item.id,
        to_label=item.label,
        source="manual",
        actor_id=user.id,
        reason=body.reason,
        context={"forced": True},
    )
    db.commit()
    db.refresh(project)

    if to_key == wf.IN_PROGRESS and from_key in wf.REOPENABLE_FROM_KEYS:
        try:
            wf.reopen_completion_report(db, project, user, body.reason)
        except Exception:
            db.rollback()
    return _state(db, project, user)


@router.post("/projects/{project_id}/workflow/start")
def start_work(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Foreman starts a confirmed project immediately, including before the planned shift."""
    project = _load_project(db, project_id)
    _assert_visible(user, project)
    _require_execution_project(project)
    if not (_user_is_admin(user) or wf.user_is_project_foreman(db, user, project)):
        raise HTTPException(status_code=403, detail="Only the project foreman can start the work")
    if not wf.start_project_work(db, project, actor_id=user.id):
        raise HTTPException(
            status_code=409,
            detail=f"Project must be Confirmed to start the work (currently {project.status_label or 'unknown'})",
        )
    db.commit()
    return _state(db, project, user)


@router.post("/projects/{project_id}/workflow/complete-work")
def complete_work(
    project_id: str,
    body: CompleteWorkBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Foreman closes out the job: validates phases, then opens the completion report.

    The project moves to Completion Review when that report is submitted.
    """
    from . import fieldwork as fw

    project = _load_project(db, project_id)
    _assert_visible(user, project)
    _require_execution_project(project)
    is_admin = _user_is_admin(user)
    if not (is_admin or wf.user_is_project_foreman(db, user, project)):
        raise HTTPException(status_code=403, detail="Only the project foreman can complete the work")

    key = wf.current_workflow_key(db, project)
    if key != wf.IN_PROGRESS:
        raise HTTPException(
            status_code=409,
            detail=f"Project must be In Progress to complete the work (currently {project.status_label or 'unknown'})",
        )

    phases = normalize_project_phases(getattr(project, "work_phases", None))
    pending = [p for p in phases if not p.get("done")]
    if pending and not (body.ignore_phases and is_admin):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "phases_incomplete",
                "message": "Complete all work phases before closing out the project",
                "pending": [p.get("label") for p in pending],
            },
        )

    existing = wf.latest_completion_record(db, project.id)
    if existing is not None:
        if existing.status in fw.EDITABLE_STATUSES:
            record = fw._record_to_dict(db, existing, include_photos=True, include_events=True)
        elif existing.status == fw.STATUS_SUBMITTED:
            raise HTTPException(status_code=409, detail="Completion report is already submitted for review")
        else:
            record = fw.create_fieldwork_revision(str(project.id), str(existing.id), db, user)
        return {"record": record, "workflow": _state(db, project, user, history_limit=0)}

    templates = _completion_templates(db, project)
    chosen: Optional[FormTemplate] = None
    if body.form_template_id:
        chosen = next((t for t in templates if str(t.id) == str(body.form_template_id)), None)
        if chosen is None:
            raise HTTPException(status_code=400, detail="Template is not a completion report for this project")
    elif len(templates) == 1:
        chosen = templates[0]
    elif not templates:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "no_completion_template",
                "message": (
                    "No completion report template is available for this project's business line. "
                    "In Fieldwork > Form templates, create an active template with the category "
                    "\"Completion Report\" and enable this project's business line in its Fieldwork settings."
                ),
            },
        )
    else:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "choose_completion_template",
                "message": "Choose which completion report template to use",
                "templates": [{"id": str(t.id), "name": t.name} for t in templates],
            },
        )

    record = fw.create_fieldwork_record(
        str(project.id),
        fw.FieldworkCreateBody(kind=COMPLETION_REPORT_CATEGORY, form_template_id=str(chosen.id), form_payload={}),
        db,
        user,
    )
    return {"record": record, "workflow": _state(db, project, user, history_limit=0)}


def _completion_templates(db: Session, project: Project) -> List[FormTemplate]:
    rows = db.query(FormTemplate).filter(FormTemplate.status == "active").all()
    out: List[FormTemplate] = []
    for tpl in rows:
        if normalized_template_category(tpl.category) != COMPLETION_REPORT_CATEGORY:
            continue
        definition = tpl.definition if isinstance(tpl.definition, dict) else {}
        if not fieldwork_template_allows_business_line(definition, getattr(project, "business_line", None)):
            continue
        out.append(tpl)
    return sorted(out, key=lambda t: (t.name or "").lower())


def _billing_transition(
    db: Session,
    project_id: str,
    user: User,
    *,
    expected: str,
    target: str,
    reason: str,
    body_reason: Optional[str],
) -> dict:
    project = _load_project(db, project_id)
    _assert_visible(user, project)
    _require_execution_project(project)
    if not _can_bill(user):
        raise HTTPException(status_code=403, detail="Billing permission required")
    key = wf.current_workflow_key(db, project)
    if key != expected:
        raise HTTPException(
            status_code=409,
            detail=f"Project must be {expected.replace('_', ' ').title()} (currently {project.status_label or 'unknown'})",
        )
    wf.transition_project(
        db,
        project,
        target,
        source="action",
        actor_id=user.id,
        reason=(body_reason or "").strip() or reason,
        expected_from=(expected,),
    )
    db.commit()
    db.refresh(project)
    return _state(db, project, user)


@router.post("/projects/{project_id}/workflow/mark-invoiced")
def mark_invoiced(
    project_id: str,
    body: BillingActionBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Billing issued or sent the invoice: Ready to Bill -> Waiting Payment."""
    return _billing_transition(
        db,
        project_id,
        user,
        expected=wf.READY_TO_BILL,
        target=wf.WAITING_PAYMENT,
        reason="Invoice issued",
        body_reason=body.reason,
    )


@router.post("/projects/{project_id}/workflow/close")
def close_project(
    project_id: str,
    body: BillingActionBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Payment received: Waiting Payment -> Finished."""
    return _billing_transition(
        db,
        project_id,
        user,
        expected=wf.WAITING_PAYMENT,
        target=wf.FINISHED,
        reason="Payment received",
        body_reason=body.reason,
    )
