-- MK Metals Phase 3A: Product Management Foundation & Shared Catalog Libraries
-- Version: 2026_12_metals_phase3_catalog_foundation
-- Prerequisites: 2026_11_metals_phase1_security, 2026_11_metals_phase2_notifications
-- Additive & idempotent. Preserves all existing categories, products, images, and submission items.

-- 1. Additive columns on metals_catalog_categories
ALTER TABLE metals_catalog_categories
    ADD COLUMN IF NOT EXISTS image_file_object_id UUID REFERENCES file_objects(id) ON DELETE SET NULL;
ALTER TABLE metals_catalog_categories
    ADD COLUMN IF NOT EXISTS lifecycle_status VARCHAR(20) NOT NULL DEFAULT 'active';
ALTER TABLE metals_catalog_categories
    ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ NULL;

CREATE INDEX IF NOT EXISTS ix_metals_catalog_categories_lifecycle_status
    ON metals_catalog_categories(lifecycle_status);

-- 2. Reusable configuration templates (created before metals_catalog_products FK)
CREATE TABLE IF NOT EXISTS metals_config_templates (
    id UUID PRIMARY KEY,
    code VARCHAR(80) NOT NULL UNIQUE,
    name VARCHAR(255) NOT NULL,
    description TEXT NULL,
    config_json JSONB NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NULL
);

CREATE INDEX IF NOT EXISTS ix_metals_config_templates_code
    ON metals_config_templates(code);

-- 3. Additive columns on metals_catalog_products
ALTER TABLE metals_catalog_products
    ADD COLUMN IF NOT EXISTS sku VARCHAR(80) NULL;
ALTER TABLE metals_catalog_products
    ADD COLUMN IF NOT EXISTS sales_mode VARCHAR(30) NOT NULL DEFAULT 'quote_only';
ALTER TABLE metals_catalog_products
    ADD COLUMN IF NOT EXISTS lifecycle_status VARCHAR(20) NOT NULL DEFAULT 'draft';
ALTER TABLE metals_catalog_products
    ADD COLUMN IF NOT EXISTS is_online_purchasable BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE metals_catalog_products
    ADD COLUMN IF NOT EXISTS default_uom_code VARCHAR(40) NULL;
ALTER TABLE metals_catalog_products
    ADD COLUMN IF NOT EXISTS min_order_qty NUMERIC(12,4) NULL;
ALTER TABLE metals_catalog_products
    ADD COLUMN IF NOT EXISTS max_order_qty NUMERIC(12,4) NULL;
ALTER TABLE metals_catalog_products
    ADD COLUMN IF NOT EXISTS qty_step NUMERIC(12,4) NULL;
ALTER TABLE metals_catalog_products
    ADD COLUMN IF NOT EXISTS lead_time_note VARCHAR(255) NULL;
ALTER TABLE metals_catalog_products
    ADD COLUMN IF NOT EXISTS availability_status VARCHAR(30) NOT NULL DEFAULT 'made_to_order';
ALTER TABLE metals_catalog_products
    ADD COLUMN IF NOT EXISTS allow_custom_request_notes BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE metals_catalog_products
    ADD COLUMN IF NOT EXISTS custom_request_label VARCHAR(255) NULL;
ALTER TABLE metals_catalog_products
    ADD COLUMN IF NOT EXISTS template_id UUID REFERENCES metals_config_templates(id) ON DELETE SET NULL;
ALTER TABLE metals_catalog_products
    ADD COLUMN IF NOT EXISTS published_at TIMESTAMPTZ NULL;
ALTER TABLE metals_catalog_products
    ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ NULL;
ALTER TABLE metals_catalog_products
    ADD COLUMN IF NOT EXISTS created_by_user_id UUID REFERENCES users(id) ON DELETE SET NULL;
ALTER TABLE metals_catalog_products
    ADD COLUMN IF NOT EXISTS updated_by_user_id UUID REFERENCES users(id) ON DELETE SET NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_metals_catalog_products_sku
    ON metals_catalog_products(sku) WHERE sku IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_metals_catalog_products_sales_mode
    ON metals_catalog_products(sales_mode);
CREATE INDEX IF NOT EXISTS ix_metals_catalog_products_lifecycle_status
    ON metals_catalog_products(lifecycle_status);

