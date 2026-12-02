import { useState, useMemo, useEffect } from 'react';
import { getWidgetMeta } from './widgetRegistry';
import { GALLERY_ITEMS, GALLERY_TABS } from './galleryConfig';
import { getGalleryIconNode } from './widgetVisualMeta';
import { getChartWidgetTitle } from './widgets/chartShared';
import { inferDefaultHomeBusinessLine, widgetHasServicesShortcuts } from './homeBusinessLine';
import type { GalleryItem } from './galleryConfig';
import type { WidgetDef } from './types';
import type { LayoutItem } from './types';
import {
  AppButton,
  AppModal,
  AppTabs,
  uiColors,
  uiCx,
  uiLayout,
  uiRadius,
  uiSpacing,
  uiSortableEntityList,
  uiTypography,
} from '@/components/ui';
import type { MeForHomeWidgets } from './widgetVisibility';
import { inferDefaultFieldworkBusinessLine, isGalleryItemAllowed } from './widgetVisibility';

type AddWidgetModalProps = {
  open: boolean;
  onClose: () => void;
  onAdd: (widget: WidgetDef, layoutItem: LayoutItem) => void;
  existingLayout: LayoutItem[];
  me: MeForHomeWidgets | undefined;
};

const TAB_LABELS: Record<(typeof GALLERY_TABS)[number], string> = {
  KPIs: 'KPIs',
  Charts: 'Charts',
  Lists: 'Lists',
  Shortcuts: 'Shortcuts',
  Calendar: 'Calendar',
};

// Dashboard colors: Opportunities = green, Projects = blue (same as /business)
const CHART_COLORS = {
  opportunities: {
    bar: '#14532d',
    pie: ['#14532d', '#166534', '#15803d', '#22c55e'],
    line: '#14532d',
  },
  projects: {
    bar: '#0b1739',
    pie: ['#0b1739', '#0f2a5a', '#1d4ed8', '#2563eb'],
    line: '#1d4ed8',
  },
} as const;

// Pie slice path helper (donut uses annular arc)
const pieSlicePath = (cx: number, cy: number, rOut: number, rIn: number, startDeg: number, endDeg: number) => {
  const rad = (d: number) => ((d - 90) * Math.PI) / 180;
  const x1 = cx + rOut * Math.cos(rad(startDeg));
  const y1 = cy + rOut * Math.sin(rad(startDeg));
  const x2 = cx + rOut * Math.cos(rad(endDeg));
  const y2 = cy + rOut * Math.sin(rad(endDeg));
  const x3 = cx + rIn * Math.cos(rad(endDeg));
  const y3 = cy + rIn * Math.sin(rad(endDeg));
  const x4 = cx + rIn * Math.cos(rad(startDeg));
  const y4 = cy + rIn * Math.sin(rad(startDeg));
  const large = endDeg - startDeg > 180 ? 1 : 0;
  return `M ${x1} ${y1} A ${rOut} ${rOut} 0 ${large} 1 ${x2} ${y2} L ${x3} ${y3} A ${rIn} ${rIn} 0 ${large} 0 ${x4} ${y4} Z`;
};

function MiniBarChart({ variant }: { variant: 'opportunities' | 'projects' }) {
  const values = [35, 60, 45, 75, 50, 65];
  const max = Math.max(...values);
  const color = CHART_COLORS[variant].bar;
  return (
    <div className="flex items-end gap-1 h-11 w-full px-1">
      {values.map((v, i) => (
        <div
          key={i}
          className="flex-1 min-w-[4px] rounded-t transition-all"
          style={{ height: `${(v / max) * 100}%`, minHeight: 6, backgroundColor: color }}
        />
      ))}
    </div>
  );
}

function MiniPieChart({ variant }: { variant: 'opportunities' | 'projects' }) {
  const cx = 24; const cy = 24; const r = 20;
  const slices = [{ start: 0, end: 100 }, { start: 100, end: 180 }, { start: 180, end: 260 }, { start: 260, end: 360 }];
  const colors = CHART_COLORS[variant].pie;
  const path = (s: number, e: number) => {
    const x1 = cx + r * Math.cos(((s - 90) * Math.PI) / 180);
    const y1 = cy + r * Math.sin(((s - 90) * Math.PI) / 180);
    const x2 = cx + r * Math.cos(((e - 90) * Math.PI) / 180);
    const y2 = cy + r * Math.sin(((e - 90) * Math.PI) / 180);
    const large = e - s > 180 ? 1 : 0;
    return `M ${cx} ${cy} L ${x1} ${y1} A ${r} ${r} 0 ${large} 1 ${x2} ${y2} Z`;
  };
  return (
    <svg viewBox="0 0 48 48" className="w-12 h-12 shrink-0" aria-hidden>
      {slices.map((s, i) => (
        <path key={i} d={path(s.start, s.end)} fill={colors[i]} stroke="white" strokeWidth={0.5} />
      ))}
    </svg>
  );
}

