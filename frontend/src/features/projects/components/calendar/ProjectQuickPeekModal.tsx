import { useNavigate } from 'react-router-dom';
import {
  AppButton,
  AppModal,
  AppSectionHeader,
  appSectionPresetProps,
  uiCx,
  uiLayout,
} from '@/components/ui';
import {
  ProjectQuickPeekFieldBrief,
  ProjectQuickPeekIdentity,
  useProjectQuickPeekQuery,
} from './ProjectQuickPeekContent';
import { Loader2 } from 'lucide-react';

type Props = {
  open: boolean;
  projectId: string | null;
  /** Fallback title while loading (e.g. rail card name). */
  fallbackTitle?: string | null;
  detailBasePath: string;
  onClose: () => void;
};

export function ProjectQuickPeekModal({
  open,
  projectId,
  fallbackTitle,
  detailBasePath,
  onClose,
}: Props) {
  const navigate = useNavigate();
  const id = projectId ? String(projectId) : '';
  const { data: proj, isLoading, isError, error } = useProjectQuickPeekQuery(id, open && !!id);

  if (!projectId) return null;

  const title = proj?.name || fallbackTitle || 'Project';

  const openProject = () => {
    navigate(`${detailBasePath}/${projectId}`);
    onClose();
  };

  return (
    <AppModal
      open={open}
      onClose={onClose}
      size="md"
      headerContent={
        <AppSectionHeader
          {...appSectionPresetProps('projects')}
          title={title}
          description="Quick project preview."
          className="min-w-0"
        />
      }
      footer={
        <div className={uiCx(uiLayout.actionsRow, 'w-full flex-wrap justify-end')}>
          <AppButton type="button" variant="secondary" onClick={onClose}>
            Close
          </AppButton>
          <AppButton type="button" onClick={openProject}>
            Open project
          </AppButton>
        </div>
      }
    >
      {isLoading ? (
        <div className="flex items-center gap-2 py-6 text-sm text-gray-500">
          <Loader2 className="h-4 w-4 animate-spin" aria-hidden />
          Loading project…
        </div>
      ) : isError || !proj ? (
        <p className="py-4 text-sm text-red-600">
          Could not load project.
          {error instanceof Error ? ` ${error.message}` : ''}
        </p>
      ) : (
        <div className="space-y-5">
          <ProjectQuickPeekIdentity proj={proj} />
          <section className="border-t border-gray-100 pt-4">
            <div className="mb-0.5 text-xs font-semibold uppercase tracking-wide text-gray-600">
              Field Brief
            </div>
            <p className="mb-3 text-sm text-gray-500">Scope of work and job notes for the crew.</p>
            <ProjectQuickPeekFieldBrief proj={proj} />
          </section>
        </div>
      )}
    </AppModal>
  );
}
