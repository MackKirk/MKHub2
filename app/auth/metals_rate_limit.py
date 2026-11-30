"""Durable DB-backed rate limiting for MK Metals public and customer auth endpoints.

Uses PostgreSQL (or SQLite in dev/tests) via MetalsRateLimitEvent so limits hold across
multiple uvicorn workers and instances without requiring Redis.

Concurrency safety:
- On PostgreSQL, each check/update acquires a transaction-scoped advisory lock
  (pg_advisory_xact_lock) derived from a stable signed 64-bit SHA-256 key of bucket_key,
  then commits immediately (releasing the lock before any subsequent bucket is checked,
  preventing multi-bucket deadlocks).
- On SQLite (local/tests), a per-bucket in-process lock serializes concurrent threads
  around the durable DB read/write transaction.
"""
from __future__ import annotations

import hashlib
import math
import threading
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import HTTPException, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import settings
from ..models.models import MetalsRateLimitEvent

_SQLITE_LOCKS_GUARD = threading.Lock()
_SQLITE_BUCKET_LOCKS: dict[str, threading.Lock] = {}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def advisory_lock_key(bucket_key: str) -> int:
    """Derive a stable signed 64-bit PostgreSQL advisory lock key from bucket_key."""
    digest = hashlib.sha256(bucket_key.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], byteorder="big", signed=True)


def _sqlite_bucket_lock(bucket_key: str) -> threading.Lock:
    with _SQLITE_LOCKS_GUARD:
        lock = _SQLITE_BUCKET_LOCKS.get(bucket_key)
        if lock is None:
            # Bound memory in long-running dev/test processes
            if len(_SQLITE_BUCKET_LOCKS) > 4096:
                _SQLITE_BUCKET_LOCKS.clear()
            lock = threading.Lock()
            _SQLITE_BUCKET_LOCKS[bucket_key] = lock
        return lock


def _dialect_name(db: Session) -> str:
    bind = db.get_bind()
    return bind.dialect.name if bind is not None else ""


def _acquire_pg_bucket_lock(db: Session, bucket_key: str) -> None:
    if _dialect_name(db) == "postgresql":
        db.execute(
            text("SELECT pg_advisory_xact_lock(:lock_key)"),
            {"lock_key": advisory_lock_key(bucket_key)},
        )


def extract_client_ip(request: Request) -> str:
    """Safely determine client IP without trusting arbitrary spoofed left-most XFF entries.

    When TRUSTED_PROXY_COUNT > 0, select the right-most untrusted hop from X-Forwarded-For.
    When 0, ignore X-Forwarded-For and use request.client.host.
    """
    trusted_hops = max(0, int(getattr(settings, "trusted_proxy_count", 1) or 0))
    if trusted_hops > 0:
        xff = request.headers.get("x-forwarded-for") or ""
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        if hops:
            idx = max(0, len(hops) - trusted_hops)
            return hops[idx][:100]
    if request.client and request.client.host:
        return str(request.client.host).strip()[:100]
    return "unknown"


def _hash_part(value: str) -> str:
    norm = (value or "").strip().lower()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:24]


def _bucket(scope: str, *parts: str) -> str:
    hashed = ":".join(_hash_part(p) for p in parts)
    return f"metals:{scope}:{hashed}"


def check_and_record_hit(
    db: Session,
    bucket_key: str,
    *,
    max_hits: int,
    window_seconds: int,
    detail: str = "Too many requests. Please try again later.",
    now: Optional[datetime] = None,
    record: bool = True,
) -> None:
    """Enforce a sliding-window hit cap backed by metals_rate_limit_events.

    Acquires a per-bucket lock (pg_advisory_xact_lock on PostgreSQL; per-bucket mutex on
    SQLite) covering prune + count + insert, then commits so subsequent 400/401 responses
    cannot roll back the recorded hit and the lock is released immediately (deadlock-safe).
    """
    current = _ensure_utc(now) if now else _utcnow()
    cutoff = current - timedelta(seconds=window_seconds)
    dialect = _dialect_name(db)
    local_ctx = _sqlite_bucket_lock(bucket_key) if dialect == "sqlite" else nullcontext()

    with local_ctx:
        _acquire_pg_bucket_lock(db, bucket_key)

        # Prune expired rows for this bucket
        db.query(MetalsRateLimitEvent).filter(
            MetalsRateLimitEvent.bucket_key == bucket_key,
            MetalsRateLimitEvent.created_at < cutoff,
        ).delete(synchronize_session=False)

        rows = (
            db.query(MetalsRateLimitEvent.created_at)
            .filter(
                MetalsRateLimitEvent.bucket_key == bucket_key,
                MetalsRateLimitEvent.created_at >= cutoff,
            )
            .order_by(MetalsRateLimitEvent.created_at.asc())
            .all()
        )
        if len(rows) >= max_hits:
            oldest = _ensure_utc(rows[0][0])
            elapsed = (current - oldest).total_seconds()
            retry_after = max(1, int(math.ceil(window_seconds - elapsed)))
            db.commit()
            raise HTTPException(
                status_code=429,
                detail=detail,
                headers={"Retry-After": str(retry_after)},
            )

        if record:
            db.add(MetalsRateLimitEvent(bucket_key=bucket_key, created_at=current))
        db.commit()


