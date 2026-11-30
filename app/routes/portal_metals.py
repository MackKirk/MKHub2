"""Portal APIs for MK Metals website customer accounts (isolated from Hub portal)."""
from __future__ import annotations

import hashlib
import html
import logging
import re
import secrets
import smtplib
import threading
import uuid
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..auth.metals_portal_security import (
    METALS_PORTAL_PRINCIPAL,
    create_metals_access_token,
    create_metals_refresh_token,
    get_current_metals_portal_user,
    get_optional_metals_portal_user,
    get_password_hash,
    http_bearer,
    metals_user_session_version,
    verify_password,
)
from ..auth.metals_rate_limit import (
    clear_metals_login_failures,
    enforce_metals_forgot_password_rate_limit,
    enforce_metals_login_rate_limit,
    enforce_metals_register_rate_limit,
    enforce_metals_resend_verification_rate_limit,
    enforce_metals_reset_password_rate_limit,
    enforce_metals_verify_email_rate_limit,
    record_metals_login_failure,
)
from ..config import settings
from ..db import get_db
from ..models.models import (
    FileObject,
    MetalsWebsiteSubmission,
    MetalsWebsiteSubmissionFile,
    PortalMetalsEmailVerification,
    PortalMetalsPasswordReset,
    PortalMetalsUser,
)
from ..services.file_object_read import read_file_object_bytes
from ..services.metals_website import (
    claim_submissions_for_user,
    normalize_email,
    serialize_submission,
    submission_query,
)
from ..services.portal_metals_refresh_tokens import (
    bump_metals_session_and_revoke,
    persist_metals_refresh_token,
    prune_expired_metals_refresh_tokens,
    revoke_single_metals_refresh_token,
    validate_and_rotate_metals_refresh,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/portal/metals", tags=["portal-metals"])

EMAIL_VERIFICATION_TTL_HOURS = 24
SMTP_TIMEOUT_SECONDS = 15
_FILENAME_UNSAFE_RE = re.compile(r"[^A-Za-z0-9._ -]+")

_SQLITE_TOKEN_LOCK_GUARD = threading.Lock()
_SQLITE_TOKEN_LOCKS: dict[str, threading.Lock] = {}


def _sqlite_token_lock(key: str) -> threading.Lock:
    with _SQLITE_TOKEN_LOCK_GUARD:
        lock = _SQLITE_TOKEN_LOCKS.get(key)
        if lock is None:
            if len(_SQLITE_TOKEN_LOCKS) > 4096:
                _SQLITE_TOKEN_LOCKS.clear()
            lock = threading.Lock()
            _SQLITE_TOKEN_LOCKS[key] = lock
        return lock


def _is_sqlite(db: Session) -> bool:
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "sqlite"


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8)
    name: str = Field(min_length=1)
    company_name: Optional[str] = None
    phone: Optional[str] = None

    @field_validator("name")
    @classmethod
    def _name_trim(cls, v: str) -> str:
        name = (v or "").strip()
        if not name:
            raise ValueError("Name is required")
        return name


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=1)
    new_password: str = Field(min_length=8)


class VerifyEmailRequest(BaseModel):
    token: str = Field(min_length=1)


class ResendVerificationRequest(BaseModel):
    email: Optional[EmailStr] = None


class RefreshRequest(BaseModel):
    refresh_token: str = ""


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    email_verified: bool = False


def _metals_website_base_url() -> str:
    custom = (settings.metals_website_public_url or "").strip().rstrip("/")
    if custom:
        return custom
    return f"{settings.public_base_url.rstrip('/')}/website"


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256((raw_token or "").encode("utf-8")).hexdigest()


def _safe_download_filename(name: Optional[str], fallback: str = "attachment") -> str:
    cleaned = _FILENAME_UNSAFE_RE.sub("_", (name or "").strip()).strip(". ")
    return (cleaned or fallback)[:200]