-- Backfill lifecycle_status and published_at safely for existing products
UPDATE metals_catalog_products
SET lifecycle_status = 'active',
    published_at = COALESCE(published_at, updated_at, created_at, NOW())
WHERE is_published = TRUE AND lifecycle_status = 'draft';

-- Ensure archived products are never publicly visible
UPDATE metals_catalog_products
SET is_published = FALSE
WHERE lifecycle_status = 'archived' AND is_published = TRUE;

-- 4. Product slug history
CREATE TABLE IF NOT EXISTS metals_product_slug_history (
    id UUID PRIMARY KEY,
    product_id UUID NOT NULL REFERENCES metals_catalog_products(id) ON DELETE CASCADE,
    slug VARCHAR(150) NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_metals_product_slug_history_product_id
    ON metals_product_slug_history(product_id);

-- 5. Product media & documents
CREATE TABLE IF NOT EXISTS metals_product_media (
    id UUID PRIMARY KEY,
    product_id UUID NOT NULL REFERENCES metals_catalog_products(id) ON DELETE CASCADE,
    file_object_id UUID NOT NULL REFERENCES file_objects(id) ON DELETE CASCADE,
    media_kind VARCHAR(30) NOT NULL DEFAULT 'photo',
    title VARCHAR(255) NULL,
    alt_text VARCHAR(500) NULL,
    sort_index INTEGER NOT NULL DEFAULT 0,
    is_primary BOOLEAN NOT NULL DEFAULT FALSE,
    is_public BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_metals_product_media_product_id
    ON metals_product_media(product_id);
CREATE INDEX IF NOT EXISTS ix_metals_product_media_file_object_id
    ON metals_product_media(file_object_id);
CREATE INDEX IF NOT EXISTS ix_metals_product_media_kind
    ON metals_product_media(media_kind);

-- Mirror existing primary product image_file_object_id into metals_product_media (idempotent)
INSERT INTO metals_product_media (id, product_id, file_object_id, media_kind, title, alt_text, sort_index, is_primary, is_public, created_at)
SELECT
    p.id,
    p.id,
    p.image_file_object_id,
    'photo',
    p.name,
    p.name,
    0,
    TRUE,
    TRUE,
    COALESCE(p.created_at, NOW())
FROM metals_catalog_products p
WHERE p.image_file_object_id IS NOT NULL
  AND NOT EXISTS (
      SELECT 1 FROM metals_product_media m
      WHERE m.product_id = p.id AND m.file_object_id = p.image_file_object_id
  );

-- 6. Shared libraries
CREATE TABLE IF NOT EXISTS metals_materials (
    id UUID PRIMARY KEY,
    code VARCHAR(80) NOT NULL UNIQUE,
    name VARCHAR(255) NOT NULL,
    description TEXT NULL,
    sort_index INTEGER NOT NULL DEFAULT 0,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NULL
);

CREATE TABLE IF NOT EXISTS metals_gauges (
    id UUID PRIMARY KEY,
    code VARCHAR(80) NOT NULL UNIQUE,
    label VARCHAR(120) NOT NULL,
    thickness_in NUMERIC(10,5) NULL,
    thickness_mm NUMERIC(10,4) NULL,
    sort_index INTEGER NOT NULL DEFAULT 0,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NULL
);

CREATE TABLE IF NOT EXISTS metals_material_gauges (
    id UUID PRIMARY KEY,
    material_id UUID NOT NULL REFERENCES metals_materials(id) ON DELETE CASCADE,
    gauge_id UUID NOT NULL REFERENCES metals_gauges(id) ON DELETE CASCADE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_metals_material_gauges_pair UNIQUE (material_id, gauge_id)
);

CREATE INDEX IF NOT EXISTS ix_metals_material_gauges_material_id
    ON metals_material_gauges(material_id);
CREATE INDEX IF NOT EXISTS ix_metals_material_gauges_gauge_id
    ON metals_material_gauges(gauge_id);

CREATE TABLE IF NOT EXISTS metals_coatings (
    id UUID PRIMARY KEY,
    code VARCHAR(80) NOT NULL UNIQUE,
    name VARCHAR(255) NOT NULL,
    supplier VARCHAR(120) NULL,
    finish_type VARCHAR(120) NULL,
    description TEXT NULL,
    sort_index INTEGER NOT NULL DEFAULT 0,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NULL
);

CREATE TABLE IF NOT EXISTS metals_material_coatings (
    id UUID PRIMARY KEY,
    material_id UUID NOT NULL REFERENCES metals_materials(id) ON DELETE CASCADE,
    coating_id UUID NOT NULL REFERENCES metals_coatings(id) ON DELETE CASCADE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_metals_material_coatings_pair UNIQUE (material_id, coating_id)
);

CREATE INDEX IF NOT EXISTS ix_metals_material_coatings_material_id
    ON metals_material_coatings(material_id);
CREATE INDEX IF NOT EXISTS ix_metals_material_coatings_coating_id
    ON metals_material_coatings(coating_id);

CREATE TABLE IF NOT EXISTS metals_colours (
    id UUID PRIMARY KEY,
    import_key VARCHAR(180) NOT NULL UNIQUE,
    name VARCHAR(255) NOT NULL,
    supplier VARCHAR(120) NULL,
    collection VARCHAR(160) NULL,
    manufacturer_code VARCHAR(80) NULL,
    material_id UUID NULL REFERENCES metals_materials(id) ON DELETE SET NULL,
    coating_id UUID NULL REFERENCES metals_coatings(id) ON DELETE SET NULL,
    hex_code VARCHAR(16) NULL,
    swatch_file_object_id UUID NULL REFERENCES file_objects(id) ON DELETE SET NULL,
    swatch_image_url VARCHAR(1024) NULL,
    finish_note VARCHAR(255) NULL,
    sri_value VARCHAR(40) NULL,
    needs_swatch_review BOOLEAN NOT NULL DEFAULT FALSE,
    source_reference VARCHAR(255) NULL,
    sort_index INTEGER NOT NULL DEFAULT 0,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NULL
);

CREATE INDEX IF NOT EXISTS ix_metals_colours_supplier ON metals_colours(supplier);
CREATE INDEX IF NOT EXISTS ix_metals_colours_collection ON metals_colours(collection);
CREATE INDEX IF NOT EXISTS ix_metals_colours_material_id ON metals_colours(material_id);
CREATE INDEX IF NOT EXISTS ix_metals_colours_coating_id ON metals_colours(coating_id);

CREATE TABLE IF NOT EXISTS metals_uoms (
    id UUID PRIMARY KEY,
    code VARCHAR(40) NOT NULL UNIQUE,
    label VARCHAR(120) NOT NULL,
    symbol VARCHAR(30) NULL,
    sort_index INTEGER NOT NULL DEFAULT 0,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NULL
);

CREATE TABLE IF NOT EXISTS metals_optional_services (
    id UUID PRIMARY KEY,
    code VARCHAR(80) NOT NULL UNIQUE,
    name VARCHAR(255) NOT NULL,
    description TEXT NULL,
    sort_index INTEGER NOT NULL DEFAULT 0,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NULL
);

-- 7. Product configuration links & option builder
CREATE TABLE IF NOT EXISTS metals_product_materials (
    id UUID PRIMARY KEY,
    product_id UUID NOT NULL REFERENCES metals_catalog_products(id) ON DELETE CASCADE,
    material_id UUID NOT NULL REFERENCES metals_materials(id) ON DELETE CASCADE,
    is_default BOOLEAN NOT NULL DEFAULT FALSE,
    sort_index INTEGER NOT NULL DEFAULT 0,
    CONSTRAINT uq_metals_product_materials_pair UNIQUE (product_id, material_id)
);

CREATE INDEX IF NOT EXISTS ix_metals_product_materials_product_id ON metals_product_materials(product_id);

CREATE TABLE IF NOT EXISTS metals_product_gauges (
    id UUID PRIMARY KEY,
    product_id UUID NOT NULL REFERENCES metals_catalog_products(id) ON DELETE CASCADE,
    material_id UUID NULL REFERENCES metals_materials(id) ON DELETE CASCADE,
    gauge_id UUID NOT NULL REFERENCES metals_gauges(id) ON DELETE CASCADE,
    is_default BOOLEAN NOT NULL DEFAULT FALSE,
    sort_index INTEGER NOT NULL DEFAULT 0,
    CONSTRAINT uq_metals_product_gauges_triple UNIQUE (product_id, material_id, gauge_id)
);

CREATE INDEX IF NOT EXISTS ix_metals_product_gauges_product_id ON metals_product_gauges(product_id);

CREATE TABLE IF NOT EXISTS metals_product_coatings (
    id UUID PRIMARY KEY,
    product_id UUID NOT NULL REFERENCES metals_catalog_products(id) ON DELETE CASCADE,
    material_id UUID NULL REFERENCES metals_materials(id) ON DELETE CASCADE,
    coating_id UUID NOT NULL REFERENCES metals_coatings(id) ON DELETE CASCADE,
    is_default BOOLEAN NOT NULL DEFAULT FALSE,
    sort_index INTEGER NOT NULL DEFAULT 0,
    CONSTRAINT uq_metals_product_coatings_triple UNIQUE (product_id, material_id, coating_id)
);

CREATE INDEX IF NOT EXISTS ix_metals_product_coatings_product_id ON metals_product_coatings(product_id);

CREATE TABLE IF NOT EXISTS metals_product_colours (
    id UUID PRIMARY KEY,
    product_id UUID NOT NULL REFERENCES metals_catalog_products(id) ON DELETE CASCADE,
    colour_id UUID NOT NULL REFERENCES metals_colours(id) ON DELETE CASCADE,
    is_default BOOLEAN NOT NULL DEFAULT FALSE,
    sort_index INTEGER NOT NULL DEFAULT 0,
    CONSTRAINT uq_metals_product_colours_pair UNIQUE (product_id, colour_id)
);

CREATE INDEX IF NOT EXISTS ix_metals_product_colours_product_id ON metals_product_colours(product_id);

CREATE TABLE IF NOT EXISTS metals_product_option_definitions (
    id UUID PRIMARY KEY,
    product_id UUID NOT NULL REFERENCES metals_catalog_products(id) ON DELETE CASCADE,
    code VARCHAR(80) NOT NULL,
    label VARCHAR(255) NOT NULL,
    option_type VARCHAR(30) NOT NULL,
    data_type VARCHAR(30) NOT NULL DEFAULT 'number',
    unit_code VARCHAR(40) NULL,
    is_required BOOLEAN NOT NULL DEFAULT TRUE,
    sort_index INTEGER NOT NULL DEFAULT 0,
    min_value NUMERIC(12,4) NULL,
    max_value NUMERIC(12,4) NULL,
    step_value NUMERIC(12,4) NULL,
    default_value_text VARCHAR(255) NULL,
    fixed_value_text VARCHAR(255) NULL,
    library_type VARCHAR(40) NULL,
    help_text VARCHAR(500) NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NULL,
    CONSTRAINT uq_metals_product_option_code UNIQUE (product_id, code)
);

CREATE INDEX IF NOT EXISTS ix_metals_product_option_definitions_product_id
    ON metals_product_option_definitions(product_id);

CREATE TABLE IF NOT EXISTS metals_product_option_values (
    id UUID PRIMARY KEY,
    option_definition_id UUID NOT NULL REFERENCES metals_product_option_definitions(id) ON DELETE CASCADE,
    value_text VARCHAR(160) NOT NULL,
    numeric_value NUMERIC(12,4) NULL,
    label VARCHAR(255) NULL,
    is_default BOOLEAN NOT NULL DEFAULT FALSE,
    sort_index INTEGER NOT NULL DEFAULT 0,
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE INDEX IF NOT EXISTS ix_metals_product_option_values_def_id
    ON metals_product_option_values(option_definition_id);

CREATE TABLE IF NOT EXISTS metals_product_optional_services (
    id UUID PRIMARY KEY,
    product_id UUID NOT NULL REFERENCES metals_catalog_products(id) ON DELETE CASCADE,
    service_id UUID NOT NULL REFERENCES metals_optional_services(id) ON DELETE CASCADE,
    is_default BOOLEAN NOT NULL DEFAULT FALSE,
    sort_index INTEGER NOT NULL DEFAULT 0,
    CONSTRAINT uq_metals_product_services_pair UNIQUE (product_id, service_id)
);

CREATE INDEX IF NOT EXISTS ix_metals_product_optional_services_product_id
    ON metals_product_optional_services(product_id);

-- 8. Record version in schema_migrations
INSERT INTO schema_migrations (version, applied_at)
VALUES ('2026_12_metals_phase3_catalog_foundation', NOW())
ON CONFLICT (version) DO NOTHING;
