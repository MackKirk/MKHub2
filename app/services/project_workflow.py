"""Project execution workflow.

Statuses live in the ``project_statuses`` setting list. Each workflow status carries a stable
``meta.workflow_key`` so code never depends on label text. Legacy labels (In Progress, Finished,
On Hold, Cancelled) are tagged in place by ``ensure_workflow_statuses``.

Automatic transitions only ever run from the status they expect, so a manual change by an
admin (for example to Ready to Bill) is never overwritten by shift activity.
"""
from __future__ import annotations

import threading
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

import pytz
import structlog
from sqlalchemy.orm import Session

from ..config import settings
from ..models.models import (
    EmployeeProfile,
    FieldworkRecord,
    FieldworkRecordEvent,
    Project,
    ProjectStatusHistory,
    ProjectWorkflowAlert,
    SettingItem,
    SettingList,
    Shift,
    User,
    UserNotificationPreference,
)
from .notifications import create_notification

logger = structlog.get_logger()

STATUS_LIST_NAME = "project_statuses"

AWAITING_CREW = "awaiting_crew"
CREW_ASSIGNED = "crew_assigned"
CREW_NOTIFIED = "crew_notified"
CONFIRMED = "confirmed"
IN_PROGRESS = "in_progress"
COMPLETION_REVIEW = "completion_review"
READY_TO_BILL = "ready_to_bill"
WAITING_PAYMENT = "waiting_payment"
FINISHED = "finished"
ON_HOLD = "on_hold"
CANCELLED = "cancelled"

PRE_START_KEYS = (AWAITING_CREW, CREW_ASSIGNED, CREW_NOTIFIED, CONFIRMED)
REOPENABLE_FROM_KEYS = (COMPLETION_REVIEW, READY_TO_BILL, WAITING_PAYMENT, FINISHED)

WORKFLOW_ORDER = (
    AWAITING_CREW,
    CREW_ASSIGNED,
    CREW_NOTIFIED,
    CONFIRMED,
    IN_PROGRESS,
    COMPLETION_REVIEW,
    READY_TO_BILL,
    WAITING_PAYMENT,
    FINISHED,
)

ACK_TO_KEY = {
    "pending": CREW_ASSIGNED,
    "viewed": CREW_NOTIFIED,
    "accepted": CONFIRMED,
}

# create=True: inserted when missing. Otherwise only an existing row is tagged with the key.
WORKFLOW_STATUS_DEFS: List[Dict[str, Any]] = [
    {"key": AWAITING_CREW, "label": "Awaiting Crew", "color": "#fef3c7", "create": True},
    {"key": CREW_ASSIGNED, "label": "Crew Assigned", "color": "#e0f2fe", "create": True},
    {"key": CREW_NOTIFIED, "label": "Crew Notified", "color": "#e0e7ff", "create": True},
    {"key": CONFIRMED, "label": "Confirmed", "color": "#ccfbf1", "create": True},
    {
        "key": IN_PROGRESS,
        "label": "In Progress",
        "color": "#dbeafe",
        "create": True,
        "legacy": ("in progress", "on progress"),
        "meta": {"sets_start_date": True},
    },
    {"key": COMPLETION_REVIEW, "label": "Completion Review", "color": "#fce7f3", "create": True},
    {"key": READY_TO_BILL, "label": "Ready to Bill", "color": "#ede9fe", "create": True},
    {"key": WAITING_PAYMENT, "label": "Waiting Payment", "color": "#ffedd5", "create": True},
    {
        "key": FINISHED,
        "label": "Finished",
        "color": "#d1fae5",
        "create": True,
        "legacy": ("finished",),
        "meta": {"sets_end_date": True},
    },
    {"key": ON_HOLD, "label": "On Hold", "legacy": ("on hold",), "create": False},
    {"key": CANCELLED, "label": "Cancelled", "legacy": ("cancelled", "canceled"), "create": False},
]

_DEFS_BY_KEY = {d["key"]: d for d in WORKFLOW_STATUS_DEFS}


