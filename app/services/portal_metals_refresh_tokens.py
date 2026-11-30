"""Persisted refresh tokens for Mack Kirk Metals website users."""
from __future__ import annotations

import threading
import uuid
from contextlib import nullcontext
from datetime import datetime, timezone
from typing import Optional

import jwt
from fastapi import HTTPException
from sqlalchemy import delete
from sqlalchemy.orm import Session

from ..auth.metals_portal_security import (
    METALS_PORTAL_PRINCIPAL,
    create_metals_access_token,
    create_metals_refresh_token,
    metals_user_session_version,
)
from ..config import settings
from ..models.models import PortalMetalsRefreshToken, PortalMetalsUser

_SQLITE_REFRESH_LOCK_GUARD = threading.Lock()
_SQLITE_REFRESH_LOCKS: dict[str, threading.Lock] = {}


def _sqlite_jti_lock(jti: str) -> threading.Lock:
    with _SQLITE_REFRESH_LOCK_GUARD:
        lock = _SQLITE_REFRESH_LOCKS.get(jti)
        if lock is None:
            if len(_SQLITE_REFRESH_LOCKS) > 4096:
                _SQLITE_REFRESH_LOCKS.clear()
            lock = threading.Lock()
            _SQLITE_REFRESH_LOCKS[jti] = lock
        return lock


def _dialect_name(db: Session) -> str:
    bind = db.get_bind()
    return bind.dialect.name if bind is not None else ""


def _decode_metals_refresh(token: str) -> dict:
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")


def parse_metals_refresh_claims(token: str) -> tuple[uuid.UUID, str]:
    """Decode and strictly validate a Metals portal refresh JWT, returning (user_id, jti)."""
    p = _decode_metals_refresh(token)
    if p.get("type") != "metals_portal_refresh" or p.get("principal") != METALS_PORTAL_PRINCIPAL:
        raise HTTPException(status_code=400, detail="Invalid refresh token")
    jti = str(p.get("jti") or "").strip()
    if not jti:
        raise HTTPException(status_code=400, detail="Invalid refresh token")
    try:
        uid = uuid.UUID(str(p.get("sub")))
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid refresh token")
    return uid, jti


def clear_metals_refresh_tokens(db: Session, metals_user_id: uuid.UUID) -> None:
    db.query(PortalMetalsRefreshToken).filter(
        PortalMetalsRefreshToken.metals_user_id == metals_user_id
    ).delete(synchronize_session=False)


def prune_expired_metals_refresh_tokens(db: Session, metals_user_id: uuid.UUID) -> None:
    """Remove expired refresh tokens for a user while keeping active multi-device sessions."""
    now = datetime.now(timezone.utc)
    db.query(PortalMetalsRefreshToken).filter(
        PortalMetalsRefreshToken.metals_user_id == metals_user_id,
        PortalMetalsRefreshToken.expires_at < now,
    ).delete(synchronize_session=False)


def persist_metals_refresh_token(db: Session, metals_user_id: uuid.UUID, refresh_token_jwt: str) -> None:
    uid, jti = parse_metals_refresh_claims(refresh_token_jwt)
    if uid != metals_user_id:
        raise HTTPException(status_code=400, detail="Invalid refresh token")
    p = _decode_metals_refresh(refresh_token_jwt)
    exp_ts = p.get("exp")
    exp = datetime.fromtimestamp(int(exp_ts), tz=timezone.utc)
    db.add(PortalMetalsRefreshToken(metals_user_id=metals_user_id, jti=jti, expires_at=exp))


def revoke_single_metals_refresh_token(
    db: Session,
    refresh_jwt: str,
    *,
    expected_user_id: Optional[uuid.UUID] = None,
) -> Optional[uuid.UUID]:
    """Validate and revoke a single refresh token without affecting other devices or other users.

    Returns the owning user UUID if a persisted refresh token row was deleted, else None.
    """
    try:
        uid, jti = parse_metals_refresh_claims(refresh_jwt)
    except HTTPException:
        return None
    if expected_user_id is not None and uid != expected_user_id:
        # Never allow one user's logout call to revoke another customer's refresh token.
        return None
    deleted = (
        db.query(PortalMetalsRefreshToken)
        .filter(
            PortalMetalsRefreshToken.jti == jti,
            PortalMetalsRefreshToken.metals_user_id == uid,
        )
        .delete(synchronize_session=False)
    )
    db.commit()
    return uid if deleted else None


def validate_and_rotate_metals_refresh(db: Session, old_jwt: str) -> tuple[str, str]:
    """Atomically consume old refresh token and rotate to a fresh (access, refresh) pair.

    Uses atomic DELETE ... RETURNING so concurrent refresh requests with the same token
    cannot both succeed (PostgreSQL row-locks atomically; SQLite serialized per JTI).
    """
    uid, jti = parse_metals_refresh_claims(old_jwt)
    local_ctx = _sqlite_jti_lock(jti) if _dialect_name(db) == "sqlite" else nullcontext()

    with local_ctx:
        stmt = (
            delete(PortalMetalsRefreshToken)
            .where(
                PortalMetalsRefreshToken.jti == jti,
                PortalMetalsRefreshToken.metals_user_id == uid,
            )
            .returning(PortalMetalsRefreshToken.expires_at)
        )
        row = db.execute(stmt).first()
        if row is None:
            db.rollback()
            raise HTTPException(status_code=401, detail="Refresh token invalid or revoked")

        now = datetime.now(timezone.utc)
        exp = row[0]
        if exp is not None and exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp is not None and exp < now:
            db.commit()
            raise HTTPException(status_code=401, detail="Token expired")

        user = db.query(PortalMetalsUser).filter(PortalMetalsUser.id == uid).first()
        if user is None or not user.is_active:
            db.commit()
            raise HTTPException(status_code=401, detail="Refresh token invalid or revoked")

        access = create_metals_access_token(str(uid), session_version=metals_user_session_version(user))
        new_refresh = create_metals_refresh_token(str(uid))
        persist_metals_refresh_token(db, uid, new_refresh)
        db.commit()
        return access, new_refresh


def bump_metals_session_and_revoke(
    db: Session, metals_user_id: uuid.UUID, refresh_jwt: str | None = None
) -> None:
    """Revoke ALL sessions for metals_user_id (used on password reset and full logout)."""
    user = db.query(PortalMetalsUser).filter(PortalMetalsUser.id == metals_user_id).first()
    if user:
        user.session_version = int(getattr(user, "session_version", 0) or 0) + 1
    clear_metals_refresh_tokens(db, metals_user_id)
    if refresh_jwt:
        try:
            uid, jti = parse_metals_refresh_claims(refresh_jwt)
            if uid == metals_user_id:
                db.query(PortalMetalsRefreshToken).filter(
                    PortalMetalsRefreshToken.jti == jti,
                    PortalMetalsRefreshToken.metals_user_id == metals_user_id,
                ).delete(synchronize_session=False)
        except Exception:
            pass
    db.commit()
