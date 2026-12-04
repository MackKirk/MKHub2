"""Default Pictures subfolders for Repairs & Maintenance projects and opportunities."""
from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from ..models.models import ClientFile, FileObject, FormTemplate, Project, ProjectFolder
from .business_line import BUSINESS_LINE_REPAIRS_MAINTENANCE

if TYPE_CHECKING:
    from ..models.models import Project as ProjectModel

PICTURES_CATEGORY = "pictures"

RM_PICTURES_DEFAULT_FOLDERS: List[Tuple[str, int]] = [
    ("Invoice Photos", 0),
    ("Proposal Photos", 1),
]

# Folders no longer auto-created; remapped for fieldwork settings / cleanup.
RM_PICTURES_LEGACY_FOLDER_NAMES = frozenset(
    {
        "Unused Extra Invoicing Photos",
        "Unused Extra Proposal Photos",
        "Photos for Additional Recommendations",
    }
)

RM_PICTURES_LEGACY_FOLDER_REMAP = {
    "Unused Extra Invoicing Photos": "Invoice Photos",
    "Unused Extra Proposal Photos": "Proposal Photos",
    "Photos for Additional Recommendations": "Proposal Photos",
}


def remap_legacy_pictures_folder_name(name: Optional[str]) -> Optional[str]:
    """Map deprecated R&M Pictures folder labels to Invoice/Proposal Photos."""
    if not isinstance(name, str):
        return name
    stripped = name.strip()
    if not stripped:
        return name
    return RM_PICTURES_LEGACY_FOLDER_REMAP.get(stripped, stripped)


def ensure_rm_pictures_default_folders(db: Session, project: "ProjectModel") -> int:
    """
    Create default Pictures subfolders for R&M projects (idempotent).
    Returns the number of folders created.
    """
    if getattr(project, "business_line", None) != BUSINESS_LINE_REPAIRS_MAINTENANCE:
        return 0

    project_id = project.id
    created = 0

    for name, sort_index in RM_PICTURES_DEFAULT_FOLDERS:
        existing = (
            db.query(ProjectFolder)
            .filter(
                ProjectFolder.project_id == project_id,
                ProjectFolder.category == PICTURES_CATEGORY,
                ProjectFolder.name == name,
                ProjectFolder.parent_id.is_(None),
            )
            .first()
        )
        if existing:
            continue
        db.add(
            ProjectFolder(
                project_id=project_id,
                category=PICTURES_CATEGORY,
                parent_id=None,
                name=name,
                sort_index=sort_index,
            )
        )
        created += 1

    if created:
        db.commit()

    return created


def _folder_is_empty(db: Session, folder: ProjectFolder) -> bool:
    subfolders = (
        db.query(ProjectFolder)
        .filter(ProjectFolder.parent_id == folder.id)
        .count()
    )
    if subfolders > 0:
        return False
    file_count = (
        db.query(ClientFile)
        .join(FileObject, ClientFile.file_object_id == FileObject.id)
        .filter(
            ClientFile.folder_id == folder.id,
            FileObject.project_id == folder.project_id,
            ClientFile.deleted_at.is_(None),
        )
        .count()
    )
    return file_count == 0


def cleanup_rm_legacy_pictures_folders(db: Session, *, apply: bool = False) -> Dict[str, Any]:
    """
    Remap FormTemplate fieldwork default folders and delete empty legacy Pictures folders
    on R&M projects. When apply=False, only counts what would change.
    """
    summary: Dict[str, Any] = {
        "templates_remapped": 0,
        "templates_scanned": 0,
        "folders_deleted": 0,
        "folders_skipped_nonempty": 0,
        "folders_scanned": 0,
        "dry_run": not apply,
        "template_ids": [],
        "deleted_folder_ids": [],
        "skipped_folder_ids": [],
    }

    templates = db.query(FormTemplate).all()
    for tpl in templates:
        summary["templates_scanned"] += 1
        definition = tpl.definition if isinstance(tpl.definition, dict) else None
        if not definition:
            continue
        fw = definition.get("fieldwork_settings")
        if not isinstance(fw, dict):
            continue
        raw_folder = fw.get("default_pictures_folder")
        if not isinstance(raw_folder, str) or not raw_folder.strip():
            continue
        current = raw_folder.strip()
        if current not in RM_PICTURES_LEGACY_FOLDER_NAMES:
            continue
        new_name = remap_legacy_pictures_folder_name(current)
        if new_name == current:
            continue
        summary["templates_remapped"] += 1
        summary["template_ids"].append(str(tpl.id))
        if apply:
            new_def = deepcopy(definition)
            new_fw = dict(new_def.get("fieldwork_settings") or {})
            new_fw["default_pictures_folder"] = new_name
            new_def["fieldwork_settings"] = new_fw
            tpl.definition = new_def
            flag_modified(tpl, "definition")

    rm_project_ids = [
        row.id
        for row in db.query(Project.id)
        .filter(
            Project.business_line == BUSINESS_LINE_REPAIRS_MAINTENANCE,
            Project.deleted_at.is_(None),
        )
        .all()
    ]

    if rm_project_ids:
        legacy_folders = (
            db.query(ProjectFolder)
            .filter(
                ProjectFolder.project_id.in_(rm_project_ids),
                ProjectFolder.category == PICTURES_CATEGORY,
                ProjectFolder.parent_id.is_(None),
                ProjectFolder.name.in_(list(RM_PICTURES_LEGACY_FOLDER_NAMES)),
            )
            .all()
        )
        for folder in legacy_folders:
            summary["folders_scanned"] += 1
            if not _folder_is_empty(db, folder):
                summary["folders_skipped_nonempty"] += 1
                summary["skipped_folder_ids"].append(str(folder.id))
                continue
            summary["folders_deleted"] += 1
            summary["deleted_folder_ids"].append(str(folder.id))
            if apply:
                db.delete(folder)

    if apply and (
        summary["templates_remapped"] > 0 or summary["folders_deleted"] > 0
    ):
        db.commit()

    return summary
