import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, withFileAccessTokenIfNeeded } from '@/lib/api';
import { useMemo, useState, useEffect, useRef, lazy, Suspense } from 'react';
import type { ReactNode } from 'react';
import ImagePicker from '@/components/ImagePicker';
import { DivisionIcon } from '@/components/DivisionIcon';
import toast from 'react-hot-toast';
import { Link, useSearchParams, useNavigate } from 'react-router-dom';
import { FolderKanban, Calendar, LayoutGrid, List, MapPin, Search, SlidersHorizontal } from 'lucide-react';
import LoadingOverlay from '@/components/LoadingOverlay';
import FilterBuilderModal from '@/components/FilterBuilder/FilterBuilderModal';
import FilterChip from '@/components/FilterBuilder/FilterChip';
import { FilterRule, FieldConfig } from '@/components/FilterBuilder/types';
import { employeeHasSalesOrEstimatingDepartment, mapEmployeeToAppUserSelect } from '@/lib/clientUi';
import { employeesDirectoryQueryKey, fetchEmployeesDirectory } from '@/lib/employeesQuery';
import { getUserDisplayName } from '@/lib/userDisplay';
import { isRangeOperator } from '@/components/FilterBuilder/utils';
import { useBusinessLine } from '@/context/BusinessLineContext';
import { BUSINESS_LINE_REPAIRS_MAINTENANCE, filterProjectDivisionsForBusinessLine, PROJECT_DIVISIONS_QUERY_KEY } from '@/lib/businessLine';
import { effectiveShowInProject, filterStatusesForProject } from '@/lib/projectStatusVisibility';
import { useNavigateBack } from '@/hooks/useNavigateBack';
import {
  buildOpportunityListSearchParams,
  isFavoritedParamActive,
  isRelatedToMeParamActive,
  setFavoritedParam,
  setRelatedToMeParam,
} from '@/lib/opportunityFilters';
import { ProjectFavoriteButton } from '@/features/projects/components/ProjectFavoriteButton';
import {
  applyCreatedWithinPreset,
  CREATED_WITHIN_PRESETS,
  detectCreatedWithinPreset,
  isNoneStatusMode,
  LIST_PREFERENCES_QUERY_KEY,
  normalizeUserListPreferences,
  type OpportunityStatusSelection,
  putListPreferencesBodyForLine,
  resolveEffectiveStatusIds,
  setAllStatusSelection,
  statusSelectionForBusinessLine,
  toggleStatusSelection,
  urlHasStatusFilterRules,
} from '@/lib/opportunityListPreferences';
import {
  effectiveListPageLimit,
  listPageSizeSelectOptions,
  parseListPageLimit,
  resolveInitialProjectViewMode,
  type ProjectViewMode,
} from '@/lib/listPagination';
import {
  getProjectStatusBadgeVariant,
  PROJECT_ACTIVE_EXECUTION_STATUS_LABELS,
  PROJECT_POST_WORK_STATUS_LABELS,
} from '@/lib/projectUi';
import {
  getProjectListHeroAddress,
  getProjectListStartDate,
  normalizeProjectDivisionIds,
  resolveProjectDivisionIcons,
} from '@/lib/projectListRowUtils';
import {
  getAppListSortIndicator,
  useAppListSort,
} from '@/components/ui/useAppListSort';
import {
  AppBadge,
  AppButton,
  AppCard,
  AppEmptyState,
  AppInput,
  AppPageHeader,
  AppSelect,
  AppTabCountBadge,
  AppTooltip,
  AppUserAvatar,
  getAppTabButtonClassName,
  SelectDropdownCheckbox,
  uiBorders,
  uiColors,
  uiCx,
  uiLayout,
  uiRadius,
  uiShadows,
  uiSpacing,
  uiTypography,
} from '@/components/ui';

/** Same avatar as AppUserSelect list rows (`AppUserAvatar` sm = 24px, gray placeholder). */
function UserAvatar({
  user,
  size = 'sm',
  showTooltip = true,
  tooltipText,
  followCursor = false,
}: {
  user: any;
  size?: 'sm' | 'md';
  showTooltip?: boolean;
  tooltipText?: string;
  followCursor?: boolean;
}) {
  const displayName = tooltipText || getUserDisplayName(user) || 'Unknown';
  const avatar = <AppUserAvatar user={user} size={size} />;

  if (!showTooltip) {
    return <span className="relative inline-flex shrink-0">{avatar}</span>;
  }

  return (
    <AppTooltip content={displayName} followCursor={followCursor} className="group/avatar shrink-0">
      {avatar}
    </AppTooltip>
  );
}

type Project = { 
  id:string, 
  code?:string, 
  name?:string, 
  slug?:string, 
  client_id?:string, 
  created_at?:string, 
  date_start?:string, 
  date_eta?:string,
  date_end?:string, 
  project_division_ids?:string[],
  division_ids?:string[],
  project_division_percentages?: Record<string, number> | null,
  cover_image_url?:string,
  client_name?:string,
  client_display_name?:string,
  progress?:number,
  status_label?:string,
  estimator_id?:string,
  estimator_ids?:string[],
  estimator_name?:string,
  estimator_avatar_file_id?:string,
  project_admin_id?:string,
  project_admin_name?:string,
  project_admin_avatar_file_id?:string,
  onsite_lead_id?:string,
  cost_actual?:number,
  service_value?:number,
  site_address_line1?:string,
  site_address_line2?:string,
  site_city?:string,
  site_postal_code?:string,
  address?:string,
  address_city?:string,
  address_postal_code?:string,
  favorited?: boolean,
};

/** Set to true to restore quick-access tab buttons in the project list row. */
export const SHOW_PROJECT_LIST_SHORTCUTS = false;

export const PROJECT_LIST_GRID_CLASS = SHOW_PROJECT_LIST_SHORTCUTS
  ? 'grid-cols-[8fr_5fr_3fr_3fr_4fr_3fr_3fr_3fr_auto]'
  : 'grid-cols-[8fr_5fr_3fr_3fr_4fr_3fr_3fr_3fr]';

export const PROJECT_LIST_MIN_WIDTH = 'min-w-[960px]';

const ProjectMapView = lazy(() => import('@/features/projects/components/map/ProjectMapView'));
const ProjectMapLoading = lazy(() => import('@/features/projects/components/map/ProjectMapLoading').then((m) => ({ default: m.ProjectMapLoading })));
const ProjectCalendarView = lazy(() => import('@/features/projects/components/calendar/ProjectCalendarView'));
type ClientFile = { id:string, file_object_id:string, is_image?:boolean, content_type?:string };