def _norm(text: Optional[str]) -> str:
    return (text or "").strip().lower()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _status_list(db: Session, *, create: bool = False) -> Optional[SettingList]:
    row = db.query(SettingList).filter(SettingList.name == STATUS_LIST_NAME).first()
    if row is None and create:
        row = SettingList(name=STATUS_LIST_NAME)
        db.add(row)
        db.flush()
    return row


def _status_items(db: Session) -> List[SettingItem]:
    lst = _status_list(db)
    if lst is None:
        return []
    return db.query(SettingItem).filter(SettingItem.list_id == lst.id).all()


def _item_key(item: SettingItem) -> Optional[str]:
    meta = item.meta if isinstance(item.meta, dict) else {}
    key = meta.get("workflow_key")
    if isinstance(key, str) and key in _DEFS_BY_KEY:
        return key
    label = _norm(item.label)
    for definition in WORKFLOW_STATUS_DEFS:
        if label == _norm(definition["label"]) or label in definition.get("legacy", ()):
            return definition["key"]
    return None


def ensure_workflow_statuses(db: Session) -> Dict[str, SettingItem]:
    """Idempotently create missing workflow statuses and tag legacy ones. Caller commits."""
    lst = _status_list(db, create=True)
    items = db.query(SettingItem).filter(SettingItem.list_id == lst.id).all()
    next_sort = max([int(i.sort_index or 0) for i in items] + [0]) + 1
    resolved: Dict[str, SettingItem] = {}

    for definition in WORKFLOW_STATUS_DEFS:
        key = definition["key"]
        match: Optional[SettingItem] = None
        for item in items:
            meta = item.meta if isinstance(item.meta, dict) else {}
            if meta.get("workflow_key") == key:
                match = item
                break
        if match is None:
            names = {_norm(definition["label"]), *definition.get("legacy", ())}
            for item in items:
                if _norm(item.label) in names:
                    match = item
                    break

        if match is not None:
            meta = dict(match.meta or {})
            changed = meta.get("workflow_key") != key
            meta["workflow_key"] = key
            for meta_key, meta_value in (definition.get("meta") or {}).items():
                if meta_key not in meta:
                    meta[meta_key] = meta_value
                    changed = True
            if changed:
                match.meta = meta
            resolved[key] = match
            continue

        if not definition.get("create"):
            continue

        meta = {
            "show_in_project": True,
            "show_in_opportunity": False,
            "allow_edit_proposal": False,
            "workflow_key": key,
            **(definition.get("meta") or {}),
        }
        item = SettingItem(
            list_id=lst.id,
            label=definition["label"],
            value=definition.get("color"),
            sort_index=next_sort,
            meta=meta,
        )
        next_sort += 1
        db.add(item)
        db.flush()
        items.append(item)
        resolved[key] = item

    return resolved


def status_item_for_key(db: Session, key: str) -> Optional[SettingItem]:
    for item in _status_items(db):
        meta = item.meta if isinstance(item.meta, dict) else {}
        if meta.get("workflow_key") == key:
            return item
    definition = _DEFS_BY_KEY.get(key)
    if definition is None:
        return None
    names = {_norm(definition["label"]), *definition.get("legacy", ())}
    for item in _status_items(db):
        if _norm(item.label) in names:
            return item
    return None


def workflow_key_for_values(
    db: Session, status_id: Optional[uuid.UUID], status_label: Optional[str]
) -> Optional[str]:
    items = _status_items(db)
    if status_id is not None:
        for item in items:
            if str(item.id) == str(status_id):
                return _item_key(item)
    label = _norm(status_label)
    if label:
        for item in items:
            if _norm(item.label) == label:
                return _item_key(item)
    return None


def current_workflow_key(db: Session, project: Project) -> Optional[str]:
    return workflow_key_for_values(
        db, getattr(project, "status_id", None), getattr(project, "status_label", None)
    )


