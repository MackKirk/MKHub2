"""
Seed the standard Completion Report Fieldwork form template.

  Completion Report — Standard  (category=completion_report, Construction + R&M)

The foreman fills this out with "Complete work" on an In Progress project.
Submitting it moves the project to Completion Review; approving it moves it to Ready to Bill.

Idempotent by name: skips (or --update refreshes definition) if already present.

Run from repo root:
  python scripts/seed_completion_report_template.py
  python scripts/seed_completion_report_template.py --update
"""
from __future__ import annotations

import argparse
import os
import sys
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:
    pass

from app.db import SessionLocal
from app.models.models import FormTemplate, User

TEMPLATE_NAME = "Completion Report — Standard"
CATEGORY = "completion_report"


def _fid() -> str:
    return str(uuid.uuid4())


def _field(
    *,
    key: str,
    type_: str,
    label: str,
    order: int,
    required: bool = False,
    require_comment: bool = False,
    require_image: bool = False,
    placeholder: Optional[str] = None,
    options: Optional[list[str]] = None,
    settings: Optional[dict[str, Any]] = None,
    visibility: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": _fid(),
        "key": key,
        "type": type_,
        "label": label,
        "order": order,
        "required": required,
        "requireComment": require_comment,
        "requireImage": require_image,
    }
    if placeholder:
        out["placeholder"] = placeholder
    if options is not None:
        out["options"] = options
    if settings is not None:
        out["settings"] = settings
    if visibility is not None:
        out["visibility"] = visibility
    return out


def _section(title: str, order: int, fields: list[dict[str, Any]]) -> dict[str, Any]:
    return {"id": _fid(), "title": title, "order": order, "fields": fields}


def _photos(key: str, label: str, order: int, *, required: bool) -> dict[str, Any]:
    return _field(
        key=key,
        type_="image_view",
        label=label,
        order=order,
        required=required,
        settings={"allowMultipleFiles": True, "maxFiles": 12},
    )


def completion_report_definition() -> dict[str, Any]:
    summary = _section(
        "Job summary",
        0,
        [
            _field(key="cr_completion_date", type_="date", label="Completion date", order=0, required=True),
            _field(
                key="cr_crew_size",
                type_="number",
                label="Crew on site",
                order=1,
                placeholder="Number of workers",
            ),
            _field(
                key="cr_scope_status",
                type_="dropdown_single",
                label="Scope status",
                order=2,
                required=True,
                options=["Fully completed", "Completed with exceptions", "Partially completed"],
            ),
            _field(
                key="cr_exceptions",
                type_="long_text",
                label="Exceptions / work left to do",
                order=3,
                required=True,
                placeholder="What was not completed and why.",
                visibility={
                    "when": {
                        "fieldKey": "cr_scope_status",
                        "op": "in",
                        "value": ["Completed with exceptions", "Partially completed"],
                    }
                },
            ),
            _field(
                key="cr_work_performed",
                type_="long_text",
                label="Work performed",
                order=4,
                required=True,
                placeholder="Short summary of the work done on this project.",
            ),
        ],
    )

    site_items = [
        ("cr_site_clean", "Site cleaned / debris removed"),
        ("cr_equipment_removed", "Materials and equipment removed"),
        ("cr_hazards", "Safety hazards addressed"),
        ("cr_contact_notified", "Site contact notified of completion"),
    ]
    site = _section(
        "Site at completion",
        1,
        [
            _field(key=key, type_="yes_no_na", label=label, order=i, required=True)
            for i, (key, label) in enumerate(site_items)
        ],
    )

    photos = _section(
        "Photos",
        2,
        [
            _photos("cr_photos_before", "Before photos", 0, required=True),
            _photos("cr_photos_after", "After photos", 1, required=True),
            _photos("cr_photos_other", "Other photos (issues, extras, cleanup)", 2, required=False),
        ],
    )

    follow_up = _section(
        "Materials & follow-up",
        3,
        [
            _field(
                key="cr_materials",
                type_="long_text",
                label="Materials used",
                order=0,
                placeholder="Membrane, mastic, fasteners, etc.",
            ),
            _field(
                key="cr_follow_up",
                type_="yes_no_na",
                label="Follow-up / warranty visit needed",
                order=1,
                required=True,
                require_comment=True,
            ),
        ],
    )

    return {
        "sections": [summary, site, photos, follow_up],
        "signature_policy": {"worker": {"required": False, "mode": "drawn"}},
        "fieldwork_settings": {"business_lines": ["construction", "repairs_maintenance"]},
    }


def upsert(db, *, update: bool) -> None:
    user = db.query(User).order_by(User.id.asc()).first()
    uid = user.id if user else None
    now = datetime.now(timezone.utc)

    existing = (
        db.query(FormTemplate)
        .filter(FormTemplate.name == TEMPLATE_NAME, FormTemplate.category == CATEGORY)
        .first()
    )
    definition = completion_report_definition()
    description = (
        "Final close-out report the foreman fills out with Complete work. "
        "Submitting sends the project to Completion Review."
    )

    if existing and not update:
        print(f"SKIP   {TEMPLATE_NAME} (id={existing.id}) — already exists. Pass --update to refresh.")
        return
    if existing:
        existing.description = description
        existing.status = "active"
        existing.definition = definition
        existing.version_label = "v1"
        existing.definition_version = int(existing.definition_version or 1) + 1
        existing.updated_at = now
        db.add(existing)
        db.commit()
        db.refresh(existing)
        print(f"UPDATE {TEMPLATE_NAME} (id={existing.id}, rev={existing.definition_version})")
        return

    t = FormTemplate(
        name=TEMPLATE_NAME,
        description=description,
        category=CATEGORY,
        status="active",
        definition=definition,
        version_label="v1",
        definition_version=1,
        created_by=uid,
        updated_at=now,
    )
    db.add(t)
    db.commit()
    db.refresh(t)
    print(f"CREATE {TEMPLATE_NAME} (id={t.id})")


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed the standard Completion Report template")
    parser.add_argument(
        "--update",
        action="store_true",
        help="Refresh definition if a template with the same name already exists",
    )
    args = parser.parse_args()
    db = SessionLocal()
    try:
        upsert(db, update=args.update)
    finally:
        db.close()


if __name__ == "__main__":
    main()
