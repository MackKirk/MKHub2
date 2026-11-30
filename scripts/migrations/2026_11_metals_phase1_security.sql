-- MK Metals Phase 1: Security, Stability & Reliability Migration (PostgreSQL)
-- Version: 2026_11_metals_phase1_security
-- Safe & idempotent:
--   * Runs inside a single transaction with a bounded lock_timeout (5s).
--   * Preserves all existing customer accounts, submissions (MKE/MKO), memberships, and quotes.
--   * Does NOT silently auto-verify legacy portal_metals_users.
--   * Transitions portal_metals_password_resets to SHA-256 token_hash storage and explicitly
--     invalidates/scrubs any outstanding legacy plaintext reset tokens (1-hour TTL).

SET LOCAL lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS schema_migrations (
  version VARCHAR(128) PRIMARY KEY,
  applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 1. Email verification timestamp on portal_metals_users (NULL for legacy accounts until verified)
ALTER TABLE portal_metals_users
  ADD COLUMN IF NOT EXISTS email_verified_at TIMESTAMPTZ NULL;

-- 2. Single-use hashed email verification tokens
CREATE TABLE IF NOT EXISTS portal_metals_email_verifications (
  id UUID PRIMARY KEY,
  metals_user_id UUID NOT NULL REFERENCES portal_metals_users(id) ON DELETE CASCADE,
  token_hash VARCHAR(64) NOT NULL UNIQUE,
  expires_at TIMESTAMPTZ NOT NULL,
  used_at TIMESTAMPTZ NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_portal_metals_email_verifications_metals_user_id
  ON portal_metals_email_verifications (metals_user_id);

-- 3. Hash-based password reset token storage (explicit invalidation & scrubbing of legacy plaintext tokens)
ALTER TABLE portal_metals_password_resets
  ADD COLUMN IF NOT EXISTS token_hash VARCHAR(64) NULL;

DO $$
BEGIN
  IF EXISTS (
    SELECT 1
    FROM information_schema.columns
    WHERE table_schema = current_schema()
      AND table_name = 'portal_metals_password_resets'
      AND column_name = 'token'
      AND is_nullable = 'NO'
  ) THEN
    ALTER TABLE portal_metals_password_resets ALTER COLUMN token DROP NOT NULL;
  END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS ix_portal_metals_password_resets_token_hash
  ON portal_metals_password_resets (token_hash);

-- Explicit policy: invalidate and scrub any legacy plaintext reset tokens at rest (users can request a fresh link)
UPDATE portal_metals_password_resets
SET used_at = COALESCE(used_at, NOW()),
    token = NULL
WHERE token IS NOT NULL;

-- 4. Atomic submission sequence counters (MKE/MKO per year)
CREATE TABLE IF NOT EXISTS metals_submission_counters (
  prefix VARCHAR(10) NOT NULL,
  year INTEGER NOT NULL,
  last_number INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (prefix, year)
);

-- Seed counters from existing submissions without lowering or resetting any sequence.
-- Suffix is bounded to 1..9 digits so malformed codes cannot overflow INTEGER.
INSERT INTO metals_submission_counters (prefix, year, last_number)
SELECT
  split_part(submission_code, '-', 1) AS prefix,
  CAST(split_part(submission_code, '-', 2) AS INTEGER) AS year,
  MAX(CAST(split_part(submission_code, '-', 3) AS INTEGER)) AS last_number
FROM metals_website_submissions
WHERE submission_code ~ '^(MKE|MKO)-[0-9]{4}-[0-9]{1,9}$'
GROUP BY 1, 2
ON CONFLICT (prefix, year) DO UPDATE
SET last_number = GREATEST(metals_submission_counters.last_number, EXCLUDED.last_number);

-- 5. Durable rate limit hit events
CREATE TABLE IF NOT EXISTS metals_rate_limit_events (
  id UUID PRIMARY KEY,
  bucket_key VARCHAR(255) NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_metals_rate_limit_events_bucket_key
  ON metals_rate_limit_events (bucket_key);
CREATE INDEX IF NOT EXISTS idx_metals_rate_limit_bucket_created
  ON metals_rate_limit_events (bucket_key, created_at);

-- 6. Widen quotes.order_number from VARCHAR(20) to VARCHAR(50) to match quotes.code
DO $$
BEGIN
  IF EXISTS (
    SELECT 1
    FROM information_schema.columns
    WHERE table_schema = current_schema()
      AND table_name = 'quotes'
      AND column_name = 'order_number'
      AND (character_maximum_length IS NOT NULL AND character_maximum_length < 50)
  ) THEN
    ALTER TABLE quotes ALTER COLUMN order_number TYPE VARCHAR(50);
  END IF;
END $$;

INSERT INTO schema_migrations (version)
VALUES ('2026_11_metals_phase1_security')
ON CONFLICT (version) DO NOTHING;
