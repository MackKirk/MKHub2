/**
 * Home widget visibility: mirrors backend home_dashboard_policy + AppShell Services rules.
 */
import { BUSINESS_LINE_CONSTRUCTION, BUSINESS_LINE_REPAIRS_MAINTENANCE } from '@/lib/businessLine';
import { evaluatePermission } from '@/lib/permissionAccess';
import type { GalleryItem } from './galleryConfig';
import type { WidgetDef } from './types';
import { inferDefaultHomeBusinessLine } from './homeBusinessLine';

export type MeForHomeWidgets = {
  roles?: string[];
  permissions?: string[];
};

const SHORTCUT_PUBLIC = new Set(['tasks', 'schedule', 'clock']);
const SHORTCUT_SERVICES = new Set(['projects', 'opportunities', 'business']);

export function normalizeBusinessLineForHome(raw?: string | null): string {
  if (raw == null || String(raw).trim() === '') return BUSINESS_LINE_CONSTRUCTION;
  const s = String(raw).trim().toLowerCase().replace(/-/g, '_');
  if (s === 'rm' || s === 'repairs_maintenance' || s === 'repairsandmaintenance') {
    return BUSINESS_LINE_REPAIRS_MAINTENANCE;
  }
  return BUSINESS_LINE_CONSTRUCTION;
}

export function isAdminMe(me: MeForHomeWidgets | undefined): boolean {
  return Boolean(me?.roles?.some((r) => String(r).toLowerCase() === 'admin'));
}

function permSet(me: MeForHomeWidgets | undefined): Set<string> {
  return new Set((me?.permissions ?? []).map((p) => String(p)));
}

/** Same idea as AppShell hasPermission for business lines (read paths). */
export function canAccessBusinessLineForHome(me: MeForHomeWidgets | undefined, line: string): boolean {
  if (!me) return false;
  if (isAdminMe(me)) return true;
  const set = permSet(me);
  const ln = normalizeBusinessLineForHome(line);
  if (ln === BUSINESS_LINE_CONSTRUCTION) {
    return (
      set.has('business:construction:projects:read') ||
      set.has('business:construction:projects:write')
    );
  }
  if (ln === BUSINESS_LINE_REPAIRS_MAINTENANCE) {
    return set.has('business:rm:projects:read') || set.has('business:rm:projects:write');
  }
  return false;
}

export function canReadCustomersForHome(me: MeForHomeWidgets | undefined): boolean {
  if (!me) return false;
  if (isAdminMe(me)) return true;
  return permSet(me).has('business:customers:read');
}

/** Fieldwork inbox / field-reports widget — read OR write OR review (matches AppShell). */
export function canAccessFieldworkForHome(me: MeForHomeWidgets | undefined, line: string): boolean {
  if (!me) return false;
  const ln = normalizeBusinessLineForHome(line);
  const required =
    ln === BUSINESS_LINE_REPAIRS_MAINTENANCE
      ? 'business:rm:projects:fieldwork:read'
      : 'business:construction:projects:fieldwork:read';
  return evaluatePermission(required, permSet(me), isAdminMe(me));
}

export function getAccessibleFieldworkBusinessLines(
  me: MeForHomeWidgets | undefined,
): Array<typeof BUSINESS_LINE_CONSTRUCTION | typeof BUSINESS_LINE_REPAIRS_MAINTENANCE> {
  if (!me) return [];
  const lines: Array<typeof BUSINESS_LINE_CONSTRUCTION | typeof BUSINESS_LINE_REPAIRS_MAINTENANCE> = [];
  if (canAccessFieldworkForHome(me, BUSINESS_LINE_CONSTRUCTION)) lines.push(BUSINESS_LINE_CONSTRUCTION);
  if (canAccessFieldworkForHome(me, BUSINESS_LINE_REPAIRS_MAINTENANCE)) {
    lines.push(BUSINESS_LINE_REPAIRS_MAINTENANCE);
  }
  return lines;
}

/** Prefer a line with fieldwork access; fall back to home default. */
export function inferDefaultFieldworkBusinessLine(
  me: MeForHomeWidgets | undefined,
): typeof BUSINESS_LINE_CONSTRUCTION | typeof BUSINESS_LINE_REPAIRS_MAINTENANCE {
  const accessible = getAccessibleFieldworkBusinessLines(me);
  if (accessible.length === 1) return accessible[0];
  if (accessible.length > 1) {
    if (accessible.includes(BUSINESS_LINE_CONSTRUCTION)) return BUSINESS_LINE_CONSTRUCTION;
    return accessible[0];
  }
  return inferDefaultHomeBusinessLine(me);
}

function lineForWidgetConfig(
  config: Record<string, unknown> | undefined,
  me: MeForHomeWidgets | undefined,
): string {
  const bl = config?.business_line;
  if (typeof bl === 'string' && bl.trim()) return normalizeBusinessLineForHome(bl);
  return inferDefaultHomeBusinessLine(me);
}

export function isShortcutItemAllowed(itemId: string, me: MeForHomeWidgets | undefined, businessLine: string): boolean {
  if (SHORTCUT_PUBLIC.has(itemId)) return true;
  if (SHORTCUT_SERVICES.has(itemId)) {
    return canAccessBusinessLineForHome(me, businessLine);
  }
  if (itemId === 'customers') {
    return canReadCustomersForHome(me);
  }
  return true;
}

export function isWidgetDefAllowed(
  widget: Pick<WidgetDef, 'type' | 'config'>,
  me: MeForHomeWidgets | undefined,
): boolean {
  const { type, config } = widget;
  const cfg = config && typeof config === 'object' ? config : {};

  if (type === 'list_tasks' || type === 'calendar' || type === 'schedule' || type === 'clock_in_out') {
    return true;
  }

  if (type === 'shortcuts') {
    const items = (cfg.items as string[]) ?? [];
    if (items.length === 0) return true;
    const line = lineForWidgetConfig(cfg as Record<string, unknown>, me);
    for (const raw of items) {
      const id = String(raw);
      if (!isShortcutItemAllowed(id, me, line)) return false;
    }
    return true;
  }

  if (
    type === 'kpi' ||
    type === 'chart' ||
    type === 'list_projects' ||
    type === 'list_opportunities' ||
    type === 'project_calendar'
  ) {
    return canAccessBusinessLineForHome(me, lineForWidgetConfig(cfg as Record<string, unknown>, me));
  }

  if (type === 'list_field_reports') {
    return canAccessFieldworkForHome(me, lineForWidgetConfig(cfg as Record<string, unknown>, me));
  }

  return false;
}

export function isGalleryItemAllowed(item: GalleryItem, me: MeForHomeWidgets | undefined): boolean {
  return isWidgetDefAllowed({ type: item.type, config: item.config }, me);
}

export function filterWidgetsForHome(
  widgets: WidgetDef[],
  me: MeForHomeWidgets | undefined,
): WidgetDef[] {
  return widgets.filter((w) => isWidgetDefAllowed(w, me));
}

export function filterLayoutForWidgets(layout: { i: string }[], widgets: WidgetDef[]): { i: string }[] {
  const ids = new Set(widgets.map((w) => w.id));
  return layout.filter((cell) => ids.has(cell.i));
}
