#!/usr/bin/env python3
"""
Import MK Metals customers from an Excel list (two-phase).

Phase A — propose a map (no DB writes):
  python scripts/import_metals_customers_xlsx.py \\
    --xlsx "C:\\Users\\fernando\\Downloads\\MK Metals Customer List.xlsx" \\
    --dry-run --out metals_import_map.json

Phase B — after editing/confirming the map:
  python scripts/import_metals_customers_xlsx.py \\
    --xlsx "..." --apply --map metals_import_map.json

Map actions:
  create  — insert new metals_clients (+ optional primary contact)
  update  — fill blank address/contact fields only (requires metals_client_id)
  skip    — do nothing
  review  — blocked on --apply until changed to create/update/skip
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:
    pass

HEADER_ROW_INDEX = 3  # 0-based; Excel row 4
ADDRESS_FIELDS = (
    "address_line1",
    "address_line2",
    "city",
    "province",
    "postal_code",
    "country",
)
SUFFIX_RE = re.compile(
    r"\b(ltd|ltda|inc|incorporated|llc|lp|corp|corporation|co|company)\b",
    re.I,
)


def _blank(v: Any) -> bool:
    if v is None:
        return True
    if isinstance(v, str) and not v.strip():
        return True
    return False


def _s(v: Any) -> Optional[str]:
    if v is None:
        return None
    t = str(v).strip()
    return t or None


def normalize_name(s: Any) -> str:
    if not s:
        return ""
    text = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode("ascii")
    text = text.lower()
    text = re.sub(r"[^a-z0-9&]+", " ", text)
    text = SUFFIX_RE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def allocate_metals_client_code(db) -> str:
    from app.models.models import MetalsClient

    existing = db.query(MetalsClient.code).filter(MetalsClient.code.isnot(None)).all()
    numeric_codes: list[int] = []
    for row in existing:
        code_value = row[0] if isinstance(row, (tuple, list)) else row
        if code_value and isinstance(code_value, str) and code_value.isdigit() and len(code_value) == 5:
            try:
                numeric_codes.append(int(code_value))
            except ValueError:
                pass
    next_code = (max(numeric_codes) if numeric_codes else 0) + 1
    code = f"{next_code:05d}"
    while db.query(MetalsClient).filter(MetalsClient.code == code, MetalsClient.deleted_at.is_(None)).first():
        next_code += 1
        code = f"{next_code:05d}"
    return code


def read_excel_rows(xlsx_path: str) -> list[dict[str, Optional[str]]]:
    try:
        import openpyxl
    except ImportError as e:
        raise SystemExit("openpyxl is required: pip install openpyxl") from e

    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]
    rows = list(ws.iter_rows(values_only=True))
    if len(rows) <= HEADER_ROW_INDEX:
        raise SystemExit("Excel file has no header/data rows")
    header = [(_s(h) or "").lower() for h in rows[HEADER_ROW_INDEX]]
    col = {name: i for i, name in enumerate(header) if name}

    def cell(r, *names: str) -> Optional[str]:
        for n in names:
            i = col.get(n)
            if i is not None and i < len(r):
                return _s(r[i])
        return None

    out: list[dict[str, Optional[str]]] = []
    for r in rows[HEADER_ROW_INDEX + 1 :]:
        if not r:
            continue
        name = cell(r, "name")
        if not name:
            continue
        out.append(
            {
                "name": name,
                "contact": cell(r, "contact"),
                "street1": cell(r, "street 1"),
                "street2": cell(r, "street 2"),
                "city": cell(r, "city"),
                "province": cell(r, "province"),
                "postal_code": cell(r, "postal code"),
                "phone": cell(r, "phone no. 1", "phone"),
            }
        )
    return out


def _client_keys(c) -> set[str]:
    keys = {normalize_name(x) for x in (c.name, c.display_name, c.legal_name) if x}
    return {k for k in keys if k}


def _candidate_dict(c) -> dict[str, Any]:
    return {
        "id": str(c.id),
        "code": c.code,
        "name": c.name,
        "display_name": c.display_name,
        "city": c.city,
        "address_line1": c.address_line1,
    }


def propose_map(db, excel_rows: list[dict[str, Optional[str]]]) -> dict[str, Any]:
    from app.models.models import MetalsClient

    existing = (
        db.query(MetalsClient)
        .filter(MetalsClient.deleted_at.is_(None), MetalsClient.is_system == False)  # noqa: E712
        .all()
    )
    indexed = [(c, _client_keys(c)) for c in existing]

    entries: list[dict[str, Any]] = []
    for row in excel_rows:
        n = normalize_name(row["name"])
        exact = [c for c, keys in indexed if n in keys]
        if len(exact) == 1:
            c = exact[0]
            entries.append(
                {
                    "excel_name": row["name"],
                    "action": "update",
                    "metals_client_id": str(c.id),
                    "metals_code": c.code,
                    "metals_name": c.display_name or c.name,
                    "candidates": [],
                    "excel": row,
                    "note": "exact normalized name match; fill blanks only",
                }
            )
            continue
        if len(exact) > 1:
            entries.append(
                {
                    "excel_name": row["name"],
                    "action": "review",
                    "metals_client_id": None,
                    "candidates": [_candidate_dict(c) for c in exact],
                    "excel": row,
                    "note": "multiple exact matches",
                }
            )
            continue

        near: list = []
        seen: set[uuid.UUID] = set()
        for c, keys in indexed:
            for k in keys:
                if n and k and min(len(n), len(k)) >= 6 and (n in k or k in n):
                    if c.id not in seen:
                        seen.add(c.id)
                        near.append(c)
                    break
        if near:
            entries.append(
                {
                    "excel_name": row["name"],
                    "action": "review",
                    "metals_client_id": None,
                    "candidates": [_candidate_dict(c) for c in near],
                    "excel": row,
                    "note": "near name match — set action to create/update/skip",
                }
            )
        else:
            entries.append(
                {
                    "excel_name": row["name"],
                    "action": "create",
                    "metals_client_id": None,
                    "candidates": [],
                    "excel": row,
                    "note": "no match",
                }
            )

    counts: dict[str, int] = {}
    for e in entries:
        counts[e["action"]] = counts.get(e["action"], 0) + 1

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "MK Metals Customer List.xlsx",
        "counts": counts,
        "entries": entries,
    }


def _fill_address(client, excel: dict[str, Optional[str]]) -> list[str]:
    mapping = {
        "address_line1": excel.get("street1"),
        "address_line2": excel.get("street2"),
        "city": excel.get("city"),
        "province": excel.get("province"),
        "postal_code": excel.get("postal_code"),
        "country": "Canada" if any(excel.get(k) for k in ("street1", "city", "province", "postal_code")) else None,
    }
    changed: list[str] = []
    for field, value in mapping.items():
        if _blank(value):
            continue
        if _blank(getattr(client, field, None)):
            setattr(client, field, value)
            changed.append(field)
    return changed


def _upsert_primary_contact(db, client_id: uuid.UUID, excel: dict[str, Optional[str]]) -> str:
    from app.models.models import MetalsClientContact

    contact_name = excel.get("contact")
    phone = excel.get("phone")
    if _blank(contact_name) and _blank(phone):
        return "contact_unchanged"

    contacts = (
        db.query(MetalsClientContact).filter(MetalsClientContact.client_id == client_id).order_by(
            MetalsClientContact.is_primary.desc(),
            MetalsClientContact.sort_index.asc(),
        ).all()
    )
    if not contacts:
        name = contact_name or (excel.get("name") or "Primary")
        db.add(
            MetalsClientContact(
                id=uuid.uuid4(),
                client_id=client_id,
                name=name,
                phone=phone,
                is_primary=True,
                sort_index=0,
            )
        )
        return "contact_created"

    primary = next((c for c in contacts if c.is_primary), contacts[0])
    touched = False
    if _blank(primary.name) and not _blank(contact_name):
        primary.name = contact_name  # type: ignore[assignment]
        touched = True
    elif not _blank(contact_name) and (not primary.name or primary.name.strip() == ""):
        primary.name = contact_name  # type: ignore[assignment]
        touched = True
    if _blank(primary.phone) and not _blank(phone):
        primary.phone = phone
        touched = True
    return "contact_filled" if touched else "contact_unchanged"


def apply_map(db, map_data: dict[str, Any]) -> dict[str, Any]:
    from app.models.models import MetalsClient

    created = 0
    updated = 0
    skipped = 0
    errors: list[str] = []
    details: list[dict[str, Any]] = []

    for i, entry in enumerate(map_data.get("entries") or []):
        action = (entry.get("action") or "").strip().lower()
        excel = entry.get("excel") or {}
        excel_name = entry.get("excel_name") or excel.get("name") or f"row-{i}"

        if action == "skip":
            skipped += 1
            details.append({"excel_name": excel_name, "action": "skip"})
            continue

        if action == "review":
            errors.append(f"{excel_name}: action is still 'review' — set create/update/skip")
            continue

        if action == "create":
            name = _s(excel.get("name")) or _s(excel_name)
            if not name:
                errors.append(f"row {i}: create missing name")
                continue
            code = allocate_metals_client_code(db)
            client = MetalsClient(
                id=uuid.uuid4(),
                code=code,
                name=name,
                display_name=name,
                legal_name=name,
                client_status="Active",
                address_line1=excel.get("street1"),
                address_line2=excel.get("street2"),
                city=excel.get("city"),
                province=excel.get("province"),
                postal_code=excel.get("postal_code"),
                country="Canada",
                billing_same_as_address=True,
                is_system=False,
                created_at=datetime.now(timezone.utc),
            )
            db.add(client)
            db.flush()
            contact_result = _upsert_primary_contact(db, client.id, excel)
            created += 1
            details.append(
                {
                    "excel_name": excel_name,
                    "action": "create",
                    "code": code,
                    "id": str(client.id),
                    "contact": contact_result,
                }
            )
            continue

        if action == "update":
            mid = entry.get("metals_client_id")
            if not mid:
                errors.append(f"{excel_name}: update requires metals_client_id")
                continue
            try:
                cid = uuid.UUID(str(mid))
            except ValueError:
                errors.append(f"{excel_name}: invalid metals_client_id {mid}")
                continue
            client = (
                db.query(MetalsClient)
                .filter(MetalsClient.id == cid, MetalsClient.deleted_at.is_(None))
                .first()
            )
            if not client:
                errors.append(f"{excel_name}: metals client not found {mid}")
                continue
            filled = _fill_address(client, excel)
            contact_result = _upsert_primary_contact(db, client.id, excel)
            client.updated_at = datetime.now(timezone.utc)
            updated += 1
            details.append(
                {
                    "excel_name": excel_name,
                    "action": "update",
                    "code": client.code,
                    "id": str(client.id),
                    "filled_fields": filled,
                    "contact": contact_result,
                }
            )
            continue

        errors.append(f"{excel_name}: unknown action {action!r}")

    if errors:
        db.rollback()
        return {"ok": False, "errors": errors, "created": 0, "updated": 0, "skipped": 0, "details": []}

    db.commit()
    return {
        "ok": True,
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "details": details,
    }


def _print_summary(map_data: dict[str, Any]) -> None:
    counts = map_data.get("counts") or {}
    print("Counts:", json.dumps(counts, indent=2))
    print()
    for e in map_data.get("entries") or []:
        action = e.get("action")
        line = f"  [{action:6}] {e.get('excel_name')}"
        if action == "update":
            line += f"  -> {e.get('metals_code')} {e.get('metals_name')}"
        elif action == "review":
            cands = e.get("candidates") or []
            line += "  ?? " + "; ".join(
                f"{c.get('code')} {c.get('display_name') or c.get('name')}" for c in cands
            )
        print(line)


def main() -> int:
    p = argparse.ArgumentParser(description="Import Metals customers from Excel (two-phase)")
    p.add_argument("--xlsx", required=True, help="Path to MK Metals Customer List.xlsx")
    p.add_argument("--dry-run", action="store_true", help="Write proposed map JSON only")
    p.add_argument("--apply", action="store_true", help="Apply a confirmed map")
    p.add_argument("--out", default="metals_import_map.json", help="Dry-run output map path")
    p.add_argument("--map", dest="map_path", help="Confirmed map JSON for --apply")
    args = p.parse_args()

    if args.dry_run == args.apply:
        print("Specify exactly one of --dry-run or --apply", file=sys.stderr)
        return 2
    if args.apply and not args.map_path:
        print("--apply requires --map", file=sys.stderr)
        return 2

    xlsx = Path(args.xlsx)
    if not xlsx.is_file():
        print(f"Excel not found: {xlsx}", file=sys.stderr)
        return 2

    from app.db import SessionLocal

    excel_rows = read_excel_rows(str(xlsx))
    print(f"Excel rows: {len(excel_rows)}")

    db = SessionLocal()
    try:
        if args.dry_run:
            map_data = propose_map(db, excel_rows)
            map_data["xlsx_path"] = str(xlsx.resolve())
            out = Path(args.out)
            out.write_text(json.dumps(map_data, indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"Wrote map: {out.resolve()}")
            _print_summary(map_data)
            review = [e for e in map_data["entries"] if e["action"] == "review"]
            if review:
                print(f"\n{len(review)} row(s) need review before --apply.")
            return 0

        map_path = Path(args.map_path)
        if not map_path.is_file():
            print(f"Map not found: {map_path}", file=sys.stderr)
            return 2
        map_data = json.loads(map_path.read_text(encoding="utf-8"))
        result = apply_map(db, map_data)
        if not result["ok"]:
            print("APPLY BLOCKED — fix these and retry:", file=sys.stderr)
            for err in result["errors"]:
                print(f"  - {err}", file=sys.stderr)
            return 1
        print(
            json.dumps(
                {
                    "created": result["created"],
                    "updated": result["updated"],
                    "skipped": result["skipped"],
                    "details": result["details"],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