def _send_metals_email(*, to_email: str, subject: str, text_content: str, html_content: str, log_tag: str) -> bool:
    if not settings.smtp_host or not settings.mail_from:
        logger.warning("%s_skipped: SMTP_HOST or MAIL_FROM not configured", log_tag)
        return False
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = settings.mail_from
    msg["To"] = to_email
    msg.attach(MIMEText(text_content, "plain"))
    msg.attach(MIMEText(html_content, "html"))
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=SMTP_TIMEOUT_SECONDS) as s:
            if settings.smtp_tls:
                s.starttls()
            if settings.smtp_username and settings.smtp_password:
                s.login(settings.smtp_username, settings.smtp_password)
            s.send_message(msg)
        logger.info("%s_sent", log_tag)
        return True
    except Exception:
        logger.exception("%s_failed", log_tag)
        return False


def _send_metals_password_reset_email(*, to_email: str, reset_link: str) -> bool:
    subject = "Reset your Mack Kirk Metals password"
    safe_link = html.escape(reset_link, quote=True)
    text_content = f"""Password Reset Request

You requested to reset your password for Mack Kirk Metals.

Open this link to choose a new password:
{reset_link}

This link expires in 1 hour. If you did not request a reset, you can ignore this email.

Mack Kirk Metals
"""
    html_content = f"""<!DOCTYPE html>
<html><body style="font-family:sans-serif;line-height:1.5;color:#1c1e22">
  <p>You requested to reset your password for <strong>Mack Kirk Metals</strong>.</p>
  <p><a href="{safe_link}" style="display:inline-block;padding:10px 16px;background:#d11616;color:#fff;text-decoration:none;border-radius:4px">Reset password</a></p>
  <p style="font-size:13px;color:#555">Or paste this link into your browser:<br/>{safe_link}</p>
  <p style="font-size:13px;color:#555">This link expires in 1 hour. If you did not request a reset, ignore this email.</p>
</body></html>"""
    return _send_metals_email(
        to_email=to_email,
        subject=subject,
        text_content=text_content,
        html_content=html_content,
        log_tag="metals_password_reset_email",
    )


def _send_metals_verification_email(*, to_email: str, verify_link: str) -> bool:
    subject = "Verify your Mack Kirk Metals email"
    safe_link = html.escape(verify_link, quote=True)
    text_content = f"""Verify your email address

Please verify your email address for your Mack Kirk Metals account.

Open this link to confirm your email:
{verify_link}

This link expires in {EMAIL_VERIFICATION_TTL_HOURS} hours. If you did not create an account, you can ignore this email.

Mack Kirk Metals
"""
    html_content = f"""<!DOCTYPE html>
<html><body style="font-family:sans-serif;line-height:1.5;color:#1c1e22">
  <p>Please verify your email address for your <strong>Mack Kirk Metals</strong> account.</p>
  <p><a href="{safe_link}" style="display:inline-block;padding:10px 16px;background:#d11616;color:#fff;text-decoration:none;border-radius:4px">Verify email</a></p>
  <p style="font-size:13px;color:#555">Or paste this link into your browser:<br/>{safe_link}</p>
  <p style="font-size:13px;color:#555">This link expires in {EMAIL_VERIFICATION_TTL_HOURS} hours. If you did not create this account, ignore this email.</p>
</body></html>"""
    return _send_metals_email(
        to_email=to_email,
        subject=subject,
        text_content=text_content,
        html_content=html_content,
        log_tag="metals_email_verification",
    )


def _prepare_verification_link(db: Session, user: PortalMetalsUser) -> str:
    """Invalidate prior unused tokens for this user and stage a new SHA-256 hashed token row.

    Callers MUST commit the DB transaction before sending the returned verification link.
    """
    now_utc = datetime.now(timezone.utc)
    db.query(PortalMetalsEmailVerification).filter(
        PortalMetalsEmailVerification.metals_user_id == user.id,
        PortalMetalsEmailVerification.used_at.is_(None),
    ).update({"used_at": now_utc}, synchronize_session=False)

    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_token(raw_token)
    db.add(
        PortalMetalsEmailVerification(
            metals_user_id=user.id,
            token_hash=token_hash,
            expires_at=now_utc + timedelta(hours=EMAIL_VERIFICATION_TTL_HOURS),
            created_at=now_utc,
        )
    )
    db.flush()
    return f"{_metals_website_base_url()}/verify-email?token={raw_token}"


