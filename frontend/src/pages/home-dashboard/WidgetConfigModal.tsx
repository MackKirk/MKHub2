import { useState, useEffect, useMemo, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '@/lib/api';
import { PROJECT_DIVISIONS_QUERY_KEY } from '@/lib/businessLine';
import type { WidgetDef } from './types';
import { getWidgetMeta } from './widgetRegistry';
import {
  getChartWidgetTitle,
  CHART_PALETTE_OPTIONS,
  CHART_PALETTES,
  getDefaultChartPalette,
  type ChartPaletteId,
} from './widgets/chartShared';
import {
  AppButton,
  AppCheckbox,
  AppDatePicker,
  AppFormModal,
  AppInput,
  AppSelect,
  uiBorders,
  uiColors,
  uiCx,
  uiLayout,
  uiRadius,
  uiSpacing,
  uiTypography,
} from '@/components/ui';
import type { MeForHomeWidgets } from './widgetVisibility';
import {
  canAccessBusinessLineForHome,
  canReadCustomersForHome,
  getAccessibleFieldworkBusinessLines,
  inferDefaultFieldworkBusinessLine,
  isShortcutItemAllowed,
} from './widgetVisibility';
import { filterStatusesForOpportunity, filterStatusesForProject } from '@/lib/projectStatusVisibility';
import {
  CHART_ENTITY_OPTIONS,
  CHART_GROUP_BY_OPTIONS,
  composeChartMetric,
  inferDefaultHomeBusinessLine,
  KPI_METRIC_OPTIONS,
  parseChartMetric,
  widgetHasServicesShortcuts,
  type HomeBusinessLine,
} from './homeBusinessLine';
import {
  divisionExistsInLine,
  HomeBusinessLineField,
  HomeDivisionField,
} from './HomeWidgetConfigFields';

function KpiStatusSelector({
  config,
  setConfig,
  settings,
  metric,
}: {
  config: Record<string, unknown>;
  setConfig: (fn: (prev: Record<string, unknown>) => Record<string, unknown>) => void;
  settings: Record<string, unknown> | undefined;
  metric: string;
}) {
  const isOpportunityMetric = metric === 'opportunities' || metric === 'estimated_value';
  const statusOptions = useMemo(() => {
    const all = (settings?.project_statuses as { id: string; label: string; meta?: Record<string, unknown> }[]) ?? [];
    return isOpportunityMetric ? filterStatusesForOpportunity(all) : filterStatusesForProject(all);
  }, [settings?.project_statuses, isOpportunityMetric]);

  const selectedLabels = (config.status_labels as string[]) ?? [];
  const isAllStatus = selectedLabels.length === 0;

  const toggleAllStatus = () => {
    setConfig((prev) => ({ ...prev, status_labels: undefined }));
  };

  const toggleStatus = (label: string) => {
    setConfig((prev) => {
      const current = (prev.status_labels as string[]) ?? [];
      const next = current.includes(label)
        ? current.filter((l) => l !== label)
        : [...current, label];
      return { ...prev, status_labels: next.length > 0 ? next : undefined };
    });
  };

  return (
    <div>
      <span className={uiCx(uiTypography.controlLabel, 'mb-2 block')}>Status</span>
      <div className={uiSpacing.sectionStack}>
        <AppCheckbox label="All status" checked={isAllStatus} onChange={() => toggleAllStatus()} />
        {statusOptions.map((s) => {
          const label = String(s.label || '');
          const checked = selectedLabels.includes(label);
          return (
            <AppCheckbox
              key={s.id}
              label={label}
              checked={checked}
              onChange={() => toggleStatus(label)}
            />
          );
        })}
      </div>
    </div>
  );
}

const PERIOD_OPTIONS = [
  { value: 'all', label: 'All time' },
  { value: 'last_year', label: 'Last year' },
  { value: 'last_6_months', label: 'Last 6 months' },
  { value: 'last_3_months', label: 'Last 3 months' },
  { value: 'last_month', label: 'Last month' },
];

const CHART_PERIOD_OPTIONS = [
  ...PERIOD_OPTIONS,
  { value: 'custom', label: 'Custom range' },
];

const CHART_TYPE_OPTIONS = [
  { value: 'bar', label: 'Bar' },
  { value: 'pie', label: 'Pie' },
  { value: 'donut', label: 'Donut' },
  { value: 'line', label: 'Line' },
];

const SHORTCUT_OPTIONS = [
  { id: 'tasks', label: 'Tasks' },
  { id: 'projects', label: 'Projects' },
  { id: 'schedule', label: 'Schedule' },
  { id: 'opportunities', label: 'Opportunities' },
  { id: 'customers', label: 'Customers' },
  { id: 'clock', label: 'Clock in/out' },
  { id: 'business', label: 'Dashboard' },
];

function ChartPalettePicker({
  value,
  defaultPalette,
  onChange,
}: {
  value: ChartPaletteId | string | undefined;
  defaultPalette: ChartPaletteId;
  onChange: (palette: ChartPaletteId) => void;
}) {
  const selected = (value ?? defaultPalette) as ChartPaletteId;
  const monochrome = CHART_PALETTE_OPTIONS.filter((o) => o.group === 'monochrome');
  const multicolor = CHART_PALETTE_OPTIONS.filter((o) => o.group === 'multicolor');

  const renderOption = (opt: (typeof CHART_PALETTE_OPTIONS)[number]) => {
    const isSelected = selected === opt.value;
    const colors = CHART_PALETTES[opt.value];
    return (
      <button
        key={opt.value}
        type="button"
        onClick={() => onChange(opt.value)}
        className={uiCx(
          'flex items-center gap-1.5 px-2 py-1.5 transition-colors',
          uiRadius.control,
          isSelected
            ? 'border-2 border-brand-red bg-brand-red/5'
            : uiCx(uiBorders.strong, uiColors.surface, 'hover:border-gray-300'),
        )}
        title={opt.label}
        aria-label={opt.label}
      >
        <div className="flex gap-0.5">
          {colors.slice(0, 6).map((c, i) => (
            <span
              key={i}
              className="h-3 w-3 shrink-0 rounded-sm"
              style={{ backgroundColor: c }}
            />
          ))}
        </div>
      </button>
    );
  };

  return (
    <div className={uiSpacing.sectionStack}>
      <div>
        <span className={uiCx(uiTypography.helper, 'mb-1.5 block')}>Single hue</span>
        <div className={uiCx(uiLayout.actionsRow, 'flex-wrap')}>{monochrome.map(renderOption)}</div>
      </div>
      <div>
        <span className={uiCx(uiTypography.helper, 'mb-1.5 block')}>Multi-color</span>
        <div className={uiCx(uiLayout.actionsRow, 'flex-wrap')}>{multicolor.map(renderOption)}</div>
      </div>
    </div>
  );
}

function ConfigColumn({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className={uiSpacing.sectionStack}>
      <h3 className={uiTypography.sectionTitle}>{title}</h3>
      <div className={uiSpacing.sectionStack}>{children}</div>
    </div>
  );
}

function ConfigColumns({ left, right }: { left: ReactNode; right: ReactNode }) {
  return <div className={uiLayout.sectionGrid2}>{left}{right}</div>;
}

type WidgetConfigModalProps = {
  widget: WidgetDef | null;
  onClose: () => void;
  onSave: (widgetId: string, config: Record<string, unknown>, title?: string) => void;
};

export function WidgetConfigModal({ widget, onClose, onSave }: WidgetConfigModalProps) {
  const [config, setConfig] = useState<Record<string, unknown>>({});
  const [title, setTitle] = useState('');
  const { data: me } = useQuery({
    queryKey: ['me'],
    queryFn: () => api<MeForHomeWidgets>('GET', '/auth/me'),
  });

  const configBusinessLine = useMemo((): HomeBusinessLine => {
    const bl = config.business_line;
    if (typeof bl === 'string' && bl.trim()) {
      return bl as HomeBusinessLine;
    }
    return inferDefaultHomeBusinessLine(me);
  }, [config.business_line, me]);

  const lineForPermissions = configBusinessLine;
  const allowServicesWidgets = me !== undefined && canAccessBusinessLineForHome(me, lineForPermissions);
  const allowCustomersFilter = me !== undefined && canReadCustomersForHome(me);

  const { data: settings } = useQuery({
    queryKey: ['settings'],
    queryFn: () => api<Record<string, unknown>>('GET', '/settings'),
    enabled: widget?.type === 'kpi',
  });

  const { data: divisionsRaw } = useQuery({
    queryKey: PROJECT_DIVISIONS_QUERY_KEY,
    queryFn: () => api('GET', '/settings/project-divisions'),
    enabled: widget?.type === 'chart' || widget?.type === 'list_projects' || widget?.type === 'list_opportunities',
    staleTime: 5 * 60_000,
  });

  const { data: clientsData } = useQuery({
    queryKey: ['clients', 'widget-chart-customers'],
    queryFn: () => api<{ items: { id: string; name?: string; display_name?: string }[] }>('GET', '/clients?limit=100'),
    enabled: widget?.type === 'chart' && allowCustomersFilter,
  });
  const customersList = useMemo(() => {
    const items = clientsData?.items ?? [];
    return [...items].sort((a, b) => {
      const na = (a.display_name || a.name || '').toLowerCase();
      const nb = (b.display_name || b.name || '').toLowerCase();
      return na.localeCompare(nb);
    });
  }, [clientsData?.items]);

  useEffect(() => {
    if (widget) {
      const initial = { ...widget.config };
      const needsLine =
        widget.type === 'chart' ||
        widget.type === 'kpi' ||
        widget.type === 'list_projects' ||
        widget.type === 'list_opportunities' ||
        widget.type === 'list_field_reports' ||
        widget.type === 'project_calendar' ||
        (widget.type === 'shortcuts' && widgetHasServicesShortcuts(initial.items as string[] | undefined));
      if (needsLine && !initial.business_line) {
        initial.business_line =
          widget.type === 'list_field_reports'
            ? inferDefaultFieldworkBusinessLine(me)
            : inferDefaultHomeBusinessLine(me);
      }
      setConfig(initial);
      const defaultTitle =
        widget.type === 'chart' && widget.config?.metric
          ? getChartWidgetTitle(String(widget.config.metric), String(initial.business_line ?? ''))
          : getWidgetMeta(widget.type)?.label ?? '';
      setTitle(widget.title ?? defaultTitle);
    }
  }, [widget, me]);

  useEffect(() => {
    if (widget?.type !== 'chart' || me === undefined) return;
    if (!allowServicesWidgets && String(config.mode ?? 'quantity') === 'value') {
      setConfig((prev) => ({ ...prev, mode: 'quantity' }));
    }
  }, [widget?.type, widget?.id, allowServicesWidgets, me, config.mode]);

  const handleBusinessLineChange = (line: HomeBusinessLine) => {
    setConfig((prev) => {
      const next: Record<string, unknown> = { ...prev, business_line: line };
      const divId = prev.division_id as string | undefined;
      if (divId && !divisionExistsInLine(divId, line, divisionsRaw as { id: string; label?: string; subdivisions?: { id: string; label?: string }[] }[] | undefined)) {
        next.division_id = undefined;
      }
      if (widget?.type === 'shortcuts') {
        const items = (prev.items as string[]) ?? [];
        const filtered = items.filter((id) => isShortcutItemAllowed(id, me, line));
        next.items = filtered.length ? filtered : ['tasks'];
      }
      return next;
    });
  };

  if (!widget) return null;

  const meta = getWidgetMeta(widget.type);
  const handleSave = () => {
    const savedConfig = { ...config };
    if (
      widget.type === 'chart' ||
      widget.type === 'kpi' ||
      widget.type === 'list_projects' ||
      widget.type === 'list_opportunities' ||
      widget.type === 'list_field_reports' ||
      widget.type === 'project_calendar' ||
      (widget.type === 'shortcuts' && widgetHasServicesShortcuts(savedConfig.items as string[] | undefined))
    ) {
      savedConfig.business_line = configBusinessLine;
    }
    const savedTitle =
      widget.type === 'chart'
        ? getChartWidgetTitle(String(savedConfig.metric ?? 'opportunities_by_status'), configBusinessLine)
        : title || undefined;
    onSave(widget.id, savedConfig, savedTitle);
    onClose();
  };

  const showBusinessLineField =
    widget.type === 'chart' ||
    widget.type === 'kpi' ||
    widget.type === 'list_projects' ||
    widget.type === 'list_opportunities' ||
    widget.type === 'list_field_reports' ||
    widget.type === 'project_calendar' ||
    (widget.type === 'shortcuts' && widgetHasServicesShortcuts(config.items as string[] | undefined));

  const chartParsed = parseChartMetric(String(config.metric ?? 'opportunities_by_status'));
  const isOpportunitiesChart = chartParsed.entity === 'opportunities';

  return (
    <AppFormModal
      open
      onClose={onClose}
      title="Widget settings"
      description="Customize this widget"
      formWidth="comfortable"
      footer={
        <div className={uiCx(uiLayout.actionsRow, 'w-full justify-end')}>
          <AppButton type="button" variant="secondary" size="sm" onClick={onClose}>
            Cancel
          </AppButton>
          <AppButton type="button" size="sm" onClick={handleSave}>
            Save
          </AppButton>
        </div>
      }
    >
      <div className={uiSpacing.sectionStack}>
        {showBusinessLineField && (
          <HomeBusinessLineField
            me={me}
            value={config.business_line as string | undefined}
            onChange={handleBusinessLineChange}
            accessibleLines={
              widget.type === 'list_field_reports'
                ? getAccessibleFieldworkBusinessLines(me)
                : undefined
            }
          />
        )}

        {widget.type === 'chart' && (
          <AppCheckbox
            label={
              isOpportunitiesChart
                ? 'Show only Opportunities related to me'
                : 'Show only Projects related to me'
            }
            checked={Boolean(config.related_to_me)}
            onChange={(checked) => setConfig({ ...config, related_to_me: checked })}
          />
        )}

        {widget.type === 'kpi' && (
          <>
            <ConfigColumns
              left={
                <ConfigColumn title="Metric">
                  <AppInput
                    label="Title"
                    value={title}
                    onChange={(e) => setTitle(e.target.value)}
                    placeholder={meta?.label}
                  />
                  <AppSelect
                    label="Metric"
                    value={String(config.metric ?? 'opportunities')}
                    onChange={(e) => setConfig({ ...config, metric: e.target.value })}
                    options={KPI_METRIC_OPTIONS.map((o) => ({ value: o.value, label: o.label }))}
                    helperText="Opportunities: bidding work. Projects: active jobs."
                  />
                  <AppSelect
                    label="Period"
                    value={String(config.period ?? 'all')}
                    onChange={(e) => setConfig({ ...config, period: e.target.value })}
                    options={PERIOD_OPTIONS}
                  />
                </ConfigColumn>
              }
              right={
                <ConfigColumn title="Filters">
                  <HomeDivisionField
                    businessLine={configBusinessLine}
                    value={config.division_id as string | undefined}
                    onChange={(divisionId) => setConfig({ ...config, division_id: divisionId })}
                  />
                </ConfigColumn>
              }
            />
            <KpiStatusSelector
              config={config}
              setConfig={setConfig}
              settings={settings}
              metric={String(config.metric ?? 'opportunities')}
            />
          </>
        )}

        {widget.type === 'chart' && (
          <>
            <ConfigColumns
              left={
                <ConfigColumn title="Chart">
                  <AppSelect
                    label="Show"
                    value={chartParsed.entity}
                    onChange={(e) => {
                      const entity = e.target.value as 'opportunities' | 'projects';
                      setConfig({
                        ...config,
                        metric: composeChartMetric(entity, chartParsed.groupBy),
                      });
                    }}
                    options={CHART_ENTITY_OPTIONS}
                  />
                  <AppSelect
                    label="Group by"
                    value={chartParsed.groupBy}
                    onChange={(e) => {
                      const groupBy = e.target.value as 'status' | 'division';
                      setConfig({
                        ...config,
                        metric: composeChartMetric(chartParsed.entity, groupBy),
                      });
                    }}
                    options={CHART_GROUP_BY_OPTIONS}
                  />
                  <AppSelect
                    label="Chart type"
                    value={String(config.chartType ?? 'bar')}
                    onChange={(e) => setConfig({ ...config, chartType: e.target.value })}
                    options={CHART_TYPE_OPTIONS}
                  />
                  <AppSelect
                    label="Display"
                    value={allowServicesWidgets ? String(config.mode ?? 'quantity') : 'quantity'}
                    onChange={(e) => setConfig({ ...config, mode: e.target.value })}
                    options={
                      allowServicesWidgets
                        ? [
                            { value: 'quantity', label: 'Count' },
                            { value: 'value', label: 'Value' },
                          ]
                        : [{ value: 'quantity', label: 'Count' }]
                    }
                  />
                </ConfigColumn>
              }
              right={
                <ConfigColumn title="Filters & period">
                  {allowCustomersFilter && (
                    <AppSelect
                      label="Project Owner / Source"
                      value={config.customer_id !== undefined && config.customer_id !== '' ? String(config.customer_id) : ''}
                      onChange={(e) => setConfig({ ...config, customer_id: e.target.value || undefined })}
                      placeholder="All project owners / sources"
                      options={[
                        { value: '', label: 'All project owners / sources' },
                        ...customersList.map((c) => ({
                          value: c.id,
                          label: c.display_name || c.name || c.id,
                        })),
                      ]}
                    />
                  )}
                  <AppSelect
                    label="Period"
                    value={String(config.period ?? 'all')}
                    onChange={(e) => setConfig({ ...config, period: e.target.value })}
                    options={CHART_PERIOD_OPTIONS}
                  />
                  {config.period === 'custom' && (
                    <div className={uiLayout.sectionGrid2}>
                      <AppDatePicker
                        label="Start date"
                        value={String(config.customStart ?? '')}
                        onChange={(e) => setConfig({ ...config, customStart: e.target.value })}
                      />
                      <AppDatePicker
                        label="End date"
                        value={String(config.customEnd ?? '')}
                        onChange={(e) => setConfig({ ...config, customEnd: e.target.value })}
                      />
                    </div>
                  )}
                  <HomeDivisionField
                    businessLine={configBusinessLine}
                    value={config.division_id as string | undefined}
                    onChange={(divisionId) => setConfig({ ...config, division_id: divisionId })}
                  />
                </ConfigColumn>
              }
            />
            <div>
              <span className={uiCx(uiTypography.controlLabel, 'mb-2 block')}>Color palette</span>
              <ChartPalettePicker
                value={config.palette as ChartPaletteId | undefined}
                defaultPalette={getDefaultChartPalette(isOpportunitiesChart)}
                onChange={(palette) => setConfig({ ...config, palette })}
              />
            </div>
          </>
        )}

        {(widget.type === 'list_tasks' ||
          widget.type === 'list_projects' ||
          widget.type === 'list_opportunities' ||
          widget.type === 'list_field_reports') &&
          (widget.type === 'list_tasks' ? (
            <ConfigColumn title="List">
              <AppInput
                label="Title"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder={meta?.label}
              />
              <AppInput
                label="Number of items"
                type="number"
                min={1}
                max={20}
                value={String(Number(config.limit) || 5)}
                onChange={(e) =>
                  setConfig({
                    ...config,
                    limit: Math.max(1, Math.min(20, parseInt(e.target.value, 10) || 5)),
                  })
                }
              />
            </ConfigColumn>
          ) : widget.type === 'list_field_reports' ? (
            <ConfigColumns
              left={
                <ConfigColumn title="List">
                  <AppInput
                    label="Title"
                    value={title}
                    onChange={(e) => setTitle(e.target.value)}
                    placeholder={meta?.label}
                  />
                  <AppInput
                    label="Number of items"
                    type="number"
                    min={1}
                    max={20}
                    value={String(Number(config.limit) || 5)}
                    onChange={(e) =>
                      setConfig({
                        ...config,
                        limit: Math.max(1, Math.min(20, parseInt(e.target.value, 10) || 5)),
                      })
                    }
                  />
                </ConfigColumn>
              }
              right={
                <ConfigColumn title="Filters">
                  <AppSelect
                    label="Status"
                    value={String(config.status ?? 'pending')}
                    onChange={(e) => setConfig({ ...config, status: e.target.value })}
                    options={[
                      { value: 'pending', label: 'Pending review' },
                      { value: 'draft', label: 'Draft' },
                      { value: 'submitted', label: 'Submitted' },
                      { value: 'changes_requested', label: 'Changes requested' },
                      { value: 'approved', label: 'Approved' },
                      { value: 'all', label: 'All' },
                    ]}
                  />
                </ConfigColumn>
              }
            />
          ) : (
            <ConfigColumns
              left={
                <ConfigColumn title="List">
                  <AppInput
                    label="Title"
                    value={title}
                    onChange={(e) => setTitle(e.target.value)}
                    placeholder={meta?.label}
                  />
                  <AppInput
                    label="Number of items"
                    type="number"
                    min={1}
                    max={20}
                    value={String(Number(config.limit) || 5)}
                    onChange={(e) =>
                      setConfig({
                        ...config,
                        limit: Math.max(1, Math.min(20, parseInt(e.target.value, 10) || 5)),
                      })
                    }
                  />
                </ConfigColumn>
              }
              right={
                <ConfigColumn title="Filters">
                  <HomeDivisionField
                    businessLine={configBusinessLine}
                    value={config.division_id as string | undefined}
                    onChange={(divisionId) => setConfig({ ...config, division_id: divisionId })}
                  />
                </ConfigColumn>
              }
            />
          ))}

        {widget.type === 'shortcuts' && (
          <>
            <AppInput
              label="Title"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder={meta?.label}
            />
            <div>
              <span className={uiCx(uiTypography.controlLabel, 'mb-2 block')}>Shortcuts</span>
              <div className={uiLayout.sectionGrid2}>
                {SHORTCUT_OPTIONS.filter((opt) => isShortcutItemAllowed(opt.id, me, configBusinessLine)).map((opt) => {
                  const items = (config.items as string[]) ?? ['tasks', 'projects', 'schedule'];
                  const checked = items.includes(opt.id);
                  return (
                    <AppCheckbox
                      key={opt.id}
                      label={opt.label}
                      checked={checked}
                      onChange={(nextChecked) => {
                        const next = nextChecked
                          ? [...items, opt.id]
                          : items.filter((x) => x !== opt.id);
                        const nextConfig: Record<string, unknown> = {
                          ...config,
                          items: next.length ? next : ['tasks'],
                        };
                        if (widgetHasServicesShortcuts(next)) {
                          nextConfig.business_line = configBusinessLine;
                        } else {
                          delete nextConfig.business_line;
                        }
                        setConfig(nextConfig);
                      }}
                    />
                  );
                })}
              </div>
            </div>
          </>
        )}
      </div>
    </AppFormModal>
  );
}
