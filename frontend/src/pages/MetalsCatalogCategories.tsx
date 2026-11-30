import { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import toast from 'react-hot-toast';
import { Archive, Edit3, FolderTree, Plus, RotateCcw, Trash2 } from 'lucide-react';
import LoadingOverlay from '@/components/LoadingOverlay';
import { useConfirm } from '@/components/ConfirmProvider';
import { api } from '@/lib/api';
import { evaluatePermission } from '@/lib/permissionAccess';
import { isAdminRole } from '@/lib/projectLinePermissionKeys';
import { METALS_CATALOG_READ, METALS_CATALOG_WRITE } from '@/lib/productScope';
import { type CatalogCategory, slugifyClient } from '@/lib/metalsCatalogTypes';
import {
  AppBadge,
  AppButton,
  AppCard,
  AppCheckbox,
  AppFormModal,
  AppInput,
  AppListCreateItem,
  AppPageHeader,
  AppTextarea,
  uiBorders,
  uiCx,
  uiRadius,
  uiShadows,
  uiSpacing,
} from '@/components/ui';

export default function MetalsCatalogCategories() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const confirm = useConfirm();
  const [includeArchived, setIncludeArchived] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<CatalogCategory | null>(null);
  const [name, setName] = useState('');
  const [slug, setSlug] = useState('');
  const [description, setDescription] = useState('');
  const [sortIndex, setSortIndex] = useState('0');
  const [isPublished, setIsPublished] = useState(true);
  const [saving, setSaving] = useState(false);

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

  const { data, isLoading } = useQuery({
    queryKey: ['metals-catalog-categories', includeArchived],
    queryFn: () =>
      api<{ items: CatalogCategory[]; total: number }>(
        'GET',
        `/metals/catalog/categories?include_archived=${includeArchived}`
      ),
    enabled: canRead,
  });

  const categories = data?.items || [];

  function openCreate() {
    setEditing(null);
    setName('');
    setSlug('');
    setDescription('');
    setSortIndex('0');
    setIsPublished(true);
    setModalOpen(true);
  }

  function openEdit(c: CatalogCategory) {
    setEditing(c);
    setName(c.name);
    setSlug(c.slug);
    setDescription(c.description || '');
    setSortIndex(String(c.sort_index ?? 0));
    setIsPublished(Boolean(c.is_published));
    setModalOpen(true);
  }

  async function handleSave() {
    if (!name.trim()) {
      toast.error('Category name is required');
      return;
    }
    setSaving(true);
    try {
      const payload = {
        name: name.trim(),
        slug: slug.trim() || slugifyClient(name),
        description: description.trim() || null,
        sort_index: parseInt(sortIndex, 10) || 0,
        is_published: isPublished,
      };
      if (editing) {
        await api('PUT', `/metals/catalog/categories/${editing.id}`, payload);
        toast.success('Category updated');
      } else {
        await api('POST', '/metals/catalog/categories', payload);
        toast.success('Category created');
      }
      setModalOpen(false);
      await qc.invalidateQueries({ queryKey: ['metals-catalog-categories'] });
    } catch (e: any) {
      toast.error(e?.message || 'Failed to save category');
    } finally {
      setSaving(false);
    }
  }

  async function handleArchiveRestore(c: CatalogCategory) {
    const isArchived = c.lifecycle_status === 'archived';
    const ok = await confirm({
      title: isArchived ? 'Restore category?' : 'Archive category?',
      message: isArchived
        ? `Restore "${c.name}" to active status?`
        : `Archive "${c.name}"? It will be hidden from the public catalog without deleting assigned products.`,
      confirmText: isArchived ? 'Restore' : 'Archive',
    });
    if (!ok) return;
    try {
      await api(
        'POST',
        `/metals/catalog/categories/${c.id}/${isArchived ? 'restore' : 'archive'}`
      );
      toast.success(isArchived ? 'Category restored' : 'Category archived');
      await qc.invalidateQueries({ queryKey: ['metals-catalog-categories'] });
    } catch (e: any) {
      toast.error(e?.message || 'Action failed');
    }
  }

  async function handleDelete(c: CatalogCategory) {
    const ok = await confirm({
      title: 'Delete category?',
      message: `Permanently delete "${c.name}"? Only categories with 0 assigned products can be deleted.`,
      confirmText: 'Delete',
    });
    if (!ok) return;
    try {
      await api('DELETE', `/metals/catalog/categories/${c.id}`);
      toast.success('Category deleted');
      await qc.invalidateQueries({ queryKey: ['metals-catalog-categories'] });
    } catch (e: any) {
      toast.error(e?.message || 'Failed to delete category');
    }
  }

  return (
    <div className={uiCx('w-full min-w-0', uiSpacing.pageStack, 'min-h-full bg-gray-50')}>
      <AppPageHeader
        title="Product Categories"
        subtitle="Organize MK Metals catalog categories, sort order, and public visibility."
        icon={<FolderTree className="h-4 w-4" />}
        onBack={() => navigate('/metals/products')}
        backLabel="Back to Products"
      />

      <AppCard className="p-3.5 flex flex-wrap items-center justify-between gap-3">
        <AppCheckbox
          checked={includeArchived}
          onChange={(checked) => setIncludeArchived(checked)}
          label="Show archived categories"
        />
        <span className="text-xs text-gray-500">{categories.length} category(ies)</span>
      </AppCard>

      <LoadingOverlay isLoading={isLoading}>
      <div className="relative min-h-[200px] space-y-3">
        {canWrite && (
          <AppListCreateItem
            label="New Category"
            layout="row"
            onClick={openCreate}
          />
        )}
        <div
          className={uiCx(
            'bg-white overflow-x-auto',
            uiBorders.subtle,
            uiRadius.card,
            uiShadows.card
          )}
        >
          <table className="min-w-full divide-y divide-gray-200 text-sm">
            <thead className="bg-gray-50 text-[11px] uppercase tracking-wider text-gray-500">
              <tr>
                <th className="px-4 py-3 text-left font-semibold">Category</th>
                <th className="px-3 py-3 text-left font-semibold">Slug</th>
                <th className="px-3 py-3 text-center font-semibold">Sort</th>
                <th className="px-3 py-3 text-center font-semibold">Products</th>
                <th className="px-3 py-3 text-left font-semibold">Status</th>
                <th className="px-3 py-3 text-right font-semibold">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {categories.map((c) => {
                const isArchived = c.lifecycle_status === 'archived';
                return (
                  <tr key={c.id} className="hover:bg-gray-50/70">
                    <td className="px-4 py-3">
                      <div className="font-semibold text-gray-900">{c.name}</div>
                      {c.description && (
                        <div className="text-xs text-gray-500 line-clamp-1">{c.description}</div>
                      )}
                    </td>
                    <td className="px-3 py-3 font-mono text-xs text-gray-600">/{c.slug}</td>
                    <td className="px-3 py-3 text-center text-gray-700">{c.sort_index}</td>
                    <td className="px-3 py-3 text-center font-semibold text-gray-900">
                      {c.product_count ?? 0}
                    </td>
                    <td className="px-3 py-3">
                      <AppBadge
                        variant={isArchived ? 'neutral' : c.is_published ? 'success' : 'warning'}
                      >
                        {isArchived ? 'Archived' : c.is_published ? 'Published' : 'Hidden'}
                      </AppBadge>
                    </td>
                    <td className="px-3 py-3 text-right">
                      {canWrite && (
                        <div className="inline-flex items-center gap-1">
                          <AppButton variant="ghost" size="sm" onClick={() => openEdit(c)}>
                            <Edit3 className="w-3.5 h-3.5" />
                          </AppButton>
                          <AppButton
                            variant="ghost"
                            size="sm"
                            onClick={() => handleArchiveRestore(c)}
                            title={isArchived ? 'Restore' : 'Archive'}
                          >
                            {isArchived ? (
                              <RotateCcw className="w-3.5 h-3.5 text-blue-600" />
                            ) : (
                              <Archive className="w-3.5 h-3.5 text-gray-500" />
                            )}
                          </AppButton>
                          {(c.product_count ?? 0) === 0 && (
                            <AppButton
                              variant="ghost"
                              size="sm"
                              onClick={() => handleDelete(c)}
                              title="Delete empty category"
                            >
                              <Trash2 className="w-3.5 h-3.5 text-red-600" />
                            </AppButton>
                          )}
                        </div>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
      </LoadingOverlay>

      {modalOpen && (
        <AppFormModal
          open={modalOpen}
          title={editing ? `Edit Category: ${editing.name}` : 'New Category'}
          onClose={() => setModalOpen(false)}
          footer={
            <div className="flex justify-end gap-2">
              <AppButton variant="secondary" size="sm" onClick={() => setModalOpen(false)}>
                Cancel
              </AppButton>
              <AppButton variant="primary" size="sm" disabled={saving} onClick={handleSave}>
                {saving ? 'Saving...' : 'Save Category'}
              </AppButton>
            </div>
          }
        >
          <div className="space-y-3">
            <div>
              <label className="block text-xs font-semibold text-gray-700 mb-1">Name *</label>
              <AppInput
                value={name}
                onChange={(e) => {
                  setName(e.target.value);
                  if (!editing) setSlug(slugifyClient(e.target.value));
                }}
                placeholder="e.g. Custom Flashings"
              />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-semibold text-gray-700 mb-1">Slug *</label>
                <AppInput value={slug} onChange={(e) => setSlug(e.target.value)} />
              </div>
              <div>
                <label className="block text-xs font-semibold text-gray-700 mb-1">Sort Order</label>
                <AppInput type="number" value={sortIndex} onChange={(e) => setSortIndex(e.target.value)} />
              </div>
            </div>
            <div>
              <label className="block text-xs font-semibold text-gray-700 mb-1">Description</label>
              <AppTextarea rows={3} value={description} onChange={(e) => setDescription(e.target.value)} />
            </div>
            <AppCheckbox
              checked={isPublished}
              onChange={(checked) => setIsPublished(checked)}
              label="Published on public website"
            />
          </div>
        </AppFormModal>
      )}
    </div>
  );
}
