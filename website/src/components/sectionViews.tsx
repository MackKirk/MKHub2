import type { ReactNode } from 'react';

/** Section drawings only for slugs whose geometry is known/confirmed. */
const SECTION_VIEWS: Record<string, ReactNode> = {
  'z-bar': (
    <svg viewBox="0 0 120 80" className="h-full w-full" fill="none" aria-hidden>
      <path d="M20 20 H55 V40 H100 V60 H65 V40 H20 Z" stroke="#1c1e22" strokeWidth="1.5" />
    </svg>
  ),
  'j-channel': (
    <svg viewBox="0 0 120 80" className="h-full w-full" fill="none" aria-hidden>
      <path d="M30 18 V62 H90 V48 H45 V18 Z" stroke="#1c1e22" strokeWidth="1.5" />
    </svg>
  ),
  'drip-edge': (
    <svg viewBox="0 0 120 80" className="h-full w-full" fill="none" aria-hidden>
      <path d="M18 28 H78 L102 52 H78 V58 H18 Z" stroke="#1c1e22" strokeWidth="1.5" />
    </svg>
  ),
  'outside-corner': (
    <svg viewBox="0 0 120 80" className="h-full w-full" fill="none" aria-hidden>
      <path d="M30 20 V60 H70" stroke="#1c1e22" strokeWidth="1.5" />
    </svg>
  ),
  'inside-corner': (
    <svg viewBox="0 0 120 80" className="h-full w-full" fill="none" aria-hidden>
      <path d="M90 20 V60 H50" stroke="#1c1e22" strokeWidth="1.5" />
    </svg>
  ),
};

export function getSectionView(slug: string): ReactNode | null {
  return SECTION_VIEWS[slug] ?? null;
}

export function hasSectionView(slug: string): boolean {
  return slug in SECTION_VIEWS;
}