def _history_row(
    db: Session,
    project: Project,
    *,
    from_id: Optional[uuid.UUID],
    from_label: Optional[str],
    to_item_id: Optional[uuid.UUID],
    to_label: Optional[str],
    source: str,
    actor_id: Optional[uuid.UUID],
    reason: Optional[str],
    context: Optional[dict],
) -> None:
    db.add(
        ProjectStatusHistory(
            project_id=project.id,
            from_status_id=from_id,
            from_status_label=from_label,
            from_workflow_key=workflow_key_for_values(db, from_id, from_label),
            to_status_id=to_item_id,
            to_status_label=to_label,
            to_workflow_key=workflow_key_for_values(db, to_item_id, to_label),
            source=source,
            reason=(reason or "").strip() or None,
            actor_user_id=actor_id,
            context=context,
        )
    )


def _apply_status_item(project: Project, item: SettingItem) -> None:
    now = _utcnow()
    project.status_id = item.id
    project.status_label = item.label
    project.status_changed_at = now
    meta = item.meta if isinstance(item.meta, dict) else {}
    if meta.get("sets_start_date") and not getattr(project, "date_start", None):
        project.date_start = now
    if meta.get("sets_end_date") and not getattr(project, "date_end", None):
        project.date_end = now


def transition_project(
    db: Session,
    project: Project,
    to_key: str,
    *,
    source: str = "auto",
    actor_id: Optional[uuid.UUID] = None,
    reason: Optional[str] = None,
    context: Optional[dict] = None,
    expected_from: Optional[Iterable[Optional[str]]] = None,
) -> bool:
    """Move the project to ``to_key``. Returns False when nothing changed. Caller commits."""
    item = status_item_for_key(db, to_key)
    if item is None:
        ensure_workflow_statuses(db)
        item = status_item_for_key(db, to_key)
    if item is None:
        logger.warning("project_workflow_status_missing", key=to_key)
        return False

    from_key = current_workflow_key(db, project)
    if from_key == to_key and str(getattr(project, "status_id", "")) == str(item.id):
        return False
    if expected_from is not None and from_key not in set(expected_from):
        return False

    from_id = getattr(project, "status_id", None)
    from_label = getattr(project, "status_label", None)
    _apply_status_item(project, item)
    _history_row(
        db,
        project,
        from_id=from_id,
        from_label=from_label,
        to_item_id=item.id,
        to_label=item.label,
        source=source,
        actor_id=actor_id,
        reason=reason,
        context=context,
    )
    db.flush()
    return True


def log_manual_status_change(
    db: Session,
    project: Project,
    *,
    old_status_id: Optional[uuid.UUID],
    old_status_label: Optional[str],
    actor_id: Optional[uuid.UUID],
    reason: Optional[str] = None,
) -> Optional[str]:
    """Record a status edited outside the workflow (e.g. PATCH /projects). Caller commits.

    Returns the workflow key reopened from, when the change reopened a completed project.
    """
    new_id = getattr(project, "status_id", None)
    new_label = getattr(project, "status_label", None)
    if str(old_status_id or "") == str(new_id or "") and _norm(old_status_label) == _norm(new_label):
        return None
    _history_row(
        db,
        project,
        from_id=old_status_id,
        from_label=old_status_label,
        to_item_id=new_id,
        to_label=new_label,
        source="manual",
        actor_id=actor_id,
        reason=reason,
        context=None,
    )
    from_key = workflow_key_for_values(db, old_status_id, old_status_label)
    to_key = workflow_key_for_values(db, new_id, new_label)
    if to_key == IN_PROGRESS and from_key in REOPENABLE_FROM_KEYS:
        return from_key
    return None


def apply_conversion_status(db: Session, project: Project, *, actor_id: Optional[uuid.UUID]) -> None:
    """Approved opportunity becomes a project waiting for a crew. Caller commits."""
    ensure_workflow_statuses(db)
    transition_project(
        db,
        project,
        AWAITING_CREW,
        source="auto",
        actor_id=actor_id,
        reason="Project approved",
    )


