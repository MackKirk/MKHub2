import { type RefObject, useEffect, useState } from 'react';

type Options = {
  /** Pixels from viewport top where the sticky stage pins (e.g. site header height). */
  stickyOffset?: number;
};

/** Scroll progress 0→1 for a track element, independent of media readiness. */
export function useScrollProgress(
  trackRef: RefObject<HTMLElement | null>,
  enabled: boolean,
  options: Options = {},
): number {
  const stickyOffset = options.stickyOffset ?? 0;
  const [progress, setProgress] = useState(0);

  useEffect(() => {
    if (!enabled) {
      setProgress(0);
      return;
    }

    let raf = 0;

    const measure = () => {
      const el = trackRef.current;
      if (!el) return;
      const rect = el.getBoundingClientRect();
      const total = el.offsetHeight - window.innerHeight;
      if (total <= 0) {
        setProgress(0);
        return;
      }
      // When the track sits just below the header, rect.top ≈ stickyOffset at rest.
      // Count scroll from that pin point so progress advances on the first wheel tick.
      const scrolled = stickyOffset - rect.top;
      const next = Math.min(1, Math.max(0, scrolled / total));
      setProgress(next);
    };

    const onScroll = () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(measure);
    };

    measure();
    window.addEventListener('scroll', onScroll, { passive: true });
    window.addEventListener('resize', onScroll);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener('scroll', onScroll);
      window.removeEventListener('resize', onScroll);
    };
  }, [trackRef, enabled, stickyOffset]);

  return progress;
}
