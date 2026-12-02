import { useQuery } from '@tanstack/react-query';
import { ClipboardList } from 'lucide-react';
import FadeInOnMount from '@/components/FadeInOnMount';
import LoadingOverlay from '@/components/LoadingOverlay';
import { useAnimationReady } from '@/contexts/AnimationReadyContext';
import { AppBadge } from '@/components/ui';
import { api } from '@/lib/api';
import { formatDateLocal } from '@/lib/dateUtils';
import type { FieldworkInboxRecord, FieldworkInboxResponse } from '@/types/fieldwork';
import { resolveWidgetBusinessLine, getServicePathsForLine } from '../homeBusinessLine';
import type { MeForHomeWidgets } from '../widgetVisibility';
import {
  HomeWidgetList,
  HomeWidgetListEmpty,
  HomeWidgetListFooter,
  HomeWidgetListRow,
} from '../HomeWidgetList';

const STATUS_OPTIONS = new Set([
  'pending',
  'draft',
  'submitted',
  'changes_requested',
  'approved',
  'all',
]);

type ListFieldReportsWidgetProps = {
  config?: { limit?: number; status?: string; business_line?: string };
};

function kindLabel(kind: string | null | undefined): string {
  const k = (kind || '').toLowerCase();
  if (k === 'site_assessment') return 'Site Assessment';
  if (k === 'work_report') return 'Work Report';
  return kind || 'Field report';
}

function statusBadge(status: string | null | undefined, pendingReview?: boolean) {
  const st = (status || '').toLowerCase();
  if (st === 'approved') return <AppBadge variant="success">Approved</AppBadge>;
  if (st === 'submitted' || pendingReview) return <AppBadge variant="warning">Pending review</AppBadge>;
  if (st === 'changes_requested') return <AppBadge variant="danger">Changes requested</AppBadge>;
  if (st === 'superseded') return <AppBadge variant="neutral">Superseded</AppBadge>;
  return <AppBadge variant="neutral">Draft</AppBadge>;
}

function fmtWhen(iso: string | null | undefined): string {
  if (!iso) return '';
  try {
    return formatDateLocal(new Date(iso));
  } catch {
    return '';
  }
}

function rowMeta(row: FieldworkInboxRecord): string {
  const parts = [kindLabel(row.kind)];
  const when = fmtWhen(row.submitted_at || row.updated_at || row.created_at);
  if (when) parts.push(when);
  if (row.project_code) parts.push(row.project_code);
  return parts.join(' · ');
}

export function ListFieldReportsWidget({ config }: ListFieldReportsWidgetProps) {
  const { ready } = useAnimationReady();
  const { data: me } = useQuery({
    queryKey: ['me'],
    queryFn: () => api<MeForHomeWidgets>('GET', '/auth/me'),
  });
  const businessLine = resolveWidgetBusinessLine(config, me);
  const limit = Math.min(Math.max(1, config?.limit ?? 5), 20);
  const rawStatus = String(config?.status || 'pending');
  const status = STATUS_OPTIONS.has(rawStatus) ? rawStatus : 'pending';

  const qs = new URLSearchParams();
  qs.set('limit', String(limit));
  qs.set('page', '1');
  qs.set('business_line', businessLine);
  if (status && status !== 'all') qs.set('status', status);

  const fieldReportsBase = getServicePathsForLine(businessLine).fieldReports;
  const inboxTo = status === 'pending' ? `${fieldReportsBase}?status=pending` : fieldReportsBase;

  const { data, isLoading, error } = useQuery({
    queryKey: ['home-list-field-reports', businessLine, limit, status],
    queryFn: () => api<FieldworkInboxResponse>('GET', `/fieldwork/records?${qs.toString()}`),
    staleTime: 60_000,
  });

  if (isLoading) {
    return (
      <div className="flex h-full min-h-0 w-full flex-col">
        <LoadingOverlay isLoading minHeight="min-h-[120px]" className="min-h-0 flex-1">
          <div className="min-h-[120px]" />
        </LoadingOverlay>
      </div>
    );
  }
  if (error) {
    return (
      <div className="flex h-full min-h-0 w-full flex-col items-center justify-center">
        <div className="text-sm text-red-500">Failed to load field reports</div>
      </div>
    );
  }

  const list = data?.items ?? [];
  const emptyTitle = status === 'pending' ? 'No reports waiting for review' : 'No field reports';

  return (
    <FadeInOnMount enabled={ready} className="flex h-full min-h-0 w-full flex-col">
      <HomeWidgetList>
        {list.length === 0 ? (
          <HomeWidgetListEmpty icon={<ClipboardList className="h-5 w-5" />} title={emptyTitle} />
        ) : (
          list.map((row) => (
            <HomeWidgetListRow
              key={row.id}
              to={`${fieldReportsBase}/${row.project_id}/${row.id}`}
              title={row.project_name || row.project_code || 'Project'}
              meta={rowMeta(row)}
              trailing={statusBadge(row.status, row.pending_review)}
            />
          ))
        )}
      </HomeWidgetList>
      {list.length > 0 && (
        <HomeWidgetListFooter to={inboxTo} label="View all field reports →" />
      )}
    </FadeInOnMount>
  );
}
