import { type RefObject, useEffect, useState } from 'react';

/** True once the element intersects the viewport; stays true thereafter. */
export function useInViewOnce(ref: RefObject<HTMLElement | null>): boolean {
  const [inView, setInView] = useState(false);

  useEffect(() => {
    const el = ref.current;
    if (!el || inView) return;

    const io = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          setInView(true);
          io.disconnect();
        }
      },
      { rootMargin: '0px 0px -8% 0px', threshold: 0.12 },
    );

    io.observe(el);
    return () => io.disconnect();
  }, [ref, inView]);

  return inView;
}