def project_timezone(project: Project) -> pytz.BaseTzInfo:
    try:
        return pytz.timezone(getattr(project, "timezone", None) or settings.tz_default)
    except Exception:
        return pytz.timezone(settings.tz_default)


def shift_start_utc(shift: Shift, project: Project) -> datetime:
    tz = project_timezone(project)
    naive = datetime.combine(shift.date, shift.start_time)
    return tz.localize(naive).astimezone(pytz.utc)


def _active_shifts(db: Session, project_id: uuid.UUID) -> List[Shift]:
    return (
        db.query(Shift)
        .filter(
            Shift.project_id == project_id,
            Shift.status == "scheduled",
            Shift.cancelled_at.is_(None),
        )
        .all()
    )


def foreman_shifts(shifts: List[Shift]) -> List[Shift]:
    """Shifts held by the foreman: crew leads, solo workers, and one-person crews."""
    groups: Dict[Any, List[Shift]] = {}
    out: List[Shift] = []
    for shift in shifts:
        if shift.crew_group_id is None:
            out.append(shift)
        else:
            groups.setdefault(shift.crew_group_id, []).append(shift)
    for members in groups.values():
        leads = [m for m in members if m.crew_role == "lead"]
        if leads:
            out.extend(leads)
        elif len(members) == 1:
            out.append(members[0])
    return out


def foreman_reference_shift(db: Session, project: Project) -> Optional[Shift]:
    """Earliest non-declined foreman shift. Drives crew statuses and the start date."""
    shifts = [
        s for s in foreman_shifts(_active_shifts(db, project.id)) if (s.ack_status or "pending") != "declined"
    ]
    if not shifts:
        return None
    return min(shifts, key=lambda s: (s.date, s.start_time))


def user_is_project_foreman(db: Session, user: User, project: Project) -> bool:
    if getattr(project, "onsite_lead_id", None) and str(project.onsite_lead_id) == str(user.id):
        return True
    return any(str(s.worker_id) == str(user.id) for s in foreman_shifts(_active_shifts(db, project.id)))


def _notify(
    db: Session,
    user_ids: Iterable[Optional[Any]],
    *,
    project: Project,
    kind: str,
    title: str,
    message: str,
) -> None:
    seen: set[str] = set()
    for uid in user_ids:
        if not uid or str(uid) in seen:
            continue
        seen.add(str(uid))
        try:
            create_notification(
                db,
                str(uid),
                "push",
                f"project_workflow_{kind}",
                {
                    "title": title,
                    "message": message,
                    "type": "project_workflow",
                    "read": False,
                    "link": f"/projects/{project.id}",
                    "metadata": {"project_id": str(project.id), "kind": kind},
                },
                project.timezone or settings.tz_default,
            )
        except Exception as exc:
            logger.warning("project_workflow_notify_failed", kind=kind, error=str(exc))


def _admin_recipients(project: Project, *extra: Optional[Any]) -> List[Any]:
    return [getattr(project, "project_admin_id", None), *extra]


def sync_crew_status(db: Session, project: Project, *, actor_id: Optional[uuid.UUID] = None) -> Optional[str]:
    """Derive the pre-start crew status from the foreman's shift. Commits when it changes.

    Only acts while the project is in a pre-start status, so In Progress and later statuses
    (and statuses set by an admin) are untouched.
    """
    current = current_workflow_key(db, project)
    if current not in PRE_START_KEYS:
        return None

    ref = foreman_reference_shift(db, project)
    target = AWAITING_CREW if ref is None else ACK_TO_KEY.get(ref.ack_status or "pending", CREW_ASSIGNED)

    changed = False
    if ref is not None and not getattr(project, "onsite_lead_id", None):
        project.onsite_lead_id = ref.worker_id
        changed = True

    if target != current:
        moved = transition_project(
            db,
            project,
            target,
            source="auto",
            actor_id=actor_id,
            reason="Crew update",
            context={"shift_id": str(ref.id)} if ref is not None else None,
            expected_from=PRE_START_KEYS,
        )
        changed = changed or moved
        if moved and target == AWAITING_CREW and current != AWAITING_CREW:
            _notify(
                db,
                _admin_recipients(project),
                project=project,
                kind="needs_crew",
                title="Project needs a crew",
                message=f"{project.name} has no active foreman shift and is back to Awaiting Crew.",
            )

    if changed:
        db.commit()
        db.refresh(project)
    return target


