import { useState } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import { Check, CheckCircle2, Copy, Info, Mail } from 'lucide-react';
import PageHeader from '@/components/PageHeader';
import { getToken } from '@/lib/api';

type SuccessLocationState = {
  code?: string;
  kind?: string;
  emailStatus?: 'queued' | 'skipped' | 'sent' | 'failed';
} | null;

export default function SubmitSuccess() {
  const [params] = useSearchParams();
  const location = useLocation();
  const state = (location.state as SuccessLocationState) || null;

  const code = state?.code || params.get('code') || '';
  const kind = (state?.kind || params.get('kind') || 'estimate').toLowerCase();
  const isOrder = kind === 'order';
  const emailStatus = state?.emailStatus;
  const loggedIn = Boolean(getToken());

  const [copied, setCopied] = useState(false);

  async function handleCopy() {
    if (!code) return;
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2500);
    } catch {
      // Fallback for restricted clipboard contexts
      setCopied(false);
    }
  }

  return (
    <div className="bg-metals-fog/40">
      <PageHeader
        container="narrow"
        eyebrow={isOrder ? 'Order request submitted' : 'Estimate request submitted'}
        title={isOrder ? 'Order Request Received' : 'Estimate Request Received'}
        description={
          isOrder
            ? 'Your custom order request has been recorded for review and confirmation by our team.'
            : 'Your estimate request has been recorded and routed to our estimating team.'
        }
      />

      <div className="mk-container-narrow py-12">
        <div className="rounded-[4px] border border-metals-mist bg-white p-6 shadow-sm sm:p-8">
          <div className="flex items-start gap-3.5">
            <span className="mt-0.5 flex h-10 w-10 shrink-0 items-center justify-center rounded-[4px] bg-metals-red/10 text-metals-red">
              <CheckCircle2 className="h-5 w-5" aria-hidden />
            </span>
            <div className="min-w-0 flex-1">
              <h2 className="text-lg font-bold text-metals-ink">
                {isOrder
                  ? 'Thank you — we have received your order request'
                  : 'Thank you — we have received your estimate request'}
              </h2>
              <p className="mt-1.5 text-sm leading-relaxed text-metals-steel/85">
                {isOrder
                  ? 'Our team will review your items, specifications, and fulfillment preference before confirming production. This submission is a custom order request, not a finalized or paid purchase.'
                  : 'Our estimating team will review your project details and attachments and follow up with you directly.'}
              </p>
            </div>
          </div>

          {code ? (
            <div className="mt-6 flex flex-wrap items-center justify-between gap-4 rounded-[4px] border border-metals-mist bg-metals-fog/50 px-4 py-4">
              <div>
                <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-metals-steel/70">
                  Reference Number
                </p>
                <p className="mt-1 font-mono text-xl font-bold tracking-tight text-metals-ink">
                  {code}
                </p>
              </div>
              <button
                type="button"
                onClick={handleCopy}
                className="inline-flex items-center gap-1.5 rounded-[4px] border border-metals-mist bg-white px-3.5 py-2 text-xs font-semibold text-metals-ink transition-colors hover:border-metals-red hover:text-metals-red focus:outline-none focus-visible:ring-2 focus-visible:ring-metals-red/40"
              >
                {copied ? (
                  <>
                    <Check className="h-3.5 w-3.5 text-emerald-600" aria-hidden />
                    <span>Copied</span>
                  </>
                ) : (
                  <>
                    <Copy className="h-3.5 w-3.5" aria-hidden />
                    <span>Copy reference</span>
                  </>
                )}
              </button>
            </div>
          ) : null}

          {/* Accurate non-blocking email confirmation notice */}
          {emailStatus === 'queued' ? (
            <div
              role="status"
              className="mt-5 flex items-start gap-3 rounded-[4px] border border-metals-mist bg-metals-fog/30 px-4 py-3 text-xs leading-relaxed text-metals-steel"
            >
              <Mail className="mt-0.5 h-4 w-4 shrink-0 text-metals-red" aria-hidden />
              <p>
                A confirmation email has been queued for your inbox and will arrive shortly. Please
                also keep your reference number for your records.
              </p>
            </div>
          ) : emailStatus === 'skipped' || emailStatus === 'failed' ? (
            <div
              role="status"
              className="mt-5 flex items-start gap-3 rounded-[4px] border border-amber-200 bg-amber-50/70 px-4 py-3 text-xs leading-relaxed text-amber-950"
            >
              <Info className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" aria-hidden />
              <p>
                Your request is safely recorded with MK Metals, though a confirmation email could
                not be scheduled right now. Please save your reference number above for your
                records.
              </p>
            </div>
          ) : (
            <div className="mt-5 flex items-start gap-3 rounded-[4px] border border-metals-mist bg-metals-fog/30 px-4 py-3 text-xs leading-relaxed text-metals-steel">
              <Info className="mt-0.5 h-4 w-4 shrink-0 text-metals-steel/70" aria-hidden />
              <p>
                Keep your reference number for your records when speaking with our estimating or
                shop team.
              </p>
            </div>
          )}

          <div className="mt-7 flex flex-wrap items-center gap-3 border-t border-metals-mist pt-6">
            {loggedIn ? (
              <Link to="/account" className="mk-btn-primary">
                View in Customer Portal
              </Link>
            ) : (
              <Link to="/register" className="mk-btn-primary">
                Create account to track
              </Link>
            )}
            <Link to="/catalog" className="mk-btn-outline">
              Back to Catalog
            </Link>
          </div>
        </div>
      </div>
    </div>
  );
}
