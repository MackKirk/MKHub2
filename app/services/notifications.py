"""
Notification service for push and email.
Respects user preferences and quiet hours.
"""
import threading
import uuid
from datetime import datetime, time
from typing import Optional, Dict, Any
from sqlalchemy.orm import Session
import pytz
import structlog

from ..models.models import Notification, UserNotificationPreference, User
from ..config import settings

logger = structlog.get_logger()


def is_quiet_hours(user_pref: Optional[Dict], timezone_str: str = "America/Vancouver") -> bool:
    """
    Check if current time is within user's quiet hours.
    
    Args:
        user_pref: User notification preferences dict
        timezone_str: User's timezone
    
    Returns:
        True if within quiet hours
    """
    if not user_pref or not user_pref.get("quiet_hours"):
        return False
    
    quiet_hours = user_pref.get("quiet_hours", {})
    if not quiet_hours.get("start") or not quiet_hours.get("end"):
        return False
    
    try:
        tz = pytz.timezone(quiet_hours.get("timezone", timezone_str))
        now = datetime.now(tz)
        current_time = now.time()
        
        start_str = quiet_hours["start"]
        end_str = quiet_hours["end"]
        
        start_time = time.fromisoformat(start_str)
        end_time = time.fromisoformat(end_str)
        
        # Handle quiet hours that span midnight
        if start_time <= end_time:
            return start_time <= current_time <= end_time
        else:
            return current_time >= start_time or current_time <= end_time
    except Exception:
        return False


def should_send_notification(
    db: Session,
    user_id: str,
    channel: str,  # "push" or "email"
    timezone_str: str = "America/Vancouver"
) -> bool:
    """
    Check if notification should be sent based on user preferences and quiet hours.
    
    Args:
        db: Database session
        user_id: User ID
        channel: Notification channel (push|email)
        timezone_str: User's timezone
    
    Returns:
        True if notification should be sent
    """
    # Check if channel is enabled globally
    if channel == "push" and not settings.enable_push:
        return False
    if channel == "email" and not settings.enable_email:
        return False
    
    # Get user preferences
    user_pref = db.query(UserNotificationPreference).filter(
        UserNotificationPreference.user_id == user_id
    ).first()
    
    if user_pref:
        # Check channel preference
        if channel == "push" and not user_pref.push:
            return False
        if channel == "email" and not user_pref.email:
            return False
        
        # Check quiet hours
        if is_quiet_hours({"quiet_hours": user_pref.quiet_hours}, timezone_str):
            return False
    
    return True


def create_notification(
    db: Session,
    user_id: str,
    channel: str,
    template_key: Optional[str] = None,
    payload_json: Optional[Dict] = None,
    timezone_str: str = "America/Vancouver"
) -> Optional[Notification]:
    """
    Create a notification record.
    Only creates if user preferences allow it.
    
    Args:
        db: Database session
        user_id: User ID
        channel: Notification channel (push|email)
        template_key: Template identifier
        payload_json: Notification payload
        timezone_str: User's timezone
    
    Returns:
        Notification object if created, None if skipped
    """
    if not should_send_notification(db, user_id, channel, timezone_str):
        return None
    
    notification = Notification(
        user_id=user_id,
        channel=channel,
        template_key=template_key,
        payload_json=payload_json,
        status="pending"
    )
    
    db.add(notification)
    db.commit()
    db.refresh(notification)

    if channel == "push":
        try:
            dispatch_expo_push(db, user_id, template_key, payload_json)
        except Exception as exc:
            db.rollback()
            logger.warning("expo_push_dispatch_failed", error=str(exc))

    return notification


# Only these notification types are mirrored to the phone as a real push.
EXPO_PUSH_TYPES = {"shift", "project_workflow"}
EXPO_PUSH_CHANNEL_ID = "shifts"


def _send_expo_push_and_prune(tokens: list, title: str, body: str, data: Dict[str, Any]) -> None:
    from .expo_push import send_expo_push

    stale = send_expo_push(tokens, title=title, body=body, data=data, channel_id=EXPO_PUSH_CHANNEL_ID)
    if not stale:
        return
    from ..db import SessionLocal
    from ..models.models import DevicePushToken

    db = SessionLocal()
    try:
        db.query(DevicePushToken).filter(DevicePushToken.token.in_(stale)).delete(synchronize_session=False)
        db.commit()
    except Exception:
        db.rollback()
    finally:
        db.close()


def dispatch_expo_push(
    db: Session,
    user_id: Any,
    template_key: Optional[str],
    payload: Optional[Dict[str, Any]],
) -> bool:
    """Send a stored in-app notice to the user's registered phones (background thread)."""
    from ..models.models import DevicePushToken

    if not isinstance(payload, dict) or payload.get("type") not in EXPO_PUSH_TYPES:
        return False
    title = str(payload.get("title") or "").strip()
    body = str(payload.get("message") or "").strip()
    if not title and not body:
        return False
    try:
        uid = uuid.UUID(str(user_id))
    except (ValueError, TypeError):
        return False
    tokens = [row.token for row in db.query(DevicePushToken).filter(DevicePushToken.user_id == uid).all()]
    if not tokens:
        return False
    data = {
        "type": payload.get("type"),
        "link": payload.get("link"),
        "title": title,
        "message": body,
        "metadata": payload.get("metadata") or {},
        "template_key": template_key,
    }
    threading.Thread(
        target=_send_expo_push_and_prune,
        args=(tokens, title or "MK Hub", body, data),
        daemon=True,
    ).start()
    return True