FOREMAN_EMAIL_FRESH_WINDOW = timedelta(minutes=30)


def _as_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _worker_display_name(db: Session, user: User) -> str:
    profile = db.query(EmployeeProfile).filter(EmployeeProfile.user_id == user.id).first()
    if profile is not None:
        name = (getattr(profile, "preferred_name", None) or "").strip()
        if not name:
            name = " ".join(
                p for p in ((getattr(profile, "first_name", None) or "").strip(), (getattr(profile, "last_name", None) or "").strip()) if p
            )
        if name:
            return name
    return user.username or "there"


def _foreman_shift_email_content(project: Project, shift: Shift, name: str) -> tuple[str, str, str]:
    link = f"{settings.public_base_url.rstrip('/')}/projects/{project.id}"
    when = shift.date.strftime("%A, %B %d, %Y")
    hours = f"{shift.start_time.strftime('%I:%M %p').lstrip('0')} - {shift.end_time.strftime('%I:%M %p').lstrip('0')}"
    lines = [
        f"Hello {name},",
        "",
        f"You have been assigned as the foreman for {project.name}"
        + (f" ({project.code})" if getattr(project, "code", None) else "")
        + ".",
        "",
        f"Date: {when}",
        f"Time: {hours}",
    ]
    address = (getattr(project, "address", None) or "").strip()
    if address:
        lines.append(f"Address: {address}")
    notes = (getattr(shift, "notes", None) or "").strip()
    if notes:
        lines.append(f"Notes: {notes}")
    lines += [
        "",
        "Please open your schedule and confirm that you will attend.",
        link,
    ]
    text = "\n".join(lines)

    def esc(value: str) -> str:
        return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    rows = [("Date", when), ("Time", hours)]
    if address:
        rows.append(("Address", address))
    if notes:
        rows.append(("Notes", notes))
    table = "".join(
        f'<tr><td style="padding:4px 12px 4px 0;color:#6b7280;">{esc(k)}</td><td style="padding:4px 0;">{esc(v)}</td></tr>'
        for k, v in rows
    )
    html = (
        '<div style="font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,Arial,sans-serif;font-size:14px;color:#111827;">'
        f"<p>Hello {esc(name)},</p>"
        f"<p>You have been assigned as the <strong>foreman</strong> for <strong>{esc(project.name or '')}</strong>.</p>"
        f'<table style="border-collapse:collapse;">{table}</table>'
        "<p>Please open your schedule and confirm that you will attend.</p>"
        f'<p><a href="{esc(link)}" style="color:#7f1010;">Open the project</a></p>'
        "</div>"
    )
    return f"New shift: you are the foreman for {project.name}", text, html


def notify_foreman_new_shift(db: Session, project: Project, *, now: Optional[datetime] = None) -> int:
    """Email the foreman when a fresh shift makes them the project foreman.

    One email per project and foreman. Old shifts and backfills never trigger it. Commits the dedupe row.
    """
    from .email_sender import send_system_email

    now = now or _utcnow()
    tz = project_timezone(project)
    today = now.astimezone(tz).date()
    sent = 0
    for shift in foreman_shifts(_active_shifts(db, project.id)):
        if (shift.ack_status or "pending") != "pending":
            continue
        created = _as_utc(getattr(shift, "created_at", None))
        if created is None or now - created > FOREMAN_EMAIL_FRESH_WINDOW:
            continue
        if shift.date < today:
            continue
        dedupe = f"foreman_email:{project.id}:{shift.worker_id}"
        if db.query(ProjectWorkflowAlert).filter(ProjectWorkflowAlert.dedupe_key == dedupe).first():
            continue
        worker = db.query(User).filter(User.id == shift.worker_id).first()
        if worker is None or (worker.status and str(worker.status).lower() not in ("active", "")):
            continue
        pref = db.query(UserNotificationPreference).filter(UserNotificationPreference.user_id == worker.id).first()
        if pref is not None and not pref.email:
            continue
        address = (worker.email_corporate or worker.email_personal or "").strip()
        db.add(ProjectWorkflowAlert(project_id=project.id, dedupe_key=dedupe, kind="foreman_email"))
        db.commit()
        subject, text, html = _foreman_shift_email_content(project, shift, _worker_display_name(db, worker))
        threading.Thread(
            target=send_system_email,
            kwargs={
                "to_email": address,
                "subject": subject,
                "text_body": text,
                "html_body": html,
                "log_label": f"foreman shift email project={project.id}",
            },
            daemon=True,
        ).start()
        sent += 1
    return sent


