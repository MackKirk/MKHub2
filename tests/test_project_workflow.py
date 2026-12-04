"""Project execution workflow: status seeding, crew sync, scheduler and completion transitions.

Runs on an in-memory SQLite database; never touches DATABASE_URL.
"""
from __future__ import annotations

import sys
import types
import unittest
import unittest.mock
import uuid
from datetime import date, datetime, time, timedelta, timezone

if "jwt" not in sys.modules:
    jwt_module = types.ModuleType("jwt")
    jwt_module.encode = lambda *a, **k: "token"
    jwt_module.decode = lambda *a, **k: {}
    sys.modules["jwt"] = jwt_module

if "passlib.context" not in sys.modules:
    passlib_module = types.ModuleType("passlib")
    passlib_context_module = types.ModuleType("passlib.context")

    class _CryptContext:
        def __init__(self, *a, **k):
            pass

        def hash(self, value):
            return f"hashed:{value}"

        def verify(self, plain, hashed):
            return hashed == f"hashed:{plain}"

    passlib_context_module.CryptContext = _CryptContext
    sys.modules["passlib"] = passlib_module
    sys.modules["passlib.context"] = passlib_context_module

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import models as m
from app.services import project_workflow as wf


def _schema(engine) -> None:
    Base.metadata.create_all(
        bind=engine,
        tables=[
            m.User.__table__,
            m.SettingList.__table__,
            m.SettingItem.__table__,
            m.Project.__table__,
            m.Shift.__table__,
            m.ProjectStatusHistory.__table__,
            m.ProjectWorkflowAlert.__table__,
            m.FieldworkRecord.__table__,
            m.FieldworkRecordEvent.__table__,
            m.UserNotificationPreference.__table__,
            m.EmployeeProfile.__table__,
            m.DevicePushToken.__table__,
            m.Notification.__table__,
        ],
    )


class ProjectWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine("sqlite://")
        try:
            _schema(cls.engine)
        except Exception as exc:  # pragma: no cover - schema types not portable
            raise unittest.SkipTest(f"SQLite schema unavailable: {exc}")
        cls.Session = sessionmaker(bind=cls.engine)

    def setUp(self):
        self.db = self.Session()
        for model in (
            m.ProjectWorkflowAlert,
            m.ProjectStatusHistory,
            m.FieldworkRecordEvent,
            m.FieldworkRecord,
            m.Shift,
            m.Project,
            m.SettingItem,
            m.SettingList,
        ):
            self.db.execute(model.__table__.delete())
        self.db.execute(m.DevicePushToken.__table__.delete())
        self.db.execute(m.Notification.__table__.delete())
        self.db.commit()
        legacy = m.SettingList(name="project_statuses")
        self.db.add(legacy)
        self.db.flush()
        for i, label in enumerate(["Prospecting", "In Progress", "On Hold", "Finished", "Cancelled"]):
            self.db.add(m.SettingItem(list_id=legacy.id, label=label, value="#ccc", sort_index=i, meta={}))
        self.db.commit()
        wf.ensure_workflow_statuses(self.db)
        self.db.commit()

    def tearDown(self):
        self.db.rollback()
        self.db.close()

    def _project(self, key=wf.AWAITING_CREW) -> m.Project:
        p = m.Project(name="P1", code=f"C-{uuid.uuid4().hex[:6]}", is_bidding=False)
        self.db.add(p)
        self.db.flush()
        wf.transition_project(self.db, p, key, source="auto")
        self.db.commit()
        return p

    def _worker(self) -> m.User:
        u = m.User(username=f"u{uuid.uuid4().hex[:6]}", email_personal=f"{uuid.uuid4().hex[:6]}@x.com", password_hash="x")
        self.db.add(u)
        self.db.flush()
        return u

    def _shift(self, project, worker, *, ack="pending", start=time(7, 0), day=None, **extra):
        s = m.Shift(
            project_id=project.id,
            worker_id=worker.id,
            date=day or date.today(),
            start_time=start,
            end_time=time(15, 0),
            status="scheduled",
            ack_status=ack,
            created_by=worker.id,
            **extra,
        )
        self.db.add(s)
        self.db.commit()
        return s

    def test_seed_is_idempotent_and_tags_legacy(self):
        before = self.db.query(m.SettingItem).count()
        wf.ensure_workflow_statuses(self.db)
        self.db.commit()
        self.assertEqual(before, self.db.query(m.SettingItem).count())
        keys = {wf._item_key(i) for i in wf._status_items(self.db)}
        for k in wf.WORKFLOW_ORDER:
            self.assertIn(k, keys)
        legacy = [i for i in wf._status_items(self.db) if i.label == "In Progress"]
        self.assertEqual(1, len(legacy))
        self.assertEqual(wf.IN_PROGRESS, legacy[0].meta.get("workflow_key"))

    def test_conversion_status(self):
        p = m.Project(name="X", code="C-X", is_bidding=False)
        self.db.add(p)
        self.db.flush()
        wf.apply_conversion_status(self.db, p, actor_id=None)
        self.db.commit()
        self.assertEqual(wf.AWAITING_CREW, wf.current_workflow_key(self.db, p))
        hist = self.db.query(m.ProjectStatusHistory).filter_by(project_id=p.id).all()
        self.assertEqual(1, len(hist))

    def test_crew_sync_follows_ack(self):
        p = self._project()
        w = self._worker()
        s = self._shift(p, w)
        wf.sync_crew_status(self.db, p, actor_id=None)
        self.assertEqual(wf.CREW_ASSIGNED, wf.current_workflow_key(self.db, p))
        s.ack_status = "viewed"
        self.db.commit()
        wf.sync_crew_status(self.db, p, actor_id=None)
        self.assertEqual(wf.CREW_NOTIFIED, wf.current_workflow_key(self.db, p))
        s.ack_status = "accepted"
        self.db.commit()
        wf.sync_crew_status(self.db, p, actor_id=None)
        self.assertEqual(wf.CONFIRMED, wf.current_workflow_key(self.db, p))
        self.assertEqual(w.id, p.onsite_lead_id)

    def test_crew_sync_returns_to_awaiting_when_shift_removed(self):
        p = self._project()
        w = self._worker()
        s = self._shift(p, w, ack="accepted")
        wf.sync_crew_status(self.db, p, actor_id=None)
        self.assertEqual(wf.CONFIRMED, wf.current_workflow_key(self.db, p))
        s.status = "deleted"
        self.db.commit()
        wf.sync_crew_status(self.db, p, actor_id=None)
        self.assertEqual(wf.AWAITING_CREW, wf.current_workflow_key(self.db, p))

    def test_crew_sync_never_touches_later_statuses(self):
        p = self._project(wf.IN_PROGRESS)
        w = self._worker()
        self._shift(p, w, ack="pending")
        wf.sync_crew_status(self.db, p, actor_id=None)
        self.assertEqual(wf.IN_PROGRESS, wf.current_workflow_key(self.db, p))

    def test_foreman_start_moves_confirmed_project_before_the_shift(self):
        p = self._project(wf.CONFIRMED)
        w = self._worker()
        self._shift(p, w, ack="accepted", day=date.today() + timedelta(days=3))
        moved = wf.start_project_work(self.db, p, actor_id=w.id)
        self.db.commit()
        self.db.refresh(p)
        self.assertTrue(moved)
        self.assertEqual(wf.IN_PROGRESS, wf.current_workflow_key(self.db, p))
        self.assertIsNotNone(p.date_start)
        again = wf.start_project_work(self.db, p, actor_id=w.id)
        self.assertFalse(again)

    def test_start_does_nothing_before_confirmation(self):
        p = self._project(wf.CREW_ASSIGNED)
        self.assertFalse(wf.start_project_work(self.db, p, actor_id=None))
        self.assertEqual(wf.CREW_ASSIGNED, wf.current_workflow_key(self.db, p))

    def test_scheduler_starts_confirmed_project(self):
        p = self._project(wf.CONFIRMED)
        w = self._worker()
        self._shift(p, w, ack="accepted", start=time(0, 0))
        wf.process_projects_starting_today(self.db, now=datetime.now(timezone.utc) + timedelta(days=1))
        self.db.refresh(p)
        self.assertEqual(wf.IN_PROGRESS, wf.current_workflow_key(self.db, p))

    def test_scheduler_alerts_once_when_unconfirmed(self):
        p = self._project(wf.CREW_ASSIGNED)
        w = self._worker()
        self._shift(p, w, ack="pending", start=time(0, 0))
        later = datetime.now(timezone.utc) + timedelta(days=1)
        wf.process_projects_starting_today(self.db, now=later)
        wf.process_projects_starting_today(self.db, now=later)
        self.db.refresh(p)
        self.assertEqual(wf.CREW_ASSIGNED, wf.current_workflow_key(self.db, p))
        self.assertEqual(1, self.db.query(m.ProjectWorkflowAlert).filter_by(project_id=p.id).count())

    def _capture_emails(self):
        sent = []

        class _FakeThread:
            def __init__(self, target=None, args=(), kwargs=None, daemon=None):
                self.kwargs = kwargs or {}
                self.args = args

            def start(self):
                sent.append(self.kwargs)

        patcher = unittest.mock.patch.object(wf.threading, "Thread", _FakeThread)
        patcher.start()
        self.addCleanup(patcher.stop)
        return sent

    def test_foreman_email_sent_once_for_new_shift(self):
        sent = self._capture_emails()
        p = self._project()
        w = self._worker()
        self._shift(p, w, day=date.today() + timedelta(days=1))
        self.assertEqual(1, wf.notify_foreman_new_shift(self.db, p))
        self.assertEqual(1, len(sent))
        self.assertEqual(w.email_personal, sent[0]["to_email"])
        self.assertIn("foreman", sent[0]["subject"])
        self.assertEqual(0, wf.notify_foreman_new_shift(self.db, p))
        self.assertEqual(1, len(sent))

    def test_foreman_email_skips_old_backfilled_and_non_pending_shifts(self):
        sent = self._capture_emails()
        p = self._project()
        w = self._worker()
        s = self._shift(p, w, day=date.today() + timedelta(days=1))
        s.created_at = datetime.now(timezone.utc) - timedelta(days=2)
        self.db.commit()
        self.assertEqual(0, wf.notify_foreman_new_shift(self.db, p))
        s.created_at = datetime.now(timezone.utc)
        s.ack_status = "accepted"
        self.db.commit()
        self.assertEqual(0, wf.notify_foreman_new_shift(self.db, p))
        s.ack_status = "pending"
        s.date = date.today() - timedelta(days=3)
        self.db.commit()
        self.assertEqual(0, wf.notify_foreman_new_shift(self.db, p))
        self.assertEqual([], sent)

    def test_foreman_email_only_for_foreman_not_helpers(self):
        sent = self._capture_emails()
        p = self._project()
        lead, helper = self._worker(), self._worker()
        gid = uuid.uuid4()
        tomorrow = date.today() + timedelta(days=1)
        self._shift(p, lead, day=tomorrow, crew_group_id=gid, crew_role="lead")
        self._shift(p, helper, day=tomorrow, crew_group_id=gid, crew_role="helper")
        self.assertEqual(1, wf.notify_foreman_new_shift(self.db, p))
        self.assertEqual(lead.email_personal, sent[0]["to_email"])

    def test_shift_notice_is_pushed_to_registered_devices(self):
        from app.config import settings
        from app.services.notifications import send_shift_notification

        calls = []

        class _FakeThread:
            def __init__(self, target=None, args=(), kwargs=None, daemon=None):
                self.args = args

            def start(self):
                calls.append(self.args)

        w = self._worker()
        other = self._worker()
        self.db.add(m.DevicePushToken(user_id=w.id, token="ExponentPushToken[abc]", platform="android"))
        self.db.commit()
        shift_data = {"date": "2026-12-05", "start_time": "07:00", "end_time": "15:00"}
        with unittest.mock.patch.object(settings, "enable_push", True), unittest.mock.patch.object(
            settings, "enable_email", False
        ), unittest.mock.patch("app.services.notifications.threading.Thread", _FakeThread):
            send_shift_notification(self.db, w.id, "created", shift_data)
            send_shift_notification(self.db, other.id, "created", shift_data)
        self.assertEqual(1, len(calls))
        tokens, title, body, data = calls[0]
        self.assertEqual(["ExponentPushToken[abc]"], tokens)
        self.assertEqual("New Shift Assigned", title)
        self.assertEqual("shift", data["type"])
        self.assertIn("confirm", body)

    def test_completion_transitions(self):
        p = self._project(wf.IN_PROGRESS)
        self.assertTrue(wf.on_completion_report_submitted(self.db, p, None))
        self.assertEqual(wf.COMPLETION_REVIEW, wf.current_workflow_key(self.db, p))
        self.assertTrue(wf.on_completion_report_changes_requested(self.db, p, None))
        self.assertEqual(wf.IN_PROGRESS, wf.current_workflow_key(self.db, p))
        wf.on_completion_report_submitted(self.db, p, None)
        self.assertTrue(wf.on_completion_report_approved(self.db, p, None))
        self.assertEqual(wf.READY_TO_BILL, wf.current_workflow_key(self.db, p))

    def test_completion_hooks_do_not_override_other_statuses(self):
        p = self._project(wf.WAITING_PAYMENT)
        self.assertFalse(wf.on_completion_report_submitted(self.db, p, None))
        self.assertFalse(wf.on_completion_report_approved(self.db, p, None))
        self.assertEqual(wf.WAITING_PAYMENT, wf.current_workflow_key(self.db, p))

    def test_manual_change_logged_and_reopen_detected(self):
        p = self._project(wf.READY_TO_BILL)
        old_id, old_label = p.status_id, p.status_label
        item = wf.status_item_for_key(self.db, wf.IN_PROGRESS)
        p.status_id = item.id
        p.status_label = item.label
        reopened = wf.log_manual_status_change(
            self.db, p, old_status_id=old_id, old_status_label=old_label, actor_id=None, reason="redo"
        )
        self.db.commit()
        self.assertEqual(wf.READY_TO_BILL, reopened)
        row = (
            self.db.query(m.ProjectStatusHistory)
            .filter_by(project_id=p.id, source="manual")
            .one()
        )
        self.assertEqual("redo", row.reason)


if __name__ == "__main__":
    unittest.main()
