import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { clearTokens, getToken, logout } from '@/lib/api';

const primaryNav = [
  { to: '/catalog', label: 'Products' },
  { to: '/how-it-works', label: 'Capabilities' },
  { to: '/contact', label: 'Contact' },
];

const footerNav = [
  ...primaryNav,
  { to: '/about', label: 'About' },
];

const LOGO = `${import.meta.env.BASE_URL}assets/brand/mkm-logo.png`;

function scrollToPageTop() {
  window.scrollTo({ top: 0, left: 0, behavior: 'auto' });
}

export default function SiteShell() {
  const navigate = useNavigate();
  const location = useLocation();
  const loggedIn = Boolean(getToken());
  const [menuOpen, setMenuOpen] = useState(false);
  const isHome = location.pathname === '/' || location.pathname === '';
  const [overHero, setOverHero] = useState(isHome);
  const [headerHeight, setHeaderHeight] = useState(56);
  const menuId = useId();
  const menuButtonRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const headerRef = useRef<HTMLElement>(null);

  const headerSolid = !isHome || !overHero || menuOpen;

  useLayoutEffect(() => {
    const measure = () => {
      const h = headerRef.current?.offsetHeight ?? 56;
      setHeaderHeight(h);
      document.documentElement.style.setProperty('--mk-header-h', `${h}px`);
    };
    measure();
    window.addEventListener('resize', measure);
    return () => window.removeEventListener('resize', measure);
  }, [menuOpen]);

  // New route → always start at top
  useLayoutEffect(() => {
    scrollToPageTop();
  }, [location.pathname, location.search, location.hash]);

  useEffect(() => {
    setMenuOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    if (!isHome) {
      setOverHero(false);
      return;
    }

    let raf = 0;
    let tries = 0;

    const update = () => {
      const hero = document.getElementById('mk-home-hero');
      if (!hero) {
        if (tries++ < 40) raf = requestAnimationFrame(update);
        return;
      }
      const headerH = headerRef.current?.offsetHeight ?? headerHeight;
      // Solid once the hero track has scrolled fully above the header
      const stillOverHero = hero.getBoundingClientRect().bottom > headerH + 1;
      setOverHero(stillOverHero);
    };

    const onScroll = () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(update);
    };

    update();
    window.addEventListener('scroll', onScroll, { passive: true });
    window.addEventListener('resize', onScroll);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener('scroll', onScroll);
      window.removeEventListener('resize', onScroll);
    };
  }, [isHome, location.key, headerHeight]);

  useEffect(() => {
    if (!menuOpen) return;

    const panel = panelRef.current;
    const previouslyFocused = document.activeElement as HTMLElement | null;
    const focusables = panel?.querySelectorAll<HTMLElement>(
      'a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])',
    );
    focusables?.[0]?.focus();

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        setMenuOpen(false);
        return;
      }
      if (e.key !== 'Tab' || !focusables?.length) return;
      const list = Array.from(focusables);
      const first = list[0];
      const last = list[list.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };

    document.addEventListener('keydown', onKeyDown);
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    return () => {
      document.removeEventListener('keydown', onKeyDown);
      document.body.style.overflow = prevOverflow;
      (previouslyFocused || menuButtonRef.current)?.focus();
    };
  }, [menuOpen]);

  return (
    <div className="flex min-h-screen flex-col bg-metals-paper text-metals-ink">
      <header
        ref={headerRef}
        className={`fixed inset-x-0 top-0 z-40 text-white transition-[background-color,border-color,backdrop-filter,box-shadow] duration-300 ${
          headerSolid
            ? 'border-b border-white/10 bg-[#1c1e22]/90 backdrop-blur-md'
            : 'border-b-0 bg-gradient-to-b from-black/55 via-black/20 to-transparent'
        }`}
      >
        <div className="mk-container-wide flex items-center gap-4 py-3">
          <Link to="/" className="shrink-0" onClick={scrollToPageTop}>
            <img src={LOGO} alt="Mack Kirk Metals" className="h-11 w-auto md:h-12" />
          </Link>

          <nav className="ml-2 hidden items-center gap-7 md:flex" aria-label="Primary">
            {primaryNav.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                onClick={scrollToPageTop}
                className={({ isActive }) =>
                  `mk-nav-link ${isActive ? 'mk-nav-link-active' : ''}`
                }
              >
                {item.label}
              </NavLink>
            ))}
          </nav>

          <div className="ml-auto flex items-center gap-2.5">
            {loggedIn ? (
              <>
                <Link
                  to="/account"
                  className="hidden px-2 text-[13px] text-white/75 transition-colors hover:text-white sm:inline"
                >
                  Account
                </Link>
                <button
                  type="button"
                  className="hidden px-2 text-[13px] text-white/65 transition-colors hover:text-white sm:inline"
                  onClick={async () => {
                    await logout();
                    clearTokens();
                    navigate('/');
                  }}
                >
                  Sign out
                </button>
              </>
            ) : (
              <Link
                to="/login"
                className="hidden px-2 text-[13px] text-white/75 transition-colors hover:text-white sm:inline"
              >
                Sign in
              </Link>
            )}
            <Link to="/orders" className="mk-btn-header-ghost hidden sm:inline-flex">
              Order now
            </Link>
            <Link to="/quote" className="mk-btn-header-primary">
              Request a Quote
            </Link>
            <button
              ref={menuButtonRef}
              type="button"
              className="inline-flex h-9 w-9 items-center justify-center rounded-[4px] border border-white/30 text-white transition-colors hover:bg-white/10 md:hidden"
              aria-expanded={menuOpen}
              aria-controls={menuId}
              aria-label={menuOpen ? 'Close menu' : 'Open menu'}
              onClick={() => setMenuOpen((open) => !open)}
            >
              <span className="sr-only">{menuOpen ? 'Close menu' : 'Open menu'}</span>
              <span aria-hidden className="flex flex-col gap-1.5">
                <span className={`block h-0.5 w-4 bg-white transition ${menuOpen ? 'translate-y-2 rotate-45' : ''}`} />
                <span className={`block h-0.5 w-4 bg-white transition ${menuOpen ? 'opacity-0' : ''}`} />
                <span className={`block h-0.5 w-4 bg-white transition ${menuOpen ? '-translate-y-2 -rotate-45' : ''}`} />
              </span>
            </button>
          </div>
        </div>

        {menuOpen && (
          <div
            id={menuId}
            ref={panelRef}
            className="border-t border-white/10 bg-[#16181b] px-4 py-4 md:hidden"
            role="dialog"
            aria-modal="true"
            aria-label="Mobile navigation"
          >
            <nav className="flex flex-col gap-1" aria-label="Mobile primary">
              {primaryNav.map((item) => (
                <NavLink
                  key={item.to}
                  to={item.to}
                  onClick={scrollToPageTop}
                  className={({ isActive }) =>
                    `px-2 py-3 text-sm font-semibold uppercase tracking-wide ${
                      isActive ? 'text-white underline decoration-metals-accent decoration-2 underline-offset-4' : 'text-white/75'
                    }`
                  }
                >
                  {item.label}
                </NavLink>
              ))}
            </nav>
            <div className="mt-4 flex flex-col gap-2 border-t border-white/10 pt-4">
              {loggedIn ? (
                <>
                  <Link to="/account" className="px-2 py-2 text-sm text-white/80">
                    Account
                  </Link>
                  <button
                    type="button"
                    className="px-2 py-2 text-left text-sm text-white/65"
                    onClick={async () => {
                      await logout();
                      clearTokens();
                      setMenuOpen(false);
                      navigate('/');
                    }}
                  >
                    Sign out
                  </button>
                </>
              ) : (
                <Link to="/login" className="px-2 py-2 text-sm text-white/80">
                  Sign in
                </Link>
              )}
              <Link to="/orders" className="mk-btn-ghost w-full">
                Order now
              </Link>
              <Link to="/quote" className="mk-btn-primary w-full">
                Request a Quote
              </Link>
            </div>
          </div>
        )}
      </header>

      <main className={`flex-1 ${isHome ? '' : 'pt-[var(--mk-header-h,3.5rem)]'}`}>
        <Outlet />
      </main>

      <footer className="bg-metals-ink text-white/80">
        <div className="h-px bg-white/15" />
        <div className="mk-container-wide grid gap-8 py-12 md:grid-cols-3">
          <div>
            <img src={LOGO} alt="Mack Kirk Metals" className="h-10 w-auto" />
            <p className="mt-3 text-sm leading-relaxed">
              Architectural sheet metal fabrication — custom profiles from our Langley shop.
            </p>
            <p className="mt-3 text-xs font-semibold uppercase tracking-wider text-white/45">Since 1908</p>
          </div>
          <div>
            <p className="text-xs font-semibold uppercase tracking-wider text-white/45">Explore</p>
            <ul className="mt-3 space-y-2 text-sm">
              {footerNav.map((item) => (
                <li key={item.to}>
                  <Link to={item.to} className="hover:text-white" onClick={scrollToPageTop}>
                    {item.label}
                  </Link>
                </li>
              ))}
              <li>
                <Link to="/quote" className="hover:text-white" onClick={scrollToPageTop}>
                  Request a Quote
                </Link>
              </li>
              <li>
                <Link to="/orders" className="hover:text-white" onClick={scrollToPageTop}>
                  Order now
                </Link>
              </li>
            </ul>
          </div>
          <div>
            <p className="text-xs font-semibold uppercase tracking-wider text-white/45">Shop & contact</p>
            <ul className="mt-3 space-y-2 text-sm">
              <li>9552 – 198 St</li>
              <li>Langley BC V1M 3C8</li>
              <li>
                <a href="tel:+16042587121" className="hover:text-white">
                  (604) 258-7121
                </a>
              </li>
              <li>
                <a href="mailto:metals@mackkirk.com" className="hover:text-white">
                  metals@mackkirk.com
                </a>
              </li>
            </ul>
            <Link to="/quote" className="mk-btn-primary mt-6">
              Request a Quote
            </Link>
          </div>
        </div>
        <div className="border-t border-white/10 py-4 text-center text-xs text-white/40">
          <p>© {new Date().getFullYear()} Mack Kirk Metals</p>
          <p className="mt-1 space-x-3">
            <Link to="/terms" className="hover:text-white/70">
              Terms
            </Link>
            <span aria-hidden>·</span>
            <Link to="/privacy" className="hover:text-white/70">
              Privacy
            </Link>
          </p>
        </div>
      </footer>
    </div>
  );
}