// Helper functions for currency formatting (CAD)
const formatCurrency = (value: string): string => {
  if (!value) return '';
  // Remove all non-numeric characters except decimal point
  const numericValue = value.replace(/[^0-9.]/g, '');
  if (!numericValue) return '';
  
  const num = parseFloat(numericValue);
  if (isNaN(num)) return numericValue; // Return raw if can't parse
  
  // Format with Canadian locale
  return new Intl.NumberFormat('en-CA', {
    style: 'currency',
    currency: 'CAD',
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(num);
};

const parseCurrency = (value: string): string => {
  // Remove currency symbols and keep only numbers and decimal point
  const parsed = value.replace(/[^0-9.]/g, '');
  // Handle multiple decimal points - keep only the first one
  const parts = parsed.split('.');
  if (parts.length > 2) {
    return parts[0] + '.' + parts.slice(1).join('');
  }
  return parsed;
};

// Helper: Convert filter rules to URL parameters
function appendChoice(params: URLSearchParams, rule: FilterRule, isKey: string, notKey: string) {
  if (typeof rule.value !== 'string' || !rule.value) return;
  if (rule.operator === 'is') params.append(isKey, rule.value);
  else if (rule.operator === 'is_not') params.append(notKey, rule.value);
}

function convertRulesToParams(rules: FilterRule[]): URLSearchParams {
  const params = new URLSearchParams();
  
  // Clear all potential conflicting parameters first
  const fieldsToClear: Record<string, string[]> = {
    'status': ['status', 'status_not'],
    'division': ['division_id', 'division_id_not'],
    'client': ['client_id', 'client_id_not'],
    'estimator': ['estimator_id', 'estimator_id_not'],
    'start_date': ['date_start', 'date_end'],
    'eta': ['eta_start', 'eta_end'],
    'value': ['value_min', 'value_max'],
  };
  
  Object.values(fieldsToClear).flat().forEach(param => {
    params.delete(param);
  });
  
  for (const rule of rules) {
    if (!rule.value || (Array.isArray(rule.value) && (!rule.value[0] || !rule.value[1]))) {
      continue; // Skip empty rules
    }
    
    switch (rule.field) {
      case 'status':
        appendChoice(params, rule, 'status', 'status_not');
        break;
      
      case 'division':
        appendChoice(params, rule, 'division_id', 'division_id_not');
        break;
      
      case 'client':
        appendChoice(params, rule, 'client_id', 'client_id_not');
        break;
      
      case 'estimator':
        appendChoice(params, rule, 'estimator_id', 'estimator_id_not');
        break;
      
      case 'start_date':
        if (typeof rule.value === 'string') {
          if (rule.operator === 'is_before') {
            params.set('date_end', rule.value);
          } else if (rule.operator === 'is_after') {
            params.set('date_start', rule.value);
          } else if (rule.operator === 'is' && rule.value) {
            params.set('date_start', rule.value);
            params.set('date_end', rule.value);
          }
        } else if (Array.isArray(rule.value) && rule.operator === 'is_between') {
          params.set('date_start', rule.value[0]);
          params.set('date_end', rule.value[1]);
        }
        break;
      
      case 'eta':
        if (typeof rule.value === 'string') {
          if (rule.operator === 'is_before') {
            params.set('eta_end', rule.value);
          } else if (rule.operator === 'is_after') {
            params.set('eta_start', rule.value);
          } else if (rule.operator === 'is' && rule.value) {
            params.set('eta_start', rule.value);
            params.set('eta_end', rule.value);
          }
        } else if (Array.isArray(rule.value) && rule.operator === 'is_between') {
          params.set('eta_start', rule.value[0]);
          params.set('eta_end', rule.value[1]);
        }
        break;
      
      case 'value':
        if (typeof rule.value === 'string') {
          if (rule.operator === 'greater_than') {
            params.set('value_min', rule.value);
          } else if (rule.operator === 'less_than') {
            params.set('value_max', rule.value);
          } else if (rule.operator === 'is_equal_to') {
            params.set('value_min', rule.value);
            params.set('value_max', rule.value);
          }
        } else if (Array.isArray(rule.value) && rule.operator === 'between') {
          params.set('value_min', rule.value[0]);
          params.set('value_max', rule.value[1]);
        }
        break;
    }
  }
  
  return params;
}

// Helper: Convert URL parameters to filter rules
function convertParamsToRules(params: URLSearchParams): FilterRule[] {
  const rules: FilterRule[] = [];
  let idCounter = 1;
  
  const pushChoices = (isKey: string, notKey: string, field: FilterRule['field']) => {
    for (const value of params.getAll(isKey)) {
      if (!value) continue;
      rules.push({ id: `rule-${idCounter++}`, field, operator: 'is', value });
    }
    for (const value of params.getAll(notKey)) {
      if (!value) continue;
      rules.push({ id: `rule-${idCounter++}`, field, operator: 'is_not', value });
    }
  };

  pushChoices('status', 'status_not', 'status');
  pushChoices('division_id', 'division_id_not', 'division');
  pushChoices('client_id', 'client_id_not', 'client');
  pushChoices('estimator_id', 'estimator_id_not', 'estimator');
  
  // Date range (start_date)
  const dateStart = params.get('date_start');
  const dateEnd = params.get('date_end');
  if (dateStart && dateEnd) {
    if (dateStart === dateEnd) {
      rules.push({ id: `rule-${idCounter++}`, field: 'start_date', operator: 'is', value: dateStart });
    } else {
      rules.push({ id: `rule-${idCounter++}`, field: 'start_date', operator: 'is_between', value: [dateStart, dateEnd] });
    }
  } else if (dateStart) {
    rules.push({ id: `rule-${idCounter++}`, field: 'start_date', operator: 'is_after', value: dateStart });
  } else if (dateEnd) {
    rules.push({ id: `rule-${idCounter++}`, field: 'start_date', operator: 'is_before', value: dateEnd });
  }
  
  // End date range (eta)
  const etaStart = params.get('eta_start');
  const etaEnd = params.get('eta_end');
  if (etaStart && etaEnd) {
    if (etaStart === etaEnd) {
      rules.push({ id: `rule-${idCounter++}`, field: 'eta', operator: 'is', value: etaStart });
    } else {
      rules.push({ id: `rule-${idCounter++}`, field: 'eta', operator: 'is_between', value: [etaStart, etaEnd] });
    }
  } else if (etaStart) {
    rules.push({ id: `rule-${idCounter++}`, field: 'eta', operator: 'is_after', value: etaStart });
  } else if (etaEnd) {
    rules.push({ id: `rule-${idCounter++}`, field: 'eta', operator: 'is_before', value: etaEnd });
  }
  
  // Value range (value)
  const valueMin = params.get('value_min');
  const valueMax = params.get('value_max');
  if (valueMin && valueMax) {
    if (valueMin === valueMax) {
      rules.push({ id: `rule-${idCounter++}`, field: 'value', operator: 'is_equal_to', value: valueMin });
    } else {
      rules.push({ id: `rule-${idCounter++}`, field: 'value', operator: 'between', value: [valueMin, valueMax] });
    }
  } else if (valueMin) {
    rules.push({ id: `rule-${idCounter++}`, field: 'value', operator: 'greater_than', value: valueMin });
  } else if (valueMax) {
    rules.push({ id: `rule-${idCounter++}`, field: 'value', operator: 'less_than', value: valueMax });
  }
  
  return rules;
}

export default function Projects(){
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const queryParam = searchParams.get('q') || '';
  const businessLine = useBusinessLine();
  const projectBasePath = businessLine === BUSINESS_LINE_REPAIRS_MAINTENANCE ? '/rm-projects' : '/projects';
  const businessDashboardPath = businessLine === BUSINESS_LINE_REPAIRS_MAINTENANCE ? '/rm-business' : '/business';
  const navigateBackFromProjects = useNavigateBack(businessDashboardPath);
  
  const [q, setQ] = useState(queryParam);
  const [isFilterModalOpen, setIsFilterModalOpen] = useState(false);
  const [hasAnimated, setHasAnimated] = useState(false);
  const [animationComplete, setAnimationComplete] = useState(false);
  /** null = all statuses; [] = none; string[] = subset. Persisted per business line. */
  const [statusSelection, setStatusSelection] = useState<OpportunityStatusSelection>(null);
  const statusPrefsHydratedLine = useRef<string | null>(null);
  
  // View mode state with persistence
  const [viewMode, setViewMode] = useState<ProjectViewMode>(() =>
    resolveInitialProjectViewMode(searchParams.get('view'), 'projects-view-mode'),
  );
  
  useEffect(() => {
    setSearchParams((prev) => {
      const params = new URLSearchParams(prev);
      if (viewMode === 'list') {
        if (params.get('view') === 'list') return prev;
        params.set('view', 'list');
      } else if (viewMode === 'map') {
        if (params.get('view') === 'map') return prev;
        params.set('view', 'map');
        params.delete('limit');
      } else if (viewMode === 'calendar') {
        if (params.get('view') === 'calendar') return prev;
        params.set('view', 'calendar');
        params.delete('limit');
      } else {
        if (!params.has('view') && !params.has('limit')) return prev;
        params.delete('view');
        params.delete('limit');
      }
      return params;
    }, { replace: true });
    if (viewMode === 'list' || viewMode === 'cards') {
      localStorage.setItem('projects-view-mode', viewMode);
    }
  }, [viewMode, setSearchParams]);
  
  // Convert current URL params to rules for modal
  const currentRules = useMemo(() => {
    return convertParamsToRules(searchParams);
  }, [searchParams]);
  
  // Debounce search before syncing to URL (avoids refetch on every keystroke)
  const [debouncedQ, setDebouncedQ] = useState(queryParam);
  useEffect(() => {
    const timer = setTimeout(() => setDebouncedQ(q), 350);
    return () => clearTimeout(timer);
  }, [q]);

  useEffect(() => {
    const params = new URLSearchParams(searchParams);
    const currentQ = params.get('q') || '';
    if (debouncedQ === currentQ) return;
    if (debouncedQ) params.set('q', debouncedQ);
    else params.delete('q');
    params.set('page', '1');
    setSearchParams(params, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncedQ]);
  
  // Sync q state when URL changes (e.g. back/forward navigation)
  useEffect(() => {
    const urlQ = searchParams.get('q') || '';
    if (urlQ !== q) setQ(urlQ);
    if (urlQ !== debouncedQ) setDebouncedQ(urlQ);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  const { data: listPrefs, isFetched: listPrefsFetched } = useQuery({
    queryKey: LIST_PREFERENCES_QUERY_KEY,
    queryFn: async () =>
      normalizeUserListPreferences(await api<unknown>('GET', '/users/me/list-preferences')),
    staleTime: 60_000,
  });

  useEffect(() => {
    statusPrefsHydratedLine.current = null;
  }, [businessLine]);

  useEffect(() => {
    if (!listPrefsFetched || !listPrefs) return;
    if (statusPrefsHydratedLine.current === businessLine) return;
    statusPrefsHydratedLine.current = businessLine;
    setStatusSelection(statusSelectionForBusinessLine(listPrefs, businessLine, 'project_status_ids'));
  }, [listPrefsFetched, listPrefs, businessLine]);

  const saveStatusPrefsMutation = useMutation({
    mutationFn: (selection: OpportunityStatusSelection) =>
      api<unknown>(
        'PUT',
        '/users/me/list-preferences',
        putListPreferencesBodyForLine(businessLine, selection, 'project_status_ids'),
      ),
    onSuccess: (data) => {
      queryClient.setQueryData(LIST_PREFERENCES_QUERY_KEY, normalizeUserListPreferences(data));
    },
  });

  const statusNoneSelected = isNoneStatusMode(statusSelection);
  
  const qs = useMemo(() => {
    const params = buildOpportunityListSearchParams(searchParams, businessLine, {
      page: Number(searchParams.get('page') || '1') || 1,
      limit: effectiveListPageLimit(viewMode, searchParams.get('limit')),
    });
    if (
      !urlHasStatusFilterRules(searchParams) &&
      Array.isArray(statusSelection) &&
      statusSelection.length > 0
    ) {
      for (const id of statusSelection) {
        params.append('status', id);
      }
    }
    const s = params.toString();
    return s ? `?${s}` : '';
  }, [searchParams, businessLine, viewMode, statusSelection]);
  
  const { data, isLoading, isFetching, isError, error, refetch } = useQuery({ 
    queryKey:['projects', businessLine, qs], 
    queryFn: ()=> api<{ items: Project[]; total: number; page: number; limit: number } | Project[]>('GET', `/projects/business/projects${qs}`),
    enabled: viewMode !== 'map' && viewMode !== 'calendar' && listPrefsFetched && !statusNoneSelected,
    placeholderData: keepPreviousData,
  });
  
  // Load project divisions in parallel (shared across all cards, no individual loading)
  const { data: projectDivisions } = useQuery({ 
    queryKey:PROJECT_DIVISIONS_QUERY_KEY, 
    queryFn: ()=> api<any[]>('GET','/settings/project-divisions'), 
    staleTime: 300_000
  });
  const divisionsForLine = useMemo(
    () => filterProjectDivisionsForBusinessLine(projectDivisions, businessLine),
    [projectDivisions, businessLine]
  );
  
  // Show loading until prefs + list API return (divisions load in parallel for icons)
  const isInitialLoading =
    viewMode !== 'map' &&
    viewMode !== 'calendar' &&
    !statusNoneSelected &&
    (!listPrefsFetched || (isLoading && !data));
  
  // Track when animation completes to remove inline styles for hover to work
  useEffect(() => {
    if (hasAnimated) {
      const timer = setTimeout(() => setAnimationComplete(true), 400);
      return () => clearTimeout(timer);
    }
  }, [hasAnimated]);
  
  // Track when initial data is loaded to trigger entry animations
  useEffect(() => {
    if (!isInitialLoading && !hasAnimated) {
      // Small delay to ensure DOM is ready
      const timer = setTimeout(() => setHasAnimated(true), 50);
      return () => clearTimeout(timer);
    }
  }, [isInitialLoading, hasAnimated]);
  
  const { data: settings } = useQuery({ 
    queryKey:['settings'], 
    queryFn: ()=> api<any>('GET','/settings'), 
    staleTime: 300_000
  });
  
  // Get clients for filter
  const { data: clientsData } = useQuery({ 
    queryKey:['clients-for-filter'], 
    queryFn: ()=> api<any>('GET','/clients?limit=100'), 
    staleTime: 300_000
  });
  
  // Get employees for estimator filter
  const { data: employees } = useQuery({
    queryKey: employeesDirectoryQueryKey({ limit: 5000 }),
    queryFn: () => fetchEmployeesDirectory({ limit: 5000 }),
    staleTime: 300_000,
  });

  const employeesInEstimatingDept = useMemo(
    () => (employees || []).filter(employeeHasSalesOrEstimatingDepartment),
    [employees],
  );

  const projectStatuses = settings?.project_statuses || [];
  const clients = clientsData?.items || clientsData || [];
  const paginated = data && !Array.isArray(data) && 'items' in data;
  const arr = paginated ? (data.items || []) : (Array.isArray(data) ? data : []);
  const totalCount = paginated && typeof (data as any).total === 'number' ? (data as any).total : arr.length;
  const currentPage = paginated && typeof (data as any).page === 'number' ? (data as any).page : 1;
  const limitPage = paginated && typeof (data as any).limit === 'number'
    ? (data as any).limit
    : effectiveListPageLimit(viewMode, searchParams.get('limit'));
  const listPageSizeOptions = useMemo(() => listPageSizeSelectOptions(), []);
  const currentListPageSize = String(parseListPageLimit(searchParams.get('limit')));
  const totalPages = Math.max(1, Math.ceil(totalCount / limitPage));
  const [pickerOpen, setPickerOpen] = useState<{ open:boolean, clientId?:string, projectId?:string }|null>(null);

  type ProjectListSort = 'project' | 'address' | 'start' | 'eta' | 'admin' | 'value' | 'status' | 'divisions';
  const PROJECT_LIST_SORTS: ProjectListSort[] = ['project', 'address', 'start', 'eta', 'admin', 'value', 'status', 'divisions'];
  const { sortBy, sortDir, setSort: setListSort } = useAppListSort<ProjectListSort>({
    searchParams,
    setSearchParams,
    defaultSort: 'project',
    validSorts: PROJECT_LIST_SORTS,
  });

  // Filter Builder Configuration
  const filterFields: FieldConfig[] = useMemo(() => [
    {
      id: 'status',
      label: 'Status',
      type: 'select',
      operators: ['is', 'is_not'],
      getOptions: () => {
        // Allowed statuses for projects (case-insensitive matching)
        const allowedStatuses = [
          ...PROJECT_ACTIVE_EXECUTION_STATUS_LABELS,
          ...PROJECT_POST_WORK_STATUS_LABELS,
          'on hold',
          'finished',
          'cancelled',
          'canceled',
        ];
        return projectStatuses
          .filter((s: any) => {
            if (!effectiveShowInProject(s)) return false;
            const label = (s.label || '').trim().toLowerCase();
            return allowedStatuses.includes(label);
          })
          .map((s: any) => ({ value: s.id, label: s.label }));
      },
    },
    {
      id: 'division',
      label: 'Division',
      type: 'select',
      operators: ['is', 'is_not'],
      getGroupedOptions: () => {
        const groups: Array<{ label: string; value: string; options: Array<{ value: string; label: string }> }> = [];
        divisionsForLine?.forEach((div: any) => {
          const options: Array<{ value: string; label: string }> = [];
          div.subdivisions?.forEach((sub: any) => {
            options.push({ value: sub.id, label: sub.label });
          });
          groups.push({ label: div.label, value: String(div.id), options });
        });
        return groups;
      },
    },
    {
      id: 'client',
      label: 'Client',
      type: 'select',
      operators: ['is', 'is_not'],
      getOptions: () => clients.map((c: any) => ({ 
        value: c.id, 
        label: c.display_name || c.name || c.code || c.id 
      })),
    },
    {
      id: 'estimator',
      label: 'Estimators',
      type: 'user',
      operators: ['is', 'is_not'],
      getUsers: () => employeesInEstimatingDept.map((emp: any) => mapEmployeeToAppUserSelect(emp)),
    },
    {
      id: 'start_date',
      label: 'Start Date',
      type: 'date',
      operators: ['is', 'is_before', 'is_after', 'is_between'],
    },
    {
      id: 'eta',
      label: 'End Date',
      type: 'date',
      operators: ['is', 'is_before', 'is_after', 'is_between'],
    },
    {
      id: 'value',
      label: 'Value',
      type: 'number',
      operators: ['is_equal_to', 'greater_than', 'less_than', 'between'],
    },
  ], [projectStatuses, divisionsForLine, clients, employees, employeesInEstimatingDept]);

  const handleApplyFilters = (rules: FilterRule[]) => {
    const params = convertRulesToParams(rules);
    for (const key of ['sort', 'dir', 'view', 'limit'] as const) {
      const value = searchParams.get(key);
      if (value) params.set(key, value);
    }
    if (q) params.set('q', q);
    if (isRelatedToMeParamActive(searchParams)) setRelatedToMeParam(params, true);
    if (isFavoritedParamActive(searchParams)) setFavoritedParam(params, true);
    params.set('page', '1');
    setSearchParams(params);
    refetch();
  };

  const hasRuleFilters = currentRules.length > 0;
  const createdWithinPreset = useMemo(
    () => detectCreatedWithinPreset(searchParams),
    [searchParams],
  );
  const hasActiveFilters = useMemo(() => {
    return (
      hasRuleFilters ||
      isRelatedToMeParamActive(searchParams) ||
      isFavoritedParamActive(searchParams) ||
      statusSelection !== null ||
      !!createdWithinPreset
    );
  }, [hasRuleFilters, searchParams, statusSelection, createdWithinPreset]);

  const projectStatusOptions = useMemo(() => {
    return filterStatusesForProject(projectStatuses)
      .map((s: { id?: unknown; label?: unknown }) => ({
        id: String(s.id || ''),
        label: String(s.label || ''),
      }))
      .filter((s) => s.id && s.label)
      .sort((a, b) => a.label.localeCompare(b.label, undefined, { sensitivity: 'base' }));
  }, [projectStatuses]);

  const allStatusOptionIds = useMemo(
    () => projectStatusOptions.map((s) => s.id),
    [projectStatusOptions],
  );

  const effectiveStatusSelection = useMemo(
    () => resolveEffectiveStatusIds(statusSelection, allStatusOptionIds),
    [statusSelection, allStatusOptionIds],
  );

  const persistStatusSelection = (next: OpportunityStatusSelection) => {
    setStatusSelection(next);
    statusPrefsHydratedLine.current = businessLine;
    saveStatusPrefsMutation.mutate(next);
  };

  const clearStatusRulesFromUrl = () => {
    const params = new URLSearchParams(searchParams);
    params.delete('status');
    params.delete('status_not');
    params.set('page', '1');
    setSearchParams(params, { replace: true });
  };

  const onToggleAllStatuses = () => {
    clearStatusRulesFromUrl();
    persistStatusSelection(setAllStatusSelection(statusSelection !== null));
  };

  const onToggleStatus = (statusId: string) => {
    clearStatusRulesFromUrl();
    persistStatusSelection(toggleStatusSelection(statusSelection, statusId, allStatusOptionIds));
  };

  const quickFilterCountBaseParams = useMemo(
    () =>
      buildOpportunityListSearchParams(searchParams, businessLine, {
        omitQuickFilters: true,
      }),
    [searchParams, businessLine],
  );

  const { data: tabCounts } = useQuery({
    queryKey: ['projects', 'tab-counts', businessLine, quickFilterCountBaseParams.toString()],
    queryFn: () =>
      api<Record<string, number>>(
        'GET',
        `/projects/business/projects/tab-counts?${quickFilterCountBaseParams.toString()}`,
      ),
    placeholderData: keepPreviousData,
    staleTime: 60_000,
  });

  const relatedToMeCount = tabCounts?.related_to_me;
  const favoritedCount = tabCounts?.favorited;
  const statusCountsByKey = tabCounts || {};

  const listCardAnimClass = animationComplete
    ? undefined
    : uiCx(
        'transition-[opacity,transform] duration-[400ms] ease-out',
        hasAnimated ? 'opacity-100 translate-y-0 scale-100' : 'opacity-0 -translate-y-2 scale-[0.98]',
      );

  // Helper to format rule value for display
  const formatRuleValue = (rule: FilterRule): string => {
    if (rule.field === 'status') {
      const status = projectStatuses.find((s: any) => String(s.id) === rule.value);
      return status?.label || String(rule.value);
    }
    if (rule.field === 'division') {
      for (const div of (projectDivisions || [])) {
        if (String(div.id) === rule.value) return div.label;
        for (const sub of (div.subdivisions || [])) {
          if (String(sub.id) === rule.value) return `${div.label} - ${sub.label}`;
        }
      }
      return String(rule.value);
    }
    if (rule.field === 'client') {
      const client = clients.find((c: any) => String(c.id) === rule.value);
      return client?.display_name || client?.name || String(rule.value);
    }
    if (rule.field === 'estimator') {
      const emp = (employees || []).find((e: any) => String(e.id) === rule.value);
      return emp ? getUserDisplayName(mapEmployeeToAppUserSelect(emp)) : String(rule.value);
    }
    if (rule.field === 'start_date' || rule.field === 'eta') {
      if (Array.isArray(rule.value)) {
        return `${rule.value[0]} → ${rule.value[1]}`;
      }
      return String(rule.value);
    }
    if (rule.field === 'value') {
      if (Array.isArray(rule.value)) {
        return `$${Number(rule.value[0]).toLocaleString()} → $${Number(rule.value[1]).toLocaleString()}`;
      }
      return `$${Number(rule.value).toLocaleString()}`;
    }
    return String(rule.value);
  };

  // Helper to get field label
  const getFieldLabel = (fieldId: string): string => {
    const field = filterFields.find(f => f.id === fieldId);
    return field?.label || fieldId;
  };

  return (
    <div className={uiCx('w-full min-w-0', uiSpacing.pageStack, 'min-h-full bg-gray-50')}>
        <AppPageHeader
          title="Projects"
          subtitle="List, search and manage projects"
          onBack={navigateBackFromProjects}
          backLabel="Back"
          icon={<FolderKanban className="h-4 w-4" />}
        />

        <AppCard bodyClassName={uiSpacing.cardPadding}>
          <div className={uiCx(uiLayout.actionsRow, 'flex-wrap items-stretch gap-3')}>
            <div className={uiCx('flex shrink-0 items-stretch overflow-hidden', uiRadius.control, uiBorders.subtle)}>
              <AppButton
                type="button"
                variant={viewMode === 'list' ? 'primary' : 'secondary'}
                size="sm"
                className="!rounded-none !px-2.5"
                onClick={() => setViewMode('list')}
                title="List view"
                aria-label="List view"
                aria-pressed={viewMode === 'list'}
              >
                <List className="h-4 w-4" />
              </AppButton>
              <AppButton
                type="button"
                variant={viewMode === 'cards' ? 'primary' : 'secondary'}
                size="sm"
                className="!rounded-none !border-l-0 !px-2.5"
                onClick={() => setViewMode('cards')}
                title="Card view"
                aria-label="Card view"
                aria-pressed={viewMode === 'cards'}
              >
                <LayoutGrid className="h-4 w-4" />
              </AppButton>
              <AppButton
                type="button"
                variant={viewMode === 'map' ? 'primary' : 'secondary'}
                size="sm"
                className="!rounded-none !border-l-0 !px-2.5"
                onClick={() => setViewMode('map')}
                title="Map view"
                aria-label="Map view"
                aria-pressed={viewMode === 'map'}
              >
                <MapPin className="h-4 w-4" />
              </AppButton>
              <AppButton
                type="button"
                variant={viewMode === 'calendar' ? 'primary' : 'secondary'}
                size="sm"
                className="!rounded-none !border-l-0 !px-2.5"
                onClick={() => setViewMode('calendar')}
                title="Calendar view"
                aria-label="Calendar view"
                aria-pressed={viewMode === 'calendar'}
              >
                <Calendar className="h-4 w-4" />
              </AppButton>
            </div>
            <div className="min-w-0 flex-1">
              <AppInput
                placeholder="Search by project name, code, or client name..."
                value={q}
                onChange={(e) => setQ(e.target.value)}
                leftIcon={<Search className="h-4 w-4" />}
                aria-label="Search projects"
              />
            </div>
            <AppButton
              type="button"
              variant="secondary"
              size="sm"
              leftIcon={<SlidersHorizontal className="h-4 w-4" />}
              onClick={() => setIsFilterModalOpen(true)}
            >
              Filters
            </AppButton>
            {hasActiveFilters && (
              <AppButton
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => {
                  const params = new URLSearchParams();
                  if (q) params.set('q', q);
                  if (viewMode === 'list') params.set('view', 'list');
                  else if (viewMode === 'map') params.set('view', 'map');
                  else if (viewMode === 'calendar') params.set('view', 'calendar');
                  setSearchParams(params);
                  persistStatusSelection(null);
                  refetch();
                }}
              >
                Clear
              </AppButton>
            )}
          </div>
          <div className={uiCx('mt-3 border-t border-gray-100 pt-3', uiSpacing.sectionStack)}>
            <div className={uiCx(uiLayout.actionsRow, 'flex-wrap items-center gap-2')}>
              <span className={uiCx(uiTypography.overline, 'shrink-0')}>Statuses:</span>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  role="checkbox"
                  aria-checked={statusSelection === null}
                  onClick={onToggleAllStatuses}
                  className={uiCx(
                    getAppTabButtonClassName(false),
                    statusSelection === null && 'border-gray-400 bg-gray-50',
                  )}
                >
                  <SelectDropdownCheckbox checked={statusSelection === null} />
                  <span>All</span>
                </button>
                {projectStatusOptions.map((status) => {
                  const active =
                    statusSelection === null ||
                    (Array.isArray(effectiveStatusSelection) &&
                      effectiveStatusSelection.includes(status.id));
                  const count =
                    typeof statusCountsByKey[status.id] === 'number'
                      ? statusCountsByKey[status.id]
                      : undefined;
                  return (
                    <button
                      key={status.id}
                      type="button"
                      role="checkbox"
                      aria-checked={active}
                      onClick={() => onToggleStatus(status.id)}
                      className={uiCx(
                        getAppTabButtonClassName(false),
                        active && 'border-gray-400 bg-gray-50',
                      )}
                    >
                      <SelectDropdownCheckbox checked={active} />
                      <span>{status.label}</span>
                      {typeof count === 'number' ? (
                        <AppTabCountBadge count={count} isActive={false} />
                      ) : null}
                    </button>
                  );
                })}
              </div>
            </div>
            <div className={uiCx(uiLayout.actionsRow, 'flex-wrap items-center gap-2')}>
              <span className={uiCx(uiTypography.overline, 'shrink-0')}>Quick filters:</span>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() => {
                    const params = new URLSearchParams(searchParams);
                    const enabling = !isRelatedToMeParamActive(searchParams);
                    setRelatedToMeParam(params, enabling);
                    params.set('page', '1');
                    setSearchParams(params, { replace: true });
                  }}
                  className={getAppTabButtonClassName(isRelatedToMeParamActive(searchParams))}
                  aria-pressed={isRelatedToMeParamActive(searchParams)}
                >
                  <span>Related to Me</span>
                  {typeof relatedToMeCount === 'number' ? (
                    <AppTabCountBadge
                      count={relatedToMeCount}
                      isActive={isRelatedToMeParamActive(searchParams)}
                    />
                  ) : null}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    const params = new URLSearchParams(searchParams);
                    const enabling = !isFavoritedParamActive(searchParams);
                    setFavoritedParam(params, enabling);
                    params.set('page', '1');
                    setSearchParams(params, { replace: true });
                  }}
                  className={getAppTabButtonClassName(isFavoritedParamActive(searchParams))}
                  aria-pressed={isFavoritedParamActive(searchParams)}
                >
                  <span>Favorites</span>
                  {typeof favoritedCount === 'number' ? (
                    <AppTabCountBadge
                      count={favoritedCount}
                      isActive={isFavoritedParamActive(searchParams)}
                    />
                  ) : null}
                </button>
                {CREATED_WITHIN_PRESETS.map((preset) => {
                  const active = createdWithinPreset === preset.key;
                  return (
                    <button
                      key={preset.key}
                      type="button"
                      onClick={() => {
                        const params = new URLSearchParams(searchParams);
                        applyCreatedWithinPreset(params, active ? null : preset.key);
                        params.set('page', '1');
                        setSearchParams(params, { replace: true });
                      }}
                      className={getAppTabButtonClassName(active)}
                      aria-pressed={active}
                    >
                      <span>{preset.label}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        </AppCard>

        {hasRuleFilters && (
          <div className={uiCx(uiLayout.actionsRow, 'flex-wrap')}>
            {currentRules.map((rule) => (
              <FilterChip
                key={rule.id}
                rule={rule}
                onRemove={() => {
                  const updatedRules = currentRules.filter((r) => r.id !== rule.id);
                  const params = convertRulesToParams(updatedRules);
                  for (const key of ['sort', 'dir', 'view', 'limit'] as const) {
                    const value = searchParams.get(key);
                    if (value) params.set(key, value);
                  }
                  if (q) params.set('q', q);
                  if (isRelatedToMeParamActive(searchParams)) setRelatedToMeParam(params, true);
                  if (isFavoritedParamActive(searchParams)) setFavoritedParam(params, true);
                  setSearchParams(params);
                  refetch();
                }}
                getValueLabel={formatRuleValue}
                getFieldLabel={getFieldLabel}
              />
            ))}
          </div>
        )}

        <LoadingOverlay isLoading={isInitialLoading} text="Loading projects...">
          <AppCard className={uiCx(uiShadows.card, listCardAnimClass)} bodyClassName={uiSpacing.cardPadding}>
        {viewMode === 'map' ? (
          <Suspense fallback={<ProjectMapLoading />}>
            <ProjectMapView
              searchParams={searchParams}
              businessLine={businessLine}
              detailBasePath={projectBasePath}
            />
          </Suspense>
        ) : viewMode === 'calendar' ? (
          <Suspense
            fallback={
              <div className="grid grid-cols-7 gap-1">
                {Array.from({ length: 35 }).map((_, i) => (
                  <div key={i} className="min-h-[120px] animate-pulse rounded-lg bg-gray-100" />
                ))}
              </div>
            }
          >
            <ProjectCalendarView
              searchParams={searchParams}
              businessLine={businessLine}
              detailBasePath={projectBasePath}
            />
          </Suspense>
        ) : statusNoneSelected ? null : viewMode === 'cards' ? (
          <div className={uiCx('grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-3', listCardAnimClass)}>
            {isLoading && !arr.length ? (
              <>
                {[1, 2, 3, 4, 5, 6].map((i) => (
                  <div key={i} className={uiCx('h-64 animate-pulse bg-gray-100', uiRadius.card)} />
                ))}
              </>
            ) : arr.length > 0 ? (
              arr.map((p) => (
                <ProjectListCard
                  key={p.id}
                  project={p}
                  projectDivisions={projectDivisions}
                  projectStatuses={projectStatuses}
                  projectBasePath={projectBasePath}
                />
              ))
            ) : null}
          </div>
        ) : (
          <div className={uiCx('flex flex-col gap-2 overflow-x-auto', listCardAnimClass, isFetching && arr.length > 0 ? 'opacity-60 pointer-events-none' : undefined)}>
            <div
              className={uiCx(
                'grid items-center gap-2 border-b border-gray-200 bg-gray-50 px-4 py-2 sm:gap-3 lg:gap-4',
                PROJECT_LIST_MIN_WIDTH,
                PROJECT_LIST_GRID_CLASS,
                uiTypography.overline,
                'normal-case tracking-normal text-gray-700',
              )}
              role="row"
            >
              <button type="button" onClick={() => setListSort('project')} className="min-w-0 flex items-center gap-1 rounded py-0.5 text-left outline-none hover:text-gray-900 focus:outline-none" title="Sort by project name">Project{getAppListSortIndicator(sortBy, 'project', sortDir)}</button>
              <button type="button" onClick={() => setListSort('address')} className="min-w-0 flex items-center gap-1 rounded py-0.5 text-left outline-none hover:text-gray-900 focus:outline-none" title="Sort by address">Address{getAppListSortIndicator(sortBy, 'address', sortDir)}</button>
              <button type="button" onClick={() => setListSort('start')} className="min-w-0 flex items-center gap-1 rounded py-0.5 text-left outline-none hover:text-gray-900 focus:outline-none" title="Sort by start date">Start{getAppListSortIndicator(sortBy, 'start', sortDir)}</button>
              <button type="button" onClick={() => setListSort('eta')} className="min-w-0 flex items-center gap-1 rounded py-0.5 text-left outline-none hover:text-gray-900 focus:outline-none" title="Sort by End Date">End Date{getAppListSortIndicator(sortBy, 'eta', sortDir)}</button>
              <button type="button" onClick={() => setListSort('admin')} className="min-w-0 flex items-center gap-1 rounded py-0.5 text-left outline-none hover:text-gray-900 focus:outline-none" title="Sort by project admin">Project Admin{getAppListSortIndicator(sortBy, 'admin', sortDir)}</button>
              <button type="button" onClick={() => setListSort('value')} className="min-w-0 flex items-center gap-1 rounded py-0.5 text-left outline-none hover:text-gray-900 focus:outline-none" title="Sort by value">Value{getAppListSortIndicator(sortBy, 'value', sortDir)}</button>
              <button type="button" onClick={() => setListSort('status')} className="min-w-0 flex items-center gap-1 rounded py-0.5 text-left outline-none hover:text-gray-900 focus:outline-none" title="Sort by status">Status{getAppListSortIndicator(sortBy, 'status', sortDir)}</button>
              <button type="button" onClick={() => setListSort('divisions')} className="min-w-0 flex items-center gap-1 rounded py-0.5 text-left outline-none hover:text-gray-900 focus:outline-none" title="Sort by divisions">Divisions{getAppListSortIndicator(sortBy, 'divisions', sortDir)}</button>
              {SHOW_PROJECT_LIST_SHORTCUTS ? <div className="min-w-0 w-28" aria-hidden /> : null}
            </div>
            {isLoading && !arr.length ? (
              <>
                {[1, 2, 3, 4, 5, 6].map((i) => (
                  <div key={i} className={uiCx('h-20 animate-pulse bg-gray-100', PROJECT_LIST_MIN_WIDTH, uiRadius.control)} />
                ))}
              </>
            ) : arr.length > 0 ? (
              arr.map((p) => (
                <ProjectListItem
                  key={p.id}
                  project={p}
                  projectDivisions={projectDivisions}
                  projectStatuses={projectStatuses}
                  projectBasePath={projectBasePath}
                />
              ))
            ) : null}
          </div>
        )}
        {!isInitialLoading && viewMode !== 'map' && viewMode !== 'calendar' && statusNoneSelected && (
          <AppEmptyState
            className="py-8"
            title="No statuses selected"
            description="Select at least one status above to view projects."
          />
        )}
        {!isInitialLoading && viewMode !== 'map' && viewMode !== 'calendar' && !statusNoneSelected && isError && arr.length === 0 && (
          <AppEmptyState
            className="py-8"
            title="Could not load projects"
            description={(error as Error)?.message || 'Something went wrong while loading projects. Try again.'}
          />
        )}
        {!isInitialLoading && viewMode !== 'map' && viewMode !== 'calendar' && !statusNoneSelected && !isError && arr.length === 0 && (
          <AppEmptyState
            className="py-8"
            title="No projects found"
            description="No projects found matching your criteria."
          />
        )}
        {!isInitialLoading && viewMode !== 'map' && viewMode !== 'calendar' && !statusNoneSelected && totalCount > 0 && (
          <div className={uiCx(uiLayout.actionsRow, 'mt-4 flex-wrap justify-between gap-3 border-t border-gray-200 pt-4')}>
            <p className={uiTypography.helper}>
              Page {currentPage} of {totalPages} ({totalCount} total)
            </p>
            <div className={uiCx(uiLayout.actionsRow, 'items-center flex-wrap gap-3')}>
              {viewMode === 'list' && (
                <div className="flex items-center gap-2">
                  <span className={uiTypography.helper}>Rows per page</span>
                  <AppSelect
                    size="sm"
                    value={currentListPageSize}
                    onChange={(e) => {
                      const p = new URLSearchParams(searchParams);
                      p.set('limit', e.target.value);
                      p.set('page', '1');
                      setSearchParams(p);
                    }}
                    options={listPageSizeOptions}
                    sortOptions={false}
                    className="w-20"
                  />
                </div>
              )}
              <AppButton
                type="button"
                variant="secondary"
                size="sm"
                disabled={currentPage <= 1}
                onClick={() => {
                  const p = new URLSearchParams(searchParams);
                  p.set('page', String(Math.max(1, currentPage - 1)));
                  setSearchParams(p);
                }}
              >
                Previous
              </AppButton>
              <AppButton
                type="button"
                variant="secondary"
                size="sm"
                disabled={currentPage >= totalPages}
                onClick={() => {
                  const p = new URLSearchParams(searchParams);
                  p.set('page', String(Math.min(totalPages, currentPage + 1)));
                  setSearchParams(p);
                }}
              >
                Next
              </AppButton>
            </div>
          </div>
        )}
          </AppCard>
        </LoadingOverlay>
      {pickerOpen?.open && (
        <ImagePicker isOpen={true} onClose={()=>setPickerOpen(null)} clientId={String(pickerOpen?.clientId||'')} targetWidth={800} targetHeight={300} allowEdit={true} onConfirm={async(blob)=>{
          try{
            // Upload derived cover and associate to client (category project-cover-derived)
            const up:any = await api('POST','/files/upload',{ project_id: pickerOpen?.projectId||null, client_id: pickerOpen?.clientId||null, employee_id:null, category_id:'project-cover-derived', original_name: 'project-cover.jpg', content_type: 'image/jpeg' });
            await fetch(up.upload_url, { method:'PUT', headers:{ 'Content-Type':'image/jpeg', 'x-ms-blob-type':'BlockBlob' }, body: blob });
            const conf:any = await api('POST','/files/confirm',{ key: up.key, size_bytes: blob.size, checksum_sha256:'na', content_type:'image/jpeg' });
            if (pickerOpen?.clientId){ await api('POST', `/clients/${pickerOpen.clientId}/files?file_object_id=${encodeURIComponent(conf.id)}&category=project-cover-derived&original_name=project-cover.jpg`); }
            toast.success('Cover updated');
            setPickerOpen(null);
          }catch(e){           toast.error('Failed to update cover'); setPickerOpen(null); }
        }} />
      )}
      
        <FilterBuilderModal
          isOpen={isFilterModalOpen}
          onClose={() => setIsFilterModalOpen(false)}
          onApply={handleApplyFilters}
          initialRules={currentRules}
          fields={filterFields}
          getFieldData={() => null}
        />
    </div>
  );
}

export function ProjectListItem({ project, projectDivisions, projectStatuses, variant = 'card', projectBasePath = '/projects', detailQuery = '' }: { project: Project, projectDivisions?: any[], projectStatuses: any[]; variant?: 'card' | 'row'; projectBasePath?: string; detailQuery?: string }){
  const navigate = useNavigate();
  const projectHref = (tab?: string) => {
    const params = new URLSearchParams(detailQuery);
    if (tab) params.set('tab', tab);
    const qs = params.toString();
    return `${projectBasePath}/${encodeURIComponent(String(project.id))}${qs ? `?${qs}` : ''}`;
  };

  const clientName = project.client_display_name || project.client_name || '';
  const status = project.status_label || '';
  const statusLabel = String(status || '').trim();
  const start = getProjectListStartDate(project);
  const eta = (project.date_eta || '').slice(0,10);
  const estimatedValue = project.service_value || 0;

  const listAdminName = (project as any).project_admin_name;
  const listAdminAvatarFileId = (project as any).project_admin_avatar_file_id;
  const adminDisplayName = listAdminName || '—';
  const userForAdmin = listAdminName || listAdminAvatarFileId
    ? { name: listAdminName, profile_photo_file_id: listAdminAvatarFileId, first_name: listAdminName }
    : null;

  const heroAddress = getProjectListHeroAddress(project);
  const projectDivIds = useMemo(
    () => normalizeProjectDivisionIds(project.project_division_ids, project.division_ids),
    [project.project_division_ids, project.division_ids],
  );
  const divisionIcons = useMemo(
    () => resolveProjectDivisionIcons(projectDivIds, projectDivisions),
    [projectDivIds, projectDivisions],
  );

  const tabButtons = [
    { key: 'files', icon: '📁', label: 'Files', tab: 'files' },
    { key: 'proposal', icon: '📄', label: 'Proposal', tab: 'proposal' },
    { key: 'pricing', icon: '💰', label: 'Pricing', tab: 'pricing' },
    { key: 'reports', icon: '📋', label: 'Notes/History', tab: 'reports' },
    { key: 'dispatch', icon: '👷', label: 'Dispatch', tab: 'dispatch' },
  ];

  const projectName = project.name || 'Project';
  const col1 = (
    <div className="min-w-0">
      <div className="flex items-center gap-1.5 min-w-0">
        <ProjectFavoriteButton projectId={String(project.id)} favorited={!!project.favorited} />
        <AppTooltip content={projectName} wrap constrain followCursor>
          <span className="block min-w-0 max-w-full truncate text-sm font-bold text-gray-900 group-hover:text-[#7f1010] transition-colors">
            {projectName}
          </span>
        </AppTooltip>
      </div>
      <div className="flex items-center gap-2 mt-0.5 text-sm text-gray-600">
        <span className="truncate">{project.code || '—'}</span>
        {clientName && (
          <>
            <span className="text-gray-600">•</span>
            <span className="truncate">{clientName}</span>
          </>
        )}
      </div>
    </div>
  );
  const colAddress = (
    <div className="min-w-0 flex items-center">
      {heroAddress ? (
        <AppTooltip content={heroAddress} wrap constrain followCursor>
          <span className="block min-w-0 max-w-full truncate text-sm font-semibold text-gray-900">{heroAddress}</span>
        </AppTooltip>
      ) : (
        <span className="text-sm font-semibold text-gray-900 truncate">—</span>
      )}
    </div>
  );
  const col2 = (
    <div className="min-w-0 flex items-center">
      <span className="font-semibold text-gray-900 text-sm whitespace-nowrap truncate">{start || '—'}</span>
    </div>
  );
  const col3 = (
    <div className="min-w-0 flex items-center">
      <span className="font-semibold text-gray-900 text-sm whitespace-nowrap truncate">{eta || '—'}</span>
    </div>
  );
  const col4 = (
    <div className="min-w-0 flex items-center">
      {!userForAdmin && !listAdminName ? (
        <span className="text-sm font-semibold text-gray-600">—</span>
      ) : (
        <div className="flex items-center gap-2 min-w-0">
          <UserAvatar user={userForAdmin} size="sm" showTooltip={true} tooltipText={adminDisplayName} followCursor />
          <span className="font-semibold text-gray-900 text-sm truncate min-w-0">{adminDisplayName}</span>
        </div>
      )}
    </div>
  );
  const col5 = (
    <div className="min-w-0 flex items-center">
      <span className="font-semibold text-[#7f1010] whitespace-nowrap text-sm truncate">
        {estimatedValue > 0 ? `$${estimatedValue.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : '—'}
      </span>
    </div>
  );
  const col6 = (
    <div className="min-w-0 flex items-center">
      {statusLabel ? (
        <AppBadge
          variant={getProjectStatusBadgeVariant(statusLabel, projectStatuses)}
          className="max-w-full truncate"
        >
          {statusLabel}
        </AppBadge>
      ) : (
        <span className={uiTypography.helper}>—</span>
      )}
    </div>
  );
  const colDivisions = (
    <div className="min-w-0 flex items-center">
      {divisionIcons.length > 0 ? (
        <div className="flex items-center gap-1.5 flex-wrap">
          {divisionIcons.map((div) => (
            <AppTooltip key={div.id} content={div.label} followCursor>
              <div className="flex items-center justify-center cursor-pointer hover:scale-110 transition-transform">
                {div.icon}
              </div>
            </AppTooltip>
          ))}
          {projectDivIds.length > 5 && (
            <AppTooltip content={`${projectDivIds.length - 5} more divisions`} followCursor>
              <div className="text-sm text-gray-600 cursor-pointer">+{projectDivIds.length - 5}</div>
            </AppTooltip>
          )}
        </div>
      ) : (
        <span className="text-sm font-semibold text-gray-600">—</span>
      )}
    </div>
  );
  const col7 = (
    <div className="flex items-center gap-1.5 flex-shrink-0" onClick={(e) => e.stopPropagation()}>
      {tabButtons.map((btn) => (
        <button
          key={btn.key}
          type="button"
          onClick={(e) => {
            e.preventDefault();
            e.stopPropagation();
            navigate(projectHref(btn.tab));
          }}
          className="relative group/btn w-8 h-8 rounded-lg bg-gray-100 hover:bg-gray-200 border border-gray-200 hover:border-gray-300 flex items-center justify-center text-sm transition-all hover:scale-[1.05]"
          title={btn.label}
        >
          {btn.icon}
          <span className="absolute left-1/2 -translate-x-1/2 bottom-full mb-1 px-2 py-1 bg-gray-900 text-white text-sm rounded whitespace-nowrap opacity-0 group-hover/btn:opacity-100 pointer-events-none z-20 transition-opacity">
            {btn.label}
            <span className="absolute -bottom-1 left-1/2 -translate-x-1/2 w-2 h-2 bg-gray-900 rotate-45" />
          </span>
        </button>
      ))}
    </div>
  );

  if (variant === 'row') {
    return (
      <tr
        onClick={() => navigate(projectHref())}
        className="group hover:bg-gray-50 cursor-pointer transition-colors"
      >
        <td className="px-3 py-2 align-middle">{col1}</td>
        <td className="px-3 py-2 align-middle">{colAddress}</td>
        <td className="px-3 py-2 align-middle">{col2}</td>
        <td className="px-3 py-2 align-middle">{col3}</td>
        <td className="px-3 py-2 align-middle">{col4}</td>
        <td className="px-3 py-2 align-middle">{col5}</td>
        <td className="px-3 py-2 align-middle">{col6}</td>
        <td className="px-3 py-2 align-middle">{colDivisions}</td>
        {SHOW_PROJECT_LIST_SHORTCUTS ? <td className="px-3 py-2 align-middle">{col7}</td> : null}
      </tr>
    );
  }

  return (
    <Link
      to={projectHref()}
      className={uiCx('group block p-4 transition-all duration-200 hover:border-gray-300', PROJECT_LIST_MIN_WIDTH, uiBorders.subtle, uiRadius.card, uiColors.surface, 'hover:shadow-md')}
    >
      <div className={uiCx('grid gap-2 sm:gap-3 lg:gap-4 items-center overflow-hidden', PROJECT_LIST_GRID_CLASS)}>
        {col1}
        {colAddress}
        {col2}
        {col3}
        {col4}
        {col5}
        {col6}
        {colDivisions}
        {SHOW_PROJECT_LIST_SHORTCUTS ? col7 : null}
      </div>
    </Link>
  );
}

const getDivisionIcon = (label: string, suppressNativeTitle?: boolean) => (
  <DivisionIcon label={label} size={16} suppressNativeTitle={suppressNativeTitle} />
);

function ProjectListCard({ project, projectDivisions, projectStatuses, projectBasePath = '/projects' }:{ project: Project, projectDivisions?: any[], projectStatuses: any[]; projectBasePath?: string }){
  const navigate = useNavigate();
  
  // Use cover image URL from project data (same image as General Information); API returns /files/... without JWT
  const src = withFileAccessTokenIfNeeded(project.cover_image_url) || '/ui/assets/placeholders/project.png';
  
  // Use client name from project data
  const clientName = project.client_display_name || project.client_name || '';

  // Use project divisions from parent (passed as prop, no individual loading)
  // This prevents "popping" updates after initial render
  // Use only data from backend - no additional queries to prevent "popping"
  const status = project.status_label || '';
  const statusLabel = String(status || '').trim();
  const progress = Math.max(0, Math.min(100, Number(project.progress ?? 0)));
  const start = getProjectListStartDate(project);
  const eta = (project.date_eta || '').slice(0,10);
  const projectAdminId = project.project_admin_id || null;
  const actualValue = project.cost_actual || 0;
  
  const proposalsTotal = Number((project as any).proposal_card_total || 0);
  const estimatedValue = proposalsTotal > 0 ? proposalsTotal : (project.service_value || 0);
  
  const projectDivIds = project.project_division_ids || [];
  
  // Get employees data for avatars
  const { data: employeesData } = useQuery({ 
    queryKey:['employees-for-projects-cards'], 
    queryFn: ()=> api<any[]>('GET','/employees'), 
    staleTime: 300_000
  });
  const employees = employeesData || [];
  
  // Resolve Project Admin employee for avatar
  const projectAdmin = useMemo(() => {
    if (!projectAdminId) return null;
    return employees.find((e: any) => String(e.id) === String(projectAdminId)) || null;
  }, [projectAdminId, employees]);

  // Use list payload so name/avatar show before /employees loads
  const listAdminName = (project as any).project_admin_name;
  const listAdminAvatarFileId = (project as any).project_admin_avatar_file_id;
  const adminDisplayNameCard = listAdminName || (projectAdmin && getUserDisplayName(projectAdmin)) || '—';
  const userForAdminCard = projectAdmin ?? (listAdminName || listAdminAvatarFileId
    ? { name: listAdminName, profile_photo_file_id: listAdminAvatarFileId, first_name: listAdminName }
    : null);
  
  const divisionValuePcts = ((project as any).division_value_pcts || {}) as Record<string, number>;
  const calculatedPercentages = useMemo(() => {
    const result: { [key: string]: number } = {};
    projectDivIds.forEach((id) => {
      result[String(id)] = Number(divisionValuePcts[String(id)] || 0);
    });
    return result;
  }, [projectDivIds, divisionValuePcts]);
  
  // Get division icons and labels with percentages (only if projectDivisions is already loaded)
  const divisionIcons = useMemo(() => {
    if (!Array.isArray(projectDivIds) || projectDivIds.length === 0 || !projectDivisions) return [];
    const icons: Array<{ icon: ReactNode; label: string; id: string; percentage: number }> = [];
    for (const divId of projectDivIds.slice(0, 5)) {
      for (const div of (projectDivisions || [])) {
        if (String(div.id) === String(divId)) {
          icons.push({ 
            icon: getDivisionIcon(div.label, true), 
            label: div.label,
            id: String(div.id),
            percentage: calculatedPercentages[String(divId)] || 0
          });
          break;
        }
        for (const sub of (div.subdivisions || [])) {
          if (String(sub.id) === String(divId)) {
            icons.push({ 
              icon: getDivisionIcon(div.label, true), 
              label: `${div.label} - ${sub.label}`,
              id: String(sub.id),
              percentage: calculatedPercentages[String(divId)] || 0
            });
            break;
          }
        }
        if (icons.length > 0 && icons[icons.length - 1].id === String(divId)) break;
      }
    }
    return icons;
  }, [projectDivIds, projectDivisions, calculatedPercentages]);

  // Tab icons and navigation - same style as Opportunities cards (w-8 h-8 rounded-lg)
  const tabButtons = [
    { key: 'reports', icon: '📝', label: 'Notes/History', tab: 'reports' },
    { key: 'dispatch', icon: '👷', label: 'Dispatch', tab: 'dispatch' },
    { key: 'timesheet', icon: '⏰', label: 'Timesheet', tab: 'timesheet' },
    { key: 'files', icon: '📁', label: 'Files', tab: 'files' },
    { key: 'proposal', icon: '📄', label: 'Proposal', tab: 'proposal' },
    { key: 'pricing', icon: '💰', label: 'Pricing', tab: 'pricing' },
    { key: 'orders', icon: '🛒', label: 'Orders', tab: 'orders' },
  ];

  return (
    <Link 
      to={`${projectBasePath}/${encodeURIComponent(String(project.id))}`} 
      className={uiCx('group relative block h-full transition-all duration-200 hover:-translate-y-0.5 hover:border-gray-300', uiBorders.subtle, uiRadius.card, uiColors.surface, 'hover:shadow-md')}
    >
      <div className="p-4 flex flex-col gap-3">
        {/* Top row: thumb + title */}
        <div className="flex gap-4">
          <div className="w-24 h-20 flex-shrink-0">
            <div className="w-full h-full bg-gray-100 rounded-lg overflow-hidden relative">
              <img className="w-full h-full object-cover" src={src} alt={project.name || 'Project'} />
              <div className="absolute inset-0 bg-gradient-to-t from-black/10 to-transparent" />
            </div>
          </div>

          <div className="flex-1 min-w-0">
            <div className="flex items-start justify-between gap-2">
              <div className={uiCx(uiTypography.overline, 'truncate min-w-0')}>{clientName || 'No client'}</div>
              <ProjectFavoriteButton projectId={String(project.id)} favorited={!!project.favorited} />
            </div>
            <div className="min-w-0">
              <div className="text-sm font-bold text-gray-900 group-hover:text-[#7f1010] transition-colors whitespace-normal break-words">
                {project.name || 'Project'}
              </div>
              <div className="text-sm font-semibold text-gray-900 break-words">{project.code || '—'}</div>
            </div>

            {/* Quick access - same style as Opportunities (w-8 h-8 rounded-lg) */}
            <div className="mt-2 flex items-center gap-2 flex-wrap">
              {tabButtons.map((btn) => (
                <button
                  key={btn.key}
                  onClick={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    navigate(`${projectBasePath}/${encodeURIComponent(String(project.id))}?tab=${btn.tab}`);
                  }}
                  className="relative group/btn w-8 h-8 rounded-lg bg-gray-100 hover:bg-gray-200 border border-gray-200 hover:border-gray-300 flex items-center justify-center text-sm transition-all hover:scale-[1.05]"
                  title={btn.label}
                >
                  {btn.icon}
                  <div className="absolute left-1/2 -translate-x-1/2 bottom-full mb-1 px-2 py-1 bg-gray-900 text-white text-sm rounded whitespace-nowrap opacity-0 group-hover/btn:opacity-100 transition-opacity pointer-events-none z-20">
                    {btn.label}
                    <div className="absolute -bottom-1 left-1/2 -translate-x-1/2 w-2 h-2 bg-gray-900 rotate-45"></div>
                  </div>
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Progress bar */}
        <div>
          <div className="flex items-center gap-3">
            <div className="flex-1 h-3 bg-gray-200 rounded-full overflow-hidden">
              <div className="h-full bg-brand-red rounded-full transition-all" style={{ width: `${progress}%` }} />
            </div>
            <span className="text-sm font-semibold text-gray-700 w-12 text-right">{progress}%</span>
          </div>
        </div>

        <div className="border-t border-black/5" />

        {/* Fields */}
        <div className="grid grid-cols-2 gap-3">
          <div className="min-w-0">
            <div className={uiCx(uiTypography.overline, 'mb-0.5')}>Start Date</div>
            <div className="text-sm font-semibold text-gray-900 truncate">{start || '—'}</div>
          </div>
          <div className="min-w-0">
            <div className={uiCx(uiTypography.overline, 'mb-0.5')}>End Date</div>
            <div className="text-sm font-semibold text-gray-900 truncate">{eta || '—'}</div>
          </div>
          <div className="min-w-0">
            <div className={uiCx(uiTypography.overline, 'mb-0.5')}>Project Admin</div>
            {!userForAdminCard && !listAdminName ? (
              <div className="text-sm font-semibold text-gray-600">—</div>
            ) : (
              <div className="flex items-center gap-2">
                <UserAvatar user={userForAdminCard} size="sm" showTooltip={true} tooltipText={adminDisplayNameCard} />
                <div className="text-sm font-semibold text-gray-900 truncate">{adminDisplayNameCard}</div>
              </div>
            )}
          </div>
          <div className="min-w-0">
            <div className={uiCx(uiTypography.overline, 'mb-0.5')}>Estimated Value</div>
            <div className="h-5 flex items-center">
              <div className="text-sm font-semibold text-[#7f1010] truncate w-full">
                {estimatedValue > 0 ? `$${estimatedValue.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : '—'}
              </div>
            </div>
          </div>
        </div>
        {actualValue > 0 && (
          <div>
            <div className={uiCx(uiTypography.overline, 'mb-0.5')}>Actual Value</div>
            <div className="text-sm font-semibold text-[#7f1010]">${actualValue.toLocaleString()}</div>
          </div>
        )}

        <div className="border-t border-black/5" />

        {/* Bottom row: divisions (left) + status (right) */}
        <div className="flex items-center justify-between gap-2">
          <div className="min-w-0">
            {divisionIcons.length > 0 ? (
              <div className="flex items-center gap-2 flex-wrap">
                {divisionIcons.map((div, idx) => (
                  <AppTooltip
                    key={idx}
                    content={div.label}
                    placement="bottom"
                    className="flex flex-col items-center"
                  >
                    <div className="flex items-center justify-center cursor-pointer hover:scale-110 transition-transform">
                      {div.icon}
                    </div>
                    <div className="text-[10px] font-semibold text-gray-600 mt-0.5">
                      {Math.round(div.percentage || 0)}%
                    </div>
                  </AppTooltip>
                ))}
                {projectDivIds.length > 5 && (
                  <AppTooltip
                    content={`${projectDivIds.length - 5} more divisions`}
                    placement="bottom"
                  >
                    <div className="text-sm text-gray-600 cursor-pointer">
                      +{projectDivIds.length - 5}
                    </div>
                  </AppTooltip>
                )}
              </div>
            ) : (
              <div className="text-sm font-semibold text-gray-600">No division</div>
            )}
          </div>

          <div className="relative flex-shrink-0">
            {statusLabel ? (
              <AppBadge
                variant={getProjectStatusBadgeVariant(statusLabel, projectStatuses)}
                className="max-w-[10rem] truncate"
              >
                {statusLabel}
              </AppBadge>
            ) : (
              <span className={uiTypography.helper}>—</span>
            )}
          </div>
        </div>
      </div>
    </Link>
  );
}

function UserInline({ id }:{ id:string }){
  // Disable query to prevent "popping" - show ID or placeholder instead
  // Can be enabled later if needed, or fetch user names in backend batch
  return <span className="font-semibold">—</span>;
}


