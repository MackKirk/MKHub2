"""Background scheduler: Confirmed projects start when their first foreman shift starts."""
from __future__ import annotations

import threading

import structlog

from ..db import SessionLocal
from .project_workflow import process_projects_starting_today

logger = structlog.get_logger()
_thread: threading.Thread | None = None
_INTERVAL_SECONDS = 300
_stop = threading.Event()


def _loop() -> None:
    while not _stop.is_set():
        try:
            db = SessionLocal()
            try:
                count = process_projects_starting_today(db)
                if count:
                    logger.info("project_workflow_start_processed", count=count)
            finally:
                db.close()
        except Exception as e:
            logger.warning("project_workflow_scheduler_error", error=str(e))
        _stop.wait(_INTERVAL_SECONDS)


def start_project_workflow_scheduler() -> None:
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="project-workflow", daemon=True)
    _thread.start()
    logger.info("project_workflow_scheduler_started", interval_seconds=_INTERVAL_SECONDS)


def stop_project_workflow_scheduler() -> None:
    _stop.set()
