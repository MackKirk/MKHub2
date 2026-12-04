"""Permanently remove a project and the records a soft delete keeps."""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlalchemy import delete as sql_delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models.models import (
    Attendance,
    ClientFile,
    Estimate,
    EstimateItem,
    FileObject,
    Project,
    ProjectOrder,
    Proposal,
    UserDocument,
)


def _is_protected_project(project: Project) -> bool:
    code = str(getattr(project, "code", None) or "").strip().upper()
    name = str(getattr(project, "name", None) or "").strip().lower()
    return code == "SYSTEM_INTERNAL" or "system internal" in name or "internal system" in name


def purge_project_permanently(db: Session, project: Project) -> dict:
    """Hard-delete a project, its cascaded rows, and project file blobs.

    Rows that only SET NULL on project delete (attendance, documents, proposals,
    estimates) are removed explicitly so a test project does not leave history behind.
    """
    if _is_protected_project(project):
        raise HTTPException(status_code=400, detail="This project cannot be purged")

    pid = project.id
    info = {
        "name": getattr(project, "name", None),
        "code": getattr(project, "code", None),
        "client_id": str(project.client_id) if getattr(project, "client_id", None) else None,
        "is_bidding": bool(getattr(project, "is_bidding", False)),
    }
    file_ids = [
        row[0]
        for row in db.query(FileObject.id).filter(FileObject.project_id == pid).all()
    ]

    db.expunge_all()
    try:
        db.query(Project).filter(Project.related_leak_investigation_id == pid).update(
            {Project.related_leak_investigation_id: None},
            synchronize_session=False,
        )
        db.query(Project).filter(Project.source_production_project_id == pid).update(
            {Project.source_production_project_id: None},
            synchronize_session=False,
        )
        db.query(Attendance).filter(Attendance.project_id == pid).delete(synchronize_session=False)
        db.query(UserDocument).filter(UserDocument.project_id == pid).delete(synchronize_session=False)
        db.query(Proposal).filter(Proposal.project_id == pid).delete(synchronize_session=False)

        estimate_ids = [
            row[0] for row in db.query(Estimate.id).filter(Estimate.project_id == pid).all()
        ]
        if estimate_ids:
            db.query(ProjectOrder).filter(ProjectOrder.estimate_id.in_(estimate_ids)).update(
                {ProjectOrder.estimate_id: None},
                synchronize_session=False,
            )
            db.query(EstimateItem).filter(EstimateItem.estimate_id.in_(estimate_ids)).delete(
                synchronize_session=False
            )
            db.query(Estimate).filter(Estimate.id.in_(estimate_ids)).delete(synchronize_session=False)

        db.execute(sql_delete(Project).where(Project.id == pid))

        removed_files = 0
        if file_ids:
            db.query(ClientFile).filter(ClientFile.file_object_id.in_(file_ids)).delete(
                synchronize_session=False
            )
            from ..routes.projects import _try_remove_orphan_file_object

            for file_id in file_ids:
                fo_id = file_id if isinstance(file_id, uuid.UUID) else uuid.UUID(str(file_id))
                _try_remove_orphan_file_object(db, fo_id)
                db.flush()
            still_there = {
                row[0]
                for row in db.query(FileObject.id).filter(FileObject.id.in_(file_ids)).all()
            }
            removed_files = len(file_ids) - len(still_there)

        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        reason = str(getattr(exc, "orig", exc) or exc).split("\n", 1)[0].strip()
        detail = "Could not purge this project because some related records are still linked."
        if reason:
            detail = f"{detail} {reason}"
        raise HTTPException(status_code=409, detail=detail) from exc

    info["files_removed"] = removed_files
    return info