function MiniDonutChart({ variant }: { variant: 'opportunities' | 'projects' }) {
  const cx = 24; const cy = 24; const rOut = 20; const rIn = 10;
  const slices = [{ start: 0, end: 90 }, { start: 90, end: 180 }, { start: 180, end: 260 }, { start: 260, end: 360 }];
  const colors = CHART_COLORS[variant].pie;
  return (
    <svg viewBox="0 0 48 48" className="w-12 h-12 shrink-0" aria-hidden>
      {slices.map((s, i) => (
        <path key={i} d={pieSlicePath(cx, cy, rOut, rIn, s.start, s.end)} fill={colors[i]} stroke="white" strokeWidth={0.5} />
      ))}
    </svg>
  );
}

function MiniLineChart({ variant }: { variant: 'opportunities' | 'projects' }) {
  const pts = [35, 25, 45, 30, 50, 40];
  const w = 80; const h = 36;
  const path = pts.map((v, i) => {
    const x = 8 + (i / (pts.length - 1)) * (w - 16);
    const y = h - 6 - (v / 60) * (h - 12);
    return `${i === 0 ? 'M' : 'L'} ${x} ${y}`;
  }).join(' ');
  const stroke = CHART_COLORS[variant].line;
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="w-full h-11 shrink-0" preserveAspectRatio="xMidYMid meet" aria-hidden>
      <path d={path} fill="none" stroke={stroke} strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function GalleryCard({
  item,
  onSelect,
}: {
  item: GalleryItem;
  onSelect: () => void;
}) {
  const isKpi = item.category === 'KPIs';
  const isChart = item.category === 'Charts';
  const isList = item.category === 'Lists';
  const isShortcut = item.category === 'Shortcuts';
  const isCalendar = item.category === 'Calendar';

  const iconNode = getGalleryIconNode(item);

  return (
    <button
      type="button"
      onClick={onSelect}
      className={uiCx(
        uiSortableEntityList.rowCard,
        'w-full p-4 text-left',
        'focus:outline-none focus-visible:ring-2 focus-visible:ring-gray-300 focus-visible:ring-offset-1',
      )}
    >
      {isKpi && (
        <>
          <div className="flex items-start justify-between gap-2">{iconNode}</div>
          <div className={uiCx('mt-2.5 font-semibold text-gray-800', uiTypography.body)}>{item.label}</div>
          <p className={uiCx('mt-0.5 line-clamp-2', uiTypography.helper)}>{item.description}</p>
        </>
      )}
      {isChart && (() => {
        const chartVariant =
          (item.config?.metric as string)?.includes('opportunities') ? 'opportunities' : 'projects';
        return (
          <>
            <div className="mb-2 flex h-14 items-center justify-center">
              {item.chartType === 'bar' && <MiniBarChart variant={chartVariant} />}
              {item.chartType === 'pie' && <MiniPieChart variant={chartVariant} />}
              {item.chartType === 'donut' && <MiniDonutChart variant={chartVariant} />}
              {item.chartType === 'line' && <MiniLineChart variant={chartVariant} />}
            </div>
            <div className={uiCx('font-semibold text-gray-800', uiTypography.body)}>{item.label}</div>
            <p className={uiCx('mt-0.5 line-clamp-2', uiTypography.helper)}>{item.description}</p>
          </>
        );
      })()}
      {isList && (
        <>
          <div className="flex items-start justify-between gap-2">{iconNode}</div>
          <div className={uiCx('mt-2.5 font-semibold text-gray-800', uiTypography.body)}>{item.label}</div>
          <p className={uiCx('mt-0.5 line-clamp-2', uiTypography.helper)}>{item.description}</p>
        </>
      )}
      {isShortcut && (
        <div className="flex flex-col items-center justify-center gap-2.5 py-1">
          {iconNode}
          <span className={uiCx('text-center font-semibold text-gray-800', uiTypography.body)}>{item.label}</span>
        </div>
      )}
      {isCalendar && (
        <div className="flex flex-col items-center justify-center gap-2.5 py-1">
          {iconNode}
          <span className={uiCx('text-center font-semibold text-gray-800', uiTypography.body)}>{item.label}</span>
          <p className={uiCx('line-clamp-2 text-center', uiTypography.helper)}>{item.description}</p>
        </div>
      )}
    </button>
  );
}

export function AddWidgetModal({
  open,
  onClose,
  onAdd,
  existingLayout,
  me,
}: AddWidgetModalProps) {
  const [activeTab, setActiveTab] = useState<(typeof GALLERY_TABS)[number]>('KPIs');
  const defaultBusinessLine = inferDefaultHomeBusinessLine(me);

  const itemsByTab = useMemo(() => {
    return GALLERY_ITEMS.filter(
      (item) => item.category === activeTab && isGalleryItemAllowed(item, me),
    );
  }, [activeTab, me]);

  useEffect(() => {
    if (!open) return;
    const hasCurrent = GALLERY_ITEMS.some(
      (it) => it.category === activeTab && isGalleryItemAllowed(it, me),
    );
    if (hasCurrent) return;
    const firstWith = GALLERY_TABS.find((tab) =>
      GALLERY_ITEMS.some((it) => it.category === tab && isGalleryItemAllowed(it, me)),
    );
    if (firstWith) setActiveTab(firstWith);
  }, [open, me, activeTab]);

  const chartGroups = useMemo(() => {
    if (activeTab !== 'Charts') return null;
    const opp = itemsByTab.filter((it) => (it.config?.metric as string)?.includes('opportunities'));
    const proj = itemsByTab.filter((it) => (it.config?.metric as string)?.includes('projects'));
    const order: Array<NonNullable<GalleryItem['chartType']>> = ['bar', 'pie', 'line', 'donut'];
    const sortByType = (a: GalleryItem, b: GalleryItem) =>
      order.indexOf(a.chartType as any) - order.indexOf(b.chartType as any);
    return {
      opportunities: [...opp].sort(sortByType),
      projects: [...proj].sort(sortByType),
    };
  }, [activeTab, itemsByTab]);

  const handleSelect = (item: GalleryItem) => {
    const meta = getWidgetMeta(item.type);
    const defaultSize = meta?.defaultSize ?? { w: 2, h: 1 };
    const id =
      typeof crypto !== 'undefined' && crypto.randomUUID
        ? crypto.randomUUID()
        : `w-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
    const needsBusinessLine =
      item.type === 'chart' ||
      item.type === 'kpi' ||
      item.type === 'list_projects' ||
      item.type === 'list_opportunities' ||
      item.type === 'list_field_reports' ||
      item.type === 'project_calendar' ||
      (item.type === 'shortcuts' && widgetHasServicesShortcuts(item.config?.items as string[] | undefined));
    const widgetConfig: Record<string, unknown> = { ...item.config };
    if (needsBusinessLine) {
      widgetConfig.business_line =
        item.type === 'list_field_reports'
          ? inferDefaultFieldworkBusinessLine(me)
          : defaultBusinessLine;
    }
    const title =
      item.type === 'chart' && item.config?.metric
        ? getChartWidgetTitle(String(item.config.metric), defaultBusinessLine)
        : item.label;
    const widget: WidgetDef = {
      id,
      type: item.type,
      title,
      config: widgetConfig,
    };
    const { w, h } = defaultSize;
    const maxY = existingLayout.length ? Math.max(...existingLayout.map((l) => l.y + l.h), 0) : 0;
    const layoutItem: LayoutItem = { i: id, x: 0, y: maxY, w, h };
    onAdd(widget, layoutItem);
    onClose();
  };

  const tabItems = useMemo(
    () => GALLERY_TABS.map((tab) => ({ key: tab, label: TAB_LABELS[tab] })),
    [],
  );

  return (
    <AppModal
      open={open}
      onClose={onClose}
      title="Add Widget"
      description="Choose a widget to add to your dashboard. Click any card to add it."
      size="md"
      bodyClassName="flex min-h-0 flex-col p-0"
      footer={
        <div className={uiCx(uiLayout.actionsRow, 'w-full justify-end')}>
          <AppButton type="button" variant="secondary" size="sm" onClick={onClose}>
            Cancel
          </AppButton>
        </div>
      }
    >
      <div className={uiCx('shrink-0 border-b border-gray-100', uiColors.surface, uiSpacing.cardPadding)}>
        <AppTabs tabs={tabItems} value={activeTab} onChange={(key) => setActiveTab(key as (typeof GALLERY_TABS)[number])} />
      </div>

      <div className={uiCx('min-h-0 flex-1 overflow-y-auto', uiColors.surfaceSubtle, uiSpacing.cardPadding)}>
        {itemsByTab.length === 0 ? (
          <p className={uiCx(uiTypography.helper, 'py-8 text-center')}>No widgets in this category.</p>
        ) : (
          <>
            {activeTab === 'Charts' && chartGroups ? (
              <div className={uiSpacing.sectionStack}>
                <div>
                  <div className={uiCx(uiTypography.sectionTitle, 'mb-2')}>Opportunities</div>
                  <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
                    {chartGroups.opportunities.map((item) => (
                      <GalleryCard key={item.id} item={item} onSelect={() => handleSelect(item)} />
                    ))}
                  </div>
                </div>
                <div>
                  <div className={uiCx(uiTypography.sectionTitle, 'mb-2')}>Projects</div>
                  <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
                    {chartGroups.projects.map((item) => (
                      <GalleryCard key={item.id} item={item} onSelect={() => handleSelect(item)} />
                    ))}
                  </div>
                </div>
              </div>
            ) : activeTab === 'Shortcuts' ? (
              <div className="grid grid-cols-4 gap-3 sm:grid-cols-4">
                {itemsByTab.map((item) => (
                  <GalleryCard key={item.id} item={item} onSelect={() => handleSelect(item)} />
                ))}
              </div>
            ) : (
              <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
                {itemsByTab.map((item) => (
                  <GalleryCard key={item.id} item={item} onSelect={() => handleSelect(item)} />
                ))}
              </div>
            )}
          </>
        )}
      </div>
    </AppModal>
  );
}
