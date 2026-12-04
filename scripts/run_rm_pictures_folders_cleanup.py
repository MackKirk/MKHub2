#!/usr/bin/env python3
"""Remap legacy R&M Pictures folder settings and delete empty legacy folders.

Default is dry-run. Pass --apply to write changes.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:
    pass


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Cleanup legacy R&M Pictures folders and remap fieldwork templates"
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Persist changes (default is dry-run)",
    )
    args = parser.parse_args()

    from app.db import SessionLocal
    from app.services.rm_pictures_folders import cleanup_rm_legacy_pictures_folders

    db = SessionLocal()
    try:
        summary = cleanup_rm_legacy_pictures_folders(db, apply=args.apply)
    finally:
        db.close()

    mode = "APPLY" if args.apply else "DRY-RUN"
    print(f"[{mode}] R&M Pictures legacy cleanup")
    print(f"  templates scanned:   {summary['templates_scanned']}")
    print(f"  templates remapped:  {summary['templates_remapped']}")
    print(f"  folders scanned:     {summary['folders_scanned']}")
    print(f"  folders deleted:     {summary['folders_deleted']}")
    print(f"  folders skipped:     {summary['folders_skipped_nonempty']} (non-empty)")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
