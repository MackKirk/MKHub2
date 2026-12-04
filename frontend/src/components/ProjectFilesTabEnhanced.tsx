import { useLocation } from 'react-router-dom';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type DragEvent } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import toast from 'react-hot-toast';
import { ApiError, api, formatApiErrorDetail, withFileAccessToken } from '@/lib/api';
import { putFile, rejectOversizedBatch } from '@/lib/fileUploadBatch';
import { UploadProgressPanel } from '@/components/files/UploadProgressPanel';
import {
  readAllDirectoryEntries,
  getWebkitRelativePath,
  dropLooksLikeFolderTree,
  dataTransferMayContainDirectory,
} from '@/lib/projectFolderDrop';
import { formatDateTimeVancouver } from '@/lib/dateUtils';
import { downloadStoredFile, downloadStoredFiles } from '@/lib/downloadFile';
import OverlayPortal from '@/components/OverlayPortal';
import {
  FileImagePreviewModal,
  FilePdfPreviewModal,
  FileOfficePreviewModal,
  FileListSelectionBar,
  FileMoveLocationModal,
  FileListDropHint,
  OsFileDropOverlay,
  useOsFileDropHighlight,
  FILE_LIBRARY_ACCEPT,
  dropTargetClass,
  buildFolderFileCounts,
  fileDropTargetProps,
  invalidateQueriesInBackground,
  isOverNestedFileDropTarget,
  leaveContainerDragLeave,
  patchFilesInQueryCache,
  removeFilesFromQueryCache,
  restoreQueryCache,
  getDraggedFileIds,
  isInternalFileDrag,
  isExternalFileDrop,
  isOsFileDrag,
  setDraggedFileIds,
  useFileDropTarget,
  useFileImageGallery,
  useFileListSelection,
  usePersistedFileViewMode,
  FileViewModeToolbar,
  FileImageGrid,
  FileGridNonImageList,
  partitionGridFiles,
  toGridFileFromClientLike,
  isFileGridImage,
  type FileGridFileItem,
  ProjectFilesHome,
  buildCategoryHomeRows,
  getRecentFiles,
  buildFolderPathOptionsForCategory,
  type FilesLibraryHomeFile,
} from '@/components/files';
import { useConfirm } from '@/components/ConfirmProvider';
import FieldworkClassifyFileModal from '@/components/fieldwork/FieldworkClassifyFileModal';
import {
  hasProjectFeatureWritePermission,
  isAdminRole,
  resolveProjectBusinessLine,
} from '@/lib/projectLinePermissionKeys';
import {
  projectFilesUploadQuickInfo,
  projectFilesNewFolderQuickInfo,
  projectFilesMoveLocationQuickInfo,
} from '@/lib/formModalQuickInfo';
import {
  AppButton,
  AppCard,
  AppCheckboxControl,
  AppEmptyState,
  AppFileUpload,
  AppFormModal,
  AppHeroEditButton,
  AppInput,
  AppListRowIconButton,
  AppSectionHeader,
  AppSelect,
  AppTabs,
  appSectionPresetProps,
  uiBorders,
  uiColors,
  uiCx,
  uiLayout,
  uiRadius,
  uiSpacing,
  uiTypography,
} from '@/components/ui';

export type ProjectFileFieldworkMeta = {
  photo_observation_id?: string | null;
  record_id?: string | null;
  record_status?: string | null;
  record_kind?: string | null;
  entry_type?: string | null;
  classification_snapshot?: string | null;
  phrase_text_snapshot?: string | null;
  extra_notes?: string | null;
  classification_state?: string | null;
  needs_classification?: boolean;
  is_technical_folder?: boolean;
  protected?: boolean;
};

export type ProjectFile = {
  id: string;
  file_object_id: string;
  is_image?: boolean;
  content_type?: string;
  category?: string;
  folder_id?: string | null;
  original_name?: string;
  notes?: string | null;
  uploaded_at?: string;
  fieldwork?: ProjectFileFieldworkMeta | null;
  needs_classification?: boolean;
};

export type ProjectFilesTabEnhancedProps = {
  projectId: string;
  businessLine?: string;
  files: ProjectFile[];
  onRefresh: () => any;
  designSystem?: boolean;
};

/** Row: category column sets height; file list scrolls inside the same height. */
const FILES_BROWSER_ROW_CLASS = 'flex w-full items-start';

async function countDroppedFiles(dt: DataTransfer): Promise<number> {
  if (dt.files?.length) return dt.files.length;
  const items = Array.from(dt.items || []);
  const first = items[0] as (DataTransferItem & { webkitGetAsEntry?: () => FileSystemEntry | null }) | undefined;
  if (!items.length || typeof first?.webkitGetAsEntry !== 'function') return 0;

  const countEntry = async (entry: FileSystemEntry): Promise<number> => {
    if (entry.isFile) return 1;
    if (!entry.isDirectory) return 0;
    const reader = (entry as FileSystemDirectoryEntry).createReader();
    const entries = await readAllDirectoryEntries(reader);
    let total = 0;
    for (const child of entries) total += await countEntry(child);
    return total;
  };

  let total = 0;
  for (const item of items) {
    const entry = (item as DataTransferItem & { webkitGetAsEntry?: () => FileSystemEntry | null }).webkitGetAsEntry?.();
    if (entry) total += await countEntry(entry);
  }
  return total;
}

type FilesLibraryView = 'home' | 'browser';
type UploadModalContext = 'current-location' | 'choose-location';

