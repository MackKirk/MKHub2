"""Project job progress checklist (not system Tasks)."""
from __future__ import annotations

import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from ..auth.security import get_current_user
from ..db import get_db
from ..models.models import Project, User
from ..services.work_phases import (
    append_phases_by_label,
    compute_progress_percent,
    normalize_project_phases,
    remove_phase,
    rename_phase,
    set_phase_done,
)

router = APIRouter(tags=["work-phases"])


def _load_project(db: Session, project_id: str) -> Project:
    try:
        pid = uuid.UUID(str(project_id))
    except Exception:
        raise HTTPException(status_code=404, detail="Project not found")
    p = db.query(Project).filter(Project.id == pid, Project.deleted_at.is_(None)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    return p


def _assert_project_write(user: User, project: Project) -> None:
    from ..routes.projects import _assert_project_line_write

    _assert_project_line_write(user, project)


def _assert_project_read(user: User, project: Project) -> None:
    from ..routes.projects import _assert_project_line_read

    _assert_project_line_read(user, project)


def _project_phases_payload(project: Project) -> dict:
    phases = normalize_project_phases(getattr(project, "work_phases", None))
    pct = compute_progress_percent(phases)
    return {
        "work_phases": phases,
        "progress": getattr(project, "progress", None),
        "progress_from_phases": pct,
    }


class AddManyPhasesBody(BaseModel):
    """Several phase labels at once (pasted list). Duplicates of existing phases are skipped."""

    labels: List[str] = Field(..., min_length=1, max_length=300)


class PhasePatchBody(BaseModel):
    done: Optional[bool] = None
    label: Optional[str] = Field(None, min_length=1, max_length=255)


@router.get("/projects/{project_id}/work-phases")
def get_project_work_phases(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = _load_project(db, project_id)
    _assert_project_read(user, project)
    return _project_phases_payload(project)


@router.post("/projects/{project_id}/work-phases/add-many")
def add_many_project_work_phases(
    project_id: str,
    body: AddManyPhasesBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Append several phases in the given order (used by "paste list")."""
    project = _load_project(db, project_id)
    _assert_project_write(user, project)
    labels = [str(x).strip() for x in body.labels if str(x).strip()]
    if not labels:
        raise HTTPException(status_code=400, detail="Provide at least one task")
    updated, added = append_phases_by_label(getattr(project, "work_phases", None), labels)
    if added:
        project.work_phases = updated
        project.progress = compute_progress_percent(updated)
        flag_modified(project, "work_phases")
        db.add(project)
        db.commit()
        db.refresh(project)
    payload = _project_phases_payload(project)
    payload["added"] = added
    return payload


@router.patch("/projects/{project_id}/work-phases/{phase_id}")
def patch_project_work_phase(
    project_id: str,
    phase_id: str,
    body: PhasePatchBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = _load_project(db, project_id)
    foreman_toggle = False
    if body.done is not None and body.label is None:
        from ..services.project_workflow import user_is_project_foreman

        foreman_toggle = user_is_project_foreman(db, user, project)
    if foreman_toggle:
        _assert_project_read(user, project)
    else:
        _assert_project_write(user, project)
    rows = normalize_project_phases(getattr(project, "work_phases", None))
    if not any(p["id"] == str(phase_id) for p in rows):
        raise HTTPException(status_code=404, detail="Phase not found")
    if body.done is None and body.label is None:
        raise HTTPException(status_code=400, detail="Provide done and/or label")
    updated = rows
    if body.done is not None:
        updated = set_phase_done(updated, phase_id, body.done)
    if body.label is not None:
        try:
            updated = rename_phase(updated, phase_id, body.label)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
    project.work_phases = updated
    project.progress = compute_progress_percent(updated)
    flag_modified(project, "work_phases")
    db.add(project)
    db.commit()
    db.refresh(project)
    return _project_phases_payload(project)


@router.delete("/projects/{project_id}/work-phases/{phase_id}")
def delete_project_work_phase(
    project_id: str,
    phase_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = _load_project(db, project_id)
    _assert_project_write(user, project)
    rows = normalize_project_phases(getattr(project, "work_phases", None))
    if not any(p["id"] == str(phase_id) for p in rows):
        raise HTTPException(status_code=404, detail="Phase not found")
    updated = remove_phase(rows, phase_id)
    project.work_phases = updated
    project.progress = compute_progress_percent(updated) if updated else project.progress
    flag_modified(project, "work_phases")
    db.add(project)
    db.commit()
    db.refresh(project)
    return _project_phases_payload(project)
