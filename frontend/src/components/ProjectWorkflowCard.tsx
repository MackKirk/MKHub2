import { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useIsMutating, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import toast from 'react-hot-toast';
import {
  ArrowLeftRight,
  BellRing,
  CalendarCheck,
  CheckCircle2,
  ChevronRight,
  Circle,
  ClipboardCheck,
  Clock,
  Flag,
  HardHat,
  Hourglass,
  Loader2,
  Plus,
  Receipt,
  UserCheck,
  Users,
  Workflow,
  type LucideIcon,
} from 'lucide-react';
import { ApiError, api, formatApiErrorDetail } from '@/lib/api';
import {
  AppBadge,
  AppButton,
  AppCard,
  AppFormModal,
  AppSectionHeader,
  AppSelect,
  AppTextarea,
  getListCreateItemClassName,
  uiCx,
  uiLayout,
  uiListCreateItem,
  uiSpacing,
  uiTypography,
} from '@/components/ui';

type WorkflowStatus = { key: string; status_id: string; label: string; color?: string | null };

type WorkflowHistoryRow = {
  id: string;
  from_status_label?: string | null;
  to_status_label?: string | null;
  source: string;
  reason?: string | null;
  actor_name?: string | null;
  created_at?: string | null;
};

type WorkflowState = {
  workflow_key: string | null;
  status_label?: string | null;
  statuses: WorkflowStatus[];
  foreman: {
    worker_id: string | null;
    shift_date: string | null;
    ack_status: string | null;
    is_current_user: boolean;
  };
  phases: { total: number; done: number };
  completion_report: { id: string; status: string } | null;
  actions: {
    start_work: boolean;
    complete_work: boolean;
    mark_invoiced: boolean;
    close: boolean;
    force_transition: boolean;
  };
  history: WorkflowHistoryRow[];
};

type CompleteWorkResponse = { record: { id: string }; workflow: WorkflowState };

type TemplateChoice = { id: string; name: string };

const STEP_ICON: Record<string, LucideIcon> = {
  awaiting_crew: Users,
  crew_assigned: UserCheck,
  crew_notified: BellRing,
  confirmed: CalendarCheck,
  in_progress: HardHat,
  completion_review: ClipboardCheck,
  ready_to_bill: Receipt,
  waiting_payment: Hourglass,
  finished: Flag,
};

const ACK_LABEL: Record<string, string> = {
  pending: 'Not viewed yet',
  viewed: 'Viewed',
  accepted: 'Accepted',
  declined: 'Declined',
};

const SOURCE_LABEL: Record<string, string> = {
  auto: 'Automatic',
  scheduler: 'Start date',
  manual: 'Manual',
  action: 'Action',
};

const REPORT_STATUS_LABEL: Record<string, string> = {
  draft: 'Draft',
  changes_requested: 'Changes requested',
  submitted: 'Submitted',
  approved: 'Approved',
};

function formatWhen(iso?: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString();
}

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof ApiError ? formatApiErrorDetail(err.detail) || err.message : fallback;
}

type Props = {
  projectId: string;
  useDesignSystem?: boolean;
};