export default function ProjectFilesTabEnhanced({
  projectId,
  businessLine,
  files,
  onRefresh,
  designSystem = false,
}: ProjectFilesTabEnhancedProps) {
  const location = useLocation();
  const queryClient = useQueryClient();
  const confirm = useConfirm();
  const fileSelection = useFileListSelection();
  const { dropTarget, setDropTarget, clearDropTarget, makeDropHandlers, isDropActive } = useFileDropTarget();
  const [selectedCategory, setSelectedCategory] = useState<string>('all');
  const { viewMode, tileSize, setViewMode, setTileSize } = usePersistedFileViewMode('project-files-view', {
    category:
      selectedCategory === 'all' || selectedCategory === 'uncategorized' ? undefined : selectedCategory,
  });
  const [isDragging, setIsDragging] = useState(false);
  const [bulkDeleting, setBulkDeleting] = useState(false);
  const [bulkDownloading, setBulkDownloading] = useState(false);
  const [showUpload, setShowUpload] = useState(false);
  const [uploadQueue, setUploadQueue] = useState<Array<{id:string, file:File, progress:number, status:'pending'|'uploading'|'success'|'error', error?:string}>>([]);
  const imageGallery = useFileImageGallery();
  const [previewPdf, setPreviewPdf] = useState<{ url: string; name: string; fileObjectId?: string } | null>(null);
  const [previewExcel, setPreviewExcel] = useState<{ url:string, name:string }|null>(null);
  const [sortBy, setSortBy] = useState<'uploaded_at' | 'name' | 'type'>('uploaded_at');
  const [sortOrder, setSortOrder] = useState<'asc' | 'desc'>('desc');
  const [fileSearchQuery, setFileSearchQuery] = useState('');
  const [needsClassificationOnly, setNeedsClassificationOnly] = useState(false);
  const [classifyTarget, setClassifyTarget] = useState<ProjectFile | null>(null);
  const [selectedFolderId, setSelectedFolderId] = useState<string | null>(null);
  const [newFolderName, setNewFolderName] = useState('');
  const [showNewFolderModal, setShowNewFolderModal] = useState(false);
  const [newFolderCategory, setNewFolderCategory] = useState<string>('');
  const [newFolderParentId, setNewFolderParentId] = useState<string | null>(null);
  const [filesLibraryView, setFilesLibraryView] = useState<FilesLibraryView>('home');
  const [pendingPreviewFileId, setPendingPreviewFileId] = useState<string | null>(null);
  const [uploadModalContext, setUploadModalContext] = useState<UploadModalContext>('current-location');
  const [uploadDestinationCategory, setUploadDestinationCategory] = useState('');
  const [uploadDestinationFolderId, setUploadDestinationFolderId] = useState<string | null>(null);
  const [draggedFolderId, setDraggedFolderId] = useState<string | null>(null);
  const [editingFileNameId, setEditingFileNameId] = useState<string | null>(null);
  const [editingFileNameValue, setEditingFileNameValue] = useState('');
  const [moveLocationFileId, setMoveLocationFileId] = useState<string | null>(null);
  const [editingNotesFileId, setEditingNotesFileId] = useState<string | null>(null);
  const [editingNotesValue, setEditingNotesValue] = useState('');
  const [savingNotes, setSavingNotes] = useState(false);
  const editingNotesInputRef = useRef<HTMLInputElement | null>(null);
  /** Admin-only: library vs soft-deleted files pending purge */
  const [filesSection, setFilesSection] = useState<'active' | 'deleted'>('active');
  const [purgingDeleted, setPurgingDeleted] = useState(false);
  
  // Check permissions for files
  const { data: me } = useQuery({ queryKey:['me'], queryFn: ()=>api<any>('GET','/auth/me') });
  const isAdmin = isAdminRole(me?.roles);
  const permissions = new Set<string>(me?.permissions || []);
  const resolvedBusinessLine = useMemo(
    () => resolveProjectBusinessLine(businessLine, location.pathname),
    [businessLine, location.pathname]
  );

  const canWriteFiles = hasProjectFeatureWritePermission(
    permissions,
    resolvedBusinessLine,
    'files',
    isAdmin
  );

  const { data: categories } = useQuery({
    queryKey: ['file-categories'],
    queryFn: ()=>api<any[]>('GET', '/clients/file-categories')
  });

  const { data: categoryPerms } = useQuery({
    queryKey: ['project-files-category-perms', resolvedBusinessLine],
    queryFn: () =>
      api<any>(
        'GET',
        `/auth/me/project-files-category-permissions?business_line=${encodeURIComponent(resolvedBusinessLine)}`
      ),
    staleTime: 0,
    refetchOnMount: 'always',
  });

  type ProjectDeletedFile = ProjectFile & { deleted_at?: string | null; deleted_by_id?: string | null };
  const { data: deletedFiles = [], refetch: refetchDeletedFiles } = useQuery({
    queryKey: ['projectDeletedFiles', projectId],
    queryFn: () => api<ProjectDeletedFile[]>('GET', `/projects/${encodeURIComponent(projectId)}/files/deleted`),
    enabled: !!projectId && isAdmin && filesSection === 'deleted',
  });

  useEffect(() => {
    if (!isAdmin && filesSection === 'deleted') setFilesSection('active');
  }, [isAdmin, filesSection]);

  const readAllowList: string[] | null = Array.isArray(categoryPerms?.read_categories) ? categoryPerms.read_categories : null;
  const writeAllowList: string[] | null = Array.isArray(categoryPerms?.write_categories) ? categoryPerms.write_categories : null;

  const isReadCategoryAllowed = useCallback(
    (categoryId: string) => {
      if (isAdmin) return true;
      return readAllowList === null ? true : readAllowList.includes(categoryId);
    },
    [readAllowList, isAdmin]
  );

  const isWriteCategoryAllowed = useCallback(
    (categoryId: string) => {
      if (isAdmin) return true;
      if (!canWriteFiles) return false;
      return writeAllowList === null ? true : writeAllowList.includes(categoryId);
    },
    [writeAllowList, canWriteFiles, isAdmin]
  );

  // Hide legacy/duplicate category "photos" (Pictures already covers this use-case)
  const visibleCategories = useMemo(() => {
    const base = (categories || []).filter((c: any) => String(c?.id || '') !== 'photos');
    // If a read allow-list is configured, only show allowed categories
    if (readAllowList !== null) {
      return base.filter((c: any) => readAllowList.includes(String(c?.id || '')));
    }
    return base;
  }, [categories, readAllowList]);
  
  const writableCategories = useMemo(
    () => visibleCategories.filter((c: { id: string }) => isWriteCategoryAllowed(String(c.id))),
    [visibleCategories, isWriteCategoryAllowed],
  );

  const categoryNameById = useMemo(() => {
    const map: Record<string, string> = { uncategorized: 'Uncategorized' };
    visibleCategories.forEach((c: { id: string; name: string }) => {
      map[String(c.id)] = String(c.name);
    });
    return map;
  }, [visibleCategories]);

  const writableCategoryOptions = useMemo(
    () => [
      { value: '', label: 'Select category...' },
      ...writableCategories.map((cat: { id: string; name: string }) => ({
        value: String(cat.id),
        label: String(cat.name),
      })),
    ],
    [writableCategories],
  );

  const openFilesHome = () => {
    fileSelection.clear();
    setFilesLibraryView('home');
  };

  const openAllFilesBrowser = (searchQuery?: string) => {
    fileSelection.clear();
    setSelectedFolderId(null);
    setSelectedCategory('all');
    setFileSearchQuery(searchQuery ?? '');
    setFilesLibraryView('browser');
  };

  const openCategoryBrowser = (categoryId: string) => {
    fileSelection.clear();
    setSelectedFolderId(null);
    setFileSearchQuery('');
    setSelectedCategory(categoryId);
    setFilesLibraryView('browser');
  };

  const openUncategorizedBrowser = () => {
    fileSelection.clear();
    setSelectedFolderId(null);
    setFileSearchQuery('');
    setSelectedCategory('uncategorized');
    setFilesLibraryView('browser');
  };

  const openUploadModal = (context: UploadModalContext) => {
    setUploadModalContext(context);
    if (context === 'choose-location') {
      setUploadDestinationCategory('');
      setUploadDestinationFolderId(null);
    }
    setShowUpload(true);
  };

  const openRecentFileFromHome = (file: FilesLibraryHomeFile) => {
    const cat =
      file.categoryId && file.categoryId !== ''
        ? file.categoryId
        : 'uncategorized';
    setSelectedCategory(cat);
    setSelectedFolderId(file.folderId ?? null);
    setFileSearchQuery('');
    setFilesLibraryView('browser');
    setPendingPreviewFileId(file.id);
  };

  const { data: project } = useQuery({
    queryKey: ['project', projectId],
    queryFn: ()=>api<any>('GET', `/projects/${projectId}`)
  });

  type ProjectFolderItem = { id: string; name: string; category: string; parent_id: string | null; sort_index: number };
  const { data: projectFoldersRaw } = useQuery({
    queryKey: ['project-folders', projectId],
    queryFn: () => api<ProjectFolderItem[]>('GET', `/projects/${projectId}/folders`),
    enabled: !!projectId,
    staleTime: 0,
    refetchOnMount: 'always',
  });
  const projectFolders = projectFoldersRaw || [];

  const foldersInSelectedCategory = useMemo(() => {
    if (selectedCategory === 'all' || selectedCategory === 'uncategorized') return [];
    return projectFolders.filter((f: ProjectFolderItem) => f.category === selectedCategory);
  }, [projectFolders, selectedCategory]);

  // When switching category, clear folder selection if the folder is not in this category
  useEffect(() => {
    if (!selectedFolderId) return;
    const inCategory = foldersInSelectedCategory.some((f: ProjectFolderItem) => f.id === selectedFolderId);
    if (!inCategory) setSelectedFolderId(null);
  }, [selectedCategory, foldersInSelectedCategory, selectedFolderId]);

  // Organize files by category
  const filesByCategory = useMemo(() => {
    const grouped: Record<string, ProjectFile[]> = { 'all': [], 'uncategorized': [] };
    files.forEach(f => {
      const cat = f.category || 'uncategorized';
      if (!isReadCategoryAllowed(cat)) return;
      if (!grouped[cat]) grouped[cat] = [];
      grouped[cat].push(f);
      grouped['all'].push(f);
    });
    return grouped;
  }, [files, isReadCategoryAllowed]);

  const homeTotalFiles = useMemo(() => filesByCategory['all']?.length ?? 0, [filesByCategory]);

  const homeTotalFolders = useMemo(
    () =>
      projectFolders.filter((f: ProjectFolderItem) => isReadCategoryAllowed(f.category)).length,
    [projectFolders, isReadCategoryAllowed],
  );

  const homeCategories = useMemo(
    () =>
      buildCategoryHomeRows(
        visibleCategories.map((c: { id: string; name: string; icon?: string }) => ({
          id: String(c.id),
          name: String(c.name),
          icon: c.icon,
        })),
        filesByCategory,
        projectFolders,
        isWriteCategoryAllowed,
      ),
    [visibleCategories, filesByCategory, projectFolders, isWriteCategoryAllowed],
  );

  // If the currently selected category becomes unavailable due to permission filtering, reset to All.
  useEffect(() => {
    if (selectedCategory === 'all' || selectedCategory === 'uncategorized') return;
    if (!visibleCategories.find((c: any) => c.id === selectedCategory)) {
      setSelectedCategory('all');
    }
  }, [selectedCategory, visibleCategories]);

  const getFileTypeLabel = (f: ProjectFile): string => {
    const name = String(f.original_name || '');
    const ext = (name.includes('.') ? name.split('.').pop() : '').toLowerCase();
    const ct = String(f.content_type || '').toLowerCase();
    if (f.is_image || ct.startsWith('image/')) return 'Image';
    if (ct.includes('pdf') || ext === 'pdf') return 'PDF';
    if (['xlsx', 'xls', 'csv'].includes(ext) || ct.includes('excel') || ct.includes('spreadsheet')) return 'Excel';
    if (['doc', 'docx'].includes(ext) || ct.includes('word')) return 'Word';
    if (['ppt', 'pptx'].includes(ext) || ct.includes('powerpoint')) return 'PowerPoint';
    return ext.toUpperCase() || 'File';
  };

  const currentFiles = useMemo(() => {
    let files = filesByCategory[selectedCategory] || [];
    // When a category is selected, filter by folder: root (folder_id null) or selected folder
    if (selectedCategory !== 'all' && selectedCategory !== 'uncategorized') {
      if (selectedFolderId) {
        files = files.filter((f: ProjectFile) => (f.folder_id || null) === selectedFolderId);
      } else {
        files = files.filter((f: ProjectFile) => !f.folder_id || f.folder_id === '' || f.folder_id === null);
      }
    }
    const q = fileSearchQuery.trim().toLowerCase();
    let filtered = q
      ? files.filter((f: ProjectFile) => (f.original_name || f.file_object_id || '').toLowerCase().includes(q))
      : files;
    if (needsClassificationOnly) {
      filtered = filtered.filter(
        (f: ProjectFile) =>
          Boolean(f.needs_classification) || Boolean(f.fieldwork?.needs_classification)
      );
    }
    const sorted = [...filtered].sort((a, b) => {
      let aVal: any;
      let bVal: any;
      
      if (sortBy === 'uploaded_at') {
        aVal = a.uploaded_at || '';
        bVal = b.uploaded_at || '';
      } else if (sortBy === 'name') {
        aVal = (a.original_name || a.file_object_id || '').toLowerCase();
        bVal = (b.original_name || b.file_object_id || '').toLowerCase();
      } else if (sortBy === 'type') {
        aVal = getFileTypeLabel(a).toLowerCase();
        bVal = getFileTypeLabel(b).toLowerCase();
      }
      
      if (aVal < bVal) return sortOrder === 'asc' ? -1 : 1;
      if (aVal > bVal) return sortOrder === 'asc' ? 1 : -1;
      return 0;
    });
    
    return sorted;
  }, [
    filesByCategory,
    selectedCategory,
    selectedFolderId,
    sortBy,
    sortOrder,
    fileSearchQuery,
    needsClassificationOnly,
  ]);

  const needsClassificationCount = useMemo(
    () =>
      files.filter(
        (f) => Boolean(f.needs_classification) || Boolean(f.fieldwork?.needs_classification)
      ).length,
    [files]
  );

  const visibleFileIds = useMemo(() => currentFiles.map(f => f.id), [currentFiles]);
  const { allSelected: allVisibleSelected, someSelected: someVisibleSelected } =
    fileSelection.getSelectionState(visibleFileIds);

  const canSelectInCurrentView = canWriteFiles && filesSection === 'active';
  const osFileDrop = useOsFileDropHighlight(canWriteFiles && filesSection === 'active');

  useEffect(() => {
    fileSelection.clear();
  }, [selectedCategory, selectedFolderId, filesSection]);

  const startFileDrag = (e: DragEvent, fileId: string) => {
    if (!canWriteFiles) return;
    const ids = fileSelection.resolveDragIds(fileId);
    setDraggedFileIds(e.dataTransfer, ids);
    setIsDragging(true);
  };

  const endFileDrag = () => {
    setIsDragging(false);
    clearDropTarget();
  };

  const moveFilesToLocation = async (
    fileIds: string[],
    destination: { category: string; folderId: string | null },
    label?: string,
  ) => {
    const unique = [...new Set(fileIds.filter(Boolean))];
    if (unique.length === 0) return;
    if (!canWriteFiles || !isWriteCategoryAllowed(destination.category)) {
      toast.error('You do not have permission to move files to this category');
      return;
    }
    const categoryValue = destination.category === 'uncategorized' ? null : destination.category;
    const filesQueryKey = ['projectFiles', projectId] as const;
    const snapshot = patchFilesInQueryCache(
      queryClient,
      filesQueryKey,
      unique,
      { category: categoryValue, folder_id: destination.folderId },
    );
    fileSelection.clear();
    const results = await Promise.allSettled(
      unique.map((fileId) =>
        api('PUT', `/projects/${projectId}/files/${fileId}`, {
          category: categoryValue,
          folder_id: destination.folderId,
        }),
      ),
    );
    const ok = results.filter((r) => r.status === 'fulfilled').length;
    if (ok === 0) {
      restoreQueryCache(queryClient, filesQueryKey, snapshot);
    } else {
      invalidateQueriesInBackground(queryClient, [
        filesQueryKey,
        ['projectRecentActivity', projectId],
      ]);
    }
    if (ok === unique.length) {
      toast.success(
        unique.length === 1
          ? 'File moved'
          : `Moved ${ok} files${label ? ` to ${label}` : ''}`,
      );
    } else {
      toast.error(`Moved ${ok} of ${unique.length} files`);
    }
  };

  const moveFilesToCategory = async (fileIds: string[], newCategory: string, label?: string) => {
    await moveFilesToLocation(fileIds, { category: newCategory, folderId: null }, label);
  };

  const moveFilesToFolder = async (fileIds: string[], folderId: string | null, label?: string) => {
    const unique = [...new Set(fileIds.filter(Boolean))];
    if (unique.length === 0) return;
    const cat = selectedCategory;
    if (cat === 'all' || cat === 'uncategorized') return;
    await moveFilesToLocation(fileIds, { category: cat, folderId }, label);
  };

  const handleBulkDownloadSelected = async () => {
    const ids = [...fileSelection.selectedIds];
    const payload = ids
      .map((id) => files.find((f) => f.id === id))
      .filter((f): f is NonNullable<typeof f> => Boolean(f?.file_object_id))
      .map((f) => ({ fileObjectId: f.file_object_id, filename: f.original_name || 'file' }));
    if (payload.length === 0) {
      toast.error('No files to download');
      return;
    }
    setBulkDownloading(true);
    try {
      await downloadStoredFiles(payload, 'project-files.zip');
      toast.success(payload.length === 1 ? 'Download started' : `Downloading ${payload.length} files as ZIP`);
    } catch {
      toast.error('Download failed');
    } finally {
      setBulkDownloading(false);
    }
  };

  const handleBulkDeleteSelected = async () => {
    const ids = [...fileSelection.selectedIds];
    if (ids.length === 0) return;
    const result = await confirm({
      title: 'Delete selected files',
      message: `Remove ${ids.length} file(s) from the project library?`,
      confirmText: 'Delete',
      cancelText: 'Cancel',
    });
    if (result !== 'confirm') return;
    setBulkDeleting(true);
    try {
      const allowed = ids.filter(id => {
        const file = files.find(f => f.id === id);
        const cat = file?.category || 'uncategorized';
        return canWriteFiles && isWriteCategoryAllowed(cat);
      });
      if (allowed.length === 0) {
        toast.error('You do not have permission to delete these files');
        return;
      }
      const results = await Promise.allSettled(
        allowed.map(fileId => api('DELETE', `/projects/${projectId}/files/${fileId}`)),
      );
      const ok = results.filter(r => r.status === 'fulfilled').length;
      await queryClient.invalidateQueries({ queryKey: ['projectDeletedFiles', projectId] });
      await onRefresh();
      fileSelection.clear();
      if (ok === allowed.length) {
        toast.success(`Removed ${ok} file(s) from project`);
      } else {
        toast.error(`Removed ${ok} of ${allowed.length} file(s)`);
      }
    } finally {
      setBulkDeleting(false);
    }
  };

  const handleDropFileIds = async (
    e: DragEvent,
    action: (ids: string[]) => void | Promise<void>,
  ) => {
    if (dropLooksLikeFolderTree(e.dataTransfer)) return false;
    const folderId = e.dataTransfer.getData('application/x-project-folder-id');
    if (folderId) return false;
    if (!isInternalFileDrag(e.dataTransfer)) return false;
    const ids = getDraggedFileIds(e.dataTransfer);
    if (ids.length === 0) return false;
    await action(ids);
    endFileDrag();
    return true;
  };

  // Folders at current level (Windows-style: show in category, click to enter). Root level = parent_id null; inside folder = parent_id = selectedFolderId
  const currentFolderChildren = useMemo(() => {
    if (selectedCategory === 'all' || selectedCategory === 'uncategorized') return [];
    const parentId = selectedFolderId || null;
    return foldersInSelectedCategory
      .filter((f: ProjectFolderItem) => (f.parent_id || null) === parentId)
      .sort((a: ProjectFolderItem, b: ProjectFolderItem) => (a.name || '').localeCompare(b.name || '', undefined, { sensitivity: 'base' }));
  }, [foldersInSelectedCategory, selectedCategory, selectedFolderId]);

  // Parent folder id when we're inside a folder (for "Up" navigation)
  const currentParentFolderId = useMemo(() => {
    if (!selectedFolderId) return null;
    const folder = foldersInSelectedCategory.find((f: ProjectFolderItem) => f.id === selectedFolderId);
    return folder?.parent_id || null;
  }, [foldersInSelectedCategory, selectedFolderId]);

  // Breadcrumb path from root to current folder (for Location bar: "Root > Pasta A > Pasta B")
  const locationBreadcrumb = useMemo(() => {
    if (selectedCategory === 'all' || selectedCategory === 'uncategorized') return [];
    const path: { id: string | null; name: string }[] = [{ id: null, name: 'Root' }];
    if (!selectedFolderId) return path;
    let currentId: string | null = selectedFolderId;
    const chain: ProjectFolderItem[] = [];
    while (currentId) {
      const folder = foldersInSelectedCategory.find((f: ProjectFolderItem) => f.id === currentId);
      if (!folder) break;
      chain.unshift(folder);
      currentId = folder.parent_id || null;
    }
    chain.forEach((f: ProjectFolderItem) => path.push({ id: f.id, name: f.name }));
    return path;
  }, [selectedCategory, selectedFolderId, foldersInSelectedCategory]);

  const folderFileCounts = useMemo(() => {
    if (selectedCategory === 'all' || selectedCategory === 'uncategorized') return {};
    const categoryFiles = filesByCategory[selectedCategory] || [];
    return buildFolderFileCounts(categoryFiles, foldersInSelectedCategory);
  }, [filesByCategory, selectedCategory, foldersInSelectedCategory]);

  const isImageFile = useCallback(
    (f: ProjectFile) => isFileGridImage(f),
    [],
  );

  const { imageFiles: gridImageFiles, nonImageFiles: gridNonImageFiles } = useMemo(
    () => partitionGridFiles(currentFiles, isImageFile, (f) => toGridFileFromClientLike(f)),
    [currentFiles, isImageFile],
  );

  const gridFolders = useMemo(
    () =>
      currentFolderChildren.map((folder: ProjectFolderItem) => ({
        id: folder.id,
        name: folder.name,
        fileCount: folderFileCounts[folder.id] ?? 0,
      })),
    [currentFolderChildren, folderFileCounts],
  );

  const showGridToggle =
    filesSection === 'active' &&
    (selectedCategory === 'pictures' || currentFiles.some(isImageFile));

  const projectFileById = useMemo(() => {
    const map = new Map<string, ProjectFile>();
    currentFiles.forEach((f) => map.set(f.id, f));
    return map;
  }, [currentFiles]);
  
  const handleSort = (column: 'uploaded_at' | 'name' | 'type') => {
    if (sortBy === column) {
      setSortOrder(sortOrder === 'asc' ? 'desc' : 'asc');
    } else {
      setSortBy(column);
      setSortOrder('asc');
    }
  };

  const iconFor = (f:ProjectFile)=>{
    const name = String(f.original_name||'');
    const ext = (name.includes('.')? name.split('.').pop() : '').toLowerCase();
    const ct = String(f.content_type||'').toLowerCase();
    const is = (x:string)=> ct.includes(x) || ext===x;
    if (is('pdf')) return { label:'PDF', color:'bg-red-500' };
    if (['xlsx','xls','csv'].includes(ext) || ct.includes('excel') || ct.includes('spreadsheet')) return { label:'XLS', color:'bg-green-600' };
    if (['doc','docx'].includes(ext) || ct.includes('word')) return { label:'DOC', color:'bg-blue-600' };
    if (['ppt','pptx'].includes(ext) || ct.includes('powerpoint')) return { label:'PPT', color:'bg-orange-500' };
    if (['zip','rar','7z'].includes(ext) || ct.includes('zip')) return { label:'ZIP', color:'bg-gray-700' };
    if (is('txt')) return { label:'TXT', color:'bg-gray-500' };
    return { label: (ext||'FILE').toUpperCase().slice(0,4), color:'bg-gray-600' };
  };

  const getFileType = (f: ProjectFile): 'image' | 'pdf' | 'excel' | 'other' => {
    const name = String(f.original_name || '');
    const ext = (name.includes('.') ? name.split('.').pop() : '').toLowerCase();
    const ct = String(f.content_type || '').toLowerCase();
    const is = (x: string) => ct.includes(x) || ext === x;
    
    if (f.is_image || ct.startsWith('image/')) return 'image';
    if (is('pdf')) return 'pdf';
    if (['xlsx', 'xls', 'csv'].includes(ext) || ct.includes('excel') || ct.includes('spreadsheet')) return 'excel';
    return 'other';
  };

  const handleFilePreview = async (f: ProjectFile) => {
    const fileType = getFileType(f);
    const name = f.original_name || f.file_object_id;
    
    try {
      // Prefer /preview (inline SAS / local-inline) so PDFs open in the viewer instead of forcing download.
      const r: any = await api('GET', withFileAccessToken(`/files/${f.file_object_id}/preview`));
      const url = String(r.preview_url || r.download_url || '');
      
      if (!url) {
        toast.error('Preview not available');
        return;
      }

      if (fileType === 'image') {
        await imageGallery.openImage(
          f,
          currentFiles,
          (file) => getFileType(file) === 'image',
          (file) => file.file_object_id,
          (file) => file.original_name || file.file_object_id,
        );
        return;
      } else if (fileType === 'pdf') {
        setPreviewPdf({ url, name, fileObjectId: f.file_object_id });
      } else if (fileType === 'excel') {
        // For Excel files, open in Office Online editor
        setPreviewExcel({ url, name });
      } else {
        // For other files, try to open in new tab
        window.open(url, '_blank');
      }
    } catch (_e) {
      toast.error('Preview not available');
    }
  };

  useEffect(() => {
    if (filesLibraryView !== 'browser' || !pendingPreviewFileId) return;
    const f = files.find((x) => x.id === pendingPreviewFileId);
    if (!f) return;
    void handleFilePreview(f);
    setPendingPreviewFileId(null);
  }, [filesLibraryView, pendingPreviewFileId, files]);

  const handleFileDownload = async (fileObjectId: string, filename?: string) => {
    try {
      await downloadStoredFile(fileObjectId, filename);
    } catch {
      toast.error('Download failed');
    }
  };

  const resolveUploadContext = useCallback(
    (targetCategory?: string | null, targetFolderId?: string | null) => {
      const category =
        targetCategory !== undefined
          ? targetCategory === 'uncategorized'
            ? null
            : targetCategory
          : selectedCategory === 'all' || selectedCategory === 'uncategorized'
            ? undefined
            : selectedCategory;

      const folderId =
        targetFolderId !== undefined
          ? targetFolderId
          : selectedCategory !== 'all' && selectedCategory !== 'uncategorized'
            ? selectedFolderId
            : null;

      return { category, folderId };
    },
    [selectedCategory, selectedFolderId]
  );

  const runQueuedUploads = async (
    pairs: { file: File; folder_id: string | null }[],
    category: string | null | undefined
  ) => {
    if (pairs.length === 0) return;
    if (rejectOversizedBatch(pairs)) return;

    const categoryIdForCheck =
      category === null || category === undefined || category === ''
        ? 'uncategorized'
        : String(category);
    if (!canWriteFiles || !isWriteCategoryAllowed(categoryIdForCheck)) {
      toast.error('You do not have permission to upload files to this category');
      return;
    }

    const newQueue = pairs.map((pair, idx) => ({
      id: `${Date.now()}-${idx}-${Math.random().toString(36).slice(2)}`,
      file: pair.file,
      progress: 0,
      status: 'pending' as const,
    }));
    setUploadQueue((prev) => [...prev, ...newQueue]);

    for (let i = 0; i < newQueue.length; i++) {
      const item = newQueue[i];
      const folderId = pairs[i].folder_id;
      try {
        setUploadQueue((prev) =>
          prev.map((u) => (u.id === item.id ? { ...u, status: 'uploading', progress: 0 } : u))
        );

        const contentType = item.file.type || 'application/octet-stream';
        const up: any = await api('POST', '/files/upload', {
          project_id: projectId,
          client_id: project?.client_id || null,
          employee_id: null,
          category_id: 'project-files',
          original_name: item.file.name,
          content_type: contentType,
        });

        await putFile(up.upload_url, item.file, contentType, (percent) => {
          setUploadQueue((prev) =>
            prev.map((u) => (u.id === item.id ? { ...u, progress: percent } : u))
          );
        });

        const conf: any = await api('POST', '/files/confirm', {
          key: up.key,
          size_bytes: item.file.size,
          checksum_sha256: 'na',
          content_type: item.file.type || 'application/octet-stream',
        });

        const params = new URLSearchParams({
          file_object_id: conf.id,
          category: category || '',
          original_name: item.file.name,
        });
        if (folderId) params.set('folder_id', folderId);
        await api('POST', `/projects/${projectId}/files?${params.toString()}`);

        setUploadQueue((prev) =>
          prev.map((u) =>
            u.id === item.id ? { ...u, status: 'success', progress: 100 } : u
          )
        );
      } catch (e: any) {
        setUploadQueue((prev) =>
          prev.map((u) =>
            u.id === item.id
              ? { ...u, status: 'error', error: e.message || 'Upload failed' }
              : u
          )
        );
      }
    }

    await onRefresh();
    setTimeout(() => {
      setUploadQueue((prev) => prev.filter((u) => !newQueue.find((nq) => nq.id === u.id)));
    }, 2000);
  };

  const uploadMultiple = async (
    fileList: File[],
    targetCategory?: string | null,
    targetFolderId?: string | null
  ) => {
    const { category, folderId } = resolveUploadContext(targetCategory, targetFolderId);

    const categoryIdForCheck =
      category === null || category === undefined || category === ''
        ? 'uncategorized'
        : String(category);
    if (!canWriteFiles || !isWriteCategoryAllowed(categoryIdForCheck)) {
      toast.error('You do not have permission to upload files to this category');
      return;
    }

    const pairs = fileList.map((file) => ({ file, folder_id: folderId }));
    await runQueuedUploads(pairs, category);
  };

  const uploadFolderTreeFromDrop = async (
    dt: DataTransfer,
    targetCategory?: string | null,
    targetFolderId?: string | null
  ) => {
    const { category, folderId: baseFolderId } = resolveUploadContext(targetCategory, targetFolderId);

    const categoryIdForCheck =
      category === null || category === undefined || category === ''
        ? 'uncategorized'
        : String(category);
    if (!canWriteFiles || !isWriteCategoryAllowed(categoryIdForCheck)) {
      toast.error('You do not have permission to upload files to this category');
      return;
    }

    if (!category || category === 'uncategorized') {
      toast.error('Choose a single file category (not "All files") to import folders');
      return;
    }

    const droppedFileCount = await countDroppedFiles(dt);
    if (rejectOversizedBatch(droppedFileCount)) return;

    const folderCache = new Map<string, string>();
    const cacheKey = (parentId: string | null, name: string) =>
      `${parentId ?? '__root__'}\n${name.trim()}`;

    for (const f of projectFolders) {
      if (f.category !== category) continue;
      folderCache.set(cacheKey(f.parent_id || null, f.name), f.id);
    }

    let createdDirCount = 0;

    const ensureFolder = async (rawName: string, parentId: string | null): Promise<string> => {
      const trimmed = rawName.trim();
      if (!trimmed) throw new Error('Invalid folder name');
      const key = cacheKey(parentId, trimmed);
      const existing = folderCache.get(key);
      if (existing) return existing;

      const res = await api<{ id: string }>('POST', `/projects/${projectId}/folders`, {
        name: trimmed,
        category,
        ...(parentId ? { parent_id: parentId } : {}),
      });
      createdDirCount++;
      folderCache.set(key, res.id);
      return res.id;
    };

    const pairs: { file: File; folder_id: string | null }[] = [];

    const walkDirectory = async (
      dir: FileSystemDirectoryEntry,
      parentFolderId: string | null
    ) => {
      const myId = await ensureFolder(dir.name, parentFolderId);
      const reader = dir.createReader();
      const entries = await readAllDirectoryEntries(reader);
      for (const ent of entries) {
        if (ent.isFile) {
          await new Promise<void>((resolve, reject) => {
            (ent as FileSystemFileEntry).file(
              (file) => {
                pairs.push({ file, folder_id: myId });
                resolve();
              },
              reject
            );
          });
        } else if (ent.isDirectory) {
          await walkDirectory(ent as FileSystemDirectoryEntry, myId);
        }
      }
    };

    const items = Array.from(dt.items || []);
    const hasWebkitEntry =
      items.length > 0 &&
      typeof (items[0] as DataTransferItem & { webkitGetAsEntry?: () => unknown }).webkitGetAsEntry ===
        'function';

    if (hasWebkitEntry) {
      try {
        for (const item of items) {
          const entry = (
            item as DataTransferItem & { webkitGetAsEntry?: () => FileSystemEntry | null }
          ).webkitGetAsEntry?.();
          if (!entry) continue;
          if (entry.isFile) {
            await new Promise<void>((resolve, reject) => {
              (entry as FileSystemFileEntry).file(
                (file) => {
                  pairs.push({ file, folder_id: baseFolderId });
                  resolve();
                },
                reject
              );
            });
          } else if (entry.isDirectory) {
            await walkDirectory(entry as FileSystemDirectoryEntry, baseFolderId);
          }
        }
      } catch (e) {
        console.warn('Folder entry walk failed, falling back to path list if available', e);
      }
    }

    if (pairs.length === 0) {
      const files = Array.from(dt.files || []);
      const sorted = [...files].sort((a, b) => {
        const pa = getWebkitRelativePath(a).split('/').filter(Boolean).length;
        const pb = getWebkitRelativePath(b).split('/').filter(Boolean).length;
        return pa - pb;
      });
      for (const file of sorted) {
        const rel = getWebkitRelativePath(file);
        if (!rel.includes('/')) {
          pairs.push({ file, folder_id: baseFolderId });
          continue;
        }
        const segments = rel.split('/').filter(Boolean);
        const fileName = segments.pop()!;
        let pid = baseFolderId;
        for (const seg of segments) {
          pid = await ensureFolder(seg, pid);
        }
        pairs.push({ file, folder_id: pid });
      }
    }

    if (pairs.length === 0 && createdDirCount === 0) {
      toast.error('Nothing to import');
      return;
    }

    if (pairs.length === 0 && createdDirCount > 0) {
      queryClient.invalidateQueries({ queryKey: ['project-folders', projectId] });
      await onRefresh();
      toast.success(createdDirCount === 1 ? 'Folder created' : `${createdDirCount} folders created`);
      return;
    }

    await runQueuedUploads(pairs, category);
    queryClient.invalidateQueries({ queryKey: ['project-folders', projectId] });
    const n = pairs.length;
    toast.success(n === 1 ? '1 file imported' : `${n} files imported`);
  };

  const uploadFromDrop = async (
    dt: DataTransfer,
    targetCategory?: string | null,
    targetFolderId?: string | null
  ) => {
    const tree = dropLooksLikeFolderTree(dt);
    const hasFiles = (dt.files?.length || 0) > 0;
    const emptyDirOnly = dataTransferMayContainDirectory(dt) && !hasFiles;

    if (tree || emptyDirOnly) {
      await uploadFolderTreeFromDrop(dt, targetCategory, targetFolderId);
      return;
    }

    if (hasFiles) {
      await uploadMultiple(Array.from(dt.files || []), targetCategory, targetFolderId);
    }
  };

  const handleMoveFileToFolder = async (fileId: string, folderId: string | null) => {
    const ids = fileSelection.resolveDragIds(fileId);
    const label = folderId
      ? projectFolders.find((folder) => folder.id === folderId)?.name
      : 'Root';
    await moveFilesToFolder(ids, folderId, label);
  };

  const handleCreateFolder = async () => {
    const name = newFolderName.trim();
    const category = newFolderCategory || selectedCategory;
    if (!name) return;
    if (category === 'all' || category === 'uncategorized' || !category) {
      toast.error('Select a category for the folder');
      return;
    }
    if (!canWriteFiles || !isWriteCategoryAllowed(category)) {
      toast.error('No permission to create folder in this category');
      return;
    }
    try {
      await api('POST', `/projects/${projectId}/folders`, {
        name,
        category,
        ...(newFolderParentId ? { parent_id: newFolderParentId } : {}),
      });
      setNewFolderName('');
      setNewFolderCategory('');
      setNewFolderParentId(null);
      setShowNewFolderModal(false);
      queryClient.invalidateQueries({ queryKey: ['project-folders', projectId] });
      await onRefresh();
      toast.success('Folder created');
    } catch (e: any) {
      toast.error(e?.message || 'Failed to create folder');
    }
  };

  const openNewFolderModal = (options?: { category?: string | null; parentFolderId?: string | null }) => {
    setNewFolderName('');
    const cat =
      options?.category !== undefined
        ? options.category
        : selectedCategory === 'all' || selectedCategory === 'uncategorized'
          ? null
          : selectedCategory;
    setNewFolderCategory(cat || '');
    setNewFolderParentId(options?.parentFolderId ?? null);
    setShowNewFolderModal(true);
  };

  const needsNewFolderCategoryPicker =
    !newFolderCategory ||
    selectedCategory === 'all' ||
    selectedCategory === 'uncategorized' ||
    filesLibraryView === 'home';

  const handleDeleteFolder = async (folderId: string) => {
    const result = await confirm({
      title: 'Delete folder',
      message: 'Delete this folder? It must be empty.',
      confirmText: 'Delete',
      cancelText: 'Cancel',
    });
    if (result !== 'confirm') return;
    try {
      await api('DELETE', `/projects/${projectId}/folders/${folderId}`);
      if (selectedFolderId === folderId) setSelectedFolderId(null);
      queryClient.invalidateQueries({ queryKey: ['project-folders', projectId] });
      await onRefresh();
      toast.success('Folder deleted');
    } catch (e: any) {
      toast.error(e?.message || 'Failed to delete folder');
    }
  };

  const handleMoveFolder = async (folderId: string, newParentId: string | null) => {
    if (!canWriteFiles) return;
    try {
      await api('PUT', `/projects/${projectId}/folders/${folderId}`, { parent_id: newParentId });
      setDraggedFolderId(null);
      queryClient.invalidateQueries({ queryKey: ['project-folders', projectId] });
      await onRefresh();
      toast.success('Folder moved');
    } catch (e: any) {
      setDraggedFolderId(null);
      toast.error(e?.message || 'Failed to move folder');
    }
  };

  const handleMoveFolderToCategory = async (folderId: string, categoryId: string) => {
    if (!canWriteFiles || !isWriteCategoryAllowed(categoryId)) {
      toast.error('You do not have permission to move folders to this category');
      return;
    }
    try {
      await api('PUT', `/projects/${projectId}/folders/${folderId}`, { category: categoryId });
      setDraggedFolderId(null);
      queryClient.invalidateQueries({ queryKey: ['project-folders', projectId] });
      await onRefresh();
      toast.success('Folder and its contents moved to category');
    } catch (e: any) {
      setDraggedFolderId(null);
      toast.error(e?.message || 'Failed to move folder');
    }
  };

  const handleDeleteFile = async (fileId: string) => {
    const file = files.find((f) => f.id === fileId);
    if (file?.fieldwork?.protected) {
      toast.error(
        'This file is evidence on a submitted or approved Fieldwork report and cannot be deleted from Files.'
      );
      return;
    }
    const result = await confirm({
      title: 'Delete file',
      message: file?.fieldwork?.photo_observation_id
        ? 'This image is linked to a Fieldwork report. Removing it from Files hides it in the library; the FileObject remains available to the report while the report is editable.'
        : 'Are you sure you want to remove this file from the project library?',
      confirmText: 'Delete',
      cancelText: 'Cancel',
    });
    if (result !== 'confirm') return;
    try {
      const cat = file?.category || 'uncategorized';
      if (!canWriteFiles || !isWriteCategoryAllowed(cat)) {
        toast.error('You do not have permission to delete files in this category');
        return;
      }
      await api('DELETE', `/projects/${projectId}/files/${fileId}`);
      await queryClient.invalidateQueries({ queryKey: ['projectDeletedFiles', projectId] });
      await onRefresh();
      toast.success('Removed from project');
    } catch (e: unknown) {
      toast.error(
        formatApiErrorDetail((e as ApiError)?.detail) ||
          (e instanceof Error ? e.message : null) ||
          'Failed to delete file'
      );
    }
  };

  const handleRenameFile = async (fileId: string, newName: string) => {
    const trimmed = (newName || '').trim();
    if (!trimmed) {
      toast.error('File name cannot be empty');
      return;
    }
    if (trimmed.length > 255) {
      toast.error('File name is too long');
      return;
    }
    const file = files.find(f => f.id === fileId);
    const cat = (file?.category || 'uncategorized');
    if (!canWriteFiles || !isWriteCategoryAllowed(cat)) {
      toast.error('You do not have permission to rename files in this category');
      return;
    }
    try {
      await api('PUT', `/projects/${projectId}/files/${fileId}`, { original_name: trimmed });
      setEditingFileNameId(null);
      setEditingFileNameValue('');
      await onRefresh();
      toast.success('File renamed');
    } catch (_e) {
      toast.error('Failed to rename file');
    }
  };

  const startEditingFileName = (f: ProjectFile) => {
    setEditingNotesFileId(null);
    setEditingNotesValue('');
    setEditingFileNameId(f.id);
    setEditingFileNameValue(f.original_name || f.file_object_id || '');
  };

  const canEditFileInCategory = (f: ProjectFile) => {
    const cat = f.category || 'uncategorized';
    return canWriteFiles && isWriteCategoryAllowed(cat);
  };

  const startEditingNotes = (f: ProjectFile) => {
    if (!canEditFileInCategory(f)) return;
    setEditingFileNameId(null);
    setEditingFileNameValue('');
    setEditingNotesFileId(f.id);
    setEditingNotesValue(f.notes ?? '');
  };

  const cancelEditingNotes = () => {
    setEditingNotesFileId(null);
    setEditingNotesValue('');
  };

  useEffect(() => {
    if (!editingNotesFileId) return;
    const id = window.requestAnimationFrame(() => {
      const el = editingNotesInputRef.current;
      if (!el) return;
      el.focus();
      const len = el.value.length;
      el.setSelectionRange(len, len);
    });
    return () => window.cancelAnimationFrame(id);
  }, [editingNotesFileId]);

  const handleSaveNotes = async () => {
    if (!editingNotesFileId || savingNotes) return;
    const file = files.find(f => f.id === editingNotesFileId);
    if (!file) return;
    if (!canEditFileInCategory(file)) {
      toast.error('You do not have permission to edit notes in this category');
      return;
    }
    const trimmed = editingNotesValue.trim();
    if (trimmed.length > 1000) {
      toast.error('Notes must be 1000 characters or fewer');
      return;
    }
    setSavingNotes(true);
    try {
      await api('PUT', `/projects/${projectId}/files/${editingNotesFileId}`, {
        notes: trimmed || null,
      });
      queryClient.setQueryData<ProjectFile[]>(['projectFiles', projectId], (old) =>
        (old ?? []).map(f =>
          f.id === editingNotesFileId ? { ...f, notes: trimmed || null } : f,
        ),
      );
      setEditingNotesFileId(null);
      setEditingNotesValue('');
      toast.success('Notes saved');
    } catch (_e) {
      toast.error('Failed to save notes');
    } finally {
      setSavingNotes(false);
    }
  };

  const openMoveLocationModal = (fileId: string) => {
    setMoveLocationFileId(fileId);
  };

  const moveLocationFile = useMemo(
    () => (moveLocationFileId ? files.find((f) => f.id === moveLocationFileId) ?? null : null),
    [files, moveLocationFileId],
  );

  const moveLocationInitialCategory = useMemo(() => {
    const fileCat = moveLocationFile?.category;
    if (fileCat && visibleCategories.some((c: { id: string }) => c.id === fileCat)) {
      return fileCat;
    }
    if (fileCat === undefined || fileCat === null || fileCat === '') return 'uncategorized';
    if (selectedCategory !== 'all' && selectedCategory !== 'uncategorized') return selectedCategory;
    return 'uncategorized';
  }, [moveLocationFile, visibleCategories, selectedCategory]);

  const fileLocationFolders = useMemo(
    () =>
      projectFolders.map((folder) => ({
        id: folder.id,
        name: folder.name,
        category: folder.category,
        parent_id: folder.parent_id,
      })),
    [projectFolders],
  );

  const homeRecentFiles = useMemo((): FilesLibraryHomeFile[] => {
    return getRecentFiles(files, 6, isReadCategoryAllowed).map((f) => {
      const cat = f.category || 'uncategorized';
      return {
        id: f.id,
        fileObjectId: f.file_object_id,
        name: f.original_name || f.file_object_id,
        categoryId: f.category,
        categoryName: categoryNameById[cat] || cat,
        folderId: f.folder_id,
        uploadedAt: f.uploaded_at,
        isImage: f.is_image,
        contentType: f.content_type,
        typeLabel: getFileTypeLabel(f),
      };
    });
  }, [files, isReadCategoryAllowed, categoryNameById]);

  const uploadFolderPathOptions = useMemo(
    () =>
      uploadDestinationCategory
        ? buildFolderPathOptionsForCategory(fileLocationFolders, uploadDestinationCategory)
        : [{ value: '', label: 'Root' }],
    [uploadDestinationCategory, fileLocationFolders],
  );

  const moveLocationSelectedCount = useMemo(() => {
    if (!moveLocationFileId) return 1;
    const ids = fileSelection.resolveDragIds(moveLocationFileId);
    return ids.length;
  }, [moveLocationFileId, fileSelection]);

  const handlePermanentDeleteFile = async (fileId: string) => {
    const result = await confirm({
      title: 'Delete permanently',
      message: 'Permanently delete this file from storage? This cannot be undone.',
      confirmText: 'Delete permanently',
      cancelText: 'Cancel',
    });
    if (result !== 'confirm') return;
    try {
      await api('DELETE', `/projects/${encodeURIComponent(projectId)}/files/deleted/${encodeURIComponent(fileId)}`);
      await refetchDeletedFiles();
      await onRefresh();
      toast.success('File permanently deleted');
    } catch (_e) {
      toast.error('Failed to delete file');
    }
  };

  const handleRestoreDeletedFile = async (fileId: string) => {
    try {
      await api('POST', `/projects/${encodeURIComponent(projectId)}/files/deleted/${encodeURIComponent(fileId)}/restore`);
      await refetchDeletedFiles();
      await onRefresh();
      toast.success('File restored to library');
    } catch (_e) {
      toast.error('Failed to restore file');
    }
  };

  const handlePurgeAllDeletedFiles = async () => {
    const count = Array.isArray(deletedFiles) ? deletedFiles.length : 0;
    if (count === 0 || purgingDeleted) return;
    const result = await confirm({
      title: 'Purge all deleted files',
      message: `Permanently delete all ${count} deleted file${count === 1 ? '' : 's'} from storage? Files still used as Fieldwork evidence will be skipped. This cannot be undone.`,
      confirmText: 'Purge all',
      cancelText: 'Cancel',
    });
    if (result !== 'confirm') return;
    setPurgingDeleted(true);
    try {
      const res = await api<{ purged: number; skipped: number; skipped_files?: Array<{ name?: string | null; detail?: string }> }>(
        'POST',
        `/projects/${encodeURIComponent(projectId)}/files/deleted/purge-all`,
      );
      await refetchDeletedFiles();
      await onRefresh();
      const purged = Number(res?.purged || 0);
      const skipped = Number(res?.skipped || 0);
      if (purged === 0 && skipped > 0) {
        const reason = res?.skipped_files?.[0]?.detail;
        toast.error(reason || `${skipped} file${skipped === 1 ? '' : 's'} could not be purged`);
      } else if (skipped > 0) {
        toast.success(`Purged ${purged} file${purged === 1 ? '' : 's'}. ${skipped} skipped (still linked to Fieldwork).`);
      } else {
        toast.success(purged === 1 ? '1 file permanently deleted' : `${purged} files permanently deleted`);
      }
    } catch (e) {
      toast.error(formatApiErrorDetail(e instanceof ApiError ? e.detail : e) || 'Failed to purge deleted files');
    } finally {
      setPurgingDeleted(false);
    }
  };


  const filesSectionTabs = isAdmin ? (
    <AppTabs
      tabs={[
        { key: 'active', label: 'Library' },
        { key: 'deleted', label: 'Deleted files' },
      ]}
      value={filesSection}
      onChange={(key) => setFilesSection(key as 'active' | 'deleted')}
    />
  ) : undefined;

  const moveCategoryOptions = useMemo(
    () => [
      { value: 'uncategorized', label: 'Uncategorized' },
      ...visibleCategories.map((cat: any) => ({ value: String(cat.id), label: String(cat.name) })),
    ],
    [visibleCategories],
  );

  const newFolderCategoryOptions = useMemo(
    () => [
      { value: '', label: 'Select category...' },
      ...writableCategories.map((cat: { id: string; name: string }) => ({
        value: String(cat.id),
        label: String(cat.name),
      })),
    ],
    [writableCategories],
  );

  const categoryColumnRef = useRef<HTMLDivElement>(null);
  const [categoryColumnHeight, setCategoryColumnHeight] = useState<number | undefined>(undefined);

  useLayoutEffect(() => {
    if (filesLibraryView !== 'browser') return;
    const el = categoryColumnRef.current;
    if (!el) return;
    const update = () => setCategoryColumnHeight(el.getBoundingClientRect().height);
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, [visibleCategories.length, filesSection, filesByCategory['uncategorized']?.length, filesLibraryView]);

  const deletedFilesBody =
    isAdmin && filesSection === 'deleted' ? (
          <div className="rounded-xl border border-amber-100 bg-amber-50/50 overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 border-b border-amber-100/80">
              <p className="text-sm text-amber-900">
                Same previews and downloads as the library. Restore returns the file to the project, or delete permanently to remove it from storage.
              </p>
              {Array.isArray(deletedFiles) && deletedFiles.length > 0 ? (
                <button
                  type="button"
                  onClick={() => void handlePurgeAllDeletedFiles()}
                  disabled={purgingDeleted}
                  className="shrink-0 px-3 py-1.5 rounded bg-red-600 text-white text-xs font-semibold hover:bg-red-700 disabled:opacity-50"
                >
                  {purgingDeleted ? 'Purging…' : `Purge all (${deletedFiles.length})`}
                </button>
              ) : null}
            </div>
            <div className={`${FILES_BROWSER_ROW_CLASS} min-h-[360px] bg-white`}>
              <div className="flex-1 overflow-y-auto p-4">
                {Array.isArray(deletedFiles) && deletedFiles.length > 0 ? (
                  <div className="overflow-x-auto rounded-lg border border-gray-200">
                    <table className="w-full">
                      <thead className="bg-gray-50 border-b">
                        <tr>
                          <th className="px-3 py-2 text-left text-xs font-semibold text-gray-700 w-12" aria-hidden />
                          <th className="px-3 py-2 text-left text-xs font-semibold text-gray-700">Name</th>
                          <th className="px-3 py-2 text-left text-xs font-semibold text-gray-700">Type</th>
                          <th className="px-3 py-2 text-left text-xs font-semibold text-gray-700">Category</th>
                          <th className="px-3 py-2 text-left text-xs font-semibold text-gray-700">Removed</th>
                          <th className="px-3 py-2 text-left text-xs font-semibold text-gray-700 w-52">Actions</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y">
                        {deletedFiles.map((df) => {
                          const icon = iconFor(df);
                          const isImg = df.is_image || String(df.content_type || '').startsWith('image/');
                          const name = df.original_name || df.file_object_id;
                          const pf = df as ProjectFile;
                          return (
                            <tr key={df.id} className="hover:bg-gray-50">
                              <td className="px-3 py-2">
                                {isImg ? (
                                  <button
                                    type="button"
                                    className="w-10 h-10 rounded-lg overflow-hidden bg-gray-100 flex-shrink-0 block"
                                    onClick={() => handleFilePreview(pf)}
                                    title="Preview"
                                  >
                                    <img
                                      src={withFileAccessToken(`/files/${df.file_object_id}/thumbnail?w=64`)}
                                      alt={name}
                                      className="w-full h-full object-cover"
                                    />
                                  </button>
                                ) : (
                                  <button
                                    type="button"
                                    className={`w-8 h-10 rounded-lg ${icon.color} text-white flex items-center justify-center text-xs font-extrabold`}
                                    onClick={() => handleFilePreview(pf)}
                                    title="Open / preview"
                                  >
                                    {icon.label}
                                  </button>
                                )}
                              </td>
                              <td className="px-3 py-2">
                                <button
                                  type="button"
                                  className="text-sm font-semibold text-left text-gray-900 truncate max-w-xs hover:text-brand-red"
                                  onClick={() => handleFilePreview(pf)}
                                >
                                  {name}
                                </button>
                              </td>
                              <td className="px-3 py-2 text-sm text-gray-600">{getFileTypeLabel(df)}</td>
                              <td className="px-3 py-2 text-sm text-gray-600">{df.category || '—'}</td>
                              <td className="px-3 py-2 text-sm text-gray-600">
                                {df.deleted_at ? formatDateTimeVancouver(df.deleted_at) : '—'}
                              </td>
                              <td className="px-3 py-2">
                                <div className="flex flex-wrap items-center gap-1">
                                  <AppListRowIconButton
                                    preset="download"
                                    label="Download"
                                    onClick={async () => {
                                      await handleFileDownload(df.file_object_id, df.original_name);
                                    }}
                                  />
                                  <button
                                    type="button"
                                    onClick={() => handleRestoreDeletedFile(df.id)}
                                    title="Restore to library"
                                    className="px-2 py-1 rounded bg-emerald-600 text-white text-xs font-semibold hover:bg-emerald-700"
                                  >
                                    Restore
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => handlePermanentDeleteFile(df.id)}
                                    title="Delete permanently"
                                    className="px-2 py-1 rounded border border-red-200 text-red-700 text-xs font-semibold hover:bg-red-50"
                                  >
                                    Purge
                                  </button>
                                </div>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                ) : designSystem ? (
                  <AppEmptyState
                    className="border-0 py-16 shadow-none"
                    title="No deleted files for this project."
                  />
                ) : (
                  <div className="flex flex-col items-center justify-center py-16 text-gray-600 text-sm">
                    <div className="text-2xl mb-2">📁</div>
                    <div>No deleted files for this project.</div>
                  </div>
                )}
              </div>
            </div>
          </div>
        ) : null;

  const activeFilesBrowserBody = (
        <div
          className={
            designSystem
              ? 'bg-white'
              : 'rounded-xl border bg-white'
          }
        >
          <div className={FILES_BROWSER_ROW_CLASS}>
            {/* Left Sidebar - Categories (height drives the card) */}
            <div
              ref={categoryColumnRef}
              className="flex w-64 shrink-0 flex-col self-start overflow-hidden rounded-bl-2xl border-r bg-gray-50"
            >
              <div className="shrink-0 border-b p-3">
                <div className="text-sm font-semibold text-gray-700">File Categories</div>
              </div>
            <nav
              className="max-h-[calc(100vh-280px)] overflow-y-auto overscroll-contain"
              aria-label="File categories"
            >
              <div className="divide-y divide-gray-200">
              {visibleCategories.map((cat: any) => {
                const count = filesByCategory[cat.id]?.length || 0;
                const canEditCategory = canWriteFiles && isWriteCategoryAllowed(String(cat.id));
                return (
                  <button
                    key={cat.id}
                    onClick={() => setSelectedCategory(cat.id)}
                    {...fileDropTargetProps('category')}
                    {...(canEditCategory
                      ? makeDropHandlers('category', cat.id, cat.name, async (e) => {
                          const dtCat = e.dataTransfer;
                          if (isInternalFileDrag(dtCat)) {
                            const folderId = e.dataTransfer.getData('application/x-project-folder-id');
                            if (folderId) {
                              await handleMoveFolderToCategory(folderId, cat.id);
                              return;
                            }
                            await handleDropFileIds(e, ids => moveFilesToCategory(ids, cat.id, cat.name));
                            return;
                          }
                          if (dropLooksLikeFolderTree(dtCat) || isExternalFileDrop(dtCat)) {
                            await uploadFromDrop(dtCat, cat.id, undefined);
                          }
                        })
                      : {})}
                    onDragOver={canEditCategory ? (e) => {
                      e.preventDefault();
                      setIsDragging(true);
                    } : undefined}
                    className={`w-full text-left px-3 py-1.5 hover:bg-white transition-colors ${
                      selectedCategory === cat.id ? 'bg-white border-l-4 border-l-brand-red font-semibold' : 'text-gray-700'
                    } ${dropTargetClass(isDropActive('category', cat.id), 'category')} ${!canEditCategory ? 'opacity-70' : ''}`}
                  >
                    <div className="flex items-center gap-2">
                      <span className="text-sm">{cat.icon || '📁'}</span>
                      <span className="text-sm">{cat.name}</span>
                      <span className="ml-auto text-xs text-gray-600">({count})</span>
                    </div>
                  </button>
                );
              })}
              {filesByCategory['uncategorized']?.length > 0 && (
                <button
                  onClick={() => setSelectedCategory('uncategorized')}
                  onDragOver={canWriteFiles ? (e) => { e.preventDefault(); e.stopPropagation(); setIsDragging(true); } : undefined}
                  onDragLeave={canWriteFiles ? (e) => { e.preventDefault(); setIsDragging(false); } : undefined}
                  onDrop={canWriteFiles ? async (e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    setIsDragging(false);
                    const dtUnc = e.dataTransfer;
                    if (isInternalFileDrag(dtUnc)) {
                      const folderId = e.dataTransfer.getData('application/x-project-folder-id');
                      if (folderId) {
                        toast('Folders must stay in a category; drop on a category instead.');
                        return;
                      }
                      await handleDropFileIds(e, ids => moveFilesToCategory(ids, 'uncategorized', 'Uncategorized'));
                      return;
                    }
                    if (dropLooksLikeFolderTree(dtUnc) || isExternalFileDrop(dtUnc)) {
                      await uploadFromDrop(dtUnc, 'uncategorized', undefined);
                    }
                  } : undefined}
                  className={`w-full text-left px-3 py-1.5 hover:bg-white transition-colors ${
                    selectedCategory === 'uncategorized' ? 'bg-white border-l-4 border-l-brand-red font-semibold' : 'text-gray-700'
                  } ${dropTargetClass(isDropActive('category', 'uncategorized'), 'category')}`}
                >
                  <div className="flex items-center gap-2">
                    <span className="text-sm">📦</span>
                    <span className="text-sm">Uncategorized</span>
                    <span className="ml-auto text-xs text-gray-600">({filesByCategory['uncategorized']?.length || 0})</span>
                  </div>
                </button>
              )}
              <button
                onClick={() => setSelectedCategory('all')}
                className={`w-full text-left px-3 py-1.5 hover:bg-white transition-colors ${
                  selectedCategory === 'all' ? 'bg-white border-l-4 border-l-brand-red font-semibold' : 'text-gray-700'
                }`}
              >
                <div className="flex items-center gap-2">
                  <span className="text-sm">📁</span>
                  <span className="text-sm">All Files</span>
                  <span className="ml-auto text-xs text-gray-600">({filesByCategory['all']?.length || 0})</span>
                </div>
              </button>
              </div>
            </nav>
          </div>

          {/* Right Content Area — same height as category column */}
          <div 
            className={`relative flex-1 min-h-0 min-w-0 overflow-y-auto p-4 ${dropTargetClass(
              selectedCategory !== 'all' && selectedCategory !== 'uncategorized' && isDropActive('root', selectedCategory),
              'root',
            )}`}
            style={
              categoryColumnHeight != null
                ? { height: categoryColumnHeight, maxHeight: categoryColumnHeight }
                : undefined
            }
            {...osFileDrop.bind}
            onDragOver={canWriteFiles ? (e) => {
              e.preventDefault();
              if (isInternalFileDrag(e.dataTransfer) || isOsFileDrag(e.dataTransfer)) {
                setIsDragging(true);
              }
              if (isOverNestedFileDropTarget(e)) return;
              if (isOsFileDrag(e.dataTransfer)) {
                const openFolder = selectedFolderId
                  ? projectFolders.find((folder) => folder.id === selectedFolderId)
                  : undefined;
                const label = openFolder
                  ? openFolder.name
                  : selectedCategory === 'uncategorized' || selectedCategory === 'all'
                    ? 'Uncategorized'
                    : visibleCategories.find((c: { id: string }) => c.id === selectedCategory)?.name || 'Files';
                setDropTarget({
                  kind: openFolder ? 'folder' : 'category',
                  id: openFolder ? openFolder.id : selectedCategory,
                  label,
                });
                return;
              }
              if (
                selectedCategory !== 'all' &&
                selectedCategory !== 'uncategorized' &&
                isInternalFileDrag(e.dataTransfer)
              ) {
                setDropTarget({ kind: 'root', id: selectedCategory, label: 'Root' });
              }
            } : undefined}
            onDragLeave={canWriteFiles ? (e) => {
              leaveContainerDragLeave(e, () => {
                setIsDragging(false);
                clearDropTarget();
              });
            } : undefined}
            onDrop={canWriteFiles ? async (e) => {
              e.preventDefault();
              e.stopPropagation();
              setIsDragging(false);
              clearDropTarget();
              const dtMain = e.dataTransfer;
              if (isInternalFileDrag(dtMain)) {
                if (selectedCategory !== 'all' && selectedCategory !== 'uncategorized') {
                  await handleDropFileIds(e, ids => moveFilesToFolder(ids, null, 'Root'));
                }
                return;
              }
              if (dropLooksLikeFolderTree(dtMain) || isExternalFileDrop(dtMain)) {
                const category =
                  selectedCategory === 'all'
                    ? undefined
                    : selectedCategory === 'uncategorized'
                      ? null
                      : selectedCategory;
                await uploadFromDrop(dtMain, category, selectedFolderId || undefined);
              }
            } : undefined}
          >
            <OsFileDropOverlay active={osFileDrop.active} />
            <div className="mb-3 flex flex-wrap items-center gap-2">
              {designSystem ? (
                <AppButton type="button" variant="ghost" size="sm" onClick={openFilesHome}>
                  ← Files Home
                </AppButton>
              ) : (
                <button
                  type="button"
                  onClick={openFilesHome}
                  className="text-sm text-brand-red hover:underline font-semibold"
                >
                  ← Files Home
                </button>
              )}
              <span className="text-sm text-gray-600 hidden sm:inline">
                Files Home
                {selectedCategory !== 'all' ? (
                  <>
                    {' '}
                    /{' '}
                    <span className="text-gray-700 font-semibold">
                      {selectedCategory === 'uncategorized'
                        ? 'Uncategorized'
                        : visibleCategories.find((c: { id: string }) => c.id === selectedCategory)?.name || selectedCategory}
                    </span>
                  </>
                ) : null}
              </span>
            </div>
            <div className="mb-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
              <div className="flex items-center gap-3 flex-1 min-w-0">
                {designSystem ? (
                  <AppInput
                    className="flex-1 max-w-sm"
                    value={fileSearchQuery}
                    onChange={(e) => setFileSearchQuery(e.target.value)}
                    placeholder="Search by file name..."
                    fieldHint="Search\n\nFilter the file list by name in the current category or folder."
                  />
                ) : (
                <div className="relative flex-1 max-w-sm">
                  <span className="absolute left-2.5 top-1/2 -translate-y-1/2 text-gray-600 pointer-events-none">
                    <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" /></svg>
                  </span>
                  <input
                    type="text"
                    value={fileSearchQuery}
                    onChange={(e) => setFileSearchQuery(e.target.value)}
                    placeholder="Search by file name..."
                    className="w-full pl-8 pr-3 py-1.5 text-sm border border-gray-300 rounded-lg focus:outline-none focus:ring-1 focus:ring-brand-red focus:border-brand-red"
                  />
                  {fileSearchQuery && (
                    <button
                      type="button"
                      onClick={() => setFileSearchQuery('')}
                      className="absolute right-2 top-1/2 -translate-y-1/2 text-gray-600 hover:text-gray-600"
                      aria-label="Clear search"
                    >
                      <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" /></svg>
                    </button>
                  )}
                </div>
                )}
                <div className="text-sm font-semibold text-gray-700 whitespace-nowrap">
                  {selectedCategory === 'all' ? 'All Files' : 
                   selectedCategory === 'uncategorized' ? 'Uncategorized' :
                   visibleCategories.find((c: any) => c.id === selectedCategory)?.name || 'Files'}
                  <span className="ml-1 text-gray-600">({currentFiles.length})</span>
                </div>
                {needsClassificationCount > 0 ? (
                  <AppButton
                    type="button"
                    variant={needsClassificationOnly ? 'primary' : 'secondary'}
                    size="sm"
                    onClick={() => setNeedsClassificationOnly((v) => !v)}
                    title="Show R&M technical photos that still need a Fieldwork phrase"
                  >
                    Needs Classification ({needsClassificationCount})
                  </AppButton>
                ) : null}
              </div>
              <div className="flex items-center gap-2 flex-shrink-0">
                <FileViewModeToolbar
                  viewMode={viewMode}
                  tileSize={tileSize}
                  showGridToggle={showGridToggle}
                  onViewModeChange={setViewMode}
                  onTileSizeChange={setTileSize}
                />
              {canWriteFiles && (
                <>
                  {designSystem ? (
                    <>
                      <AppButton
                        type="button"
                        variant="secondary"
                        size="sm"
                        onClick={() =>
                          openNewFolderModal({
                            category:
                              selectedCategory === 'all' || selectedCategory === 'uncategorized'
                                ? null
                                : selectedCategory,
                            parentFolderId: selectedFolderId,
                          })
                        }
                        title={selectedCategory !== 'all' && selectedCategory !== 'uncategorized' ? (selectedFolderId ? 'Create a subfolder inside the current folder' : 'Create a folder at the category root') : 'Create subfolder (choose category in modal)'}
                      >
                        {selectedFolderId ? 'Add subfolder' : 'Add folder'}
                      </AppButton>
                      <AppButton type="button" size="sm" onClick={() => openUploadModal('current-location')}>
                        + Upload File
                      </AppButton>
                    </>
                  ) : (
                    <>
                  <button
                    onClick={() =>
                      openNewFolderModal({
                        category:
                          selectedCategory === 'all' || selectedCategory === 'uncategorized'
                            ? null
                            : selectedCategory,
                        parentFolderId: selectedFolderId,
                      })
                    }
                    className="px-2 py-1.5 rounded border border-gray-300 bg-white text-gray-700 text-sm font-semibold hover:bg-gray-50 flex items-center gap-1"
                    title={selectedCategory !== 'all' && selectedCategory !== 'uncategorized' ? (selectedFolderId ? 'Create a subfolder inside the current folder' : 'Create a folder at the category root') : 'Create subfolder (choose category in modal)'}
                  >
                    <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 13h6m-3-3v6m-10 1V7a2 2 0 012-2h6l2 2h6a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2z" /></svg>
                    {selectedFolderId ? 'Add subfolder' : 'Add folder'}
                  </button>
                  <button
                    onClick={() => openUploadModal('current-location')}
                    className="px-2 py-1.5 rounded bg-brand-red text-white text-sm font-semibold"
                  >
                    + Upload File
                  </button>
                    </>
                  )}
                </>
              )}
              </div>
            </div>

            {/* Location: breadcrumb only (hierarchy of current path) */}
            {selectedCategory !== 'all' && selectedCategory !== 'uncategorized' && (
              <div className="mb-3 flex flex-wrap items-center gap-1">
                <span className="text-sm text-gray-600">Location:</span>
                {locationBreadcrumb.map((item, index) => (
                  <span key={item.id ?? 'root'} className="inline-flex items-center gap-1">
                    {index > 0 && <span className="text-gray-600 text-sm">/</span>}
                    <button
                      type="button"
                      onClick={() => setSelectedFolderId(item.id)}
                      className={`px-2 py-1 rounded text-sm font-semibold truncate max-w-[140px] ${item.id === selectedFolderId ? 'bg-brand-red text-white' : 'bg-gray-100 text-gray-700 hover:bg-gray-200'}`}
                    >
                      {item.name}
                    </button>
                  </span>
                ))}
              </div>
            )}

            {showNewFolderModal && !designSystem && (
              <OverlayPortal><div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50" onClick={() => setShowNewFolderModal(false)}>
                <div className="bg-white rounded-lg shadow-xl p-4 max-w-sm w-full mx-4" onClick={e => e.stopPropagation()}>
                  <h3 className="text-sm font-semibold mb-2">{newFolderParentId ? 'New subfolder' : 'New folder'}</h3>
                  {newFolderParentId && newFolderCategory && (
                    <p className="text-sm text-gray-600 mb-3">
                      Creating inside{' '}
                      <span className="font-semibold text-gray-900">
                        {projectFolders.find((f: ProjectFolderItem) => f.id === newFolderParentId)?.name ?? 'folder'}
                      </span>
                    </p>
                  )}
                  {needsNewFolderCategoryPicker && (
                    <div className="mb-3">
                      <label className="block text-sm font-semibold text-gray-700 mb-1">Category</label>
                      <select
                        value={newFolderCategory}
                        onChange={e => setNewFolderCategory(e.target.value)}
                        className="w-full border rounded px-3 py-2 text-sm"
                      >
                        {newFolderCategoryOptions.map((opt) => (
                          <option key={opt.value} value={opt.value}>{opt.label}</option>
                        ))}
                      </select>
                    </div>
                  )}
                  <div className="mb-3">
                    <label className="block text-sm font-semibold text-gray-700 mb-1">Folder name</label>
                    <input
                      type="text"
                      value={newFolderName}
                      onChange={e => setNewFolderName(e.target.value)}
                      placeholder="Folder name"
                      className="w-full border rounded px-3 py-2 text-sm"
                      onKeyDown={e => { if (e.key === 'Enter') handleCreateFolder(); if (e.key === 'Escape') setShowNewFolderModal(false); }}
                    />
                  </div>
                  <div className="flex justify-end gap-2">
                    <button onClick={() => setShowNewFolderModal(false)} className="px-3 py-1.5 text-sm rounded border">Cancel</button>
                    <button
                      onClick={handleCreateFolder}
                      disabled={!newFolderName.trim() || (needsNewFolderCategoryPicker && !newFolderCategory)}
                      className="px-3 py-1.5 text-sm rounded bg-brand-red text-white disabled:opacity-50"
                    >
                      Create
                    </button>
                  </div>
                </div>
              </div></OverlayPortal>
            )}

            <div className="rounded-lg border overflow-hidden bg-white">
              <FileListDropHint dropTarget={dropTarget} />
              {canSelectInCurrentView ? (
                <FileListSelectionBar
                  selectedCount={fileSelection.selectedCount}
                  visibleCount={visibleFileIds.length}
                  onSelectAll={() => fileSelection.selectAll(visibleFileIds)}
                  onClear={() => fileSelection.clear()}
                  onDeleteSelected={handleBulkDeleteSelected}
                  onDownloadSelected={() => void handleBulkDownloadSelected()}
                  deleting={bulkDeleting}
                  downloading={bulkDownloading}
                />
              ) : null}
              {(selectedCategory !== 'all' && selectedCategory !== 'uncategorized' && (currentParentFolderId !== null || currentFolderChildren.length > 0 || currentFiles.length > 0)) || (selectedCategory === 'all' || selectedCategory === 'uncategorized') && currentFiles.length > 0 ? (
                viewMode === 'grid' ? (
                  <FileImageGrid
                    folders={gridFolders}
                    files={gridImageFiles}
                    tileSize={tileSize}
                    selectedIds={fileSelection.selectedIds}
                    canSelect={canSelectInCurrentView}
                    canWrite={canWriteFiles}
                    showParentTile={
                      selectedCategory !== 'all' &&
                      selectedCategory !== 'uncategorized' &&
                      currentParentFolderId !== null
                    }
                    onParentNavigate={() => setSelectedFolderId(currentParentFolderId)}
                    onOpenFolder={(folderId) => setSelectedFolderId(folderId)}
                    onPreviewFile={(file) => {
                      const original = projectFileById.get(file.id);
                      if (original) void handleFilePreview(original);
                    }}
                    onSelectFile={(fileId, shiftKey) => {
                      if (shiftKey) fileSelection.toggleRange(fileId, visibleFileIds);
                      else fileSelection.toggle(fileId);
                    }}
                    onFileDragStart={(e, fileId) => startFileDrag(e, fileId)}
                    onFileDragEnd={endFileDrag}
                    onFolderDragStart={(e, folderId) => {
                      e.dataTransfer.setData('application/x-project-folder-id', folderId);
                      e.dataTransfer.effectAllowed = 'move';
                      setDraggedFolderId(folderId);
                    }}
                    onFolderDragEnd={() => setDraggedFolderId(null)}
                    makeFolderDropHandlers={(folderId, folderName) => {
                      const handlers =
                        canWriteFiles && isWriteCategoryAllowed(selectedCategory)
                          ? makeDropHandlers('folder', folderId, folderName, async (e) => {
                              const dt = e.dataTransfer;
                              if (isInternalFileDrag(dt)) {
                                await handleDropFileIds(e, (ids) =>
                                  moveFilesToFolder(ids, folderId, folderName),
                                );
                                return;
                              }
                              if (dropLooksLikeFolderTree(dt) || isExternalFileDrop(dt)) {
                                await uploadFromDrop(dt, selectedCategory, folderId);
                              }
                            })
                          : {};
                      return {
                        ...handlers,
                        isDropActive: isDropActive('folder', folderId),
                      };
                    }}
                    renderFileActions={(file) => {
                      const original = projectFileById.get(file.id);
                      if (!original || !canWriteFiles) return null;
                      if (file.needsClassification) {
                        return (
                          <AppButton
                            type="button"
                            size="sm"
                            variant="secondary"
                            className="!bg-white/95 shadow-sm"
                            onClick={(e) => {
                              e.stopPropagation();
                              setClassifyTarget(original);
                            }}
                          >
                            Classify
                          </AppButton>
                        );
                      }
                      return null;
                    }}
                    renderFolderActions={(folder) =>
                      canWriteFiles ? (
                        <AppListRowIconButton
                          preset="delete"
                          label="Delete folder"
                          onClick={(e) => {
                            e.stopPropagation();
                            handleDeleteFolder(folder.id);
                          }}
                        />
                      ) : null
                    }
                    nonImageSection={
                      gridNonImageFiles.length > 0 ? (
                        <FileGridNonImageList>
                          <div className="overflow-x-auto rounded-lg border border-gray-200">
                            <table className="w-full">
                              <tbody className="divide-y">
                                {gridNonImageFiles.map((f) => {
                                  const icon = iconFor(f);
                                  const name = f.original_name || f.file_object_id;
                                  return (
                                    <tr key={f.id} className="hover:bg-gray-50">
                                      <td className="px-3 py-2">
                                        <div
                                          className={`w-8 h-10 rounded-lg ${icon.color} text-white flex items-center justify-center text-xs font-extrabold cursor-pointer`}
                                          onClick={() => handleFilePreview(f)}
                                        >
                                          {icon.label}
                                        </div>
                                      </td>
                                      <td className="px-3 py-2">
                                        <button
                                          type="button"
                                          className="text-sm font-semibold truncate max-w-xs text-left"
                                          onClick={() => handleFilePreview(f)}
                                        >
                                          {name}
                                        </button>
                                      </td>
                                      <td className="px-3 py-2 text-sm text-gray-600">{getFileTypeLabel(f)}</td>
                                    </tr>
                                  );
                                })}
                              </tbody>
                            </table>
                          </div>
                        </FileGridNonImageList>
                      ) : undefined
                    }
                    emptyMessage="No images in this view."
                  />
                ) : (
                <div className="overflow-x-auto">
                  <table className="w-full">
                    <thead className="bg-gray-50 border-b">
                      <tr>
                        {canSelectInCurrentView ? (
                          <th className="px-2 py-2 w-8">
                            <AppCheckboxControl
                              checked={allVisibleSelected}
                              aria-label={allVisibleSelected ? 'Deselect all files' : 'Select all files'}
                              onChange={(checked) => {
                                if (checked) fileSelection.selectAll(visibleFileIds);
                                else fileSelection.clear();
                              }}
                            />
                          </th>
                        ) : null}
                        <th className="px-3 py-2 text-left text-xs font-semibold text-gray-700 w-12"></th>
                        <th 
                          className="px-3 py-2 text-left text-xs font-semibold text-gray-700 cursor-pointer hover:bg-gray-100 select-none whitespace-nowrap"
                          onClick={() => handleSort('name')}
                        >
                          <div className="flex items-center gap-1">
                            Name
                            {sortBy === 'name' && (
                              <span className="text-sm">{sortOrder === 'asc' ? '↑' : '↓'}</span>
                            )}
                          </div>
                        </th>
                        <th className="w-full min-w-[8rem] px-3 py-2 text-left text-xs font-semibold text-gray-700 whitespace-nowrap">
                          Notes
                        </th>
                        <th 
                          className="px-3 py-2 text-left text-xs font-semibold text-gray-700 cursor-pointer hover:bg-gray-100 select-none whitespace-nowrap"
                          onClick={() => handleSort('type')}
                        >
                          <div className="flex items-center gap-1">
                            Type
                            {sortBy === 'type' && (
                              <span className="text-sm">{sortOrder === 'asc' ? '↑' : '↓'}</span>
                            )}
                          </div>
                        </th>
                        <th 
                          className="px-3 py-2 text-left text-xs font-semibold text-gray-700 cursor-pointer hover:bg-gray-100 select-none whitespace-nowrap"
                          onClick={() => handleSort('uploaded_at')}
                        >
                          <div className="flex items-center gap-1">
                            Upload Date
                            {sortBy === 'uploaded_at' && (
                              <span className="text-sm">{sortOrder === 'asc' ? '↑' : '↓'}</span>
                            )}
                          </div>
                        </th>
                        <th className="w-[1%] whitespace-nowrap px-3 py-2 text-right text-xs font-semibold text-gray-700">Actions</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y">
                      {/* Up one level - when inside a folder */}
                      {selectedCategory !== 'all' && selectedCategory !== 'uncategorized' && currentParentFolderId !== null && (
                        <tr
                          className="hover:bg-gray-50 cursor-pointer bg-gray-50/50"
                          onClick={() => setSelectedFolderId(currentParentFolderId)}
                        >
                          {canSelectInCurrentView ? <td className="px-2 py-2" /> : null}
                          <td className="px-3 py-2">
                            <div className="w-8 h-10 rounded-lg bg-amber-100 text-amber-700 flex items-center justify-center">
                              <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M3 10h10a8 8 0 018 8v2M3 10l6 6m-6-6l6-6" /></svg>
                            </div>
                          </td>
                          <td className="px-3 py-2">
                            <div className="text-sm font-semibold text-gray-600">..</div>
                          </td>
                          <td className="px-3 py-2 text-sm text-gray-600">—</td>
                          <td className="px-3 py-2 text-sm text-gray-600">—</td>
                          <td className="px-3 py-2 text-sm text-gray-600">—</td>
                          <td className="px-3 py-2"></td>
                        </tr>
                      )}
                      {/* Folders first (Windows-style) */}
                      {selectedCategory !== 'all' && selectedCategory !== 'uncategorized' && currentFolderChildren.map((folder: ProjectFolderItem) => (
                        <tr
                          key={folder.id}
                          {...fileDropTargetProps('folder')}
                          draggable={canWriteFiles}
                          onDragStart={canWriteFiles ? (e) => {
                            e.dataTransfer.setData('application/x-project-folder-id', folder.id);
                            e.dataTransfer.effectAllowed = 'move';
                            setDraggedFolderId(folder.id);
                          } : undefined}
                          onDragEnd={() => setDraggedFolderId(null)}
                          {...(canWriteFiles && isWriteCategoryAllowed(selectedCategory)
                            ? makeDropHandlers('folder', folder.id, folder.name, async (e) => {
                                const dt = e.dataTransfer;
                                if (isInternalFileDrag(dt)) {
                                  await handleDropFileIds(e, ids =>
                                    moveFilesToFolder(ids, folder.id, folder.name),
                                  );
                                  return;
                                }
                                if (dropLooksLikeFolderTree(dt) || isExternalFileDrop(dt)) {
                                  await uploadFromDrop(dt, selectedCategory, folder.id);
                                }
                              })
                            : {})}
                          className={uiCx(
                            'hover:bg-gray-50',
                            canWriteFiles ? 'cursor-grab active:cursor-grabbing' : 'cursor-pointer',
                            draggedFolderId === folder.id ? 'opacity-50' : '',
                            dropTargetClass(isDropActive('folder', folder.id), 'folder'),
                          )}
                          onClick={() => setSelectedFolderId(folder.id)}
                        >
                          {canSelectInCurrentView ? <td className="px-2 py-2" /> : null}
                          <td className="px-3 py-2">
                            <div className="w-8 h-10 rounded-lg bg-amber-100 text-amber-700 flex items-center justify-center flex-shrink-0">
                              <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M3 7v10a2 2 0 002 2h14a2 2 0 002-2V9a2 2 0 00-2-2h-6l-2-2H5a2 2 0 00-2 2z" /></svg>
                            </div>
                          </td>
                          <td className="px-3 py-2">
                            <div className="flex max-w-xs items-center gap-2">
                              <span className="truncate text-sm font-semibold">{folder.name}</span>
                              <span className="ml-auto shrink-0 text-xs font-normal text-gray-600">
                                ({folderFileCounts[folder.id] ?? 0})
                              </span>
                            </div>
                          </td>
                          <td className="px-3 py-2 text-sm text-gray-600">—</td>
                          <td className="px-3 py-2 text-sm text-gray-600">Folder</td>
                          <td className="px-3 py-2 text-sm text-gray-600">—</td>
                          <td className="px-3 py-2 text-right" onClick={e => e.stopPropagation()}>
                            {canWriteFiles && (
                              <div className="flex items-center justify-end">
                                {designSystem ? (
                                <AppListRowIconButton
                                  preset="delete"
                                  label="Delete folder"
                                  onClick={(e) => { e.stopPropagation(); handleDeleteFolder(folder.id); }}
                                />
                              ) : (
                              <button
                                type="button"
                                onClick={(e) => { e.stopPropagation(); handleDeleteFolder(folder.id); }}
                                className="p-1 rounded hover:bg-red-50 text-red-600 text-sm"
                                title="Delete folder"
                              >
                                🗑️
                              </button>
                              )}
                              </div>
                            )}
                          </td>
                        </tr>
                      ))}
                      {/* Files */}
                      {currentFiles.map((f) => {
                        const icon = iconFor(f);
                        const isImg = f.is_image || String(f.content_type || '').startsWith('image/');
                        const name = f.original_name || f.file_object_id;
                        
                        return (
                          <tr
                            key={f.id}
                            draggable={canWriteFiles && editingFileNameId !== f.id && editingNotesFileId !== f.id}
                            onDragStart={(e) => startFileDrag(e, f.id)}
                            onDragEnd={endFileDrag}
                            className={uiCx(
                              'hover:bg-gray-50',
                              canWriteFiles && editingFileNameId !== f.id && editingNotesFileId !== f.id ? 'cursor-move' : '',
                              fileSelection.isSelected(f.id) ? 'bg-brand-red/5' : '',
                            )}
                          >
                            {canSelectInCurrentView ? (
                              <td className="px-2 py-2 align-middle" onClick={e => e.stopPropagation()}>
                                <AppCheckboxControl
                                  checked={fileSelection.isSelected(f.id)}
                                  aria-label={`Select ${name}`}
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    if (e.shiftKey) fileSelection.toggleRange(f.id, visibleFileIds);
                                    else fileSelection.toggle(f.id);
                                  }}
                                />
                              </td>
                            ) : null}
                            <td className="px-3 py-2 align-middle">
                              {isImg ? (
                                <div 
                                  className="w-10 h-10 rounded-lg overflow-hidden bg-gray-100 cursor-pointer flex-shrink-0"
                                  onClick={() => handleFilePreview(f)}
                                >
                                  <img 
                                    src={withFileAccessToken(`/files/${f.file_object_id}/thumbnail?w=64`)}
                                    alt={name}
                                    className="w-full h-full object-cover"
                                  />
                                </div>
                              ) : (
                                <div 
                                  className={`w-8 h-10 rounded-lg ${icon.color} text-white flex items-center justify-center text-xs font-extrabold select-none flex-shrink-0 cursor-pointer`}
                                  onClick={() => handleFilePreview(f)}
                                >
                                  {icon.label}
                                </div>
                              )}
                            </td>
                            <td 
                              className="px-3 py-2 align-middle"
                              onClick={(e) => { if (editingFileNameId !== f.id) { e.stopPropagation(); handleFilePreview(f); } }}
                            >
                              {editingFileNameId === f.id ? (
                                <div className="flex items-center gap-1" onClick={e => e.stopPropagation()}>
                                  {designSystem ? (
                                    <>
                                      <AppInput
                                        className="max-w-xs flex-1"
                                        value={editingFileNameValue}
                                        onChange={e => setEditingFileNameValue(e.target.value)}
                                        onKeyDown={e => {
                                          if (e.key === 'Enter') handleRenameFile(f.id, editingFileNameValue);
                                          if (e.key === 'Escape') { setEditingFileNameId(null); setEditingFileNameValue(''); }
                                        }}
                                        autoFocus
                                      />
                                      <AppButton variant="ghost" size="sm" type="button" onClick={() => handleRenameFile(f.id, editingFileNameValue)}>
                                        Save
                                      </AppButton>
                                      <AppButton variant="ghost" size="sm" type="button" onClick={() => { setEditingFileNameId(null); setEditingFileNameValue(''); }}>
                                        Cancel
                                      </AppButton>
                                    </>
                                  ) : (
                                    <>
                                  <input
                                    type="text"
                                    value={editingFileNameValue}
                                    onChange={e => setEditingFileNameValue(e.target.value)}
                                    onKeyDown={e => {
                                      if (e.key === 'Enter') handleRenameFile(f.id, editingFileNameValue);
                                      if (e.key === 'Escape') { setEditingFileNameId(null); setEditingFileNameValue(''); }
                                    }}
                                    className="text-sm font-semibold border rounded px-2 py-1 max-w-xs flex-1"
                                    autoFocus
                                  />
                                  <button
                                    onClick={() => handleRenameFile(f.id, editingFileNameValue)}
                                    title="Save"
                                    className="p-1 rounded hover:bg-green-100 text-green-700 text-sm"
                                  >
                                    Save
                                  </button>
                                  <button
                                    onClick={() => { setEditingFileNameId(null); setEditingFileNameValue(''); }}
                                    title="Cancel"
                                    className="p-1 rounded hover:bg-gray-100 text-sm"
                                  >
                                    Cancel
                                  </button>
                                    </>
                                  )}
                                </div>
                              ) : (
                                <div className="flex items-center gap-1 whitespace-nowrap">
                                  <div className="max-w-[28rem] truncate text-sm font-semibold leading-5 cursor-pointer" title={name}>{name}</div>
                                  {canWriteFiles && (
                                    <AppHeroEditButton
                                      title="Rename"
                                      onClick={(e) => { e.stopPropagation(); startEditingFileName(f); }}
                                      className="shrink-0"
                                    />
                                  )}
                                </div>
                              )}
                            </td>
                            <td
                              className="w-full min-w-0 px-3 py-2 align-middle"
                              onClick={(e) => e.stopPropagation()}
                            >
                              {editingNotesFileId === f.id ? (
                                <div
                                  className="flex min-w-[16rem] max-w-full items-center gap-1"
                                  onClick={(e) => e.stopPropagation()}
                                  onMouseDown={(e) => e.stopPropagation()}
                                >
                                  <input
                                    ref={editingNotesInputRef}
                                    type="text"
                                    value={editingNotesValue}
                                    onChange={(e) => setEditingNotesValue(e.target.value)}
                                    onKeyDown={(e) => {
                                      if (e.key === 'Enter') void handleSaveNotes();
                                      if (e.key === 'Escape') cancelEditingNotes();
                                    }}
                                    maxLength={1000}
                                    placeholder="Add a note…"
                                    className={uiCx(
                                      'min-w-0 flex-1 bg-white text-sm text-gray-900 outline-none transition-colors',
                                      'placeholder:text-gray-400 focus:border-gray-400 focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-gray-400/35',
                                      uiSpacing.controlX,
                                      uiSpacing.controlY,
                                      uiRadius.control,
                                      uiBorders.input,
                                    )}
                                  />
                                  <AppButton
                                    variant="ghost"
                                    size="sm"
                                    type="button"
                                    onClick={() => void handleSaveNotes()}
                                    disabled={savingNotes}
                                    loading={savingNotes}
                                  >
                                    Save
                                  </AppButton>
                                  <AppButton
                                    variant="ghost"
                                    size="sm"
                                    type="button"
                                    onClick={cancelEditingNotes}
                                    disabled={savingNotes}
                                  >
                                    Cancel
                                  </AppButton>
                                </div>
                              ) : f.fieldwork?.phrase_text_snapshot ? (
                                <div className="min-w-0 space-y-0.5">
                                  <div className="text-xs font-semibold uppercase tracking-wide text-gray-500">
                                    Fieldwork
                                    {f.fieldwork.entry_type
                                      ? ` · ${String(f.fieldwork.entry_type).replace('_', ' ')}`
                                      : ''}
                                  </div>
                                  <div
                                    className="text-sm leading-5 text-gray-800 break-words"
                                    title="Derived from PhotoObservation (not an independent Files caption)"
                                  >
                                    {f.fieldwork.phrase_text_snapshot}
                                  </div>
                                  {f.fieldwork.classification_snapshot ? (
                                    <div className={uiCx(uiTypography.helper)}>
                                      {f.fieldwork.classification_snapshot}
                                    </div>
                                  ) : null}
                                  {(f.notes || '').trim() ? (
                                    <div className={uiCx(uiTypography.helper, 'italic')}>
                                      File note: {(f.notes || '').trim()}
                                    </div>
                                  ) : null}
                                </div>
                              ) : f.needs_classification || f.fieldwork?.needs_classification ? (
                                <div className="flex flex-wrap items-center gap-2">
                                  <span className="inline-flex items-center rounded-md bg-amber-50 px-2 py-0.5 text-xs font-semibold text-amber-900 ring-1 ring-inset ring-amber-200">
                                    Needs Classification
                                  </span>
                                  {canWriteFiles ? (
                                    <AppButton
                                      type="button"
                                      variant="secondary"
                                      size="sm"
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        setClassifyTarget(f);
                                      }}
                                    >
                                      Classify
                                    </AppButton>
                                  ) : null}
                                </div>
                              ) : (
                                <div className="inline-flex max-w-full items-center gap-1">
                                  <div
                                    className={uiCx(
                                      'min-w-0 break-words whitespace-pre-wrap text-sm leading-5',
                                      (f.notes || '').trim() ? 'text-gray-600' : 'italic text-gray-600',
                                    )}
                                    title={(f.notes || '').trim() || undefined}
                                  >
                                    {(f.notes || '').trim() || '—'}
                                  </div>
                                  {canEditFileInCategory(f) ? (
                                    <AppHeroEditButton
                                      title={(f.notes || '').trim() ? 'Edit note' : 'Add note'}
                                      onMouseDown={(e) => e.preventDefault()}
                                      onClick={(e) => { e.stopPropagation(); startEditingNotes(f); }}
                                      className="shrink-0"
                                    />
                                  ) : null}
                                </div>
                              )}
                            </td>
                            <td 
                              className="px-3 py-2 align-middle cursor-pointer"
                              onClick={() => handleFilePreview(f)}
                            >
                              <div className="text-sm leading-5 text-gray-600">{getFileTypeLabel(f)}</div>
                            </td>
                            <td 
                              className="px-3 py-2 align-middle cursor-pointer"
                              onClick={() => handleFilePreview(f)}
                            >
                              <div className="text-sm leading-5 text-gray-600 whitespace-nowrap">
                                {f.uploaded_at ? formatDateTimeVancouver(f.uploaded_at) : '-'}
                              </div>
                            </td>
                            <td className="px-3 py-2 align-middle text-right">
                              <div className="flex items-center justify-end gap-0.5">
                                <AppListRowIconButton
                                  preset="download"
                                  label="Download"
                                  onClick={async (e) => {
                                    e.stopPropagation();
                                    await handleFileDownload(f.file_object_id, f.original_name);
                                  }}
                                />
                                {canWriteFiles && (
                                  <>
                                    <AppListRowIconButton
                                      preset="move"
                                      label="Move to…"
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        openMoveLocationModal(f.id);
                                      }}
                                    />
                                    {designSystem ? (
                                    <AppListRowIconButton
                                      preset="delete"
                                      label="Delete"
                                      onClick={(e) => { e.stopPropagation(); handleDeleteFile(f.id); }}
                                    />
                                  ) : (
                                    <button
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        handleDeleteFile(f.id);
                                      }}
                                      title="Delete"
                                      className="p-1 rounded hover:bg-red-50 text-red-600 text-sm"
                                    >
                                      Delete
                                    </button>
                                  )}
                                  </>
                                )}
                              </div>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                )
              ) : designSystem ? (
                <AppEmptyState
                  className="border-0 py-6 shadow-none"
                  title="No files in this category"
                  description={canWriteFiles ? 'Drag and drop files here or click Upload File.' : undefined}
                />
              ) : (
                <div className="px-3 py-6 text-center text-gray-600">
                  <div className="text-2xl mb-2">📁</div>
                  <div className="text-sm">No files in this category</div>
                  {canWriteFiles && (
                    <div className="text-xs mt-1">Drag and drop files here or click "Upload File"</div>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
  );

  const activeLibraryBody =
    filesLibraryView === 'home' ? (
      <ProjectFilesHome
        title="Project Files"
        description="Browse files by category or open the complete project library."
        categories={homeCategories}
        totalFileCount={homeTotalFiles}
        totalFolderCount={homeTotalFolders}
        recentFiles={homeRecentFiles}
        canWrite={canWriteFiles}
        designSystem={designSystem}
        supportsFolders={true}
        supportsCreateFolder={true}
        uncategorizedFileCount={filesByCategory['uncategorized']?.length ?? 0}
        showUncategorizedCard={(filesByCategory['uncategorized']?.length ?? 0) > 0}
        onOpenAllFiles={() => openAllFilesBrowser()}
        onOpenCategory={openCategoryBrowser}
        onOpenUncategorized={openUncategorizedBrowser}
        onOpenRecentFile={openRecentFileFromHome}
        onSearch={(q) => openAllFilesBrowser(q)}
        onUpload={() => openUploadModal('choose-location')}
        onCreateFolder={() => openNewFolderModal({ category: null, parentFolderId: null })}
      />
    ) : (
      activeFilesBrowserBody
    );

  const libraryBody =
    isAdmin && filesSection === 'deleted' ? deletedFilesBody : activeLibraryBody;

  return (
    <>
      {designSystem ? (
        <AppCard className="!rounded-2xl" bodyClassName="p-0">
          <div className={uiSpacing.cardPadding}>
            <AppSectionHeader
              title="Files"
              description="Document library for this project. Upload and organize by category and folder."
              {...appSectionPresetProps('files')}
              action={filesSectionTabs}
            />
          </div>
          <div className="border-t border-gray-100">{libraryBody}</div>
        </AppCard>
      ) : (
        <div className="space-y-4">
          <div className="rounded-xl border bg-white p-4">
            <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
              <div className="flex items-center gap-2">
                <div className="w-8 h-8 rounded bg-blue-100 flex items-center justify-center">
                  <svg className="w-5 h-5 text-blue-700" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M3 7v10a2 2 0 002 2h14a2 2 0 002-2V9a2 2 0 00-2-2h-6l-2-2H5a2 2 0 00-2 2z" />
                  </svg>
                </div>
                <h2 className="text-sm font-semibold text-gray-900">Files</h2>
              </div>
              {filesSectionTabs}
            </div>
            {libraryBody}
          </div>
        </div>
      )}

      {/* Upload Modal */}
      {showUpload && designSystem && (
        <AppFormModal
          open
          onClose={() => setShowUpload(false)}
          title="Upload Files"
          quickInfo={projectFilesUploadQuickInfo}
          footer={
            <div className={uiCx(uiLayout.actionsRow, 'w-full justify-end')}>
              <AppButton variant="secondary" size="sm" type="button" onClick={() => setShowUpload(false)}>
                Cancel
              </AppButton>
            </div>
          }
        >
          <div className={uiSpacing.sectionStack}>
            {uploadModalContext === 'choose-location' && (
              <>
                <AppSelect
                  label="Category"
                  value={uploadDestinationCategory}
                  options={writableCategoryOptions}
                  onChange={(e) => {
                    setUploadDestinationCategory(e.target.value);
                    setUploadDestinationFolderId(null);
                  }}
                  fieldHint="Category\n\nChoose where these files should be stored."
                />
                <AppSelect
                  label="Folder"
                  value={uploadDestinationFolderId ?? ''}
                  options={uploadFolderPathOptions}
                  onChange={(e) =>
                    setUploadDestinationFolderId(e.target.value ? e.target.value : null)
                  }
                  fieldHint="Folder\n\nOptional. Leave as Root to upload to the category root."
                />
              </>
            )}
            <AppFileUpload
              mode="multiple"
              accept={FILE_LIBRARY_ACCEPT}
              value={[]}
              onChange={() => {}}
              onFilesSelected={async (added) => {
                if (added.length === 0) return;
                if (uploadModalContext === 'choose-location' && !uploadDestinationCategory) {
                  toast.error('Select a category');
                  return;
                }
                setShowUpload(false);
                if (uploadModalContext === 'choose-location') {
                  await uploadMultiple(
                    added,
                    uploadDestinationCategory,
                    uploadDestinationFolderId,
                  );
                } else {
                  await uploadMultiple(added);
                }
              }}
              fieldHint="Files\n\nAny file type (images, PDF, Office, zip, etc.). Pick one or more to add to the selected location."
            />
          </div>
        </AppFormModal>
      )}
      {showUpload && !designSystem && (
        <OverlayPortal><div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50" onClick={(e) => e.target === e.currentTarget && setShowUpload(false)}>
          <div className="bg-white rounded-xl w-full max-w-md p-4" onClick={(e) => e.stopPropagation()}>
            <div className="text-sm font-semibold mb-3">Upload Files</div>
            <div className="space-y-3">
              {uploadModalContext === 'choose-location' && (
                <>
                  <div>
                    <label className="block text-sm font-semibold text-gray-700 mb-1">Category</label>
                    <select
                      value={uploadDestinationCategory}
                      onChange={(e) => {
                        setUploadDestinationCategory(e.target.value);
                        setUploadDestinationFolderId(null);
                      }}
                      className="w-full border rounded px-3 py-2 text-sm"
                    >
                      {writableCategoryOptions.map((opt) => (
                        <option key={opt.value} value={opt.value}>{opt.label}</option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="block text-sm font-semibold text-gray-700 mb-1">Folder</label>
                    <select
                      value={uploadDestinationFolderId ?? ''}
                      onChange={(e) =>
                        setUploadDestinationFolderId(e.target.value ? e.target.value : null)
                      }
                      className="w-full border rounded px-3 py-2 text-sm"
                    >
                      {uploadFolderPathOptions.map((opt) => (
                        <option key={opt.value} value={opt.value}>{opt.label}</option>
                      ))}
                    </select>
                  </div>
                </>
              )}
              <div>
                <div className="text-sm font-semibold text-gray-600 mb-1.5">Files (multiple files supported)</div>
                <input
                  type="file"
                  multiple
                  onChange={async (e) => {
                    const fileList = e.target.files;
                    if (fileList && fileList.length > 0) {
                      if (uploadModalContext === 'choose-location' && !uploadDestinationCategory) {
                        toast.error('Select a category');
                        return;
                      }
                      setShowUpload(false);
                      if (uploadModalContext === 'choose-location') {
                        await uploadMultiple(
                          Array.from(fileList),
                          uploadDestinationCategory,
                          uploadDestinationFolderId,
                        );
                      } else {
                        await uploadMultiple(Array.from(fileList));
                      }
                    }
                  }}
                  className="w-full text-sm"
                />
              </div>
              <div className="text-xs text-gray-600">
                You can also drag and drop files directly onto the category area
              </div>
            </div>
            <div className="mt-4 flex justify-end gap-2">
              <button
                onClick={() => setShowUpload(false)}
                className="px-3 py-1.5 rounded border text-sm"
              >
                Cancel
              </button>
            </div>
          </div>
        </div></OverlayPortal>
      )}

      {moveLocationFileId ? (
        <FileMoveLocationModal
          open
          onClose={() => setMoveLocationFileId(null)}
          title="Move files"
          quickInfo={projectFilesMoveLocationQuickInfo}
          categoryOptions={moveCategoryOptions}
          folders={fileLocationFolders}
          initialCategory={moveLocationInitialCategory}
          initialFolderId={moveLocationFile?.folder_id}
          selectedFileCount={moveLocationSelectedCount}
          onMove={async (destination) => {
            if (!moveLocationFileId) return;
            const ids = fileSelection.resolveDragIds(moveLocationFileId);
            const folderLabel =
              destination.folderId === null
                ? 'Root'
                : projectFolders.find((folder) => folder.id === destination.folderId)?.name;
            const categoryLabel =
              moveCategoryOptions.find((option) => option.value === destination.category)?.label ??
              destination.category;
            const label = folderLabel ? `${categoryLabel} / ${folderLabel}` : categoryLabel;
            await moveFilesToLocation(ids, destination, label);
          }}
        />
      ) : null}

      {/* Upload Progress */}
      <UploadProgressPanel
        items={uploadQueue.map((u) => ({
          id: u.id,
          name: u.file.name,
          size: u.file.size,
          progress: u.progress,
          status: u.status,
          error: u.error,
        }))}
        onClear={() => setUploadQueue([])}
      />

      {showNewFolderModal && designSystem && (
        <AppFormModal
          open
          onClose={() => setShowNewFolderModal(false)}
          title={newFolderParentId ? 'New subfolder' : 'New folder'}
          quickInfo={projectFilesNewFolderQuickInfo}
          footer={
            <div className={uiCx(uiLayout.actionsRow, 'w-full justify-end')}>
              <AppButton variant="secondary" size="sm" type="button" onClick={() => setShowNewFolderModal(false)}>
                Cancel
              </AppButton>
              <AppButton
                size="sm"
                type="button"
                onClick={handleCreateFolder}
                disabled={!newFolderName.trim() || (needsNewFolderCategoryPicker && !newFolderCategory)}
              >
                Create
              </AppButton>
            </div>
          }
        >
          <div className={uiSpacing.sectionStack}>
            {newFolderParentId && newFolderCategory && (
              <p className={uiTypography.helper}>
                Creating inside{' '}
                <span className="font-semibold text-gray-900">
                  {projectFolders.find((f: ProjectFolderItem) => f.id === newFolderParentId)?.name ?? 'folder'}
                </span>
              </p>
            )}
            {needsNewFolderCategoryPicker && (
              <AppSelect
                label="Category"
                value={newFolderCategory}
                options={newFolderCategoryOptions}
                onChange={(e) => setNewFolderCategory(e.target.value)}
                fieldHint="Category\n\nFolders must belong to a file category."
              />
            )}
            <AppInput
              label="Folder name"
              value={newFolderName}
              onChange={(e) => setNewFolderName(e.target.value)}
              placeholder="Folder name"
              onKeyDown={(e) => {
                if (e.key === 'Enter') handleCreateFolder();
                if (e.key === 'Escape') setShowNewFolderModal(false);
              }}
              fieldHint="Folder name\n\nUse a short label your team will recognize in the breadcrumb."
            />
          </div>
        </AppFormModal>
      )}

      <FieldworkClassifyFileModal
        open={!!classifyTarget}
        onClose={() => {
          setClassifyTarget(null);
          void onRefresh();
        }}
        projectId={projectId}
        clientFileId={classifyTarget?.id || ''}
        fileObjectId={classifyTarget?.file_object_id || ''}
        fileName={classifyTarget?.original_name}
      />

      {/* Image Preview Modal */}
      <FileImagePreviewModal
        open={imageGallery.open}
        items={imageGallery.items}
        index={imageGallery.index}
        loading={imageGallery.loading}
        onClose={imageGallery.close}
        onPrev={imageGallery.goPrev}
        onNext={imageGallery.goNext}
        variant={designSystem ? 'modal' : 'legacy'}
        legacyActions={
          designSystem
            ? undefined
            : (item) =>
                item.url ? (
                  <button
                    type="button"
                    onClick={() => {
                      const printWindow = window.open();
                      if (printWindow) {
                        printWindow.document.write(`
                          <html>
                            <head><title>${item.name}</title></head>
                            <body style="margin:0; text-align:center;">
                              <img src="${item.url}" style="max-width:100%; height:auto;" onload="window.print();" />
                            </body>
                          </html>
                        `);
                        printWindow.document.close();
                      }
                    }}
                    className="rounded border px-2 py-1 text-sm hover:bg-gray-50"
                    title="Print"
                  >
                    🖨️
                  </button>
                ) : null
        }
      />

      <FilePdfPreviewModal
        open={!!previewPdf}
        url={previewPdf?.url}
        name={previewPdf?.name}
        fileObjectId={previewPdf?.fileObjectId}
        onClose={() => setPreviewPdf(null)}
      />

      {/* Excel / spreadsheet preview (Office Online when URL is publicly reachable) */}
      <FileOfficePreviewModal
        open={!!previewExcel}
        url={previewExcel?.url}
        name={previewExcel?.name}
        onClose={() => setPreviewExcel(null)}
      />
    </>
  );
}