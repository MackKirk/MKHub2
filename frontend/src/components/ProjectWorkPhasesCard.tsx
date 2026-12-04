import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import toast from 'react-hot-toast';
import { CheckSquare2, ListChecks, Pencil, Plus, Square, Trash2 } from 'lucide-react';
import { ApiError, api, formatApiErrorDetail } from '@/lib/api';
import ProjectWorkPhasePasteModal from '@/components/ProjectWorkPhasePasteModal';
import {
  AppButton,
  AppCard,
  AppEmptyState,
  AppListRowIconButton,
  AppSectionHeader,
  uiCx,
  uiSpacing,
  uiTypography,
} from '@/components/ui';

export type WorkPhase = {
  id: string;
  key: string;
  label: string;
  done: boolean;
  sort: number;
  source_template_id?: string | null;
  source_template_name?: string | null;
};

export type WorkPhasePayload = PhasesPayload;

type PhasesPayload = {
  work_phases: WorkPhase[];
  progress?: number | null;
  progress_from_phases?: number | null;
};

type Props = {
  projectId: string;
  businessLine?: string | null;
  canEdit: boolean;
  useDesignSystem?: boolean;
  /** When project payload already has phases, use as initial; still refetch on actions. */
  initialPhases?: WorkPhase[] | null;
  onProgressSynced?: (progress: number | null | undefined) => void;
  /** Let the project foreman check phases off even without project edit access. */
  foremanCanToggle?: boolean;
  /** Render without its own card so it can live inside a shared card. */
  embedded?: boolean;
  /** Keep the phase list this many rows tall; extra phases scroll inside it. */
  visibleRows?: number;
};

