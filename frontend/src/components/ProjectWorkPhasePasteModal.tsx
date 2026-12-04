import { useEffect, useMemo, useRef, useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import toast from 'react-hot-toast';
import { Plus, Trash2 } from 'lucide-react';
import { ApiError, api, formatApiErrorDetail } from '@/lib/api';
import { parseTaskList } from '@/lib/parseTaskList';
import {
  AppButton,
  AppFormModal,
  AppListRowIconButton,
  AppTextarea,
  uiCx,
  uiLayout,
  uiTypography,
} from '@/components/ui';
import type { WorkPhasePayload } from '@/components/ProjectWorkPhasesCard';

type Row = { id: number; text: string };

type Props = {
  open: boolean;
  onClose: () => void;
  projectId: string;
  /** Labels already on the checklist (matched case-insensitively; those lines are skipped). */
  existingLabels: string[];
  onAdded: (payload: WorkPhasePayload & { added?: number }) => void;
};

export default function ProjectWorkPhasePasteModal({
  open,
  onClose,
  projectId,
  existingLabels,
  onAdded,
}: Props) {
  const [text, setText] = useState('');
  const [rows, setRows] = useState<Row[]>([]);
  const nextId = useRef(1);

  const makeRows = (labels: string[]): Row[] => labels.map((t) => ({ id: nextId.current++, text: t }));

  useEffect(() => {
    if (!open) return;
    setText('');
    setRows([]);
  }, [open]);

  const existing = useMemo(
    () => new Set(existingLabels.map((l) => l.trim().toLowerCase())),
    [existingLabels]
  );

  const onPaste = (value: string) => {
    setText(value);
    // Re-reading the pasted text rebuilds the lines (manual edits below apply to the latest paste).
    setRows(makeRows(parseTaskList(value)));
  };

  const updateRow = (id: number, value: string) =>
    setRows((prev) => prev.map((r) => (r.id === id ? { ...r, text: value } : r)));

  const removeRow = (id: number) => setRows((prev) => prev.filter((r) => r.id !== id));

  const isDuplicate = (value: string) => existing.has(value.trim().toLowerCase());

  const labelsToAdd = useMemo(() => {
    const seen = new Set<string>();
    const out: string[] = [];
    for (const r of rows) {
      const label = r.text.trim();
      const key = label.toLowerCase();
      if (!label || existing.has(key) || seen.has(key)) continue;
      seen.add(key);
      out.push(label);
    }
    return out;
  }, [rows, existing]);

  const skipped = rows.filter((r) => r.text.trim() && isDuplicate(r.text)).length;

  const addMut = useMutation({
    mutationFn: () =>
      api<WorkPhasePayload & { added?: number }>(
        'POST',
        `/projects/${encodeURIComponent(projectId)}/work-phases/add-many`,
        { labels: labelsToAdd }
      ),
    // Same scope as the checkbox saves: the server rewrites the whole list on every change.
    scope: { id: `work-phase-toggle:${projectId}` },
    onSuccess: (payload) => {
      onAdded(payload);
      const n = payload.added ?? labelsToAdd.length;
      toast.success(n === 1 ? '1 task added' : `${n} tasks added`);
      onClose();
    },
    onError: (err) => {
      toast.error(
        err instanceof ApiError ? formatApiErrorDetail(err) || err.message : 'Could not add tasks'
      );
    },
  });

  const count = labelsToAdd.length;

  return (
    <AppFormModal
      open={open}
      onClose={() => {
        if (addMut.isPending) return;
        onClose();
      }}
      title="Add tasks to Job progress"
      description="Paste a list and each line becomes a task. You can edit or remove lines before adding."
      size="lg"
      footer={
        <div className={uiCx(uiLayout.actionsRow, 'w-full justify-end')}>
          <AppButton
            type="button"
            variant="secondary"
            size="sm"
            disabled={addMut.isPending}
            onClick={onClose}
          >
            Cancel
          </AppButton>
          <AppButton
            type="button"
            size="sm"
            loading={addMut.isPending}
            disabled={!count}
            onClick={() => addMut.mutate()}
          >
            {count ? `Add ${count} task${count === 1 ? '' : 's'}` : 'Add tasks'}
          </AppButton>
        </div>
      }
    >
      <div className="space-y-4">
        <AppTextarea
          id="work-phase-paste"
          label="Paste your list"
          value={text}
          onChange={(e) => onPaste(e.target.value)}
          rows={6}
          autoFocus
          placeholder={'• Implement a site safety plan.\n• Remove existing roof assembly.\n• Install new EPDM membrane.'}
        />
        <p className={uiTypography.helper}>
          Bullets and numbering are removed automatically. Lines that wrap are joined to the item above.
        </p>

        {rows.length > 0 ? (
          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <p className={uiTypography.controlLabel}>
                Tasks to add ({count})
                {skipped ? (
                  <span className="ml-2 font-normal text-gray-500">· {skipped} already on this project</span>
                ) : null}
              </p>
            </div>
            <ul className="max-h-[40vh] space-y-1.5 overflow-y-auto overscroll-contain pr-1">
              {rows.map((r, i) => {
                const dup = r.text.trim() && isDuplicate(r.text);
                return (
                  <li key={r.id} className="flex items-center gap-2">
                    <span className={uiCx(uiTypography.helper, 'w-6 shrink-0 text-right')}>{i + 1}.</span>
                    <input
                      value={r.text}
                      onChange={(e) => updateRow(r.id, e.target.value)}
                      maxLength={255}
                      aria-label={`Task ${i + 1}`}
                      className={uiCx(
                        'h-8 min-w-0 flex-1 rounded-lg border px-2.5 text-sm outline-none focus:border-brand-red focus:ring-2 focus:ring-brand-red/20',
                        dup ? 'border-gray-200 bg-gray-50 text-gray-400 line-through' : 'border-gray-300 text-gray-900'
                      )}
                    />
                    {dup ? (
                      <span className="shrink-0 rounded-full bg-gray-100 px-2 py-0.5 text-xs font-medium text-gray-600">
                        Already added
                      </span>
                    ) : null}
                    <AppListRowIconButton
                      label={`Remove task ${i + 1}`}
                      icon={<Trash2 className="h-4 w-4" />}
                      className="shrink-0"
                      onClick={() => removeRow(r.id)}
                    />
                  </li>
                );
              })}
            </ul>
            <AppButton
              type="button"
              variant="ghost"
              size="sm"
              leftIcon={<Plus className="h-3.5 w-3.5" />}
              onClick={() => setRows((prev) => [...prev, { id: nextId.current++, text: '' }])}
            >
              Add line
            </AppButton>
          </div>
        ) : null}
      </div>
    </AppFormModal>
  );
}
