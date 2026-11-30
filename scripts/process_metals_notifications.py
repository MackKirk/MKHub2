#!/usr/bin/env python3
"""
Drain due MK Metals notification outbox rows (for manual recovery or scheduled cron).

Usage:
  python scripts/process_metals_notifications.py
  python scripts/process_metals_notifications.py --batch-size 50
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:
    pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Process due MK Metals notification outbox records.")
    parser.add_argument("--batch-size", type=int, default=25, help="Max outbox rows to claim per run.")
    args = parser.parse_args()

    from app.services.metals_notifications import process_due_metals_notifications

    stats = process_due_metals_notifications(batch_size=max(1, min(args.batch_size, 200)))
    print(f"[metals-notifications] {stats}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
