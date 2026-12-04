-- Canonical MK Metals UOMs (system-managed).
-- Idempotent: upserts the fixed set and deactivates any other codes.

INSERT INTO metals_uoms (id, code, label, symbol, sort_index, is_active, created_at, updated_at)
VALUES
    (gen_random_uuid(), 'ea', 'Each', 'ea', 10, TRUE, NOW(), NOW()),
    (gen_random_uuid(), 'pc', 'Piece', 'pc', 20, TRUE, NOW(), NOW()),
    (gen_random_uuid(), 'in', 'Inch', 'in', 30, TRUE, NOW(), NOW()),
    (gen_random_uuid(), 'ft', 'Foot', 'ft', 40, TRUE, NOW(), NOW()),
    (gen_random_uuid(), 'lf', 'Linear Foot', 'lf', 50, TRUE, NOW(), NOW()),
    (gen_random_uuid(), 'li', 'Linear Inch', 'li', 60, TRUE, NOW(), NOW()),
    (gen_random_uuid(), 'sf', 'Square Foot', 'sf', 70, TRUE, NOW(), NOW()),
    (gen_random_uuid(), 'si', 'Square Inch', 'si', 80, TRUE, NOW(), NOW()),
    (gen_random_uuid(), 'sq', 'Square', 'sq', 90, TRUE, NOW(), NOW())
ON CONFLICT (code) DO UPDATE SET
    label = EXCLUDED.label,
    symbol = EXCLUDED.symbol,
    sort_index = EXCLUDED.sort_index,
    is_active = TRUE,
    updated_at = NOW();

UPDATE metals_uoms
SET is_active = FALSE,
    updated_at = NOW()
WHERE code NOT IN ('ea', 'pc', 'in', 'ft', 'lf', 'li', 'sf', 'si', 'sq')
  AND is_active IS TRUE;

INSERT INTO schema_migrations (version, description)
VALUES (
    '2026_12_metals_canonical_uoms',
    'Seed canonical metals UOMs and deactivate non-canonical codes'
)
ON CONFLICT (version) DO NOTHING;
