export type SalesMode = 'quote_only' | 'standard_fixed' | 'configurable';
export type LifecycleStatus = 'draft' | 'active' | 'archived';
export type AvailabilityStatus = 'in_stock' | 'made_to_order' | 'special_order' | 'discontinued';
export type MediaKind = 'photo' | 'section_drawing' | 'technical_pdf' | 'cad_file';
export type OptionType =
  | 'variable_range'
  | 'preset_values'
  | 'fixed_value'
  | 'library_selection'
  | 'optional_service';

export type CatalogCategory = {
  id: string;
  slug: string;
  name: string;
  description?: string | null;
  sort_index: number;
  is_published: boolean;
  lifecycle_status?: string;
  archived_at?: string | null;
  product_count?: number;
};

export type ProductMediaItem = {
  id: string;
  product_id: string;
  file_object_id: string;
  media_kind: MediaKind;
  title?: string | null;
  alt_text?: string | null;
  sort_index: number;
  is_primary: boolean;
  is_public: boolean;
  staff_url: string;
  public_url?: string | null;
  created_at?: string | null;
};

export type MaterialItem = {
  id: string;
  code: string;
  name: string;
  description?: string | null;
  sort_index: number;
  is_active: boolean;
  compatible_gauge_ids?: string[];
  compatible_coating_ids?: string[];
};

export type GaugeItem = {
  id: string;
  code: string;
  label: string;
  thickness_in?: number | null;
  thickness_mm?: number | null;
  sort_index: number;
  is_active: boolean;
};

export type CoatingItem = {
  id: string;
  code: string;
  name: string;
  supplier?: string | null;
  finish_type?: string | null;
  description?: string | null;
  sort_index: number;
  is_active: boolean;
};

export type ColourItem = {
  id: string;
  import_key: string;
  name: string;
  supplier?: string | null;
  collection?: string | null;
  manufacturer_code?: string | null;
  material_id?: string | null;
  coating_id?: string | null;
  hex_code?: string | null;
  swatch_file_object_id?: string | null;
  swatch_image_url?: string | null;
  finish_note?: string | null;
  sri_value?: string | null;
  needs_swatch_review: boolean;
  source_reference?: string | null;
  sort_index: number;
  is_active: boolean;
};

export type UomItem = {
  id: string;
  code: string;
  label: string;
  symbol?: string | null;
  sort_index: number;
  is_active: boolean;
};

export type OptionalServiceItem = {
  id: string;
  code: string;
  name: string;
  description?: string | null;
  sort_index: number;
  is_active: boolean;
};

export type ConfigTemplateItem = {
  id: string;
  code: string;
  name: string;
  description?: string | null;
  config_json: Partial<ProductConfiguration>;
  is_active: boolean;
};

export type LibrariesSummary = {
  materials: MaterialItem[];
  gauges: GaugeItem[];
  coatings: CoatingItem[];
  colours: ColourItem[];
  uoms: UomItem[];
  optional_services: OptionalServiceItem[];
  templates: ConfigTemplateItem[];
  material_gauges: { material_id: string; gauge_id: string }[];
  material_coatings: { material_id: string; coating_id: string }[];
};

export type OptionValueDraft = {
  id?: string;
  value_text: string;
  numeric_value?: number | null;
  label?: string | null;
  is_default: boolean;
  sort_index: number;
  is_active: boolean;
};

export type OptionDefinitionDraft = {
  id?: string;
  code: string;
  label: string;
  option_type: OptionType;
  data_type: 'number' | 'text' | 'boolean' | 'library_ref';
  unit_code?: string | null;
  is_required: boolean;
  sort_index: number;
  min_value?: number | null;
  max_value?: number | null;
  step_value?: number | null;
  default_value_text?: string | null;
  fixed_value_text?: string | null;
  library_type?: 'material' | 'gauge' | 'coating' | 'colour' | 'optional_service' | null;
  help_text?: string | null;
  is_active: boolean;
  values: OptionValueDraft[];
};

export type ProductConfiguration = {
  materials: { material_id: string; is_default: boolean; sort_index: number }[];
  gauges: { material_id?: string | null; gauge_id: string; is_default: boolean; sort_index: number }[];
  coatings: { material_id?: string | null; coating_id: string; is_default: boolean; sort_index: number }[];
  colours: { colour_id: string; is_default: boolean; sort_index: number }[];
  option_definitions: OptionDefinitionDraft[];
  optional_services: { service_id: string; is_default: boolean; sort_index: number }[];
};

export type ValidationItem = {
  tab: 'general' | 'media' | 'specs' | 'options' | 'commercial' | 'publish' | string;
  message: string;
};

export type ProductValidationSummary = {
  is_valid: boolean;
  can_publish: boolean;
  invalid_errors: ValidationItem[];
  incomplete_warnings: ValidationItem[];
};

export type CatalogProduct = {
  id: string;
  sku?: string | null;
  slug: string;
  name: string;
  short_description?: string | null;
  description?: string | null;
  specs?: Record<string, unknown>;
  image_url?: string | null;
  image_file_object_id?: string | null;
  sales_mode: SalesMode;
  lifecycle_status: LifecycleStatus;
  is_published: boolean;
  is_online_purchasable: boolean;
  default_uom_code?: string | null;
  min_order_qty?: number | null;
  max_order_qty?: number | null;
  qty_step?: number | null;
  lead_time_note?: string | null;
  availability_status: AvailabilityStatus;
  allow_custom_request_notes: boolean;
  custom_request_label?: string | null;
  template_id?: string | null;
  sort_index: number;
  category_id?: string | null;
  category?: { id: string; slug: string; name: string } | null;
  published_at?: string | null;
  archived_at?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  media?: ProductMediaItem[];
  slug_history?: string[];
  configuration?: ProductConfiguration;
  validation?: ProductValidationSummary;
};

export const EMPTY_CONFIGURATION: ProductConfiguration = {
  materials: [],
  gauges: [],
  coatings: [],
  colours: [],
  option_definitions: [],
  optional_services: [],
};

export function salesModeLabel(mode?: string): string {
  if (mode === 'standard_fixed') return 'Standard Fixed';
  if (mode === 'configurable') return 'Configurable';
  return 'Quote Only';
}

export function lifecycleLabel(status?: string, isPublished?: boolean): string {
  if (status === 'archived') return 'Archived';
  if (isPublished) return 'Published';
  return 'Draft';
}

export function slugifyClient(value: string): string {
  return (value || '')
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '');
}
