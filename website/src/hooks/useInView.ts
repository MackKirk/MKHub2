import { type RefObject, useEffect, useState } from 'react';

type Options = {
  /**
   * Intersection ratio required to count as “entered” (play animation).
   * Default 0.18
   */
  enterRatio?: number;
  /**
   * Intersection ratio at/below which we count as “left” (reset for replay).
   * Default 0 — only when fully off-screen. Partial visibility keeps the visible state.
   */
  exitRatio?: number;
  /** Observer rootMargin. Default none. */
  rootMargin?: string;
};

/**
 * Viewport visibility with enter/exit hysteresis.
 * Stays “in view” while any meaningful portion remains visible; only resets
 * when the element has fully left (or fallen to `exitRatio`), so entrance
 * animations can replay on the next full re-entry.
 */
export function useInView(
  ref: RefObject<HTMLElement | null>,
  { enterRatio = 0.18, exitRatio = 0, rootMargin = '0px' }: Options = {},
): boolean {
  const [inView, setInView] = useState(false);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;

    const thresholds = Array.from(
      new Set([0, exitRatio, enterRatio, 0.25, 0.5, 0.75, 1].filter((t) => t >= 0 && t <= 1)),
    ).sort((a, b) => a - b);

    const io = new IntersectionObserver(
      ([entry]) => {
        const ratio = entry.intersectionRatio;
        if (ratio <= exitRatio || !entry.isIntersecting) {
          setInView(false);
          return;
        }
        if (ratio >= enterRatio) {
          setInView(true);
        }
        // Between exitRatio and enterRatio: keep previous state (hysteresis)
      },
      { threshold: thresholds, rootMargin },
    );

    io.observe(el);
    return () => io.disconnect();
  }, [ref, enterRatio, exitRatio, rootMargin]);

  return inView;
}
