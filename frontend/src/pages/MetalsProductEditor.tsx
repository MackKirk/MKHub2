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
  buildColourCatalogTree,
  filterColoursForCatalogSearch,
  type ColourCatalogPath,
} from '@/lib/metalsColourCatalog';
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
  AppChoiceCards,
  AppFileUpload,
  AppFormModal,
  AppInput,
  AppSelect,
  AppTabs,
  AppTextarea,
  uiBorders,
  uiCx,
  uiLayout,
  uiRadius,
  uiSpacing,
  uiTypography,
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

type TabId = 'general' | 'media' | 'options' | 'commercial' | 'publish';

const TABS: { id: TabId; label: string }[] = [
  { id: 'general', label: '1. General' },
  { id: 'media', label: '2. Media & Docs' },
  { id: 'options', label: '3. Options' },
  { id: 'commercial', label: '4. Commercial' },
  { id: 'publish', label: '5. Publish' },
];

function specValueToInput(value: unknown): string {
  if (value == null || value === '') return '';
  if (Array.isArray(value)) return value.map(String).join(', ');
  return String(value);
}

function parseCommaList(raw: string): string[] | null {
  const parts = raw
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
  return parts.length ? parts : null;
}

/** Build specs JSON from fixed General fields only (drops any other keys). */
function buildFixedSpecs(
  gauges: string,
  coverage: string,
  notes: string
): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  const gaugeList = parseCommaList(gauges);
  if (gaugeList) out.gauges = gaugeList;
  const coverageRaw = coverage.trim();
  if (coverageRaw) {
    out.coverage = coverageRaw.includes(',')
      ? coverageRaw
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean)
      : coverageRaw;
  }
  const notesRaw = notes.trim();
  if (notesRaw) out.notes = notesRaw;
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

  // Fixed optional technical specs (shown on website)
  const [specGauges, setSpecGauges] = useState('');
  const [specCoverage, setSpecCoverage] = useState('');
  const [specNotes, setSpecNotes] = useState('');

  // Connected Configuration & Option Builder state
  const [config, setConfig] = useState<ProductConfiguration>(EMPTY_CONFIGURATION);
  const [colourSearch, setColourSearch] = useState('');
  const [colourPath, setColourPath] = useState<Partial<ColourCatalogPath>>({});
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
      setSpecGauges('');
      setSpecCoverage('');
      setSpecNotes('');
      setConfig(EMPTY_CONFIGURATION);
      setColourSearch('');
      setColourPath({});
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
    setSpecGauges(specValueToInput(product.specs?.gauges));
    setSpecCoverage(specValueToInput(product.specs?.coverage));
    setSpecNotes(specValueToInput(product.specs?.notes));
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