export default function ProjectWorkPhasesCard({
  projectId,
  canEdit,
  useDesignSystem = true,
  initialPhases,
  onProgressSynced,
  foremanCanToggle = false,
  embedded = false,
  visibleRows,
}: Props) {
  const qc = useQueryClient();
  const { data: workflow } = useQuery({
    queryKey: ['project-workflow', projectId],
    queryFn: () =>
      api<{ foreman?: { is_current_user?: boolean } }>(
        'GET',
        `/projects/${encodeURIComponent(projectId)}/workflow`
      ),
    enabled: !!projectId && foremanCanToggle && !canEdit,
  });
  const canToggle = canEdit || Boolean(foremanCanToggle && workflow?.foreman?.is_current_user);

  const [pasteOpen, setPasteOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingValue, setEditingValue] = useState('');
  const { data, isLoading } = useQuery({
    queryKey: ['project-work-phases', projectId],
    queryFn: () => api<PhasesPayload>('GET', `/projects/${encodeURIComponent(projectId)}/work-phases`),
    enabled: !!projectId,
    initialData:
      initialPhases && initialPhases.length
        ? {
            work_phases: initialPhases,
            progress: null,
            progress_from_phases: null,
          }
        : undefined,
  });

  const phases = useMemo(() => {
    const rows = Array.isArray(data?.work_phases) ? [...data!.work_phases!] : [];
    return rows.sort((a, b) => (a.sort || 0) - (b.sort || 0));
  }, [data?.work_phases]);

  const syncProjectCache = (payload: PhasesPayload) => {
    qc.setQueryData(['project-work-phases', projectId], payload);
    qc.setQueryData(['project', projectId], (old: Record<string, unknown> | undefined) =>
      old
        ? {
            ...old,
            work_phases: payload.work_phases,
            progress: payload.progress,
          }
        : old
    );
    onProgressSynced?.(payload.progress);
    // The workflow card's Complete work button depends on these phases.
    qc.invalidateQueries({ queryKey: ['project-workflow', projectId] });
  };

  const phasesKey = ['project-work-phases', projectId] as const;
  const toggleKey = ['work-phase-toggle', projectId] as const;

  const toggleMut = useMutation({
    mutationKey: toggleKey,
    // Same scope = run one after another. Each PATCH rewrites the whole phase list on the
    // server, so parallel requests for different phases could overwrite each other.
    scope: { id: `work-phase-toggle:${projectId}` },
    mutationFn: ({ phaseId, done }: { phaseId: string; done: boolean }) =>
      api<PhasesPayload>(
        'PATCH',
        `/projects/${encodeURIComponent(projectId)}/work-phases/${encodeURIComponent(phaseId)}`,
        { done }
      ),
    // Flip the checkbox immediately; the server response only confirms it.
    onMutate: async ({ phaseId, done }) => {
      await qc.cancelQueries({ queryKey: phasesKey });
      const previous = qc.getQueryData<PhasesPayload>(phasesKey);
      if (previous) {
        const next = previous.work_phases.map((p) => (p.id === phaseId ? { ...p, done } : p));
        const doneCount = next.filter((p) => p.done).length;
        qc.setQueryData<PhasesPayload>(phasesKey, {
          ...previous,
          work_phases: next,
          progress_from_phases: next.length ? Math.round((100 * doneCount) / next.length) : null,
        });
      }
      return { previous };
    },
    onSuccess: (payload) => {
      // With several clicks in flight, only the last response may overwrite the list,
      // otherwise an older answer would briefly undo a newer click.
      if (qc.isMutating({ mutationKey: toggleKey }) > 1) return;
      qc.setQueryData(phasesKey, payload);
      // Updating the whole project re-renders the page, so let the checkbox paint first.
      window.setTimeout(() => syncProjectCache(payload), 0);
    },
    onError: (err, _vars, context) => {
      if (context?.previous) qc.setQueryData(phasesKey, context.previous);
      qc.invalidateQueries({ queryKey: phasesKey });
      toast.error(
        err instanceof ApiError
          ? formatApiErrorDetail(err) || err.message
          : 'Could not update phase'
      );
    },
  });

  const removeMut = useMutation({
    mutationFn: (phaseId: string) =>
      api<PhasesPayload>(
        'DELETE',
        `/projects/${encodeURIComponent(projectId)}/work-phases/${encodeURIComponent(phaseId)}`
      ),
    onSuccess: (payload) => {
      syncProjectCache(payload);
    },
    onError: () => toast.error('Could not remove phase'),
  });

  const renameMut = useMutation({
    // Same scope as the checkbox saves: each PATCH rewrites the whole phase list on the server.
    scope: { id: `work-phase-toggle:${projectId}` },
    mutationFn: ({ phaseId, label }: { phaseId: string; label: string }) =>
      api<PhasesPayload>(
        'PATCH',
        `/projects/${encodeURIComponent(projectId)}/work-phases/${encodeURIComponent(phaseId)}`,
        { label }
      ),
    onSuccess: (payload) => {
      syncProjectCache(payload);
      setEditingId(null);
    },
    onError: (err) => {
      toast.error(
        err instanceof ApiError ? formatApiErrorDetail(err) || err.message : 'Could not rename phase'
      );
    },
  });

  const startEditing = (phase: WorkPhase) => {
    setEditingId(phase.id);
    setEditingValue(phase.label);
  };

  const commitEditing = (phase: WorkPhase) => {
    const label = editingValue.trim();
    if (!label || label === phase.label) {
      setEditingId(null);
      return;
    }
    renameMut.mutate({ phaseId: phase.id, label });
  };

  const doneCount = phases.filter((p) => p.done).length;
  const pct =
    typeof data?.progress_from_phases === 'number'
      ? data.progress_from_phases
      : phases.length
        ? Math.round((100 * doneCount) / phases.length)
        : null;

  // One row is the h-8 remove control; space-y-1.5 is the gap between rows.
  // Min height keeps the default of N rows; flex-1 lets the list grow when the Field Brief is taller.
  const pinActions = embedded && !!visibleRows;
  const listBoxStyle = visibleRows
    ? { minHeight: `calc(${visibleRows} * 2rem + ${Math.max(visibleRows - 1, 0)} * 0.375rem)` }
    : undefined;
  const listBoxClass = visibleRows
    ? uiCx('overflow-y-auto pr-1', pinActions && 'min-h-0 flex-1')
    : undefined;

  const body = (
    <div className={pinActions ? 'flex min-h-0 flex-1 flex-col gap-3' : 'space-y-3'}>
      {isLoading && !phases.length ? (
        <div className={listBoxClass} style={listBoxStyle}>
          <p className={uiTypography.helper}>Loading…</p>
        </div>
      ) : phases.length === 0 ? (
        <div className={listBoxClass} style={listBoxStyle}>
          <AppEmptyState
            title="No progress phases yet"
            description="Use + to paste a list of tasks."
            className="border-0 bg-transparent p-0 shadow-none"
          />
        </div>
      ) : (
        <>
          <div className="flex items-center justify-between gap-2">
            <p className={uiTypography.helper}>
              {doneCount}/{phases.length} done
              {pct != null ? ` · ${pct}%` : ''}
            </p>
          </div>
          <ul className={uiCx('space-y-1.5', listBoxClass)} style={listBoxStyle}>
            {phases.map((phase) => {
              // The checkbox already reflects the click, so toggling is never blocked while saving.
              const busy = removeMut.isPending && removeMut.variables === phase.id;
              return (
                <li key={phase.id} className="flex items-center gap-1">
                  {editingId === phase.id ? (
                    <div className="flex min-w-0 flex-1 items-center gap-2.5 px-2">
                      <span className="flex shrink-0 text-gray-300">
                        <Square className="h-4.5 w-4.5" aria-hidden />
                      </span>
                      <input
                        autoFocus
                        value={editingValue}
                        maxLength={255}
                        disabled={renameMut.isPending}
                        aria-label={`Rename ${phase.label}`}
                        onChange={(e) => setEditingValue(e.target.value)}
                        onFocus={(e) => e.currentTarget.select()}
                        onBlur={() => commitEditing(phase)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') {
                            e.preventDefault();
                            commitEditing(phase);
                          } else if (e.key === 'Escape') {
                            e.preventDefault();
                            setEditingId(null);
                          }
                        }}
                        className="h-8 min-w-0 flex-1 rounded-lg border border-gray-300 px-2.5 text-sm font-medium text-gray-900 outline-none focus:border-brand-red focus:ring-2 focus:ring-brand-red/20"
                      />
                    </div>
                  ) : (
                  <button
                    type="button"
                    disabled={!canToggle || busy}
                    onClick={() =>
                      canToggle && toggleMut.mutate({ phaseId: phase.id, done: !phase.done })
                    }
                    className={uiCx(
                      'flex min-w-0 flex-1 items-center gap-2.5 rounded-lg px-2 py-1.5 text-left transition-colors',
                      canToggle ? 'hover:bg-gray-50' : 'cursor-default',
                      phase.done ? 'opacity-80' : ''
                    )}
                  >
                    <span className="flex shrink-0 text-brand-red">
                      {phase.done ? (
                        <CheckSquare2 className="h-4.5 w-4.5" aria-hidden />
                      ) : (
                        <Square className="h-4.5 w-4.5 text-gray-400" aria-hidden />
                      )}
                    </span>
                    <span className="min-w-0">
                      <span
                        className={uiCx(
                          'block text-sm leading-none text-gray-900',
                          phase.done ? 'text-gray-500 line-through' : 'font-medium'
                        )}
                      >
                        {phase.label}
                      </span>
                    </span>
                  </button>
                  )}
                  {canEdit && editingId !== phase.id ? (
                    <AppListRowIconButton
                      label={`Edit ${phase.label}`}
                      icon={<Pencil className="h-4 w-4" />}
                      className="shrink-0"
                      onClick={() => startEditing(phase)}
                    />
                  ) : null}
                  {canEdit ? (
                    <AppListRowIconButton
                      label={`Remove ${phase.label}`}
                      icon={<Trash2 className="h-4 w-4" />}
                      disabled={busy}
                      className="shrink-0"
                      onClick={() => removeMut.mutate(phase.id)}
                    />
                  ) : null}
                </li>
              );
            })}
          </ul>
        </>
      )}
    </div>
  );

  const phasesHeader = (
    <AppSectionHeader
      title="Job progress"
      icon={<ListChecks className="h-4 w-4" />}
      action={
        canEdit ? (
          <AppButton
            type="button"
            variant="secondary"
            size="sm"
            className="!px-2"
            leftIcon={<Plus className="h-4 w-4" />}
            onClick={() => setPasteOpen(true)}
            aria-label="Add tasks (paste a list)"
            title="Add tasks (paste a list)"
          />
        ) : null
      }
    />
  );

  return (
    <>
      {useDesignSystem ? (
        embedded ? (
          <section className={pinActions ? 'flex h-full min-h-0 flex-1 flex-col' : undefined}>
            {phasesHeader}
            <div className={pinActions ? 'mt-3 flex min-h-0 flex-1 flex-col' : 'mt-3'}>{body}</div>
          </section>
        ) : (
          <AppCard bodyClassName={uiSpacing.cardPadding}>
            {phasesHeader}
            <div className="mt-3">{body}</div>
          </AppCard>
        )
      ) : (
        <div className="rounded-xl border border-gray-200 bg-white p-4 shadow-sm">
          <h3 className="text-sm font-semibold text-gray-900">Job progress</h3>
          <p className="mt-1 text-xs text-gray-500">
            Checklist for this job — not system Tasks.
          </p>
          <div className="mt-3">{body}</div>
        </div>
      )}

      <ProjectWorkPhasePasteModal
        open={pasteOpen}
        onClose={() => setPasteOpen(false)}
        projectId={projectId}
        existingLabels={phases.map((p) => p.label)}
        onAdded={syncProjectCache}
      />
    </>
  );
}