def safe_sync_crew_status(db: Session, project_id: Any, *, actor_id: Optional[uuid.UUID] = None) -> None:
    """Hook for shift routes: never lets workflow bookkeeping break a shift mutation."""
    if not project_id:
        return
    try:
        project = db.query(Project).filter(Project.id == project_id).first()
        if project is None or getattr(project, "is_bidding", False):
            return
        sync_crew_status(db, project, actor_id=actor_id)
        notify_foreman_new_shift(db, project)
    except Exception as exc:
        db.rollback()
        logger.warning("project_workflow_sync_failed", project_id=str(project_id), error=str(exc))


def start_project_work(db: Session, project: Project, *, actor_id: Optional[uuid.UUID] = None) -> bool:
    """Foreman (or admin) starts a confirmed project before the planned shift. Caller commits."""
    ref = foreman_reference_shift(db, project)
    moved = transition_project(
        db,
        project,
        IN_PROGRESS,
        source="action",
        actor_id=actor_id,
        reason="Foreman started the work",
        context={"shift_id": str(ref.id), "early": True} if ref is not None else {"early": True},
        expected_from=(CONFIRMED,),
    )
    if moved:
        _notify(
            db,
            _admin_recipients(project),
            project=project,
            kind="project_started",
            title="Project started",
            message=f"{project.name} is now In Progress.",
        )
    return moved


def process_projects_starting_today(db: Session, *, now: Optional[datetime] = None) -> int:
    """Confirmed projects whose first foreman shift has started become In Progress.

    Projects whose foreman has not confirmed by then raise one alert for the admin.
    """
    now = now or _utcnow()
    pre_items = [i for i in _status_items(db) if _item_key(i) in PRE_START_KEYS]
    if not pre_items:
        return 0
    ids = [i.id for i in pre_items]
    labels = [i.label for i in pre_items]
    projects = (
        db.query(Project)
        .filter(
            Project.deleted_at.is_(None),
            Project.is_bidding.is_not(True),
            (Project.status_id.in_(ids)) | (Project.status_label.in_(labels)),
        )
        .all()
    )

    processed = 0
    for project in projects:
        try:
            key = current_workflow_key(db, project)
            if key not in PRE_START_KEYS:
                continue
            ref = foreman_reference_shift(db, project)
            if ref is None or shift_start_utc(ref, project) > now:
                continue
            if key == CONFIRMED:
                moved = transition_project(
                    db,
                    project,
                    IN_PROGRESS,
                    source="scheduler",
                    reason="First foreman shift started",
                    context={"shift_id": str(ref.id)},
                    expected_from=(CONFIRMED,),
                )
                if moved:
                    db.commit()
                    _notify(
                        db,
                        _admin_recipients(project),
                        project=project,
                        kind="project_started",
                        title="Project started",
                        message=f"{project.name} is now In Progress.",
                    )
                    processed += 1
                continue
            dedupe = f"unconfirmed:{project.id}:{ref.id}"
            if db.query(ProjectWorkflowAlert).filter(ProjectWorkflowAlert.dedupe_key == dedupe).first():
                continue
            db.add(ProjectWorkflowAlert(project_id=project.id, dedupe_key=dedupe, kind="unconfirmed_start"))
            _notify(
                db,
                _admin_recipients(project, ref.created_by),
                project=project,
                kind="unconfirmed_start",
                title="Foreman has not confirmed",
                message=f"The shift for {project.name} on {ref.date.isoformat()} has started without foreman confirmation.",
            )
            db.commit()
            processed += 1
        except Exception as exc:
            db.rollback()
            logger.warning("project_workflow_start_failed", project_id=str(project.id), error=str(exc))
    return processed


