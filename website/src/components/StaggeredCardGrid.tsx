import { type ReactNode, useCallback, useEffect, useRef, useState } from 'react';
import { useMediaQuery } from '@/hooks/useMediaQuery';
import { usePrefersReducedMotion } from '@/hooks/usePrefersReducedMotion';

type Props<T> = {
  items: T[];
  getKey: (item: T, index: number) => string;
  renderItem: (item: T, index: number) => ReactNode;
  className?: string;
};

const STAGGER_MS = 230;

/**
 * Row-based staggered card entrance with top-to-bottom replay.
 * Observes stationary grid slots and animates their inner child so initial downward
 * offsets never shift IntersectionObserver triggers.
 * - Desktop (3 cols): 80px rise, 950ms ease-out, 0 / 230 / 460ms per row.
 * - Tablet (2 cols): 80px rise, 950ms ease-out, 0 / 230ms per row.
 * - Mobile (1 col): 48px rise, 750ms ease-out, 0ms stagger (independent per card).
 * - Resets only when exiting below the viewport, so re-animation only occurs on
 *   top-to-bottom scrolling.
 */
export default function StaggeredCardGrid<T>({
  items,
  getKey,
  renderItem,
  className = 'mt-12 grid gap-5 sm:grid-cols-2 lg:grid-cols-3',
}: Props<T>) {
  const reducedMotion = usePrefersReducedMotion();
  const isLg = useMediaQuery('(min-width: 1024px)');
  const isSm = useMediaQuery('(min-width: 640px)');
  const cols = isLg ? 3 : isSm ? 2 : 1;

  const canAnimate =
    !reducedMotion && typeof window !== 'undefined' && typeof IntersectionObserver !== 'undefined';

  const [revealed, setRevealed] = useState<Set<number>>(() => new Set());
  const [immediate, setImmediate] = useState<Set<number>>(() => new Set());
  const slotRefs = useRef<(HTMLDivElement | null)[]>([]);
  const colsRef = useRef(cols);
  colsRef.current = cols;

  const itemsKey = items.map((item, i) => getKey(item, i)).join(',');

  useEffect(() => {
    setRevealed(new Set());
    setImmediate(new Set());
  }, [itemsKey]);

  useEffect(() => {
    if (!canAnimate || items.length === 0) return;

    const getGroupIndices = (idx: number, currentCols: number): number[] => {
      if (currentCols > 1) {
        const rowStart = Math.floor(idx / currentCols) * currentCols;
        const rowEnd = Math.min(rowStart + currentCols, items.length);
        const out: number[] = [];
        for (let i = rowStart; i < rowEnd; i++) out.push(i);
        return out;
      }
      return [idx];
    };

    const enterObserver = new IntersectionObserver(
      (entries) => {
        const toReveal: number[] = [];
        const currentCols = colsRef.current;

        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          const idx = Number((entry.target as HTMLElement).dataset.cardIndex);
          if (Number.isNaN(idx)) continue;
          toReveal.push(...getGroupIndices(idx, currentCols));
        }

        if (toReveal.length > 0) {
          setRevealed((prev) => {
            let changed = false;
            const next = new Set(prev);
            for (const i of toReveal) {
              if (!next.has(i)) {
                next.add(i);
                changed = true;
              }
            }
            return changed ? next : prev;
          });
        }
      },
      { threshold: 0.05, rootMargin: '0px 0px -15% 0px' },
    );

    const exitObserver = new IntersectionObserver(
      (entries) => {
        const toReset: number[] = [];
        const currentCols = colsRef.current;

        for (const entry of entries) {
          if (entry.isIntersecting) continue;
          const idx = Number((entry.target as HTMLElement).dataset.cardIndex);
          if (Number.isNaN(idx)) continue;

          const group = getGroupIndices(idx, currentCols);
          const allBelowViewport = group.every((i) => {
            const el = slotRefs.current[i];
            if (!el) return true;
            const rect = el.getBoundingClientRect();
            return rect.top >= window.innerHeight;
          });
          if (allBelowViewport) {
            toReset.push(...group);
          }
        }

        if (toReset.length > 0) {
          setRevealed((prev) => {
            let changed = false;
            const next = new Set(prev);
            for (const i of toReset) {
              if (next.delete(i)) changed = true;
            }
            return changed ? next : prev;
          });
          setImmediate((prev) => {
            let changed = false;
            const next = new Set(prev);
            for (const i of toReset) {
              if (next.delete(i)) changed = true;
            }
            return changed ? next : prev;
          });
        }
      },
      { threshold: 0, rootMargin: '0px' },
    );

    slotRefs.current.forEach((el) => {
      if (el) {
        enterObserver.observe(el);
        exitObserver.observe(el);
      }
    });

    return () => {
      enterObserver.disconnect();
      exitObserver.disconnect();
    };
  }, [canAnimate, items.length, itemsKey]);

  const handleCardFocus = useCallback((index: number) => {
    setImmediate((prev) => {
      if (prev.has(index)) return prev;
      const next = new Set(prev);
      next.add(index);
      return next;
    });
    setRevealed((prev) => {
      if (prev.has(index)) return prev;
      const next = new Set(prev);
      next.add(index);
      return next;
    });
  }, []);

  return (
    <div className={className}>
      {items.map((item, i) => {
        const isImmediate = !canAnimate || immediate.has(i);
        const isVisible = isImmediate || revealed.has(i);
        const delayMs = isImmediate || cols === 1 ? 0 : (i % cols) * STAGGER_MS;

        let motionClass = 'mk-home-card-motion';
        if (canAnimate && !isImmediate) {
          motionClass += isVisible ? ' mk-home-card-enter' : ' mk-home-card-pending';
        }

        return (
          <div
            key={getKey(item, i)}
            ref={(el) => {
              slotRefs.current[i] = el;
            }}
            data-card-index={i}
            onFocus={() => handleCardFocus(i)}
            className="mk-home-card-slot"
          >
            <div
              className={motionClass}
              style={
                canAnimate && !isImmediate && isVisible && delayMs > 0
                  ? { animationDelay: `${delayMs}ms` }
                  : undefined
              }
            >
              {renderItem(item, i)}
            </div>
          </div>
        );
      })}
    </div>
  );
}