export default function ProjectWorkflowCard({ projectId, useDesignSystem = true }: Props) {
  const qc = useQueryClient();
  const nav = useNavigate();
  const location = useLocation();
  const [forceOpen, setForceOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const stepsRef = useRef<HTMLDivElement | null>(null);
  const [forceKey, setForceKey] = useState('');
  const [forceReason, setForceReason] = useState('');
  const [templateChoices, setTemplateChoices] = useState<TemplateChoice[] | null>(null);
  const [templateId, setTemplateId] = useState('');

  const queryKey = ['project-workflow', projectId];
  const base = `/projects/${encodeURIComponent(projectId)}/workflow`;

  const { data } = useQuery({
    queryKey,
    queryFn: () => api<WorkflowState>('GET', base),
    enabled: !!projectId,
    refetchInterval: 60_000,
  });

  // The status can also change without a click here (start-of-day scheduler, crew changes, another
  // user). When the polled workflow moves to a new step, refresh the project header too.
  const lastWorkflowKeyRef = useRef<string | null | undefined>(undefined);
  const workflowKey = data?.workflow_key;
  useEffect(() => {
    if (data === undefined) return;
    if (lastWorkflowKeyRef.current !== undefined && lastWorkflowKeyRef.current !== workflowKey) {
      void qc.invalidateQueries({ queryKey: ['project', projectId] });
      void qc.invalidateQueries({ queryKey: ['projects'] });
    }
    lastWorkflowKeyRef.current = workflowKey;
  }, [data, workflowKey, projectId, qc]);

  const refreshProject = () => {
    qc.invalidateQueries({ queryKey });
    qc.invalidateQueries({ queryKey: ['project', projectId] });
    qc.invalidateQueries({ queryKey: ['projects'] });
  };

  const applyState = (state: WorkflowState) => {
    qc.setQueryData(queryKey, state);
    refreshProject();
  };

  const completeMut = useMutation({
    mutationFn: (formTemplateId?: string) =>
      api<CompleteWorkResponse>('POST', `${base}/complete-work`, {
        form_template_id: formTemplateId || null,
      }),
    onSuccess: (res) => {
      setTemplateChoices(null);
      setTemplateId('');
      applyState(res.workflow);
      const params = new URLSearchParams(location.search);
      params.set('tab', 'fieldwork');
      params.set('fieldwork_record', res.record.id);
      nav(`${location.pathname}?${params.toString()}`);
    },
    onError: (err) => {
      if (err instanceof ApiError && err.status === 409) {
        const d = err.detail as { code?: string; templates?: TemplateChoice[] } | null;
        if (d && d.code === 'choose_completion_template' && Array.isArray(d.templates)) {
          setTemplateChoices(d.templates);
          setTemplateId(d.templates[0]?.id || '');
          return;
        }
      }
      if (err instanceof ApiError && err.status === 400) {
        const d = err.detail as { code?: string; message?: string; pending?: string[] } | null;
        if (d && d.code === 'no_completion_template') {
          toast.error(d.message || 'No completion report template is configured.', { duration: 10000 });
          return;
        }
        if (d && d.code === 'phases_incomplete') {
          const pending = (d.pending || []).filter(Boolean);
          toast.error(
            pending.length
              ? `Finish all phases first. Pending: ${pending.join(', ')}`
              : 'Finish all phases first.',
          );
          return;
        }
      }
      toast.error(errorMessage(err, 'Could not start the completion report'));
    },
  });

  const startMut = useMutation({
    mutationFn: () => api<WorkflowState>('POST', `${base}/start`, {}),
    onSuccess: (state) => {
      applyState(state);
      toast.success('Project is now In Progress');
    },
    onError: (err) => toast.error(errorMessage(err, 'Could not start the project')),
  });

  const billingMut = useMutation({
    mutationFn: (action: 'mark-invoiced' | 'close') =>
      api<WorkflowState>('POST', `${base}/${action}`, {}),
    onSuccess: (state, action) => {
      applyState(state);
      toast.success(action === 'close' ? 'Project finished' : 'Marked as invoiced');
    },
    onError: (err) => toast.error(errorMessage(err, 'Could not update the project')),
  });

  const forceMut = useMutation({
    mutationFn: () =>
      api<WorkflowState>('POST', `${base}/transition`, {
        workflow_key: forceKey,
        reason: forceReason.trim() || null,
      }),
    onSuccess: (state) => {
      applyState(state);
      setForceOpen(false);
      setForceKey('');
      setForceReason('');
      toast.success('Status updated');
    },
    onError: (err) => toast.error(errorMessage(err, 'Could not change the status')),
  });

  // Reads the Job progress checklist from the shared cache (never fetches here), so the
  // Complete work button reacts the moment a phase is checked, before the workflow reloads.
  const { data: livePhases } = useQuery({
    queryKey: ['project-work-phases', projectId],
    queryFn: () =>
      api<{ work_phases: { done: boolean }[] }>(
        'GET',
        `/projects/${encodeURIComponent(projectId)}/work-phases`,
      ),
    enabled: false,
  });
  // A phase checked a moment ago may still be saving; the server would reject an early click.
  const phaseSavesInFlight = useIsMutating({ mutationKey: ['work-phase-toggle', projectId] });

  // Keep the current step in view when the strip scrolls horizontally.
  useEffect(() => {
    const box = stepsRef.current;
    const el = box?.querySelector<HTMLElement>('[data-current="true"]');
    if (!box || !el) return;
    box.scrollTo({ left: Math.max(0, el.offsetLeft - box.clientWidth / 2 + el.clientWidth / 2), behavior: 'smooth' });
  }, [workflowKey, data !== undefined]);

  if (!data) return null;

  const statuses = data.statuses || [];
  const currentIndex = statuses.findIndex((s) => s.key === data.workflow_key);
  const inWorkflow = currentIndex >= 0;
  const { actions, foreman, phases, completion_report: report } = data;
  const liveRows = Array.isArray(livePhases?.work_phases) ? livePhases.work_phases : null;
  const phaseTotal = liveRows ? liveRows.length : phases.total;
  const phaseDone = liveRows ? liveRows.filter((p) => p.done).length : phases.done;
  const phasesPending = Math.max(0, phaseTotal - phaseDone);
  const reportInProgressHint =
    data.workflow_key === 'in_progress' && report?.status === 'changes_requested';

  const historyButton = (
    <AppButton
      type="button"
      variant="secondary"
      size="sm"
      className="!px-2"
      leftIcon={<Clock className="h-4 w-4" />}
      onClick={() => setHistoryOpen(true)}
      aria-label="Status history"
      title="Status history"
    />
  );

  const headerActions = (
    <div className="flex items-center gap-2">
      {actions.force_transition ? (
        <AppButton
          type="button"
          variant="secondary"
          size="sm"
          leftIcon={<ArrowLeftRight className="h-4 w-4" />}
          onClick={() => {
            setForceKey(data.workflow_key || statuses[0]?.key || '');
            setForceOpen(true);
          }}
        >
          Change status
        </AppButton>
      ) : null}
      {historyButton}
    </div>
  );

  const completeBlocked = phasesPending > 0 || phaseSavesInFlight > 0;
  const nextActions: {
    key: string;
    label: string;
    loading: boolean;
    disabled?: boolean;
    title?: string;
    onClick: () => void;
  }[] = [];
  if (actions.start_work) {
    nextActions.push({ key: 'start', label: 'Start work', loading: startMut.isPending, onClick: () => startMut.mutate() });
  }
  if (actions.complete_work) {
    nextActions.push({
      key: 'complete',
      label: report ? 'Open completion report' : 'Complete work',
      loading: completeMut.isPending,
      disabled: completeBlocked,
      title:
        phasesPending > 0
          ? `Finish all job phases first (${phaseDone}/${phaseTotal} done)`
          : phaseSavesInFlight > 0
            ? 'Saving job progress…'
            : undefined,
      onClick: () => completeMut.mutate(undefined),
    });
  }
  if (actions.mark_invoiced) {
    nextActions.push({
      key: 'invoice',
      label: 'Mark as invoiced',
      loading: billingMut.isPending,
      onClick: () => billingMut.mutate('mark-invoiced'),
    });
  }
  if (actions.close) {
    nextActions.push({
      key: 'close',
      label: 'Payment received — finish project',
      loading: billingMut.isPending,
      onClick: () => billingMut.mutate('close'),
    });
  }

  const body = (
    <div className="space-y-4">
      {!inWorkflow ? (
        <p className={uiTypography.helper}>
          Current status: <span className="font-medium text-gray-900">{data.status_label || '—'}</span>. It is outside
          the automatic workflow.
        </p>
      ) : null}

      <div ref={stepsRef} className="relative -mx-1 overflow-x-auto px-1 pb-1">
        <ol className="flex min-w-max items-stretch">
          {statuses.map((s, i) => {
            const done = inWorkflow && i < currentIndex;
            const current = inWorkflow && i === currentIndex;
            const Icon = STEP_ICON[s.key] || Circle;
            return (
              <li key={s.key} data-current={current ? 'true' : undefined} className="flex items-center">
                <div
                  className={uiCx(
                    'relative flex h-[4.5rem] w-[7.5rem] flex-col items-center justify-center gap-1 rounded-xl border px-2 text-center transition-colors',
                    current
                      ? 'border-brand-red bg-red-50 shadow-sm'
                      : done
                        ? 'border-green-200 bg-green-50/60'
                        : 'border-gray-200 bg-white',
                  )}
                  aria-current={current ? 'step' : undefined}
                >
                  <span
                    className={uiCx(
                      'flex h-7 w-7 items-center justify-center rounded-full',
                      current
                        ? 'bg-brand-red text-white'
                        : done
                          ? 'bg-green-100 text-green-700'
                          : 'bg-gray-100 text-gray-400',
                    )}
                  >
                    <Icon className="h-3.5 w-3.5" aria-hidden />
                  </span>
                  {done ? (
                    <CheckCircle2 className="absolute right-1.5 top-1.5 h-3.5 w-3.5 text-green-600" aria-hidden />
                  ) : null}
                  <span
                    className={uiCx(
                      'text-xs leading-tight',
                      current ? 'font-semibold text-gray-900' : done ? 'font-medium text-gray-700' : 'text-gray-500',
                    )}
                  >
                    {s.label}
                  </span>
                </div>
                {i < statuses.length - 1 ? (
                  <span
                    aria-hidden
                    className={uiCx(
                      'mx-1.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full border',
                      done
                        ? 'border-green-200 bg-green-100 text-green-700'
                        : 'border-gray-200 bg-white text-gray-300',
                    )}
                  >
                    <ChevronRight className="h-3.5 w-3.5" />
                  </span>
                ) : null}
              </li>
            );
          })}
        </ol>
      </div>

      {nextActions.length ? (
        <div className="-mt-2 space-y-1.5">
          {nextActions.map((act) => (
            <button
              key={act.key}
              type="button"
              disabled={act.disabled || act.loading}
              title={act.title}
              onClick={act.onClick}
              className={getListCreateItemClassName(
                'row',
                'min-h-[48px] disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:border-gray-300 disabled:hover:bg-white',
              )}
            >
              {act.loading ? (
                <Loader2 className="h-5 w-5 shrink-0 animate-spin text-gray-400" aria-hidden />
              ) : (
                <Plus className="h-5 w-5 shrink-0 text-gray-400" aria-hidden />
              )}
              <span className={uiListCreateItem.label}>{act.label}</span>
            </button>
          ))}
        </div>
      ) : null}

      {reportInProgressHint ? (
        <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
          The completion report was sent back for changes. Update it and submit again.
        </p>
      ) : null}

      {actions.complete_work && phasesPending > 0 ? (
        <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
          Complete work unlocks when every job phase is done ({phaseDone}/{phaseTotal} so far).
        </p>
      ) : null}

      {actions.start_work && foreman.shift_date && foreman.shift_date > new Date().toISOString().slice(0, 10) ? (
        <p className="rounded-lg border border-sky-200 bg-sky-50 px-3 py-2 text-sm text-sky-950">
          The planned start is {foreman.shift_date}. Starting now moves the project to In Progress before that day.
          The shift date stays the same.
        </p>
      ) : null}
    </div>
  );

  return (
    <>
      {useDesignSystem ? (
        <AppCard bodyClassName={uiSpacing.cardPadding}>
          <AppSectionHeader
            title="Project workflow"
            description="From crew assignment to billing. Most steps update automatically."
            icon={<Workflow className="h-4 w-4" />}
            action={headerActions}
          />
          <div className="mt-3">{body}</div>
        </AppCard>
      ) : (
        <div className="rounded-xl border border-gray-200 bg-white p-4 shadow-sm">
          <div className="flex items-center justify-between gap-3">
            <h3 className="text-sm font-semibold text-gray-900">Project workflow</h3>
            {headerActions}
          </div>
          <div className="mt-3">{body}</div>
        </div>
      )}

      <AppFormModal
        open={historyOpen}
        onClose={() => setHistoryOpen(false)}
        title="Status history"
        description="Every status change on this project, newest first."
        size="md"
        dialogClassName="!max-w-xl"
        formColumnClassName="w-full"
        footer={
          <div className={uiCx(uiLayout.actionsRow, 'w-full justify-end')}>
            <AppButton type="button" variant="secondary" size="sm" onClick={() => setHistoryOpen(false)}>
              Close
            </AppButton>
          </div>
        }
      >
        {data.history.length ? (
          <ol className="relative ml-1.5 space-y-4 border-l border-gray-200 pl-5">
            {data.history.map((h) => (
              <li key={h.id} className="relative">
                <span className="absolute -left-[1.65rem] top-1.5 h-2.5 w-2.5 rounded-full border-2 border-white bg-brand-red ring-1 ring-brand-red/30" />
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <span className="text-sm font-semibold text-gray-900">
                    {h.from_status_label ? `${h.from_status_label} → ` : ''}
                    {h.to_status_label}
                  </span>
                  <AppBadge variant="neutral">{SOURCE_LABEL[h.source] || h.source}</AppBadge>
                </div>
                <p className={uiTypography.helper}>
                  {[h.actor_name, formatWhen(h.created_at)].filter(Boolean).join(' · ')}
                </p>
                {h.reason ? <p className="mt-0.5 text-sm text-gray-600">{h.reason}</p> : null}
              </li>
            ))}
          </ol>
        ) : (
          <p className={uiTypography.helper}>No status changes yet.</p>
        )}
      </AppFormModal>

      <AppFormModal
        open={forceOpen}
        onClose={() => {
          if (!forceMut.isPending) setForceOpen(false);
        }}
        title="Change project status"
        description="Moves the project to any workflow step. Moving back to In Progress from a completed step returns the completion report to the foreman."
        size="md"
        footer={
          <div className={uiCx(uiLayout.actionsRow, 'w-full justify-end')}>
            <AppButton
              type="button"
              variant="secondary"
              size="sm"
              disabled={forceMut.isPending}
              onClick={() => setForceOpen(false)}
            >
              Cancel
            </AppButton>
            <AppButton
              type="button"
              size="sm"
              loading={forceMut.isPending}
              disabled={!forceKey || forceKey === data.workflow_key}
              onClick={() => forceMut.mutate()}
            >
              Change status
            </AppButton>
          </div>
        }
      >
        <div className="space-y-3">
          <AppSelect
            label="New status"
            value={forceKey}
            onChange={(e) => setForceKey(e.target.value)}
            options={statuses.map((s) => ({ value: s.key, label: s.label }))}
          />
          <AppTextarea
            label="Reason (optional)"
            value={forceReason}
            onChange={(e) => setForceReason(e.target.value)}
            rows={3}
          />
        </div>
      </AppFormModal>

      <AppFormModal
        open={templateChoices != null}
        onClose={() => {
          if (!completeMut.isPending) setTemplateChoices(null);
        }}
        title="Choose the completion report"
        size="md"
        footer={
          <div className={uiCx(uiLayout.actionsRow, 'w-full justify-end')}>
            <AppButton
              type="button"
              variant="secondary"
              size="sm"
              disabled={completeMut.isPending}
              onClick={() => setTemplateChoices(null)}
            >
              Cancel
            </AppButton>
            <AppButton
              type="button"
              size="sm"
              loading={completeMut.isPending}
              disabled={!templateId}
              onClick={() => completeMut.mutate(templateId)}
            >
              Continue
            </AppButton>
          </div>
        }
      >
        <AppSelect
          label="Template"
          value={templateId}
          onChange={(e) => setTemplateId(e.target.value)}
          options={(templateChoices || []).map((t) => ({ value: t.id, label: t.name }))}
        />
      </AppFormModal>
    </>
  );
}
