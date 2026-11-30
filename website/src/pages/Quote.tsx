import { FormEvent, useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { Check, CheckCircle2, ClipboardList, Layers, Ruler, Clock } from 'lucide-react';
import toast from 'react-hot-toast';
import FileUploadZone from '@/components/FileUploadZone';
import PageHeader from '@/components/PageHeader';
import SectionReveal from '@/components/SectionReveal';
import { usePortalPrefill } from '@/hooks/usePortalPrefill';
import { ApiError, apiForm } from '@/lib/api';

const CUSTOMER_TYPES = [
  { value: 'siding', label: 'Siding / exterior contractor' },
  { value: 'roofing', label: 'Roofing contractor' },
  { value: 'general', label: 'General contractor' },
  { value: 'architect', label: 'Architect / designer' },
  { value: 'homeowner', label: 'Homeowner' },
  { value: 'other', label: 'Other' },
] as const;

const GUIDANCE_ITEMS = [
  {
    icon: ClipboardList,
    title: 'Profile type or drawings',
    detail: 'Include standard profile names, hand sketches, PDF details, or CAD/DWG drawings.',
  },
  {
    icon: Ruler,
    title: 'Approximate quantities & run lengths',
    detail: 'Share piece counts, linear footage, or typical lengths (e.g., 10 ft sections).',
  },
  {
    icon: Layers,
    title: 'Material, gauge & colour',
    detail: 'Note steel, aluminum, copper, or zinc along with gauge and finish preference.',
  },
  {
    icon: Clock,
    title: 'Required timing',
    detail: 'Let us know your target jobsite date or pickup window so we can plan accordingly.',
  },
] as const;

type EstimateResponse = {
  id: string;
  submission_code: string;
  confirmation_email_status?: 'queued' | 'skipped' | 'sent' | 'failed';
};

export default function Quote() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const prefillName = params.get('name') || '';
  const productId = params.get('product_id') || '';

  const { isAuthenticated, profile } = usePortalPrefill();

  const [contactName, setContactName] = useState('');
  const [companyName, setCompanyName] = useState('');
  const [contactEmail, setContactEmail] = useState('');
  const [contactPhone, setContactPhone] = useState('');
  const [customerType, setCustomerType] = useState('');
  const [notes, setNotes] = useState(() => (prefillName ? `Interested in: ${prefillName}` : ''));
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const dirtyRef = useRef({
    contactName: false,
    companyName: false,
    contactEmail: false,
    contactPhone: false,
  });

  useEffect(() => {
    if (!profile) return;
    const profileName = profile.name || profile.full_name || '';
    if (!dirtyRef.current.contactName && profileName) {
      setContactName((prev) => prev || profileName);
    }
    if (!dirtyRef.current.contactEmail && profile.email) {
      setContactEmail((prev) => prev || profile.email || '');
    }
    if (!dirtyRef.current.companyName && profile.company_name) {
      setCompanyName((prev) => prev || profile.company_name || '');
    }
    if (!dirtyRef.current.contactPhone && profile.phone) {
      setContactPhone((prev) => prev || profile.phone || '');
    }
  }, [profile]);

  async function onSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy) return;

    setFormError(null);
    if (!contactName.trim()) {
      setFormError('Please enter your full name.');
      return;
    }
    if (!contactEmail.trim()) {
      setFormError('Please enter a valid email address.');
      return;
    }
    if (!contactPhone.trim()) {
      setFormError('Please enter a phone number.');
      return;
    }
    if (!customerType) {
      setFormError('Please select the option that best describes your work.');
      return;
    }

    const fd = new FormData();
    fd.set('contact_name', contactName.trim());
    fd.set('company_name', companyName.trim());
    fd.set('contact_email', contactEmail.trim());
    fd.set('contact_phone', contactPhone.trim());
    fd.set('customer_type', customerType);
    fd.set('notes', notes.trim());
    fd.set('notify_email', 'true');
    fd.set('notify_sms', 'false');

    const items = prefillName
      ? [
          {
            description: prefillName,
            catalog_product_id: productId || undefined,
            quantity: 1,
          },
        ]
      : [];
    fd.set('items_json', JSON.stringify(items));
    files.forEach((f) => fd.append('files', f));

    setBusy(true);
    try {
      const res = await apiForm<EstimateResponse>('/public/metals/estimates', fd);
      toast.success('Estimate request submitted');
      navigate(
        `/submit-success?code=${encodeURIComponent(res.submission_code)}&kind=estimate`,
        {
          state: {
            code: res.submission_code,
            kind: 'estimate',
            emailStatus: res.confirmation_email_status,
          },
        },
      );
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : 'Unable to submit your request. Please try again.';
      setFormError(msg);
      toast.error(msg);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="bg-metals-paper">
      <PageHeader
        container="wide"
        eyebrow="Request a quote"
        title="Get a free estimate"
        description="Share your profiles, run lengths, gauge, and colour — with a sketch or drawing when you have one. Our estimating team reviews every project directly."
      />

      <div className="mk-container-wide py-10 md:py-12">
        <div className="grid items-start gap-8 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)] lg:gap-10">
          {/* Main Form Card */}
          <form
            onSubmit={onSubmit}
            noValidate
            className="rounded-[4px] border border-metals-mist bg-white p-6 sm:p-8"
          >
            {isAuthenticated && profile ? (
              <div className="mb-6 flex items-center gap-2.5 rounded-[4px] border border-metals-mist bg-metals-paper/70 px-4 py-2.5 text-xs text-metals-steel">
                <CheckCircle2 className="h-4 w-4 shrink-0 text-metals-accent" aria-hidden />
                <span>
                  Signed in as <strong className="text-metals-ink">{profile.email}</strong>. This
                  estimate request will be linked to your Customer Portal.
                </span>
              </div>
            ) : null}

            {prefillName ? (
              <div className="mb-6 rounded-[4px] border border-metals-accent/25 bg-metals-accent/[0.04] px-4 py-3 text-sm text-metals-ink">
                <span className="text-xs font-semibold uppercase tracking-wider text-metals-accent">
                  Selected catalog item
                </span>
                <p className="mt-0.5 font-semibold">{prefillName}</p>
              </div>
            ) : null}

            {formError ? (
              <div
                role="alert"
                className="mb-6 rounded-[4px] border border-red-200 bg-red-50 px-4 py-3 text-sm font-medium text-red-700"
              >
                {formError}
              </div>
            ) : null}

            {/* 01 — Contact Details */}
            <SectionReveal>
              <section aria-labelledby="quote-sec-01" className="pb-8">
                <div className="mb-5 flex items-baseline gap-3 border-b border-metals-mist pb-3">
                  <span className="font-mono text-xs font-bold tracking-widest text-metals-accent">
                    01
                  </span>
                  <h2
                    id="quote-sec-01"
                    className="font-display text-base font-bold tracking-tight text-metals-ink"
                  >
                    Contact Details
                  </h2>
                </div>

                <div className="grid gap-x-5 gap-y-4 sm:grid-cols-2">
                  <label className="block text-sm">
                    <span className="font-semibold text-metals-ink">
                      Full Name <span className="text-metals-accent">*</span>
                    </span>
                    <input
                      name="contact_name"
                      type="text"
                      required
                      autoComplete="name"
                      value={contactName}
                      onChange={(e) => {
                        dirtyRef.current.contactName = true;
                        setContactName(e.target.value);
                      }}
                      placeholder="Jane Smith"
                      className="mk-input mt-1.5"
                    />
                  </label>

                  <label className="block text-sm">
                    <span className="font-semibold text-metals-ink">Company</span>
                    <input
                      name="company_name"
                      type="text"
                      autoComplete="organization"
                      value={companyName}
                      onChange={(e) => {
                        dirtyRef.current.companyName = true;
                        setCompanyName(e.target.value);
                      }}
                      placeholder="Optional"
                      className="mk-input mt-1.5"
                    />
                  </label>

                  <label className="block text-sm">
                    <span className="font-semibold text-metals-ink">
                      Email <span className="text-metals-accent">*</span>
                    </span>
                    <input
                      name="contact_email"
                      type="email"
                      required
                      autoComplete="email"
                      value={contactEmail}
                      onChange={(e) => {
                        dirtyRef.current.contactEmail = true;
                        setContactEmail(e.target.value);
                      }}
                      placeholder="jane@company.com"
                      className="mk-input mt-1.5"
                    />
                  </label>

                  <label className="block text-sm">
                    <span className="font-semibold text-metals-ink">
                      Phone <span className="text-metals-accent">*</span>
                    </span>
                    <input
                      name="contact_phone"
                      type="tel"
                      required
                      autoComplete="tel"
                      value={contactPhone}
                      onChange={(e) => {
                        dirtyRef.current.contactPhone = true;
                        setContactPhone(e.target.value);
                      }}
                      placeholder="(604) 555-0140"
                      className="mk-input mt-1.5"
                    />
                  </label>
                </div>
              </section>
            </SectionReveal>

            {/* 02 — Project Information */}
            <SectionReveal delay={1}>
              <section aria-labelledby="quote-sec-02" className="border-t border-metals-mist py-8">
                <div className="mb-5 flex items-baseline gap-3 border-b border-metals-mist pb-3">
                  <span className="font-mono text-xs font-bold tracking-widest text-metals-accent">
                    02
                  </span>
                  <h2
                    id="quote-sec-02"
                    className="font-display text-base font-bold tracking-tight text-metals-ink"
                  >
                    Project Information
                  </h2>
                </div>

                <fieldset>
                  <legend className="text-sm font-semibold text-metals-ink">
                    What best describes your work? <span className="text-metals-accent">*</span>
                  </legend>
                  <div
                    role="radiogroup"
                    aria-label="Customer type"
                    className="mt-3 grid gap-2.5 sm:grid-cols-2"
                  >
                    {CUSTOMER_TYPES.map((t) => {
                      const selected = customerType === t.value;
                      return (
                        <label
                          key={t.value}
                          className={`flex cursor-pointer items-center justify-between gap-3 rounded-[4px] border px-4 py-3 text-sm transition-colors motion-reduce:transition-none ${
                            selected
                              ? 'border-metals-accent bg-metals-accent/[0.04] font-semibold text-metals-ink'
                              : 'border-metals-mist bg-white text-metals-steel hover:border-metals-steel/40 hover:bg-metals-paper/60'
                          }`}
                        >
                          <span className="flex items-center gap-2.5">
                            <input
                              type="radio"
                              name="customer_type"
                              value={t.value}
                              checked={selected}
                              onChange={() => setCustomerType(t.value)}
                              required
                              className="sr-only"
                            />
                            <span
                              aria-hidden
                              className={`flex h-4 w-4 shrink-0 items-center justify-center rounded-full border ${
                                selected
                                  ? 'border-metals-accent bg-metals-accent text-white'
                                  : 'border-metals-steel/40 bg-white'
                              }`}
                            >
                              {selected ? <Check className="h-2.5 w-2.5" strokeWidth={3} /> : null}
                            </span>
                            <span>{t.label}</span>
                          </span>
                        </label>
                      );
                    })}
                  </div>
                </fieldset>

                <label className="mt-6 block text-sm">
                  <span className="font-semibold text-metals-ink">Project Details</span>
                  <textarea
                    name="notes"
                    rows={5}
                    value={notes}
                    onChange={(e) => setNotes(e.target.value)}
                    placeholder="Describe profiles, approximate quantities, gauge, material, colour, and target timing…"
                    className="mk-input mt-1.5"
                  />
                </label>
              </section>
            </SectionReveal>

            {/* 03 — Attachments */}
            <SectionReveal delay={2}>
              <section aria-labelledby="quote-sec-03" className="border-t border-metals-mist pt-8">
                <div className="mb-5 flex items-baseline gap-3 border-b border-metals-mist pb-3">
                  <span className="font-mono text-xs font-bold tracking-widest text-metals-accent">
                    03
                  </span>
                  <h2
                    id="quote-sec-03"
                    className="font-display text-base font-bold tracking-tight text-metals-ink"
                  >
                    Attachments
                  </h2>
                  <span className="text-xs text-metals-steel/70">(Optional)</span>
                </div>

                <FileUploadZone
                  files={files}
                  onChange={setFiles}
                  disabled={busy}
                  label="Upload drawings, sketches, or take-offs"
                />
              </section>
            </SectionReveal>

            {/* Submit Bar */}
            <div className="mt-8 flex flex-col gap-4 border-t border-metals-mist pt-6 sm:flex-row sm:items-center sm:justify-between">
              <button
                type="submit"
                disabled={busy}
                className="mk-btn-primary w-full justify-center px-7 py-3 text-sm font-semibold sm:w-auto disabled:opacity-60"
              >
                {busy ? 'Submitting estimate request…' : 'Get a free estimate'}
              </button>

              {!isAuthenticated ? (
                <p className="text-xs text-metals-steel/80">
                  Already a customer?{' '}
                  <Link to="/login" className="font-semibold text-metals-accent hover:underline">
                    Sign in
                  </Link>{' '}
                  to track this request in your portal.
                </p>
              ) : (
                <p className="text-xs text-metals-steel/80">
                  Your request will appear in{' '}
                  <Link to="/account" className="font-semibold text-metals-accent hover:underline">
                    Customer Portal
                  </Link>
                  .
                </p>
              )}
            </div>
          </form>

          {/* Supporting Dark Guidance Panel */}
          <aside
            aria-labelledby="quote-guidance-heading"
            className="rounded-[4px] border border-[#383b40] bg-[#25272a] p-6 text-white sm:p-7 lg:sticky lg:top-24"
          >
            <div className="border-b border-[#383b40] pb-5">
              <p className="text-[11px] font-bold uppercase tracking-[0.16em] text-[#d11616]">
                Helpful details
              </p>
              <h2
                id="quote-guidance-heading"
                className="mt-2 font-display text-lg font-bold tracking-tight text-white"
              >
                Prepare your request
              </h2>
              <p className="mt-2.5 text-sm leading-relaxed text-[#bfc2c7]">
                Don&apos;t have every measurement finalized yet? Share what you have — including the
                details below helps our estimators price your job accurately.
              </p>
            </div>

            <ul className="mt-6 space-y-5">
              {GUIDANCE_ITEMS.map((item) => {
                const Icon = item.icon;
                return (
                  <li key={item.title} className="flex items-start gap-3.5">
                    <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-[4px] border border-[#383b40] bg-[#1e2023] text-[#d11616]">
                      <Icon className="h-4 w-4" aria-hidden />
                    </span>
                    <div className="min-w-0">
                      <p className="text-sm font-semibold leading-snug text-white">{item.title}</p>
                      <p className="mt-1 text-xs leading-relaxed text-[#bfc2c7]">{item.detail}</p>
                    </div>
                  </li>
                );
              })}
            </ul>

            <div className="mt-7 border-t border-[#383b40] pt-5">
              <p className="text-xs font-semibold text-white">
                Ready to place a custom order instead?
              </p>
              <p className="mt-1.5 text-xs leading-relaxed text-[#bfc2c7]">
                If you already know your exact profiles, quantities, and material specs, submit a
                custom order request directly.
              </p>
              <Link
                to="/orders"
                className="mt-3.5 inline-flex items-center gap-1.5 text-xs font-semibold text-[#d11616] transition-colors hover:text-[#f03e3e] hover:underline"
              >
                Go to Order Now →
              </Link>
            </div>
          </aside>
        </div>
      </div>
    </div>
  );
}
