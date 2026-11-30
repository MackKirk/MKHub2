import type { ReactNode } from 'react';

type Container = 'wide' | 'standard' | 'narrow';
type Variant = 'dark' | 'light';

type Props = {
  title: string;
  eyebrow?: string;
  description?: ReactNode;
  actions?: ReactNode;
  variant?: Variant;
  container?: Container;
  /** Play shared header entrance animation on mount. Default true. */
  animate?: boolean;
  className?: string;
};

const containerClass: Record<Container, string> = {
  wide: 'mk-container-wide',
  standard: 'mk-container-standard',
  narrow: 'mk-container-narrow',
};

/**
 * Shared internal-page title band (dark charcoal or light).
 * Animation sequence: eyebrow → title → red rule → description → actions.
 */
export default function PageHeader({
  title,
  eyebrow,
  description,
  actions,
  variant = 'dark',
  container = 'wide',
  animate = true,
  className = '',
}: Props) {
  const isDark = variant === 'dark';
  const enter = animate ? 'mk-ph-enter' : '';

  return (
    <section
      className={`mk-page-header ${isDark ? 'mk-page-header-dark' : 'mk-page-header-light'} ${className}`}
    >
      <div className={`${containerClass[container]} py-12 md:py-14`}>
        {eyebrow ? (
          <p
            className={`mk-page-header-eyebrow ${enter} ${animate ? 'mk-ph-enter-1' : ''} ${
              isDark ? 'text-white/50' : 'text-metals-steel/50'
            }`}
          >
            {eyebrow}
          </p>
        ) : null}

        <div className={`flex w-full items-center gap-3 ${eyebrow ? 'mt-3' : ''}`}>
          <h1
            className={`mk-page-header-title ${enter} ${animate ? 'mk-ph-enter-2' : ''} ${
              isDark ? 'text-white' : 'text-metals-ink'
            }`}
          >
            {title}
          </h1>
          <span
            className={`mk-page-header-rule ${animate ? 'mk-ph-enter-rule' : 'mk-page-header-rule-static'}`}
            aria-hidden
          />
        </div>

        {(description || actions) && (
          <div className="mt-3 flex flex-wrap items-end justify-between gap-4">
            {description ? (
              <p
                className={`mk-page-header-desc max-w-2xl ${enter} ${animate ? 'mk-ph-enter-3' : ''} ${
                  isDark ? 'text-white/70' : 'text-metals-steel/75'
                }`}
              >
                {description}
              </p>
            ) : (
              <span />
            )}
            {actions ? (
              <div className={`shrink-0 ${enter} ${animate ? 'mk-ph-enter-4' : ''}`}>{actions}</div>
            ) : null}
          </div>
        )}
      </div>
    </section>
  );
}