;

  // Filter colours by product materials/coatings, then optional search
  const compatibleColours = useMemo(() => {
    const all = libs?.colours || [];
    const scoped = all.filter((col) => {
      if (selectedMaterialIds.size > 0 && col.material_id && !selectedMaterialIds.has(col.material_id)) {
        return false;
      }
      if (selectedCoatingIds.size > 0 && col.coating_id && !selectedCoatingIds.has(col.coating_id)) {
        return false;
      }
      return true;
    });
    return filterColoursForCatalogSearch(
      scoped,
      colourSearch,
      libs?.materials || [],
      libs?.coatings || []
    );
  }, [libs, selectedMaterialIds, selectedCoatingIds, colourSearch]);

  const colourTree = useMemo(
    () =>
      buildColourCatalogTree(
        compatibleColours,
        libs?.materials || [],
        libs?.coatings || []
      ),
    [compatibleColours, libs]
  );

  useEffect(() => {
    if (!colourTree.suppliers.length) {
      setColourPath({});
      return;
    }
    setColourPath((prev) => {
      const showSupplier = colourTree.suppliers.length > 1;
      const supplierNode =
        (showSupplier
          ? colourTree.suppliers.find((s) => s.key === prev.supplier)
          : null) || colourTree.suppliers[0];
      const collectionNode =
        supplierNode.collections.find((c) => c.key === prev.collection) ||
        supplierNode.collections[0];
      if (!collectionNode) return { supplier: supplierNode.key };
      const coatingNode =
        collectionNode.coatings.find((c) => c.key === prev.coatingId) ||
        collectionNode.coatings[0];
      if (!coatingNode) {
        return { supplier: supplierNode.key, collection: collectionNode.key };
      }
      const materialNode =
        coatingNode.materials.find((m) => m.key === prev.materialId) ||
        coatingNode.materials[0];
      if (!materialNode) {
        return {
          supplier: supplierNode.key,
          collection: collectionNode.key,
          coatingId: coatingNode.key,
        };
      }
      return {
        supplier: supplierNode.key,
        collection: collectionNode.key,
        coatingId: coatingNode.key,
        materialId: materialNode.key,
      };
    });
  }, [colourTree]);

  const colourSupplierNode = colourTree.suppliers.find((s) => s.key === colourPath.supplier);
  const colourCollectionNode = colourSupplierNode?.collections.find(
    (c) => c.key === colourPath.collection
  );
  const colourCoatingNode = colourCollectionNode?.coatings.find(
    (c) => c.key === colourPath.coatingId
  );
  const colourMaterialNode = colourCoatingNode?.materials.find(
    (m) => m.key === colourPath.materialId
  );
  const colourLeafList = colourMaterialNode?.colours || [];
  const showColourSupplierStep = colourTree.suppliers.length > 1;

  const materialNameById = useMemo(() => {
    const map = new Map<string, string>();
    for (const m of libs?.materials || []) map.set(m.id, m.name);
    return map;
  }, [libs]);

  const coatingNameById = useMemo(() => {
    const map = new Map<string, string>();
    for (const c of libs?.coatings || []) map.set(c.id, c.name);
    return map;
  }, [libs]);

  // Validation badges per tab
  const tabStatus = useMemo(() => {
    const map: Record<TabId, { errors: number; warnings: number }> = {
      general: { errors: 0, warnings: 0 },
      media: { errors: 0, warnings: 0 },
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
        specs: buildFixedSpecs(specGauges, specCoverage, specNotes),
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
      const added = colourLeafList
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
    const visibleIds = new Set(colourLeafList.map((c) => c.id));
    setConfig((prev) => ({
      ...prev,
      colours: prev.colours.filter((c) => !visibleIds.has(c.colour_id)),
    }));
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
        // Kept for OptionType exhaustiveness; not offered in the UI.
        code: `service_${idx + 1}`,
        label: 'Optional Service',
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

  const modalTitle = name || (isNew ? 'New Catalog Product' : 'Untitled Product');
  const modalDescription = isNew
    ? 'Fill General details and click Create Draft to unlock media, options, and publishing.'
    : 'Configure product details, photos, options, and website visibility.';

  const modalFooter = (
    <div className={uiCx(uiLayout.actionsRow, 'w-full justify-end')}>
      <AppButton variant="secondary" size="sm" onClick={() => void handleClose()}>
        Close
      </AppButton>
      {!isNew && canWrite && (
        <AppButton variant="secondary" size="sm" disabled={saving} onClick={handleDuplicate}>
          <Copy className="w-3.5 h-3.5 mr-1.5" />
          Duplicate
        </AppButton>
      )}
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
  );

  return (
    <AppFormModal
      open={open}
      onClose={() => void handleClose()}
      layout="detail"
      size="lg"
      dialogClassName="!max-w-5xl"
      title={modalTitle}
      description={modalDescription}
      headerExtra={
        <div className={uiCx(uiLayout.actionsRow, 'mr-1')}>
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
              variant={isArchived ? 'neutral' : product.is_published ? 'success' : 'warning'}
            >
              {lifecycleLabel(product.lifecycle_status, product.is_published)}
            </AppBadge>
          )}
          {dirty && <AppBadge variant="warning">Unsaved</AppBadge>}
        </div>
      }
      footer={modalFooter}
    >
      {!isNew && isLoading ? (
        <LoadingOverlay isLoading={true}>
          <div className="min-h-[240px]" />
        </LoadingOverlay>
      ) : (
        <div className={uiCx(uiSpacing.cardPadding, uiSpacing.sectionStack)}>
          <AppTabs
            size="sm"
            value={activeTab}
            onChange={(key) => setActiveTab(key as TabId)}
            tabs={TABS.map((t) => {
              const st = tabStatus[t.id];
              const issueCount = st.errors + st.warnings;
              return {
                key: t.id,
                label: t.label,
                count: issueCount > 0 ? issueCount : undefined,
              };
            })}
          />

      {/* TAB 1: GENERAL INFORMATION */}
      {activeTab === 'general' && (
        <AppCard bodyClassName={uiSpacing.sectionStack}>
          <div className={uiLayout.sectionGrid2}>
            <AppInput
              label="Product Name *"
              value={name}
              disabled={!canWrite}
              onChange={(e) => {
                setName(e.target.value);
                if (!slugTouched) setSlug(slugifyClient(e.target.value));
                markDirty();
              }}
              placeholder="e.g. Custom Z-Bar Flashing"
            />
            <AppSelect
              label="Category"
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

          <AppInput
            label="Short Description"
            value={shortDescription}
            disabled={!canWrite}
            onChange={(e) => {
              setShortDescription(e.target.value);
              markDirty();
            }}
            placeholder="Concise one-line summary shown on catalog cards"
          />

          <AppTextarea
            label="Full Description"
            rows={5}
            value={description}
            disabled={!canWrite}
            onChange={(e) => {
              setDescription(e.target.value);
              markDirty();
            }}
            placeholder="Detailed product notes..."
          />

          <div className={uiCx('border-t border-gray-100 pt-3', uiSpacing.sectionStack)}>
            <div>
              <h2 className={uiTypography.sectionTitle}>Technical specs (optional)</h2>
              <p className={uiTypography.helper}>
                Shown on the website product page. Leave blank if not needed.
              </p>
            </div>
            <div className={uiLayout.sectionGrid2}>
              <AppInput
                label="Gauges"
                value={specGauges}
                disabled={!canWrite}
                onChange={(e) => {
                  setSpecGauges(e.target.value);
                  markDirty();
                }}
                placeholder="e.g. 24ga, 26ga"
              />
              <AppInput
                label="Coverage / Lengths"
                value={specCoverage}
                disabled={!canWrite}
                onChange={(e) => {
                  setSpecCoverage(e.target.value);
                  markDirty();
                }}
                placeholder="e.g. 10 ft, 12 ft"
              />
            </div>
            <AppTextarea
              label="Notes"
              rows={2}
              value={specNotes}
              disabled={!canWrite}
              onChange={(e) => {
                setSpecNotes(e.target.value);
                markDirty();
              }}
              placeholder="e.g. Custom dimensions required"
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
          <AppCard bodyClassName={uiSpacing.sectionStack}>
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
                      <p className={uiTypography.helper}>Uploading…</p>
                    ) : null}
                  </div>
                )}

                <div className="space-y-2">
                  <div className="text-sm font-semibold text-gray-900">Photos</div>
                  {photos.length === 0 ? (
                    <p className={uiTypography.helper}>No photos yet.</p>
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
                    <p className={uiTypography.helper}>No documents yet.</p>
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

      {/* TAB 3: PRODUCT OPTIONS */}
      {activeTab === 'options' && (
        <div className={uiSpacing.sectionStack}>
          {/* Template Quick Apply */}
          {!isNew && canWrite && (libs?.templates?.length || 0) > 0 && (
            <AppCard bodyClassName={uiCx(uiLayout.actionsRow, 'justify-between')}>
              <div className="min-w-0">
                <div className={uiTypography.sectionTitle}>Apply Configuration Template</div>
                <div className={uiTypography.helper}>
                  Pre-populate materials, colours, and sizes from a reusable template.
                </div>
              </div>
              <div className={uiCx(uiLayout.actionsRow, 'shrink-0')}>
                <div className="min-w-[220px]">
                <AppSelect
                  value={selectedTemplateId}
                  onChange={(e) => setSelectedTemplateId(e.target.value)}
                  options={[
                    { value: '', label: 'Choose a template...' },
                    ...(libs?.templates || []).map((t) => ({ value: t.id, label: t.name })),
                  ]}
                />
                </div>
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
          <AppCard bodyClassName={uiSpacing.sectionStack}>
            <div>
              <h2 className={uiTypography.sectionTitle}>
                Available Materials ({config.materials.length} selected)
              </h2>
              <p className={uiTypography.helper}>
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
          <AppCard bodyClassName={uiSpacing.sectionStack}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className={uiTypography.sectionTitle}>
                  Available Colours ({config.colours.length} selected)
                </h2>
                <p className={uiTypography.helper}>
                  Browse like the Cascadia guide. Only colours for the materials selected above are shown.
                </p>
              </div>
              {canWrite && (
                <div className="flex items-center gap-2">
                  <AppButton variant="secondary" size="sm" onClick={handleSelectAllVisibleColours}>
                    Select All in Path ({colourLeafList.length})
                  </AppButton>
                  <AppButton variant="ghost" size="sm" onClick={handleDeselectVisibleColours}>
                    Clear Path
                  </AppButton>
                </div>
              )}
            </div>

            <AppInput
              value={colourSearch}
              onChange={(e) => setColourSearch(e.target.value)}
              placeholder="Search colours, collection, coating, material..."
            />

            <div
              className={uiCx(
                'grid gap-3',
                showColourSupplierStep
                  ? 'grid-cols-1 md:grid-cols-2 xl:grid-cols-4'
                  : 'grid-cols-1 md:grid-cols-3'
              )}
            >
              {showColourSupplierStep && (
                <div className={uiSpacing.sectionStack}>
                  <div className={uiTypography.overline}>Supplier</div>
                  <div className="space-y-1.5 max-h-40 overflow-y-auto">
                    {colourTree.suppliers.map((s) => (
                      <button
                        key={s.key}
                        type="button"
                        onClick={() => setColourPath({ supplier: s.key })}
                        className={uiCx(
                          'w-full text-left px-2.5 py-1.5 border text-xs transition-colors',
                          uiRadius.control,
                          colourPath.supplier === s.key
                            ? 'border-brand-red bg-red-50'
                            : uiCx(uiBorders.subtle, 'bg-white hover:bg-gray-50')
                        )}
                      >
                        {s.label}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              <div className={uiSpacing.sectionStack}>
                <div className={uiTypography.overline}>Collection</div>
                <div className="space-y-1.5 max-h-40 overflow-y-auto">
                  {(colourSupplierNode?.collections || []).map((c) => (
                    <button
                      key={c.key}
                      type="button"
                      onClick={() =>
                        setColourPath({
                          supplier: colourPath.supplier || colourSupplierNode?.key,
                          collection: c.key,
                        })
                      }
                      className={uiCx(
                        'w-full text-left px-2.5 py-1.5 border text-xs transition-colors',
                        uiRadius.control,
                        colourPath.collection === c.key
                          ? 'border-brand-red bg-red-50'
                          : uiCx(uiBorders.subtle, 'bg-white hover:bg-gray-50')
                      )}
                    >
                      {c.label}
                    </button>
                  ))}
                </div>
              </div>

              <div className={uiSpacing.sectionStack}>
                <div className={uiTypography.overline}>Coating</div>
                <div className="space-y-1.5 max-h-40 overflow-y-auto">
                  {(colourCollectionNode?.coatings || []).map((c) => (
                    <button
                      key={c.key}
                      type="button"
                      onClick={() =>
                        setColourPath({
                          supplier: colourPath.supplier,
                          collection: colourPath.collection,
                          coatingId: c.key,
                        })
                      }
                      className={uiCx(
                        'w-full text-left px-2.5 py-1.5 border text-xs transition-colors',
                        uiRadius.control,
                        colourPath.coatingId === c.key
                          ? 'border-brand-red bg-red-50'
                          : uiCx(uiBorders.subtle, 'bg-white hover:bg-gray-50')
                      )}
                    >
                      {c.label}
                    </button>
                  ))}
                </div>
              </div>

              <div className={uiSpacing.sectionStack}>
                <div className={uiTypography.overline}>Material</div>
                <div className="space-y-1.5 max-h-40 overflow-y-auto">
                  {(colourCoatingNode?.materials || []).map((m) => (
                    <button
                      key={m.key}
                      type="button"
                      onClick={() =>
                        setColourPath({
                          supplier: colourPath.supplier,
                          collection: colourPath.collection,
                          coatingId: colourPath.coatingId,
                          materialId: m.key,
                        })
                      }
                      className={uiCx(
                        'w-full text-left px-2.5 py-1.5 border text-xs transition-colors',
                        uiRadius.control,
                        colourPath.materialId === m.key
                          ? 'border-brand-red bg-red-50'
                          : uiCx(uiBorders.subtle, 'bg-white hover:bg-gray-50')
                      )}
                    >
                      {m.label}
                      <span className="block text-[10px] text-gray-500">
                        {m.colours.length} colour(s)
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-2.5 max-h-[340px] overflow-y-auto pr-1">
              {colourLeafList.map((col) => {
                const selected = selectedColourIds.has(col.id);
                const coatingLabel = col.coating_id
                  ? coatingNameById.get(col.coating_id)
                  : null;
                const materialLabel = col.material_id
                  ? materialNameById.get(col.material_id)
                  : null;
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
                      {[coatingLabel, materialLabel].filter(Boolean).join(' · ') ||
                        col.collection ||
                        'Standard'}
                    </div>
                    {col.sri_value ? (
                      <div className="text-[10px] text-gray-500 mt-0.5">SRI {col.sri_value}</div>
                    ) : null}
                  </button>
                );
              })}
              {colourLeafList.length === 0 && (
                <div className="col-span-full py-6 text-center text-xs text-gray-500">
                  {compatibleColours.length === 0
                    ? 'No colours match the selected materials.'
                    : 'Choose a collection, coating, and material path above.'}
                </div>
              )}
            </div>
          </AppCard>

          {/* 3. Sizes & Dimensions (Fixed List or Min–Max Range) */}
          <AppCard bodyClassName={uiSpacing.sectionStack}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className={uiTypography.sectionTitle}>
                  Sizes &amp; Dimensions (
                  {
                    config.option_definitions.filter(
                      (o) => o.option_type === 'preset_values' || o.option_type === 'variable_range'
                    ).length
                  }
                  )
                </h2>
                <p className={uiTypography.helper}>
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
                <div key={idx} className={uiCx(uiBorders.subtle, uiRadius.card, uiSpacing.cardPadding, uiSpacing.sectionStack, 'bg-white')}>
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
                      <label className={uiCx(uiTypography.controlLabel, "mb-1 block")}>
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
                      <label className={uiCx(uiTypography.controlLabel, "mb-1 block")}>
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
                        <label className={uiCx(uiTypography.controlLabel, "mb-1 block")}>Min Value *</label>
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
                        <label className={uiCx(uiTypography.controlLabel, "mb-1 block")}>Max Value *</label>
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
                        <label className={uiCx(uiTypography.controlLabel, "mb-1 block")}>Step</label>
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
                        <label className={uiCx(uiTypography.controlLabel, "mb-1 block")}>Default Value</label>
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
                      <label className={uiCx(uiTypography.controlLabel, "mb-1 block")}>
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
                    <div className={uiCx(uiBorders.subtle, uiRadius.control, uiSpacing.compactCardPadding, 'bg-white')}>
                      <AppSelect
                        label="Linked Shared Library *"
                        value={opt.library_type || 'colour'}
                        disabled={!canWrite}
                        onChange={(e) =>
                          updateOptionDef(idx, { library_type: e.target.value as any })
                        }
                        options={[
                          { value: 'material', label: 'Material' },
                          { value: 'gauge', label: 'Gauge' },
                          { value: 'coating', label: 'Coating' },
                          { value: 'colour', label: 'Colour' },
                        ]}
                      />
                    </div>
                  )}
                </div>
                );
              })}
              {config.option_definitions.filter(
                (o) => o.option_type === 'preset_values' || o.option_type === 'variable_range'
              ).length === 0 && (
                <p className={uiTypography.helper}>
                  No size options yet. Add Fixed Sizes or a Size Range above.
                </p>
              )}
            </div>
          </AppCard>
        </div>
      )}

      {/* TAB 4: SALES MODE & COMMERCIAL SETTINGS */}
      {activeTab === 'commercial' && (
        <AppCard bodyClassName={uiSpacing.sectionStack}>
          <div className={uiSpacing.sectionStack}>
            <h2 className={uiTypography.sectionTitle}>Sales Mode</h2>
            <AppChoiceCards
              columns={3}
              disabled={!canWrite}
              value={salesMode}
              onChange={(value) => {
                setSalesMode(value);
                markDirty();
              }}
              options={[
                {
                  value: 'quote_only',
                  title: 'Quote Only',
                  description: 'Customers request a custom quote. No public price or online checkout.',
                },
                {
                  value: 'standard_fixed',
                  title: 'Standard Fixed',
                  description: 'Standard item with a fixed price (pricing rules connect in Phase 3C).',
                },
                {
                  value: 'configurable',
                  title: 'Configurable',
                  description:
                    'Customers choose Materials, Colours, and Sizes enabled for this product (per-option pricing in Phase 3C).',
                },
              ]}
            />
          </div>

          {salesMode !== 'quote_only' && (
            <>
              <p className={uiTypography.helper}>
                Standard Fixed and Configurable capture configuration for now. Online purchasing stays
                off until pricing lands in Phase 3C.
              </p>

              <div className={uiLayout.sectionGrid3}>
                <AppSelect
                  label="Default Unit of Measure (UOM)"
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
                    ...(defaultUomCode &&
                    !(libs?.uoms || []).some((u) => u.code === defaultUomCode)
                      ? [
                          {
                            value: defaultUomCode,
                            label: `${defaultUomCode} (legacy)`,
                          },
                        ]
                      : []),
                  ]}
                />
                <AppSelect
                  label="Availability Status"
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
                <AppInput
                  label="Lead Time Note"
                  value={leadTimeNote}
                  disabled={!canWrite}
                  onChange={(e) => {
                    setLeadTimeNote(e.target.value);
                    markDirty();
                  }}
                  placeholder="e.g. 2–3 business days"
                />
                <AppInput
                  label="Min Order Qty"
                  type="number"
                  step="any"
                  value={minOrderQty}
                  disabled={!canWrite}
                  onChange={(e) => {
                    setMinOrderQty(e.target.value);
                    markDirty();
                  }}
                />
                <AppInput
                  label="Max Order Qty"
                  type="number"
                  step="any"
                  value={maxOrderQty}
                  disabled={!canWrite}
                  onChange={(e) => {
                    setMaxOrderQty(e.target.value);
                    markDirty();
                  }}
                />
                <AppInput
                  label="Quantity Step"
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
                <label className={uiCx(uiTypography.controlLabel, "mb-1 block")}>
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

      {/* TAB 5: PREVIEW & PUBLISH */}
      {activeTab === 'publish' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          <div className="lg:col-span-7 space-y-4">
            <AppCard bodyClassName={uiSpacing.sectionStack}>
              <h2 className={uiTypography.sectionTitle}>Publication Readiness &amp; Validation</h2>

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
            <AppCard bodyClassName={uiSpacing.sectionStack}>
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
    </AppFormModal>
  );
}

export default MetalsProductEditorModal;
