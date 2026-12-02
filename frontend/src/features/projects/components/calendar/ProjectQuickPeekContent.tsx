import { useQuery } from '@tanstack/react-query';
import { MapPin } from 'lucide-react';
import { AppBadge, AppReadOnlyField, uiCx, uiTypography } from '@/components/ui';
import { api } from '@/lib/api';
import type { CrewMaterialItem } from '@/lib/estimateMaterialList';
import { getProjectStatusBadgeVariant } from '@/lib/projectUi';
import {
  projectHasFieldBriefContent,
  type ProjectFieldBriefData,
} from '@/components/ProjectFieldBriefCard';

export type ProjectQuickPeekProject = ProjectFieldBriefData & {
  id: string;
  code?: string | null;
  name?: string | null;
  status_label?: string | null;
  client_display_name?: string | null;
  client_name?: string | null;
  address?: string | null;
  address_city?: string | null;
  address_province?: string | null;
  address_postal_code?: string | null;
  site_address_line1?: string | null;
  site_city?: string | null;
  site_province?: string | null;
  site_postal_code?: string | null;
};

function normalizeMaterialRows(raw: CrewMaterialItem[] | null | undefined): CrewMaterialItem[] {
  if (!Array.isArray(raw)) return [];
  return raw.map((item) => ({
    id: item?.id ? String(item.id) : crypto.randomUUID(),
    name: String(item?.name ?? ''),
    quantity: item?.quantity != null ? String(item.quantity) : '',
    unit: item?.unit != null ? String(item.unit) : '',
    notes: item?.notes != null ? String(item.notes) : '',
  }));
}

export function formatProjectQuickPeekAddress(proj: ProjectQuickPeekProject | null | undefined): string {
  if (!proj) return '';
  const siteLine = [proj.site_address_line1, proj.site_city, proj.site_province, proj.site_postal_code]
    .map((p) => (p != null ? String(p).trim() : ''))
    .filter(Boolean)
    .join(', ');
  if (siteLine) return siteLine;
  return [proj.address, proj.address_city, proj.address_province, proj.address_postal_code]
    .map((p) => (p != null ? String(p).trim() : ''))
    .filter(Boolean)
    .join(', ');
}

export function useProjectQuickPeekQuery(projectId: string | null | undefined, enabled: boolean) {
  const id = projectId ? String(projectId) : '';
  return useQuery({
    queryKey: ['project', id],
    queryFn: () => api<ProjectQuickPeekProject>('GET', `/projects/${id}`),
    enabled: Boolean(id) && enabled,
    staleTime: 60_000,
  });
}

type FieldBriefBlockProps = {
  proj: ProjectQuickPeekProject | null | undefined;
  compact?: boolean;
};

export function ProjectQuickPeekFieldBrief({ proj, compact = false }: FieldBriefBlockProps) {
  const hasContent = projectHasFieldBriefContent(proj);
  const scopeValue = proj?.scope_of_work?.trim();
  const jceValue = proj?.job_completion_estimate?.trim();
  const materials = normalizeMaterialRows(proj?.crew_material_list).filter((m) => m.name.trim());

  if (!hasContent) {
    return (
      <p className={uiCx(uiTypography.helper, 'italic text-gray-500')}>
        No Field Brief yet for this project.
      </p>
    );
  }

  return (
    <div className={uiCx('space-y-3', compact && 'space-y-2.5')}>
      <AppReadOnlyField
        label="Scope of Work"
        value={
          scopeValue ? (
            <span className="whitespace-pre-wrap">{scopeValue}</span>
          ) : (
            <span className="italic text-gray-600">No scope defined</span>
          )
        }
      />
      <AppReadOnlyField
        label="Job Completion Estimate"
        value={jceValue || <span className="italic text-gray-600">Not specified</span>}
      />
      {materials.length > 0 ? (
        <div>
          <div className={uiCx(uiTypography.overline, 'mb-1.5')}>Materials</div>
          <ul className="space-y-1">
            {materials.slice(0, compact ? 6 : 12).map((item) => {
              const qty = [item.quantity?.trim(), item.unit?.trim()].filter(Boolean).join(' ');
              return (
                <li key={item.id} className="text-sm text-gray-800">
                  <span className="font-semibold">{item.name}</span>
                  {qty ? <span className="text-gray-500"> · {qty}</span> : null}
                </li>
              );
            })}
            {materials.length > (compact ? 6 : 12) ? (
              <li className={uiCx(uiTypography.helper, 'text-gray-500')}>
                +{materials.length - (compact ? 6 : 12)} more in project
              </li>
            ) : null}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

type IdentityProps = {
  proj: ProjectQuickPeekProject;
};

export function ProjectQuickPeekIdentity({ proj }: IdentityProps) {
  const client = proj.client_display_name || proj.client_name || null;
  const address = formatProjectQuickPeekAddress(proj);

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        {proj.code ? (
          <span className="text-sm font-semibold tabular-nums text-gray-800">{proj.code}</span>
        ) : null}
        {proj.status_label ? (
          <AppBadge variant={getProjectStatusBadgeVariant(proj.status_label)}>
            {proj.status_label}
          </AppBadge>
        ) : null}
      </div>
      <div className="text-sm font-semibold text-gray-900">{proj.name || 'Untitled project'}</div>
      {client ? <p className="text-sm text-gray-700">{client}</p> : null}
      {address ? (
        <p className="flex items-start gap-1.5 text-sm text-gray-700">
          <MapPin className="mt-0.5 h-3.5 w-3.5 shrink-0 text-gray-500" aria-hidden />
          <span className="min-w-0">{address}</span>
        </p>
      ) : null}
    </div>
  );
}