def enforce_metals_login_rate_limit(
    db: Session, request: Request, email: str, *, now: Optional[datetime] = None
) -> None:
    ip = extract_client_ip(request)
    # Per-IP flood cap (counts every login attempt)
    check_and_record_hit(
        db,
        _bucket("login_ip", ip),
        max_hits=30,
        window_seconds=15 * 60,
        detail="Too many login attempts. Please try again later.",
        now=now,
        record=True,
    )
    # Check per-(ip, email) failure cap (recorded only on failed attempts)
    check_and_record_hit(
        db,
        _bucket("login_fail", ip, email),
        max_hits=5,
        window_seconds=15 * 60,
        detail="Too many login attempts. Please try again later.",
        now=now,
        record=False,
    )


def record_metals_login_failure(
    db: Session, request: Request, email: str, *, now: Optional[datetime] = None
) -> None:
    ip = extract_client_ip(request)
    bucket_key = _bucket("login_fail", ip, email)
    current = _ensure_utc(now) if now else _utcnow()
    dialect = _dialect_name(db)
    local_ctx = _sqlite_bucket_lock(bucket_key) if dialect == "sqlite" else nullcontext()
    with local_ctx:
        _acquire_pg_bucket_lock(db, bucket_key)
        db.add(MetalsRateLimitEvent(bucket_key=bucket_key, created_at=current))
        db.commit()


def clear_metals_login_failures(db: Session, request: Request, email: str) -> None:
    ip = extract_client_ip(request)
    bucket_key = _bucket("login_fail", ip, email)
    dialect = _dialect_name(db)
    local_ctx = _sqlite_bucket_lock(bucket_key) if dialect == "sqlite" else nullcontext()
    with local_ctx:
        _acquire_pg_bucket_lock(db, bucket_key)
        db.query(MetalsRateLimitEvent).filter(
            MetalsRateLimitEvent.bucket_key == bucket_key
        ).delete(synchronize_session=False)
        db.commit()


def enforce_metals_register_rate_limit(
    db: Session, request: Request, email: str, *, now: Optional[datetime] = None
) -> None:
    ip = extract_client_ip(request)
    check_and_record_hit(
        db,
        _bucket("register_ip", ip),
        max_hits=10,
        window_seconds=3600,
        detail="Too many registration attempts. Please try again later.",
        now=now,
    )
    check_and_record_hit(
        db,
        _bucket("register_email", email),
        max_hits=5,
        window_seconds=3600,
        detail="Too many registration attempts. Please try again later.",
        now=now,
    )


def enforce_metals_forgot_password_rate_limit(
    db: Session, request: Request, email: str, *, now: Optional[datetime] = None
) -> None:
    ip = extract_client_ip(request)
    check_and_record_hit(
        db,
        _bucket("forgot_ip", ip),
        max_hits=10,
        window_seconds=3600,
        detail="Too many password reset requests. Please try again later.",
        now=now,
    )
    check_and_record_hit(
        db,
        _bucket("forgot_email", email),
        max_hits=5,
        window_seconds=3600,
        detail="Too many password reset requests. Please try again later.",
        now=now,
    )


def enforce_metals_reset_password_rate_limit(
    db: Session, request: Request, *, now: Optional[datetime] = None
) -> None:
    ip = extract_client_ip(request)
    check_and_record_hit(
        db,
        _bucket("reset_pw_ip", ip),
        max_hits=15,
        window_seconds=15 * 60,
        detail="Too many password reset attempts. Please try again later.",
        now=now,
    )


def enforce_metals_verify_email_rate_limit(
    db: Session, request: Request, *, now: Optional[datetime] = None
) -> None:
    ip = extract_client_ip(request)
    check_and_record_hit(
        db,
        _bucket("verify_ip", ip),
        max_hits=20,
        window_seconds=15 * 60,
        detail="Too many verification attempts. Please try again later.",
        now=now,
    )


def enforce_metals_resend_verification_rate_limit(
    db: Session, request: Request, identifier: str, *, now: Optional[datetime] = None
) -> None:
    ip = extract_client_ip(request)
    # Per-IP hourly cap
    check_and_record_hit(
        db,
        _bucket("resend_ip", ip),
        max_hits=10,
        window_seconds=3600,
        detail="Too many verification email requests. Please try again later.",
        now=now,
    )
    # Short cooldown per account/email (1 per 60s)
    check_and_record_hit(
        db,
        _bucket("resend_cooldown", identifier),
        max_hits=1,
        window_seconds=60,
        detail="Please wait before requesting another verification email.",
        now=now,
    )
    # Hourly cap per account/email
    check_and_record_hit(
        db,
        _bucket("resend_id", identifier),
        max_hits=5,
        window_seconds=3600,
        detail="Too many verification email requests. Please try again later.",
        now=now,
    )


def enforce_metals_public_submission_rate_limit(
    db: Session, request: Request, *, now: Optional[datetime] = None
) -> None:
    ip = extract_client_ip(request)
    check_and_record_hit(
        db,
        _bucket("public_submit_ip", ip),
        max_hits=20,
        window_seconds=3600,
        detail="Too many requests. Please try again later.",
        now=now,
    )