def _issue_tokens(db: Session, user: PortalMetalsUser) -> TokenResponse:
    access = create_metals_access_token(str(user.id), session_version=metals_user_session_version(user))
    refresh = create_metals_refresh_token(str(user.id))
    prune_expired_metals_refresh_tokens(db, user.id)
    persist_metals_refresh_token(db, user.id, refresh)
    db.commit()
    return TokenResponse(
        access_token=access,
        refresh_token=refresh,
        email_verified=user.email_verified_at is not None,
    )


def _serialize_me(user: PortalMetalsUser) -> dict:
    return {
        "id": str(user.id),
        "email": user.email,
        "name": user.name,
        "email_verified": user.email_verified_at is not None,
        "email_verified_at": user.email_verified_at.isoformat() if user.email_verified_at else None,
        # Individual ownership only in Phase 1 (no automatic company-wide sharing)
        "memberships": [],
    }


@router.post("/auth/register", response_model=TokenResponse)
def register(req: RegisterRequest, request: Request, db: Session = Depends(get_db)):
    email = normalize_email(str(req.email))
    enforce_metals_register_rate_limit(db, request, email)

    existing = db.query(PortalMetalsUser).filter(func.lower(PortalMetalsUser.email) == email).first()
    if existing:
        raise HTTPException(
            status_code=400,
            detail="An account with this email already exists. Please sign in.",
        )

    name = req.name.strip()
    now_utc = datetime.now(timezone.utc)
    user = PortalMetalsUser(
        email=email,
        password_hash=get_password_hash(req.password),
        name=name,
        is_active=True,
        email_verified_at=None,
        created_at=now_utc,
        last_login_at=now_utc,
    )
    db.add(user)
    db.flush()

    # Do NOT link to existing MetalsClient or claim guest submissions before email verification.
    verify_link = _prepare_verification_link(db, user)
    # Commit user, verification token hash, and refresh token BEFORE SMTP network I/O.
    token_resp = _issue_tokens(db, user)
    _send_metals_verification_email(to_email=email, verify_link=verify_link)
    return token_resp


@router.post("/auth/verify-email")
def verify_email(req: VerifyEmailRequest, request: Request, db: Session = Depends(get_db)):
    enforce_metals_verify_email_rate_limit(db, request)

    token_hash = _hash_token(req.token.strip())
    local_ctx = _sqlite_token_lock(f"verify:{token_hash}") if _is_sqlite(db) else nullcontext()
    with local_ctx:
        rec = (
            db.query(PortalMetalsEmailVerification)
            .filter(PortalMetalsEmailVerification.token_hash == token_hash)
            .first()
        )
        if not rec:
            raise HTTPException(status_code=400, detail="Invalid or expired verification link")

        now_utc = datetime.now(timezone.utc)
        expires_at = rec.expires_at
        if expires_at and expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if rec.used_at is not None or (expires_at and expires_at < now_utc):
            raise HTTPException(status_code=400, detail="Invalid or expired verification link")

        user = db.query(PortalMetalsUser).filter(PortalMetalsUser.id == rec.metals_user_id).first()
        if not user or not user.is_active:
            raise HTTPException(status_code=400, detail="Invalid or expired verification link")

        # Atomic single-use claim so simultaneous verification requests cannot both succeed
        claimed_token = (
            db.query(PortalMetalsEmailVerification)
            .filter(
                PortalMetalsEmailVerification.id == rec.id,
                PortalMetalsEmailVerification.used_at.is_(None),
            )
            .update({"used_at": now_utc}, synchronize_session=False)
        )
        if claimed_token != 1:
            db.rollback()
            raise HTTPException(status_code=400, detail="Invalid or expired verification link")

        db.query(PortalMetalsEmailVerification).filter(
            PortalMetalsEmailVerification.metals_user_id == user.id,
            PortalMetalsEmailVerification.used_at.is_(None),
        ).update({"used_at": now_utc}, synchronize_session=False)

        if user.email_verified_at is None:
            user.email_verified_at = now_utc

        claimed = claim_submissions_for_user(db, user)
        db.commit()
        return {
            "status": "ok",
            "email_verified": True,
            "claimed_count": claimed,
        }


