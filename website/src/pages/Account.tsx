import { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import toast from 'react-hot-toast';
import { ApiError, api, type Submission } from '@/lib/api';

type Me = {
  id: string;
  email: string;
  name?: string | null;
  email_verified?: boolean;
  email_verified_at?: string | null;
  memberships: { metals_client_id: string; name?: string | null; role: string }[];
};

type KindFilter = 'all' | 'estimate' | 'order';

function statusBadgeClass(status: string): string {
  switch (status) {
    case 'new':
      return 'border-slate-200 bg-slate-100 text-slate-800';
    case 'in_review':
      return 'border-amber-200 bg-amber-50 text-amber-800';
    case 'quoted':
      return 'border-blue-200 bg-blue-50 text-blue-800';
    case 'confirmed':
    case 'in_production':
      return 'border-indigo-200 bg-indigo-50 text-indigo-800';
    case 'ready':
    case 'shipped':
      return 'border-emerald-200 bg-emerald-50 text-emerald-800';
    case 'cancelled':
      return 'border-red-200 bg-red-50 text-red-700';
    default:
      return 'border-metals-mist bg-metals-fog text-metals-steel';
  }
}

export default function Account() {
  const [me, setMe] = useState<Me | null>(null);
  const [items, setItems] = useState<Submission[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [kindFilter, setKindFilter] = useState<KindFilter>('all');
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const [showWelcome, setShowWelcome] = useState(
    params.get('welcome') === '1' || params.get('verify') === 'pending',
  );
  const [resending, setResending] = useState(false);
  const [resent, setResent] = useState(false);

  useEffect(() => {
    Promise.all([
      api<Me>('GET', '/portal/metals/me'),
      api<{ items: Submission[] }>('GET', '/portal/metals/submissions'),
    ])
      .then(([profile, subs]) => {
        setMe(profile);
        setItems(subs.items || []);
      })
      .catch((e) => {
        if (e instanceof ApiError && e.status === 401) {
          navigate('/login', { replace: true, state: { from: '/account' } });
          return;
        }
        setError(e.message || 'Failed to load account');
      });
  }, [navigate]);

  function dismissWelcome() {
    setShowWelcome(false);
    if (params.get('welcome') || params.get('verify')) {
      navigate('/account', { replace: true });
    }
  }

  async function handleResendVerification() {
    setResending(true);
    try {
      await api('POST', '/portal/metals/auth/resend-verification', {});
      setResent(true);
      toast.success('Verification email sent');
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : 'Unable to send verification email');
    } finally {
      setResending(false);
    }
  }

  const openCount = items.filter((i) => !['shipped', 'cancelled'].includes(i.status)).length;
  const estimateCount = items.filter((i) => i.kind === 'estimate').length;
  const orderCount = items.filter((i) => i.kind === 'order').length;
  const needsVerification = Boolean(me && me.email_verified === false);

  const filteredItems = useMemo(() => {
    if (kindFilter === 'all') return items;
    return items.filter((i) => i.kind === kindFilter);
  }, [items, kindFilter]);

  return (
    <div className="mk-container-standard py-12">
      {needsVerification && (
        <div
          role="status"
          className="mb-6 flex flex-wrap items-center justify-between gap-4 rounded-[4px] border border-metals-accent/35 bg-white px-5 py-4 text-sm"
        >
          <div className="max-w-2xl">
            <p className="text-xs font-semibold uppercase tracking-[0.14em] text-metals-accent">
              Email verification required
            </p>
            <p className="mt-1 text-metals-steel/85">
              Please verify <span className="font-semibold text-metals-ink">{me?.email}</span> using
              the link we sent to your inbox. Previous guest requests submitted with this email will
              only appear after verification.
            </p>
            {resent && (
              <p className="mt-1 text-xs text-metals-steel/65">
                A new verification link has been sent. Check your inbox and spam folder.
              </p>
            )}
          </div>
          <button
            type="button"
            disabled={resending}
            onClick={handleResendVerification}
            className="mk-btn-outline !h-9 shrink-0 !px-3.5 text-xs disabled:opacity-60"
          >
            {resending ? 'Sending…' : 'Resend verification email'}
          </button>
        </div>
      )}

      {showWelcome && !needsVerification && (
        <div className="mb-6 flex flex-wrap items-start justify-between gap-3 rounded-[4px] border border-metals-accent/25 bg-white px-4 py-3 text-sm">
          <p className="text-metals-steel/85">
            Welcome. Estimates and orders submitted with your account will show up here so you can
            track status online.
          </p>
          <button
            type="button"
            className="shrink-0 text-xs font-semibold uppercase text-metals-accent hover:underline"
            onClick={dismissWelcome}
          >
            Dismiss
          </button>
        </div>
      )}

      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="font-display text-4xl font-extrabold tracking-tight">Customer Portal</h1>
          {me && (
            <p className="mt-2 text-sm text-metals-steel/70">
              {me.name || me.email}
              {me.email_verified ? ' · Verified' : ' · Pending verification'}
            </p>
          )}
        </div>
        <div className="flex gap-2">
          <Link to="/quote" className="mk-btn-primary !px-3.5 !py-2 text-xs">
            New estimate
          </Link>
          <Link to="/orders" className="mk-btn-outline !px-3.5 !py-2 text-xs">
            New order
          </Link>
        </div>
      </div>

      {error && (
        <p role="alert" className="mt-6 text-sm text-red-600">
          {error}
        </p>
      )}

      <div className="mt-8 grid gap-4 sm:grid-cols-3">
        <div className="rounded-[4px] border border-metals-mist bg-white p-4">
          <p className="text-xs uppercase tracking-wide text-metals-steel/55">Open requests</p>
          <p className="mt-1 font-display text-3xl font-bold">{openCount}</p>
        </div>
        <div className="rounded-[4px] border border-metals-mist bg-white p-4">
          <p className="text-xs uppercase tracking-wide text-metals-steel/55">Estimate requests</p>
          <p className="mt-1 font-display text-3xl font-bold">{estimateCount}</p>
        </div>
        <div className="rounded-[4px] border border-metals-mist bg-white p-4">
          <p className="text-xs uppercase tracking-wide text-metals-steel/55">Order requests</p>
          <p className="mt-1 font-display text-3xl font-bold">{orderCount}</p>
        </div>
      </div>

      <div className="mt-10 flex flex-wrap items-center justify-between gap-3">
        <h2 className="font-display text-2xl font-bold">Submissions</h2>
        <div
          role="group"
          aria-label="Filter submissions by type"
          className="inline-flex rounded-[4px] border border-metals-mist bg-white p-0.5 text-xs"
        >
          {(
            [
              { id: 'all', label: `All (${items.length})` },
              { id: 'estimate', label: `Estimates (${estimateCount})` },
              { id: 'order', label: `Orders (${orderCount})` },
            ] as const
          ).map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setKindFilter(tab.id)}
              aria-pressed={kindFilter === tab.id}
              className={`rounded-[3px] px-3 py-1.5 font-semibold transition-colors ${
                kindFilter === tab.id
                  ? 'bg-metals-charcoal text-white'
                  : 'text-metals-steel hover:text-metals-ink'
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </div>

      {filteredItems.length === 0 && !error ? (
        <div className="mt-4 rounded-[4px] border border-metals-mist bg-white px-5 py-8 text-center text-sm text-metals-steel/75">
          {items.length === 0
            ? 'No submissions yet. Request an estimate or place a custom order to get started.'
            : 'No submissions match the selected filter.'}
        </div>
      ) : null}

      {filteredItems.length > 0 ? (
        <ul className="mt-4 divide-y divide-metals-mist rounded-[4px] border border-metals-mist bg-white">
          {filteredItems.map((s) => {
            const isOrder = s.kind === 'order';
            return (
              <li key={s.id}>
                <Link
                  to={`/account/submissions/${s.id}`}
                  className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5 transition-colors hover:bg-metals-fog/50"
                >
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-sm font-bold text-metals-ink">
                        {s.submission_code}
                      </span>
                      <span
                        className={`inline-flex items-center rounded-[3px] border px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wider ${
                          isOrder
                            ? 'border-metals-red/30 bg-metals-red/[0.06] text-metals-red'
                            : 'border-metals-mist bg-metals-fog text-metals-steel'
                        }`}
                      >
                        {isOrder ? 'Order Request' : 'Estimate Request'}
                      </span>
                      <span
                        className={`inline-flex items-center rounded-[3px] border px-2 py-0.5 text-[11px] font-semibold ${statusBadgeClass(
                          s.status,
                        )}`}
                      >
                        {s.status_label}
                      </span>
                    </div>
                    {s.project_po || s.company_name ? (
                      <p className="mt-1 truncate text-xs text-metals-steel/75">
                        {[s.project_po ? `PO: ${s.project_po}` : null, s.company_name]
                          .filter(Boolean)
                          .join(' · ')}
                      </p>
                    ) : null}
                  </div>
                  <p className="shrink-0 text-xs text-metals-steel/60">
                    {s.created_at ? new Date(s.created_at).toLocaleDateString() : ''}
                  </p>
                </Link>
              </li>
            );
          })}
        </ul>
      ) : null}
    </div>
  );
}
