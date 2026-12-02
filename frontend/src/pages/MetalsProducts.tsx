import { useEffect, useMemo, useState } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Package, Search, SlidersHorizontal, X } from 'lucide-react';
import LoadingOverlay from '@/components/LoadingOverlay';
import { api, withFileAccessToken } from '@/lib/api';
import { evaluatePermission } from '@/lib/permissionAccess';
import { isAdminRole } from '@/lib/projectLinePermissionKeys';
import { METALS_CATALOG_READ, METALS_CATALOG_WRITE } from '@/lib/productScope';
import {
  type CatalogCategory,
  type CatalogProduct,
  lifecycleLabel,
  salesModeLabel,
} from '@/lib/metalsCatalogTypes';
import {
  AppBadge,
  AppButton,
  AppCard,
  AppEmptyState,
  AppFormModal,
  AppInput,
  AppListCreateItem,
  AppPageHeader,
  AppSelect,
  uiBorders,
  uiCx,
  uiLayout,
  uiRadius,
  uiShadows,
  uiSpacing,
  uiTypography,
} from '@/components/ui';
import { MetalsProductEditorModal } from './MetalsProductEditor';

type ListResponse = { items: CatalogProduct[]; total: number };
type CategoriesResponse = { items: CatalogCategory[]; total: number };

const LIFECYCLE_LABELS: Record<string, string> = {
  active_and_draft: 'Active & Drafts',
  published: 'Published Only',
  draft: 'Drafts Only',
  archived: 'Archived Only',
  all: 'All (incl. Archived)',
};