@router.post("/auth/resend-verification")
def resend_verification(
    request: Request,
    req: Optional[ResendVerificationRequest] = Body(default=None),
    db: Session = Depends(get_db),
    portal_user: Optional[PortalMetalsUser] = Depends(get_optional_metals_portal_user),
):
    """Send a fresh verification email if the account exists and is not yet verified.

    Always returns ok to prevent email enumeration.
    """
    target_email = (
        normalize_email(portal_user.email)
        if portal_user
        else normalize_email(str(req.email)) if (req and req.email) else ""
    )
    if not target_email:
        raise HTTPException(status_code=400, detail="Email is required")

    enforce_metals_resend_verification_rate_limit(db, request, target_email)

    user = (
        portal_user
        if portal_user
        else db.query(PortalMetalsUser).filter(func.lower(PortalMetalsUser.email) == target_email).first()
    )
    if user and user.is_active and user.email_verified_at is None:
        verify_link = _prepare_verification_link(db, user)
        # Commit verification token hash BEFORE SMTP network I/O
        db.commit()
        _send_metals_verification_email(to_email=user.email, verify_link=verify_link)
    return {"status": "ok"}


@router.post("/auth/forgot-password")
def forgot_password(req: ForgotPasswordRequest, request: Request, db: Session = Depends(get_db)):
    """Always returns ok to avoid email enumeration."""
    email = normalize_email(str(req.email))
    enforce_metals_forgot_password_rate_limit(db, request, email)

    user = db.query(PortalMetalsUser).filter(func.lower(PortalMetalsUser.email) == email).first()
    if user and user.is_active:
        now_utc = datetime.now(timezone.utc)
        # Invalidate prior unused reset tokens for this user
        db.query(PortalMetalsPasswordReset).filter(
            PortalMetalsPasswordReset.metals_user_id == user.id,
            PortalMetalsPasswordReset.used_at.is_(None),
        ).update({"used_at": now_utc}, synchronize_session=False)

        raw_token = secrets.token_urlsafe(32)
        db.add(
            PortalMetalsPasswordReset(
                metals_user_id=user.id,
                token=None,
                token_hash=_hash_token(raw_token),
                expires_at=now_utc + timedelta(hours=1),
            )
        )
        # Commit BEFORE SMTP network I/O
        db.commit()
        link = f"{_metals_website_base_url()}/reset-password?token={raw_token}"
        _send_metals_password_reset_email(to_email=user.email, reset_link=link)
    return {"status": "ok"}


