import { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import toast from 'react-hot-toast';
import { Layers, Plus, Save, Search, Upload } from 'lucide-react';
import LoadingOverlay from '@/components/LoadingOverlay';
import { api, withFileAccessToken } from '@/lib/api';
import { evaluatePermission } from '@/lib/permissionAccess';
import { isAdminRole } from '@/lib/projectLinePermissionKeys';
import {
  METALS_CATALOG_READ,
  METALS_CATALOG_SETTINGS_WRITE,
} from '@/lib/productScope';
import { type LibrariesSummary } from '@/lib/metalsCatalogTypes';
import {
  AppBadge,
  AppButton,
  AppCard,
  AppInput,
  AppPageHeader,
  AppSelect,
  AppTabs,
  uiCx,
  uiSpacing,
} from '@/components/ui';

type LibTab = 'materials' | 'gauges' | 'coatings' | 'colours' | 'uoms' | 'services' | 'templates';

export default function MetalsCatalogSettings() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [tab, setTab] = useState<LibTab>('materials');

  // Quick-add form states
  const [newName, setNewName] = useState('');
  const [newCode, setNewCode] = useState('');
  const [newExtra1, setNewExtra1] = useState('');
  const [newExtra2, setNewExtra2] = useState('');
  const [colourSearch, setColourSearch] = useState('');
  const [colourReviewOnly, setColourReviewOnly] = useState(false);
  const [busy, setBusy] = useState(false);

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

  function resetInputs() {
    setNewName('');
    setNewCode('');
    setNewExtra1('');
    setNewExtra2('');
  }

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
          code: newCode.trim() || null,
          description: newExtra1.trim() || null,
        });
      } else if (tab === 'gauges') {
        await api('POST', '/metals/catalog/libraries/gauges', {
          label: newName.trim(),
          code: newCode.trim() || null,
          thickness_in: newExtra1 ? Number(newExtra1) : null,
          thickness_mm: newExtra2 ? Number(newExtra2) : null,
        });
      } else if (tab === 'coatings') {
        await api('POST', '/metals/catalog/libraries/coatings', {
          name: newName.trim(),
          code: newCode.trim() || null,
          supplier: newExtra1.trim() || null,
          finish_type: newExtra2.trim() || null,
        });
      } else if (tab === 'colours') {
        await api('POST', '/metals/catalog/libraries/colours', {
          name: newName.trim(),
          supplier: newExtra1.trim() || 'Cascadia Metals',
          collection: newExtra2.trim() || null,
          needs_swatch_review: true,
        });
      } else if (tab === 'uoms') {
        await api('POST', '/metals/catalog/libraries/uoms', {
          label: newName.trim(),
          code: newCode.trim() || null,
          symbol: newExtra1.trim() || null,
        });
      } else if (tab === 'services') {
        await api('POST', '/metals/catalog/libraries/services', {
          name: newName.trim(),
          code: newCode.trim() || null,
          description: newExtra1.trim() || null,
        });
      } else if (tab === 'templates') {
        await api('POST', '/metals/catalog/libraries/templates', {
          name: newName.trim(),
          code: newCode.trim() || null,
          description: newExtra1.trim() || null,
          config_json: {},
        });
      }
      toast.success('Library item created');
      resetInputs();
      await refresh();
    } catch (e: any) {
      toast.error(e?.message || 'Failed to create item');
    } finally {
      setBusy(false);
    }
  }

  async function toggleMaterialCompat(
    materialId: string,
    kind: 'gauge' | 'coating',
    targetId: string
  ) {
    if (!summary || !canEditSettings) return;
    const currentGauges = summary.material_gauges
      .filter((x) => x.material_id === materialId)
      .map((x) => x.gauge_id);
    const currentCoatings = summary.material_coatings
      .filter((x) => x.material_id === materialId)
      .map((x) => x.coating_id);

    let nextGauges = currentGauges;
    let nextCoatings = currentCoatings;
    if (kind === 'gauge') {
      nextGauges = currentGauges.includes(targetId)
        ? currentGauges.filter((x) => x !== targetId)
        : [...currentGauges, targetId];
    } else {
      nextCoatings = currentCoatings.includes(targetId)
        ? currentCoatings.filter((x) => x !== targetId)
        : [...currentCoatings, targetId];
    }

    try {
      await api('PUT', `/metals/catalog/libraries/materials/${materialId}/compatibility`, {
        gauge_ids: nextGauges,
        coating_ids: nextCoatings,
      });
      toast.success('Compatibility updated');
      await refresh();
    } catch (e: any) {
      toast.error(e?.message || 'Failed to update compatibility');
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

  const filteredColours = useMemo(() => {
    const list = summary?.colours || [];
    return list.filter((c) => {
      if (colourReviewOnly && !c.needs_swatch_review) return false;
      if (colourSearch.trim()) {
        const q = colourSearch.trim().toLowerCase();
        const hay = `${c.name} ${c.collection || ''} ${c.supplier || ''} ${c.import_key}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [summary, colourSearch, colourReviewOnly]);

  const tabItems: { id: LibTab; label: string; count: number }[] = [
    { id: 'materials', label: 'Materials & Compatibility', count: summary?.materials.length ?? 0 },
    { id: 'gauges', label: 'Gauges', count: summary?.gauges.length ?? 0 },
    { id: 'coatings', label: 'Coatings', count: summary?.coatings.length ?? 0 },
    { id: 'colours', label: 'Colours', count: summary?.colours.length ?? 0 },
    { id: 'uoms', label: 'Units (UOM)', count: summary?.uoms.length ?? 0 },
    { id: 'services', label: 'Optional Services', count: summary?.optional_services.length ?? 0 },
    { id: 'templates', label: 'Templates', count: summary?.templates.length ?? 0 },
  ];

  return (
    <div className={uiCx('w-full min-w-0', uiSpacing.pageStack, 'min-h-full bg-gray-50')}>
      <AppPageHeader
        title="Shared Catalog Libraries"
        subtitle="Manage reusable Materials, Material-Gauge & Material-Coating compatibility, Coatings, Cascadia Colours, UOMs, Optional Services, and Templates."
        icon={<Layers className="h-4 w-4" />}
        onBack={() => navigate('/metals/products')}
        backLabel="Back to Products"
      />

      {/* Library Sub-Tabs */}
      <AppTabs
        tabs={tabItems.map((t) => ({ key: t.id, label: t.label, count: t.count }))}
        value={tab}
        onChange={(nextKey) => {
          setTab(nextKey as LibTab);
          resetInputs();
        }}
      />

      {/* Quick Create Bar */}
      {canEditSettings && (
        <AppCard className="p-4">
          <div className="grid grid-cols-1 md:grid-cols-12 gap-2.5 items-center">
            <div className="md:col-span-3">
              <AppInput
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                placeholder={
                  tab === 'gauges'
                    ? 'Gauge label (e.g. 24 ga)'
                    : tab === 'uoms'
                      ? 'UOM label (e.g. Linear Foot)'
                      : 'Name *'
                }
              />
            </div>
            {tab !== 'colours' && (
              <div className="md:col-span-2">
                <AppInput
                  value={newCode}
                  onChange={(e) => setNewCode(e.target.value)}
                  placeholder="Code (auto)"
                />
              </div>
            )}
            <div className="md:col-span-3">
              <AppInput
                value={newExtra1}
                onChange={(e) => setNewExtra1(e.target.value)}
                placeholder={
                  tab === 'gauges'
                    ? 'Thickness in (optional)'
                    : tab === 'coatings' || tab === 'colours'
                      ? 'Supplier (e.g. Cascadia Metals)'
                      : tab === 'uoms'
                        ? 'Symbol (e.g. ft)'
                        : 'Description (optional)'
                }
              />
            </div>
            {(tab === 'gauges' || tab === 'coatings' || tab === 'colours') && (
              <div className="md:col-span-2">
                <AppInput
                  value={newExtra2}
                  onChange={(e) => setNewExtra2(e.target.value)}
                  placeholder={
                    tab === 'gauges'
                      ? 'Thickness mm'
                      : tab === 'coatings'
                        ? 'Finish type'
                        : 'Collection'
                  }
                />
              </div>
            )}
            <div className="md:col-span-2 flex justify-end">
              <AppButton variant="primary" size="sm" disabled={busy} onClick={handleQuickCreate}>
                <Plus className="w-4 h-4 mr-1" />
                Add
              </AppButton>
            </div>
          </div>
        </AppCard>
      )}

      <LoadingOverlay isLoading={isLoading}>
      <div className="relative min-h-[260px]">

        {/* MATERIALS + EXPLICIT COMPATIBILITY MATRIX */}
        {tab === 'materials' && (
          <div className="space-y-3">
            {(summary?.materials || []).map((mat) => {
              const matGauges = new Set(
                (summary?.material_gauges || [])
                  .filter((x) => x.material_id === mat.id)
                  .map((x) => x.gauge_id)
              );
              const matCoatings = new Set(
                (summary?.material_coatings || [])
                  .filter((x) => x.material_id === mat.id)
                  .map((x) => x.coating_id)
              );
              return (
                <AppCard key={mat.id} className="p-4 space-y-3">
                  <div className="flex items-center justify-between">
                    <div>
                      <span className="font-bold text-gray-900">{mat.name}</span>
                      <span className="ml-2 text-xs font-mono text-gray-500">{mat.code}</span>
                    </div>
                    <AppBadge variant={mat.is_active ? 'success' : 'neutral'}>
                      {mat.is_active ? 'Active' : 'Inactive'}
                    </AppBadge>
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-2 border-t border-gray-100">
                    <div>
                      <div className="text-[11px] font-semibold uppercase tracking-wider text-gray-500 mb-1.5">
                        Explicitly Compatible Coatings
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {(summary?.coatings || []).map((c) => {
                          const on = matCoatings.has(c.id);
                          return (
                            <button
                              key={c.id}
                              type="button"
                              disabled={!canEditSettings}
                              onClick={() => toggleMaterialCompat(mat.id, 'coating', c.id)}
                              className={uiCx(
                                'px-2.5 py-1 rounded text-xs border transition-colors',
                                on
                                  ? 'bg-gray-900 text-white border-gray-900'
                                  : 'bg-white text-gray-600 border-gray-200 hover:bg-gray-50'
                              )}
                            >
                              {c.name}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                    <div>
                      <div className="text-[11px] font-semibold uppercase tracking-wider text-gray-500 mb-1.5">
                        Explicitly Compatible Gauges
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {(summary?.gauges || []).map((g) => {
                          const on = matGauges.has(g.id);
                          return (
                            <button
                              key={g.id}
                              type="button"
                              disabled={!canEditSettings}
                              onClick={() => toggleMaterialCompat(mat.id, 'gauge', g.id)}
                              className={uiCx(
                                'px-2.5 py-1 rounded text-xs border transition-colors',
                                on
                                  ? 'bg-gray-900 text-white border-gray-900'
                                  : 'bg-white text-gray-600 border-gray-200 hover:bg-gray-50'
                              )}
                            >
                              {g.label}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  </div>
                </AppCard>
              );
            })}
          </div>
        )}

        {/* COLOURS */}
        {tab === 'colours' && (
          <AppCard className="p-4 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <div className="w-72">
                  <AppInput
                    value={colourSearch}
                    onChange={(e) => setColourSearch(e.target.value)}
                    placeholder="Search colours, collection, supplier..."
                    leftIcon={<Search className="h-4 w-4" />}
                  />
                </div>
                <div className="w-52">
                  <AppSelect
                    value={colourReviewOnly ? 'review' : 'all'}
                    onChange={(e) => setColourReviewOnly(e.target.value === 'review')}
                    options={[
                      { value: 'all', label: 'All Colours' },
                      { value: 'review', label: 'Needs Swatch Review Only' },
                    ]}
                  />
                </div>
              </div>
              <span className="text-xs text-gray-500">Showing {filteredColours.length} colour(s)</span>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
              {filteredColours.map((col) => (
                <div
                  key={col.id}
                  className="border border-gray-200 rounded-lg p-3 flex items-center gap-3 bg-white"
                >
                  <div
                    className="w-14 h-14 rounded border border-gray-200 shrink-0 overflow-hidden bg-gray-100 flex items-center justify-center"
                    style={col.hex_code ? { backgroundColor: col.hex_code } : undefined}
                  >
                    {col.swatch_image_url ? (
                      <img
                        src={withFileAccessToken(col.swatch_image_url)}
                        alt={col.name}
                        className="w-full h-full object-cover"
                      />
                    ) : (
                      <span className="text-[10px] text-gray-400">No Img</span>
                    )}
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="font-semibold text-sm text-gray-900 truncate">{col.name}</div>
                    <div className="text-xs text-gray-500 truncate">
                      {col.supplier || 'Standard'} {col.collection ? `· ${col.collection}` : ''}
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5 mt-1">
                      {col.sri_value && <AppBadge variant="neutral">SRI {col.sri_value}</AppBadge>}
                      {col.needs_swatch_review && (
                        <AppBadge variant="warning">Needs Swatch Review</AppBadge>
                      )}
                      {canEditSettings && (
                        <label className="cursor-pointer text-[11px] font-semibold text-brand-red hover:underline inline-flex items-center gap-1">
                          <Upload className="w-3 h-3" /> Swatch
                          <input
                            type="file"
                            accept="image/*"
                            className="hidden"
                            onChange={(e) => {
                              handleUploadSwatch(col.id, e.target.files?.[0] || null);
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
          </AppCard>
        )}

        {/* SIMPLE LIST TABLES FOR GAUGES / COATINGS / UOMS / SERVICES / TEMPLATES */}
        {(tab === 'gauges' ||
          tab === 'coatings' ||
          tab === 'uoms' ||
          tab === 'services' ||
          tab === 'templates') && (
          <AppCard className="overflow-x-auto">
            <table className="min-w-full divide-y divide-gray-200 text-sm">
              <thead className="bg-gray-50 text-[11px] uppercase tracking-wider text-gray-500">
                <tr>
                  <th className="px-4 py-3 text-left font-semibold">Name / Label</th>
                  <th className="px-3 py-3 text-left font-semibold">Code</th>
                  <th className="px-3 py-3 text-left font-semibold">Details</th>
                  <th className="px-3 py-3 text-left font-semibold">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {tab === 'gauges' &&
                  (summary?.gauges || []).map((g) => (
                    <tr key={g.id}>
                      <td className="px-4 py-2.5 font-semibold text-gray-900">{g.label}</td>
                      <td className="px-3 py-2.5 font-mono text-xs text-gray-600">{g.code}</td>
                      <td className="px-3 py-2.5 text-xs text-gray-600">
                        {g.thickness_in != null ? `${g.thickness_in} in` : '—'}
                        {g.thickness_mm != null ? ` (${g.thickness_mm} mm)` : ''}
                      </td>
                      <td className="px-3 py-2.5">
                        <AppBadge variant={g.is_active ? 'success' : 'neutral'}>
                          {g.is_active ? 'Active' : 'Inactive'}
                        </AppBadge>
                      </td>
                    </tr>
                  ))}
                {tab === 'coatings' &&
                  (summary?.coatings || []).map((c) => (
                    <tr key={c.id}>
                      <td className="px-4 py-2.5 font-semibold text-gray-900">{c.name}</td>
                      <td className="px-3 py-2.5 font-mono text-xs text-gray-600">{c.code}</td>
                      <td className="px-3 py-2.5 text-xs text-gray-600">
                        {[c.supplier, c.finish_type].filter(Boolean).join(' · ') || '—'}
                      </td>
                      <td className="px-3 py-2.5">
                        <AppBadge variant={c.is_active ? 'success' : 'neutral'}>
                          {c.is_active ? 'Active' : 'Inactive'}
                        </AppBadge>
                      </td>
                    </tr>
                  ))}
                {tab === 'uoms' &&
                  (summary?.uoms || []).map((u) => (
                    <tr key={u.id}>
                      <td className="px-4 py-2.5 font-semibold text-gray-900">{u.label}</td>
                      <td className="px-3 py-2.5 font-mono text-xs text-gray-600">{u.code}</td>
                      <td className="px-3 py-2.5 text-xs text-gray-600">{u.symbol || '—'}</td>
                      <td className="px-3 py-2.5">
                        <AppBadge variant={u.is_active ? 'success' : 'neutral'}>
                          {u.is_active ? 'Active' : 'Inactive'}
                        </AppBadge>
                      </td>
                    </tr>
                  ))}
                {tab === 'services' &&
                  (summary?.optional_services || []).map((s) => (
                    <tr key={s.id}>
                      <td className="px-4 py-2.5 font-semibold text-gray-900">{s.name}</td>
                      <td className="px-3 py-2.5 font-mono text-xs text-gray-600">{s.code}</td>
                      <td className="px-3 py-2.5 text-xs text-gray-600">{s.description || '—'}</td>
                      <td className="px-3 py-2.5">
                        <AppBadge variant={s.is_active ? 'success' : 'neutral'}>
                          {s.is_active ? 'Active' : 'Inactive'}
                        </AppBadge>
                      </td>
                    </tr>
                  ))}
                {tab === 'templates' &&
                  (summary?.templates || []).map((t) => (
                    <tr key={t.id}>
                      <td className="px-4 py-2.5 font-semibold text-gray-900">{t.name}</td>
                      <td className="px-3 py-2.5 font-mono text-xs text-gray-600">{t.code}</td>
                      <td className="px-3 py-2.5 text-xs text-gray-600">{t.description || '—'}</td>
                      <td className="px-3 py-2.5">
                        <AppBadge variant={t.is_active ? 'success' : 'neutral'}>
                          {t.is_active ? 'Active' : 'Inactive'}
                        </AppBadge>
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </AppCard>
        )}
      </div>
      </LoadingOverlay>
    </div>
  );
}