export default function MetalsProducts() {
  const navigate = useNavigate();
  const location = useLocation();
  const { id: routeProductId } = useParams<{ id?: string }>();
  const qc = useQueryClient();

  const [search, setSearch] = useState('');
  const [categoryId, setCategoryId] = useState('');
  const [salesModeFilter, setSalesModeFilter] = useState('all');
  const [lifecycleFilter, setLifecycleFilter] = useState('active_and_draft');

  // Filters Modal state
  const [isFilterModalOpen, setIsFilterModalOpen] = useState(false);
  const [draftCategoryId, setDraftCategoryId] = useState('');
  const [draftSalesMode, setDraftSalesMode] = useState('all');
  const [draftLifecycle, setDraftLifecycle] = useState('active_and_draft');

  // Unified Product Editor Modal state (create & configure in one modal)
  const [editorOpen, setEditorOpen] = useState(false);
  const [editorProductId, setEditorProductId] = useState<string | null>(null);

  // Sync deep-link routes (/metals/products/new and /metals/products/:id) into the modal
  useEffect(() => {
    if (location.pathname === '/metals/products/new') {
      setEditorProductId(null);
      setEditorOpen(true);
    } else if (routeProductId) {
      setEditorProductId(routeProductId);
      setEditorOpen(true);
    }
  }, [location.pathname, routeProductId]);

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

  const { data: catData } = useQuery({
    queryKey: ['metals-catalog-categories'],
    queryFn: () => api<CategoriesResponse>('GET', '/metals/catalog/categories'),
    enabled: canRead,
    staleTime: 60_000,
  });

  const queryString = useMemo(() => {
    const p = new URLSearchParams();
    if (search.trim()) p.set('q', search.trim());
    if (categoryId) p.set('category_id', categoryId);
    if (salesModeFilter !== 'all') p.set('sales_mode', salesModeFilter);
    if (lifecycleFilter === 'active_and_draft') {
      p.set('include_archived', 'false');
    } else if (lifecycleFilter === 'published') {
      p.set('is_published', 'true');
    } else if (lifecycleFilter === 'draft') {
      p.set('lifecycle_status', 'draft');
    } else if (lifecycleFilter === 'archived') {
      p.set('lifecycle_status', 'archived');
    } else {
      p.set('include_archived', 'true');
    }
    return p.toString();
  }, [search, categoryId, salesModeFilter, lifecycleFilter]);

  const { data, isLoading } = useQuery({
    queryKey: ['metals-catalog-products', queryString],
    queryFn: () =>
      api<ListResponse>(
        'GET',
        `/metals/catalog/products${queryString ? `?${queryString}` : ''}`
      ),
    enabled: canRead,
  });

  const products = data?.items || [];
  const categories = catData?.items || [];

  const counts = useMemo(() => {
    let published = 0;
    let draft = 0;
    let configurable = 0;
    for (const p of products) {
      if (p.is_published && p.lifecycle_status === 'active') published++;
      if (p.lifecycle_status === 'draft') draft++;
      if (p.sales_mode === 'configurable') configurable++;
    }
    return { total: products.length, published, draft, configurable };
  }, [products]);

  const activeFilterChips = useMemo(() => {
    const chips: { key: string; label: string; onRemove: () => void }[] = [];
    if (categoryId) {
      const cat = categories.find((c) => c.id === categoryId);
      chips.push({
        key: 'category',
        label: `Category: ${cat?.name || 'Selected'}`,
        onRemove: () => setCategoryId(''),
      });
    }
    if (salesModeFilter !== 'all') {
      chips.push({
        key: 'sales_mode',
        label: `Sales Mode: ${salesModeLabel(salesModeFilter)}`,
        onRemove: () => setSalesModeFilter('all'),
      });
    }
    if (lifecycleFilter !== 'active_and_draft') {
      chips.push({
        key: 'lifecycle',
        label: `Status: ${LIFECYCLE_LABELS[lifecycleFilter] || lifecycleFilter}`,
        onRemove: () => setLifecycleFilter('active_and_draft'),
      });
    }
    return chips;
  }, [categoryId, salesModeFilter, lifecycleFilter, categories]);

  const hasActiveFilters = Boolean(search.trim()) || activeFilterChips.length > 0;

  function openFilterModal() {
    setDraftCategoryId(categoryId);
    setDraftSalesMode(salesModeFilter);
    setDraftLifecycle(lifecycleFilter);
    setIsFilterModalOpen(true);
  }

  function applyFilters() {
    setCategoryId(draftCategoryId);
    setSalesModeFilter(draftSalesMode);
    setLifecycleFilter(draftLifecycle);
    setIsFilterModalOpen(false);
  }

  function clearAllFilters() {
    setSearch('');
    setCategoryId('');
    setSalesModeFilter('all');
    setLifecycleFilter('active_and_draft');
  }

  function openCreateModal() {
    setEditorProductId(null);
    setEditorOpen(true);
  }

  function openEditModal(productId: string) {
    setEditorProductId(productId);
    setEditorOpen(true);
  }

  function handleCloseEditor() {
    setEditorOpen(false);
    setEditorProductId(null);
    if (location.pathname !== '/metals/products') {
      navigate('/metals/products', { replace: true });
    }
  }

  const showEmptyList = !isLoading && products.length === 0;

  return (
    <div className={uiCx('w-full min-w-0', uiSpacing.pageStack, 'min-h-full bg-gray-50')}>
      <AppPageHeader
        title="Our Products"
        subtitle="Manage MK Metals catalog products, connected material/coating/colour configurations, and website visibility."
        icon={<Package className="h-4 w-4" />}
      />

      {/* KPI Strip */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <AppCard className="p-3.5">
          <div className="text-[11px] uppercase tracking-wider text-gray-500 font-semibold">
            Showing Products
          </div>
          <div className="text-2xl font-bold text-gray-900 mt-1">{counts.total}</div>
        </AppCard>
        <AppCard className="p-3.5">
          <div className="text-[11px] uppercase tracking-wider text-emerald-700 font-semibold">
            Published
          </div>
          <div className="text-2xl font-bold text-emerald-700 mt-1">{counts.published}</div>
        </AppCard>
        <AppCard className="p-3.5">
          <div className="text-[11px] uppercase tracking-wider text-amber-700 font-semibold">
            Drafts
          </div>
          <div className="text-2xl font-bold text-amber-700 mt-1">{counts.draft}</div>
        </AppCard>
        <AppCard className="p-3.5">
          <div className="text-[11px] uppercase tracking-wider text-blue-700 font-semibold">
            Configurable
          </div>
          <div className="text-2xl font-bold text-blue-700 mt-1">{counts.configurable}</div>
        </AppCard>
      </div>

      {/* Standard Search & Filters Bar (InventoryProducts pattern) */}
      <AppCard bodyClassName={uiSpacing.cardPadding}>
        <div className={uiCx(uiLayout.actionsRow, 'flex-wrap items-stretch gap-3')}>
          <div className="min-w-0 flex-1">
            <AppInput
              placeholder="Search products..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              leftIcon={<Search className="h-4 w-4" />}
              aria-label="Search products"
            />
          </div>
          <AppButton
            type="button"
            variant="secondary"
            size="sm"
            leftIcon={<SlidersHorizontal className="h-4 w-4" />}
            onClick={openFilterModal}
          >
            Filters{activeFilterChips.length > 0 ? ` (${activeFilterChips.length})` : ''}
          </AppButton>
          {hasActiveFilters && (
            <AppButton type="button" variant="ghost" size="sm" onClick={clearAllFilters}>
              Clear Filters
            </AppButton>
          )}
        </div>
      </AppCard>

      {/* Active Filter Chips */}
      {activeFilterChips.length > 0 && (
        <div className={uiCx(uiLayout.actionsRow, 'flex-wrap gap-2')}>
          {activeFilterChips.map((chip) => (
            <span
              key={chip.key}
              className="inline-flex items-center gap-1.5 rounded-full border border-gray-200 bg-white px-3 py-1 text-xs font-medium text-gray-700 shadow-sm"
            >
              <span>{chip.label}</span>
              <button
                type="button"
                onClick={chip.onRemove}
                className="text-gray-400 hover:text-gray-700"
                aria-label={`Remove ${chip.label}`}
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </span>
          ))}
        </div>
      )}

      {/* Product Card Grid (InventoryProducts pattern) */}
      <LoadingOverlay isLoading={isLoading} text="Loading products...">
        <AppCard className={uiShadows.card} bodyClassName={uiSpacing.cardPadding}>
          {showEmptyList ? (
            <div className={uiCx(uiSpacing.sectionStack, 'min-h-[12rem]')}>
              {canWrite ? (
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-6 2xl:grid-cols-7">
                  <AppListCreateItem
                    label="New Product"
                    layout="card"
                    className="min-h-[200px] w-full flex-col items-center justify-center"
                    onClick={openCreateModal}
                  />
                </div>
              ) : null}
              <AppEmptyState
                title="No products found"
                description="Adjust your filters or click New Product to start building the MK Metals catalog."
                className="border-0 bg-transparent p-0 shadow-none"
              />
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-6 2xl:grid-cols-7">
              {canWrite && (
                <AppListCreateItem
                  label="New Product"
                  layout="card"
                  className="min-h-[200px] w-full flex-col items-center justify-center"
                  onClick={openCreateModal}
                />
              )}
              {products.map((p) => {
                const isArchived = p.lifecycle_status === 'archived';
                const imgSrc = p.image_url ? withFileAccessToken(p.image_url) : null;
                return (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => openEditModal(p.id)}
                    className={uiCx(
                      uiBorders.subtle,
                      uiRadius.control,
                      'flex flex-col border bg-white p-3 text-left transition-all hover:border-brand-red hover:bg-gray-50/50 min-h-[200px]'
                    )}
                  >
                    <div className="relative mb-2 h-24 w-full flex items-center justify-center overflow-hidden rounded bg-gray-50">
                      {imgSrc ? (
                        <img
                          src={imgSrc}
                          alt={p.name}
                          className="h-full w-full rounded object-contain"
                          onError={(e) => {
                            (e.target as HTMLImageElement).src =
                              '/ui/assets/image placeholders/no_image.png';
                          }}
                        />
                      ) : (
                        <img
                          src="/ui/assets/image placeholders/no_image.png"
                          alt="No image"
                          className="h-full w-full rounded object-contain opacity-75"
                        />
                      )}
                    </div>

                    <div className={uiCx(uiTypography.sectionTitle, 'mb-1 line-clamp-2')}>
                      {p.name}
                    </div>
                    {p.category?.name && (
                      <div className={uiCx(uiTypography.helper, 'mb-2 truncate text-xs')}>
                        {p.category.name}
                      </div>
                    )}

                    <div className="mt-auto pt-2 flex flex-wrap items-center gap-1">
                      <AppBadge
                        variant={
                          isArchived ? 'neutral' : p.is_published ? 'success' : 'warning'
                        }
                      >
                        {lifecycleLabel(p.lifecycle_status, p.is_published)}
                      </AppBadge>
                      <AppBadge
                        variant={
                          p.sales_mode === 'configurable'
                            ? 'info'
                            : p.sales_mode === 'standard_fixed'
                              ? 'neutral'
                              : 'warning'
                        }
                      >
                        {salesModeLabel(p.sales_mode)}
                      </AppBadge>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </AppCard>
      </LoadingOverlay>

      {/* Filters Modal */}
      {isFilterModalOpen && (
        <AppFormModal
          open={isFilterModalOpen}
          title="Filter Products"
          onClose={() => setIsFilterModalOpen(false)}
          footer={
            <div className="flex items-center justify-between gap-2 w-full">
              <AppButton
                variant="ghost"
                size="sm"
                onClick={() => {
                  setDraftCategoryId('');
                  setDraftSalesMode('all');
                  setDraftLifecycle('active_and_draft');
                }}
              >
                Reset
              </AppButton>
              <div className="flex items-center gap-2">
                <AppButton variant="secondary" size="sm" onClick={() => setIsFilterModalOpen(false)}>
                  Cancel
                </AppButton>
                <AppButton variant="primary" size="sm" onClick={applyFilters}>
                  Apply Filters
                </AppButton>
              </div>
            </div>
          }
        >
          <div className="space-y-3">
            <div>
              <label className="block text-xs font-semibold text-gray-700 mb-1">Category</label>
              <AppSelect
                value={draftCategoryId}
                onChange={(e) => setDraftCategoryId(e.target.value)}
                options={[
                  { value: '', label: 'All Categories' },
                  ...categories.map((c) => ({ value: c.id, label: c.name })),
                ]}
              />
            </div>
            <div>
              <label className="block text-xs font-semibold text-gray-700 mb-1">Sales Mode</label>
              <AppSelect
                value={draftSalesMode}
                onChange={(e) => setDraftSalesMode(e.target.value)}
                options={[
                  { value: 'all', label: 'All Sales Modes' },
                  { value: 'quote_only', label: 'Quote Only' },
                  { value: 'standard_fixed', label: 'Standard Fixed' },
                  { value: 'configurable', label: 'Configurable' },
                ]}
              />
            </div>
            <div>
              <label className="block text-xs font-semibold text-gray-700 mb-1">Status</label>
              <AppSelect
                value={draftLifecycle}
                onChange={(e) => setDraftLifecycle(e.target.value)}
                options={[
                  { value: 'active_and_draft', label: 'Active & Drafts' },
                  { value: 'published', label: 'Published Only' },
                  { value: 'draft', label: 'Drafts Only' },
                  { value: 'archived', label: 'Archived Only' },
                  { value: 'all', label: 'All (incl. Archived)' },
                ]}
              />
            </div>
          </div>
        </AppFormModal>
      )}

      {/* Unified Create & Configure Product Modal */}
      <MetalsProductEditorModal
        open={editorOpen}
        productId={editorProductId}
        onClose={handleCloseEditor}
        onSaved={() => {
          void qc.invalidateQueries({ queryKey: ['metals-catalog-products'] });
        }}
      />
    </div>
  );
}
