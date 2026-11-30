import { type ReactNode, useRef } from 'react';
import { useInViewOnce } from '@/hooks/useInViewOnce';

type Props = {
  children: ReactNode;
  className?: string;
  /** 0-based stagger index → ~80ms steps */
  delay?: number;
};

/** Once-on-viewport fade-up for section content. */
export default function SectionReveal({ children, className = '', delay = 0 }: Props) {
  const ref = useRef<HTMLDivElement>(null);
  const inView = useInViewOnce(ref);
  const delayClass = delay > 0 ? `mk-reveal-delay-${Math.min(delay, 6)}` : '';

  return (
    <div
      ref={ref}
      className={`mk-reveal ${inView ? `mk-reveal-active ${delayClass}` : ''} ${className}`}
    >
      {children}
    </div>
  );
}