def send_shift_notification(
    db: Session,
    user_id: str,
    notification_type: str,  # "created"|"updated"|"cancelled"|"reminder"
    shift_data: Dict,
    timezone_str: str = "America/Vancouver"
):
    """
    Send notification about shift changes.
    
    Args:
        db: Database session
        user_id: User ID to notify
        notification_type: Type of notification
        shift_data: Shift data for notification
        timezone_str: User's timezone
    """
    from ..models.models import Project
    
    template_key = f"shift_{notification_type}"
    
    # Build title and message based on notification type
    project_id = shift_data.get("project_id", "")
    date_str = shift_data.get("date", "")
    start_time = shift_data.get("start_time", "")
    end_time = shift_data.get("end_time", "")
    
    # Get project name
    project = None
    if project_id:
        project = db.query(Project).filter(Project.id == project_id).first()
    project_name = project.name if project else "a project"
    
    if notification_type == "created":
        title = "New Shift Assigned"
        message = f"You have been assigned to work on {project_name}"
        if date_str:
            try:
                from datetime import datetime as dt
                date_obj = dt.fromisoformat(date_str.split('T')[0])
                date_formatted = date_obj.strftime("%B %d, %Y")
                message += f" on {date_formatted}"
            except:
                pass
        if start_time and end_time:
            # Format time to 12h format
            try:
                start_parts = start_time.split(':')
                end_parts = end_time.split(':')
                if len(start_parts) >= 2 and len(end_parts) >= 2:
                    start_h = int(start_parts[0])
                    end_h = int(end_parts[0])
                    start_m = start_parts[1]
                    end_m = end_parts[1]
                    start_period = "AM" if start_h < 12 else "PM"
                    end_period = "AM" if end_h < 12 else "PM"
                    start_h12 = 12 if start_h == 0 else (start_h - 12 if start_h > 12 else start_h)
                    end_h12 = 12 if end_h == 0 else (end_h - 12 if end_h > 12 else end_h)
                    message += f" from {start_h12}:{start_m} {start_period} to {end_h12}:{end_m} {end_period}"
            except:
                if start_time and end_time:
                    message += f" from {start_time} to {end_time}"
        message += ". Please open your schedule and confirm whether you will attend"
        link = "/schedule" if project_id else None
    elif notification_type == "updated":
        title = "Shift Updated"
        message = f"Your shift for {project_name} has been updated"
        if shift_data.get("ack_reset"):
            message += ". Please confirm this shift again on your schedule"
        link = "/schedule" if project_id else None
    elif notification_type == "accepted":
        worker_name = shift_data.get("worker_name") or "A worker"
        title = "Shift accepted"
        message = f"{worker_name} accepted the shift on {project_name}"
        if date_str:
            message += f" ({date_str})"
        link = f"/projects/{project_id}?tab=dispatch" if project_id else "/schedule"
    elif notification_type == "declined":
        worker_name = shift_data.get("worker_name") or "A worker"
        title = "Shift declined"
        message = f"{worker_name} declined the shift on {project_name}"
        if date_str:
            message += f" ({date_str})"
        decline_note = (shift_data.get("ack_note") or "").strip()
        if decline_note:
            if len(decline_note) > 180:
                decline_note = decline_note[:177].rstrip() + "..."
            message += f". Reason: {decline_note}"
        link = f"/projects/{project_id}?tab=dispatch" if project_id else "/schedule"
    elif notification_type == "cancelled":
        title = "Shift Cancelled"
        message = f"Your shift for {project_name} has been cancelled"
        link = "/schedule" if project_id else None
    else:
        title = "Shift Notification"
        message = f"You have a shift notification for {project_name}"
        link = "/schedule" if project_id else None

    if notification_type in ("created", "updated"):
        notes_text = (shift_data.get("notes") or "").strip()
        if notes_text:
            if len(notes_text) > 180:
                notes_text = notes_text[:177].rstrip() + "..."
            message += f". Note: {notes_text}"
    
    payload = {
        "title": title,
        "message": message,
        "type": "shift",
        "read": False,
        "link": link,
        "metadata": {
            "notification_type": notification_type,
            "shift": shift_data,
        }
    }
    
    # Send push notification
    create_notification(db, user_id, "push", template_key, payload, timezone_str)
    
    # Send email notification
    create_notification(db, user_id, "email", template_key, payload, timezone_str)


def send_attendance_notification(
    db: Session,
    user_id: str,
    notification_type: str,  # "approved"|"rejected"|"pending"
    attendance_data: Dict,
    timezone_str: str = "America/Vancouver"
):
    """
    Send notification about attendance status changes.
    
    Args:
        db: Database session
        user_id: User ID to notify
        notification_type: Type of notification
        attendance_data: Attendance data for notification
        timezone_str: User's timezone
    """
    template_key = f"attendance_{notification_type}"
    payload = {
        "type": notification_type,
        "attendance": attendance_data,
    }
    
    # Send push notification
    create_notification(db, user_id, "push", template_key, payload, timezone_str)
    
    # Send email notification
    create_notification(db, user_id, "email", template_key, payload, timezone_str)




