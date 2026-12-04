import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import toast from 'react-hot-toast';
import { Layers, Pencil, Search, Trash2, Upload } from 'lucide-react';
import LoadingOverlay from '@/components/LoadingOverlay';
import { useConfirm } from '@/components/ConfirmProvider';
import { api, withFileAccessToken } from '@/lib/api';
import {
  buildColourCatalogTree,
  filterColoursForCatalogSearch,
  pathFromColour,
  uniqueSortedLabels,
  type ColourCatalogPath,
} from '@/lib/metalsColourCatalog';
import { evaluatePermission } from '@/lib/permissionAccess';
import { isAdminRole } from '@/lib/projectLinePermissionKeys';
import {
  METALS_CATALOG_READ,
  METALS_CATALOG_SETTINGS_WRITE,
} from '@/lib/productScope';
import {
  type CoatingItem,
  type ColourItem,
  type LibrariesSummary,
  type MaterialItem,
} from '@/lib/metalsCatalogTypes';
import {
  AppBadge,
  AppButton,
  AppCard,
  AppFormModal,
  AppInput,
  AppListCreateItem,
  AppPageHeader,
  AppSelect,
  AppTabs,
  uiBorders,
  uiCx,
  uiLayout,
  uiRadius,
  uiSpacing,
  uiTypography,
} from '@/components/ui';

type LibTab = 'colours' | 'materials' | 'coatings';
type LibraryDeleteResult = { ok?: boolean; deleted?: boolean; deactivated?: boolean };
type InlineCreateKind = 'coating' | 'material' | null;
type ColourSection = {
  key: string;
  coatingKey: string;
  coatingLabel: string;
  materialKey: string;
  materialLabel: string;
  colours: ColourItem[];
};

const DEFAULT_SUPPLIER = 'Cascadia Metals';

