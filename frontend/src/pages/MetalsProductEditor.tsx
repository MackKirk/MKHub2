import { useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import toast from 'react-hot-toast';
import {
  AlertCircle,
  AlertTriangle,
  Archive,
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  Copy,
  Eye,
  EyeOff,
  FileText,
  Globe,
  Image as ImageIcon,
  Package,
  Plus,
  RotateCcw,
  Save,
  Star,
  Trash2,
} from 'lucide-react';
import LoadingOverlay from '@/components/LoadingOverlay';
import { useConfirm } from '@/components/ConfirmProvider';
import { api, withFileAccessToken } from '@/lib/api';
import { evaluatePermission } from '@/lib/permissionAccess';
import { isAdminRole } from '@/lib/projectLinePermissionKeys';
import {
  METALS_CATALOG_PUBLISH,
  METALS_CATALOG_READ,
  METALS_CATALOG_WRITE,
} from '@/lib/productScope';
import {
  type AvailabilityStatus,
  type CatalogCategory,
  type CatalogProduct,
  EMPTY_CONFIGURATION,
  type LibrariesSummary,
  type MediaKind,
  type OptionDefinitionDraft,
  type OptionType,
  type ProductConfiguration,
  type ProductMediaItem,
  type SalesMode,
  lifecycleLabel,
  salesModeLabel,
  slugifyClient,
} from '@/lib/metalsCatalogTypes';
import {
  AppBadge,
  AppButton,
  AppCard,
  AppCheckbox,
  AppFileUpload,
  AppInput,
  AppModal,
  AppSelect,
  AppTextarea,
  getAppTabButtonClassName,
  uiCx,
  uiPageHeader,
  uiSpacing,
} from '@/components/ui';

const MEDIA_UPLOAD_ACCEPT = 'image/*,.pdf,.dwg,.dxf,.step,.stp,application/pdf';

function isPhotoMedia(m: Pick<ProductMediaItem, 'media_kind'>): boolean {
  return m.media_kind === 'photo' || m.media_kind === 'section_drawing';
}

function inferMediaKind(file: File): MediaKind | null {
  const type = (file.type || '').toLowerCase();
  const name = (file.name || '').toLowerCase();
  if (type.startsWith('image/') || /\.(svg|png|jpe?g|webp|gif)$/i.test(name)) {
    return 'photo';
  }
  if (type === 'application/pdf' || name.endsWith('.pdf')) {
    return 'technical_pdf';
  }
  if (/\.(dwg|dxf|step|stp)$/i.test(name)) {
    return 'cad_file';
  }
  return null;
}

type TabId = 'general' | 'media' | 'specs' | 'options' | 'commercial' | 'publish';

const TABS: { id: TabId; label: string }[] = [
  { id: 'general', label: '1. General' },
  { id: 'media', label: '2. Media & Docs' },
  { id: 'specs', label: '3. Specs' },
  { id: 'options', label: '4. Options' },
  { id: 'commercial', label: '5. Commercial' },
  { id: 'publish', label: '6. Publish' },
];

type SpecRow = { key: string; value: string };

function specsObjectToRows(specs?: Record<string, unknown> | null): SpecRow[] {
  if (!specs || typeof specs !== 'object') return [];
  return Object.entries(specs).map(([k, v]) => ({
    key: k,
    value: Array.isArray(v) ? v.map(String).join(', ') : String(v ?? ''),
  }));
}

function specRowsToObject(rows: SpecRow[]): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const r of rows) {
    const k = r.key.trim();
    if (!k) continue;
    const raw = r.value.trim();
    if (raw.includes(',')) {
      out[k] = raw
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean);
    } else {
      out[k] = raw;
    }
  }
  return out;
}

export type MetalsProductEditorModalProps = {
  open: boolean;
  productId: string | null;
  onClose: () => void;
  onSaved?: () => void;
};