def is_completion_record(record: FieldworkRecord) -> bool:
    return (record.kind or "").strip().lower() == "completion_report"


def on_completion_report_submitted(db: Session, project: Project, actor_id: Optional[uuid.UUID]) -> bool:
    moved = transition_project(
        db,
        project,
        COMPLETION_REVIEW,
        source="action",
        actor_id=actor_id,
        reason="Completion report submitted",
        expected_from=(IN_PROGRESS,),
    )
    if moved:
        _notify(
            db,
            _admin_recipients(project),
            project=project,
            kind="completion_submitted",
            title="Completion report to review",
            message=f"{project.name} has a completion report waiting for approval.",
        )
    return moved


def _foreman_recipients(db: Session, project: Project) -> List[Any]:
    ids: List[Any] = [s.worker_id for s in foreman_shifts(_active_shifts(db, project.id))]
    ids.append(getattr(project, "onsite_lead_id", None))
    return ids


def on_completion_report_changes_requested(db: Session, project: Project, actor_id: Optional[uuid.UUID]) -> bool:
    moved = transition_project(
        db,
        project,
        IN_PROGRESS,
        source="action",
        actor_id=actor_id,
        reason="Completion report needs changes",
        expected_from=(COMPLETION_REVIEW,),
    )
    if moved:
        _notify(
            db,
            _foreman_recipients(db, project),
            project=project,
            kind="completion_changes_requested",
            title="Completion report needs changes",
            message=f"The completion report for {project.name} was sent back. Update it and submit again.",
        )
    return moved


def on_completion_report_approved(db: Session, project: Project, actor_id: Optional[uuid.UUID]) -> bool:
    moved = transition_project(
        db,
        project,
        READY_TO_BILL,
        source="action",
        actor_id=actor_id,
        reason="Completion report approved",
        expected_from=(COMPLETION_REVIEW,),
    )
    if moved:
        _notify(
            db,
            _admin_recipients(project),
            project=project,
            kind="ready_to_bill",
            title="Ready to bill",
            message=f"{project.name} was approved and is ready to be invoiced.",
        )
    return moved


def latest_completion_record(db: Session, project_id: uuid.UUID) -> Optional[FieldworkRecord]:
    return (
        db.query(FieldworkRecord)
        .filter(
            FieldworkRecord.project_id == project_id,
            FieldworkRecord.kind == "completion_report",
            FieldworkRecord.status != "superseded",
        )
        .order_by(FieldworkRecord.created_at.desc())
        .first()
    )


def reopen_completion_report(db: Session, project: Project, actor: User, reason: Optional[str]) -> None:
    """After an admin reopens a completed project, hand the report back to the foreman."""
    record = latest_completion_record(db, project.id)
    if record is None:
        return
    note = (reason or "").strip() or "Project reopened by admin"
    if record.status == "submitted":
        record.status = "changes_requested"
        record.review_note = note
        record.reviewed_at = _utcnow()
        record.reviewed_by = actor.id
        record.updated_at = record.reviewed_at
        record.updated_by = actor.id
        db.add(
            FieldworkRecordEvent(
                record_id=record.id,
                event_type="changes_requested",
                from_status="submitted",
                to_status="changes_requested",
                message=note,
                created_by=actor.id,
            )
        )
        db.commit()
        return
    if record.status == "approved":
        from ..routes.fieldwork import create_fieldwork_revision

        create_fieldwork_revision(str(project.id), str(record.id), db, actor)