export default function MetalsCatalogSettings() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const confirm = useConfirm();
  const [tab, setTab] = useState<LibTab>('colours');

  const [newName, setNewName] = useState('');
  const [newExtra1, setNewExtra1] = useState('');
  const [newExtra2, setNewExtra2] = useState('');
  const [colourSearch, setColourSearch] = useState('');
  const [colourReviewOnly, setColourReviewOnly] = useState(false);
  const [listSearch, setListSearch] = useState('');
  const [createListOpen, setCreateListOpen] = useState(false);
  const [busy, setBusy] = useState(false);

  const [path, setPath] = useState<Partial<ColourCatalogPath>>({});
  const [addOpen, setAddOpen] = useState(false);
  const [addSupplier, setAddSupplier] = useState(DEFAULT_SUPPLIER);
  const [addCollection, setAddCollection] = useState('');
  const [addCoatingId, setAddCoatingId] = useState('');
  const [addMaterialId, setAddMaterialId] = useState('');
  const [addName, setAddName] = useState('');
  const [addSri, setAddSri] = useState('');
  const [addSwatch, setAddSwatch] = useState<File | null>(null);

  const [editMaterial, setEditMaterial] = useState<MaterialItem | null>(null);
  const [editCoating, setEditCoating] = useState<CoatingItem | null>(null);
  const [editName, setEditName] = useState('');
  const [editExtra1, setEditExtra1] = useState('');
  const [editExtra2, setEditExtra2] = useState('');
  const [editActive, setEditActive] = useState(true);

  const [inlineCreateKind, setInlineCreateKind] = useState<InlineCreateKind>(null);
  const [inlineName, setInlineName] = useState('');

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
  const canEditSettings = useMemo(
    () => evaluatePermission(METALS_CATALOG_SETTINGS_WRITE, permsSet, isAdmin),
    [isAdmin, permsSet]
  );

  const { data: summary, isLoading } = useQuery({
    queryKey: ['metals-catalog-libraries-summary-all'],
    queryFn: () =>
      api<LibrariesSummary>('GET', '/metals/catalog/libraries/summary?include_inactive=true'),
    enabled: canRead,
  });

  async function refresh() {
    await qc.invalidateQueries({ queryKey: ['metals-catalog-libraries-summary-all'] });
    await qc.invalidateQueries({ queryKey: ['metals-catalog-libraries-summary'] });
  }

  function resetListInputs() {
    setNewName('');
    setNewExtra1('');
    setNewExtra2('');
  }

  function resetAddColourForm() {
    const fallbackCoating =
      path.coatingId && path.coatingId !== '__none__'
        ? path.coatingId
        : selectedCollection?.coatings[0]?.key && selectedCollection.coatings[0].key !== '__none__'
          ? selectedCollection.coatings[0].key
          : '';
    const fallbackMaterial =
      path.materialId && path.materialId !== '__none__'
        ? path.materialId
        : selectedCollection?.coatings
            .flatMap((c) => c.materials)
            .find((m) => m.key !== '__none__')?.key || '';
    setAddSupplier(path.supplier || DEFAULT_SUPPLIER);
    setAddCollection(path.collection || '');
    setAddCoatingId(fallbackCoating);
    setAddMaterialId(fallbackMaterial);
    setAddName('');
    setAddSri('');
    setAddSwatch(null);
  }

  const filteredColours = useMemo(() => {
    let list = summary?.colours || [];
    if (colourReviewOnly) list = list.filter((c) => c.needs_swatch_review);
    return filterColoursForCatalogSearch(
      list,
      colourSearch,
      summary?.materials || [],
      summary?.coatings || []
    );
  }, [summary, colourSearch, colourReviewOnly]);

  const tree = useMemo(
    () =>
      buildColourCatalogTree(
        filteredColours,
        summary?.materials || [],
        summary?.coatings || []
      ),
    [filteredColours, summary]
  );

  useEffect(() => {
    if (!tree.suppliers.length) {
      setPath({});
      return;
    }
    setPath((prev) => {
      const supplierNode =
        tree.suppliers.find((s) => s.key === prev.supplier) || tree.suppliers[0];
      const collectionNode =
        supplierNode.collections.find((c) => c.key === prev.collection) ||
        supplierNode.collections[0];
      if (!collectionNode) {
        return { supplier: supplierNode.key };
      }

      const coatingStillValid = collectionNode.coatings.some((c) => c.key === prev.coatingId);
      const coatingId = coatingStillValid ? prev.coatingId : undefined;
      const coatingNode = coatingId
        ? collectionNode.coatings.find((c) => c.key === coatingId)
        : undefined;

      let materialId: string | undefined;
      if (prev.materialId) {
        if (coatingNode) {
          materialId = coatingNode.materials.some((m) => m.key === prev.materialId)
            ? prev.materialId
            : undefined;
        } else {
          const existsAnywhere = collectionNode.coatings.some((c) =>
            c.materials.some((m) => m.key === prev.materialId)
          );
          materialId = existsAnywhere ? prev.materialId : undefined;
        }
      }

      return {
        supplier: supplierNode.key,
        collection: collectionNode.key,
        ...(coatingId ? { coatingId } : {}),
        ...(materialId ? { materialId } : {}),
      };
    });
  }, [tree]);

  const selectedSupplier = tree.suppliers.find((s) => s.key === path.supplier);
  const selectedCollection = selectedSupplier?.collections.find((c) => c.key === path.collection);
  const selectedCoating = selectedCollection?.coatings.find((c) => c.key === path.coatingId);
  const selectedMaterialLabel = useMemo(() => {
    if (!selectedCollection || !path.materialId) return null;
    for (const coat of selectedCollection.coatings) {
      const mat = coat.materials.find((m) => m.key === path.materialId);
      if (mat) return mat.label;
    }
    return null;
  }, [selectedCollection, path.materialId]);

  const colourSections = useMemo((): ColourSection[] => {
    if (!selectedCollection) return [];
    const sections: ColourSection[] = [];
    for (const coat of selectedCollection.coatings) {
      if (path.coatingId && coat.key !== path.coatingId) continue;
      for (const mat of coat.materials) {
        if (path.materialId && mat.key !== path.materialId) continue;
        if (!mat.colours.length) continue;
        sections.push({
          key: `${coat.key}::${mat.key}`,
          coatingKey: coat.key,
          coatingLabel: coat.label,
          materialKey: mat.key,
          materialLabel: mat.label,
          colours: mat.colours,
        });
      }
    }
    return sections;
  }, [selectedCollection, path.coatingId, path.materialId]);

  const totalSwatches = useMemo(
    () => colourSections.reduce((sum, s) => sum + s.colours.length, 0),
    [colourSections]
  );

  const showSupplierFilter = tree.suppliers.length > 1;
  const collectionsForSupplier = selectedSupplier?.collections || [];
  const coatingsForCollection = selectedCollection?.coatings || [];
  const materialsForFilter = useMemo(() => {
    if (!selectedCollection) return [];
    const source = path.coatingId
      ? selectedCollection.coatings.filter((c) => c.key === path.coatingId)
      : selectedCollection.coatings;
    const map = new Map<string, { key: string; label: string; colours: ColourItem[] }>();
    for (const coat of source) {
      for (const mat of coat.materials) {
        const existing = map.get(mat.key);
        if (!existing) {
          map.set(mat.key, {
            key: mat.key,
            label: mat.label,
            colours: [...mat.colours],
          });
        } else {
          existing.colours.push(...mat.colours);
        }
      }
    }
    return Array.from(map.values());
  }, [selectedCollection, path.coatingId]);

  const showMultipleCoatings = coatingsForCollection.length > 1;
  const showMultipleMaterialsInView = colourSections.length > 1;

  const collectionOptions = useMemo(
    () => uniqueSortedLabels((summary?.colours || []).map((c) => c.collection)),
    [summary]
  );

  const activeCoatings = useMemo(
    () => (summary?.coatings || []).filter((c) => c.is_active),
    [summary]
  );
  const activeMaterials = useMemo(
    () => (summary?.materials || []).filter((m) => m.is_active),
    [summary]
  );

  async function handleQuickCreate() {
    if (!newName.trim()) {
      toast.error('Name / label is required');
      return;
    }
    setBusy(true);
    try {
      if (tab === 'materials') {
        await api('POST', '/metals/catalog/libraries/materials', {
          name: newName.trim(),
          description: newExtra1.trim() || null,
        });
      } else if (tab === 'coatings') {
        await api('POST', '/metals/catalog/libraries/coatings', {
          name: newName.trim(),
          supplier: newExtra1.trim() || null,
          finish_type: newExtra2.trim() || null,
        });
      }
      toast.success('Library item created');
      resetListInputs();
      setCreateListOpen(false);
      await refresh();
    } catch (e: any) {
      toast.error(e?.message || 'Failed to create item');
    } finally {
      setBusy(false);
    }
  }

  const listSearchNeedle = listSearch.trim().toLowerCase();
  const filteredMaterials = useMemo(() => {
    const rows = summary?.materials || [];
    if (!listSearchNeedle) return rows;
    return rows.filter(
      (m) =>
        m.name.toLowerCase().includes(listSearchNeedle) ||
        (m.description || '').toLowerCase().includes(listSearchNeedle) ||
        m.code.toLowerCase().includes(listSearchNeedle)
    );
  }, [summary, listSearchNeedle]);
  const filteredCoatings = useMemo(() => {
    const rows = summary?.coatings || [];
    if (!listSearchNeedle) return rows;
    return rows.filter(
      (c) =>
        c.name.toLowerCase().includes(listSearchNeedle) ||
        (c.supplier || '').toLowerCase().includes(listSearchNeedle) ||
        (c.finish_type || '').toLowerCase().includes(listSearchNeedle) ||
        c.code.toLowerCase().includes(listSearchNeedle)
    );
  }, [summary, listSearchNeedle]);
  const createListLabel = tab === 'materials' ? 'Add Material' : 'Add Coating';

  const listSearchPlaceholder =
    tab === 'materials' ? 'Search materials...' : 'Search coatings...';

  function openEditMaterial(row: MaterialItem) {
    setEditCoating(null);
    setEditMaterial(row);
    setEditName(row.name);
    setEditExtra1(row.description || '');
    setEditExtra2('');
    setEditActive(row.is_active);
  }

  function openEditCoating(row: CoatingItem) {
    setEditMaterial(null);
    setEditCoating(row);
    setEditName(row.name);
    setEditExtra1(row.supplier || '');
    setEditExtra2(row.finish_type || '');
    setEditActive(row.is_active);
  }

  async function handleSaveEdit() {
    if (!editName.trim()) {
      toast.error('Name is required');
      return;
    }
    setBusy(true);
    try {
      if (editMaterial) {
        await api('PUT', `/metals/catalog/libraries/materials/${editMaterial.id}`, {
          name: editName.trim(),
          code: editMaterial.code,
          description: editExtra1.trim() || null,
          sort_index: editMaterial.sort_index,
          is_active: editActive,
        });
        toast.success('Material updated');
      } else if (editCoating) {
        await api('PUT', `/metals/catalog/libraries/coatings/${editCoating.id}`, {
          name: editName.trim(),
          code: editCoating.code,
          supplier: editExtra1.trim() || null,
          finish_type: editExtra2.trim() || null,
          description: editCoating.description || null,
          sort_index: editCoating.sort_index,
          is_active: editActive,
        });
        toast.success('Coating updated');
      }
      setEditMaterial(null);
      setEditCoating(null);
      await refresh();
    } catch (e: any) {
      toast.error(e?.message || 'Failed to save');
    } finally {
      setBusy(false);
    }
  }

  async function handleRemoveMaterial(row: MaterialItem) {
    const ok = await confirm({
      title: `Remove material “${row.name}”?`,
      message:
        'If it is unused it will be deleted. If colours or products still reference it, it will be deactivated instead.',
      confirmText: 'Remove',
    });
    if (ok !== 'confirm') return;
    try {
      const result = await api<LibraryDeleteResult>(
        'DELETE',
        `/metals/catalog/libraries/materials/${row.id}`
      );
      toast.success(result?.deleted ? 'Material deleted' : 'Material deactivated');
      await refresh();
    } catch (e: any) {
      toast.error(e?.message || 'Failed to remove material');
    }
  }

  async function handleRemoveCoating(row: CoatingItem) {
    const ok = await confirm({
      title: `Remove coating “${row.name}”?`,
      message:
        'If it is unused it will be deleted. If colours or products still reference it, it will be deactivated instead.',
      confirmText: 'Remove',
    });
    if (ok !== 'confirm') return;
    try {
      const result = await api<LibraryDeleteResult>(
        'DELETE',
        `/metals/catalog/libraries/coatings/${row.id}`
      );
      toast.success(result?.deleted ? 'Coating deleted' : 'Coating deactivated');
      await refresh();
    } catch (e: any) {
      toast.error(e?.message || 'Failed to remove coating');
    }
  }

  async function handleUploadSwatch(colourId: string, file: File | null) {
    if (!file) return;
    const fd = new FormData();
    fd.append('file', file);
    try {
      await api('POST', `/metals/catalog/libraries/colours/${colourId}/swatch`, fd);
      toast.success('Swatch uploaded');
      await refresh();
    } catch (e: any) {
      toast.error(e?.message || 'Failed to upload swatch');
    }
  }

  async function handleAddColour() {
    if (!addName.trim()) {
      toast.error('Colour name is required');
      return;
    }
    if (!addMaterialId || !addCoatingId) {
      toast.error('Material and coating are required');
      return;
    }
    setBusy(true);
    try {
      const created = await api<ColourItem>('POST', '/metals/catalog/libraries/colours', {
        name: addName.trim(),
        supplier: addSupplier.trim() || DEFAULT_SUPPLIER,
        collection: addCollection.trim() || null,
        material_id: addMaterialId,
        coating_id: addCoatingId,
        sri_value: addSri.trim() || null,
        needs_swatch_review: !addSwatch,
      });
      if (addSwatch) {
        const fd = new FormData();
        fd.append('file', addSwatch);
        await api('POST', `/metals/catalog/libraries/colours/${created.id}/swatch`, fd);
      }
      toast.success('Colour created');
      setAddOpen(false);
      resetAddColourForm();
      await refresh();
      setPath(pathFromColour(created));
    } catch (e: any) {
      toast.error(e?.message || 'Failed to create colour');
    } finally {
      setBusy(false);
    }
  }

  function openInlineCreate(kind: 'coating' | 'material', searchQuery: string) {
    setInlineCreateKind(kind);
    setInlineName(searchQuery.trim());
  }

  async function handleInlineCreate() {
    if (!inlineCreateKind) return;
    if (!inlineName.trim()) {
      toast.error('Name is required');
      return;
    }
    setBusy(true);
    try {
      if (inlineCreateKind === 'coating') {
        const created = await api<CoatingItem>('POST', '/metals/catalog/libraries/coatings', {
          name: inlineName.trim(),
        });
        await refresh();
        setAddCoatingId(created.id);
        toast.success('Coating created');
      } else {
        const created = await api<MaterialItem>('POST', '/metals/catalog/libraries/materials', {
          name: inlineName.trim(),
        });
        await refresh();
        setAddMaterialId(created.id);
        toast.success('Material created');
      }
      setInlineCreateKind(null);
      setInlineName('');
    } catch (e: any) {
      toast.error(e?.message || 'Failed to create');
    } finally {
      setBusy(false);
    }
  }

  const tabItems = [
    { id: 'colours' as const, label: 'Colour Catalog', count: summary?.colours.length ?? 0 },
    { id: 'materials' as const, label: 'Materials', count: summary?.materials.length ?? 0 },
    { id: 'coatings' as const, label: 'Coatings', count: summary?.coatings.length ?? 0 },
  ];

  if (!canRead) {
    return (
      <div className={uiCx('w-full min-w-0', uiSpacing.pageStack)}>
        <AppPageHeader title="Catalog Settings" icon={<Layers className="h-4 w-4" />} />
        <AppCard bodyClassName={uiSpacing.cardPadding}>
          <p className={uiTypography.body}>You do not have permission to view catalog libraries.</p>
        </AppCard>
      </div>
    );
  }

  const listTab = tab === 'materials' || tab === 'coatings';

  return (
    <div className={uiCx('w-full min-w-0', uiSpacing.pageStack, 'min-h-full bg-gray-50')}>
      <AppPageHeader
        title="Color Catalog"
        subtitle="Browse by collection, refine by coating/material when needed, and manage library materials/coatings."
        icon={<Layers className="h-4 w-4" />}
        onBack={() => navigate('/metals/products')}
        backLabel="Back to Products"
      />

      <LoadingOverlay isLoading={isLoading}>
        <div className={uiSpacing.sectionStack}>
          <AppTabs
            tabs={tabItems.map((t) => ({ key: t.id, label: t.label, count: t.count }))}
            value={tab}
            onChange={(nextKey) => {
              setTab(nextKey as LibTab);
              resetListInputs();
              setListSearch('');
              setCreateListOpen(false);
            }}
          />

          {tab === 'colours' && (
            <>
              <AppCard bodyClassName={uiSpacing.cardPadding}>
                <div className={uiCx(uiLayout.actionsRow, 'flex-wrap items-stretch gap-3')}>
                  <div className="min-w-0 flex-1">
                    <AppInput
                      value={colourSearch}
                      onChange={(e) => setColourSearch(e.target.value)}
                      placeholder="Search colours, collection, material..."
                      leftIcon={<Search className="h-4 w-4" />}
                      aria-label="Search colours"
                    />
                  </div>
                  <div className="w-full sm:w-56">
                    <AppSelect
                      value={colourReviewOnly ? 'review' : 'all'}
                      onChange={(e) => setColourReviewOnly(e.target.value === 'review')}
                      options={[
                        { value: 'all', label: 'All colours' },
                        { value: 'review', label: 'Needs swatch review' },
                      ]}
                      aria-label="Colour review filter"
                    />
                  </div>
                </div>
              </AppCard>

              {canEditSettings && (
                <AppListCreateItem
                  label="Add Colour"
                  layout="row"
                  className="w-full"
                  onClick={() => {
                    resetAddColourForm();
                    setAddOpen(true);
                  }}
                />
              )}

              <AppCard bodyClassName={uiSpacing.sectionStack}>
                {showSupplierFilter && (
                  <div className={uiCx(uiLayout.actionsRow, 'items-center')}>
                    <span className={uiTypography.overline}>Supplier</span>
                    <div className="w-full max-w-xs">
                      <AppSelect
                        value={path.supplier || ''}
                        onChange={(e) => setPath({ supplier: e.target.value })}
                        options={tree.suppliers.map((s) => ({
                          value: s.key,
                          label: s.label,
                        }))}
                      />
                    </div>
                  </div>
                )}

                <div className={uiSpacing.sectionStack}>
                  <div className={uiCx(uiLayout.actionsRow, 'justify-between items-end')}>
                    <div>
                      <div className={uiTypography.overline}>Collection</div>
                      <p className={uiTypography.helper}>
                        Pick a collection, then refine by coating or material if needed.
                      </p>
                    </div>
                    {(path.supplier || path.collection) && (
                      <p className="text-xs text-gray-500 truncate max-w-[50%] text-right">
                        {[
                          showSupplierFilter ? path.supplier : null,
                          path.collection,
                          selectedCoating?.label,
                          selectedMaterialLabel,
                        ]
                          .filter(Boolean)
                          .join(' · ')}
                      </p>
                    )}
                  </div>

                  <div className="flex flex-wrap gap-2">
                    {collectionsForSupplier.map((c) => {
                      const colourCount = c.coatings.reduce(
                        (sum, coat) =>
                          sum + coat.materials.reduce((n, mat) => n + mat.colours.length, 0),
                        0
                      );
                      const selected = path.collection === c.key;
                      return (
                        <button
                          key={c.key}
                          type="button"
                          onClick={() =>
                            setPath({
                              supplier: path.supplier || selectedSupplier?.key,
                              collection: c.key,
                            })
                          }
                          className={uiCx(
                            'inline-flex items-center gap-2 px-3 py-2 border text-sm transition-colors',
                            uiRadius.control,
                            selected
                              ? 'border-brand-red bg-red-50 text-gray-900 font-semibold'
                              : uiCx(uiBorders.subtle, 'bg-white hover:bg-gray-50 text-gray-700')
                          )}
                        >
                          <span>{c.label}</span>
                          <span
                            className={uiCx(
                              'text-[11px] tabular-nums',
                              selected ? 'text-brand-red' : 'text-gray-400'
                            )}
                          >
                            {colourCount}
                          </span>
                        </button>
                      );
                    })}
                    {!collectionsForSupplier.length && (
                      <p className={uiTypography.helper}>No colours match these filters.</p>
                    )}
                  </div>
                </div>

                {!!selectedCollection && (
                  <div className={uiCx(uiLayout.actionsRow, 'items-end')}>
                    <div className="w-full max-w-xs">
                      <AppSelect
                        label="Coating"
                        value={path.coatingId || ''}
                        onChange={(e) =>
                          setPath({
                            supplier: path.supplier,
                            collection: path.collection,
                            ...(e.target.value ? { coatingId: e.target.value } : {}),
                          })
                        }
                        options={[
                          { value: '', label: 'All coatings' },
                          ...coatingsForCollection.map((c) => ({
                            value: c.key,
                            label: c.label,
                          })),
                        ]}
                      />
                    </div>
                    <div className="w-full max-w-xs">
                      <AppSelect
                        label="Material"
                        value={path.materialId || ''}
                        onChange={(e) =>
                          setPath({
                            supplier: path.supplier,
                            collection: path.collection,
                            ...(path.coatingId ? { coatingId: path.coatingId } : {}),
                            ...(e.target.value ? { materialId: e.target.value } : {}),
                          })
                        }
                        options={[
                          { value: '', label: 'All materials' },
                          ...materialsForFilter.map((m) => ({
                            value: m.key,
                            label: `${m.label} (${m.colours.length})`,
                          })),
                        ]}
                      />
                    </div>
                  </div>
                )}

                <div className={uiSpacing.sectionStack}>
                  <div>
                    <h2 className={uiTypography.sectionTitle}>
                      {path.collection || 'Colours'}
                    </h2>
                    <p className={uiTypography.helper}>
                      {totalSwatches} swatch{totalSwatches === 1 ? '' : 'es'}
                      {selectedCoating || selectedMaterialLabel
                        ? ` · ${[selectedCoating?.label, selectedMaterialLabel]
                            .filter(Boolean)
                            .join(' · ')}`
                        : showMultipleCoatings || showMultipleMaterialsInView
                          ? ' · grouped by coating / material'
                          : ''}
                    </p>
                  </div>

                  {colourSections.map((section) => (
                    <div key={section.key} className={uiSpacing.sectionStack}>
                      <div className={uiCx(uiLayout.actionsRow, 'justify-between items-baseline')}>
                        <div>
                          <h3 className="text-sm font-semibold text-gray-900">
                            {showMultipleCoatings || !path.coatingId
                              ? `${section.coatingLabel} · ${section.materialLabel}`
                              : section.materialLabel}
                          </h3>
                          <p className={uiTypography.helper}>
                            {section.colours.length} colour
                            {section.colours.length === 1 ? '' : 's'}
                          </p>
                        </div>
                      </div>

                      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-2">
                        {section.colours.map((col) => (
                          <div
                            key={col.id}
                            className={uiCx(
                              uiBorders.subtle,
                              uiRadius.control,
                              'p-2 flex items-center gap-2.5 bg-white'
                            )}
                          >
                            <div
                              className="w-10 h-10 rounded border border-gray-200 shrink-0 overflow-hidden bg-gray-100 flex items-center justify-center"
                              style={
                                col.hex_code ? { backgroundColor: col.hex_code } : undefined
                              }
                            >
                              {col.swatch_image_url ? (
                                <img
                                  src={withFileAccessToken(col.swatch_image_url)}
                                  alt={col.name}
                                  className="w-full h-full object-cover"
                                />
                              ) : (
                                <span className="text-[9px] text-gray-400">N/A</span>
                              )}
                            </div>
                            <div className="min-w-0 flex-1">
                              <div className="font-medium text-sm text-gray-900 truncate">
                                {col.name}
                              </div>
                              <div className="flex flex-wrap items-center gap-1 mt-0.5">
                                {col.sri_value && (
                                  <AppBadge variant="neutral">SRI {col.sri_value}</AppBadge>
                                )}
                                {col.needs_swatch_review && (
                                  <AppBadge variant="warning">Review</AppBadge>
                                )}
                                {canEditSettings && (
                                  <label className="cursor-pointer text-[11px] font-semibold text-brand-red hover:underline inline-flex items-center gap-1">
                                    <Upload className="w-3 h-3" /> Swatch
                                    <input
                                      type="file"
                                      accept="image/*"
                                      className="hidden"
                                      onChange={(e) => {
                                        void handleUploadSwatch(
                                          col.id,
                                          e.target.files?.[0] || null
                                        );
                                        e.target.value = '';
                                      }}
                                    />
                                  </label>
                                )}
                              </div>
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  ))}

                  {!colourSections.length && (
                    <p className={uiTypography.helper}>
                      {collectionsForSupplier.length
                        ? 'No swatches in this selection.'
                        : 'No colours match these filters.'}
                    </p>
                  )}
                </div>
              </AppCard>
            </>
          )}

          {listTab && (
            <>
              <AppCard bodyClassName={uiSpacing.cardPadding}>
                <div className={uiCx(uiLayout.actionsRow, 'flex-wrap items-stretch gap-3')}>
                  <div className="min-w-0 flex-1">
                    <AppInput
                      value={listSearch}
                      onChange={(e) => setListSearch(e.target.value)}
                      placeholder={listSearchPlaceholder}
                      leftIcon={<Search className="h-4 w-4" />}
                      aria-label={listSearchPlaceholder}
                    />
                  </div>
                </div>
              </AppCard>

              {canEditSettings && (
                <AppListCreateItem
                  label={createListLabel}
                  layout="row"
                  className="w-full"
                  onClick={() => {
                    resetListInputs();
                    setCreateListOpen(true);
                  }}
                />
              )}

              <AppCard className="overflow-x-auto">
                <table className="min-w-full divide-y divide-gray-200 text-sm">
                  <thead className="bg-gray-50 text-[11px] uppercase tracking-wider text-gray-500">
                    <tr>
                      <th className="px-4 py-2 text-left">Name</th>
                      <th className="px-4 py-2 text-left">
                        {tab === 'materials' ? 'Description' : 'Supplier / Finish'}
                      </th>
                      <th className="px-4 py-2 text-left">Status</th>
                      {canEditSettings && (
                        <th className="px-4 py-2 text-right">Actions</th>
                      )}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-100 bg-white">
                    {tab === 'materials' &&
                      filteredMaterials.map((m) => (
                        <tr key={m.id}>
                          <td className="px-4 py-2 font-medium text-gray-900">{m.name}</td>
                          <td className="px-4 py-2 text-gray-600">{m.description || '—'}</td>
                          <td className="px-4 py-2">
                            <AppBadge variant={m.is_active ? 'success' : 'neutral'}>
                              {m.is_active ? 'Active' : 'Inactive'}
                            </AppBadge>
                          </td>
                          {canEditSettings && (
                            <td className="px-4 py-2">
                              <div className={uiCx(uiLayout.actionsRow, 'justify-end')}>
                                <AppButton
                                  variant="ghost"
                                  size="sm"
                                  onClick={() => openEditMaterial(m)}
                                  title="Edit"
                                >
                                  <Pencil className="h-3.5 w-3.5" />
                                </AppButton>
                                <AppButton
                                  variant="ghost"
                                  size="sm"
                                  onClick={() => void handleRemoveMaterial(m)}
                                  title="Remove"
                                >
                                  <Trash2 className="h-3.5 w-3.5 text-red-600" />
                                </AppButton>
                              </div>
                            </td>
                          )}
                        </tr>
                      ))}
                    {tab === 'coatings' &&
                      filteredCoatings.map((c) => (
                        <tr key={c.id}>
                          <td className="px-4 py-2 font-medium text-gray-900">{c.name}</td>
                          <td className="px-4 py-2 text-gray-600">
                            {[c.supplier, c.finish_type].filter(Boolean).join(' · ') || '—'}
                          </td>
                          <td className="px-4 py-2">
                            <AppBadge variant={c.is_active ? 'success' : 'neutral'}>
                              {c.is_active ? 'Active' : 'Inactive'}
                            </AppBadge>
                          </td>
                          {canEditSettings && (
                            <td className="px-4 py-2">
                              <div className={uiCx(uiLayout.actionsRow, 'justify-end')}>
                                <AppButton
                                  variant="ghost"
                                  size="sm"
                                  onClick={() => openEditCoating(c)}
                                  title="Edit"
                                >
                                  <Pencil className="h-3.5 w-3.5" />
                                </AppButton>
                                <AppButton
                                  variant="ghost"
                                  size="sm"
                                  onClick={() => void handleRemoveCoating(c)}
                                  title="Remove"
                                >
                                  <Trash2 className="h-3.5 w-3.5 text-red-600" />
                                </AppButton>
                              </div>
                            </td>
                          )}
                        </tr>
                      ))}
                  </tbody>
                </table>
              </AppCard>
            </>
          )}
        </div>
      </LoadingOverlay>

      <AppFormModal
        open={addOpen}
        onClose={() => {
          if (!busy && !inlineCreateKind) setAddOpen(false);
        }}
        title="Add Colour"
        description="Create a colour under supplier → collection → coating → material."
        footer={
          <div className={uiCx(uiLayout.actionsRow, 'w-full justify-end')}>
            <AppButton
              variant="secondary"
              size="sm"
              disabled={busy}
              onClick={() => setAddOpen(false)}
            >
              Cancel
            </AppButton>
            <AppButton
              variant="primary"
              size="sm"
              disabled={busy}
              onClick={() => void handleAddColour()}
            >
              Create Colour
            </AppButton>
          </div>
        }
      >
        <div className={uiCx(uiSpacing.cardPadding, uiSpacing.sectionStack)}>
          <AppInput
            label="Supplier"
            value={addSupplier}
            onChange={(e) => setAddSupplier(e.target.value)}
            placeholder={DEFAULT_SUPPLIER}
          />
          <AppInput
            label="Collection"
            value={addCollection}
            onChange={(e) => setAddCollection(e.target.value)}
            placeholder="e.g. Signature Colours"
            helperText={
              collectionOptions.length
                ? `Existing: ${collectionOptions.slice(0, 5).join(', ')}${
                    collectionOptions.length > 5 ? '…' : ''
                  }`
                : undefined
            }
          />
          <AppSelect
            label="Coating *"
            value={addCoatingId}
            searchable
            createNewPlacement="footer"
            createNewLabel="Create new coating"
            onCreateNew={(q) => openInlineCreate('coating', q)}
            onChange={(e) => setAddCoatingId(e.target.value)}
            options={[
              { value: '', label: 'Select coating...' },
              ...activeCoatings.map((c) => ({ value: c.id, label: c.name })),
            ]}
          />
          <AppSelect
            label="Material *"
            value={addMaterialId}
            searchable
            createNewPlacement="footer"
            createNewLabel="Create new material"
            onCreateNew={(q) => openInlineCreate('material', q)}
            onChange={(e) => setAddMaterialId(e.target.value)}
            options={[
              { value: '', label: 'Select material...' },
              ...activeMaterials.map((m) => ({ value: m.id, label: m.name })),
            ]}
          />
          <AppInput
            label="Colour name *"
            value={addName}
            onChange={(e) => setAddName(e.target.value)}
            placeholder="e.g. Dark Bronze"
          />
          <AppInput
            label="SRI (optional)"
            value={addSri}
            onChange={(e) => setAddSri(e.target.value)}
            placeholder="e.g. 27"
          />
          <div>
            <div className={uiCx(uiTypography.controlLabel, 'mb-1')}>Swatch (optional)</div>
            <input
              type="file"
              accept="image/*"
              onChange={(e) => setAddSwatch(e.target.files?.[0] || null)}
            />
            {addSwatch && (
              <p className={uiCx(uiTypography.helper, 'mt-1')}>{addSwatch.name}</p>
            )}
          </div>
        </div>
      </AppFormModal>

      <AppFormModal
        open={createListOpen}
        onClose={() => {
          if (!busy) setCreateListOpen(false);
        }}
        title={createListLabel}
        footer={
          <div className={uiCx(uiLayout.actionsRow, 'w-full justify-end')}>
            <AppButton
              variant="secondary"
              size="sm"
              disabled={busy}
              onClick={() => setCreateListOpen(false)}
            >
              Cancel
            </AppButton>
            <AppButton
              variant="primary"
              size="sm"
              disabled={busy}
              onClick={() => void handleQuickCreate()}
            >
              Create
            </AppButton>
          </div>
        }
      >
        <div className={uiCx(uiSpacing.cardPadding, uiSpacing.sectionStack)}>
          <AppInput
            label={tab === 'materials' ? 'Material name *' : 'Coating name *'}
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder={
              tab === 'materials' ? 'e.g. Prepainted Steel' : 'e.g. PVDF'
            }
          />
          {tab === 'coatings' ? (
            <>
              <AppInput
                label="Supplier"
                value={newExtra1}
                onChange={(e) => setNewExtra1(e.target.value)}
                placeholder="Optional"
              />
              <AppInput
                label="Finish type"
                value={newExtra2}
                onChange={(e) => setNewExtra2(e.target.value)}
                placeholder="Optional"
              />
            </>
          ) : (
            <AppInput
              label="Description"
              value={newExtra1}
              onChange={(e) => setNewExtra1(e.target.value)}
              placeholder="Optional"
            />
          )}
        </div>
      </AppFormModal>

      <AppFormModal
        open={Boolean(editMaterial || editCoating)}
        onClose={() => {
          if (!busy) {
            setEditMaterial(null);
            setEditCoating(null);
          }
        }}
        title={editMaterial ? 'Edit Material' : 'Edit Coating'}
        footer={
          <div className={uiCx(uiLayout.actionsRow, 'w-full justify-end')}>
            <AppButton
              variant="secondary"
              size="sm"
              disabled={busy}
              onClick={() => {
                setEditMaterial(null);
                setEditCoating(null);
              }}
            >
              Cancel
            </AppButton>
            <AppButton
              variant="primary"
              size="sm"
              disabled={busy}
              onClick={() => void handleSaveEdit()}
            >
              Save
            </AppButton>
          </div>
        }
      >
        <div className={uiCx(uiSpacing.cardPadding, uiSpacing.sectionStack)}>
          <AppInput
            label="Name *"
            value={editName}
            onChange={(e) => setEditName(e.target.value)}
          />
          {editMaterial ? (
            <AppInput
              label="Description"
              value={editExtra1}
              onChange={(e) => setEditExtra1(e.target.value)}
            />
          ) : (
            <>
              <AppInput
                label="Supplier"
                value={editExtra1}
                onChange={(e) => setEditExtra1(e.target.value)}
              />
              <AppInput
                label="Finish type"
                value={editExtra2}
                onChange={(e) => setEditExtra2(e.target.value)}
              />
            </>
          )}
          <AppSelect
            label="Status"
            value={editActive ? 'active' : 'inactive'}
            onChange={(e) => setEditActive(e.target.value === 'active')}
            options={[
              { value: 'active', label: 'Active' },
              { value: 'inactive', label: 'Inactive' },
            ]}
          />
        </div>
      </AppFormModal>

      <AppFormModal
        open={Boolean(inlineCreateKind)}
        onClose={() => {
          if (!busy) setInlineCreateKind(null);
        }}
        title={inlineCreateKind === 'coating' ? 'Create Coating' : 'Create Material'}
        description="Created items can be edited later on the Materials / Coatings tabs."
        overlayClassName="z-[200]"
        footer={
          <div className={uiCx(uiLayout.actionsRow, 'w-full justify-end')}>
            <AppButton
              variant="secondary"
              size="sm"
              disabled={busy}
              onClick={() => setInlineCreateKind(null)}
            >
              Cancel
            </AppButton>
            <AppButton
              variant="primary"
              size="sm"
              disabled={busy}
              onClick={() => void handleInlineCreate()}
            >
              Create
            </AppButton>
          </div>
        }
      >
        <div className={uiCx(uiSpacing.cardPadding, uiSpacing.sectionStack)}>
          <AppInput
            label="Name *"
            value={inlineName}
            onChange={(e) => setInlineName(e.target.value)}
          />
        </div>
      </AppFormModal>
    </div>
  );
}
