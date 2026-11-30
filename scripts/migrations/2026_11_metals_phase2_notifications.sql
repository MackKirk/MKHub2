-- MK Metals Phase 2: Durable Email Notification Outbox Migration
-- Target: PostgreSQL 14+ (idempotent, additive, safe for live data)
-- Prerequisite: 2026_11_metals_phase1_security must already be applied.
-- Note: Do NOT run automatically against a shared DB without explicit deployment approval.

SET LOCAL lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS schema_migrations (
    version VARCHAR(120) PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS metals_notification_outbox (
    id UUID PRIMARY KEY,
    submission_id UUID NOT NULL REFERENCES metals_website_submissions(id) ON DELETE CASCADE,
    notification_type VARCHAR(40) NOT NULL,
    idempotency_key VARCHAR(200) NOT NULL UNIQUE,
    recipient_scope VARCHAR(20) NOT NULL DEFAULT 'customer',
    recipient_count INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    locked_at TIMESTAMPTZ NULL,
    locked_by VARCHAR(120) NULL,
    payload JSON NULL,
    last_error VARCHAR(500) NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    sent_at TIMESTAMPTZ NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_metals_notification_outbox_submission_id
    ON metals_notification_outbox (submission_id);

CREATE INDEX IF NOT EXISTS ix_metals_notification_outbox_status
    ON metals_notification_outbox (status);

CREATE INDEX IF NOT EXISTS ix_metals_notification_outbox_next_attempt_at
    ON metals_notification_outbox (next_attempt_at);

CREATE INDEX IF NOT EXISTS idx_metals_outbox_due
    ON metals_notification_outbox (status, next_attempt_at);

CREATE INDEX IF NOT EXISTS idx_metals_outbox_locked
    ON metals_notification_outbox (status, locked_at);

INSERT INTO schema_migrations (version, applied_at)
VALUES ('2026_11_metals_phase2_notifications', NOW())
ON CONFLICT (version) DO NOTHING;