@router.post("/auth/reset-password")
def reset_password(req: ResetPasswordRequest, request: Request, db: Session = Depends(get_db)):
    enforce_metals_reset_password_rate_limit(db, request)

    token_hash = _hash_token(req.token.strip())
    local_ctx = _sqlite_token_lock(f"reset:{token_hash}") if _is_sqlite(db) else nullcontext()
    with local_ctx:
        pr = (
            db.query(PortalMetalsPasswordReset)
            .filter(PortalMetalsPasswordReset.token_hash == token_hash)
            .first()
        )
        if not pr:
            raise HTTPException(status_code=400, detail="Invalid or expired token")
        now_utc = datetime.now(timezone.utc)
        expires_at = pr.expires_at
        if expires_at and expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        used_at = pr.used_at
        if used_at and used_at.tzinfo is None:
            used_at = used_at.replace(tzinfo=timezone.utc)
        if used_at is not None or (expires_at and expires_at < now_utc):
            raise HTTPException(status_code=400, detail="Invalid or expired token")

        user = db.query(PortalMetalsUser).filter(PortalMetalsUser.id == pr.metals_user_id).first()
        if not user or not user.is_active:
            raise HTTPException(status_code=400, detail="Invalid or expired token")

        # Atomic single-use claim so concurrent reset requests with the same token cannot both succeed
        claimed_rows = (
            db.query(PortalMetalsPasswordReset)
            .filter(
                PortalMetalsPasswordReset.id == pr.id,
                PortalMetalsPasswordReset.used_at.is_(None),
            )
            .update({"used_at": now_utc}, synchronize_session=False)
        )
        if claimed_rows != 1:
            db.rollback()
            raise HTTPException(status_code=400, detail="Invalid or expired token")

        # Invalidate any other unused reset tokens for this user
        db.query(PortalMetalsPasswordReset).filter(
            PortalMetalsPasswordReset.metals_user_id == user.id,
            PortalMetalsPasswordReset.used_at.is_(None),
        ).update({"used_at": now_utc}, synchronize_session=False)

        user.password_hash = get_password_hash(req.new_password)
        # Revokes all active sessions across all devices and commits
        bump_metals_session_and_revoke(db, user.id, None)
        return {"status": "ok"}


@router.post("/auth/login", response_model=TokenResponse)
def login(req: LoginRequest, request: Request, db: Session = Depends(get_db)):
    email = normalize_email(str(req.email))
    enforce_metals_login_rate_limit(db, request, email)

    user = db.query(PortalMetalsUser).filter(func.lower(PortalMetalsUser.email) == email).first()
    if not user or not verify_password(req.password, user.password_hash):
        record_metals_login_failure(db, request, email)
        raise HTTPException(status_code=400, detail="Incorrect email or password")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account deactivated")

    clear_metals_login_failures(db, request, email)
    user.last_login_at = datetime.now(timezone.utc)
    return _issue_tokens(db, user)


@router.post("/auth/refresh", response_model=TokenResponse)
def refresh(req: RefreshRequest, db: Session = Depends(get_db)):
    access, refresh_tok = validate_and_rotate_metals_refresh(db, req.refresh_token)
    email_verified = False
    try:
        from ..auth.security import decode_token

        payload = decode_token(access)
        uid = uuid.UUID(str(payload.get("sub")))
        user = db.query(PortalMetalsUser).filter(PortalMetalsUser.id == uid).first()
        if user:
            email_verified = user.email_verified_at is not None
    except Exception:
        pass
    return TokenResponse(access_token=access, refresh_token=refresh_tok, email_verified=email_verified)


@router.post("/auth/logout")
def logout(
    req: RefreshRequest,
    db: Session = Depends(get_db),
    creds: Optional[HTTPAuthorizationCredentials] = Depends(http_bearer),
):
    """Revoke the current device session safely, even if the access token has already expired.

    - Validates principal (metals_portal) and token type.
    - When a valid refresh_token is supplied, revokes ONLY that refresh token (preserving other devices)
      and refuses to revoke a token belonging to a different user than the Bearer access token.
    - When no refresh_token is supplied but a valid Bearer access token is present, revokes all sessions
      for that user via session_version bump.
    """
    access_user_id: Optional[uuid.UUID] = None
    if creds and creds.credentials:
        try:
            from ..auth.security import decode_token

            payload = decode_token(creds.credentials)
            if (
                payload.get("principal") == METALS_PORTAL_PRINCIPAL
                and payload.get("type") not in ("refresh", "portal_refresh", "metals_portal_refresh")
            ):
                access_user_id = uuid.UUID(str(payload.get("sub")))
        except Exception:
            access_user_id = None

    refresh_tok = (req.refresh_token or "").strip()
    if refresh_tok:
        # Works both when access token is valid (enforcing sub match) AND when access token is expired/omitted.
        revoke_single_metals_refresh_token(db, refresh_tok, expected_user_id=access_user_id)
    elif access_user_id is not None:
        # No refresh token provided: fall back to revoking all sessions for the authenticated user.
        bump_metals_session_and_revoke(db, access_user_id, None)
    return {"ok": True}


