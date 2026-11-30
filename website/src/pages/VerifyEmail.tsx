import { FormEvent, useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import toast from 'react-hot-toast';
import PageHeader from '@/components/PageHeader';
import { ApiError, api, getToken } from '@/lib/api';

type VerifyState = 'loading' | 'success' | 'error' | 'missing';

export default function VerifyEmail() {
  const [params] = useSearchParams();
  const token = (params.get('token') || '').trim();
  const loggedIn = Boolean(getToken());

  const [state, setState] = useState<VerifyState>(() => (token ? 'loading' : 'missing'));
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [claimedCount, setClaimedCount] = useState<number>(0);

  const [resendEmail, setResendEmail] = useState('');
  const [resendBusy, setResendBusy] = useState(false);
  const [resendSent, setResendSent] = useState(false);

  useEffect(() => {
    if (!token) {
      setState('missing');
      return;
    }
    let cancelled = false;
    setState('loading');
    setErrorMsg(null);
    api<{ status: string; email_verified: boolean; claimed_count?: number }>(
      'POST',
      '/portal/metals/auth/verify-email',
      { token },
    )
      .then((res) => {
        if (cancelled) return;
        setClaimedCount(Number(res.claimed_count || 0));
        setState('success');
      })
      .catch((err) => {
        if (cancelled) return;
        setErrorMsg(
          err instanceof ApiError
            ? err.message
            : 'This verification link is invalid or has expired.',
        );
        setState('error');
      });
    return () => {
      cancelled = true;
    };
  }, [token]);

  async function onResend(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const email = resendEmail.trim();
    if (!loggedIn && !email) return;
    setResendBusy(true);
    try {
      await api('POST', '/portal/metals/auth/resend-verification', loggedIn ? {} : { email });
      setResendSent(true);
      toast.success('Verification email requested');
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : 'Unable to resend verification email');
    } finally {
      setResendBusy(false);
    }
  }

  return (
    <div>
      <PageHeader
        container="narrow"
        eyebrow="Account security"
        title="Email verification"
        description="Confirm ownership of your email address to complete account setup and link past guest requests."
      />

      <div className="mk-container-narrow py-12">
        {state === 'loading' && (
          <div className="rounded-[4px] border border-metals-mist bg-white p-6 text-sm text-metals-steel/80">
            Verifying your email address…
          </div>
        )}

        {state === 'success' && (
          <div className="rounded-[4px] border border-metals-mist bg-white p-6">
            <p className="text-xs font-semibold uppercase tracking-[0.14em] text-metals-accent">
              Verified
            </p>
            <h2 className="mt-2 font-display text-2xl font-bold tracking-tight text-metals-ink">
              Your email address is verified
            </h2>
            <p className="mt-3 text-sm leading-relaxed text-metals-steel/80">
              {claimedCount > 0
                ? `Your account is verified and ${claimedCount} previous guest request${claimedCount === 1 ? '' : 's'} submitted with this email ${claimedCount === 1 ? 'has' : 'have'} been linked to your account.`
                : 'Your account is verified. Estimates and orders submitted with your account will appear in your portal.'}
            </p>
            <div className="mt-6 flex flex-wrap gap-3">
              <Link to={loggedIn ? '/account' : '/login'} className="mk-btn-primary">
                {loggedIn ? 'Go to account' : 'Sign in'}
              </Link>
              <Link to="/catalog" className="mk-btn-outline">
                Browse products
              </Link>
            </div>
          </div>
        )}

        {(state === 'error' || state === 'missing') && (
          <div className="rounded-[4px] border border-metals-mist bg-white p-6">
            <p className="text-xs font-semibold uppercase tracking-[0.14em] text-metals-accent">
              Verification required
            </p>
            <h2 className="mt-2 font-display text-2xl font-bold tracking-tight text-metals-ink">
              {state === 'missing'
                ? 'Verification link is incomplete'
                : 'Verification link expired or invalid'}
            </h2>
            <p className="mt-3 text-sm leading-relaxed text-metals-steel/80">
              {errorMsg ||
                'Open the verification link from your email, or request a new verification link below.'}
            </p>

            {resendSent ? (
              <p className="mt-5 rounded-[4px] border border-metals-mist bg-metals-paper px-4 py-3 text-sm text-metals-steel/85">
                If an unverified account exists for that address, a fresh verification link has been
                sent. Please check your inbox and spam folder.
              </p>
            ) : (
              <form onSubmit={onResend} className="mt-6 space-y-4">
                {!loggedIn && (
                  <label className="block text-sm">
                    <span className="font-medium">Account email</span>
                    <input
                      type="email"
                      required
                      value={resendEmail}
                      onChange={(e) => setResendEmail(e.target.value)}
                      autoComplete="email"
                      className="mk-input"
                    />
                  </label>
                )}
                <div className="flex flex-wrap gap-3">
                  <button
                    type="submit"
                    disabled={resendBusy}
                    className="mk-btn-primary disabled:opacity-60"
                  >
                    {resendBusy ? 'Sending…' : 'Resend verification email'}
                  </button>
                  <Link to={loggedIn ? '/account' : '/login'} className="mk-btn-outline">
                    {loggedIn ? 'Back to account' : 'Back to sign in'}
                  </Link>
                </div>
              </form>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