export function MetalsProductEditorModal({
  open,
  productId,
  onClose,
  onSaved,
}: MetalsProductEditorModalProps) {
  const qc = useQueryClient();
  const confirm = useConfirm();

  const [activeId, setActiveId] = useState<string | null>(productId);
  const isNew = !activeId;

  const [activeTab, setActiveTab] = useState<TabId>('general');
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [uploadingMedia, setUploadingMedia] = useState(false);

  // General & Commercial form state
  const [name, setName] = useState('');
  const [sku, setSku] = useState('');
  const [slug, setSlug] = useState('');
  const [slugTouched, setSlugTouched] = useState(false);
  const [categoryId, setCategoryId] = useState('');
  const [sortIndex, setSortIndex] = useState('0');
  const [shortDescription, setShortDescription] = useState('');
  const [description, setDescription] = useState('');
  const [salesMode, setSalesMode] = useState<SalesMode>('quote_only');
  const [defaultUomCode, setDefaultUomCode] = useState('');
  const [minOrderQty, setMinOrderQty] = useState('');
  const [maxOrderQty, setMaxOrderQty] = useState('');
  const [qtyStep, setQtyStep] = useState('');
  const [leadTimeNote, setLeadTimeNote] = useState('');
  const [availabilityStatus, setAvailabilityStatus] = useState<AvailabilityStatus>('made_to_order');
  const [allowCustomNotes, setAllowCustomNotes] = useState(true);
  const [customRequestLabel, setCustomRequestLabel] = useState('');

  // Structured Technical Specs state
  const [specRows, setSpecRows] = useState<SpecRow[]>([]);

  // Connected Configuration & Option Builder state
  const [config, setConfig] = useState<ProductConfiguration>(EMPTY_CONFIGURATION);
  const [colourSearch, setColourSearch] = useState('');
  const [colourCollectionFilter, setColourCollectionFilter] = useState('');
  const [colourMaterialFilter, setColourMaterialFilter] = useState('');
  const [colourCoatingFilter, setColourCoatingFilter] = useState('');
  const [selectedTemplateId, setSelectedTemplateId] = useState('');

  const { data: me } = useQuery({
    queryKey: ['me'],
    queryFn: () => api<any>('GET', '/auth/me'),
    staleTime: 60_000,
  });
  const isAdmin = useMemo(() => isAdminRole(me?.roles), [me]);
  const permsSet = useMemo(
    () => new Set<string>(Array.isArray(me?.permissions) ? me.permissions : []),
    [me]
  );
  const canRead = useMemo(
    () => evaluatePermission(METALS_CATALOG_READ, permsSet, isAdmin),
    [isAdmin, permsSet]
  );
  const canWrite = useMemo(
    () => evaluatePermission(METALS_CATALOG_WRITE, permsSet, isAdmin),
    [isAdmin, permsSet]
  );
  const canPublish = useMemo(
    () => evaluatePermission(METALS_CATALOG_PUBLISH, permsSet, isAdmin),
    [isAdmin, permsSet]
  );

  const { data: catData } = useQuery({
    queryKey: ['metals-catalog-categories'],
    queryFn: () => api<{ items: CatalogCategory[] }>('GET', '/metals/catalog/categories'),
    enabled: canRead,
  });
  const { data: libs } = useQuery({
    queryKey: ['metals-catalog-libraries-summary'],
    queryFn: () => api<LibrariesSummary>('GET', '/metals/catalog/libraries/summary'),
    enabled: canRead,
  });

  const {
    data: product,
    isLoading,
    refetch,
  } = useQuery({
    queryKey: ['metals-catalog-product', activeId],
    queryFn: () => api<CatalogProduct>('GET', `/metals/catalog/products/${activeId}`),
    enabled: open && !isNew && canRead,
  });

  // Sync modal open/productId changes and reset form for "new"
  useEffect(() => {
    if (!open) return;
    setActiveId(productId);
    setActiveTab('general');
    if (!productId) {
      setName('');
      setSku('');
      setSlug('');
      setSlugTouched(false);
      setCategoryId('');
      setSortIndex('0');
      setShortDescription('');
      setDescription('');
      setSalesMode('quote_only');
      setDefaultUomCode('');
      setMinOrderQty('');
      setMaxOrderQty('');
      setQtyStep('');
      setLeadTimeNote('');
      setAvailabilityStatus('made_to_order');
      setAllowCustomNotes(true);
      setCustomRequestLabel('');
      setSpecRows([]);
      setConfig(EMPTY_CONFIGURATION);
      setColourSearch('');
      setColourCollectionFilter('');
      setColourMaterialFilter('');
      setColourCoatingFilter('');
      setSelectedTemplateId('');
      setDirty(false);
    }
  }, [open, productId]);

  // Hydrate form from loaded product
  useEffect(() => {
    if (!open || !product || isNew) return;
    setName(product.name || '');
    setSku(product.sku || '');
    setSlug(product.slug || '');
    setSlugTouched(true);
    setCategoryId(product.category_id || '');
    setSortIndex(String(product.sort_index ?? 0));
    setShortDescription(product.short_description || '');
    setDescription(product.description || '');
    setSalesMode((product.sales_mode as SalesMode) || 'quote_only');
    setDefaultUomCode(product.default_uom_code || '');
    setMinOrderQty(product.min_order_qty != null ? String(product.min_order_qty) : '');
    setMaxOrderQty(product.max_order_qty != null ? String(product.max_order_qty) : '');
    setQtyStep(product.qty_step != null ? String(product.qty_step) : '');
    setLeadTimeNote(product.lead_time_note || '');
    setAvailabilityStatus((product.availability_status as AvailabilityStatus) || 'made_to_order');
    setAllowCustomNotes(product.allow_custom_request_notes ?? true);
    setCustomRequestLabel(product.custom_request_label || '');
    setSpecRows(specsObjectToRows(product.specs));
    setConfig(product.configuration || EMPTY_CONFIGURATION);
    setDirty(false);
  }, [open, product, isNew]);

  // Warn browser before closing tab with unsaved changes
  useEffect(() => {
    if (!open || !dirty) return;
    const handler = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', handler);
    return () => window.removeEventListener('beforeunload', handler);
  }, [open, dirty]);

  // Connected compatibility helpers (STRICTLY from explicit DB relationships — never invented)
  const selectedMaterialIds = useMemo(
    () => new Set(config.materials.map((m) => m.material_id)),
    [config.materials]
  );

  const compatibleCoatingIdsByMaterial = useMemo(() => {
    const map = new Map<string, Set<string>>();
    for (const pair of libs?.material_coatings || []) {
      if (!map.has(pair.material_id)) map.set(pair.material_id, new Set());
      map.get(pair.material_id)!.add(pair.coating_id);
    }
    return map;
  }, [libs]);

  const compatibleGaugeIdsByMaterial = useMemo(() => {
    const map = new Map<string, Set<string>>();
    for (const pair of libs?.material_gauges || []) {
      if (!map.has(pair.material_id)) map.set(pair.material_id, new Set());
      map.get(pair.material_id)!.add(pair.gauge_id);
    }
    return map;
  }, [libs]);

  const selectedCoatingIds = useMemo(
    () => new Set(config.coatings.map((c) => c.coating_id)),
    [config.coatings]
  );

  const selectedColourIds = useMemo(
    () => new Set(config.colours.map((c) => c.colour_id)),
    [config.colours]
  );

  const selectedServiceIds = useMemo(
    () => new Set(config.optional_services.map((s) => s.service_id)),
    [config.optional_services]
  );

  // Filter colours by allowed materials, allowed coatings, and UI search/collection filters
  const compatibleColours = useMemo(() => {
    const all = libs?.colours || [];
    return all.filter((col) => {
      if (selectedMaterialIds.size > 0 && col.material_id && !selectedMaterialIds.has(col.material_id)) {
        return false;
      }
      if (selectedCoatingIds.size > 0 && col.coating_id && !selectedCoatingIds.has(col.coating_id)) {
        return false;
      }
      if (colourMaterialFilter && col.material_id !== colourMaterialFilter) return false;
      if (colourCoatingFilter && col.coating_id !== colourCoatingFilter) return false;
      if (colourCollectionFilter && col.collection !== colourCollectionFilter) return false;
      if (colourSearch.trim()) {
        const q = colourSearch.trim().toLowerCase();
        const hay = `${col.name} ${col.collection || ''} ${col.supplier || ''} ${col.finish_note || ''}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [
    libs,
    selectedMaterialIds,
    selectedCoatingIds,
    colourMaterialFilter,
    colourCoatingFilter,
    colourCollectionFilter,
    colourSearch,
  ]);

  const availableCollections = useMemo(() => {
    const set = new Set<string>();
    for (const c of libs?.colours || []) {
      if (c.collection) set.add(c.collection);
    }
    return Array.from(set).sort();
  }, [libs]);

  // Validation badges per tab
  const tabStatus = useMemo(() => {
    const map: Record<TabId, { errors: number; warnings: number }> = {
      general: { errors: 0, warnings: 0 },
      media: { errors: 0, warnings: 0 },
      specs: { errors: 0, warnings: 0 },
      options: { errors: 0, warnings: 0 },
      commercial: { errors: 0, warnings: 0 },
      publish: { errors: 0, warnings: 0 },
    };
    if (!name.trim()) map.general.errors++;
    if (!slug.trim()) map.general.errors++;
    for (const err of product?.validation?.invalid_errors || []) {
      const t = err.tab as TabId;
      if (map[t]) map[t].errors++;
    }
    for (const warn of product?.validation?.incomplete_warnings || []) {
      const t = warn.tab as TabId;
      if (map[t]) map[t].warnings++;
    }
    return map;
  }, [name, slug, product]);

  function markDirty() {
    setDirty(true);
  }

  async function handleClose() {
    if (dirty) {
      const ok = await confirm({
        title: 'Discard unsaved changes?',
        message: 'You have unsaved edits on this product. Close without saving?',
        confirmText: 'Discard & Close',
      });
      if (!ok) return;
    }
    setDirty(false);
    onClose();
  }

  function buildConfigForSave(cfg: ProductConfiguration): ProductConfiguration {
    const allowedMatIds = new Set(cfg.materials.map((m) => m.material_id));
    const coatingMap = new Map<string, { material_id: string | null; coating_id: string; is_default: boolean; sort_index: number }>();

    // Preserve existing coating links for currently enabled materials
    for (const c of cfg.coatings) {
      if (!c.material_id || allowedMatIds.has(c.material_id)) {
        const key = `${c.material_id || ''}::${c.coating_id}`;
        coatingMap.set(key, c);
      }
    }

    // Automatically include coatings required by selected colours
    for (const selCol of cfg.colours) {
      const colObj = libs?.colours.find((x) => x.id === selCol.colour_id);
      if (colObj?.coating_id) {
        const matId = colObj.material_id && allowedMatIds.has(colObj.material_id) ? colObj.material_id : null;
        const key = `${matId || ''}::${colObj.coating_id}`;
        if (!coatingMap.has(key)) {
          coatingMap.set(key, {
            material_id: matId,
            coating_id: colObj.coating_id,
            is_default: coatingMap.size === 0,
            sort_index: coatingMap.size,
          });
        }
      }
    }

    return {
      ...cfg,
      coatings: Array.from(coatingMap.values()),
    };
  }

  async function handleSaveDraft(): Promise<CatalogProduct | null> {
    if (!name.trim()) {
      toast.error('Product name is required.');
      setActiveTab('general');
      return null;
    }
    setSaving(true);
    try {
      const resolvedSlug = isNew
        ? slugifyClient(name)
        : (slug.trim() || slugifyClient(name));
      const bodyPayload = {
        name: name.trim(),
        sku: sku.trim() || null,
        slug: resolvedSlug,
        category_id: categoryId || null,
        sort_index: parseInt(sortIndex, 10) || 0,
        short_description: shortDescription.trim() || null,
        description: description.trim() || null,
        specs: specRowsToObject(specRows),
        sales_mode: salesMode,
        default_uom_code: salesMode === 'quote_only' ? null : defaultUomCode || null,
        min_order_qty: salesMode === 'quote_only' || !minOrderQty ? null : Number(minOrderQty),
        max_order_qty: salesMode === 'quote_only' || !maxOrderQty ? null : Number(maxOrderQty),
        qty_step: salesMode === 'quote_only' || !qtyStep ? null : Number(qtyStep),
        lead_time_note: leadTimeNote.trim() || null,
        availability_status: availabilityStatus,
        allow_custom_request_notes: allowCustomNotes,
        custom_request_label: customRequestLabel.trim() || null,
      };
      const configPayload = buildConfigForSave(config);

      let saved: CatalogProduct;
      if (isNew) {
        saved = await api<CatalogProduct>('POST', '/metals/catalog/products', bodyPayload);
        // Save configuration if any configured
        if (
          configPayload.materials.length ||
          configPayload.gauges.length ||
          configPayload.coatings.length ||
          configPayload.colours.length ||
          configPayload.option_definitions.length ||
          configPayload.optional_services.length
        ) {
          saved = await api<CatalogProduct>(
            'PUT',
            `/metals/catalog/products/${saved.id}/configuration`,
            configPayload
          );
        }
        toast.success('Product draft created — you can now configure media, options, and publish');
        setDirty(false);
        setActiveId(saved.id);
        await qc.invalidateQueries({ queryKey: ['metals-catalog-products'] });
        onSaved?.();
        return saved;
      } else {
        await api<CatalogProduct>('PUT', `/metals/catalog/products/${activeId}`, bodyPayload);
        saved = await api<CatalogProduct>(
          'PUT',
          `/metals/catalog/products/${activeId}/configuration`,
          configPayload
        );
        toast.success('Product changes saved');
        setDirty(false);
        await qc.invalidateQueries({ queryKey: ['metals-catalog-products'] });
        onSaved?.();
        await refetch();
        return saved;
      }
    } catch (e: any) {
      toast.error(e?.message || 'Failed to save product');
      return null;
    } finally {
      setSaving(false);
    }
  }

  async function handlePublishToggle() {
    if (!product) return;
    if (dirty) {
      const saved = await handleSaveDraft();
      if (!saved) return;
    }
    setSaving(true);
    try {
      const action = product.is_published ? 'unpublish' : 'publish';
      await api('POST', `/metals/catalog/products/${product.id}/${action}`);
      toast.success(product.is_published ? 'Product unpublished' : 'Product published to website');
      await qc.invalidateQueries({ queryKey: ['metals-catalog-products'] });
      onSaved?.();
      await refetch();
    } catch (e: any) {
      toast.error(e?.message || 'Failed to update publish state');
    } finally {
      setSaving(false);
    }
  }

  async function handleArchiveRestore() {
    if (!product) return;
    const isArchived = product.lifecycle_status === 'archived';
    const ok = await confirm({
      title: isArchived ? 'Restore product to Draft?' : 'Archive this product?',
      message: isArchived
        ? 'Restoring moves this product to Draft. It will remain hidden from the public site until published.'
        : 'Archiving hides this product from the public site while preserving all historical submissions and references.',
      confirmText: isArchived ? 'Restore' : 'Archive',
    });
    if (!ok) return;
    setSaving(true);
    try {
      await api('POST', `/metals/catalog/products/${product.id}/${isArchived ? 'restore' : 'archive'}`);
      toast.success(isArchived ? 'Product restored to Draft' : 'Product archived');
      await qc.invalidateQueries({ queryKey: ['metals-catalog-products'] });
      onSaved?.();
      await refetch();
    } catch (e: any) {
      toast.error(e?.message || 'Failed to update archive state');
    } finally {
      setSaving(false);
    }
  }

  async function handleDuplicate() {
    if (!product) return;
    setSaving(true);
    try {
      const cloned = await api<CatalogProduct>('POST', `/metals/catalog/products/${product.id}/duplicate`);
      toast.success('Duplicated into a new Draft');
      await qc.invalidateQueries({ queryKey: ['metals-catalog-products'] });
      onSaved?.();
      setActiveId(cloned.id);
    } catch (e: any) {
      toast.error(e?.message || 'Failed to duplicate');
    } finally {
      setSaving(false);
    }
  }

  // Connected Material toggle with NON-SILENT dependent invalidation warning!
  async function handleToggleMaterial(materialId: string) {
    const exists = selectedMaterialIds.has(materialId);
    if (!exists) {
      setConfig((prev) => ({
        ...prev,
        materials: [
          ...prev.materials,
          { material_id: materialId, is_default: prev.materials.length === 0, sort_index: prev.materials.length },
        ],
      }));
      markDirty();
      return;
    }

    // Check dependent gauges, coatings, and colours that would become invalid
    const affectedGauges = config.gauges.filter((g) => g.material_id === materialId);
    const affectedCoatings = config.coatings.filter((c) => c.material_id === materialId);
    const affectedColours = config.colours.filter((c) => {
      const colObj = libs?.colours.find((x) => x.id === c.colour_id);
      return colObj?.material_id === materialId;
    });

    if (affectedGauges.length > 0 || affectedCoatings.length > 0 || affectedColours.length > 0) {
      const matName = libs?.materials.find((m) => m.id === materialId)?.name || 'this material';
      const ok = await confirm({
        title: `Remove ${matName} and dependent selections?`,
        message: `Disabling ${matName} will also remove ${affectedCoatings.length} coating(s), ${affectedGauges.length} gauge(s), and ${affectedColours.length} colour(s) linked to it.`,
        confirmText: 'Remove Material & Dependents',
      });
      if (!ok) return;
    }

    const removedColourIds = new Set(affectedColours.map((c) => c.colour_id));
    setConfig((prev) => ({
      ...prev,
      materials: prev.materials.filter((m) => m.material_id !== materialId),
      gauges: prev.gauges.filter((g) => g.material_id !== materialId),
      coatings: prev.coatings.filter((c) => c.material_id !== materialId),
      colours: prev.colours.filter((c) => !removedColourIds.has(c.colour_id)),
    }));
    markDirty();
  }

  async function handleToggleCoating(materialId: string, coatingId: string) {
    const exists = config.coatings.some(
      (c) => c.material_id === materialId && c.coating_id === coatingId
    );
    if (!exists) {
      setConfig((prev) => ({
        ...prev,
        coatings: [
          ...prev.coatings,
          { material_id: materialId, coating_id: coatingId, is_default: prev.coatings.length === 0, sort_index: prev.coatings.length },
        ],
      }));
      markDirty();
      return;
    }

    const affectedColours = config.colours.filter((c) => {
      const colObj = libs?.colours.find((x) => x.id === c.colour_id);
      return colObj?.material_id === materialId && colObj?.coating_id === coatingId;
    });

    if (affectedColours.length > 0) {
      const ok = await confirm({
        title: 'Remove coating and linked colours?',
        message: `Removing this coating will also deselect ${affectedColours.length} colour(s) that depend on it.`,
        confirmText: 'Remove Coating & Colours',
      });
      if (!ok) return;
    }

    const removedColourIds = new Set(affectedColours.map((c) => c.colour_id));
    setConfig((prev) => ({
      ...prev,
      coatings: prev.coatings.filter(
        (c) => !(c.material_id === materialId && c.coating_id === coatingId)
      ),
      colours: prev.colours.filter((c) => !removedColourIds.has(c.colour_id)),
    }));
    markDirty();
  }

  function handleToggleGauge(materialId: string, gaugeId: string) {
    const exists = config.gauges.some(
      (g) => g.material_id === materialId && g.gauge_id === gaugeId
    );
    setConfig((prev) => ({
      ...prev,
      gauges: exists
        ? prev.gauges.filter((g) => !(g.material_id === materialId && g.gauge_id === gaugeId))
        : [
            ...prev.gauges,
            { material_id: materialId, gauge_id: gaugeId, is_default: prev.gauges.length === 0, sort_index: prev.gauges.length },
          ],
    }));
    markDirty();
  }

  function handleToggleColour(colourId: string) {
    setConfig((prev) => {
      const exists = prev.colours.some((c) => c.colour_id === colourId);
      return {
        ...prev,
        colours: exists
          ? prev.colours.filter((c) => c.colour_id !== colourId)
          : [...prev.colours, { colour_id: colourId, is_default: prev.colours.length === 0, sort_index: prev.colours.length }],
      };
    });
    markDirty();
  }

  function handleSelectAllVisibleColours() {
    setConfig((prev) => {
      const existing = new Set(prev.colours.map((c) => c.colour_id));
      const added = compatibleColours
        .filter((c) => !existing.has(c.id))
        .map((c, idx) => ({
          colour_id: c.id,
          is_default: prev.colours.length === 0 && idx === 0,
          sort_index: prev.colours.length + idx,
        }));
      return { ...prev, colours: [...prev.colours, ...added] };
    });
    markDirty();
  }

  function handleDeselectVisibleColours() {
    const visibleIds = new Set(compatibleColours.map((c) => c.id));
    setConfig((prev) => ({
      ...prev,
      colours: prev.colours.filter((c) => !visibleIds.has(c.colour_id)),
    }));
    markDirty();
  }

  function handleToggleService(serviceId: string) {
    setConfig((prev) => {
      const exists = prev.optional_services.some((s) => s.service_id === serviceId);
      return {
        ...prev,
        optional_services: exists
          ? prev.optional_services.filter((s) => s.service_id !== serviceId)
          : [...prev.optional_services, { service_id: serviceId, is_default: false, sort_index: prev.optional_services.length }],
      };
    });
    markDirty();
  }

  async function handleApplyTemplate() {
    if (!product || !selectedTemplateId) return;
    const ok = await confirm({
      title: 'Apply configuration template?',
      message: 'This will replace the current material, gauge, coating, colour, and option selections with the selected template.',
      confirmText: 'Apply Template',
    });
    if (!ok) return;
    setSaving(true);
    try {
      await api('POST', `/metals/catalog/products/${product.id}/apply-template`, {
        template_id: selectedTemplateId,
      });
      toast.success('Template applied');
      await refetch();
    } catch (e: any) {
      toast.error(e?.message || 'Failed to apply template');
    } finally {
      setSaving(false);
    }
  }

  // Option Builder helpers
  function addOptionDefinition(optionType: OptionType) {
    const idx = config.option_definitions.length;
    const defaultsByType: Record<OptionType, Partial<OptionDefinitionDraft>> = {
      variable_range: {
        code: `length_${idx + 1}`,
        label: 'Length',
        data_type: 'number',
        unit_code: 'in',
        min_value: 10,
        max_value: 100,
        step_value: 1,
        default_value_text: '10',
      },
      preset_values: {
        code: `preset_${idx + 1}`,
        label: 'Standard Length',
        data_type: 'number',
        unit_code: 'in',
        values: [
          { value_text: '20', numeric_value: 20, label: '20 in', is_default: true, sort_index: 0, is_active: true },
          { value_text: '50', numeric_value: 50, label: '50 in', is_default: false, sort_index: 1, is_active: true },
          { value_text: '80', numeric_value: 80, label: '80 in', is_default: false, sort_index: 2, is_active: true },
        ],
        default_value_text: '20',
      },
      fixed_value: {
        code: `fixed_${idx + 1}`,
        label: 'Fixed Dimension',
        data_type: 'text',
        unit_code: 'in',
        fixed_value_text: '120',
      },
      library_selection: {
        code: `library_${idx + 1}`,
        label: 'Colour Selection',
        data_type: 'library_ref',
        library_type: 'colour',
      },
      optional_service: {
        code: `service_${idx + 1}`,
        label: 'Protective Film',
        data_type: 'boolean',
        is_required: false,
      },
    };
    const nextDef: OptionDefinitionDraft = {
      code: `option_${idx + 1}`,
      label: 'New Option',
      option_type: optionType,
      data_type: 'number',
      unit_code: null,
      is_required: true,
      sort_index: idx,
      min_value: null,
      max_value: null,
      step_value: null,
      default_value_text: null,
      fixed_value_text: null,
      library_type: null,
      help_text: null,
      is_active: true,
      values: [],
      ...defaultsByType[optionType],
    };
    setConfig((prev) => ({
      ...prev,
      option_definitions: [...prev.option_definitions, nextDef],
    }));
    markDirty();
  }

  function updateOptionDef(index: number, patch: Partial<OptionDefinitionDraft>) {
    setConfig((prev) => {
      const next = [...prev.option_definitions];
      next[index] = { ...next[index], ...patch };
      return { ...prev, option_definitions: next };
    });
    markDirty();
  }

  function moveOptionDef(index: number, dir: -1 | 1) {
    setConfig((prev) => {
      const target = index + dir;
      if (target < 0 || target >= prev.option_definitions.length) return prev;
      const next = [...prev.option_definitions];
      [next[index], next[target]] = [next[target], next[index]];
      return {
        ...prev,
        option_definitions: next.map((d, i) => ({ ...d, sort_index: i })),
      };
    });
    markDirty();
  }

  function removeOptionDef(index: number) {
    setConfig((prev) => ({
      ...prev,
      option_definitions: prev.option_definitions.filter((_, i) => i !== index),
    }));
    markDirty();
  }

  async function handleUploadFiles(files: File[]) {
    if (!product || !files.length) return;
    setUploadingMedia(true);
    let uploaded = 0;
    let failed = 0;
    try {
      for (const file of files) {
        const mediaKind = inferMediaKind(file);
        if (!mediaKind) {
          toast.error(`Unsupported file type: ${file.name}`);
          failed += 1;
          continue;
        }
        try {
          const fd = new FormData();
          fd.append('file', file);
          fd.append('media_kind', mediaKind);
          fd.append('title', file.name);
          fd.append('is_public', 'true');
          await api('POST', `/metals/catalog/products/${product.id}/media`, fd);
          uploaded += 1;
        } catch (e: any) {
          failed += 1;
          toast.error(e?.message || `Failed to upload ${file.name}`);
        }
      }
      if (uploaded > 0) {
        toast.success(uploaded === 1 ? 'File uploaded' : `${uploaded} files uploaded`);
        await refetch();
      }
      if (failed > 0 && uploaded === 0) {
        // individual errors already toasted
      }
    } finally {
      setUploadingMedia(false);
    }
  }

  async function handleSetPrimaryMedia(mediaId: string) {
    if (!product) return;
    try {
      await api('PATCH', `/metals/catalog/products/${product.id}/media/${mediaId}`, {
        is_primary: true,
      });
      toast.success('Primary image updated');
      await refetch();
    } catch (e: any) {
      toast.error(e?.message || 'Failed to set primary image');
    }
  }

  async function handleToggleMediaPublic(mediaId: string, currentPublic: boolean) {
    if (!product) return;
    try {
      await api('PATCH', `/metals/catalog/products/${product.id}/media/${mediaId}`, {
        is_public: !currentPublic,
      });
      toast.success(!currentPublic ? 'Shown on website' : 'Hidden from website');
      await refetch();
    } catch (e: any) {
      toast.error(e?.message || 'Failed to update visibility');
    }
  }

  async function handleDeleteMedia(mediaId: string) {
    if (!product) return;
    const ok = await confirm({
      title: 'Remove this file?',
      message: 'This removes the file from this product. Files still used by other products are kept.',
      confirmText: 'Remove',
    });
    if (!ok) return;
    try {
      await api('DELETE', `/metals/catalog/products/${product.id}/media/${mediaId}`);
      toast.success('File removed');
      await refetch();
    } catch (e: any) {
      toast.error(e?.message || 'Failed to remove file');
    }
  }

  async function handleMoveMediaInGroup(mediaId: string, dir: -1 | 1, group: ProductMediaItem[]) {
    if (!product?.media) return;
    const groupIndex = group.findIndex((m) => m.id === mediaId);
    const swapWith = groupIndex + dir;
    if (groupIndex < 0 || swapWith < 0 || swapWith >= group.length) return;
    const fromId = group[groupIndex].id;
    const toId = group[swapWith].id;
    const ids = product.media.map((m) => m.id);
    const fromPos = ids.indexOf(fromId);
    const toPos = ids.indexOf(toId);
    if (fromPos < 0 || toPos < 0) return;
    [ids[fromPos], ids[toPos]] = [ids[toPos], ids[fromPos]];
    try {
      await api('PUT', `/metals/catalog/products/${product.id}/media/reorder`, { media_ids: ids });
      await refetch();
    } catch (e: any) {
      toast.error(e?.message || 'Failed to reorder');
    }
  }

  if (!open) return null;

  const isArchived = product?.lifecycle_status === 'archived';
  const categories = catData?.items || [];

  return (
    <AppModal
      open={open}
      onClose={() => void handleClose()}
      size="lg"
      dialogClassName="!max-w-5xl"
      bodyClassName="bg-gray-50"
      headerContent={
        <div className="flex items-center gap-3 min-w-0">
          <div className={uiPageHeader.iconTile}>
            <Package className="h-4 w-4" />
          </div>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-semibold text-gray-900 truncate">
                {name || (isNew ? 'New Catalog Product' : 'Untitled Product')}
              </h2>
              <AppBadge
                variant={
                  salesMode === 'configurable'
                    ? 'info'
                    : salesMode === 'standard_fixed'
                      ? 'neutral'
                      : 'warning'
                }
              >
                {salesModeLabel(salesMode)}
              </AppBadge>
              {product && !isNew && (
                <AppBadge
                  variant={
                    isArchived ? 'neutral' : product.is_published ? 'success' : 'warning'
                  }
                >
                  {lifecycleLabel(product.lifecycle_status, product.is_published)}
                </AppBadge>
              )}
              {dirty && <AppBadge variant="warning">Unsaved Changes</AppBadge>}
            </div>
            <p className="text-xs text-gray-500 mt-0.5 truncate">
              {isNew
                ? 'Fill General details and click Create Draft to unlock media, options, and publishing.'
                : 'Configure product details, photos, options, and website visibility'}
            </p>
          </div>
        </div>
      }
      footer={
        <div className="flex flex-wrap items-center justify-between gap-2 w-full">
          <div className="flex flex-wrap items-center gap-2">
            <AppButton variant="secondary" size="sm" onClick={() => void handleClose()}>
              Close
            </AppButton>
            {!isNew && canWrite && (
              <AppButton variant="secondary" size="sm" disabled={saving} onClick={handleDuplicate}>
                <Copy className="w-3.5 h-3.5 mr-1.5" />
                Duplicate
              </AppButton>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {canWrite && (
              <AppButton variant="primary" size="sm" disabled={saving} onClick={handleSaveDraft}>
                <Save className="w-3.5 h-3.5 mr-1.5" />
                {isNew ? 'Create Draft' : 'Save Draft'}
              </AppButton>
            )}
            {!isNew && canPublish && !isArchived && (
              <AppButton
                variant={product?.is_published ? 'secondary' : 'primary'}
                size="sm"
                disabled={saving}
                onClick={handlePublishToggle}
              >
                <Globe className="w-3.5 h-3.5 mr-1.5" />
                {product?.is_published ? 'Unpublish' : 'Publish'}
              </AppButton>
            )}
          </div>
        </div>
      }
    >
      {/* 6-Tab Navigation Bar (fixed above scrollable body) */}
      <div className="shrink-0 flex flex-wrap items-center gap-1.5 border-b border-gray-200 bg-white px-4 py-2.5 sm:px-5">
        {TABS.map((t) => {
          const st = tabStatus[t.id];
          const active = activeTab === t.id;
          return (
            <button
              key={t.id}
              type="button"
              onClick={() => setActiveTab(t.id)}
              className={getAppTabButtonClassName(active, 'brand', 'sm')}
            >
              <span>{t.label}</span>
              {st.errors > 0 ? (
                <span
                  className={uiCx(
                    'w-1.5 h-1.5 rounded-full',
                    active ? 'bg-white' : 'bg-red-600'
                  )}
                  title={`${st.errors} invalid error(s)`}
                />
              ) : st.warnings > 0 ? (
                <span
                  className={uiCx(
                    'w-1.5 h-1.5 rounded-full',
                    active ? 'bg-amber-200' : 'bg-amber-500'
                  )}
                  title={`${st.warnings} incomplete item(s)`}
                />
              ) : null}
            </button>
          );
        })}
      </div>

      {!isNew && isLoading ? (
        <LoadingOverlay isLoading={true}>
          <div className="min-h-[300px]" />
        </LoadingOverlay>
      ) : (
        <div className={uiCx('flex-1 min-h-0 overflow-y-auto p-4 sm:p-5', uiSpacing.pageStack)}>

      {/* TAB 1: GENERAL INFORMATION */}
      {activeTab === 'general' && (
        <AppCard bodyClassName="p-5 space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-semibold text-gray-700 mb-1">
                Product Name *
              </label>
              <AppInput
                value={name}
                disabled={!canWrite}
                onChange={(e) => {
                  setName(e.target.value);
                  if (!slugTouched) setSlug(slugifyClient(e.target.value));
                  markDirty();
                }}
                placeholder="e.g. Custom Z-Bar Flashing"
              />
            </div>
            <div>
              <label className="block text-xs font-semibold text-gray-700 mb-1">
                Category
              </label>
              <AppSelect
                value={categoryId}
                disabled={!canWrite}
                onChange={(e) => {
                  setCategoryId(e.target.value);
                  markDirty();
                }}
                options={[
                  { value: '', label: 'Uncategorized' },
                  ...categories.map((c) => ({ value: c.id, label: c.name })),
                ]}
              />
            </div>
          </div>

          <div>
            <label className="block text-xs font-semibold text-gray-700 mb-1">
              Short Description
            </label>
            <AppInput
              value={shortDescription}
              disabled={!canWrite}
              onChange={(e) => {
                setShortDescription(e.target.value);
                markDirty();
              }}
              placeholder="Concise one-line summary shown on catalog cards"
            />
          </div>

          <div>
            <label className="block text-xs font-semibold text-gray-700 mb-1">
              Full Description
            </label>
            <AppTextarea
              rows={5}
              value={description}
              disabled={!canWrite}
              onChange={(e) => {
                setDescription(e.target.value);
                markDirty();
              }}
              placeholder="Detailed product notes..."
            />
          </div>
        </AppCard>
      )}

      {/* TAB 2: IMAGES & DOCUMENTS */}
      {activeTab === 'media' && (() => {
        const allMedia = product?.media || [];
        const photos = allMedia.filter(isPhotoMedia);
        const documents = allMedia.filter((m) => !isPhotoMedia(m));
        return (
          <AppCard bodyClassName="p-4 space-y-4">
            {isNew ? (
              <div className="p-3 rounded-lg bg-amber-50 border border-amber-200 text-sm text-amber-900">
                Save the product draft first to add photos and documents.
              </div>
            ) : (
              <>
                {canWrite && (
                  <div className="space-y-1">
                    <AppFileUpload
                      mode="multiple"
                      value={[]}
                      onChange={() => {}}
                      accept={MEDIA_UPLOAD_ACCEPT}
                      label="Add photos or documents"
                      fieldHint="Photos & documents\n\nDrag and drop, or click to browse. Images become photos; PDFs and CAD files go under Documents. New files are public until you hide them."
                      disabled={uploadingMedia}
                      dropZoneClassName="!py-3 !px-3"
                      onFilesSelected={handleUploadFiles}
                    />
                    {uploadingMedia ? (
                      <p className="text-xs text-gray-500">Uploading…</p>
                    ) : null}
                  </div>
                )}

                <div className="space-y-2">
                  <div className="text-sm font-semibold text-gray-900">Photos</div>
                  {photos.length === 0 ? (
                    <p className="text-xs text-gray-500">No photos yet.</p>
                  ) : (
                    <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-2">
                      {photos.map((m, idx) => (
                        <div
                          key={m.id}
                          className="border border-gray-200 rounded-lg p-2 bg-white flex flex-col gap-1.5"
                        >
                          <div className="h-24 rounded bg-gray-100 overflow-hidden flex items-center justify-center relative">
                            <img
                              src={withFileAccessToken(m.staff_url)}
                              alt={m.alt_text || m.title || ''}
                              className="w-full h-full object-cover"
                            />
                            {m.is_primary && (
                              <span className="absolute top-1 left-1 px-1.5 py-0.5 rounded bg-amber-500 text-white text-[9px] font-bold flex items-center gap-0.5">
                                <Star className="w-2.5 h-2.5 fill-current" /> Primary
                              </span>
                            )}
                            {!m.is_public && (
                              <span className="absolute top-1 right-1 px-1.5 py-0.5 rounded bg-gray-800/80 text-white text-[9px] font-semibold">
                                Hidden
                              </span>
                            )}
                          </div>
                          <div className="text-[11px] font-medium text-gray-900 truncate" title={m.title || 'Photo'}>
                            {m.title || 'Photo'}
                          </div>
                          {canWrite && (
                            <div className="flex items-center justify-between">
                              <div className="flex items-center gap-0.5">
                                <AppButton
                                  variant="ghost"
                                  size="sm"
                                  disabled={idx === 0}
                                  onClick={() => handleMoveMediaInGroup(m.id, -1, photos)}
                                  title="Move up"
                                >
                                  <ArrowUp className="w-3 h-3" />
                                </AppButton>
                                <AppButton
                                  variant="ghost"
                                  size="sm"
                                  disabled={idx === photos.length - 1}
                                  onClick={() => handleMoveMediaInGroup(m.id, 1, photos)}
                                  title="Move down"
                                >
                                  <ArrowDown className="w-3 h-3" />
                                </AppButton>
                                {!m.is_primary && (
                                  <AppButton
                                    variant="ghost"
                                    size="sm"
                                    onClick={() => handleSetPrimaryMedia(m.id)}
                                    title="Set as primary photo"
                                  >
                                    <Star className="w-3 h-3 text-amber-500" />
                                  </AppButton>
                                )}
                              </div>
                              <div className="flex items-center gap-0.5">
                                <AppButton
                                  variant="ghost"
                                  size="sm"
                                  onClick={() => handleToggleMediaPublic(m.id, m.is_public)}
                                  title={m.is_public ? 'Hide from website' : 'Show on website'}
                                >
                                  {m.is_public ? (
                                    <EyeOff className="w-3 h-3 text-gray-600" />
                                  ) : (
                                    <Eye className="w-3 h-3 text-gray-600" />
                                  )}
                                </AppButton>
                                <AppButton
                                  variant="ghost"
                                  size="sm"
                                  onClick={() => handleDeleteMedia(m.id)}
                                  title="Remove"
                                >
                                  <Trash2 className="w-3 h-3 text-red-600" />
                                </AppButton>
                              </div>
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="space-y-2">
                  <div className="text-sm font-semibold text-gray-900">Documents</div>
                  {documents.length === 0 ? (
                    <p className="text-xs text-gray-500">No documents yet.</p>
                  ) : (
                    <div className="space-y-1.5">
                      {documents.map((m, idx) => (
                        <div
                          key={m.id}
                          className="border border-gray-200 rounded-lg px-3 py-2 bg-white flex items-center gap-3"
                        >
                          <FileText className="w-4 h-4 text-gray-400 shrink-0" />
                          <div className="min-w-0 flex-1">
                            <div className="text-xs font-semibold text-gray-900 truncate">
                              {m.title || 'Document'}
                            </div>
                            <div className="text-[11px] text-gray-500">
                              {m.media_kind === 'cad_file' ? 'CAD file' : 'PDF'}
                              {!m.is_public ? ' · Hidden' : ''}
                            </div>
                          </div>
                          {canWrite && (
                            <div className="flex items-center gap-0.5 shrink-0">
                              <AppButton
                                variant="ghost"
                                size="sm"
                                disabled={idx === 0}
                                onClick={() => handleMoveMediaInGroup(m.id, -1, documents)}
                                title="Move up"
                              >
                                <ArrowUp className="w-3 h-3" />
                              </AppButton>
                              <AppButton
                                variant="ghost"
                                size="sm"
                                disabled={idx === documents.length - 1}
                                onClick={() => handleMoveMediaInGroup(m.id, 1, documents)}
                                title="Move down"
                              >
                                <ArrowDown className="w-3 h-3" />
                              </AppButton>
                              <AppButton
                                variant="ghost"
                                size="sm"
                                onClick={() => handleToggleMediaPublic(m.id, m.is_public)}
                                title={m.is_public ? 'Hide from website' : 'Show on website'}
                              >
                                {m.is_public ? (
                                  <EyeOff className="w-3 h-3 text-gray-600" />
                                ) : (
                                  <Eye className="w-3 h-3 text-gray-600" />
                                )}
                              </AppButton>
                              <AppButton
                                variant="ghost"
                                size="sm"
                                onClick={() => handleDeleteMedia(m.id)}
                                title="Remove"
                              >
                                <Trash2 className="w-3 h-3 text-red-600" />
                              </AppButton>
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </>
            )}
          </AppCard>
        );
      })()}

      {/* TAB 3: TECHNICAL SPECIFICATIONS (Structured Editor — No Raw JSON) */}
      {activeTab === 'specs' && (
        <AppCard bodyClassName="p-5 space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-sm font-bold text-gray-900">Technical Specifications</h2>
              <p className="text-xs text-gray-500">
                Structured specification rows displayed on the public product specification table. Use commas for multi-value lists.
              </p>
            </div>
            {canWrite && (
              <AppButton
                variant="secondary"
                size="sm"
                onClick={() => {
                  setSpecRows((prev) => [...prev, { key: '', value: '' }]);
                  markDirty();
                }}
              >
                <Plus className="w-3.5 h-3.5 mr-1" />
                Add Specification
              </AppButton>
            )}
          </div>

          <div className="space-y-2">
            {specRows.map((row, idx) => (
              <div key={idx} className="grid grid-cols-12 gap-2 items-center">
                <div className="col-span-4">
                  <AppInput
                    value={row.key}
                    disabled={!canWrite}
                    placeholder="e.g. Standard Lengths"
                    onChange={(e) => {
                      const next = [...specRows];
                      next[idx] = { ...next[idx], key: e.target.value };
                      setSpecRows(next);
                      markDirty();
                    }}
                  />
                </div>
                <div className="col-span-7">
                  <AppInput
                    value={row.value}
                    disabled={!canWrite}
                    placeholder="e.g. 10 ft, 12 ft"
                    onChange={(e) => {
                      const next = [...specRows];
                      next[idx] = { ...next[idx], value: e.target.value };
                      setSpecRows(next);
                      markDirty();
                    }}
                  />
                </div>
                <div className="col-span-1 text-right">
                  {canWrite && (
                    <AppButton
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        setSpecRows((prev) => prev.filter((_, i) => i !== idx));
                        markDirty();
                      }}
                    >
                      <Trash2 className="w-3.5 h-3.5 text-red-600" />
                    </AppButton>
                  )}
                </div>
              </div>
            ))}
            {specRows.length === 0 && (
              <div className="text-sm text-gray-500 py-6 text-center border border-dashed border-gray-300 rounded-lg">
                No technical specifications added yet.
              </div>
            )}
          </div>
        </AppCard>
      )}

      {/* TAB 4: PRODUCT OPTIONS (Connected Configuration + Complete Option Builder) */}
      {activeTab === 'options' && (
        <div className="space-y-5">
          {/* Template Quick Apply */}
          {!isNew && canWrite && (libs?.templates?.length || 0) > 0 && (
            <AppCard bodyClassName="p-4 flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="text-xs font-bold text-gray-900">Apply Configuration Template</div>
                <div className="text-[11px] text-gray-500">
                  Pre-populate materials, coatings, gauges, colours, and option definitions from a reusable template.
                </div>
              </div>
              <div className="flex items-center gap-2">
                <select
                  value={selectedTemplateId}
                  onChange={(e) => setSelectedTemplateId(e.target.value)}
                  className="min-w-[220px] rounded-lg border border-gray-300 bg-white px-2.5 py-1.5 text-sm text-gray-900 focus:border-brand-red focus:outline-none"
                >
                  <option value="">Choose a template...</option>
                  {libs?.templates.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name}
                    </option>
                  ))}
                </select>
                <AppButton
                  variant="secondary"
                  size="sm"
                  disabled={!selectedTemplateId || saving}
                  onClick={handleApplyTemplate}
                >
                  Apply
                </AppButton>
              </div>
            </AppCard>
          )}

          {/* 1. Available Materials */}
          <AppCard bodyClassName="p-5 space-y-4">
            <div>
              <h2 className="text-sm font-bold text-gray-900">
                Available Materials ({config.materials.length} selected)
              </h2>
              <p className="text-xs text-gray-500">
                Select which materials customers can choose for this product. Leave unchecked if the product does not offer material choices.
              </p>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-2.5">
              {(libs?.materials || []).map((mat) => {
                const isSelected = selectedMaterialIds.has(mat.id);
                return (
                  <div
                    key={mat.id}
                    className={uiCx(
                      'rounded-lg border p-3 transition-colors',
                      isSelected ? 'border-brand-red/40 bg-red-50/20' : 'border-gray-200 bg-white'
                    )}
                  >
                    <AppCheckbox
                      checked={isSelected}
                      disabled={!canWrite}
                      onChange={() => handleToggleMaterial(mat.id)}
                      label={mat.name}
                    />
                  </div>
                );
              })}
              {(libs?.materials || []).length === 0 && (
                <div className="col-span-full text-xs text-gray-500">
                  No materials configured in Catalog Libraries yet.
                </div>
              )}
            </div>
          </AppCard>

          {/* 2. Available Colours */}
          <AppCard bodyClassName="p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-bold text-gray-900">
                  Available Colours ({config.colours.length} selected)
                </h2>
                <p className="text-xs text-gray-500">
                  Filtered automatically by the materials selected above. Choose which colours are offered for this product.
                </p>
              </div>
              {canWrite && (
                <div className="flex items-center gap-2">
                  <AppButton variant="secondary" size="sm" onClick={handleSelectAllVisibleColours}>
                    Select All Visible ({compatibleColours.length})
                  </AppButton>
                  <AppButton variant="ghost" size="sm" onClick={handleDeselectVisibleColours}>
                    Clear Visible
                  </AppButton>
                </div>
              )}
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
              <AppInput
                value={colourSearch}
                onChange={(e) => setColourSearch(e.target.value)}
                placeholder="Search colours..."
              />
              <AppSelect
                value={colourCollectionFilter}
                onChange={(e) => setColourCollectionFilter(e.target.value)}
                options={[
                  { value: '', label: 'All Collections' },
                  ...availableCollections.map((col) => ({ value: col, label: col })),
                ]}
              />
              <AppSelect
                value={colourMaterialFilter}
                onChange={(e) => setColourMaterialFilter(e.target.value)}
                options={[
                  { value: '', label: 'All Materials' },
                  ...(libs?.materials || []).map((m) => ({ value: m.id, label: m.name })),
                ]}
              />
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-2.5 max-h-[340px] overflow-y-auto pr-1">
              {compatibleColours.map((col) => {
                const selected = selectedColourIds.has(col.id);
                return (
                  <button
                    key={col.id}
                    type="button"
                    disabled={!canWrite}
                    onClick={() => handleToggleColour(col.id)}
                    className={uiCx(
                      'text-left p-2 rounded-lg border transition-all',
                      selected
                        ? 'border-brand-red ring-2 ring-brand-red/20 bg-red-50/30'
                        : 'border-gray-200 bg-white hover:border-gray-300'
                    )}
                  >
                    <div
                      className="h-10 rounded mb-1.5 border border-gray-200 overflow-hidden flex items-center justify-center bg-gray-100"
                      style={col.hex_code ? { backgroundColor: col.hex_code } : undefined}
                    >
                      {col.swatch_image_url ? (
                        <img
                          src={withFileAccessToken(col.swatch_image_url)}
                          alt={col.name}
                          className="w-full h-full object-cover"
                        />
                      ) : !col.hex_code ? (
                        <span className="text-[10px] text-gray-400">No Swatch</span>
                      ) : null}
                    </div>
                    <div className="text-xs font-semibold text-gray-900 truncate">{col.name}</div>
                    <div className="text-[10px] text-gray-500 truncate">
                      {col.collection || col.supplier || 'Standard'}
                    </div>
                    {col.needs_swatch_review && (
                      <div className="text-[10px] text-amber-700 font-medium mt-0.5">
                        Review swatch
                      </div>
                    )}
                  </button>
                );
              })}
              {compatibleColours.length === 0 && (
                <div className="col-span-full py-6 text-center text-xs text-gray-500">
                  No colours match the selected materials and filters.
                </div>
              )}
            </div>
          </AppCard>

          {/* 3. Sizes & Dimensions (Fixed List or Min–Max Range) */}
          <AppCard bodyClassName="p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-bold text-gray-900">
                  Sizes &amp; Dimensions (
                  {
                    config.option_definitions.filter(
                      (o) => o.option_type === 'preset_values' || o.option_type === 'variable_range'
                    ).length
                  }
                  )
                </h2>
                <p className="text-xs text-gray-500">
                  Offer either a list of fixed sizes (e.g. 20, 50, 80 in) or a custom range between a minimum and maximum size.
                </p>
              </div>
              {canWrite && (
                <div className="flex flex-wrap gap-1.5">
                  <AppButton variant="secondary" size="sm" onClick={() => addOptionDefinition('preset_values')}>
                    + Fixed Sizes (A, B, C)
                  </AppButton>
                  <AppButton variant="secondary" size="sm" onClick={() => addOptionDefinition('variable_range')}>
                    + Size Range (Min to Max)
                  </AppButton>
                </div>
              )}
            </div>

            <div className="space-y-3">
              {config.option_definitions.map((opt, idx) => {
                if (opt.option_type !== 'preset_values' && opt.option_type !== 'variable_range') {
                  return null;
                }
                return (
                <div key={idx} className="border border-gray-200 rounded-lg p-4 bg-gray-50/50 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <AppBadge variant="info">
                        {opt.option_type === 'preset_values' ? 'Fixed Sizes' : 'Size Range'}
                      </AppBadge>
                      <span className="text-xs font-semibold text-gray-900">
                        {opt.label || 'Untitled Size Rule'}
                      </span>
                    </div>
                    {canWrite && (
                      <div className="flex items-center gap-1">
                        <AppButton variant="ghost" size="sm" disabled={idx === 0} onClick={() => moveOptionDef(idx, -1)}>
                          <ArrowUp className="w-3.5 h-3.5" />
                        </AppButton>
                        <AppButton
                          variant="ghost"
                          size="sm"
                          disabled={idx === config.option_definitions.length - 1}
                          onClick={() => moveOptionDef(idx, 1)}
                        >
                          <ArrowDown className="w-3.5 h-3.5" />
                        </AppButton>
                        <AppButton variant="ghost" size="sm" onClick={() => removeOptionDef(idx)}>
                          <Trash2 className="w-3.5 h-3.5 text-red-600" />
                        </AppButton>
                      </div>
                    )}
                  </div>

                  <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                    <div>
                      <label className="block text-[11px] font-semibold text-gray-600 mb-1">
                        Size Name *
                      </label>
                      <AppInput
                        value={opt.label}
                        disabled={!canWrite}
                        placeholder="e.g. Length or Width"
                        onChange={(e) => {
                          const nextLabel = e.target.value;
                          updateOptionDef(idx, {
                            label: nextLabel,
                            code: slugifyClient(nextLabel) || opt.code,
                          });
                        }}
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] font-semibold text-gray-600 mb-1">
                        Unit (e.g. in, ft, mm)
                      </label>
                      <AppInput
                        value={opt.unit_code || ''}
                        disabled={!canWrite}
                        onChange={(e) => updateOptionDef(idx, { unit_code: e.target.value || null })}
                      />
                    </div>
                    <div className="flex items-end pb-1.5">
                      <AppCheckbox
                        checked={opt.is_required}
                        disabled={!canWrite}
                        onChange={(checked) => updateOptionDef(idx, { is_required: checked })}
                        label="Required selection"
                      />
                    </div>
                  </div>

                  {/* Type-specific controls */}
                  {opt.option_type === 'variable_range' && (
                    <div className="grid grid-cols-2 md:grid-cols-4 gap-3 bg-white p-3 rounded border border-gray-200">
                      <div>
                        <label className="block text-[11px] font-semibold text-gray-600 mb-1">Min Value *</label>
                        <AppInput
                          type="number"
                          step="any"
                          value={opt.min_value ?? ''}
                          disabled={!canWrite}
                          onChange={(e) =>
                            updateOptionDef(idx, { min_value: e.target.value === '' ? null : Number(e.target.value) })
                          }
                        />
                      </div>
                      <div>
                        <label className="block text-[11px] font-semibold text-gray-600 mb-1">Max Value *</label>
                        <AppInput
                          type="number"
                          step="any"
                          value={opt.max_value ?? ''}
                          disabled={!canWrite}
                          onChange={(e) =>
                            updateOptionDef(idx, { max_value: e.target.value === '' ? null : Number(e.target.value) })
                          }
                        />
                      </div>
                      <div>
                        <label className="block text-[11px] font-semibold text-gray-600 mb-1">Step</label>
                        <AppInput
                          type="number"
                          step="any"
                          value={opt.step_value ?? ''}
                          disabled={!canWrite}
                          onChange={(e) =>
                            updateOptionDef(idx, { step_value: e.target.value === '' ? null : Number(e.target.value) })
                          }
                        />
                      </div>
                      <div>
                        <label className="block text-[11px] font-semibold text-gray-600 mb-1">Default Value</label>
                        <AppInput
                          value={opt.default_value_text || ''}
                          disabled={!canWrite}
                          onChange={(e) => updateOptionDef(idx, { default_value_text: e.target.value || null })}
                        />
                      </div>
                    </div>
                  )}

                  {opt.option_type === 'preset_values' && (
                    <div className="bg-white p-3 rounded border border-gray-200 space-y-2">
                      <div className="flex items-center justify-between">
                        <span className="text-[11px] font-semibold text-gray-700">
                          Allowed Preset Values
                        </span>
                        {canWrite && (
                          <AppButton
                            variant="secondary"
                            size="sm"
                            onClick={() =>
                              updateOptionDef(idx, {
                                values: [
                                  ...opt.values,
                                  {
                                    value_text: '',
                                    numeric_value: null,
                                    label: '',
                                    is_default: false,
                                    sort_index: opt.values.length,
                                    is_active: true,
                                  },
                                ],
                              })
                            }
                          >
                            + Add Value
                          </AppButton>
                        )}
                      </div>
                      {opt.values.map((v, vIdx) => (
                        <div key={vIdx} className="grid grid-cols-12 gap-2 items-center">
                          <div className="col-span-4">
                            <AppInput
                              value={v.value_text}
                              disabled={!canWrite}
                              placeholder="Value (e.g. 20)"
                              onChange={(e) => {
                                const nextVals = [...opt.values];
                                const num = Number(e.target.value);
                                nextVals[vIdx] = {
                                  ...nextVals[vIdx],
                                  value_text: e.target.value,
                                  numeric_value: Number.isFinite(num) && e.target.value.trim() !== '' ? num : null,
                                };
                                updateOptionDef(idx, { values: nextVals });
                              }}
                            />
                          </div>
                          <div className="col-span-5">
                            <AppInput
                              value={v.label || ''}
                              disabled={!canWrite}
                              placeholder="Display label (e.g. 20 in)"
                              onChange={(e) => {
                                const nextVals = [...opt.values];
                                nextVals[vIdx] = { ...nextVals[vIdx], label: e.target.value };
                                updateOptionDef(idx, { values: nextVals });
                              }}
                            />
                          </div>
                          <div className="col-span-2">
                            <AppCheckbox
                              checked={opt.default_value_text === v.value_text && v.value_text !== ''}
                              disabled={!canWrite}
                              onChange={() =>
                                updateOptionDef(idx, { default_value_text: v.value_text || null })
                              }
                              label="Default"
                            />
                          </div>
                          <div className="col-span-1 text-right">
                            {canWrite && (
                              <AppButton
                                variant="ghost"
                                size="sm"
                                onClick={() =>
                                  updateOptionDef(idx, {
                                    values: opt.values.filter((_, i) => i !== vIdx),
                                  })
                                }
                              >
                                <Trash2 className="w-3.5 h-3.5 text-red-600" />
                              </AppButton>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}

                  {opt.option_type === 'fixed_value' && (
                    <div className="bg-white p-3 rounded border border-gray-200">
                      <label className="block text-[11px] font-semibold text-gray-600 mb-1">
                        Fixed Value *
                      </label>
                      <AppInput
                        value={opt.fixed_value_text || ''}
                        disabled={!canWrite}
                        onChange={(e) => updateOptionDef(idx, { fixed_value_text: e.target.value })}
                        placeholder="e.g. 120 in"
                      />
                    </div>
                  )}

                  {opt.option_type === 'library_selection' && (
                    <div className="bg-white p-3 rounded border border-gray-200">
                      <label className="block text-[11px] font-semibold text-gray-600 mb-1">
                        Linked Shared Library *
                      </label>
                      <select className="w-full rounded-lg border border-gray-300 bg-white px-2.5 py-1.5 text-sm text-gray-900 focus:border-brand-red focus:outline-none disabled:bg-gray-100"
                        value={opt.library_type || 'colour'}
                        disabled={!canWrite}
                        onChange={(e) =>
                          updateOptionDef(idx, { library_type: e.target.value as any })
                        }
                      >
                        <option value="material">Material</option>
                        <option value="gauge">Gauge</option>
                        <option value="coating">Coating</option>
                        <option value="colour">Colour</option>
                        <option value="optional_service">Optional Service</option>
                      </select>
                    </div>
                  )}
                </div>
                );
              })}
              {config.option_definitions.filter(
                (o) => o.option_type === 'preset_values' || o.option_type === 'variable_range'
              ).length === 0 && (
                <div className="text-xs text-gray-500 text-center py-6 border border-dashed border-gray-300 rounded-lg">
                  No size options added yet. Use the buttons above to add Fixed Sizes (A, B, C) or a Size Range (Min to Max).
                </div>
              )}
            </div>
          </AppCard>

          {/* 4. Optional Services */}
          <AppCard bodyClassName="p-5 space-y-3">
            <div>
              <h2 className="text-sm font-bold text-gray-900">Optional Fabrication Services</h2>
              <p className="text-xs text-gray-500">
                Select optional shop services available for this product (pricing will be configured in Phase 3C).
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              {(libs?.optional_services || []).map((svc) => {
                const selected = selectedServiceIds.has(svc.id);
                return (
                  <button
                    key={svc.id}
                    type="button"
                    disabled={!canWrite}
                    onClick={() => handleToggleService(svc.id)}
                    className={uiCx(
                      'px-3 py-1.5 rounded-lg text-xs font-medium border transition-colors',
                      selected
                        ? 'bg-gray-900 text-white border-gray-900'
                        : 'bg-white text-gray-700 border-gray-300 hover:bg-gray-50'
                    )}
                  >
                    {svc.name}
                  </button>
                );
              })}
              {(libs?.optional_services || []).length === 0 && (
                <span className="text-xs text-gray-500">
                  No optional services configured in Shared Libraries yet.
                </span>
              )}
            </div>
          </AppCard>
        </div>
      )}

      {/* TAB 5: SALES MODE & COMMERCIAL SETTINGS (Progressive Complexity) */}
      {activeTab === 'commercial' && (
        <AppCard bodyClassName="p-5 space-y-5">
          <div>
            <h2 className="text-sm font-bold text-gray-900 mb-2">Sales Mode</h2>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              {(
                [
                  {
                    id: 'quote_only',
                    title: 'Quote Only',
                    desc: 'Customers request a custom quote. No public price or online checkout.',
                  },
                  {
                    id: 'standard_fixed',
                    title: 'Standard Fixed',
                    desc: 'Standard item with a fixed price (pricing rules connect in Phase 3C).',
                  },
                  {
                    id: 'configurable',
                    title: 'Configurable',
                    desc: 'Customers choose only from the Materials, Colours, and Sizes enabled for this product (per-option pricing in Phase 3C).',
                  },
                ] as const
              ).map((m) => (
                <button
                  key={m.id}
                  type="button"
                  disabled={!canWrite}
                  onClick={() => {
                    setSalesMode(m.id);
                    markDirty();
                  }}
                  className={uiCx(
                    'text-left p-3.5 rounded-lg border transition-all',
                    salesMode === m.id
                      ? 'border-brand-red bg-red-50/30 ring-2 ring-brand-red/20'
                      : 'border-gray-200 bg-white hover:border-gray-300'
                  )}
                >
                  <div className="text-sm font-bold text-gray-900">{m.title}</div>
                  <div className="text-xs text-gray-600 mt-1">{m.desc}</div>
                </button>
              ))}
            </div>
          </div>

          {salesMode !== 'quote_only' && (
            <>
              <div className="p-3.5 rounded-lg bg-blue-50 border border-blue-200 text-xs text-blue-900">
                <strong>Phase 3A Notice:</strong> Standard Fixed and Configurable modes capture administrative configuration intent. Online purchasing remains disabled until server-side pricing is implemented in Phase 3C.
              </div>

              <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                <div>
                  <label className="block text-xs font-semibold text-gray-700 mb-1">
                    Default Unit of Measure (UOM)
                  </label>
                  <AppSelect
                    value={defaultUomCode}
                    disabled={!canWrite}
                    onChange={(e) => {
                      setDefaultUomCode(e.target.value);
                      markDirty();
                    }}
                    options={[
                      { value: '', label: 'Select UOM...' },
                      ...(libs?.uoms || []).map((u) => ({
                        value: u.code,
                        label: `${u.label}${u.symbol ? ` (${u.symbol})` : ''}`,
                      })),
                    ]}
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-gray-700 mb-1">
                    Availability Status
                  </label>
                  <AppSelect
                    value={availabilityStatus}
                    disabled={!canWrite}
                    onChange={(e) => {
                      setAvailabilityStatus(e.target.value as AvailabilityStatus);
                      markDirty();
                    }}
                    options={[
                      { value: 'in_stock', label: 'In Stock' },
                      { value: 'made_to_order', label: 'Made to Order' },
                      { value: 'special_order', label: 'Special Order' },
                      { value: 'discontinued', label: 'Discontinued' },
                    ]}
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-gray-700 mb-1">
                    Lead Time Note
                  </label>
                  <AppInput
                    value={leadTimeNote}
                    disabled={!canWrite}
                    onChange={(e) => {
                      setLeadTimeNote(e.target.value);
                      markDirty();
                    }}
                    placeholder="e.g. 2–3 business days"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-gray-700 mb-1">
                    Min Order Qty
                  </label>
                  <AppInput
                    type="number"
                    step="any"
                    value={minOrderQty}
                    disabled={!canWrite}
                    onChange={(e) => {
                      setMinOrderQty(e.target.value);
                      markDirty();
                    }}
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-gray-700 mb-1">
                    Max Order Qty
                  </label>
                  <AppInput
                    type="number"
                    step="any"
                    value={maxOrderQty}
                    disabled={!canWrite}
                    onChange={(e) => {
                      setMaxOrderQty(e.target.value);
                      markDirty();
                    }}
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-gray-700 mb-1">
                    Quantity Step
                  </label>
                  <AppInput
                    type="number"
                    step="any"
                    value={qtyStep}
                    disabled={!canWrite}
                    onChange={(e) => {
                      setQtyStep(e.target.value);
                      markDirty();
                    }}
                  />
                </div>
              </div>
            </>
          )}

          <div className="pt-3 border-t border-gray-100 space-y-3">
            <AppCheckbox
              checked={allowCustomNotes}
              disabled={!canWrite}
              onChange={(checked) => {
                setAllowCustomNotes(checked);
                markDirty();
              }}
              label="Allow customers to include custom request notes"
            />
            {allowCustomNotes && (
              <div className="max-w-md">
                <label className="block text-xs font-semibold text-gray-700 mb-1">
                  Custom Request Prompt Label (optional)
                </label>
                <AppInput
                  value={customRequestLabel}
                  disabled={!canWrite}
                  onChange={(e) => {
                    setCustomRequestLabel(e.target.value);
                    markDirty();
                  }}
                  placeholder="e.g. Specify bend angles or custom cutouts"
                />
              </div>
            )}
          </div>
        </AppCard>
      )}

      {/* TAB 6: PREVIEW & PUBLISH */}
      {activeTab === 'publish' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          <div className="lg:col-span-7 space-y-4">
            <AppCard bodyClassName="p-5 space-y-4">
              <h2 className="text-sm font-bold text-gray-900">Publication Readiness &amp; Validation</h2>

              {(product?.validation?.invalid_errors?.length || 0) > 0 ? (
                <div className="p-3.5 rounded-lg bg-red-50 border border-red-200 space-y-1.5">
                  <div className="text-xs font-bold text-red-800 flex items-center gap-1.5">
                    <AlertCircle className="w-4 h-4" />
                    Invalid Configuration (Blocks Publishing)
                  </div>
                  <ul className="list-disc pl-5 text-xs text-red-700 space-y-1">
                    {product!.validation!.invalid_errors.map((e, i) => (
                      <li key={i}>{e.message}</li>
                    ))}
                  </ul>
                </div>
              ) : (
                <div className="p-3.5 rounded-lg bg-emerald-50 border border-emerald-200 text-xs text-emerald-800 flex items-center gap-2">
                  <CheckCircle2 className="w-4 h-4 shrink-0" />
                  No blocking configuration errors.
                </div>
              )}

              {(product?.validation?.incomplete_warnings?.length || 0) > 0 && (
                <div className="p-3.5 rounded-lg bg-amber-50 border border-amber-200 space-y-1.5">
                  <div className="text-xs font-bold text-amber-900 flex items-center gap-1.5">
                    <AlertTriangle className="w-4 h-4" />
                    Incomplete Checklist Items (Optional for Quote Only)
                  </div>
                  <ul className="list-disc pl-5 text-xs text-amber-800 space-y-1">
                    {product!.validation!.incomplete_warnings.map((w, i) => (
                      <li key={i}>{w.message}</li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="pt-3 border-t border-gray-100 flex flex-wrap items-center gap-2">
                {!isNew && canPublish && !isArchived && (
                  <AppButton
                    variant={product?.is_published ? 'secondary' : 'primary'}
                    disabled={saving}
                    onClick={handlePublishToggle}
                  >
                    <Globe className="w-4 h-4 mr-1.5" />
                    {product?.is_published ? 'Unpublish (Move to Draft)' : 'Publish to Website'}
                  </AppButton>
                )}
                {!isNew && canPublish && (
                  <AppButton variant="secondary" disabled={saving} onClick={handleArchiveRestore}>
                    {isArchived ? (
                      <>
                        <RotateCcw className="w-4 h-4 mr-1.5" /> Restore to Draft
                      </>
                    ) : (
                      <>
                        <Archive className="w-4 h-4 mr-1.5" /> Archive Product
                      </>
                    )}
                  </AppButton>
                )}
              </div>
            </AppCard>
          </div>

          {/* Public Catalog Card Preview */}
          <div className="lg:col-span-5">
            <AppCard bodyClassName="p-5 space-y-3">
              <div className="text-xs font-bold uppercase tracking-wider text-gray-500">
                Public Catalog Card Preview
              </div>
              <div className="border border-gray-200 rounded-lg overflow-hidden bg-white">
                <div className="aspect-[4/3] bg-gray-100 flex items-center justify-center overflow-hidden">
                  {product?.image_url ? (
                    <img
                      src={withFileAccessToken(product.image_url)}
                      alt={name}
                      className="w-full h-full object-cover"
                    />
                  ) : (
                    <ImageIcon className="w-10 h-10 text-gray-300" />
                  )}
                </div>
                <div className="p-4">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-brand-red">
                    {categories.find((c) => c.id === categoryId)?.name || 'MK Metals'}
                  </div>
                  <div className="text-base font-bold text-gray-900 mt-0.5">
                    {name || 'Product Name'}
                  </div>
                  {shortDescription && (
                    <p className="text-xs text-gray-600 mt-1 line-clamp-2">{shortDescription}</p>
                  )}
                  <div className="mt-3 pt-3 border-t border-gray-100 flex items-center justify-between">
                    <span className="text-xs font-semibold text-brand-red">Request a Quote →</span>
                    <span className="text-[11px] text-gray-400">Online checkout disabled</span>
                  </div>
                </div>
              </div>
            </AppCard>
          </div>
        </div>
      )}
        </div>
      )}
    </AppModal>
  );
}

export default MetalsProductEditorModal;