@router.get("/me")
def me(
    user: PortalMetalsUser = Depends(get_current_metals_portal_user),
    db: Session = Depends(get_db),
):
    data = _serialize_me(user)
    # Strictly derive optional prefill contact fields only from this user's own latest submission.
    latest = (
        db.query(MetalsWebsiteSubmission)
        .filter(MetalsWebsiteSubmission.metals_user_id == user.id)
        .order_by(MetalsWebsiteSubmission.created_at.desc())
        .first()
    )
    data["company_name"] = (latest.company_name or "").strip() if latest and latest.company_name else None
    data["phone"] = (latest.contact_phone or "").strip() if latest and latest.contact_phone else None
    return data


@router.get("/submissions")
def list_submissions(
    kind: Optional[str] = None,
    status: Optional[str] = None,
    user: PortalMetalsUser = Depends(get_current_metals_portal_user),
    db: Session = Depends(get_db),
):
    # Strict individual ownership only: never expose company-wide or unclaimed email-only rows.
    q = submission_query(db).filter(MetalsWebsiteSubmission.metals_user_id == user.id)
    if kind:
        q = q.filter(MetalsWebsiteSubmission.kind == kind)
    if status:
        q = q.filter(MetalsWebsiteSubmission.status == status)
    rows = q.order_by(MetalsWebsiteSubmission.created_at.desc()).limit(200).all()
    return {"items": [serialize_submission(r) for r in rows], "total": len(rows)}


@router.get("/submissions/{submission_id}")
def get_submission(
    submission_id: str,
    user: PortalMetalsUser = Depends(get_current_metals_portal_user),
    db: Session = Depends(get_db),
):
    try:
        sid = uuid.UUID(submission_id)
    except Exception:
        raise HTTPException(status_code=404, detail="Not found")
    row = (
        submission_query(db)
        .filter(
            MetalsWebsiteSubmission.id == sid,
            MetalsWebsiteSubmission.metals_user_id == user.id,
        )
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Not found")
    return serialize_submission(row)


@router.get("/submissions/{submission_id}/files/{file_id}")
def download_submission_file(
    submission_id: str,
    file_id: str,
    user: PortalMetalsUser = Depends(get_current_metals_portal_user),
    db: Session = Depends(get_db),
):
    """Authenticated download of an attachment belonging to the customer's own submission."""
    try:
        sid = uuid.UUID(submission_id)
        fid = uuid.UUID(file_id)
    except Exception:
        raise HTTPException(status_code=404, detail="Not found")

    sub = (
        db.query(MetalsWebsiteSubmission)
        .filter(
            MetalsWebsiteSubmission.id == sid,
            MetalsWebsiteSubmission.metals_user_id == user.id,
        )
        .first()
    )
    if not sub:
        raise HTTPException(status_code=404, detail="Not found")

    sub_file = (
        db.query(MetalsWebsiteSubmissionFile)
        .filter(
            MetalsWebsiteSubmissionFile.id == fid,
            MetalsWebsiteSubmissionFile.submission_id == sub.id,
        )
        .first()
    )
    if not sub_file:
        raise HTTPException(status_code=404, detail="Not found")

    fo = db.query(FileObject).filter(FileObject.id == sub_file.file_object_id).first()
    if not fo:
        raise HTTPException(status_code=404, detail="Not found")

    data = read_file_object_bytes(fo)
    if data is None:
        raise HTTPException(status_code=404, detail="File not found in storage")

    filename = _safe_download_filename(sub_file.original_name, fallback=f"file-{sub_file.id}")
    return Response(
        content=data,
        media_type=fo.content_type or "application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )
